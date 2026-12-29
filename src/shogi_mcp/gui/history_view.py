"""対局履歴一覧画面（検索・フィルタ・直前バッジ・外部 .kif タグ・確認付き削除・状態維持）.

対応原典: CN-PLAY-009, CN-PLAY-010, CN-PLAY-INV-001
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from shogi_mcp.application import MatchHistoryEntry, MatchHistorySource
from shogi_mcp.gui.home_view import format_history_count_badge
from shogi_mcp.gui.icons import apply_button_icon
from shogi_mcp.gui.mcp_status_widget import refresh_widget_style

ConfirmDeleteCallback = Callable[[QWidget, str, str], bool]

FILTER_OUTCOME_ALL = "all"
FILTER_OUTCOME_WIN = "win"
FILTER_OUTCOME_LOSS = "loss"
FILTER_OUTCOME_DRAW = "draw"

FILTER_SOURCE_ALL = "all"
FILTER_SOURCE_NORMAL = MatchHistorySource.NORMAL.value
FILTER_SOURCE_COACHING = MatchHistorySource.COACHING.value
FILTER_SOURCE_KIF_IMPORT = MatchHistorySource.KIF_IMPORT.value

_OUTCOME_FILTER_OPTIONS: tuple[tuple[str, str], ...] = (
    (FILTER_OUTCOME_ALL, "すべて"),
    (FILTER_OUTCOME_WIN, "勝ち"),
    (FILTER_OUTCOME_LOSS, "負け"),
    (FILTER_OUTCOME_DRAW, "引分"),
)
_SOURCE_FILTER_OPTIONS: tuple[tuple[str, str], ...] = (
    (FILTER_SOURCE_ALL, "すべて"),
    (FILTER_SOURCE_NORMAL, "通常"),
    (FILTER_SOURCE_COACHING, "指導"),
    (FILTER_SOURCE_KIF_IMPORT, "外部 .kif"),
)


def _default_confirm_delete(parent: QWidget, title: str, message: str) -> bool:
    reply = QMessageBox.question(
        parent,
        title,
        message,
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    return reply == QMessageBox.StandardButton.Yes


def resolve_history_outcome_key(entry: MatchHistoryEntry) -> str:
    """履歴エントリからフィルタ用勝敗区分（`win` / `loss` / `draw`）を判定する."""
    if entry.winner_turn is None or entry.human_turn is None:
        return FILTER_OUTCOME_DRAW
    if entry.winner_turn is entry.human_turn:
        return FILTER_OUTCOME_WIN
    return FILTER_OUTCOME_LOSS


def format_history_outcome_badge(entry: MatchHistoryEntry) -> tuple[str, str]:
    """一覧行の勝敗バッジ `(表示テキスト, badgeRole)` を返す."""
    if entry.winner_turn is None:
        if entry.result_summary_ja:
            return (entry.result_summary_ja, "historyResultNeutral")
        return ("引き分け／未終局", "historyResultNeutral")
    if entry.human_turn is not None:
        if entry.winner_turn is entry.human_turn:
            return ("勝ち", "historyResultWin")
        return ("負け", "historyResultLoss")
    return (f"{entry.winner_turn.display_ja}勝ち", "historyResultNeutral")


def format_history_datetime_local(iso_text: str) -> str:
    """UTC ISO 日時文字列をローカル表示（`YYYY-MM-DD HH:MM`）へ整形する."""
    cleaned = iso_text.strip()
    if not cleaned:
        return ""
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(cleaned)
    except ValueError:
        return iso_text[:16]
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone().strftime("%Y-%m-%d %H:%M")


def format_history_match_title(entry: MatchHistoryEntry) -> str:
    """履歴エントリの対局タイトル（例: `あなた vs アリス` / `太郎 vs 花子`）を整形する."""
    return f"{entry.sente_name} vs {entry.gote_name}"


def format_latest_match_summary_text(entry: MatchHistoryEntry) -> str:
    """ホーム画面（案 A）の直前対局サマリー行向けテキストを整形する."""
    date_part = format_history_datetime_local(entry.played_at)[:10]
    outcome_text, _ = format_history_outcome_badge(entry)
    title = format_history_match_title(entry)
    parts = [title, f"{entry.move_count}手", outcome_text]
    if date_part:
        parts.append(date_part)
    return " · ".join(parts)


def filter_history_entries(
    entries: Sequence[MatchHistoryEntry],
    *,
    outcome: str = FILTER_OUTCOME_ALL,
    source: str = FILTER_SOURCE_ALL,
    query: str = "",
) -> list[MatchHistoryEntry]:
    """勝敗・種別・検索文字列で履歴エントリ一覧を絞り込む."""
    normalized_query = query.strip().lower()
    result: list[MatchHistoryEntry] = []
    for entry in entries:
        if outcome != FILTER_OUTCOME_ALL and resolve_history_outcome_key(entry) != outcome:
            continue
        if source != FILTER_SOURCE_ALL and entry.source.value != source:
            continue
        if normalized_query:
            haystack = " ".join(
                (
                    entry.sente_name,
                    entry.gote_name,
                    entry.event or "",
                    entry.result_summary_ja,
                    entry.source.label_ja,
                    format_history_datetime_local(entry.played_at),
                    format_history_outcome_badge(entry)[0],
                )
            ).lower()
            if normalized_query not in haystack:
                continue
        result.append(entry)
    return result


class HistoryRowWidget(QFrame):
    """対局履歴一覧の 1 件カード行ウィジェット."""

    review_clicked = Signal(str)
    export_kif_clicked = Signal(str)
    delete_clicked = Signal(str)

    def __init__(
        self,
        entry: MatchHistoryEntry,
        *,
        is_latest: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._entry = entry
        self.setProperty("panelRole", "historyRow")
        self.setProperty("selected", "false")

        root = QHBoxLayout(self)
        root.setContentsMargins(14, 10, 14, 10)
        root.setSpacing(12)

        # 左側: バッジ・対局タイトル・メタ情報
        info_col = QVBoxLayout()
        info_col.setContentsMargins(0, 0, 0, 0)
        info_col.setSpacing(4)

        badge_row = QHBoxLayout()
        badge_row.setContentsMargins(0, 0, 0, 0)
        badge_row.setSpacing(6)

        self.latest_badge: QLabel | None
        if is_latest:
            self.latest_badge = QLabel("直前", self)
            self.latest_badge.setProperty("badgeRole", "latestMatch")
            badge_row.addWidget(self.latest_badge)
        else:
            self.latest_badge = None

        outcome_text, outcome_role = format_history_outcome_badge(entry)
        self.outcome_badge = QLabel(outcome_text, self)
        self.outcome_badge.setProperty("badgeRole", outcome_role)
        badge_row.addWidget(self.outcome_badge)

        if entry.source is MatchHistorySource.KIF_IMPORT:
            self.source_badge = QLabel("外部 .kif", self)
            self.source_badge.setProperty("badgeRole", "sourceKif")
            badge_row.addWidget(self.source_badge)
        else:
            self.source_badge = QLabel(entry.source.label_ja, self)
            self.source_badge.setProperty("badgeRole", "historyResultNeutral")
            badge_row.addWidget(self.source_badge)

        self.title_label = QLabel(format_history_match_title(entry), self)
        self.title_label.setProperty("labelRole", "sectionTitle")
        self.title_label.setTextFormat(Qt.TextFormat.PlainText)
        badge_row.addWidget(self.title_label, 1)
        info_col.addLayout(badge_row)

        meta_parts = [
            f"{entry.move_count}手",
            format_history_datetime_local(entry.played_at),
        ]
        if entry.event:
            meta_parts.append(entry.event)
        if entry.result_summary_ja and entry.result_summary_ja != outcome_text:
            meta_parts.append(entry.result_summary_ja)
        self.meta_label = QLabel(" · ".join(p for p in meta_parts if p), self)
        self.meta_label.setProperty("labelRole", "muted")
        self.meta_label.setTextFormat(Qt.TextFormat.PlainText)
        self.meta_label.setWordWrap(True)
        info_col.addWidget(self.meta_label)

        root.addLayout(info_col, 1)

        # 右側: アクションボタン群（振り返る / .kif / 削除）
        actions_wrap = QWidget(self)
        actions_row = QHBoxLayout(actions_wrap)
        actions_row.setContentsMargins(0, 0, 0, 0)
        actions_row.setSpacing(6)

        self.review_button = QPushButton("振り返る", actions_wrap)
        self.review_button.setProperty("btnRole", "primary")
        self.review_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.review_button.clicked.connect(lambda: self.review_clicked.emit(self._entry.record_id))
        actions_row.addWidget(self.review_button)

        self.export_button = QPushButton(".kif", actions_wrap)
        self.export_button.setProperty("btnRole", "secondary")
        self.export_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.export_button.setToolTip(".kif 形式で書き出す")
        self.export_button.clicked.connect(
            lambda: self.export_kif_clicked.emit(self._entry.record_id)
        )
        actions_row.addWidget(self.export_button)

        self.delete_button = QPushButton("削除", actions_wrap)
        self.delete_button.setProperty("btnRole", "danger")
        self.delete_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.delete_button.setToolTip("この対局履歴を削除する")
        self.delete_button.clicked.connect(lambda: self.delete_clicked.emit(self._entry.record_id))
        actions_row.addWidget(self.delete_button)

        root.addWidget(actions_wrap, 0, Qt.AlignmentFlag.AlignVCenter)

    @property
    def entry(self) -> MatchHistoryEntry:
        """この行が保持する履歴エントリを返す."""
        return self._entry


class HistoryView(QWidget):
    """対局履歴一覧画面（検索・勝敗/種別フィルタ・スクロール位置維持・確認付き削除）."""

    back_to_home_requested = Signal()
    import_kif_requested = Signal()
    review_requested = Signal(str)
    export_kif_requested = Signal(str)
    delete_requested = Signal(str)

    def __init__(
        self,
        *,
        confirm_callback: ConfirmDeleteCallback | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._confirm_delete: ConfirmDeleteCallback = (
            confirm_callback if confirm_callback is not None else _default_confirm_delete
        )
        self._all_entries: list[MatchHistoryEntry] = []
        self._visible_entries: list[MatchHistoryEntry] = []
        self._row_widgets: list[HistoryRowWidget] = []
        self._saved_scroll_value = 0
        self._selected_outcome: str = FILTER_OUTCOME_ALL
        self._selected_source: str = FILTER_SOURCE_ALL

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 上部スリムヘッダー
        header = QFrame(self)
        header.setProperty("panelRole", "slimHeader")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(16, 8, 16, 8)
        header_layout.setSpacing(10)

        self.back_button = QPushButton("ホーム", header)
        apply_button_icon(self.back_button, "arrow_left", color_token="text-secondary", size_px=15)
        self.back_button.setProperty("btnRole", "ghost")
        self.back_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.back_button.clicked.connect(self.back_to_home_requested.emit)
        header_layout.addWidget(self.back_button)

        self.title_label = QLabel("対局履歴一覧", header)
        self.title_label.setProperty("labelRole", "headerTitle")
        header_layout.addWidget(self.title_label)

        self.count_badge = QLabel("0", header)
        self.count_badge.setProperty("badgeRole", "historyCount")
        self.count_badge.setProperty("empty", "true")
        self.count_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header_layout.addWidget(self.count_badge)

        header_layout.addStretch(1)

        self.import_kif_button = QPushButton(".kif を読み込む", header)
        apply_button_icon(
            self.import_kif_button, "import_kif", color_token="text-primary", size_px=15
        )
        self.import_kif_button.setProperty("btnRole", "secondary")
        self.import_kif_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.import_kif_button.clicked.connect(self.import_kif_requested.emit)
        header_layout.addWidget(self.import_kif_button)
        root.addWidget(header)

        # フィルタ・検索バー（案 A: 和モダン・セグメント切替）
        filter_bar = QFrame(self)
        filter_bar.setProperty("panelRole", "reviewToolbar")
        filter_layout = QHBoxLayout(filter_bar)
        filter_layout.setContentsMargins(16, 8, 16, 8)
        filter_layout.setSpacing(10)

        outcome_caption = QLabel("勝敗", filter_bar)
        outcome_caption.setProperty("labelRole", "cardCaption")
        filter_layout.addWidget(outcome_caption)

        self.outcome_segment_group = QFrame(filter_bar)
        self.outcome_segment_group.setProperty("panelRole", "filterSegmentGroup")
        outcome_seg_layout = QHBoxLayout(self.outcome_segment_group)
        outcome_seg_layout.setContentsMargins(2, 2, 2, 2)
        outcome_seg_layout.setSpacing(2)
        self.outcome_buttons: dict[str, QPushButton] = {}
        for key, label in _OUTCOME_FILTER_OPTIONS:
            btn = QPushButton(label, self.outcome_segment_group)
            btn.setProperty("btnRole", "filterSegment")
            btn.setProperty("selected", "true" if key == self._selected_outcome else "false")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setCheckable(False)
            btn.clicked.connect(lambda _checked=False, target=key: self.set_outcome_filter(target))
            outcome_seg_layout.addWidget(btn)
            self.outcome_buttons[key] = btn
        filter_layout.addWidget(self.outcome_segment_group)

        source_caption = QLabel("種別", filter_bar)
        source_caption.setProperty("labelRole", "cardCaption")
        filter_layout.addWidget(source_caption)

        self.source_segment_group = QFrame(filter_bar)
        self.source_segment_group.setProperty("panelRole", "filterSegmentGroup")
        source_seg_layout = QHBoxLayout(self.source_segment_group)
        source_seg_layout.setContentsMargins(2, 2, 2, 2)
        source_seg_layout.setSpacing(2)
        self.source_buttons: dict[str, QPushButton] = {}
        for key, label in _SOURCE_FILTER_OPTIONS:
            btn = QPushButton(label, self.source_segment_group)
            btn.setProperty("btnRole", "filterSegment")
            btn.setProperty("selected", "true" if key == self._selected_source else "false")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setCheckable(False)
            btn.clicked.connect(lambda _checked=False, target=key: self.set_source_filter(target))
            source_seg_layout.addWidget(btn)
            self.source_buttons[key] = btn
        filter_layout.addWidget(self.source_segment_group)

        self.search_input = QLineEdit(filter_bar)
        self.search_input.setProperty("inputRole", "search")
        self.search_input.setPlaceholderText("対局者名・棋戦・日付で検索…")
        self.search_input.setClearButtonEnabled(True)
        self.search_input.setMinimumWidth(140)
        self.search_input.textChanged.connect(lambda _text: self._on_filter_state_changed())
        filter_layout.addWidget(self.search_input, 1)

        self.reset_filter_button = QPushButton("クリア", filter_bar)
        apply_button_icon(
            self.reset_filter_button, "close", color_token="text-secondary", size_px=13
        )
        self.reset_filter_button.setProperty("btnRole", "ghost")
        self.reset_filter_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_filter_button.clicked.connect(self.reset_filters)
        self.reset_filter_button.setVisible(False)
        filter_layout.addWidget(self.reset_filter_button)
        root.addWidget(filter_bar)

        # スクロール可能な一覧本体
        self.list_scroll = QScrollArea(self)
        self.list_scroll.setProperty("scrollRole", "historyList")
        self.list_scroll.setWidgetResizable(True)
        self.list_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.list_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self._list_container = QWidget(self.list_scroll)
        self._list_container.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )
        self._list_layout = QVBoxLayout(self._list_container)
        self._list_layout.setContentsMargins(16, 12, 16, 16)
        self._list_layout.setSpacing(8)

        # 空状態カード（0 件／フィルタ一致なし共用）
        self.empty_card = QFrame(self._list_container)
        self.empty_card.setProperty("panelRole", "card")
        empty_layout = QVBoxLayout(self.empty_card)
        empty_layout.setContentsMargins(24, 32, 24, 32)
        empty_layout.setSpacing(10)
        empty_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.empty_title_label = QLabel("まだ対局履歴がありません", self.empty_card)
        self.empty_title_label.setProperty("labelRole", "sectionTitle")
        self.empty_title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(self.empty_title_label)

        self.empty_detail_label = QLabel(
            "対局を終えると自動で保存されます。"
            "外部の .kif ファイルを読み込んで振り返ることもできます。",
            self.empty_card,
        )
        self.empty_detail_label.setProperty("labelRole", "muted")
        self.empty_detail_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_detail_label.setWordWrap(True)
        empty_layout.addWidget(self.empty_detail_label)

        empty_btn_row = QHBoxLayout()
        empty_btn_row.setSpacing(10)
        empty_btn_row.addStretch(1)

        self.empty_import_button = QPushButton(".kif を読み込む", self.empty_card)
        apply_button_icon(
            self.empty_import_button, "import_kif", color_token="text-on-accent", size_px=15
        )
        self.empty_import_button.setProperty("btnRole", "primary")
        self.empty_import_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.empty_import_button.clicked.connect(self.import_kif_requested.emit)
        empty_btn_row.addWidget(self.empty_import_button)

        self.empty_reset_filter_button = QPushButton("フィルタをリセット", self.empty_card)
        self.empty_reset_filter_button.setProperty("btnRole", "secondary")
        self.empty_reset_filter_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.empty_reset_filter_button.clicked.connect(self.reset_filters)
        empty_btn_row.addWidget(self.empty_reset_filter_button)
        empty_btn_row.addStretch(1)
        empty_layout.addLayout(empty_btn_row)

        self._list_layout.addWidget(self.empty_card)
        self._list_layout.addStretch(1)

        self.list_scroll.setWidget(self._list_container)
        root.addWidget(self.list_scroll, 1)

        self._rebuild_rows()

    @property
    def all_entries(self) -> tuple[MatchHistoryEntry, ...]:
        """読み込み済みの全履歴エントリを返す."""
        return tuple(self._all_entries)

    @property
    def visible_entries(self) -> tuple[MatchHistoryEntry, ...]:
        """現在フィルタ後に表示中の履歴エントリを返す."""
        return tuple(self._visible_entries)

    @property
    def row_widgets(self) -> tuple[HistoryRowWidget, ...]:
        """現在表示中の一覧行ウィジェット群を返す."""
        return tuple(self._row_widgets)

    @property
    def selected_outcome_filter(self) -> str:
        """現在の勝敗フィルタキーを返す."""
        return self._selected_outcome

    @property
    def selected_source_filter(self) -> str:
        """現在の種別フィルタキーを返す."""
        return self._selected_source

    def set_outcome_filter(self, outcome: str, *, rebuild: bool = True) -> None:
        """勝敗セグメントフィルタを切り替える."""
        target = outcome if outcome in self.outcome_buttons else FILTER_OUTCOME_ALL
        self._selected_outcome = target
        self._sync_segment_styles(self.outcome_buttons, target)
        if rebuild:
            self._on_filter_state_changed()
        else:
            self._update_reset_button_visibility()

    def set_source_filter(self, source: str, *, rebuild: bool = True) -> None:
        """種別セグメントフィルタを切り替える."""
        target = source if source in self.source_buttons else FILTER_SOURCE_ALL
        self._selected_source = target
        self._sync_segment_styles(self.source_buttons, target)
        if rebuild:
            self._on_filter_state_changed()
        else:
            self._update_reset_button_visibility()

    @staticmethod
    def _sync_segment_styles(buttons: dict[str, QPushButton], selected_key: str) -> None:
        for key, btn in buttons.items():
            btn.setProperty("selected", "true" if key == selected_key else "false")
            refresh_widget_style(btn)

    def _update_reset_button_visibility(self) -> None:
        is_filtered = (
            self._selected_outcome != FILTER_OUTCOME_ALL
            or self._selected_source != FILTER_SOURCE_ALL
            or bool(self.search_text.strip())
        )
        self.reset_filter_button.setVisible(is_filtered)

    def _on_filter_state_changed(self) -> None:
        self._update_reset_button_visibility()
        self._rebuild_rows()

    @property
    def search_text(self) -> str:
        """現在の検索文字列を返す."""
        return self.search_input.text()

    def set_entries(
        self,
        entries: Sequence[MatchHistoryEntry],
        *,
        preserve_state: bool = True,
    ) -> None:
        """一覧データを更新する（`preserve_state=True` 時はフィルタ・検索・スクロールを保持）."""
        if preserve_state:
            current_scroll = self.list_scroll.verticalScrollBar().value()
            saved_scroll = current_scroll if current_scroll > 0 else self._saved_scroll_value
            self._saved_scroll_value = saved_scroll
        else:
            saved_scroll = 0
            self._saved_scroll_value = 0
            self.reset_filters(rebuild=False)
        self._all_entries = list(entries)
        total = len(self._all_entries)
        self.count_badge.setText(format_history_count_badge(total))
        self.count_badge.setProperty("empty", "true" if total == 0 else "false")
        refresh_widget_style(self.count_badge)
        self._rebuild_rows(restore_scroll=saved_scroll if preserve_state else 0)

    def save_scroll_position(self) -> int:
        """現在の縦スクロール位置を記憶して返す."""
        self._saved_scroll_value = self.list_scroll.verticalScrollBar().value()
        return self._saved_scroll_value

    def restore_scroll_position(self, value: int | None = None) -> None:
        """記憶済み（または指定値）の縦スクロール位置へ復帰する."""
        target = self._saved_scroll_value if value is None else int(value)
        sb = self.list_scroll.verticalScrollBar()
        sb.setValue(max(0, min(target, sb.maximum())))

    def reset_filters(self, *, rebuild: bool = True) -> None:
        """勝敗・種別フィルタと検索欄を初期状態へ戻す."""
        self.search_input.blockSignals(True)
        try:
            self.set_outcome_filter(FILTER_OUTCOME_ALL, rebuild=False)
            self.set_source_filter(FILTER_SOURCE_ALL, rebuild=False)
            self.search_input.setText("")
        finally:
            self.search_input.blockSignals(False)
        self._update_reset_button_visibility()
        if rebuild:
            self._saved_scroll_value = 0
            self._rebuild_rows(restore_scroll=0)

    def _clear_rows(self) -> None:
        for row in self._row_widgets:
            self._list_layout.removeWidget(row)
            row.setParent(None)
            row.deleteLater()
        self._row_widgets.clear()

    def _rebuild_rows(self, *, restore_scroll: int | None = None) -> None:
        self._clear_rows()
        filtered = filter_history_entries(
            self._all_entries,
            outcome=self.selected_outcome_filter,
            source=self.selected_source_filter,
            query=self.search_text,
        )
        self._visible_entries = filtered
        latest_id = self._all_entries[0].record_id if self._all_entries else None

        if not filtered:
            has_any = bool(self._all_entries)
            if has_any:
                self.empty_title_label.setText("条件に一致する対局が見つかりません")
                self.empty_detail_label.setText(
                    "フィルタや検索条件を変更するか、リセットしてください。"
                )
                self.empty_import_button.setVisible(False)
                self.empty_reset_filter_button.setVisible(True)
            else:
                self.empty_title_label.setText("まだ対局履歴がありません")
                self.empty_detail_label.setText(
                    "対局を終えると自動で保存されます。"
                    "外部の .kif ファイルを読み込んで振り返ることもできます。"
                )
                self.empty_import_button.setVisible(True)
                self.empty_reset_filter_button.setVisible(False)
            self.empty_card.setVisible(True)
        else:
            self.empty_card.setVisible(False)
            for idx, entry in enumerate(filtered):
                row = HistoryRowWidget(
                    entry,
                    is_latest=(entry.record_id == latest_id),
                    parent=self._list_container,
                )
                row.review_clicked.connect(self._on_review_clicked)
                row.export_kif_clicked.connect(self.export_kif_requested.emit)
                row.delete_clicked.connect(self._on_delete_clicked)
                self._list_layout.insertWidget(idx, row)
                self._row_widgets.append(row)

        if restore_scroll is not None:
            self.restore_scroll_position(restore_scroll)

    def _on_review_clicked(self, record_id: str) -> None:
        self.save_scroll_position()
        self.review_requested.emit(record_id)

    def _on_delete_clicked(self, record_id: str) -> None:
        target = next((e for e in self._all_entries if e.record_id == record_id), None)
        if target is None:
            return
        self.save_scroll_position()
        title = format_history_match_title(target)
        confirmed = self._confirm_delete(
            self,
            "対局履歴の削除",
            f"「{title}（{target.move_count}手）」を履歴から削除しますか？\n"
            "保存済みの解析キャッシュもあわせて削除されます。",
        )
        if not confirmed:
            return
        self.delete_requested.emit(record_id)
