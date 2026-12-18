"""MCP stdio ブリッジ CLI（stdio ⇔ 内蔵 Streamable HTTP 透過プロキシ）(CN-MCP-001)."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import functools
import io
import logging
import os
import socket
import sys
import threading
from collections.abc import AsyncIterator, Sequence
from typing import Any, Protocol
from urllib.parse import urlparse

import anyio
from mcp.client.streamable_http import streamable_http_client
from mcp.server.stdio import stdio_server
from mcp.shared.message import SessionMessage

from shogi_mcp import __version__
from shogi_mcp.mcp_server.runner import (
    DEFAULT_MCP_HOST,
    DEFAULT_MCP_PATH,
    DEFAULT_MCP_PORT,
    LOOPBACK_HOSTS,
)

logger = logging.getLogger(__name__)

ENV_MCP_URL = "SHOGI_MCP_URL"
DEFAULT_BRIDGE_URL = f"http://{DEFAULT_MCP_HOST}:{DEFAULT_MCP_PORT}{DEFAULT_MCP_PATH}"
_CONNECT_PROBE_TIMEOUT_SEC = 2.0


class MessageReadStream(Protocol):
    """MCP SessionMessage 読み取りストリームの最小プロトコル（非公開 SDK 型への依存回避）."""

    async def __aenter__(self) -> MessageReadStream: ...
    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: Any,
    ) -> Any: ...
    def __aiter__(self) -> AsyncIterator[SessionMessage | Exception]: ...


class MessageWriteStream(Protocol):
    """MCP SessionMessage 書き込みストリームの最小プロトコル."""

    async def send(self, item: SessionMessage) -> None: ...


class BridgeConnectionError(RuntimeError):
    """内蔵 Streamable HTTP MCP サーバへの接続または中継維持に失敗した際の例外."""


class _CancelableAsyncTextReader:
    """os.read(dup_fd) を使う daemon スレッドリーダー.

    Python の `sys.stdin` (`BufferedReader`) ロックを一切保持しないため、
    キャンセル離脱およびインタープリタ終了時の `_enter_buffered_busy` やハングを完全に防止する。
    """

    def __init__(self, fd: int) -> None:
        self._fd = os.dup(fd)

    def __aiter__(self) -> AsyncIterator[str]:
        return self._iter_lines()

    async def _iter_lines(self) -> AsyncIterator[str]:
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[str | None] = asyncio.Queue()
        stop_flag = threading.Event()
        raw_fd = self._fd

        def _pump() -> None:
            buf = bytearray()
            try:
                while not stop_flag.is_set():
                    chunk = os.read(raw_fd, 4096)
                    if not chunk:
                        break
                    buf.extend(chunk)
                    while True:
                        nl = buf.find(b"\n")
                        if nl < 0:
                            break
                        line = bytes(buf[: nl + 1]).decode("utf-8", errors="replace")
                        del buf[: nl + 1]
                        if not loop.is_closed():
                            loop.call_soon_threadsafe(queue.put_nowait, line)
                if buf and not loop.is_closed():
                    tail = bytes(buf).decode("utf-8", errors="replace")
                    loop.call_soon_threadsafe(queue.put_nowait, tail)
            except BaseException:
                pass
            finally:
                if not loop.is_closed():
                    with contextlib.suppress(RuntimeError):
                        loop.call_soon_threadsafe(queue.put_nowait, None)
                # 正常 EOF 時のみ複製 fd をクローズ（ブロック中終了時は OS プロセス終了に委譲）
                if not stop_flag.is_set():
                    with contextlib.suppress(OSError):
                        os.close(raw_fd)

        reader_thread = threading.Thread(
            target=_pump,
            name="shogi-mcp-stdio-stdin-reader",
            daemon=True,
        )
        reader_thread.start()
        try:
            while True:
                item = await queue.get()
                if item is None:
                    return
                yield item
        finally:
            stop_flag.set()


def validate_bridge_url(url: str, *, allow_external: bool = False) -> str:
    """接続先 Streamable HTTP URL の妥当性とループバック閉域制約を検証する."""
    cleaned = url.strip()
    if not cleaned:
        raise ValueError("接続先 URL が空です。")

    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in ("http", "https"):
        raise ValueError(
            f"接続先 URL のスキームは http または https である必要があります: {cleaned!r}"
        )
    if parsed.username is not None or parsed.password is not None:
        raise ValueError(f"接続先 URL に認証情報 (userinfo) は指定できません: {cleaned!r}")
    if not parsed.hostname:
        raise ValueError(f"接続先 URL にホスト名が含まれていません: {cleaned!r}")

    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError(
            f"接続先 URL のポート番号は 1〜65535 の整数である必要があります: {cleaned!r}"
        ) from exc
    if port is not None and not (1 <= port <= 65535):
        raise ValueError(f"接続先 URL のポート番号は 1〜65535 の整数である必要があります: {port}")

    host_lower = parsed.hostname.lower()
    if (not allow_external) and (host_lower not in LOOPBACK_HOSTS):
        raise ValueError(
            f"明示的な許可 (--allow-external) なしにループバック以外 ({parsed.hostname!r}) へは"
            "接続できません (CN-APP-INV-002)。"
        )
    return cleaned


def probe_endpoint_reachable(url: str, *, timeout: float = _CONNECT_PROBE_TIMEOUT_SEC) -> None:
    """接続先のローカル MCP サーバが待ち受けていることを TCP 到達性で事前確認する."""
    parsed = urlparse(url)
    host = parsed.hostname
    if not host:
        raise BridgeConnectionError(f"接続先ホストを解決できません: {url!r}")
    port = parsed.port if parsed.port is not None else (443 if parsed.scheme == "https" else 80)
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return
    except OSError as exc:
        raise BridgeConnectionError(
            f"Shogi_MCP サーバ ({url}) へ接続できません"
            f"（アプリが起動しているか確認してください）: {exc}"
        ) from exc


def format_exception_message(exc: BaseException) -> str:
    """ExceptionGroup / BaseExceptionGroup を展開し、人間が読める根本原因文字列を返す."""
    if isinstance(exc, BaseExceptionGroup):
        leaf_messages = [format_exception_message(sub) for sub in exc.exceptions]
        unique = list(dict.fromkeys(m for m in leaf_messages if m))
        return "; ".join(unique) if unique else str(exc)
    return str(exc) or exc.__class__.__name__


async def bridge_streams(
    stdio_read: MessageReadStream,
    stdio_write: MessageWriteStream,
    http_read: MessageReadStream,
    http_write: MessageWriteStream,
) -> None:
    """stdio ストリームと Streamable HTTP ストリーム間で MCP メッセージを双方向中継する."""
    client_eof = False
    upstream_error: Exception | None = None
    upstream_closed_first = False

    async def _forward(
        src: MessageReadStream,
        dst: MessageWriteStream,
        direction: str,
    ) -> None:
        nonlocal upstream_error
        async with src:
            async for item in src:
                if isinstance(item, Exception):
                    logger.warning("ブリッジ中継中にストリーム例外を受信 (%s): %s", direction, item)
                    if direction == "http->stdio":
                        upstream_error = item
                        return
                    continue
                await dst.send(item)

    async with anyio.create_task_group() as tg:

        async def _stdio_to_http() -> None:
            nonlocal client_eof
            try:
                await _forward(stdio_read, http_write, "stdio->http")
                client_eof = True
            finally:
                tg.cancel_scope.cancel()

        async def _http_to_stdio() -> None:
            nonlocal upstream_closed_first
            try:
                await _forward(http_read, stdio_write, "http->stdio")
                if not client_eof:
                    upstream_closed_first = True
            finally:
                tg.cancel_scope.cancel()

        tg.start_soon(_stdio_to_http)
        tg.start_soon(_http_to_stdio)

    if upstream_error is not None:
        raise BridgeConnectionError(
            f"内蔵 MCP サーバとの接続が切断されました: {upstream_error}"
        ) from upstream_error
    if upstream_closed_first:
        raise BridgeConnectionError("内蔵 MCP サーバが停止または接続を終了しました。")


async def run_stdio_bridge(
    url: str,
    *,
    allow_external: bool = False,
    probe_timeout: float = _CONNECT_PROBE_TIMEOUT_SEC,
) -> None:
    """指定されたローカル Streamable HTTP MCP サーバへ stdio ブリッジを接続・実行する."""
    validated_url = validate_bridge_url(url, allow_external=allow_external)
    await anyio.to_thread.run_sync(
        functools.partial(probe_endpoint_reachable, validated_url, timeout=probe_timeout)
    )
    stdout_text = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    cancelable_stdin: Any = _CancelableAsyncTextReader(sys.stdin.fileno())
    async_stdout = anyio.wrap_file(stdout_text)

    async with (
        stdio_server(stdin=cancelable_stdin, stdout=async_stdout) as (stdio_read, stdio_write),
        streamable_http_client(validated_url, terminate_on_close=False) as (http_read, http_write),
    ):
        await bridge_streams(stdio_read, stdio_write, http_read, http_write)


def build_arg_parser() -> argparse.ArgumentParser:
    """CLI 引数パーサを構築する."""
    parser = argparse.ArgumentParser(
        prog="shogi-mcp-bridge",
        description="Shogi_MCP 内蔵 Streamable HTTP サーバへ接続する薄い MCP stdio ブリッジ",
    )
    parser.add_argument(
        "--url",
        default=os.environ.get(ENV_MCP_URL, DEFAULT_BRIDGE_URL),
        help=(
            f"接続先の Streamable HTTP MCP エンドポイント URL "
            f"(既定: 環境変数 {ENV_MCP_URL} または {DEFAULT_BRIDGE_URL})"
        ),
    )
    parser.add_argument(
        "--allow-external",
        action="store_true",
        help="ループバック以外の URL への接続を明示的に許可する",
    )
    parser.add_argument(
        "--version",
        action="store_true",
        help="バージョン情報を表示して終了する",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """stdio ブリッジ CLI エントリポイント."""
    parser = build_arg_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.version:
        print(f"shogi-mcp-bridge {__version__}")
        return 0

    try:
        validated = validate_bridge_url(args.url, allow_external=args.allow_external)
    except ValueError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 2

    try:
        anyio.run(
            functools.partial(run_stdio_bridge, validated, allow_external=args.allow_external)
        )
        return 0
    except KeyboardInterrupt:
        return 0
    except SystemExit:
        raise
    except BaseException as exc:
        detail = format_exception_message(exc)
        print(
            f"[ERROR] Shogi_MCP サーバ ({validated}) への接続または中継に失敗しました: {detail}",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
