"""対話チャットパネルウィジェット (CN-PLAY-004, CN-PLAY-INV-003)."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from shogi_mcp.domain import ChatMessage, Participant


class ChatPanel(QFrame):
    """人間と AI エージェントの対話履歴を時系列表示し、メッセージ送信を受け付けるパネル.

    対局中・応答待ち中・終局後のいつでもメッセージ入力・送信が可能であり、
    対局の盤面・手番・結果には一切干渉しない (CN-PLAY-004, CN-PLAY-INV-003)。
    """

    message_submitted = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("panelRole", "card")
        self._messages: list[ChatMessage] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        title = QLabel("対話チャット", self)
        title.setProperty("labelRole", "sectionTitle")
        root.addWidget(title)

        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)

        self._list_container = QWidget(self._scroll)
        self._list_layout = QVBoxLayout(self._list_container)
        self._list_layout.setContentsMargins(2, 2, 2, 2)
        self._list_layout.setSpacing(6)
        self._list_layout.addStretch(1)
        self._scroll.setWidget(self._list_container)
        root.addWidget(self._scroll, 1)

        self._empty_label = QLabel("まだ対話メッセージはありません。", self._list_container)
        self._empty_label.setProperty("labelRole", "muted")
        self._list_layout.insertWidget(0, self._empty_label)

        input_row = QHBoxLayout()
        input_row.setSpacing(6)
        self.input_edit = QLineEdit(self)
        self.input_edit.setPlaceholderText("エージェントへメッセージを入力...")
        self.input_edit.returnPressed.connect(self._on_submit)
        input_row.addWidget(self.input_edit, 1)

        self.send_button = QPushButton("送信", self)
        self.send_button.setProperty("btnRole", "primary")
        self.send_button.clicked.connect(self._on_submit)
        input_row.addWidget(self.send_button)

        root.addLayout(input_row)

    @property
    def messages(self) -> tuple[ChatMessage, ...]:
        """現在表示中の対話メッセージ一覧を返す."""
        return tuple(self._messages)

    def set_messages(self, messages: tuple[ChatMessage, ...]) -> None:
        """対話履歴全体を指定一覧へ同期する（プレフィックス一致時は末尾差分のみ追記）."""
        current = tuple(self._messages)
        if current == messages:
            return
        if len(messages) > len(current) and messages[: len(current)] == current:
            for msg in messages[len(current) :]:
                self.append_message(msg)
            return
        self._clear_cards()
        self._messages = []
        for msg in messages:
            self.append_message(msg)
        self._empty_label.setVisible(len(self._messages) == 0)

    def append_message(self, message: ChatMessage) -> None:
        """1 件の対話メッセージを末尾へ追記して最下部へスクロールする."""
        self._messages.append(message)
        self._empty_label.setVisible(False)

        card = QFrame(self._list_container)
        role = "human" if message.sender is Participant.HUMAN else "agent"
        card.setProperty("chatRole", role)

        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(8, 6, 8, 6)
        card_layout.setSpacing(2)

        local_ts = message.timestamp.astimezone().strftime("%H:%M:%S")
        sender_name = "あなた" if message.sender is Participant.HUMAN else "AI エージェント"
        header = QLabel(f"{sender_name}  {local_ts}", card)
        header.setProperty("labelRole", "muted")
        card_layout.addWidget(header)

        body = QLabel(message.text, card)
        body.setWordWrap(True)
        body.setTextFormat(Qt.TextFormat.PlainText)
        body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        card_layout.addWidget(body)

        # 末尾 stretch の直前へ挿入
        insert_idx = max(0, self._list_layout.count() - 1)
        self._list_layout.insertWidget(insert_idx, card)
        QTimer.singleShot(0, self._scroll_to_bottom)

    def _scroll_to_bottom(self) -> None:
        scrollbar = self._scroll.verticalScrollBar()
        if scrollbar is not None:
            scrollbar.setValue(scrollbar.maximum())

    def _clear_cards(self) -> None:
        # _empty_label と末尾 stretch 以外のカードウィジェットを破棄
        for idx in range(self._list_layout.count() - 1, -1, -1):
            item = self._list_layout.itemAt(idx)
            if item is None:
                continue
            widget = item.widget()
            if widget is not None and widget is not self._empty_label:
                self._list_layout.removeWidget(widget)
                widget.deleteLater()

    def _on_submit(self) -> None:
        text = self.input_edit.text().strip()
        if not text:
            return
        self.input_edit.clear()
        self.message_submitted.emit(text)
