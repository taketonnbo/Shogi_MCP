"""対局画面上へ重ねて表示する終局リザルトオーバーレイ (CN-PLAY-006)."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QFont,
    QHideEvent,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QPixmap,
)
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
    RESULT_OUTCOME_AGENT_WIN,
    RESULT_OUTCOME_DRAW,
    RESULT_OUTCOME_HUMAN_WIN,
    AgentPersona,
    get_default_persona,
)
from shogi_mcp.domain import GameResult, Turn
from shogi_mcp.gui.persona_assets import PersonaAssetLoader
from shogi_mcp.gui.theme import token_color

_PORTRAIT_PANEL_WIDTH = 220
_PORTRAIT_IMAGE_SIZE = QSize(188, 250)
_LOADING_TICK_MS = 350
_CARD_MIN_WIDTH = 560
_CARD_MAX_WIDTH = 820


def resolve_overlay_result_outcome(result: GameResult, *, human_turn: Turn) -> str:
    """終局結果と人間担当手番から勝敗区分（agent_win / human_win / draw）を判定する."""
    if result.winner is None:
        return RESULT_OUTCOME_DRAW
    if result.winner is human_turn:
        return RESULT_OUTCOME_HUMAN_WIN
    return RESULT_OUTCOME_AGENT_WIN


def format_overlay_headline_ja(
    result: GameResult,
    *,
    human_turn: Turn,
    agent_name: str | None = None,
) -> str:
    """終局リザルトオーバーレイ用の勝敗見出し文字列を整形する."""
    if result.winner is None:
        return f"引き分け（{result.reason.display_ja}）"
    winner_side = result.winner.display_ja
    if result.winner is human_turn:
        return f"あなたの勝ち！（{winner_side}勝利）"
    label = agent_name.strip() if agent_name and agent_name.strip() else "AI エージェント"
    return f"{label}の勝ち（{winner_side}勝利）"


def _draw_overlay_fallback_portrait(persona: AgentPersona, size: QSize) -> QPixmap:
    """立ち絵未設定・破損時に墨色パネルへ馴染む和風駒モチーフを描画する."""
    dpr = 2.0
    w = max(80, size.width())
    h = max(100, size.height())
    out = QPixmap(int(round(w * dpr)), int(round(h * dpr)))
    out.setDevicePixelRatio(dpr)
    out.fill(Qt.GlobalColor.transparent)

    painter = QPainter(out)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

    diameter = min(w, h) * 0.62
    cx = w * 0.5
    cy = h * 0.5
    circle_rect = QRectF(cx - diameter * 0.5, cy - diameter * 0.5, diameter, diameter)

    painter.setBrush(token_color("cutin-band-bg", alpha=160))
    painter.setPen(QPen(token_color("cutin-gold"), 1.6))
    painter.drawEllipse(circle_rect)

    glyph = "☖" if persona.is_default else (persona.display_name.strip()[:1] or "☖")
    font = QFont("Yu Gothic UI")
    font.setBold(True)
    font.setPixelSize(max(24, int(round(diameter * 0.48))))
    painter.setFont(font)
    painter.setPen(token_color("cutin-gold-bright"))
    painter.drawText(circle_rect, Qt.AlignmentFlag.AlignCenter, glyph)
    painter.end()
    return out


class GameOverOverlay(QWidget):
    """終局時に対局画面へ半透明暗幕と立ち絵横並びリザルトカードを重ねるオーバーレイ.

    - `game_view` の子ウィジェットとして管理し、親リサイズ時に全面へ追従する。
    - 左カラム: 墨色×金箔トーンのキャラクター立ち絵・肩書き・名前。
    - 右カラム: 終局バッジ・勝敗見出し・終局理由・総手数・感想エリア・操作ボタン。
    - 感想エリアに発信元バッジ（「MCP 感想」等）は設けない。
    - 応答待ち中も「もう一度対局する」「閉じる」「ホームへ戻る」は常に操作可能とする。
    """

    rematch_requested = Signal()
    dismiss_requested = Signal()
    home_requested = Signal()
    replay_voice_requested = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        asset_loader: PersonaAssetLoader | None = None,
    ) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._asset_loader = asset_loader if asset_loader is not None else PersonaAssetLoader()
        self._current_persona: AgentPersona = get_default_persona()
        self._current_result_outcome: str | None = None
        self._current_review_text = ""
        self._is_review_waiting = False
        self._is_voice_playing = False
        self._loading_step = 0

        self._loading_timer = QTimer(self)
        self._loading_timer.setInterval(_LOADING_TICK_MS)
        self._loading_timer.timeout.connect(self._advance_loading_dots)

        self.setVisible(False)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 20, 20, 20)
        root.addStretch(1)

        center_row = QHBoxLayout()
        center_row.addStretch(1)

        self.card = QFrame(self)
        self.card.setProperty("panelRole", "overlayCardRich")
        self.card.setMinimumWidth(_CARD_MIN_WIDTH)
        self.card.setMaximumWidth(_CARD_MAX_WIDTH)

        card_split = QHBoxLayout(self.card)
        card_split.setContentsMargins(0, 0, 0, 0)
        card_split.setSpacing(0)

        # --- 左カラム: 墨色×金箔トーン立ち絵パネル ---
        self.portrait_panel = QFrame(self.card)
        self.portrait_panel.setProperty("panelRole", "overlayPortrait")
        self.portrait_panel.setFixedWidth(_PORTRAIT_PANEL_WIDTH)
        portrait_layout = QVBoxLayout(self.portrait_panel)
        portrait_layout.setContentsMargins(16, 20, 16, 18)
        portrait_layout.setSpacing(6)

        self.portrait_label = QLabel(self.portrait_panel)
        self.portrait_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.portrait_label.setFixedSize(_PORTRAIT_IMAGE_SIZE)
        portrait_layout.addWidget(self.portrait_label, 1, Qt.AlignmentFlag.AlignHCenter)

        self.persona_subtitle_label = QLabel("", self.portrait_panel)
        self.persona_subtitle_label.setProperty("labelRole", "overlayPortraitSubtitle")
        self.persona_subtitle_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.persona_subtitle_label.setWordWrap(True)
        portrait_layout.addWidget(self.persona_subtitle_label)

        self.persona_name_label = QLabel("", self.portrait_panel)
        self.persona_name_label.setProperty("labelRole", "overlayPortraitName")
        self.persona_name_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.persona_name_label.setWordWrap(True)
        portrait_layout.addWidget(self.persona_name_label)

        card_split.addWidget(self.portrait_panel)

        # --- 右カラム: 終局結果・感想エリア・操作ボタン ---
        right_panel = QWidget(self.card)
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(24, 20, 24, 20)
        right_layout.setSpacing(12)

        badge_row = QHBoxLayout()
        self.badge_label = QLabel("終局", right_panel)
        self.badge_label.setProperty("badgeRole", "gameOver")
        badge_row.addWidget(self.badge_label)
        badge_row.addStretch(1)
        right_layout.addLayout(badge_row)

        self.headline_label = QLabel("", right_panel)
        self.headline_label.setProperty("labelRole", "overlayTitle")
        self.headline_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.headline_label.setWordWrap(True)
        right_layout.addWidget(self.headline_label)

        meta_card = QFrame(right_panel)
        meta_card.setProperty("panelRole", "overlayMeta")
        meta_layout = QVBoxLayout(meta_card)
        meta_layout.setContentsMargins(14, 8, 14, 8)
        meta_layout.setSpacing(4)

        self.reason_label = QLabel("", meta_card)
        self.reason_label.setProperty("labelRole", "overlaySubtitle")
        self.reason_label.setWordWrap(True)
        meta_layout.addWidget(self.reason_label)

        self.move_count_label = QLabel("", meta_card)
        self.move_count_label.setProperty("labelRole", "overlaySubtitle")
        meta_layout.addWidget(self.move_count_label)
        right_layout.addWidget(meta_card)

        # 感想エリア（「MCP 感想」などの発信元バッジは配置しない）
        self.comment_card = QFrame(right_panel)
        self.comment_card.setProperty("panelRole", "overlayCommentCard")
        comment_card_layout = QVBoxLayout(self.comment_card)
        comment_card_layout.setContentsMargins(14, 10, 14, 10)
        comment_card_layout.setSpacing(6)

        self.comment_stack = QStackedWidget(self.comment_card)

        # ページ 0: 応答待ちローディング
        self.waiting_page = QWidget(self.comment_stack)
        waiting_layout = QVBoxLayout(self.waiting_page)
        waiting_layout.setContentsMargins(0, 4, 0, 4)
        waiting_layout.setSpacing(4)

        waiting_row = QHBoxLayout()
        waiting_row.setSpacing(6)
        self.waiting_label = QLabel("対局を振り返っています", self.waiting_page)
        self.waiting_label.setProperty("labelRole", "overlayWaitingText")
        waiting_row.addWidget(self.waiting_label)

        self.loading_dots: tuple[QLabel, QLabel, QLabel] = (
            self._create_loading_dot(self.waiting_page),
            self._create_loading_dot(self.waiting_page),
            self._create_loading_dot(self.waiting_page),
        )
        for dot in self.loading_dots:
            waiting_row.addWidget(dot)
        waiting_row.addStretch(1)
        waiting_layout.addLayout(waiting_row)

        self.waiting_hint_label = QLabel(
            "待たずに下のボタンから進めます",
            self.waiting_page,
        )
        self.waiting_hint_label.setProperty("labelRole", "overlayWaitingHint")
        waiting_layout.addWidget(self.waiting_hint_label)
        self.comment_stack.addWidget(self.waiting_page)

        # ページ 1: 感想本文 + 読み上げボタン
        self.text_page = QWidget(self.comment_stack)
        text_layout = QVBoxLayout(self.text_page)
        text_layout.setContentsMargins(0, 0, 0, 0)
        text_layout.setSpacing(6)

        self.comment_scroll = QScrollArea(self.text_page)
        self.comment_scroll.setProperty("scrollRole", "overlayCommentScroll")
        self.comment_scroll.setWidgetResizable(True)
        self.comment_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.comment_scroll.setMaximumHeight(112)

        self.comment_label = QLabel("", self.comment_scroll)
        self.comment_label.setProperty("labelRole", "overlayCommentText")
        self.comment_label.setWordWrap(True)
        self.comment_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.comment_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.comment_scroll.setWidget(self.comment_label)
        text_layout.addWidget(self.comment_scroll, 1)

        voice_row = QHBoxLayout()
        voice_row.addStretch(1)
        self.voice_button = QPushButton("読み上げ", self.text_page)
        self.voice_button.setProperty("btnRole", "overlayVoice")
        self.voice_button.setProperty("playing", "false")
        self.voice_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.voice_button.setEnabled(False)
        self.voice_button.clicked.connect(self.replay_voice_requested.emit)
        voice_row.addWidget(self.voice_button)
        text_layout.addLayout(voice_row)
        self.comment_stack.addWidget(self.text_page)

        comment_card_layout.addWidget(self.comment_stack)
        right_layout.addWidget(self.comment_card, 1)

        # 操作ボタン（応答待ち中を含め常にクリック可能）
        self.rematch_button = QPushButton("もう一度対局する", right_panel)
        self.rematch_button.setProperty("btnRole", "primary")
        self.rematch_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.rematch_button.setMinimumHeight(40)
        self.rematch_button.clicked.connect(self.rematch_requested.emit)
        right_layout.addWidget(self.rematch_button)

        sub_actions = QHBoxLayout()
        sub_actions.setSpacing(10)

        self.close_button = QPushButton("閉じる", right_panel)
        self.close_button.setProperty("btnRole", "secondary")
        self.close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_button.setMinimumHeight(36)
        self.close_button.clicked.connect(self._on_close_clicked)
        sub_actions.addWidget(self.close_button, 1)

        self.home_button = QPushButton("ホームへ戻る", right_panel)
        self.home_button.setProperty("btnRole", "secondary")
        self.home_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.home_button.setMinimumHeight(36)
        self.home_button.clicked.connect(self._on_home_clicked)
        sub_actions.addWidget(self.home_button, 1)

        right_layout.addLayout(sub_actions)
        card_split.addWidget(right_panel, 1)

        center_row.addWidget(self.card)
        center_row.addStretch(1)
        root.addLayout(center_row)
        root.addStretch(1)

        self._apply_persona(self._current_persona)
        self._apply_loading_dots()
        self.comment_stack.setCurrentWidget(self.text_page)

        if parent is not None:
            parent.installEventFilter(self)
            self.sync_to_parent()

    @staticmethod
    def _create_loading_dot(parent: QWidget) -> QLabel:
        dot = QLabel("●", parent)
        dot.setProperty("labelRole", "overlayLoadingDot")
        dot.setProperty("active", "false")
        return dot

    @property
    def is_review_waiting(self) -> bool:
        """感想応答待ちローディング表示中であれば True を返す."""
        return self._is_review_waiting

    @property
    def current_review_text(self) -> str:
        """現在表示中の感想本文を返す."""
        return self._current_review_text

    @property
    def current_result_outcome(self) -> str | None:
        """直近表示した終局勝敗区分（agent_win / human_win / draw）を返す."""
        return self._current_result_outcome

    @property
    def is_voice_playing(self) -> bool:
        """読み上げボタンが再生中表示であれば True を返す."""
        return self._is_voice_playing

    def _apply_persona(self, persona: AgentPersona, *, outcome: str | None = None) -> None:
        self._current_persona = persona
        self._current_result_outcome = outcome
        self.persona_name_label.setText(persona.display_name)
        subtitle = persona.subtitle.strip()
        self.persona_subtitle_label.setText(subtitle)
        self.persona_subtitle_label.setVisible(bool(subtitle))

        if outcome is not None:
            pixmap = self._asset_loader.load_result_portrait_pixmap(
                persona,
                outcome,
                _PORTRAIT_IMAGE_SIZE,
                fallback_on_missing=False,
            )
        else:
            pixmap = self._asset_loader.load_standing_pixmap(
                persona,
                _PORTRAIT_IMAGE_SIZE,
                fallback_on_missing=False,
            )
        if pixmap.isNull():
            pixmap = _draw_overlay_fallback_portrait(persona, _PORTRAIT_IMAGE_SIZE)
        self.portrait_label.setPixmap(pixmap)

    def _apply_loading_dots(self) -> None:
        for idx, dot in enumerate(self.loading_dots):
            active = idx == self._loading_step
            dot.setProperty("active", "true" if active else "false")
            dot.style().unpolish(dot)
            dot.style().polish(dot)

    def _advance_loading_dots(self) -> None:
        self._loading_step = (self._loading_step + 1) % len(self.loading_dots)
        self._apply_loading_dots()

    def _stop_loading_timer(self) -> None:
        if self._loading_timer.isActive():
            self._loading_timer.stop()

    def set_review_waiting(self) -> None:
        """感想応答待ちのローディング表示へ切り替える（操作ボタンは常に有効）."""
        self._is_review_waiting = True
        self._current_review_text = ""
        self._loading_step = 0
        self.comment_label.setText("")
        self.voice_button.setEnabled(False)
        self.set_voice_playing(False)
        self.comment_stack.setCurrentWidget(self.waiting_page)
        self._apply_loading_dots()
        if self.isVisible():
            self._loading_timer.start()

    def set_review_text(self, text: str) -> None:
        """ローディングを停止し、確定した感想本文と読み上げボタンを表示する."""
        cleaned = text.strip()
        self._is_review_waiting = False
        self._stop_loading_timer()
        self._current_review_text = cleaned
        self.comment_label.setText(cleaned)
        self.voice_button.setEnabled(bool(cleaned))
        if not cleaned:
            self.set_voice_playing(False)
        self.comment_stack.setCurrentWidget(self.text_page)
        self.comment_scroll.verticalScrollBar().setValue(0)

    def set_voice_playing(self, playing: bool) -> None:
        """読み上げボタンの再生中／停止中表示を切り替える."""
        self._is_voice_playing = bool(playing)
        self.voice_button.setText("再生中" if self._is_voice_playing else "読み上げ")
        self.voice_button.setProperty("playing", "true" if self._is_voice_playing else "false")
        self.voice_button.style().unpolish(self.voice_button)
        self.voice_button.style().polish(self.voice_button)

    def sync_to_parent(self) -> None:
        """親コンテナ（`game_view`）の全面サイズへ自身のジオメトリを追従させる."""
        parent = self.parentWidget()
        if parent is not None:
            self.setGeometry(parent.rect())
            avail = max(480, parent.width() - 48)
            max_w = min(_CARD_MAX_WIDTH, avail)
            min_w = min(_CARD_MIN_WIDTH, max_w)
            self.card.setMinimumWidth(min_w)
            self.card.setMaximumWidth(max_w)

    def show_result(
        self,
        result: GameResult,
        *,
        human_turn: Turn,
        move_count: int,
        persona: AgentPersona | None = None,
    ) -> None:
        """勝敗見出し・終局理由・総手数・勝敗別ポートレートを設定して前面表示する."""
        resolved_persona = persona if persona is not None else get_default_persona()
        outcome = resolve_overlay_result_outcome(result, human_turn=human_turn)
        self._apply_persona(resolved_persona, outcome=outcome)
        agent_name = None if resolved_persona.is_default else resolved_persona.display_name
        self.headline_label.setText(
            format_overlay_headline_ja(result, human_turn=human_turn, agent_name=agent_name)
        )
        self.reason_label.setText(f"終局理由: {result.reason.display_ja}")
        self.move_count_label.setText(f"総手数: {move_count}手")
        self.sync_to_parent()
        self.setVisible(True)
        self.raise_()
        if self._is_review_waiting:
            self._loading_timer.start()
        if self.isVisible():
            self.setFocus(Qt.FocusReason.PopupFocusReason)

    def dismiss(self) -> None:
        """ローディングアニメーションを停止し、オーバーレイを非表示にする."""
        self._stop_loading_timer()
        self.setVisible(False)

    def shutdown(self) -> None:
        """タイマー・再生状態表示を安全に停止してオーバーレイを非表示にする."""
        self._is_review_waiting = False
        self._stop_loading_timer()
        self.set_voice_playing(False)
        self.setVisible(False)

    def hideEvent(self, event: QHideEvent) -> None:
        """非表示遷移時はローディングタイマーを確実に停止する."""
        self._stop_loading_timer()
        super().hideEvent(event)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """親ウィジェットのリサイズ・表示イベントに追従して全面ジオメトリを更新する."""
        if watched is self.parentWidget() and event.type() in (
            QEvent.Type.Resize,
            QEvent.Type.Show,
        ):
            self.sync_to_parent()
            if self.isVisible():
                self.raise_()
        return super().eventFilter(watched, event)

    def paintEvent(self, event: QPaintEvent) -> None:
        """セマンティックトークン `surface-overlay` を用いて半透明バックドロップを描画する."""
        painter = QPainter(self)
        painter.fillRect(self.rect(), token_color("surface-overlay", alpha=145))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        """暗幕領域のクリックが背面ウィジェットへ貫通しないよう吸収する."""
        event.accept()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Escape キー押下でオーバーレイを閉じる."""
        if event.key() == Qt.Key.Key_Escape:
            self._on_close_clicked()
            event.accept()
            return
        super().keyPressEvent(event)

    def _on_close_clicked(self) -> None:
        self.dismiss()
        self.dismiss_requested.emit()

    def _on_home_clicked(self) -> None:
        self.dismiss()
        self.home_requested.emit()
