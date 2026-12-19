"""内蔵 Rust 将棋エンジン統合 MCP ツール (`analyze_position`) の結合テスト (#93)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client

from shogi_mcp.application import GameApplicationService, StrengthLevel
from shogi_mcp.domain import Turn
from shogi_mcp.engine import UsiEngineClient
from shogi_mcp.mcp_server import EmbeddedMcpServer

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _extract_payload(call_result: Any) -> dict[str, Any]:
    """MCP CallToolResult から構造化 JSON ペイロードを取り出す."""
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


@pytest.fixture(scope="module")
def rust_engine_exe() -> Path:
    """テスト用の `shogi-mcp-engine` バイナリをビルドしてパスを返す."""
    manifest = PROJECT_ROOT / "engine" / "Cargo.toml"
    exe_name = "shogi-mcp-engine.exe" if Path("C:/").exists() else "shogi-mcp-engine"
    release_exe = PROJECT_ROOT / "engine" / "target" / "release" / exe_name
    if release_exe.is_file():
        return release_exe

    proc = subprocess.run(
        ["cargo", "build", "--manifest-path", str(manifest)],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )
    assert proc.returncode == 0, f"cargo build 失敗:\n{proc.stderr}"
    debug_exe = PROJECT_ROOT / "engine" / "target" / "debug" / exe_name
    assert debug_exe.is_file()
    return debug_exe


async def test_mcp_analyze_position_with_real_rust_engine_and_levels(
    rust_engine_exe: Path,
) -> None:
    """実 Rust エンジン接続時に `get_game_state` と `analyze_position` が全強さで動作すること."""
    engine_client = UsiEngineClient(executable_path=rust_engine_exe)
    svc = GameApplicationService(
        initial_human_turn=Turn.GOTE,
        initial_strength_level=StrengthLevel.TAKE,
        engine_analyzer=engine_client,
    )
    try:
        with EmbeddedMcpServer(svc, host="127.0.0.1", port=0) as server:
            async with (
                streamable_http_client(server.endpoint_url) as (read_stream, write_stream),
                ClientSession(read_stream, write_stream) as session,
            ):
                await session.initialize()

                # get_game_state に現在の強さレベルが含まれること (CN-MCP-002)
                state_before = _extract_payload(await session.call_tool("get_game_state", {}))
                assert state_before["strength_level"] == "take"
                assert "竹" in state_before["strength_level_ja"]
                assert state_before["strength_level_info"]["level"] == "take"

                legal_res = _extract_payload(await session.call_tool("get_legal_moves", {}))
                legal_set = set(legal_res["legal_moves"])

                # 梅・竹・松それぞれで読み取り専用解析が成功し、全候補手が合法手であること
                for level in (StrengthLevel.UME, StrengthLevel.TAKE, StrengthLevel.MATSU):
                    svc.set_strength_level(level)
                    analysis = _extract_payload(
                        await session.call_tool(
                            "analyze_position",
                            {"multi_pv": 3, "movetime_ms": 250},
                        )
                    )
                    assert analysis["available"] is True
                    assert analysis["strength_level"] == level.value
                    assert analysis["candidates_count"] >= 1
                    assert analysis["best_move"] in legal_set
                    for cand in analysis["candidates"]:
                        assert cand["move_usi"] in legal_set
                        assert isinstance(cand["move_ja"], str) and cand["move_ja"]
                        assert cand["score_cp"] is not None or cand["mate_plies"] is not None
                        assert len(cand["pv"]) >= 1

                # analyze_position が盤面・手数・手番・対話履歴を一切変更しないこと (CN-MCP-INV-005)
                state_after = _extract_payload(await session.call_tool("get_game_state", {}))
                assert state_after["sfen"] == state_before["sfen"]
                assert state_after["move_number"] == state_before["move_number"]
                assert state_after["turn"] == state_before["turn"]
                assert state_after["recent_chat"] == state_before["recent_chat"]

                # 不正パラメータ時はエラーペイロードを返し盤面不変
                bad_pv = _extract_payload(
                    await session.call_tool("analyze_position", {"multi_pv": 99})
                )
                assert bad_pv["available"] is False
                assert bad_pv["error_code"] == "invalid_parameter"

                assert engine_client.is_running is True
    finally:
        svc.shutdown()

    # shutdown 後にエンジン子プロセスが確実に終了・回収されていること (CN-ENG-INV-004)
    assert engine_client.is_running is False


async def test_mcp_analyze_position_fallback_when_engine_unavailable(tmp_path: Path) -> None:
    """エンジン未存在時にフォールバック合法手を返し、通常対局を継続できること (CN-ENG-006)."""
    missing_client = UsiEngineClient(executable_path=tmp_path / "missing-engine.exe")
    svc = GameApplicationService(
        initial_human_turn=Turn.GOTE,
        initial_strength_level=StrengthLevel.UME,
        engine_analyzer=missing_client,
    )
    try:
        with EmbeddedMcpServer(svc, host="127.0.0.1", port=0) as server:
            async with (
                streamable_http_client(server.endpoint_url) as (read_stream, write_stream),
                ClientSession(read_stream, write_stream) as session,
            ):
                await session.initialize()

                analysis = _extract_payload(await session.call_tool("analyze_position", {}))
                assert analysis["available"] is False
                assert analysis["error_code"] == "engine_not_found"
                assert "7g7f" in analysis["fallback_legal_moves"]

                # エンジン利用不可でも通常の make_move で対局継続可能
                move_res = _extract_payload(
                    await session.call_tool("make_move", {"move_usi": "7g7f"})
                )
                assert move_res["accepted"] is True
    finally:
        svc.shutdown()
