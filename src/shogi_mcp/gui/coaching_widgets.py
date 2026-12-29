"""コーチングモード専用 UI ウィジェット群.

サポート頻度セレクタ・相手 BOT ステータスバー・「ちょっと待った！」バナー・
「チャンス到来！」バナー・盤面下コーチングアクションバーを提供する。
配色はすべて `theme.py` のセマンティックトークン／QSS を参照する。

対応原典: CN-COACH-001, CN-COACH-004, CN-COACH-005, CN-COACH-006, CN-COACH-007, CN-COACH-008
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from shogi_mcp.application import (
    ALL_SUPPORT_FREQUENCIES,
    DEFAULT_SUPPORT_FREQUENCY,
    BlunderWarning,
    ChanceNotice,
    CoachingHighlightPoint,
    GameSnapshot,
    HintStage,
    StrengthLevel,
    SupportFrequency,
)
from shogi_mcp.domain import Participant, Turn
from shogi_mcp.gui.icons import apply_button_icon, load_svg_icon_pixmap
from shogi_mcp.gui.mcp_status_widget import refresh_widget_style

_FREQ_CARD_CAPTIONS: dict[SupportFrequency, str] = {
    SupportFrequency.LOW: "控えめ\n重要局面のみ解説・大きな悪手で停止",
    SupportFrequency.NORMAL: "標準\n要所で解説・明らかな悪手で停止",
    SupportFrequency.HIGH: "手厚い\n毎手解説＋方針先回り・細かく助言",
}


class SupportFrequencySelectorWidget(QWidget):
    """コーチングのサポート頻度（控えめ／標準／手厚い）を選択するウィジェット (CN-COACH-006).

    - `compact=False`: HOME 画面向けの 3 枚カード形式
    - `compact=True`: 対局画面アクションバー向けのコンパクト 3 段セグメント形式
    """

    support_frequency_changed = Signal(object)

    def __init__(
        self,
        *,
        initial_frequency: SupportFrequency = DEFAULT_SUPPORT_FREQUENCY,
        compact: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._compact = compact
        self._frequency: SupportFrequency = SupportFrequency.from_raw(
            initial_frequency,
            default=DEFAULT_SUPPORT_FREQUENCY,
        )
        self._buttons: dict[SupportFrequency, QPushButton] = {}

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        if compact:
            self.segment_frame = QFrame(self)
            self.segment_frame.setProperty("panelRole", "freqSegment")
            seg_layout = QHBoxLayout(self.segment_frame)
            seg_layout.setContentsMargins(4, 2, 3, 2)
            seg_layout.setSpacing(1)

            self.prefix_label = QLabel("頻度", self.segment_frame)
            self.prefix_label.setProperty("labelRole", "strengthPrefix")
            seg_layout.addWidget(self.prefix_label)

            for freq in ALL_SUPPORT_FREQUENCIES:
                btn = QPushButton(freq.display_ja, self.segment_frame)
                btn.setProperty("btnRole", "freqSeg")
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.setToolTip(freq.summary_ja)
                btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
                btn.clicked.connect(lambda _checked=False, f=freq: self._on_button_clicked(f))
                seg_layout.addWidget(btn)
                self._buttons[freq] = btn

            root.addWidget(self.segment_frame)
        else:
            self.segment_frame = QFrame(self)
            self.segment_frame.setFrameShape(QFrame.Shape.NoFrame)
            card_row = QHBoxLayout(self.segment_frame)
            card_row.setContentsMargins(0, 0, 0, 0)
            card_row.setSpacing(10)

            self.prefix_label = QLabel("", self.segment_frame)
            self.prefix_label.setVisible(False)

            for freq in ALL_SUPPORT_FREQUENCIES:
                btn = QPushButton(_FREQ_CARD_CAPTIONS[freq], self.segment_frame)
                btn.setProperty("btnRole", "freqCard")
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.setMinimumHeight(62)
                btn.setToolTip(freq.summary_ja)
                btn.clicked.connect(lambda _checked=False, f=freq: self._on_button_clicked(f))
                card_row.addWidget(btn, 1)
                self._buttons[freq] = btn

            root.addWidget(self.segment_frame, 1)

        self._apply_selection_style()

    @property
    def support_frequency(self) -> SupportFrequency:
        """現在選択されているサポート頻度を返す."""
        return self._frequency

    @property
    def compact(self) -> bool:
        """コンパクトセグメント形式であれば True を返す."""
        return self._compact

    def button_for(self, frequency: SupportFrequency) -> QPushButton:
        """指定頻度に対応するボタンウィジェットを返す."""
        return self._buttons[frequency]

    def set_support_frequency(
        self,
        frequency: SupportFrequency | str,
        *,
        emit: bool = False,
    ) -> None:
        """選択中のサポート頻度を更新する（既定ではシグナルを再送出しない）."""
        resolved = SupportFrequency.from_raw(frequency, default=DEFAULT_SUPPORT_FREQUENCY)
        changed = resolved is not self._frequency
        self._frequency = resolved
        self._apply_selection_style()
        if emit and changed:
            self.support_frequency_changed.emit(self._frequency)

    def _on_button_clicked(self, frequency: SupportFrequency) -> None:
        if frequency is self._frequency:
            return
        self._frequency = frequency
        self._apply_selection_style()
        self.support_frequency_changed.emit(self._frequency)

    def _apply_selection_style(self) -> None:
        for freq, btn in self._buttons.items():
            btn.setProperty("selected", "true" if freq is self._frequency else "false")
            refresh_widget_style(btn)


class BotOpponentBar(QFrame):
    """コーチングモード時に対局相手 BOT 情報と思考中インジケータを表示するバー."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("panelRole", "botStatusBar")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 5, 10, 5)
        layout.setSpacing(8)

        self.bot_title_label = QLabel("相手: 竹 BOT（エンジン単体）", self)
        self.bot_title_label.setProperty("labelRole", "botStatusTitle")
        layout.addWidget(self.bot_title_label, 1)

        self.thinking_indicator_label = QLabel("思考中…", self)
        self.thinking_indicator_label.setProperty("labelRole", "botThinkingBadge")
        self.thinking_indicator_label.setVisible(False)
        layout.addWidget(self.thinking_indicator_label, 0, Qt.AlignmentFlag.AlignVCenter)

    def update_state(
        self,
        *,
        strength_level: StrengthLevel,
        bot_turn: Turn,
        bot_thinking: bool,
        analyzing_move: bool,
    ) -> None:
        """BOT 強さ・手番・思考中インジケータを最新状態へ同期する."""
        self.bot_title_label.setText(
            f"相手: {strength_level.short_ja} BOT（エンジン単体・{bot_turn.display_ja}）"
        )
        if bot_thinking:
            self.thinking_indicator_label.setText("BOT 思考中…")
            self.thinking_indicator_label.setVisible(True)
        elif analyzing_move:
            self.thinking_indicator_label.setText("局面確認中…")
            self.thinking_indicator_label.setVisible(True)
        else:
            self.thinking_indicator_label.setVisible(False)


