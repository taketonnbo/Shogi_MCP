"""9×9 将棋盤ウィジェット（合法手ガイド・成り選択・手番ガード）.

対応原典: CN-PLAY-001, CN-PLAY-002, CN-PLAY-INV-001
"""

from __future__ import annotations

from collections.abc import Callable
from functools import partial

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QGridLayout, QLabel, QPushButton, QWidget

from shogi_mcp.application import GameSnapshot
from shogi_mcp.domain import Move, Participant, Piece, PieceType, Square, Turn
from shogi_mcp.gui.promotion_dialog import PromotionDialog

PromotionChooser = Callable[[QWidget | None, str, str], bool | None]

_RANK_KANJI: tuple[str, ...] = ("一", "二", "三", "四", "五", "六", "七", "八", "九")


class ShogiBoardWidget(QFrame):
    """9×9 将棋盤を表示し、人間の合法手選択・成り確認・着手要求を担うウィジェット."""

    move_requested = Signal(object)
    selection_cleared = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        promotion_chooser: PromotionChooser | None = None,
    ) -> None:
        super().__init__(parent)
        self.setProperty("panelRole", "boardFrame")
        self._promotion_chooser: PromotionChooser = promotion_chooser or PromotionDialog.ask
        self._snapshot: GameSnapshot | None = None
        self._flipped = False
        self._selected_square: Square | None = None
        self._selected_drop: PieceType | None = None
        self._legal_targets: set[Square] = set()

        grid = QGridLayout(self)
        grid.setContentsMargins(10, 8, 10, 10)
        grid.setSpacing(2)

        self._file_labels: list[QLabel] = []
        for col in range(9):
            lbl = QLabel(str(9 - col), self)
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setProperty("labelRole", "coord")
            grid.addWidget(lbl, 0, col)
            self._file_labels.append(lbl)

        self._rank_labels: list[QLabel] = []
        self._grid_buttons: list[list[QPushButton]] = []
        for row in range(9):
            row_btns: list[QPushButton] = []
            for col in range(9):
                btn = QPushButton("", self)
                btn.setFixedSize(52, 52)
                btn.setProperty("btnRole", "boardCell")
                btn.setProperty("cellState", "normal")
                btn.setProperty("pieceOwner", "none")
                btn.setProperty("promoted", "false")
                btn.clicked.connect(partial(self._on_grid_clicked, row, col))
                grid.addWidget(btn, row + 1, col)
                row_btns.append(btn)
            self._grid_buttons.append(row_btns)

            r_lbl = QLabel(_RANK_KANJI[row], self)
            r_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            r_lbl.setProperty("labelRole", "coord")
            r_lbl.setFixedWidth(20)
            grid.addWidget(r_lbl, row + 1, 9)
            self._rank_labels.append(r_lbl)

    def _grid_to_square(self, row: int, col: int) -> Square:
        if self._flipped:
            return Square(file=col + 1, rank=9 - row)
        return Square(file=9 - col, rank=row + 1)

    def _square_to_grid(self, square: Square) -> tuple[int, int]:
        if self._flipped:
            return (9 - square.rank, square.file - 1)
        return (square.rank - 1, 9 - square.file)

    def button_at(self, square: Square) -> QPushButton:
        """指定将棋座標に対応する盤面マスボタンを返す."""
        row, col = self._square_to_grid(square)
        return self._grid_buttons[row][col]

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
        if had_selection:
            self.selection_cleared.emit()
        self._refresh_coords()
        self._render_cells()

    def select_drop_piece(self, piece_type: PieceType | None) -> None:
        """持ち駒選択に合わせて合法打ち先マスのみをハイライトする (CN-PLAY-002)."""
        if piece_type is None or not self._can_human_act():
            self._selected_drop = None
            self._selected_square = None
            self._legal_targets = set()
            self._render_cells()
            return

        assert self._snapshot is not None
        self._selected_square = None
        self._selected_drop = piece_type
        self._legal_targets = {
            m.to_square for m in self._snapshot.legal_moves if m.drop_piece is piece_type
        }
        self._render_cells()

    def clear_selection(self) -> None:
        """盤上の選択およびハイライトを解除する."""
        self._selected_square = None
        self._selected_drop = None
        self._legal_targets = set()
        self._render_cells()

    def _refresh_coords(self) -> None:
        for col in range(9):
            file_num = col + 1 if self._flipped else 9 - col
            self._file_labels[col].setText(str(file_num))
        for row in range(9):
            rank_idx = 8 - row if self._flipped else row
            self._rank_labels[row].setText(_RANK_KANJI[rank_idx])

    def _format_piece_text(self, piece: Piece) -> str:
        assert self._snapshot is not None
        is_bottom_side = piece.owner is self._snapshot.human_turn
        return piece.kanji if is_bottom_side else f"▾{piece.kanji}"

    def _render_cells(self) -> None:
        if self._snapshot is None:
            return
        board = self._snapshot.position.board
        last_move = self._snapshot.last_move
        last_squares: set[Square] = set()
        if last_move is not None:
            last_squares.add(last_move.to_square)
            if last_move.from_square is not None:
                last_squares.add(last_move.from_square)

        for row in range(9):
            for col in range(9):
                sq = self._grid_to_square(row, col)
                btn = self._grid_buttons[row][col]
                piece = board.get(sq)

                if piece is None:
                    btn.setText("")
                    btn.setProperty("pieceOwner", "none")
                    btn.setProperty("promoted", "false")
                else:
                    btn.setText(self._format_piece_text(piece))
                    btn.setProperty("pieceOwner", piece.owner.value)
                    btn.setProperty("promoted", "true" if piece.promoted else "false")

                if sq == self._selected_square:
                    cell_state = "selected"
                elif sq in self._legal_targets:
                    cell_state = "legal"
                elif sq in last_squares:
                    cell_state = "last_move"
                else:
                    cell_state = "normal"

                btn.setProperty("cellState", cell_state)
                btn.style().unpolish(btn)
                btn.style().polish(btn)

    def _on_grid_clicked(self, row: int, col: int) -> None:
        if not self._can_human_act():
            # エージェント応答待ち中・終局後は盤面操作による着手を一切受け付けない (CN-PLAY-INV-001)
            return
        assert self._snapshot is not None
        sq = self._grid_to_square(row, col)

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
            self._render_cells()
            return

        # 4. それ以外のマスをクリックした場合は選択解除
        self.clear_selection()
        self.selection_cleared.emit()
