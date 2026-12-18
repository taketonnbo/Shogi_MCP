"""MCP stdio ブリッジの E2E 結合テストおよびレイヤー境界テスト (CN-MCP-001, CN-MCP-005)."""

from __future__ import annotations

import ast
import json
import sys
import threading
from pathlib import Path
from typing import Any

import pytest
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from shogi_mcp.application import GameApplicationService
from shogi_mcp.domain import Participant, Turn
from shogi_mcp.mcp_server import EmbeddedMcpServer, stdio_bridge, validate_bridge_url


def _extract_payload(call_result: Any) -> dict[str, Any]:
    structured = getattr(call_result, "structured_content", None)
    if isinstance(structured, dict):
        return structured
    for item in call_result.content:
        text = getattr(item, "text", None)
        if isinstance(text, str):
            parsed = json.loads(text)
            assert isinstance(parsed, dict)
            return parsed
    raise AssertionError(f"ツール結果から JSON を取得できませんでした: {call_result!r}")


def test_validate_bridge_url_enforces_loopback_by_default() -> None:
    """stdio ブリッジ接続先 URL が既定でループバックのみ許可されること (CN-APP-INV-002)."""
    assert validate_bridge_url("http://127.0.0.1:8765/mcp") == "http://127.0.0.1:8765/mcp"
    assert validate_bridge_url("http://localhost:8765/mcp") == "http://localhost:8765/mcp"
    assert validate_bridge_url("http://[::1]:8765/mcp") == "http://[::1]:8765/mcp"

    for bad in (
        "",
        "ftp://127.0.0.1:8765/mcp",
        "http://192.168.1.20:8765/mcp",
        "http://example.com/mcp",
    ):
        with pytest.raises(ValueError):
            validate_bridge_url(bad)

    assert (
        validate_bridge_url("http://192.168.1.20:8765/mcp", allow_external=True)
        == "http://192.168.1.20:8765/mcp"
    )
    assert stdio_bridge.main(["--url", "http://192.168.1.20:8765/mcp"]) == 2


async def test_stdio_bridge_e2e_shares_state_and_auto_handoff() -> None:
    """stdio ブリッジ経由で内蔵 HTTP サーバと同一の対局状態へ接続・自動応答できること."""
    svc = GameApplicationService(initial_human_turn=Turn.SENTE)
    with EmbeddedMcpServer(svc, host="127.0.0.1", port=0) as server:
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "shogi_mcp.mcp_server.stdio_bridge", "--url", server.endpoint_url],
        )
        async with (
            stdio_client(params) as (read_stream, write_stream),
            ClientSession(read_stream, write_stream) as session,
        ):
            await session.initialize()

            # 1. ツール一覧が Streamable HTTP サーバと一致すること
            tools = await session.list_tools()
            assert {t.name for t in tools.tools} == {
                "get_game_state",
                "get_legal_moves",
                "make_move",
                "resign",
                "wait_for_turn",
                "send_chat_message",
                "get_chat_messages",
            }

            # 2. 初期状態取得
            state0 = _extract_payload(await session.call_tool("get_game_state", {}))
            assert state0["move_number"] == 0
            assert state0["status"] == "human_turn"

            # 3. 人間が着手すると stdio 経由の wait_for_turn が自動起床する (CN-MCP-001, CN-MCP-005)
            def human_move() -> None:
                svc.send_chat(Participant.HUMAN, "stdio経由でもよろしくお願いします")
                svc.apply_move(Participant.HUMAN, "2g2f")

            timer = threading.Timer(0.15, human_move)
            timer.start()
            try:
                wait_res = _extract_payload(
                    await session.call_tool("wait_for_turn", {"timeout_sec": 5.0})
                )
            finally:
                timer.cancel()

            assert wait_res["status"] == "turn_arrived"
            assert wait_res["game_state"]["last_move"] == "2g2f"
            assert any("stdio経由" in m["text"] for m in wait_res["recent_human_messages"])

            # 4. stdio 経由でエージェントが着手すると本体側の対局状態へ即反映される
            move_res = _extract_payload(
                await session.call_tool(
                    "make_move", {"move_usi": "8c8d", "comment": "飛車先を突きます"}
                )
            )
            assert move_res["accepted"] is True
            snap = svc.get_snapshot()
            assert snap.position.move_number == 2
            assert snap.last_move is not None and snap.last_move.to_usi() == "8c8d"
            assert any("飛車先を突きます" in m.text for m in snap.chat_messages)


def test_mcp_server_layer_does_not_depend_on_gui() -> None:
    """mcp_server 層が gui 層へ直接依存していないこと (レイヤー境界規約)."""
    mcp_dir = Path(__file__).resolve().parents[2] / "src" / "shogi_mcp" / "mcp_server"
    for py_file in mcp_dir.rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith(("PySide6", "shogi_mcp.gui"))
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith(("PySide6", "shogi_mcp.gui"))
