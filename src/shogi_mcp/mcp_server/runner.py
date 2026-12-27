"""ローカル内蔵 Streamable HTTP MCP サーバのバックグラウンドランナー."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import socket
import sys
import threading
from collections.abc import Callable
from types import TracebackType

import uvicorn

from shogi_mcp.application import GameApplicationService
from shogi_mcp.mcp_server.activity_tracker import (
    DEFAULT_CLIENT_NAME,
    DEFAULT_SESSION_IDLE_TIMEOUT_SEC,
    ConnectionStateListener,
    McpClientActivity,
    _McpActivityTrackingMiddleware,
    _McpSessionTracker,
)
from shogi_mcp.mcp_server.server import create_shogi_mcp_server

logger = logging.getLogger(__name__)

DEFAULT_MCP_HOST = "127.0.0.1"
DEFAULT_MCP_PORT = 8765
DEFAULT_MCP_PATH = "/mcp"
LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})
_GRACEFUL_SHUTDOWN_TIMEOUT_SEC = 1.0
_PENDING_TASK_DRAIN_TIMEOUT_SEC = 1.0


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

                        async def _drain_pending_tasks() -> None:
                            current = asyncio.current_task()
                            pending = [
                                task
                                for task in asyncio.all_tasks()
                                if task is not current and not task.done()
                            ]
                            if not pending:
                                return
                            for task in pending:
                                task.cancel()
                            # キャンセル非応答タスクによる無期限ブロックを防ぐため有限待機する
                            done, _remaining = await asyncio.wait(
                                pending,
                                timeout=_PENDING_TASK_DRAIN_TIMEOUT_SEC,
                            )
                            for task in done:
                                if not task.cancelled():
                                    with contextlib.suppress(BaseException):
                                        task.exception()

                        try:
                            loop.run_until_complete(_serve_and_signal())
                        except BaseException as exc:
                            self._start_error = exc
                            self._started_event.set()
                            logger.exception("内蔵 MCP サーバ実行中に例外が発生しました")
                        finally:
                            try:
                                if not loop.is_closed():
                                    # sse_starlette の _shutdown_watcher 等が pending で
                                    # 破棄される警告を防ぐため、close 前に残存タスクを回収する
                                    loop.run_until_complete(_drain_pending_tasks())
                                    loop.run_until_complete(loop.shutdown_asyncgens())
                            except Exception:
                                logger.debug(
                                    "内蔵 MCP サーバ終了時の残存タスク回収エラーを無視しました",
                                    exc_info=True,
                                )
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


__all__ = [
    "ConnectionStateListener",
    "DEFAULT_CLIENT_NAME",
    "DEFAULT_MCP_HOST",
    "DEFAULT_MCP_PATH",
    "DEFAULT_MCP_PORT",
    "DEFAULT_SESSION_IDLE_TIMEOUT_SEC",
    "EmbeddedMcpServer",
    "LOOPBACK_HOSTS",
    "McpClientActivity",
    "_McpActivityTrackingMiddleware",
    "_McpSessionTracker",
    "validate_bind_host",
]
