"""MCP サーバのコーチングモード対応結合テスト (#150).

`CN-COACH-003`〜`009`, `CN-COACH-INV-001`〜`005`, `CN-MCP-002`, `CN-MCP-004`,
`CN-MCP-005`, `CN-MCP-008`, `CN-MCP-009`, `CN-MCP-INV-001`〜`005` を検証する。
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client

from shogi_mcp.application import (
    PERSONA_ID_ALICE,
    PERSONA_ID_KANADE,
    PERSONA_ID_SEBASTIAN,
    CandidateMove,
    CoachingEventType,
    CustomPersonaConfig,
    EngineAnalysisResult,
    GameApplicationService,
    HintStage,
    StrengthLevel,
    SupportFrequency,
    build_custom_persona,
    get_default_persona,
    get_preset_persona,
)
from shogi_mcp.domain import (
    Game,
    GameMode,
    Move,
    Position,
    Turn,
    apply_move,
    create_initial_position,
    generate_legal_moves,
)
from shogi_mcp.mcp_server import EmbeddedMcpServer
from shogi_mcp.mcp_server.schemas import (
    _sanitize_coaching_payload,
    _sanitize_hint_dict,
    serialize_game_state,
)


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


def _make_analysis(
    position: Position,
    *,
    moves: Sequence[tuple[str, int | None, int | None, tuple[str, ...]]] | None = None,
    strength_level: StrengthLevel = StrengthLevel.TAKE,
    available: bool = True,
    error_code: str | None = None,
    error_message: str | None = None,
) -> EngineAnalysisResult:
    if not available:
        return EngineAnalysisResult(
            available=False,
            strength_level=strength_level,
            error_code=error_code or "engine_error",
            error_message=error_message or "mock error",
        )
    if moves is None:
        legal = generate_legal_moves(position)
        chosen = legal[0].to_usi() if legal else None
        if chosen is None:
            return EngineAnalysisResult(
                available=False,
                strength_level=strength_level,
                error_code="no_legal_moves",
                error_message="合法手なし",
            )
        moves = [(chosen, 0, None, (chosen,))]

    candidates = tuple(
        CandidateMove(
            rank=idx,
            move_usi=usi,
            move_ja="",
            score_cp=score_cp,
            mate_plies=mate_plies,
            pv=pv if pv else (usi,),
            depth=6,
        )
        for idx, (usi, score_cp, mate_plies, pv) in enumerate(moves, start=1)
    )
    return EngineAnalysisResult(
        available=True,
        strength_level=strength_level,
        candidates=candidates,
        best_move=candidates[0].move_usi if candidates else None,
        depth=6,
        nodes=1000,
        elapsed_ms=5,
    )


@dataclass
class FakeEngineAnalyzer:
    """テスト用の決定論的・高速モックエンジン."""

    handler: Callable[[Position, StrengthLevel, int], EngineAnalysisResult] | None = None
    calls: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def analyze(
        self,
        position: Position,
        *,
        strength_level: StrengthLevel,
        multi_pv: int = 3,
        movetime_ms: int | None = None,
        timeout_sec: float = 10.0,
    ) -> EngineAnalysisResult:
        del movetime_ms, timeout_sec
        with self._lock:
            self.calls += 1
        if self.handler is not None:
            return self.handler(position, strength_level, multi_pv)
        return _make_analysis(position, strength_level=strength_level)

    def cancel_current_analysis(self) -> None:
        return None

    def notify_new_game(self) -> None:
        return None

    def close(self) -> None:
        return None


async def test_coaching_instructions_tool_descriptions_and_game_state_schema() -> None:
    """コーチング時の instructions・ツール説明・get_game_state スキーマ・キャラ文脈を検証する."""
    engine = FakeEngineAnalyzer()
    alice = get_preset_persona(PERSONA_ID_ALICE)
    svc = GameApplicationService(
        initial_human_turn=Turn.SENTE,
        initial_persona=alice,
        initial_strength_level=StrengthLevel.UME,
        engine_analyzer=engine,
        initial_game_mode=GameMode.COACHING,
        initial_support_frequency=SupportFrequency.HIGH,
    )
    try:
        with EmbeddedMcpServer(svc, host="127.0.0.1", port=0) as server:
            async with (
                streamable_http_client(server.endpoint_url) as (read_stream, write_stream),
                ClientSession(read_stream, write_stream) as session,
            ):
                init_res = await session.initialize()
                instructions = init_res.instructions or ""
                for keyword in (
                    "コーチングモード",
                    "味方のコーチ",
                    "coaching_event",
                    "ネタバレ",
                    "make_move",
                    "resign",
                    "wait_for_turn",
                ):
                    assert keyword in instructions

                # 公開ツール一覧は既存 8 ツール厳密一致（ルール逸脱ツールを追加しない）
                tools_res = await session.list_tools()
                tool_map = {t.name: (t.description or "") for t in tools_res.tools}
                assert set(tool_map) == {
                    "get_game_state",
                    "get_legal_moves",
                    "analyze_position",
                    "make_move",
                    "resign",
                    "wait_for_turn",
                    "send_chat_message",
                    "get_chat_messages",
                }
                assert "coaching_context" in tool_map["get_game_state"]
                assert "coaching_mode_move_not_allowed" in tool_map["make_move"]
                assert "coaching_mode_resign_not_allowed" in tool_map["resign"]
                assert "coaching_event" in tool_map["wait_for_turn"]
                assert "コーチングモード" in tool_map["analyze_position"]

                # get_game_state に game_mode / support_frequency / coaching_context が含まれる
                state = _extract_payload(await session.call_tool("get_game_state", {}))
                assert state["game_mode"] == "coaching"
                assert state["game_mode_ja"] == "コーチングモード"
                assert state["support_frequency"] == "high"
                assert state["support_frequency_ja"] == "手厚い"
                assert state["is_agent_turn"] is False
                assert state["status"] == "human_turn"

                ctx = state["coaching_context"]
                assert ctx["bot_strength_level"] == "ume"
                assert "梅" in ctx["bot_strength_level_ja"]
                assert ctx["bot_thinking"] is False
                assert ctx["analyzing_move"] is False
                assert ctx["hint_stage"] == "off"
                assert ctx["hint"] is None
                assert ctx["proactive_strategy_hint"] is None
                assert ctx["pending_blunder"] is None
                assert ctx["chance_notice"] is None
                assert ctx["last_bot_move"] is None
                assert ctx["review_highlights"] == []
                assert ctx["coaching_stats"]["hint_count"] == 0

                # キャラクター（アリス / セバスチャン / かなで / カスタム / 標準）のコーチ文脈合成
                for persona in (
                    get_preset_persona(PERSONA_ID_ALICE),
                    get_preset_persona(PERSONA_ID_SEBASTIAN),
                    get_preset_persona(PERSONA_ID_KANADE),
                    build_custom_persona(
                        CustomPersonaConfig(
                            display_name="師匠ねこ",
                            profile_text="語尾に「にゃ」をつけて優しく応援する将棋コーチ。",
                        )
                    ),
                ):
                    svc.set_persona(persona)
                    st = _extract_payload(await session.call_tool("get_game_state", {}))
                    assert st["agent_persona"]["id"] == persona.persona_id
                    assert st["agent_persona"]["role"] == "coach"
                    assert "味方のコーチ" in st["agent_persona"]["roleplay_instruction"]
                    assert persona.display_name in st["next_action"]
                    assert "味方のコーチ" in st["next_action"]
                    assert "wait_for_turn" in st["next_action"]

                svc.set_persona(get_default_persona())
                st_def = _extract_payload(await session.call_tool("get_game_state", {}))
                assert st_def["agent_persona"] is None
                assert "キャラクター厳守" not in st_def["next_action"]
                assert "味方のコーチ" in st_def["next_action"]
                assert "wait_for_turn" in st_def["next_action"]
    finally:
        svc.shutdown()


async def test_coaching_make_move_and_resign_rejected_without_mutating_state() -> None:
    """コーチング中に make_move / resign を呼んでも盤面不変で拒否されること (CN-COACH-INV-003)."""
    engine = FakeEngineAnalyzer()
    svc = GameApplicationService(
        initial_human_turn=Turn.SENTE,
        initial_persona=get_preset_persona(PERSONA_ID_SEBASTIAN),
        engine_analyzer=engine,
        initial_game_mode=GameMode.COACHING,
    )
    try:
        with EmbeddedMcpServer(svc, host="127.0.0.1", port=0) as server:
            async with (
                streamable_http_client(server.endpoint_url) as (read_stream, write_stream),
                ClientSession(read_stream, write_stream) as session,
            ):
                await session.initialize()

                before = svc.get_snapshot()

                move_res = _extract_payload(
                    await session.call_tool(
                        "make_move",
                        {"move_usi": "7g7f", "comment": "誤って着手"},
                    )
                )
                assert move_res["accepted"] is False
                assert move_res["error_code"] == "coaching_mode_move_not_allowed"
                assert "コーチ" in move_res["reason"]
                assert "wait_for_turn" in move_res["next_action"]
                assert "味方のコーチ" in move_res["next_action"]
                assert move_res["game_state"]["game_mode"] == "coaching"

                resign_res = _extract_payload(
                    await session.call_tool("resign", {"comment": "誤って投了"})
                )
                assert resign_res["accepted"] is False
                assert resign_res["error_code"] == "coaching_mode_resign_not_allowed"
                assert "コーチ" in resign_res["reason"]
                assert "wait_for_turn" in resign_res["next_action"]
                assert resign_res["game_state"]["status"] != "finished"

                after = svc.get_snapshot()
                assert after.sfen == before.sfen
                assert after.position == before.position
                assert after.result is None
                assert after.chat_messages == before.chat_messages
    finally:
        svc.shutdown()


async def test_coaching_staged_hint_mask_on_board_move_and_drop_move() -> None:
    """段階ヒントの JSON マスクを盤上移動・打ち駒の双方で厳密検証する (CN-COACH-INV-004)."""
    # 1. 盤上移動候補（7g7f, 2g2f）での段階マスク検証
    board_engine = FakeEngineAnalyzer(
        handler=lambda pos, lvl, mpv: _make_analysis(
            pos,
            moves=[
                ("7g7f", 120, None, ("7g7f", "3c3d", "8h2b+")),
                ("5i6h", 95, None, ("5i6h", "8c8d")),
            ],
            strength_level=lvl,
        )
    )
    svc = GameApplicationService(
        initial_human_turn=Turn.SENTE,
        initial_persona=get_preset_persona(PERSONA_ID_KANADE),
        engine_analyzer=board_engine,
        initial_game_mode=GameMode.COACHING,
    )
    try:
        with EmbeddedMcpServer(svc, host="127.0.0.1", port=0) as server:
            async with (
                streamable_http_client(server.endpoint_url) as (read_stream, write_stream),
                ClientSession(read_stream, write_stream) as session,
            ):
                await session.initialize()

                # STRATEGY 段階（方針 ●○○）: 具体マス・駒・指し手・PV が JSON に一切含まれない
                svc.set_hint_stage(HintStage.STRATEGY)
                ev_strategy = _extract_payload(
                    await session.call_tool("wait_for_turn", {"timeout_sec": 2.0})
                )
                assert ev_strategy["status"] == "coaching_event"
                assert ev_strategy["coaching_event_type"] == "hint_requested"
                hint_s = ev_strategy["coaching_payload"]["hint"]
                assert hint_s["stage"] == "strategy"
                assert hint_s["stage_dots"] == "●○○"
                for forbidden_key in ("piece_hints_ja", "highlights", "arrows", "candidates"):
                    assert forbidden_key not in hint_s
                hint_s_json = json.dumps(hint_s, ensure_ascii=False)
                for secret in ("7g7f", "7f", "5i6h", "6h", "3c3d", "8h2b+"):
                    assert secret not in hint_s_json
                assert "ネタバレ" in ev_strategy["next_action"]
                assert "wait_for_turn" in ev_strategy["next_action"]

                state_s = _extract_payload(await session.call_tool("get_game_state", {}))
                assert state_s["coaching_context"]["hint"] == hint_s

                # PIECE 段階（駒 ●●○）: 移動元マスのみ、移動先マス・具体手・PV は一切含まれない
                svc.set_hint_stage(HintStage.PIECE)
                ev_piece = _extract_payload(
                    await session.call_tool("wait_for_turn", {"timeout_sec": 2.0})
                )
                assert ev_piece["status"] == "coaching_event"
                assert ev_piece["coaching_event_type"] == "hint_requested"
                hint_p = ev_piece["coaching_payload"]["hint"]
                assert hint_p["stage"] == "piece"
                assert hint_p["stage_dots"] == "●●○"
                assert "highlights" in hint_p and len(hint_p["highlights"]) >= 1
                assert "arrows" not in hint_p
                assert "candidates" not in hint_p
                hint_p_json = json.dumps(hint_p, ensure_ascii=False)
                for secret in ("7g7f", "7f", "７六", "5i6h", "6h", "６八", "3c3d", "8h2b+"):
                    assert secret not in hint_p_json

                # ARROW 段階（矢印 ●●●）: 矢印・候補手・読み筋が開示される
                svc.set_hint_stage(HintStage.ARROW)
                ev_arrow = _extract_payload(
                    await session.call_tool("wait_for_turn", {"timeout_sec": 2.0})
                )
                assert ev_arrow["status"] == "coaching_event"
                assert ev_arrow["coaching_event_type"] == "hint_requested"
                hint_a = ev_arrow["coaching_payload"]["hint"]
                assert hint_a["stage"] == "arrow"
                assert hint_a["stage_dots"] == "●●●"
                assert len(hint_a["arrows"]) >= 1
                assert len(hint_a["candidates"]) >= 1
                assert any(c["move_usi"] == "7g7f" for c in hint_a["candidates"])
                assert len(hint_a["candidates"][0]["pv"]) >= 1

                # OFF へ戻すと coaching_context.hint は None
                svc.set_hint_stage(HintStage.OFF)
                state_off = _extract_payload(await session.call_tool("get_game_state", {}))
                assert state_off["coaching_context"]["hint_stage"] == "off"
                assert state_off["coaching_context"]["hint"] is None
    finally:
        svc.shutdown()

    # 2. 打ち駒候補（B*5e）での PIECE 段階マスク検証: 打ち駒種・具体手・PV が一切含まれない
    #    40 枚保存則を満たす角交換後の局面を合法手列から構築する
    drop_pos = create_initial_position()
    for usi in ("7g7f", "3c3d", "8h2b+", "3a2b"):
        drop_pos = apply_move(drop_pos, Move.from_usi(usi))
    drop_engine = FakeEngineAnalyzer(
        handler=lambda pos, lvl, mpv: _make_analysis(
            pos,
            moves=[("B*5e", 450, None, ("B*5e", "8c8d"))],
            strength_level=lvl,
        )
    )
    svc_drop = GameApplicationService(
        initial_human_turn=Turn.SENTE,
        engine_analyzer=drop_engine,
        initial_game_mode=GameMode.COACHING,
    )
    try:
        # テスト用の持ち駒あり局面（40枚整合）を内部ゲームへセットして打ち駒ヒントを検証する
        with svc_drop._lock:
            svc_drop._game = Game(
                human_turn=Turn.SENTE,
                position=drop_pos,
                mode=GameMode.COACHING,
            )
        svc_drop.set_hint_stage(HintStage.PIECE)
        snap_drop = svc_drop.get_snapshot()
        serialized = serialize_game_state(snap_drop)
        hint_drop = serialized["coaching_context"]["hint"]
        assert hint_drop is not None
        assert hint_drop["stage"] == "piece"
        assert "arrows" not in hint_drop
        assert "candidates" not in hint_drop
        drop_json = json.dumps(hint_drop, ensure_ascii=False)
        for secret in ("B*5e", "B*", "角", "8c8d"):
            assert secret not in drop_json

        # 防御的サニタイズ単体検証: 余分キーが混入しても strategy / piece では強制除去される
        leaked = {
            "stage": "strategy",
            "stage_label_ja": "方針",
            "stage_dots": "●○○",
            "available": True,
            "summary_ja": "方針のみ",
            "categories": ["offense"],
            "categories_ja": ["攻め"],
            "area_hints_ja": ["中央"],
            "highlights": [{"square_usi": "7g"}],
            "arrows": [{"to_square_usi": "7f"}],
            "candidates": [{"move_usi": "7g7f"}],
        }
        cleaned_strategy = _sanitize_hint_dict(leaked)
        assert cleaned_strategy is not None
        assert "highlights" not in cleaned_strategy
        assert "arrows" not in cleaned_strategy
        assert "candidates" not in cleaned_strategy

        cleaned_proactive = _sanitize_coaching_payload(
            CoachingEventType.BOT_MOVE_COMMENTARY,
            {
                "event_type": "bot_move_commentary",
                "proactive_strategy_hint": {**leaked, "stage": "arrow"},
            },
        )
        assert cleaned_proactive is not None
        assert cleaned_proactive["proactive_strategy_hint"] is None
    finally:
        svc_drop.shutdown()

