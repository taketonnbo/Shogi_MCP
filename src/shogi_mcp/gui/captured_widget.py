"""持ち駒表示・選択ウィジェット (CN-PLAY-001, CN-PLAY-002, CN-PLAY-INV-001)."""

from __future__ import annotations

from functools import partial

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QWidget

from shogi_mcp.domain import HAND_PIECE_ORDER, CapturedPieces, PieceType, Turn


class CapturedPiecesWidget(QFrame):
    """片方の参加者の持ち駒を表示し、人間の手番中のみ打ち駒選択を受け付けるウィジェット."""

    piece_selected = Signal(object)

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("panelRole", "card")
        self._interactive = False
        self._selected_piece: PieceType | None = None
        self._captured = CapturedPieces.empty()
        self._buttons: dict[PieceType, QPushButton] = {}

        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(6)

        self._title_label = QLabel(title, self)
        self._title_label.setProperty("labelRole", "sectionTitle")
        layout.addWidget(self._title_label)

        self._empty_label = QLabel("なし", self)
        self._empty_label.setProperty("labelRole", "muted")
        layout.addWidget(self._empty_label)

        for pt in HAND_PIECE_ORDER:
            btn = QPushButton("", self)
            btn.setProperty("btnRole", "handPiece")
            btn.setProperty("selected", "false")
            btn.setVisible(False)
            btn.clicked.connect(partial(self._on_piece_clicked, pt))
            layout.addWidget(btn)
            self._buttons[pt] = btn

        layout.addStretch(1)

    @property
    def selected_piece(self) -> PieceType | None:
        """現在選択中の持ち駒種を返す."""
        return self._selected_piece

    def set_title(self, title: str) -> None:
        """持ち駒パネルの見出しを更新する."""
        self._title_label.setText(title)

    def update_captured(
        self,
        captured: CapturedPieces,
        *,
        owner: Turn,
        interactive: bool,
    ) -> None:
        """持ち駒表示と操作可否を更新する."""
        _ = owner
        self._captured = captured
        self._interactive = interactive
        if not interactive or (
            self._selected_piece is not None and captured.count(self._selected_piece) <= 0
        ):
            self._selected_piece = None

        self._empty_label.setVisible(captured.is_empty())
        for pt, btn in self._buttons.items():
            cnt = captured.count(pt)
            if cnt > 0:
                btn.setText(f"{pt.kanji()} ×{cnt}" if cnt > 1 else pt.kanji())
                btn.setVisible(True)
                btn.setEnabled(interactive)
                self._apply_selected_style(btn, self._selected_piece is pt)
            else:
                btn.setVisible(False)
                btn.setEnabled(False)
                self._apply_selected_style(btn, False)

    def clear_selection(self) -> None:
        """持ち駒の選択状態を解除する."""
        if self._selected_piece is None:
            return
        self._selected_piece = None
        for btn in self._buttons.values():
            self._apply_selected_style(btn, False)

    def button_for(self, piece_type: PieceType) -> QPushButton:
        """指定駒種のボタンを返す."""
        return self._buttons[piece_type]

    def _on_piece_clicked(self, piece_type: PieceType) -> None:
        if not self._interactive or self._captured.count(piece_type) <= 0:
            return
        if self._selected_piece is piece_type:
            self._selected_piece = None
        else:
            self._selected_piece = piece_type
        for pt, btn in self._buttons.items():
            self._apply_selected_style(btn, self._selected_piece is pt)
        self.piece_selected.emit(self._selected_piece)

    @staticmethod
    def _apply_selected_style(button: QPushButton, is_selected: bool) -> None:
        button.setProperty("selected", "true" if is_selected else "false")
        button.style().unpolish(button)
        button.style().polish(button)
