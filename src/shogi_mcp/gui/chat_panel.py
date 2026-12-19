"""吹き出し形式の対話チャットパネルウィジェット (CN-PLAY-004, CN-PLAY-007, CN-PLAY-INV-003)."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from shogi_mcp.domain import ChatMessage, Participant
from shogi_mcp.gui.mcp_status_widget import McpConnectionInfo


class ChatBubbleCard(QFrame):
    """1 件の対話メッセージを吹き出しカードとして描画するウィジェット."""

    def __init__(self, message: ChatMessage, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._message = message
        self._role = "human" if message.sender is Participant.HUMAN else "agent"
        self.setProperty("bubbleRole", self._role)
        self.setProperty("chatRole", self._role)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 9)
        layout.setSpacing(4)

        header_row = QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 0)
        header_row.setSpacing(6)

        sender_name = "あなた" if message.sender is Participant.HUMAN else "AI エージェント"
        self.sender_label = QLabel(sender_name, self)
        self.sender_label.setProperty(
            "labelRole",
            "bubbleSenderHuman" if message.sender is Participant.HUMAN else "bubbleSenderAgent",
        )
        header_row.addWidget(self.sender_label)

        self.move_tag_label: QLabel | None = None
        if message.move_usi:
            tag = QLabel(f"指し手: {message.move_usi}", self)
            tag.setProperty("badgeRole", "moveTag")
            header_row.addWidget(tag)
            self.move_tag_label = tag

        header_row.addStretch(1)

        local_ts = message.timestamp.astimezone().strftime("%H:%M:%S")
        self.time_label = QLabel(local_ts, self)
        self.time_label.setProperty("labelRole", "bubbleTime")
        header_row.addWidget(self.time_label)
        layout.addLayout(header_row)

        self.body_label = QLabel(message.text, self)
        self.body_label.setProperty("labelRole", "bubbleBody")
        self.body_label.setWordWrap(True)
        self.body_label.setTextFormat(Qt.TextFormat.PlainText)
        self.body_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.body_label)

    @property
    def message(self) -> ChatMessage:
        """このバブルが表す対話メッセージを返す."""
        return self._message

    @property
    def bubble_role(self) -> str:
        """吹き出しロール（'human' / 'agent'）を返す."""
        return self._role


class ChatPanel(QFrame):
    """人間と AI エージェントの対話履歴を吹き出し形式で表示し、送信を受け付けるパネル.

    - ユーザー発言は右寄せのアクセントバブル、AI 発言は左寄せの和紙／白系バブルで表示する。
    - AI エージェント未接続時（`running=True, agent_connected=False`）のみ上部にガイドバーを
      表示し、接続された瞬間に自動非表示にする。
    - 対局中・応答待ち中・終局後のいつでも入力・送信可能であり、
      盤面・手番・結果には一切干渉しない (CN-PLAY-004, CN-PLAY-INV-003)。
    """

    message_submitted = Signal(str)
    open_mcp_settings_requested = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        mcp_info: McpConnectionInfo | None = None,
    ) -> None:
        super().__init__(parent)
        self.setProperty("panelRole", "chatPanel")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._messages: list[ChatMessage] = []
        self._bubbles: list[ChatBubbleCard] = []
        self._bubble_rows: list[QWidget] = []
        self._mcp_info: McpConnectionInfo | None = None
        self._pending_scroll_to_bottom = False

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        header_row = QHBoxLayout()
        header_row.setContentsMargins(2, 0, 2, 0)
        self.title_label = QLabel("対話チャット", self)
        self.title_label.setProperty("labelRole", "sectionTitle")
        header_row.addWidget(self.title_label)
        header_row.addStretch(1)
        root.addLayout(header_row)

        # AI エージェント未接続時（running=True, agent_connected=False）のみ表示する案内バー
        self.disconnected_guide_bar = QFrame(self)
        self.disconnected_guide_bar.setProperty("panelRole", "chatGuideBar")
        guide_layout = QHBoxLayout(self.disconnected_guide_bar)
        guide_layout.setContentsMargins(10, 7, 10, 7)
        guide_layout.setSpacing(8)

        self.guide_label = QLabel(
            "AI エージェントが未接続です。接続すると自動で対局に応答します",
            self.disconnected_guide_bar,
        )
        self.guide_label.setProperty("statusSubtextRole", "waiting")
        self.guide_label.setWordWrap(True)
        guide_layout.addWidget(self.guide_label, 1)

        self.guide_settings_button = QPushButton("接続設定", self.disconnected_guide_bar)
        self.guide_settings_button.setProperty("btnRole", "guideAction")
        self.guide_settings_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.guide_settings_button.clicked.connect(self.open_mcp_settings_requested.emit)
        guide_layout.addWidget(self.guide_settings_button, 0, Qt.AlignmentFlag.AlignVCenter)

        self.disconnected_guide_bar.setVisible(False)
        root.addWidget(self.disconnected_guide_bar)

        # スクロール可能な吹き出しメッセージ一覧
        self._scroll = QScrollArea(self)
        self._scroll.setProperty("scrollRole", "chatList")
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.viewport().installEventFilter(self)
        scrollbar = self._scroll.verticalScrollBar()
        scrollbar.rangeChanged.connect(self._on_scroll_range_changed)
        scrollbar.actionTriggered.connect(self._on_user_scroll_action)

        self._list_container = QWidget(self._scroll)
        self._list_layout = QVBoxLayout(self._list_container)
        self._list_layout.setContentsMargins(4, 4, 4, 4)
        self._list_layout.setSpacing(10)
        self._list_layout.addStretch(1)
        self._scroll.setWidget(self._list_container)
        root.addWidget(self._scroll, 1)

        self._empty_label = QLabel(
            "まだ対話メッセージはありません。感想や挨拶を送ってみましょう。",
            self._list_container,
        )
        self._empty_label.setProperty("labelRole", "muted")
        self._empty_label.setWordWrap(True)
        self._empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._list_layout.insertWidget(0, self._empty_label)

        # 下部モダン入力バー＋送信ボタン
        input_row = QHBoxLayout()
        input_row.setContentsMargins(0, 2, 0, 0)
        input_row.setSpacing(8)
        self.input_edit = QLineEdit(self)
        self.input_edit.setProperty("inputRole", "chatInput")
        self.input_edit.setPlaceholderText("AI エージェントへメッセージを入力...")
        self.input_edit.returnPressed.connect(self._on_submit)
        input_row.addWidget(self.input_edit, 1)

        self.send_button = QPushButton("送信", self)
        self.send_button.setProperty("btnRole", "chatSend")
        self.send_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.send_button.clicked.connect(self._on_submit)
        input_row.addWidget(self.send_button)

        root.addLayout(input_row)

        self.update_mcp_connection_info(mcp_info)

    @property
    def messages(self) -> tuple[ChatMessage, ...]:
        """現在表示中の対話メッセージ一覧を返す."""
        return tuple(self._messages)

    @property
    def bubbles(self) -> tuple[ChatBubbleCard, ...]:
        """現在表示中の吹き出しカードウィジェット一覧を返す."""
        return tuple(self._bubbles)

    @property
    def bubble_rows(self) -> tuple[QWidget, ...]:
        """各吹き出しを左右寄せする行コンテナ一覧を返す."""
        return tuple(self._bubble_rows)

    def update_mcp_connection_info(self, info: McpConnectionInfo | None) -> None:
        """AI エージェント未接続時のみチャット上部の案内バーを表示する."""
        self._mcp_info = info
        show_guide = info is not None and info.running and (not info.agent_connected)
        self.disconnected_guide_bar.setVisible(show_guide)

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
        """1 件の対話メッセージを左右吹き出しとして追記し最下部へスクロールする."""
        self._messages.append(message)
        self._empty_label.setVisible(False)

        row_widget = QWidget(self._list_container)
        row_layout = QHBoxLayout(row_widget)
        row_layout.setSpacing(0)

        bubble = ChatBubbleCard(message, row_widget)
        bubble.setMaximumWidth(self._max_bubble_width())

        if message.sender is Participant.HUMAN:
            row_widget.setProperty("bubbleAlign", "right")
            row_layout.setContentsMargins(36, 0, 0, 0)
            row_layout.addStretch(1)
            row_layout.addWidget(bubble)
        else:
            row_widget.setProperty("bubbleAlign", "left")
            row_layout.setContentsMargins(0, 0, 36, 0)
            row_layout.addWidget(bubble)
            row_layout.addStretch(1)

        self._bubbles.append(bubble)
        self._bubble_rows.append(row_widget)

        # 末尾 stretch の直前へ挿入
        insert_idx = max(0, self._list_layout.count() - 1)
        self._list_layout.insertWidget(insert_idx, row_widget)
        self._pending_scroll_to_bottom = True
        QTimer.singleShot(0, self, self._scroll_to_bottom)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """チャット領域リサイズ時に吹き出しの最大幅を追従更新する."""
        if watched is self._scroll.viewport() and event.type() == QEvent.Type.Resize:
            max_w = self._max_bubble_width()
            for bubble in self._bubbles:
                bubble.setMaximumWidth(max_w)
        return super().eventFilter(watched, event)

    def _max_bubble_width(self) -> int:
        viewport_w = self._scroll.viewport().width()
        if viewport_w <= 0:
            viewport_w = max(280, self.width() - 32)
        return max(180, int(viewport_w * 0.82))

    def _scroll_to_bottom(self) -> None:
        if not self._pending_scroll_to_bottom:
            return
        scrollbar = self._scroll.verticalScrollBar()
        if scrollbar is not None:
            scrollbar.setValue(scrollbar.maximum())

    def _on_scroll_range_changed(self, _minimum: int, maximum: int) -> None:
        if self._pending_scroll_to_bottom:
            scrollbar = self._scroll.verticalScrollBar()
            if scrollbar is not None:
                scrollbar.setValue(maximum)

    def _on_user_scroll_action(self, _action: int) -> None:
        self._pending_scroll_to_bottom = False

    def _clear_cards(self) -> None:
        self._bubbles.clear()
        self._bubble_rows.clear()
        # _empty_label と末尾 stretch 以外の行ウィジェットを破棄
        for idx in range(self._list_layout.count() - 1, -1, -1):
            item = self._list_layout.itemAt(idx)
            if item is None:
                continue
            widget = item.widget()
            if widget is not None and widget is not self._empty_label:
                self._list_layout.removeWidget(widget)
                widget.hide()
                widget.deleteLater()

    def _on_submit(self) -> None:
        text = self.input_edit.text().strip()
        if not text:
            return
        self.input_edit.clear()
        self.message_submitted.emit(text)
