"""PySide6 デスクトップ UI 層."""

from shogi_mcp.gui.board_widget import PromotionChooser, ShogiBoardWidget
from shogi_mcp.gui.bridge import (
    ConnectionInfoListener,
    ConnectionInfoSubscriber,
    GameSignalBridge,
    McpConnectionSignalBridge,
)
from shogi_mcp.gui.captured_widget import CapturedPiecesWidget
from shogi_mcp.gui.chat_panel import ChatPanel
from shogi_mcp.gui.main_window import (
    ConfirmCallback,
    NewGameChooser,
    ShogiMainWindow,
    format_game_result_ja,
)
from shogi_mcp.gui.mcp_status_widget import McpConnectionInfo, McpStatusWidget
from shogi_mcp.gui.new_game_dialog import NewGameDialog
from shogi_mcp.gui.promotion_dialog import PromotionDialog
from shogi_mcp.gui.theme import THEME_TOKENS, build_app_stylesheet

__all__ = [
    "CapturedPiecesWidget",
    "ChatPanel",
    "ConfirmCallback",
    "ConnectionInfoListener",
    "ConnectionInfoSubscriber",
    "GameSignalBridge",
    "McpConnectionInfo",
    "McpConnectionSignalBridge",
    "McpStatusWidget",
    "NewGameChooser",
    "NewGameDialog",
    "PromotionChooser",
    "PromotionDialog",
    "ShogiBoardWidget",
    "ShogiMainWindow",
    "THEME_TOKENS",
    "build_app_stylesheet",
    "format_game_result_ja",
]
