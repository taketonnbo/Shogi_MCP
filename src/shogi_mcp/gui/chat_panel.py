"""吹き出し形式の対話チャットパネルウィジェット (CN-PLAY-004, CN-PLAY-007, CN-PLAY-INV-003)."""

from __future__ import annotations

import time
from enum import StrEnum

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QSettings, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFocusEvent,
    QFont,
    QFontMetrics,
    QHideEvent,
    QIcon,
    QInputMethodEvent,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPixmap,
    QResizeEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from shogi_mcp.application import (
    DEFAULT_SUPPORT_FREQUENCY,
    AgentPersona,
    SupportFrequency,
    get_default_persona,
)
from shogi_mcp.domain import ChatMessage, Participant, PersonaExpression, normalize_expression
from shogi_mcp.gui.icons import load_svg_icon, load_svg_icon_pixmap
from shogi_mcp.gui.mcp_status_widget import McpConnectionInfo
from shogi_mcp.gui.persona_assets import PersonaAssetLoader
from shogi_mcp.gui.theme import token_color

CHAT_FONT_SIZE_SETTINGS_KEY = "chat/font_size"
CHAT_AVATAR_SIZE_SETTINGS_KEY = "chat/avatar_size"
_SETTINGS_ORGANIZATION = "Shogi_MCP"
_SETTINGS_APPLICATION = "Shogi_MCP"

COACHING_QUICK_QUESTIONS: tuple[str, ...] = (
    "相手の狙いは？",
    "次に何を目指す？",
    "別の手だとどうなる？",
)


class ChatAvatarSize(StrEnum):
    """対話チャット吹き出し横アイコンの 3 段階サイズプリセット（案 A）."""

    SMALL = "small"
    MEDIUM = "medium"
    LARGE = "large"

    @property
    def label(self) -> str:
        """UI ボタン表示用の短縮日本語ラベルを返す."""
        return _AVATAR_SIZE_SPECS[self][0]

    @property
    def image_px(self) -> int:
        """丸形アイコン画像の表示直径（px）を返す."""
        return _AVATAR_SIZE_SPECS[self][1]

    @property
    def button_px(self) -> int:
        """丸形アイコンボタンの外形サイズ（px）を返す."""
        return _AVATAR_SIZE_SPECS[self][2]

    @classmethod
    def from_value(cls, value: object) -> ChatAvatarSize:
        """保存値からプリセットを復元し、不正値・未保存時は MEDIUM へフォールバックする."""
        if isinstance(value, cls):
            return value
        if isinstance(value, str):
            normalized = value.strip().lower()
            for member in cls:
                if member.value == normalized:
                    return member
        return cls.MEDIUM


_AVATAR_SIZE_SPECS: dict[ChatAvatarSize, tuple[str, int, int]] = {
    ChatAvatarSize.SMALL: ("小", 36, 40),
    ChatAvatarSize.MEDIUM: ("中", 52, 56),
    ChatAvatarSize.LARGE: ("大", 72, 76),
}


class ChatFontSize(StrEnum):
    """対話チャットの 4 段階文字サイズプリセット."""

    SMALL = "small"
    MEDIUM = "medium"
    LARGE = "large"
    XLARGE = "xlarge"

    @property
    def label(self) -> str:
        """UI ボタン表示用の短縮日本語ラベルを返す."""
        return _FONT_SIZE_SPECS[self][0]

    @property
    def body_px(self) -> int:
        """吹き出し本文および入力欄のフォントサイズ（px）を返す."""
        return _FONT_SIZE_SPECS[self][1]

    @property
    def meta_px(self) -> int:
        """送信者・時刻・指し手タグのフォントサイズ（px）を返す."""
        return max(11, round(self.body_px * 0.78))

    @classmethod
    def from_value(cls, value: object) -> ChatFontSize:
        """保存値からプリセットを復元し、不正値・未保存時は MEDIUM へフォールバックする."""
        if isinstance(value, cls):
            return value
        if isinstance(value, str):
            normalized = value.strip().lower()
            for member in cls:
                if member.value == normalized:
                    return member
        return cls.MEDIUM


_FONT_SIZE_SPECS: dict[ChatFontSize, tuple[str, int]] = {
    ChatFontSize.SMALL: ("小", 13),
    ChatFontSize.MEDIUM: ("中", 15),
    ChatFontSize.LARGE: ("大", 17),
    ChatFontSize.XLARGE: ("特大", 20),
}


def _apply_pixel_font(widget: QWidget, pixel_size: int, *, bold: bool = False) -> None:
    """ウィジェットへピクセル指定フォントを適用する."""
    font = QFont(widget.font())
    font.setPixelSize(pixel_size)
    if bold:
        font.setBold(True)
    widget.setFont(font)


def _repolish(widget: QWidget) -> None:
    """動的プロパティ変更後に QSS スタイルを再適用する."""
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
    widget.update()


def _render_paper_plane_pixmap(color: QColor, size: int = 16, dpr: float = 2.0) -> QPixmap:
    """高 DPI 対応の紙飛行機アイコンを QPainter で描画する."""
    px = max(1, int(round(size * dpr)))
    pixmap = QPixmap(px, px)
    pixmap.setDevicePixelRatio(dpr)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(color)

    # 右上向きの紙飛行機シルエット（中心スリット付き）
    s = float(size)
    path = QPainterPath()
    path.moveTo(QPointF(s * 0.12, s * 0.46))
    path.lineTo(QPointF(s * 0.90, s * 0.14))
    path.lineTo(QPointF(s * 0.64, s * 0.88))
    path.lineTo(QPointF(s * 0.45, s * 0.59))
    path.lineTo(QPointF(s * 0.78, s * 0.27))
    path.lineTo(QPointF(s * 0.38, s * 0.54))
    path.closeSubpath()
    painter.drawPath(path)
    painter.end()
    return pixmap


def _build_send_icon() -> QIcon:
    """送信ピルボタン用の紙飛行機 QIcon（通常・無効状態）を共通 SVG ローダーから生成する."""
    icon = load_svg_icon(
        "send",
        color_token="text-on-accent",
        disabled_token="text-disabled",
        size_px=18,
    )
    if not icon.isNull():
        return icon
    fallback = QIcon()
    fallback.addPixmap(
        _render_paper_plane_pixmap(token_color("text-on-accent")),
        QIcon.Mode.Normal,
        QIcon.State.Off,
    )
    fallback.addPixmap(
        _render_paper_plane_pixmap(token_color("text-disabled")),
        QIcon.Mode.Disabled,
        QIcon.State.Off,
    )
    return fallback