class BlunderBannerWidget(QFrame):
    """大悪手保留時に表示する非ブロッキング「ちょっと待った！」バナー (CN-COACH-005).

    `CN-COACH-INV-005` 遵守のため、固定の原因ラベル文字列は一切表示せず、
    検証済みの要約文と「やり直す」「そのまま指す」操作ボタンのみを提示する。
    """

    undo_requested = Signal()
    confirm_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("panelRole", "blunderBanner")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(10)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(2)

        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(6)
        self.icon_label = QLabel(self)
        self.icon_label.setFixedSize(16, 16)
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        warn_pm = load_svg_icon_pixmap("warning", color_token="banner-blunder-text", size_px=15)
        if not warn_pm.isNull():
            self.icon_label.setPixmap(warn_pm)
        title_row.addWidget(self.icon_label)
        self.title_label = QLabel("ちょっと待った！", self)
        self.title_label.setProperty("labelRole", "blunderTitle")
        title_row.addWidget(self.title_label, 1)
        text_col.addLayout(title_row)

        self.detail_label = QLabel("評価が大きく下がる手です。", self)
        self.detail_label.setProperty("labelRole", "blunderDetail")
        self.detail_label.setWordWrap(True)
        text_col.addWidget(self.detail_label)
        layout.addLayout(text_col, 1)

        self.undo_button = QPushButton("やり直す", self)
        self.undo_button.setProperty("btnRole", "primary")
        self.undo_button.setCursor(Qt.CursorShape.PointingHandCursor)
        apply_button_icon(self.undo_button, "undo", color_token="text-on-accent", size_px=14)
        self.undo_button.clicked.connect(self.undo_requested.emit)
        layout.addWidget(self.undo_button, 0, Qt.AlignmentFlag.AlignVCenter)

        self.confirm_button = QPushButton("そのまま指す", self)
        self.confirm_button.setProperty("btnRole", "secondary")
        self.confirm_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.confirm_button.clicked.connect(self.confirm_requested.emit)
        layout.addWidget(self.confirm_button, 0, Qt.AlignmentFlag.AlignVCenter)

        self.setVisible(False)

    def show_warning(self, warning: BlunderWarning) -> None:
        """大悪手保留の事実データを反映してバナーを表示する."""
        detail = warning.summary_ja.strip() or "評価が大きく下がる手です。"
        self.detail_label.setText(detail)
        self.setVisible(True)

    def clear_warning(self) -> None:
        """バナーを非表示にする."""
        self.setVisible(False)


