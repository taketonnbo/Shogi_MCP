"""棋譜振り返り・アドバイス画面（再生バー・比較矢印・見直しチップ・質問応答・まとめカルテ）.

上部ツールバー（`review_widgets.ReviewToolbarWidget`）、
再生バー（`review_widgets.ReviewPlaybackBar`）、
アドバイス＆質問パネル（`review_advice_panel.ReviewAdvicePanel`）を統合し、
非同期解析ライフサイクル・画面状態同期・MCP 質問調停を担う。

対応原典: CN-PLAY-009, CN-PLAY-010, CN-COACH-010, CN-COACH-011,
CN-COACH-INV-007, CN-COACH-INV-008
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from enum import StrEnum

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from shogi_mcp.application import (
    AgentPersona,
    BoardArrow,
    GameReviewResult,
    MoveReviewItem,
    MoveReviewVerdict,
    OverlayRole,
    ReviewAnalyzer,
    ReviewCacheStore,
    ReviewProgress,
    ReviewQuestion,
    ReviewQuestionKind,
    ReviewResponse,
    compute_moves_sha256,
)
from shogi_mcp.domain import (
    GameResult,
    KifHeader,
    Move,
    PersonaExpression,
    Position,
    Turn,
    apply_move,
    create_initial_position,
    format_move_ja,
    position_to_sfen,
)
from shogi_mcp.gui.board_widget import ShogiBoardWidget
from shogi_mcp.gui.captured_widget import CapturedPiecesWidget
from shogi_mcp.gui.chat_panel import ChatFontSize
from shogi_mcp.gui.icons import apply_button_icon, load_svg_icon
from shogi_mcp.gui.mcp_status_widget import refresh_widget_style
from shogi_mcp.gui.persona_assets import PersonaAssetLoader
from shogi_mcp.gui.review_advice_panel import ReviewAdvicePanel
from shogi_mcp.gui.review_summary_dialog import (
    ReviewSummaryDialog,
    verdict_badge_info,
)
from shogi_mcp.gui.review_widgets import ReviewPlaybackBar, ReviewToolbarWidget

logger = logging.getLogger(__name__)

AUTO_PLAY_INTERVAL_MS = 1200
REVIEW_QUESTION_TIMEOUT_MS = 12_000


class ReviewReturnTarget(StrEnum):
    """振り返り画面の呼び出し元（戻り先ボタン文言・遷移先の決定源）."""

    HOME = "home"
    HISTORY = "history"
    GAME_OVER = "game_over"

    @property
    def back_button_label(self) -> str:
        """左上戻りボタンの日本語ラベルを返す."""
        return _RETURN_LABELS[self]


_RETURN_LABELS: dict[ReviewReturnTarget, str] = {
    ReviewReturnTarget.HOME: "ホームへ戻る",
    ReviewReturnTarget.HISTORY: "対局履歴へ戻る",
    ReviewReturnTarget.GAME_OVER: "終局画面へ戻る",
}


ReviewQuestionSender = Callable[
    [MoveReviewItem | ReviewQuestion, str, str, ReviewQuestionKind | None],
    ReviewQuestion | None,
]


def _build_positions_and_labels(
    moves: Sequence[Move],
    initial_position: Position | None = None,
) -> tuple[list[Position], list[str]]:
    """手順から各手数の局面リスト（0..N）と日本語棋譜ラベルを構築する."""
    start = initial_position if initial_position is not None else create_initial_position()
    positions: list[Position] = [start]
    labels: list[str] = ["0. 開始局面"]
    cur = start
    for idx, move in enumerate(moves, start=1):
        nxt = apply_move(cur, move)
        move_ja = format_move_ja(move, nxt)
        mark = "☗" if cur.turn is Turn.SENTE else "☖"
        labels.append(f"{idx}. {mark} {move_ja}")
        positions.append(nxt)
        cur = nxt
    return (positions, labels)


def _resolve_comparison_arrows(
    move_index: int,
    moves: Sequence[Move],
    item: MoveReviewItem | None,
) -> tuple[BoardArrow | None, BoardArrow | None]:
    """現在表示手数における `(実戦手赤点線矢印, おすすめ手青実線矢印)` を解決する."""
    actual: BoardArrow | None = None
    best: BoardArrow | None = None
    if item is not None:
        if item.actual_arrow is not None:
            actual = BoardArrow(
                from_square=item.actual_arrow.from_square,
                to_square=item.actual_arrow.to_square,
                role=OverlayRole.DANGER,
                drop_piece=item.actual_arrow.drop_piece,
                dashed=True,
            )
        if item.recommended_arrow is not None:
            best = BoardArrow(
                from_square=item.recommended_arrow.from_square,
                to_square=item.recommended_arrow.to_square,
                role=OverlayRole.OFFENSE,
                drop_piece=item.recommended_arrow.drop_piece,
                dashed=False,
            )
    if actual is None and 1 <= move_index <= len(moves):
        played = moves[move_index - 1]
        if played.from_square is None or played.from_square != played.to_square:
            actual = BoardArrow(
                from_square=played.from_square,
                to_square=played.to_square,
                role=OverlayRole.DANGER,
                drop_piece=played.drop_piece,
                dashed=True,
            )
    return (actual, best)


class ReviewView(QWidget):
    """棋譜振り返り・アドバイス画面（読み取り専用・非同期解析・MCP 質問応答対応）."""

    return_requested = Signal(object)
    export_kif_requested = Signal()
    context_changed = Signal(object)
    persona_icon_clicked = Signal(object)
    font_size_changed = Signal(str)
    _progress_signal = Signal(object)
    _complete_signal = Signal(int, object)

    def __init__(
        self,
        *,
        review_analyzer: ReviewAnalyzer | None = None,
        review_cache_store: ReviewCacheStore | None = None,
        owns_analyzer: bool = False,
        question_sender: ReviewQuestionSender | None = None,
        is_agent_connected: Callable[[], bool] | None = None,
        initial_persona: AgentPersona | None = None,
        initial_font_size: ChatFontSize = ChatFontSize.MEDIUM,
        asset_loader: PersonaAssetLoader | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._review_analyzer = review_analyzer
        self._review_cache_store = review_cache_store
        self._owns_analyzer = owns_analyzer
        self._question_sender = question_sender
        self._is_agent_connected = is_agent_connected or (lambda: False)
        self._initial_persona = initial_persona
        self._initial_font_size = initial_font_size
        self._asset_loader = asset_loader

        # 状態
        self._return_target = ReviewReturnTarget.HOME
        self._record_id: str | None = None
        self._match_title = ""
        self._kif_header = KifHeader()
        self._game_result: GameResult | None = None
        self._is_external_kif = False
        self._target_turn: Turn = Turn.SENTE
        self._moves: tuple[Move, ...] = ()
        self._positions: list[Position] = [create_initial_position()]
        self._move_labels: list[str] = ["0. 開始局面"]
        self._moves_sha256 = ""
        self._current_index = 0
        self._flipped = False
        self._compare_arrows_enabled = True
        self._review_result: GameReviewResult | None = None
        self._items_by_move_index: dict[int, MoveReviewItem] = {}
        self._active_generation: int | None = None
        self._active_summary_dialog: ReviewSummaryDialog | None = None
        self._pending_question_request_id: str | None = None
        self._pending_question_item: MoveReviewItem | None = None
        self._pending_question_kind: ReviewQuestionKind | None = None
        self._pending_question_text = ""

        # スレッド安全な解析進捗・完了転送
        self._progress_signal.connect(
            self._on_analysis_progress_main,
            Qt.ConnectionType.QueuedConnection,
        )
        self._complete_signal.connect(
            self._on_analysis_complete_main,
            Qt.ConnectionType.QueuedConnection,
        )

        # 自動再生・質問待機タイマー
        self._auto_play_timer = QTimer(self)
        self._auto_play_timer.setInterval(AUTO_PLAY_INTERVAL_MS)
        self._auto_play_timer.timeout.connect(self._on_auto_play_tick)

        self._question_timeout_timer = QTimer(self)
        self._question_timeout_timer.setSingleShot(True)
        self._question_timeout_timer.setInterval(REVIEW_QUESTION_TIMEOUT_MS)
        self._question_timeout_timer.timeout.connect(self._on_question_timeout)

        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._build_ui()
        self._sync_ui_for_current_index()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ===== ヘッダー =====
        header = QFrame(self)
        header.setProperty("panelRole", "slimHeader")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(12, 7, 14, 7)
        header_layout.setSpacing(8)

        self.back_button = QPushButton(self._return_target.back_button_label, header)
        apply_button_icon(self.back_button, "arrow_left", color_token="text-secondary", size_px=15)
        self.back_button.setProperty("btnRole", "ghost")
        self.back_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.back_button.clicked.connect(self._on_back_clicked)
        header_layout.addWidget(self.back_button)

        self.title_label = QLabel("棋譜振り返り", header)
        self.title_label.setProperty("labelRole", "headerTitle")
        self.title_label.setTextFormat(Qt.TextFormat.PlainText)
        header_layout.addWidget(self.title_label)

        self.source_badge = QLabel("外部 .kif", header)
        self.source_badge.setProperty("badgeRole", "sourceKif")
        self.source_badge.setVisible(False)
        header_layout.addWidget(self.source_badge)

        self.perspective_label = QLabel("視点: 先手", header)
        self.perspective_label.setProperty("labelRole", "muted")
        header_layout.addWidget(self.perspective_label)

        header_layout.addStretch(1)

        self.compare_arrows_button = QPushButton("比較矢印 ON", header)
        self.compare_arrows_button.setProperty("btnRole", "reviewToggle")
        self.compare_arrows_button.setProperty("active", "true")
        self.compare_arrows_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.compare_arrows_button.setToolTip(
            "実戦手（赤点線）とおすすめ手（青実線）の比較矢印を表示／非表示"
        )
        self.compare_arrows_button.clicked.connect(self.toggle_compare_arrows)
        header_layout.addWidget(self.compare_arrows_button)

        self.export_kif_button = QPushButton(".kif 出力", header)
        apply_button_icon(
            self.export_kif_button, "export_kif", color_token="text-primary", size_px=14
        )
        self.export_kif_button.setProperty("btnRole", "secondary")
        self.export_kif_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.export_kif_button.clicked.connect(self.export_kif_requested.emit)
        header_layout.addWidget(self.export_kif_button)

        self.summary_button = QPushButton("まとめカルテ", header)
        apply_button_icon(
            self.summary_button, "clipboard", color_token="text-on-accent", size_px=14
        )
        self.summary_button.setProperty("btnRole", "primary")
        self.summary_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.summary_button.clicked.connect(self.open_summary_dialog)
        header_layout.addWidget(self.summary_button)
        root.addWidget(header)

        # ===== 上部ツールバー（見直したい手チップ + 解析進捗バー） =====
        self._toolbar = ReviewToolbarWidget(self)
        self._toolbar.chip_clicked.connect(self.go_to_move)
        self._toolbar.filter_changed.connect(self._on_chip_filter_changed)
        self._toolbar.analysis_action_clicked.connect(self._on_analysis_action_clicked)
        self.toolbar = self._toolbar
        self.verdict_filter_buttons = self._toolbar.verdict_filter_buttons
        self.chips_scroll_left_button = self._toolbar.chips_scroll_left_button
        self.chips_scroll_area = self._toolbar.chips_scroll_area
        self.chips_empty_label = self._toolbar.chips_empty_label
        self.chips_scroll_right_button = self._toolbar.chips_scroll_right_button
        self.analysis_status_label = self._toolbar.analysis_status_label
        self.analysis_action_button = self._toolbar.analysis_action_button
        self.analysis_progress_bar = self._toolbar.analysis_progress_bar
        root.addWidget(self._toolbar)

        # ===== 本体 2 カラム（左: 盤面＋持ち駒＋再生バー / 右: アドバイス＆棋譜タブ） =====
        body = QWidget(self)
        body_layout = QHBoxLayout(body)
        body_layout.setContentsMargins(12, 10, 12, 10)
        body_layout.setSpacing(12)

        # 左カラム
        self.board_column = QWidget(body)
        self.board_column.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.board_column.setMinimumWidth(380)
        left_col = QVBoxLayout(self.board_column)
        left_col.setContentsMargins(0, 0, 0, 0)
        left_col.setSpacing(6)

        self.top_captured_widget = CapturedPiecesWidget("後手の持ち駒", self.board_column)
        left_col.addWidget(self.top_captured_widget)

        self.board_widget = ShogiBoardWidget(self.board_column)
        self.board_widget.set_preview_position(self._positions[0])
        self.board_widget.installEventFilter(self)
        left_col.addWidget(self.board_widget, 1)

        self.bottom_captured_widget = CapturedPiecesWidget("先手の持ち駒", self.board_column)
        left_col.addWidget(self.bottom_captured_widget)

        # 再生バー
        self._playback_bar = ReviewPlaybackBar(self.board_column)
        self._playback_bar.slider_value_changed.connect(self._on_slider_value_changed)
        self._playback_bar.first_clicked.connect(lambda: self.go_to_move(0))
        self._playback_bar.prev_clicked.connect(self.step_backward)
        self._playback_bar.play_toggle_clicked.connect(self.toggle_auto_play)
        self._playback_bar.next_clicked.connect(self.step_forward)
        self._playback_bar.last_clicked.connect(lambda: self.go_to_move(len(self._moves)))
        self._playback_bar.flip_clicked.connect(self.toggle_board_flip)
        self.move_slider = self._playback_bar.move_slider
        self.move_counter_label = self._playback_bar.move_counter_label
        self.first_button = self._playback_bar.first_button
        self.prev_button = self._playback_bar.prev_button
        self.play_button = self._playback_bar.play_button
        self.next_button = self._playback_bar.next_button
        self.last_button = self._playback_bar.last_button
        self.flip_button = self._playback_bar.flip_button
        left_col.addWidget(self._playback_bar)

        body_layout.addWidget(self.board_column, 56)

        # 右カラム: タブ（💡 アドバイス / 📋 棋譜）
        self.right_tabs = QTabWidget(body)
        self.right_tabs.setProperty("tabRole", "reviewRight")
        self.right_tabs.setMinimumWidth(300)

        # --- タブ 1: 💡 アドバイス ---
        self._advice_panel = ReviewAdvicePanel(
            is_agent_connected=self._is_agent_connected,
            initial_persona=self._initial_persona,
            initial_font_size=self._initial_font_size,
            asset_loader=self._asset_loader,
            parent=self.right_tabs,
        )
        self._advice_panel.persona_icon_clicked.connect(self.persona_icon_clicked.emit)
        self._advice_panel.font_size_changed.connect(self.font_size_changed.emit)
        self._advice_panel.question_chip_clicked.connect(self.ask_question_chip)
        self._advice_panel.free_question_submitted.connect(self._on_submit_free_question)
        self.diag_move_label = self._advice_panel.diag_move_label
        self.diag_verdict_badge = self._advice_panel.diag_verdict_badge
        self.diag_diff_label = self._advice_panel.diag_diff_label
        self.actual_move_label = self._advice_panel.actual_move_label
        self.recommended_move_label = self._advice_panel.recommended_move_label
        self.pv_frame = self._advice_panel.pv_frame
        self.analysis_note_caption_label = self._advice_panel.analysis_note_caption_label
        self.analysis_note_badge = self._advice_panel.analysis_note_badge
        self.analysis_note_label = self._advice_panel.analysis_note_label
        self.pv_detail_label = self._advice_panel.pv_detail_label
        self.advisor_avatar_label = self._advice_panel.advisor_avatar_label
        self.advisor_expr_tag = self._advice_panel.advisor_expr_tag
        self.advisor_name_label = self._advice_panel.advisor_name_label
        self.advisor_mcp_badge = self._advice_panel.advisor_mcp_badge
        self.commentary_card = self._advice_panel.commentary_card
        self.commentary_caption_label = self._advice_panel.commentary_caption_label
        self.commentary_label = self._advice_panel.commentary_label
        self.font_size_segment = self._advice_panel.font_size_segment
        self.font_size_buttons = self._advice_panel.font_size_buttons
        self.question_chip_buttons = self._advice_panel.question_chip_buttons
        self.question_input = self._advice_panel.question_input
        self.ask_button = self._advice_panel.ask_button
        advice_tab_idx = self.right_tabs.addTab(
            self._advice_panel,
            load_svg_icon("hint", color_token="text-primary", size_px=15),
            "アドバイス",
        )
        _ = advice_tab_idx

        # --- タブ 2: 棋譜 ---
        self.move_list_widget = QListWidget(self.right_tabs)
        self.move_list_widget.setProperty("listRole", "reviewMoveList")
        self.move_list_widget.currentRowChanged.connect(self._on_move_list_row_changed)
        self.right_tabs.addTab(
            self.move_list_widget,
            load_svg_icon("clipboard", color_token="text-primary", size_px=15),
            "棋譜",
        )

        body_layout.addWidget(self.right_tabs, 44)
        root.addWidget(body, 1)

    # ===== 公開プロパティ =====
    @property
    def return_target(self) -> ReviewReturnTarget:
        """現在の呼び出し元（戻り先）種別を返す."""
        return self._return_target

    @property
    def current_move_index(self) -> int:
        """現在表示中の手数（0 = 開始局面）を返す."""
        return self._current_index

    @property
    def total_moves(self) -> int:
        """読み込み済み棋譜の総手数を返す."""
        return len(self._moves)

    @property
    def moves(self) -> tuple[Move, ...]:
        """読み込み済みの手順タプルを返す（読み取り専用）."""
        return self._moves

    @property
    def kif_header(self) -> KifHeader:
        """現在の棋譜ヘッダーを返す."""
        return self._kif_header

    @property
    def game_result(self) -> GameResult | None:
        """現在の振り返り対象棋譜の終局結果を返す（未終局・不明時は None）."""
        return self._game_result

    @property
    def is_showing_pre_move_position(self) -> bool:
        """比較矢印との整合のため現在着手直前局面を表示中であれば True を返す."""
        return self._current_index >= 1 and self._compare_arrows_enabled

    @property
    def review_result(self) -> GameReviewResult | None:
        """現在の振り返り解析結果を返す."""
        return self._review_result

    @property
    def is_auto_playing(self) -> bool:
        """自動再生中であれば True を返す."""
        return self._auto_play_timer.isActive()

    @property
    def is_board_flipped(self) -> bool:
        """盤面が後手視点へ反転表示中であれば True を返す."""
        return self._flipped

    @property
    def compare_arrows_enabled(self) -> bool:
        """比較矢印オーバーレイ表示が有効であれば True を返す."""
        return self._compare_arrows_enabled

    @property
    def verdict_chip_buttons(self) -> tuple[tuple[int, QPushButton], ...]:
        """現在表示中の見直したい手チップ一覧 `(move_index, button)` を返す."""
        return self._toolbar.verdict_chip_buttons

    @property
    def verdict_chip_filter(self) -> str:
        """現在の見直したい手チップ種別フィルタを返す."""
        return self._toolbar.verdict_chip_filter

    @property
    def active_summary_dialog(self) -> ReviewSummaryDialog | None:
        """現在表示中のまとめカルテダイアログを返す（未表示時は None）."""
        if self._active_summary_dialog is not None and self._active_summary_dialog.isVisible():
            return self._active_summary_dialog
        return None

    @property
    def chat_font_size(self) -> ChatFontSize:
        """現在の回答・質問欄の文字サイズプリセットを返す."""
        return self._advice_panel.chat_font_size

    @property
    def advisor_persona(self) -> AgentPersona:
        """現在アドバイス欄に表示中のキャラクターを返す."""
        return self._advice_panel.advisor_persona

    @property
    def advisor_expression(self) -> PersonaExpression:
        """現在のアドバイスキャラ表情を返す."""
        return self._advice_panel.advisor_expression

    @property
    def is_advisor_locked(self) -> bool:
        """振り返りセッション中にアドバイザーが固定されていれば True を返す."""
        return self._advice_panel.is_advisor_locked

    # ===== 読み込み・解析連携 =====
    def set_return_target(self, target: ReviewReturnTarget) -> None:
        """呼び出し元（戻り先ボタン表記・遷移先）を設定する."""
        self._return_target = target
        self.back_button.setText(target.back_button_label)

    def load_game(
        self,
        *,
        moves: Sequence[Move],
        target_turn: Turn,
        return_target: ReviewReturnTarget,
        match_title: str = "",
        record_id: str | None = None,
        kif_header: KifHeader | None = None,
        game_result: GameResult | None = None,
        is_external_kif: bool = False,
        initial_position: Position | None = None,
        precomputed_result: GameReviewResult | None = None,
        auto_analyze: bool = True,
    ) -> None:
        """振り返り対象の棋譜を読み込み、キャッシュ照合または非同期解析を開始する."""
        self.stop_auto_play()
        self.cancel_analysis()
        self._clear_pending_question()

        self.set_return_target(return_target)
        self._record_id = record_id
        self._match_title = match_title.strip() or "対局記録"
        self._kif_header = kif_header if kif_header is not None else KifHeader()
        self._game_result = game_result
        self._is_external_kif = bool(is_external_kif)
        self._target_turn = target_turn
        self._moves = tuple(moves)
        self._positions, self._move_labels = _build_positions_and_labels(
            self._moves,
            initial_position=initial_position,
        )
        self._moves_sha256 = compute_moves_sha256(self._moves)
        self._flipped = target_turn is Turn.GOTE
        self._review_result = None
        self._items_by_move_index = {}

        self.title_label.setText(self._match_title)
        self.source_badge.setVisible(self._is_external_kif)
        self.perspective_label.setText(f"視点: {target_turn.display_ja}")
        self._playback_bar.set_flipped(self._flipped)
        self._playback_bar.set_range(len(self._moves))

        self._rebuild_move_list()
        self._rebuild_verdict_chips()
        self.go_to_move(0)

        if precomputed_result is not None:
            self.apply_review_result(precomputed_result, from_cache=True)
            return

        # 解析キャッシュ照合
        if (
            self._review_cache_store is not None
            and self._record_id is not None
            and self._review_analyzer is not None
        ):
            try:
                cached = self._review_cache_store.load(
                    self._record_id,
                    expected_target_turn=self._target_turn,
                    expected_moves_sha256=self._moves_sha256,
                    expected_engine_id=self._review_analyzer.engine_id,
                    expected_thresholds=self._review_analyzer.thresholds,
                    expected_initial_sfen=position_to_sfen(self._positions[0]),
                )
            except ValueError:
                cached = None
            if cached is not None:
                self.apply_review_result(cached, from_cache=True)
                return

        if auto_analyze and self._review_analyzer is not None and self._moves:
            self._start_async_analysis()
        else:
            self._toolbar.set_analysis_idle(
                has_moves=bool(self._moves),
                can_analyze=bool(self._review_analyzer is not None and self._moves),
            )

    def _start_async_analysis(self) -> None:
        if self._review_analyzer is None or not self._moves:
            return
        total_target_steps = sum(
            1 for idx in range(len(self._moves)) if self._positions[idx].turn is self._target_turn
        )
        self._toolbar.set_analysis_running(total_target_steps)

        gen = self._review_analyzer.start_analysis(
            self._moves,
            target_turn=self._target_turn,
            initial_position=self._positions[0],
            on_progress=lambda prog: self._progress_signal.emit(prog),
            on_complete=lambda g, res: self._complete_signal.emit(g, res),
        )
        self._active_generation = gen

    def _on_analysis_progress_main(self, payload: object) -> None:
        if not isinstance(payload, ReviewProgress):
            return
        if self._active_generation is None or payload.generation != self._active_generation:
            return
        self._toolbar.update_analysis_progress(payload)
        self._review_result = payload.partial_result
        self._items_by_move_index = {it.move_index: it for it in payload.partial_result.items}
        self._rebuild_move_list()
        self._rebuild_verdict_chips()
        self._sync_advice_and_arrows()

    def _on_analysis_complete_main(self, generation: int, payload: object) -> None:
        if not isinstance(payload, GameReviewResult):
            return
        if self._active_generation is None or generation != self._active_generation:
            return
        self._active_generation = None
        self.apply_review_result(payload, from_cache=False)
        if (
            self._review_cache_store is not None
            and self._record_id is not None
            and payload.completed
            and not payload.cancelled
            and (not payload.items or payload.error_count < len(payload.items))
        ):
            try:
                self._review_cache_store.save(self._record_id, payload)
            except (OSError, ValueError):
                logger.warning("振り返り解析キャッシュの保存に失敗しました。", exc_info=True)

    def apply_review_result(
        self,
        result: GameReviewResult,
        *,
        from_cache: bool = False,
    ) -> None:
        """解析結果（キャッシュ／完了／テスト注入）を画面全体へ即時反映する."""
        self._review_result = result
        self._items_by_move_index = {item.move_index: item for item in result.items}
        self._toolbar.set_analysis_complete(
            result,
            from_cache=from_cache,
            can_reanalyze=bool(self._review_analyzer is not None and self._moves),
        )
        self._rebuild_move_list()
        self._rebuild_verdict_chips()
        self._sync_advice_and_arrows()

    def _on_analysis_action_clicked(self) -> None:
        if self._active_generation is not None:
            self.cancel_analysis()
            self._toolbar.set_analysis_cancelled()
            return
        self._start_async_analysis()

    def cancel_analysis(self) -> None:
        """進行中のバックグラウンド振り返り解析を中断する."""
        self._active_generation = None
        if self._review_analyzer is not None:
            self._review_analyzer.cancel_current_analysis()

    # ===== 再生・移動・反転・矢印切替 =====
    def go_to_move(self, index: int) -> None:
        """指定手数（0..total_moves）へ移動し盤面・持ち駒・比較矢印・アドバイスを同期する."""
        clamped = max(0, min(int(index), len(self._positions) - 1))
        self._current_index = clamped
        self._clear_pending_question()
        self._sync_ui_for_current_index()

    def step_backward(self) -> None:
        """1 手戻る."""
        if self._current_index > 0:
            self.go_to_move(self._current_index - 1)

    def step_forward(self) -> None:
        """1 手進む."""
        if self._current_index < len(self._moves):
            self.go_to_move(self._current_index + 1)

    def toggle_auto_play(self) -> None:
        """自動再生を開始／停止する."""
        if self._auto_play_timer.isActive():
            self.stop_auto_play()
            return
        if self._current_index >= len(self._moves):
            self.go_to_move(0)
        if not self._moves:
            return
        self._auto_play_timer.start()
        self._playback_bar.set_auto_playing(True)

    def stop_auto_play(self) -> None:
        """自動再生タイマーを停止する."""
        if self._auto_play_timer.isActive():
            self._auto_play_timer.stop()
        self._playback_bar.set_auto_playing(False)

    def _on_auto_play_tick(self) -> None:
        if self._current_index >= len(self._moves):
            self.stop_auto_play()
            return
        self.step_forward()
        if self._current_index >= len(self._moves):
            self.stop_auto_play()

    def toggle_board_flip(self) -> None:
        """盤面および上下持ち駒の視点反転を切り替える."""
        self._flipped = not self._flipped
        self._playback_bar.set_flipped(self._flipped)
        self._sync_board_and_captured()

    def toggle_compare_arrows(self) -> None:
        """比較矢印オーバーレイ（実戦手赤点線 / おすすめ手青実線）の ON/OFF を切り替える."""
        self.set_compare_arrows_enabled(not self._compare_arrows_enabled)

    def set_compare_arrows_enabled(self, enabled: bool) -> None:
        """比較矢印表示の有効／無効を設定する."""
        self._compare_arrows_enabled = bool(enabled)
        self.compare_arrows_button.setText(
            "比較矢印 ON" if self._compare_arrows_enabled else "比較矢印 OFF"
        )
        self.compare_arrows_button.setProperty(
            "active",
            "true" if self._compare_arrows_enabled else "false",
        )
        refresh_widget_style(self.compare_arrows_button)
        self._sync_board_and_captured()
        self._sync_advice_and_arrows()

    # ===== UI 同期 =====
    def _display_position_for_current_state(self) -> Position:
        """比較矢印表示中は着手直前局面、それ以外は現在手数局面を返す."""
        if self.is_showing_pre_move_position:
            return self._positions[self._current_index - 1]
        return self._positions[self._current_index]

    def _sync_board_and_captured(self) -> None:
        pos = self._display_position_for_current_state()
        self.board_widget.set_review_flipped(self._flipped)
        self.board_widget.set_preview_position(pos)

        bottom_turn = Turn.GOTE if self._flipped else Turn.SENTE
        top_turn = bottom_turn.opponent
        self.top_captured_widget.set_title(f"{top_turn.display_ja}の持ち駒")
        self.bottom_captured_widget.set_title(f"{bottom_turn.display_ja}の持ち駒")
        self.top_captured_widget.update_captured(pos.captured_for(top_turn), interactive=False)
        self.bottom_captured_widget.update_captured(
            pos.captured_for(bottom_turn),
            interactive=False,
        )

    def _sync_ui_for_current_index(self) -> None:
        self._playback_bar.sync_index(self._current_index, len(self._moves))

        if 0 <= self._current_index < self.move_list_widget.count():
            self.move_list_widget.blockSignals(True)
            self.move_list_widget.setCurrentRow(self._current_index)
            self.move_list_widget.blockSignals(False)

        self._sync_board_and_captured()
        self._sync_advice_and_arrows()
        self._toolbar.highlight_active_chip(self._current_index)

    def _sync_advice_and_arrows(self) -> None:
        item = self._items_by_move_index.get(self._current_index)
        # 比較矢印（赤点線／青実線）は `_sync_board_and_captured()` が表示する
        # 着手直前局面（positions[current_index - 1]）基準の移動元・移動先と厳密一致させる。
        if self._current_index >= 1 and self._compare_arrows_enabled:
            actual_arrow, best_arrow = _resolve_comparison_arrows(
                self._current_index,
                self._moves,
                item,
            )
            self.board_widget.set_review_arrows(
                actual_arrow=actual_arrow,
                recommended_arrow=best_arrow,
                visible=True,
            )
        else:
            self.board_widget.set_review_arrows(
                actual_arrow=None,
                recommended_arrow=None,
                visible=self._compare_arrows_enabled,
            )

        if self._current_index == 0:
            self._advice_panel.show_initial_position()
            self._emit_review_context(None)
            return

        label = self._move_labels[self._current_index]
        if item is None:
            self._advice_panel.show_unanalyzed_move(
                move_label=label,
                target_turn=self._target_turn,
                has_moves=bool(self._moves),
            )
            self._emit_review_context(None)
            return

        self._advice_panel.show_review_item(
            move_label=label,
            item=item,
            preserve_waiting_bubble=self._pending_question_request_id is not None,
        )
        self._emit_review_context(item)

    def set_chat_font_size(self, size: ChatFontSize | str) -> None:
        """回答吹き出し・解析メモ・質問入力欄の文字サイズを切り替える."""
        self._advice_panel.set_chat_font_size(size)

    def unlock_advisor(self) -> None:
        """振り返り離脱時にアドバイザー固定を解除する."""
        self._advice_panel.unlock_advisor()

    def set_persona(self, persona: AgentPersona, *, locked: bool = False) -> None:
        """振り返りアドバイス欄のキャラクター表示を設定する.

        振り返り開始モーダル（案 B）で確定時は `locked=True` を渡し、
        セッション中は対局側ペルソナ同期による上書きを防ぐ。
        """
        updated = self._advice_panel.set_persona(persona, locked=locked)
        if updated and locked:
            self._clear_pending_question()

    def set_verdict_chip_filter(self, filter_key: str) -> None:
        """見直したい手チップの種別フィルタを切り替えて横スクロール一覧を再構築する."""
        self._toolbar.set_filter(filter_key)
        self._rebuild_verdict_chips()

    def _on_chip_filter_changed(self, _filter_key: str) -> None:
        self._rebuild_verdict_chips()

    def _rebuild_verdict_chips(self) -> None:
        self._toolbar.rebuild_chips(
            self._items_by_move_index,
            review_result=self._review_result,
            current_index=self._current_index,
        )

    def _emit_review_context(self, item: MoveReviewItem | None) -> None:
        if self._current_index == 0:
            payload: dict[str, object] = {
                "match_title": self._match_title,
                "target_turn": self._target_turn.value,
                "move_index": 0,
                "total_moves": len(self._moves),
                "sfen": position_to_sfen(self._positions[0]),
                "fact": None,
            }
        else:
            before_idx = max(0, self._current_index - 1)
            payload = {
                "match_title": self._match_title,
                "target_turn": self._target_turn.value,
                "move_index": self._current_index,
                "total_moves": len(self._moves),
                "move_label": self._move_labels[self._current_index],
                "sfen": position_to_sfen(self._positions[before_idx]),
                "fact": item.to_mcp_fact_payload() if item is not None else None,
            }
        self.context_changed.emit(payload)

    def _rebuild_move_list(self) -> None:
        self.move_list_widget.blockSignals(True)
        try:
            self.move_list_widget.clear()
            for idx, base_label in enumerate(self._move_labels):
                item = self._items_by_move_index.get(idx)
                text = base_label
                if item is not None and item.verdict in (
                    MoveReviewVerdict.BLUNDER,
                    MoveReviewVerdict.QUESTION,
                    MoveReviewVerdict.GOOD,
                ):
                    mark, _label, _key = verdict_badge_info(item.verdict)
                    text = f"{base_label}  [{mark}]"
                self.move_list_widget.addItem(QListWidgetItem(text))
            if 0 <= self._current_index < self.move_list_widget.count():
                self.move_list_widget.setCurrentRow(self._current_index)
        finally:
            self.move_list_widget.blockSignals(False)

    # ===== 質問チップ・自由質問・MCP 応答 =====
    def _clear_pending_question(self) -> None:
        if self._question_timeout_timer.isActive():
            self._question_timeout_timer.stop()
        self._pending_question_request_id = None
        self._pending_question_item = None
        self._pending_question_kind = None
        self._pending_question_text = ""

    def ask_question_chip(self, kind: ReviewQuestionKind) -> None:
        """質問チップ（「実戦手の続きは？」「代案の狙いは？」「他の候補は？」）を実行する."""
        item = self._items_by_move_index.get(self._current_index)
        if item is None:
            return
        self._dispatch_question(item=item, question_kind=kind, question_text=kind.label_ja)

    def _on_submit_free_question(self, text: str) -> None:
        cleaned = text.strip()
        if not cleaned:
            return
        item = self._items_by_move_index.get(self._current_index)
        if item is None:
            self._advice_panel.show_offline_answer(None, None, cleaned)
            return
        self._dispatch_question(item=item, question_kind=None, question_text=cleaned)

    def _dispatch_question(
        self,
        *,
        item: MoveReviewItem,
        question_kind: ReviewQuestionKind | None,
        question_text: str,
    ) -> None:
        self._clear_pending_question()
        if self._question_sender is not None and self._is_agent_connected():
            before_idx = max(0, item.move_index - 1)
            sfen = position_to_sfen(self._positions[before_idx])
            try:
                sent = self._question_sender(item, sfen, question_text, question_kind)
            except Exception:
                logger.warning(
                    "振り返り質問の送信に失敗したためオフライン応答へ切り替えます。",
                    exc_info=True,
                )
                sent = None
            if sent is not None and sent.request_id:
                self._pending_question_request_id = sent.request_id
                self._pending_question_item = item
                self._pending_question_kind = question_kind
                self._pending_question_text = question_text
                self._advice_panel.show_question_waiting(question_text)
                self._question_timeout_timer.start()
                return

        self._advice_panel.show_offline_answer(item, question_kind, question_text)

    def _on_question_timeout(self) -> None:
        item = self._pending_question_item
        kind = self._pending_question_kind
        text = self._pending_question_text
        self._clear_pending_question()
        if item is None:
            return
        self._advice_panel.show_offline_answer(item, kind, text)

    def receive_agent_response(self, response: ReviewResponse) -> bool:
        """GUI スレッド上で待機中質問 ID と完全一致する MCP 振り返り応答のみ反映する.

        有効な応答として受理・描画した場合のみ True を返す（重複・遅延破棄時は False）。
        """
        if (
            not self._pending_question_request_id
            or response.request_id != self._pending_question_request_id
        ):
            return False
        self._clear_pending_question()
        self._advice_panel.show_agent_reply(response.text, response.expression)
        return True

    # ===== まとめカルテ =====
    def open_summary_dialog(self) -> ReviewSummaryDialog:
        """見直したい 3 局面まとめカルテダイアログを開く."""
        result = self._review_result or GameReviewResult(
            target_turn=self._target_turn,
            moves_sha256=self._moves_sha256,
            total_moves=len(self._moves),
            completed=False,
        )
        dialog = ReviewSummaryDialog(
            match_title=self._match_title,
            result=result,
            parent=self,
        )
        dialog.jump_to_move_requested.connect(self.go_to_move)
        self._active_summary_dialog = dialog
        dialog.finished.connect(lambda _code: self._clear_summary_dialog_ref(dialog))
        dialog.open()
        dialog.raise_()
        dialog.activateWindow()
        return dialog

    def _clear_summary_dialog_ref(self, dialog: ReviewSummaryDialog) -> None:
        if self._active_summary_dialog is dialog:
            self._active_summary_dialog = None

    # ===== スロット・イベント =====
    def _on_slider_value_changed(self, value: int) -> None:
        if value != self._current_index:
            self.go_to_move(value)

    def _on_move_list_row_changed(self, row: int) -> None:
        if row >= 0 and row != self._current_index:
            self.go_to_move(row)

    def _on_back_clicked(self) -> None:
        self.stop_auto_play()
        self.cancel_analysis()
        self._clear_pending_question()
        self.return_requested.emit(self._return_target)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """キーボード `←` / `→` / `Home` / `End` で手数を移動する."""
        focused = self.focusWidget()
        if isinstance(focused, QLineEdit):
            super().keyPressEvent(event)
            return
        key = event.key()
        if key == Qt.Key.Key_Left:
            self.step_backward()
            event.accept()
            return
        if key == Qt.Key.Key_Right:
            self.step_forward()
            event.accept()
            return
        if key == Qt.Key.Key_Home:
            self.go_to_move(0)
            event.accept()
            return
        if key == Qt.Key.Key_End:
            self.go_to_move(len(self._moves))
            event.accept()
            return
        super().keyPressEvent(event)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """盤面リサイズ時の持ち駒幅同期を処理する."""
        if watched is self.board_widget and event.type() in (
            QEvent.Type.Resize,
            QEvent.Type.Show,
        ):
            self._sync_komadai_alignment()
        return super().eventFilter(watched, event)

    def _sync_komadai_alignment(self) -> None:
        col_w = self.board_column.width()
        board_w = round(self.board_widget.board_rect().width())
        if col_w <= 0 or board_w <= 0:
            return
        min_w = min(col_w, 280)
        target_w = max(min_w, min(col_w, board_w))
        margin = max(0, (col_w - target_w) // 2)
        self.top_captured_widget.setContentsMargins(margin, 0, margin, 0)
        self.bottom_captured_widget.setContentsMargins(margin, 0, margin, 0)

    def shutdown(self) -> None:
        """タイマー・ダイアログ・解析ワーカー・（所有時）エンジンを安全に終了する."""
        self.stop_auto_play()
        self._clear_pending_question()
        if self._active_summary_dialog is not None and self._active_summary_dialog.isVisible():
            self._active_summary_dialog.reject()
        self._active_generation = None
        if self._review_analyzer is not None:
            if self._owns_analyzer:
                self._review_analyzer.shutdown()
            else:
                self._review_analyzer.cancel_current_analysis()
