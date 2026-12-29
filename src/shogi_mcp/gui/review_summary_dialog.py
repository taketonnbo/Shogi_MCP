"""見直したい 3 局面 まとめカルテダイアログ (CN-COACH-010, CN-COACH-INV-008)."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from shogi_mcp.application import (
    GameReviewResult,
    MoveReviewItem,
    MoveReviewVerdict,
)
from shogi_mcp.gui.icons import apply_button_icon, load_svg_icon_pixmap
from shogi_mcp.gui.theme import review_badge_tokens

_VERDICT_BADGE_MAP: dict[MoveReviewVerdict, tuple[str, str]] = {
    MoveReviewVerdict.GOOD: ("!", "good"),
    MoveReviewVerdict.NORMAL: ("・", "natural"),
    MoveReviewVerdict.QUESTION: ("?", "dubious"),
    MoveReviewVerdict.BLUNDER: ("??", "blunder"),
}


def verdict_badge_info(verdict: MoveReviewVerdict) -> tuple[str, str, str]:
    """診断分類に対応する `(マーク, 表示名, QSS reviewBadge キー)` を返す."""
    mark, badge_key = _VERDICT_BADGE_MAP.get(verdict, ("・", "natural"))
    _ = review_badge_tokens(badge_key)
    return (mark, verdict.display_ja, badge_key)


def format_score_diff_ja(item: MoveReviewItem) -> str:
    """評価値差・詰み状況を内部定数非漏出で人間向けに整形する."""
    if not item.analysis_available:
        return "解析データ未取得"
    if item.is_mated_after:
        if item.mate_in_plies is not None and item.mate_in_plies > 0:
            return f"被詰み筋（約{item.mate_in_plies}手）"
        return "被詰み筋"
    if item.missed_winning_mate:
        return "勝ちの詰み筋あり"
    if item.recommended_move_usi == item.played_move_usi:
        return "推奨手と一致"
    if item.score_drop_cp > 0:
        return f"評価差 -{item.score_drop_cp}点相当"
    return "評価差 0点相当"


def format_review_summary_markdown(
    title: str,
    result: GameReviewResult,
) -> str:
    """まとめカルテをクリップボードコピー用テキストへ整形する."""
    lines: list[str] = [
        f"【振り返りまとめカルテ】{title}",
        f"対象手番: {result.target_turn.display_ja} / 総手数: {result.total_moves}手 / "
        f"診断済み: {result.analyzed_count}手",
    ]
    if result.focus_points:
        lines.append("")
        lines.append("■ 見直したい局面")
        for idx, item in enumerate(result.focus_points[:3], start=1):
            mark, label, _ = verdict_badge_info(item.verdict)
            rec = item.recommended_move_ja or "—"
            lines.append(
                f"{idx}. {item.move_index}手目 [{mark} {label}] "
                f"実戦: {item.played_move_ja} / おすすめ: {rec}（{format_score_diff_ja(item)}）"
            )
            if item.recommended_pv_ja:
                lines.append(f"   読み筋: {' → '.join(item.recommended_pv_ja)}")
    else:
        lines.append("")
        lines.append("■ 見直したい局面")
        lines.append("大きな評価低下は検出されませんでした。")

    if result.good_moves:
        lines.append("")
        lines.append("■ 好手ピックアップ")
        for item in result.good_moves[:3]:
            lines.append(f"- {item.move_index}手目 {item.played_move_ja}")

    if result.next_game_focus_ja:
        lines.append("")
        lines.append("■ 次の対局で意識すること")
        for tip in result.next_game_focus_ja:
            lines.append(f"- {tip}")

    return "\n".join(lines)


class ReviewSummaryDialog(QDialog):
    """最大 3 局面カード＋次の対局で意識すること＋ジャンプ＋コピーを備えたまとめカルテ."""

    jump_to_move_requested = Signal(int)

    def __init__(
        self,
        *,
        match_title: str,
        result: GameReviewResult,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._match_title = match_title
        self._result = result
        self._summary_text = format_review_summary_markdown(match_title, result)
        self.focus_jump_buttons: list[QPushButton] = []

        self.setProperty("dialogRole", "modal")
        self.setModal(True)
        self.setWindowTitle("見直したい 3 局面 — まとめカルテ")
        self.resize(640, 560)
        self.setMinimumWidth(480)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 16)
        root.setSpacing(12)

        # ヘッダー情報
        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        title_icon = QLabel(self)
        title_icon.setFixedSize(20, 20)
        title_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        clip_pm = load_svg_icon_pixmap("clipboard", color_token="text-primary", size_px=18)
        if not clip_pm.isNull():
            title_icon.setPixmap(clip_pm)
        title_row.addWidget(title_icon)
        title_label = QLabel("振り返りまとめカルテ", self)
        title_label.setProperty("labelRole", "overlayTitle")
        title_row.addWidget(title_label, 1)
        root.addLayout(title_row)

        good_count = sum(1 for it in result.items if it.verdict is MoveReviewVerdict.GOOD)
        question_count = sum(1 for it in result.items if it.verdict is MoveReviewVerdict.QUESTION)
        blunder_count = sum(1 for it in result.items if it.verdict is MoveReviewVerdict.BLUNDER)
        status_note = "解析完了" if result.completed else "解析途中"
        meta_label = QLabel(
            f"{match_title} · 視点: {result.target_turn.display_ja} · {status_note} "
            f"（好手 {good_count} / やや疑問 {question_count} / 見直し推奨 {blunder_count}）",
            self,
        )
        meta_label.setProperty("labelRole", "muted")
        meta_label.setTextFormat(Qt.TextFormat.PlainText)
        meta_label.setWordWrap(True)
        root.addWidget(meta_label)

        # スクロール領域（最大 3 局面カード＋好手＋次の対局で意識すること）
        scroll = QScrollArea(self)
        scroll.setProperty("scrollRole", "reviewSummaryScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        body = QWidget(scroll)
        body_layout = QVBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 4, 0)
        body_layout.setSpacing(10)

        focus_heading = QLabel("見直したい局面（最大 3 局面）", body)
        focus_heading.setProperty("labelRole", "sectionTitle")
        body_layout.addWidget(focus_heading)

        if result.focus_points:
            for idx, item in enumerate(result.focus_points[:3], start=1):
                card = self._build_focus_card(body, idx, item)
                body_layout.addWidget(card)
        else:
            empty_card = QFrame(body)
            empty_card.setProperty("panelRole", "reviewSummaryCard")
            empty_layout = QVBoxLayout(empty_card)
            empty_layout.setContentsMargins(14, 14, 14, 14)
            empty_lbl = QLabel(
                "大きな評価低下は検出されませんでした。安定した一局でした。",
                empty_card,
            )
            empty_lbl.setProperty("labelRole", "muted")
            empty_lbl.setWordWrap(True)
            empty_layout.addWidget(empty_lbl)
            body_layout.addWidget(empty_card)

        if result.good_moves:
            good_heading = QLabel("好手ピックアップ", body)
            good_heading.setProperty("labelRole", "sectionTitle")
            body_layout.addWidget(good_heading)

            good_row = QHBoxLayout()
            good_row.setSpacing(6)
            for item in result.good_moves[:3]:
                chip = QPushButton(f"! {item.move_index}手目 {item.played_move_ja}", body)
                chip.setProperty("btnRole", "reviewChip")
                chip.setProperty("verdict", "good")
                chip.setCursor(Qt.CursorShape.PointingHandCursor)
                chip.clicked.connect(
                    lambda _checked=False, move_idx=item.move_index: self._on_jump_clicked(move_idx)
                )
                good_row.addWidget(chip)
            good_row.addStretch(1)
            body_layout.addLayout(good_row)

        focus_tips_card = QFrame(body)
        focus_tips_card.setProperty("panelRole", "reviewSummaryFocus")
        tips_layout = QVBoxLayout(focus_tips_card)
        tips_layout.setContentsMargins(14, 12, 14, 12)
        tips_layout.setSpacing(6)

        tips_heading = QLabel("次の対局で意識すること", focus_tips_card)
        tips_heading.setProperty("labelRole", "wizardSummaryTitle")
        tips_layout.addWidget(tips_heading)

        tips = result.next_game_focus_ja or (
            "解析完了後に見直しポイントと意識する項目がまとまります。",
        )
        for tip in tips:
            tip_lbl = QLabel(f"・{tip}", focus_tips_card)
            tip_lbl.setProperty("labelRole", "overlayCommentText")
            tip_lbl.setWordWrap(True)
            tips_layout.addWidget(tip_lbl)

        body_layout.addWidget(focus_tips_card)
        body_layout.addStretch(1)
        scroll.setWidget(body)
        root.addWidget(scroll, 1)

        # コピーフィードバック＆フッターボタン
        footer = QHBoxLayout()
        footer.setSpacing(10)

        self.copy_feedback_label = QLabel("", self)
        self.copy_feedback_label.setProperty("labelRole", "kifSuccessText")
        footer.addWidget(self.copy_feedback_label, 1)

        self.copy_button = QPushButton("まとめをコピー", self)
        self.copy_button.setProperty("btnRole", "secondary")
        self.copy_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.copy_button.clicked.connect(self._on_copy_clicked)
        footer.addWidget(self.copy_button)

        self.close_button = QPushButton("閉じる", self)
        self.close_button.setProperty("btnRole", "primary")
        self.close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_button.clicked.connect(self.accept)
        footer.addWidget(self.close_button)
        root.addLayout(footer)

    @property
    def summary_text(self) -> str:
        """コピー対象のまとめカルテテキストを返す."""
        return self._summary_text

    def _build_focus_card(self, parent: QWidget, idx: int, item: MoveReviewItem) -> QFrame:
        card = QFrame(parent)
        card.setProperty("panelRole", "reviewSummaryCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(6)

        header = QHBoxLayout()
        header.setSpacing(8)
        mark, label, badge_key = verdict_badge_info(item.verdict)

        badge = QLabel(f"{mark} {label}", card)
        badge.setProperty("reviewBadge", badge_key)
        header.addWidget(badge)

        move_title = QLabel(f"#{idx} {item.move_index}手目（{item.turn.display_ja}）", card)
        move_title.setProperty("labelRole", "sectionTitle")
        header.addWidget(move_title)

        diff_label = QLabel(format_score_diff_ja(item), card)
        diff_label.setProperty("labelRole", "muted")
        header.addWidget(diff_label, 1)

        jump_btn = QPushButton("この局面へジャンプ", card)
        apply_button_icon(jump_btn, "arrow_right", color_token="text-primary", size_px=13)
        jump_btn.setProperty("btnRole", "secondary")
        jump_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        jump_btn.clicked.connect(
            lambda _checked=False, move_idx=item.move_index: self._on_jump_clicked(move_idx)
        )
        header.addWidget(jump_btn)
        self.focus_jump_buttons.append(jump_btn)
        layout.addLayout(header)

        rec_text = item.recommended_move_ja or "—"
        compare = QLabel(
            f"実戦手: {item.played_move_ja}　／　おすすめ手: {rec_text}",
            card,
        )
        compare.setProperty("labelRole", "overlayCommentText")
        compare.setWordWrap(True)
        layout.addWidget(compare)

        if item.recommended_pv_ja:
            pv_lbl = QLabel(f"読み筋: {' → '.join(item.recommended_pv_ja)}", card)
            pv_lbl.setProperty("labelRole", "muted")
            pv_lbl.setWordWrap(True)
            layout.addWidget(pv_lbl)

        return card

    def _on_jump_clicked(self, move_index: int) -> None:
        self.jump_to_move_requested.emit(move_index)
        self.accept()

    def _on_copy_clicked(self) -> None:
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(self._summary_text)
        self.copy_feedback_label.setText("まとめをクリップボードにコピーしました")
