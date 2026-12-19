"""2 段ステータスカード付き MCP 接続・エージェント状態モーダル (CN-PLAY-007)."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from shogi_mcp.gui.mcp_status_widget import (
    McpConnectionInfo,
    format_last_activity_ja,
    refresh_widget_style,
)


class McpConnectionDialog(QDialog):
    """MCP サーバ稼働状態と AI エージェント接続状態を 2 カードで分離表示するモーダル."""

    def __init__(
        self,
        info: McpConnectionInfo | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("MCP 接続・エージェント状態")
        self.setProperty("dialogRole", "modal")
        self.setModal(True)
        self.setMinimumWidth(580)

        self._info: McpConnectionInfo | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(14)

        heading = QLabel("MCP 接続・エージェント状態", self)
        heading.setProperty("labelRole", "sectionTitle")
        root.addWidget(heading)

        # 上部: 2 つの独立ステータスカード（左: MCP サーバ、右: AI エージェント）
        cards_row = QHBoxLayout()
        cards_row.setSpacing(12)

        self.server_card = QFrame(self)
        self.server_card.setProperty("statusCardRole", "error")
        server_layout = QVBoxLayout(self.server_card)
        server_layout.setContentsMargins(14, 12, 14, 12)
        server_layout.setSpacing(4)

        server_caption = QLabel("MCP サーバ", self.server_card)
        server_caption.setProperty("labelRole", "cardCaption")
        server_layout.addWidget(server_caption)

        self.server_status_label = QLabel("● 停止中", self.server_card)
        self.server_status_label.setProperty("statusTextRole", "error")
        server_layout.addWidget(self.server_status_label)

        self.server_detail_label = QLabel("", self.server_card)
        self.server_detail_label.setProperty("statusSubtextRole", "error")
        self.server_detail_label.setWordWrap(True)
        server_layout.addWidget(self.server_detail_label)
        server_layout.addStretch(1)
        cards_row.addWidget(self.server_card, 1)

        self.agent_card = QFrame(self)
        self.agent_card.setProperty("statusCardRole", "error")
        agent_layout = QVBoxLayout(self.agent_card)
        agent_layout.setContentsMargins(14, 12, 14, 12)
        agent_layout.setSpacing(4)

        agent_caption = QLabel("AI エージェント", self.agent_card)
        agent_caption.setProperty("labelRole", "cardCaption")
        agent_layout.addWidget(agent_caption)

        self.agent_status_label = QLabel("● 未接続（待機中）", self.agent_card)
        self.agent_status_label.setProperty("statusTextRole", "error")
        agent_layout.addWidget(self.agent_status_label)

        self.agent_detail_label = QLabel("", self.agent_card)
        self.agent_detail_label.setProperty("statusSubtextRole", "error")
        self.agent_detail_label.setWordWrap(True)
        agent_layout.addWidget(self.agent_detail_label)

        self.agent_activity_label = QLabel("", self.agent_card)
        self.agent_activity_label.setProperty("statusSubtextRole", "error")
        self.agent_activity_label.setWordWrap(True)
        agent_layout.addWidget(self.agent_activity_label)
        agent_layout.addStretch(1)
        cards_row.addWidget(self.agent_card, 1)

        root.addLayout(cards_row)

        # 中部: Streamable HTTP 接続先 URL / stdio ブリッジ起動コマンド
        endpoint_card = QFrame(self)
        endpoint_card.setProperty("panelRole", "card")
        endpoint_layout = QVBoxLayout(endpoint_card)
        endpoint_layout.setContentsMargins(14, 12, 14, 12)
        endpoint_layout.setSpacing(8)

        endpoint_title = QLabel("接続設定（ワンクリックコピー）", endpoint_card)
        endpoint_title.setProperty("labelRole", "sectionTitle")
        endpoint_layout.addWidget(endpoint_title)

        url_label = QLabel("Streamable HTTP 接続先 URL", endpoint_card)
        url_label.setProperty("labelRole", "muted")
        endpoint_layout.addWidget(url_label)

        url_row = QHBoxLayout()
        url_row.setSpacing(8)
        self.url_edit = QLineEdit(endpoint_card)
        self.url_edit.setReadOnly(True)
        url_row.addWidget(self.url_edit, 1)

        self.copy_url_button = QPushButton("コピー", endpoint_card)
        self.copy_url_button.setProperty("btnRole", "secondary")
        self.copy_url_button.clicked.connect(self._copy_url)
        url_row.addWidget(self.copy_url_button)
        endpoint_layout.addLayout(url_row)

        stdio_label = QLabel("stdio ブリッジ起動コマンド", endpoint_card)
        stdio_label.setProperty("labelRole", "muted")
        endpoint_layout.addWidget(stdio_label)

        stdio_row = QHBoxLayout()
        stdio_row.setSpacing(8)
        self.stdio_edit = QLineEdit(endpoint_card)
        self.stdio_edit.setReadOnly(True)
        stdio_row.addWidget(self.stdio_edit, 1)

        self.copy_stdio_button = QPushButton("コピー", endpoint_card)
        self.copy_stdio_button.setProperty("btnRole", "secondary")
        self.copy_stdio_button.clicked.connect(self._copy_stdio)
        stdio_row.addWidget(self.copy_stdio_button)
        endpoint_layout.addLayout(stdio_row)

        self.feedback_label = QLabel("", endpoint_card)
        self.feedback_label.setProperty("statusTextRole", "connected")
        self.feedback_label.setVisible(False)
        endpoint_layout.addWidget(self.feedback_label)

        root.addWidget(endpoint_card)

        # 下部: 3 ステップ接続クイックガイド
        guide_card = QFrame(self)
        guide_card.setProperty("panelRole", "card")
        guide_layout = QVBoxLayout(guide_card)
        guide_layout.setContentsMargins(14, 12, 14, 12)
        guide_layout.setSpacing(6)

        guide_title = QLabel("接続クイックガイド（3 ステップ）", guide_card)
        guide_title.setProperty("labelRole", "sectionTitle")
        guide_layout.addWidget(guide_title)

        self.guide_step_labels: list[QLabel] = []
        for step_text in (
            "1. 上の Streamable HTTP URL または stdio ブリッジ起動コマンドをコピーします。",
            (
                "2. ご利用の AI クライアント（Cursor / Claude Desktop / Codex 等）の"
                " MCP 設定へ登録します。"
            ),
            "3. 右上のステータスバッジが緑色の「● AI 接続済み」へ変わったら対局準備完了です。",
        ):
            step_label = QLabel(step_text, guide_card)
            step_label.setProperty("labelRole", "guideStep")
            step_label.setWordWrap(True)
            guide_layout.addWidget(step_label)
            self.guide_step_labels.append(step_label)

        root.addWidget(guide_card)

        # フッター: 閉じるボタン
        footer_row = QHBoxLayout()
        footer_row.addStretch(1)
        self.close_button = QPushButton("閉じる", self)
        self.close_button.setProperty("btnRole", "primary")
        self.close_button.clicked.connect(self.accept)
        footer_row.addWidget(self.close_button)
        root.addLayout(footer_row)

        self.update_connection_info(info)

    @property
    def connection_info(self) -> McpConnectionInfo | None:
        """現在表示中の接続情報を返す."""
        return self._info

    def reset_feedback(self) -> None:
        """前回のコピー完了フィードバック表示をクリアする."""
        self.feedback_label.clear()
        self.feedback_label.setVisible(False)

    def update_connection_info(self, info: McpConnectionInfo | None) -> None:
        """モーダル表示中も含め、2 段ステータスカードおよび接続設定欄をリアルタイム更新する."""
        self._info = info

        if info is not None and info.running:
            self._apply_card_role(
                self.server_card,
                "connected",
                self.server_status_label,
                self.server_detail_label,
            )
            self.server_status_label.setText(f"● 稼働中 ({info.host}:{info.port})")
            self.server_detail_label.setText(
                f"ローカルループバック {info.host}:{info.port} で待ち受け中です。"
            )

            if info.agent_connected:
                client_name = (info.connected_client_name or "").strip() or "MCP クライアント"
                self._apply_card_role(
                    self.agent_card,
                    "connected",
                    self.agent_status_label,
                    self.agent_detail_label,
                    self.agent_activity_label,
                )
                self.agent_status_label.setText("● 接続済み")
                self.agent_detail_label.setText(
                    f"クライアント: {client_name}（セッション: {info.active_session_count}）"
                )
                self.agent_activity_label.setText(
                    f"最終通信: {format_last_activity_ja(info.last_activity_at)}"
                )
            else:
                self._apply_card_role(
                    self.agent_card,
                    "waiting",
                    self.agent_status_label,
                    self.agent_detail_label,
                    self.agent_activity_label,
                )
                self.agent_status_label.setText("● 未接続（待機中）")
                self.agent_detail_label.setText("AI エージェントからの接続を待っています。")
                self.agent_activity_label.setText(
                    f"最終通信: {format_last_activity_ja(info.last_activity_at)}"
                )
        else:
            self._apply_card_role(
                self.server_card,
                "error",
                self.server_status_label,
                self.server_detail_label,
            )
            self.server_status_label.setText("● 停止中")
            error_detail = (
                info.error_message
                if (info is not None and info.error_message)
                else "内蔵 MCP サーバは起動していません。"
            )
            self.server_detail_label.setText(error_detail)

            self._apply_card_role(
                self.agent_card,
                "error",
                self.agent_status_label,
                self.agent_detail_label,
                self.agent_activity_label,
            )
            self.agent_status_label.setText("● 未接続")
            self.agent_detail_label.setText("MCP サーバが停止中のため接続を待機できません。")
            self.agent_activity_label.setText("最終通信: —")

        endpoint_url = info.endpoint_url if info is not None else ""
        stdio_cmd = info.stdio_command_line if (info is not None and info.endpoint_url) else ""
        self.url_edit.setText(endpoint_url)
        self.stdio_edit.setText(stdio_cmd)
        self.copy_url_button.setEnabled(bool(endpoint_url))
        self.copy_stdio_button.setEnabled(bool(stdio_cmd))

    @staticmethod
    def _apply_card_role(
        card: QFrame,
        role: str,
        title_label: QLabel,
        *sub_labels: QLabel,
    ) -> None:
        card.setProperty("statusCardRole", role)
        refresh_widget_style(card)
        title_label.setProperty("statusTextRole", role)
        refresh_widget_style(title_label)
        for label in sub_labels:
            label.setProperty("statusSubtextRole", role)
            refresh_widget_style(label)

    def _copy_to_clipboard(self, text: str, label: str) -> None:
        if not text:
            return
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(text)
        self.feedback_label.setText(f"{label}をクリップボードへコピーしました。")
        self.feedback_label.setVisible(True)

    def _copy_url(self) -> None:
        self._copy_to_clipboard(self.url_edit.text(), "接続先 URL ")

    def _copy_stdio(self) -> None:
        self._copy_to_clipboard(self.stdio_edit.text(), "stdio ブリッジコマンド")
