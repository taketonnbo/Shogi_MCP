"""振り返り質問の MCP 連携（検証済み事実ペイロード・安全拒否）結合テスト (#205).

`CN-COACH-011`, `CN-COACH-INV-001`, `CN-COACH-INV-008`, `CN-COACH-INV-009`,
`CN-MCP-005`, `CN-MCP-006`, `CN-MCP-009`, `CN-MCP-INV-001`〜`005` を検証する。
"""

from __future__ import annotations

import asyncio
import json
import threading
from typing import Any

import pytest
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client

from shogi_mcp.application import (
    PERSONA_ID_ALICE,
    REVIEW_FACT_ALLOWED_KEYS,
    CoachingActionNotAllowedError,
    GameApplicationService,
    GameEvent,
    GameEventKind,
    MoveReviewItem,
    MoveReviewVerdict,
    ReviewCandidateSummary,
    ReviewQuestion,
    ReviewQuestionKind,
    TurnWaitStatus,
    get_preset_persona,
)
from shogi_mcp.domain import GameMode, Participant, Turn
from shogi_mcp.mcp_server import EmbeddedMcpServer, serialize_review_question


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


def _make_sample_review_item() -> MoveReviewItem:
    return MoveReviewItem(
        move_index=15,
        turn=Turn.SENTE,
        played_move_usi="2g2f",
        played_move_ja="２六歩",
        recommended_move_usi="7g7f",
        recommended_move_ja="７六歩",
        score_before_cp=120,
        score_after_cp=-260,
        score_drop_cp=380,
        is_mated_after=False,
        mate_in_plies=None,
        missed_winning_mate=False,
        verdict=MoveReviewVerdict.BLUNDER,
        actual_pv=("2g2f", "8c8d", "2f2e"),
        actual_pv_ja=("２六歩", "８四歩", "２五歩"),
        recommended_pv=("7g7f", "3c3d", "2g2f"),
        recommended_pv_ja=("７六歩", "３四歩", "２六歩"),
        other_candidates=(
            ReviewCandidateSummary(
                rank=2,
                move_usi="5g5f",
                move_ja="５六歩",
                score_cp=80,
                mate_plies=None,
                pv=("5g5f", "8c8d"),
                pv_ja=("５六歩", "８四歩"),
            ),
        ),
        summary_ja="15手目 ２六歩：評価値差 -380点相当（見直し推奨）",
        offline_commentary_ja=(
            "15手目 ２六歩：評価値差 -380点相当（見直し推奨）。 推奨手は「７六歩」です。"
        ),
        analysis_available=True,
    )


def _start_mcp(service: GameApplicationService) -> EmbeddedMcpServer:
    server = EmbeddedMcpServer(service, host="127.0.0.1", port=0)
    server.start()
    return server


