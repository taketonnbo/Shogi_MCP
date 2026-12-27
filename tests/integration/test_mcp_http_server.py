"""ローカル Streamable HTTP MCP サーバの結合テスト (CN-MCP-001〜008, CN-APP-002〜003)."""

from __future__ import annotations

import asyncio
import json
import sys
import threading
from typing import Any

import pytest
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client

from shogi_mcp.application import (
    PERSONA_ID_ALICE,
    PERSONA_ID_CUSTOM,
    CustomPersonaConfig,
    GameApplicationService,
    build_custom_persona,
    get_default_persona,
    get_preset_persona,
)
from shogi_mcp.domain import GameEndReason, Participant, Turn
from shogi_mcp.mcp_server import EmbeddedMcpServer, validate_bind_host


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


def test_loopback_bind_restriction_and_exclusive_port() -> None:
    """ループバック限定・小文字正規化・同一ポート二重バインド拒否を検証する."""
    assert validate_bind_host("127.0.0.1") == "127.0.0.1"
    assert validate_bind_host("localhost") == "localhost"
    assert validate_bind_host("LOCALHOST") == "localhost"
    assert validate_bind_host("::1") == "::1"

    svc = GameApplicationService()
    for external in ("0.0.0.0", "192.168.1.10", "::"):
        with pytest.raises(ValueError):
            validate_bind_host(external)
        with pytest.raises(ValueError):
            EmbeddedMcpServer(svc, host=external, port=0)

    # 明示指定した場合のみ検証を通過する
    assert validate_bind_host("0.0.0.0", allow_external=True) == "0.0.0.0"

    # 同一ポートへの二重起動は OSError で拒否されること
    with EmbeddedMcpServer(svc, host="127.0.0.1", port=0) as first:
        second = EmbeddedMcpServer(svc, host="127.0.0.1", port=first.port)
        with pytest.raises(OSError):
            second.start()
        assert not second.is_running


