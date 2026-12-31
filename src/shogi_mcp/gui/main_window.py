"""Shogi_MCP 対局メインウィンドウ (CN-PLAY-001〜008, CN-PLAY-INV-001〜004, CN-APP-INV-003)."""

from __future__ import annotations

import logging
from collections.abc import Callable

from PySide6.QtCore import QEvent, QObject, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QCloseEvent, QCursor, QGuiApplication, QShowEvent
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from shogi_mcp.application import (
    ALL_PERSONA_IDS,
    DEFAULT_STRENGTH_LEVEL,
    PERSONA_ID_CUSTOM,
    AgentPersona,
    AudioSettings,
    AudioSettingsStore,
    CoachingHighlightPoint,
    CoachingStats,
    CustomPersonaConfig,
    EngineSettings,
    EngineSettingsStore,
    GameApplicationService,
    GameSnapshot,
    MatchHistorySource,
    MoveReviewItem,
    PersonaSettings,
    PersonaSettingsStore,
    ReviewAnalyzer,
    ReviewCacheStore,
    ReviewQuestion,
    ReviewQuestionKind,
    ReviewResponse,
    StrengthLevel,
    SupportFrequency,
    compute_moves_sha256,
    get_post_game_fallback_comment,
)
from shogi_mcp.domain import (
    DEFAULT_GAME_MODE,
    ChatMessage,
    GameMode,
    GameResult,
    KifHeader,
    KifParseError,
    Move,
    Participant,
    PersonaExpression,
    PieceType,
    Position,
    ShogiError,
    Turn,
    format_move_ja,
    is_in_check,
    normalize_expression,
    parse_kif,
    reconstruct_position_at,
)
from shogi_mcp.engine import UsiEngineClient
from shogi_mcp.gui.audio_manager import (
    BGM_TRACK_HOME,
    BGM_TRACK_MATCH_CLIMAX,
    BGM_TRACK_MATCH_COACHING,
    BGM_TRACK_MATCH_NORMAL,
    BGM_TRACK_RESULT_LOSE,
    BGM_TRACK_RESULT_WIN,
    BGM_TRACK_REVIEW,
    SE_CHAT_RECEIVE,
    SE_CHECK,
    SE_GAME_OVER,
    SE_GAME_START,
    SE_INVALID,
    SE_MOVE_CAPTURE,
    SE_MOVE_NORMAL,
    SE_PROMOTE,
    SE_SELECT,
    AudioManager,
)
from shogi_mcp.gui.audio_settings_dialog import AudioSettingsDialog
from shogi_mcp.gui.board_widget import PromotionChooser, ShogiBoardWidget
from shogi_mcp.gui.branding import load_app_icon, load_app_icon_pixmap
from shogi_mcp.gui.bridge import GameSignalBridge
from shogi_mcp.gui.captured_widget import CapturedPiecesWidget
from shogi_mcp.gui.chat_panel import ChatFontSize, ChatPanel
from shogi_mcp.gui.check_cutin_overlay import CheckCutInOverlay
from shogi_mcp.gui.coaching_controller import (
    CoachingUiController,
    resolve_coaching_turn_status,
)
from shogi_mcp.gui.coaching_widgets import (
    BlunderBannerWidget,
    BotOpponentBar,
    ChanceBannerWidget,
    CoachingActionBar,
    PreviewReturnBar,
)
from shogi_mcp.gui.game_over_overlay import GameOverOverlay, next_bot_strength_level
from shogi_mcp.gui.history_view import (
    HistoryView,
    format_history_match_title,
    format_latest_match_summary_text,
)
from shogi_mcp.gui.home_view import HomeStartConfig, HomeView, LatestMatchSummary
from shogi_mcp.gui.icons import apply_button_icon
from shogi_mcp.gui.kif_io_dialog import (
    KIF_DIALOG_MODE_EXPORT,
    KIF_DIALOG_MODE_IMPORT,
    KifImportResult,
    KifIoDialog,
)
from shogi_mcp.gui.mcp_connection_dialog import McpConnectionDialog
from shogi_mcp.gui.mcp_status_widget import (
    McpConnectionInfo,
    McpStatusBadge,
    refresh_widget_style,
)
from shogi_mcp.gui.new_game_dialog import NewGameDialog
from shogi_mcp.gui.persona_assets import PersonaAssetLoader
from shogi_mcp.gui.persona_profile_dialog import PersonaProfileDialog
from shogi_mcp.gui.review_setup_dialog import ReviewSetupDialog
from shogi_mcp.gui.review_view import ReviewReturnTarget, ReviewView
from shogi_mcp.gui.strength_selector_widget import StrengthSelectorWidget
from shogi_mcp.gui.voice_controller import VoiceController

logger = logging.getLogger(__name__)

ConfirmCallback = Callable[[QWidget, str, str], bool]
NewGameChooser = Callable[[QWidget | None, Turn], Turn | None]
CLIMAX_MOVE_THRESHOLD = 60
POST_GAME_COMMENT_TIMEOUT_MS = 20_000
POST_GAME_VOICE_DELAY_MS = 700
_BGM_FADE_MS = 450
_AUDIO_SAVE_DEBOUNCE_MS = 150
_VOICE_PREVIEW_TEXT = "対局よろしくお願いします。"


