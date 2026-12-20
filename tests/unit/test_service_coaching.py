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
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from shogi_mcp.application import (
    DEFAULT_BOT_MIN_MOVE_DELAY_SEC,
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
from shogi_mcp.application.coaching_runtime import (
    MAX_PENDING_COACHING_EVENTS,
    CoachingRuntimeState,
)
from shogi_mcp.domain import (
    Game,
    GameAlreadyFinishedError,
    GameEndReason,
    GameMode,
    NotYourTurnError,
    Participant,
    Position,
    Square,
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
    """段階ヒントの循環・キャッシュ再利用・マスク保持・松固定・キャラ無発話を検証する."""
    engine = FakeEngineAnalyzer(handler=_default_handler)
    svc = GameApplicationService(
        initial_human_turn=Turn.SENTE,
        initial_game_mode=GameMode.COACHING,
        initial_strength_level=StrengthLevel.UME,
        coach_strength_level=StrengthLevel.UME,
        engine_analyzer=engine,
    )
    try:
        events: list[GameEvent] = []
        svc.subscribe(events.append)

        # OFF -> STRATEGY (初回解析は BOT 強さにかかわらず常に松固定で実行)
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
        assert engine.calls[0].strength_level is StrengthLevel.MATSU

        # ヒント切替は盤面・チップ表示で完結し、MCP コーチを自動発話起床させない
        assert svc.wait_for_agent_turn(timeout=0.05).status is TurnWaitStatus.TIMEOUT
        hint_dict1 = s1.coaching_state.staged_hint.to_dict()
        assert hint_dict1["stage"] == "strategy"
        assert "arrows" not in hint_dict1
        assert "candidates" not in hint_dict1
        assert "highlights" not in hint_dict1

        # STRATEGY -> PIECE (キャッシュ再利用でエンジン追加呼び出し 0・自動発話なし)
        s2 = svc.cycle_hint()
        assert len(engine.calls) == calls_after_first
        assert s2.coaching_state is not None
        assert s2.coaching_state.hint_stage is HintStage.PIECE
        assert s2.coaching_state.staged_hint is not None
        assert len(s2.coaching_state.staged_hint.highlights) >= 1
        assert s2.coaching_state.staged_hint.arrows == ()
        assert s2.coaching_state.staged_hint.candidates == ()
        assert s2.coaching_state.coaching_stats.hint_count == 1
        assert svc.wait_for_agent_turn(timeout=0.05).status is TurnWaitStatus.TIMEOUT
        hint_dict2 = s2.coaching_state.staged_hint.to_dict()
        assert hint_dict2["stage"] == "piece"
        assert "arrows" not in hint_dict2
        assert "candidates" not in hint_dict2

        # PIECE -> ARROW (キャッシュ再利用で追加解析 0、矢印と候補手を開示・自動発話なし)
        s3 = svc.cycle_hint()
        assert len(engine.calls) == calls_after_first
        assert s3.coaching_state is not None
        assert s3.coaching_state.hint_stage is HintStage.ARROW
        assert s3.coaching_state.staged_hint is not None
        assert len(s3.coaching_state.staged_hint.arrows) >= 1
        assert len(s3.coaching_state.staged_hint.candidates) >= 1
        assert svc.wait_for_agent_turn(timeout=0.05).status is TurnWaitStatus.TIMEOUT
        hint_dict3 = s3.coaching_state.staged_hint.to_dict()
        assert hint_dict3["stage"] == "arrow"
        assert isinstance(hint_dict3["arrows"], list)
        assert len(hint_dict3["arrows"]) >= 1

        # ARROW -> OFF
        s4 = svc.cycle_hint()
        assert len(engine.calls) == calls_after_first
        assert s4.coaching_state is not None
        assert s4.coaching_state.hint_stage is HintStage.OFF
        assert s4.coaching_state.staged_hint is None
        assert any(e.kind is GameEventKind.HINT_UPDATED for e in events)
        assert svc.wait_for_agent_turn(timeout=0.05).status is TurnWaitStatus.TIMEOUT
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


def test_undo_cancels_inflight_bot_and_discards_stale_generation() -> None:
    """BOT 思考中に待ったまたは新規対局を行うと進行中思考を中断し古い結果を破棄すること."""
    bot_entered = threading.Event()
    bot_release = threading.Event()

    def blocking_bot_handler(
        position: Position,
        strength_level: StrengthLevel,
        multi_pv: int,
    ) -> EngineAnalysisResult:
        del multi_pv
        if (
            position.move_number == 1
            and position.turn is Turn.GOTE
            and strength_level is StrengthLevel.UME
        ):
            bot_entered.set()
            bot_release.wait(timeout=3.0)
            return _make_result(
                position, moves=[("3c3d", 0, None, ("3c3d",))], strength_level=strength_level
            )
        return _default_handler(position, strength_level, 1)

    engine = FakeEngineAnalyzer(handler=blocking_bot_handler)
    svc = GameApplicationService(
        initial_human_turn=Turn.SENTE,
        initial_game_mode=GameMode.COACHING,
        initial_strength_level=StrengthLevel.UME,
        engine_analyzer=engine,
    )
    try:
        svc.apply_move(Participant.HUMAN, "7g7f")
        assert bot_entered.wait(timeout=2.0)

        # BOT 思考中に「待った」を実行
        snap_undone = svc.undo_last_human_turn()
        assert snap_undone.position.move_number == 0
        assert snap_undone.current_participant is Participant.HUMAN
        assert snap_undone.coaching_state is not None
        assert snap_undone.coaching_state.bot_thinking is False
        assert snap_undone.coaching_state.coaching_stats.undo_count == 1
        assert engine.cancel_count >= 1

        # 古い世代の BOT スレッドを解放しても、局面へ誤適用されないこと (CN-COACH-INV-006)
        bot_release.set()
        assert svc.wait_for_coaching_idle(timeout=3.0)
        snap_after = svc.get_snapshot()
        assert snap_after.position.move_number == 0
        assert snap_after.current_participant is Participant.HUMAN
        snap_after.position.validate_piece_conservation()

        # 0 手目で履歴がないため再度の待ったは UndoNotAllowedError
        with pytest.raises(UndoNotAllowedError):
            svc.undo_last_human_turn()
    finally:
        bot_release.set()
        svc.shutdown()


def test_undo_two_plies_on_human_turn_restores_consistency() -> None:
    """人間手番で待ったを実行すると 2 手巻き戻して直前の人間手番へ整合復帰すること."""
    engine = FakeEngineAnalyzer(handler=_default_handler)
    svc = GameApplicationService(
        initial_human_turn=Turn.SENTE,
        initial_game_mode=GameMode.COACHING,
        engine_analyzer=engine,
    )
    try:
        svc.apply_move(Participant.HUMAN, "7g7f")
        assert svc.wait_for_coaching_idle(timeout=3.0)
        svc.apply_move(Participant.HUMAN, "2g2f")
        assert svc.wait_for_coaching_idle(timeout=3.0)
        assert svc.get_snapshot().position.move_number == 4

        snap = svc.undo_last_human_turn()
        assert snap.position.move_number == 2
        assert snap.current_participant is Participant.HUMAN
        assert snap.last_move is not None and snap.last_move.to_usi() == "3c3d"
        assert snap.coaching_state is not None
        assert snap.coaching_state.last_bot_move_usi == "3c3d"
        assert snap.coaching_state.coaching_stats.undo_count == 1
        snap.position.validate_piece_conservation()
    finally:
        svc.shutdown()


def test_proxy_move_applies_human_move_and_triggers_bot_and_checkmate() -> None:
    """1手おまかせが人間手番で推奨手を適用し、未終局時は BOT 応手・終局時は終局遷移すること."""
    engine = FakeEngineAnalyzer(handler=_default_handler)
    svc = GameApplicationService(
        initial_human_turn=Turn.SENTE,
        initial_game_mode=GameMode.COACHING,
        engine_analyzer=engine,
    )
    try:
        snap_proxy = svc.execute_proxy_move()
        assert snap_proxy.position.move_number == 1
        assert snap_proxy.last_move is not None and snap_proxy.last_move.to_usi() == "7g7f"
        assert snap_proxy.coaching_state is not None
        assert snap_proxy.coaching_state.coaching_stats.proxy_move_count == 1
        assert snap_proxy.coaching_state.pending_blunder is None

        # PROXY_MOVE_DONE がコーチイベントとして届くこと
        w_proxy = svc.wait_for_agent_turn(timeout=2.0)
        assert w_proxy.status is TurnWaitStatus.COACHING_EVENT
        assert w_proxy.coaching_event_type is CoachingEventType.PROXY_MOVE_DONE
        assert w_proxy.coaching_payload is not None
        assert w_proxy.coaching_payload["move_usi"] == "7g7f"

        # 続けて BOT が自動応手して 2 手目人間手番へ戻る
        assert svc.wait_for_coaching_idle(timeout=3.0)
        snap_after = svc.get_snapshot()
        assert snap_after.position.move_number == 2
        assert snap_after.current_participant is Participant.HUMAN
        snap_after.position.validate_piece_conservation()

        # 詰み局面で 1手おまかせ -> 即終局
        def mate_handler(
            position: Position,
            strength_level: StrengthLevel,
            multi_pv: int,
        ) -> EngineAnalysisResult:
            del multi_pv
            return _make_result(
                position,
                moves=[("G*5b", None, 1, ("G*5b",))],
                strength_level=strength_level,
            )

        svc_mate = GameApplicationService(
            initial_human_turn=Turn.SENTE,
            initial_game_mode=GameMode.COACHING,
            engine_analyzer=FakeEngineAnalyzer(handler=mate_handler),
        )
        try:
            mate_pos = sfen_to_position(
                "3lkl3/9/4P4/9/9/9/9/9/4K4 b G 1", validate_conservation=False
            )
            svc_mate._game = Game(human_turn=Turn.SENTE, position=mate_pos, mode=GameMode.COACHING)
            snap_end = svc_mate.execute_proxy_move()
            assert snap_end.is_finished
            assert snap_end.result is not None
            assert snap_end.result.reason is GameEndReason.CHECKMATE
        finally:
            svc_mate.shutdown()
    finally:
        svc.shutdown()


def test_ask_intent_support_frequency_persistence_and_proactive_strategy(tmp_path: Path) -> None:
    """相手の狙い質問・サポート頻度切替＆永続化・手厚い先回り STRATEGY（非ネタバレ）を検証する."""
    store = CoachingSettingsStore(base_dir=tmp_path)
    engine = FakeEngineAnalyzer(handler=_default_handler)
    svc = GameApplicationService(
        initial_human_turn=Turn.SENTE,
        initial_game_mode=GameMode.COACHING,
        coaching_settings_store=store,
        engine_analyzer=engine,
    )
    try:
        # BOT 着手前は相手の狙い質問を拒否
        with pytest.raises(CoachingActionNotAllowedError) as exc_no_bot:
            svc.ask_opponent_intent()
        assert exc_no_bot.value.code == "no_bot_move_yet"

        # サポート頻度を対局中に「手厚い」へ非破壊切替＆永続化
        events: list[GameEvent] = []
        svc.subscribe(events.append)
        snap_freq = svc.set_support_frequency(SupportFrequency.HIGH)
        assert snap_freq.support_frequency is SupportFrequency.HIGH
        assert svc.get_support_frequency() is SupportFrequency.HIGH
        assert store.resolve_support_frequency() is SupportFrequency.HIGH
        assert svc.get_coaching_settings().support_frequency is SupportFrequency.HIGH
        assert any(e.kind is GameEventKind.SUPPORT_FREQUENCY_CHANGED for e in events)

        # 人間着手 -> BOT 応手 -> 手厚い先回り STRATEGY 案内が付与される（矢印ネタバレなし！）
        svc.apply_move(Participant.HUMAN, "7g7f")
        assert svc.wait_for_coaching_idle(timeout=3.0)

        snap = svc.get_snapshot()
        assert snap.coaching_state is not None
        proactive = snap.coaching_state.proactive_strategy_hint
        assert proactive is not None
        assert proactive.stage is HintStage.STRATEGY
        assert proactive.arrows == ()
        assert proactive.candidates == ()
        assert proactive.highlights == ()

        # BOT_MOVE_COMMENTARY イベントに先回り STRATEGY のみが含まれ矢印が含まれないこと
        w_bot = svc.wait_for_agent_turn(timeout=1.0)
        assert w_bot.status is TurnWaitStatus.COACHING_EVENT
        assert w_bot.coaching_event_type is CoachingEventType.BOT_MOVE_COMMENTARY
        assert w_bot.coaching_payload is not None
        proactive_payload = w_bot.coaching_payload["proactive_strategy_hint"]
        assert isinstance(proactive_payload, dict)
        assert proactive_payload["stage"] == "strategy"
        assert "arrows" not in proactive_payload
        assert "candidates" not in proactive_payload

        # 相手の狙い質問 -> 人間チャットへ記録されつつ INTENT_QUESTION のみ 1 回配信（二重起床なし）
        snap_intent = svc.ask_opponent_intent("この3四歩の狙いは？")
        assert len(snap_intent.chat_messages) == 1
        assert snap_intent.chat_messages[-1].sender is Participant.HUMAN
        assert snap_intent.chat_messages[-1].text == "この3四歩の狙いは？"
        assert any(e.kind is GameEventKind.CHAT_ADDED for e in events)

        w_intent = svc.wait_for_agent_turn(timeout=1.0)
        assert w_intent.status is TurnWaitStatus.COACHING_EVENT
        assert w_intent.coaching_event_type is CoachingEventType.INTENT_QUESTION
        assert w_intent.coaching_payload is not None
        assert w_intent.coaching_payload["bot_move_usi"] == "3c3d"
        assert w_intent.coaching_payload["question"] == "この3四歩の狙いは？"
        # CHAT_RECEIVED として二重起床しないこと
        assert svc.wait_for_agent_turn(timeout=0.05).status is TurnWaitStatus.TIMEOUT

        # コーチ側解析 (analyze_current_position) は BOT 強さにかかわらず常に松固定であること
        svc.set_strength_level(StrengthLevel.UME)
        _, analyzed = svc.analyze_current_position(multi_pv=2)
        assert analyzed.strength_level is StrengthLevel.MATSU

        # 「控えめ」へ切り替えると先回り方針案内が消え、盤面は非破壊
        snap_low = svc.set_support_frequency(SupportFrequency.LOW)
        assert snap_low.position == snap.position
        assert snap_low.coaching_state is not None
        assert snap_low.coaching_state.proactive_strategy_hint is None
        assert store.resolve_support_frequency() is SupportFrequency.LOW

        # 別インスタンス起動時に永続化済み頻度が復元されること
        svc2 = GameApplicationService(
            coaching_settings_store=store,
            engine_analyzer=FakeEngineAnalyzer(handler=_default_handler),
        )
        try:
            assert svc2.get_support_frequency() is SupportFrequency.LOW
        finally:
            svc2.shutdown()
    finally:
        svc.shutdown()


def test_chance_notice_and_endgame_review_highlights_integration() -> None:
    """BOT 悪手時のチャンス検知と終局時の最大 3 局面振り返り・MatchSummary 統合を検証する."""

    def chance_and_blunder_handler(
        position: Position,
        strength_level: StrengthLevel,
        multi_pv: int,
    ) -> EngineAnalysisResult:
        del multi_pv
        if position.move_number == 0:
            return _make_result(
                position, moves=[("7g7f", 50, None, ("7g7f",))], strength_level=strength_level
            )
        if position.move_number == 1:
            # 1g1f なら大悪手 (後手 +700)、7g7f なら互角 (後手 0)
            sfen = position_to_sfen(position)
            if "8P/" in sfen:
                return _make_result(
                    position, moves=[("3c3d", 700, None, ("3c3d",))], strength_level=strength_level
                )
            return _make_result(
                position, moves=[("3c3d", 0, None, ("3c3d",))], strength_level=strength_level
            )
        if position.move_number == 2:
            # BOT 着手後に人間視点 +550 -> チャンス到来！
            return _make_result(
                position,
                moves=[("2g2f", 550, None, ("2g2f",))],
                strength_level=strength_level,
            )
        return _default_handler(position, strength_level, 1)

    engine = FakeEngineAnalyzer(handler=chance_and_blunder_handler)
    svc = GameApplicationService(
        initial_human_turn=Turn.SENTE,
        initial_game_mode=GameMode.COACHING,
        initial_support_frequency=SupportFrequency.NORMAL,
        engine_analyzer=engine,
    )
    try:
        # 1. 大悪手 -> やり直す (BLUNDER_AVOIDED ハイライト記録)
        svc.apply_move(Participant.HUMAN, "1g1f")
        assert svc.wait_for_coaching_idle(timeout=3.0)
        svc.undo_pending_blunder()

        # 2. 通常手 7g7f -> BOT 応手 3c3d -> チャンス到来 (CHANCE ハイライト記録)
        svc.apply_move(Participant.HUMAN, "7g7f")
        assert svc.wait_for_coaching_idle(timeout=3.0)

        snap_mid = svc.get_snapshot()
        assert snap_mid.coaching_state is not None
        assert snap_mid.coaching_state.chance_notice is not None
        assert snap_mid.coaching_state.chance_notice.score_gain_cp >= 400
        assert snap_mid.coaching_state.coaching_stats.chance_count == 1
        assert snap_mid.coaching_state.coaching_stats.blunder_avoided_count == 1

        # 3. 投了で終局 -> review_highlights & MatchSummary 統合確認
        snap_end = svc.resign(Participant.HUMAN)
        assert snap_end.is_finished
        assert snap_end.coaching_state is not None
        highlights = snap_end.coaching_state.review_highlights
        assert 1 <= len(highlights) <= 3
        assert all(0 <= h.move_index <= len(snap_end.move_history) for h in highlights)

        summary = svc.get_match_summary()
        assert summary is not None
        assert summary.game_mode is GameMode.COACHING
        assert summary.coaching_stats == snap_end.coaching_state.coaching_stats
        assert summary.review_highlights == highlights
        summary_dict = summary.to_dict()
        assert summary_dict["game_mode"] == "coaching"
        assert "coaching_stats" in summary_dict
        assert "review_highlights" in summary_dict
    finally:
        svc.shutdown()


def test_normal_mode_protection_and_coaching_agent_move_resign_rejection() -> None:
    """通常対局でのコーチング操作拒否と、コーチング中でのエージェント着手/投了拒否を検証する."""
    # 1. 通常対局モードでは待った・おまかせ・ヒント・保留操作・質問を拒否 (CN-COACH-INV-001)
    normal_svc = GameApplicationService(
        initial_human_turn=Turn.SENTE,
        initial_game_mode=GameMode.NORMAL,
    )
    try:
        assert normal_svc.get_snapshot().coaching_state is None
        normal_svc.apply_move(Participant.HUMAN, "7g7f")
        normal_svc.apply_move(Participant.AGENT, "3c3d")

        with pytest.raises(UndoNotAllowedError):
            normal_svc.undo_last_human_turn()
        with pytest.raises(CoachingActionNotAllowedError):
            normal_svc.execute_proxy_move()
        with pytest.raises(CoachingActionNotAllowedError):
            normal_svc.cycle_hint()
        with pytest.raises(CoachingActionNotAllowedError):
            normal_svc.undo_pending_blunder()
        with pytest.raises(CoachingActionNotAllowedError):
            normal_svc.confirm_pending_blunder()
        with pytest.raises(CoachingActionNotAllowedError):
            normal_svc.ask_opponent_intent()
    finally:
        normal_svc.shutdown()

    # 2. コーチングモードではエージェントの apply_move / resign を拒否し
    #    TURN_ARRIVED も返さない (CN-COACH-INV-003)
    coach_svc = GameApplicationService(
        initial_human_turn=Turn.GOTE,
        initial_game_mode=GameMode.COACHING,
        auto_start_bot=False,
        engine_analyzer=FakeEngineAnalyzer(handler=_default_handler),
    )
    try:
        before = coach_svc.get_snapshot()
        with pytest.raises(CoachingActionNotAllowedError) as move_exc:
            coach_svc.apply_move(Participant.AGENT, "7g7f")
        assert move_exc.value.code == "coaching_mode_move_not_allowed"

        with pytest.raises(CoachingActionNotAllowedError) as resign_exc:
            coach_svc.resign(Participant.AGENT)
        assert resign_exc.value.code == "coaching_mode_resign_not_allowed"

        assert coach_svc.get_snapshot().position == before.position
        assert coach_svc.get_snapshot().result is None

        # BOT 手番であっても wait_for_agent_turn は TURN_ARRIVED を返さずタイムアウトする
        wait_out = coach_svc.wait_for_agent_turn(timeout=0.05)
        assert wait_out.status is TurnWaitStatus.TIMEOUT

        # 終局後のコーチング操作も GameAlreadyFinishedError で拒否
        coach_svc.resign(Participant.HUMAN)
        with pytest.raises(GameAlreadyFinishedError):
            coach_svc.cycle_hint()
        with pytest.raises(GameAlreadyFinishedError):
            coach_svc.execute_proxy_move()
    finally:
        coach_svc.shutdown()


def test_engine_failure_timeout_illegal_move_fallback_and_safe_shutdown() -> None:
    """エンジン例外・非合法手・タイムアウト時の安全フォールバックとシャットダウン回収を検証する."""

    # 1. 例外送出エンジン -> クラッシュせず合法手フォールバック＋エラー通知
    def failing_handler(
        position: Position,
        strength_level: StrengthLevel,
        multi_pv: int,
    ) -> EngineAnalysisResult:
        del position, strength_level, multi_pv
        raise RuntimeError("simulated engine crash")

    svc_crash = GameApplicationService(
        initial_human_turn=Turn.GOTE,
        initial_game_mode=GameMode.COACHING,
        engine_analyzer=FakeEngineAnalyzer(handler=failing_handler),
    )
    try:
        assert svc_crash.wait_for_coaching_idle(timeout=3.0)
        snap = svc_crash.get_snapshot()
        assert snap.position.move_number == 1
        assert snap.current_participant is Participant.HUMAN
        assert snap.coaching_state is not None
        assert snap.coaching_state.bot_error_message is not None
        snap.position.validate_piece_conservation()

        w_err = svc_crash.wait_for_agent_turn(timeout=1.0)
        assert w_err.status is TurnWaitStatus.COACHING_EVENT
        assert w_err.coaching_event_type is CoachingEventType.BOT_ERROR
    finally:
        svc_crash.shutdown()

    # 2. 非合法手を返すエンジン -> 合法手へ安全フォールバック
    def illegal_handler(
        position: Position,
        strength_level: StrengthLevel,
        multi_pv: int,
    ) -> EngineAnalysisResult:
        del multi_pv
        return _make_result(
            position,
            moves=[("1a9i", 100, None, ("1a9i",))],
            strength_level=strength_level,
        )

    svc_illegal = GameApplicationService(
        initial_human_turn=Turn.GOTE,
        initial_game_mode=GameMode.COACHING,
        engine_analyzer=FakeEngineAnalyzer(handler=illegal_handler),
    )
    try:
        assert svc_illegal.wait_for_coaching_idle(timeout=3.0)
        snap = svc_illegal.get_snapshot()
        assert snap.position.move_number == 1
        assert snap.coaching_state is not None
        assert snap.coaching_state.bot_error_message is not None
        snap.position.validate_piece_conservation()
    finally:
        svc_illegal.shutdown()

    # 3. シャットダウン時にブロック中ワーカー・エンジンがハングせず安全回収されること
    entered = threading.Event()
    cancelled = threading.Event()

    class BlockingCancelEngine(FakeEngineAnalyzer):
        def analyze(
            self,
            position: Position,
            *,
            strength_level: StrengthLevel,
            multi_pv: int = 3,
            movetime_ms: int | None = None,
            timeout_sec: float = 10.0,
        ) -> EngineAnalysisResult:
            del position, multi_pv, movetime_ms, timeout_sec
            entered.set()
            cancelled.wait(timeout=3.0)
            return EngineAnalysisResult(
                available=False,
                strength_level=strength_level,
                error_code="cancelled",
                error_message="cancelled",
            )

        def cancel_current_analysis(self) -> None:
            super().cancel_current_analysis()
            cancelled.set()

    blocking_engine = BlockingCancelEngine()
    svc_shutdown = GameApplicationService(
        initial_human_turn=Turn.GOTE,
        initial_game_mode=GameMode.COACHING,
        engine_analyzer=blocking_engine,
    )
    assert entered.wait(timeout=2.0)
    svc_shutdown.shutdown()
    assert svc_shutdown.is_shutdown()
    assert blocking_engine.cancel_count >= 1
    assert blocking_engine.close_count == 1
    assert svc_shutdown.wait_for_agent_turn(timeout=0.5).status is TurnWaitStatus.SERVER_SHUTDOWN


def test_coaching_wait_chat_restart_and_new_game_discards_inflight_bot() -> None:
    """コーチング待機でのチャット・新規対局通知と、新規対局による進行中 BOT 思考破棄を検証する."""
    bot_entered = threading.Event()
    bot_release = threading.Event()

    def slow_first_game_handler(
        position: Position,
        strength_level: StrengthLevel,
        multi_pv: int,
    ) -> EngineAnalysisResult:
        del multi_pv
        if position.move_number == 1 and position.turn is Turn.GOTE and not bot_release.is_set():
            bot_entered.set()
            bot_release.wait(timeout=3.0)
            return _make_result(
                position, moves=[("8c8d", 0, None, ("8c8d",))], strength_level=strength_level
            )
        return _default_handler(position, strength_level, 1)

    engine = FakeEngineAnalyzer(handler=slow_first_game_handler)
    svc = GameApplicationService(
        initial_human_turn=Turn.SENTE,
        initial_game_mode=GameMode.COACHING,
        engine_analyzer=engine,
    )
    try:
        # 1. コーチング中の人間チャット -> CHAT_RECEIVED (コーチ専任ガイダンス付き)
        svc.send_chat(Participant.HUMAN, "序盤のコツを教えてください")
        w_chat = svc.wait_for_agent_turn(timeout=1.0)
        assert w_chat.status is TurnWaitStatus.CHAT_RECEIVED
        assert "make_move" in w_chat.reason
        assert len(w_chat.recent_human_messages) == 1

        # 2. BOT 思考中に新規対局 (force=True) を開始 -> 旧世代 BOT 結果が破棄されること
        old_game_id = svc.get_snapshot().game_id
        svc.apply_move(Participant.HUMAN, "7g7f")
        assert bot_entered.wait(timeout=2.0)

        restarted = svc.start_new_game(
            human_turn=Turn.SENTE,
            force=True,
            game_mode=GameMode.COACHING,
            support_frequency=SupportFrequency.NORMAL,
        )
        assert restarted.game_id == old_game_id + 1
        assert restarted.position.move_number == 0

        bot_release.set()
        assert svc.wait_for_coaching_idle(timeout=3.0)
        assert svc.get_snapshot().game_id == restarted.game_id
        assert svc.get_snapshot().position.move_number == 0

        # 旧 game_id で待機していたエージェントには GAME_RESTARTED が返ること
        w_restart = svc.wait_for_agent_turn(timeout=1.0, expected_game_id=old_game_id)
        assert w_restart.status is TurnWaitStatus.GAME_RESTARTED
        assert w_restart.snapshot.game_mode is GameMode.COACHING
        assert "コーチ専任" in w_restart.reason
    finally:
        bot_release.set()
        svc.shutdown()


def test_proxy_move_fallback_and_offline_standalone_session() -> None:
    """エンジン利用不可時の 1手おまかせフォールバックと MCP 未接続オフライン完結を検証する."""

    def unavailable_handler(
        position: Position,
        strength_level: StrengthLevel,
        multi_pv: int,
    ) -> EngineAnalysisResult:
        del position, multi_pv
        return EngineAnalysisResult(
            available=False,
            strength_level=strength_level,
            error_code="timeout",
            error_message="mock timeout",
        )

    svc_fallback = GameApplicationService(
        initial_human_turn=Turn.SENTE,
        initial_game_mode=GameMode.COACHING,
        engine_analyzer=FakeEngineAnalyzer(handler=unavailable_handler),
    )
    try:
        snap_proxy = svc_fallback.execute_proxy_move()
        assert snap_proxy.position.move_number == 1
        assert snap_proxy.coaching_state is not None
        assert snap_proxy.coaching_state.coaching_stats.proxy_move_count == 1
        assert snap_proxy.coaching_state.bot_error_message is not None
        assert svc_fallback.wait_for_coaching_idle(timeout=3.0)
        snap_after = svc_fallback.get_snapshot()
        assert snap_after.position.move_number == 2
        snap_after.position.validate_piece_conservation()
    finally:
        svc_fallback.shutdown()

    # MCP 未接続（wait_for_agent_turn を一切呼ばない）で全基本操作が完結すること (CN-COACH-002)
    svc_offline = GameApplicationService(
        initial_human_turn=Turn.SENTE,
        initial_game_mode=GameMode.COACHING,
        engine_analyzer=FakeEngineAnalyzer(handler=_default_handler),
    )
    try:
        svc_offline.cycle_hint()
        svc_offline.apply_move(Participant.HUMAN, "7g7f")
        assert svc_offline.wait_for_coaching_idle(timeout=3.0)
        svc_offline.execute_proxy_move()
        assert svc_offline.wait_for_coaching_idle(timeout=3.0)
        svc_offline.undo_last_human_turn()
        snap_end = svc_offline.resign(Participant.HUMAN)
        assert snap_end.is_finished
        assert snap_end.coaching_state is not None
        assert snap_end.coaching_state.coaching_stats.hint_count == 1
        assert snap_end.coaching_state.coaching_stats.proxy_move_count == 1
        assert snap_end.coaching_state.coaching_stats.undo_count == 1
        assert svc_offline.get_match_summary() is not None
    finally:
        svc_offline.shutdown()


def test_pending_events_discarded_on_blunder_resolution_undo_and_hint_cycling() -> None:
    """保留解決・局面進行・待った・連続ヒント切替/OFF 時に陳腐化イベントが破棄されること."""

    def blunder_handler(
        position: Position,
        strength_level: StrengthLevel,
        multi_pv: int,
    ) -> EngineAnalysisResult:
        del multi_pv
        if position.move_number == 0:
            return _make_result(
                position,
                moves=[("7g7f", 100, None, ("7g7f", "3c3d"))],
                strength_level=strength_level,
            )
        if position.move_number == 1 and position.turn is Turn.GOTE:
            sfen = position_to_sfen(position)
            if "8P/" in sfen:
                return _make_result(
                    position,
                    moves=[("3c3d", 650, None, ("3c3d", "7g7f"))],
                    strength_level=strength_level,
                )
        return _default_handler(position, strength_level, 1)

    svc = GameApplicationService(
        initial_human_turn=Turn.SENTE,
        initial_game_mode=GameMode.COACHING,
        initial_support_frequency=SupportFrequency.HIGH,
        engine_analyzer=FakeEngineAnalyzer(handler=blunder_handler),
    )
    try:
        # 1. 大悪手保留の未配信 BLUNDER_WARNING が undo_pending_blunder() で破棄される
        svc.apply_move(Participant.HUMAN, "1g1f")
        assert svc.wait_for_coaching_idle(timeout=3.0)
        svc.undo_pending_blunder()

        out_undo = svc.wait_for_agent_turn(timeout=1.0)
        assert out_undo.status is TurnWaitStatus.COACHING_EVENT
        assert out_undo.coaching_event_type is CoachingEventType.MOVE_UNDONE
        assert svc.wait_for_agent_turn(timeout=0.05).status is TurnWaitStatus.TIMEOUT

        # 2. 大悪手保留の未配信 BLUNDER_WARNING が confirm_pending_blunder() で破棄される
        svc.apply_move(Participant.HUMAN, "1g1f")
        assert svc.wait_for_coaching_idle(timeout=3.0)
        svc.confirm_pending_blunder()
        assert svc.wait_for_coaching_idle(timeout=3.0)

        out_confirm = svc.wait_for_agent_turn(timeout=1.0)
        assert out_confirm.status is TurnWaitStatus.COACHING_EVENT
        assert out_confirm.coaching_event_type is not CoachingEventType.BLUNDER_WARNING
        assert out_confirm.coaching_event_type in (
            CoachingEventType.BOT_MOVE_COMMENTARY,
            CoachingEventType.CHANCE_NOTICE,
        )
        assert svc.wait_for_agent_turn(timeout=0.05).status is TurnWaitStatus.TIMEOUT

        # 3. 段階ヒントを STRATEGY -> PIECE -> ARROW 連続切替しても MCP 待機イベントは積まない
        svc.cycle_hint()  # STRATEGY
        svc.cycle_hint()  # PIECE
        svc.cycle_hint()  # ARROW
        assert svc.wait_for_agent_turn(timeout=0.05).status is TurnWaitStatus.TIMEOUT

        # 4. ヒント開示後に OFF へ戻しても未配信イベントなし
        svc.set_hint_stage(HintStage.OFF)
        svc.set_hint_stage(HintStage.STRATEGY)
        svc.set_hint_stage(HintStage.OFF)
        assert svc.wait_for_agent_turn(timeout=0.05).status is TurnWaitStatus.TIMEOUT

        # 5. 待った時は過去局面の INTENT_QUESTION を破棄し MOVE_UNDONE のみ届く
        svc.set_hint_stage(HintStage.STRATEGY)
        svc.ask_opponent_intent("直前手の狙いは？")
        svc.undo_last_human_turn()

        out_after_undo = svc.wait_for_agent_turn(timeout=1.0)
        assert out_after_undo.status is TurnWaitStatus.COACHING_EVENT
        assert out_after_undo.coaching_event_type is CoachingEventType.MOVE_UNDONE
        assert svc.wait_for_agent_turn(timeout=0.05).status is TurnWaitStatus.TIMEOUT

        # 6. 人間着手時に前局面の未配信イベントが破棄され、最新 BOT 解説のみ届く
        svc.set_hint_stage(HintStage.STRATEGY)
        svc.apply_move(Participant.HUMAN, "7g7f")
        assert svc.wait_for_coaching_idle(timeout=3.0)
        out_next = svc.wait_for_agent_turn(timeout=1.0)
        assert out_next.status is TurnWaitStatus.COACHING_EVENT
        assert out_next.coaching_event_type is CoachingEventType.BOT_MOVE_COMMENTARY
        assert svc.wait_for_agent_turn(timeout=0.05).status is TurnWaitStatus.TIMEOUT
    finally:
        svc.shutdown()


def test_pending_events_bounded_during_offline_play() -> None:
    """オフライン単体運用でイベントが多数発生しても pending_events が有界上限を超えないこと."""
    runtime = CoachingRuntimeState()
    total = MAX_PENDING_COACHING_EVENTS + 20
    for idx in range(total):
        runtime.enqueue_event(CoachingEventType.INTENT_QUESTION, {"seq": idx})
    assert len(runtime.pending_events) == MAX_PENDING_COACHING_EVENTS
    seqs = [payload["seq"] for _, payload in runtime.pending_events]
    assert seqs == list(range(total - MAX_PENDING_COACHING_EVENTS, total))

    # オフライン対局で大量の質問イベントを積んでも上限内に収まること
    svc = GameApplicationService(
        initial_human_turn=Turn.GOTE,
        initial_game_mode=GameMode.COACHING,
        engine_analyzer=FakeEngineAnalyzer(handler=_default_handler),
    )
    try:
        assert svc.wait_for_coaching_idle(timeout=3.0)
        for i in range(MAX_PENDING_COACHING_EVENTS + 15):
            svc.ask_opponent_intent(f"質問 {i}")
        assert len(svc._coaching.pending_events) <= MAX_PENDING_COACHING_EVENTS
    finally:
        svc.shutdown()


def test_hint_rejected_while_proxy_move_is_analyzing() -> None:
    """1手おまかせの解析中 (analyzing_move=True) は cycle_hint / set_hint_stage を拒否すること."""
    entered = threading.Event()
    release = threading.Event()

    def blocking_proxy_handler(
        position: Position,
        strength_level: StrengthLevel,
        multi_pv: int,
    ) -> EngineAnalysisResult:
        if position.move_number == 0 and multi_pv == 1:
            entered.set()
            release.wait(timeout=3.0)
        return _default_handler(position, strength_level, multi_pv)

    svc = GameApplicationService(
        initial_human_turn=Turn.SENTE,
        initial_game_mode=GameMode.COACHING,
        engine_analyzer=FakeEngineAnalyzer(handler=blocking_proxy_handler),
    )
    errors: list[BaseException] = []

    def run_proxy() -> None:
        try:
            svc.execute_proxy_move()
        except BaseException as exc:  # pragma: no cover
            errors.append(exc)

    proxy_thread = threading.Thread(target=run_proxy, daemon=True)
    try:
        proxy_thread.start()
        assert entered.wait(timeout=2.0)

        with pytest.raises(NotYourTurnError):
            svc.cycle_hint()
        with pytest.raises(NotYourTurnError):
            svc.set_hint_stage(HintStage.STRATEGY)

        snap_mid = svc.get_snapshot()
        assert snap_mid.coaching_state is not None
        assert snap_mid.coaching_state.coaching_stats.hint_count == 0

        release.set()
        proxy_thread.join(timeout=3.0)
        assert not errors
        assert svc.wait_for_coaching_idle(timeout=3.0)

        snap_done = svc.get_snapshot()
        assert snap_done.position.move_number == 2
        assert snap_done.coaching_state is not None
        assert snap_done.coaching_state.coaching_stats.proxy_move_count == 1
        assert snap_done.coaching_state.coaching_stats.hint_count == 0
    finally:
        release.set()
        proxy_thread.join(timeout=2.0)
        svc.shutdown()


def test_bot_min_move_delay_enforces_wait_and_cancels_promptly() -> None:
    """BOT 着手前の最小猶予時間（既定 1.0 秒）が機能し、待った・終了時に即時解除されること."""
    assert DEFAULT_BOT_MIN_MOVE_DELAY_SEC == 1.0

    # 1. 指定した最小猶予時間（0.35 秒）以上経過してから BOT が着手すること
    svc = GameApplicationService(
        initial_human_turn=Turn.GOTE,
        initial_game_mode=GameMode.COACHING,
        engine_analyzer=FakeEngineAnalyzer(handler=_default_handler),
        bot_min_move_delay_sec=0.35,
    )
    try:
        started = time.monotonic()
        assert svc.wait_for_coaching_idle(timeout=3.0)
        elapsed = time.monotonic() - started
        assert elapsed >= 0.30
        assert len(svc.get_snapshot().move_history) == 1
    finally:
        svc.shutdown()

    # 2. 長い猶予待機中でも shutdown / start_new_game で即座にキャンセル解除されること
    svc_cancel = GameApplicationService(
        initial_human_turn=Turn.GOTE,
        initial_game_mode=GameMode.COACHING,
        engine_analyzer=FakeEngineAnalyzer(handler=_default_handler),
        bot_min_move_delay_sec=5.0,
    )
    try:
        time.sleep(0.05)
        assert len(svc_cancel.get_snapshot().move_history) == 0
        cancel_start = time.monotonic()
        svc_cancel.shutdown()
        assert (time.monotonic() - cancel_start) < 1.0
        assert len(svc_cancel.get_snapshot().move_history) == 0
    finally:
        svc_cancel.shutdown()


def test_undo_and_blunder_undo_record_system_chat_without_waking_chat_received() -> None:
    """通常待った・ちょっと待ったやり直しの双方がシステムチャットへ記録され二重起床しないこと."""

    def blunder_handler(pos: Position, lvl: StrengthLevel, mpv: int) -> EngineAnalysisResult:
        del mpv
        if pos.move_number == 0:
            return _make_result(pos, moves=[("7g7f", 100, None, ("7g7f",))], strength_level=lvl)
        if pos.move_number == 1 and pos.board.get(Square(file=9, rank=6)) is not None:
            return _make_result(pos, moves=[("3c3d", 650, None, ("3c3d",))], strength_level=lvl)
        return _default_handler(pos, lvl, 1)

    svc = GameApplicationService(
        initial_human_turn=Turn.SENTE,
        initial_game_mode=GameMode.COACHING,
        engine_analyzer=FakeEngineAnalyzer(handler=blunder_handler),
        bot_min_move_delay_sec=0.0,
    )
    try:
        # 1. ちょっと待った！やり直し → system_kind="blunder_undo" がチャットへ記録される
        svc.apply_move(Participant.HUMAN, "9g9f")
        assert svc.wait_for_coaching_idle(timeout=3.0)
        snap_bu = svc.undo_pending_blunder()
        assert len(snap_bu.chat_messages) == 1
        assert snap_bu.chat_messages[0].is_system is True
        assert snap_bu.chat_messages[0].system_kind == "blunder_undo"
        assert "ちょっと待った" in snap_bu.chat_messages[0].text

        out1 = svc.wait_for_agent_turn(timeout=1.0)
        assert out1.status is TurnWaitStatus.COACHING_EVENT
        assert out1.coaching_event_type is CoachingEventType.MOVE_UNDONE
        # CHAT_RECEIVED として二重起床しないこと
        assert svc.wait_for_agent_turn(timeout=0.05).status is TurnWaitStatus.TIMEOUT

        # 2. 通常待った → system_kind="undo" がチャットへ記録される
        svc.apply_move(Participant.HUMAN, "7g7f")
        assert svc.wait_for_coaching_idle(timeout=3.0)
        _ = svc.wait_for_agent_turn(timeout=0.1)  # BOT 解説消化
        snap_u = svc.undo_last_human_turn()
        assert len(snap_u.chat_messages) == 2
        assert snap_u.chat_messages[1].is_system is True
        assert snap_u.chat_messages[1].system_kind == "undo"
        assert "待った" in snap_u.chat_messages[1].text

        out2 = svc.wait_for_agent_turn(timeout=1.0)
        assert out2.status is TurnWaitStatus.COACHING_EVENT
        assert out2.coaching_event_type is CoachingEventType.MOVE_UNDONE
        assert svc.wait_for_agent_turn(timeout=0.05).status is TurnWaitStatus.TIMEOUT

        # 3. 1手おまかせ → system_kind="proxy_move" がチャットへ記録され二重起床しないこと
        snap_p = svc.execute_proxy_move()
        assert svc.wait_for_coaching_idle(timeout=3.0)
        assert len(snap_p.chat_messages) == 3
        assert snap_p.chat_messages[2].is_system is True
        assert snap_p.chat_messages[2].system_kind == "proxy_move"
        assert "1手おまかせ" in snap_p.chat_messages[2].text

        # CHAT_RECEIVED は発生せず、COACHING_EVENT のみ届くこと
        seen_statuses: list[TurnWaitStatus] = []
        while True:
            out_p = svc.wait_for_agent_turn(timeout=0.05)
            if out_p.status is TurnWaitStatus.TIMEOUT:
                break
            seen_statuses.append(out_p.status)
        assert TurnWaitStatus.CHAT_RECEIVED not in seen_statuses
    finally:
        svc.shutdown()