class ChanceBannerWidget(QFrame):
    """好機検知時に表示する非ブロッキング「チャンス到来！」バナー (CN-COACH-006)."""

    dismissed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("panelRole", "chanceBanner")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 7, 12, 7)
        layout.setSpacing(8)

        self.icon_label = QLabel(self)
        self.icon_label.setFixedSize(16, 16)
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        spark_pm = load_svg_icon_pixmap("sparkle", color_token="banner-chance-text", size_px=15)
        if not spark_pm.isNull():
            self.icon_label.setPixmap(spark_pm)
        layout.addWidget(self.icon_label, 0, Qt.AlignmentFlag.AlignVCenter)

        self.title_label = QLabel("チャンス到来！", self)
        self.title_label.setProperty("labelRole", "chanceTitle")
        layout.addWidget(self.title_label, 0, Qt.AlignmentFlag.AlignVCenter)

        self.detail_label = QLabel("", self)
        self.detail_label.setProperty("labelRole", "chanceDetail")
        self.detail_label.setWordWrap(True)
        layout.addWidget(self.detail_label, 1, Qt.AlignmentFlag.AlignVCenter)

        self.dismiss_button = QPushButton("", self)
        self.dismiss_button.setProperty("btnRole", "ghost")
        self.dismiss_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.dismiss_button.setToolTip("バナーを閉じる")
        self.dismiss_button.setAccessibleName("バナーを閉じる")
        apply_button_icon(
            self.dismiss_button, "close", color_token="banner-chance-text", size_px=13
        )
        self.dismiss_button.setFixedWidth(26)
        self.dismiss_button.clicked.connect(self._on_dismiss_clicked)
        layout.addWidget(self.dismiss_button, 0, Qt.AlignmentFlag.AlignVCenter)

        self.setVisible(False)

    def _on_dismiss_clicked(self) -> None:
        """ユーザーが「×」で閉じた際に非表示化し `dismissed` シグナルを発火する."""
        self.clear_notice()
        self.dismissed.emit()

    def show_notice(self, notice: ChanceNotice) -> None:
        """ネタバレなしの好機要約を表示する."""
        detail = notice.summary_ja.strip()
        if detail.startswith("チャンス到来！"):
            detail = detail[len("チャンス到来！") :].lstrip(" 　")
        self.detail_label.setText(detail or "形勢を大きく良くできる好機です。")
        self.setVisible(True)

    def clear_notice(self) -> None:
        """好機バナーを非表示にする."""
        self.setVisible(False)


