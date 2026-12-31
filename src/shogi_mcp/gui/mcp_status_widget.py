"""MCP サーバ接続状態・3 段階ステータスバッジ・接続情報ウィジェット (CN-PLAY-007)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from shogi_mcp.gui.theme import token_color

ConnectionBadgeState = Literal["connected", "waiting", "error"]


def _build_status_dot_icon(token_name: str, diameter: int = 8) -> QIcon:
    """ステータスドット用の単色円 `QIcon` を `THEME_TOKENS` 色で生成する."""
    dpr = 2.0
    px = int(round(diameter * dpr))
    pm = QPixmap(px, px)
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(token_color(token_name))
    painter.drawEllipse(QRectF(0.5, 0.5, diameter - 1.0, diameter - 1.0))
    painter.end()
    icon = QIcon()
    icon.addPixmap(pm)
    return icon


@dataclass(frozen=True)
class McpConnectionInfo:
    """GUI へ渡す内蔵 MCP サーバ接続情報の値オブジェクト（`mcp_server` 層非依存）."""

    running: bool
    host: str
    port: int
    endpoint_url: str
    bridge_command: str = "shogi-mcp-bridge"
    error_message: str | None = None
    agent_connected: bool = False
    connected_client_name: str | None = None
    active_session_count: int = 0
    last_activity_at: datetime | None = None

    @property
    def stdio_command_line(self) -> str:
        """`stdio` ブリッジ CLI 経由で接続するコマンド例を返す."""
        return f"{self.bridge_command} --url {self.endpoint_url}"


def resolve_connection_badge_state(info: McpConnectionInfo | None) -> ConnectionBadgeState:
    """`McpConnectionInfo` から 3 段階ステータスロール（connected / waiting / error）を返す."""
    if info is None or not info.running:
        return "error"
    if info.agent_connected:
        return "connected"
    return "waiting"


def format_last_activity_ja(last_activity_at: datetime | None) -> str:
    """最終通信時刻をローカル時刻の人間向け表示文字列へ整形する."""
    if last_activity_at is None:
        return "まだ通信はありません"
    local_dt = last_activity_at.astimezone() if last_activity_at.tzinfo else last_activity_at
    return local_dt.strftime("%H:%M:%S")


def refresh_widget_style(widget: QWidget) -> None:
    """動的プロパティ変更後に Qt スタイルシートを再適用する."""
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)


class McpStatusBadge(QPushButton):
    """ヘッダー右上およびホーム画面に配置するクリック可能な 3 段階 AI 接続ステータスバッジ.

    - 緑 (`badgeRole="connected"`): `AI 接続済み` / `AI 接続済み（<name>）`
    - 琥珀 (`badgeRole="waiting"`): `AI 接続待ち`
    - 赤 (`badgeRole="error"`): `MCP 停止中`
    """

    def __init__(
        self,
        info: McpConnectionInfo | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setIconSize(QSize(8, 8))
        self._info: McpConnectionInfo | None = None
        self._state: ConnectionBadgeState = "error"
        self.update_connection_info(info)

    @property
    def connection_info(self) -> McpConnectionInfo | None:
        """現在表示中の接続情報を返す."""
        return self._info

    @property
    def badge_state(self) -> ConnectionBadgeState:
        """現在の 3 段階ステータス状態（connected / waiting / error）を返す."""
        return self._state

    def update_connection_info(self, info: McpConnectionInfo | None) -> None:
        """接続情報に応じて 3 段階表示・ツールチップ・QSS プロパティを即時更新する."""
        self._info = info
        state = resolve_connection_badge_state(info)
        self._state = state
        self.setProperty("badgeRole", state)

        dot_token = {
            "connected": "status-connected-dot",
            "waiting": "status-waiting-dot",
            "error": "status-error-dot",
        }[state]
        self.setIcon(_build_status_dot_icon(dot_token, diameter=8))

        if state == "connected" and info is not None:
            client_name = (info.connected_client_name or "").strip()
            if client_name:
                self.setText(f"AI 接続済み（{client_name}）")
                tooltip_client = client_name
            else:
                self.setText("AI 接続済み")
                tooltip_client = "MCP クライアント"
            self.setToolTip(
                f"{tooltip_client} 接続中（{info.host}:{info.port}）。"
                "クリックして MCP 接続・エージェント状態を表示"
            )
        elif state == "waiting" and info is not None:
            self.setText("AI 接続待ち")
            self.setToolTip(
                f"MCP サーバ稼働中（{info.host}:{info.port}）・AI エージェント未接続。"
                "クリックして接続設定を開く"
            )
        else:
            self.setText("MCP 停止中")
            detail = (
                info.error_message
                if (info is not None and info.error_message)
                else "内蔵 MCP サーバは停止しています。"
            )
            self.setToolTip(f"{detail} クリックして詳細・接続設定を確認")

        refresh_widget_style(self)


class McpStatusWidget(QFrame):
    """内蔵 MCP サーバの稼働状態・接続 URL・`stdio` ブリッジ設定を表示・コピーするパネル."""

    def __init__(
        self,
        info: McpConnectionInfo | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setProperty("panelRole", "card")

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(6)

        header_row = QHBoxLayout()
        title = QLabel("MCP 接続状態", self)
        title.setProperty("labelRole", "sectionTitle")
        header_row.addWidget(title)
        header_row.addStretch(1)

        self.status_label = QLabel("停止中", self)
        self.status_label.setProperty("mcpRole", "stopped")
        header_row.addWidget(self.status_label)
        root.addLayout(header_row)

        self.detail_label = QLabel("", self)
        self.detail_label.setProperty("labelRole", "muted")
        self.detail_label.setWordWrap(True)
        root.addWidget(self.detail_label)

        url_title = QLabel("Streamable HTTP 接続先 URL", self)
        url_title.setProperty("labelRole", "muted")
        root.addWidget(url_title)

        url_row = QHBoxLayout()
        self.url_edit = QLineEdit(self)
        self.url_edit.setReadOnly(True)
        url_row.addWidget(self.url_edit, 1)

        self.copy_url_button = QPushButton("コピー", self)
        self.copy_url_button.setProperty("btnRole", "secondary")
        self.copy_url_button.clicked.connect(self._copy_url)
        url_row.addWidget(self.copy_url_button)
        root.addLayout(url_row)

        stdio_title = QLabel("stdio ブリッジ起動コマンド", self)
        stdio_title.setProperty("labelRole", "muted")
        root.addWidget(stdio_title)

        stdio_row = QHBoxLayout()
        self.stdio_edit = QLineEdit(self)
        self.stdio_edit.setReadOnly(True)
        stdio_row.addWidget(self.stdio_edit, 1)

        self.copy_stdio_button = QPushButton("コピー", self)
        self.copy_stdio_button.setProperty("btnRole", "secondary")
        self.copy_stdio_button.clicked.connect(self._copy_stdio)
        stdio_row.addWidget(self.copy_stdio_button)
        root.addLayout(stdio_row)

        self.feedback_label = QLabel("", self)
        self.feedback_label.setProperty("labelRole", "muted")
        self.feedback_label.setVisible(False)
        root.addWidget(self.feedback_label)

        self._info: McpConnectionInfo | None = None
        if info is not None:
            self.update_connection_info(info)

    @property
    def connection_info(self) -> McpConnectionInfo | None:
        """現在表示中の接続情報を返す."""
        return self._info

    def update_connection_info(self, info: McpConnectionInfo) -> None:
        """接続状態・ホスト・ポート・接続 URL・`stdio` コマンド表示を更新する."""
        self._info = info
        if info.running:
            self.status_label.setText(f"稼働中（{info.host}:{info.port}）")
            self.status_label.setProperty("mcpRole", "running")
            if info.agent_connected:
                client_name = info.connected_client_name or "MCP クライアント"
                self.detail_label.setText(
                    f"AI エージェント接続中: {client_name}"
                    f"（アクティブセッション: {info.active_session_count}）"
                )
            else:
                self.detail_label.setText(
                    "AI エージェントを以下の URL または stdio ブリッジで接続してください。"
                )
        else:
            self.status_label.setText("停止中")
            self.status_label.setProperty("mcpRole", "stopped")
            detail = info.error_message or "内蔵 MCP サーバは起動していません。"
            self.detail_label.setText(detail)

        self.status_label.style().unpolish(self.status_label)
        self.status_label.style().polish(self.status_label)

        self.url_edit.setText(info.endpoint_url)
        self.stdio_edit.setText(info.stdio_command_line)
        self.copy_url_button.setEnabled(bool(info.endpoint_url))
        self.copy_stdio_button.setEnabled(bool(info.endpoint_url))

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
