"""MCP stdio ブリッジの E2E 結合テストおよびレイヤー境界テスト (CN-MCP-001, CN-MCP-005)."""

from __future__ import annotations

import ast
import json
import socket
import subprocess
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

# Windows 環境での実測値（無負荷 5 回計測）:
#   - サブプロセス起動（Python + MCP SDK）: 1.63〜1.99s（平均 1.80s、高負荷時 2.2〜3.7s）
#   - 未起動ポートへの接続プローブ: 2.01〜2.02s（_CONNECT_PROBE_TIMEOUT_SEC = 2.0 を消費）
#   - オフライン fail-fast 全体: 3.37〜3.48s（平均 3.43s）
#   - 上流サーバ停止後の終了検知: 2.26〜2.32s（平均 2.29s）
# 無応答ハング検知の実効性を保ちつつ、高負荷・連続実行時の誤タイムアウトを防ぐ上限を設定する。
_ESTIMATED_MAX_STARTUP_SEC = 5.0
_WAIT_TIMEOUT_MARGIN_SEC = 5.0
_OFFLINE_FAIL_FAST_TIMEOUT_SEC = (
    _ESTIMATED_MAX_STARTUP_SEC + stdio_bridge._CONNECT_PROBE_TIMEOUT_SEC + _WAIT_TIMEOUT_MARGIN_SEC
)
_UPSTREAM_STOP_EXIT_TIMEOUT_SEC = 10.0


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


def _find_unused_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_validate_bridge_url_and_env_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    """URL 検証（ループバック・大文字・ポート境界・userinfo 拒否）と環境変数既定値を検証する."""
    assert validate_bridge_url("http://127.0.0.1:8765/mcp") == "http://127.0.0.1:8765/mcp"
    assert validate_bridge_url("http://localhost:8765/mcp") == "http://localhost:8765/mcp"
    assert validate_bridge_url("HTTP://LOCALHOST:8765/mcp") == "HTTP://LOCALHOST:8765/mcp"
    assert validate_bridge_url("http://[::1]:8765/mcp") == "http://[::1]:8765/mcp"

    for bad in (
        "",
        "ftp://127.0.0.1:8765/mcp",
        "http://192.168.1.20:8765/mcp",
        "http://example.com/mcp",
        "http://127.0.0.1@evil.com:8765/mcp",
        "http://127.0.0.1:0/mcp",
        "http://127.0.0.1:65536/mcp",
        "http://127.0.0.1:abc/mcp",
    ):
        with pytest.raises(ValueError) as exc_info:
            validate_bridge_url(bad)
        # すべて明確な日本語エラーで拒否されること
        assert exc_info.value.args[0]

    assert (
        validate_bridge_url("http://192.168.1.20:8765/mcp", allow_external=True)
        == "http://192.168.1.20:8765/mcp"
    )
    assert stdio_bridge.main(["--url", "http://192.168.1.20:8765/mcp"]) == 2

    monkeypatch.setenv("SHOGI_MCP_URL", "http://127.0.0.1:9999/mcp")
    parsed = stdio_bridge.build_arg_parser().parse_args([])
    assert parsed.url == "http://127.0.0.1:9999/mcp"


def test_stdio_bridge_module_execution_emits_no_runtime_warning_and_fails_fast_when_offline() -> (
    None
):
    """python -m 実行で RuntimeWarning が出ず、未起動サーバ接続時にハングせず即エラー終了する."""
    # 1. --version 実行で stderr に RuntimeWarning が混入しないこと
    ver_proc = subprocess.run(
        [sys.executable, "-m", "shogi_mcp.mcp_server.stdio_bridge", "--version"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=10,
    )
    assert ver_proc.returncode == 0
    assert "RuntimeWarning" not in ver_proc.stderr

    # 2. サーバ未起動時は stdin が開いたままでもハングせず明確なエラーで終了コード 1 となること
    dead_port = _find_unused_local_port()
    dead_url = f"http://127.0.0.1:{dead_port}/mcp"
    proc = subprocess.Popen(
        [sys.executable, "-m", "shogi_mcp.mcp_server.stdio_bridge", "--url", dead_url],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    try:
        # stdin を閉じずに待機してもハングせず終了コード 1 で終了することを検証
        rc = proc.wait(timeout=_OFFLINE_FAIL_FAST_TIMEOUT_SEC)
        assert rc == 1
        assert proc.stdout is not None and proc.stderr is not None
        stdout_data = proc.stdout.read()
        stderr_data = proc.stderr.read()
        assert stdout_data == ""
        assert "[ERROR]" in stderr_data
        assert "TaskGroup" not in stderr_data
    finally:
        for pipe in (proc.stdin, proc.stdout, proc.stderr):
            if pipe is not None:
                pipe.close()
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=2)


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
                "analyze_position",
                "make_move",
                "resign",
                "wait_for_turn",
                "send_chat_message",
                "get_chat_messages",
                "get_review_context",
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


def test_stdio_bridge_exits_without_hang_when_upstream_server_stops() -> None:
    """稼働中の内蔵 MCP サーバ停止時に stdio ブリッジがハングせずエラー終了すること."""
    svc = GameApplicationService(initial_human_turn=Turn.SENTE)
    server = EmbeddedMcpServer(svc, host="127.0.0.1", port=0)
    url = server.start()
    proc = subprocess.Popen(
        [sys.executable, "-m", "shogi_mcp.mcp_server.stdio_bridge", "--url", url],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    try:
        # 初期化リクエストを送って実際に HTTP セッションを張った直後にサーバを停止する
        assert proc.stdin is not None and proc.stdout is not None
        init_req = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "test-client", "version": "0.1.0"},
                },
            }
        )
        proc.stdin.write(init_req + "\n")
        proc.stdin.flush()
        init_line = proc.stdout.readline()
        assert "Shogi_MCP" in init_line

        # サーバ停止（stdin は閉じない）→ 追加リクエストで切断を即検知し、
        # stdin が開いたままでもプロセス自体がハングせず終了コード 1 で終了すること
        server.stop(timeout=3.0)
        proc.stdin.write(
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}) + "\n"
        )
        proc.stdin.flush()
        rc = proc.wait(timeout=_UPSTREAM_STOP_EXIT_TIMEOUT_SEC)
        assert rc == 1
        assert proc.stderr is not None
        stderr_data = proc.stderr.read()
        assert "[ERROR]" in stderr_data
    finally:
        server.stop(timeout=2.0)
        for pipe in (proc.stdin, proc.stdout, proc.stderr):
            if pipe is not None:
                pipe.close()
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=2)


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