class CoachingActionBar(QFrame):
    """コーチングモード時のみ盤面下へ表示する操作アクションバー＋段階ヒント要約.

    - 段階ヒントボタン: `ヒント ○○○` → `方針 ●○○` → `駒 ●●○` → `矢印 ●●●`（`hint.svg` アイコン付き）
      （レベル表記は一切使用しない: CN-COACH-004）
    - `待った`、`？ 相手の狙いは`、`1手おまかせ`、サポート頻度セグメント
    - ヒント要約バー（`STRATEGY` / `PIECE` 段階はマスク済みテキストのみ表示: CN-COACH-INV-004）
    """

    hint_clicked = Signal()
    undo_clicked = Signal()
    ask_intent_clicked = Signal()
    proxy_move_clicked = Signal()
    support_frequency_changed = Signal(object)

    def __init__(
        self,
        *,
        initial_frequency: SupportFrequency = DEFAULT_SUPPORT_FREQUENCY,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setProperty("panelRole", "coachingActionBar")
        self._hint_stage: HintStage = HintStage.OFF

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(6)

        # 上段: 段階ヒント要約（ヒント表示中または手厚い先回り方針のみ表示）
        self.hint_summary_frame = QFrame(self)
        self.hint_summary_frame.setProperty("panelRole", "coachingHintSummary")
        summary_layout = QHBoxLayout(self.hint_summary_frame)
        summary_layout.setContentsMargins(10, 5, 10, 5)
        summary_layout.setSpacing(6)

        self.hint_summary_icon_label = QLabel(self.hint_summary_frame)
        self.hint_summary_icon_label.setFixedSize(15, 15)
        self.hint_summary_icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint_sum_pm = load_svg_icon_pixmap("hint", color_token="coaching-hint-text", size_px=14)
        if not hint_sum_pm.isNull():
            self.hint_summary_icon_label.setPixmap(hint_sum_pm)
        summary_layout.addWidget(self.hint_summary_icon_label, 0, Qt.AlignmentFlag.AlignVCenter)

        self.hint_summary_label = QLabel("", self.hint_summary_frame)
        self.hint_summary_label.setProperty("labelRole", "coachingHintText")
        self.hint_summary_label.setWordWrap(True)
        summary_layout.addWidget(self.hint_summary_label, 1)
        self.hint_summary_frame.setVisible(False)
        root.addWidget(self.hint_summary_frame)

        # 下段: アクションボタン列＋サポート頻度セグメント
        controls_row = QHBoxLayout()
        controls_row.setContentsMargins(0, 0, 0, 0)
        controls_row.setSpacing(6)

        self.hint_button = QPushButton(HintStage.OFF.button_label_ja, self)
        self.hint_button.setProperty("btnRole", "coachingAction")
        self.hint_button.setProperty("selected", "false")
        self.hint_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hint_button.setToolTip("押すたびに 方針 → 駒 → 矢印 → 非表示 で段階的にヒントを表示")
        apply_button_icon(self.hint_button, "hint", color_token="text-primary", size_px=14)
        self.hint_button.clicked.connect(self.hint_clicked.emit)
        controls_row.addWidget(self.hint_button)

        self.undo_button = QPushButton("待った", self)
        self.undo_button.setProperty("btnRole", "coachingAction")
        self.undo_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.undo_button.setToolTip("あなたの直前の手番まで局面を戻す")
        apply_button_icon(self.undo_button, "undo", color_token="text-primary", size_px=14)
        self.undo_button.clicked.connect(self.undo_clicked.emit)
        controls_row.addWidget(self.undo_button)

        self.intent_button = QPushButton("？ 相手の狙いは", self)
        self.intent_button.setProperty("btnRole", "coachingAction")
        self.intent_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.intent_button.setToolTip("直前の BOT の手の狙いをコーチへ質問する")
        self.intent_button.clicked.connect(self.ask_intent_clicked.emit)
        controls_row.addWidget(self.intent_button)

        self.proxy_move_button = QPushButton("1手おまかせ", self)
        self.proxy_move_button.setProperty("btnRole", "coachingAction")
        self.proxy_move_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.proxy_move_button.setToolTip("推奨手を代わりに 1手指してもらう")
        apply_button_icon(
            self.proxy_move_button, "sparkle", color_token="accent-primary", size_px=14
        )
        self.proxy_move_button.clicked.connect(self.proxy_move_clicked.emit)
        controls_row.addWidget(self.proxy_move_button)

        controls_row.addStretch(1)

        self.frequency_selector = SupportFrequencySelectorWidget(
            initial_frequency=initial_frequency,
            compact=True,
            parent=self,
        )
        self.frequency_selector.support_frequency_changed.connect(
            self.support_frequency_changed.emit
        )
        controls_row.addWidget(self.frequency_selector)

        root.addLayout(controls_row)

    @property
    def hint_stage(self) -> HintStage:
        """現在表示中の段階ヒントステージを返す."""
        return self._hint_stage

    def update_state(
        self,
        snapshot: GameSnapshot,
        *,
        busy: bool = False,
        preview_active: bool = False,
    ) -> None:
        """最新スナップショットに合わせてボタン表記・有効状態・ヒント要約を同期する."""
        cs = snapshot.coaching_state
        if cs is None or not snapshot.is_coaching_mode:
            return

        self._hint_stage = cs.hint_stage
        self.hint_button.setText(cs.hint_stage.button_label_ja)
        apply_button_icon(
            self.hint_button,
            "hint",
            color_token=(
                "status-connected-text" if cs.hint_stage is not HintStage.OFF else "text-primary"
            ),
            size_px=14,
        )
        self.hint_button.setProperty(
            "selected",
            "true" if cs.hint_stage is not HintStage.OFF else "false",
        )
        refresh_widget_style(self.hint_button)

        human_turn_ready = (
            (not snapshot.is_finished)
            and (not preview_active)
            and (not busy)
            and (snapshot.current_participant is Participant.HUMAN)
            and (not cs.has_pending_blunder)
            and (not cs.bot_thinking)
            and (not cs.analyzing_move)
        )
        self.hint_button.setEnabled(human_turn_ready)
        self.proxy_move_button.setEnabled(human_turn_ready)
        self.undo_button.setEnabled(
            (not snapshot.is_finished)
            and (not preview_active)
            and (not busy)
            and (not cs.has_pending_blunder)
            and cs.can_undo
        )
        self.intent_button.setEnabled(
            (not snapshot.is_finished)
            and (not preview_active)
            and (cs.last_bot_move_usi is not None)
        )
        self.frequency_selector.set_support_frequency(snapshot.support_frequency, emit=False)

        # 段階ヒントまたは「手厚い」先回り方針ヒントの要約テキスト表示 (CN-COACH-INV-004 厳守)
        summary_text = ""
        if (
            cs.hint_stage is not HintStage.OFF
            and cs.staged_hint is not None
            and cs.staged_hint.summary_ja.strip()
        ):
            summary_text = f"{cs.hint_stage.label_ja}: {cs.staged_hint.summary_ja.strip()}"
        elif (
            cs.proactive_strategy_hint is not None
            and cs.proactive_strategy_hint.stage is HintStage.STRATEGY
            and cs.proactive_strategy_hint.summary_ja.strip()
        ):
            summary_text = f"方針ヒント: {cs.proactive_strategy_hint.summary_ja.strip()}"

        if summary_text and (not snapshot.is_finished) and (not cs.has_pending_blunder):
            self.hint_summary_label.setText(summary_text)
            self.hint_summary_frame.setVisible(True)
        else:
            self.hint_summary_label.setText("")
            self.hint_summary_frame.setVisible(False)


class PreviewReturnBar(QFrame):
    """終局後の 3 局面振り返りプレビュー中に表示する「振り返りへ戻る」バー (CN-COACH-009)."""

    return_to_review_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("panelRole", "previewReturnBar")
        self._move_index: int | None = None

        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 7, 12, 7)
        layout.setSpacing(10)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(2)

        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(6)
        self.icon_label = QLabel(self)
        self.icon_label.setFixedSize(15, 15)
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pin_pm = load_svg_icon_pixmap("pin", color_token="status-connected-text", size_px=14)
        if not pin_pm.isNull():
            self.icon_label.setPixmap(pin_pm)
        title_row.addWidget(self.icon_label)
        self.title_label = QLabel("振り返りプレビュー中（読み取り専用）", self)
        self.title_label.setProperty("labelRole", "previewReturnTitle")
        title_row.addWidget(self.title_label, 1)
        text_col.addLayout(title_row)

        self.detail_label = QLabel("", self)
        self.detail_label.setProperty("labelRole", "previewReturnDetail")
        self.detail_label.setWordWrap(True)
        text_col.addWidget(self.detail_label)
        layout.addLayout(text_col, 1)

        self.return_button = QPushButton("振り返りへ戻る", self)
        self.return_button.setProperty("btnRole", "primary")
        self.return_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.return_button.clicked.connect(self.return_to_review_requested.emit)
        layout.addWidget(self.return_button, 0, Qt.AlignmentFlag.AlignVCenter)

        self.setVisible(False)

    @property
    def move_index(self) -> int | None:
        """現在プレビュー中の手数インデックスを返す（非表示時は None）."""
        return self._move_index

    def show_preview(
        self,
        move_index: int,
        highlight: CoachingHighlightPoint | None = None,
    ) -> None:
        """対象手数とハイライト要約を表示してプレビュー復帰バーを可視化する."""
        self._move_index = move_index
        if highlight is not None:
            summary = highlight.summary_ja.strip()
            move_part = f"（{highlight.move_ja}）" if highlight.move_ja else ""
            if summary:
                detail = f"{move_index}手目{move_part}【{highlight.kind.display_ja}】 {summary}"
            else:
                detail = f"{move_index}手目{move_part}【{highlight.kind.display_ja}】の局面"
        else:
            detail = f"{move_index}手目の局面を表示中"
        self.detail_label.setText(detail)
        self.setVisible(True)

    def clear_preview(self) -> None:
        """プレビュー復帰バーを非表示化し状態をクリアする."""
        self._move_index = None
        self.detail_label.setText("")
        self.setVisible(False)