class ChatInputEdit(QPlainTextEdit):
    """Enter 送信・Shift+Enter 改行・IME 変換保護・フォーカス通知を備えた複数行入力欄."""

    submit_requested = Signal()
    focus_changed = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._is_composing = False
        self._placeholder_text = "AI エージェントへメッセージを入力…"
        self.setProperty("inputRole", "chatInput")
        super().setPlaceholderText(self._placeholder_text)
        self.setTabChangesFocus(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def setPlaceholderText(self, placeholderText: str) -> None:
        """プレースホルダー文言を更新し、IME 未確定中でなければ即時反映する."""
        self._placeholder_text = placeholderText
        self._sync_placeholder_visibility()

    def _sync_placeholder_visibility(self) -> None:
        """IME 変換未確定中（preedit）はプレースホルダーを隠し文字の二重表示を防ぐ."""
        expected = "" if self._is_composing else self._placeholder_text
        if self.placeholderText() != expected:
            super().setPlaceholderText(expected)

    def text(self) -> str:
        """入力中のプレーンテキストを返す（単一行 API 互換ヘルパー）."""
        return self.toPlainText()

    def setText(self, text: str) -> None:
        """入力テキストを設定する（単一行 API 互換ヘルパー）."""
        self.setPlainText(text)

    def update_height_for_font(self, body_px: int) -> None:
        """現在の文字サイズに応じて 3 行相当の入力欄高さを再計算する."""
        line_height = max(self.fontMetrics().lineSpacing(), int(round(body_px * 1.45)))
        margins = self.contentsMargins()
        doc_margin = int(round(self.document().documentMargin() * 2))
        target_height = line_height * 3 + margins.top() + margins.bottom() + doc_margin + 8
        self.setFixedHeight(target_height)

    def inputMethodEvent(self, e: QInputMethodEvent) -> None:
        """IME 変換未確定中を追跡し、誤送信とプレースホルダー重複表示を防ぐ."""
        self._is_composing = bool(e.preeditString())
        self._sync_placeholder_visibility()
        super().inputMethodEvent(e)

    def keyPressEvent(self, e: QKeyEvent) -> None:
        """Enter で送信、Shift+Enter で改行、IME 変換中は通常処理を優先する."""
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if self._is_composing:
                super().keyPressEvent(e)
                return
            modifiers = e.modifiers()
            if modifiers & Qt.KeyboardModifier.ShiftModifier:
                self.insertPlainText("\n")
                e.accept()
                return
            if modifiers in (
                Qt.KeyboardModifier.NoModifier,
                Qt.KeyboardModifier.KeypadModifier,
            ):
                e.accept()
                self.submit_requested.emit()
                return
        super().keyPressEvent(e)

    def focusInEvent(self, e: QFocusEvent) -> None:
        """フォーカス取得時に親コンポーザーカードへ通知する."""
        super().focusInEvent(e)
        self.focus_changed.emit(True)

    def focusOutEvent(self, e: QFocusEvent) -> None:
        """フォーカス喪失時に IME 状態を初期化し親コンポーザーカードへ通知する."""
        if self._is_composing:
            self._is_composing = False
            self._sync_placeholder_visibility()
        super().focusOutEvent(e)
        self.focus_changed.emit(False)


class ChatBubbleCard(QFrame):
    """1 件の対話メッセージを吹き出しカードとして描画するウィジェット."""

    def __init__(
        self,
        message: ChatMessage,
        parent: QWidget | None = None,
        *,
        body_px: int = ChatFontSize.MEDIUM.body_px,
        meta_px: int = ChatFontSize.MEDIUM.meta_px,
        agent_display_name: str = "AI エージェント",
    ) -> None:
        super().__init__(parent)
        self._message = message
        self._role = "human" if message.sender is Participant.HUMAN else "agent"
        self.setProperty("bubbleRole", self._role)
        self.setProperty("chatRole", self._role)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 9)
        layout.setSpacing(4)

        header_row = QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 0)
        header_row.setSpacing(6)

        sender_name = "あなた" if message.sender is Participant.HUMAN else agent_display_name
        self.sender_label = QLabel(sender_name, self)
        self.sender_label.setProperty(
            "labelRole",
            "bubbleSenderHuman" if message.sender is Participant.HUMAN else "bubbleSenderAgent",
        )
        header_row.addWidget(self.sender_label)

        self.move_tag_label: QLabel | None = None
        move_display = message.move_ja or message.move_usi
        if move_display:
            tag = QLabel(f"指し手: {move_display}", self)
            tag.setProperty("badgeRole", "moveTag")
            header_row.addWidget(tag)
            self.move_tag_label = tag

        header_row.addStretch(1)

        local_ts = message.timestamp.astimezone().strftime("%H:%M:%S")
        self.time_label = QLabel(local_ts, self)
        self.time_label.setProperty("labelRole", "bubbleTime")
        header_row.addWidget(self.time_label)
        layout.addLayout(header_row)

        self.body_label = QLabel(message.text, self)
        self.body_label.setProperty("labelRole", "bubbleBody")
        self.body_label.setWordWrap(True)
        self.body_label.setTextFormat(Qt.TextFormat.PlainText)
        self.body_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.body_label)

        self.apply_font_size(body_px, meta_px)

    def apply_font_size(self, body_px: int, meta_px: int) -> None:
        """吹き出し本文およびメタ情報ラベルの文字サイズを更新する."""
        _apply_pixel_font(self.body_label, body_px)
        _apply_pixel_font(self.sender_label, meta_px, bold=True)
        _apply_pixel_font(self.time_label, meta_px)
        if self.move_tag_label is not None:
            _apply_pixel_font(self.move_tag_label, meta_px, bold=True)
        self.updateGeometry()

    def set_agent_display_name(self, name: str) -> None:
        """AI 発言バブルの送信者表示名を更新する."""
        if self._role == "agent":
            self.sender_label.setText(name)

    @property
    def message(self) -> ChatMessage:
        """このバブルが表す対話メッセージを返す."""
        return self._message

    @property
    def bubble_role(self) -> str:
        """吹き出しロール（'human' / 'agent'）を返す."""
        return self._role


