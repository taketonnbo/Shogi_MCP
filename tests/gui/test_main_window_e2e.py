"""ShogiMainWindow × EmbeddedMcpServer × 公式 MCP ClientSession の GUI 統合 E2E テスト."""

from __future__ import annotations

import asyncio
import threading
from datetime import UTC, datetime
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget

from shogi_mcp.application import GameApplicationService
from shogi_mcp.domain import Participant, Square, Turn
from shogi_mcp.gui import (
    McpConnectionDialog,
    McpConnectionInfo,
    McpStatusBadge,
    McpStatusWidget,
    NewGameDialog,
    ShogiMainWindow,
    build_app_stylesheet,
)
from shogi_mcp.mcp_server import EmbeddedMcpServer


def test_main_window_e2e_human_and_mcp_agent_auto_play(qtbot: Any) -> None:
    """人間 GUI 着手 -> 応答待ち -> MCP 自動引き継ぎ＆着手 -> GUI 自動反映・対話・投了・新規対局."""
    app = QApplication.instance()
    if isinstance(app, QApplication):
        app.setStyleSheet(build_app_stylesheet())

    service = GameApplicationService()
    mcp_server = EmbeddedMcpServer(service, host="127.0.0.1", port=0)
    mcp_server.start()

    stopped_events: list[str] = []

    def on_close() -> None:
        stopped_events.append("closed")
        service.shutdown()
        mcp_server.stop()

    confirm_answers: list[bool] = []
    chosen_turns: list[Turn | None] = []

    def fake_confirm(_parent: QWidget, _title: str, _msg: str) -> bool:
        return confirm_answers.pop(0) if confirm_answers else True

    def fake_new_game_chooser(_parent: QWidget | None, _default: Turn) -> Turn | None:
        return chosen_turns.pop(0) if chosen_turns else Turn.SENTE

    mcp_info = McpConnectionInfo(
        running=True,
        host=mcp_server.host,
        port=mcp_server.port,
        endpoint_url=mcp_server.endpoint_url,
    )
    window = ShogiMainWindow(
        service,
        mcp_info=mcp_info,
        confirm_callback=fake_confirm,
        new_game_chooser=fake_new_game_chooser,
        on_close=on_close,
    )
    qtbot.addWidget(window)
    window.show()

    try:
        # 1. 起動時はホーム画面が表示され、MCP 接続バッジ・モーダルから設定確認・コピーできる
        assert window.is_home_view_active
        assert window.home_view.mcp_badge.badge_state == "waiting"
        assert "AI 接続待ち" in window.home_view.mcp_badge.text()

        qtbot.mouseClick(window.home_view.mcp_badge, Qt.MouseButton.LeftButton)
        dialog = window.active_mcp_dialog
        assert dialog is not None
        assert "稼働中" in dialog.server_status_label.text()
        assert dialog.url_edit.text() == mcp_server.endpoint_url
        assert f"--url {mcp_server.endpoint_url}" in dialog.stdio_edit.text()

        # URL コピー動作 (CN-PLAY-007)
        qtbot.mouseClick(dialog.copy_url_button, Qt.MouseButton.LeftButton)
        assert dialog.feedback_label.isVisible()
        qtbot.mouseClick(dialog.close_button, Qt.MouseButton.LeftButton)
        assert window.active_mcp_dialog is None

        # ホーム画面から先手を選択して対局画面へ遷移 (CN-PLAY-001, CN-PLAY-005)
        qtbot.mouseClick(window.home_view.start_game_button, Qt.MouseButton.LeftButton)
        assert window.is_game_view_active
        assert "あなたの手番" in window.turn_status_label.text()
        assert window.turn_status_label.property("statusRole") == "human_turn"

        # 2. 別スレッドから公式 MCP ClientSession で wait_for_turn を開始（話しかけなし応答）
        agent_waiting_ready = threading.Event()
        agent_turn_received = threading.Event()
        allow_agent_move = threading.Event()
        agent_done = threading.Event()
        agent_errors: list[BaseException] = []
        agent_results: dict[str, Any] = {}

        def run_agent_session() -> None:
            async def _coro() -> None:
                async with (
                    streamable_http_client(mcp_server.endpoint_url) as (read_s, write_s),
                    ClientSession(read_s, write_s) as session,
                ):
                    await session.initialize()
                    agent_waiting_ready.set()
                    wait_res = await session.call_tool("wait_for_turn", {"timeout_sec": 10.0})
                    agent_results["wait"] = wait_res.structured_content
                    agent_turn_received.set()
                    # GUI 側の「エージェント応答待ち」検証完了まで待機してから着手する
                    await asyncio.to_thread(allow_agent_move.wait, 10.0)
                    move_res = await session.call_tool(
                        "make_move",
                        {"move_usi": "3c3d", "comment": "3四歩と角道を開けます。"},
                    )
                    agent_results["move"] = move_res.structured_content

            try:
                asyncio.run(_coro())
            except BaseException as exc:  # pragma: no cover - 障害時調査用
                agent_errors.append(exc)
            finally:
                agent_done.set()

        agent_thread = threading.Thread(target=run_agent_session, daemon=True)
        agent_thread.start()
        assert agent_waiting_ready.wait(timeout=5.0)

        # 3. 人間が GUI で 7 七 -> 7 六 をクリック着手 (CN-PLAY-002, CN-PLAY-003)
        qtbot.mouseClick(
            window.board_widget,
            Qt.MouseButton.LeftButton,
            pos=window.board_widget.square_center(Square(file=7, rank=7)),
        )
        qtbot.mouseClick(
            window.board_widget,
            Qt.MouseButton.LeftButton,
            pos=window.board_widget.square_center(Square(file=7, rank=6)),
        )
        # 厳密に「エージェント応答待ち」へ遷移し、人間操作を受け付けない (CN-PLAY-INV-001)
        assert agent_turn_received.wait(timeout=5.0)
        assert window.turn_status_label.property("statusRole") == "agent_wait"
        assert "エージェント応答待ち" in window.turn_status_label.text()
        qtbot.mouseClick(
            window.board_widget,
            Qt.MouseButton.LeftButton,
            pos=window.board_widget.square_center(Square(file=2, rank=7)),
        )
        assert window.board_widget.selected_square is None
        assert len(service.get_snapshot().move_history) == 1

        # 4. エージェントの自動着手・コメントが追加操作なしで GUI へ反映 (CN-PLAY-003)
        allow_agent_move.set()
        assert agent_done.wait(timeout=10.0)
        assert agent_errors == []
        assert agent_results["wait"]["status"] == "turn_arrived"
        assert agent_results["move"]["accepted"] is True

        qtbot.waitUntil(
            lambda: (
                "3c3d" in window.move_info_label.text()
                and window.turn_status_label.property("statusRole") == "human_turn"
                and len(window.chat_panel.messages) == 1
            ),
            timeout=5000,
        )
        assert window.chat_panel.messages[0].text == "3四歩と角道を開けます。"
        assert window.chat_panel.messages[0].sender is Participant.AGENT
        moved_piece = window.board_widget.piece_at(Square(file=3, rank=4))
        assert moved_piece is not None and moved_piece.kanji == "歩"
        assert window.board_widget.is_piece_rotated(Square(file=3, rank=4)) is True

        # 5. 駒選択中にチャット送信しても選択・盤面・手番へ一切干渉しない (CN-PLAY-INV-003)
        sfen_before_chat = service.get_snapshot().sfen
        sq_27 = Square(file=2, rank=7)
        qtbot.mouseClick(
            window.board_widget,
            Qt.MouseButton.LeftButton,
            pos=window.board_widget.square_center(sq_27),
        )
        assert window.board_widget.selected_square == sq_27

        # 空文字・空白のみのチャット送信は抑止される
        window.chat_panel.input_edit.setText("   ")
        qtbot.mouseClick(window.chat_panel.send_button, Qt.MouseButton.LeftButton)
        assert len(window.chat_panel.messages) == 1

        window.chat_panel.input_edit.setText("いい勝負にしましょう！")
        qtbot.mouseClick(window.chat_panel.send_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: len(window.chat_panel.messages) == 2, timeout=3000)
        assert window.chat_panel.messages[1].text == "いい勝負にしましょう！"
        assert window.chat_panel.messages[1].sender is Participant.HUMAN
        assert service.get_snapshot().sfen == sfen_before_chat
        assert window.board_widget.selected_square == sq_27
        assert window.turn_status_label.property("statusRole") == "human_turn"

        # 6. 対局途中の新規対局クリック: キャンセル時は保護、承認時はリセット (CN-PLAY-005)
        confirm_answers.append(False)
        qtbot.mouseClick(window.new_game_button, Qt.MouseButton.LeftButton)
        assert len(service.get_snapshot().move_history) == 2

        confirm_answers.append(True)
        chosen_turns.append(Turn.SENTE)
        qtbot.mouseClick(window.new_game_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(
            lambda: (
                len(service.get_snapshot().move_history) == 0
                and len(window.chat_panel.messages) == 0
            ),
            timeout=3000,
        )

        # 7. 投了クリックで終局結果が明示され、盤面・投了ボタンが無効化 (CN-PLAY-005, 006)
        confirm_answers.append(True)
        qtbot.mouseClick(window.resign_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: window.result_banner.isVisible(), timeout=3000)
        assert "AI エージェントの勝ち" in window.result_banner_label.text()
        assert "投了" in window.result_banner_label.text()
        assert window.turn_status_label.property("statusRole") == "finished"
        assert not window.resign_button.isEnabled()

        # 8. 終局後に後手新規対局 → エージェント先手が話しかけなしで初手自動着手 (CN-MCP-006)
        chosen_turns.append(Turn.GOTE)
        qtbot.mouseClick(window.new_game_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(
            lambda: (
                window.turn_status_label.property("statusRole") == "agent_wait"
                and not window.result_banner.isVisible()
            ),
            timeout=3000,
        )
        gote_king = window.board_widget.piece_at(Square(file=5, rank=1))
        assert gote_king is not None and gote_king.kanji == "王"
        assert window.board_widget.is_piece_rotated(Square(file=5, rank=1)) is False
        assert "あなた=後手" in window.move_info_label.text()

        # エージェント先手で wait_for_turn -> 即座に turn_arrived -> 初手 2g2f
        gote_game_done = threading.Event()
        gote_game_errors: list[BaseException] = []

        def run_agent_first_move() -> None:
            async def _coro() -> None:
                async with (
                    streamable_http_client(mcp_server.endpoint_url) as (read_s, write_s),
                    ClientSession(read_s, write_s) as session,
                ):
                    await session.initialize()
                    w = await session.call_tool("wait_for_turn", {"timeout_sec": 5.0})
                    assert w.structured_content is not None
                    assert w.structured_content["status"] == "turn_arrived"
                    m = await session.call_tool(
                        "make_move",
                        {"move_usi": "2g2f", "comment": "先手番いただきます。"},
                    )
                    assert m.structured_content is not None
                    assert m.structured_content["accepted"] is True

            try:
                asyncio.run(_coro())
            except BaseException as exc:  # pragma: no cover - 障害時調査用
                gote_game_errors.append(exc)
            finally:
                gote_game_done.set()

        t2 = threading.Thread(target=run_agent_first_move, daemon=True)
        t2.start()
        assert gote_game_done.wait(timeout=10.0)
        assert gote_game_errors == []

        qtbot.waitUntil(
            lambda: (
                "2g2f" in window.move_info_label.text()
                and window.turn_status_label.property("statusRole") == "human_turn"
                and len(window.chat_panel.messages) == 1
            ),
            timeout=5000,
        )
    finally:
        window.close()
        assert stopped_events == ["closed"]
        assert not mcp_server.is_running


def test_new_game_dialog_and_mcp_stopped_status(qtbot: Any) -> None:
    """`NewGameDialog` の先後選択と `McpStatusWidget` の停止状態表示を検証する."""
    dlg = NewGameDialog(default_turn=Turn.SENTE)
    qtbot.addWidget(dlg)
    assert dlg.selected_human_turn is Turn.SENTE

    dlg_gote = NewGameDialog(default_turn=Turn.GOTE)
    qtbot.addWidget(dlg_gote)
    assert dlg_gote.selected_human_turn is Turn.GOTE

    stopped_info = McpConnectionInfo(
        running=False,
        host="127.0.0.1",
        port=8765,
        endpoint_url="http://127.0.0.1:8765/mcp",
        error_message="ポート 8765 は使用中です。",
    )
    widget = McpStatusWidget(stopped_info)
    qtbot.addWidget(widget)
    assert widget.status_label.property("mcpRole") == "stopped"
    assert "ポート 8765" in widget.detail_label.text()


def test_stale_queued_chat_and_finish_events_do_not_corrupt_new_game(qtbot: Any) -> None:
    """旧対局の遅延 chat_added / game_finished が新対局の画面へ混入しないこと (CN-PLAY-INV-002)."""
    service = GameApplicationService()
    window = ShogiMainWindow(
        service,
        confirm_callback=lambda *_args: True,
        new_game_chooser=lambda *_args: Turn.SENTE,
    )
    qtbot.addWidget(window)
    window.show()

    # 旧対局で発言および投了終局を発生させ、スナップショットとメッセージを保持する
    old_msg = service.send_chat(Participant.AGENT, "旧対局のコメント")
    old_finished_snap = service.resign(Participant.AGENT)
    assert old_finished_snap.is_finished

    # 新規対局へ切り替え（画面は新対局の進行中・チャット 0 件へ遷移）
    new_snap = service.start_new_game(human_turn=Turn.SENTE, force=True)
    window._apply_snapshot(new_snap)
    assert len(window.chat_panel.messages) == 0
    assert not window.result_banner.isVisible()

    # 旧対局の遅延イベントが後から届いても新対局のチャット・終局バナーを汚染しない
    window._on_chat_added(old_msg)
    window._on_game_finished(old_finished_snap)
    assert len(window.chat_panel.messages) == 0
    assert not window.result_banner.isVisible()
    assert window.turn_status_label.property("statusRole") == "human_turn"
    window.close()


def test_home_view_navigation_turn_selection_and_resume_game_flow(qtbot: Any) -> None:
    """起動時ホーム表示 -> 先手/後手選択 -> 対局遷移 -> ホーム復帰 -> 進行中対局へ戻るフロー."""
    service = GameApplicationService()
    confirm_answers: list[bool] = []

    def fake_confirm(_parent: QWidget, _title: str, _msg: str) -> bool:
        return confirm_answers.pop(0) if confirm_answers else True

    mcp_info = McpConnectionInfo(
        running=True,
        host="127.0.0.1",
        port=8765,
        endpoint_url="http://127.0.0.1:8765/mcp",
    )
    window = ShogiMainWindow(
        service,
        mcp_info=mcp_info,
        confirm_callback=fake_confirm,
    )
    qtbot.addWidget(window)
    window.show()

    try:
        # 1. 起動直後はホーム画面が表示され、「進行中の対局に戻る」は非表示
        assert window.is_home_view_active
        assert not window.is_game_view_active
        assert not window.home_view.resume_game_button.isVisible()
        assert window.home_view.selected_turn == Turn.SENTE
        assert window.home_view.sente_card.property("selected") == "true"
        assert window.home_view.gote_card.property("selected") == "false"

        # 2. 手番カードを後手 -> 先手へ切替
        qtbot.mouseClick(window.home_view.gote_card, Qt.MouseButton.LeftButton)
        assert window.home_view.gote_card.property("selected") == "true"
        assert window.home_view.sente_card.property("selected") == "false"
        assert window.home_view.selected_turn.value == Turn.GOTE.value

        qtbot.mouseClick(window.home_view.sente_card, Qt.MouseButton.LeftButton)
        assert window.home_view.selected_turn.value == Turn.SENTE.value

        # 3. 「対局を開始する」で対局画面へ遷移し、1 手指して「← ホーム」へ戻る
        qtbot.mouseClick(window.home_view.start_game_button, Qt.MouseButton.LeftButton)
        assert window.is_game_view_active
        assert "あなた=先手" in window.move_info_label.text()

        qtbot.mouseClick(
            window.board_widget,
            Qt.MouseButton.LeftButton,
            pos=window.board_widget.square_center(Square(file=7, rank=7)),
        )
        qtbot.mouseClick(
            window.board_widget,
            Qt.MouseButton.LeftButton,
            pos=window.board_widget.square_center(Square(file=7, rank=6)),
        )
        assert len(service.get_snapshot().move_history) == 1
        sfen_in_progress = service.get_snapshot().sfen

        qtbot.mouseClick(window.back_to_home_button, Qt.MouseButton.LeftButton)
        assert window.is_home_view_active
        assert window.home_view.resume_game_button.isVisible()
        assert "1手目" in window.home_view.resume_game_button.text()

        # 4. 「進行中の対局に戻る」で元の局面を破壊せず対局画面へ復帰
        qtbot.mouseClick(window.home_view.resume_game_button, Qt.MouseButton.LeftButton)
        assert window.is_game_view_active
        assert service.get_snapshot().sfen == sfen_in_progress
        assert len(service.get_snapshot().move_history) == 1

        # 5. ホームへ戻り進行中対局がある状態で開始→キャンセル時は保護 (CN-APP-INV-003)
        qtbot.mouseClick(window.back_to_home_button, Qt.MouseButton.LeftButton)
        assert window.is_home_view_active
        qtbot.mouseClick(window.home_view.gote_card, Qt.MouseButton.LeftButton)
        confirm_answers.append(False)
        qtbot.mouseClick(window.home_view.start_game_button, Qt.MouseButton.LeftButton)
        assert window.is_home_view_active
        assert service.get_snapshot().sfen == sfen_in_progress

        # 6. 承認時は後手で新規対局開始・対局画面へ遷移
        confirm_answers.append(True)
        qtbot.mouseClick(window.home_view.start_game_button, Qt.MouseButton.LeftButton)
        assert window.is_game_view_active
        assert service.get_snapshot().human_turn is Turn.GOTE
        assert len(service.get_snapshot().move_history) == 0
        assert window.turn_status_label.property("statusRole") == "agent_wait"

        # 7. 終局後にホームへ戻ると「進行中の対局に戻る」は非表示
        confirm_answers.append(True)
        qtbot.mouseClick(window.resign_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: window.result_banner.isVisible(), timeout=3000)
        qtbot.mouseClick(window.back_to_home_button, Qt.MouseButton.LeftButton)
        assert window.is_home_view_active
        assert not window.home_view.resume_game_button.isVisible()
    finally:
        window.close()


def test_mcp_three_state_realtime_sync_across_home_header_and_open_dialog(qtbot: Any) -> None:
    """3 状態（停止中／AI 接続待ち／AI 接続済み）切替時のホーム・対局ヘッダー・モーダル同期."""
    service = GameApplicationService()
    stopped_info = McpConnectionInfo(
        running=False,
        host="127.0.0.1",
        port=8765,
        endpoint_url="http://127.0.0.1:8765/mcp",
        error_message="ポート 8765 は既に使用中です。",
    )
    window = ShogiMainWindow(service, mcp_info=stopped_info)
    qtbot.addWidget(window)
    window.show()

    try:
        # 1. 停止中（赤）: ホームバナー・両バッジ確認
        assert window.home_view.mcp_badge.property("badgeRole") == "error"
        assert window.home_view.mcp_badge.text() == "● MCP 停止中"
        assert window.game_mcp_badge.property("badgeRole") == "error"
        assert window.home_view.connection_banner.property("statusCardRole") == "error"
        assert "ポート 8765" in window.home_view.banner_detail_label.text()

        # ホーム画面バナーのボタンからモーダルを開く
        qtbot.mouseClick(window.home_view.open_mcp_button, Qt.MouseButton.LeftButton)
        dialog = window.active_mcp_dialog
        assert isinstance(dialog, McpConnectionDialog)
        assert dialog.server_card.property("statusCardRole") == "error"
        assert "ポート 8765" in dialog.server_detail_label.text()
        assert dialog.agent_card.property("statusCardRole") == "error"
        assert len(dialog.guide_step_labels) == 3

        # 多重オープン時は同一ダイアログを返す
        assert window.open_mcp_connection_dialog() is dialog

        # 2. サーバ稼働・AI 接続待ち（琥珀）へリアルタイム遷移
        waiting_info = McpConnectionInfo(
            running=True,
            host="127.0.0.1",
            port=8765,
            endpoint_url="http://127.0.0.1:8765/mcp",
            agent_connected=False,
        )
        window.update_mcp_connection_info(waiting_info)
        assert window.home_view.mcp_badge.property("badgeRole") == "waiting"
        assert window.home_view.mcp_badge.text() == "● AI 接続待ち"
        assert window.game_mcp_badge.property("badgeRole") == "waiting"
        assert window.home_view.connection_banner.property("statusCardRole") == "waiting"
        assert "接続を待っています" in window.home_view.banner_title_label.text()
        assert "127.0.0.1:8765" in window.home_view.banner_detail_label.text()
        assert dialog.server_card.property("statusCardRole") == "connected"
        assert "127.0.0.1:8765" in dialog.server_status_label.text()
        assert dialog.agent_card.property("statusCardRole") == "waiting"
        assert "未接続" in dialog.agent_status_label.text()

        # 3. AI 接続済み（緑・クライアント名＋最終通信時刻あり）へリアルタイム遷移
        activity_time = datetime(2026, 12, 19, 12, 34, 56, tzinfo=UTC)
        connected_info = McpConnectionInfo(
            running=True,
            host="127.0.0.1",
            port=8765,
            endpoint_url="http://127.0.0.1:8765/mcp",
            agent_connected=True,
            connected_client_name="Claude Desktop",
            active_session_count=1,
            last_activity_at=activity_time,
        )
        window.update_mcp_connection_info(connected_info)
        assert window.home_view.mcp_badge.property("badgeRole") == "connected"
        assert window.home_view.mcp_badge.text() == "● AI 接続済み (Claude Desktop)"
        assert window.game_mcp_badge.property("badgeRole") == "connected"
        assert window.game_mcp_badge.text() == "● AI 接続済み (Claude Desktop)"
        assert window.home_view.connection_banner.property("statusCardRole") == "connected"
        assert "Claude Desktop" in window.home_view.banner_title_label.text()
        assert "対局準備 OK" in window.home_view.banner_title_label.text()
        assert dialog.agent_card.property("statusCardRole") == "connected"
        assert "Claude Desktop" in dialog.agent_detail_label.text()
        assert "最終通信:" in dialog.agent_activity_label.text()
        assert "まだ通信はありません" not in dialog.agent_activity_label.text()

        # 4. クライアント名なしの接続済みでも適切なバッジ文言になる
        nameless_connected = McpConnectionInfo(
            running=True,
            host="127.0.0.1",
            port=8765,
            endpoint_url="http://127.0.0.1:8765/mcp",
            agent_connected=True,
            connected_client_name=None,
            active_session_count=1,
        )
        window.update_mcp_info(nameless_connected)
        assert window.home_view.mcp_badge.text() == "● AI 接続済み"
        assert window.game_mcp_badge.text() == "● AI 接続済み"

        # 5. モーダルの URL・stdio コマンドコピーとクリップボード反映
        qtbot.mouseClick(dialog.copy_url_button, Qt.MouseButton.LeftButton)
        assert dialog.feedback_label.isVisible()
        assert "接続先 URL" in dialog.feedback_label.text()
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            assert clipboard.text() == "http://127.0.0.1:8765/mcp"

        qtbot.mouseClick(dialog.copy_stdio_button, Qt.MouseButton.LeftButton)
        assert "stdio ブリッジコマンド" in dialog.feedback_label.text()
        if clipboard is not None:
            assert clipboard.text() == "shogi-mcp-bridge --url http://127.0.0.1:8765/mcp"

        qtbot.mouseClick(dialog.close_button, Qt.MouseButton.LeftButton)
        assert window.active_mcp_dialog is None

        # 6. 対局画面右上のバッジクリックからもモーダルが開け、コピーフィードバックがリセットされる
        window.show_game_view()
        assert window.is_game_view_active
        assert not window.grab().isNull()
        qtbot.mouseClick(window.game_mcp_badge, Qt.MouseButton.LeftButton)
        reopened = window.active_mcp_dialog
        assert reopened is not None
        assert reopened.isVisible()
        assert not reopened.feedback_label.isVisible()
        assert not reopened.grab().isNull()

        # 独立インスタンスの McpStatusBadge 単体表示確認
        badge = McpStatusBadge(waiting_info)
        qtbot.addWidget(badge)
        assert badge.badge_state == "waiting"
        assert badge.property("badgeRole") == "waiting"
    finally:
        window.close()
