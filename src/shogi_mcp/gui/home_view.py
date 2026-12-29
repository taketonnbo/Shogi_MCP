"""和モダン 3 ステップ・ウィザード型ホーム画面 (CN-PLAY-005, 007, 008, CN-COACH-001)."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from shogi_mcp.application import (
    DEFAULT_STRENGTH_LEVEL,
    DEFAULT_SUPPORT_FREQUENCY,
    PERSONA_ID_ALICE,
    PERSONA_ID_DEFAULT,
    PERSONA_ID_KANADE,
    PERSONA_ID_SEBASTIAN,
    AgentPersona,
    PersonaSettings,
    PersonaSettingsStore,
    StrengthLevel,
    SupportFrequency,
)
from shogi_mcp.domain import DEFAULT_GAME_MODE, GameMode, Turn
from shogi_mcp.gui.branding import load_app_icon_pixmap, load_brand_logo_pixmap
from shogi_mcp.gui.coaching_widgets import SupportFrequencySelectorWidget
from shogi_mcp.gui.icons import apply_button_icon, load_svg_icon_pixmap
from shogi_mcp.gui.mcp_status_widget import (
    McpConnectionInfo,
    McpStatusBadge,
    refresh_widget_style,
    resolve_connection_badge_state,
)
from shogi_mcp.gui.persona_assets import PersonaAssetLoader
from shogi_mcp.gui.persona_selector_widget import PersonaSelectorWidget
from shogi_mcp.gui.strength_selector_widget import StrengthSelectorWidget

WIZARD_STEP_MODE = 0
WIZARD_STEP_PERSONA = 1
WIZARD_STEP_CONFIRM = 2
_WIZARD_STEP_COUNT = 3


@dataclass(frozen=True)
class HomeStartConfig:
    """HOME 画面から新規対局を開始する際の選択パラメータ値オブジェクト."""

    human_turn: Turn
    game_mode: GameMode
    support_frequency: SupportFrequency
    strength_level: StrengthLevel


@dataclass(frozen=True)
class LatestMatchSummary:
    """ホーム画面（案 A・統合型）の直前対局サマリー表示用データ."""

    summary_text: str
    is_external_kif: bool = False
    match_id: str | None = None
    source_badge_text: str | None = None


def format_history_count_badge(history_count: int) -> str:
    """ヘッダーの対局履歴件数バッジ文字列を返す（0 以上、100 件以上は 99+）."""
    count = max(0, int(history_count))
    if count >= 100:
        return "99+"
    return str(count)


_PERSONA_SHORT_NAMES: dict[str, str] = {
    PERSONA_ID_ALICE: "アリス",
    PERSONA_ID_SEBASTIAN: "セバスチャン",
    PERSONA_ID_KANADE: "かなで",
    PERSONA_ID_DEFAULT: "標準 AI",
}


def format_home_persona_short_name(persona: AgentPersona | str) -> str:
    """ホーム画面の即開始チップ・最終サマリー帯向けの短いキャラクター表示名を返す."""
    if isinstance(persona, AgentPersona):
        mapped = _PERSONA_SHORT_NAMES.get(persona.persona_id)
        if mapped is not None:
            return mapped
        raw_name = persona.display_name
        fallback = "カスタム" if persona.is_custom else "標準 AI"
    else:
        raw_name = persona
        fallback = "標準 AI"

    normalized = " ".join(raw_name.split())
    if not normalized:
        return fallback
    if (not isinstance(persona, AgentPersona) or not persona.is_custom) and "・" in normalized:
        head = normalized.split("・", 1)[0].strip()
        if head:
            normalized = head
    if len(normalized) <= 12:
        return normalized
    return f"{normalized[:11]}…"


def format_home_start_summary(
    config: HomeStartConfig,
    persona: AgentPersona | str,
) -> str:
    """通常対局／コーチングモード双方の最終サマリー文言を生成する純粋ヘルパー.

    LLM 内部プロンプトや「プリセット」文言・推奨バッジ文言は一切含めない。
    """
    short_name = format_home_persona_short_name(persona)
    turn_mark = "☗" if config.human_turn is Turn.SENTE else "☖"
    turn_label = f"{turn_mark} あなた{config.human_turn.display_ja}"
    if config.game_mode is GameMode.COACHING:
        return (
            f"あなた ＋ {short_name} vs {config.strength_level.short_ja} BOT / "
            f"{turn_label}・サポート: {config.support_frequency.display_ja}"
        )
    return f"あなた vs {short_name}（{config.strength_level.short_ja}） / {turn_label}"


def format_quick_start_chip_text(
    config: HomeStartConfig,
    persona: AgentPersona | str,
) -> str:
    """Step 1 の「同じ設定ですぐ開始」チップ向け表示文言を生成する純粋ヘルパー."""
    return f"同じ設定ですぐ開始: {format_home_start_summary(config, persona)}"


def _build_mode_card(
    *,
    title: str,
    subtitle: str,
    icon_name: str,
    parent: QWidget,
) -> tuple[QPushButton, QLabel, QLabel]:
    """対等な大型 2 択モードカード（SVG アイコン・タイトル・サブタイトル）を生成する."""
    btn = QPushButton("", parent)
    btn.setProperty("btnRole", "modeCardLarge")
    btn.setProperty("selected", "false")
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setMinimumHeight(124)
    clean_sub = subtitle.replace("\n", " ")
    btn.setAccessibleName(f"{title}（{clean_sub}）")
    btn.setToolTip(f"{title} — {clean_sub}")

    layout = QVBoxLayout(btn)
    layout.setContentsMargins(16, 14, 16, 14)
    layout.setSpacing(8)
    layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

    title_row = QHBoxLayout()
    title_row.setContentsMargins(0, 0, 0, 0)
    title_row.setSpacing(6)
    title_row.setAlignment(Qt.AlignmentFlag.AlignCenter)

    icon_label = QLabel(btn)
    icon_label.setFixedSize(22, 22)
    icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    icon_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
    icon_pm = load_svg_icon_pixmap(icon_name, color_token="accent-primary", size_px=20)
    if not icon_pm.isNull():
        icon_label.setPixmap(icon_pm)
    title_row.addWidget(icon_label)

    title_label = QLabel(title, btn)
    title_label.setProperty("labelRole", "modeCardTitle")
    title_label.setProperty("selected", "false")
    title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    title_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
    title_row.addWidget(title_label)
    layout.addLayout(title_row)

    subtitle_label = QLabel(subtitle, btn)
    subtitle_label.setProperty("labelRole", "modeCardSubtitle")
    subtitle_label.setProperty("selected", "false")
    subtitle_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    subtitle_label.setWordWrap(True)
    subtitle_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
    layout.addWidget(subtitle_label)

    return btn, title_label, subtitle_label


class HomeView(QWidget):
    """起動時ホーム画面（3 ステップ・ウィザード型：モード → 相手/コーチ → 手番・強さ・確認）."""

    start_game_requested = Signal(object)
    start_game_config_requested = Signal(object)
    resume_game_requested = Signal()
    open_history_requested = Signal()
    review_latest_requested = Signal()
    open_mcp_settings_requested = Signal()
    open_audio_settings_requested = Signal()
    toggle_mute_requested = Signal()
    persona_settings_changed = Signal(object)
    strength_level_changed = Signal(object)
    game_mode_changed = Signal(object)
    support_frequency_changed = Signal(object)
    step_changed = Signal(int)

    def __init__(
        self,
        mcp_info: McpConnectionInfo | None = None,
        *,
        default_turn: Turn = Turn.SENTE,
        default_game_mode: GameMode = DEFAULT_GAME_MODE,
        initial_support_frequency: SupportFrequency = DEFAULT_SUPPORT_FREQUENCY,
        initial_persona_settings: PersonaSettings | None = None,
        persona_store: PersonaSettingsStore | None = None,
        asset_loader: PersonaAssetLoader | None = None,
        initial_strength_level: StrengthLevel = DEFAULT_STRENGTH_LEVEL,
        initial_last_start_config: HomeStartConfig | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._selected_turn: Turn = default_turn
        self._selected_game_mode: GameMode = GameMode.from_raw(
            default_game_mode,
            default=DEFAULT_GAME_MODE,
        )
        self._info: McpConnectionInfo | None = None
        self._has_active_game = False
        self._history_count = 0
        self._latest_match: LatestMatchSummary | None = None
        self._current_step = WIZARD_STEP_MODE
        self._max_visited_step = WIZARD_STEP_MODE
        self._last_start_persona: AgentPersona | str | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 上部スリムヘッダー: アプリアイコン + タイトル + 対局履歴 + 音声 + MCP バッジ
        header = QFrame(self)
        header.setProperty("panelRole", "slimHeader")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(16, 8, 16, 8)
        header_layout.setSpacing(8)

        self.app_icon_label = QLabel(header)
        self.app_icon_label.setProperty("labelRole", "appIcon")
        self.app_icon_label.setFixedSize(26, 26)
        self.app_icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        # 隣接する header_title_label とのスクリーンリーダー二重読み上げを防ぐ
        self.app_icon_label.setAccessibleName("")
        self.app_icon_label.setToolTip("Shogi_MCP")
        # 125%〜200% 環境で縮小アンチエイリアスにより鮮明に描画するため dpr=2.0 で取得
        header_icon_pm = load_app_icon_pixmap(24, dpr=2.0)
        if not header_icon_pm.isNull():
            self.app_icon_label.setPixmap(header_icon_pm)
        else:
            self.app_icon_label.setText("将")
        header_layout.addWidget(self.app_icon_label)

        self.header_title_label = QLabel("Shogi_MCP — AI 対話将棋", header)
        self.header_title_label.setProperty("labelRole", "sectionTitle")
        header_layout.addWidget(self.header_title_label)
        header_layout.addStretch(1)

        history_group = QHBoxLayout()
        history_group.setContentsMargins(0, 0, 0, 0)
        history_group.setSpacing(4)
        self.history_button = QPushButton("対局履歴", header)
        self.history_button.setProperty("btnRole", "historyHeader")
        self.history_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.history_button.setToolTip("対局履歴一覧を開く")
        apply_button_icon(self.history_button, "history", color_token="text-primary", size_px=15)
        self.history_button.clicked.connect(self.open_history_requested.emit)
        history_group.addWidget(self.history_button)

        self.history_count_label = QLabel("0", header)
        self.history_count_label.setProperty("badgeRole", "historyCount")
        self.history_count_label.setProperty("empty", "true")
        self.history_count_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        history_group.addWidget(self.history_count_label, 0, Qt.AlignmentFlag.AlignVCenter)
        header_layout.addLayout(history_group)

        self.audio_mute_button = QPushButton("", header)
        self.audio_mute_button.setProperty("btnRole", "audioMute")
        self.audio_mute_button.setProperty("muted", "false")
        self.audio_mute_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.audio_mute_button.setToolTip("音声をミュート")
        self.audio_mute_button.setAccessibleName("音声をミュート")
        apply_button_icon(
            self.audio_mute_button, "volume_on", color_token="text-primary", size_px=16
        )
        self.audio_mute_button.clicked.connect(self.toggle_mute_requested.emit)
        header_layout.addWidget(self.audio_mute_button)

        self.audio_settings_button = QPushButton("音声設定", header)
        self.audio_settings_button.setProperty("btnRole", "ghost")
        self.audio_settings_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.audio_settings_button.clicked.connect(self.open_audio_settings_requested.emit)
        header_layout.addWidget(self.audio_settings_button)

        self.mcp_badge = McpStatusBadge(mcp_info, header)
        self.mcp_badge.clicked.connect(self.open_mcp_settings_requested.emit)
        header_layout.addWidget(self.mcp_badge)
        root.addWidget(header)

        # 中央カード領域（通常サイズで縦スクロール不要、狭小環境のみ安全にスクロール）
        self.body_scroll = QScrollArea(self)
        self.body_scroll.setProperty("scrollRole", "homeScroll")
        self.body_scroll.setWidgetResizable(True)
        self.body_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.body_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        body_container = QWidget(self.body_scroll)
        body_outer = QVBoxLayout(body_container)
        body_outer.setContentsMargins(20, 8, 20, 8)
        body_outer.addStretch(1)

        center_row = QHBoxLayout()
        center_row.addStretch(1)

        self.home_card = QFrame(body_container)
        self.home_card.setProperty("panelRole", "homeCard")
        self.home_card.setMinimumWidth(560)
        self.home_card.setMaximumWidth(980)
        card_layout = QVBoxLayout(self.home_card)
        card_layout.setContentsMargins(24, 12, 24, 12)
        card_layout.setSpacing(10)

        # プログレスステッパー（クリック戻り対応・未到達ステップは明示的に disabled）
        self.wizard_stepper = QFrame(self.home_card)
        self.wizard_stepper.setProperty("panelRole", "wizardStepper")
        stepper_layout = QHBoxLayout(self.wizard_stepper)
        stepper_layout.setContentsMargins(12, 8, 12, 8)
        stepper_layout.setSpacing(8)
        stepper_layout.addStretch(1)

        self.step_mode_button = QPushButton("① モード", self.wizard_stepper)
        self.step_persona_button = QPushButton("② 相手選択", self.wizard_stepper)
        self.step_confirm_button = QPushButton("③ 手番・強さ・確認", self.wizard_stepper)
        self.step_buttons: tuple[QPushButton, QPushButton, QPushButton] = (
            self.step_mode_button,
            self.step_persona_button,
            self.step_confirm_button,
        )
        connectors: list[QLabel] = []
        for idx, btn in enumerate(self.step_buttons):
            btn.setProperty("btnRole", "wizardStep")
            btn.setProperty("stepState", "pending")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(
                lambda _checked=False, target=idx: self._on_step_button_clicked(target)
            )
            stepper_layout.addWidget(btn)
            if idx < _WIZARD_STEP_COUNT - 1:
                conn = QLabel("›", self.wizard_stepper)
                conn.setProperty("labelRole", "wizardStepConnector")
                conn.setProperty("done", "false")
                stepper_layout.addWidget(conn)
                connectors.append(conn)
        self.step_connectors: tuple[QLabel, QLabel] = (connectors[0], connectors[1])
        stepper_layout.addStretch(1)
        card_layout.addWidget(self.wizard_stepper)

        # 3 ステップ本体（QStackedWidget）
        self.wizard_stack = QStackedWidget(self.home_card)
        card_layout.addWidget(self.wizard_stack)

        # ===== Step 1: モード選択 =====
        self.step_mode_page = QWidget(self.wizard_stack)
        step1_layout = QVBoxLayout(self.step_mode_page)
        step1_layout.setContentsMargins(0, 2, 0, 0)
        step1_layout.setSpacing(12)

        title_box = QVBoxLayout()
        title_box.setSpacing(3)
        self.hero_title_label = QLabel(self.step_mode_page)
        self.hero_title_label.setProperty("labelRole", "heroTitle")
        self.hero_title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hero_title_label.setAccessibleName("Shogi_MCP")
        hero_logo_pm = load_brand_logo_pixmap(54, dpr=2.0)
        if not hero_logo_pm.isNull():
            self.hero_title_label.setPixmap(hero_logo_pm)
            self.hero_title_label.setToolTip("Shogi_MCP — AI 対話将棋")
        else:
            self.hero_title_label.setText("Shogi_MCP")
        title_box.addWidget(self.hero_title_label)

        self.hero_subtitle_label = QLabel(
            "AI エージェントと MCP 経由で対話しながら楽しむ本将棋",
            self.step_mode_page,
        )
        self.hero_subtitle_label.setProperty("labelRole", "heroSubtitle")
        self.hero_subtitle_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hero_subtitle_label.setWordWrap(True)
        title_box.addWidget(self.hero_subtitle_label)
        step1_layout.addLayout(title_box)

        # MCP 接続ステータスバナー（接続済み時はコンパクト化・待機/停止時は詳細表示）
        self.connection_banner = QFrame(self.step_mode_page)
        self.connection_banner.setProperty("statusCardRole", "error")
        self._banner_layout = QHBoxLayout(self.connection_banner)
        self._banner_layout.setContentsMargins(16, 10, 16, 10)
        self._banner_layout.setSpacing(12)

        banner_text_col = QVBoxLayout()
        banner_text_col.setSpacing(2)
        self.banner_title_label = QLabel("", self.connection_banner)
        self.banner_title_label.setProperty("statusTextRole", "error")
        self.banner_title_label.setWordWrap(True)
        banner_text_col.addWidget(self.banner_title_label)

        self.banner_detail_label = QLabel("", self.connection_banner)
        self.banner_detail_label.setProperty("statusSubtextRole", "error")
        self.banner_detail_label.setWordWrap(True)
        banner_text_col.addWidget(self.banner_detail_label)
        self._banner_layout.addLayout(banner_text_col, 1)

        self.open_mcp_button = QPushButton("接続設定を開く", self.connection_banner)
        self.open_mcp_button.setProperty("btnRole", "secondary")
        self.open_mcp_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_mcp_button.clicked.connect(self.open_mcp_settings_requested.emit)
        self._banner_layout.addWidget(self.open_mcp_button, 0, Qt.AlignmentFlag.AlignVCenter)
        step1_layout.addWidget(self.connection_banner)

        # 未終局の進行中対局がある場合の復帰ストリップ
        self.active_game_strip = QFrame(self.step_mode_page)
        self.active_game_strip.setProperty("panelRole", "activeGameStrip")
        strip_layout = QHBoxLayout(self.active_game_strip)
        strip_layout.setContentsMargins(14, 8, 14, 8)
        strip_layout.setSpacing(10)

        self.active_game_strip_label = QLabel("進行中の対局があります", self.active_game_strip)
        self.active_game_strip_label.setProperty("labelRole", "activeGameStripText")
        self.active_game_strip_label.setWordWrap(True)
        strip_layout.addWidget(self.active_game_strip_label, 1)

        self.resume_game_button = QPushButton("進行中の対局に戻る", self.active_game_strip)
        self.resume_game_button.setProperty("btnRole", "secondary")
        self.resume_game_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.resume_game_button.setMinimumHeight(32)
        self.resume_game_button.setVisible(False)
        self.resume_game_button.clicked.connect(self.resume_game_requested.emit)
        strip_layout.addWidget(self.resume_game_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.active_game_strip.setVisible(False)
        step1_layout.addWidget(self.active_game_strip)

        # 対等な大型 2 択モードカード（優劣・推奨バッジ禁止: CN-COACH-001）
        mode_section = QVBoxLayout()
        mode_section.setSpacing(8)
        self.mode_heading = QLabel("対局モードを選択", self.step_mode_page)
        self.mode_heading.setProperty("labelRole", "sectionTitle")
        mode_section.addWidget(self.mode_heading)

        mode_cards_row = QHBoxLayout()
        mode_cards_row.setSpacing(14)

        (
            self.normal_mode_card,
            self._normal_mode_title_label,
            self._normal_mode_subtitle_label,
        ) = _build_mode_card(
            title="通常対局",
            subtitle="あなた vs AI キャラ\n自由に対話しながら真剣勝負",
            icon_name="match_normal",
            parent=self.step_mode_page,
        )
        self.normal_mode_card.clicked.connect(lambda: self._on_mode_card_clicked(GameMode.NORMAL))
        mode_cards_row.addWidget(self.normal_mode_card, 1)

        (
            self.coaching_mode_card,
            self._coaching_mode_title_label,
            self._coaching_mode_subtitle_label,
        ) = _build_mode_card(
            title="コーチングモード",
            subtitle="あなた ＋ コーチ vs 将棋 BOT\n悪手チェックやヒントで一緒に上達",
            icon_name="coaching",
            parent=self.step_mode_page,
        )
        self.coaching_mode_card.clicked.connect(
            lambda: self._on_mode_card_clicked(GameMode.COACHING)
        )
        mode_cards_row.addWidget(self.coaching_mode_card, 1)

        mode_section.addLayout(mode_cards_row)
        step1_layout.addLayout(mode_section)

        # 「同じ設定ですぐ開始」＋「直前を振り返る」＋直前対局サマリー統合カード（案 A）
        self.quick_start_frame = QFrame(self.step_mode_page)
        self.quick_start_frame.setProperty("panelRole", "quickStartChip")
        qs_root = QVBoxLayout(self.quick_start_frame)
        qs_root.setContentsMargins(14, 8, 14, 8)
        qs_root.setSpacing(7)

        qs_layout = QHBoxLayout()
        qs_layout.setContentsMargins(0, 0, 0, 0)
        qs_layout.setSpacing(10)

        qs_text_col = QVBoxLayout()
        qs_text_col.setSpacing(2)
        self.quick_start_caption_label = QLabel("前回の設定", self.quick_start_frame)
        self.quick_start_caption_label.setProperty("labelRole", "quickStartCaption")
        qs_text_col.addWidget(self.quick_start_caption_label)

        self.quick_start_summary_label = QLabel("", self.quick_start_frame)
        self.quick_start_summary_label.setProperty("labelRole", "quickStartSummary")
        self.quick_start_summary_label.setTextFormat(Qt.TextFormat.PlainText)
        self.quick_start_summary_label.setWordWrap(True)
        qs_text_col.addWidget(self.quick_start_summary_label)
        qs_layout.addLayout(qs_text_col, 1)

        qs_buttons_row = QHBoxLayout()
        qs_buttons_row.setContentsMargins(0, 0, 0, 0)
        qs_buttons_row.setSpacing(8)

        self.review_latest_button = QPushButton("直前を振り返る", self.quick_start_frame)
        self.review_latest_button.setProperty("btnRole", "secondary")
        self.review_latest_button.setCursor(Qt.CursorShape.PointingHandCursor)
        apply_button_icon(
            self.review_latest_button, "history", color_token="text-primary", size_px=15
        )
        self.review_latest_button.clicked.connect(self._on_review_latest_clicked)
        qs_buttons_row.addWidget(self.review_latest_button, 0, Qt.AlignmentFlag.AlignVCenter)

        self.quick_start_button = QPushButton("同じ設定ですぐ開始", self.quick_start_frame)
        self.quick_start_button.setProperty("btnRole", "quickStartChip")
        self.quick_start_button.setCursor(Qt.CursorShape.PointingHandCursor)
        apply_button_icon(
            self.quick_start_button,
            "arrow_right",
            color_token="status-connected-text",
            size_px=14,
        )
        self.quick_start_button.clicked.connect(self._on_quick_start_clicked)
        qs_buttons_row.addWidget(self.quick_start_button, 0, Qt.AlignmentFlag.AlignVCenter)

        qs_layout.addLayout(qs_buttons_row)
        qs_root.addLayout(qs_layout)

        qs_divider = QFrame(self.quick_start_frame)
        qs_divider.setProperty("panelRole", "quickStartDivider")
        qs_divider.setFixedHeight(1)
        qs_root.addWidget(qs_divider)

        latest_row = QHBoxLayout()
        latest_row.setContentsMargins(0, 0, 0, 0)
        latest_row.setSpacing(8)

        self.latest_match_caption_label = QLabel("直前の対局", self.quick_start_frame)
        self.latest_match_caption_label.setProperty("labelRole", "quickStartCaption")
        latest_row.addWidget(self.latest_match_caption_label, 0, Qt.AlignmentFlag.AlignVCenter)

        self.latest_match_source_badge = QLabel("外部 .kif", self.quick_start_frame)
        self.latest_match_source_badge.setProperty("badgeRole", "sourceKif")
        self.latest_match_source_badge.setVisible(False)
        latest_row.addWidget(self.latest_match_source_badge, 0, Qt.AlignmentFlag.AlignVCenter)

        self.latest_match_summary_label = QLabel("", self.quick_start_frame)
        self.latest_match_summary_label.setProperty("labelRole", "latestMatchSummary")
        self.latest_match_summary_label.setTextFormat(Qt.TextFormat.PlainText)
        self.latest_match_summary_label.setWordWrap(True)
        latest_row.addWidget(self.latest_match_summary_label, 1, Qt.AlignmentFlag.AlignVCenter)

        self.open_history_link_button = QPushButton(
            "対局履歴一覧を見る",
            self.quick_start_frame,
        )
        self.open_history_link_button.setProperty("btnRole", "textLink")
        self.open_history_link_button.setCursor(Qt.CursorShape.PointingHandCursor)
        apply_button_icon(
            self.open_history_link_button,
            "arrow_right",
            color_token="accent-primary",
            size_px=13,
        )
        self.open_history_link_button.clicked.connect(self.open_history_requested.emit)
        latest_row.addWidget(self.open_history_link_button, 0, Qt.AlignmentFlag.AlignVCenter)

        qs_root.addLayout(latest_row)
        step1_layout.addWidget(self.quick_start_frame)
        step1_layout.addStretch(1)

        self.wizard_stack.addWidget(self.step_mode_page)

        # ===== Step 2: 相手 / コーチ選択（ギャラリー構成） =====
        self.step_persona_page = QWidget(self.wizard_stack)
        step2_layout = QVBoxLayout(self.step_persona_page)
        step2_layout.setContentsMargins(0, 2, 0, 0)
        step2_layout.setSpacing(8)

        persona_header_col = QVBoxLayout()
        persona_header_col.setSpacing(2)
        self.persona_heading = QLabel("対局相手を選択", self.step_persona_page)
        self.persona_heading.setProperty("labelRole", "sectionTitle")
        persona_header_col.addWidget(self.persona_heading)

        self.persona_subtitle_label = QLabel(
            "アイコンをクリックすると左の立ち絵が切り替わります。試し聴きやカスタム作成も可能です。",
            self.step_persona_page,
        )
        self.persona_subtitle_label.setProperty("labelRole", "muted")
        self.persona_subtitle_label.setWordWrap(True)
        persona_header_col.addWidget(self.persona_subtitle_label)
        step2_layout.addLayout(persona_header_col)

        self.persona_selector = PersonaSelectorWidget(
            initial_settings=initial_persona_settings,
            persona_store=persona_store,
            asset_loader=asset_loader,
            gallery=True,
            parent=self.step_persona_page,
        )
        self.persona_selector.settings_changed.connect(self._on_persona_settings_changed)
        step2_layout.addWidget(self.persona_selector)
        step2_layout.addStretch(1)

        step2_footer = QHBoxLayout()
        step2_footer.setSpacing(10)
        self.back_to_mode_button = QPushButton("モードに戻る", self.step_persona_page)
        self.back_to_mode_button.setProperty("btnRole", "secondary")
        self.back_to_mode_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.back_to_mode_button.setMinimumHeight(38)
        apply_button_icon(
            self.back_to_mode_button, "arrow_left", color_token="text-primary", size_px=14
        )
        self.back_to_mode_button.clicked.connect(lambda: self.go_to_step(WIZARD_STEP_MODE))
        step2_footer.addWidget(self.back_to_mode_button)
        step2_footer.addStretch(1)

        self.next_to_confirm_button = QPushButton(
            "次へ: 手番・強さを選ぶ",
            self.step_persona_page,
        )
        apply_button_icon(
            self.next_to_confirm_button,
            "arrow_right",
            color_token="text-on-accent",
            size_px=14,
        )
        self.next_to_confirm_button.setProperty("btnRole", "primary")
        self.next_to_confirm_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.next_to_confirm_button.setMinimumHeight(38)
        self.next_to_confirm_button.clicked.connect(lambda: self.go_to_step(WIZARD_STEP_CONFIRM))
        step2_footer.addWidget(self.next_to_confirm_button)
        step2_layout.addLayout(step2_footer)

        self.wizard_stack.addWidget(self.step_persona_page)

        # ===== Step 3: 手番・強さ・確認 =====
        self.step_confirm_page = QWidget(self.wizard_stack)
        step3_layout = QVBoxLayout(self.step_confirm_page)
        step3_layout.setContentsMargins(0, 2, 0, 0)
        step3_layout.setSpacing(10)

        # 先後手番カード
        turn_section = QVBoxLayout()
        turn_section.setSpacing(6)
        self.turn_heading = QLabel("あなたの担当手番を選択", self.step_confirm_page)
        self.turn_heading.setProperty("labelRole", "sectionTitle")
        turn_section.addWidget(self.turn_heading)

        turn_cards_row = QHBoxLayout()
        turn_cards_row.setSpacing(12)

        self.sente_card = QPushButton(
            "☗ 先手（あなた）\nあなたが初手を指します",
            self.step_confirm_page,
        )
        self.sente_card.setProperty("btnRole", "turnCard")
        self.sente_card.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sente_card.setMinimumHeight(64)
        self.sente_card.clicked.connect(lambda: self.set_selected_turn(Turn.SENTE))
        turn_cards_row.addWidget(self.sente_card, 1)

        self.gote_card = QPushButton(
            "☖ 後手（あなた）\nAI エージェントが初手を指します",
            self.step_confirm_page,
        )
        self.gote_card.setProperty("btnRole", "turnCard")
        self.gote_card.setCursor(Qt.CursorShape.PointingHandCursor)
        self.gote_card.setMinimumHeight(64)
        self.gote_card.clicked.connect(lambda: self.set_selected_turn(Turn.GOTE))
        turn_cards_row.addWidget(self.gote_card, 1)

        turn_section.addLayout(turn_cards_row)
        step3_layout.addLayout(turn_section)

        # 強さ 3 択カード
        strength_section = QVBoxLayout()
        strength_section.setSpacing(6)
        self.strength_heading = QLabel("AI の強さを選択", self.step_confirm_page)
        self.strength_heading.setProperty("labelRole", "sectionTitle")
        strength_section.addWidget(self.strength_heading)

        self.strength_selector = StrengthSelectorWidget(
            initial_level=initial_strength_level,
            compact=False,
            parent=self.step_confirm_page,
        )
        self.strength_selector.strength_level_changed.connect(self._on_strength_level_changed)
        strength_section.addWidget(self.strength_selector)
        step3_layout.addLayout(strength_section)

        # サポート頻度 3 択カード（コーチングモード選択時のみ表示: CN-COACH-001, CN-COACH-006）
        self.support_frequency_section = QWidget(self.step_confirm_page)
        freq_section = QVBoxLayout(self.support_frequency_section)
        freq_section.setContentsMargins(0, 0, 0, 0)
        freq_section.setSpacing(6)
        self.support_frequency_heading = QLabel(
            "サポート頻度を選択",
            self.support_frequency_section,
        )
        self.support_frequency_heading.setProperty("labelRole", "sectionTitle")
        freq_section.addWidget(self.support_frequency_heading)

        self.support_frequency_selector = SupportFrequencySelectorWidget(
            initial_frequency=initial_support_frequency,
            compact=False,
            parent=self.support_frequency_section,
        )
        self.support_frequency_selector.support_frequency_changed.connect(
            self._on_support_frequency_changed
        )
        freq_section.addWidget(self.support_frequency_selector)
        step3_layout.addWidget(self.support_frequency_section)

        # 最終サマリー帯
        self.summary_bar = QFrame(self.step_confirm_page)
        self.summary_bar.setProperty("panelRole", "wizardSummaryBar")
        summary_layout = QVBoxLayout(self.summary_bar)
        summary_layout.setContentsMargins(14, 9, 14, 9)
        summary_layout.setSpacing(2)

        self.summary_title_label = QLabel("対局内容の確認", self.summary_bar)
        self.summary_title_label.setProperty("labelRole", "wizardSummaryTitle")
        summary_layout.addWidget(self.summary_title_label)

        self.summary_detail_label = QLabel("", self.summary_bar)
        self.summary_detail_label.setProperty("labelRole", "wizardSummaryDetail")
        self.summary_detail_label.setTextFormat(Qt.TextFormat.PlainText)
        self.summary_detail_label.setWordWrap(True)
        summary_layout.addWidget(self.summary_detail_label)
        step3_layout.addWidget(self.summary_bar)

        # MCP 未接続時の安心案内
        self.offline_notice_frame = QFrame(self.step_confirm_page)
        self.offline_notice_frame.setProperty("panelRole", "offlineNotice")
        notice_layout = QHBoxLayout(self.offline_notice_frame)
        notice_layout.setContentsMargins(12, 7, 12, 7)
        self.offline_notice_icon_label = QLabel(self.offline_notice_frame)
        self.offline_notice_icon_label.setFixedSize(16, 16)
        self.offline_notice_icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        notice_layout.addWidget(self.offline_notice_icon_label)
        self.offline_notice_label = QLabel("", self.offline_notice_frame)
        self.offline_notice_label.setProperty("labelRole", "offlineNoticeText")
        self.offline_notice_label.setWordWrap(True)
        notice_layout.addWidget(self.offline_notice_label, 1)
        step3_layout.addWidget(self.offline_notice_frame)
        step3_layout.addStretch(1)

        # Step 3 フッター（戻る ＋ プライマリ開始ボタン）
        step3_footer = QHBoxLayout()
        step3_footer.setSpacing(12)
        self.back_to_persona_button = QPushButton("戻る", self.step_confirm_page)
        apply_button_icon(
            self.back_to_persona_button, "arrow_left", color_token="text-primary", size_px=14
        )
        self.back_to_persona_button.setProperty("btnRole", "secondary")
        self.back_to_persona_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.back_to_persona_button.setMinimumHeight(42)
        self.back_to_persona_button.clicked.connect(lambda: self.go_to_step(WIZARD_STEP_PERSONA))
        step3_footer.addWidget(self.back_to_persona_button)
        step3_footer.addStretch(1)

        self.start_game_button = QPushButton("対局を開始する", self.step_confirm_page)
        self.start_game_button.setProperty("btnRole", "primary")
        self.start_game_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.start_game_button.setMinimumHeight(44)
        self.start_game_button.setMinimumWidth(220)
        self.start_game_button.clicked.connect(self._on_start_clicked)
        step3_footer.addWidget(self.start_game_button)
        step3_layout.addLayout(step3_footer)

        self.wizard_stack.addWidget(self.step_confirm_page)

        center_row.addWidget(self.home_card, 100)
        center_row.addStretch(1)
        body_outer.addLayout(center_row)
        body_outer.addStretch(1)

        self.body_scroll.setWidget(body_container)
        root.addWidget(self.body_scroll, 1)

        self._last_start_config: HomeStartConfig = (
            initial_last_start_config
            if initial_last_start_config is not None
            else self.build_start_config()
        )
        self.set_selected_game_mode(self._selected_game_mode, emit=False)
        self.set_selected_turn(default_turn)
        self.set_history_state(history_count=0, latest_match=None)
        self.update_connection_info(mcp_info)
        self._refresh_summary_bar()
        self._refresh_quick_start_chip()
        self.go_to_step(WIZARD_STEP_MODE, reset_progress=True)

    @property
    def current_step(self) -> int:
        """現在表示中のウィザードステップ（0: モード / 1: 相手・コーチ / 2: 手番・強さ・確認）."""
        return self._current_step

    @property
    def last_start_config(self) -> HomeStartConfig:
        """Step 1 の「同じ設定ですぐ開始」チップが参照する前回開始設定を返す."""
        return self._last_start_config

    @property
    def quick_start_chip_text(self) -> str:
        """Step 1 の「同じ設定ですぐ開始」チップ向けの完全表示文言を返す."""
        persona = self._resolve_last_start_persona()
        return format_quick_start_chip_text(self._last_start_config, persona)

    def go_to_step(self, step: int, *, reset_progress: bool = False) -> None:
        """指定したウィザードステップ（0〜2）へ切り替える."""
        target = max(WIZARD_STEP_MODE, min(WIZARD_STEP_CONFIRM, int(step)))
        changed = target != self._current_step
        self._current_step = target
        if reset_progress:
            self._max_visited_step = target
        else:
            self._max_visited_step = max(self._max_visited_step, target)

        self.wizard_stack.setCurrentIndex(target)
        self._refresh_stepper()
        if target == WIZARD_STEP_CONFIRM:
            self._refresh_summary_bar()
            self._refresh_offline_notice()
        if changed:
            self.step_changed.emit(target)

    def set_last_start_config(
        self,
        config: HomeStartConfig,
        persona: AgentPersona | str | None = None,
    ) -> None:
        """前回対局開始設定を Step 1 の即開始チップへ反映する.

        キャラクター表示の単一情報源は `self.persona_selector` とし、
        明示 `persona` 引数は次のキャラクター変更までの暫定表示上書きとしてのみ扱う。
        """
        self._last_start_config = config
        self._last_start_persona = persona
        self._refresh_quick_start_chip()

    def _resolve_last_start_persona(self) -> AgentPersona | str:
        if self._last_start_persona is not None:
            return self._last_start_persona
        return self.persona_settings.resolve_active_persona()

    def _refresh_stepper(self) -> None:
        is_coaching = self._selected_game_mode is GameMode.COACHING
        self.step_persona_button.setText("② コーチ選択" if is_coaching else "② 相手選択")
        for idx, btn in enumerate(self.step_buttons):
            if idx < self._current_step:
                state = "done"
            elif idx == self._current_step:
                state = "active"
            else:
                state = "pending"
            btn.setProperty("stepState", state)
            btn.setEnabled(idx <= self._max_visited_step)
            refresh_widget_style(btn)

        for idx, conn in enumerate(self.step_connectors):
            conn.setProperty("done", "true" if idx < self._current_step else "false")
            refresh_widget_style(conn)

    def _refresh_summary_bar(self) -> None:
        summary = format_home_start_summary(
            self.build_start_config(),
            self.persona_settings.resolve_active_persona(),
        )
        self.summary_detail_label.setText(summary)

    def _refresh_quick_start_chip(self) -> None:
        persona = self._resolve_last_start_persona()
        summary = format_home_start_summary(self._last_start_config, persona)
        full_text = format_quick_start_chip_text(self._last_start_config, persona)
        self.quick_start_summary_label.setText(summary)
        self.quick_start_button.setToolTip(full_text)
        self.quick_start_button.setAccessibleName(full_text)

    def _refresh_offline_notice(self) -> None:
        state = resolve_connection_badge_state(self._info)
        if state == "connected":
            self.offline_notice_frame.setVisible(False)
            return
        if self._selected_game_mode is GameMode.COACHING:
            check_pm = load_svg_icon_pixmap(
                "check", color_token="status-connected-text", size_px=14
            )
            if not check_pm.isNull():
                self.offline_notice_icon_label.setPixmap(check_pm)
                self.offline_notice_icon_label.setVisible(True)
            else:
                self.offline_notice_icon_label.setVisible(False)
            self.offline_notice_label.setText(
                "MCP 未接続でも内蔵エンジン BOT とそのまま対局できます"
            )
        else:
            self.offline_notice_icon_label.clear()
            self.offline_notice_icon_label.setVisible(False)
            self.offline_notice_label.setText(
                "※ AI エージェント未接続のままでも盤面を開き、後から接続できます"
            )
        self.offline_notice_frame.setVisible(True)

    def _on_step_button_clicked(self, step: int) -> None:
        if step <= self._max_visited_step:
            self.go_to_step(step)

    def _on_mode_card_clicked(self, mode: GameMode) -> None:
        self.set_selected_game_mode(mode, emit=True)
        self.go_to_step(WIZARD_STEP_PERSONA)

    def _on_persona_settings_changed(self, settings: object) -> None:
        self._last_start_persona = None
        self._refresh_summary_bar()
        self._refresh_quick_start_chip()
        self.persona_settings_changed.emit(settings)

    def _on_strength_level_changed(self, level: object) -> None:
        self._refresh_summary_bar()
        self.strength_level_changed.emit(level)

    def _on_support_frequency_changed(self, frequency: object) -> None:
        self._refresh_summary_bar()
        self.support_frequency_changed.emit(frequency)

    @property
    def selected_game_mode(self) -> GameMode:
        """選択中の対局モード（通常対局／コーチングモード）を返す."""
        return self._selected_game_mode

    @property
    def selected_support_frequency(self) -> SupportFrequency:
        """現在ホーム画面で選択中のサポート頻度を返す."""
        return self.support_frequency_selector.support_frequency

    def set_support_frequency(
        self,
        frequency: SupportFrequency | str,
        *,
        emit: bool = False,
    ) -> None:
        """外部からのサポート頻度変更をホーム画面の選択 UI へ同期する."""
        self.support_frequency_selector.set_support_frequency(frequency, emit=emit)
        self._refresh_summary_bar()

    def set_selected_game_mode(self, mode: GameMode | str, *, emit: bool = False) -> None:
        """対局モード選択カードの選択状態とセクション見出し・ステッパー表示を更新する."""
        resolved = GameMode.from_raw(mode, default=DEFAULT_GAME_MODE)
        changed = resolved is not self._selected_game_mode
        self._selected_game_mode = resolved
        is_coaching = resolved is GameMode.COACHING

        normal_sel = "false" if is_coaching else "true"
        coaching_sel = "true" if is_coaching else "false"
        self.normal_mode_card.setProperty("selected", normal_sel)
        self._normal_mode_title_label.setProperty("selected", normal_sel)
        self._normal_mode_subtitle_label.setProperty("selected", normal_sel)
        self.coaching_mode_card.setProperty("selected", coaching_sel)
        self._coaching_mode_title_label.setProperty("selected", coaching_sel)
        self._coaching_mode_subtitle_label.setProperty("selected", coaching_sel)
        for widget in (
            self.normal_mode_card,
            self._normal_mode_title_label,
            self._normal_mode_subtitle_label,
            self.coaching_mode_card,
            self._coaching_mode_title_label,
            self._coaching_mode_subtitle_label,
        ):
            refresh_widget_style(widget)

        self.support_frequency_section.setVisible(is_coaching)
        self.persona_heading.setText("隣のコーチを選択" if is_coaching else "対局相手を選択")
        self.persona_subtitle_label.setText(
            "アイコンをクリックすると左の立ち絵が切り替わります。"
            "隣で助言してくれるコーチを選べます。"
            if is_coaching
            else "アイコンをクリックすると左の立ち絵が切り替わります。"
            "試し聴きやカスタム作成も可能です。"
        )
        self.strength_heading.setText(
            "対戦相手 BOT の強さを選択" if is_coaching else "AI の強さを選択"
        )
        self.gote_card.setText(
            "☖ 後手（あなた）\n将棋 BOT が初手を指します"
            if is_coaching
            else "☖ 後手（あなた）\nAI エージェントが初手を指します"
        )
        self.start_game_button.setText(
            "コーチング対局を開始する" if is_coaching else "対局を開始する"
        )
        self._refresh_stepper()
        self._refresh_summary_bar()
        self._refresh_offline_notice()

        if emit and changed:
            self.game_mode_changed.emit(self._selected_game_mode)

    def build_start_config(self) -> HomeStartConfig:
        """現在の選択内容から `HomeStartConfig` を生成する."""
        return HomeStartConfig(
            human_turn=self._selected_turn,
            game_mode=self._selected_game_mode,
            support_frequency=self.selected_support_frequency,
            strength_level=self.strength_level,
        )

    @property
    def selected_turn(self) -> Turn:
        """選択中の人間担当手番（先手／後手）を返す."""
        return self._selected_turn

    @property
    def connection_info(self) -> McpConnectionInfo | None:
        """現在表示中の MCP 接続情報を返す."""
        return self._info

    @property
    def has_active_game(self) -> bool:
        """進行中の対局へ復帰可能な状態かどうかを返す."""
        return self._has_active_game

    @property
    def history_count(self) -> int:
        """ヘッダー件数バッジに表示中の対局履歴件数を返す."""
        return self._history_count

    @property
    def latest_match_summary(self) -> LatestMatchSummary | None:
        """直前対局サマリー表示データを返す（0 件時は None）."""
        return self._latest_match

    def set_history_state(
        self,
        *,
        history_count: int,
        latest_match: LatestMatchSummary | None = None,
    ) -> None:
        """案 A の 4 状態（通常／復帰あり／0 件／直近外部 .kif）へ履歴表示を更新する."""
        count = max(0, int(history_count))
        effective_latest = latest_match if count > 0 else None
        self._history_count = count
        self._latest_match = effective_latest

        badge_text = format_history_count_badge(count)
        self.history_count_label.setText(badge_text)
        self.history_count_label.setProperty("empty", "true" if count == 0 else "false")
        refresh_widget_style(self.history_count_label)
        self.history_button.setAccessibleName(f"対局履歴（{count}件）")
        self.history_button.setToolTip(f"対局履歴一覧を開く（{count}件）")

        has_latest = effective_latest is not None
        self.review_latest_button.setEnabled(has_latest)
        if not has_latest:
            self.review_latest_button.setToolTip("まだ対局履歴がないため振り返りできません")
            self.review_latest_button.setAccessibleName("直前を振り返る（履歴なしのため無効）")
            self.latest_match_caption_label.setText("直前の対局")
            self.latest_match_source_badge.setVisible(False)
            self.latest_match_summary_label.setText(
                "まだ対局履歴がありません（対局後や .kif 読込後に振り返りできます）"
            )
            return

        assert effective_latest is not None
        if effective_latest.is_external_kif:
            self.latest_match_caption_label.setText("直近の棋譜")
            self.latest_match_source_badge.setText(
                (effective_latest.source_badge_text or "").strip() or "外部 .kif"
            )
            self.latest_match_source_badge.setVisible(True)
            self.review_latest_button.setToolTip("直近に読み込んだ外部 .kif を振り返る")
            self.review_latest_button.setAccessibleName("直近の外部 .kif を振り返る")
        else:
            self.latest_match_caption_label.setText("直前の対局")
            self.latest_match_source_badge.setVisible(False)
            self.review_latest_button.setToolTip("直前の対局を振り返る")
            self.review_latest_button.setAccessibleName("直前の対局を振り返る")
        self.latest_match_summary_label.setText(effective_latest.summary_text)

    def _on_review_latest_clicked(self) -> None:
        if self._latest_match is not None and self._history_count > 0:
            self.review_latest_requested.emit()

    @property
    def persona_settings(self) -> PersonaSettings:
        """現在ホーム画面で選択中のキャラクター設定を返す."""
        return self.persona_selector.settings

    def set_persona_settings(self, settings: PersonaSettings) -> None:
        """外部からのキャラクター変更をホーム画面の選択 UI へ同期する."""
        self._last_start_persona = None
        self.persona_selector.set_settings(settings, emit=False)
        self._refresh_summary_bar()
        self._refresh_quick_start_chip()

    @property
    def strength_level(self) -> StrengthLevel:
        """現在ホーム画面で選択中の AI 強さレベルを返す."""
        return self.strength_selector.strength_level

    def set_strength_level(self, level: StrengthLevel | str) -> None:
        """外部からの強さ変更をホーム画面の選択 UI へ同期する."""
        self.strength_selector.set_strength_level(level, emit=False)
        self._refresh_summary_bar()

    def set_selected_turn(self, turn: Turn) -> None:
        """手番選択カードの選択状態を更新する."""
        self._selected_turn = turn
        self.sente_card.setProperty("selected", "true" if turn is Turn.SENTE else "false")
        self.gote_card.setProperty("selected", "true" if turn is Turn.GOTE else "false")
        refresh_widget_style(self.sente_card)
        refresh_widget_style(self.gote_card)
        self._refresh_summary_bar()

    def set_audio_muted(self, muted: bool) -> None:
        """ヘッダーのクイックミュートボタン表示を最新のミュート状態へ同期する."""
        self.audio_mute_button.setText("")
        apply_button_icon(
            self.audio_mute_button,
            "volume_off" if muted else "volume_on",
            color_token="status-error-text" if muted else "text-primary",
            size_px=16,
        )
        self.audio_mute_button.setProperty("muted", "true" if muted else "false")
        tooltip = "音声ミュートを解除" if muted else "音声をミュート"
        self.audio_mute_button.setToolTip(tooltip)
        self.audio_mute_button.setAccessibleName(tooltip)
        refresh_widget_style(self.audio_mute_button)

    def set_has_active_game(self, has_active: bool, *, summary: str | None = None) -> None:
        """進行中対局の有無に応じて Step 1 の復帰ストリップとボタン表示を切り替える."""
        self._has_active_game = has_active
        self.active_game_strip_label.setText("進行中の対局があります")
        if has_active and summary:
            self.resume_game_button.setText(f"進行中の対局に戻る（{summary}）")
        else:
            self.resume_game_button.setText("進行中の対局に戻る")
        self.active_game_strip.setVisible(has_active)
        self.resume_game_button.setVisible(has_active)

    def update_connection_info(self, info: McpConnectionInfo | None) -> None:
        """ヘッダーバッジ・Step 1 接続バナー・Step 3 オフライン安心案内を同期更新する."""
        self._info = info
        self.mcp_badge.update_connection_info(info)

        state = resolve_connection_badge_state(info)
        self.connection_banner.setProperty("statusCardRole", state)
        self.banner_title_label.setProperty("statusTextRole", state)
        self.banner_detail_label.setProperty("statusSubtextRole", state)

        if state == "connected" and info is not None:
            client_name = (info.connected_client_name or "").strip()
            if client_name:
                self.banner_title_label.setText(
                    f"AI エージェント接続済み（{client_name}）— 対局準備完了"
                )
            else:
                self.banner_title_label.setText("AI エージェント接続済み — 対局準備完了")
            self.banner_detail_label.setText(
                f"MCP サーバ稼働中（{info.host}:{info.port}）・"
                f"アクティブセッション: {info.active_session_count}"
            )
            self.banner_detail_label.setVisible(False)
            self._banner_layout.setContentsMargins(14, 7, 14, 7)
            self.open_mcp_button.setText("接続設定を確認")
        elif state == "waiting" and info is not None:
            self.banner_title_label.setText("AI エージェントの接続を待っています")
            self.banner_detail_label.setText(
                f"MCP サーバ稼働中 ({info.host}:{info.port}) ・ エージェント未接続"
            )
            self.banner_detail_label.setVisible(True)
            self._banner_layout.setContentsMargins(16, 10, 16, 10)
            self.open_mcp_button.setText("接続設定を開く")
        else:
            self.banner_title_label.setText("MCP サーバが停止しています")
            detail = (
                info.error_message
                if (info is not None and info.error_message)
                else "内蔵 MCP サーバを起動できませんでした。接続設定から詳細を確認してください。"
            )
            self.banner_detail_label.setText(detail)
            self.banner_detail_label.setVisible(True)
            self._banner_layout.setContentsMargins(16, 10, 16, 10)
            self.open_mcp_button.setText("エラー詳細・設定")

        refresh_widget_style(self.connection_banner)
        refresh_widget_style(self.banner_title_label)
        refresh_widget_style(self.banner_detail_label)
        self._refresh_offline_notice()

    def _on_quick_start_clicked(self) -> None:
        config = self._last_start_config
        self.start_game_config_requested.emit(config)
        self.start_game_requested.emit(config.human_turn)

    def _on_start_clicked(self) -> None:
        self.start_game_config_requested.emit(self.build_start_config())
        self.start_game_requested.emit(self._selected_turn)
