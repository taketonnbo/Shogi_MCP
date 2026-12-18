"""ローカル内蔵 Streamable HTTP MCP サーバのバックグラウンドランナー."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import socket
import threading
from types import TracebackType

import uvicorn

from shogi_mcp.application import GameApplicationService
from shogi_mcp.mcp_server.server import create_shogi_mcp_server

logger = logging.getLogger(__name__)

DEFAULT_MCP_HOST = "127.0.0.1"
DEFAULT_MCP_PORT = 8765
DEFAULT_MCP_PATH = "/mcp"
LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})


def validate_bind_host(host: str, *, allow_external: bool = False) -> str:
    """バインド先ホストを検証する (CN-APP-002, CN-APP-INV-002).

    `allow_external=False`（既定）のとき、ループバックアドレス以外の公開を拒否する。
    """
    normalized = host.strip()
    if not normalized:
        raise ValueError("バインド先ホストが空です。")
    if (not allow_external) and (normalized.lower() not in LOOPBACK_HOSTS):
        raise ValueError(
            f"明示的な外部公開設定なしにループバック以外 ({normalized!r}) へは"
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
    ) -> None:
        self._service = service
        self._host = validate_bind_host(host, allow_external=allow_external)
        if not (0 <= port <= 65535):
            raise ValueError(f"ポート番号は 0〜65535 の範囲である必要があります: {port}")
        if not path.startswith("/"):
            raise ValueError(f"MCP パスは '/' で始まる必要があります: {path!r}")
        self._requested_port = port
        self._bound_port: int | None = None
        self._path = path
        self._allow_external = allow_external

        self._lock = threading.Lock()
        self._socket: socket.socket | None = None
        self._uvicorn_server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None
        self._started_event = threading.Event()
        self._start_error: BaseException | None = None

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

    def _create_bound_socket(self) -> socket.socket:
        family = socket.AF_INET6 if ":" in self._host else socket.AF_INET
        sock = socket.socket(family, socket.SOCK_STREAM)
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
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return self.endpoint_url

            sock = self._create_bound_socket()
            bound_port = int(sock.getsockname()[1])
            self._socket = sock
            self._bound_port = bound_port
            self._started_event.clear()
            self._start_error = None

            mcp = create_shogi_mcp_server(self._service)
            app = mcp.streamable_http_app(
                streamable_http_path=self._path,
                host=self._host,
            )
            config = uvicorn.Config(
                app=app,
                host=self._host,
                port=bound_port,
                log_level="warning",
                access_log=False,
                lifespan="on",
            )
            server = uvicorn.Server(config)
            self._uvicorn_server = server

            def _run() -> None:
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)

                async def _serve_and_signal() -> None:
                    serve_task = asyncio.create_task(server.serve(sockets=[sock]))
                    try:
                        while not server.started and not serve_task.done():
                            await asyncio.sleep(0.01)
                        self._started_event.set()
                        await serve_task
                    finally:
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
                        sock.close()

            thread = threading.Thread(
                target=_run,
                name="shogi-mcp-http-server",
                daemon=True,
            )
            self._thread = thread
            thread.start()

        if not self._started_event.wait(timeout=timeout):
            self.stop(timeout=2.0)
            raise TimeoutError(f"内蔵 MCP サーバの起動が {timeout} 秒以内に完了しませんでした。")
        if self._start_error is not None:
            err = self._start_error
            self.stop(timeout=2.0)
            raise RuntimeError(f"内蔵 MCP サーバの起動に失敗しました: {err}") from err
        return self.endpoint_url

    def stop(self, *, timeout: float = 5.0, shutdown_service: bool = True) -> None:
        """内蔵 MCP サーバを安全に停止し、待機中ツール呼び出しも解除する."""
        if shutdown_service:
            self._service.shutdown()

        with self._lock:
            server = self._uvicorn_server
            thread = self._thread
            sock = self._socket

        if server is not None:
            server.should_exit = True
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
        if sock is not None:
            with contextlib.suppress(OSError):
                sock.close()

        with self._lock:
            self._uvicorn_server = None
            self._thread = None
            self._socket = None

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
