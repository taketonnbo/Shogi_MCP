"""QPainter ベース 9×9 レスポンシブ将棋盤ウィジェット（合法手ガイド・成り選択・手番ガード）.

対応原典: CN-PLAY-001, CN-PLAY-002, CN-PLAY-INV-001
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QFont,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QPolygonF,
)
from PySide6.QtWidgets import QFrame, QSizePolicy, QWidget

from shogi_mcp.application import (
    BoardArrow,
    BoardHighlight,
    GameSnapshot,
    OverlayRole,
)
from shogi_mcp.domain import Move, Participant, Piece, PieceType, Position, Square, Turn
from shogi_mcp.gui.piece_renderer import draw_shogi_piece
from shogi_mcp.gui.promotion_dialog import PromotionDialog
from shogi_mcp.gui.theme import overlay_role_tokens, token_color

PromotionChooser = Callable[[QWidget | None, str, str], bool | None]

_RANK_KANJI: tuple[str, ...] = ("一", "二", "三", "四", "五", "六", "七", "八", "九")


def compute_move_trail_squares(move: Move) -> tuple[Square, ...]:
    """指定指し手の移動軌跡マス列（移動元 → 通過マス → 移動先）を返す（案1: 全経路薄赤）.

    - 盤上の直線（縦・横）または斜めの 2 マス以上移動では通過する中間マスも含める。
    - 桂馬の跳躍など非直線移動は `(from_square, to_square)` の 2 マスを返す。
    - 打ち駒（`from_square is None`）は `(to_square,)` の 1 マスを返す。
    """
    if move.from_square is None:
        return (move.to_square,)
    src = move.from_square
    dst = move.to_square
    df = dst.file - src.file
    dr = dst.rank - src.rank
    steps = max(abs(df), abs(dr))
    if steps <= 1:
        return (src, dst)
    is_straight_or_diag = (df == 0) or (dr == 0) or (abs(df) == abs(dr))
    if not is_straight_or_diag:
        return (src, dst)
    step_f = 0 if df == 0 else (1 if df > 0 else -1)
    step_r = 0 if dr == 0 else (1 if dr > 0 else -1)
    return tuple(
        Square(file=src.file + step_f * i, rank=src.rank + step_r * i) for i in range(steps + 1)
    )


# 本将棋盤の標準マス縦横比（やや縦長）および座標・木枠比率
_CELL_HEIGHT_RATIO = 1.09
_LEFT_MARGIN_UNITS = 0.30
_RIGHT_MARGIN_UNITS = 0.56
_TOP_MARGIN_UNITS = 0.56
_BOTTOM_MARGIN_UNITS = 0.30
_RIM_UNITS = 0.14
_TOTAL_WIDTH_UNITS = 9.0 + _LEFT_MARGIN_UNITS + _RIGHT_MARGIN_UNITS + 2.0 * _RIM_UNITS
_TOTAL_HEIGHT_UNITS = (
    9.0 * _CELL_HEIGHT_RATIO + _TOP_MARGIN_UNITS + _BOTTOM_MARGIN_UNITS + 2.0 * _RIM_UNITS
)
_STAR_INTERSECTIONS: tuple[tuple[int, int], ...] = ((3, 3), (6, 3), (3, 6), (6, 6))


@dataclass(frozen=True)
class _BoardLayout:
    """現在のウィジェットサイズに対する将棋盤の各矩形キャッシュ."""

    board_rect: QRectF
    inner_rect: QRectF
    grid_rect: QRectF
    cell_w: float
    cell_h: float
    rim_w: float
    top_margin: float
    right_margin: float


class ShogiBoardWidget(QFrame):
    """アスペクト比を維持して応答拡大する QPainter ベースの 9×9 将棋盤ウィジェット."""

    move_requested = Signal(object)
    selection_cleared = Signal()
    piece_selected = Signal()
    invalid_action = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        promotion_chooser: PromotionChooser | None = None,
    ) -> None:
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setProperty("panelRole", "boardFrame")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)

        self._promotion_chooser: PromotionChooser = promotion_chooser or PromotionDialog.ask
        self._snapshot: GameSnapshot | None = None
        self._flipped = False
        self._selected_square: Square | None = None
        self._selected_drop: PieceType | None = None
        self._legal_targets: set[Square] = set()
        self._hover_square: Square | None = None
        self._coaching_highlights: tuple[BoardHighlight, ...] = ()
        self._coaching_arrows: tuple[BoardArrow, ...] = ()
        self._review_actual_arrow: BoardArrow | None = None
        self._review_recommended_arrow: BoardArrow | None = None
        self._review_arrows_visible: bool = True
        self._review_flipped_override: bool | None = None
        self._preview_position: Position | None = None

        self.resize(self.sizeHint())

    def sizeHint(self) -> QSize:
        """標準ウィンドウ向けの推奨サイズを返す."""
        return QSize(540, 584)

    def minimumSizeHint(self) -> QSize:
        """視認性を維持できる最小サイズを返す."""
        return QSize(300, 324)

    def _compute_layout(self) -> _BoardLayout:
        outer_pad = min(4.0, float(self.width()) * 0.05, float(self.height()) * 0.05)
        avail_w = max(1.0, float(self.width()) - 2.0 * outer_pad)
        avail_h = max(1.0, float(self.height()) - 2.0 * outer_pad)

        cell_w = max(1.0, min(avail_w / _TOTAL_WIDTH_UNITS, avail_h / _TOTAL_HEIGHT_UNITS))
        cell_h = cell_w * _CELL_HEIGHT_RATIO
        rim_w = cell_w * _RIM_UNITS
        left_margin = cell_w * _LEFT_MARGIN_UNITS
        right_margin = cell_w * _RIGHT_MARGIN_UNITS
        top_margin = cell_w * _TOP_MARGIN_UNITS
        bottom_margin = cell_w * _BOTTOM_MARGIN_UNITS

        inner_w = 9.0 * cell_w + left_margin + right_margin
        inner_h = 9.0 * cell_h + top_margin + bottom_margin
        board_w = inner_w + 2.0 * rim_w
        board_h = inner_h + 2.0 * rim_w

        board_x = (float(self.width()) - board_w) * 0.5
        board_y = (float(self.height()) - board_h) * 0.5

        board_rect = QRectF(board_x, board_y, board_w, board_h)
        inner_rect = QRectF(board_x + rim_w, board_y + rim_w, inner_w, inner_h)
        grid_rect = QRectF(
            inner_rect.left() + left_margin,
            inner_rect.top() + top_margin,
            9.0 * cell_w,
            9.0 * cell_h,
        )
        return _BoardLayout(
            board_rect=board_rect,
            inner_rect=inner_rect,
            grid_rect=grid_rect,
            cell_w=cell_w,
            cell_h=cell_h,
            rim_w=rim_w,
            top_margin=top_margin,
            right_margin=right_margin,
        )

    def _effective_flipped(self) -> bool:
        if self._preview_position is not None and self._review_flipped_override is not None:
            return self._review_flipped_override
        return self._flipped

    def _grid_to_square(self, row: int, col: int) -> Square:
        if self._effective_flipped():
            return Square(file=col + 1, rank=9 - row)
        return Square(file=9 - col, rank=row + 1)

    def _square_to_grid(self, square: Square) -> tuple[int, int]:
        if self._effective_flipped():
            return (9 - square.rank, square.file - 1)
        return (square.rank - 1, 9 - square.file)

    @property
    def is_flipped(self) -> bool:
        """後手視点へ反転描画中であれば True を返す."""
        return self._effective_flipped()

    @property
    def selected_square(self) -> Square | None:
        """現在選択中の盤上マスを返す."""
        return self._selected_square

    @property
    def selected_drop(self) -> PieceType | None:
        """現在選択中の打ち駒種を返す."""
        return self._selected_drop

    @property
    def highlighted_targets(self) -> frozenset[Square]:
        """現在合法手候補としてハイライト中のマス集合を返す."""
        return frozenset(self._legal_targets)

    @property
    def coaching_highlights(self) -> tuple[BoardHighlight, ...]:
        """現在描画中のコーチング強調マス一覧を返す."""
        return self._coaching_highlights

    @property
    def coaching_arrows(self) -> tuple[BoardArrow, ...]:
        """現在描画中のコーチング矢印一覧を返す."""
        return self._coaching_arrows

    @property
    def review_actual_arrow(self) -> BoardArrow | None:
        """振り返り比較表示の実戦手矢印（赤点線）を返す."""
        return self._review_actual_arrow

    @property
    def review_recommended_arrow(self) -> BoardArrow | None:
        """振り返り比較表示のおすすめ手矢印（青実線）を返す."""
        return self._review_recommended_arrow

    @property
    def review_arrows_visible(self) -> bool:
        """振り返り比較矢印の表示状態（ON/OFF）を返す."""
        return self._review_arrows_visible

    def set_review_arrows(
        self,
        actual_arrow: BoardArrow | None = None,
        recommended_arrow: BoardArrow | None = None,
        *,
        visible: bool | None = None,
    ) -> None:
        """振り返り用の比較矢印（実戦手＝赤点線 / おすすめ手＝青実線）を更新する."""
        next_visible = self._review_arrows_visible if visible is None else bool(visible)
        if (
            actual_arrow == self._review_actual_arrow
            and recommended_arrow == self._review_recommended_arrow
            and next_visible == self._review_arrows_visible
        ):
            return
        self._review_actual_arrow = actual_arrow
        self._review_recommended_arrow = recommended_arrow
        self._review_arrows_visible = next_visible
        self.update()

    def set_review_arrows_visible(self, visible: bool) -> None:
        """振り返り比較矢印の表示 ON/OFF を切り替える."""
        next_visible = bool(visible)
        if next_visible == self._review_arrows_visible:
            return
        self._review_arrows_visible = next_visible
        self.update()

    def clear_review_arrows(self) -> None:
        """振り返り比較矢印をすべて消去する."""
        if self._review_actual_arrow is None and self._review_recommended_arrow is None:
            return
        self._review_actual_arrow = None
        self._review_recommended_arrow = None
        self.update()

    def set_review_flipped(self, flipped: bool | None) -> None:
        """読み取り専用プレビュー表示時の盤面視点反転を上書き設定する（None で解除）."""
        normalized = None if flipped is None else bool(flipped)
        if normalized == self._review_flipped_override:
            return
        self._review_flipped_override = normalized
        self.update()

    @property
    def preview_position(self) -> Position | None:
        """現在読み取り専用プレビュー中の局面を返す（通常表示時は None）."""
        return self._preview_position

    @property
    def is_preview_mode(self) -> bool:
        """振り返り用の読み取り専用プレビュー表示中であれば True を返す."""
        return self._preview_position is not None

    def set_coaching_overlays(
        self,
        highlights: Sequence[BoardHighlight] = (),
        arrows: Sequence[BoardArrow] = (),
    ) -> None:
        """コーチング用の盤面マス強調・矢印オーバーレイを更新して再描画する."""
        next_highlights = tuple(highlights)
        next_arrows = tuple(arrows)
        if next_highlights == self._coaching_highlights and next_arrows == self._coaching_arrows:
            return
        self._coaching_highlights = next_highlights
        self._coaching_arrows = next_arrows
        self.update()

    def clear_coaching_overlays(self) -> None:
        """コーチング用の盤面マス強調・矢印オーバーレイをすべて消去する."""
        if not self._coaching_highlights and not self._coaching_arrows:
            return
        self._coaching_highlights = ()
        self._coaching_arrows = ()
        self.update()

    def set_preview_position(self, position: Position | None) -> None:
        """振り返り用の読み取り専用プレビュー局面を切り替える (CN-COACH-INV-007).

        プレビュー中（`position is not None`）は盤面・持ち駒からの着手入力を完全にガードし、
        既存スナップショットの確定済み局面や棋譜履歴を一切改変しない。
        """
        if self._preview_position == position:
            return
        self._preview_position = position
        if position is not None:
            had_selection = (
                self._selected_square is not None
                or self._selected_drop is not None
                or bool(self._legal_targets)
            )
            self._selected_square = None
            self._selected_drop = None
            self._legal_targets = set()
            self._hover_square = None
            self.setCursor(Qt.CursorShape.ArrowCursor)
            if had_selection:
                self.selection_cleared.emit()
        self.update()

    def arrow_endpoints(self, arrow: BoardArrow) -> tuple[QPointF, QPointF]:
        """指定 `BoardArrow` の現在描画座標（始点, 終点）を先後反転対応で算出する."""
        layout = self._compute_layout()
        to_rect = self.square_rect(arrow.to_square)
        to_center = to_rect.center()
        if arrow.from_square is not None:
            from_center = self.square_rect(arrow.from_square).center()
            dx = to_center.x() - from_center.x()
            dy = to_center.y() - from_center.y()
            dist = math.hypot(dx, dy)
            if dist > layout.cell_w * 0.45:
                ux = dx / dist
                uy = dy / dist
                start = QPointF(
                    from_center.x() + ux * layout.cell_w * 0.16,
                    from_center.y() + uy * layout.cell_h * 0.16,
                )
                end = QPointF(
                    to_center.x() - ux * layout.cell_w * 0.12,
                    to_center.y() - uy * layout.cell_h * 0.12,
                )
                return (start, end)
            return (from_center, to_center)

        # 打ち駒矢印および始点なし赤矢印（行き先のみ強調: CN-COACH-INV-005）
        if arrow.role is OverlayRole.DANGER:
            start_y = to_rect.top() - layout.cell_h * 0.52
            if start_y >= layout.inner_rect.top() + 4.0:
                start = QPointF(to_center.x(), start_y)
                end = QPointF(to_center.x(), to_center.y() - layout.cell_h * 0.10)
            else:
                start = QPointF(to_center.x(), to_rect.bottom() + layout.cell_h * 0.48)
                end = QPointF(to_center.x(), to_center.y() + layout.cell_h * 0.10)
            return (start, end)

        start_y = to_rect.bottom() + layout.cell_h * 0.52
        if start_y <= layout.inner_rect.bottom() - 4.0:
            start = QPointF(to_center.x(), start_y)
            end = QPointF(to_center.x(), to_center.y() + layout.cell_h * 0.10)
        else:
            start = QPointF(to_center.x(), to_rect.top() - layout.cell_h * 0.48)
            end = QPointF(to_center.x(), to_center.y() - layout.cell_h * 0.10)
        return (start, end)

    def board_rect(self) -> QRectF:
        """現在描画される盤面外枠の矩形を返す."""
        return self._compute_layout().board_rect

    def grid_rect(self) -> QRectF:
        """現在描画される 9×9 盤面グリッドの矩形を返す."""
        return self._compute_layout().grid_rect

    def square_rect(self, square: Square) -> QRectF:
        """指定将棋座標に対応するマスのローカル描画矩形を返す."""
        layout = self._compute_layout()
        row, col = self._square_to_grid(square)
        return QRectF(
            layout.grid_rect.left() + col * layout.cell_w,
            layout.grid_rect.top() + row * layout.cell_h,
            layout.cell_w,
            layout.cell_h,
        )

    def square_center(self, square: Square) -> QPoint:
        """指定将棋座標マスの中心座標（ローカル整数ピクセル）を返す."""
        center = self.square_rect(square).center()
        return QPoint(round(center.x()), round(center.y()))

    def square_at(self, pos: QPoint | QPointF) -> Square | None:
        """ローカル座標から該当マスを逆算して返す（盤外は None）."""
        layout = self._compute_layout()
        px = float(pos.x())
        py = float(pos.y())
        g = layout.grid_rect
        if not (g.left() <= px < g.right() and g.top() <= py < g.bottom()):
            return None
        col = int((px - g.left()) // layout.cell_w)
        row = int((py - g.top()) // layout.cell_h)
        if not (0 <= col < 9 and 0 <= row < 9):
            return None
        return self._grid_to_square(row, col)

    def _display_position(self) -> Position | None:
        """現在描画対象の局面（プレビュー優先）を返す."""
        if self._preview_position is not None:
            return self._preview_position
        if self._snapshot is None:
            return None
        return self._snapshot.position

    def piece_at(self, square: Square) -> Piece | None:
        """指定マスに配置されている現在の駒を返す."""
        pos = self._display_position()
        if pos is None:
            return None
        return pos.board.get(square)

    def is_piece_rotated(self, square: Square) -> bool:
        """指定マスの駒が相手側として 180 度回転描画される場合は True を返す."""
        pos = self._display_position()
        if pos is None:
            return False
        piece = pos.board.get(square)
        if piece is None:
            return False
        bottom_turn = Turn.GOTE if self._effective_flipped() else Turn.SENTE
        return piece.owner is not bottom_turn

    def cell_state(self, square: Square) -> str:
        """指定マスの視覚状態（selected / legal / last_move / normal）を返す."""
        if square == self._selected_square:
            return "selected"
        if square in self._legal_targets:
            return "legal"
        if self._snapshot is not None and self._snapshot.last_move is not None:
            lm = self._snapshot.last_move
            if square == lm.to_square or square == lm.from_square:
                return "last_move"
        return "normal"

    def file_labels(self) -> tuple[str, ...]:
        """上辺に描画する筋座標ラベル列（左から右）を返す."""
        if self._effective_flipped():
            return tuple(str(col + 1) for col in range(9))
        return tuple(str(9 - col) for col in range(9))

    def rank_labels(self) -> tuple[str, ...]:
        """右辺に描画する段座標ラベル列（上から下）を返す."""
        if self._effective_flipped():
            return tuple(_RANK_KANJI[8 - row] for row in range(9))
        return _RANK_KANJI

    def _can_human_act(self) -> bool:
        """人間の手番かつ未終局かつ操作可能であれば True を返す (CN-PLAY-INV-001)."""
        if self._preview_position is not None or self._snapshot is None:
            return False
        if (
            self._snapshot.is_finished
            or self._snapshot.current_participant is not Participant.HUMAN
        ):
            return False
        cs = self._snapshot.coaching_state
        return not (
            cs is not None and (cs.has_pending_blunder or cs.bot_thinking or cs.analyzing_move)
        )

    def update_snapshot(self, snapshot: GameSnapshot) -> None:
        """最新スナップショットに合わせて盤面・向き・ハイライトを即時再描画する."""
        prev = self._snapshot
        prev_can_act = self._can_human_act()
        same_board_state = (
            prev is not None
            and prev.game_id == snapshot.game_id
            and prev.position == snapshot.position
            and prev.last_move == snapshot.last_move
            and prev.human_turn is snapshot.human_turn
            and prev.is_finished == snapshot.is_finished
            and prev.current_participant is snapshot.current_participant
        )
        self._snapshot = snapshot
        self._flipped = snapshot.human_turn is Turn.GOTE
        next_can_act = self._can_human_act()

        if same_board_state and prev_can_act == next_can_act:
            # チャット追加のみの更新では盤上・持ち駒の選択状態を維持する (CN-PLAY-INV-003)
            return

        had_selection = (
            self._selected_square is not None
            or self._selected_drop is not None
            or bool(self._legal_targets)
        )
        self._selected_square = None
        self._selected_drop = None
        self._legal_targets = set()
        if not self._can_human_act():
            self._hover_square = None
            self.setCursor(Qt.CursorShape.ArrowCursor)
        if had_selection:
            self.selection_cleared.emit()
        self.update()

    def select_drop_piece(self, piece_type: PieceType | None) -> None:
        """持ち駒選択に合わせて合法打ち先マスのみをハイライトする (CN-PLAY-002)."""
        if piece_type is None or not self._can_human_act():
            self._selected_drop = None
            self._selected_square = None
            self._legal_targets = set()
            self.update()
            return

        assert self._snapshot is not None
        self._selected_square = None
        self._selected_drop = piece_type
        self._legal_targets = {
            m.to_square for m in self._snapshot.legal_moves if m.drop_piece is piece_type
        }
        self.update()

    def clear_selection(self) -> None:
        """盤上の選択およびハイライトを解除する."""
        self._selected_square = None
        self._selected_drop = None
        self._legal_targets = set()
        self.update()

    def _handle_square_click(self, sq: Square) -> None:
        if self._preview_position is not None:
            # 振り返りプレビュー表示中は純粋な読み取り専用とし入力を受け付けない (CN-COACH-INV-007)
            return
        if not self._can_human_act():
            # 手番外・BOT思考中・保留中・終局後は着手を一切受け付けない (CN-PLAY-INV-001)
            self.invalid_action.emit()
            return
        assert self._snapshot is not None

        # 1. 持ち駒打ちの確定
        if self._selected_drop is not None and sq in self._legal_targets:
            drop_move = Move(to_square=sq, drop_piece=self._selected_drop)
            if drop_move in self._snapshot.legal_moves:
                self.clear_selection()
                self.selection_cleared.emit()
                self.move_requested.emit(drop_move)
                return

        # 2. 盤上駒移動の確定（成り・不成の双方選択可能時はダイアログ確認 CN-PLAY-002）
        if self._selected_square is not None and sq in self._legal_targets:
            matching = [
                m
                for m in self._snapshot.legal_moves
                if m.from_square == self._selected_square and m.to_square == sq
            ]
            if len(matching) == 1:
                chosen = matching[0]
                self.clear_selection()
                self.selection_cleared.emit()
                self.move_requested.emit(chosen)
                return
            if len(matching) == 2:
                expected_game_id = self._snapshot.game_id
                expected_position = self._snapshot.position
                moving_piece = self._snapshot.position.board.get(self._selected_square)
                assert moving_piece is not None
                promoted_kanji = moving_piece.as_promoted().kanji
                promote_choice = self._promotion_chooser(self, moving_piece.kanji, promoted_kanji)
                if promote_choice is None:
                    return
                if (
                    not self._can_human_act()
                    or self._snapshot is None
                    or self._snapshot.game_id != expected_game_id
                    or self._snapshot.position != expected_position
                ):
                    return
                chosen_list = [
                    m
                    for m in matching
                    if m.promote is promote_choice and m in self._snapshot.legal_moves
                ]
                if chosen_list:
                    self.clear_selection()
                    self.selection_cleared.emit()
                    self.move_requested.emit(chosen_list[0])
                return

        # 3. 盤上の自分の駒を選択（合法移動先のみをハイライト CN-PLAY-002）
        piece = self._snapshot.position.board.get(sq)
        if piece is not None and piece.owner is self._snapshot.human_turn:
            if self._selected_square == sq:
                self.clear_selection()
                self.selection_cleared.emit()
                return
            self._selected_drop = None
            self._selected_square = sq
            self._legal_targets = {
                m.to_square for m in self._snapshot.legal_moves if m.from_square == sq
            }
            self.selection_cleared.emit()
            self.piece_selected.emit()
            self.update()
            return

        # 4. 選択中に移動不可マスを押下した場合は不正操作通知を出したうえで選択解除
        if self._selected_square is not None or self._selected_drop is not None:
            self.invalid_action.emit()
        self.clear_selection()
        self.selection_cleared.emit()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        """左クリック座標を将棋マスへ変換し、選択・着手処理を実行する."""
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        sq = self.square_at(event.position())
        if sq is None:
            if self._can_human_act() and (
                self._selected_square is not None or self._selected_drop is not None
            ):
                self.clear_selection()
                self.selection_cleared.emit()
            return
        self._handle_square_click(sq)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        """ホバー中マスの強調とカーソル形状を更新する."""
        if not self._can_human_act():
            if self._hover_square is not None:
                self._hover_square = None
                self.setCursor(Qt.CursorShape.ArrowCursor)
                self.update()
            return

        sq = self.square_at(event.position())
        if sq != self._hover_square:
            self._hover_square = sq
            clickable = False
            if sq is not None and self._snapshot is not None:
                piece = self._snapshot.position.board.get(sq)
                clickable = (sq in self._legal_targets) or (
                    piece is not None and piece.owner is self._snapshot.human_turn
                )
            self.setCursor(
                Qt.CursorShape.PointingHandCursor if clickable else Qt.CursorShape.ArrowCursor
            )
            self.update()

    def leaveEvent(self, event: QEvent) -> None:
        """ポインタ離脱時にホバー状態をクリアする."""
        if self._hover_square is not None:
            self._hover_square = None
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.update()
        super().leaveEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:
        """本榧盤面・格子線・星・段筋座標・ハイライト・五角形駒・合法手ガイドを描画する."""
        if self.width() <= 0 or self.height() <= 0:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        layout = self._compute_layout()
        self._draw_board_surface(painter, layout)
        self._draw_coordinates(painter, layout)
        self._draw_cell_highlights(painter, layout)
        self._draw_coaching_highlights(painter, layout)
        self._draw_grid_and_stars(painter, layout)
        self._draw_pieces(painter, layout)
        self._draw_legal_guides(painter, layout)
        self._draw_coaching_arrows(painter, layout)
        self._draw_review_arrows(painter, layout)
        if self._preview_position is not None:
            self._draw_preview_frame(painter, layout)

    def _draw_board_surface(self, painter: QPainter, layout: _BoardLayout) -> None:
        # 盤面外側の微細な影
        shadow_rect = layout.board_rect.translated(1.5, 2.5)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(token_color("piece-shadow", alpha=45))
        painter.drawRoundedRect(shadow_rect, 7.0, 7.0)

        # 外枠（濃い木目フレーム）
        frame_grad = QLinearGradient(
            layout.board_rect.topLeft(),
            layout.board_rect.bottomRight(),
        )
        frame_grad.setColorAt(0.0, token_color("board-frame-accent"))
        frame_grad.setColorAt(1.0, token_color("board-frame"))
        painter.setBrush(frame_grad)
        painter.setPen(QPen(token_color("board-frame"), 1.0))
        painter.drawRoundedRect(layout.board_rect, 6.0, 6.0)

        # 本榧盤面（温かみのある木肌グラデーション）
        surface_grad = QLinearGradient(
            layout.inner_rect.topLeft(),
            layout.inner_rect.bottomRight(),
        )
        surface_grad.setColorAt(0.0, token_color("board-surface-light"))
        surface_grad.setColorAt(0.5, token_color("board-surface"))
        surface_grad.setColorAt(1.0, token_color("board-surface-dark"))
        painter.setBrush(surface_grad)
        painter.setPen(QPen(token_color("board-frame-accent", alpha=160), 1.0))
        painter.drawRoundedRect(layout.inner_rect, 3.0, 3.0)

        # 微細な木目テクスチャ線（縦方向の本榧柾目風）
        painter.save()
        painter.setClipRect(layout.inner_rect)
        grain_pen = QPen(token_color("board-frame-accent", alpha=18), 1.0)
        painter.setPen(grain_pen)
        step = max(6.0, layout.cell_w * 0.22)
        x = layout.inner_rect.left() + step
        while x < layout.inner_rect.right():
            painter.drawLine(
                QPointF(x, layout.inner_rect.top()),
                QPointF(x, layout.inner_rect.bottom()),
            )
            x += step
        painter.restore()

    def _draw_coordinates(self, painter: QPainter, layout: _BoardLayout) -> None:
        font = QFont("Yu Gothic UI")
        font.setBold(True)
        font.setPixelSize(max(9, round(layout.cell_w * 0.25)))
        painter.setFont(font)
        painter.setPen(token_color("board-coord-text"))

        files = self.file_labels()
        for col, text in enumerate(files):
            rect = QRectF(
                layout.grid_rect.left() + col * layout.cell_w,
                layout.inner_rect.top(),
                layout.cell_w,
                layout.top_margin,
            )
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

        ranks = self.rank_labels()
        for row, text in enumerate(ranks):
            rect = QRectF(
                layout.grid_rect.right(),
                layout.grid_rect.top() + row * layout.cell_h,
                layout.right_margin,
                layout.cell_h,
            )
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

    def opponent_trail_squares(self) -> tuple[Square, ...]:
        """直前手が相手側（BOT または通常対局 AI 相手）の着手のとき全経路軌跡マス列を返す."""
        if (
            self._snapshot is None
            or self._preview_position is not None
            or self._snapshot.last_move is None
        ):
            return ()
        last_mover_turn = self._snapshot.position.turn.opponent
        if last_mover_turn is not self._snapshot.agent_turn:
            return ()
        return compute_move_trail_squares(self._snapshot.last_move)

    def _draw_cell_highlights(self, painter: QPainter, layout: _BoardLayout) -> None:
        if self._snapshot is None or self._preview_position is not None:
            return
        last_move = self._snapshot.last_move
        can_act = self._can_human_act()
        opponent_trail = self.opponent_trail_squares()
        opponent_trail_set = set(opponent_trail)

        for row in range(9):
            for col in range(9):
                sq = self._grid_to_square(row, col)
                rect = QRectF(
                    layout.grid_rect.left() + col * layout.cell_w,
                    layout.grid_rect.top() + row * layout.cell_h,
                    layout.cell_w,
                    layout.cell_h,
                )
                is_hovered = can_act and (sq == self._hover_square)

                # 直前手ハイライト: 相手手（BOT／通常対局 AI）は案1の全経路薄赤、人間手はアンバー系
                if last_move is not None and opponent_trail_set:
                    if sq == last_move.to_square:
                        painter.fillRect(
                            rect,
                            token_color("board-cell-opponent-trail", alpha=76),
                        )
                        inner_to = rect.adjusted(1.5, 1.5, -1.5, -1.5)
                        painter.setBrush(Qt.BrushStyle.NoBrush)
                        painter.setPen(
                            QPen(
                                token_color("board-cell-opponent-trail-border", alpha=215),
                                max(1.8, layout.cell_w * 0.042),
                            )
                        )
                        painter.drawRect(inner_to)
                    elif sq == last_move.from_square:
                        painter.fillRect(
                            rect,
                            token_color("board-cell-opponent-trail", alpha=42),
                        )
                        inner_from = rect.adjusted(1.5, 1.5, -1.5, -1.5)
                        painter.setBrush(Qt.BrushStyle.NoBrush)
                        painter.setPen(
                            QPen(
                                token_color("board-cell-opponent-trail-border", alpha=115),
                                max(1.2, layout.cell_w * 0.028),
                            )
                        )
                        painter.drawRect(inner_from)
                    elif sq in opponent_trail_set:
                        painter.fillRect(
                            rect,
                            token_color("board-cell-opponent-trail", alpha=26),
                        )
                elif last_move is not None:
                    if sq == last_move.to_square:
                        painter.fillRect(
                            rect,
                            token_color(
                                "board-cell-last-move-hover"
                                if is_hovered
                                else "board-cell-last-move",
                                alpha=165,
                            ),
                        )
                    elif sq == last_move.from_square:
                        painter.fillRect(
                            rect,
                            token_color("board-cell-last-move", alpha=95),
                        )

                # 選択中マス強調（選択中 × ホバー分離）
                if sq == self._selected_square:
                    fill_token = (
                        "board-cell-selected-hover" if is_hovered else "board-cell-selected"
                    )
                    painter.fillRect(rect, token_color(fill_token, alpha=175))
                    inner_hi = rect.adjusted(1.5, 1.5, -1.5, -1.5)
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.setPen(
                        QPen(token_color("accent-warning"), max(1.6, layout.cell_w * 0.04))
                    )
                    painter.drawRect(inner_hi)
                elif is_hovered and sq in self._legal_targets:
                    painter.fillRect(rect, token_color("board-cell-legal-hover", alpha=52))
                elif is_hovered:
                    piece = self._snapshot.position.board.get(sq)
                    if piece is not None and piece.owner is self._snapshot.human_turn:
                        painter.fillRect(rect, token_color("board-cell-hover", alpha=115))

    def _draw_grid_and_stars(self, painter: QPainter, layout: _BoardLayout) -> None:
        g = layout.grid_rect
        grid_color = token_color("board-grid-border")

        # 内部格子線
        inner_pen = QPen(grid_color, max(0.9, layout.cell_w * 0.018))
        painter.setPen(inner_pen)
        for i in range(1, 9):
            x = g.left() + i * layout.cell_w
            painter.drawLine(QPointF(x, g.top()), QPointF(x, g.bottom()))
            y = g.top() + i * layout.cell_h
            painter.drawLine(QPointF(g.left(), y), QPointF(g.right(), y))

        # 外周格子枠（やや太め）
        outer_pen = QPen(grid_color, max(1.6, layout.cell_w * 0.032))
        painter.setPen(outer_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(g)

        # 4 箇所の星（黒点）
        star_radius = max(2.2, layout.cell_w * 0.055)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(grid_color)
        for col_idx, row_idx in _STAR_INTERSECTIONS:
            cx = g.left() + col_idx * layout.cell_w
            cy = g.top() + row_idx * layout.cell_h
            painter.drawEllipse(QPointF(cx, cy), star_radius, star_radius)

    def _draw_pieces(self, painter: QPainter, layout: _BoardLayout) -> None:
        pos = self._display_position()
        if pos is None:
            return
        board = pos.board
        bottom_turn = Turn.GOTE if self._effective_flipped() else Turn.SENTE

        for row in range(9):
            for col in range(9):
                sq = self._grid_to_square(row, col)
                piece = board.get(sq)
                if piece is None:
                    continue
                rect = QRectF(
                    layout.grid_rect.left() + col * layout.cell_w,
                    layout.grid_rect.top() + row * layout.cell_h,
                    layout.cell_w,
                    layout.cell_h,
                )
                draw_shogi_piece(
                    painter,
                    rect,
                    piece.kanji,
                    piece_type=piece.piece_type,
                    rotated=(piece.owner is not bottom_turn),
                    promoted=piece.promoted,
                )

    def _draw_legal_guides(self, painter: QPainter, layout: _BoardLayout) -> None:
        if self._snapshot is None or self._preview_position is not None or not self._legal_targets:
            return
        board = self._snapshot.position.board
        can_act = self._can_human_act()

        for sq in self._legal_targets:
            row, col = self._square_to_grid(sq)
            rect = QRectF(
                layout.grid_rect.left() + col * layout.cell_w,
                layout.grid_rect.top() + row * layout.cell_h,
                layout.cell_w,
                layout.cell_h,
            )
            is_hovered = can_act and (sq == self._hover_square)
            guide_token = "board-cell-legal-hover" if is_hovered else "board-cell-legal"
            occupied = board.get(sq) is not None

            if occupied:
                # 相手駒を取れるマスは駒の視認性を保ったままリングで強調
                ring_radius = min(layout.cell_w, layout.cell_h) * 0.43
                ring_pen = QPen(
                    token_color(guide_token, alpha=210 if is_hovered else 175),
                    max(2.2, layout.cell_w * 0.058),
                )
                painter.setPen(ring_pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(rect.center(), ring_radius, ring_radius)
            else:
                # 空き合法マスはやさしいグリーンドットガイド
                outer_r = min(layout.cell_w, layout.cell_h) * 0.21
                inner_r = min(layout.cell_w, layout.cell_h) * 0.14
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(token_color(guide_token, alpha=60))
                painter.drawEllipse(rect.center(), outer_r, outer_r)
                painter.setBrush(token_color(guide_token, alpha=210 if is_hovered else 175))
                painter.drawEllipse(rect.center(), inner_r, inner_r)

    def _draw_coaching_highlights(self, painter: QPainter, layout: _BoardLayout) -> None:
        """コーチング用のマス強調枠（攻め＝青 / 守り＝緑 / 危険＝赤 / チャンス＝琥珀）を描画する."""
        if not self._coaching_highlights or self._preview_position is not None:
            return
        for hl in self._coaching_highlights:
            rect = self.square_rect(hl.square)
            main_tok, soft_tok, _stroke_tok = overlay_role_tokens(hl.role.value)
            fill_alpha = 135 if hl.role is OverlayRole.DANGER else 108
            painter.fillRect(rect, token_color(soft_tok, alpha=fill_alpha))

            inset = max(1.8, layout.cell_w * 0.045)
            frame_rect = rect.adjusted(inset, inset, -inset, -inset)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            # 木肌の上でくっきり際立つ白い縁取り＋セマンティックカラー枠
            halo_pen = QPen(
                token_color("overlay-outline", alpha=175),
                max(3.6, layout.cell_w * 0.095),
            )
            painter.setPen(halo_pen)
            painter.drawRoundedRect(frame_rect, 3.0, 3.0)

            main_pen = QPen(
                token_color(main_tok, alpha=230),
                max(2.2, layout.cell_w * 0.058),
            )
            painter.setPen(main_pen)
            painter.drawRoundedRect(frame_rect, 3.0, 3.0)

    def _draw_coaching_arrows(self, painter: QPainter, layout: _BoardLayout) -> None:
        """コーチング用の候補手矢印（攻め＝青 / 守り＝緑）および赤点線矢印を描画する.

        `CN-COACH-INV-005` 厳守: 赤矢印（`OverlayRole.DANGER`）は行き先と点線矢印のみを
        描画し、固定の原因ラベル文字列は一切描画しない。
        """
        if not self._coaching_arrows or self._preview_position is not None:
            return

        for arrow in self._coaching_arrows:
            start, end = self.arrow_endpoints(arrow)
            dx = end.x() - start.x()
            dy = end.y() - start.y()
            dist = math.hypot(dx, dy)
            if dist < 1.0:
                continue

            ux = dx / dist
            uy = dy / dist
            main_tok, _soft_tok, stroke_tok = overlay_role_tokens(arrow.role.value)
            is_dashed = arrow.dashed or (arrow.role is OverlayRole.DANGER)
            pen_style = Qt.PenStyle.DashLine if is_dashed else Qt.PenStyle.SolidLine

            head_len = max(10.0, min(dist * 0.45, layout.cell_w * 0.32))
            head_half = head_len * 0.58
            shaft_end = QPointF(
                end.x() - ux * (head_len * 0.70),
                end.y() - uy * (head_len * 0.70),
            )

            shaft_w = max(3.4, layout.cell_w * 0.095)
            halo_pen = QPen(
                token_color("overlay-outline", alpha=170),
                shaft_w + 2.4,
                pen_style,
                Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin,
            )
            painter.setPen(halo_pen)
            painter.drawLine(start, shaft_end)

            main_pen = QPen(
                token_color(main_tok, alpha=215),
                shaft_w,
                pen_style,
                Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin,
            )
            painter.setPen(main_pen)
            painter.drawLine(start, shaft_end)

            # 矢頭（半透明＋細縁取りで駒の視認性を維持）
            base_center = QPointF(end.x() - ux * head_len, end.y() - uy * head_len)
            perp_x = -uy
            perp_y = ux
            left_wing = QPointF(
                base_center.x() + perp_x * head_half,
                base_center.y() + perp_y * head_half,
            )
            right_wing = QPointF(
                base_center.x() - perp_x * head_half,
                base_center.y() - perp_y * head_half,
            )
            head_poly = QPolygonF([end, left_wing, right_wing])
            painter.setPen(QPen(token_color("overlay-outline", alpha=190), 1.2))
            painter.setBrush(token_color(main_tok, alpha=228))
            painter.drawPolygon(head_poly)

            # 持ち駒打ち矢印（攻め／守り候補のみ始点へ駒種バッジを表示。危険赤矢印はラベル禁止）
            if (
                arrow.from_square is None
                and arrow.drop_piece is not None
                and arrow.role is not OverlayRole.DANGER
            ):
                badge_r = max(8.5, layout.cell_w * 0.20)
                badge_rect = QRectF(
                    start.x() - badge_r,
                    start.y() - badge_r,
                    badge_r * 2.0,
                    badge_r * 2.0,
                )
                painter.setPen(QPen(token_color("overlay-outline", alpha=220), 1.4))
                painter.setBrush(token_color(stroke_tok, alpha=235))
                painter.drawEllipse(badge_rect)
                badge_font = QFont("Yu Gothic UI")
                badge_font.setBold(True)
                badge_font.setPixelSize(max(9, round(badge_r * 1.15)))
                painter.setFont(badge_font)
                painter.setPen(token_color("text-on-accent"))
                painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, arrow.drop_piece.kanji())

    def review_arrow_endpoints(self, arrow: BoardArrow) -> tuple[QPointF, QPointF]:
        """振り返り比較矢印の描画座標（始点, 終点）を `arrow.role` 非依存で算出する.

        打ち手（`from_square is None`）は `DANGER` / `OFFENSE` に依らず共通の始点方向
        （下辺に空きがあれば下→上、なければ上→下）で算出し、同一打ち手比較時に
        上下逆向きへ分離しないようにする。
        """
        if arrow.from_square is not None:
            return self.arrow_endpoints(arrow)

        layout = self._compute_layout()
        to_rect = self.square_rect(arrow.to_square)
        to_center = to_rect.center()
        start_y = to_rect.bottom() + layout.cell_h * 0.52
        if start_y <= layout.inner_rect.bottom() - 4.0:
            start = QPointF(to_center.x(), start_y)
            end = QPointF(to_center.x(), to_center.y() + layout.cell_h * 0.10)
        else:
            start = QPointF(to_center.x(), to_rect.top() - layout.cell_h * 0.48)
            end = QPointF(to_center.x(), to_center.y() - layout.cell_h * 0.10)
        return (start, end)

    def _draw_single_arrow(
        self,
        painter: QPainter,
        layout: _BoardLayout,
        arrow: BoardArrow,
        *,
        main_token: str,
        stroke_token: str,
        dashed: bool,
        show_drop_badge: bool,
        perp_offset: float = 0.0,
        endpoints: tuple[QPointF, QPointF] | None = None,
    ) -> None:
        """セマンティックトークンを用いて単一矢印（縁取り＋軸＋矢頭＋任意駒バッジ）を描画する."""
        start, end = endpoints if endpoints is not None else self.arrow_endpoints(arrow)
        dx = end.x() - start.x()
        dy = end.y() - start.y()
        dist = math.hypot(dx, dy)
        if dist < 1.0:
            return

        ux = dx / dist
        uy = dy / dist
        if perp_offset != 0.0:
            ox = -uy * perp_offset
            oy = ux * perp_offset
            start = QPointF(start.x() + ox, start.y() + oy)
            end = QPointF(end.x() + ox, end.y() + oy)

        pen_style = Qt.PenStyle.DashLine if dashed else Qt.PenStyle.SolidLine
        head_len = max(10.0, min(dist * 0.45, layout.cell_w * 0.32))
        head_half = head_len * 0.58
        shaft_end = QPointF(
            end.x() - ux * (head_len * 0.70),
            end.y() - uy * (head_len * 0.70),
        )

        shaft_w = max(3.4, layout.cell_w * 0.095)
        halo_pen = QPen(
            token_color("overlay-outline", alpha=170),
            shaft_w + 2.4,
            pen_style,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )
        painter.setPen(halo_pen)
        painter.drawLine(start, shaft_end)

        main_pen = QPen(
            token_color(main_token, alpha=215),
            shaft_w,
            pen_style,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )
        painter.setPen(main_pen)
        painter.drawLine(start, shaft_end)

        base_center = QPointF(end.x() - ux * head_len, end.y() - uy * head_len)
        perp_x = -uy
        perp_y = ux
        left_wing = QPointF(
            base_center.x() + perp_x * head_half,
            base_center.y() + perp_y * head_half,
        )
        right_wing = QPointF(
            base_center.x() - perp_x * head_half,
            base_center.y() - perp_y * head_half,
        )
        head_poly = QPolygonF([end, left_wing, right_wing])
        painter.setPen(QPen(token_color("overlay-outline", alpha=190), 1.2))
        painter.setBrush(token_color(main_token, alpha=228))
        painter.drawPolygon(head_poly)

        if show_drop_badge and arrow.from_square is None and arrow.drop_piece is not None:
            badge_r = max(8.5, layout.cell_w * 0.20)
            badge_rect = QRectF(
                start.x() - badge_r,
                start.y() - badge_r,
                badge_r * 2.0,
                badge_r * 2.0,
            )
            painter.setPen(QPen(token_color("overlay-outline", alpha=220), 1.4))
            painter.setBrush(token_color(stroke_token, alpha=235))
            painter.drawEllipse(badge_rect)
            badge_font = QFont("Yu Gothic UI")
            badge_font.setBold(True)
            badge_font.setPixelSize(max(9, round(badge_r * 1.15)))
            painter.setFont(badge_font)
            painter.setPen(token_color("text-on-accent"))
            painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, arrow.drop_piece.kanji())

    def _draw_review_arrows(self, painter: QPainter, layout: _BoardLayout) -> None:
        """読み取り専用振り返り表示で実戦手（赤点線）とおすすめ手（青実線）を比較描画する."""
        if self._preview_position is None or not self._review_arrows_visible:
            return
        actual = self._review_actual_arrow
        best = self._review_recommended_arrow
        if actual is None and best is None:
            return

        same_trajectory = (
            actual is not None
            and best is not None
            and actual.from_square == best.from_square
            and actual.to_square == best.to_square
            and actual.drop_piece == best.drop_piece
        )
        offset = max(4.0, layout.cell_w * 0.09) if same_trajectory else 0.0

        # おすすめ手（青実線）と実戦手（赤点線）を同時描画（一致時は軽く平行シフト）
        # 打ち手時は `review_arrow_endpoints()` で共通方向を用い、同一手時はバッジ重複を避ける
        if best is not None:
            self._draw_single_arrow(
                painter,
                layout,
                best,
                main_token="review-best-arrow",
                stroke_token="review-best-text",
                dashed=False,
                show_drop_badge=True,
                perp_offset=-offset,
                endpoints=self.review_arrow_endpoints(best),
            )
        if actual is not None:
            self._draw_single_arrow(
                painter,
                layout,
                actual,
                main_token="review-actual-arrow",
                stroke_token="review-actual-text",
                dashed=True,
                show_drop_badge=(not same_trajectory),
                perp_offset=offset,
                endpoints=self.review_arrow_endpoints(actual),
            )

    def _draw_preview_frame(self, painter: QPainter, layout: _BoardLayout) -> None:
        """振り返りプレビュー表示中であることを盤面外枠の控えめな縁取りで示す."""
        frame_pen = QPen(
            token_color("overlay-preview-border", alpha=210),
            max(2.5, layout.rim_w * 0.45),
        )
        painter.setPen(frame_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(layout.board_rect.adjusted(1.0, 1.0, -1.0, -1.0), 6.0, 6.0)
