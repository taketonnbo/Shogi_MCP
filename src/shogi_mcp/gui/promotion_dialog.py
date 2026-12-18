"""成り・不成の選択ダイアログ (CN-PLAY-002)."""

from __future__ import annotations

from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget


class PromotionDialog(QDialog):
    """成り・不成の双方を選択可能な移動で着手確定前に利用者へ確認するダイアログ."""

    def __init__(
        self,
        piece_kanji: str,
        promoted_kanji: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("成り選択")
        self.setModal(True)
        self._choice: bool | None = None

        layout = QVBoxLayout(self)
        label = QLabel(f"「{piece_kanji}」を「{promoted_kanji}」に成りますか？", self)
        layout.addWidget(label)

        btn_row = QHBoxLayout()
        self.promote_button = QPushButton(f"成る（{promoted_kanji}）", self)
        self.promote_button.setProperty("btnRole", "primary")
        self.promote_button.clicked.connect(self._select_promote)

        self.keep_button = QPushButton(f"成らない（{piece_kanji}）", self)
        self.keep_button.setProperty("btnRole", "secondary")
        self.keep_button.clicked.connect(self._select_keep)

        self.cancel_button = QPushButton("キャンセル", self)
        self.cancel_button.setProperty("btnRole", "secondary")
        self.cancel_button.clicked.connect(self.reject)

        btn_row.addWidget(self.promote_button)
        btn_row.addWidget(self.keep_button)
        btn_row.addWidget(self.cancel_button)
        layout.addLayout(btn_row)

    @property
    def choice(self) -> bool | None:
        """選択結果（True=成り、False=不成、None=キャンセル）を返す."""
        return self._choice

    def _select_promote(self) -> None:
        self._choice = True
        self.accept()

    def _select_keep(self) -> None:
        self._choice = False
        self.accept()

    @classmethod
    def ask(
        cls,
        parent: QWidget | None,
        piece_kanji: str,
        promoted_kanji: str,
    ) -> bool | None:
        """ダイアログをモーダル表示して成り選択結果（True / False / None）を返す."""
        dialog = cls(piece_kanji, promoted_kanji, parent=parent)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            return dialog.choice
        return None
