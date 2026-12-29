"""Shogi_MCP デスクトップアプリケーションのエントリポイント (CN-APP-001〜003, CN-MCP-001)."""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Callable, Sequence

from shogi_mcp import __version__
from shogi_mcp.application import (
    AudioSettingsStore,
    CoachingSettingsStore,
    EngineSettingsStore,
    FileMatchHistoryStore,
    GameApplicationService,
    PersonaSettingsStore,
    ReviewCacheStore,
)
from shogi_mcp.gui import (
    AudioManager,
    McpConnectionInfo,
    McpConnectionSignalBridge,
    ShogiMainWindow,
    build_app_stylesheet,
    load_app_icon,
)
from shogi_mcp.mcp_server import (
    DEFAULT_MCP_HOST,
    DEFAULT_MCP_PATH,
    DEFAULT_MCP_PORT,
    EmbeddedMcpServer,
    McpClientActivity,
    validate_bind_host,
)

logger = logging.getLogger(__name__)


def build_mcp_connection_info(
    mcp_server: EmbeddedMcpServer,
    activity: McpClientActivity | None = None,
    *,
    error_message: str | None = None,
) -> McpConnectionInfo:
    """`EmbeddedMcpServer` の状態スナップショットから GUI 向け `McpConnectionInfo` を生成する."""
    state = activity if activity is not None else mcp_server.get_connection_state()
    return McpConnectionInfo(
        running=state.running,
        host=mcp_server.host,
        port=mcp_server.port,
        endpoint_url=mcp_server.endpoint_url,
        error_message=error_message,
        agent_connected=state.agent_connected,
        connected_client_name=state.connected_client_name,
        active_session_count=state.active_session_count,
        last_activity_at=state.last_activity_at,
    )


def create_mcp_connection_bridge(
    mcp_server: EmbeddedMcpServer,
    window: ShogiMainWindow,
) -> McpConnectionSignalBridge:
    """`EmbeddedMcpServer` の接続状態変化を `ShogiMainWindow` へ接続するブリッジを生成する."""

    def _subscribe(listener: Callable[[McpConnectionInfo], None]) -> Callable[[], None]:
        def _on_activity(activity: McpClientActivity) -> None:
            listener(build_mcp_connection_info(mcp_server, activity))

        return mcp_server.subscribe_connection_state(_on_activity)

    bridge = McpConnectionSignalBridge(_subscribe, parent=window)
    bridge.connection_info_updated.connect(window.update_mcp_connection_info)
    # 購読登録直前に発生した接続変化を取りこぼさないよう最新スナップショットを再同期する
    window.update_mcp_connection_info(build_mcp_connection_info(mcp_server))
    return bridge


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

    persona_store = PersonaSettingsStore()
    initial_persona = persona_store.resolve_active_persona()
    engine_store = EngineSettingsStore()
    initial_strength_level = engine_store.resolve_strength_level()
    coaching_store = CoachingSettingsStore()
    history_store = FileMatchHistoryStore()
    service = GameApplicationService(
        initial_persona=initial_persona,
        initial_strength_level=initial_strength_level,
        coaching_settings_store=coaching_store,
        history_repository=history_store,
    )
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
        mcp_info = build_mcp_connection_info(mcp_server)
    except (OSError, RuntimeError) as exc:
        logger.warning("内蔵 MCP サーバの起動に失敗しました: %s", exc)
        mcp_info = build_mcp_connection_info(
            mcp_server,
            error_message=f"MCP サーバを起動できませんでした（ポート使用中など）: {exc}",
        )

    stopped = False
    mcp_bridge: McpConnectionSignalBridge | None = None
    audio_settings_store = AudioSettingsStore()
    audio_manager: AudioManager | None = None

    def shutdown_once() -> None:
        nonlocal stopped
        if stopped:
            return
        stopped = True
        if mcp_bridge is not None:
            mcp_bridge.dispose()
        if audio_manager is not None:
            audio_manager.shutdown()
        service.shutdown()
        mcp_server.stop()

    try:
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance()
        if not isinstance(app, QApplication):
            app = QApplication(sys.argv)
        app.setApplicationName("Shogi_MCP")
        app.setApplicationVersion(__version__)
        app_icon = load_app_icon()
        if not app_icon.isNull():
            app.setWindowIcon(app_icon)
        app.setStyleSheet(build_app_stylesheet())

        audio_manager = AudioManager(settings=audio_settings_store.load(), parent=app)
        window = ShogiMainWindow(
            service,
            mcp_info=mcp_info,
            persona_store=persona_store,
            engine_store=engine_store,
            audio_manager=audio_manager,
            audio_settings_store=audio_settings_store,
            review_cache_store=ReviewCacheStore(history_store.reviews_dir),
            on_close=shutdown_once,
        )
        if mcp_info.running:
            mcp_bridge = create_mcp_connection_bridge(mcp_server, window)
        window.show()
        return int(app.exec())
    finally:
        shutdown_once()


if __name__ == "__main__":
    sys.exit(main())
