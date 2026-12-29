"""棋譜振り返り画面の上部ツールバーおよび再生コントロールバー.

`review_view.py` から責務分割された独立 UI コンポーネント群を提供する。
配色・余白・状態装飾はすべて `theme.py` のセマンティックプロパティ（QSS）を参照する。

対応原典: CN-PLAY-009, CN-PLAY-010, CN-COACH-010
"""

from __future__ import annotations

from collections.abc import Mapping

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from shogi_mcp.application import (
    GameReviewResult,
    MoveReviewItem,
    MoveReviewVerdict,
    ReviewProgress,
)
from shogi_mcp.gui.icons import apply_button_icon
from shogi_mcp.gui.mcp_status_widget import refresh_widget_style
from shogi_mcp.gui.review_summary_dialog import verdict_badge_info

CHIP_FILTER_ALL = "all"
CHIP_SCROLL_STEP_PX = 220

_VALID_CHIP_FILTERS = frozenset(
    {
        CHIP_FILTER_ALL,
        MoveReviewVerdict.BLUNDER.value,
        MoveReviewVerdict.QUESTION.value,
        MoveReviewVerdict.GOOD.value,
    }
)


class ReviewToolbarWidget(QFrame):
    """見直したい手チップ・種別フィルタ・解析進捗バーをまとめた上部ツールバー."""

    chip_clicked = Signal(int)
    filter_changed = Signal(str)
    analysis_action_clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("panelRole", "reviewToolbar")

        self._verdict_chip_filter: str = CHIP_FILTER_ALL
        self._verdict_chip_buttons: list[tuple[int, QPushButton]] = []

        self._build_ui()

    def _build_ui(self) -> None:
        toolbar_layout = QVBoxLayout(self)
        toolbar_layout.setContentsMargins(14, 6, 14, 6)
        toolbar_layout.setSpacing(5)

        chips_row = QHBoxLayout()
        chips_row.setContentsMargins(0, 0, 0, 0)
        chips_row.setSpacing(6)

        chips_caption = QLabel("見直したい手", self)
        chips_caption.setProperty("labelRole", "cardCaption")
        chips_row.addWidget(chips_caption)

        self.verdict_filter_buttons: dict[str, QPushButton] = {}
        for fkey, flabel in (
            (CHIP_FILTER_ALL, "すべて（0）"),
            (MoveReviewVerdict.BLUNDER.value, "?? (0)"),
            (MoveReviewVerdict.QUESTION.value, "? (0)"),
            (MoveReviewVerdict.GOOD.value, "! (0)"),
        ):
            fbtn = QPushButton(flabel, self)
            fbtn.setProperty("btnRole", "reviewFilterTab")
            fbtn.setProperty("selected", "true" if fkey == CHIP_FILTER_ALL else "false")
            fbtn.setCursor(Qt.CursorShape.PointingHandCursor)
            fbtn.clicked.connect(
                lambda _checked=False, target=fkey: self._on_filter_button_clicked(target)
            )
            chips_row.addWidget(fbtn)
            self.verdict_filter_buttons[fkey] = fbtn

        self.chips_scroll_left_button = QPushButton("‹", self)
        self.chips_scroll_left_button.setProperty("btnRole", "reviewScrollNav")
        self.chips_scroll_left_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.chips_scroll_left_button.setToolTip("左へスクロール")
        self.chips_scroll_left_button.clicked.connect(
            lambda: self._scroll_chips_by(-CHIP_SCROLL_STEP_PX)
        )
        chips_row.addWidget(self.chips_scroll_left_button)

        self.chips_scroll_area = QScrollArea(self)
        self.chips_scroll_area.setProperty("scrollRole", "reviewChipsScroll")
        self.chips_scroll_area.setWidgetResizable(True)
        self.chips_scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.chips_scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.chips_scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.chips_scroll_area.setFixedHeight(32)

        self._chips_strip = QWidget(self.chips_scroll_area)
        self._chips_container = QHBoxLayout(self._chips_strip)
        self._chips_container.setContentsMargins(0, 1, 0, 1)
        self._chips_container.setSpacing(5)

        self.chips_empty_label = QLabel(
            "解析完了後に ? / ?? / ! の局面を表示します",
            self._chips_strip,
        )
        self.chips_empty_label.setProperty("labelRole", "muted")
        self._chips_container.addWidget(self.chips_empty_label)
        self._chips_container.addStretch(1)

        self.chips_scroll_area.setWidget(self._chips_strip)
        chips_row.addWidget(self.chips_scroll_area, 1)

        self.chips_scroll_right_button = QPushButton("›", self)
        self.chips_scroll_right_button.setProperty("btnRole", "reviewScrollNav")
        self.chips_scroll_right_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.chips_scroll_right_button.setToolTip("右へスクロール")
        self.chips_scroll_right_button.clicked.connect(
            lambda: self._scroll_chips_by(CHIP_SCROLL_STEP_PX)
        )
        chips_row.addWidget(self.chips_scroll_right_button)

        self.analysis_status_label = QLabel("", self)
        self.analysis_status_label.setProperty("labelRole", "muted")
        chips_row.addWidget(self.analysis_status_label)

        self.analysis_action_button = QPushButton("再解析", self)
        self.analysis_action_button.setProperty("btnRole", "ghost")
        self.analysis_action_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.analysis_action_button.setVisible(False)
        self.analysis_action_button.clicked.connect(self.analysis_action_clicked.emit)
        chips_row.addWidget(self.analysis_action_button)
        toolbar_layout.addLayout(chips_row)

        self.analysis_progress_bar = QProgressBar(self)
        self.analysis_progress_bar.setProperty("progressRole", "reviewAnalysis")
        self.analysis_progress_bar.setRange(0, 1)
        self.analysis_progress_bar.setValue(0)
        self.analysis_progress_bar.setTextVisible(False)
        self.analysis_progress_bar.setVisible(False)
        toolbar_layout.addWidget(self.analysis_progress_bar)

    @property
    def verdict_chip_filter(self) -> str:
        """現在の見直したい手チップ種別フィルタを返す."""
        return self._verdict_chip_filter

    @property
    def verdict_chip_buttons(self) -> tuple[tuple[int, QPushButton], ...]:
        """現在表示中の見直したい手チップ一覧 `(move_index, button)` を返す."""
        return tuple(self._verdict_chip_buttons)

    def _on_filter_button_clicked(self, filter_key: str) -> None:
        self.set_filter(filter_key)
        self.filter_changed.emit(self._verdict_chip_filter)

    def set_filter(self, filter_key: str) -> str:
        """種別フィルタ選択状態を更新し、正規化後のフィルタキーを返す."""
        self._verdict_chip_filter = (
            filter_key if filter_key in _VALID_CHIP_FILTERS else CHIP_FILTER_ALL
        )
        for key, btn in self.verdict_filter_buttons.items():
            btn.setProperty("selected", "true" if key == self._verdict_chip_filter else "false")
            refresh_widget_style(btn)
        return self._verdict_chip_filter

    def _scroll_chips_by(self, delta_px: int) -> None:
        sb = self.chips_scroll_area.horizontalScrollBar()
        sb.setValue(max(0, min(sb.maximum(), sb.value() + delta_px)))

    def clear_chips(self) -> None:
        """現在配置されている見直したい手チップを破棄する."""
        for _idx, btn in self._verdict_chip_buttons:
            self._chips_container.removeWidget(btn)
            btn.setParent(None)
            btn.deleteLater()
        self._verdict_chip_buttons.clear()

    def rebuild_chips(
        self,
        items_by_move_index: Mapping[int, MoveReviewItem],
        *,
        review_result: GameReviewResult | None,
        current_index: int,
    ) -> None:
        """解析済み診断項目からフィルタタブ件数と横スクロールチップを再構築する."""
        self.clear_chips()
        all_important = [
            it
            for it in sorted(items_by_move_index.values(), key=lambda x: x.move_index)
            if it.analysis_available
            and it.verdict
            in (MoveReviewVerdict.BLUNDER, MoveReviewVerdict.QUESTION, MoveReviewVerdict.GOOD)
        ]
        blunder_count = sum(1 for it in all_important if it.verdict is MoveReviewVerdict.BLUNDER)
        question_count = sum(1 for it in all_important if it.verdict is MoveReviewVerdict.QUESTION)
        good_count = sum(1 for it in all_important if it.verdict is MoveReviewVerdict.GOOD)

        self.verdict_filter_buttons[CHIP_FILTER_ALL].setText(f"すべて（{len(all_important)}）")
        self.verdict_filter_buttons[MoveReviewVerdict.BLUNDER.value].setText(
            f"?? ({blunder_count})"
        )
        self.verdict_filter_buttons[MoveReviewVerdict.QUESTION.value].setText(
            f"? ({question_count})"
        )
        self.verdict_filter_buttons[MoveReviewVerdict.GOOD.value].setText(f"! ({good_count})")

        if self._verdict_chip_filter == CHIP_FILTER_ALL:
            visible_items = all_important
        else:
            visible_items = [
                it for it in all_important if it.verdict.value == self._verdict_chip_filter
            ]

        if not visible_items:
            if not all_important:
                self.chips_empty_label.setText(
                    "見直したい手はまだありません"
                    if review_result is not None and review_result.completed
                    else "解析完了後に ? / ?? / ! の局面を表示します"
                )
            else:
                self.chips_empty_label.setText("選択した種別の手はありません")
            self.chips_empty_label.setVisible(True)
            return

        self.chips_empty_label.setVisible(False)
        for insert_idx, item in enumerate(visible_items):
            mark, _label, _badge_key = verdict_badge_info(item.verdict)
            btn = QPushButton(f"{mark} {item.move_index}手", self._chips_strip)
            btn.setProperty("btnRole", "reviewChip")
            btn.setProperty("verdict", item.verdict.value)
            btn.setProperty("selected", "false")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(f"{item.move_index}手目 {item.played_move_ja}（{item.summary_ja}）")
            btn.clicked.connect(
                lambda _checked=False, move_idx=item.move_index: self.chip_clicked.emit(move_idx)
            )
            self._chips_container.insertWidget(insert_idx, btn)
            self._verdict_chip_buttons.append((item.move_index, btn))
        self.highlight_active_chip(current_index)

    def highlight_active_chip(self, current_index: int) -> None:
        """現在表示中の手数に一致するチップを強調しスクロール追従させる."""
        for move_idx, btn in self._verdict_chip_buttons:
            is_selected = move_idx == current_index
            btn.setProperty("selected", "true" if is_selected else "false")
            refresh_widget_style(btn)
            if is_selected:
                self.chips_scroll_area.ensureWidgetVisible(btn, 24, 0)

    def set_analysis_idle(self, *, has_moves: bool, can_analyze: bool) -> None:
        """非解析待機状態の進捗バー・ラベル・ボタン表示を更新する."""
        self.analysis_progress_bar.setVisible(False)
        self.analysis_status_label.setText("解析データなし" if not has_moves else "")
        self.analysis_action_button.setVisible(can_analyze)
        self.analysis_action_button.setText("解析する")

    def set_analysis_running(self, total_steps: int) -> None:
        """解析開始時の進捗バー・ラベル・中断ボタン表示を更新する."""
        self.analysis_progress_bar.setRange(0, max(1, total_steps))
        self.analysis_progress_bar.setValue(0)
        self.analysis_progress_bar.setVisible(True)
        self.analysis_status_label.setText(f"解析中 0 / {total_steps}手…（途中閲覧できます）")
        self.analysis_action_button.setText("中断")
        self.analysis_action_button.setVisible(True)

    def update_analysis_progress(self, progress: ReviewProgress) -> None:
        """バックグラウンド解析の途中進捗を表示へ反映する."""
        self.analysis_progress_bar.setRange(0, max(1, progress.total_steps))
        self.analysis_progress_bar.setValue(progress.completed_steps)
        self.analysis_status_label.setText(
            f"解析中 {progress.completed_steps} / {progress.total_steps}手…（途中閲覧できます）"
        )

    def set_analysis_complete(
        self,
        result: GameReviewResult,
        *,
        from_cache: bool,
        can_reanalyze: bool,
    ) -> None:
        """解析結果（キャッシュ／完了／中断）をステータス表示へ反映する."""
        self.analysis_progress_bar.setVisible(False)
        if result.cancelled:
            self.analysis_status_label.setText("解析を中断しました")
        elif from_cache:
            self.analysis_status_label.setText("解析済み（キャッシュ読込）")
        elif result.error_count > 0:
            self.analysis_status_label.setText(f"解析完了（一部未取得 {result.error_count} 件）")
        else:
            self.analysis_status_label.setText("解析完了")
        self.analysis_action_button.setText("再解析")
        self.analysis_action_button.setVisible(can_reanalyze)

    def set_analysis_cancelled(self) -> None:
        """手動中断時のステータス表示を更新する."""
        self.analysis_progress_bar.setVisible(False)
        self.analysis_status_label.setText("解析を中断しました")
        self.analysis_action_button.setText("再解析")


