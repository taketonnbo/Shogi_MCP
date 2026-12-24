"""PySide6 デスクトップ UI 層."""

from shogi_mcp.gui.audio_manager import (
    BGM_FILES,
    BGM_TRACK_HOME,
    BGM_TRACK_MATCH_CLIMAX,
    BGM_TRACK_MATCH_COACHING,
    BGM_TRACK_MATCH_NORMAL,
    BGM_TRACK_RESULT_LOSE,
    BGM_TRACK_RESULT_WIN,
    DEFAULT_DUCK_RATIO,
    SE_CHAT_RECEIVE,
    SE_CHECK,
    SE_FILES,
    SE_GAME_OVER,
    SE_GAME_START,
    SE_INVALID,
    SE_MOVE_CAPTURE,
    SE_MOVE_NORMAL,
    SE_PROMOTE,
    SE_SELECT,
    AudioManager,
    has_audio_output_device,
    resolve_audio_assets_dir,
)
from shogi_mcp.gui.audio_settings_dialog import AudioSettingsDialog
from shogi_mcp.gui.avatar_crop_dialog import AvatarCropCanvas, AvatarCropDialog
from shogi_mcp.gui.board_widget import (
    PromotionChooser,
    ShogiBoardWidget,
    compute_move_trail_squares,
)
from shogi_mcp.gui.bridge import (
    ConnectionInfoListener,
    ConnectionInfoSubscriber,
    GameSignalBridge,
    McpConnectionSignalBridge,
)
from shogi_mcp.gui.captured_widget import CapturedPiecesWidget, HandPieceButton
from shogi_mcp.gui.chat_panel import (
    COACHING_QUICK_QUESTIONS,
    ChatAvatarSize,
    ChatBubbleCard,
    ChatFontSize,
    ChatInputEdit,
    ChatPanel,
    ChatSystemLogRow,
)
from shogi_mcp.gui.check_cutin_overlay import CheckCutInOverlay
from shogi_mcp.gui.coaching_controller import CoachingUiController, resolve_coaching_turn_status
from shogi_mcp.gui.coaching_widgets import (
    BlunderBannerWidget,
    BotOpponentBar,
    ChanceBannerWidget,
    CoachingActionBar,
    PreviewReturnBar,
    SupportFrequencySelectorWidget,
)
from shogi_mcp.gui.custom_persona_dialog import CustomPersonaDialog
from shogi_mcp.gui.game_over_overlay import (
    GameOverOverlay,
    format_coaching_overlay_headlines_ja,
    format_next_level_button_text,
    format_overlay_headline_ja,
    format_review_highlight_label_ja,
    next_bot_strength_level,
)
from shogi_mcp.gui.home_view import (
    HomeStartConfig,
    HomeView,
    format_home_persona_short_name,
    format_home_start_summary,
    format_quick_start_chip_text,
)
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
from shogi_mcp.gui.persona_assets import (
    PersonaAssetLoader,
    compute_crop_source_rect,
    qimage_to_png_bytes,
    render_circular_avatar_image,
)
from shogi_mcp.gui.persona_profile_dialog import PersonaProfileDialog
from shogi_mcp.gui.persona_selector_widget import (
    CropDialogRunner,
    ImageFilePicker,
    PersonaSelectorWidget,
)
from shogi_mcp.gui.piece_renderer import build_piece_polygon, draw_shogi_piece
from shogi_mcp.gui.promotion_dialog import PromotionDialog
from shogi_mcp.gui.strength_selector_widget import StrengthSelectorWidget
from shogi_mcp.gui.theme import (
    THEME_TOKENS,
    build_app_stylesheet,
    overlay_role_tokens,
    token_color,
)
from shogi_mcp.gui.voice_controller import VoiceController

__all__ = [
    "AudioManager",
    "AudioSettingsDialog",
    "AvatarCropCanvas",
    "AvatarCropDialog",
    "BGM_FILES",
    "BGM_TRACK_HOME",
    "BGM_TRACK_MATCH_CLIMAX",
    "BGM_TRACK_MATCH_COACHING",
    "BGM_TRACK_MATCH_NORMAL",
    "BGM_TRACK_RESULT_LOSE",
    "BGM_TRACK_RESULT_WIN",
    "BlunderBannerWidget",
    "BotOpponentBar",
    "COACHING_QUICK_QUESTIONS",
    "ChanceBannerWidget",
    "CoachingActionBar",
    "CoachingUiController",
    "DEFAULT_DUCK_RATIO",
    "SE_CHAT_RECEIVE",
    "SE_CHECK",
    "SE_FILES",
    "SE_GAME_OVER",
    "SE_GAME_START",
    "SE_INVALID",
    "SE_MOVE_CAPTURE",
    "SE_MOVE_NORMAL",
    "SE_PROMOTE",
    "SE_SELECT",
    "CapturedPiecesWidget",
    "ChatAvatarSize",
    "ChatBubbleCard",
    "ChatFontSize",
    "ChatInputEdit",
    "ChatPanel",
    "ChatSystemLogRow",
    "CheckCutInOverlay",
    "ConfirmCallback",
    "ConnectionBadgeState",
    "ConnectionInfoListener",
    "ConnectionInfoSubscriber",
    "CropDialogRunner",
    "CustomPersonaDialog",
    "GameOverOverlay",
    "GameSignalBridge",
    "HandPieceButton",
    "HomeStartConfig",
    "HomeView",
    "ImageFilePicker",
    "McpConnectionDialog",
    "McpConnectionInfo",
    "McpConnectionSignalBridge",
    "McpStatusBadge",
    "McpStatusWidget",
    "NewGameChooser",
    "NewGameDialog",
    "PersonaAssetLoader",
    "PersonaProfileDialog",
    "PersonaSelectorWidget",
    "PreviewReturnBar",
    "PromotionChooser",
    "PromotionDialog",
    "ShogiBoardWidget",
    "ShogiMainWindow",
    "StrengthSelectorWidget",
    "SupportFrequencySelectorWidget",
    "THEME_TOKENS",
    "VoiceController",
    "build_app_stylesheet",
    "build_piece_polygon",
    "compute_crop_source_rect",
    "compute_move_trail_squares",
    "draw_shogi_piece",
    "format_coaching_overlay_headlines_ja",
    "format_game_result_ja",
    "format_home_persona_short_name",
    "format_home_start_summary",
    "format_next_level_button_text",
    "format_overlay_headline_ja",
    "format_quick_start_chip_text",
    "format_review_highlight_label_ja",
    "has_audio_output_device",
    "next_bot_strength_level",
    "overlay_role_tokens",
    "qimage_to_png_bytes",
    "render_circular_avatar_image",
    "resolve_audio_assets_dir",
    "resolve_coaching_turn_status",
    "token_color",
]
