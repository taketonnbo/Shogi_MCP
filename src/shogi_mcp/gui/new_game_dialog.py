"""新規対局の先手・後手選択ダイアログ (CN-PLAY-005)."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from shogi_mcp.domain import Turn


class NewGameDialog(QDialog):
    """新規対局開始時に人間の先手／後手を選択するモーダルダイアログ."""

    def __init__(
        self,
        *,
        default_turn: Turn = Turn.SENTE,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("新規対局の開始")
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        desc = QLabel("あなたの担当手番を選択してください。", self)
        layout.addWidget(desc)

        self.sente_radio = QRadioButton("先手（あなたが初手を指す）", self)
        self.gote_radio = QRadioButton("後手（AI エージェントが初手を指す）", self)
        if default_turn is Turn.GOTE:
            self.gote_radio.setChecked(True)
        else:
            self.sente_radio.setChecked(True)

        layout.addWidget(self.sente_radio)
        layout.addWidget(self.gote_radio)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.start_button = QPushButton("対局開始", self)
        self.start_button.setProperty("btnRole", "primary")
        self.start_button.clicked.connect(self.accept)

        self.cancel_button = QPushButton("キャンセル", self)
        self.cancel_button.setProperty("btnRole", "secondary")
        self.cancel_button.clicked.connect(self.reject)

        btn_row.addWidget(self.start_button)
        btn_row.addWidget(self.cancel_button)
        layout.addLayout(btn_row)

    @property
    def selected_human_turn(self) -> Turn:
        """選択されている人間の担当手番を返す."""
        return Turn.GOTE if self.gote_radio.isChecked() else Turn.SENTE

    @classmethod
    def ask(cls, parent: QWidget | None, *, default_turn: Turn = Turn.SENTE) -> Turn | None:
        """ダイアログを表示し、開始確定時は選択手番・キャンセル時は None を返す."""
        dialog = cls(default_turn=default_turn, parent=parent)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            return dialog.selected_human_turn
        return None
