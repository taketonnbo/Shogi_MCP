"""MCP サーバのコーチングモード対応結合テスト (#150).

`CN-COACH-003`〜`009`, `CN-COACH-INV-001`〜`005`, `CN-MCP-002`, `CN-MCP-004`,
`CN-MCP-005`, `CN-MCP-008`, `CN-MCP-009`, `CN-MCP-INV-001`〜`005` を検証する。
"""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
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
    GameEndReason,
    GameMode,
    GameResult,
    Move,
    Participant,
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

                # 公開ツール一覧は 9 ツール厳密一致（ルール逸脱ツールを追加しない）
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
                    "get_review_context",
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

                # STRATEGY 段階（方針 ●○○）: 自動発話せず get_game_state のみ厳密マスク提供
                svc.set_hint_stage(HintStage.STRATEGY)
                ev_strategy = _extract_payload(
                    await session.call_tool("wait_for_turn", {"timeout_sec": 0.05})
                )
                assert ev_strategy["status"] == "timeout"

                state_s = _extract_payload(await session.call_tool("get_game_state", {}))
                hint_s = state_s["coaching_context"]["hint"]
                assert hint_s is not None
                assert hint_s["stage"] == "strategy"
                assert hint_s["stage_dots"] == "●○○"
                for forbidden_key in ("piece_hints_ja", "highlights", "arrows", "candidates"):
                    assert forbidden_key not in hint_s
                hint_s_json = json.dumps(hint_s, ensure_ascii=False)
                for secret in ("7g7f", "7f", "5i6h", "6h", "3c3d", "8h2b+"):
                    assert secret not in hint_s_json

                # PIECE 段階（駒 ●●○）: 自動発話なし・移動元のみ、移動先・具体手・PV は含まない
                svc.set_hint_stage(HintStage.PIECE)
                ev_piece = _extract_payload(
                    await session.call_tool("wait_for_turn", {"timeout_sec": 0.05})
                )
                assert ev_piece["status"] == "timeout"

                state_p = _extract_payload(await session.call_tool("get_game_state", {}))
                hint_p = state_p["coaching_context"]["hint"]
                assert hint_p is not None
                assert hint_p["stage"] == "piece"
                assert hint_p["stage_dots"] == "●●○"
                assert "highlights" in hint_p and len(hint_p["highlights"]) >= 1
                assert "arrows" not in hint_p
                assert "candidates" not in hint_p
                hint_p_json = json.dumps(hint_p, ensure_ascii=False)
                for secret in ("7g7f", "7f", "７六", "5i6h", "6h", "６八", "3c3d", "8h2b+"):
                    assert secret not in hint_p_json

                # ARROW 段階（矢印 ●●●）: 自動発話なしで get_game_state へ矢印・候補手・PV を開示
                svc.set_hint_stage(HintStage.ARROW)
                ev_arrow = _extract_payload(
                    await session.call_tool("wait_for_turn", {"timeout_sec": 0.05})
                )
                assert ev_arrow["status"] == "timeout"

                state_a = _extract_payload(await session.call_tool("get_game_state", {}))
                hint_a = state_a["coaching_context"]["hint"]
                assert hint_a is not None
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


