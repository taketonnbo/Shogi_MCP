"""棋譜振り返り・アドバイス画面（再生バー・比較矢印・見直しチップ・質問応答・まとめカルテ）.

対応原典: CN-PLAY-009, CN-PLAY-010, CN-COACH-010, CN-COACH-011,
CN-COACH-INV-007, CN-COACH-INV-008
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from enum import StrEnum

from PySide6.QtCore import QEvent, QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QIcon, QKeyEvent, QMouseEvent
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from shogi_mcp.application import (
    PERSONA_ID_ALICE,
    PERSONA_ID_CUSTOM,
    PERSONA_ID_DEFAULT,
    PERSONA_ID_KANADE,
    PERSONA_ID_SEBASTIAN,
    AgentPersona,
    BoardArrow,
    GameReviewResult,
    MoveReviewItem,
    MoveReviewVerdict,
    OverlayRole,
    PersonaSettings,
    ReviewAnalyzer,
    ReviewCacheStore,
    ReviewProgress,
    ReviewQuestion,
    ReviewQuestionKind,
    ReviewResponse,
    build_custom_persona,
    build_review_question_response,
    compute_moves_sha256,
    get_preset_persona,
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
from shogi_mcp.gui.mcp_status_widget import refresh_widget_style
from shogi_mcp.gui.persona_assets import PersonaAssetLoader
from shogi_mcp.gui.review_summary_dialog import (
    ReviewSummaryDialog,
    format_score_diff_ja,
    verdict_badge_info,
)

logger = logging.getLogger(__name__)

AUTO_PLAY_INTERVAL_MS = 1200
REVIEW_QUESTION_TIMEOUT_MS = 12_000
_CHIP_FILTER_ALL = "all"
_CHIP_SCROLL_STEP_PX = 220
_ADVISOR_AVATAR_DIAMETER = 46
_ADVISOR_OPTION_ICON_PX = 24
_ADVISOR_CHOICE_TAGLINES: dict[str, str] = {
    PERSONA_ID_ALICE: "名門・白鷺家の令嬢",
    PERSONA_ID_SEBASTIAN: "白鷺家の老執事",
    PERSONA_ID_KANADE: "アリスのライバル",
    PERSONA_ID_CUSTOM: "設定中のカスタム",
    PERSONA_ID_DEFAULT: "キャラ設定なし",
}
_ADVISOR_ORDER: tuple[str, ...] = (
    PERSONA_ID_ALICE,
    PERSONA_ID_SEBASTIAN,
    PERSONA_ID_KANADE,
    PERSONA_ID_CUSTOM,
    PERSONA_ID_DEFAULT,
)


def _is_custom_persona_configured(settings: PersonaSettings) -> bool:
    custom = settings.custom
    return bool(
        custom.display_name.strip()
        or custom.profile_text.strip()
        or custom.standing_image_path
        or custom.avatar_image_path
    )


def _build_advisor_persona_map(settings: PersonaSettings) -> dict[str, AgentPersona]:
    personas: dict[str, AgentPersona] = {
        PERSONA_ID_ALICE: get_preset_persona(PERSONA_ID_ALICE),
        PERSONA_ID_SEBASTIAN: get_preset_persona(PERSONA_ID_SEBASTIAN),
        PERSONA_ID_KANADE: get_preset_persona(PERSONA_ID_KANADE),
        PERSONA_ID_DEFAULT: get_preset_persona(PERSONA_ID_DEFAULT),
    }
    if _is_custom_persona_configured(settings):
        personas[PERSONA_ID_CUSTOM] = build_custom_persona(settings.custom)
    return personas


_VERDICT_EXPRESSION_MAP: dict[MoveReviewVerdict, tuple[PersonaExpression, str]] = {
    MoveReviewVerdict.GOOD: (PersonaExpression.SMUG, "お見事"),
    MoveReviewVerdict.NORMAL: (PersonaExpression.NORMAL, ""),
    MoveReviewVerdict.QUESTION: (PersonaExpression.SURPRISED, "むむっ"),
    MoveReviewVerdict.BLUNDER: (PersonaExpression.FRUSTRATED, "惜しい"),
}
_EXPRESSION_TAG_LABELS: dict[PersonaExpression, str] = {
    PersonaExpression.NORMAL: "",
    PersonaExpression.SMUG: "お見事",
    PersonaExpression.SURPRISED: "むむっ",
    PersonaExpression.FRUSTRATED: "惜しい",
}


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
    ReviewReturnTarget.HOME: "← ホームへ戻る",
    ReviewReturnTarget.HISTORY: "← 対局履歴へ戻る",
    ReviewReturnTarget.GAME_OVER: "← 終局画面へ戻る",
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


def _format_offline_free_question_response(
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
    advisor_changed = Signal(object)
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
        initial_persona_settings: PersonaSettings | None = None,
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
        self._font_size: ChatFontSize = ChatFontSize.from_value(initial_font_size)
        self._persona_settings: PersonaSettings = (
            initial_persona_settings if initial_persona_settings is not None else PersonaSettings()
        )
        self._persona: AgentPersona = (
            initial_persona
            if initial_persona is not None
            else self._persona_settings.resolve_active_persona()
        )
        self._has_custom_advisor = False
        self._advisor_personas: dict[str, AgentPersona] = _build_advisor_persona_map(
            self._persona_settings
        )
        if self._persona.is_custom and PERSONA_ID_CUSTOM not in self._advisor_personas:
            self._advisor_personas[PERSONA_ID_CUSTOM] = self._persona
        self._asset_loader: PersonaAssetLoader = (
            asset_loader if asset_loader is not None else PersonaAssetLoader()
        )
        self._current_expression: PersonaExpression = PersonaExpression.NORMAL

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
        self._verdict_chip_filter: str = _CHIP_FILTER_ALL
        self._verdict_chip_buttons: list[tuple[int, QPushButton]] = []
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

        self.export_kif_button = QPushButton("📤 .kif", header)
        self.export_kif_button.setProperty("btnRole", "secondary")
        self.export_kif_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.export_kif_button.clicked.connect(self.export_kif_requested.emit)
        header_layout.addWidget(self.export_kif_button)

        self.summary_button = QPushButton("📋 まとめカルテ", header)
        self.summary_button.setProperty("btnRole", "primary")
        self.summary_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.summary_button.clicked.connect(self.open_summary_dialog)
        header_layout.addWidget(self.summary_button)
        root.addWidget(header)

        # ===== 上部ツールバー（見直したい手チップ + 解析進捗バー） =====
        self.toolbar = QFrame(self)
        self.toolbar.setProperty("panelRole", "reviewToolbar")
        toolbar_layout = QVBoxLayout(self.toolbar)
        toolbar_layout.setContentsMargins(14, 6, 14, 6)
        toolbar_layout.setSpacing(5)

        chips_row = QHBoxLayout()
        chips_row.setContentsMargins(0, 0, 0, 0)
        chips_row.setSpacing(6)

        chips_caption = QLabel("見直したい手", self.toolbar)
        chips_caption.setProperty("labelRole", "cardCaption")
        chips_row.addWidget(chips_caption)

        self.verdict_filter_buttons: dict[str, QPushButton] = {}
        for fkey, flabel in (
            (_CHIP_FILTER_ALL, "すべて (0)"),
            (MoveReviewVerdict.BLUNDER.value, "?? (0)"),
            (MoveReviewVerdict.QUESTION.value, "? (0)"),
            (MoveReviewVerdict.GOOD.value, "! (0)"),
        ):
            fbtn = QPushButton(flabel, self.toolbar)
            fbtn.setProperty("btnRole", "reviewFilterTab")
            fbtn.setProperty("selected", "true" if fkey == _CHIP_FILTER_ALL else "false")
            fbtn.setCursor(Qt.CursorShape.PointingHandCursor)
            fbtn.clicked.connect(
                lambda _checked=False, target=fkey: self.set_verdict_chip_filter(target)
            )
            chips_row.addWidget(fbtn)
            self.verdict_filter_buttons[fkey] = fbtn

        self.chips_scroll_left_button = QPushButton("‹", self.toolbar)
        self.chips_scroll_left_button.setProperty("btnRole", "reviewScrollNav")
        self.chips_scroll_left_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.chips_scroll_left_button.setToolTip("左へスクロール")
        self.chips_scroll_left_button.clicked.connect(
            lambda: self._scroll_chips_by(-_CHIP_SCROLL_STEP_PX)
        )
        chips_row.addWidget(self.chips_scroll_left_button)

        self.chips_scroll_area = QScrollArea(self.toolbar)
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
            "解析完了後に ? / ?? / ! の局面を表示します", self._chips_strip
        )
        self.chips_empty_label.setProperty("labelRole", "muted")
        self._chips_container.addWidget(self.chips_empty_label)
        self._chips_container.addStretch(1)

        self.chips_scroll_area.setWidget(self._chips_strip)
        chips_row.addWidget(self.chips_scroll_area, 1)

        self.chips_scroll_right_button = QPushButton("›", self.toolbar)
        self.chips_scroll_right_button.setProperty("btnRole", "reviewScrollNav")
        self.chips_scroll_right_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.chips_scroll_right_button.setToolTip("右へスクロール")
        self.chips_scroll_right_button.clicked.connect(
            lambda: self._scroll_chips_by(_CHIP_SCROLL_STEP_PX)
        )
        chips_row.addWidget(self.chips_scroll_right_button)

        self.analysis_status_label = QLabel("", self.toolbar)
        self.analysis_status_label.setProperty("labelRole", "muted")
        chips_row.addWidget(self.analysis_status_label)

        self.analysis_action_button = QPushButton("再解析", self.toolbar)
        self.analysis_action_button.setProperty("btnRole", "ghost")
        self.analysis_action_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.analysis_action_button.setVisible(False)
        self.analysis_action_button.clicked.connect(self._on_analysis_action_clicked)
        chips_row.addWidget(self.analysis_action_button)
        toolbar_layout.addLayout(chips_row)

        self.analysis_progress_bar = QProgressBar(self.toolbar)
        self.analysis_progress_bar.setProperty("progressRole", "reviewAnalysis")
        self.analysis_progress_bar.setRange(0, 1)
        self.analysis_progress_bar.setValue(0)
        self.analysis_progress_bar.setTextVisible(False)
        self.analysis_progress_bar.setVisible(False)
        toolbar_layout.addWidget(self.analysis_progress_bar)
        root.addWidget(self.toolbar)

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
        playback_bar = QFrame(self.board_column)
        playback_bar.setProperty("panelRole", "reviewPlaybackBar")
        pb_root = QVBoxLayout(playback_bar)
        pb_root.setContentsMargins(10, 7, 10, 7)
        pb_root.setSpacing(5)

        slider_row = QHBoxLayout()
        slider_row.setContentsMargins(0, 0, 0, 0)
        slider_row.setSpacing(8)
        self.move_slider = QSlider(Qt.Orientation.Horizontal, playback_bar)
        self.move_slider.setRange(0, 0)
        self.move_slider.valueChanged.connect(self._on_slider_value_changed)
        slider_row.addWidget(self.move_slider, 1)

        self.move_counter_label = QLabel("0 / 0 手目", playback_bar)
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

        self.first_button = QPushButton("|<", playback_bar)
        self.first_button.setProperty("btnRole", "playbackControl")
        self.first_button.setToolTip("初手（開始局面）へ [Home]")
        self.first_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.first_button.clicked.connect(lambda: self.go_to_move(0))
        ctrl_row.addWidget(self.first_button)

        self.prev_button = QPushButton("< 戻る", playback_bar)
        self.prev_button.setProperty("btnRole", "playbackControl")
        self.prev_button.setToolTip("1 手戻る [←]")
        self.prev_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.prev_button.clicked.connect(self.step_backward)
        ctrl_row.addWidget(self.prev_button)

        self.play_button = QPushButton("▶ 自動再生", playback_bar)
        self.play_button.setProperty("btnRole", "playbackControl")
        self.play_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.play_button.clicked.connect(self.toggle_auto_play)
        ctrl_row.addWidget(self.play_button)

        self.next_button = QPushButton("進む >", playback_bar)
        self.next_button.setProperty("btnRole", "playbackControl")
        self.next_button.setToolTip("1 手進む [→]")
        self.next_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.next_button.clicked.connect(self.step_forward)
        ctrl_row.addWidget(self.next_button)

        self.last_button = QPushButton(">|", playback_bar)
        self.last_button.setProperty("btnRole", "playbackControl")
        self.last_button.setToolTip("最終手へ [End]")
        self.last_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.last_button.clicked.connect(lambda: self.go_to_move(len(self._moves)))
        ctrl_row.addWidget(self.last_button)

        ctrl_row.addStretch(1)

        self.flip_button = QPushButton("⇅ 盤面反転", playback_bar)
        self.flip_button.setProperty("btnRole", "reviewToggle")
        self.flip_button.setProperty("active", "false")
        self.flip_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.flip_button.clicked.connect(self.toggle_board_flip)
        ctrl_row.addWidget(self.flip_button)

        pb_root.addLayout(ctrl_row)
        left_col.addWidget(playback_bar)

        body_layout.addWidget(self.board_column, 56)

        # 右カラム: タブ（💡 アドバイス / 📋 棋譜）
        self.right_tabs = QTabWidget(body)
        self.right_tabs.setProperty("tabRole", "reviewRight")
        self.right_tabs.setMinimumWidth(300)

        # --- タブ 1: 💡 アドバイス ---
        advice_scroll = QScrollArea(self.right_tabs)
        advice_scroll.setProperty("scrollRole", "reviewSummaryScroll")
        advice_scroll.setWidgetResizable(True)
        advice_scroll.setFrameShape(QFrame.Shape.NoFrame)
        advice_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        advice_page = QWidget(advice_scroll)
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
        self.analysis_note_caption_label = QLabel("⚙ 解析メモ", self.pv_frame)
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
        self.advisor_avatar_label.setFixedSize(_ADVISOR_AVATAR_DIAMETER, _ADVISOR_AVATAR_DIAMETER)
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

        self.advisor_picker_button = QPushButton("変更 ▾", advice_page)
        self.advisor_picker_button.setProperty("btnRole", "reviewAdvisorPicker")
        self.advisor_picker_button.setProperty("active", "false")
        self.advisor_picker_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.advisor_picker_button.setToolTip(
            "振り返りアドバイザーを切り替える（対局設定とは独立）"
        )
        self.advisor_picker_button.clicked.connect(self.toggle_advisor_picker)
        advisor_header_row.addWidget(self.advisor_picker_button)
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

        # 案 A: 画面内その場切替ポップオーバー（対局設定とは独立）
        self.advisor_picker_popover = QFrame(advice_page)
        self.advisor_picker_popover.setProperty("panelRole", "reviewAdvisorPopover")
        popover_layout = QVBoxLayout(self.advisor_picker_popover)
        popover_layout.setContentsMargins(10, 8, 10, 10)
        popover_layout.setSpacing(6)

        popover_header = QHBoxLayout()
        popover_header.setContentsMargins(0, 0, 0, 0)
        popover_header.setSpacing(6)
        popover_title = QLabel(
            "アドバイザーを選ぶ（対局設定とは独立）", self.advisor_picker_popover
        )
        popover_title.setProperty("labelRole", "cardCaption")
        popover_header.addWidget(popover_title, 1)
        self.advisor_picker_close_button = QPushButton("閉じる", self.advisor_picker_popover)
        self.advisor_picker_close_button.setProperty("btnRole", "ghost")
        self.advisor_picker_close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.advisor_picker_close_button.clicked.connect(
            lambda: self.set_advisor_picker_open(False)
        )
        popover_header.addWidget(self.advisor_picker_close_button)
        popover_layout.addLayout(popover_header)

        popover_grid = QGridLayout()
        popover_grid.setContentsMargins(0, 0, 0, 0)
        popover_grid.setSpacing(6)
        self.advisor_option_buttons: dict[str, QPushButton] = {}
        for idx, pid in enumerate(_ADVISOR_ORDER):
            opt_btn = QPushButton("", self.advisor_picker_popover)
            opt_btn.setProperty("btnRole", "reviewAdvisorOption")
            opt_btn.setProperty("selected", "false")
            opt_btn.setIconSize(QSize(_ADVISOR_OPTION_ICON_PX, _ADVISOR_OPTION_ICON_PX))
            opt_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            opt_btn.clicked.connect(
                lambda _checked=False, target_id=pid: self.select_advisor(target_id)
            )
            popover_grid.addWidget(opt_btn, idx // 2, idx % 2)
            self.advisor_option_buttons[pid] = opt_btn
        popover_layout.addLayout(popover_grid)
        self.advisor_picker_popover.setVisible(False)
        advice_layout.addWidget(self.advisor_picker_popover)
        self._refresh_advisor_persona_ui()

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
            btn.clicked.connect(lambda _checked=False, k=kind: self.ask_question_chip(k))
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
        self.question_input.returnPressed.connect(self._on_submit_free_question)
        ask_row.addWidget(self.question_input, 1)

        self.ask_button = QPushButton("質問する", advice_page)
        self.ask_button.setProperty("btnRole", "primary")
        self.ask_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.ask_button.clicked.connect(self._on_submit_free_question)
        ask_row.addWidget(self.ask_button)
        advice_layout.addLayout(ask_row)
        self._apply_chat_font_size_to_widgets()

        advice_layout.addStretch(1)
        advice_scroll.setWidget(advice_page)
        self.right_tabs.addTab(advice_scroll, "💡 アドバイス")

        # --- タブ 2: 📋 棋譜 ---
        self.move_list_widget = QListWidget(self.right_tabs)
        self.move_list_widget.setProperty("listRole", "reviewMoveList")
        self.move_list_widget.currentRowChanged.connect(self._on_move_list_row_changed)
        self.right_tabs.addTab(self.move_list_widget, "📋 棋譜")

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
        return tuple(self._verdict_chip_buttons)

    @property
    def active_summary_dialog(self) -> ReviewSummaryDialog | None:
        """現在表示中のまとめカルテダイアログを返す（未表示時は None）."""
        if self._active_summary_dialog is not None and self._active_summary_dialog.isVisible():
            return self._active_summary_dialog
        return None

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
        self.set_advisor_picker_open(False)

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
        self.flip_button.setProperty("active", "true" if self._flipped else "false")
        refresh_widget_style(self.flip_button)

        self.move_slider.blockSignals(True)
        self.move_slider.setRange(0, len(self._moves))
        self.move_slider.setValue(0)
        self.move_slider.blockSignals(False)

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
            self.analysis_progress_bar.setVisible(False)
            self.analysis_status_label.setText("解析データなし" if not self._moves else "")
            self.analysis_action_button.setVisible(
                bool(self._review_analyzer is not None and self._moves)
            )
            self.analysis_action_button.setText("解析する")

    def _start_async_analysis(self) -> None:
        if self._review_analyzer is None or not self._moves:
            return
        total_target_steps = sum(
            1 for idx in range(len(self._moves)) if self._positions[idx].turn is self._target_turn
        )
        self.analysis_progress_bar.setRange(0, max(1, total_target_steps))
        self.analysis_progress_bar.setValue(0)
        self.analysis_progress_bar.setVisible(True)
        self.analysis_status_label.setText(
            f"解析中 0 / {total_target_steps} 手…（途中閲覧できます）"
        )
        self.analysis_action_button.setText("中断")
        self.analysis_action_button.setVisible(True)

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
        self.analysis_progress_bar.setRange(0, max(1, payload.total_steps))
        self.analysis_progress_bar.setValue(payload.completed_steps)
        self.analysis_status_label.setText(
            f"解析中 {payload.completed_steps} / {payload.total_steps} 手…（途中閲覧できます）"
        )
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
        self.analysis_action_button.setVisible(
            bool(self._review_analyzer is not None and self._moves)
        )
        self._rebuild_move_list()
        self._rebuild_verdict_chips()
        self._sync_advice_and_arrows()

    def _on_analysis_action_clicked(self) -> None:
        if self._active_generation is not None:
            self.cancel_analysis()
            self.analysis_progress_bar.setVisible(False)
            self.analysis_status_label.setText("解析を中断しました")
            self.analysis_action_button.setText("再解析")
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
        self.play_button.setText("⏸ 停止")

    def stop_auto_play(self) -> None:
        """自動再生タイマーを停止する."""
        if self._auto_play_timer.isActive():
            self._auto_play_timer.stop()
        self.play_button.setText("▶ 自動再生")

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
        self.flip_button.setProperty("active", "true" if self._flipped else "false")
        refresh_widget_style(self.flip_button)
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
        total = len(self._moves)
        self.move_counter_label.setText(f"{self._current_index} / {total} 手目")
        self.first_button.setEnabled(self._current_index > 0)
        self.prev_button.setEnabled(self._current_index > 0)
        self.next_button.setEnabled(self._current_index < total)
        self.last_button.setEnabled(self._current_index < total)
        self.play_button.setEnabled(total > 0)

        self.move_slider.blockSignals(True)
        self.move_slider.setValue(self._current_index)
        self.move_slider.blockSignals(False)

        if 0 <= self._current_index < self.move_list_widget.count():
            self.move_list_widget.blockSignals(True)
            self.move_list_widget.setCurrentRow(self._current_index)
            self.move_list_widget.blockSignals(False)

        self._sync_board_and_captured()
        self._sync_advice_and_arrows()
        self._highlight_active_verdict_chip()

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
            self.diag_move_label.setText("開始局面（平手）")
            self._set_verdict_badge("・ 開始", "natural")
            self.diag_diff_label.setText(
                "再生バー・←/→ キー・棋譜タブ・見直したい手チップで局面を移動できます。"
            )
            self.actual_move_label.setText("—")
            self.recommended_move_label.setText("—")
            self._set_analysis_note(
                caption="⚙ 解析メモ",
                badge_text="",
                note_text=(
                    "見直したい手チップ（? / ?? / !）を選ぶと、実戦手とおすすめ手を比較できます。"
                ),
                pv_text="—",
            )
            self._set_advisor_expression(PersonaExpression.NORMAL)
            self._set_advisor_bubble_placeholder()
            self._set_question_controls_enabled(False)
            self._emit_review_context(None)
            return

        label = self._move_labels[self._current_index]
        self.diag_move_label.setText(label)
        if item is None:
            self._set_verdict_badge("・ 参考", "natural")
            self.diag_diff_label.setText(
                "解析対象外の手番、または解析待ちの局面です。"
                if self._moves
                else "手数がありません。"
            )
            move_text = self._move_labels[self._current_index].split(" ", 2)[-1]
            self.actual_move_label.setText(move_text)
            self.recommended_move_label.setText("—")
            self._set_analysis_note(
                caption="⚙ 解析メモ",
                badge_text="参考",
                note_text=(
                    f"現在の視点は「{self._target_turn.display_ja}」です。"
                    "視点側の手を選ぶと詳細診断と質問チップを利用できます。"
                ),
                pv_text="—",
            )
            self._set_advisor_expression(PersonaExpression.NORMAL)
            self._set_advisor_bubble_placeholder()
            self._set_question_controls_enabled(False)
            self._emit_review_context(None)
            return

        mark, v_label, badge_key = verdict_badge_info(item.verdict)
        self._set_verdict_badge(f"{mark} {v_label}", badge_key)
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
        self._set_analysis_note(
            caption="⚙ 解析メモ",
            badge_text=note_badge,
            note_text=note_text,
            pv_text=pv_text,
        )

        expr, _tag = _VERDICT_EXPRESSION_MAP.get(item.verdict, (PersonaExpression.NORMAL, ""))
        if self._pending_question_request_id is None:
            self._set_advisor_expression(expr)
            self._set_advisor_bubble_placeholder()
        self._refresh_advisor_mcp_badge()
        self._set_question_controls_enabled(True)
        self._emit_review_context(item)

    def _set_analysis_note(
        self,
        *,
        caption: str,
        badge_text: str,
        note_text: str,
        pv_text: str | None = None,
    ) -> None:
        self.analysis_note_caption_label.setText(caption)
        self.analysis_note_badge.setText(badge_text)
        self.analysis_note_badge.setVisible(bool(badge_text))
        self.analysis_note_label.setText(note_text)
        if pv_text is not None:
            self.pv_detail_label.setText(pv_text)

    @property
    def chat_font_size(self) -> ChatFontSize:
        """現在の回答・質問欄の文字サイズプリセットを返す."""
        return self._font_size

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

    def _set_bubble_state(self, state: str) -> None:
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

    def _set_advisor_bubble_placeholder(self) -> None:
        if self._is_agent_connected():
            self.commentary_caption_label.setText(f"{self._persona.display_name}（待機中）")
            self.commentary_label.setText(
                "気になる手があれば、下のボタンや入力欄から気軽に聞いてくださいね。"
            )
            self._set_bubble_state("idle")
        else:
            self.commentary_caption_label.setText("アドバイザー会話（オフライン）")
            self.commentary_label.setText(
                f"MCP 接続すると、この局面について{self._persona.display_name}と直接会話できます。"
            )
            self._set_bubble_state("offline")

    def _set_verdict_badge(self, text: str, badge_key: str) -> None:
        self.diag_verdict_badge.setText(text)
        self.diag_verdict_badge.setProperty("reviewBadge", badge_key)
        refresh_widget_style(self.diag_verdict_badge)

    def _set_question_controls_enabled(self, enabled: bool) -> None:
        for btn in self.question_chip_buttons.values():
            btn.setEnabled(enabled)
        self.question_input.setEnabled(enabled)
        self.ask_button.setEnabled(enabled)

    @property
    def advisor_persona(self) -> AgentPersona:
        """現在アドバイス欄に表示中のキャラクターを返す."""
        return self._persona

    @property
    def advisor_expression(self) -> PersonaExpression:
        """現在のアドバイスキャラ表情を返す."""
        return self._current_expression

    @property
    def verdict_chip_filter(self) -> str:
        """現在の見直したい手チップ種別フィルタを返す."""
        return self._verdict_chip_filter

    @property
    def has_custom_advisor(self) -> bool:
        """ユーザーが振り返り画面上でアドバイザーを手動選択済みであれば True を返す."""
        return self._has_custom_advisor

    def is_advisor_picker_open(self) -> bool:
        """アドバイザー切替ポップオーバーが開いていれば True を返す."""
        return not self.advisor_picker_popover.isHidden()

    def set_advisor_picker_open(self, opened: bool) -> None:
        """アドバイザー切替ポップオーバーの開閉を切り替える."""
        self.advisor_picker_popover.setVisible(opened)
        self.advisor_picker_button.setText("閉じる ▴" if opened else "変更 ▾")
        self.advisor_picker_button.setProperty("active", "true" if opened else "false")
        refresh_widget_style(self.advisor_picker_button)

    def toggle_advisor_picker(self) -> None:
        """アドバイザー切替ポップオーバーをトグルする."""
        self.set_advisor_picker_open(not self.is_advisor_picker_open())

    def set_persona_settings(self, settings: PersonaSettings) -> None:
        """ホーム画面側で更新されたカスタムキャラ設定等を選択肢へ同期する."""
        self._persona_settings = settings
        self._advisor_personas = _build_advisor_persona_map(settings)
        if self._persona.is_custom and PERSONA_ID_CUSTOM not in self._advisor_personas:
            self._advisor_personas[PERSONA_ID_CUSTOM] = self._persona
        elif self._has_custom_advisor and self._persona.persona_id == PERSONA_ID_CUSTOM:
            updated_custom = self._advisor_personas.get(PERSONA_ID_CUSTOM)
            if updated_custom is not None and updated_custom != self._persona:
                self._persona = updated_custom
                self.advisor_changed.emit(updated_custom)
        self._refresh_advisor_persona_ui()

    def set_persona(self, persona: AgentPersona, *, manual: bool = False) -> None:
        """振り返りアドバイス欄のキャラクター表示を同期する.

        `manual=False`（対局設定からの同期）時は、ユーザーが振り返り画面で
        アドバイザーを明示選択済みであれば上書きせず独立性を維持する。
        """
        if not manual and self._has_custom_advisor:
            return
        persona_changed = persona != self._persona
        if persona.is_custom:
            self._advisor_personas[PERSONA_ID_CUSTOM] = persona
        self._persona = persona
        if manual:
            self._has_custom_advisor = True
            if persona_changed:
                # 切替前のキャラ宛の回答待ち・表示済み回答を破棄し、別キャラ混在を防ぐ
                self._clear_pending_question()
                if self.commentary_card.property("bubbleState") in ("waiting", "replied"):
                    self._set_advisor_bubble_placeholder()
            self.advisor_changed.emit(persona)
        self._refresh_advisor_persona_ui()

    def select_advisor(self, persona_id: str) -> bool:
        """ポップオーバーからアドバイザーを選択して即時切替・独立保持する."""
        target = self._advisor_personas.get(persona_id)
        if target is None:
            return False
        self.set_persona(target, manual=True)
        self.set_advisor_picker_open(False)
        return True

    def set_verdict_chip_filter(self, filter_key: str) -> None:
        """見直したい手チップの種別フィルタを切り替えて横スクロール一覧を再構築する."""
        valid = {
            _CHIP_FILTER_ALL,
            MoveReviewVerdict.BLUNDER.value,
            MoveReviewVerdict.QUESTION.value,
            MoveReviewVerdict.GOOD.value,
        }
        self._verdict_chip_filter = filter_key if filter_key in valid else _CHIP_FILTER_ALL
        for key, btn in self.verdict_filter_buttons.items():
            btn.setProperty("selected", "true" if key == self._verdict_chip_filter else "false")
            refresh_widget_style(btn)
        self._rebuild_verdict_chips()

    def _scroll_chips_by(self, delta_px: int) -> None:
        sb = self.chips_scroll_area.horizontalScrollBar()
        sb.setValue(max(0, min(sb.maximum(), sb.value() + delta_px)))

    def _refresh_advisor_mcp_badge(self) -> None:
        self.advisor_mcp_badge.setVisible(bool(self._is_agent_connected()))

    def _refresh_advisor_persona_ui(self) -> None:
        self.advisor_name_label.setText(self._persona.display_name)
        pixmap = self._asset_loader.load_avatar_pixmap(
            self._persona,
            diameter=_ADVISOR_AVATAR_DIAMETER,
            expression=self._current_expression,
        )
        self.advisor_avatar_label.setPixmap(pixmap)
        tag_text = _EXPRESSION_TAG_LABELS.get(self._current_expression, "")
        self.advisor_expr_tag.setText(tag_text)
        self.advisor_expr_tag.setProperty("expression", self._current_expression.value)
        self.advisor_expr_tag.setVisible(bool(tag_text))
        refresh_widget_style(self.advisor_expr_tag)
        self._refresh_advisor_option_buttons()
        self._refresh_advisor_mcp_badge()
        if self.commentary_card.property("bubbleState") in ("offline", "idle"):
            self._set_advisor_bubble_placeholder()

    def _refresh_advisor_option_buttons(self) -> None:
        for pid, btn in self.advisor_option_buttons.items():
            persona = self._advisor_personas.get(pid)
            tagline = _ADVISOR_CHOICE_TAGLINES.get(pid, "")
            if persona is None:
                btn.setEnabled(False)
                btn.setIcon(QIcon())
                btn.setText("カスタム（未設定）")
                btn.setProperty("selected", "false")
                btn.setToolTip("ホーム画面でカスタムキャラを作成すると選択できます")
            else:
                btn.setEnabled(True)
                icon_pixmap = self._asset_loader.load_avatar_pixmap(
                    persona,
                    diameter=_ADVISOR_OPTION_ICON_PX,
                    expression=PersonaExpression.NORMAL,
                )
                btn.setIcon(QIcon(icon_pixmap))
                short_name = (
                    persona.display_name
                    if len(persona.display_name) <= 10
                    else f"{persona.display_name[:9]}…"
                )
                btn.setText(f"{short_name}\n{tagline}" if tagline else short_name)
                is_selected = self._persona.persona_id == pid
                btn.setProperty("selected", "true" if is_selected else "false")
                btn.setToolTip(
                    f"{persona.display_name} — {tagline}" if tagline else persona.display_name
                )
            refresh_widget_style(btn)

    def _set_advisor_expression(self, expression: PersonaExpression) -> None:
        self._current_expression = expression
        self._refresh_advisor_persona_ui()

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

    def _clear_verdict_chips(self) -> None:
        for _idx, btn in self._verdict_chip_buttons:
            self._chips_container.removeWidget(btn)
            btn.setParent(None)
            btn.deleteLater()
        self._verdict_chip_buttons.clear()

    def _rebuild_verdict_chips(self) -> None:
        self._clear_verdict_chips()
        all_important = [
            it
            for it in sorted(self._items_by_move_index.values(), key=lambda x: x.move_index)
            if it.analysis_available
            and it.verdict
            in (MoveReviewVerdict.BLUNDER, MoveReviewVerdict.QUESTION, MoveReviewVerdict.GOOD)
        ]
        blunder_count = sum(1 for it in all_important if it.verdict is MoveReviewVerdict.BLUNDER)
        question_count = sum(1 for it in all_important if it.verdict is MoveReviewVerdict.QUESTION)
        good_count = sum(1 for it in all_important if it.verdict is MoveReviewVerdict.GOOD)

        self.verdict_filter_buttons[_CHIP_FILTER_ALL].setText(f"すべて ({len(all_important)})")
        self.verdict_filter_buttons[MoveReviewVerdict.BLUNDER.value].setText(
            f"?? ({blunder_count})"
        )
        self.verdict_filter_buttons[MoveReviewVerdict.QUESTION.value].setText(
            f"? ({question_count})"
        )
        self.verdict_filter_buttons[MoveReviewVerdict.GOOD.value].setText(f"! ({good_count})")

        if self._verdict_chip_filter == _CHIP_FILTER_ALL:
            visible_items = all_important
        else:
            visible_items = [
                it for it in all_important if it.verdict.value == self._verdict_chip_filter
            ]

        if not visible_items:
            if not all_important:
                self.chips_empty_label.setText(
                    "見直したい手はまだありません"
                    if self._review_result is not None and self._review_result.completed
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
                lambda _checked=False, move_idx=item.move_index: self.go_to_move(move_idx)
            )
            self._chips_container.insertWidget(insert_idx, btn)
            self._verdict_chip_buttons.append((item.move_index, btn))
        self._highlight_active_verdict_chip()

    def _highlight_active_verdict_chip(self) -> None:
        for move_idx, btn in self._verdict_chip_buttons:
            is_selected = move_idx == self._current_index
            btn.setProperty("selected", "true" if is_selected else "false")
            refresh_widget_style(btn)
            if is_selected:
                self.chips_scroll_area.ensureWidgetVisible(btn, 24, 0)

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

    def _on_submit_free_question(self) -> None:
        text = self.question_input.text().strip()
        if not text:
            return
        item = self._items_by_move_index.get(self._current_index)
        self.question_input.clear()
        if item is None:
            self._set_analysis_note(
                caption="⚙ 解析メモ（オフライン回答）",
                badge_text="",
                note_text=_format_offline_free_question_response(None, text),
            )
            return
        self._dispatch_question(item=item, question_kind=None, question_text=text)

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
                self.commentary_caption_label.setText(f"コーチへ質問中：{question_text}")
                self.commentary_label.setText("コーチの回答を待っています…")
                self._set_bubble_state("waiting")
                self._question_timeout_timer.start()
                return

        self._show_offline_answer(item, question_kind, question_text)

    def _show_offline_answer(
        self,
        item: MoveReviewItem,
        question_kind: ReviewQuestionKind | None,
        question_text: str,
    ) -> None:
        if question_kind is not None:
            answer = build_review_question_response(item, question_kind)
            caption = f"⚙ 解析メモ（{question_kind.label_ja}）"
        else:
            answer = _format_offline_free_question_response(item, question_text)
            caption = f"⚙ 解析メモ（{question_text[:18]}）"
        self._set_analysis_note(caption=caption, badge_text="オフライン", note_text=answer)
        if self.commentary_card.property("bubbleState") == "waiting":
            self._set_advisor_bubble_placeholder()

    def _on_question_timeout(self) -> None:
        item = self._pending_question_item
        kind = self._pending_question_kind
        text = self._pending_question_text
        self._clear_pending_question()
        if item is None:
            return
        self._show_offline_answer(item, kind, text)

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
        self.commentary_caption_label.setText(f"{self._persona.display_name}からの回答")
        self.commentary_label.setText(response.text)
        self._set_bubble_state("replied")
        if response.expression is not None:
            self._set_advisor_expression(response.expression)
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
        self.set_advisor_picker_open(False)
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
        """盤面リサイズ時の持ち駒幅同期とキャラアイコンクリックを処理する."""
        if (
            watched is self.advisor_avatar_label
            and event.type() == QEvent.Type.MouseButtonRelease
            and isinstance(event, QMouseEvent)
            and event.button() == Qt.MouseButton.LeftButton
        ):
            self.persona_icon_clicked.emit(self._persona)
            return True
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