def test_review_question_wait_payload_and_response_flow() -> None:
    """振り返り質問送信 → wait_for_turn 起床 → 検証済み事実ペイロード検証 → 応答分離配信."""
    service = GameApplicationService(
        initial_human_turn=Turn.SENTE,
        initial_persona=get_preset_persona(PERSONA_ID_ALICE),
        auto_start_bot=False,
    )
    events: list[GameEvent] = []
    service.subscribe(events.append)
    service.apply_move(Participant.HUMAN, "7g7f")
    service.send_chat(Participant.HUMAN, "通常対局のチャットです")
    before_snap = service.get_snapshot()
    before_chat = service.get_chat_messages()

    server = _start_mcp(service)
    try:

        async def _scenario() -> None:
            async with (
                streamable_http_client(server.endpoint_url) as (read_stream, write_stream),
                ClientSession(read_stream, write_stream) as session,
            ):
                await session.initialize()

                # 公開ツール 9 件固定契約（get_review_context を含む）
                tools_res = await session.list_tools()
                assert {t.name for t in tools_res.tools} == {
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

                # 振り返りモード外では review_mode=False を安全に返す
                outside_ctx = _extract_payload(await session.call_tool("get_review_context", {}))
                assert outside_ctx["review_mode"] is False
                assert outside_ctx["context"] is None

                review_snap = service.enter_review_mode()
                assert review_snap.is_review_mode is True
                assert service.is_review_mode_active() is True

                sample_ctx: dict[str, object] = {
                    "match_title": "テスト対局",
                    "move_index": 3,
                    "sfen": "lnsgkgsnl/1r5b1/ppppppppp/9/9/9/PPPPPPPPP/1B5R1/LNSGKGSNL b - 1",
                }
                service.set_review_context(sample_ctx)
                inside_ctx = _extract_payload(await session.call_tool("get_review_context", {}))
                assert inside_ctx["review_mode"] is True
                assert inside_ctx["context"] == sample_ctx
                assert inside_ctx["agent_persona"]["name"] == "アリス・白鷺"

                # 振り返り専用アドバイザーをセバスチャンへ切替 → 対局ペルソナはアリスのまま独立
                sebastian = get_preset_persona("sebastian")
                service.set_review_advisor_persona(sebastian)
                switched_ctx = _extract_payload(await session.call_tool("get_review_context", {}))
                assert switched_ctx["agent_persona"]["name"] == sebastian.display_name
                switched_state = _extract_payload(await session.call_tool("get_game_state", {}))
                assert switched_state["agent_persona"]["name"] == sebastian.display_name
                assert sebastian.display_name in switched_state["next_action"]
                assert "アリス" not in switched_state["next_action"]
                assert service.get_persona().persona_id == "alice"
                # 検証後、以降の主張のためリセット
                service.set_review_advisor_persona(None)

                # ツール一覧の get_review_context 説明に振り返り依頼トリガーが含まれる
                tools_result = await session.list_tools()
                review_tool = next(t for t in tools_result.tools if t.name == "get_review_context")
                assert "試合の振り返り" in (review_tool.description or "")

                state = _extract_payload(await session.call_tool("get_game_state", {}))
                assert state["is_review_mode"] is True
                assert state["is_agent_turn"] is False
                assert state["agent_persona"]["role"] == "coach"
                assert "振り返りモード" in state["next_action"]

                # wait_for_turn を先に開始し、別スレッドから質問を投げる
                item = _make_sample_review_item()
                target_sfen = before_snap.sfen
                asked_holder: list[ReviewQuestion] = []

                def _ask_later() -> None:
                    threading.Event().wait(0.08)
                    asked_holder.append(
                        service.ask_review_question(
                            item,
                            sfen=target_sfen,
                            question_text="ここもっとこうしたらよかった？",
                            question_kind=ReviewQuestionKind.RECOMMENDED_AIM,
                        )
                    )

                asker = threading.Thread(target=_ask_later, daemon=True)
                asker.start()

                wait_res = _extract_payload(
                    await session.call_tool("wait_for_turn", {"timeout_sec": 5.0})
                )
                asker.join(timeout=2.0)

                assert len(asked_holder) == 1
                asked = asked_holder[0]
                assert wait_res["status"] == TurnWaitStatus.REVIEW_QUESTION.value
                assert wait_res["review_mode"] is True
                assert wait_res["agent_persona"]["role"] == "coach"

                rq = wait_res["review_question"]
                assert rq["request_id"] == asked.request_id
                assert rq["move_index"] == 15
                assert rq["sfen"] == target_sfen
                assert rq["question_text"] == "ここもっとこうしたらよかった？"
                assert rq["question_kind"] == ReviewQuestionKind.RECOMMENDED_AIM.value
                assert rq["played_move_usi"] == "2g2f"
                assert rq["played_move_ja"] == "２六歩"
                assert rq["recommended_move_usi"] == "7g7f"
                assert rq["recommended_move_ja"] == "７六歩"
                assert rq["score_drop_cp"] == 380
                assert rq["is_mated_after"] is False
                assert rq["actual_pv"] == ["2g2f", "8c8d", "2f2e"]
                assert rq["recommended_pv"] == ["7g7f", "3c3d", "2g2f"]
                assert rq["offline_response_ja"]
                assert set(rq.keys()) <= REVIEW_FACT_ALLOWED_KEYS

                next_action = wait_res["next_action"]
                assert "固定の原因ラベル" in next_action
                assert "メタ用語" in next_action
                assert "アリス" in next_action
                assert "現在の担当: アリス・白鷺" in next_action
                assert "別キャラ名での名乗り禁止" in next_action
                assert "アリス・白鷺" in wait_res["reason"]
                assert "send_chat_message" in next_action
                assert "wait_for_turn" in next_action

                # MCP から send_chat_message で回答すると通常チャット履歴を汚さず GUI へ届く
                send_res = _extract_payload(
                    await session.call_tool(
                        "send_chat_message",
                        {"message": "７六歩から先に形を整えると良さそうですわ。"},
                    )
                )
                assert send_res["accepted"] is True
                assert send_res["review_mode"] is True
                assert send_res["request_id"] == asked.request_id
                assert send_res["message"]["text"] == "７六歩から先に形を整えると良さそうですわ。"

                responses = service.get_review_responses(request_id=asked.request_id)
                assert len(responses) == 1
                assert responses[0].text == "７六歩から先に形を整えると良さそうですわ。"
                assert responses[0].move_index == 15

                review_resp_events = [
                    e for e in events if e.kind is GameEventKind.REVIEW_RESPONSE_RECEIVED
                ]
                assert len(review_resp_events) == 1
                assert review_resp_events[0].review_response == responses[0]

                # 進行中対局の盤面・手番・履歴・結果・通常チャット履歴が一切不変
                after_snap = service.get_snapshot()
                assert after_snap.sfen == before_snap.sfen
                assert after_snap.move_history == before_snap.move_history
                assert after_snap.current_participant is before_snap.current_participant
                assert after_snap.result == before_snap.result
                assert service.get_chat_messages() == before_chat

                chat_res = _extract_payload(await session.call_tool("get_chat_messages", {}))
                assert chat_res["count"] == len(before_chat)

                service.exit_review_mode()

        asyncio.run(_scenario())
    finally:
        server.stop()
        service.shutdown()


def test_review_mode_rejects_mcp_move_and_resign_without_mutation() -> None:
    """振り返り中の make_move / resign は進行中・終局済みいずれでも盤面・履歴・結果不変で拒否."""
    service = GameApplicationService(
        initial_human_turn=Turn.SENTE,
        auto_start_bot=False,
    )
    service.apply_move(Participant.HUMAN, "7g7f")
    # 現在はエージェント（後手）の手番！
    before = service.get_snapshot()
    assert before.current_participant is Participant.AGENT
    service.enter_review_mode()

    server = _start_mcp(service)
    try:

        async def _scenario() -> None:
            async with (
                streamable_http_client(server.endpoint_url) as (read_stream, write_stream),
                ClientSession(read_stream, write_stream) as session,
            ):
                await session.initialize()

                # 進行中対局のエージェント手番でも安全拒否
                move_res = _extract_payload(
                    await session.call_tool("make_move", {"move_usi": "8c8d"})
                )
                assert move_res["accepted"] is False
                assert move_res["error_code"] == "review_mode_move_not_allowed"

                resign_res = _extract_payload(await session.call_tool("resign", {}))
                assert resign_res["accepted"] is False
                assert resign_res["error_code"] == "review_mode_resign_not_allowed"

                mid = service.get_snapshot()
                assert mid.sfen == before.sfen
                assert mid.move_history == before.move_history
                assert mid.current_participant is Participant.AGENT
                assert mid.result is None

                # 振り返り終了 → 通常対局で人間が投了 → 再度振り返りモードへ
                service.exit_review_mode()
                service.resign(Participant.HUMAN)
                finished = service.get_snapshot()
                assert finished.is_finished is True
                assert finished.result is not None

                service.enter_review_mode()
                # 終局済みでも review_mode_* で安全拒否し、結果・履歴を一切変えない
                move_fin = _extract_payload(
                    await session.call_tool("make_move", {"move_usi": "8c8d"})
                )
                assert move_fin["accepted"] is False
                assert move_fin["error_code"] == "review_mode_move_not_allowed"

                resign_fin = _extract_payload(await session.call_tool("resign", {}))
                assert resign_fin["accepted"] is False
                assert resign_fin["error_code"] == "review_mode_resign_not_allowed"

                # 終局済みであっても振り返り中は GAME_FINISHED ではなく REVIEW_QUESTION で起床
                item = _make_sample_review_item()
                service.ask_review_question(
                    item, sfen=finished.sfen, question_text="最後の振り返り"
                )
                wait_res = _extract_payload(
                    await session.call_tool("wait_for_turn", {"timeout_sec": 2.0})
                )
                assert wait_res["status"] == TurnWaitStatus.REVIEW_QUESTION.value

                after_fin = service.get_snapshot()
                assert after_fin.sfen == finished.sfen
                assert after_fin.move_history == finished.move_history
                assert after_fin.result == finished.result

                service.exit_review_mode()

        asyncio.run(_scenario())
    finally:
        server.stop()
        service.shutdown()


def test_exit_review_mode_restores_normal_and_coaching_behavior() -> None:
    """exit_review_mode 後は通常対局・コーチングモードの挙動が完全維持される."""
    # 1. 通常対局
    normal_svc = GameApplicationService(initial_human_turn=Turn.SENTE, auto_start_bot=False)
    normal_svc.apply_move(Participant.HUMAN, "7g7f")
    normal_svc.enter_review_mode()
    # 振り返り中は質問なしで wait_for_turn が TURN_ARRIVED に誤起床しない
    assert normal_svc.wait_for_agent_turn(timeout=0.05).status is TurnWaitStatus.TIMEOUT

    normal_svc.exit_review_mode()
    assert normal_svc.is_review_mode_active() is False
    # 解除後は即座に TURN_ARRIVED が返り、着手と通常チャット履歴が動作する
    outcome = normal_svc.wait_for_agent_turn(timeout=1.0)
    assert outcome.status is TurnWaitStatus.TURN_ARRIVED
    after_move = normal_svc.apply_move(Participant.AGENT, "8c8d", comment="通常着手")
    assert after_move.current_participant is Participant.HUMAN
    chat_msg, review_resp = normal_svc.send_agent_mcp_message("通常返信")
    assert chat_msg is not None
    assert review_resp is None
    assert any(m.text == "通常返信" for m in normal_svc.get_chat_messages())
    normal_svc.shutdown()

    # 2. コーチングモード
    coach_svc = GameApplicationService(
        initial_human_turn=Turn.SENTE,
        initial_game_mode=GameMode.COACHING,
        auto_start_bot=False,
    )
    coach_svc.enter_review_mode()
    with pytest.raises(CoachingActionNotAllowedError) as exc_move_rev:
        coach_svc.apply_move(Participant.AGENT, "8c8d")
    assert exc_move_rev.value.code == "review_mode_move_not_allowed"

    coach_svc.exit_review_mode()
    with pytest.raises(CoachingActionNotAllowedError) as exc_move_coach:
        coach_svc.apply_move(Participant.AGENT, "8c8d")
    assert exc_move_coach.value.code == "coaching_mode_move_not_allowed"
    with pytest.raises(CoachingActionNotAllowedError) as exc_resign_coach:
        coach_svc.resign(Participant.AGENT)
    assert exc_resign_coach.value.code == "coaching_mode_resign_not_allowed"
    coach_svc.shutdown()


def test_review_payload_never_contains_fixed_cause_labels_or_outside_review_mode() -> None:
    """固定原因ラベルがペイロードに混入せず、振り返りモード外の質問送信は安全拒否される."""
    item = _make_sample_review_item()
    svc = GameApplicationService(initial_human_turn=Turn.SENTE, auto_start_bot=False)
    try:
        sfen = svc.get_snapshot().sfen
        with pytest.raises(CoachingActionNotAllowedError) as exc_info:
            svc.ask_review_question(item, sfen=sfen, question_text="振り返り外テスト")
        assert exc_info.value.code == "review_mode_required"

        question = ReviewQuestion.from_review_item(
            item,
            sfen=sfen,
            question_kind=ReviewQuestionKind.ACTUAL_CONTINUATION,
            request_id="review-fixed-check",
        )
        serialized = serialize_review_question(question)
        assert set(serialized.keys()) <= REVIEW_FACT_ALLOWED_KEYS
        forbidden_keys = {
            "cause_label",
            "cause_labels",
            "mistake_reason",
            "reason_label",
            "diagnosis_label",
            "error_type",
        }
        assert not (set(serialized.keys()) & forbidden_keys)
        serialized_text = json.dumps(serialized, ensure_ascii=False)
        for label in ("焦り", "油断", "うっかりミス"):
            assert label not in serialized_text
    finally:
        svc.shutdown()


def test_review_question_fifo_binding_prevents_overwrite_on_consecutive_wait() -> None:
    """連続質問・再待機時でもアクティブ質問 FIFO により Q1→Q2 へ正確に紐付けられる."""
    item1 = _make_sample_review_item()
    item2 = MoveReviewItem(
        move_index=21,
        turn=Turn.SENTE,
        played_move_usi="8h2b+",
        played_move_ja="２二角成",
        recommended_move_usi="7g7f",
        recommended_move_ja="７六歩",
        score_before_cp=50,
        score_after_cp=-180,
        score_drop_cp=230,
        is_mated_after=False,
        mate_in_plies=None,
        missed_winning_mate=False,
        verdict=MoveReviewVerdict.QUESTION,
        summary_ja="21手目 ２二角成：評価値差 -230点相当（やや疑問）",
        offline_commentary_ja="21手目 ２二角成：評価値差 -230点相当（やや疑問）。",
        analysis_available=True,
    )
    svc = GameApplicationService(initial_human_turn=Turn.SENTE, auto_start_bot=False)
    try:
        sfen = svc.get_snapshot().sfen
        svc.enter_review_mode()
        q1 = svc.ask_review_question(item1, sfen=sfen, question_text="1問目の質問")
        q2 = svc.ask_review_question(item2, sfen=sfen, question_text="2問目の質問")

        # 応答前に Q1・Q2 を連続 pop しても上書きされない
        out1 = svc.wait_for_agent_turn(timeout=1.0)
        out2 = svc.wait_for_agent_turn(timeout=1.0)
        assert out1.status is TurnWaitStatus.REVIEW_QUESTION
        assert out2.status is TurnWaitStatus.REVIEW_QUESTION
        assert out1.review_question is not None
        assert out2.review_question is not None
        assert out1.review_question.request_id == q1.request_id
        assert out2.review_question.request_id == q2.request_id

        _, r1 = svc.send_agent_mcp_message("1問目の回答")
        _, r2 = svc.send_agent_mcp_message("2問目の回答")
        _, r3 = svc.send_agent_mcp_message("追加コメント")
        assert r1 is not None and r1.request_id == q1.request_id and r1.move_index == 15
        assert r2 is not None and r2.request_id == q2.request_id and r2.move_index == 21
        assert r3 is not None and r3.request_id == "" and r3.move_index is None
    finally:
        svc.shutdown()


def test_start_new_game_exits_review_mode_and_aligns_wait_reason() -> None:
    """振り返りモード中の start_new_game() で振り返り状態が解除され reason/next_action が整合."""
    svc = GameApplicationService(
        initial_human_turn=Turn.GOTE,
        initial_persona=get_preset_persona(PERSONA_ID_ALICE),
        auto_start_bot=False,
    )
    server = _start_mcp(svc)
    try:

        async def _scenario() -> None:
            async with (
                streamable_http_client(server.endpoint_url) as (read_stream, write_stream),
                ClientSession(read_stream, write_stream) as session,
            ):
                await session.initialize()
                svc.enter_review_mode()

                # invalid_parameter 時もトップレベル agent_persona が coach 文脈で一致する
                invalid_res = _extract_payload(
                    await session.call_tool("wait_for_turn", {"timeout_sec": -1})
                )
                assert invalid_res["status"] == "invalid_parameter"
                assert invalid_res["agent_persona"]["role"] == "coach"
                assert invalid_res["game_state"]["agent_persona"]["role"] == "coach"

                # 振り返り中に新規対局を開始すると _review_mode_active は安全解除される
                def _restart_later() -> None:
                    threading.Event().wait(0.08)
                    svc.start_new_game(human_turn=Turn.GOTE, force=True)

                restarter = threading.Thread(target=_restart_later, daemon=True)
                restarter.start()
                restarted = _extract_payload(
                    await session.call_tool("wait_for_turn", {"timeout_sec": 5.0})
                )
                restarter.join(timeout=2.0)

                assert restarted["status"] == TurnWaitStatus.GAME_RESTARTED.value
                assert svc.is_review_mode_active() is False
                assert "is_review_mode" not in restarted["game_state"]
                assert restarted["game_state"]["is_agent_turn"] is True
                assert "make_move" in restarted["reason"]
                assert "make_move" in restarted["next_action"]

        asyncio.run(_scenario())
    finally:
        server.stop()
        svc.shutdown()


def test_review_question_rejects_blank_question_text() -> None:
    """ReviewQuestion 直接生成時に空白のみの question_text を拒否する."""
    with pytest.raises(ValueError, match="question_text"):
        ReviewQuestion(
            move_index=1,
            sfen="lnsgkgsnl/1r5b1/ppppppppp/9/9/9/PPPPPPPPP/1B5R1/LNSGKGSNL b - 1",
            played_move_usi="7g7f",
            played_move_ja="７六歩",
            question_text="   ",
        )
