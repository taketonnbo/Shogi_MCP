"""Shogi_MCP 対局メインウィンドウ (CN-PLAY-001〜007, CN-PLAY-INV-001〜003, CN-APP-INV-003)."""

from __future__ import annotations

import logging
from collections.abc import Callable

from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from shogi_mcp.application import GameApplicationService, GameSnapshot
from shogi_mcp.domain import (
    ChatMessage,
    GameResult,
    Move,
    Participant,
    ShogiError,
    Turn,
)
from shogi_mcp.gui.board_widget import PromotionChooser, ShogiBoardWidget
from shogi_mcp.gui.bridge import GameSignalBridge
from shogi_mcp.gui.captured_widget import CapturedPiecesWidget
from shogi_mcp.gui.chat_panel import ChatPanel
from shogi_mcp.gui.mcp_status_widget import McpConnectionInfo, McpStatusWidget
from shogi_mcp.gui.new_game_dialog import NewGameDialog

logger = logging.getLogger(__name__)

ConfirmCallback = Callable[[QWidget, str, str], bool]
NewGameChooser = Callable[[QWidget | None, Turn], Turn | None]


def _default_confirm(parent: QWidget, title: str, message: str) -> bool:
    reply = QMessageBox.question(
        parent,
        title,
        message,
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    return reply == QMessageBox.StandardButton.Yes


def _default_new_game_chooser(parent: QWidget | None, default_turn: Turn) -> Turn | None:
    return NewGameDialog.ask(parent, default_turn=default_turn)


def format_game_result_ja(result: GameResult, *, human_turn: Turn) -> str:
    """終局結果を人間向けの日本語メッセージへ整形する (CN-PLAY-006)."""
    reason_ja = result.reason.display_ja
    if result.winner is None:
        return f"終局: {reason_ja}（引き分け）"
    winner_side = result.winner.display_ja
    winner_actor = "あなたの勝ち" if result.winner is human_turn else "AI エージェントの勝ち"
    return f"終局: {winner_actor}（{winner_side}勝ち・{reason_ja}）"


class ShogiMainWindow(QMainWindow):
    """将棋盤・持ち駒・対局制御・チャット・MCP 接続状態を統合するメインウィンドウ."""

    def __init__(
        self,
        service: GameApplicationService,
        *,
        mcp_info: McpConnectionInfo | None = None,
        promotion_chooser: PromotionChooser | None = None,
        new_game_chooser: NewGameChooser | None = None,
        confirm_callback: ConfirmCallback | None = None,
        on_close: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Shogi_MCP — AI 対話将棋")
        self.resize(1120, 760)

        self._service = service
        self._new_game_chooser: NewGameChooser = new_game_chooser or _default_new_game_chooser
        self._confirm: ConfirmCallback = confirm_callback or _default_confirm
        self._on_close = on_close
        self._closed_once = False
        self._current_game_id: int | None = None
        self._last_finished_game_id: int | None = None
        self._current_snapshot: GameSnapshot | None = None

        central = QWidget(self)
        self.setCentralWidget(central)
        main_layout = QHBoxLayout(central)
        main_layout.setContentsMargins(12, 12, 12, 12)
        main_layout.setSpacing(12)

        # 左カラム: 対局ステータス・終局バナー・相手持ち駒・盤面・自分持ち駒
        left_col = QVBoxLayout()
        left_col.setSpacing(8)

        status_card = QFrame(central)
        status_card.setProperty("panelRole", "card")
        status_layout = QHBoxLayout(status_card)
        status_layout.setContentsMargins(10, 8, 10, 8)
        status_layout.setSpacing(10)

        self.turn_status_label = QLabel("あなたの手番", status_card)
        self.turn_status_label.setProperty("statusRole", "human_turn")
        status_layout.addWidget(self.turn_status_label)

        self.move_info_label = QLabel("0手目 / 先手番", status_card)
        self.move_info_label.setProperty("labelRole", "muted")
        status_layout.addWidget(self.move_info_label, 1)

        self.new_game_button = QPushButton("新規対局", status_card)
        self.new_game_button.setProperty("btnRole", "secondary")
        self.new_game_button.clicked.connect(self._on_new_game_clicked)
        status_layout.addWidget(self.new_game_button)

        self.resign_button = QPushButton("投了", status_card)
        self.resign_button.setProperty("btnRole", "danger")
        self.resign_button.clicked.connect(self._on_resign_clicked)
        status_layout.addWidget(self.resign_button)

        left_col.addWidget(status_card)

        self.result_banner = QFrame(central)
        self.result_banner.setProperty("panelRole", "resultBanner")
        banner_layout = QHBoxLayout(self.result_banner)
        banner_layout.setContentsMargins(12, 8, 12, 8)
        self.result_banner_label = QLabel("", self.result_banner)
        self.result_banner_label.setProperty("labelRole", "bannerText")
        banner_layout.addWidget(self.result_banner_label)
        self.result_banner.setVisible(False)
        left_col.addWidget(self.result_banner)

        self.agent_captured_widget = CapturedPiecesWidget("AI エージェントの持ち駒", central)
        left_col.addWidget(self.agent_captured_widget)

        self.board_widget = ShogiBoardWidget(central, promotion_chooser=promotion_chooser)
        left_col.addWidget(self.board_widget, 0)

        self.human_captured_widget = CapturedPiecesWidget("あなたの持ち駒", central)
        left_col.addWidget(self.human_captured_widget)
        left_col.addStretch(1)

        main_layout.addLayout(left_col, 0)

        # 右カラム: 対話チャット + MCP 接続状態パネル
        right_col = QVBoxLayout()
        right_col.setSpacing(10)

        self.chat_panel = ChatPanel(central)
        right_col.addWidget(self.chat_panel, 1)

        self.mcp_status_widget = McpStatusWidget(mcp_info, central)
        right_col.addWidget(self.mcp_status_widget, 0)

        main_layout.addLayout(right_col, 1)

        # ウィジェット間シグナル配線
        self.human_captured_widget.piece_selected.connect(self.board_widget.select_drop_piece)
        self.board_widget.selection_cleared.connect(self.human_captured_widget.clear_selection)
        self.board_widget.move_requested.connect(self._on_human_move)
        self.chat_panel.message_submitted.connect(self._on_human_chat)

        # アプリケーションサービス -> メインスレッド Qt シグナルブリッジ
        self._bridge = GameSignalBridge(service, parent=self)
        self._bridge.snapshot_updated.connect(self._apply_snapshot)
        self._bridge.chat_added.connect(self._on_chat_added)
        self._bridge.game_finished.connect(self._on_game_finished)

        # 初期状態を描画
        self._apply_snapshot(service.get_snapshot())

    def update_mcp_info(self, info: McpConnectionInfo) -> None:
        """内蔵 MCP サーバ接続情報パネルを更新する."""
        self.mcp_status_widget.update_connection_info(info)

    def _apply_snapshot(self, snapshot: GameSnapshot) -> None:
        """最新スナップショットを全ウィジェットへ反映する (CN-PLAY-001, 003, 006)."""
        if (
            self._current_snapshot is not None
            and snapshot.revision <= self._current_snapshot.revision
        ):
            return
        game_changed = self._current_game_id != snapshot.game_id
        self._current_game_id = snapshot.game_id
        self._current_snapshot = snapshot

        # 盤面および双方持ち駒の更新
        self.board_widget.update_snapshot(snapshot)
        self.agent_captured_widget.set_title(
            f"AI エージェント（{snapshot.agent_turn.display_ja}）の持ち駒"
        )
        self.human_captured_widget.set_title(f"あなた（{snapshot.human_turn.display_ja}）の持ち駒")

        self.agent_captured_widget.update_captured(
            snapshot.position.captured_for(snapshot.agent_turn),
            interactive=False,
        )
        human_can_act = (not snapshot.is_finished) and (
            snapshot.current_participant is Participant.HUMAN
        )
        self.human_captured_widget.update_captured(
            snapshot.position.captured_for(snapshot.human_turn),
            interactive=human_can_act,
        )

        # ステータスバッジ・手数・直前手の更新
        if snapshot.is_finished and snapshot.result is not None:
            self.turn_status_label.setText("終局")
            self.turn_status_label.setProperty("statusRole", "finished")
            result_text = format_game_result_ja(snapshot.result, human_turn=snapshot.human_turn)
            self.result_banner_label.setText(result_text)
            self.result_banner.setVisible(True)
        elif snapshot.current_participant is Participant.HUMAN:
            self.turn_status_label.setText(f"あなたの手番（{snapshot.position.turn.display_ja}）")
            self.turn_status_label.setProperty("statusRole", "human_turn")
            self.result_banner.setVisible(False)
        else:
            self.turn_status_label.setText(
                f"エージェント応答待ち...（{snapshot.position.turn.display_ja}）"
            )
            self.turn_status_label.setProperty("statusRole", "agent_wait")
            self.result_banner.setVisible(False)

        self.turn_status_label.style().unpolish(self.turn_status_label)
        self.turn_status_label.style().polish(self.turn_status_label)

        move_count = len(snapshot.move_history)
        last_move_str = (
            f" / 直前手: {snapshot.last_move.to_usi()}" if snapshot.last_move is not None else ""
        )
        self.move_info_label.setText(
            f"{move_count}手目 / あなた={snapshot.human_turn.display_ja}{last_move_str}"
        )

        # 投了ボタンは未終局のみ有効
        self.resign_button.setEnabled(not snapshot.is_finished)

        # 対局切替時・初回または未同期分がある場合はチャット一覧を同期
        if game_changed or len(self.chat_panel.messages) != len(snapshot.chat_messages):
            self.chat_panel.set_messages(snapshot.chat_messages)

    def _on_chat_added(self, message: ChatMessage) -> None:
        """現在表示中の対局スナップショットに含まれる発言のみを追記する (CN-PLAY-INV-002)."""
        if self._current_snapshot is None or message not in self._current_snapshot.chat_messages:
            return
        if message not in self.chat_panel.messages:
            self.chat_panel.append_message(message)

    def _on_game_finished(self, snapshot: GameSnapshot) -> None:
        """現在表示中の対局の最新終局イベントのみを通知する (CN-PLAY-INV-002)."""
        if (
            snapshot.result is None
            or self._current_snapshot is None
            or snapshot.game_id != self._current_snapshot.game_id
            or snapshot.revision < self._current_snapshot.revision
            or not self._current_snapshot.is_finished
            or self._last_finished_game_id == snapshot.game_id
        ):
            return
        self._last_finished_game_id = snapshot.game_id
        summary = format_game_result_ja(snapshot.result, human_turn=snapshot.human_turn)
        self.result_banner_label.setText(summary)
        self.result_banner.setVisible(True)
        self.statusBar().showMessage(summary, 10000)

    def _on_human_move(self, move: object) -> None:
        if not isinstance(move, Move):
            return
        try:
            snapshot = self._service.apply_move(Participant.HUMAN, move)
            self._apply_snapshot(snapshot)
            self.statusBar().clearMessage()
        except ShogiError as exc:
            self.statusBar().showMessage(str(exc), 5000)

    def _on_human_chat(self, text: str) -> None:
        try:
            self._service.send_chat(Participant.HUMAN, text)
        except ValueError as exc:
            self.statusBar().showMessage(str(exc), 4000)

    def _on_new_game_clicked(self) -> None:
        confirmed_reset = False
        if self._service.is_game_in_progress():
            confirmed_reset = self._confirm(
                self,
                "新規対局の確認",
                "現在対局が進行中です。現在の対局を破棄して新規対局を開始しますか？",
            )
            if not confirmed_reset:
                return

        default_turn = (
            self._current_snapshot.human_turn if self._current_snapshot is not None else Turn.SENTE
        )
        chosen_turn = self._new_game_chooser(self, default_turn)
        if chosen_turn is None:
            return

        if (not confirmed_reset) and self._service.is_game_in_progress():
            confirmed_reset = self._confirm(
                self,
                "新規対局の確認",
                "ダイアログ操作中に対局が進行しました。現在の対局を破棄して新規対局を開始しますか？",
            )
            if not confirmed_reset:
                return

        try:
            snapshot = self._service.start_new_game(
                human_turn=chosen_turn,
                force=confirmed_reset,
            )
            self._apply_snapshot(snapshot)
            self.statusBar().showMessage(
                f"新規対局を開始しました（あなた: {chosen_turn.display_ja}）。",
                5000,
            )
        except ShogiError as exc:
            self.statusBar().showMessage(str(exc), 5000)

    def _on_resign_clicked(self) -> None:
        if self._current_snapshot is None or self._current_snapshot.is_finished:
            return
        ok = self._confirm(
            self,
            "投了の確認",
            "投了して対局を終了しますか？",
        )
        if not ok:
            return
        try:
            snapshot = self._service.resign(Participant.HUMAN)
            self._apply_snapshot(snapshot)
        except ShogiError as exc:
            self.statusBar().showMessage(str(exc), 5000)

    def closeEvent(self, event: QCloseEvent) -> None:
        """ウィンドウ終了時にシグナル購読解除と外部リソース停止を安全に実行する (CN-APP-003)."""
        self._bridge.dispose()
        if not self._closed_once:
            self._closed_once = True
            if self._on_close is not None:
                try:
                    self._on_close()
                except Exception:
                    logger.exception("ウィンドウ終了時のクリーンアップでエラーが発生しました。")
        super().closeEvent(event)
