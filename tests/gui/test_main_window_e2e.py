"""ShogiMainWindow × EmbeddedMcpServer × 公式 MCP ClientSession の GUI 統合 E2E テスト."""

from __future__ import annotations

import asyncio
import threading
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget

from shogi_mcp.application import GameApplicationService
from shogi_mcp.domain import Participant, Square, Turn
from shogi_mcp.gui import (
    McpConnectionInfo,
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
        # 1. 初期表示・MCP 状態確認 (CN-PLAY-001, CN-PLAY-007)
        assert "あなたの手番" in window.turn_status_label.text()
        assert window.turn_status_label.property("statusRole") == "human_turn"
        assert "稼働中" in window.mcp_status_widget.status_label.text()
        assert window.mcp_status_widget.url_edit.text() == mcp_server.endpoint_url
        assert f"--url {mcp_server.endpoint_url}" in window.mcp_status_widget.stdio_edit.text()

        # URL コピー動作
        qtbot.mouseClick(window.mcp_status_widget.copy_url_button, Qt.MouseButton.LeftButton)
        assert window.mcp_status_widget.feedback_label.isVisible()

        # 2. 別スレッドから公式 MCP ClientSession で wait_for_turn を開始（話しかけなし応答）
        agent_waiting_ready = threading.Event()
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
            window.board_widget.button_at(Square(file=7, rank=7)),
            Qt.MouseButton.LeftButton,
        )
        qtbot.mouseClick(
            window.board_widget.button_at(Square(file=7, rank=6)),
            Qt.MouseButton.LeftButton,
        )
        # 着手直後は応答待ち表示へ遷移し、人間盤面操作を受け付けない (CN-PLAY-INV-001)
        assert window.turn_status_label.property("statusRole") in ("agent_wait", "human_turn")

        # 4. エージェントの自動着手・コメントが追加操作なしで GUI へ反映 (CN-PLAY-003)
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
        assert window.board_widget.button_at(Square(file=3, rank=4)).text() == "▾歩"

        # 5. チャット送信が盤面・手番へ一切干渉しないこと (CN-PLAY-004, CN-PLAY-INV-003)
        sfen_before_chat = service.get_snapshot().sfen
        window.chat_panel.input_edit.setText("いい勝負にしましょう！")
        qtbot.mouseClick(window.chat_panel.send_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: len(window.chat_panel.messages) == 2, timeout=3000)
        assert window.chat_panel.messages[1].text == "いい勝負にしましょう！"
        assert window.chat_panel.messages[1].sender is Participant.HUMAN
        assert service.get_snapshot().sfen == sfen_before_chat
        assert window.turn_status_label.property("statusRole") == "human_turn"

        # 6. 対局途中の新規対局クリックでキャンセル時は進行中対局を保護 (CN-PLAY-005)
        confirm_answers.append(False)
        qtbot.mouseClick(window.new_game_button, Qt.MouseButton.LeftButton)
        assert len(service.get_snapshot().move_history) == 2

        # 7. 投了クリックで終局結果が明示され、盤面・投了ボタンが無効化 (CN-PLAY-005, 006)
        confirm_answers.append(True)
        qtbot.mouseClick(window.resign_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: window.result_banner.isVisible(), timeout=3000)
        assert "AI エージェントの勝ち" in window.result_banner_label.text()
        assert "投了" in window.result_banner_label.text()
        assert window.turn_status_label.property("statusRole") == "finished"
        assert not window.resign_button.isEnabled()

        # 8. 終局後に新規対局で後手選択 → 後手視点＆エージェント応答待ちで開始 (CN-PLAY-005)
        chosen_turns.append(Turn.GOTE)
        qtbot.mouseClick(window.new_game_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(
            lambda: (
                window.turn_status_label.property("statusRole") == "agent_wait"
                and not window.result_banner.isVisible()
            ),
            timeout=3000,
        )
        assert window.board_widget.button_at(Square(file=5, rank=1)).text() == "王"
        assert "あなた=後手" in window.move_info_label.text()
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