async def test_coaching_bot_commentary_proactive_chance_intent_and_chat() -> None:
    """BOT 解説（手厚い先回り）・チャンス到来・相手の狙い質問・チャット応答フローを検証する."""

    def handler(pos: Position, lvl: StrengthLevel, mpv: int) -> EngineAnalysisResult:
        del mpv
        if pos.move_number == 0:
            return _make_analysis(pos, moves=[("7g7f", 20, None, ("7g7f",))], strength_level=lvl)
        if pos.move_number == 1:
            return _make_analysis(
                pos,
                moves=[("3c3d", -20, None, ("3c3d", "2g2f"))],
                strength_level=lvl,
            )
        # BOT の 3c3d 後、人間側スコアが +520 cp へ急上昇 -> チャンス到来！
        if pos.move_number == 2:
            return _make_analysis(
                pos,
                moves=[
                    ("8h2b+", 520, None, ("8h2b+", "3a2b")),
                    ("5i6h", 480, None, ("5i6h", "8c8d")),
                ],
                strength_level=lvl,
            )
        if pos.move_number == 3:
            # 2g2f 後も人間有利（後手視点 -500 = 人間視点 +500）を維持し大悪手保留を発動させない
            return _make_analysis(
                pos,
                moves=[("8c8d", -500, None, ("8c8d", "2g2f"))],
                strength_level=lvl,
            )
        return _make_analysis(
            pos,
            moves=[("2f2e", 510, None, ("2f2e", "8d8e"))],
            strength_level=lvl,
        )

    engine = FakeEngineAnalyzer(handler=handler)
    svc = GameApplicationService(
        initial_human_turn=Turn.SENTE,
        initial_persona=get_preset_persona(PERSONA_ID_ALICE),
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
                await session.initialize()

                # 1. 人間着手 -> BOT 応手 -> CHANCE_NOTICE（proactive_strategy_hint 付き）受信
                wait_task = asyncio.create_task(
                    session.call_tool("wait_for_turn", {"timeout_sec": 5.0})
                )
                await asyncio.sleep(0.05)
                svc.apply_move(Participant.HUMAN, "7g7f")
                ev_chance = _extract_payload(await asyncio.wait_for(wait_task, timeout=5.0))

                assert ev_chance["status"] == "coaching_event"
                assert ev_chance["coaching_event_type"] == "chance_notice"
                payload_c = ev_chance["coaching_payload"]
                assert payload_c["bot_move_usi"] == "3c3d"
                assert payload_c["chance_notice"]["score_gain_cp"] >= 250
                proactive = payload_c["proactive_strategy_hint"]
                assert proactive is not None
                assert proactive["stage"] == "strategy"
                assert "arrows" not in proactive
                assert "candidates" not in proactive
                assert "8h2b+" not in json.dumps(proactive, ensure_ascii=False)
                assert "ネタバレ" in ev_chance["next_action"]
                assert "wait_for_turn" in ev_chance["next_action"]

                assert svc.wait_for_coaching_idle(timeout=3.0)
                st = _extract_payload(await session.call_tool("get_game_state", {}))
                assert st["coaching_context"]["last_bot_move"]["move_usi"] == "3c3d"
                assert st["coaching_context"]["proactive_strategy_hint"]["stage"] == "strategy"
                assert st["coaching_context"]["chance_notice"] is not None

                # 2. 相手の狙い質問 -> INTENT_QUESTION イベント受信
                svc.ask_opponent_intent("3四歩の狙いは何ですか？")
                ev_intent = _extract_payload(
                    await session.call_tool("wait_for_turn", {"timeout_sec": 3.0})
                )
                assert ev_intent["status"] == "coaching_event"
                assert ev_intent["coaching_event_type"] == "intent_question"
                assert ev_intent["coaching_payload"]["bot_move_usi"] == "3c3d"
                assert "3四歩の狙い" in ev_intent["coaching_payload"]["question"]
                assert "analyze_position" in ev_intent["next_action"]
                assert "wait_for_turn" in ev_intent["next_action"]

                # 3. 通常の人間着手 -> BOT 応手 -> 手厚いモードなので BOT_MOVE_COMMENTARY 受信
                svc.apply_move(Participant.HUMAN, "2g2f")
                assert svc.wait_for_coaching_idle(timeout=3.0)
                ev_commentary = _extract_payload(
                    await session.call_tool("wait_for_turn", {"timeout_sec": 3.0})
                )
                assert ev_commentary["status"] == "coaching_event"
                assert ev_commentary["coaching_event_type"] == "bot_move_commentary"
                assert ev_commentary["coaching_payload"]["bot_move_usi"] == "8c8d"
                assert ev_commentary["coaching_payload"]["proactive_strategy_hint"] is not None
                assert "arrows" not in ev_commentary["coaching_payload"]["proactive_strategy_hint"]
                assert "wait_for_turn" in ev_commentary["next_action"]

                # 4. send_chat_message でコーチ返信しても盤面不変＆コーチ向け wait_for_turn 継続
                before_sfen = svc.get_snapshot().sfen
                chat_reply = _extract_payload(
                    await session.call_tool(
                        "send_chat_message",
                        {"message": "ふふっ、相手の角道が開きましたわね。落ち着いて参りましょう。"},
                    )
                )
                assert chat_reply["accepted"] is True
                assert chat_reply["game_mode"] == "coaching"
                assert chat_reply["agent_persona"]["role"] == "coach"
                assert "味方のコーチ" in chat_reply["next_action"]
                assert "wait_for_turn" in chat_reply["next_action"]
                assert svc.get_snapshot().sfen == before_sfen
    finally:
        svc.shutdown()


async def test_coaching_blunder_warning_undo_proxy_and_bot_error_events() -> None:
    """ちょっと待った保留・やり直し・1手おまかせ・BOT エラーフォールバックイベントを検証する."""
    mode = {"fail_bot": False}

    def handler(pos: Position, lvl: StrengthLevel, mpv: int) -> EngineAnalysisResult:
        del mpv
        if mode["fail_bot"] and pos.turn is Turn.GOTE:
            return _make_analysis(
                pos,
                available=False,
                strength_level=lvl,
                error_code="engine_timeout",
                error_message="テスト用タイムアウト",
            )
        if pos.move_number == 0:
            return _make_analysis(pos, moves=[("7g7f", 50, None, ("7g7f",))], strength_level=lvl)
        if pos.move_number == 1 and pos.turn is Turn.GOTE:
            # 1手目で評価値が +600（後手有利 = 人間視点 -600）-> 650cp 低下でちょっと待った発動
            return _make_analysis(
                pos,
                moves=[("3c3d", 600, None, ("3c3d", "7f7e"))],
                strength_level=lvl,
            )
        return _make_analysis(pos, strength_level=lvl)

    engine = FakeEngineAnalyzer(handler=handler)
    svc = GameApplicationService(
        initial_human_turn=Turn.SENTE,
        engine_analyzer=engine,
        initial_game_mode=GameMode.COACHING,
        initial_support_frequency=SupportFrequency.NORMAL,
    )
    try:
        with EmbeddedMcpServer(svc, host="127.0.0.1", port=0) as server:
            async with (
                streamable_http_client(server.endpoint_url) as (read_stream, write_stream),
                ClientSession(read_stream, write_stream) as session,
            ):
                await session.initialize()

                # 1. 大悪手 -> BLUNDER_WARNING イベント受信（固定原因ラベルなし CN-COACH-INV-005）
                svc.apply_move(Participant.HUMAN, "9g9f")
                assert svc.wait_for_coaching_idle(timeout=3.0)
                ev_blunder = _extract_payload(
                    await session.call_tool("wait_for_turn", {"timeout_sec": 3.0})
                )
                assert ev_blunder["status"] == "coaching_event"
                assert ev_blunder["coaching_event_type"] == "blunder_warning"
                blunder = ev_blunder["coaching_payload"]["blunder"]
                assert blunder["played_move_usi"] == "9g9f"
                assert blunder["score_drop_cp"] >= 400
                assert blunder["opp_best_usi"] == "3c3d"
                assert "cause_label" not in blunder
                assert "reason_label" not in blunder
                assert "固定の原因ラベル" in ev_blunder["next_action"]
                assert "wait_for_turn" in ev_blunder["next_action"]

                state_b = _extract_payload(await session.call_tool("get_game_state", {}))
                assert state_b["status"] == "pending_blunder"
                assert state_b["coaching_context"]["pending_blunder"] == blunder

                # 2. やり直す -> MOVE_UNDONE イベント受信
                svc.undo_pending_blunder()
                ev_undo = _extract_payload(
                    await session.call_tool("wait_for_turn", {"timeout_sec": 3.0})
                )
                assert ev_undo["status"] == "coaching_event"
                assert ev_undo["coaching_event_type"] == "move_undone"
                assert ev_undo["coaching_payload"]["from_blunder_undo"] is True
                assert "wait_for_turn" in ev_undo["next_action"]

                # 3. 1手おまかせ（+ BOT 解析失敗フォールバック）-> PROXY_MOVE_DONE / BOT_ERROR 受信
                mode["fail_bot"] = True
                svc.execute_proxy_move()
                assert svc.wait_for_coaching_idle(timeout=3.0)

                received_types: list[str] = []
                for _ in range(3):
                    ev = _extract_payload(
                        await session.call_tool("wait_for_turn", {"timeout_sec": 0.2})
                    )
                    if ev["status"] != "coaching_event":
                        break
                    received_types.append(ev["coaching_event_type"])
                assert "proxy_move_done" in received_types
                assert "bot_error" in received_types
    finally:
        svc.shutdown()


async def test_coaching_analyze_position_readonly_and_chat_received() -> None:
    """コーチング中に analyze_position 読み取り専用利用と人間チャット受信が機能すること."""
    engine = FakeEngineAnalyzer(
        handler=lambda pos, lvl, mpv: _make_analysis(
            pos,
            moves=[
                ("7g7f", 40, None, ("7g7f", "3c3d")),
                ("2g2f", 30, None, ("2g2f", "8c8d")),
            ],
            strength_level=lvl,
        )
    )
    svc = GameApplicationService(
        initial_human_turn=Turn.SENTE,
        initial_persona=get_preset_persona(PERSONA_ID_SEBASTIAN),
        initial_strength_level=StrengthLevel.TAKE,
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

                # 人間が「別の手だとどうなる？」とチャット送信 -> chat_received 受信
                t_chat = threading.Timer(
                    0.05, lambda: svc.send_chat(Participant.HUMAN, "2六歩だとどうなりますか？")
                )
                t_chat.start()
                try:
                    chat_ev = _extract_payload(
                        await session.call_tool("wait_for_turn", {"timeout_sec": 3.0})
                    )
                finally:
                    t_chat.cancel()
                assert chat_ev["status"] == "chat_received"
                assert chat_ev["game_mode"] == "coaching"
                assert "analyze_position" in chat_ev["next_action"]
                assert "make_move" in chat_ev["next_action"]
                assert "wait_for_turn" in chat_ev["next_action"]
                assert "メタ表現厳禁" in chat_ev["next_action"]
                assert chat_ev["agent_persona"]["role"] == "coach"
                assert "メタ表現厳禁" in chat_ev["agent_persona"]["roleplay_instruction"]

                # analyze_position は BOT 強さ（竹）にかかわらず常に松（最高精度）固定で解析される
                before = svc.get_snapshot()
                analysis = _extract_payload(
                    await session.call_tool("analyze_position", {"multi_pv": 2})
                )
                assert analysis["available"] is True
                assert analysis["game_mode"] == "coaching"
                assert analysis["strength_level"] == "matsu"
                assert analysis["candidates_count"] == 2
                assert analysis["candidates"][0]["move_usi"] == "7g7f"
                assert "コーチングモード" in analysis["guidance"]
                assert "メタ表現" in analysis["guidance"]
                assert "ネタバレ" in analysis["guidance"]

                after = svc.get_snapshot()
                assert after.sfen == before.sfen
                assert after.position == before.position
                assert after.chat_messages == before.chat_messages
    finally:
        svc.shutdown()


async def test_coaching_game_finished_summary_and_tag_review_flow() -> None:
    """コーチング終局時の coaching_stats・review_highlights・タッグ総評フローを検証する."""
    engine = FakeEngineAnalyzer(
        handler=lambda pos, lvl, mpv: _make_analysis(
            pos,
            moves=[("7g7f", 20, None, ("7g7f", "3c3d"))],
            strength_level=lvl,
        )
    )
    svc = GameApplicationService(
        initial_human_turn=Turn.SENTE,
        initial_persona=get_preset_persona(PERSONA_ID_ALICE),
        engine_analyzer=engine,
        initial_game_mode=GameMode.COACHING,
        initial_support_frequency=SupportFrequency.NORMAL,
    )
    try:
        with EmbeddedMcpServer(svc, host="127.0.0.1", port=0) as server:
            async with (
                streamable_http_client(server.endpoint_url) as (read_stream, write_stream),
                ClientSession(read_stream, write_stream) as session,
            ):
                await session.initialize()

                # ヒントを 1 回使用してから人間が投了し終局させる
                svc.set_hint_stage(HintStage.STRATEGY)
                _ = await session.call_tool("wait_for_turn", {"timeout_sec": 2.0})

                t_resign = threading.Timer(0.05, lambda: svc.resign(Participant.HUMAN))
                t_resign.start()
                try:
                    end_ev = _extract_payload(
                        await session.call_tool("wait_for_turn", {"timeout_sec": 3.0})
                    )
                finally:
                    t_resign.cancel()

                assert end_ev["status"] == "game_finished"
                assert end_ev["game_mode"] == "coaching"
                assert end_ev["match_summary"] is not None
                assert end_ev["match_summary"]["game_mode"] == "coaching"
                assert end_ev["match_summary"]["coaching_stats"]["hint_count"] == 1
                assert end_ev["coaching_stats"]["hint_count"] == 1
                assert isinstance(end_ev["review_highlights"], list)
                assert "coaching_stats" in end_ev["next_action"]
                assert "review_highlights" in end_ev["next_action"]
                assert "必ず 1 通送信" in end_ev["next_action"]
                assert "wait_for_turn" not in end_ev["next_action"]
                assert "惜敗" in end_ev["next_action"]
                assert end_ev["agent_persona"]["role"] == "coach"

                # 終局総評を send_chat_message で送信すると終了案内が返り局面不変
                before_end = svc.get_snapshot()
                review_chat = _extract_payload(
                    await session.call_tool(
                        "send_chat_message",
                        {"message": "よく頑張りましたわ。次の対局では必ず勝利を掴みますのよ！"},
                    )
                )
                assert review_chat["accepted"] is True
                assert "コーチ総評" in review_chat["next_action"]
                assert "終了" in review_chat["next_action"]
                assert "wait_for_turn" not in review_chat["next_action"]
                assert svc.get_snapshot().position == before_end.position
                assert svc.get_snapshot().result == before_end.result

                # タッグ勝利および引き分け時の next_action 文言検証
                win_snap = replace(
                    svc.get_snapshot(),
                    result=GameResult(winner=Turn.SENTE, reason=GameEndReason.CHECKMATE),
                )
                win_state = serialize_game_state(win_snap)
                assert "タッグ勝利" in win_state["next_action"]
                assert "必ず 1 通送信" in win_state["next_action"]

                draw_snap = replace(
                    svc.get_snapshot(),
                    result=GameResult(winner=None, reason=GameEndReason.REPETITION),
                )
                draw_state = serialize_game_state(draw_snap)
                assert "引き分け" in draw_state["next_action"]
                assert "必ず 1 通送信" in draw_state["next_action"]

                # 新規対局切替（コーチングモード）の game_restarted ガイダンス検証
                svc.start_new_game(
                    human_turn=Turn.SENTE,
                    force=True,
                    game_mode=GameMode.COACHING,
                )
                restart_ev = _extract_payload(
                    await session.call_tool(
                        "wait_for_turn",
                        {"timeout_sec": 3.0, "expected_game_id": 1},
                    )
                )
                assert restart_ev["status"] == "game_restarted"
                assert restart_ev["game_mode"] == "coaching"
                assert "味方のコーチ" in restart_ev["next_action"]
                assert "wait_for_turn" in restart_ev["next_action"]
    finally:
        svc.shutdown()


async def test_normal_mode_regression_keeps_existing_contract() -> None:
    """通常対局モードで coaching_context 非付与・通常ロールプレイ・make_move 受理を維持する."""
    svc = GameApplicationService(
        initial_human_turn=Turn.GOTE,
        initial_persona=get_preset_persona(PERSONA_ID_ALICE),
        initial_game_mode=GameMode.NORMAL,
    )
    try:
        with EmbeddedMcpServer(svc, host="127.0.0.1", port=0) as server:
            async with (
                streamable_http_client(server.endpoint_url) as (read_stream, write_stream),
                ClientSession(read_stream, write_stream) as session,
            ):
                await session.initialize()

                state = _extract_payload(await session.call_tool("get_game_state", {}))
                assert state["game_mode"] == "normal"
                assert "coaching_context" not in state
                assert state["is_agent_turn"] is True
                assert state["status"] == "agent_turn"
                assert "role" not in state["agent_persona"]
                assert "味方のコーチ" not in state["next_action"]

                move_res = _extract_payload(
                    await session.call_tool("make_move", {"move_usi": "7g7f"})
                )
                assert move_res["accepted"] is True
                assert move_res["game_state"]["move_number"] == 1
                assert "coaching_context" not in move_res["game_state"]

                resign_res = _extract_payload(await session.call_tool("resign", {}))
                assert resign_res["accepted"] is True
                assert resign_res["game_state"]["status"] == "finished"
    finally:
        svc.shutdown()
