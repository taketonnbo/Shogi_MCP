"""棋譜振り返り画面のアドバイス・解析メモ・質問応答パネル.

`review_view.py` の右カラム「💡 アドバイス」タブの内容を責務分割したモジュール。
診断ヘッダー、実戦手／おすすめ手比較カード、システム「解析メモ」枠、
キャラアバター＆表情連動吹き出し、文字サイズ切替、質問チップ、自由質問欄を提供する。

対応原典: CN-PLAY-009, CN-PLAY-010, CN-COACH-010, CN-COACH-011
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QFont, QMouseEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from shogi_mcp.application import (
    AgentPersona,
    MoveReviewItem,
    MoveReviewVerdict,
    ReviewQuestionKind,
    build_review_question_response,
    get_default_persona,
)
from shogi_mcp.domain import PersonaExpression, Turn
from shogi_mcp.gui.chat_panel import ChatFontSize
from shogi_mcp.gui.icons import load_svg_icon_pixmap
from shogi_mcp.gui.mcp_status_widget import refresh_widget_style
from shogi_mcp.gui.persona_assets import PersonaAssetLoader
from shogi_mcp.gui.review_summary_dialog import (
    format_score_diff_ja,
    verdict_badge_info,
)

ADVISOR_AVATAR_DIAMETER = 46

VERDICT_EXPRESSION_MAP: dict[MoveReviewVerdict, tuple[PersonaExpression, str]] = {
    MoveReviewVerdict.GOOD: (PersonaExpression.SMUG, "お見事"),
    MoveReviewVerdict.NORMAL: (PersonaExpression.NORMAL, ""),
    MoveReviewVerdict.QUESTION: (PersonaExpression.SURPRISED, "むむっ"),
    MoveReviewVerdict.BLUNDER: (PersonaExpression.FRUSTRATED, "惜しい"),
}
EXPRESSION_TAG_LABELS: dict[PersonaExpression, str] = {
    PersonaExpression.NORMAL: "",
    PersonaExpression.SMUG: "お見事",
    PersonaExpression.SURPRISED: "むむっ",
    PersonaExpression.FRUSTRATED: "惜しい",
}


def format_offline_free_question_response(
    item: MoveReviewItem | None,
    question_text: str,
) -> str:
    """自由質問時のオフライン検証済み事実フォールバック応答を返す."""
    if item is None:
        return (
            "この手数は診断対象外か、解析データ待ちです。"
            "見直したい手チップ（? / ?? / !）や解析済みの手を選んで質問できます。"
        )
    if not item.analysis_available:
        return "この局面はエンジン解析データを取得できなかったため、詳細を案内できません。"
    lowered = question_text.strip()
    if any(kw in lowered for kw in ("続き", "その後", "実戦")):
        return build_review_question_response(item, ReviewQuestionKind.ACTUAL_CONTINUATION)
    if any(kw in lowered for kw in ("代案", "おすすめ", "推奨", "最善", "狙い")):
        return build_review_question_response(item, ReviewQuestionKind.RECOMMENDED_AIM)
    if any(kw in lowered for kw in ("他", "候補", "別")):
        return build_review_question_response(item, ReviewQuestionKind.OTHER_CANDIDATES)
    rec = item.recommended_move_ja or "記録なし"
    diff = format_score_diff_ja(item)
    return (
        f"{item.move_index}手目 {item.played_move_ja}（{item.verdict.display_ja} / {diff}）。"
        f"推奨手は「{rec}」です。"
        + (f" 読み筋: {' → '.join(item.recommended_pv_ja)}。" if item.recommended_pv_ja else "")
        + "（オフライン定型応答）"
    )


class ReviewAdvicePanel(QScrollArea):
    """振り返り画面の右カラム「💡 アドバイス」タブ本体パネル."""

    persona_icon_clicked = Signal(object)
    font_size_changed = Signal(str)
    question_chip_clicked = Signal(object)
    free_question_submitted = Signal(str)

    def __init__(
        self,
        *,
        is_agent_connected: Callable[[], bool] | None = None,
        initial_persona: AgentPersona | None = None,
        initial_font_size: ChatFontSize = ChatFontSize.MEDIUM,
        asset_loader: PersonaAssetLoader | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._is_agent_connected = is_agent_connected or (lambda: False)
        self._font_size: ChatFontSize = ChatFontSize.from_value(initial_font_size)
        self._persona: AgentPersona = (
            initial_persona if initial_persona is not None else get_default_persona()
        )
        self._advisor_locked = False
        self._asset_loader: PersonaAssetLoader = (
            asset_loader if asset_loader is not None else PersonaAssetLoader()
        )
        self._current_expression: PersonaExpression = PersonaExpression.NORMAL

        self.setProperty("scrollRole", "reviewSummaryScroll")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self._build_ui()

    def _build_ui(self) -> None:
        advice_page = QWidget(self)
        advice_layout = QVBoxLayout(advice_page)
        advice_layout.setContentsMargins(10, 10, 10, 10)
        advice_layout.setSpacing(10)

        # 診断カードヘッダー
        diag_header = QHBoxLayout()
        diag_header.setSpacing(8)
        self.diag_move_label = QLabel("開始局面", advice_page)
        self.diag_move_label.setProperty("labelRole", "sectionTitle")
        diag_header.addWidget(self.diag_move_label, 1)

        self.diag_verdict_badge = QLabel("待機", advice_page)
        self.diag_verdict_badge.setProperty("reviewBadge", "natural")
        diag_header.addWidget(self.diag_verdict_badge)
        advice_layout.addLayout(diag_header)

        self.diag_diff_label = QLabel("", advice_page)
        self.diag_diff_label.setProperty("labelRole", "muted")
        self.diag_diff_label.setWordWrap(True)
        advice_layout.addWidget(self.diag_diff_label)

        # 実戦手（赤点線） vs おすすめ手（青実線）比較カード
        compare_row = QHBoxLayout()
        compare_row.setSpacing(8)

        actual_card = QFrame(advice_page)
        actual_card.setProperty("panelRole", "reviewCompareActual")
        actual_layout = QVBoxLayout(actual_card)
        actual_layout.setContentsMargins(10, 8, 10, 8)
        actual_layout.setSpacing(3)
        actual_title = QLabel("実戦手（赤点線）", actual_card)
        actual_title.setProperty("labelRole", "reviewCompareActualTitle")
        actual_layout.addWidget(actual_title)
        self.actual_move_label = QLabel("—", actual_card)
        self.actual_move_label.setProperty("labelRole", "sectionTitle")
        self.actual_move_label.setWordWrap(True)
        actual_layout.addWidget(self.actual_move_label)
        compare_row.addWidget(actual_card, 1)

        best_card = QFrame(advice_page)
        best_card.setProperty("panelRole", "reviewCompareBest")
        best_layout = QVBoxLayout(best_card)
        best_layout.setContentsMargins(10, 8, 10, 8)
        best_layout.setSpacing(3)
        best_title = QLabel("おすすめ手（青実線）", best_card)
        best_title.setProperty("labelRole", "reviewCompareBestTitle")
        best_layout.addWidget(best_title)
        self.recommended_move_label = QLabel("—", best_card)
        self.recommended_move_label.setProperty("labelRole", "sectionTitle")
        self.recommended_move_label.setWordWrap(True)
        best_layout.addWidget(self.recommended_move_label)
        compare_row.addWidget(best_card, 1)
        advice_layout.addLayout(compare_row)

        # 案 1: システム「解析メモ」枠（定型解析結果＋読み筋を統合表示し、キャラ吹き出しから分離）
        self.pv_frame = QFrame(advice_page)
        self.pv_frame.setProperty("panelRole", "reviewAnalysisNote")
        pv_layout = QVBoxLayout(self.pv_frame)
        pv_layout.setContentsMargins(10, 8, 10, 8)
        pv_layout.setSpacing(6)

        note_header = QHBoxLayout()
        note_header.setContentsMargins(0, 0, 0, 0)
        note_header.setSpacing(6)
        note_icon = QLabel(self.pv_frame)
        note_icon.setFixedSize(14, 14)
        note_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        note_pm = load_svg_icon_pixmap("settings_note", color_token="text-secondary", size_px=13)
        if not note_pm.isNull():
            note_icon.setPixmap(note_pm)
        note_header.addWidget(note_icon)
        self.analysis_note_caption_label = QLabel("解析メモ", self.pv_frame)
        self.analysis_note_caption_label.setProperty("labelRole", "cardCaption")
        note_header.addWidget(self.analysis_note_caption_label, 1)

        self.analysis_note_badge = QLabel("", self.pv_frame)
        self.analysis_note_badge.setProperty("reviewBadge", "natural")
        self.analysis_note_badge.setVisible(False)
        note_header.addWidget(self.analysis_note_badge)
        pv_layout.addLayout(note_header)

        self.analysis_note_label = QLabel("—", self.pv_frame)
        self.analysis_note_label.setProperty("labelRole", "reviewBubbleBody")
        self.analysis_note_label.setWordWrap(True)
        self.analysis_note_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        pv_layout.addWidget(self.analysis_note_label)

        note_divider = QFrame(self.pv_frame)
        note_divider.setProperty("panelRole", "reviewNoteDivider")
        pv_layout.addWidget(note_divider)

        self.pv_detail_label = QLabel("—", self.pv_frame)
        self.pv_detail_label.setProperty("labelRole", "muted")
        self.pv_detail_label.setWordWrap(True)
        pv_layout.addWidget(self.pv_detail_label)
        advice_layout.addWidget(self.pv_frame)

        # キャラアバター＋表情連動吹き出し（案 A・読み上げなし）
        advisor_row = QHBoxLayout()
        advisor_row.setContentsMargins(0, 0, 0, 0)
        advisor_row.setSpacing(10)

        avatar_col = QVBoxLayout()
        avatar_col.setContentsMargins(0, 2, 0, 0)
        avatar_col.setSpacing(3)
        avatar_col.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)

        self.advisor_avatar_label = QLabel(advice_page)
        self.advisor_avatar_label.setFixedSize(ADVISOR_AVATAR_DIAMETER, ADVISOR_AVATAR_DIAMETER)
        self.advisor_avatar_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.advisor_avatar_label.setCursor(Qt.CursorShape.PointingHandCursor)
        self.advisor_avatar_label.setToolTip("クリックしてキャラクター説明を表示")
        self.advisor_avatar_label.setAccessibleName("キャラクター説明を開く")
        self.advisor_avatar_label.installEventFilter(self)
        avatar_col.addWidget(self.advisor_avatar_label, 0, Qt.AlignmentFlag.AlignHCenter)

        self.advisor_expr_tag = QLabel("", advice_page)
        self.advisor_expr_tag.setProperty("labelRole", "reviewExprTag")
        self.advisor_expr_tag.setProperty("expression", PersonaExpression.NORMAL.value)
        self.advisor_expr_tag.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.advisor_expr_tag.setVisible(False)
        avatar_col.addWidget(self.advisor_expr_tag, 0, Qt.AlignmentFlag.AlignHCenter)
        advisor_row.addLayout(avatar_col, 0)

        bubble_col = QVBoxLayout()
        bubble_col.setContentsMargins(0, 0, 0, 0)
        bubble_col.setSpacing(4)

        advisor_header_row = QHBoxLayout()
        advisor_header_row.setContentsMargins(0, 0, 0, 0)
        advisor_header_row.setSpacing(6)
        self.advisor_name_label = QLabel(self._persona.display_name, advice_page)
        self.advisor_name_label.setProperty("labelRole", "sectionTitle")
        self.advisor_name_label.setTextFormat(Qt.TextFormat.PlainText)
        advisor_header_row.addWidget(self.advisor_name_label)

        self.advisor_mcp_badge = QLabel("MCP 会話可", advice_page)
        self.advisor_mcp_badge.setProperty("badgeRole", "latestMatch")
        self.advisor_mcp_badge.setVisible(False)
        advisor_header_row.addWidget(self.advisor_mcp_badge)
        advisor_header_row.addStretch(1)
        bubble_col.addLayout(advisor_header_row)

        self.commentary_card = QFrame(advice_page)
        self.commentary_card.setProperty("panelRole", "reviewSpeechBubble")
        self.commentary_card.setProperty("bubbleState", "offline")
        comm_layout = QVBoxLayout(self.commentary_card)
        comm_layout.setContentsMargins(12, 9, 12, 9)
        comm_layout.setSpacing(4)
        self.commentary_caption_label = QLabel("アドバイザー会話", self.commentary_card)
        self.commentary_caption_label.setProperty("labelRole", "cardCaption")
        comm_layout.addWidget(self.commentary_caption_label)
        self.commentary_label = QLabel("", self.commentary_card)
        self.commentary_label.setProperty("labelRole", "reviewBubbleBody")
        self.commentary_label.setWordWrap(True)
        self.commentary_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        comm_layout.addWidget(self.commentary_label)
        bubble_col.addWidget(self.commentary_card)

        advisor_row.addLayout(bubble_col, 1)
        advice_layout.addLayout(advisor_row)
        self.refresh_persona_ui()

        # 質問チップ 3 種 + 文字サイズ切替（チャット設定と双方向同期）
        q_header_row = QHBoxLayout()
        q_header_row.setContentsMargins(0, 0, 0, 0)
        q_header_row.setSpacing(6)
        q_chips_caption = QLabel("この局面について質問", advice_page)
        q_chips_caption.setProperty("labelRole", "cardCaption")
        q_header_row.addWidget(q_chips_caption)
        q_header_row.addStretch(1)

        font_caption = QLabel("文字", advice_page)
        font_caption.setProperty("labelRole", "cardCaption")
        q_header_row.addWidget(font_caption)

        self.font_size_segment = QFrame(advice_page)
        self.font_size_segment.setProperty("panelRole", "fontSizeSegment")
        font_seg_layout = QHBoxLayout(self.font_size_segment)
        font_seg_layout.setContentsMargins(2, 2, 2, 2)
        font_seg_layout.setSpacing(2)
        self.font_size_buttons: dict[ChatFontSize, QPushButton] = {}
        for size_option in ChatFontSize:
            fbtn = QPushButton(size_option.label, self.font_size_segment)
            fbtn.setProperty("btnRole", "fontSizeOption")
            fbtn.setProperty("selected", "true" if size_option is self._font_size else "false")
            fbtn.setCursor(Qt.CursorShape.PointingHandCursor)
            fbtn.setToolTip(f"文字サイズ: {size_option.label} ({size_option.body_px}px)")
            fbtn.clicked.connect(
                lambda _checked=False, target=size_option: self.set_chat_font_size(target)
            )
            font_seg_layout.addWidget(fbtn)
            self.font_size_buttons[size_option] = fbtn
        q_header_row.addWidget(self.font_size_segment)
        advice_layout.addLayout(q_header_row)

        q_chips_row = QHBoxLayout()
        q_chips_row.setContentsMargins(0, 0, 0, 0)
        q_chips_row.setSpacing(6)
        self.question_chip_buttons: dict[ReviewQuestionKind, QPushButton] = {}
        for kind in (
            ReviewQuestionKind.ACTUAL_CONTINUATION,
            ReviewQuestionKind.RECOMMENDED_AIM,
            ReviewQuestionKind.OTHER_CANDIDATES,
        ):
            btn = QPushButton(kind.label_ja, advice_page)
            btn.setProperty("btnRole", "reviewQuestionChip")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, k=kind: self.question_chip_clicked.emit(k))
            q_chips_row.addWidget(btn)
            self.question_chip_buttons[kind] = btn
        q_chips_row.addStretch(1)
        advice_layout.addLayout(q_chips_row)

        # 自由質問欄
        ask_row = QHBoxLayout()
        ask_row.setContentsMargins(0, 0, 0, 0)
        ask_row.setSpacing(6)
        self.question_input = QLineEdit(advice_page)
        self.question_input.setProperty("inputRole", "reviewQuestion")
        self.question_input.setPlaceholderText("この手について自由に質問…")
        self.question_input.returnPressed.connect(self._emit_free_question)
        ask_row.addWidget(self.question_input, 1)

        self.ask_button = QPushButton("質問する", advice_page)
        self.ask_button.setProperty("btnRole", "primary")
        self.ask_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.ask_button.clicked.connect(self._emit_free_question)
        ask_row.addWidget(self.ask_button)
        advice_layout.addLayout(ask_row)
        self._apply_chat_font_size_to_widgets()

        advice_layout.addStretch(1)
        self.setWidget(advice_page)

    def _emit_free_question(self) -> None:
        text = self.question_input.text().strip()
        if not text:
            return
        self.question_input.clear()
        self.free_question_submitted.emit(text)

    @property
    def advisor_persona(self) -> AgentPersona:
        """現在アドバイス欄に表示中のキャラクターを返す."""
        return self._persona

    @property
    def advisor_expression(self) -> PersonaExpression:
        """現在のアドバイスキャラ表情を返す."""
        return self._current_expression

    @property
    def chat_font_size(self) -> ChatFontSize:
        """現在の回答・質問欄の文字サイズプリセットを返す."""
        return self._font_size

    @property
    def is_advisor_locked(self) -> bool:
        """振り返りセッション中にアドバイザーが固定されていれば True を返す."""
        return self._advisor_locked

    @property
    def is_bubble_waiting(self) -> bool:
        """会話吹き出しが MCP 回答待機中であれば True を返す."""
        return bool(self.commentary_card.property("bubbleState") == "waiting")

    def unlock_advisor(self) -> None:
        """振り返り離脱時にアドバイザー固定を解除する."""
        self._advisor_locked = False

    def set_persona(self, persona: AgentPersona, *, locked: bool = False) -> bool:
        """振り返りアドバイス欄のキャラクター表示を設定する.

        ロック中に `locked=False` で呼ばれた場合は更新せず False を返す。
        """
        if not locked and self._advisor_locked:
            return False
        self._persona = persona
        if locked:
            self._advisor_locked = True
        self.refresh_persona_ui()
        return True

    def set_expression(self, expression: PersonaExpression) -> None:
        """アドバイスキャラの表情を切り替えて再描画する."""
        self._current_expression = expression
        self.refresh_persona_ui()

    def refresh_mcp_badge(self) -> None:
        """MCP 接続状態に応じて会話可バッジの表示を更新する."""
        self.advisor_mcp_badge.setVisible(bool(self._is_agent_connected()))

    def refresh_persona_ui(self) -> None:
        """キャラ名・アバター画像・表情タグ・MCP バッジ・待機吹き出しを再描画する."""
        self.advisor_name_label.setText(self._persona.display_name)
        pixmap = self._asset_loader.load_avatar_pixmap(
            self._persona,
            diameter=ADVISOR_AVATAR_DIAMETER,
            expression=self._current_expression,
        )
        self.advisor_avatar_label.setPixmap(pixmap)
        tag_text = EXPRESSION_TAG_LABELS.get(self._current_expression, "")
        self.advisor_expr_tag.setText(tag_text)
        self.advisor_expr_tag.setProperty("expression", self._current_expression.value)
        self.advisor_expr_tag.setVisible(bool(tag_text))
        refresh_widget_style(self.advisor_expr_tag)
        self.refresh_mcp_badge()
        if self.commentary_card.property("bubbleState") in ("offline", "idle"):
            self.set_advisor_bubble_placeholder()

    def set_chat_font_size(self, size: ChatFontSize | str) -> None:
        """回答吹き出し・解析メモ・質問入力欄の文字サイズを切り替える."""
        resolved = ChatFontSize.from_value(size)
        changed = resolved is not self._font_size
        self._font_size = resolved
        for option, btn in self.font_size_buttons.items():
            btn.setProperty("selected", "true" if option is resolved else "false")
            refresh_widget_style(btn)
        self._apply_chat_font_size_to_widgets()
        if changed:
            self.font_size_changed.emit(resolved.value)

    def _apply_chat_font_size_to_widgets(self) -> None:
        body_px = self._font_size.body_px
        meta_px = self._font_size.meta_px
        for widget in (self.commentary_label, self.analysis_note_label, self.question_input):
            font = QFont(widget.font())
            font.setPixelSize(body_px)
            widget.setFont(font)
            widget.updateGeometry()
        for meta_widget in (
            self.commentary_caption_label,
            self.analysis_note_caption_label,
            self.pv_detail_label,
        ):
            mfont = QFont(meta_widget.font())
            mfont.setPixelSize(meta_px)
            meta_widget.setFont(mfont)
            meta_widget.updateGeometry()
        self.question_input.setMinimumHeight(max(30, body_px + 16))
        self.updateGeometry()

    def set_verdict_badge(self, text: str, badge_key: str) -> None:
        """診断分類バッジのテキストと QSS スタイルを切り替える."""
        self.diag_verdict_badge.setText(text)
        self.diag_verdict_badge.setProperty("reviewBadge", badge_key)
        refresh_widget_style(self.diag_verdict_badge)

    def set_analysis_note(
        self,
        *,
        caption: str,
        badge_text: str,
        note_text: str,
        pv_text: str | None = None,
    ) -> None:
        """システム「解析メモ」枠のタイトル・バッジ・本文・読み筋を更新する."""
        self.analysis_note_caption_label.setText(caption)
        self.analysis_note_badge.setText(badge_text)
        self.analysis_note_badge.setVisible(bool(badge_text))
        self.analysis_note_label.setText(note_text)
        if pv_text is not None:
            self.pv_detail_label.setText(pv_text)

    def set_bubble_state(self, state: str) -> None:
        """吹き出し状態プロパティを切り替えつつピクセルフォントサイズを維持する."""
        self.commentary_card.setProperty("bubbleState", state)
        refresh_widget_style(self.commentary_card)
        refresh_widget_style(self.commentary_label)
        # polish() が QLabel のピクセルフォント指定を既定サイズへリセットするのを防ぐ
        body_font = QFont(self.commentary_label.font())
        body_font.setPixelSize(self._font_size.body_px)
        self.commentary_label.setFont(body_font)
        meta_font = QFont(self.commentary_caption_label.font())
        meta_font.setPixelSize(self._font_size.meta_px)
        self.commentary_caption_label.setFont(meta_font)

    def set_advisor_bubble_placeholder(self) -> None:
        """MCP 接続有無に応じた吹き出しプレースホルダー表示を行う."""
        if self._is_agent_connected():
            self.commentary_caption_label.setText(f"{self._persona.display_name}（待機中）")
            self.commentary_label.setText(
                "気になる手があれば、下のボタンや入力欄から気軽に聞いてくださいね。"
            )
            self.set_bubble_state("idle")
        else:
            self.commentary_caption_label.setText("アドバイザー会話（オフライン）")
            self.commentary_label.setText(
                f"MCP 接続すると、この局面について{self._persona.display_name}と直接会話できます。"
            )
            self.set_bubble_state("offline")

    def set_question_controls_enabled(self, enabled: bool) -> None:
        """質問チップおよび自由質問欄の有効／無効を切り替える."""
        for btn in self.question_chip_buttons.values():
            btn.setEnabled(enabled)
        self.question_input.setEnabled(enabled)
        self.ask_button.setEnabled(enabled)

    def show_initial_position(self) -> None:
        """開始局面（0 手目）の診断・解析メモ・吹き出し表示へ更新する."""
        self.diag_move_label.setText("開始局面（平手）")
        self.set_verdict_badge("・ 開始", "natural")
        self.diag_diff_label.setText(
            "再生バー・←/→ キー・棋譜タブ・見直したい手チップで局面を移動できます。"
        )
        self.actual_move_label.setText("—")
        self.recommended_move_label.setText("—")
        self.set_analysis_note(
            caption="解析メモ",
            badge_text="",
            note_text=(
                "見直したい手チップ（? / ?? / !）を選ぶと、実戦手とおすすめ手を比較できます。"
            ),
            pv_text="—",
        )
        self.set_expression(PersonaExpression.NORMAL)
        self.set_advisor_bubble_placeholder()
        self.set_question_controls_enabled(False)

    def show_unanalyzed_move(
        self,
        *,
        move_label: str,
        target_turn: Turn,
        has_moves: bool,
    ) -> None:
        """解析対象外または解析待ち手数の表示へ更新する."""
        self.diag_move_label.setText(move_label)
        self.set_verdict_badge("・ 参考", "natural")
        self.diag_diff_label.setText(
            "解析対象外の手番、または解析待ちの局面です。" if has_moves else "手数がありません。"
        )
        move_text = move_label.split(" ", 2)[-1]
        self.actual_move_label.setText(move_text)
        self.recommended_move_label.setText("—")
        self.set_analysis_note(
            caption="解析メモ",
            badge_text="参考",
            note_text=(
                f"現在の視点は「{target_turn.display_ja}」です。"
                "視点側の手を選ぶと詳細診断と質問チップを利用できます。"
            ),
            pv_text="—",
        )
        self.set_expression(PersonaExpression.NORMAL)
        self.set_advisor_bubble_placeholder()
        self.set_question_controls_enabled(False)

    def show_review_item(
        self,
        *,
        move_label: str,
        item: MoveReviewItem,
        preserve_waiting_bubble: bool,
    ) -> None:
        """診断済み手数の比較カード・解析メモ・キャラ表情・質問操作を更新する."""
        self.diag_move_label.setText(move_label)
        mark, v_label, badge_key = verdict_badge_info(item.verdict)
        self.set_verdict_badge(f"{mark} {v_label}", badge_key)
        self.diag_diff_label.setText(format_score_diff_ja(item))
        self.actual_move_label.setText(item.played_move_ja)
        self.recommended_move_label.setText(item.recommended_move_ja or "—")

        pv_lines: list[str] = []
        if item.recommended_pv_ja:
            pv_lines.append(f"おすすめ筋: {' → '.join(item.recommended_pv_ja)}")
        if item.actual_pv_ja:
            pv_lines.append(f"実戦の続き: {' → '.join(item.actual_pv_ja)}")
        pv_text = "\n".join(pv_lines) if pv_lines else "読み筋データなし"

        matched = (
            item.analysis_available
            and item.recommended_move_usi is not None
            and item.played_move_usi == item.recommended_move_usi
        )
        note_badge = "推奨手と一致" if matched else (v_label if item.analysis_available else "")
        note_text = item.summary_ja or item.offline_commentary_ja
        if not item.analysis_available:
            note_text = item.offline_commentary_ja or "解析データを取得できませんでした。"
        self.set_analysis_note(
            caption="解析メモ",
            badge_text=note_badge,
            note_text=note_text,
            pv_text=pv_text,
        )

        expr, _tag = VERDICT_EXPRESSION_MAP.get(item.verdict, (PersonaExpression.NORMAL, ""))
        if not preserve_waiting_bubble:
            self.set_expression(expr)
            self.set_advisor_bubble_placeholder()
        self.refresh_mcp_badge()
        self.set_question_controls_enabled(True)

    def show_question_waiting(self, question_text: str) -> None:
        """MCP 回答待機中の吹き出し表示に切り替える."""
        self.commentary_caption_label.setText(f"コーチへ質問中: {question_text}")
        self.commentary_label.setText("コーチの回答を待っています…")
        self.set_bubble_state("waiting")

    def show_agent_reply(
        self,
        text: str,
        expression: PersonaExpression | None = None,
    ) -> None:
        """MCP 応答テキストを会話吹き出しへ反映し必要に応じ表情を切り替える."""
        self.commentary_caption_label.setText(f"{self._persona.display_name}からの回答")
        self.commentary_label.setText(text)
        self.set_bubble_state("replied")
        if expression is not None:
            self.set_expression(expression)

    def show_offline_answer(
        self,
        item: MoveReviewItem | None,
        question_kind: ReviewQuestionKind | None,
        question_text: str,
    ) -> None:
        """オフライン検証済み事実フォールバック回答を解析メモ枠へ表示する."""
        if item is None:
            self.set_analysis_note(
                caption="解析メモ（オフライン回答）",
                badge_text="",
                note_text=format_offline_free_question_response(None, question_text),
            )
            return
        if question_kind is not None:
            answer = build_review_question_response(item, question_kind)
            caption = f"解析メモ（{question_kind.label_ja}）"
        else:
            answer = format_offline_free_question_response(item, question_text)
            caption = f"解析メモ（{question_text[:18]}）"
        self.set_analysis_note(caption=caption, badge_text="オフライン", note_text=answer)
        if self.is_bubble_waiting:
            self.set_advisor_bubble_placeholder()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """キャラアイコンクリックを検出して `persona_icon_clicked` を発火する."""
        if (
            watched is self.advisor_avatar_label
            and event.type() == QEvent.Type.MouseButtonRelease
            and isinstance(event, QMouseEvent)
            and event.button() == Qt.MouseButton.LeftButton
        ):
            self.persona_icon_clicked.emit(self._persona)
            return True
        return super().eventFilter(watched, event)
