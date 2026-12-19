"""ローカル内蔵 Streamable HTTP MCP サーバのバックグラウンドランナー."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import socket
import sys
import threading
import time
from collections import deque
from collections.abc import Awaitable, Callable, Iterable, MutableMapping
from dataclasses import dataclass
from datetime import UTC, datetime
from types import TracebackType
from typing import Any

import uvicorn

from shogi_mcp.application import GameApplicationService
from shogi_mcp.mcp_server.server import create_shogi_mcp_server

logger = logging.getLogger(__name__)

DEFAULT_MCP_HOST = "127.0.0.1"
DEFAULT_MCP_PORT = 8765
DEFAULT_MCP_PATH = "/mcp"
DEFAULT_CLIENT_NAME = "MCP クライアント"
DEFAULT_SESSION_IDLE_TIMEOUT_SEC = 1800.0
LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})
_GRACEFUL_SHUTDOWN_TIMEOUT_SEC = 1.0
_MAX_INSPECT_BODY_BYTES = 65536
_MCP_SESSION_HEADER = b"mcp-session-id"

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]
ConnectionStateListener = Callable[["McpClientActivity"], None]


@dataclass(frozen=True)
class McpClientActivity:
    """内蔵 MCP サーバの稼働状態と AI エージェント接続状態の不変スナップショット."""

    running: bool
    agent_connected: bool = False
    connected_client_name: str | None = None
    active_session_count: int = 0
    last_activity_at: datetime | None = None


@dataclass
class _SessionRecord:
    """追跡中の単一 MCP セッション状態."""

    session_id: str
    client_name: str
    last_activity_at: datetime
    last_activity_monotonic: float
    in_flight_count: int = 0


def _extract_header_value(headers: Iterable[tuple[bytes, bytes]], name: bytes) -> str | None:
    """ASGI ヘッダ列から指定ヘッダ（小文字比較）の値を抽出する."""
    target = name.lower()
    for raw_key, raw_val in headers:
        if raw_key.lower() == target:
            decoded = raw_val.decode("latin-1").strip()
            if decoded:
                return decoded
    return None


def _inspect_jsonrpc_body(body: bytes) -> tuple[bool, str | None, bool]:
    """POST ボディから JSON-RPC 判定・initialize のクライアント名抽出を行う.

    Returns:
        (is_jsonrpc, extracted_client_name, is_initialize)
    """
    if not body:
        return False, None, False
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return False, None, False

    items: list[dict[str, Any]]
    if isinstance(payload, dict):
        items = [payload]
    elif isinstance(payload, list):
        items = [item for item in payload if isinstance(item, dict)]
    else:
        return False, None, False

    if not items:
        return False, None, False

    is_jsonrpc = False
    is_initialize = False
    extracted_name: str | None = None

    for item in items:
        if item.get("jsonrpc") == "2.0" or isinstance(item.get("method"), str):
            is_jsonrpc = True
        if item.get("method") == "initialize":
            is_initialize = True
            params = item.get("params")
            if isinstance(params, dict):
                client_info = params.get("clientInfo")
                if isinstance(client_info, dict):
                    raw_name = client_info.get("name")
                    if isinstance(raw_name, str) and raw_name.strip():
                        extracted_name = raw_name.strip()

    if is_initialize and extracted_name is None:
        extracted_name = DEFAULT_CLIENT_NAME

    return is_jsonrpc, extracted_name, is_initialize


class _McpSessionTracker:
    """MCP クライアントのセッションおよび in-flight 通信をスレッド安全に追跡する."""

    def __init__(self, *, session_idle_timeout: float = DEFAULT_SESSION_IDLE_TIMEOUT_SEC) -> None:
        self._lock = threading.RLock()
        self._session_idle_timeout = session_idle_timeout
        self._running = False
        self._sessions: dict[str, _SessionRecord] = {}
        self._stateless_in_flight = 0
        self._stateless_client_name: str | None = None
        self._last_activity_at: datetime | None = None

        self._listeners: list[ConnectionStateListener] = []
        self._event_queue: deque[McpClientActivity] = deque()
        self._dispatching = False
        self._last_notified: McpClientActivity | None = None

    def subscribe(self, listener: ConnectionStateListener) -> Callable[[], None]:
        """接続状態変化の購読を登録し、解除関数を返す."""
        with self._lock:
            self._listeners.append(listener)

        def unsubscribe() -> None:
            with self._lock:
                if listener in self._listeners:
                    self._listeners.remove(listener)

        return unsubscribe

    def _build_snapshot_locked(self) -> McpClientActivity:
        active_count = len(self._sessions) + self._stateless_in_flight
        agent_connected = self._running and active_count > 0

        client_name: str | None = None
        if agent_connected:
            if self._sessions:
                latest_session = max(
                    self._sessions.values(),
                    key=lambda rec: rec.last_activity_monotonic,
                )
                client_name = latest_session.client_name
            else:
                client_name = self._stateless_client_name or DEFAULT_CLIENT_NAME

        return McpClientActivity(
            running=self._running,
            agent_connected=agent_connected,
            connected_client_name=client_name,
            active_session_count=active_count if self._running else 0,
            last_activity_at=self._last_activity_at,
        )

    def _purge_expired_locked(self, now_monotonic: float) -> bool:
        expired_ids = [
            sid
            for sid, rec in self._sessions.items()
            if rec.in_flight_count <= 0
            and (now_monotonic - rec.last_activity_monotonic) >= self._session_idle_timeout
        ]
        if not expired_ids:
            return False
        for sid in expired_ids:
            self._sessions.pop(sid, None)
        return True

    def _enqueue_if_changed_locked(self) -> None:
        snapshot = self._build_snapshot_locked()
        if snapshot == self._last_notified:
            return
        self._last_notified = snapshot
        self._event_queue.append(snapshot)

    def _drain_events(self) -> None:
        """キューに積まれた状態スナップショットをロック外で直列配信する."""
        with self._lock:
            if self._dispatching:
                return
            self._dispatching = True

        try:
            while True:
                with self._lock:
                    if not self._event_queue:
                        self._dispatching = False
                        return
                    snapshot = self._event_queue.popleft()
                    listeners = tuple(self._listeners)

                for listener in listeners:
                    try:
                        listener(snapshot)
                    except Exception:
                        logger.exception("ConnectionStateListener で例外が発生しました")
        except BaseException:
            with self._lock:
                self._dispatching = False
            raise

    def get_snapshot(self) -> McpClientActivity:
        """期限切れセッションを反映した最新スナップショットを返す."""
        should_drain = False
        with self._lock:
            if self._purge_expired_locked(time.monotonic()):
                self._enqueue_if_changed_locked()
                should_drain = True
            snapshot = self._build_snapshot_locked()
        if should_drain:
            self._drain_events()
        return snapshot

    def mark_started(self) -> None:
        """サーバ起動完了を記録し、状態を初期化・通知する."""
        with self._lock:
            self._running = True
            self._sessions.clear()
            self._stateless_in_flight = 0
            self._stateless_client_name = None
            self._last_activity_at = None
            self._enqueue_if_changed_locked()
        self._drain_events()

    def mark_stopped(self) -> None:
        """サーバ停止を記録し、全追跡セッションをクリア・通知する."""
        with self._lock:
            self._running = False
            self._sessions.clear()
            self._stateless_in_flight = 0
            self._stateless_client_name = None
            self._enqueue_if_changed_locked()
        self._drain_events()

    def purge_expired(self) -> None:
        """長時間無通信のセッションを回収し、変化があれば通知する."""
        should_drain = False
        with self._lock:
            if self._purge_expired_locked(time.monotonic()):
                self._enqueue_if_changed_locked()
                should_drain = True
        if should_drain:
            self._drain_events()

    def begin_request(
        self,
        *,
        session_id: str | None,
        client_name: str | None,
        track_stateless: bool,
    ) -> tuple[str | None, bool]:
        """リクエスト開始を記録する.

        Returns:
            (tracked_session_id, tracked_as_stateless)
        """
        now_utc = datetime.now(UTC)
        now_mono = time.monotonic()
        tracked_sid: str | None = None
        tracked_stateless = False

        with self._lock:
            if not self._running:
                return None, False
            self._purge_expired_locked(now_mono)

            if session_id is not None and session_id in self._sessions:
                rec = self._sessions[session_id]
                rec.in_flight_count += 1
                rec.last_activity_at = now_utc
                rec.last_activity_monotonic = now_mono
                if client_name and (
                    rec.client_name == DEFAULT_CLIENT_NAME or client_name != DEFAULT_CLIENT_NAME
                ):
                    rec.client_name = client_name
                self._last_activity_at = now_utc
                tracked_sid = session_id
                self._enqueue_if_changed_locked()
            elif track_stateless:
                self._stateless_in_flight += 1
                self._stateless_client_name = client_name or DEFAULT_CLIENT_NAME
                self._last_activity_at = now_utc
                tracked_stateless = True
                self._enqueue_if_changed_locked()

        self._drain_events()
        return tracked_sid, tracked_stateless

    def on_response_start(
        self,
        *,
        status_code: int,
        req_session_id: str | None,
        res_session_id: str | None,
        client_name: str | None,
        tracked_session_id: str | None,
        tracked_stateless: bool,
    ) -> tuple[str | None, bool]:
        """レスポンス開始ヘッダに基づきセッション登録・移管・無効化を反映する."""
        now_utc = datetime.now(UTC)
        now_mono = time.monotonic()
        new_tracked_sid = tracked_session_id
        new_tracked_stateless = tracked_stateless

        with self._lock:
            if not self._running:
                return None, False

            if status_code == 404 and req_session_id is not None:
                # サーバ側で失効済みのセッションは直ちに削除する
                self._sessions.pop(req_session_id, None)
                if new_tracked_sid == req_session_id:
                    new_tracked_sid = None
                self._enqueue_if_changed_locked()
            elif 200 <= status_code < 300:
                effective_sid = res_session_id or req_session_id
                if effective_sid is not None:
                    rec = self._sessions.get(effective_sid)
                    if rec is None:
                        rec = _SessionRecord(
                            session_id=effective_sid,
                            client_name=client_name or DEFAULT_CLIENT_NAME,
                            last_activity_at=now_utc,
                            last_activity_monotonic=now_mono,
                            in_flight_count=0,
                        )
                        self._sessions[effective_sid] = rec
                    else:
                        rec.last_activity_at = now_utc
                        rec.last_activity_monotonic = now_mono
                        if client_name and (
                            rec.client_name == DEFAULT_CLIENT_NAME
                            or client_name != DEFAULT_CLIENT_NAME
                        ):
                            rec.client_name = client_name

                    if new_tracked_sid != effective_sid:
                        # 旧追跡先（stateless / 別セッション）から新セッションへ移管
                        if new_tracked_sid is not None:
                            old_rec = self._sessions.get(new_tracked_sid)
                            if old_rec is not None and old_rec.in_flight_count > 0:
                                old_rec.in_flight_count -= 1
                        if new_tracked_stateless and self._stateless_in_flight > 0:
                            self._stateless_in_flight -= 1
                            new_tracked_stateless = False
                        rec.in_flight_count += 1
                        new_tracked_sid = effective_sid

                    self._last_activity_at = now_utc
                    self._enqueue_if_changed_locked()

        self._drain_events()
        return new_tracked_sid, new_tracked_stateless

    def end_request(
        self,
        *,
        tracked_session_id: str | None,
        tracked_stateless: bool,
    ) -> None:
        """リクエスト完了時の in-flight 減算および最終通信時刻更新を行う."""
        now_utc = datetime.now(UTC)
        now_mono = time.monotonic()

        with self._lock:
            if not self._running:
                return
            changed = False
            if tracked_session_id is not None:
                rec = self._sessions.get(tracked_session_id)
                if rec is not None:
                    if rec.in_flight_count > 0:
                        rec.in_flight_count -= 1
                    rec.last_activity_at = now_utc
                    rec.last_activity_monotonic = now_mono
                    self._last_activity_at = now_utc
                    changed = True
            if tracked_stateless and self._stateless_in_flight > 0:
                self._stateless_in_flight -= 1
                if self._stateless_in_flight == 0:
                    self._stateless_client_name = None
                self._last_activity_at = now_utc
                changed = True

            if self._purge_expired_locked(now_mono):
                changed = True
            if changed:
                self._enqueue_if_changed_locked()

        self._drain_events()

    def remove_session(self, session_id: str) -> None:
        """明示的切断（DELETE /mcp 等）によりセッションを削除する."""
        with self._lock:
            if not self._running:
                return
            removed = self._sessions.pop(session_id, None)
            if removed is not None:
                self._last_activity_at = datetime.now(UTC)
                self._enqueue_if_changed_locked()
        self._drain_events()


class _McpActivityTrackingMiddleware:
    """Streamable HTTP ASGI アプリをラップし MCP クライアント接続状態を追跡する軽量ミドルウェア."""

    def __init__(
        self,
        app: ASGIApp,
        tracker: _McpSessionTracker,
        *,
        mcp_path: str,
    ) -> None:
        self._app = app
        self._tracker = tracker
        self._normalized_path = mcp_path.rstrip("/") or "/"

    def _matches_path(self, scope: Scope) -> bool:
        raw_path = str(scope.get("path", ""))
        normalized = raw_path.rstrip("/") or "/"
        return normalized == self._normalized_path

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http" or not self._matches_path(scope):
            await self._app(scope, receive, send)
            return

        method = str(scope.get("method", "")).upper()
        req_headers = scope.get("headers") or ()
        req_session_id = _extract_header_value(req_headers, _MCP_SESSION_HEADER)

        if method == "DELETE":
            status_code: int | None = None

            async def _delete_send(message: Message) -> None:
                nonlocal status_code
                if message.get("type") == "http.response.start":
                    status_code = int(message.get("status", 0))
                await send(message)

            try:
                await self._app(scope, receive, _delete_send)
            finally:
                if req_session_id is not None and (status_code is None or status_code < 500):
                    self._tracker.remove_session(req_session_id)
            return

        # POST ボディから JSON-RPC / initialize clientInfo.name を非破壊で検査する
        replay_receive = receive
        extracted_client_name: str | None = None
        is_jsonrpc = False

        if method == "POST":
            buffered_messages: list[Message] = []
            body_chunks = bytearray()
            exceeded_limit = False

            while True:
                msg = await receive()
                buffered_messages.append(msg)
                msg_type = msg.get("type")
                if msg_type == "http.request":
                    chunk = msg.get("body", b"")
                    if isinstance(chunk, (bytes, bytearray)):
                        if len(body_chunks) + len(chunk) <= _MAX_INSPECT_BODY_BYTES:
                            body_chunks.extend(chunk)
                        else:
                            exceeded_limit = True
                            break
                    if not msg.get("more_body", False):
                        break
                else:
                    break

            if not exceeded_limit:
                is_jsonrpc, extracted_client_name, _is_init = _inspect_jsonrpc_body(
                    bytes(body_chunks)
                )

            replay_index = 0

            async def _replay_receive() -> Message:
                nonlocal replay_index
                if replay_index < len(buffered_messages):
                    item = buffered_messages[replay_index]
                    replay_index += 1
                    return item
                return await receive()

            replay_receive = _replay_receive

        tracked_sid, tracked_stateless = self._tracker.begin_request(
            session_id=req_session_id,
            client_name=extracted_client_name,
            track_stateless=(method == "POST" and is_jsonrpc),
        )

        async def _tracked_send(message: Message) -> None:
            nonlocal tracked_sid, tracked_stateless
            if message.get("type") == "http.response.start":
                status_code = int(message.get("status", 0))
                res_headers = message.get("headers") or ()
                res_session_id = _extract_header_value(res_headers, _MCP_SESSION_HEADER)
                tracked_sid, tracked_stateless = self._tracker.on_response_start(
                    status_code=status_code,
                    req_session_id=req_session_id,
                    res_session_id=res_session_id,
                    client_name=extracted_client_name,
                    tracked_session_id=tracked_sid,
                    tracked_stateless=tracked_stateless,
                )
            await send(message)

        try:
            await self._app(scope, replay_receive, _tracked_send)
        finally:
            self._tracker.end_request(
                tracked_session_id=tracked_sid,
                tracked_stateless=tracked_stateless,
            )


def validate_bind_host(host: str, *, allow_external: bool = False) -> str:
    """バインド先ホストを正規化・検証する (CN-APP-002, CN-APP-INV-002).

    MCP SDK 側の DNS Rebinding 保護判定と一致させるため小文字へ正規化し、
    `allow_external=False`（既定）のときはループバックアドレス以外の公開を拒否する。
    """
    normalized = host.strip().lower()
    if not normalized:
        raise ValueError("バインド先ホストが空です。")
    if (not allow_external) and (normalized not in LOOPBACK_HOSTS):
        raise ValueError(
            f"明示的な外部公開設定なしにループバック以外 ({host.strip()!r}) へは"
            "バインドできません (CN-APP-INV-002)。"
        )
    return normalized


class EmbeddedMcpServer:
    """GUI と同一プロセス内のバックグラウンドスレッドで稼働する Streamable HTTP MCP サーバ."""

    def __init__(
        self,
        service: GameApplicationService,
        *,
        host: str = DEFAULT_MCP_HOST,
        port: int = DEFAULT_MCP_PORT,
        path: str = DEFAULT_MCP_PATH,
        allow_external: bool = False,
        session_idle_timeout: float = DEFAULT_SESSION_IDLE_TIMEOUT_SEC,
    ) -> None:
        self._service = service
        self._host = validate_bind_host(host, allow_external=allow_external)
        if not (0 <= port <= 65535):
            raise ValueError(f"ポート番号は 0〜65535 の範囲である必要があります: {port}")
        if not path.startswith("/"):
            raise ValueError(f"MCP パスは '/' で始まる必要があります: {path!r}")
        if (not math.isfinite(session_idle_timeout)) or session_idle_timeout <= 0:
            raise ValueError(
                f"session_idle_timeout は正の有限数値である必要があります: {session_idle_timeout}"
            )
        self._requested_port = port
        self._bound_port: int | None = None
        self._path = path
        self._allow_external = allow_external
        self._session_idle_timeout = session_idle_timeout

        self._lock = threading.Lock()
        self._socket: socket.socket | None = None
        self._uvicorn_server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None
        self._started_event = threading.Event()
        self._start_error: BaseException | None = None
        self._tracker = _McpSessionTracker(session_idle_timeout=session_idle_timeout)

    @property
    def host(self) -> str:
        """設定されたバインド先ホストを返す."""
        return self._host

    @property
    def port(self) -> int:
        """実際にバインド中のポート番号（未起動時は要求ポート）を返す."""
        return self._bound_port if self._bound_port is not None else self._requested_port

    @property
    def path(self) -> str:
        """Streamable HTTP エンドポイントパスを返す."""
        return self._path

    @property
    def endpoint_url(self) -> str:
        """MCP クライアント向け接続先 URL を返す."""
        host_fmt = f"[{self._host}]" if ":" in self._host else self._host
        return f"http://{host_fmt}:{self.port}{self._path}"

    @property
    def is_running(self) -> bool:
        """バックグラウンド MCP サーバが待ち受け中であれば True を返す."""
        with self._lock:
            return (
                self._thread is not None
                and self._thread.is_alive()
                and self._uvicorn_server is not None
                and bool(self._uvicorn_server.started)
            )

    def get_connection_state(self) -> McpClientActivity:
        """現在の MCP サーバ稼働状態および AI エージェント接続状態のスナップショットを返す."""
        return self._tracker.get_snapshot()

    def subscribe_connection_state(
        self,
        callback: ConnectionStateListener,
    ) -> Callable[[], None]:
        """AI エージェント接続状態の変化を購読し、購読解除関数を返す."""
        return self._tracker.subscribe(callback)

    def _create_bound_socket(self) -> socket.socket:
        family = socket.AF_INET6 if ":" in self._host else socket.AF_INET
        sock = socket.socket(family, socket.SOCK_STREAM)
        if sys.platform == "win32":
            # Windows の SO_REUSEADDR は同一ポート二重バインドを許すため排他オプションを使う
            exclusive_opt = getattr(socket, "SO_EXCLUSIVEADDRUSE", None)
            if exclusive_opt is not None:
                sock.setsockopt(socket.SOL_SOCKET, exclusive_opt, 1)
        else:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((self._host, self._requested_port))
            sock.listen(128)
        except BaseException:
            sock.close()
            raise
        return sock

    def start(self, *, timeout: float = 10.0) -> str:
        """内蔵 MCP サーバをバックグラウンドスレッドで起動し、接続先 URL を返す."""
        already_starting = False
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                already_starting = True
            else:
                sock = self._create_bound_socket()
                try:
                    bound_port = int(sock.getsockname()[1])
                    self._socket = sock
                    self._bound_port = bound_port
                    self._started_event.clear()
                    self._start_error = None

                    mcp = create_shogi_mcp_server(self._service)
                    raw_app = mcp.streamable_http_app(
                        streamable_http_path=self._path,
                        host=self._host,
                        session_idle_timeout=self._session_idle_timeout,
                    )
                    app = _McpActivityTrackingMiddleware(
                        raw_app,
                        self._tracker,
                        mcp_path=self._path,
                    )
                    config = uvicorn.Config(
                        app=app,
                        host=self._host,
                        port=bound_port,
                        log_config=None,
                        log_level="warning",
                        use_colors=False,
                        access_log=False,
                        lifespan="on",
                        timeout_graceful_shutdown=int(_GRACEFUL_SHUTDOWN_TIMEOUT_SEC),
                    )
                    server = uvicorn.Server(config)
                    self._uvicorn_server = server
                    cleanup_interval = min(30.0, max(0.05, self._session_idle_timeout / 4.0))

                    def _run() -> None:
                        loop = asyncio.new_event_loop()
                        asyncio.set_event_loop(loop)

                        async def _cleanup_loop() -> None:
                            while True:
                                await asyncio.sleep(cleanup_interval)
                                self._tracker.purge_expired()

                        async def _serve_and_signal() -> None:
                            serve_task = asyncio.create_task(server.serve(sockets=[sock]))
                            cleanup_task: asyncio.Task[None] | None = None
                            try:
                                while not server.started and not serve_task.done():
                                    await asyncio.sleep(0.01)
                                if server.started:
                                    self._tracker.mark_started()
                                    cleanup_task = asyncio.create_task(_cleanup_loop())
                                self._started_event.set()
                                await serve_task
                            finally:
                                if cleanup_task is not None:
                                    cleanup_task.cancel()
                                    with contextlib.suppress(asyncio.CancelledError):
                                        await cleanup_task
                                self._tracker.mark_stopped()
                                self._started_event.set()

                        try:
                            loop.run_until_complete(_serve_and_signal())
                        except BaseException as exc:
                            self._start_error = exc
                            self._started_event.set()
                            logger.exception("内蔵 MCP サーバ実行中に例外が発生しました")
                        finally:
                            try:
                                loop.close()
                            finally:
                                with contextlib.suppress(OSError):
                                    sock.close()

                    thread = threading.Thread(
                        target=_run,
                        name="shogi-mcp-http-server",
                        daemon=True,
                    )
                    self._thread = thread
                    thread.start()
                except BaseException:
                    with contextlib.suppress(OSError):
                        sock.close()
                    self._socket = None
                    self._bound_port = None
                    self._uvicorn_server = None
                    self._thread = None
                    raise

        if not self._started_event.wait(timeout=timeout):
            if not already_starting:
                self.stop(timeout=2.0, shutdown_service=False)
            raise TimeoutError(f"内蔵 MCP サーバの起動が {timeout} 秒以内に完了しませんでした。")
        if self._start_error is not None:
            err = self._start_error
            if not already_starting:
                self.stop(timeout=2.0, shutdown_service=False)
            raise RuntimeError(f"内蔵 MCP サーバの起動に失敗しました: {err}") from err
        if not self.is_running:
            if not already_starting:
                self.stop(timeout=2.0, shutdown_service=False)
            raise RuntimeError("内蔵 MCP サーバが待ち受け状態へ遷移せず早期終了しました。")
        return self.endpoint_url

    def stop(self, *, timeout: float = 5.0, shutdown_service: bool = True) -> None:
        """内蔵 MCP サーバを安全に停止し、待機中ツール呼び出しおよびソケットを解放する."""
        if shutdown_service:
            self._service.shutdown()

        with self._lock:
            server = self._uvicorn_server
            thread = self._thread
            sock = self._socket

        if server is not None:
            server.should_exit = True
        if thread is not None and thread.is_alive():
            # Graceful 終了を試み、長寿命 SSE 接続が残存する場合は force_exit で確実に回収する
            graceful_wait = min(timeout, _GRACEFUL_SHUTDOWN_TIMEOUT_SEC + 0.5)
            thread.join(timeout=graceful_wait)
            if thread.is_alive() and server is not None:
                server.force_exit = True
                remaining = max(0.5, timeout - graceful_wait)
                thread.join(timeout=remaining)
        if sock is not None:
            with contextlib.suppress(OSError):
                sock.close()

        self._tracker.mark_stopped()

        with self._lock:
            self._uvicorn_server = None
            self._thread = None
            self._socket = None
            self._bound_port = None

    def __enter__(self) -> EmbeddedMcpServer:
        self.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.stop()
