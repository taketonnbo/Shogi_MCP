"""ShogiMainWindow × EmbeddedMcpServer × 公式 MCP ClientSession の GUI 統合 E2E テスト."""

from __future__ import annotations

import asyncio
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractSlider, QApplication, QWidget

from shogi_mcp.application import GameApplicationService
from shogi_mcp.domain import GameEndReason, GameResult, Participant, Square, Turn
from shogi_mcp.gui import (
    GameOverOverlay,
    McpConnectionDialog,
    McpConnectionInfo,
    McpStatusBadge,
    McpStatusWidget,
    NewGameDialog,
    ShogiMainWindow,
    build_app_stylesheet,
    format_overlay_headline_ja,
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
        qtbot.mouseClick(window.home_view.normal_mode_card, Qt.MouseButton.LeftButton)
        qtbot.mouseClick(window.home_view.next_to_confirm_button, Qt.MouseButton.LeftButton)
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
                "△3四歩(3三)" in window.move_info_label.text()
                and "3c3d" not in window.move_info_label.text()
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
                "▲2六歩(2七)" in window.move_info_label.text()
                and "2g2f" not in window.move_info_label.text()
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
        # 1. 起動直後はホーム画面（Step 1）が表示され、「進行中の対局に戻る」は非表示
        assert window.is_home_view_active
        assert not window.is_game_view_active
        assert window.home_view.current_step == 0
        assert not window.home_view.resume_game_button.isVisible()
        assert window.home_view.selected_turn == Turn.SENTE

        # 2. Step 1 -> Step 2 -> Step 3 へ進み、手番カードを後手 -> 先手へ切替
        qtbot.mouseClick(window.home_view.normal_mode_card, Qt.MouseButton.LeftButton)
        qtbot.mouseClick(window.home_view.next_to_confirm_button, Qt.MouseButton.LeftButton)
        assert window.home_view.current_step == 2
        assert window.home_view.sente_card.property("selected") == "true"
        assert window.home_view.gote_card.property("selected") == "false"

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
        assert window.home_view.current_step == 0
        qtbot.mouseClick(window.home_view.normal_mode_card, Qt.MouseButton.LeftButton)
        qtbot.mouseClick(window.home_view.next_to_confirm_button, Qt.MouseButton.LeftButton)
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


def test_chat_bubbles_alignment_move_tag_and_disconnected_guide_bar(qtbot: Any) -> None:
    """吹き出しチャットの左右配置・指し手タグ・未接続ガイドバー連動と設定モーダル起動を検証する."""
    service = GameApplicationService()
    waiting_info = McpConnectionInfo(
        running=True,
        host="127.0.0.1",
        port=8765,
        endpoint_url="http://127.0.0.1:8765/mcp",
        agent_connected=False,
    )
    window = ShogiMainWindow(service, mcp_info=waiting_info)
    qtbot.addWidget(window)
    window.show()
    window.show_game_view()

    try:
        # 1. running=True & agent_connected=False のときは未接続ガイドバーが表示される
        assert window.chat_panel.disconnected_guide_bar.isVisible()
        assert "AI エージェントが未接続です" in window.chat_panel.guide_label.text()

        # ガイドバーの「接続設定」ボタンで McpConnectionDialog が開く
        qtbot.mouseClick(window.chat_panel.guide_settings_button, Qt.MouseButton.LeftButton)
        dialog = window.active_mcp_dialog
        assert isinstance(dialog, McpConnectionDialog)
        assert dialog.isVisible()
        qtbot.mouseClick(dialog.close_button, Qt.MouseButton.LeftButton)
        assert window.active_mcp_dialog is None

        # 2. AI エージェント接続と同時にガイドバーは自動非表示
        connected_info = McpConnectionInfo(
            running=True,
            host="127.0.0.1",
            port=8765,
            endpoint_url="http://127.0.0.1:8765/mcp",
            agent_connected=True,
            connected_client_name="Claude Desktop",
            active_session_count=1,
        )
        window.update_mcp_connection_info(connected_info)
        assert not window.chat_panel.disconnected_guide_bar.isVisible()

        # 3. サーバ停止中（running=False）もガイドバーは非表示（赤バッジ側で案内）
        stopped_info = McpConnectionInfo(
            running=False,
            host="127.0.0.1",
            port=8765,
            endpoint_url="http://127.0.0.1:8765/mcp",
            error_message="ポート使用中",
        )
        window.update_mcp_connection_info(stopped_info)
        assert not window.chat_panel.disconnected_guide_bar.isVisible()

        # 4. ユーザー発言（右寄せ）・AI 指し手コメント（左寄せ＋タグ）・AI 通常発言（タグなし）
        window.chat_panel.input_edit.setText("よろしくお願いします！")
        qtbot.mouseClick(window.chat_panel.send_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: len(window.chat_panel.bubbles) == 1, timeout=3000)

        service.apply_move(Participant.HUMAN, "7g7f")
        service.apply_move(Participant.AGENT, "3c3d", comment="角道を開けて受けて立ちます。")
        service.send_chat(Participant.AGENT, "じっくり指しましょう。")
        qtbot.waitUntil(lambda: len(window.chat_panel.bubbles) == 3, timeout=3000)

        bubbles = window.chat_panel.bubbles
        rows = window.chat_panel.bubble_rows

        # ユーザー発言: 右寄せ・bubbleRole="human"・指し手タグなし
        assert bubbles[0].bubble_role == "human"
        assert bubbles[0].property("bubbleRole") == "human"
        assert rows[0].property("bubbleAlign") == "right"
        assert bubbles[0].sender_label.text() == "あなた"
        assert bubbles[0].body_label.text() == "よろしくお願いします！"
        assert bubbles[0].move_tag_label is None

        # AI 指し手コメント: 左寄せ・bubbleRole="agent"・指し手タグ表示
        assert bubbles[1].bubble_role == "agent"
        assert bubbles[1].property("bubbleRole") == "agent"
        assert rows[1].property("bubbleAlign") == "left"
        assert bubbles[1].sender_label.text() == "AI エージェント"
        assert bubbles[1].move_tag_label is not None
        assert bubbles[1].move_tag_label.text() == "指し手: △3四歩(3三)"
        assert "3c3d" not in bubbles[1].move_tag_label.text()
        assert bubbles[1].body_label.text() == "角道を開けて受けて立ちます。"

        # AI 通常チャット: 左寄せ・指し手タグなし
        assert bubbles[2].bubble_role == "agent"
        assert rows[2].property("bubbleAlign") == "left"
        assert bubbles[2].move_tag_label is None
        assert bubbles[2].body_label.text() == "じっくり指しましょう。"

        # 実際の幾何配置でも右寄せバブルが左寄せバブルより右側に寄っていること
        QApplication.processEvents()
        assert bubbles[0].geometry().left() > bubbles[1].geometry().left()

        # 複数件追加時に最下部へ自動スクロールすること
        for idx in range(15):
            service.send_chat(Participant.AGENT, f"自動スクロール確認メッセージ {idx}")
        qtbot.waitUntil(lambda: len(window.chat_panel.bubbles) == 18, timeout=3000)
        qtbot.waitUntil(
            lambda: (
                window.chat_panel._scroll.verticalScrollBar().maximum() > 0
                and window.chat_panel._scroll.verticalScrollBar().value()
                == window.chat_panel._scroll.verticalScrollBar().maximum()
            ),
            timeout=3000,
        )

        # ユーザー手動スクロール後は自動追従が解除され、最下部へ強制移動しないこと
        scrollbar = window.chat_panel._scroll.verticalScrollBar()
        max_before = scrollbar.maximum()
        scrollbar.triggerAction(QAbstractSlider.SliderAction.SliderPageStepSub)
        scrolled_up_pos = scrollbar.value()
        assert scrolled_up_pos < max_before
        assert window.chat_panel._pending_scroll_to_bottom is False

        window.chat_panel._scroll_to_bottom()
        window.chat_panel._on_scroll_range_changed(0, max_before + 40)
        assert scrollbar.value() == scrolled_up_pos
        assert not window.chat_panel.grab().isNull()
    finally:
        window.close()


def test_game_over_overlay_actions_dismiss_guard_and_resize_follow(qtbot: Any) -> None:
    """終局リザルトオーバーレイの表示・3ボタン動作・閉じた後の再表示抑止・リサイズ追従を検証する."""
    service = GameApplicationService()
    chosen_turns: list[Turn | None] = []

    def fake_new_game_chooser(_parent: QWidget | None, _default: Turn) -> Turn | None:
        return chosen_turns.pop(0) if chosen_turns else Turn.SENTE

    window = ShogiMainWindow(
        service,
        confirm_callback=lambda *_args: True,
        new_game_chooser=fake_new_game_chooser,
    )
    qtbot.addWidget(window)
    window.show()
    qtbot.mouseClick(window.home_view.normal_mode_card, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(window.home_view.next_to_confirm_button, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(window.home_view.start_game_button, Qt.MouseButton.LeftButton)
    assert window.is_game_view_active

    try:
        # 引き分け・人間勝利・AI 勝利の見出し整形単体検証
        assert "あなたの勝ち！" in format_overlay_headline_ja(
            GameResult(winner=Turn.SENTE, reason=GameEndReason.CHECKMATE),
            human_turn=Turn.SENTE,
        )
        assert "AI エージェントの勝ち" in format_overlay_headline_ja(
            GameResult(winner=Turn.GOTE, reason=GameEndReason.RESIGNATION),
            human_turn=Turn.SENTE,
        )
        assert "引き分け" in format_overlay_headline_ja(
            GameResult(winner=None, reason=GameEndReason.REPETITION),
            human_turn=Turn.SENTE,
        )

        # 1. 2 手進めて AI 投了（人間の勝ち）で終局 → オーバーレイが表示される
        service.apply_move(Participant.HUMAN, "7g7f")
        service.apply_move(Participant.AGENT, "3c3d")
        service.resign(Participant.AGENT, comment="参りました。")

        qtbot.waitUntil(lambda: window.game_over_overlay.isVisible(), timeout=3000)
        overlay: GameOverOverlay = window.game_over_overlay
        assert "あなたの勝ち！" in overlay.headline_label.text()
        assert "先手勝利" in overlay.headline_label.text()
        assert "投了" in overlay.reason_label.text()
        assert "2手" in overlay.move_count_label.text()
        assert overlay.geometry() == window.game_view.rect()

        # 親リサイズ（最大化相当）へオーバーレイが全面追従すること
        window.resize(1600, 960)
        QApplication.processEvents()
        assert overlay.geometry() == window.game_view.rect()
        assert not overlay.grab().isNull()

        # 2. 「閉じる」押下でオーバーレイ非表示 → 終局後にチャットを受信しても再表示されないこと
        qtbot.mouseClick(overlay.close_button, Qt.MouseButton.LeftButton)
        assert not overlay.isVisible()
        assert window.result_banner.isVisible()

        service.send_chat(Participant.AGENT, "対局ありがとうございました！")
        qtbot.waitUntil(lambda: len(window.chat_panel.messages) == 2, timeout=3000)
        QApplication.processEvents()
        assert not overlay.isVisible()

        # 3. 再度新規対局 → 終局時にオーバーレイ再表示、「もう一度対局する」で再戦開始
        chosen_turns.append(Turn.SENTE)
        qtbot.mouseClick(window.new_game_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: not window.result_banner.isVisible(), timeout=3000)
        assert not overlay.isVisible()

        service.resign(Participant.HUMAN)
        qtbot.waitUntil(lambda: overlay.isVisible(), timeout=3000)
        assert "AI エージェントの勝ち" in overlay.headline_label.text()
        assert "後手勝利" in overlay.headline_label.text()

        # 新規対局ダイアログをキャンセルした場合はオーバーレイが残る
        chosen_turns.append(None)
        qtbot.mouseClick(overlay.rematch_button, Qt.MouseButton.LeftButton)
        assert overlay.isVisible()

        # 新規対局を確定すると再戦が始まりオーバーレイが自動で閉じる
        chosen_turns.append(Turn.GOTE)
        qtbot.mouseClick(overlay.rematch_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: not overlay.isVisible(), timeout=3000)
        assert service.get_snapshot().human_turn is Turn.GOTE
        assert not service.get_snapshot().is_finished

        # 4. チャット入力欄へフォーカス中に終局しても、オーバーレイへフォーカスが移り
        #    QApplication.focusWidget() への Escape で閉じ、背面入力欄へキーが漏れないこと
        window.activateWindow()
        window.chat_panel.input_edit.clear()
        window.chat_panel.input_edit.setFocus()
        QApplication.processEvents()
        assert QApplication.focusWidget() is window.chat_panel.input_edit

        service.resign(Participant.HUMAN)
        qtbot.waitUntil(lambda: overlay.isVisible(), timeout=3000)
        QApplication.processEvents()
        focused = QApplication.focusWidget()
        assert focused is overlay

        # オーバーレイ表示中の文字キー入力は背面のチャット入力欄へ漏れないこと
        qtbot.keyClick(focused, Qt.Key.Key_A)
        assert window.chat_panel.input_edit.text() == ""

        # QApplication.focusWidget() への Escape 送出でオーバーレイが閉じること
        qtbot.keyClick(focused, Qt.Key.Key_Escape)
        assert not overlay.isVisible()

        # ホーム画面表示中に終局→対局画面へ切り替えたときもオーバーレイへフォーカスが移ること
        overlay.show_result(
            GameResult(winner=Turn.SENTE, reason=GameEndReason.RESIGNATION),
            human_turn=Turn.GOTE,
            move_count=0,
        )
        window.show_home_view()
        window.home_view.normal_mode_card.setFocus()
        QApplication.processEvents()
        window.show_game_view()
        QApplication.processEvents()
        assert overlay.isVisible()
        assert QApplication.focusWidget() is overlay

        qtbot.mouseClick(overlay.home_button, Qt.MouseButton.LeftButton)
        assert not overlay.isVisible()
        assert window.is_home_view_active
        assert not window.home_view.resume_game_button.isVisible()
    finally:
        window.close()


def test_game_view_responsive_two_column_ratio_and_maximized_board_scaling(qtbot: Any) -> None:
    """通常サイズ〜最大化（1920×1080）で 2 カラム比率（約 58:42）と盤面拡大・駒台整列を検証する."""
    service = GameApplicationService()
    window = ShogiMainWindow(service)
    qtbot.addWidget(window)
    window.show()
    window.show_game_view()
    QApplication.processEvents()

    try:
        # 1. 標準サイズ（1120×760）の盤面サイズを記録
        window.resize(1120, 760)
        QApplication.processEvents()
        normal_board_w = window.board_widget.board_rect().width()
        assert normal_board_w > 300

        # 2. 最大化相当（1920×1080）へリサイズ
        window.resize(1920, 1080)
        QApplication.processEvents()

        left_w = window.board_column.width()
        right_w = window.chat_panel.width()
        total_w = left_w + right_w
        assert total_w > 0
        left_ratio = left_w / total_w
        assert 0.54 <= left_ratio <= 0.62, f"Expected ~58% left column, got {left_ratio:.3f}"

        # 将棋盤が stretch=1 で通常サイズより大きく拡大されていること
        max_board_rect = window.board_widget.board_rect()
        assert max_board_rect.width() > normal_board_w * 1.25
        assert window.board_widget.height() > 700

        # 上下駒台が盤面描画幅に合わせて整列していること（許容誤差 ±8px）
        assert abs(window.agent_captured_widget.width() - round(max_board_rect.width())) <= 8
        assert abs(window.human_captured_widget.width() - round(max_board_rect.width())) <= 8

        # 描画クラッシュなくキャプチャできること
        assert not window.grab().isNull()
    finally:
        window.close()


def test_chat_avatar_click_opens_read_only_profile_modal_without_disturbing_game(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    """カスタム立ち絵設定後のチャット丸形アイコン・駒台連動・閲覧専用モーダル・対局非干渉を検証する."""
    from PySide6.QtGui import QColor, QImage

    from shogi_mcp.application import (
        PERSONA_ID_ALICE,
        PERSONA_ID_CUSTOM,
        AvatarCropRect,
        PersonaSettingsStore,
        get_preset_persona,
    )
    from shogi_mcp.gui import AvatarCropDialog

    store = PersonaSettingsStore(base_dir=tmp_path / "e2e_persona_store")
    # 上半分が青（顔領域）、下半分が緑（胴体領域）の立ち絵を生成
    standing_src = tmp_path / "custom_standing.png"
    img = QImage(300, 400, QImage.Format.Format_ARGB32)
    for y in range(200):
        for x in range(300):
            img.setPixelColor(x, y, QColor(40, 120, 230))
    for y in range(200, 400):
        for x in range(300):
            img.setPixelColor(x, y, QColor(50, 180, 90))
    assert img.save(str(standing_src))

    service = GameApplicationService()
    window = ShogiMainWindow(service, persona_store=store)
    qtbot.addWidget(window)
    window.show()

    try:
        selector = window.home_view.persona_selector
        selector._image_file_picker = lambda _parent: str(standing_src)

        def _crop_top_blue(
            _parent: QWidget,
            src: QImage,
            _init: AvatarCropRect,
        ) -> tuple[AvatarCropRect, QImage] | None:
            dlg = AvatarCropDialog(
                src, initial_crop=AvatarCropRect(0.0, -1.0, 2.0), output_size=128
            )
            qtbot.addWidget(dlg)
            qtbot.mouseClick(dlg.confirm_button, Qt.MouseButton.LeftButton)
            assert dlg.cropped_avatar_image is not None
            return (dlg.current_crop, dlg.cropped_avatar_image)

        selector._crop_dialog_runner = _crop_top_blue

        # 1. ホーム画面ウィザード Step 2 で実ボタン導線（edit_custom_button）から設定し開始
        from unittest.mock import patch

        from shogi_mcp.gui import CustomPersonaDialog

        window.home_view.go_to_step(1)
        qtbot.mouseClick(selector.persona_buttons[PERSONA_ID_CUSTOM], Qt.MouseButton.LeftButton)

        def _exec_save_custom(dlg: CustomPersonaDialog) -> int:
            dlg.name_edit.setText("翠の棋士")
            dlg.profile_edit.setPlainText("穏やかに一手ずつ語りかける師匠。")
            qtbot.mouseClick(dlg.select_standing_button, Qt.MouseButton.LeftButton)
            qtbot.mouseClick(dlg.save_button, Qt.MouseButton.LeftButton)
            return dlg.result()

        with patch.object(CustomPersonaDialog, "exec", _exec_save_custom):
            qtbot.mouseClick(selector.edit_custom_button, Qt.MouseButton.LeftButton)

        qtbot.mouseClick(window.home_view.next_to_confirm_button, Qt.MouseButton.LeftButton)
        qtbot.mouseClick(window.home_view.start_game_button, Qt.MouseButton.LeftButton)
        assert window.is_game_view_active

        # 2. 対局画面の相手駒台およびチャットヘッダーへキャラ名・アイコンが反映されていること
        assert "翠の棋士" in window.agent_captured_widget.title_text
        assert window.agent_captured_widget.persona_avatar_button.isVisible()
        assert window.chat_panel.header_persona_button.text() == "翠の棋士"

        # 3. 1 手進め＋AI 発言を追加し、吹き出し横丸形アイコン（上部青クロップ）を確認
        service.apply_move(Participant.HUMAN, "7g7f")
        service.apply_move(Participant.AGENT, "3c3d", comment="では、角道を開けます。")
        qtbot.waitUntil(lambda: len(window.chat_panel.agent_avatar_buttons) == 1, timeout=3000)
        assert window.chat_panel.bubbles[0].sender_label.text() == "翠の棋士"

        avatar_img = window.chat_panel.agent_avatar_buttons[0].icon().pixmap(32, 32).toImage()
        avatar_center = avatar_img.pixelColor(avatar_img.width() // 2, avatar_img.height() // 2)
        assert avatar_center.blue() > 180 and avatar_center.green() < 160

        before_snap = service.get_snapshot()

        # 4. AI 吹き出し横アイコンをクリックして閲覧専用プロフィールモーダルを開く
        qtbot.mouseClick(window.chat_panel.agent_avatar_buttons[0], Qt.MouseButton.LeftButton)
        modal = window.active_persona_profile_dialog
        assert modal is not None
        assert modal.name_label.text() == "翠の棋士"
        assert modal.profile_label.text() == "穏やかに一手ずつ語りかける師匠。"
        # プロフィールモーダルには元の立ち絵（下半分が緑）が表示されること
        standing_img = modal.standing_label.pixmap().toImage()
        lower_px = standing_img.pixelColor(
            standing_img.width() // 2,
            int(standing_img.height() * 0.75),
        )
        assert lower_px.green() > 140 and lower_px.blue() < 130

        # 閲覧専用：編集コントロール・キャラ切替UI・「プリセット」文言が存在しないこと
        from PySide6.QtWidgets import QLineEdit, QPlainTextEdit, QPushButton

        assert modal.findChildren(QLineEdit) == []
        assert modal.findChildren(QPlainTextEdit) == []
        assert [b.text() for b in modal.findChildren(QPushButton)] == ["閉じる"]
        assert "プリセット" not in modal.profile_label.text()

        # モーダルを閉じても盤面・持ち駒・手番・対話履歴が一切変化しないこと (CN-PLAY-INV-002/003)
        qtbot.mouseClick(modal.close_button, Qt.MouseButton.LeftButton)
        assert window.active_persona_profile_dialog is None
        after_snap = service.get_snapshot()
        assert after_snap.position == before_snap.position
        assert after_snap.move_history == before_snap.move_history
        assert after_snap.chat_messages == before_snap.chat_messages

        # 5. チャットヘッダーおよび相手駒台のミニアイコンからもモーダルが開き、
        #    サービス側からの persona_changed も即時同期されること
        alice = get_preset_persona(PERSONA_ID_ALICE)
        service.set_persona(alice)
        qtbot.waitUntil(
            lambda: window.chat_panel.header_persona_button.text() == "アリス・白鷺",
            timeout=3000,
        )
        assert "アリス・白鷺" in window.agent_captured_widget.title_text
        assert window.chat_panel.bubbles[0].sender_label.text() == "アリス・白鷺"

        qtbot.mouseClick(
            window.agent_captured_widget.persona_avatar_button, Qt.MouseButton.LeftButton
        )
        modal2 = window.active_persona_profile_dialog
        assert modal2 is not None
        assert modal2.name_label.text() == "アリス・白鷺"
        assert modal2.profile_label.text() == alice.profile_text
        assert alice.instruction_prompt not in modal2.profile_label.text()
        qtbot.mouseClick(modal2.close_button, Qt.MouseButton.LeftButton)

        # 6. ホーム画面へ戻ってカスタムへ切替え、下半分（緑）へ再トリミングした際に
        #    同一パス上書きでもチャットヘッダー・相手駒台アイコンが緑へ更新されること
        qtbot.mouseClick(window.back_to_home_button, Qt.MouseButton.LeftButton)
        assert window.home_view.current_step == 0
        window.home_view.go_to_step(1)
        qtbot.mouseClick(selector.persona_buttons[PERSONA_ID_CUSTOM], Qt.MouseButton.LeftButton)

        def _crop_bottom_green(
            _parent: QWidget,
            src: QImage,
            _init: AvatarCropRect,
        ) -> tuple[AvatarCropRect, QImage] | None:
            dlg = AvatarCropDialog(src, initial_crop=AvatarCropRect(0.0, 1.0, 2.0), output_size=128)
            qtbot.addWidget(dlg)
            qtbot.mouseClick(dlg.confirm_button, Qt.MouseButton.LeftButton)
            assert dlg.cropped_avatar_image is not None
            return (dlg.current_crop, dlg.cropped_avatar_image)

        selector._crop_dialog_runner = _crop_bottom_green

        def _exec_recrop(dlg: CustomPersonaDialog) -> int:
            qtbot.mouseClick(dlg.adjust_crop_button, Qt.MouseButton.LeftButton)
            qtbot.mouseClick(dlg.save_button, Qt.MouseButton.LeftButton)
            return dlg.result()

        with patch.object(CustomPersonaDialog, "exec", _exec_recrop):
            qtbot.mouseClick(selector.edit_custom_button, Qt.MouseButton.LeftButton)

        header_img = window.chat_panel.header_persona_button.icon().pixmap(26, 26).toImage()
        header_center = header_img.pixelColor(header_img.width() // 2, header_img.height() // 2)
        assert header_center.green() > 140 and header_center.blue() < 130
        komadai_img = (
            window.agent_captured_widget.persona_avatar_button.icon().pixmap(20, 20).toImage()
        )
        komadai_center = komadai_img.pixelColor(
            komadai_img.width() // 2,
            komadai_img.height() // 2,
        )
        assert komadai_center.green() > 140 and komadai_center.blue() < 130
    finally:
        window.close()


def test_main_window_ensure_visible_on_screen_prevents_offscreen_titlebar(qtbot: Any) -> None:
    """異種 DPI 等で画面外座標（負の left/top）へ出た場合も利用可能領域内へ安全補正されること."""
    from PySide6.QtCore import QRect

    service = GameApplicationService()
    window = ShogiMainWindow(service)
    qtbot.addWidget(window)
    window.show()
    QApplication.processEvents()

    try:
        # 1. 初回表示時にタイトルバーを含む外枠が利用可能領域外（負座標）になっていないこと
        screen = window.screen() or QApplication.primaryScreen()
        assert screen is not None
        avail = screen.availableGeometry()
        assert window.frameGeometry().top() >= avail.top()
        assert window.frameGeometry().left() >= avail.left()

        # 2. 画面外（left=-488, top=-31 相当）へずれた状態からクランプ補正で確実に画面内へ戻ること
        mock_avail = QRect(0, 0, 1920, 1032)
        window.move(-488, -31)
        window.ensure_visible_on_screen(
            center=False,
            resize_to_fit=False,
            available_geometry=mock_avail,
        )
        assert window.frameGeometry().left() >= mock_avail.left()
        assert window.frameGeometry().top() >= mock_avail.top()

        # 3. 狭小スクリーン指定時は利用可能サイズへ収縮しつつ中央配置されること
        small_avail = QRect(1920, 0, 960, 640)
        window.resize(1120, 760)
        window.ensure_visible_on_screen(
            center=True,
            resize_to_fit=True,
            available_geometry=small_avail,
        )
        assert window.width() <= small_avail.width()
        assert window.height() <= small_avail.height()
        assert window.frameGeometry().left() >= small_avail.left()
        assert window.frameGeometry().top() >= small_avail.top()
    finally:
        window.close()


def test_main_window_last_move_japanese_display_and_resign_preservation(qtbot: Any) -> None:
    """0 手目・通常手・成り手・投了終局後を通じてヘッダー直前手が日本語表記で表示されること."""
    service = GameApplicationService()
    window = ShogiMainWindow(
        service,
        confirm_callback=lambda *_args: True,
    )
    qtbot.addWidget(window)
    window.show()
    window.show_game_view()

    try:
        # 0 手目（直前手なし）は「直前手」を含まない
        assert window.move_info_label.text() == "0手目 · あなた=先手"
        assert "直前手" not in window.move_info_label.text()

        # 1 手目: 先手 7g7f -> ▲7六歩(7七)
        service.apply_move(Participant.HUMAN, "7g7f")
        qtbot.waitUntil(
            lambda: window.move_info_label.text() == "1手目 · あなた=先手 · 直前手 ▲7六歩(7七)",
            timeout=3000,
        )

        # 2 手目: 後手 3c3d -> △3四歩(3三)
        service.apply_move(Participant.AGENT, "3c3d", comment="角道を開けます。")
        qtbot.waitUntil(
            lambda: (
                window.move_info_label.text() == "2手目 · あなた=先手 · 直前手 △3四歩(3三)"
                and len(window.chat_panel.bubbles) == 1
            ),
            timeout=3000,
        )
        assert window.chat_panel.bubbles[0].move_tag_label is not None
        assert window.chat_panel.bubbles[0].move_tag_label.text() == "指し手: △3四歩(3三)"

        # 3 手目: 先手 8h2b+ -> ▲2二角成(8八)
        service.apply_move(Participant.HUMAN, "8h2b+")
        qtbot.waitUntil(
            lambda: window.move_info_label.text() == "3手目 · あなた=先手 · 直前手 ▲2二角成(8八)",
            timeout=3000,
        )

        # 投了後も直前手 ▲2二角成(8八) が崩れず維持されること
        service.resign(Participant.AGENT)
        qtbot.waitUntil(lambda: window.result_banner.isVisible(), timeout=3000)
        assert window.move_info_label.text() == "3手目 · あなた=先手 · 直前手 ▲2二角成(8八)"
    finally:
        window.close()


def test_post_game_comment_hybrid_connected_and_no_double_speak(qtbot: Any) -> None:
    """AI 接続済み終局 -> ローディング -> 感想到着で差し替え・タイマー停止・二重再生なし."""
    from unittest.mock import patch

    from shogi_mcp.application import PERSONA_ID_ALICE, get_preset_persona

    alice = get_preset_persona(PERSONA_ID_ALICE)
    service = GameApplicationService(initial_human_turn=Turn.SENTE, initial_persona=alice)
    connected = McpConnectionInfo(
        running=True,
        host="127.0.0.1",
        port=8765,
        endpoint_url="http://127.0.0.1:8765/mcp",
        agent_connected=True,
        connected_client_name="TestClient",
    )
    window = ShogiMainWindow(service, mcp_info=connected, confirm_callback=lambda *_args: True)
    qtbot.addWidget(window)
    window.show()
    window.show_game_view()

    try:
        speak_calls: list[str] = []

        def _fake_speak(text: str, **_kwargs: Any) -> int:
            speak_calls.append(text)
            return len(speak_calls)

        with patch.object(window._voice_controller, "speak", side_effect=_fake_speak):
            service.resign(Participant.AGENT)
            qtbot.waitUntil(lambda: window.game_over_overlay.isVisible(), timeout=3000)

            assert window.game_over_overlay.is_review_waiting is True
            assert window._review_fallback_timer.isActive()
            assert window.game_over_overlay.persona_name_label.text() == alice.display_name

            ai_comment = "くっ……今日はたまたま譲って差し上げただけですわ！"
            service.send_chat(Participant.AGENT, ai_comment)
            qtbot.waitUntil(
                lambda: window.game_over_overlay.current_review_text == ai_comment,
                timeout=3000,
            )

            assert window.game_over_overlay.is_review_waiting is False
            assert not window._review_fallback_timer.isActive()
            assert any(m.text == ai_comment for m in window.chat_panel.messages)
            assert speak_calls == [ai_comment]

            # 同一メッセージの再通知・終局再通知でも二重再生されないこと
            window._on_chat_added(window.chat_panel.messages[-1])
            window._on_game_finished(service.get_snapshot())
            assert speak_calls == [ai_comment]
    finally:
        window.close()


def test_post_game_comment_timeout_fallback_and_late_arrival_policy(qtbot: Any) -> None:
    """AI 接続済みで無応答時は定型フォールバックへ遷移し、遅延感想で音声を割り込まない."""
    from unittest.mock import patch

    from shogi_mcp.application import (
        PERSONA_ID_KANADE,
        get_post_game_fallback_comment,
        get_preset_persona,
    )

    kanade = get_preset_persona(PERSONA_ID_KANADE)
    service = GameApplicationService(initial_human_turn=Turn.SENTE, initial_persona=kanade)
    connected = McpConnectionInfo(
        running=True,
        host="127.0.0.1",
        port=8765,
        endpoint_url="http://127.0.0.1:8765/mcp",
        agent_connected=True,
        connected_client_name="TestClient",
    )
    window = ShogiMainWindow(service, mcp_info=connected, confirm_callback=lambda *_args: True)
    qtbot.addWidget(window)
    window.show()
    window.show_game_view()

    try:
        speak_calls: list[str] = []

        def _fake_speak(text: str, **_kwargs: Any) -> int:
            speak_calls.append(text)
            return len(speak_calls)

        with patch.object(window._voice_controller, "speak", side_effect=_fake_speak):
            finished = service.resign(Participant.AGENT)
            qtbot.waitUntil(lambda: window.game_over_overlay.isVisible(), timeout=3000)
            assert window.game_over_overlay.is_review_waiting is True

            # タイムアウト発火をシミュレート
            window._review_fallback_timer.stop()
            window._on_review_fallback_timeout()

            expected_fallback = get_post_game_fallback_comment(
                kanade,
                finished.result,
                human_turn=Turn.SENTE,
            )
            assert window.game_over_overlay.is_review_waiting is False
            assert window.game_over_overlay.current_review_text == expected_fallback
            assert window._review_voice_delay_timer.isActive()

            # 遅延タイマー発火で定型感想が読み上げられる
            window._review_voice_delay_timer.stop()
            window._on_review_voice_delay_timeout()
            assert speak_calls == [expected_fallback]
            assert window.game_over_overlay.is_voice_playing is True

            # 再生中に遅れて届いた AI 感想はチャット記録のみ・音声割り込みなし
            late_comment = "……遅くなった。……次は、負けない。"
            service.send_chat(Participant.AGENT, late_comment)
            qtbot.waitUntil(
                lambda: any(m.text == late_comment for m in window.chat_panel.messages),
                timeout=3000,
            )
            assert speak_calls == [expected_fallback]
            assert window.game_over_overlay.current_review_text == expected_fallback

            # 再生終了後に遅れて届いた AI 感想は音声再生なしで本文のみ差し替え
            window._on_voice_synthesis_finished(1)
            assert not window.game_over_overlay.is_voice_playing
            later_comment = "……もう一局、指そう。"
            service.send_chat(Participant.AGENT, later_comment)
            qtbot.waitUntil(
                lambda: window.game_over_overlay.current_review_text == later_comment,
                timeout=3000,
            )
            assert speak_calls == [expected_fallback]
    finally:
        window.close()


def test_post_game_comment_offline_dismiss_replay_and_lifecycle(qtbot: Any) -> None:
    """AI 未接続即時フォールバック・閉じた後の非再表示・読み上げ状態・終了安全停止を検証する."""
    from unittest.mock import patch

    from shogi_mcp.application import (
        PERSONA_ID_SEBASTIAN,
        get_post_game_fallback_comment,
        get_preset_persona,
    )

    sebastian = get_preset_persona(PERSONA_ID_SEBASTIAN)
    service = GameApplicationService(initial_human_turn=Turn.SENTE, initial_persona=sebastian)
    offline = McpConnectionInfo(
        running=True,
        host="127.0.0.1",
        port=8765,
        endpoint_url="http://127.0.0.1:8765/mcp",
        agent_connected=False,
    )
    window = ShogiMainWindow(
        service,
        mcp_info=offline,
        confirm_callback=lambda *_args: True,
        new_game_chooser=lambda *_args: Turn.SENTE,
    )
    qtbot.addWidget(window)
    window.show()
    window.show_game_view()

    try:
        speak_calls: list[str] = []

        def _fake_speak(text: str, **_kwargs: Any) -> int:
            speak_calls.append(text)
            return len(speak_calls)

        with (
            patch.object(window._voice_controller, "speak", side_effect=_fake_speak),
            patch.object(window._voice_controller, "cancel") as mock_cancel,
        ):
            # 1. AI 未接続終局 -> ローディングを経ず即座に定型感想
            finished = service.resign(Participant.AGENT)
            qtbot.waitUntil(lambda: window.game_over_overlay.isVisible(), timeout=3000)
            expected = get_post_game_fallback_comment(
                sebastian,
                finished.result,
                human_turn=Turn.SENTE,
            )
            assert not window.game_over_overlay.is_review_waiting
            assert not window._review_fallback_timer.isActive()
            assert window.game_over_overlay.current_review_text == expected
            assert window._review_voice_delay_timer.isActive()

            # 2. 「読み上げ」ボタン押下で即時再生＆チャンク間ギャップでチラつかない
            qtbot.mouseClick(window.game_over_overlay.voice_button, Qt.MouseButton.LeftButton)
            assert speak_calls == [expected]
            assert not window._review_voice_delay_timer.isActive()
            assert window.game_over_overlay.is_voice_playing is True

            # 1 文目再生終了時に合成継続中であれば「再生中」を維持
            window._on_voice_playback_finished()
            assert window.game_over_overlay.is_voice_playing is True

            # 合成完了後でも次チャンク再生中 (is_voice_playing=True) なら「再生中」を維持
            window._audio_manager._is_voice_playing = True
            window._on_voice_synthesis_finished(1)
            assert window.game_over_overlay.is_voice_playing is True
            window._on_voice_playback_finished()
            assert window.game_over_overlay.is_voice_playing is True

            # 合成完了・再生完了で「読み上げ」へ復帰
            window._audio_manager._is_voice_playing = False
            window._on_voice_playback_finished()
            assert window.game_over_overlay.is_voice_playing is False

            # 3. 再生中ボタン押下で停止
            qtbot.mouseClick(window.game_over_overlay.voice_button, Qt.MouseButton.LeftButton)
            assert window.game_over_overlay.is_voice_playing is True
            cancel_before = mock_cancel.call_count
            qtbot.mouseClick(window.game_over_overlay.voice_button, Qt.MouseButton.LeftButton)
            assert not window.game_over_overlay.is_voice_playing
            assert mock_cancel.call_count >= cancel_before + 1

            # 4. 「閉じる」後に AI 感想が届いてもオーバーレイが再表示されない
            qtbot.mouseClick(window.game_over_overlay.close_button, Qt.MouseButton.LeftButton)
            assert not window.game_over_overlay.isVisible()
            service.send_chat(Participant.AGENT, "お見事でございました。")
            qtbot.waitUntil(
                lambda: any(m.text == "お見事でございました。" for m in window.chat_panel.messages),
                timeout=3000,
            )
            assert not window.game_over_overlay.isVisible()

            # 5. 新規対局・ホーム復帰で遅延タイマーおよび状態が安全リセットされる
            service.start_new_game(human_turn=Turn.SENTE, force=True)
            qtbot.waitUntil(lambda: not window.result_banner.isVisible(), timeout=3000)
            assert not window._review_fallback_timer.isActive()
            assert not window._review_voice_delay_timer.isActive()

            # AI 接続中へ戻して終局し、ホーム復帰でタイマーが停止することを確認
            window.update_mcp_connection_info(
                McpConnectionInfo(
                    running=True,
                    host="127.0.0.1",
                    port=8765,
                    endpoint_url="http://127.0.0.1:8765/mcp",
                    agent_connected=True,
                    connected_client_name="TestClient",
                )
            )
            service.resign(Participant.AGENT)
            qtbot.waitUntil(lambda: window._review_fallback_timer.isActive(), timeout=3000)
            window.show_home_view()
            assert not window._review_fallback_timer.isActive()
            assert not window._review_voice_delay_timer.isActive()
            assert window._review_wait_game_id is None
            assert not window.game_over_overlay.is_review_waiting

            # 6. AI 未接続時のコメント付き終局手では遅延定型読み上げタイマーが停止される
            window.update_mcp_connection_info(offline)
            service.start_new_game(human_turn=Turn.SENTE, force=True)
            qtbot.waitUntil(lambda: not window.result_banner.isVisible(), timeout=3000)
            window.show_game_view()
            speak_calls.clear()
            service.resign(Participant.AGENT, comment="見事な一局でございました。")
            qtbot.waitUntil(
                lambda: any(
                    m.text == "見事な一局でございました。" for m in window.chat_panel.messages
                ),
                timeout=3000,
            )
            assert not window._review_voice_delay_timer.isActive()
            assert speak_calls == ["見事な一局でございました。"]
    finally:
        window.close()
        assert not window._review_fallback_timer.isActive()
        assert not window._review_voice_delay_timer.isActive()
