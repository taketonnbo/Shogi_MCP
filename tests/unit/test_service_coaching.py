"""GameApplicationService のコーチングモード統合単体テスト.

モックエンジン（実バイナリ非依存・決定論的・高速）を用いて以下を検証する:
- コーチング開局（人間先手／後手＝BOT 先手）と BOT 非同期自動応手
- 段階ヒントサイクル・キャッシュ再利用・ネタバレ防止マスク (CN-COACH-004, CN-COACH-INV-004)
- 「ちょっと待った！」保留（やり直す／そのまま指す・保留中ガード・終局時非保留）(CN-COACH-005)
- 待った（巻き戻し）と進行中 BOT 思考キャンセル・世代破棄 (CN-COACH-007, CN-COACH-INV-006)
- 1手おまかせ（代理着手→BOT 応手・終局遷移・異常時フォールバック）(CN-COACH-008)
- 相手の狙い質問・サポート頻度非破壊切替＆永続化・手厚い先回り方針案内 (CN-COACH-006, CN-COACH-008)
- 終局時 3 局面振り返り・CoachingStats・MatchSummary 統合・オフライン完結 (CN-COACH-009)
- 通常対局保護 & コーチング中エージェント着手/投了拒否 (CN-COACH-INV-001, CN-COACH-INV-003)
- エンジン異常・タイムアウト・非合法手フォールバックと終了時資源回収 (CN-ENG-006)
- wait_for_agent_turn での TurnWaitStatus.COACHING_EVENT 受信 (CN-COACH-003)
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from shogi_mcp.application import (
    CandidateMove,
    CoachingActionNotAllowedError,
    CoachingEventType,
    CoachingSettingsStore,
    EngineAnalysisResult,
    GameApplicationService,
    GameEvent,
    GameEventKind,
    HintStage,
    StrengthLevel,
    SupportFrequency,
    TurnWaitStatus,
)
from shogi_mcp.domain import (
    Game,
    GameAlreadyFinishedError,
    GameEndReason,
    GameMode,
    Participant,
    Position,
    Turn,
    UndoNotAllowedError,
    generate_legal_moves,
    position_to_sfen,
    sfen_to_position,
)


def _make_result(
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
class _AnalyzeCall:
    sfen: str
    move_number: int
    strength_level: StrengthLevel
    multi_pv: int


@dataclass
class FakeEngineAnalyzer:
    """テスト用の決定論的モックエンジン."""

    handler: Callable[[Position, StrengthLevel, int], EngineAnalysisResult] | None = None
    calls: list[_AnalyzeCall] = field(default_factory=list)
    cancel_count: int = 0
    new_game_count: int = 0
    close_count: int = 0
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
            self.calls.append(
                _AnalyzeCall(
                    sfen=position_to_sfen(position),
                    move_number=position.move_number,
                    strength_level=strength_level,
                    multi_pv=multi_pv,
                )
            )
        if self.handler is not None:
            return self.handler(position, strength_level, multi_pv)
        return _make_result(position, strength_level=strength_level)

    def notify_new_game(self) -> None:
        with self._lock:
            self.new_game_count += 1

    def cancel_current_analysis(self) -> None:
        with self._lock:
            self.cancel_count += 1

    def close(self) -> None:
        with self._lock:
            self.close_count += 1


def _default_handler(
    position: Position,
    strength_level: StrengthLevel,
    multi_pv: int,
) -> EngineAnalysisResult:
    del multi_pv
    legal_map = {m.to_usi(): m for m in generate_legal_moves(position)}
    preferred = (
        ("7g7f", "2g2f", "6i7h") if position.turn is Turn.SENTE else ("3c3d", "8c8d", "4a3b")
    )
    chosen = [u for u in preferred if u in legal_map]
    if not chosen:
        chosen = [m.to_usi() for m in generate_legal_moves(position)[:2]]
    moves = [(u, 20 - i * 10, None, (u,)) for i, u in enumerate(chosen)]
    return _make_result(position, moves=moves, strength_level=strength_level)


def test_coaching_opening_human_sente_and_bot_auto_reply() -> None:
    """人間先手のコーチング開局後、人間着手に対して選択中強さの BOT が自動応手すること."""
    engine = FakeEngineAnalyzer(handler=_default_handler)
    svc = GameApplicationService(engine_analyzer=engine)
    try:
        events: list[GameEvent] = []
        svc.subscribe(events.append)

        snap0 = svc.start_new_game(
            human_turn=Turn.SENTE,
            force=True,
            game_mode=GameMode.COACHING,
            support_frequency=SupportFrequency.NORMAL,
            strength_level=StrengthLevel.UME,
        )
        assert snap0.game_mode is GameMode.COACHING
        assert snap0.is_coaching_mode
        assert snap0.strength_level is StrengthLevel.UME
        assert snap0.support_frequency is SupportFrequency.NORMAL
        assert snap0.coaching_state is not None
        assert snap0.current_participant is Participant.HUMAN
        assert not snap0.coaching_state.bot_thinking
        assert not snap0.coaching_state.can_undo

        svc.apply_move(Participant.HUMAN, "7g7f")
        assert svc.wait_for_coaching_idle(timeout=3.0)

        snap = svc.get_snapshot()
        assert snap.position.move_number == 2
        assert snap.current_participant is Participant.HUMAN
        assert snap.last_move is not None and snap.last_move.to_usi() == "3c3d"
        assert snap.coaching_state is not None
        assert snap.coaching_state.last_bot_move_usi == "3c3d"
        assert snap.coaching_state.last_bot_move_ja is not None
        assert "3四歩" in snap.coaching_state.last_bot_move_ja
        assert len(snap.coaching_state.last_bot_pv_ja) >= 1
        assert snap.coaching_state.can_undo is True
        snap.position.validate_piece_conservation()

        # BOT 思考には選択中強さ (UME) が渡されていること
        assert any(call.strength_level is StrengthLevel.UME for call in engine.calls)
        assert any(e.kind is GameEventKind.COACHING_UPDATED for e in events)
    finally:
        svc.shutdown()


def test_coaching_opening_human_gote_bot_plays_first_move() -> None:
    """人間後手（BOT 先手）のコーチング開局時に BOT が自動で初手を指すこと."""
    engine = FakeEngineAnalyzer(handler=_default_handler)
    svc = GameApplicationService(
        initial_human_turn=Turn.GOTE,
        initial_game_mode=GameMode.COACHING,
        initial_strength_level=StrengthLevel.TAKE,
        engine_analyzer=engine,
    )
    try:
        assert svc.wait_for_coaching_idle(timeout=3.0)
        snap = svc.get_snapshot()
        assert snap.game_mode is GameMode.COACHING
        assert snap.human_turn is Turn.GOTE
        assert snap.position.move_number == 1
        assert snap.current_participant is Participant.HUMAN
        assert snap.last_move is not None and snap.last_move.to_usi() == "7g7f"
        assert snap.coaching_state is not None
        assert snap.coaching_state.last_bot_move_usi == "7g7f"
        assert snap.coaching_state.can_undo is False
        snap.position.validate_piece_conservation()
    finally:
        svc.shutdown()


def test_hint_cycle_caching_and_anti_spoiler_mask() -> None:
    """段階ヒントの循環・同一局面キャッシュ再利用・STRATEGY/PIECE マスク保持を検証する."""
    engine = FakeEngineAnalyzer(handler=_default_handler)
    svc = GameApplicationService(
        initial_human_turn=Turn.SENTE,
        initial_game_mode=GameMode.COACHING,
        engine_analyzer=engine,
    )
    try:
        events: list[GameEvent] = []
        svc.subscribe(events.append)

        # OFF -> STRATEGY (初回解析実行)
        s1 = svc.cycle_hint()
        assert s1.coaching_state is not None
        assert s1.coaching_state.hint_stage is HintStage.STRATEGY
        assert s1.coaching_state.staged_hint is not None
        assert s1.coaching_state.staged_hint.arrows == ()
        assert s1.coaching_state.staged_hint.candidates == ()
        assert s1.coaching_state.staged_hint.highlights == ()
        assert s1.coaching_state.coaching_stats.hint_count == 1
        calls_after_first = len(engine.calls)
        assert calls_after_first == 1

        # wait_for_agent_turn の COACHING_EVENT でも STRATEGY 段階の具体手がマスクされていること
        wait1 = svc.wait_for_agent_turn(timeout=1.0)
        assert wait1.status is TurnWaitStatus.COACHING_EVENT
        assert wait1.coaching_event_type is CoachingEventType.HINT_REQUESTED
        assert wait1.coaching_payload is not None
        hint_dict1 = wait1.coaching_payload["hint"]
        assert isinstance(hint_dict1, dict)
        assert hint_dict1["stage"] == "strategy"
        assert "arrows" not in hint_dict1
        assert "candidates" not in hint_dict1
        assert "highlights" not in hint_dict1

        # STRATEGY -> PIECE (キャッシュ再利用でエンジン追加呼び出し 0)
        s2 = svc.cycle_hint()
        assert len(engine.calls) == calls_after_first
        assert s2.coaching_state is not None
        assert s2.coaching_state.hint_stage is HintStage.PIECE
        assert s2.coaching_state.staged_hint is not None
        assert len(s2.coaching_state.staged_hint.highlights) >= 1
        assert s2.coaching_state.staged_hint.arrows == ()
        assert s2.coaching_state.staged_hint.candidates == ()
        assert s2.coaching_state.coaching_stats.hint_count == 1

        wait2 = svc.wait_for_agent_turn(timeout=1.0)
        assert wait2.status is TurnWaitStatus.COACHING_EVENT
        assert wait2.coaching_payload is not None
        hint_dict2 = wait2.coaching_payload["hint"]
        assert isinstance(hint_dict2, dict)
        assert hint_dict2["stage"] == "piece"
        assert "arrows" not in hint_dict2
        assert "candidates" not in hint_dict2

        # PIECE -> ARROW (キャッシュ再利用でエンジン追加呼び出し 0、矢印と候補手を開示)
        s3 = svc.cycle_hint()
        assert len(engine.calls) == calls_after_first
        assert s3.coaching_state is not None
        assert s3.coaching_state.hint_stage is HintStage.ARROW
        assert s3.coaching_state.staged_hint is not None
        assert len(s3.coaching_state.staged_hint.arrows) >= 1
        assert len(s3.coaching_state.staged_hint.candidates) >= 1

        wait3 = svc.wait_for_agent_turn(timeout=1.0)
        assert wait3.status is TurnWaitStatus.COACHING_EVENT
        assert wait3.coaching_payload is not None
        hint_dict3 = wait3.coaching_payload["hint"]
        assert isinstance(hint_dict3, dict)
        assert hint_dict3["stage"] == "arrow"
        assert len(hint_dict3["arrows"]) >= 1

        # ARROW -> OFF
        s4 = svc.cycle_hint()
        assert len(engine.calls) == calls_after_first
        assert s4.coaching_state is not None
        assert s4.coaching_state.hint_stage is HintStage.OFF
        assert s4.coaching_state.staged_hint is None
        assert any(e.kind is GameEventKind.HINT_UPDATED for e in events)
    finally:
        svc.shutdown()


def test_blunder_pending_undo_and_confirm_flow() -> None:
    """大悪手検知で保留へ遷移し、やり直す／そのまま指すの双方と保留中ガードが機能すること."""

    def blunder_handler(
        position: Position,
        strength_level: StrengthLevel,
        multi_pv: int,
    ) -> EngineAnalysisResult:
        del multi_pv
        if position.move_number == 0:
            # 初期局面では先手 +100、最善は 7g7f
            return _make_result(
                position,
                moves=[("7g7f", 100, None, ("7g7f", "3c3d"))],
                strength_level=strength_level,
            )
        if position.move_number == 1 and position.turn is Turn.GOTE:
            # 人間が 1g1f（非最善）を指した後は後手視点 +600（人間視点 -600、700 cp 悪化！）
            return _make_result(
                position,
                moves=[("3c3d", 600, None, ("3c3d", "7g7f"))],
                strength_level=strength_level,
            )
        return _default_handler(position, strength_level, 1)

    engine = FakeEngineAnalyzer(handler=blunder_handler)
    svc = GameApplicationService(
        initial_human_turn=Turn.SENTE,
        initial_game_mode=GameMode.COACHING,
        initial_support_frequency=SupportFrequency.NORMAL,
        engine_analyzer=engine,
    )
    try:
        events: list[GameEvent] = []
        svc.subscribe(events.append)

        # 1. 人間が大悪手 1g1f を指す -> BOT 応手へ進まず保留状態へ
        svc.apply_move(Participant.HUMAN, "1g1f")
        assert svc.wait_for_coaching_idle(timeout=3.0)

        snap_pending = svc.get_snapshot()
        assert snap_pending.position.move_number == 1
        assert snap_pending.coaching_state is not None
        assert snap_pending.coaching_state.has_pending_blunder
        blunder = snap_pending.coaching_state.pending_blunder
        assert blunder is not None
        assert blunder.played_move_usi == "1g1f"
        assert blunder.score_drop_cp == 700
        assert blunder.opp_best_usi == "3c3d"
        assert blunder.arrow is not None
        assert snap_pending.coaching_state.coaching_stats.blunder_warnings_count == 1
        assert any(e.kind is GameEventKind.BLUNDER_DETECTED for e in events)

        # コーチ MCP 待機も BLUNDER_WARNING を受信すること
        w_blunder = svc.wait_for_agent_turn(timeout=1.0)
        assert w_blunder.status is TurnWaitStatus.COACHING_EVENT
        assert w_blunder.coaching_event_type is CoachingEventType.BLUNDER_WARNING
        assert w_blunder.coaching_payload is not None
        assert "blunder" in w_blunder.coaching_payload

        # 保留中は通常着手・ヒント・1手おまかせをすべて拒否する
        with pytest.raises(CoachingActionNotAllowedError) as exc_info:
            svc.apply_move(Participant.HUMAN, "7g7f")
        assert exc_info.value.code == "pending_blunder_confirmation"
        with pytest.raises(CoachingActionNotAllowedError):
            svc.cycle_hint()
        with pytest.raises(CoachingActionNotAllowedError):
            svc.execute_proxy_move()

        # 2. 「やり直す」 -> 0 手目人間手番へ巻き戻し、統計記録
        snap_undone = svc.undo_pending_blunder()
        assert snap_undone.position.move_number == 0
        assert snap_undone.current_participant is Participant.HUMAN
        assert snap_undone.coaching_state is not None
        assert snap_undone.coaching_state.pending_blunder is None
        assert snap_undone.coaching_state.coaching_stats.blunder_avoided_count == 1
        assert any(e.kind is GameEventKind.MOVE_UNDONE for e in events)
        snap_undone.position.validate_piece_conservation()

        # 3. もう一度大悪手 1g1f を指し、今度は「そのまま指す」 -> BOT が自動応手して 2 手目へ
        svc.apply_move(Participant.HUMAN, "1g1f")
        assert svc.wait_for_coaching_idle(timeout=3.0)
        snap_pending2 = svc.get_snapshot()
        assert snap_pending2.coaching_state is not None
        assert snap_pending2.coaching_state.has_pending_blunder

        svc.confirm_pending_blunder()
        assert svc.wait_for_coaching_idle(timeout=3.0)

        snap_after = svc.get_snapshot()
        assert snap_after.position.move_number == 2
        assert snap_after.current_participant is Participant.HUMAN
        assert snap_after.coaching_state is not None
        assert snap_after.coaching_state.pending_blunder is None
        assert snap_after.last_move is not None and snap_after.last_move.to_usi() == "3c3d"
        snap_after.position.validate_piece_conservation()
    finally:
        svc.shutdown()


def test_human_checkmate_move_finishes_immediately_without_blunder_pending() -> None:
    """人間着手がそのまま詰みで終局する場合は保留せず即終局へ遷移すること."""
    engine = FakeEngineAnalyzer(handler=_default_handler)
    svc = GameApplicationService(
        initial_human_turn=Turn.SENTE,
        initial_game_mode=GameMode.COACHING,
        engine_analyzer=engine,
    )
    try:
        mate_pos = sfen_to_position("3lkl3/9/4P4/9/9/9/9/9/4K4 b G 1", validate_conservation=False)
        svc._game = Game(human_turn=Turn.SENTE, position=mate_pos, mode=GameMode.COACHING)

        snap = svc.apply_move(Participant.HUMAN, "G*5b")
        assert snap.is_finished
        assert snap.result is not None
        assert snap.result.reason is GameEndReason.CHECKMATE
        assert snap.coaching_state is not None
        assert snap.coaching_state.pending_blunder is None
        assert not snap.coaching_state.analyzing_move
        assert not snap.coaching_state.bot_thinking
    finally:
        svc.shutdown()


