"""PySide6 デスクトップ UI 層."""

from shogi_mcp.gui.board_widget import PromotionChooser, ShogiBoardWidget
from shogi_mcp.gui.bridge import (
    ConnectionInfoListener,
    ConnectionInfoSubscriber,
    GameSignalBridge,
    McpConnectionSignalBridge,
)
from shogi_mcp.gui.captured_widget import CapturedPiecesWidget, HandPieceButton
from shogi_mcp.gui.chat_panel import ChatBubbleCard, ChatFontSize, ChatInputEdit, ChatPanel
from shogi_mcp.gui.game_over_overlay import GameOverOverlay, format_overlay_headline_ja
from shogi_mcp.gui.home_view import HomeView
from shogi_mcp.gui.main_window import (
    ConfirmCallback,
    NewGameChooser,
    ShogiMainWindow,
    format_game_result_ja,
)
from shogi_mcp.gui.mcp_connection_dialog import McpConnectionDialog
from shogi_mcp.gui.mcp_status_widget import (
    ConnectionBadgeState,
    McpConnectionInfo,
    McpStatusBadge,
    McpStatusWidget,
)
from shogi_mcp.gui.new_game_dialog import NewGameDialog
from shogi_mcp.gui.piece_renderer import build_piece_polygon, draw_shogi_piece
from shogi_mcp.gui.promotion_dialog import PromotionDialog
from shogi_mcp.gui.theme import THEME_TOKENS, build_app_stylesheet, token_color

__all__ = [
    "CapturedPiecesWidget",
    "ChatBubbleCard",
    "ChatFontSize",
    "ChatInputEdit",
    "ChatPanel",
    "ConfirmCallback",
    "ConnectionBadgeState",
    "ConnectionInfoListener",
    "ConnectionInfoSubscriber",
    "GameOverOverlay",
    "GameSignalBridge",
    "HandPieceButton",
    "HomeView",
    "McpConnectionDialog",
    "McpConnectionInfo",
    "McpConnectionSignalBridge",
    "McpStatusBadge",
    "McpStatusWidget",
    "NewGameChooser",
    "NewGameDialog",
    "PromotionChooser",
    "PromotionDialog",
    "ShogiBoardWidget",
    "ShogiMainWindow",
    "THEME_TOKENS",
    "build_app_stylesheet",
    "build_piece_polygon",
    "draw_shogi_piece",
    "format_game_result_ja",
    "format_overlay_headline_ja",
    "token_color",
]