def _default_confirm(parent: QWidget, title: str, message: str) -> bool:
    reply = QMessageBox.question(
        parent,
        title,
        message,
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    return reply == QMessageBox.StandardButton.Yes


def format_game_result_ja(
    result: GameResult,
    *,
    human_turn: Turn,
    game_mode: GameMode = DEFAULT_GAME_MODE,
    strength_level: StrengthLevel = DEFAULT_STRENGTH_LEVEL,
) -> str:
    """終局結果を人間向けの日本語メッセージへ整形する (CN-PLAY-006, CN-COACH-009)."""
    reason_ja = result.reason.display_ja
    if result.winner is None:
        return f"終局: {reason_ja}（引き分け）"
    winner_side = result.winner.display_ja
    if result.winner is human_turn:
        winner_actor = "あなたの勝ち"
    elif game_mode is GameMode.COACHING:
        winner_actor = f"将棋 BOT（{strength_level.short_ja}）の勝ち"
    else:
        winner_actor = "AI エージェントの勝ち"
    return f"終局: {winner_actor}（{winner_side}勝ち・{reason_ja}）"


class ShogiMainWindow(QMainWindow):
    """ホーム画面 ⇄ 対局画面の遷移・将棋盤・吹き出し対話・終局オーバーレイを統合する窓口."""

    check_detected = Signal(object)

    def __init__(
        self,
        service: GameApplicationService,
        *,
        mcp_info: McpConnectionInfo | None = None,
        persona_store: PersonaSettingsStore | None = None,
        engine_store: EngineSettingsStore | None = None,
        audio_manager: AudioManager | None = None,
        audio_settings_store: AudioSettingsStore | None = None,
        voice_controller: VoiceController | None = None,
        promotion_chooser: PromotionChooser | None = None,
        new_game_chooser: NewGameChooser | None = None,
        confirm_callback: ConfirmCallback | None = None,
        review_analyzer: ReviewAnalyzer | None = None,
        review_cache_store: ReviewCacheStore | None = None,
        open_file_picker: Callable[[QWidget], str] | None = None,
        save_file_picker: Callable[[QWidget, str], str] | None = None,
        on_close: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Shogi_MCP — AI 対話将棋")
        app_icon = load_app_icon()
        if not app_icon.isNull():
            self.setWindowIcon(app_icon)
        self.resize(1120, 760)

        self._service = service
        self._persona_store = persona_store
        self._engine_store = engine_store
        self._audio_settings_store = audio_settings_store
        self._audio_manager = self._init_audio_manager(audio_manager, audio_settings_store)
        self._audio_settings: AudioSettings = self._audio_manager.settings
        self._voice_controller: VoiceController = (
            voice_controller
            if voice_controller is not None
            else VoiceController(self._audio_manager, parent=self)
        )
        self._audio_settings_dialog: AudioSettingsDialog | None = None
        self._audio_save_pending = False
        self._audio_save_timer = QTimer(self)
        self._audio_save_timer.setSingleShot(True)
        self._audio_save_timer.setInterval(_AUDIO_SAVE_DEBOUNCE_MS)
        self._audio_save_timer.timeout.connect(self.flush_pending_audio_save)
        self._pre_mute_flags: tuple[bool, bool, bool] | None = None
        self._persona_asset_loader = PersonaAssetLoader()
        self._persona_settings = self._build_initial_persona_settings(service, persona_store)
        self._strength_level: StrengthLevel = service.get_strength_level()
        self._support_frequency: SupportFrequency = service.get_support_frequency()
        self._last_synced_game_mode: GameMode | None = None
        self._last_synced_bot_strength: StrengthLevel | None = None
        self._custom_new_game_chooser: NewGameChooser | None = new_game_chooser
        self._confirm: ConfirmCallback = confirm_callback or _default_confirm
        self._open_file_picker = open_file_picker
        self._save_file_picker = save_file_picker
        self._review_cache_store = (
            review_cache_store if review_cache_store is not None else ReviewCacheStore()
        )
        self._owns_review_analyzer = review_analyzer is None
        self._review_analyzer: ReviewAnalyzer = (
            review_analyzer if review_analyzer is not None else ReviewAnalyzer(UsiEngineClient())
        )
        self._on_close = on_close
        self._closed_once = False
        self._current_game_id: int | None = None
        self._last_finished_game_id: int | None = None
        self._game_over_se_played_game_id: int | None = None
        self._overlay_shown_game_id: int | None = None
        self._review_wait_game_id: int | None = None
        self._review_timed_out_game_id: int | None = None
        self._review_resolved_game_id: int | None = None
        self._handled_post_game_chat_message: ChatMessage | None = None
        self._pending_review_voice_text = ""
        self._pending_review_voice_persona: AgentPersona | None = None
        self._pending_review_voice_game_id: int | None = None
        self._active_review_voice_gen = 0
        self._review_voice_synthesizing = False
        self._review_fallback_timer = QTimer(self)
        self._review_fallback_timer.setSingleShot(True)
        self._review_fallback_timer.setInterval(POST_GAME_COMMENT_TIMEOUT_MS)
        self._review_fallback_timer.timeout.connect(self._on_review_fallback_timeout)
        self._review_voice_delay_timer = QTimer(self)
        self._review_voice_delay_timer.setSingleShot(True)
        self._review_voice_delay_timer.setInterval(POST_GAME_VOICE_DELAY_MS)
        self._review_voice_delay_timer.timeout.connect(self._on_review_voice_delay_timeout)
        self._current_snapshot: GameSnapshot | None = None
        self._mcp_info: McpConnectionInfo | None = mcp_info
        self._mcp_dialog: McpConnectionDialog | None = None
        self._persona_profile_dialog: PersonaProfileDialog | None = None
        self._last_synced_persona: AgentPersona | None = None
        self._last_synced_agent_turn: Turn | None = None
        self._preview_move_index: int | None = None
        self._game_session_started = False
        self._initial_position_applied = False

        # 中央ウィジェット: QStackedWidget（ホーム画面 ⇄ 対局画面）
        self.view_stack = QStackedWidget(self)
        self.setCentralWidget(self.view_stack)

        # Page 0: ホーム / スタート画面（起動時初期表示）
        initial_snapshot = service.get_snapshot()
        initial_coaching_settings = service.get_coaching_settings()
        # 起動直後のモードカード選択と即開始チップ表示の参照元を一致させる
        initial_mode = initial_snapshot.game_mode
        initial_last_config = HomeStartConfig(
            human_turn=initial_coaching_settings.last_human_turn,
            game_mode=initial_mode,
            support_frequency=self._support_frequency,
            strength_level=self._strength_level,
        )
        self.home_view = HomeView(
            mcp_info=mcp_info,
            default_turn=initial_coaching_settings.last_human_turn,
            default_game_mode=initial_mode,
            initial_support_frequency=self._support_frequency,
            initial_persona_settings=self._persona_settings,
            persona_store=self._persona_store,
            asset_loader=self._persona_asset_loader,
            initial_strength_level=self._strength_level,
            initial_last_start_config=initial_last_config,
            parent=self.view_stack,
        )
        self.home_view.open_mcp_settings_requested.connect(self.open_mcp_connection_dialog)
        self.home_view.open_audio_settings_requested.connect(self.open_audio_settings_dialog)
        self.home_view.toggle_mute_requested.connect(self.toggle_quick_mute)
        self.home_view.open_history_requested.connect(lambda: self.show_history_view())
        self.home_view.review_latest_requested.connect(
            lambda: self.review_latest_history(prompt_setup=True)
        )
        self.home_view.start_game_config_requested.connect(self._on_home_start_game)
        self.home_view.resume_game_requested.connect(self._on_home_resume_game)
        self.home_view.persona_settings_changed.connect(self._on_persona_settings_changed)
        self.home_view.persona_selector.voice_preview_requested.connect(
            self._on_voice_preview_requested
        )
        self.home_view.strength_level_changed.connect(self._on_strength_level_selected)
        self.home_view.support_frequency_changed.connect(self._on_support_frequency_selected)
        self.view_stack.addWidget(self.home_view)

        # Page 1: 対局画面（全幅スリムヘッダー + レスポンシブ 2 カラム + 終局オーバーレイ）
        self.game_view = QWidget(self.view_stack)
        game_root = QVBoxLayout(self.game_view)
        game_root.setContentsMargins(0, 0, 0, 0)
        game_root.setSpacing(0)

        # 全幅 2 段スリムヘッダー:
        # 上段: 左(←ホーム・アプリ名) / 右(MCP バッジ・新規対局・投了)
        # 下段: 左(手番ピル・経過手数・担当手番・直前手) / 右(AI 強さ 梅・竹・松セグメント)
        self.game_header = QFrame(self.game_view)
        self.game_header.setProperty("panelRole", "slimHeader")
        game_header_root = QVBoxLayout(self.game_header)
        game_header_root.setContentsMargins(12, 6, 14, 6)
        game_header_root.setSpacing(5)

        game_header_top = QHBoxLayout()
        game_header_top.setContentsMargins(0, 0, 0, 0)
        game_header_top.setSpacing(8)

        self.back_to_home_button = QPushButton("ホーム", self.game_header)
        self.back_to_home_button.setProperty("btnRole", "ghost")
        self.back_to_home_button.setCursor(Qt.CursorShape.PointingHandCursor)
        apply_button_icon(
            self.back_to_home_button,
            "arrow_left",
            color_token="text-secondary",
            size_px=15,
        )
        self.back_to_home_button.clicked.connect(self.show_home_view)
        game_header_top.addWidget(self.back_to_home_button)

        self.game_app_icon_label = QLabel(self.game_header)
        self.game_app_icon_label.setProperty("labelRole", "appIcon")
        self.game_app_icon_label.setFixedSize(26, 26)
        self.game_app_icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        # 隣接する game_app_title_label とのスクリーンリーダー二重読み上げを防ぐ
        self.game_app_icon_label.setAccessibleName("")
        self.game_app_icon_label.setToolTip("Shogi_MCP")
        game_icon_pm = load_app_icon_pixmap(24, dpr=2.0)
        if not game_icon_pm.isNull():
            self.game_app_icon_label.setPixmap(game_icon_pm)
        else:
            self.game_app_icon_label.setText("将")
        game_header_top.addWidget(self.game_app_icon_label)

        self.game_app_title_label = QLabel("Shogi_MCP", self.game_header)
        self.game_app_title_label.setProperty("labelRole", "headerTitle")
        game_header_top.addWidget(self.game_app_title_label)

        game_header_top.addStretch(1)

        self.game_audio_mute_button = QPushButton("", self.game_header)
        self.game_audio_mute_button.setProperty("btnRole", "audioMute")
        self.game_audio_mute_button.setProperty("muted", "false")
        self.game_audio_mute_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.game_audio_mute_button.setToolTip("音声をミュート")
        self.game_audio_mute_button.setAccessibleName("音声をミュート")
        apply_button_icon(
            self.game_audio_mute_button,
            "volume_on",
            color_token="text-primary",
            size_px=16,
        )
        self.game_audio_mute_button.clicked.connect(self.toggle_quick_mute)
        game_header_top.addWidget(self.game_audio_mute_button)

        self.game_audio_settings_button = QPushButton("音声設定", self.game_header)
        self.game_audio_settings_button.setProperty("btnRole", "ghost")
        self.game_audio_settings_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.game_audio_settings_button.clicked.connect(self.open_audio_settings_dialog)
        game_header_top.addWidget(self.game_audio_settings_button)

        self.game_mcp_badge = McpStatusBadge(mcp_info, self.game_header)
        self.game_mcp_badge.clicked.connect(self.open_mcp_connection_dialog)
        game_header_top.addWidget(self.game_mcp_badge)

        self.new_game_button = QPushButton("新規対局", self.game_header)
        self.new_game_button.setProperty("btnRole", "secondary")
        self.new_game_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.new_game_button.clicked.connect(self._on_new_game_clicked)
        game_header_top.addWidget(self.new_game_button)

        self.resign_button = QPushButton("投了", self.game_header)
        self.resign_button.setProperty("btnRole", "danger")
        self.resign_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.resign_button.clicked.connect(self._on_resign_clicked)
        game_header_top.addWidget(self.resign_button)

        game_header_root.addLayout(game_header_top)

        game_header_sub = QHBoxLayout()
        game_header_sub.setContentsMargins(2, 0, 0, 0)
        game_header_sub.setSpacing(10)

        self.turn_status_label = QLabel("あなたの手番", self.game_header)
        self.turn_status_label.setProperty("statusRole", "human_turn")
        game_header_sub.addWidget(self.turn_status_label)

        self.move_info_label = QLabel("0手目・あなた: 先手", self.game_header)
        self.move_info_label.setProperty("labelRole", "moveCount")
        game_header_sub.addWidget(self.move_info_label)

        game_header_sub.addStretch(1)

        # 対局中常時表示のコンパクト強さセレクタ（梅・竹・松: 非破壊切替 CN-PLAY-008）
        self.game_strength_selector = StrengthSelectorWidget(
            initial_level=self._strength_level,
            compact=True,
            parent=self.game_header,
        )
        self.game_strength_selector.strength_level_changed.connect(self._on_strength_level_selected)
        game_header_sub.addWidget(self.game_strength_selector)

        game_header_root.addLayout(game_header_sub)

        game_root.addWidget(self.game_header)

        # レスポンシブ 2 カラム本体（左約 58%: 盤面＋上下駒台 / 右約 42%: フルハイト対話チャット）
        self.game_body = QWidget(self.game_view)
        main_layout = QHBoxLayout(self.game_body)
        main_layout.setContentsMargins(14, 12, 14, 12)
        main_layout.setSpacing(14)

        # 左カラム（約 58%）
        self.board_column = QWidget(self.game_body)
        self.board_column.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )
        self.board_column.setMinimumWidth(420)
        left_col = QVBoxLayout(self.board_column)
        left_col.setContentsMargins(0, 0, 0, 0)
        left_col.setSpacing(8)

        # 終局バナー（終局時にオーバーレイを閉じた後も結果を確認可能）
        self.result_banner = QFrame(self.board_column)
        self.result_banner.setProperty("panelRole", "resultBanner")
        banner_layout = QHBoxLayout(self.result_banner)
        banner_layout.setContentsMargins(12, 6, 12, 6)
        self.result_banner_label = QLabel("", self.result_banner)
        self.result_banner_label.setProperty("labelRole", "bannerText")
        banner_layout.addWidget(self.result_banner_label)
        self.result_banner.setVisible(False)
        left_col.addWidget(self.result_banner)

        # コーチング終局の 3 局面プレビュー復帰バー（プレビュー中のみ表示）
        self.preview_return_bar = PreviewReturnBar(self.board_column)
        left_col.addWidget(self.preview_return_bar)

        # コーチングモード専用バナー（「ちょっと待った！」・好機「チャンス到来！」）
        self.blunder_banner = BlunderBannerWidget(self.board_column)
        left_col.addWidget(self.blunder_banner)

        self.chance_banner = ChanceBannerWidget(self.board_column)
        left_col.addWidget(self.chance_banner)

        # コーチングモード専用：相手 BOT 情報＋思考中インジケータ（通常対局時は非表示）
        self._bot_bar_row = QHBoxLayout()
        self._bot_bar_row.setContentsMargins(0, 0, 0, 0)
        self._bot_bar_row.setSpacing(0)
        self.bot_opponent_bar = BotOpponentBar(self.board_column)
        self.bot_opponent_bar.setVisible(False)
        self._bot_bar_row.addWidget(self.bot_opponent_bar, 1)
        left_col.addLayout(self._bot_bar_row)

        # 相手持ち駒（盤面幅に合わせて左右マージンで整列）
        self._top_komadai_row = QHBoxLayout()
        self._top_komadai_row.setContentsMargins(0, 0, 0, 0)
        self._top_komadai_row.setSpacing(0)
        self.agent_captured_widget = CapturedPiecesWidget(
            "AI エージェントの持ち駒",
            self.board_column,
        )
        self._top_komadai_row.addWidget(self.agent_captured_widget, 1)
        left_col.addLayout(self._top_komadai_row)

        # レスポンシブ将棋盤（stretch=1 で最大化時も中央へ大きく拡大）
        self.board_widget = ShogiBoardWidget(
            self.board_column,
            promotion_chooser=promotion_chooser,
        )
        self.board_widget.installEventFilter(self)
        left_col.addWidget(self.board_widget, 1)

        # 自分持ち駒（盤面幅に合わせて左右マージンで整列）
        self._bottom_komadai_row = QHBoxLayout()
        self._bottom_komadai_row.setContentsMargins(0, 0, 0, 0)
        self._bottom_komadai_row.setSpacing(0)
        self.human_captured_widget = CapturedPiecesWidget("あなたの持ち駒", self.board_column)
        self._bottom_komadai_row.addWidget(self.human_captured_widget, 1)
        left_col.addLayout(self._bottom_komadai_row)

        # コーチングモード専用：盤面下アクションバー（ヒント・待った・相手の狙い・おまかせ・頻度）
        self.coaching_action_bar = CoachingActionBar(
            initial_frequency=self._support_frequency,
            parent=self.board_column,
        )
        self.coaching_action_bar.setVisible(False)
        left_col.addWidget(self.coaching_action_bar)

        main_layout.addWidget(self.board_column, 58)

        # 右カラム（約 42%）: フルハイト吹き出し対話チャット（棋譜タブなし）
        self.chat_panel = ChatPanel(
            self.game_body,
            mcp_info=mcp_info,
            initial_persona=service.get_persona(),
            asset_loader=self._persona_asset_loader,
        )
        self.chat_panel.setMinimumWidth(300)
        main_layout.addWidget(self.chat_panel, 42)

        game_root.addWidget(self.game_body, 1)

        # 王手カットイン演出オーバーレイ（案 B: 和紙巻物・墨筆一閃型 / クリック完全透過）
        self.check_cutin_overlay = CheckCutInOverlay(
            self.game_view,
            asset_loader=self._persona_asset_loader,
        )

        # 終局リザルトオーバーレイ（game_view の子ウィジェットとして全面追従管理）
        self.game_over_overlay = GameOverOverlay(
            self.game_view,
            asset_loader=self._persona_asset_loader,
        )
        self.game_over_overlay.rematch_requested.connect(self._on_new_game_clicked)
        self.game_over_overlay.dismiss_requested.connect(self._on_overlay_dismissed)
        self.game_over_overlay.home_requested.connect(self.show_home_view)
        self.game_over_overlay.review_game_requested.connect(
            lambda: self.open_review_for_current_game(prompt_setup=True)
        )
        self.game_over_overlay.export_kif_requested.connect(self.open_export_kif_for_current_game)
        self.game_over_overlay.replay_voice_requested.connect(
            self._on_review_voice_replay_requested
        )
        self.game_over_overlay.highlight_preview_requested.connect(
            self._on_highlight_preview_requested
        )
        self.game_over_overlay.rematch_low_support_requested.connect(
            self._on_coaching_rematch_low_support
        )
        self.game_over_overlay.rematch_next_level_requested.connect(
            self._on_coaching_rematch_next_level
        )
        self.preview_return_bar.return_to_review_requested.connect(
            self._on_return_to_review_requested
        )

        # 感想ボイス再生状態同期（文分割先行合成のチャンク間ギャップによるチラつき防止）
        self._voice_controller.synthesis_started.connect(self._on_voice_synthesis_started)
        self._voice_controller.synthesis_finished.connect(self._on_voice_synthesis_finished)
        self._voice_controller.synthesis_failed.connect(self._on_voice_synthesis_failed)
        self._audio_manager.voice_started.connect(self._on_voice_playback_started)
        self._audio_manager.voice_finished.connect(self._on_voice_playback_finished)

        self.view_stack.addWidget(self.game_view)

        # Page 2: 対局履歴一覧画面
        self.history_view = HistoryView(
            confirm_callback=self._confirm,
            parent=self.view_stack,
        )
        self.history_view.back_to_home_requested.connect(self.show_home_view)
        self.history_view.import_kif_requested.connect(self.open_import_kif_dialog)
        self.history_view.review_requested.connect(
            lambda record_id: self.open_review_for_record(
                record_id,
                return_target=ReviewReturnTarget.HISTORY,
                prompt_setup=True,
            )
        )
        self.history_view.export_kif_requested.connect(self.open_export_kif_for_record)
        self.history_view.delete_requested.connect(self._on_history_delete_requested)
        self.view_stack.addWidget(self.history_view)

        # Page 3: 棋譜振り返り・アドバイス画面
        self.review_view = ReviewView(
            review_analyzer=self._review_analyzer,
            review_cache_store=self._review_cache_store,
            owns_analyzer=self._owns_review_analyzer,
            question_sender=self._send_review_question,
            is_agent_connected=self._is_ai_connected,
            initial_persona=service.get_persona(),
            initial_font_size=self.chat_panel.font_size,
            asset_loader=self._persona_asset_loader,
            parent=self.view_stack,
        )
        self.review_view.return_requested.connect(self._on_review_return_requested)
        self.review_view.export_kif_requested.connect(self.open_export_kif_for_review)
        self.review_view.context_changed.connect(self._service.set_review_context)
        self.review_view.persona_icon_clicked.connect(self.open_persona_profile_dialog)
        self.chat_panel.font_size_changed.connect(self.review_view.set_chat_font_size)
        self.review_view.font_size_changed.connect(
            lambda value: self.chat_panel.set_font_size(ChatFontSize.from_value(value))
        )
        self.view_stack.addWidget(self.review_view)

        self.view_stack.setCurrentWidget(self.home_view)

        # コーチング UI コントローラ（状態同期・非ブロッキング操作調停）
        self._coaching_controller = CoachingUiController(
            service=service,
            board_widget=self.board_widget,
            chat_panel=self.chat_panel,
            bot_opponent_bar=self.bot_opponent_bar,
            blunder_banner=self.blunder_banner,
            chance_banner=self.chance_banner,
            coaching_action_bar=self.coaching_action_bar,
            apply_snapshot=self._apply_snapshot,
            show_status=lambda msg, ms: self.statusBar().showMessage(msg, ms),
            play_invalid_se=self._on_invalid_action,
            send_human_chat=self._on_human_chat,
            parent=self,
        )

        # ウィジェット間シグナル配線
        self.human_captured_widget.piece_selected.connect(self._on_hand_piece_selected)
        self.board_widget.selection_cleared.connect(self.human_captured_widget.clear_selection)
        self.board_widget.piece_selected.connect(self._on_board_piece_selected)
        self.board_widget.invalid_action.connect(self._on_invalid_action)
        self.board_widget.move_requested.connect(self._on_human_move)
        self.chat_panel.message_submitted.connect(self._on_human_chat)
        self.chat_panel.quick_question_clicked.connect(
            self._coaching_controller.on_quick_question_clicked
        )
        self.chat_panel.open_mcp_settings_requested.connect(self.open_mcp_connection_dialog)
        self.chat_panel.persona_icon_clicked.connect(self.open_persona_profile_dialog)
        self.chat_panel.latest_expression_changed.connect(self._on_agent_expression_changed)
        self.agent_captured_widget.persona_icon_clicked.connect(self.open_persona_profile_dialog)
        self.blunder_banner.undo_requested.connect(
            self._coaching_controller.on_blunder_undo_clicked
        )
        self.blunder_banner.confirm_requested.connect(
            self._coaching_controller.on_blunder_confirm_clicked
        )
        self.coaching_action_bar.hint_clicked.connect(self._coaching_controller.on_hint_clicked)
        self.coaching_action_bar.undo_clicked.connect(self._coaching_controller.on_undo_clicked)
        self.coaching_action_bar.ask_intent_clicked.connect(
            self._coaching_controller.on_ask_intent_clicked
        )
        self.coaching_action_bar.proxy_move_clicked.connect(
            self._coaching_controller.on_proxy_move_clicked
        )
        self.coaching_action_bar.support_frequency_changed.connect(
            self._on_support_frequency_selected
        )

        # アプリケーションサービス -> メインスレッド Qt シグナルブリッジ
        self._bridge = GameSignalBridge(service, parent=self)
        self._bridge.snapshot_updated.connect(self._apply_snapshot)
        self._bridge.chat_added.connect(self._on_chat_added)
        self._bridge.game_finished.connect(self._on_game_finished)
        self._bridge.persona_changed.connect(self._on_persona_changed)
        self._bridge.strength_level_changed.connect(self._on_strength_level_changed)
        self._bridge.coaching_updated.connect(self._on_coaching_updated)
        self._bridge.blunder_detected.connect(self._on_blunder_detected)
        self._bridge.hint_updated.connect(self._on_hint_updated)
        self._bridge.support_frequency_changed.connect(self._on_support_frequency_changed)
        self._bridge.move_undone.connect(self._on_move_undone)
        self._bridge.review_response_received.connect(self._on_review_response_received)

        # 初期状態を描画し、ホーム画面 BGM・ミュート表示・履歴件数を同期
        self._sync_audio_mute_buttons()
        self.sync_history_state(preserve_view_state=False)
        self._apply_snapshot(initial_snapshot)
        self._audio_manager.play_bgm(BGM_TRACK_HOME, loop=True, fade_ms=0)
        # 初期表示の描画完了後にバックグラウンドで TTS ウォームアップを開始（非ブロッキング）
        QTimer.singleShot(150, self, self._trigger_tts_warmup)

    def _trigger_tts_warmup(self) -> None:
        """ウィンドウ稼働中のみ TTS バックエンドの非ブロッキング事前ロードを起動する."""
        if self._closed_once:
            return
        self._voice_controller.warmup()

    def _init_audio_manager(
        self,
        audio_manager: AudioManager | None,
        audio_settings_store: AudioSettingsStore | None,
    ) -> AudioManager:
        """DI 注入または既定設定ストアから `AudioManager` を初期化する."""
        if audio_manager is not None:
            if audio_settings_store is not None:
                audio_manager.apply_settings(audio_settings_store.load())
            return audio_manager
        initial = (
            audio_settings_store.load() if audio_settings_store is not None else AudioSettings()
        )
        return AudioManager(settings=initial, parent=self)

    @property
    def audio_manager(self) -> AudioManager:
        """利用中の `AudioManager` インスタンスを返す."""
        return self._audio_manager

    @property
    def voice_controller(self) -> VoiceController:
        """利用中の `VoiceController` インスタンスを返す."""
        return self._voice_controller

    @property
    def audio_settings(self) -> AudioSettings:
        """現在適用中の音声・演出設定を返す."""
        return self._audio_settings

    @property
    def active_audio_settings_dialog(self) -> AudioSettingsDialog | None:
        """現在表示中の音声・演出設定ダイアログを返す（未表示時は None）."""
        if self._audio_settings_dialog is not None and self._audio_settings_dialog.isVisible():
            return self._audio_settings_dialog
        return None

    def _is_all_audio_muted(self) -> bool:
        s = self._audio_settings
        return s.bgm_muted and s.se_muted and s.voice_muted

    def _sync_audio_mute_buttons(self) -> None:
        muted = self._is_all_audio_muted()
        self.home_view.set_audio_muted(muted)
        self.game_audio_mute_button.setText("")
        apply_button_icon(
            self.game_audio_mute_button,
            "volume_off" if muted else "volume_on",
            color_token="status-error-text" if muted else "text-primary",
            size_px=16,
        )
        self.game_audio_mute_button.setProperty("muted", "true" if muted else "false")
        tooltip = "音声ミュートを解除" if muted else "音声をミュート"
        self.game_audio_mute_button.setToolTip(tooltip)
        self.game_audio_mute_button.setAccessibleName(tooltip)
        refresh_widget_style(self.game_audio_mute_button)

    def _persist_audio_settings_now(self, settings: AudioSettings) -> None:
        if self._audio_settings_store is None:
            return
        try:
            self._audio_settings_store.save(settings)
        except OSError:
            logger.exception("音声・演出設定の保存に失敗しました。")

    def flush_pending_audio_save(self) -> None:
        """保留中の音声・演出設定保存を即時実行する."""
        self._audio_save_timer.stop()
        if not self._audio_save_pending:
            return
        self._audio_save_pending = False
        self._persist_audio_settings_now(self._audio_settings)

    def _apply_audio_settings(
        self,
        settings: AudioSettings,
        *,
        persist: bool = True,
        debounce_save: bool = False,
    ) -> None:
        """音声・演出設定を即時反映し、必要に応じてストアへ永続化する."""
        normalized = settings.normalized()
        self._audio_settings = normalized
        self._audio_manager.apply_settings(normalized)
        if not normalized.cutin_enabled:
            self.check_cutin_overlay.dismiss()
        self._sync_audio_mute_buttons()
        if self._audio_settings_dialog is not None:
            self._audio_settings_dialog.update_settings(normalized)
        if not persist or self._audio_settings_store is None:
            return
        if debounce_save:
            self._audio_save_pending = True
            self._audio_save_timer.start()
        else:
            self._audio_save_timer.stop()
            self._audio_save_pending = False
            self._persist_audio_settings_now(normalized)

    def _on_audio_settings_changed(self, settings: object) -> None:
        if not isinstance(settings, AudioSettings):
            return
        prev = self._audio_settings
        self._pre_mute_flags = None
        # スライダードラッグ中は連続的なディスク書き込みを抑えるため保存のみデバウンスする
        volume_only_change = (
            settings.bgm_muted == prev.bgm_muted
            and settings.se_muted == prev.se_muted
            and settings.voice_muted == prev.voice_muted
            and settings.tts_enabled == prev.tts_enabled
            and settings.cutin_enabled == prev.cutin_enabled
        )
        self._apply_audio_settings(settings, persist=True, debounce_save=volume_only_change)

    def toggle_quick_mute(self) -> None:
        """全チャンネル（BGM / SE / ボイス）のミュートを一括トグルし永続化する."""
        s = self._audio_settings
        if self._is_all_audio_muted():
            bgm_m, se_m, voice_m = self._pre_mute_flags or (False, False, False)
            self._pre_mute_flags = None
            updated = AudioSettings(
                bgm_volume=s.bgm_volume,
                se_volume=s.se_volume,
                voice_volume=s.voice_volume,
                bgm_muted=bgm_m,
                se_muted=se_m,
                voice_muted=voice_m,
                tts_enabled=s.tts_enabled,
                cutin_enabled=s.cutin_enabled,
            )
        else:
            self._pre_mute_flags = (s.bgm_muted, s.se_muted, s.voice_muted)
            updated = AudioSettings(
                bgm_volume=s.bgm_volume,
                se_volume=s.se_volume,
                voice_volume=s.voice_volume,
                bgm_muted=True,
                se_muted=True,
                voice_muted=True,
                tts_enabled=s.tts_enabled,
                cutin_enabled=s.cutin_enabled,
            )
        self._apply_audio_settings(updated, persist=True)

    def open_audio_settings_dialog(self) -> AudioSettingsDialog:
        """音声・演出設定モーダルを開く（既に表示中なら前面化・再同期）."""
        if self._audio_settings_dialog is None:
            self._audio_settings_dialog = AudioSettingsDialog(
                self._audio_settings,
                parent=self,
            )
            self._audio_settings_dialog.settings_changed.connect(self._on_audio_settings_changed)
            self._audio_settings_dialog.save_flush_requested.connect(self.flush_pending_audio_save)
            self._audio_settings_dialog.finished.connect(
                lambda _result: self.flush_pending_audio_save()
            )
        dialog = self._audio_settings_dialog
        dialog.update_settings(self._audio_settings)
        if not dialog.isVisible():
            dialog.open()
        dialog.raise_()
        dialog.activateWindow()
        return dialog

    def _resolve_scene_bgm(self, snapshot: GameSnapshot | None = None) -> tuple[str, bool]:
        """現在の画面・対局状態から再生すべき `(track_id, loop)` を決定する (CN-AUD-001)."""
        if self.is_review_view_active:
            return (BGM_TRACK_REVIEW, True)
        if self.is_home_view_active or self.is_history_view_active:
            return (BGM_TRACK_HOME, True)
        snap = snapshot if snapshot is not None else self._current_snapshot
        if snap is None:
            return (BGM_TRACK_MATCH_NORMAL, True)
        if snap.is_finished and snap.result is not None:
            if snap.result.winner is snap.human_turn:
                return (BGM_TRACK_RESULT_WIN, False)
            return (BGM_TRACK_RESULT_LOSE, False)
        if len(snap.move_history) >= CLIMAX_MOVE_THRESHOLD or is_in_check(
            snap.position.board, snap.position.turn
        ):
            return (BGM_TRACK_MATCH_CLIMAX, True)
        if snap.is_coaching_mode:
            return (BGM_TRACK_MATCH_COACHING, True)
        return (BGM_TRACK_MATCH_NORMAL, True)

    def _update_bgm_for_current_state(
        self,
        *,
        snapshot: GameSnapshot | None = None,
        fade_ms: int = _BGM_FADE_MS,
    ) -> None:
        track_id, loop = self._resolve_scene_bgm(snapshot)
        self._audio_manager.play_bgm(track_id, loop=loop, fade_ms=fade_ms)

    def _play_game_over_audio_once(self, snapshot: GameSnapshot) -> None:
        if self._game_over_se_played_game_id == snapshot.game_id:
            return
        self._game_over_se_played_game_id = snapshot.game_id
        self._audio_manager.play_se(SE_GAME_OVER)

    def _on_board_piece_selected(self) -> None:
        self._audio_manager.play_se(SE_SELECT)

    def _on_hand_piece_selected(self, piece_type: object) -> None:
        if piece_type is not None and not isinstance(piece_type, PieceType):
            return
        self.board_widget.select_drop_piece(piece_type)
        if piece_type is not None:
            self._audio_manager.play_se(SE_SELECT)

    def _on_invalid_action(self) -> None:
        self._audio_manager.play_se(SE_INVALID)

    def _play_chat_receive_se(self) -> None:
        if not self._audio_manager.is_voice_playing:
            self._audio_manager.play_se(SE_CHAT_RECEIVE)

    def _is_ai_connected(self) -> bool:
        """内蔵 MCP サーバが稼働中かつ AI エージェントが接続済みであれば True を返す."""
        return (
            self._mcp_info is not None and self._mcp_info.running and self._mcp_info.agent_connected
        )

    def _clear_pending_review_voice(self) -> None:
        if self._review_voice_delay_timer.isActive():
            self._review_voice_delay_timer.stop()
        self._pending_review_voice_text = ""
        self._pending_review_voice_persona = None
        self._pending_review_voice_game_id = None

    def _stop_review_timers(self) -> None:
        if self._review_fallback_timer.isActive():
            self._review_fallback_timer.stop()
        self._clear_pending_review_voice()

    def _has_pending_voice_chunks(self) -> bool:
        raw = self._voice_controller.has_pending_chunks
        return isinstance(raw, bool) and raw

    def _maybe_finish_review_voice(self) -> None:
        if (
            not self._review_voice_synthesizing
            and not self._audio_manager.is_voice_playing
            and not self._has_pending_voice_chunks()
        ):
            self._active_review_voice_gen = 0
            self.game_over_overlay.set_voice_playing(False)

    def _reset_post_game_review_state(self) -> None:
        self._stop_review_timers()
        self._review_wait_game_id = None
        self._review_timed_out_game_id = None
        self._review_resolved_game_id = None
        self._handled_post_game_chat_message = None
        self._active_review_voice_gen = 0
        self._review_voice_synthesizing = False
        self.game_over_overlay.set_voice_playing(False)

    def _cancel_review_voice(self) -> None:
        self._clear_pending_review_voice()
        self._active_review_voice_gen = 0
        self._review_voice_synthesizing = False
        self._voice_controller.cancel()
        self.game_over_overlay.set_voice_playing(False)

    def _speak_review_voice(self, text: str, persona: AgentPersona) -> int:
        cleaned = text.strip()
        if not cleaned or self._closed_once:
            return 0
        gen = self._voice_controller.speak(
            cleaned,
            voice_id=persona.voice_id,
            speed=persona.voice_speed,
        )
        resolved_gen = gen if isinstance(gen, int) and not isinstance(gen, bool) else 0
        if resolved_gen > 0:
            self._active_review_voice_gen = resolved_gen
            self._review_voice_synthesizing = True
            self.game_over_overlay.set_voice_playing(True)
        else:
            self._active_review_voice_gen = 0
            self._review_voice_synthesizing = False
            self.game_over_overlay.set_voice_playing(False)
        return resolved_gen

    def _schedule_review_voice(
        self,
        game_id: int,
        text: str,
        persona: AgentPersona,
    ) -> None:
        cleaned = text.strip()
        if not cleaned or self._closed_once or not self.is_game_view_active:
            return
        self._pending_review_voice_game_id = game_id
        self._pending_review_voice_text = cleaned
        self._pending_review_voice_persona = persona
        self._review_voice_delay_timer.start()

    def _on_review_voice_delay_timeout(self) -> None:
        text = self._pending_review_voice_text
        persona = self._pending_review_voice_persona
        game_id = self._pending_review_voice_game_id
        self._pending_review_voice_text = ""
        self._pending_review_voice_persona = None
        self._pending_review_voice_game_id = None
        if (
            self._closed_once
            or not self.is_game_view_active
            or game_id is None
            or self._current_game_id != game_id
            or not text
            or persona is None
        ):
            return
        self._speak_review_voice(text, persona)

    def _is_review_voice_active(self) -> bool:
        return (
            self._review_voice_synthesizing
            or self._audio_manager.is_voice_playing
            or self._has_pending_voice_chunks()
        )

    def _present_game_over_overlay(self, snapshot: GameSnapshot) -> None:
        """終局時に MCP 接続状態に応じたハイブリッド感想オーバーレイを表示する."""
        if snapshot.result is None or self._overlay_shown_game_id == snapshot.game_id:
            return
        self._overlay_shown_game_id = snapshot.game_id
        self._reset_post_game_review_state()
        self._voice_controller.cancel()

        persona = snapshot.agent_persona
        move_count = len(snapshot.move_history)
        coaching_stats: CoachingStats | None = None
        review_highlights: tuple[CoachingHighlightPoint, ...] = ()
        if snapshot.is_coaching_mode:
            cs = snapshot.coaching_state
            coaching_stats = cs.coaching_stats if cs is not None else CoachingStats()
            review_highlights = cs.review_highlights if cs is not None else ()

        if self._is_ai_connected():
            self._review_wait_game_id = snapshot.game_id
            self.game_over_overlay.set_review_waiting()
            self.game_over_overlay.show_result(
                snapshot.result,
                human_turn=snapshot.human_turn,
                move_count=move_count,
                persona=persona,
                game_mode=snapshot.game_mode,
                bot_strength_level=snapshot.strength_level,
                coaching_stats=coaching_stats,
                review_highlights=review_highlights,
            )
            self._review_fallback_timer.start()
        else:
            fallback_text = get_post_game_fallback_comment(
                persona,
                snapshot.result,
                human_turn=snapshot.human_turn,
                game_mode=snapshot.game_mode,
            )
            self._review_resolved_game_id = snapshot.game_id
            self.game_over_overlay.set_review_text(fallback_text)
            self.game_over_overlay.show_result(
                snapshot.result,
                human_turn=snapshot.human_turn,
                move_count=move_count,
                persona=persona,
                game_mode=snapshot.game_mode,
                bot_strength_level=snapshot.strength_level,
                coaching_stats=coaching_stats,
                review_highlights=review_highlights,
            )
            if self.is_game_view_active:
                self._schedule_review_voice(snapshot.game_id, fallback_text, persona)

    def _on_review_fallback_timeout(self) -> None:
        """AI 感想の待機タイムアウト時に定型感想へフォールバックする."""
        wait_game_id = self._review_wait_game_id
        self._review_wait_game_id = None
        snap = self._current_snapshot
        if (
            self._closed_once
            or wait_game_id is None
            or snap is None
            or snap.game_id != wait_game_id
            or not snap.is_finished
            or snap.result is None
        ):
            return
        self._review_timed_out_game_id = wait_game_id
        fallback_text = get_post_game_fallback_comment(
            snap.agent_persona,
            snap.result,
            human_turn=snap.human_turn,
            game_mode=snap.game_mode,
        )
        self.game_over_overlay.set_review_text(fallback_text)
        if self.is_game_view_active:
            self._schedule_review_voice(wait_game_id, fallback_text, snap.agent_persona)

    def _handle_post_game_agent_message(self, message: ChatMessage) -> None:
        """終局後の AI メッセージ到着時のオーバーレイ差し替え・二重再生防止を行う.

        遅延感想ポリシー:
        - 待機中に到着した場合: タイマーを停止し本文を差し替え、1 回だけ読み上げる。
        - タイムアウト後に遅れて到着した場合: チャット履歴には通常どおり記録しつつ、
          定型感想の読み上げ・遅延タイマーが進行中でなければオーバーレイ本文のみ差し替える
          （定型感想の音声を割り込み停止しない）。
        - 「閉じる」済み（オーバーレイ非表示）の場合: 勝手に再表示しない。
        """
        snap = self._current_snapshot
        if snap is None or not snap.is_finished:
            return
        if self._handled_post_game_chat_message == message:
            return
        self._handled_post_game_chat_message = message

        game_id = snap.game_id
        if self._review_wait_game_id == game_id:
            if self._review_fallback_timer.isActive():
                self._review_fallback_timer.stop()
            self._review_wait_game_id = None
            self._review_resolved_game_id = game_id
            self.game_over_overlay.set_review_text(message.text)
            if self.is_game_view_active:
                self._play_chat_receive_se()
                self._speak_review_voice(message.text, snap.agent_persona)
            return

        if self._review_timed_out_game_id == game_id:
            if not self._is_review_voice_active() and not self._review_voice_delay_timer.isActive():
                self.game_over_overlay.set_review_text(message.text)
            return

        # 既に定型感想または別 AI 感想で確定済みの場合は遅延定型読み上げを止めて1回のみ再生
        if self.is_game_view_active:
            self._clear_pending_review_voice()
            self._play_chat_receive_se()
            self._speak_review_voice(message.text, snap.agent_persona)

    def _on_review_voice_replay_requested(self) -> None:
        """オーバーレイ「読み上げ」ボタン押下で現在感想を再生／停止する."""
        text = self.game_over_overlay.current_review_text
        if not text:
            return
        if self.game_over_overlay.is_voice_playing:
            self._cancel_review_voice()
            return
        self._clear_pending_review_voice()
        persona = (
            self._current_snapshot.agent_persona
            if self._current_snapshot is not None
            else self._service.get_persona()
        )
        self._speak_review_voice(text, persona)

    def _on_voice_synthesis_started(self, generation: int) -> None:
        if generation > 0 and generation == self._active_review_voice_gen:
            self._review_voice_synthesizing = True
            self.game_over_overlay.set_voice_playing(True)

    def _on_voice_synthesis_finished(self, generation: int) -> None:
        if generation != self._active_review_voice_gen:
            return
        self._review_voice_synthesizing = False
        self._maybe_finish_review_voice()

    def _on_voice_synthesis_failed(self, generation: int, _error: str) -> None:
        if generation != self._active_review_voice_gen:
            return
        self._review_voice_synthesizing = False
        self._maybe_finish_review_voice()

    def _on_voice_playback_started(self) -> None:
        if self._active_review_voice_gen > 0:
            self.game_over_overlay.set_voice_playing(True)

    def _on_voice_playback_finished(self) -> None:
        if self._active_review_voice_gen <= 0:
            return
        self._maybe_finish_review_voice()

    def _on_agent_chat_received(self, message: ChatMessage) -> None:
        """AI チャット受信時に着信効果音とキャラボイス合成をトリガーする."""
        if message.sender is not Participant.AGENT:
            return
        if self._current_snapshot is not None and self._current_snapshot.is_finished:
            self._handle_post_game_agent_message(message)
            return
        if not self.is_game_view_active:
            return
        self._play_chat_receive_se()
        persona = self._service.get_persona()
        self._voice_controller.speak(
            message.text,
            voice_id=persona.voice_id,
            speed=persona.voice_speed,
        )

    def _on_voice_preview_requested(self, voice_id: str, speed: float) -> None:
        """声色・話速の試し聴き要求を `VoiceController` へ転送する."""
        self._voice_controller.preview(
            _VOICE_PREVIEW_TEXT,
            voice_id=voice_id,
            speed=speed,
        )

    def _on_check_detected(self, snapshot: GameSnapshot) -> None:
        """王手発生時に効果音再生と 0ms 同期して王手カットイン演出を表示する.

        終局（詰み等）時・ホーム画面滞在時・`cutin_enabled=False` 時は演出を抑止し、
        外部リスナー向けには `self.check_detected` シグナルを発行する。
        """
        if (
            self._audio_settings.cutin_enabled
            and not snapshot.is_finished
            and self.is_game_view_active
        ):
            attacker_is_human = snapshot.position.turn.opponent is snapshot.human_turn
            self.check_cutin_overlay.show_check(
                snapshot.agent_persona,
                attacker_is_human=attacker_is_human,
            )
        self.check_detected.emit(snapshot)

    def _play_move_sound_for_transition(
        self,
        prev: GameSnapshot | None,
        current: GameSnapshot,
        *,
        game_changed: bool,
    ) -> None:
        """スナップショット遷移から着手系・王手効果音を決定して再生する (CN-AUD-002)."""
        if game_changed or prev is None or current.last_move is None:
            return
        if len(current.move_history) <= len(prev.move_history):
            return
        if current.is_finished:
            # 終局手（詰み等）は終局 SE を優先し音の重複を防ぐ
            return

        last_move = current.last_move
        if is_in_check(current.position.board, current.position.turn):
            self._audio_manager.play_se(SE_CHECK)
            self._on_check_detected(current)
            return
        if last_move.promote:
            self._audio_manager.play_se(SE_PROMOTE)
            return
        is_capture = (
            len(current.move_history) == len(prev.move_history) + 1
            and last_move.from_square is not None
            and prev.position.board.get(last_move.to_square) is not None
        )
        if last_move.drop_piece is not None or is_capture:
            self._audio_manager.play_se(SE_MOVE_CAPTURE)
            return
        self._audio_manager.play_se(SE_MOVE_NORMAL)

    @staticmethod
    def _build_initial_persona_settings(
        service: GameApplicationService,
        persona_store: PersonaSettingsStore | None,
    ) -> PersonaSettings:
        """永続化ストアと `GameApplicationService` の初期キャラクターを整合して読み込む."""
        stored = persona_store.load() if persona_store is not None else PersonaSettings()
        active = service.get_persona()
        if persona_store is not None and stored.resolve_active_persona() == active:
            return stored
        if active.persona_id == PERSONA_ID_CUSTOM:
            custom = CustomPersonaConfig(
                display_name=active.display_name,
                profile_text=active.profile_text,
                standing_image_path=active.standing_image_path or stored.custom.standing_image_path,
                avatar_image_path=active.avatar_image_path or stored.custom.avatar_image_path,
                crop=stored.custom.crop,
            )
            return PersonaSettings(selected_persona_id=PERSONA_ID_CUSTOM, custom=custom)
        if active.persona_id in ALL_PERSONA_IDS:
            return PersonaSettings(selected_persona_id=active.persona_id, custom=stored.custom)
        return stored

    @property
    def persona_settings(self) -> PersonaSettings:
        """現在適用中のキャラクター設定を返す."""
        return self._persona_settings

    @property
    def strength_level(self) -> StrengthLevel:
        """現在適用中の AI 強さレベル（梅・竹・松）を返す."""
        return self._strength_level

    @property
    def support_frequency(self) -> SupportFrequency:
        """現在適用中のコーチングサポート頻度（控えめ／標準／手厚い）を返す."""
        return self._support_frequency

    def _sync_support_frequency_widgets(self, frequency: SupportFrequency) -> None:
        """HOME・対局アクションバー・チャットパネルのサポート頻度表示を同期する."""
        self._support_frequency = frequency
        if self.home_view.selected_support_frequency is not frequency:
            self.home_view.set_support_frequency(frequency, emit=False)
        if self.coaching_action_bar.frequency_selector.support_frequency is not frequency:
            self.coaching_action_bar.frequency_selector.set_support_frequency(frequency, emit=False)
        self.chat_panel.set_support_frequency(frequency)

    def _on_support_frequency_selected(self, frequency: object) -> None:
        """UI 操作によるサポート頻度変更を非破壊でサービスへ反映・永続化する (CN-COACH-006)."""
        if not isinstance(frequency, SupportFrequency):
            return
        self._sync_support_frequency_widgets(frequency)
        if self._service.get_support_frequency() is not frequency:
            snapshot = self._service.set_support_frequency(frequency)
            self._apply_snapshot(snapshot)
        self.statusBar().showMessage(
            f"サポート頻度を「{frequency.display_ja}」に設定しました。",
            4000,
        )

    def _on_support_frequency_changed(self, frequency: object) -> None:
        """`GameSignalBridge.support_frequency_changed` 受信時に頻度表示を同期する."""
        if not isinstance(frequency, SupportFrequency):
            return
        if frequency is not self._service.get_support_frequency():
            return
        self._sync_support_frequency_widgets(frequency)

    def _sync_captured_widgets_for_snapshot(self, snapshot: GameSnapshot) -> None:
        """上下の持ち駒表示を現在局面（プレビュー中はプレビュー局面）へ同期する."""
        display_pos = self.board_widget.preview_position or snapshot.position
        self.agent_captured_widget.update_captured(
            display_pos.captured_for(snapshot.agent_turn),
            interactive=False,
        )
        cs = snapshot.coaching_state
        coaching_blocked = cs is not None and (
            cs.has_pending_blunder or cs.bot_thinking or cs.analyzing_move
        )
        human_can_act = (
            (not snapshot.is_finished)
            and (not self.board_widget.is_preview_mode)
            and (not coaching_blocked)
            and (snapshot.current_participant is Participant.HUMAN)
        )
        self.human_captured_widget.update_captured(
            display_pos.captured_for(snapshot.human_turn),
            interactive=human_can_act,
        )

    def set_board_preview_position(self, position: Position | None) -> None:
        """振り返り用の読み取り専用局面プレビュー表示を切り替える (CN-COACH-INV-007).

        プレビュー中は将棋盤・上下持ち駒をプレビュー局面へ同期しつつ、
        盤面・持ち駒・コーチング操作バーからの着手入力を完全にガードする。
        """
        if position is None:
            self._preview_move_index = None
            self.preview_return_bar.clear_preview()
        self.board_widget.set_preview_position(position)
        snap = self._current_snapshot
        if snap is not None:
            self._sync_captured_widgets_for_snapshot(snap)
            self._coaching_controller.refresh_action_bar(snap)

    def _on_overlay_dismissed(self) -> None:
        """終局オーバーレイを閉じて対局画面へ戻る際にプレビュー状態を確実に解除する."""
        self.set_board_preview_position(None)

    def _on_highlight_preview_requested(self, move_index: int) -> None:
        """終局 3 局面振り返りカード選択時に対象手数の局面を読み取り専用プレビュー表示する."""
        snap = self._current_snapshot
        if snap is None or not snap.is_finished:
            return
        if move_index < 0 or move_index > len(snap.move_history):
            self.statusBar().showMessage(
                f"指定された手数（{move_index}手目）はプレビューできません。",
                4000,
            )
            return
        try:
            preview_pos = reconstruct_position_at(snap.move_history, move_index)
        except ValueError as exc:
            self.statusBar().showMessage(str(exc), 4000)
            return

        matched_highlight: CoachingHighlightPoint | None = None
        highlights_pool = self.game_over_overlay.current_highlights
        if not highlights_pool and snap.coaching_state is not None:
            highlights_pool = snap.coaching_state.review_highlights
        for point in highlights_pool:
            if point.move_index == move_index:
                matched_highlight = point
                break

        self.game_over_overlay.hide_for_preview()
        self._preview_move_index = move_index
        self.set_board_preview_position(preview_pos)
        self.preview_return_bar.show_preview(move_index, matched_highlight)
        self.statusBar().showMessage(
            f"振り返りプレビュー中（{move_index}手目・読み取り専用）",
            5000,
        )

    def _on_return_to_review_requested(self) -> None:
        """プレビュー復帰バーから終局 3 局面振り返りオーバーレイへ戻る."""
        self.set_board_preview_position(None)
        if self._current_snapshot is not None and self._current_snapshot.is_finished:
            self.game_over_overlay.reopen_from_preview()

    def _on_coaching_rematch_low_support(self) -> None:
        """コーチング終局オーバーレイから同 BOT 強さ・サポート頻度「控えめ」で再戦する."""
        snap = self._current_snapshot
        current_strength = snap.strength_level if snap is not None else self._strength_level
        current_turn = snap.human_turn if snap is not None else self.home_view.selected_turn
        self.start_coaching_rematch(
            support_frequency=SupportFrequency.LOW,
            strength_level=current_strength,
            human_turn=current_turn,
        )

    def _on_coaching_rematch_next_level(self) -> None:
        """コーチング終局オーバーレイから次段階の BOT 強さで再戦する（梅→竹→松→松）."""
        snap = self._current_snapshot
        current_strength = snap.strength_level if snap is not None else self._strength_level
        current_turn = snap.human_turn if snap is not None else self.home_view.selected_turn
        next_level = next_bot_strength_level(current_strength)
        self.start_coaching_rematch(
            support_frequency=self._support_frequency,
            strength_level=next_level,
            human_turn=current_turn,
        )

    def start_coaching_rematch(
        self,
        *,
        support_frequency: SupportFrequency | None = None,
        strength_level: StrengthLevel | None = None,
        human_turn: Turn | None = None,
    ) -> GameSnapshot | None:
        """コーチングモードで指定条件（頻度・BOT 強さ・手番）の新規対局を即時開始する."""
        resolved_turn = (
            human_turn
            if human_turn is not None
            else (
                self._current_snapshot.human_turn
                if self._current_snapshot is not None
                else self.home_view.selected_turn
            )
        )
        resolved_freq = (
            support_frequency if support_frequency is not None else self._support_frequency
        )
        resolved_strength = strength_level if strength_level is not None else self._strength_level
        self.set_board_preview_position(None)
        if resolved_strength is not self._strength_level:
            self._on_strength_level_selected(resolved_strength)
        if resolved_freq is not self._support_frequency:
            self._sync_support_frequency_widgets(resolved_freq)
        self.home_view.set_selected_game_mode(GameMode.COACHING, emit=False)
        try:
            snapshot = self._service.start_new_game(
                human_turn=resolved_turn,
                force=True,
                game_mode=GameMode.COACHING,
                support_frequency=resolved_freq,
                strength_level=resolved_strength,
            )
            self._game_session_started = True
            if self.home_view.selected_turn is not resolved_turn:
                self.home_view.set_selected_turn(resolved_turn)
            self._sync_home_last_start_config(snapshot)
            self._apply_snapshot(snapshot)
            self.show_game_view()
            self._audio_manager.play_se(SE_GAME_START)
            self.statusBar().showMessage(
                f"コーチング対局を開始しました（相手: {resolved_strength.short_ja} BOT / "
                f"頻度: {resolved_freq.display_ja}）。",
                5000,
            )
            return snapshot
        except ShogiError as exc:
            self.statusBar().showMessage(str(exc), 5000)
            return None

    def _sync_strength_widgets(self, level: StrengthLevel) -> None:
        """ホーム画面と対局画面ヘッダーの強さセレクタを最新値へ同期する."""
        self._strength_level = level
        if self.home_view.strength_level is not level:
            self.home_view.set_strength_level(level)
        if self.game_strength_selector.strength_level is not level:
            self.game_strength_selector.set_strength_level(level, emit=False)

    def _on_strength_level_selected(self, level: object) -> None:
        """UI 操作による強さ変更を永続化ストアとサービスへ非破壊反映する (CN-PLAY-008)."""
        if not isinstance(level, StrengthLevel):
            return
        self._sync_strength_widgets(level)
        if self._engine_store is not None:
            try:
                self._engine_store.save(EngineSettings(strength_level=level))
            except OSError:
                logger.exception("エンジン強さ設定の保存に失敗しました。")
        if self._service.get_strength_level() is not level:
            self._service.set_strength_level(level)
        self.statusBar().showMessage(f"AI の強さを「{level.label_ja}」に設定しました。", 4000)

    def _on_strength_level_changed(self, level: object) -> None:
        """`GameSignalBridge.strength_level_changed` 受信時に各画面の強さ表示を同期する."""
        if not isinstance(level, StrengthLevel):
            return
        if level is not self._service.get_strength_level():
            return
        self._sync_strength_widgets(level)

    @property
    def active_persona_profile_dialog(self) -> PersonaProfileDialog | None:
        """現在表示中のキャラクタープロフィールモーダルを返す（未表示時は None）."""
        if self._persona_profile_dialog is not None and self._persona_profile_dialog.isVisible():
            return self._persona_profile_dialog
        return None

    def open_persona_profile_dialog(self, persona: object = None) -> PersonaProfileDialog:
        """閲覧専用キャラクタープロフィールモーダルを開く（非ブロッキングウィンドウモーダル）."""
        resolved = persona if isinstance(persona, AgentPersona) else self._service.get_persona()
        if self._persona_profile_dialog is None:
            self._persona_profile_dialog = PersonaProfileDialog(
                resolved,
                asset_loader=self._persona_asset_loader,
                parent=self,
            )
        dialog = self._persona_profile_dialog
        dialog.update_persona(resolved)
        if not dialog.isVisible():
            dialog.open()
        dialog.raise_()
        dialog.activateWindow()
        return dialog

    def _sync_persona_widgets(
        self,
        persona: AgentPersona,
        *,
        agent_turn: Turn | None = None,
        game_mode: GameMode | None = None,
        strength_level: StrengthLevel | None = None,
        force: bool = False,
    ) -> None:
        """キャラクター・手番・対局モードに変化があるときのみ対局画面ウィジェットを同期する."""
        resolved_turn = (
            agent_turn
            if agent_turn is not None
            else (
                self._current_snapshot.agent_turn
                if self._current_snapshot is not None
                else Turn.GOTE
            )
        )
        resolved_mode = (
            game_mode
            if game_mode is not None
            else (
                self._current_snapshot.game_mode
                if self._current_snapshot is not None
                else DEFAULT_GAME_MODE
            )
        )
        resolved_strength = (
            strength_level
            if strength_level is not None
            else (
                self._current_snapshot.strength_level
                if self._current_snapshot is not None
                else self._strength_level
            )
        )
        persona_changed = force or (persona != self._last_synced_persona)
        turn_changed = force or (resolved_turn != self._last_synced_agent_turn)
        mode_changed = force or (resolved_mode != self._last_synced_game_mode)
        bot_strength_changed = force or (
            resolved_mode is GameMode.COACHING
            and resolved_strength != self._last_synced_bot_strength
        )
        if not (persona_changed or turn_changed or mode_changed or bot_strength_changed):
            return

        if persona_changed:
            self.chat_panel.set_persona(persona)
            self.review_view.set_persona(persona)
            if (
                not self.is_review_view_active
                and self._persona_profile_dialog is not None
                and self._persona_profile_dialog.isVisible()
            ):
                self._persona_profile_dialog.update_persona(persona)

        if resolved_mode is GameMode.COACHING:
            # コーチングモードでは上部駒台は相手 BOT 表示とし、コーチアイコンはチャット側へ集約する
            self.agent_captured_widget.set_persona_avatar(None)
            bot_title = (
                f"相手: {resolved_strength.short_ja} BOT（{resolved_turn.display_ja}）の持ち駒"
            )
            self.agent_captured_widget.set_title(bot_title)
            self.agent_captured_widget.setToolTip(bot_title)
        else:
            if persona_changed or mode_changed:
                self._sync_agent_captured_avatar(persona, self.chat_panel.latest_agent_expression)
            if persona_changed or turn_changed or mode_changed:
                short_name = (
                    persona.display_name
                    if len(persona.display_name) <= 12
                    else f"{persona.display_name[:11]}…"
                )
                self.agent_captured_widget.set_title(
                    f"{short_name}（{resolved_turn.display_ja}）の持ち駒"
                )
                self.agent_captured_widget.setToolTip(
                    f"{persona.display_name}（{resolved_turn.display_ja}）の持ち駒"
                )

        self._last_synced_persona = persona
        self._last_synced_agent_turn = resolved_turn
        self._last_synced_game_mode = resolved_mode
        self._last_synced_bot_strength = resolved_strength

    def _sync_agent_captured_avatar(
        self,
        persona: AgentPersona,
        expression: PersonaExpression,
    ) -> None:
        """相手駒台ミニアイコン（20px・顔寄りズーム＋枠色のみ）を最新 AI 表情へ同期する."""
        self.agent_captured_widget.set_persona_avatar(
            self._persona_asset_loader.load_avatar_pixmap(
                persona,
                diameter=20,
                expression=expression,
                face_zoom=True,
                expression_ring=False,
                show_expression_badge=False,
            ),
            tooltip=f"{persona.display_name} のプロフィールを表示",
            expression=expression.value,
        )

    def _on_agent_expression_changed(self, expression_value: str) -> None:
        """チャット最新 AI 表情の変化を相手駒台ミニアイコンへ同期する."""
        if self._last_synced_game_mode is GameMode.COACHING:
            return
        persona = self._last_synced_persona or self._service.get_persona()
        resolved = normalize_expression(expression_value) or PersonaExpression.NORMAL
        self._sync_agent_captured_avatar(persona, resolved)

    def _on_persona_settings_changed(
        self,
        settings: object,
        *,
        force_refresh: bool = False,
    ) -> None:
        """ホーム画面・新規対局ダイアログでのキャラクター変更をサービスとストアへ反映する."""
        if not isinstance(settings, PersonaSettings):
            return
        self._persona_settings = settings
        if force_refresh:
            self._persona_asset_loader.clear_cache()
        if self._persona_store is not None:
            try:
                self._persona_store.save(settings)
            except OSError:
                logger.exception("キャラクター設定の保存に失敗しました。")
        persona = settings.resolve_active_persona()
        if force_refresh or self._service.get_persona() != persona:
            self._service.set_persona(persona)
        if force_refresh or self.home_view.persona_settings != settings:
            self.home_view.set_persona_settings(settings)
        # 同一パス画像の上書き差し替え・再トリミング時もチャット／駒台アイコンを確実に再描画する
        self._sync_persona_widgets(persona, force=True)

    def _on_persona_changed(self, persona: object) -> None:
        """`GameSignalBridge.persona_changed` 受信時にホーム画面・対局画面の表示を同期する."""
        if not isinstance(persona, AgentPersona):
            return
        # 古い遅延イベントを無視する
        if persona != self._service.get_persona():
            return
        self._sync_persona_widgets(persona)
        # ローカル編集中テキストの自己エコーバックによる入力欄上書きを防止する
        if self._persona_settings.resolve_active_persona() == persona:
            return
        updated_custom = self._persona_settings.custom
        if persona.persona_id == PERSONA_ID_CUSTOM:
            updated_custom = CustomPersonaConfig(
                display_name=persona.display_name,
                profile_text=persona.profile_text,
                standing_image_path=persona.standing_image_path,
                avatar_image_path=persona.avatar_image_path,
                crop=self._persona_settings.custom.crop,
            )
        synced = PersonaSettings(
            selected_persona_id=persona.persona_id,
            custom=updated_custom,
        )
        self._persona_settings = synced
        if self.home_view.persona_settings != synced:
            self.home_view.set_persona_settings(synced)

    @property
    def is_home_view_active(self) -> bool:
        """現在ホーム画面を表示中であれば True を返す."""
        return self.view_stack.currentWidget() is self.home_view

    @property
    def is_game_view_active(self) -> bool:
        """現在対局画面を表示中であれば True を返す."""
        return self.view_stack.currentWidget() is self.game_view

    @property
    def is_history_view_active(self) -> bool:
        """現在対局履歴一覧画面を表示中であれば True を返す."""
        return self.view_stack.currentWidget() is self.history_view

    @property
    def is_review_view_active(self) -> bool:
        """現在棋譜振り返り画面を表示中であれば True を返す."""
        return self.view_stack.currentWidget() is self.review_view

    @property
    def mcp_connection_info(self) -> McpConnectionInfo | None:
        """現在保持している最新の MCP 接続情報を返す."""
        return self._mcp_info

    @property
    def active_mcp_dialog(self) -> McpConnectionDialog | None:
        """現在表示中の MCP 接続設定モーダルを返す（未表示時は None）."""
        if self._mcp_dialog is not None and self._mcp_dialog.isVisible():
            return self._mcp_dialog
        return None

    def _leave_review_view_if_active(self) -> None:
        """振り返り画面から離脱する際に解析中断・タイマー停止・モード解除を確実に実行する."""
        self.review_view.stop_auto_play()
        self.review_view.cancel_analysis()
        self.review_view.unlock_advisor()
        self._service.set_review_advisor_persona(None)
        if self._service.is_review_mode_active():
            self._service.exit_review_mode()

    def sync_history_state(self, *, preserve_view_state: bool = True) -> None:
        """対局履歴ストアの最新状態をホーム画面案 A と履歴一覧画面へ同期する."""
        entries = self._service.list_history_entries()
        latest_summary: LatestMatchSummary | None = None
        if entries:
            latest = entries[0]
            latest_summary = LatestMatchSummary(
                summary_text=format_latest_match_summary_text(latest),
                is_external_kif=(latest.source is MatchHistorySource.KIF_IMPORT),
                match_id=latest.record_id,
            )
        self.home_view.set_history_state(
            history_count=len(entries),
            latest_match=latest_summary,
        )
        self.history_view.set_entries(entries, preserve_state=preserve_view_state)

    def show_home_view(self) -> None:
        """ホーム画面へ切り替える（進行中対局の状態は破棄しない）."""
        self._leave_review_view_if_active()
        self.set_board_preview_position(None)
        self.check_cutin_overlay.dismiss()
        if (
            self._review_wait_game_id is not None
            and self._current_snapshot is not None
            and self._current_snapshot.game_id == self._review_wait_game_id
            and self._current_snapshot.result is not None
        ):
            fallback_text = get_post_game_fallback_comment(
                self._current_snapshot.agent_persona,
                self._current_snapshot.result,
                human_turn=self._current_snapshot.human_turn,
                game_mode=self._current_snapshot.game_mode,
            )
            self.game_over_overlay.set_review_text(fallback_text)
        self._reset_post_game_review_state()
        self._voice_controller.cancel()
        self.sync_history_state(preserve_view_state=True)
        self._sync_home_resume_state()
        self.home_view.go_to_step(0, reset_progress=True)
        self.view_stack.setCurrentWidget(self.home_view)
        self._audio_manager.play_bgm(BGM_TRACK_HOME, loop=True, fade_ms=_BGM_FADE_MS)

    def show_game_view(self) -> None:
        """対局画面へ切り替える."""
        self._leave_review_view_if_active()
        self.view_stack.setCurrentWidget(self.game_view)
        self._sync_komadai_alignment()
        if (
            self._current_snapshot is not None
            and self._current_snapshot.is_finished
            and self._current_snapshot.result is not None
        ):
            self._play_game_over_audio_once(self._current_snapshot)
        self._update_bgm_for_current_state(fade_ms=_BGM_FADE_MS)
        if self.game_over_overlay.isVisible():
            self.game_over_overlay.sync_to_parent()
            self.game_over_overlay.raise_()
            self.game_over_overlay.setFocus(Qt.FocusReason.PopupFocusReason)

    def show_history_view(self, *, preserve_state: bool = True) -> None:
        """対局履歴一覧画面へ切り替える（`preserve_state=True` でフィルタ・検索・位置維持）."""
        self._leave_review_view_if_active()
        self.check_cutin_overlay.dismiss()
        self._voice_controller.cancel()
        self.sync_history_state(preserve_view_state=preserve_state)
        self.view_stack.setCurrentWidget(self.history_view)
        if preserve_state:
            self.history_view.restore_scroll_position()
        self._audio_manager.play_bgm(BGM_TRACK_HOME, loop=True, fade_ms=_BGM_FADE_MS)

    def _prompt_review_setup(
        self,
        *,
        match_title: str,
        move_count: int,
        initial_turn: Turn,
    ) -> tuple[AgentPersona, Turn] | None:
        """案 B: 振り返り開始前モーダルでアドバイザーと視点を確定する."""
        dialog = ReviewSetupDialog(
            match_title=match_title,
            move_count=move_count,
            persona_settings=self._persona_settings,
            initial_persona=self._service.get_persona(),
            initial_turn=initial_turn,
            asset_loader=self._persona_asset_loader,
            parent=self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        return (dialog.selected_persona, dialog.selected_turn)

    def _enter_review_screen(
        self,
        *,
        moves: tuple[Move, ...] | list[Move],
        target_turn: Turn,
        return_target: ReviewReturnTarget,
        match_title: str,
        record_id: str | None = None,
        kif_header: KifHeader | None = None,
        game_result: GameResult | None = None,
        is_external_kif: bool = False,
        initial_position: Position | None = None,
        advisor_persona: AgentPersona | None = None,
    ) -> None:
        self.check_cutin_overlay.dismiss()
        self._voice_controller.cancel()
        resolved_advisor = (
            advisor_persona if advisor_persona is not None else self._service.get_persona()
        )
        self._service.set_review_advisor_persona(resolved_advisor)
        self.review_view.set_persona(resolved_advisor, locked=True)
        self._service.enter_review_mode()
        self.review_view.load_game(
            moves=moves,
            target_turn=target_turn,
            return_target=return_target,
            match_title=match_title,
            record_id=record_id,
            kif_header=kif_header,
            game_result=game_result,
            is_external_kif=is_external_kif,
            initial_position=initial_position,
        )
        self.view_stack.setCurrentWidget(self.review_view)
        self.review_view.setFocus(Qt.FocusReason.OtherFocusReason)
        self._audio_manager.play_bgm(BGM_TRACK_REVIEW, loop=True, fade_ms=_BGM_FADE_MS)

    def review_latest_history(self, *, prompt_setup: bool = False) -> bool:
        """ホーム画面案 A から直前の対局／直近の外部 `.kif` を振り返り画面で開く."""
        latest = self._service.get_latest_history_entry()
        if latest is None:
            return False
        return self.open_review_for_record(
            latest.record_id,
            return_target=ReviewReturnTarget.HOME,
            prompt_setup=prompt_setup,
        )

    def open_review_for_record(
        self,
        record_id: str,
        *,
        return_target: ReviewReturnTarget,
        target_turn_override: Turn | None = None,
        prompt_setup: bool = False,
    ) -> bool:
        """保存済み履歴レコードを振り返り画面で開く（破損時は通知のみ）."""
        loaded = self._service.load_history_record(record_id)
        if loaded is None:
            self.statusBar().showMessage("選択した棋譜データを読み込めませんでした。", 5000)
            return False
        try:
            parsed = parse_kif(loaded.kif_text)
        except KifParseError as exc:
            self.statusBar().showMessage(f"棋譜の読み込みに失敗しました: {exc.message}", 5000)
            return False

        entry = loaded.entry
        resolved_turn = target_turn_override or entry.human_turn or Turn.SENTE
        match_title = format_history_match_title(entry)
        advisor_persona: AgentPersona | None = None
        if prompt_setup:
            chosen = self._prompt_review_setup(
                match_title=match_title,
                move_count=len(parsed.moves),
                initial_turn=resolved_turn,
            )
            if chosen is None:
                return False
            advisor_persona, resolved_turn = chosen
        self._enter_review_screen(
            moves=parsed.moves,
            target_turn=resolved_turn,
            return_target=return_target,
            match_title=match_title,
            record_id=entry.record_id,
            kif_header=parsed.header,
            game_result=parsed.result,
            is_external_kif=(entry.source is MatchHistorySource.KIF_IMPORT),
            advisor_persona=advisor_persona,
        )
        return True

    def open_review_for_current_game(self, *, prompt_setup: bool = False) -> bool:
        """終局オーバーレイから感想状態を保持したまま振り返り画面へ遷移する."""
        snap = self._current_snapshot
        if snap is None or not snap.is_finished:
            return False
        opponent_name = (
            f"将棋BOT（{snap.strength_level.short_ja}）"
            if snap.is_coaching_mode
            else snap.agent_persona.display_name
        )
        if snap.human_turn is Turn.SENTE:
            sente_name, gote_name = "あなた", opponent_name
        else:
            sente_name, gote_name = opponent_name, "あなた"
        match_title = f"{sente_name} vs {gote_name}"
        resolved_turn = snap.human_turn
        advisor_persona: AgentPersona | None = None
        if prompt_setup:
            chosen = self._prompt_review_setup(
                match_title=match_title,
                move_count=len(snap.move_history),
                initial_turn=resolved_turn,
            )
            if chosen is None:
                return False
            advisor_persona, resolved_turn = chosen
        self.game_over_overlay.hide_for_preview()
        latest = self._service.get_latest_history_entry()
        moves_hash = compute_moves_sha256(snap.move_history)
        record_id = (
            latest.record_id
            if latest is not None
            and latest.moves_sha256.lower() == moves_hash.lower()
            and latest.move_count == len(snap.move_history)
            else None
        )
        self._enter_review_screen(
            moves=snap.move_history,
            target_turn=resolved_turn,
            return_target=ReviewReturnTarget.GAME_OVER,
            match_title=match_title,
            record_id=record_id,
            kif_header=KifHeader(sente_name=sente_name, gote_name=gote_name, handicap="平手"),
            game_result=snap.result,
            is_external_kif=False,
            advisor_persona=advisor_persona,
        )
        return True

    def _on_review_return_requested(self, target: object) -> None:
        resolved = target if isinstance(target, ReviewReturnTarget) else ReviewReturnTarget.HOME
        self._leave_review_view_if_active()
        if resolved is ReviewReturnTarget.GAME_OVER:
            self.view_stack.setCurrentWidget(self.game_view)
            self._sync_komadai_alignment()
            self._update_bgm_for_current_state(fade_ms=_BGM_FADE_MS)
            if self._current_snapshot is not None and self._current_snapshot.is_finished:
                self.game_over_overlay.reopen_from_preview()
            return
        if resolved is ReviewReturnTarget.HISTORY:
            self.sync_history_state(preserve_view_state=True)
            self.view_stack.setCurrentWidget(self.history_view)
            self.history_view.restore_scroll_position()
            self._audio_manager.play_bgm(BGM_TRACK_HOME, loop=True, fade_ms=_BGM_FADE_MS)
            return
        self.show_home_view()

    def _send_review_question(
        self,
        item_or_question: MoveReviewItem | ReviewQuestion,
        sfen: str,
        question_text: str,
        question_kind: ReviewQuestionKind | None,
    ) -> ReviewQuestion | None:
        if not self._service.is_review_mode_active():
            return None
        return self._service.ask_review_question(
            item_or_question,
            sfen=sfen,
            question_text=question_text,
            question_kind=question_kind,
        )

    def _on_review_response_received(self, response: object) -> None:
        if (
            isinstance(response, ReviewResponse)
            and self.is_review_view_active
            and self.review_view.receive_agent_response(response)
        ):
            self._speak_review_voice(response.text, self.review_view.advisor_persona)

    def _on_history_delete_requested(self, record_id: str) -> None:
        deleted = self._service.delete_history_record(record_id)
        if deleted:
            self.sync_history_state(preserve_view_state=True)
            self.statusBar().showMessage("対局履歴を削除しました。", 4000)

    def open_import_kif_dialog(self) -> KifIoDialog:
        """`.kif` 読込モーダルを開き、確定時に履歴保存＆任意の即振り返り遷移を行う."""
        dialog = KifIoDialog(
            mode=KIF_DIALOG_MODE_IMPORT,
            open_file_picker=self._open_file_picker,
            parent=self,
        )
        dialog.import_confirmed.connect(self._on_kif_import_confirmed)
        dialog.open()
        dialog.raise_()
        dialog.activateWindow()
        return dialog

    def _on_kif_import_confirmed(self, payload: object) -> None:
        if not isinstance(payload, KifImportResult):
            return
        try:
            kif_text: str | bytes
            if payload.source_path:
                from pathlib import Path

                kif_text = Path(payload.source_path).read_bytes()
            else:
                from shogi_mcp.domain import export_kif

                comments: dict[int, str] = {}
                if payload.record.header_comment:
                    comments[0] = payload.record.header_comment
                for entry in payload.record.entries:
                    if entry.comment:
                        comments[entry.move_number] = entry.comment
                kif_text = export_kif(
                    payload.record.moves,
                    header=payload.record.header,
                    result=payload.record.result,
                    comments=comments or None,
                    include_comments=True,
                )
            saved = self._service.import_history_kif(kif_text)
        except (OSError, ValueError, RuntimeError) as exc:
            self.statusBar().showMessage(f".kif の取り込みに失敗しました: {exc}", 5000)
            return

        self.sync_history_state(preserve_view_state=True)
        if saved.duplicate:
            self.statusBar().showMessage("同一手順の棋譜は既に履歴に存在します。", 4000)
        else:
            self.statusBar().showMessage(".kif 棋譜を対局履歴に追加しました。", 4000)

        if payload.open_review_immediately:
            self.open_review_for_record(
                saved.entry.record_id,
                return_target=ReviewReturnTarget.HISTORY,
                target_turn_override=payload.advice_target_turn,
                prompt_setup=True,
            )

    def _open_export_dialog(
        self,
        *,
        moves: tuple[Move, ...] | list[Move],
        header: KifHeader,
        result: GameResult | None,
        comments: dict[int, str] | None = None,
        default_filename: str = "shogi_match.kif",
    ) -> KifIoDialog:
        dialog = KifIoDialog(
            mode=KIF_DIALOG_MODE_EXPORT,
            export_moves=moves,
            export_header=header,
            export_result=result,
            export_comments=comments,
            default_export_filename=default_filename,
            save_file_picker=self._save_file_picker,
            parent=self,
        )
        dialog.open()
        dialog.raise_()
        dialog.activateWindow()
        return dialog

    def open_export_kif_for_current_game(self) -> KifIoDialog | None:
        """終局オーバーレイから現在対局の `.kif` 書出モーダルを開く."""
        snap = self._current_snapshot
        if snap is None:
            return None
        opponent_name = (
            f"将棋BOT（{snap.strength_level.short_ja}）"
            if snap.is_coaching_mode
            else snap.agent_persona.display_name
        )
        if snap.human_turn is Turn.SENTE:
            sente_name, gote_name = "あなた", opponent_name
        else:
            sente_name, gote_name = opponent_name, "あなた"
        return self._open_export_dialog(
            moves=snap.move_history,
            header=KifHeader(sente_name=sente_name, gote_name=gote_name, handicap="平手"),
            result=snap.result,
            default_filename=f"shogi_game_{snap.game_id}.kif",
        )

    def open_export_kif_for_record(self, record_id: str) -> KifIoDialog | None:
        """履歴一覧の指定レコードに対する `.kif` 書出モーダルを開く."""
        loaded = self._service.load_history_record(record_id)
        if loaded is None:
            self.statusBar().showMessage("書き出し対象の棋譜を読み込めませんでした。", 5000)
            return None
        try:
            parsed = parse_kif(loaded.kif_text)
        except KifParseError as exc:
            self.statusBar().showMessage(f"棋譜の解析に失敗しました: {exc.message}", 5000)
            return None
        comments = {e.move_number: e.comment for e in parsed.entries if e.comment}
        return self._open_export_dialog(
            moves=parsed.moves,
            header=parsed.header,
            result=parsed.result,
            comments=comments or None,
            default_filename=loaded.entry.kif_filename,
        )

    def open_export_kif_for_review(self) -> KifIoDialog | None:
        """振り返り画面から表示中棋譜の `.kif` 書出モーダルを開く."""
        comments: dict[int, str] = {}
        res = self.review_view.review_result
        if res is not None:
            for item in res.items:
                if item.summary_ja:
                    comments[item.move_index] = item.summary_ja
        return self._open_export_dialog(
            moves=self.review_view.moves,
            header=self.review_view.kif_header,
            result=self.review_view.game_result,
            comments=comments or None,
            default_filename="shogi_review.kif",
        )

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """盤面リサイズ時に上下駒台の幅を将棋盤の幅へ整列させる."""
        if watched is self.board_widget and event.type() in (
            QEvent.Type.Resize,
            QEvent.Type.Show,
        ):
            self._sync_komadai_alignment()
        return super().eventFilter(watched, event)

    def _sync_komadai_alignment(self) -> None:
        """上下の駒台を将棋盤の描画幅に合わせて中央整列させる."""
        col_w = self.board_column.width()
        board_w = round(self.board_widget.board_rect().width())
        if col_w <= 0 or board_w <= 0:
            return
        min_komadai_w = min(col_w, 300)
        target_w = max(min_komadai_w, min(col_w, board_w))
        side_margin = max(0, (col_w - target_w) // 2)
        self._bot_bar_row.setContentsMargins(side_margin, 0, side_margin, 0)
        self._top_komadai_row.setContentsMargins(side_margin, 0, side_margin, 0)
        self._bottom_komadai_row.setContentsMargins(side_margin, 0, side_margin, 0)

    def open_mcp_connection_dialog(self) -> McpConnectionDialog:
        """MCP 接続・エージェント状態モーダルを開く（既に表示中なら前面化・再同期）."""
        if self._mcp_dialog is None:
            self._mcp_dialog = McpConnectionDialog(self._mcp_info, parent=self)

        dialog = self._mcp_dialog
        dialog.update_connection_info(self._mcp_info)
        if not dialog.isVisible():
            dialog.reset_feedback()
            dialog.open()
        dialog.raise_()
        dialog.activateWindow()
        return dialog

    def update_mcp_connection_info(self, info: McpConnectionInfo) -> None:
        """ホーム・対局ヘッダーバッジ・チャットガイドバー・開いている MCP モーダルを同期する."""
        self._mcp_info = info
        self.home_view.update_connection_info(info)
        self.game_mcp_badge.update_connection_info(info)
        self.chat_panel.update_mcp_connection_info(info)
        if self._mcp_dialog is not None:
            self._mcp_dialog.update_connection_info(info)

    def update_mcp_info(self, info: McpConnectionInfo) -> None:
        """`update_mcp_connection_info` の後方互換エイリアス."""
        self.update_mcp_connection_info(info)

    def _has_resumable_game(self) -> bool:
        """ホーム画面から「進行中の対局に戻る」を表示すべき未終局対局があるか判定する."""
        snap = self._current_snapshot
        if snap is None or snap.is_finished:
            return False
        return self._game_session_started or len(snap.move_history) > 0

    def _sync_home_last_start_config(self, snapshot: GameSnapshot) -> None:
        """対局開始確定時にホーム Step 1 の即開始チップ表示を最新設定へ更新する.

        キャラクター表示は常に `home_view.persona_selector` を単一情報源として参照する。
        """
        self.home_view.set_last_start_config(
            HomeStartConfig(
                human_turn=snapshot.human_turn,
                game_mode=snapshot.game_mode,
                support_frequency=snapshot.support_frequency,
                strength_level=snapshot.strength_level,
            )
        )

    def _sync_home_resume_state(self) -> None:
        """ホーム画面の「進行中の対局に戻る」ボタン表示を最新スナップショットへ同期する."""
        snap = self._current_snapshot
        has_active = self._has_resumable_game()
        if has_active and snap is not None:
            mode_prefix = "コーチング・" if snap.is_coaching_mode else ""
            summary: str | None = (
                f"{mode_prefix}{len(snap.move_history)}手目・あなた: {snap.human_turn.display_ja}"
            )
        else:
            summary = None
        self.home_view.set_has_active_game(has_active, summary=summary)

    def _on_home_start_game(self, payload: object) -> None:
        """ホーム画面で選択したモード・手番・強さ・頻度で新規対局を開始する (CN-COACH-001)."""
        if isinstance(payload, HomeStartConfig):
            chosen_turn = payload.human_turn
            chosen_mode = payload.game_mode
            chosen_freq = payload.support_frequency
            chosen_strength = payload.strength_level
        elif isinstance(payload, Turn):
            chosen_turn = payload
            chosen_mode = self.home_view.selected_game_mode
            chosen_freq = self.home_view.selected_support_frequency
            chosen_strength = self.home_view.strength_level
        else:
            return

        confirmed_reset = False
        if self._service.is_game_in_progress():
            confirmed_reset = self._confirm(
                self,
                "新規対局の確認",
                "現在対局が進行中です。現在の対局を破棄して新規対局を開始しますか？",
            )
            if not confirmed_reset:
                return

        self.set_board_preview_position(None)
        if chosen_strength is not self._strength_level:
            self._on_strength_level_selected(chosen_strength)
        if chosen_freq is not self._support_frequency:
            self._sync_support_frequency_widgets(chosen_freq)

        try:
            snapshot = self._service.start_new_game(
                human_turn=chosen_turn,
                force=confirmed_reset,
                game_mode=chosen_mode,
                support_frequency=chosen_freq,
                strength_level=chosen_strength,
            )
            self._game_session_started = True
            if self.home_view.selected_game_mode is not chosen_mode:
                self.home_view.set_selected_game_mode(chosen_mode, emit=False)
            if self.home_view.selected_turn is not chosen_turn:
                self.home_view.set_selected_turn(chosen_turn)
            self._sync_home_last_start_config(snapshot)
            self._apply_snapshot(snapshot)
            self.show_game_view()
            self._audio_manager.play_se(SE_GAME_START)
            if chosen_mode is GameMode.COACHING:
                self.statusBar().showMessage(
                    f"コーチング対局を開始しました（あなた: {chosen_turn.display_ja} / "
                    f"相手: {chosen_strength.short_ja} BOT / 頻度: {chosen_freq.display_ja}）。",
                    5000,
                )
            else:
                self.statusBar().showMessage(
                    f"新規対局を開始しました（あなた: {chosen_turn.display_ja}）。",
                    5000,
                )
        except ShogiError as exc:
            self.statusBar().showMessage(str(exc), 5000)

    def _on_home_resume_game(self) -> None:
        """進行中の対局を破棄せず対局画面へ復帰する."""
        if not self._has_resumable_game():
            return
        self._voice_controller.cancel()
        self._game_session_started = True
        self.show_game_view()

    def _apply_snapshot(self, snapshot: GameSnapshot) -> None:
        """最新スナップショットを全ウィジェットへ反映する (CN-PLAY-001, 003, 006)."""
        if (
            self._current_snapshot is not None
            and snapshot.revision <= self._current_snapshot.revision
        ):
            return
        prev_snapshot = self._current_snapshot
        game_changed = self._current_game_id != snapshot.game_id
        if game_changed:
            self.set_board_preview_position(None)
            self._coaching_controller.reset_for_new_game()
            self.check_cutin_overlay.dismiss()
            self._reset_post_game_review_state()
            self._voice_controller.cancel()
        self._current_game_id = snapshot.game_id
        self._current_snapshot = snapshot

        # 盤面および双方持ち駒の更新
        self.board_widget.update_snapshot(snapshot)
        self._sync_persona_widgets(
            snapshot.agent_persona,
            agent_turn=snapshot.agent_turn,
            game_mode=snapshot.game_mode,
            strength_level=snapshot.strength_level,
        )
        if snapshot.strength_level is not self._strength_level:
            self._sync_strength_widgets(snapshot.strength_level)
        if snapshot.support_frequency is not self._support_frequency:
            self._sync_support_frequency_widgets(snapshot.support_frequency)
        self.human_captured_widget.set_title(f"あなた（{snapshot.human_turn.display_ja}）の持ち駒")
        self._sync_captured_widgets_for_snapshot(snapshot)

        # コーチング専用 UI（BOT バー・アクションバー・バナー・オーバーレイ・チャット）を同期
        self._coaching_controller.sync_ui(snapshot)

        # スリムヘッダーの手番ピル・終局バナー・終局オーバーレイの更新
        move_count = len(snapshot.move_history)
        coaching_status = resolve_coaching_turn_status(snapshot)
        if snapshot.is_finished and snapshot.result is not None:
            self.check_cutin_overlay.dismiss()
            self.turn_status_label.setText("終局")
            self.turn_status_label.setProperty("statusRole", "finished")
            result_text = format_game_result_ja(
                snapshot.result,
                human_turn=snapshot.human_turn,
                game_mode=snapshot.game_mode,
                strength_level=snapshot.strength_level,
            )
            self.result_banner_label.setText(result_text)
            self.result_banner.setVisible(True)
            if self._overlay_shown_game_id != snapshot.game_id:
                self.sync_history_state(preserve_view_state=True)
                self._present_game_over_overlay(snapshot)
                if self.is_game_view_active:
                    self._play_game_over_audio_once(snapshot)
        elif coaching_status is not None:
            status_text, status_role = coaching_status
            self.turn_status_label.setText(status_text)
            self.turn_status_label.setProperty("statusRole", status_role)
            self.result_banner.setVisible(False)
            self.game_over_overlay.dismiss()
            self._overlay_shown_game_id = None
        elif snapshot.current_participant is Participant.HUMAN:
            self.turn_status_label.setText(f"あなたの手番（{snapshot.position.turn.display_ja}）")
            self.turn_status_label.setProperty("statusRole", "human_turn")
            self.result_banner.setVisible(False)
            self.game_over_overlay.dismiss()
            self._overlay_shown_game_id = None
        else:
            self.turn_status_label.setText(
                f"エージェント応答待ち…（{snapshot.position.turn.display_ja}）"
            )
            self.turn_status_label.setProperty("statusRole", "agent_wait")
            self.result_banner.setVisible(False)
            self.game_over_overlay.dismiss()
            self._overlay_shown_game_id = None

        refresh_widget_style(self.turn_status_label)

        last_move_str = (
            f"・直前手 {format_move_ja(snapshot.last_move, snapshot.position)}"
            if snapshot.last_move is not None
            else ""
        )
        self.move_info_label.setText(
            f"{move_count}手目・あなた: {snapshot.human_turn.display_ja}{last_move_str}"
        )

        # 投了ボタンは未終局のみ有効
        self.resign_button.setEnabled(not snapshot.is_finished)

        # 対局切替時・初回または未同期分がある場合はチャット一覧を同期
        prev_messages = self.chat_panel.messages
        if game_changed:
            self.chat_panel.reset_latest_expression()
        if game_changed or len(prev_messages) != len(snapshot.chat_messages):
            self.chat_panel.set_messages(snapshot.chat_messages)
            if not game_changed and len(snapshot.chat_messages) > len(prev_messages):
                new_messages = snapshot.chat_messages[len(prev_messages) :]
                agent_messages = [msg for msg in new_messages if msg.sender is Participant.AGENT]
                if agent_messages and (self.is_game_view_active or snapshot.is_finished):
                    self._on_agent_chat_received(agent_messages[-1])

        # 対局画面表示中は着手・王手・終局の音声を同期再生する
        if self.is_game_view_active:
            self._play_move_sound_for_transition(
                prev_snapshot,
                snapshot,
                game_changed=game_changed,
            )
            self._update_bgm_for_current_state(snapshot=snapshot, fade_ms=_BGM_FADE_MS)

        # ホーム画面の「進行中の対局に戻る」ボタン表示状態を同期
        self._sync_home_resume_state()

    def _on_coaching_updated(self, snapshot: object) -> None:
        """`GameSignalBridge.coaching_updated` 受信時の最新コーチング状態同期."""
        if isinstance(snapshot, GameSnapshot):
            self._apply_snapshot(snapshot)

    def _on_blunder_detected(self, warning: object) -> None:
        """`GameSignalBridge.blunder_detected` 受信時の通知フィードバック."""
        self._coaching_controller.on_blunder_detected(
            warning,
            is_game_view_active=self.is_game_view_active,
        )

    def _on_hint_updated(self, snapshot: object) -> None:
        """`GameSignalBridge.hint_updated` 受信時の段階ヒント再描画."""
        if isinstance(snapshot, GameSnapshot):
            self._apply_snapshot(snapshot)

    def _on_move_undone(self, snapshot: object) -> None:
        """`GameSignalBridge.move_undone` 受信時の巻き戻し同期."""
        if isinstance(snapshot, GameSnapshot):
            self._apply_snapshot(snapshot)
            if self.is_game_view_active:
                self.statusBar().showMessage("局面を巻き戻しました。", 4000)

    def _on_chat_added(self, message: ChatMessage) -> None:
        """現在表示中の対局スナップショットに含まれる発言のみを追記する (CN-PLAY-INV-002)."""
        if self._current_snapshot is None or message not in self._current_snapshot.chat_messages:
            return
        if message not in self.chat_panel.messages:
            self.chat_panel.append_message(message)
            if message.sender is Participant.AGENT and (
                self.is_game_view_active or self._current_snapshot.is_finished
            ):
                self._on_agent_chat_received(message)

    def _on_game_finished(self, snapshot: GameSnapshot) -> None:
        """現在表示中の対局の最新終局イベントのみを通知する (CN-PLAY-INV-002)."""
        if (
            snapshot.result is None
            or self._current_snapshot is None
            or snapshot.game_id != self._current_snapshot.game_id
            or snapshot.revision < self._current_snapshot.revision
            or not self._current_snapshot.is_finished
            or self._last_finished_game_id == snapshot.game_id
        ):
            return
        self._last_finished_game_id = snapshot.game_id
        self.check_cutin_overlay.dismiss()
        self.sync_history_state(preserve_view_state=True)
        summary = format_game_result_ja(
            snapshot.result,
            human_turn=snapshot.human_turn,
            game_mode=snapshot.game_mode,
            strength_level=snapshot.strength_level,
        )
        self.result_banner_label.setText(summary)
        self.result_banner.setVisible(True)
        if self._overlay_shown_game_id != snapshot.game_id:
            self._present_game_over_overlay(snapshot)
        if self.is_game_view_active:
            self._play_game_over_audio_once(snapshot)
            self._update_bgm_for_current_state(snapshot=snapshot, fade_ms=_BGM_FADE_MS)
        self.statusBar().showMessage(summary, 10000)

    def _on_human_move(self, move: object) -> None:
        if not isinstance(move, Move):
            return
        try:
            snapshot = self._service.apply_move(Participant.HUMAN, move)
            self._apply_snapshot(snapshot)
            self.statusBar().clearMessage()
        except ShogiError as exc:
            self._audio_manager.play_se(SE_INVALID)
            self.statusBar().showMessage(str(exc), 5000)

    def _on_human_chat(self, text: str) -> None:
        try:
            self._service.send_chat(Participant.HUMAN, text)
        except ValueError as exc:
            self.statusBar().showMessage(str(exc), 4000)

    def _on_new_game_clicked(self) -> None:
        confirmed_reset = False
        if self._service.is_game_in_progress():
            confirmed_reset = self._confirm(
                self,
                "新規対局の確認",
                "現在対局が進行中です。現在の対局を破棄して新規対局を開始しますか？",
            )
            if not confirmed_reset:
                return

        default_turn = (
            self._current_snapshot.human_turn if self._current_snapshot is not None else Turn.SENTE
        )
        chosen_turn: Turn | None
        pending_dialog: NewGameDialog | None = None
        if self._custom_new_game_chooser is not None:
            chosen_turn = self._custom_new_game_chooser(self, default_turn)
        else:
            pending_dialog = NewGameDialog(
                default_turn=default_turn,
                initial_persona_settings=self._persona_settings,
                persona_store=self._persona_store,
                asset_loader=self._persona_asset_loader,
                initial_strength_level=self._strength_level,
                parent=self,
            )
            pending_dialog.persona_selector.voice_preview_requested.connect(
                self._on_voice_preview_requested
            )
            dialog_result = pending_dialog.exec()
            self._voice_controller.cancel()
            if dialog_result != NewGameDialog.DialogCode.Accepted:
                return
            chosen_turn = pending_dialog.selected_human_turn
        if chosen_turn is None:
            return

        if (not confirmed_reset) and self._service.is_game_in_progress():
            confirmed_reset = self._confirm(
                self,
                "新規対局の確認",
                "ダイアログ操作中に対局が進行しました。現在の対局を破棄して新規対局を開始しますか？",
            )
            if not confirmed_reset:
                return

        if pending_dialog is not None:
            had_staged = pending_dialog.has_staged_persona_images
            try:
                chosen_persona = pending_dialog.commit_staged_persona_images(self._persona_store)
            except (OSError, ValueError) as exc:
                self.statusBar().showMessage(f"キャラクター画像の保存に失敗しました: {exc}", 5000)
                return
            if had_staged or chosen_persona != self._persona_settings:
                self._on_persona_settings_changed(chosen_persona, force_refresh=had_staged)
            if pending_dialog.selected_strength_level is not self._strength_level:
                self._on_strength_level_selected(pending_dialog.selected_strength_level)

        current_mode = (
            self._current_snapshot.game_mode
            if self._current_snapshot is not None
            else self.home_view.selected_game_mode
        )
        self.set_board_preview_position(None)
        try:
            snapshot = self._service.start_new_game(
                human_turn=chosen_turn,
                force=confirmed_reset,
                game_mode=current_mode,
                support_frequency=self._support_frequency,
                strength_level=self._strength_level,
            )
            self._game_session_started = True
            if self.home_view.selected_turn is not chosen_turn:
                self.home_view.set_selected_turn(chosen_turn)
            self._sync_home_last_start_config(snapshot)
            self._apply_snapshot(snapshot)
            self._audio_manager.play_se(SE_GAME_START)
            self.statusBar().showMessage(
                f"新規対局を開始しました（あなた: {chosen_turn.display_ja}）。",
                5000,
            )
        except ShogiError as exc:
            self.statusBar().showMessage(str(exc), 5000)

    def _on_resign_clicked(self) -> None:
        if self._current_snapshot is None or self._current_snapshot.is_finished:
            return
        ok = self._confirm(
            self,
            "投了の確認",
            "投了して対局を終了しますか？",
        )
        if not ok:
            return
        try:
            snapshot = self._service.resign(Participant.HUMAN)
            self._apply_snapshot(snapshot)
        except ShogiError as exc:
            self.statusBar().showMessage(str(exc), 5000)

    def ensure_visible_on_screen(
        self,
        *,
        center: bool = False,
        resize_to_fit: bool = True,
        available_geometry: QRect | None = None,
    ) -> None:
        """ウィンドウ外枠（タイトルバー含む）が表示先スクリーンの利用可能領域内へ収まるよう補正する."""
        avail = available_geometry
        if avail is None:
            screen = (
                self.screen()
                or QGuiApplication.screenAt(QCursor.pos())
                or QGuiApplication.primaryScreen()
            )
            if screen is None:
                return
            avail = screen.availableGeometry()
        if avail.width() <= 0 or avail.height() <= 0:
            return

        frame = self.frameGeometry()
        client = self.geometry()
        frame_extra_w = max(0, frame.width() - client.width())
        frame_extra_h = max(0, frame.height() - client.height())

        if resize_to_fit:
            max_client_w = max(320, avail.width() - frame_extra_w)
            max_client_h = max(240, avail.height() - frame_extra_h)
            if self.width() > max_client_w or self.height() > max_client_h:
                self.resize(min(self.width(), max_client_w), min(self.height(), max_client_h))
                frame = self.frameGeometry()
                client = self.geometry()

        fw = max(self.width() + frame_extra_w, frame.width())
        fh = max(self.height() + frame_extra_h, frame.height())

        if center:
            target_x = avail.left() + max(0, (avail.width() - fw) // 2)
            target_y = avail.top() + max(0, (avail.height() - fh) // 2)
            self.move(target_x, target_y)
            return

        if (
            frame.left() < avail.left()
            or frame.top() < avail.top()
            or frame.right() > avail.right()
            or frame.bottom() > avail.bottom()
        ):
            max_x = max(avail.left(), avail.right() - fw + 1)
            max_y = max(avail.top(), avail.bottom() - fh + 1)
            target_x = max(avail.left(), min(frame.left(), max_x))
            target_y = max(avail.top(), min(frame.top(), max_y))
            self.move(target_x, target_y)

    def _clamp_initial_frame_on_screen(self) -> None:
        """表示直後のフレーム確定・異種 DPI 適用後にタイトルバー見切れを最終補正する."""
        if not self.isVisible() or self.isMaximized() or self.isFullScreen():
            return
        self.ensure_visible_on_screen(center=False, resize_to_fit=False)

    def showEvent(self, event: QShowEvent) -> None:
        """初回表示時に画面中央かつ利用可能領域内へ収まる位置へ安全配置する."""
        super().showEvent(event)
        if not self._initial_position_applied and not event.spontaneous():
            self._initial_position_applied = True
            self.ensure_visible_on_screen(center=True, resize_to_fit=True)
            QTimer.singleShot(0, self, self._clamp_initial_frame_on_screen)

    def closeEvent(self, event: QCloseEvent) -> None:
        """ウィンドウ終了時にシグナル購読解除と外部リソース停止を安全に実行する (CN-APP-003)."""
        if self._mcp_dialog is not None and self._mcp_dialog.isVisible():
            self._mcp_dialog.reject()
        if self._persona_profile_dialog is not None and self._persona_profile_dialog.isVisible():
            self._persona_profile_dialog.reject()
        if self._audio_settings_dialog is not None and self._audio_settings_dialog.isVisible():
            self._audio_settings_dialog.reject()
        self.flush_pending_audio_save()
        self._coaching_controller.shutdown()
        self._bridge.dispose()
        self._reset_post_game_review_state()
        if self._service.is_review_mode_active():
            self._service.exit_review_mode()
        self.review_view.shutdown()
        self.game_over_overlay.shutdown()
        self.check_cutin_overlay.shutdown()
        try:
            self._voice_controller.shutdown()
        except Exception:
            logger.exception("VoiceController 終了処理でエラーが発生しました。")
        self._audio_manager.shutdown()
        if not self._closed_once:
            self._closed_once = True
            if self._on_close is not None:
                try:
                    self._on_close()
                except Exception:
                    logger.exception("ウィンドウ終了時のクリーンアップでエラーが発生しました。")
        super().closeEvent(event)