class _ChatDisplayPopover(QFrame):
    """チャット表示設定（アイコンサイズ・文字サイズ）を格納する軽量ポップアップカード."""

    closed = Signal()
    _ANCHOR_REOPEN_GUARD_SEC = 0.35

    def __init__(self, anchor_button: QPushButton, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay, True)
        self._anchor_button = anchor_button
        self._anchor_closed_at: float | None = None
        self.setProperty("panelRole", "chatDisplayPopover")

    def consume_anchor_click_flag(self) -> bool:
        """直近のクローズがアンカーボタン上クリック由来（一定時間内）なら消費して True を返す."""
        ts = self._anchor_closed_at
        self._anchor_closed_at = None
        if ts is None:
            return False
        return (time.monotonic() - ts) < self._ANCHOR_REOPEN_GUARD_SEC

    def mousePressEvent(self, event: QMouseEvent) -> None:
        """ポップアップ外かつアンカーボタン上のクリックによる再オープン連鎖を抑止する."""
        local_pos = event.position().toPoint()
        if not self.rect().contains(local_pos):
            global_pos = event.globalPosition().toPoint()
            anchor_local = self._anchor_button.mapFromGlobal(global_pos)
            if self._anchor_button.rect().contains(anchor_local):
                self._anchor_closed_at = time.monotonic()
        super().mousePressEvent(event)

    def hideEvent(self, event: QHideEvent) -> None:
        """ポップアップが閉じた際に親パネルへ通知する."""
        super().hideEvent(event)
        self.closed.emit()


class ChatSystemLogRow(QFrame):
    """案C: 背景なしのミニマル 1 行システムログ（待った・ちょっと待った・1手おまかせ記録）."""

    def __init__(
        self,
        message: ChatMessage,
        parent: QWidget | None = None,
        *,
        meta_px: int = ChatFontSize.MEDIUM.meta_px,
    ) -> None:
        super().__init__(parent)
        self._message = message
        self._system_kind = message.system_kind or "undo"
        self.setProperty("panelRole", "chatSystemLog")
        self.setProperty("chatRole", "system")
        self.setProperty("systemKind", self._system_kind)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 2, 6, 2)
        layout.setSpacing(4)

        local_ts = message.timestamp.astimezone().strftime("%H:%M")
        if self._system_kind == "blunder_undo":
            label_role = "chatSystemBlunder"
            icon_name = "undo"
            icon_token = "chat-system-blunder-text"
        elif self._system_kind == "proxy_move":
            label_role = "chatSystemProxy"
            icon_name = "sparkle"
            icon_token = "chat-system-proxy-text"
        else:
            label_role = "chatSystemUndo"
            icon_name = "undo"
            icon_token = "chat-system-undo-text"

        self.prefix_line = QLabel("───", self)
        self.prefix_line.setProperty("labelRole", label_role)
        self.icon_label = QLabel(self)
        self.icon_label.setFixedSize(14, 14)
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.icon_label.setAccessibleName("")
        icon_pm = load_svg_icon_pixmap(icon_name, color_token=icon_token, size_px=13)
        if not icon_pm.isNull():
            self.icon_label.setPixmap(icon_pm)
        self.log_label = QLabel(f"{local_ts} {message.text} ───", self)
        self.log_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.log_label.setWordWrap(True)
        self.log_label.setTextFormat(Qt.TextFormat.PlainText)
        self.log_label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        self.log_label.setProperty("labelRole", label_role)
        layout.addWidget(self.prefix_line, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.icon_label, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.log_label, 1, Qt.AlignmentFlag.AlignVCenter)

        self.apply_font_size(meta_px)

    def apply_font_size(self, meta_px: int) -> None:
        """システムログの文字サイズを更新する."""
        _apply_pixel_font(self.prefix_line, meta_px)
        _apply_pixel_font(self.log_label, meta_px)
        self.updateGeometry()

    @property
    def message(self) -> ChatMessage:
        """この行が表すシステム記録メッセージを返す."""
        return self._message

    @property
    def system_kind(self) -> str:
        """システム記録種別（'undo' / 'blunder_undo' 等）を返す."""
        return self._system_kind