async def test_mcp_http_tools_state_legal_moves_and_auto_turn_handoff() -> None:
    """実 HTTP 通信でツール一覧・状態・合法手・自動手番引き継ぎ・着手・コメントを検証する."""
    svc = GameApplicationService(initial_human_turn=Turn.SENTE)
    with EmbeddedMcpServer(svc, host="127.0.0.1", port=0) as server:
        assert server.is_running
        assert server.endpoint_url.startswith("http://127.0.0.1:")

        async with (
            streamable_http_client(server.endpoint_url) as (read_stream, write_stream),
            ClientSession(read_stream, write_stream) as session,
        ):
            await session.initialize()

            # 1. 公開ツール集合の厳密確認 (ルール違反ツールは一切公開しない CN-MCP-INV-001)
            tools_res = await session.list_tools()
            tool_names = {t.name for t in tools_res.tools}
            assert tool_names == {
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

            # 2. 初期局面状態・合法手取得 (CN-MCP-002, CN-MCP-003)
            state0 = _extract_payload(await session.call_tool("get_game_state", {}))
            assert state0["status"] == "human_turn"
            assert state0["move_number"] == 0
            assert state0["turn"] == "sente"
            assert "9  8  7  6  5  4  3  2  1" in state0["board_text"]

            legal0 = _extract_payload(await session.call_tool("get_legal_moves", {}))
            assert legal0["count"] == 30
            assert "7g7f" in legal0["legal_moves"]

            # 3. 人間手番中にエージェントが着手すると拒否され局面不変 (CN-MCP-INV-002)
            wrong_turn = _extract_payload(
                await session.call_tool("make_move", {"move_usi": "7g7f"})
            )
            assert wrong_turn["accepted"] is False
            assert wrong_turn["error_code"] == "not_your_turn"
            assert svc.get_snapshot().position.move_number == 0

            # 4. 待機中に人間がコメント付き着手すると自動引き継ぎされる (CN-MCP-005)
            def human_play() -> None:
                svc.apply_move(Participant.HUMAN, "7g7f", comment="初手7六歩でお願いします！")

            timer = threading.Timer(0.1, human_play)
            timer.start()
            try:
                wait_res = _extract_payload(
                    await session.call_tool("wait_for_turn", {"timeout_sec": 5.0})
                )
            finally:
                timer.cancel()

            assert wait_res["status"] == "turn_arrived"
            assert wait_res["game_state"]["move_number"] == 1
            assert wait_res["game_state"]["last_move"] == "7g7f"
            assert wait_res["legal_moves_count"] == 30
            assert any("初手7六歩" in m["text"] for m in wait_res["recent_human_messages"])

            # 5. 非合法手送信時のガイド付き拒否と再試行 (CN-MCP-007)
            bad_move = _extract_payload(
                await session.call_tool("make_move", {"move_usi": "3c3e", "comment": "無効手"})
            )
            assert bad_move["accepted"] is False
            assert bad_move["error_code"] == "invalid_piece_movement"
            assert "3c3d" in bad_move["legal_moves"]
            assert svc.get_snapshot().position.move_number == 1

            # 6. 合法手で再着手（コメント付き）→ 局面更新・手番を人間へ移す (CN-MCP-004)
            ok_move = _extract_payload(
                await session.call_tool(
                    "make_move", {"move_usi": "3c3d", "comment": "角道を開けます"}
                )
            )
            assert ok_move["accepted"] is True
            assert ok_move["game_state"]["move_number"] == 2
            assert ok_move["game_state"]["current_participant"] == "human"
            assert any("角道を開けます" in m["text"] for m in ok_move["game_state"]["recent_chat"])


async def test_agent_sente_auto_start_and_chat_non_interference() -> None:
    """エージェント先手時の自動初手開始およびチャット非干渉を検証する (CN-MCP-006, CN-MCP-008)."""
    svc = GameApplicationService(initial_human_turn=Turn.GOTE)
    with EmbeddedMcpServer(svc, host="127.0.0.1", port=0) as server:
        async with (
            streamable_http_client(server.endpoint_url) as (read_stream, write_stream),
            ClientSession(read_stream, write_stream) as session,
        ):
            await session.initialize()
            wait_res = _extract_payload(
                await session.call_tool("wait_for_turn", {"timeout_sec": 2.0})
            )
            assert wait_res["status"] == "turn_arrived"
            assert wait_res["game_state"]["agent_turn"] == "sente"
            assert wait_res["game_state"]["move_number"] == 0

            # チャット送信は盤面・手番を変更しない (CN-DOM-INV-005)
            before_sfen = svc.get_snapshot().sfen
            chat_res = _extract_payload(
                await session.call_tool("send_chat_message", {"message": "先手で失礼します"})
            )
            assert chat_res["accepted"] is True
            assert svc.get_snapshot().sfen == before_sfen

            msgs = _extract_payload(await session.call_tool("get_chat_messages", {"limit": 10}))
            assert msgs["count"] == 1
            assert msgs["messages"][0]["text"] == "先手で失礼します"


async def test_concurrent_mcp_moves_and_nonblocking_wait_release() -> None:
    """同時複数着手リクエストの排他制御および待機中の非ブロッキング応答・安全解除を検証する."""
    svc = GameApplicationService(initial_human_turn=Turn.SENTE)
    svc.apply_move(Participant.HUMAN, "7g7f")

    with EmbeddedMcpServer(svc, host="127.0.0.1", port=0) as server:
        async with (
            streamable_http_client(server.endpoint_url) as (read_stream, write_stream),
            ClientSession(read_stream, write_stream) as session,
        ):
            await session.initialize()

            # 1. 複数同時着手リクエストでも排他制御により 1 件のみ受理 (CN-MCP-INV-003)
            candidates = ["3c3d", "8c8d", "4c4d", "7c7d", "5c5d"]
            raw_results = await asyncio.gather(
                *[session.call_tool("make_move", {"move_usi": mv}) for mv in candidates]
            )
            payloads = [_extract_payload(r) for r in raw_results]
            assert sum(1 for p in payloads if p["accepted"] is True) == 1
            assert sum(1 for p in payloads if p["accepted"] is False) == 4
            assert svc.get_snapshot().position.move_number == 2

            # 2. wait_for_turn 待機中でも他のチャット・状態取得・投了が非ブロッキングに完了し、
            #    終局時に待機がハングせず安全解除されること (CN-MCP-008, CN-MCP-INV-004, CN-APP-003)
            wait_task = asyncio.create_task(
                session.call_tool("wait_for_turn", {"timeout_sec": 10.0})
            )
            await asyncio.sleep(0.1)

            # 待機中に別操作を実行してもブロックされない
            chat_ok = _extract_payload(
                await session.call_tool("send_chat_message", {"message": "待機中チャット"})
            )
            assert chat_ok["accepted"] is True

            # エージェント投了で終局確定し、待機タスクも安全解除される (CN-MCP-004, CN-MCP-008)
            resign_res = _extract_payload(
                await session.call_tool("resign", {"comment": "参りました"})
            )
            assert resign_res["accepted"] is True
            assert resign_res["game_state"]["status"] == "finished"
            assert resign_res["game_state"]["result"]["reason"] == GameEndReason.RESIGNATION.value

            wait_out = _extract_payload(await asyncio.wait_for(wait_task, timeout=3.0))
            assert wait_out["status"] == "game_finished"

            # 終局後の着手・二重投了は拒否される
            after_end = _extract_payload(await session.call_tool("make_move", {"move_usi": "2g2f"}))
            assert after_end["accepted"] is False
            assert after_end["error_code"] == "game_already_finished"

            second_resign = _extract_payload(await session.call_tool("resign", {}))
            assert second_resign["accepted"] is False
            assert second_resign["error_code"] == "game_already_finished"


async def test_wait_release_on_restart_timeout_validation_and_server_stop() -> None:
    """新規対局開始・タイムアウト・不正パラメータ・空チャット・アクティブ接続中停止を検証する."""
    svc = GameApplicationService(initial_human_turn=Turn.SENTE)
    server = EmbeddedMcpServer(svc, host="127.0.0.1", port=0)
    url = server.start()
    try:
        async with (
            streamable_http_client(url) as (read_stream, write_stream),
            ClientSession(read_stream, write_stream) as session,
        ):
            await session.initialize()

            # 1. 不正 timeout_sec・タイムアウト・空チャット拒否
            invalid_t = _extract_payload(
                await session.call_tool("wait_for_turn", {"timeout_sec": -1.0})
            )
            assert invalid_t["status"] == "invalid_parameter"

            timed_out = _extract_payload(
                await session.call_tool("wait_for_turn", {"timeout_sec": 0.02})
            )
            assert timed_out["status"] == "timeout"

            empty_chat = _extract_payload(
                await session.call_tool("send_chat_message", {"message": "   "})
            )
            assert empty_chat["accepted"] is False
            assert empty_chat["error_code"] == "invalid_message"

            # 2. 新規対局開始（エージェント先手）による game_restarted 安全解除
            t_restart = threading.Timer(
                0.08, lambda: svc.start_new_game(human_turn=Turn.GOTE, force=True)
            )
            t_restart.start()
            try:
                restarted = _extract_payload(
                    await session.call_tool("wait_for_turn", {"timeout_sec": 3.0})
                )
            finally:
                t_restart.cancel()
            assert restarted["status"] == "game_restarted"
            assert restarted["game_state"]["current_participant"] == "agent"

            # 人間先手へ戻してからアクティブ接続中にサーバを停止する
            svc.start_new_game(human_turn=Turn.SENTE, force=True)
            wait_task = asyncio.create_task(
                session.call_tool("wait_for_turn", {"timeout_sec": 10.0})
            )
            await asyncio.sleep(0.08)

            # 3. アクティブな SSE セッション接続中でも stop() がスレッドを確実に回収する
            await asyncio.to_thread(server.stop, timeout=3.0)
            assert not server.is_running
            assert server.port == 0

            # 待機タスクは server_shutdown 応答または接続終了例外のいずれかでハングせず終了する
            try:
                res = await asyncio.wait_for(wait_task, timeout=2.0)
                payload = _extract_payload(res)
                assert payload["status"] == "server_shutdown"
            except Exception:
                pass
    finally:
        server.stop()


async def test_embedded_mcp_server_starts_without_console_streams(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Windows GUI (console=False) 相当の sys.stdout/stderr=None 環境で起動・応答できること."""
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)

    svc = GameApplicationService(initial_human_turn=Turn.SENTE)
    with EmbeddedMcpServer(svc, host="127.0.0.1", port=0) as server:
        assert server.is_running
        async with (
            streamable_http_client(server.endpoint_url) as (read_stream, write_stream),
            ClientSession(read_stream, write_stream) as session,
        ):
            await session.initialize()
            state = _extract_payload(await session.call_tool("get_game_state", {}))
            assert state["status"] == "human_turn"
            assert state["move_number"] == 0
    assert not server.is_running


async def test_mcp_http_chat_received_during_human_turn_and_continue_wait() -> None:
    """人間の手番中のチャット送信で chat_received が即時返却され返信後に再待機できること."""
    svc = GameApplicationService(initial_human_turn=Turn.SENTE)
    with EmbeddedMcpServer(svc, host="127.0.0.1", port=0) as server:
        async with (
            streamable_http_client(server.endpoint_url) as (read_stream, write_stream),
            ClientSession(read_stream, write_stream) as session,
        ):
            init_res = await session.initialize()
            assert init_res.instructions is not None
            assert "chat_received" in init_res.instructions
            assert "send_chat_message" in init_res.instructions

            tools_res = await session.list_tools()
            wait_tool = next(t for t in tools_res.tools if t.name == "wait_for_turn")
            assert wait_tool.description is not None
            assert "chat_received" in wait_tool.description

            before_sfen = svc.get_snapshot().sfen

            # 1. wait_for_turn 待機中に人間がチャット送信 → 即座に chat_received を返却
            t_chat = threading.Timer(
                0.08, lambda: svc.send_chat(Participant.HUMAN, "今日はよろしくお願いします！")
            )
            t_chat.start()
            try:
                chat_wait = _extract_payload(
                    await session.call_tool("wait_for_turn", {"timeout_sec": 5.0})
                )
            finally:
                t_chat.cancel()

            assert chat_wait["status"] == "chat_received"
            assert "send_chat_message" in chat_wait["next_action"]
            assert "wait_for_turn" in chat_wait["next_action"]
            assert chat_wait["game_state"]["status"] == "human_turn"
            assert chat_wait["game_state"]["is_agent_turn"] is False
            assert chat_wait["game_state"]["move_number"] == 0
            assert chat_wait["game_state"]["sfen"] == before_sfen
            assert [m["text"] for m in chat_wait["recent_human_messages"]] == [
                "今日はよろしくお願いします！"
            ]

            # 2. 人間の手番のままなので make_move は安全に拒否される (CN-MCP-INV-002)
            wrong_move = _extract_payload(
                await session.call_tool("make_move", {"move_usi": "7g7f"})
            )
            assert wrong_move["accepted"] is False
            assert wrong_move["error_code"] == "not_your_turn"

            # 3. エージェントが send_chat_message で返信し、再び wait_for_turn で待機継続
            reply = _extract_payload(
                await session.call_tool(
                    "send_chat_message", {"message": "よろしくお願いします！初手をどうぞ。"}
                )
            )
            assert reply["accepted"] is True
            assert svc.get_snapshot().sfen == before_sfen

            # 4. 再待機中に人間が着手すると turn_arrived で手番を引き継げる
            t_move = threading.Timer(0.08, lambda: svc.apply_move(Participant.HUMAN, "7g7f"))
            t_move.start()
            try:
                turn_wait = _extract_payload(
                    await session.call_tool("wait_for_turn", {"timeout_sec": 5.0})
                )
            finally:
                t_move.cancel()

            assert turn_wait["status"] == "turn_arrived"
            assert turn_wait["game_state"]["move_number"] == 1
            assert turn_wait["game_state"]["last_move"] == "7g7f"
            assert turn_wait["game_state"]["is_agent_turn"] is True


async def test_connection_state_tracks_client_lifecycle_and_disconnect() -> None:
    """起動前・未接続・initialize/ツール呼出・切断・停止の接続状態遷移を検証する."""
    import httpx
    from mcp.types import Implementation

    from shogi_mcp.mcp_server import DEFAULT_CLIENT_NAME, McpClientActivity

    svc = GameApplicationService(initial_human_turn=Turn.SENTE)
    server = EmbeddedMcpServer(svc, host="127.0.0.1", port=0)

    # 起動前は running=False / agent_connected=False
    before_start = server.get_connection_state()
    assert before_start.running is False
    assert before_start.agent_connected is False
    assert before_start.connected_client_name is None
    assert before_start.active_session_count == 0
    assert before_start.last_activity_at is None

    observed: list[McpClientActivity] = []
    unsub = server.subscribe_connection_state(observed.append)

    try:
        url = server.start()

        # 起動直後（クライアント未接続）
        after_start = server.get_connection_state()
        assert after_start.running is True
        assert after_start.agent_connected is False
        assert after_start.connected_client_name is None
        assert after_start.active_session_count == 0
        assert after_start.last_activity_at is None

        # セッション ID なしの非 JSON-RPC GET では誤って接続扱いにならない
        async with httpx.AsyncClient() as http_client:
            await http_client.get(url)
        assert server.get_connection_state().agent_connected is False

        # 公式 ClientSession で clientInfo 付き initialize + ツール呼び出し
        async with (
            streamable_http_client(url, terminate_on_close=True) as (read_stream, write_stream),
            ClientSession(
                read_stream,
                write_stream,
                client_info=Implementation(name="Claude Desktop", version="1.0.0"),
            ) as session,
        ):
            await session.initialize()

            connected = server.get_connection_state()
            assert connected.running is True
            assert connected.agent_connected is True
            assert connected.connected_client_name == "Claude Desktop"
            assert connected.active_session_count == 1
            assert connected.last_activity_at is not None
            first_activity = connected.last_activity_at

            await asyncio.sleep(0.02)
            state = _extract_payload(await session.call_tool("get_game_state", {}))
            assert state["status"] == "human_turn"

            after_tool = server.get_connection_state()
            assert after_tool.agent_connected is True
            assert after_tool.connected_client_name == "Claude Desktop"
            assert after_tool.last_activity_at is not None
            assert after_tool.last_activity_at >= first_activity

        # DELETE /mcp による明示的セッション終了後、未接続へ戻る
        disconnected = server.get_connection_state()
        assert disconnected.running is True
        assert disconnected.agent_connected is False
        assert disconnected.connected_client_name is None
        assert disconnected.active_session_count == 0
        assert disconnected.last_activity_at is not None

        assert any(
            s.agent_connected and s.connected_client_name == "Claude Desktop" for s in observed
        )
        assert observed[-1].agent_connected is False

        # 購読解除後は通知されない
        unsub()
        count_before_stop = len(observed)
        server.stop()
        assert len(observed) == count_before_stop

        stopped = server.get_connection_state()
        assert stopped.running is False
        assert stopped.agent_connected is False
        assert stopped.active_session_count == 0
        assert DEFAULT_CLIENT_NAME == "MCP クライアント"
    finally:
        unsub()
        server.stop()


async def test_connection_state_fallback_name_idle_cleanup_and_inflight_wait() -> None:
    """クライアント名フォールバック・無通信クリーンアップ・待機中/ステートレス維持を検証する."""
    import httpx

    from shogi_mcp.mcp_server import DEFAULT_CLIENT_NAME
    from shogi_mcp.mcp_server.runner import _McpActivityTrackingMiddleware, _McpSessionTracker

    svc = GameApplicationService(initial_human_turn=Turn.SENTE)
    with EmbeddedMcpServer(svc, host="127.0.0.1", port=0, session_idle_timeout=0.35) as server:
        # 1. clientInfo.name 欠落時のフォールバック名確認 + DELETE なし放置の自動クリーンアップ
        async with httpx.AsyncClient() as client:
            init_payload = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "   ", "version": "0.1"},
                },
            }
            resp = await client.post(
                server.endpoint_url,
                json=init_payload,
                headers={"Accept": "application/json, text/event-stream"},
            )
            assert resp.status_code == 200
            assert resp.headers.get("mcp-session-id")

            st_init = server.get_connection_state()
            assert st_init.agent_connected is True
            assert st_init.connected_client_name == DEFAULT_CLIENT_NAME
            assert st_init.active_session_count == 1

        # 無通信のまま session_idle_timeout 経過すると自動クリーンアップで未接続へ戻る
        await asyncio.sleep(0.55)
        st_expired = server.get_connection_state()
        assert st_expired.agent_connected is False
        assert st_expired.connected_client_name is None
        assert st_expired.active_session_count == 0

        # 2. wait_for_turn の in-flight 待機中は idle timeout を超えても接続中を維持する
        async with (
            streamable_http_client(server.endpoint_url) as (read_stream, write_stream),
            ClientSession(read_stream, write_stream) as session,
        ):
            await session.initialize()
            wait_task = asyncio.create_task(
                session.call_tool("wait_for_turn", {"timeout_sec": 0.6})
            )
            await asyncio.sleep(0.45)
            during_wait = server.get_connection_state()
            assert during_wait.agent_connected is True
            assert during_wait.active_session_count >= 1

            wait_res = _extract_payload(await asyncio.wait_for(wait_task, timeout=2.0))
            assert wait_res["status"] == "timeout"

    # 3. セッション ID なしのステートレス呼び出し中も in-flight 接続中として扱われること
    tracker = _McpSessionTracker()
    tracker.mark_started()
    entered = asyncio.Event()
    release = asyncio.Event()

    async def stateless_asgi_app(scope: Any, receive: Any, send: Any) -> None:
        _ = await receive()
        entered.set()
        await release.wait()
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"{}", "more_body": False})

    middleware = _McpActivityTrackingMiddleware(stateless_asgi_app, tracker, mcp_path="/mcp")
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call"}).encode("utf-8")
    sent_once = False

    async def fake_receive() -> dict[str, Any]:
        nonlocal sent_once
        if not sent_once:
            sent_once = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    async def fake_send(_msg: Any) -> None:
        return None

    scope = {"type": "http", "method": "POST", "path": "/mcp", "headers": []}
    req_task = asyncio.create_task(middleware(scope, fake_receive, fake_send))
    await asyncio.wait_for(entered.wait(), timeout=2.0)

    mid_state = tracker.get_snapshot()
    assert mid_state.agent_connected is True
    assert mid_state.connected_client_name == DEFAULT_CLIENT_NAME
    assert mid_state.active_session_count == 1

    release.set()
    await asyncio.wait_for(req_task, timeout=2.0)
    end_state = tracker.get_snapshot()
    assert end_state.agent_connected is False
    assert end_state.active_session_count == 0


async def test_unknown_and_expired_session_id_post_never_notifies_connected() -> None:
    """未知・失効済み Mcp-Session-Id 付き POST /mcp (404) で誤接続通知されないこと."""
    import httpx

    from shogi_mcp.mcp_server import McpClientActivity

    svc = GameApplicationService(initial_human_turn=Turn.SENTE)
    with EmbeddedMcpServer(svc, host="127.0.0.1", port=0, session_idle_timeout=0.3) as server:
        observed: list[McpClientActivity] = []
        unsub = server.subscribe_connection_state(observed.append)
        try:
            async with httpx.AsyncClient() as client:
                # 1. 未知の Mcp-Session-Id 付き POST /mcp -> 404 で一度も接続中通知されない
                tool_payload = {
                    "jsonrpc": "2.0",
                    "id": 10,
                    "method": "tools/call",
                    "params": {"name": "get_game_state", "arguments": {}},
                }
                resp_unknown = await client.post(
                    server.endpoint_url,
                    json=tool_payload,
                    headers={
                        "Accept": "application/json, text/event-stream",
                        "Mcp-Session-Id": "unknown-session-id-9999",
                    },
                )
                assert resp_unknown.status_code == 404
                assert server.get_connection_state().agent_connected is False
                assert not any(ev.agent_connected for ev in observed)

                # 2. タイムアウト失効後のセッション ID による POST でも誤通知されない
                init_payload = {
                    "jsonrpc": "2.0",
                    "id": 11,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {},
                        "clientInfo": {"name": "ExpiredClient", "version": "1.0"},
                    },
                }
                resp_init = await client.post(
                    server.endpoint_url,
                    json=init_payload,
                    headers={"Accept": "application/json, text/event-stream"},
                )
                assert resp_init.status_code == 200
                expired_sid = resp_init.headers.get("mcp-session-id")
                assert expired_sid

                # タイムアウト失効を待つ
                await asyncio.sleep(0.5)
                assert server.get_connection_state().agent_connected is False

                observed.clear()
                resp_expired = await client.post(
                    server.endpoint_url,
                    json=tool_payload,
                    headers={
                        "Accept": "application/json, text/event-stream",
                        "Mcp-Session-Id": expired_sid,
                    },
                )
                assert resp_expired.status_code == 404
                assert server.get_connection_state().agent_connected is False
                assert not any(ev.agent_connected for ev in observed)
        finally:
            unsub()


async def test_mcp_instructions_tool_descriptions_and_next_action_guidance() -> None:
    """初回接続・新規対局・タイムアウト・着手・チャット後の待機継続ガイダンスを検証する (#57)."""
    svc = GameApplicationService(initial_human_turn=Turn.SENTE)
    with EmbeddedMcpServer(svc, host="127.0.0.1", port=0) as server:
        async with (
            streamable_http_client(server.endpoint_url) as (read_stream, write_stream),
            ClientSession(read_stream, write_stream) as session,
        ):
            # 1. initialize の instructions に自律待機継続ルールと各ステータス指針がある
            init_res = await session.initialize()
            assert init_res.instructions is not None
            for keyword in (
                "wait_for_turn",
                "get_game_state",
                "send_chat_message",
                "make_move",
                "turn_arrived",
                "chat_received",
                "game_restarted",
                "timeout",
                "game_finished",
            ):
                assert keyword in init_res.instructions

            # 2. 各公開ツールの description に wait_for_turn 継続指示が含まれる
            tools_res = await session.list_tools()
            tools_by_name = {t.name: t for t in tools_res.tools}
            for tool_name in (
                "get_game_state",
                "make_move",
                "send_chat_message",
                "wait_for_turn",
            ):
                desc = tools_by_name[tool_name].description
                assert desc is not None
                assert "wait_for_turn" in desc
            wait_desc = tools_by_name["wait_for_turn"].description
            assert wait_desc is not None
            assert "game_restarted" in wait_desc
            assert "timeout" in wait_desc
            assert "chat_received" in wait_desc

            # 3. get_game_state（人間手番・未終局）で next_action が wait_for_turn を案内する
            state_human = _extract_payload(await session.call_tool("get_game_state", {}))
            assert state_human["status"] == "human_turn"
            assert state_human["is_agent_turn"] is False
            assert "wait_for_turn" in state_human["next_action"]

            # 4. send_chat_message（未終局・人間手番）でも next_action が wait_for_turn を案内する
            chat_res = _extract_payload(
                await session.call_tool("send_chat_message", {"message": "よろしくお願いします！"})
            )
            assert chat_res["accepted"] is True
            assert "wait_for_turn" in chat_res["next_action"]

            # 5. wait_for_turn の timeout 時に reason / next_action が待機継続を案内する
            timeout_res = _extract_payload(
                await session.call_tool("wait_for_turn", {"timeout_sec": 0.02})
            )
            assert timeout_res["status"] == "timeout"
            assert "wait_for_turn" in timeout_res["reason"]
            assert "wait_for_turn" in timeout_res["next_action"]

            # 6. wait_for_turn の game_restarted（人間先手）で再待機を案内する
            t_human_restart = threading.Timer(
                0.05, lambda: svc.start_new_game(human_turn=Turn.SENTE, force=True)
            )
            t_human_restart.start()
            try:
                restarted_human = _extract_payload(
                    await session.call_tool("wait_for_turn", {"timeout_sec": 3.0})
                )
            finally:
                t_human_restart.cancel()
            assert restarted_human["status"] == "game_restarted"
            assert restarted_human["game_state"]["is_agent_turn"] is False
            assert "wait_for_turn" in restarted_human["reason"]
            assert "wait_for_turn" in restarted_human["next_action"]

            # 7. game_restarted（エージェント先手）で make_move -> wait_for_turn を案内する
            t_agent_restart = threading.Timer(
                0.05, lambda: svc.start_new_game(human_turn=Turn.GOTE, force=True)
            )
            t_agent_restart.start()
            try:
                restarted_agent = _extract_payload(
                    await session.call_tool("wait_for_turn", {"timeout_sec": 3.0})
                )
            finally:
                t_agent_restart.cancel()
            assert restarted_agent["status"] == "game_restarted"
            assert restarted_agent["game_state"]["is_agent_turn"] is True
            assert "make_move" in restarted_agent["reason"]
            assert "wait_for_turn" in restarted_agent["reason"]
            assert "make_move" in restarted_agent["next_action"]
            assert "wait_for_turn" in restarted_agent["next_action"]

            # 8. make_move 成功後（未終局）に next_action が wait_for_turn を案内する
            move_res = _extract_payload(
                await session.call_tool("make_move", {"move_usi": "7g7f", "comment": "初手です"})
            )
            assert move_res["accepted"] is True
            assert move_res["game_state"]["status"] == "human_turn"
            assert "wait_for_turn" in move_res["next_action"]

            # 9. 人間の着手による turn_arrived 時の reason / next_action を確認
            t_human_move = threading.Timer(0.05, lambda: svc.apply_move(Participant.HUMAN, "3c3d"))
            t_human_move.start()
            try:
                turn_res = _extract_payload(
                    await session.call_tool("wait_for_turn", {"timeout_sec": 3.0})
                )
            finally:
                t_human_move.cancel()
            assert turn_res["status"] == "turn_arrived"
            assert "make_move" in turn_res["reason"]
            assert "wait_for_turn" in turn_res["reason"]
            assert "make_move" in turn_res["next_action"]
            assert "wait_for_turn" in turn_res["next_action"]

            # 10. 終局後（resign）の get_game_state / wait_for_turn では終了案内となる
            resign_res = _extract_payload(await session.call_tool("resign", {}))
            assert resign_res["accepted"] is True
            finished_wait = _extract_payload(
                await session.call_tool("wait_for_turn", {"timeout_sec": 1.0})
            )
            assert finished_wait["status"] == "game_finished"
            assert "終了" in finished_wait["next_action"]
            assert "wait_for_turn" not in finished_wait["next_action"]

            # 11. 古い expected_game_id で新対局が既に終局済みの場合も終了案内となる
            stale_finished = _extract_payload(
                await session.call_tool(
                    "wait_for_turn", {"timeout_sec": 1.0, "expected_game_id": 1}
                )
            )
            assert stale_finished["status"] == "game_restarted"
            assert stale_finished["match_summary"] is not None
            assert stale_finished["match_summary"]["end_reason"] == "resignation"
            assert "終了" in stale_finished["reason"]
            assert "match_summary" in stale_finished["next_action"]
            assert "必ず 1 通送信" in stale_finished["next_action"]
            assert "終了" in stale_finished["next_action"]
            assert "wait_for_turn" not in stale_finished["next_action"]

            # 12. invalid_parameter 時も next_action で再呼び出しを案内する
            invalid_wait = _extract_payload(
                await session.call_tool("wait_for_turn", {"timeout_sec": -1.0})
            )
            assert invalid_wait["status"] == "invalid_parameter"
            assert "wait_for_turn" in invalid_wait["next_action"]


async def test_mcp_http_exposes_agent_persona_in_state_wait_and_instructions() -> None:
    """get_game_state / wait_for_turn の agent_persona と _SERVER_INSTRUCTIONS を検証する."""
    alice = get_preset_persona(PERSONA_ID_ALICE)
    svc = GameApplicationService(initial_human_turn=Turn.SENTE, initial_persona=alice)
    with EmbeddedMcpServer(svc, host="127.0.0.1", port=0) as server:
        async with (
            streamable_http_client(server.endpoint_url) as (read_stream, write_stream),
            ClientSession(read_stream, write_stream) as session,
        ):
            init_result = await session.initialize()
            instructions = init_result.instructions or ""
            assert "agent_persona" in instructions
            assert "roleplay_instruction" in instructions
            assert "将棋ルール厳守" in instructions
            assert "wait_for_turn" in instructions

            # 1. プリセット (アリス) 設定時: state・next_action・ツール説明すべてに指示が露出する
            tools_res = await session.list_tools()
            tool_desc = {t.name: (t.description or "") for t in tools_res.tools}
            for name in (
                "get_game_state",
                "make_move",
                "resign",
                "wait_for_turn",
                "send_chat_message",
            ):
                assert "agent_persona" in tool_desc[name]

            state_alice = _extract_payload(await session.call_tool("get_game_state", {}))
            persona_payload = state_alice["agent_persona"]
            assert isinstance(persona_payload, dict)
            assert persona_payload["id"] == PERSONA_ID_ALICE
            assert persona_payload["name"] == "アリス・白鷺"
            assert "わたくし" in persona_payload["roleplay_instruction"]
            assert "キャラクター厳守" in state_alice["next_action"]
            assert "アリス・白鷺" in state_alice["next_action"]
            assert "わたくし" in state_alice["next_action"]

            # 1b. chat_received 時もトップレベル agent_persona と next_action へ露出する
            t_chat = threading.Timer(
                0.05, lambda: svc.send_chat(Participant.HUMAN, "どうせ俺に勝てるわけないじゃん")
            )
            t_chat.start()
            try:
                wait_chat = _extract_payload(
                    await session.call_tool("wait_for_turn", {"timeout_sec": 3.0})
                )
            finally:
                t_chat.cancel()
            assert wait_chat["status"] == "chat_received"
            assert wait_chat["agent_persona"]["id"] == PERSONA_ID_ALICE
            assert "キャラクター厳守" in wait_chat["next_action"]
            assert "アリス・白鷺" in wait_chat["next_action"]

            chat_reply = _extract_payload(
                await session.call_tool(
                    "send_chat_message", {"message": "ふふっ、随分と大きな口を叩きますのね。"}
                )
            )
            assert chat_reply["accepted"] is True
            assert chat_reply["agent_persona"]["id"] == PERSONA_ID_ALICE
            assert "キャラクター厳守" in chat_reply["next_action"]

            # 2. カスタムキャラクターへ切替後、wait_for_turn レスポンスにも反映されること
            custom = build_custom_persona(
                CustomPersonaConfig(
                    display_name="将棋仙人",
                    profile_text="古風な口調『〜じゃ』で静かに語る老仙人。",
                )
            )
            svc.set_persona(custom)
            t_move = threading.Timer(0.05, lambda: svc.apply_move(Participant.HUMAN, "7g7f"))
            t_move.start()
            try:
                wait_custom = _extract_payload(
                    await session.call_tool("wait_for_turn", {"timeout_sec": 3.0})
                )
            finally:
                t_move.cancel()
            assert wait_custom["status"] == "turn_arrived"
            assert wait_custom["agent_persona"]["id"] == PERSONA_ID_CUSTOM
            assert "将棋仙人" in wait_custom["next_action"]
            assert "〜じゃ" in wait_custom["next_action"]
            wait_persona = wait_custom["game_state"]["agent_persona"]
            assert wait_persona["id"] == PERSONA_ID_CUSTOM
            assert wait_persona["name"] == "将棋仙人"
            assert "〜じゃ" in wait_persona["roleplay_instruction"]

            # 3. 標準 (キャラクター指定なし) 時は None (JSON null) で next_action にも付与されない
            svc.set_persona(get_default_persona())
            state_default = _extract_payload(await session.call_tool("get_game_state", {}))
            assert state_default["agent_persona"] is None
            assert "キャラクター厳守" not in state_default["next_action"]


async def test_mcp_http_post_game_summary_and_required_comment_guidance() -> None:
    """終局時に match_summary と感想送信指示が返却され、感想送信が非破壊であることを検証する."""
    alice = get_preset_persona(PERSONA_ID_ALICE)
    svc = GameApplicationService(initial_human_turn=Turn.SENTE, initial_persona=alice)
    with EmbeddedMcpServer(svc, host="127.0.0.1", port=0) as server:
        async with (
            streamable_http_client(server.endpoint_url) as (read_stream, write_stream),
            ClientSession(read_stream, write_stream) as session,
        ):
            init_result = await session.initialize()
            instructions = init_result.instructions or ""
            assert "match_summary" in instructions
            assert "1 通送信" in instructions

            # 未終局時は match_summary が None
            state_open = _extract_payload(await session.call_tool("get_game_state", {}))
            assert state_open["match_summary"] is None

            svc.apply_move(Participant.HUMAN, "7g7f")
            svc.apply_move(Participant.AGENT, "8c8d")
            svc.apply_move(Participant.HUMAN, "8h3c+")
            svc.apply_move(Participant.AGENT, "5a6b")

            # 人間の手番での待機中に人間が投了してもハングせず match_summary 付きで解除
            t_resign = threading.Timer(0.05, lambda: svc.resign(Participant.HUMAN))
            t_resign.start()
            try:
                wait_end = _extract_payload(
                    await session.call_tool("wait_for_turn", {"timeout_sec": 3.0})
                )
            finally:
                t_resign.cancel()

            assert wait_end["status"] == "game_finished"
            assert wait_end["match_summary"] is not None
            assert wait_end["match_summary"]["end_reason"] == "resignation"
            assert wait_end["match_summary"]["winner_participant"] == "agent"
            assert wait_end["match_summary"]["move_count"] == 4
            assert wait_end["match_summary"]["had_check"] is True
            assert wait_end["game_state"]["match_summary"] == wait_end["match_summary"]
            assert "match_summary" in wait_end["next_action"]
            assert "send_chat_message" in wait_end["next_action"]
            assert "必ず 1 通送信" in wait_end["next_action"]
            assert "キャラクター厳守" in wait_end["next_action"]

            # get_game_state でも同様の match_summary / next_action が得られる
            state_end = _extract_payload(await session.call_tool("get_game_state", {}))
            assert state_end["match_summary"] == wait_end["match_summary"]
            assert "必ず 1 通送信" in state_end["next_action"]

            # 終局後に send_chat_message で感想を送っても盤面・持ち駒・終局結果は不変
            before = svc.get_snapshot()
            comment_res = _extract_payload(
                await session.call_tool(
                    "send_chat_message",
                    {"message": "ふふっ、白鷺家に挑むには少し早かったようですわね。"},
                )
            )
            assert comment_res["accepted"] is True
            assert "終了" in comment_res["next_action"]
            assert "必ず 1 通送信" not in comment_res["next_action"]
            assert "wait_for_turn" not in comment_res["next_action"]
            after = svc.get_snapshot()
            assert after.position == before.position
            assert after.result == before.result
            assert len(after.chat_messages) == len(before.chat_messages) + 1
            assert after.chat_messages[-1].sender is Participant.AGENT

    # 千日手終局でも match_summary と感想送信指示が返却されること
    svc_rep = GameApplicationService(initial_human_turn=Turn.SENTE)
    cycle = [
        (Participant.HUMAN, "2h3h"),
        (Participant.AGENT, "8b7b"),
        (Participant.HUMAN, "3h2h"),
        (Participant.AGENT, "7b8b"),
    ]
    for _ in range(3):
        for participant, move_usi in cycle:
            if svc_rep.get_snapshot().is_finished:
                break
            svc_rep.apply_move(participant, move_usi)
    assert svc_rep.get_snapshot().is_finished
    with EmbeddedMcpServer(svc_rep, host="127.0.0.1", port=0) as server_rep:
        async with (
            streamable_http_client(server_rep.endpoint_url) as (read_stream, write_stream),
            ClientSession(read_stream, write_stream) as session,
        ):
            await session.initialize()
            state_rep = _extract_payload(await session.call_tool("get_game_state", {}))
            assert state_rep["match_summary"]["end_reason"] == "repetition"
            assert state_rep["match_summary"]["winner_participant"] is None
            assert state_rep["match_summary"]["move_count"] == 12
            assert "必ず 1 通送信" in state_rep["next_action"]

    # 詰み区分 (CHECKMATE) のシリアライズ確認
    from dataclasses import replace

    from shogi_mcp.domain import GameResult
    from shogi_mcp.mcp_server.schemas import serialize_game_state

    mate_snap = replace(
        svc.get_snapshot(),
        result=GameResult(winner=Turn.GOTE, reason=GameEndReason.CHECKMATE),
    )
    mate_payload = serialize_game_state(mate_snap)
    assert mate_payload["match_summary"] is not None
    assert mate_payload["match_summary"]["end_reason"] == "checkmate"
    assert "必ず 1 通送信" in mate_payload["next_action"]


async def test_mcp_tools_expression_argument_fallback_and_serialization() -> None:
    """MCP ツールの任意 expression 指定・省略／不正値フォールバック・ガイド出力を検証 (#165)."""
    from shogi_mcp.domain import PersonaExpression

    alice = get_preset_persona(PERSONA_ID_ALICE)
    svc = GameApplicationService(initial_human_turn=Turn.SENTE, initial_persona=alice)

    with EmbeddedMcpServer(svc, host="127.0.0.1", port=0) as server:
        async with (
            streamable_http_client(server.endpoint_url) as (read_stream, write_stream),
            ClientSession(read_stream, write_stream) as session,
        ):
            init_res = await session.initialize()
            assert init_res.instructions is not None
            assert "expression" in init_res.instructions
            assert "normal" in init_res.instructions

            # 1. ツール定義・スキーマに任意 expression 引数と許可 4 値が明記されていること
            tools = {t.name: t for t in (await session.list_tools()).tools}
            for tool_name in ("make_move", "resign", "send_chat_message"):
                tool = tools[tool_name]
                desc = tool.description or ""
                for val in ("normal", "smug", "surprised", "frustrated"):
                    assert val in desc, f"{tool_name} の説明に {val} がありません"
                props = (tool.input_schema or {}).get("properties", {})
                assert "expression" in props
                required = (tool.input_schema or {}).get("required", [])
                assert "expression" not in required

            # 2. _with_persona_directive にキャラ別・場面別表情ガイドが含まれること
            state0 = _extract_payload(await session.call_tool("get_game_state", {}))
            for token in (
                "表情指定ガイド",
                "対局開始時は全員 `normal`",
                "6〜7 割",
                "アリス=`smug`",
                "セバスチャン=`frustrated`",
                "かなで=`frustrated`",
            ):
                assert token in state0["next_action"]

            # 3. send_chat_message: 省略・不正値はエラーにせず normal へフォールバック、有効値は反映
            omit_chat = _extract_payload(
                await session.call_tool("send_chat_message", {"message": "さあ始めますわ。"})
            )
            assert omit_chat["accepted"] is True
            assert omit_chat["message"]["expression"] == "normal"

            bad_chat = _extract_payload(
                await session.call_tool(
                    "send_chat_message",
                    {"message": "不正表情テストですわ。", "expression": "angry_invalid"},
                )
            )
            assert bad_chat["accepted"] is True
            assert bad_chat["message"]["expression"] == "normal"

            null_chat = _extract_payload(
                await session.call_tool(
                    "send_chat_message",
                    {"message": "null 表情テストですわ。", "expression": None},
                )
            )
            assert null_chat["accepted"] is True
            assert null_chat["message"]["expression"] == "normal"

            smug_chat = _extract_payload(
                await session.call_tool(
                    "send_chat_message",
                    {"message": "ふふっ、余裕ですわ。", "expression": " SMUG "},
                )
            )
            assert smug_chat["accepted"] is True
            assert smug_chat["message"]["expression"] == "smug"
            assert svc.get_chat_messages()[-1].expression is PersonaExpression.SMUG

            # 4. 人間メッセージは expression=None でシリアライズされること
            svc.send_chat(Participant.HUMAN, "よろしくお願いします！")
            msgs = _extract_payload(await session.call_tool("get_chat_messages", {"limit": 10}))
            assert msgs["messages"][-1]["sender"] == "human"
            assert msgs["messages"][-1]["expression"] is None

            # 5. make_move: 有効 expression 指定 / 不正値フォールバック（大駒取り+成り後=surprised）
            svc.apply_move(Participant.HUMAN, "7g7f")
            mv_explicit = _extract_payload(
                await session.call_tool(
                    "make_move",
                    {
                        "move_usi": "3c3d",
                        "comment": "角道を開けますわよ。",
                        "expression": "surprised",
                    },
                )
            )
            assert mv_explicit["accepted"] is True
            assert mv_explicit["game_state"]["recent_chat"][-1]["expression"] == "surprised"
            assert svc.get_chat_messages()[-1].expression is PersonaExpression.SURPRISED

            # 非合法手に expression を付けても拒否・状態およびチャット履歴不変を維持すること
            svc.apply_move(Participant.HUMAN, "8h2b+")
            before_illegal_chat_count = len(svc.get_chat_messages())
            illegal_mv = _extract_payload(
                await session.call_tool(
                    "make_move",
                    {"move_usi": "1a2b", "comment": "非合法", "expression": "smug"},
                )
            )
            assert illegal_mv["accepted"] is False
            assert len(svc.get_chat_messages()) == before_illegal_chat_count

            # 不正 expression でも合法手着手は受理され、大駒取り＋成り後の案 C で surprised になる
            mv_fallback = _extract_payload(
                await session.call_tool(
                    "make_move",
                    {
                        "move_usi": "3a2b",
                        "comment": "……っ、やりますわね。",
                        "expression": "not_a_valid_expr",
                    },
                )
            )
            assert mv_fallback["accepted"] is True
            assert mv_fallback["game_state"]["recent_chat"][-1]["expression"] == "surprised"

            # make_move に JSON null (None) を渡してもエラーにならず正常受理されること
            svc.apply_move(Participant.HUMAN, "2g2f")
            mv_null = _extract_payload(
                await session.call_tool(
                    "make_move",
                    {
                        "move_usi": "8c8d",
                        "comment": "次へ進みますわ。",
                        "expression": None,
                    },
                )
            )
            assert mv_null["accepted"] is True
            assert mv_null["game_state"]["recent_chat"][-1]["expression"] == "normal"

            # 6. resign: 明示 expression 指定が優先され、省略・不正時は frustrated へフォールバック
            resign_res = _extract_payload(
                await session.call_tool(
                    "resign",
                    {"comment": "次は本気ですわ！", "expression": "smug"},
                )
            )
            assert resign_res["accepted"] is True
            assert resign_res["game_state"]["recent_chat"][-1]["expression"] == "smug"
            assert svc.get_chat_messages()[-1].expression is PersonaExpression.SMUG

    # 別サービスで resign の expression 省略時フォールバック（frustrated）を確認
    svc2 = GameApplicationService(initial_human_turn=Turn.SENTE, initial_persona=alice)
    with EmbeddedMcpServer(svc2, host="127.0.0.1", port=0) as server2:
        async with (
            streamable_http_client(server2.endpoint_url) as (read_stream, write_stream),
            ClientSession(read_stream, write_stream) as session2,
        ):
            await session2.initialize()
            resign_fb = _extract_payload(
                await session2.call_tool(
                    "resign",
                    {"comment": "くっ……参りましたわ。", "expression": None},
                )
            )
            assert resign_fb["accepted"] is True
            assert resign_fb["game_state"]["recent_chat"][-1]["expression"] == "frustrated"


@pytest.mark.anyio
async def test_mcp_coaching_mode_expression_directive_and_tag_fallback() -> None:
    """コーチングモードで味方コーチ向け表情ガイドが付与され、省略時終局表情がタッグ勝敗に一致する."""
    from shogi_mcp.application import PERSONA_ID_ALICE, get_preset_persona
    from shogi_mcp.domain import GameMode, Participant

    alice = get_preset_persona(PERSONA_ID_ALICE)
    svc = GameApplicationService(
        initial_human_turn=Turn.SENTE,
        initial_game_mode=GameMode.COACHING,
        initial_persona=alice,
        auto_start_bot=False,
    )
    with EmbeddedMcpServer(svc, host="127.0.0.1", port=0) as server:
        async with (
            streamable_http_client(server.endpoint_url) as (read_stream, write_stream),
            ClientSession(read_stream, write_stream) as session,
        ):
            await session.initialize()
            state0 = _extract_payload(await session.call_tool("get_game_state", {}))
            next_action = state0["next_action"]
            assert "表情指定ガイド" in next_action
            assert "味方コーチとしての場面別基準" in next_action
            assert "タッグ勝利" in next_action
            assert "タッグ敗北" in next_action
            assert "人間の悪手へのキャラ別差分" not in next_action

            # コーチング終局（人間投了 = タッグ敗北）時は expression 省略で frustrated になること
            svc.resign(Participant.HUMAN)
            chat_lose = _extract_payload(
                await session.call_tool("send_chat_message", {"message": "悔しいですわ…"})
            )
            assert chat_lose["accepted"] is True
            assert chat_lose["message"]["expression"] == "frustrated"


async def test_embedded_mcp_server_stop_drains_pending_tasks_without_error_log(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """SSE/HTTP 接続後の server.stop() で pending task 破棄エラーが出ないこと."""
    import gc
    import logging

    svc = GameApplicationService(initial_human_turn=Turn.SENTE)
    with caplog.at_level(logging.ERROR, logger="asyncio"):
        with EmbeddedMcpServer(svc, host="127.0.0.1", port=0) as server:
            async with (
                streamable_http_client(
                    server.endpoint_url,
                    terminate_on_close=True,
                ) as (read_stream, write_stream),
                ClientSession(read_stream, write_stream) as session,
            ):
                await session.initialize()
                state = _extract_payload(await session.call_tool("get_game_state", {}))
                assert state["status"] == "human_turn"
        gc.collect()

    assert not any(
        "Task was destroyed but it is pending" in record.getMessage() for record in caplog.records
    )
    assert not server.is_running