class ReviewPlaybackBar(QFrame):
    """盤面下部の手数スライダー・再生操作・盤面反転コントロールバー."""

    slider_value_changed = Signal(int)
    first_clicked = Signal()
    prev_clicked = Signal()
    play_toggle_clicked = Signal()
    next_clicked = Signal()
    last_clicked = Signal()
    flip_clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("panelRole", "reviewPlaybackBar")
        self._build_ui()

    def _build_ui(self) -> None:
        pb_root = QVBoxLayout(self)
        pb_root.setContentsMargins(10, 7, 10, 7)
        pb_root.setSpacing(5)

        slider_row = QHBoxLayout()
        slider_row.setContentsMargins(0, 0, 0, 0)
        slider_row.setSpacing(8)

        self.move_slider = QSlider(Qt.Orientation.Horizontal, self)
        self.move_slider.setRange(0, 0)
        self.move_slider.valueChanged.connect(self.slider_value_changed.emit)
        slider_row.addWidget(self.move_slider, 1)

        self.move_counter_label = QLabel("0 / 0 手目", self)
        self.move_counter_label.setProperty("labelRole", "moveCount")
        self.move_counter_label.setMinimumWidth(78)
        self.move_counter_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        slider_row.addWidget(self.move_counter_label)
        pb_root.addLayout(slider_row)

        ctrl_row = QHBoxLayout()
        ctrl_row.setContentsMargins(0, 0, 0, 0)
        ctrl_row.setSpacing(5)

        self.first_button = QPushButton("|<", self)
        self.first_button.setProperty("btnRole", "playbackControl")
        self.first_button.setToolTip("初手（開始局面）へ [Home]")
        self.first_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.first_button.clicked.connect(self.first_clicked.emit)
        ctrl_row.addWidget(self.first_button)

        self.prev_button = QPushButton("戻る", self)
        apply_button_icon(self.prev_button, "arrow_left", color_token="text-primary", size_px=13)
        self.prev_button.setProperty("btnRole", "playbackControl")
        self.prev_button.setToolTip("1手戻る [←]")
        self.prev_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.prev_button.clicked.connect(self.prev_clicked.emit)
        ctrl_row.addWidget(self.prev_button)

        self.play_button = QPushButton("自動再生", self)
        apply_button_icon(self.play_button, "play", color_token="text-primary", size_px=13)
        self.play_button.setProperty("btnRole", "playbackControl")
        self.play_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.play_button.clicked.connect(self.play_toggle_clicked.emit)
        ctrl_row.addWidget(self.play_button)

        self.next_button = QPushButton("進む", self)
        apply_button_icon(self.next_button, "arrow_right", color_token="text-primary", size_px=13)
        self.next_button.setProperty("btnRole", "playbackControl")
        self.next_button.setToolTip("1手進む [→]")
        self.next_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.next_button.clicked.connect(self.next_clicked.emit)
        ctrl_row.addWidget(self.next_button)

        self.last_button = QPushButton(">|", self)
        self.last_button.setProperty("btnRole", "playbackControl")
        self.last_button.setToolTip("最終手へ [End]")
        self.last_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.last_button.clicked.connect(self.last_clicked.emit)
        ctrl_row.addWidget(self.last_button)

        ctrl_row.addStretch(1)

        self.flip_button = QPushButton("盤面反転", self)
        apply_button_icon(self.flip_button, "flip", color_token="text-primary", size_px=14)
        self.flip_button.setProperty("btnRole", "reviewToggle")
        self.flip_button.setProperty("active", "false")
        self.flip_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.flip_button.clicked.connect(self.flip_clicked.emit)
        ctrl_row.addWidget(self.flip_button)

        pb_root.addLayout(ctrl_row)

    def set_range(self, total_moves: int) -> None:
        """スライダー範囲を `0..total_moves` に初期化し先頭へ戻す."""
        self.move_slider.blockSignals(True)
        self.move_slider.setRange(0, total_moves)
        self.move_slider.setValue(0)
        self.move_slider.blockSignals(False)

    def sync_index(self, current_index: int, total_moves: int) -> None:
        """現在手数・総手数に応じてカウンター・ボタン有効状態・スライダーを同期する."""
        self.move_counter_label.setText(f"{current_index} / {total_moves} 手目")
        self.first_button.setEnabled(current_index > 0)
        self.prev_button.setEnabled(current_index > 0)
        self.next_button.setEnabled(current_index < total_moves)
        self.last_button.setEnabled(current_index < total_moves)
        self.play_button.setEnabled(total_moves > 0)

        self.move_slider.blockSignals(True)
        self.move_slider.setValue(current_index)
        self.move_slider.blockSignals(False)

    def set_auto_playing(self, playing: bool) -> None:
        """自動再生ボタンの文言・アイコンを切り替える."""
        self.play_button.setText("停止" if playing else "自動再生")
        apply_button_icon(
            self.play_button,
            "pause" if playing else "play",
            color_token="text-primary",
            size_px=13,
        )

    def set_flipped(self, flipped: bool) -> None:
        """盤面反転ボタンのアクティブ状態を切り替える."""
        self.flip_button.setProperty("active", "true" if flipped else "false")
        refresh_widget_style(self.flip_button)
