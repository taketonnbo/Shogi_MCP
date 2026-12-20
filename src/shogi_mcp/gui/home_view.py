"""和モダン ホーム / スタート画面ウィジェット (CN-PLAY-005, CN-PLAY-007, CN-PLAY-008)."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from shogi_mcp.application import (
    DEFAULT_STRENGTH_LEVEL,
    PersonaSettings,
    PersonaSettingsStore,
    StrengthLevel,
)
from shogi_mcp.domain import Turn
from shogi_mcp.gui.mcp_status_widget import (
    McpConnectionInfo,
    McpStatusBadge,
    refresh_widget_style,
    resolve_connection_badge_state,
)
from shogi_mcp.gui.persona_assets import PersonaAssetLoader
from shogi_mcp.gui.persona_selector_widget import PersonaSelectorWidget
from shogi_mcp.gui.strength_selector_widget import StrengthSelectorWidget


class HomeView(QWidget):
    """起動時ホーム画面（AI 接続バナー・先後手番選択カード・対局開始／復帰導線）."""

    start_game_requested = Signal(object)
    resume_game_requested = Signal()
    open_mcp_settings_requested = Signal()
    open_audio_settings_requested = Signal()
    toggle_mute_requested = Signal()
    persona_settings_changed = Signal(object)
    strength_level_changed = Signal(object)

    def __init__(
        self,
        mcp_info: McpConnectionInfo | None = None,
        *,
        default_turn: Turn = Turn.SENTE,
        initial_persona_settings: PersonaSettings | None = None,
        persona_store: PersonaSettingsStore | None = None,
        asset_loader: PersonaAssetLoader | None = None,
        initial_strength_level: StrengthLevel = DEFAULT_STRENGTH_LEVEL,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._selected_turn: Turn = default_turn
        self._info: McpConnectionInfo | None = None
        self._has_active_game = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 上部スリムヘッダー: アプリアイコン + タイトル + クリック可能な 3 段階バッジ
        header = QFrame(self)
        header.setProperty("panelRole", "slimHeader")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(20, 10, 20, 10)
        header_layout.setSpacing(10)

        self.app_icon_label = QLabel("☗", header)
        self.app_icon_label.setProperty("labelRole", "appIcon")
        header_layout.addWidget(self.app_icon_label)

        self.header_title_label = QLabel("Shogi_MCP — AI 対話将棋", header)
        self.header_title_label.setProperty("labelRole", "sectionTitle")
        header_layout.addWidget(self.header_title_label)
        header_layout.addStretch(1)

        self.audio_mute_button = QPushButton("🔊", header)
        self.audio_mute_button.setProperty("btnRole", "audioMute")
        self.audio_mute_button.setProperty("muted", "false")
        self.audio_mute_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.audio_mute_button.setToolTip("音声をミュート")
        self.audio_mute_button.setAccessibleName("音声をミュート")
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

        # 中央カード領域（ウィンドウ高さに依存せず崩れないスクロール対応）
        self.body_scroll = QScrollArea(self)
        self.body_scroll.setProperty("scrollRole", "homeScroll")
        self.body_scroll.setWidgetResizable(True)
        self.body_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.body_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        body_container = QWidget(self.body_scroll)
        body_outer = QVBoxLayout(body_container)
        body_outer.setContentsMargins(24, 18, 24, 18)
        body_outer.addStretch(1)

        center_row = QHBoxLayout()
        center_row.addStretch(1)

        self.home_card = QFrame(body_container)
        self.home_card.setProperty("panelRole", "homeCard")
        self.home_card.setMinimumWidth(560)
        self.home_card.setMaximumWidth(740)
        card_layout = QVBoxLayout(self.home_card)
        card_layout.setContentsMargins(26, 22, 26, 22)
        card_layout.setSpacing(16)

        # タイトル領域
        title_box = QVBoxLayout()
        title_box.setSpacing(4)
        self.hero_title_label = QLabel("Shogi_MCP", self.home_card)
        self.hero_title_label.setProperty("labelRole", "heroTitle")
        self.hero_title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title_box.addWidget(self.hero_title_label)

        self.hero_subtitle_label = QLabel(
            "AI エージェントと MCP 経由で対話しながら楽しむ本将棋",
            self.home_card,
        )
        self.hero_subtitle_label.setProperty("labelRole", "heroSubtitle")
        self.hero_subtitle_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hero_subtitle_label.setWordWrap(True)
        title_box.addWidget(self.hero_subtitle_label)
        card_layout.addLayout(title_box)

        # カード上部: AI 接続ステータスバナー（琥珀／緑／赤）
        self.connection_banner = QFrame(self.home_card)
        self.connection_banner.setProperty("statusCardRole", "error")
        banner_layout = QHBoxLayout(self.connection_banner)
        banner_layout.setContentsMargins(16, 12, 16, 12)
        banner_layout.setSpacing(12)

        banner_text_col = QVBoxLayout()
        banner_text_col.setSpacing(3)
        self.banner_title_label = QLabel("", self.connection_banner)
        self.banner_title_label.setProperty("statusTextRole", "error")
        self.banner_title_label.setWordWrap(True)
        banner_text_col.addWidget(self.banner_title_label)

        self.banner_detail_label = QLabel("", self.connection_banner)
        self.banner_detail_label.setProperty("statusSubtextRole", "error")
        self.banner_detail_label.setWordWrap(True)
        banner_text_col.addWidget(self.banner_detail_label)
        banner_layout.addLayout(banner_text_col, 1)

        self.open_mcp_button = QPushButton("接続設定を開く", self.connection_banner)
        self.open_mcp_button.setProperty("btnRole", "secondary")
        self.open_mcp_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_mcp_button.clicked.connect(self.open_mcp_settings_requested.emit)
        banner_layout.addWidget(self.open_mcp_button, 0, Qt.AlignmentFlag.AlignVCenter)

        card_layout.addWidget(self.connection_banner)

        # 手番選択セクション（2 枚のカードボタン）
        turn_section = QVBoxLayout()
        turn_section.setSpacing(8)
        turn_heading = QLabel("あなたの担当手番を選択", self.home_card)
        turn_heading.setProperty("labelRole", "sectionTitle")
        turn_section.addWidget(turn_heading)

        turn_cards_row = QHBoxLayout()
        turn_cards_row.setSpacing(12)

        self.sente_card = QPushButton(
            "☗ 先手（あなた）\nあなたが初手を指します",
            self.home_card,
        )
        self.sente_card.setProperty("btnRole", "turnCard")
        self.sente_card.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sente_card.setMinimumHeight(76)
        self.sente_card.clicked.connect(lambda: self.set_selected_turn(Turn.SENTE))
        turn_cards_row.addWidget(self.sente_card, 1)

        self.gote_card = QPushButton(
            "☖ 後手（あなた）\nAI エージェントが初手を指します",
            self.home_card,
        )
        self.gote_card.setProperty("btnRole", "turnCard")
        self.gote_card.setCursor(Qt.CursorShape.PointingHandCursor)
        self.gote_card.setMinimumHeight(76)
        self.gote_card.clicked.connect(lambda: self.set_selected_turn(Turn.GOTE))
        turn_cards_row.addWidget(self.gote_card, 1)

        turn_section.addLayout(turn_cards_row)
        card_layout.addLayout(turn_section)

        # キャラクター選択セクション（アリス・セバスチャン・かなで・カスタム・標準）
        persona_section = QVBoxLayout()
        persona_section.setSpacing(8)
        persona_heading = QLabel("対局相手を選択", self.home_card)
        persona_heading.setProperty("labelRole", "sectionTitle")
        persona_section.addWidget(persona_heading)

        self.persona_selector = PersonaSelectorWidget(
            initial_settings=initial_persona_settings,
            persona_store=persona_store,
            asset_loader=asset_loader,
            parent=self.home_card,
        )
        self.persona_selector.settings_changed.connect(self.persona_settings_changed.emit)
        persona_section.addWidget(self.persona_selector)
        card_layout.addLayout(persona_section)

        # AI の強さ選択セクション（梅・竹・松: CN-PLAY-008, CN-ENG-005）
        strength_section = QVBoxLayout()
        strength_section.setSpacing(8)
        strength_heading = QLabel("AI の強さを選択", self.home_card)
        strength_heading.setProperty("labelRole", "sectionTitle")
        strength_section.addWidget(strength_heading)

        self.strength_selector = StrengthSelectorWidget(
            initial_level=initial_strength_level,
            compact=False,
            parent=self.home_card,
        )
        self.strength_selector.strength_level_changed.connect(self.strength_level_changed.emit)
        strength_section.addWidget(self.strength_selector)
        card_layout.addLayout(strength_section)

        # アクションボタン領域（プライマリ「対局を開始する」＋条件付き「進行中の対局に戻る」）
        action_box = QVBoxLayout()
        action_box.setSpacing(10)

        self.start_game_button = QPushButton("対局を開始する", self.home_card)
        self.start_game_button.setProperty("btnRole", "primary")
        self.start_game_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.start_game_button.setMinimumHeight(44)
        self.start_game_button.clicked.connect(self._on_start_clicked)
        action_box.addWidget(self.start_game_button)

        self.resume_game_button = QPushButton("進行中の対局に戻る", self.home_card)
        self.resume_game_button.setProperty("btnRole", "secondary")
        self.resume_game_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.resume_game_button.setMinimumHeight(38)
        self.resume_game_button.setVisible(False)
        self.resume_game_button.clicked.connect(self.resume_game_requested.emit)
        action_box.addWidget(self.resume_game_button)

        card_layout.addLayout(action_box)

        center_row.addWidget(self.home_card)
        center_row.addStretch(1)
        body_outer.addLayout(center_row)
        body_outer.addStretch(1)

        self.body_scroll.setWidget(body_container)
        root.addWidget(self.body_scroll, 1)

        self.set_selected_turn(default_turn)
        self.update_connection_info(mcp_info)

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
    def persona_settings(self) -> PersonaSettings:
        """現在ホーム画面で選択中のキャラクター設定を返す."""
        return self.persona_selector.settings

    def set_persona_settings(self, settings: PersonaSettings) -> None:
        """外部からのキャラクター変更をホーム画面の選択 UI へ同期する."""
        self.persona_selector.set_settings(settings, emit=False)

    @property
    def strength_level(self) -> StrengthLevel:
        """現在ホーム画面で選択中の AI 強さレベルを返す."""
        return self.strength_selector.strength_level

    def set_strength_level(self, level: StrengthLevel | str) -> None:
        """外部からの強さ変更をホーム画面の選択 UI へ同期する."""
        self.strength_selector.set_strength_level(level, emit=False)

    def set_selected_turn(self, turn: Turn) -> None:
        """手番選択カードの選択状態を更新する."""
        self._selected_turn = turn
        self.sente_card.setProperty("selected", "true" if turn is Turn.SENTE else "false")
        self.gote_card.setProperty("selected", "true" if turn is Turn.GOTE else "false")
        refresh_widget_style(self.sente_card)
        refresh_widget_style(self.gote_card)

    def set_audio_muted(self, muted: bool) -> None:
        """ヘッダーのクイックミュートボタン表示を最新のミュート状態へ同期する."""
        self.audio_mute_button.setText("🔇" if muted else "🔊")
        self.audio_mute_button.setProperty("muted", "true" if muted else "false")
        tooltip = "音声ミュートを解除" if muted else "音声をミュート"
        self.audio_mute_button.setToolTip(tooltip)
        self.audio_mute_button.setAccessibleName(tooltip)
        refresh_widget_style(self.audio_mute_button)

    def set_has_active_game(self, has_active: bool, *, summary: str | None = None) -> None:
        """進行中対局の有無に応じて「進行中の対局に戻る」ボタンの表示を切り替える."""
        self._has_active_game = has_active
        if has_active and summary:
            self.resume_game_button.setText(f"進行中の対局に戻る（{summary}）")
        else:
            self.resume_game_button.setText("進行中の対局に戻る")
        self.resume_game_button.setVisible(has_active)

    def update_connection_info(self, info: McpConnectionInfo | None) -> None:
        """ヘッダーバッジと AI 接続ステータスバナーを 3 状態へ同期更新する."""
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
                    f"AI エージェント接続済み ({client_name}) — 対局準備 OK ✓"
                )
            else:
                self.banner_title_label.setText("AI エージェント接続済み — 対局準備 OK ✓")
            self.banner_detail_label.setText(
                f"MCP サーバ稼働中 ({info.host}:{info.port}) ・ "
                f"アクティブセッション: {info.active_session_count}"
            )
            self.open_mcp_button.setText("接続設定を確認")
        elif state == "waiting" and info is not None:
            self.banner_title_label.setText("AI エージェントの接続を待っています")
            self.banner_detail_label.setText(
                f"MCP サーバ稼働中 ({info.host}:{info.port}) ・ エージェント未接続"
            )
            self.open_mcp_button.setText("接続設定を開く")
        else:
            self.banner_title_label.setText("MCP サーバが停止しています")
            detail = (
                info.error_message
                if (info is not None and info.error_message)
                else "内蔵 MCP サーバを起動できませんでした。接続設定から詳細を確認してください。"
            )
            self.banner_detail_label.setText(detail)
            self.open_mcp_button.setText("エラー詳細・設定")

        refresh_widget_style(self.connection_banner)
        refresh_widget_style(self.banner_title_label)
        refresh_widget_style(self.banner_detail_label)

    def _on_start_clicked(self) -> None:
        self.start_game_requested.emit(self._selected_turn)
