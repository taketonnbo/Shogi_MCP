"""QPainter ベース 9×9 レスポンシブ将棋盤ウィジェット（合法手ガイド・成り選択・手番ガード）.

対応原典: CN-PLAY-001, CN-PLAY-002, CN-PLAY-INV-001
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QFont,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
)
from PySide6.QtWidgets import QFrame, QSizePolicy, QWidget

from shogi_mcp.application import GameSnapshot
from shogi_mcp.domain import Move, Participant, Piece, PieceType, Square, Turn
from shogi_mcp.gui.piece_renderer import draw_shogi_piece
from shogi_mcp.gui.promotion_dialog import PromotionDialog
from shogi_mcp.gui.theme import token_color

PromotionChooser = Callable[[QWidget | None, str, str], bool | None]

_RANK_KANJI: tuple[str, ...] = ("一", "二", "三", "四", "五", "六", "七", "八", "九")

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

    def _grid_to_square(self, row: int, col: int) -> Square:
        if self._flipped:
            return Square(file=col + 1, rank=9 - row)
        return Square(file=9 - col, rank=row + 1)

    def _square_to_grid(self, square: Square) -> tuple[int, int]:
        if self._flipped:
            return (9 - square.rank, square.file - 1)
        return (square.rank - 1, 9 - square.file)

    @property
    def is_flipped(self) -> bool:
        """後手視点へ反転描画中であれば True を返す."""
        return self._flipped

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

    def piece_at(self, square: Square) -> Piece | None:
        """指定マスに配置されている現在の駒を返す."""
        if self._snapshot is None:
            return None
        return self._snapshot.position.board.get(square)

    def is_piece_rotated(self, square: Square) -> bool:
        """指定マスの駒が相手側として 180 度回転描画される場合は True を返す."""
        if self._snapshot is None:
            return False
        piece = self._snapshot.position.board.get(square)
        if piece is None:
            return False
        return piece.owner is not self._snapshot.human_turn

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
        if self._flipped:
            return tuple(str(col + 1) for col in range(9))
        return tuple(str(9 - col) for col in range(9))

    def rank_labels(self) -> tuple[str, ...]:
        """右辺に描画する段座標ラベル列（上から下）を返す."""
        if self._flipped:
            return tuple(_RANK_KANJI[8 - row] for row in range(9))
        return _RANK_KANJI

    def _can_human_act(self) -> bool:
        """現在人間の手番かつ未終局であれば True を返す (CN-PLAY-INV-001)."""
        return (
            self._snapshot is not None
            and (not self._snapshot.is_finished)
            and (self._snapshot.current_participant is Participant.HUMAN)
        )

    def update_snapshot(self, snapshot: GameSnapshot) -> None:
        """最新スナップショットに合わせて盤面・向き・ハイライトを即時再描画する."""
        prev = self._snapshot
        same_board_state = (
            prev is not None
            and prev.game_id == snapshot.game_id
            and prev.position == snapshot.position
            and prev.human_turn is snapshot.human_turn
            and prev.is_finished == snapshot.is_finished
            and prev.current_participant is snapshot.current_participant
        )
        self._snapshot = snapshot
        self._flipped = snapshot.human_turn is Turn.GOTE

        if same_board_state:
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
        if not self._can_human_act():
            # エージェント応答待ち中・終局後は盤面操作による着手を一切受け付けない (CN-PLAY-INV-001)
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
        self._draw_grid_and_stars(painter, layout)
        self._draw_pieces(painter, layout)
        self._draw_legal_guides(painter, layout)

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

    def _draw_cell_highlights(self, painter: QPainter, layout: _BoardLayout) -> None:
        if self._snapshot is None:
            return
        last_move = self._snapshot.last_move
        can_act = self._can_human_act()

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

                # 直前手ハイライト（温かみのあるアンバー系）
                if last_move is not None:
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
        if self._snapshot is None:
            return
        board = self._snapshot.position.board
        human_turn = self._snapshot.human_turn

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
                    rotated=(piece.owner is not human_turn),
                    promoted=piece.promoted,
                )

    def _draw_legal_guides(self, painter: QPainter, layout: _BoardLayout) -> None:
        if self._snapshot is None or not self._legal_targets:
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