class ChatPanel(QFrame):
    """人間と AI エージェントの対話履歴を吹き出し形式で表示し、送信を受け付けるパネル.

    - ユーザー発言は右寄せのアクセントバブル、AI 発言は左寄せの和紙／白系バブルで表示する。
    - AI エージェント未接続時（`running=True, agent_connected=False`）のみ上部にガイドバーを
      表示し、接続された瞬間に自動非表示にする。
    - 対局中・応答待ち中・終局後のいつでも入力・送信可能であり、
      盤面・手番・結果には一切干渉しない (CN-PLAY-004, CN-PLAY-INV-003)。
    """

    message_submitted = Signal(str)
    quick_question_clicked = Signal(str)
    open_mcp_settings_requested = Signal()
    font_size_changed = Signal(str)
    avatar_size_changed = Signal(str)
    latest_expression_changed = Signal(str)
    persona_icon_clicked = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        mcp_info: McpConnectionInfo | None = None,
        settings: QSettings | None = None,
        initial_persona: AgentPersona | None = None,
        asset_loader: PersonaAssetLoader | None = None,
    ) -> None:
        super().__init__(parent)
        self.setProperty("panelRole", "chatPanel")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._messages: list[ChatMessage] = []
        self._bubbles: list[ChatBubbleCard] = []
        self._system_logs: list[ChatSystemLogRow] = []
        self._bubble_rows: list[QWidget] = []
        self._agent_avatar_entries: list[tuple[QPushButton, PersonaExpression]] = []
        self._latest_agent_expression: PersonaExpression = PersonaExpression.NORMAL
        self._mcp_info: McpConnectionInfo | None = None
        self._coaching_mode = False
        self._support_frequency: SupportFrequency = DEFAULT_SUPPORT_FREQUENCY
        self._persona: AgentPersona = (
            initial_persona if initial_persona is not None else get_default_persona()
        )
        self._asset_loader: PersonaAssetLoader = (
            asset_loader if asset_loader is not None else PersonaAssetLoader()
        )
        self._pending_scroll_to_bottom = False
        self._settings = (
            settings
            if settings is not None
            else QSettings(_SETTINGS_ORGANIZATION, _SETTINGS_APPLICATION)
        )
        self._font_size = ChatFontSize.from_value(
            self._settings.value(CHAT_FONT_SIZE_SETTINGS_KEY, ChatFontSize.MEDIUM.value)
        )
        self._avatar_size = ChatAvatarSize.from_value(
            self._settings.value(CHAT_AVATAR_SIZE_SETTINGS_KEY, ChatAvatarSize.MEDIUM.value)
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        header_row = QHBoxLayout()
        header_row.setContentsMargins(2, 0, 2, 0)
        header_row.setSpacing(6)

        # ヘッダー左上: クリック可能な現在キャラ丸形アイコン（26px固定）＋キャラクター名
        self.header_persona_button = QPushButton("", self)
        self.header_persona_button.setProperty("btnRole", "personaHeaderChip")
        self.header_persona_button.setIconSize(QSize(26, 26))
        self.header_persona_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.header_persona_button.setMinimumWidth(0)
        self.header_persona_button.setSizePolicy(
            QSizePolicy.Policy.Ignored,
            QSizePolicy.Policy.Fixed,
        )
        self.header_persona_button.clicked.connect(self.persona_icon_clicked.emit)
        header_row.addWidget(self.header_persona_button, 1, Qt.AlignmentFlag.AlignVCenter)

        # ヘッダー右上: 「表示」ポップアップボタン（案 3：アイコンサイズ＋文字サイズ集約）
        self.display_settings_button = QPushButton("", self)
        self.display_settings_button.setProperty("btnRole", "displaySettings")
        self.display_settings_button.setProperty("open", "false")
        self.display_settings_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.display_settings_button.clicked.connect(self._toggle_display_popover)
        header_row.addWidget(self.display_settings_button, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(header_row)

        # 表示設定ポップアップカード（アイコンサイズ 3 段階＋文字サイズ 4 段階）
        self.display_popover = _ChatDisplayPopover(self.display_settings_button, self)
        self.display_popover.closed.connect(self._on_display_popover_closed)
        popover_layout = QVBoxLayout(self.display_popover)
        popover_layout.setContentsMargins(12, 10, 12, 12)
        popover_layout.setSpacing(10)

        # 1) アイコンサイズセクション
        avatar_section = QVBoxLayout()
        avatar_section.setContentsMargins(0, 0, 0, 0)
        avatar_section.setSpacing(5)
        avatar_title_row = QHBoxLayout()
        avatar_title_row.setContentsMargins(0, 0, 0, 0)
        avatar_title_row.setSpacing(6)
        self.avatar_size_title_label = QLabel("アイコンサイズ", self.display_popover)
        self.avatar_size_title_label.setProperty("labelRole", "popoverSectionTitle")
        avatar_title_row.addWidget(self.avatar_size_title_label)
        avatar_title_row.addStretch(1)
        self.avatar_size_value_label = QLabel("", self.display_popover)
        self.avatar_size_value_label.setProperty("labelRole", "popoverValueHint")
        avatar_title_row.addWidget(self.avatar_size_value_label)
        avatar_section.addLayout(avatar_title_row)

        self.avatar_size_segment = QFrame(self.display_popover)
        self.avatar_size_segment.setProperty("panelRole", "avatarSizeSegment")
        avatar_seg_layout = QHBoxLayout(self.avatar_size_segment)
        avatar_seg_layout.setContentsMargins(3, 2, 3, 2)
        avatar_seg_layout.setSpacing(2)
        self.avatar_size_buttons: dict[ChatAvatarSize, QPushButton] = {}
        for avatar_option in ChatAvatarSize:
            btn = QPushButton(avatar_option.label, self.avatar_size_segment)
            btn.setProperty("btnRole", "avatarSizeOption")
            btn.setProperty(
                "selected",
                "true" if avatar_option is self._avatar_size else "false",
            )
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(f"アイコンサイズ: {avatar_option.label} ({avatar_option.image_px}px)")
            btn.clicked.connect(
                lambda _checked=False, target=avatar_option: self.set_avatar_size(target)
            )
            avatar_seg_layout.addWidget(btn)
            self.avatar_size_buttons[avatar_option] = btn
        avatar_section.addWidget(self.avatar_size_segment)
        popover_layout.addLayout(avatar_section)

        # 2) 文字サイズセクション
        font_section = QVBoxLayout()
        font_section.setContentsMargins(0, 0, 0, 0)
        font_section.setSpacing(5)
        font_title_row = QHBoxLayout()
        font_title_row.setContentsMargins(0, 0, 0, 0)
        font_title_row.setSpacing(6)
        self.font_size_title_label = QLabel("文字サイズ", self.display_popover)
        self.font_size_title_label.setProperty("labelRole", "popoverSectionTitle")
        font_title_row.addWidget(self.font_size_title_label)
        font_title_row.addStretch(1)
        self.font_size_value_label = QLabel("", self.display_popover)
        self.font_size_value_label.setProperty("labelRole", "popoverValueHint")
        font_title_row.addWidget(self.font_size_value_label)
        font_section.addLayout(font_title_row)

        self.font_size_segment = QFrame(self.display_popover)
        self.font_size_segment.setProperty("panelRole", "fontSizeSegment")
        segment_layout = QHBoxLayout(self.font_size_segment)
        segment_layout.setContentsMargins(3, 2, 3, 2)
        segment_layout.setSpacing(2)
        self.font_size_buttons: dict[ChatFontSize, QPushButton] = {}
        for size_option in ChatFontSize:
            btn = QPushButton(size_option.label, self.font_size_segment)
            btn.setProperty("btnRole", "fontSizeOption")
            btn.setProperty("selected", "true" if size_option is self._font_size else "false")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(f"文字サイズ: {size_option.label} ({size_option.body_px}px)")
            btn.clicked.connect(
                lambda _checked=False, target=size_option: self.set_font_size(target)
            )
            segment_layout.addWidget(btn)
            self.font_size_buttons[size_option] = btn
        font_section.addWidget(self.font_size_segment)
        popover_layout.addLayout(font_section)

        # コーチングモード時のみ表示する「あなたのコーチ」＆サポート頻度概要チップ
        self.coach_info_container = QWidget(self)
        coach_info_layout = QHBoxLayout(self.coach_info_container)
        coach_info_layout.setContentsMargins(2, 0, 2, 0)
        coach_info_layout.setSpacing(6)

        self.coach_role_label = QLabel("あなたのコーチ", self.coach_info_container)
        self.coach_role_label.setProperty("labelRole", "coachRoleCaption")
        coach_info_layout.addWidget(self.coach_role_label, 0, Qt.AlignmentFlag.AlignVCenter)

        self.coach_frequency_chip = QLabel(
            self._support_frequency.summary_ja,
            self.coach_info_container,
        )
        self.coach_frequency_chip.setProperty("badgeRole", "coachFreqChip")
        self.coach_frequency_chip.setWordWrap(True)
        coach_info_layout.addWidget(self.coach_frequency_chip, 1, Qt.AlignmentFlag.AlignVCenter)

        self.coach_info_container.setVisible(False)
        root.addWidget(self.coach_info_container)

        # AI エージェント未接続時（running=True, agent_connected=False）のみ表示する案内バー
        self.disconnected_guide_bar = QFrame(self)
        self.disconnected_guide_bar.setProperty("panelRole", "chatGuideBar")
        guide_layout = QHBoxLayout(self.disconnected_guide_bar)
        guide_layout.setContentsMargins(10, 7, 10, 7)
        guide_layout.setSpacing(8)

        self.guide_label = QLabel(
            "AI エージェントが未接続です。接続すると自動で対局に応答します",
            self.disconnected_guide_bar,
        )
        self.guide_label.setProperty("statusSubtextRole", "waiting")
        self.guide_label.setWordWrap(True)
        guide_layout.addWidget(self.guide_label, 1)

        self.guide_settings_button = QPushButton("接続設定", self.disconnected_guide_bar)
        self.guide_settings_button.setProperty("btnRole", "guideAction")
        self.guide_settings_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.guide_settings_button.clicked.connect(self.open_mcp_settings_requested.emit)
        guide_layout.addWidget(self.guide_settings_button, 0, Qt.AlignmentFlag.AlignVCenter)

        self.disconnected_guide_bar.setVisible(False)
        root.addWidget(self.disconnected_guide_bar)

        # スクロール可能な吹き出しメッセージ一覧
        self._scroll = QScrollArea(self)
        self._scroll.setProperty("scrollRole", "chatList")
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.viewport().installEventFilter(self)
        scrollbar = self._scroll.verticalScrollBar()
        scrollbar.rangeChanged.connect(self._on_scroll_range_changed)
        scrollbar.actionTriggered.connect(self._on_user_scroll_action)

        self._list_container = QWidget(self._scroll)
        self._list_layout = QVBoxLayout(self._list_container)
        self._list_layout.setContentsMargins(4, 4, 4, 4)
        self._list_layout.setSpacing(10)
        self._list_layout.addStretch(1)
        self._scroll.setWidget(self._list_container)
        root.addWidget(self._scroll, 1)

        self._empty_label = QLabel(
            "まだ対話メッセージはありません。感想や挨拶を送ってみましょう。",
            self._list_container,
        )
        self._empty_label.setProperty("labelRole", "muted")
        self._empty_label.setWordWrap(True)
        self._empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._list_layout.insertWidget(0, self._empty_label)

        # コーチングモード時のみ表示するクイック質問チップ（入力欄直上）
        self.quick_chips_container = QWidget(self)
        chips_layout = QHBoxLayout(self.quick_chips_container)
        chips_layout.setContentsMargins(0, 0, 0, 0)
        chips_layout.setSpacing(6)
        quick_buttons: list[QPushButton] = []
        for question_text in COACHING_QUICK_QUESTIONS:
            chip_btn = QPushButton(question_text, self.quick_chips_container)
            chip_btn.setProperty("btnRole", "quickChip")
            chip_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            chip_btn.clicked.connect(
                lambda _checked=False, q=question_text: self.quick_question_clicked.emit(q)
            )
            chips_layout.addWidget(chip_btn)
            quick_buttons.append(chip_btn)
        chips_layout.addStretch(1)
        self.quick_question_buttons: tuple[QPushButton, ...] = tuple(quick_buttons)
        self.quick_chips_container.setVisible(False)
        root.addWidget(self.quick_chips_container)

        # 下部複数行一体型コンポーザーカード＆アイコン付き送信ピルボタン（案 B）
        self.composer_frame = QFrame(self)
        self.composer_frame.setProperty("panelRole", "chatComposer")
        self.composer_frame.setProperty("focused", "false")
        composer_layout = QVBoxLayout(self.composer_frame)
        composer_layout.setContentsMargins(10, 8, 10, 8)
        composer_layout.setSpacing(6)

        self.input_edit = ChatInputEdit(self.composer_frame)
        self.input_edit.submit_requested.connect(self._on_submit)
        self.input_edit.focus_changed.connect(self._on_input_focus_changed)
        composer_layout.addWidget(self.input_edit)

        self.composer_divider = QFrame(self.composer_frame)
        self.composer_divider.setProperty("panelRole", "chatComposerDivider")
        self.composer_divider.setFrameShape(QFrame.Shape.HLine)
        self.composer_divider.setFixedHeight(1)
        composer_layout.addWidget(self.composer_divider)

        action_row = QHBoxLayout()
        action_row.setContentsMargins(2, 2, 0, 0)
        action_row.setSpacing(8)

        self.composer_hint_label = QLabel("Shift+Enter で改行", self.composer_frame)
        self.composer_hint_label.setProperty("labelRole", "composerHint")
        action_row.addWidget(self.composer_hint_label, 0, Qt.AlignmentFlag.AlignVCenter)
        action_row.addStretch(1)

        self.send_button = QPushButton("送信", self.composer_frame)
        self.send_button.setProperty("btnRole", "chatSend")
        self.send_button.setIcon(_build_send_icon())
        self.send_button.setIconSize(QSize(15, 15))
        self.send_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.send_button.clicked.connect(self._on_submit)
        action_row.addWidget(self.send_button, 0, Qt.AlignmentFlag.AlignVCenter)

        composer_layout.addLayout(action_row)
        root.addWidget(self.composer_frame)

        self._update_display_settings_labels()
        self._apply_font_size_to_widgets()
        self.set_persona(self._persona)
        self.update_mcp_connection_info(mcp_info)

    def _update_display_settings_labels(self) -> None:
        """表示設定ボタンとポップアップ内の現在サイズ表記をパネル幅に応じて更新する."""
        avatar_lbl = self._avatar_size.label
        font_lbl = self._font_size.label
        panel_w = self.width() if self.width() > 0 else self.minimumWidth()
        btn_text = f"表示 アイコン:{avatar_lbl}/文字:{font_lbl} ▾" if panel_w >= 350 else "表示 ▾"
        self.display_settings_button.setText(btn_text)
        tooltip = (
            f"表示設定（アイコン: {avatar_lbl} {self._avatar_size.image_px}px / "
            f"文字: {font_lbl} {self._font_size.body_px}px）"
        )
        self.display_settings_button.setToolTip(tooltip)
        self.display_settings_button.setAccessibleName(tooltip)
        self.avatar_size_value_label.setText(f"{avatar_lbl}（{self._avatar_size.image_px}px）")
        self.font_size_value_label.setText(f"{font_lbl}（{self._font_size.body_px}px）")
        self._update_header_persona_text()

    def _toggle_display_popover(self) -> None:
        """表示設定ポップアップを開閉する."""
        if self.display_popover.consume_anchor_click_flag():
            return
        if self.display_popover.isVisible():
            self.display_popover.hide()
            return
        self.open_display_popover()

    def open_display_popover(self) -> None:
        """表示設定ポップアップを表示ボタン直下へ配置して開く."""
        self.display_popover.adjustSize()
        pop_size = self.display_popover.sizeHint()
        btn = self.display_settings_button
        anchor = btn.mapToGlobal(QPoint(btn.width() - pop_size.width(), btn.height() + 4))
        screen = QApplication.screenAt(btn.mapToGlobal(QPoint(0, 0)))
        if screen is None:
            screen = QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            x = max(avail.left() + 4, min(anchor.x(), avail.right() - pop_size.width() - 4))
            y = max(avail.top() + 4, min(anchor.y(), avail.bottom() - pop_size.height() - 4))
            anchor = QPoint(x, y)
        self.display_popover.move(anchor)
        self.display_settings_button.setProperty("open", "true")
        _repolish(self.display_settings_button)
        self.display_popover.show()

    def close_display_popover(self) -> None:
        """表示設定ポップアップを閉じる."""
        if self.display_popover.isVisible():
            self.display_popover.hide()

    def _on_display_popover_closed(self) -> None:
        """ポップアップ終了時に表示ボタンの開閉状態を同期する."""
        self.display_settings_button.setProperty("open", "false")
        _repolish(self.display_settings_button)

    @property
    def persona(self) -> AgentPersona:
        """現在チャットパネルへ適用されている AI キャラクターを返す."""
        return self._persona

    @property
    def agent_avatar_buttons(self) -> tuple[QPushButton, ...]:
        """各 AI 吹き出し左横に配置されたクリック可能丸形アイコンボタン一覧を返す."""
        return tuple(btn for btn, _expr in self._agent_avatar_entries)

    @property
    def agent_avatar_expressions(self) -> tuple[PersonaExpression, ...]:
        """各 AI 吹き出し左横アイコンに固定保持されている表情一覧を返す."""
        return tuple(expr for _btn, expr in self._agent_avatar_entries)

    @property
    def latest_agent_expression(self) -> PersonaExpression:
        """最新の AI 発言表情を返す（未発言時・新規対局時は NORMAL）."""
        return self._latest_agent_expression

    def reset_latest_expression(self) -> None:
        """ヘッダーおよび最新 AI 表情を既定（NORMAL）へ戻す."""
        self._set_latest_agent_expression(PersonaExpression.NORMAL)

    def _set_latest_agent_expression(self, expression: PersonaExpression) -> None:
        changed = expression is not self._latest_agent_expression
        self._latest_agent_expression = expression
        header_pix = self._asset_loader.load_avatar_pixmap(
            self._persona,
            diameter=26,
            expression=expression,
            face_zoom=True,
            expression_ring=True,
            show_expression_badge=True,
        )
        self.header_persona_button.setIcon(QIcon(header_pix))
        self.header_persona_button.setProperty("expression", expression.value)
        _repolish(self.header_persona_button)
        if changed:
            self.latest_expression_changed.emit(expression.value)

    @property
    def is_coaching_mode(self) -> bool:
        """現在コーチングモード表示であれば True を返す."""
        return self._coaching_mode

    def set_coaching_mode(
        self,
        enabled: bool,
        *,
        support_frequency: SupportFrequency = DEFAULT_SUPPORT_FREQUENCY,
    ) -> None:
        """コーチングモード用のコーチ表示・頻度チップ・クイック質問チップを切り替える."""
        self._coaching_mode = enabled
        self._support_frequency = support_frequency
        self.coach_info_container.setVisible(enabled)
        self.quick_chips_container.setVisible(enabled)
        self.coach_frequency_chip.setText(support_frequency.summary_ja)
        self._sync_mode_texts()

    def set_support_frequency(self, frequency: SupportFrequency) -> None:
        """現在のサポート頻度概要チップ表示を更新する."""
        self._support_frequency = frequency
        self.coach_frequency_chip.setText(frequency.summary_ja)

    def _sync_mode_texts(self) -> None:
        """通常対局／コーチングモードに応じたプレースホルダー・案内文を同期する."""
        if self._coaching_mode:
            self.input_edit.setPlaceholderText(
                f"コーチ（{self._persona.display_name}）へ質問・相談を入力…"
            )
            self._empty_label.setText(
                "コーチと作戦を相談したり、下のチップから質問してみましょう。"
            )
            self.guide_label.setText(
                "コーチ AI が未接続です。オフライン単体でも BOT 対局・ヒント・待ったを利用できます"
            )
        else:
            self.input_edit.setPlaceholderText(f"{self._persona.display_name}へメッセージを入力…")
            self._empty_label.setText(
                "まだ対話メッセージはありません。感想や挨拶を送ってみましょう。"
            )
            self.guide_label.setText(
                "AI エージェントが未接続です。接続すると自動で対局に応答します"
            )

    def set_persona(self, persona: AgentPersona) -> None:
        """チャットヘッダー・全 AI 発言吹き出し・プレースホルダーのキャラクター表示を同期する."""
        self._persona = persona
        tooltip = f"{persona.display_name} のプロフィールを表示"

        header_pix = self._asset_loader.load_avatar_pixmap(
            persona,
            diameter=26,
            expression=self._latest_agent_expression,
            face_zoom=True,
            expression_ring=True,
            show_expression_badge=True,
        )
        self.header_persona_button.setIcon(QIcon(header_pix))
        self.header_persona_button.setProperty("expression", self._latest_agent_expression.value)
        _repolish(self.header_persona_button)
        self.header_persona_button.setToolTip(tooltip)
        self.header_persona_button.setAccessibleName(tooltip)
        self._update_header_persona_text()

        img_px = self._avatar_size.image_px
        for avatar_btn, msg_expr in self._agent_avatar_entries:
            bubble_pix = self._asset_loader.load_avatar_pixmap(
                persona,
                diameter=img_px,
                expression=msg_expr,
                face_zoom=True,
                expression_ring=False,
                show_expression_badge=True,
            )
            avatar_btn.setIcon(QIcon(bubble_pix))
            avatar_btn.setProperty("expression", msg_expr.value)
            _repolish(avatar_btn)
            avatar_btn.setToolTip(tooltip)
            avatar_btn.setAccessibleName(tooltip)

        for bubble in self._bubbles:
            bubble.set_agent_display_name(persona.display_name)

        self._sync_mode_texts()

    @property
    def avatar_size(self) -> ChatAvatarSize:
        """現在選択中の吹き出し横アイコンサイズプリセットを返す."""
        return self._avatar_size

    def set_avatar_size(self, size: ChatAvatarSize) -> None:
        """吹き出し横アイコンサイズを切り替え、既存・新規吹き出しへ即時反映し永続化する."""
        changed = size is not self._avatar_size
        self._avatar_size = size
        self._settings.setValue(CHAT_AVATAR_SIZE_SETTINGS_KEY, size.value)
        self._settings.sync()
        for option, btn in self.avatar_size_buttons.items():
            btn.setProperty("selected", "true" if option is size else "false")
            _repolish(btn)
        self._update_display_settings_labels()
        self._apply_avatar_size_to_widgets()
        if changed:
            self.avatar_size_changed.emit(size.value)

    def _apply_avatar_size_to_widgets(self) -> None:
        """現在のアイコンサイズを既存 AI 吹き出しアイコン（各表情維持）とバブル最大幅へ適用する."""
        img_px = self._avatar_size.image_px
        btn_px = self._avatar_size.button_px
        for avatar_btn, msg_expr in self._agent_avatar_entries:
            bubble_pix = self._asset_loader.load_avatar_pixmap(
                self._persona,
                diameter=img_px,
                expression=msg_expr,
                face_zoom=True,
                expression_ring=False,
                show_expression_badge=True,
            )
            avatar_btn.setFixedSize(btn_px, btn_px)
            avatar_btn.setIconSize(QSize(img_px, img_px))
            avatar_btn.setIcon(QIcon(bubble_pix))
            avatar_btn.setProperty("avatarSize", self._avatar_size.value)
            avatar_btn.setProperty("expression", msg_expr.value)
            _repolish(avatar_btn)
        max_w = self._max_bubble_width()
        for bubble in self._bubbles:
            bubble.setMaximumWidth(max_w)
        self._list_layout.activate()
        self._list_container.adjustSize()
        self.updateGeometry()

    @property
    def font_size(self) -> ChatFontSize:
        """現在選択中の文字サイズプリセットを返す."""
        return self._font_size

    def set_font_size(self, size: ChatFontSize) -> None:
        """文字サイズを切り替え、全吹き出し・入力欄へ即時反映し設定を永続化する."""
        changed = size is not self._font_size
        self._font_size = size
        self._settings.setValue(CHAT_FONT_SIZE_SETTINGS_KEY, size.value)
        self._settings.sync()
        for option, btn in self.font_size_buttons.items():
            btn.setProperty("selected", "true" if option is size else "false")
            _repolish(btn)
        self._update_display_settings_labels()
        self._apply_font_size_to_widgets()
        if changed:
            self.font_size_changed.emit(size.value)

    def _apply_font_size_to_widgets(self) -> None:
        """現在の文字サイズを既存吹き出し・入力欄へ適用しレイアウトを再計算する."""
        body_px = self._font_size.body_px
        meta_px = self._font_size.meta_px
        for bubble in self._bubbles:
            bubble.apply_font_size(body_px, meta_px)
        for sys_log in self._system_logs:
            sys_log.apply_font_size(meta_px)
        _apply_pixel_font(self.input_edit, body_px)
        self.input_edit.update_height_for_font(body_px)
        self.input_edit.updateGeometry()
        self._list_layout.activate()
        self._list_container.adjustSize()
        self.updateGeometry()

    def _on_input_focus_changed(self, focused: bool) -> None:
        """入力欄のフォーカス状態を一体型コンポーザーカードの枠線強調へ連動させる."""
        self.composer_frame.setProperty("focused", "true" if focused else "false")
        _repolish(self.composer_frame)

    @property
    def messages(self) -> tuple[ChatMessage, ...]:
        """現在表示中の対話メッセージ一覧を返す."""
        return tuple(self._messages)

    @property
    def bubbles(self) -> tuple[ChatBubbleCard, ...]:
        """現在表示中の吹き出しカードウィジェット一覧を返す."""
        return tuple(self._bubbles)

    @property
    def system_logs(self) -> tuple[ChatSystemLogRow, ...]:
        """現在表示中の 1 行システムログウィジェット一覧を返す."""
        return tuple(self._system_logs)

    @property
    def bubble_rows(self) -> tuple[QWidget, ...]:
        """各吹き出しを左右寄せする行コンテナ一覧を返す."""
        return tuple(self._bubble_rows)

    def update_mcp_connection_info(self, info: McpConnectionInfo | None) -> None:
        """AI エージェント未接続時のみチャット上部の案内バーを表示する."""
        self._mcp_info = info
        show_guide = info is not None and info.running and (not info.agent_connected)
        self.disconnected_guide_bar.setVisible(show_guide)

    def set_messages(self, messages: tuple[ChatMessage, ...]) -> None:
        """対話履歴全体を指定一覧へ同期する（プレフィックス一致時は末尾差分のみ追記）."""
        current = tuple(self._messages)
        if current == messages:
            return
        if len(messages) > len(current) and messages[: len(current)] == current:
            for msg in messages[len(current) :]:
                self.append_message(msg)
            return
        self._clear_cards()
        self._messages = []
        for msg in messages:
            self.append_message(msg)
        if not self._agent_avatar_entries:
            self._set_latest_agent_expression(PersonaExpression.NORMAL)
        self._empty_label.setVisible(len(self._messages) == 0)

    def append_message(self, message: ChatMessage) -> None:
        """1 件の対話メッセージまたはシステム操作記録を追記し最下部へスクロールする."""
        self._messages.append(message)
        self._empty_label.setVisible(False)

        row_widget = QWidget(self._list_container)
        row_layout = QHBoxLayout(row_widget)
        row_layout.setSpacing(0)

        if message.is_system:
            row_widget.setProperty("bubbleAlign", "center")
            row_widget.setProperty("chatRole", "system")
            row_layout.setContentsMargins(0, 2, 0, 2)
            sys_row = ChatSystemLogRow(
                message,
                row_widget,
                meta_px=self._font_size.meta_px,
            )
            row_layout.addWidget(sys_row, 1)
            self._system_logs.append(sys_row)
            self._bubble_rows.append(row_widget)
            insert_idx = max(0, self._list_layout.count() - 1)
            self._list_layout.insertWidget(insert_idx, row_widget)
            self._pending_scroll_to_bottom = True
            QTimer.singleShot(0, self, self._scroll_to_bottom)
            return

        bubble = ChatBubbleCard(
            message,
            row_widget,
            body_px=self._font_size.body_px,
            meta_px=self._font_size.meta_px,
            agent_display_name=self._persona.display_name,
        )
        bubble.setMaximumWidth(self._max_bubble_width())

        if message.sender is Participant.HUMAN:
            row_widget.setProperty("bubbleAlign", "right")
            row_layout.setContentsMargins(36, 0, 0, 0)
            row_layout.addStretch(1)
            row_layout.addWidget(bubble)
        else:
            row_widget.setProperty("bubbleAlign", "left")
            row_layout.setContentsMargins(0, 0, 20, 0)
            row_layout.setSpacing(8)
            msg_expr = normalize_expression(message.expression) or PersonaExpression.NORMAL
            avatar_btn = self._create_bubble_avatar_button(row_widget, expression=msg_expr)
            row_layout.addWidget(avatar_btn, 0, Qt.AlignmentFlag.AlignTop)
            row_layout.addWidget(bubble)
            row_layout.addStretch(1)
            self._agent_avatar_entries.append((avatar_btn, msg_expr))
            self._set_latest_agent_expression(msg_expr)

        self._bubbles.append(bubble)
        self._bubble_rows.append(row_widget)

        # 末尾 stretch の直前へ挿入
        insert_idx = max(0, self._list_layout.count() - 1)
        self._list_layout.insertWidget(insert_idx, row_widget)
        self._pending_scroll_to_bottom = True
        QTimer.singleShot(0, self, self._scroll_to_bottom)

    def _update_header_persona_text(self) -> None:
        """ヘッダーの利用可能幅に合わせてキャラクター名を動的に省略表示する."""
        panel_w = self.width() if self.width() > 0 else max(300, self.minimumWidth())
        ctrl_w = self.display_settings_button.sizeHint().width()
        # 左右マージン(28) + アイコン・チップ内余白(46) + ボタン間余白(10)
        available_text_w = max(36, panel_w - ctrl_w - 84)
        fm = QFontMetrics(self.header_persona_button.font())
        elided = fm.elidedText(
            self._persona.display_name,
            Qt.TextElideMode.ElideRight,
            available_text_w,
        )
        self.header_persona_button.setText(elided)

    def resizeEvent(self, event: QResizeEvent) -> None:
        """パネル幅変更時に表示ボタンの簡潔表記とヘッダーキャラ名の省略幅を再計算する."""
        super().resizeEvent(event)
        self._update_display_settings_labels()

    def hideEvent(self, event: QHideEvent) -> None:
        """パネル非表示時に表示設定ポップアップも閉じる."""
        self.close_display_popover()
        super().hideEvent(event)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """チャット領域リサイズ時に吹き出しの最大幅を追従更新する."""
        if watched is self._scroll.viewport() and event.type() == QEvent.Type.Resize:
            max_w = self._max_bubble_width()
            for bubble in self._bubbles:
                bubble.setMaximumWidth(max_w)
        return super().eventFilter(watched, event)

    def _create_bubble_avatar_button(
        self,
        parent: QWidget,
        *,
        expression: PersonaExpression = PersonaExpression.NORMAL,
    ) -> QPushButton:
        """AI 発言吹き出しの左横に配置する丸形アイコンボタンを生成する."""
        img_px = self._avatar_size.image_px
        btn_px = self._avatar_size.button_px
        btn = QPushButton("", parent)
        btn.setProperty("btnRole", "personaAvatar")
        btn.setProperty("avatarSize", self._avatar_size.value)
        btn.setProperty("expression", expression.value)
        btn.setFixedSize(btn_px, btn_px)
        btn.setIconSize(QSize(img_px, img_px))
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        pix = self._asset_loader.load_avatar_pixmap(
            self._persona,
            diameter=img_px,
            expression=expression,
            face_zoom=True,
            expression_ring=False,
            show_expression_badge=True,
        )
        btn.setIcon(QIcon(pix))
        _repolish(btn)
        tooltip = f"{self._persona.display_name} のプロフィールを表示"
        btn.setToolTip(tooltip)
        btn.setAccessibleName(tooltip)
        btn.clicked.connect(self.persona_icon_clicked.emit)
        return btn

    def _max_bubble_width(self) -> int:
        viewport_w = self._scroll.viewport().width()
        if viewport_w <= 0:
            viewport_w = max(280, self.width() - 32)
        # AI 行の占有幅: アバターボタン + 行 spacing(8) + 右余白(20) + コンテナ左右余白(8)
        avatar_allowance = self._avatar_size.button_px + 36
        available_for_agent = max(120, viewport_w - avatar_allowance)
        return min(available_for_agent, max(120, int(viewport_w * 0.84)))

    def _scroll_to_bottom(self) -> None:
        if not self._pending_scroll_to_bottom:
            return
        scrollbar = self._scroll.verticalScrollBar()
        if scrollbar is not None:
            scrollbar.setValue(scrollbar.maximum())

    def _on_scroll_range_changed(self, _minimum: int, maximum: int) -> None:
        if self._pending_scroll_to_bottom:
            scrollbar = self._scroll.verticalScrollBar()
            if scrollbar is not None:
                scrollbar.setValue(maximum)

    def _on_user_scroll_action(self, _action: int) -> None:
        self._pending_scroll_to_bottom = False

    def _clear_cards(self) -> None:
        self._bubbles.clear()
        self._system_logs.clear()
        self._bubble_rows.clear()
        self._agent_avatar_entries.clear()
        # _empty_label と末尾 stretch 以外の行ウィジェットを破棄
        for idx in range(self._list_layout.count() - 1, -1, -1):
            item = self._list_layout.itemAt(idx)
            if item is None:
                continue
            widget = item.widget()
            if widget is not None and widget is not self._empty_label:
                self._list_layout.removeWidget(widget)
                widget.hide()
                widget.deleteLater()

    def _on_submit(self) -> None:
        text = self.input_edit.toPlainText().strip()
        if not text:
            return
        self.input_edit.clear()
        self.message_submitted.emit(text)
