"""Shogi_MCP デスクトップアプリケーションのエントリポイント (CN-APP-001〜003, CN-MCP-001)."""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Sequence

from shogi_mcp import __version__
from shogi_mcp.application import GameApplicationService
from shogi_mcp.gui import (
    McpConnectionInfo,
    ShogiMainWindow,
    build_app_stylesheet,
)
from shogi_mcp.mcp_server import (
    DEFAULT_MCP_HOST,
    DEFAULT_MCP_PATH,
    DEFAULT_MCP_PORT,
    EmbeddedMcpServer,
    validate_bind_host,
)

logger = logging.getLogger(__name__)


def build_arg_parser() -> argparse.ArgumentParser:
    """Shogi_MCP 起動オプションの引数パーサを生成する."""
    parser = argparse.ArgumentParser(
        prog="shogi-mcp",
        description="AI エージェントと MCP 経由で対話しながら遊べる本将棋デスクトップアプリ",
    )
    parser.add_argument(
        "--host",
        default=DEFAULT_MCP_HOST,
        help=f"内蔵 MCP サーバのバインド先ホスト（既定: {DEFAULT_MCP_HOST}）",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_MCP_PORT,
        help=f"内蔵 MCP サーバのポート番号（既定: {DEFAULT_MCP_PORT}）",
    )
    parser.add_argument(
        "--path",
        default=DEFAULT_MCP_PATH,
        help=f"Streamable HTTP エンドポイントパス（既定: {DEFAULT_MCP_PATH}）",
    )
    parser.add_argument(
        "--allow-external",
        action="store_true",
        help="明示的にループバック以外へのバインドを許可する（既定はローカル限定）",
    )
    parser.add_argument(
        "--version",
        action="store_true",
        help="バージョンを表示して終了する",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """アプリケーションを起動し、内蔵 MCP サーバとデスクトップ UI を統合稼働させる."""
    parser = build_arg_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.version:
        print(f"shogi-mcp {__version__}")
        return 0

    try:
        validated_host = validate_bind_host(args.host, allow_external=args.allow_external)
    except ValueError as exc:
        print(f"設定エラー: {exc}", file=sys.stderr)
        return 2

    service = GameApplicationService()
    try:
        mcp_server = EmbeddedMcpServer(
            service,
            host=validated_host,
            port=args.port,
            path=args.path,
            allow_external=args.allow_external,
        )
    except ValueError as exc:
        print(f"設定エラー: {exc}", file=sys.stderr)
        return 2

    mcp_info: McpConnectionInfo
    try:
        mcp_server.start()
        mcp_info = McpConnectionInfo(
            running=True,
            host=mcp_server.host,
            port=mcp_server.port,
            endpoint_url=mcp_server.endpoint_url,
        )
    except (OSError, RuntimeError) as exc:
        logger.warning("内蔵 MCP サーバの起動に失敗しました: %s", exc)
        mcp_info = McpConnectionInfo(
            running=False,
            host=mcp_server.host,
            port=mcp_server.port,
            endpoint_url=mcp_server.endpoint_url,
            error_message=f"MCP サーバを起動できませんでした（ポート使用中など）: {exc}",
        )

    stopped = False

    def shutdown_once() -> None:
        nonlocal stopped
        if stopped:
            return
        stopped = True
        service.shutdown()
        mcp_server.stop()

    try:
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance()
        if not isinstance(app, QApplication):
            app = QApplication(sys.argv)
        app.setApplicationName("Shogi_MCP")
        app.setApplicationVersion(__version__)
        app.setStyleSheet(build_app_stylesheet())

        window = ShogiMainWindow(service, mcp_info=mcp_info, on_close=shutdown_once)
        window.show()
        return int(app.exec())
    finally:
        shutdown_once()


if __name__ == "__main__":
    sys.exit(main())
