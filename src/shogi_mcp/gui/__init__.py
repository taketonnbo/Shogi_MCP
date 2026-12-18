"""PySide6 デスクトップ UI 層."""

from shogi_mcp.gui.board_widget import PromotionChooser, ShogiBoardWidget
from shogi_mcp.gui.bridge import GameSignalBridge
from shogi_mcp.gui.captured_widget import CapturedPiecesWidget
from shogi_mcp.gui.promotion_dialog import PromotionDialog
from shogi_mcp.gui.theme import THEME_TOKENS, build_app_stylesheet

__all__ = [
    "CapturedPiecesWidget",
    "GameSignalBridge",
    "PromotionChooser",
    "PromotionDialog",
    "ShogiBoardWidget",
    "THEME_TOKENS",
    "build_app_stylesheet",
]
