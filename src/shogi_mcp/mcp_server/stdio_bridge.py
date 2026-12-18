"""MCP stdio ブリッジ CLI（stdio ⇔ 内蔵 Streamable HTTP 透過プロキシ）(CN-MCP-001)."""

from __future__ import annotations

import argparse
import functools
import logging
import os
import sys
from collections.abc import Sequence
from urllib.parse import urlparse

import anyio
from mcp.client.streamable_http import streamable_http_client
from mcp.server.stdio import stdio_server
from mcp.shared._stream_protocols import ReadStream, WriteStream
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


def validate_bridge_url(url: str, *, allow_external: bool = False) -> str:
    """接続先 Streamable HTTP URL の妥当性とループバック閉域制約を検証する."""
    cleaned = url.strip()
    if not cleaned:
        raise ValueError("接続先 URL が空です。")

    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(
            f"接続先 URL のスキームは http または https である必要があります: {cleaned!r}"
        )
    if not parsed.hostname:
        raise ValueError(f"接続先 URL にホスト名が含まれていません: {cleaned!r}")
    if parsed.port is not None and not (1 <= parsed.port <= 65535):
        raise ValueError(f"接続先 URL のポート番号が不正です: {parsed.port}")

    host_lower = parsed.hostname.lower()
    if (not allow_external) and (host_lower not in LOOPBACK_HOSTS):
        raise ValueError(
            f"明示的な許可 (--allow-external) なしにループバック以外 ({parsed.hostname!r}) へは"
            "接続できません (CN-APP-INV-002)。"
        )
    return cleaned


async def bridge_streams(
    stdio_read: ReadStream[SessionMessage | Exception],
    stdio_write: WriteStream[SessionMessage],
    http_read: ReadStream[SessionMessage | Exception],
    http_write: WriteStream[SessionMessage],
) -> None:
    """stdio ストリームと Streamable HTTP ストリーム間で MCP メッセージを双方向中継する."""

    async def _forward(
        src: ReadStream[SessionMessage | Exception],
        dst: WriteStream[SessionMessage],
        direction: str,
    ) -> None:
        async with src:
            async for item in src:
                if isinstance(item, Exception):
                    logger.warning("ブリッジ中継中にストリーム例外を受信 (%s): %s", direction, item)
                    continue
                await dst.send(item)

    async with anyio.create_task_group() as tg:

        async def _stdio_to_http() -> None:
            try:
                await _forward(stdio_read, http_write, "stdio->http")
            finally:
                # クライアント側 EOF 時は反対方向タスクもキャンセルして正常終了する
                tg.cancel_scope.cancel()

        async def _http_to_stdio() -> None:
            try:
                await _forward(http_read, stdio_write, "http->stdio")
            finally:
                tg.cancel_scope.cancel()

        tg.start_soon(_stdio_to_http)
        tg.start_soon(_http_to_stdio)


async def run_stdio_bridge(url: str, *, allow_external: bool = False) -> None:
    """指定されたローカル Streamable HTTP MCP サーバへ stdio ブリッジを接続・実行する."""
    validated_url = validate_bridge_url(url, allow_external=allow_external)
    async with (
        streamable_http_client(validated_url) as (http_read, http_write),
        stdio_server() as (stdio_read, stdio_write),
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
    except Exception as exc:
        print(
            f"[ERROR] Shogi_MCP サーバ ({validated}) への接続または中継に失敗しました: {exc}",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
