"""振り返り非同期解析・診断分類・質問応答・キャッシュストアの単体テスト (#204)."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from shogi_mcp.application.coaching import BoardArrow, OverlayRole
from shogi_mcp.application.review import (
    DEFAULT_REVIEW_ENGINE_ID,
    REVIEW_CACHE_SCHEMA_VERSION,
    GameReviewResult,
    MoveReviewItem,
    MoveReviewVerdict,
    ReviewAnalyzer,
    ReviewCacheStore,
    ReviewCandidateSummary,
    ReviewProgress,
    ReviewQuestionKind,
    ReviewThresholds,
    build_next_game_focus,
    build_review_question_response,
    classify_move_verdict,
    compute_moves_sha256,
    select_focus_points,
    select_good_moves,
    validate_review_record_id,
)
from shogi_mcp.application.review_models import arrow_from_dict
from shogi_mcp.domain import (
    Move,
    Position,
    Square,
    Turn,
    apply_move,
    create_initial_position,
    position_to_sfen,
    sfen_to_position,
)
from shogi_mcp.engine import CandidateMove, EngineAnalysisResult, StrengthLevel

_FORBIDDEN_CAUSE_LABELS = (
    "焦り",
    "油断",
    "タダ取り",
    "見落とし",
    "読み抜け",
    "悪癖",
    "うっかり",
)


def _assert_no_forbidden_labels(text: str) -> None:
    for label in _FORBIDDEN_CAUSE_LABELS:
        assert label not in text, f"断定原因ラベル {label!r} が含まれています: {text}"


class _MockEngineAnalyzer:
    """テスト用の差し替え可能な `EngineAnalyzer`."""

    def __init__(
        self,
        handler: Callable[[Position, StrengthLevel, int], EngineAnalysisResult],
    ) -> None:
        self._handler = handler
        self.calls: list[tuple[str, StrengthLevel, int]] = []
        self.cancel_count = 0
        self.close_count = 0
        self.new_game_count = 0
        self._lock = threading.Lock()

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
        sfen = position_to_sfen(position)
        with self._lock:
            self.calls.append((sfen, strength_level, multi_pv))
        return self._handler(position, strength_level, multi_pv)

    def notify_new_game(self) -> None:
        with self._lock:
            self.new_game_count += 1

    def cancel_current_analysis(self) -> None:
        with self._lock:
            self.cancel_count += 1

    def close(self) -> None:
        with self._lock:
            self.close_count += 1


def _make_positions(moves_usi: tuple[str, ...]) -> list[Position]:
    pos = create_initial_position()
    positions = [pos]
    for u in moves_usi:
        pos = apply_move(pos, Move.from_usi(u))
        positions.append(pos)
    return positions


def _cand(
    rank: int,
    move_usi: str,
    move_ja: str,
    score_cp: int | None = 0,
    *,
    mate_plies: int | None = None,
    pv: tuple[str, ...] | None = None,
) -> CandidateMove:
    return CandidateMove(
        rank=rank,
        move_usi=move_usi,
        move_ja=move_ja,
        score_cp=score_cp,
        mate_plies=mate_plies,
        pv=pv if pv is not None else (move_usi,),
        depth=8,
    )


def _make_item(
    move_index: int,
    *,
    verdict: MoveReviewVerdict,
    score_drop_cp: int = 0,
    score_after_cp: int | None = 0,
    is_mated_after: bool = False,
    missed_winning_mate: bool = False,
    played_move_usi: str = "7g7f",
    recommended_move_usi: str | None = "2g2f",
    analysis_available: bool = True,
) -> MoveReviewItem:
    return MoveReviewItem(
        move_index=move_index,
        turn=Turn.SENTE,
        played_move_usi=played_move_usi,
        played_move_ja="７六歩",
        recommended_move_usi=recommended_move_usi,
        recommended_move_ja="２六歩" if recommended_move_usi else None,
        score_before_cp=100,
        score_after_cp=score_after_cp,
        score_drop_cp=score_drop_cp,
        is_mated_after=is_mated_after,
        mate_in_plies=3 if is_mated_after else None,
        missed_winning_mate=missed_winning_mate,
        verdict=verdict,
        summary_ja="テスト要約",
        offline_commentary_ja="テスト解説",
        analysis_available=analysis_available,
    )


def test_verdict_and_question_from_raw() -> None:
    assert MoveReviewVerdict.from_raw("good") is MoveReviewVerdict.GOOD
    assert MoveReviewVerdict.from_raw("見直し推奨") is MoveReviewVerdict.BLUNDER
    assert MoveReviewVerdict.from_raw("unknown") is MoveReviewVerdict.NORMAL
    assert MoveReviewVerdict.BLUNDER.display_ja == "見直し推奨"

    assert ReviewQuestionKind.from_raw("実戦手の続きは？") is ReviewQuestionKind.ACTUAL_CONTINUATION
    assert ReviewQuestionKind.OTHER_CANDIDATES.label_ja == "他の候補は？"
    assert (
        ReviewQuestionKind.from_raw("invalid", default=ReviewQuestionKind.RECOMMENDED_AIM)
        is ReviewQuestionKind.RECOMMENDED_AIM
    )


def test_review_thresholds_validation_and_roundtrip() -> None:
    th = ReviewThresholds(
        good_max_loss_cp=25,
        normal_max_loss_cp=100,
        question_max_loss_cp=250,
        blunder_on_mate=True,
        max_highlights=3,
        short_pv_length=5,
    )
    assert ReviewThresholds.from_dict(th.to_dict()) == th

    with pytest.raises(ValueError):
        ReviewThresholds(good_max_loss_cp=-1)
    with pytest.raises(ValueError):
        ReviewThresholds(good_max_loss_cp=50, normal_max_loss_cp=40)
    with pytest.raises(ValueError):
        ReviewThresholds(normal_max_loss_cp=150, question_max_loss_cp=120)
    with pytest.raises(ValueError):
        ReviewThresholds(max_highlights=-1)
    with pytest.raises(ValueError):
        ReviewThresholds(short_pv_length=0)


@pytest.mark.parametrize(
    ("drop_cp", "is_mated", "missed_mate", "matched_rec", "gap_cp", "win_mate", "expected"),
    [
        # 推奨手一致でも 2 位候補との差が 100cp 未満／未指定なら NORMAL（自然）
        (0, False, False, True, None, False, MoveReviewVerdict.NORMAL),
        (0, False, False, True, 99, False, MoveReviewVerdict.NORMAL),
        # 推奨手一致かつ 2 位候補との差 >= 100cp なら GOOD（好手）
        (0, False, False, True, 100, False, MoveReviewVerdict.GOOD),
        (500, False, False, True, 150, False, MoveReviewVerdict.GOOD),
        # 勝ち詰み発見・維持（被詰みなし）なら GOOD（好手）
        (0, False, False, False, None, True, MoveReviewVerdict.GOOD),
        # 非最善手は QUESTION / BLUNDER 閾値以下ならすべて NORMAL（自然）
        (0, False, False, False, None, False, MoveReviewVerdict.NORMAL),
        (30, False, False, False, None, False, MoveReviewVerdict.NORMAL),
        (31, False, False, False, None, False, MoveReviewVerdict.NORMAL),
        (120, False, False, False, None, False, MoveReviewVerdict.NORMAL),
        (121, False, False, False, None, False, MoveReviewVerdict.QUESTION),
        (299, False, False, False, None, False, MoveReviewVerdict.QUESTION),
        (300, False, False, False, None, False, MoveReviewVerdict.BLUNDER),
        # 新規被詰み・勝ち詰み逃し
        (0, True, False, True, 200, True, MoveReviewVerdict.BLUNDER),
        (10, False, True, False, None, False, MoveReviewVerdict.BLUNDER),
        # 推奨一致時は探索揺らぎによる missed_winning_mate 誤爆を防ぐ（NORMAL）
        (0, False, True, True, None, False, MoveReviewVerdict.NORMAL),
    ],
)
def test_classify_move_verdict_boundaries(
    drop_cp: int,
    is_mated: bool,
    missed_mate: bool,
    matched_rec: bool,
    gap_cp: int | None,
    win_mate: bool,
    expected: MoveReviewVerdict,
) -> None:
    actual = classify_move_verdict(
        score_drop_cp=drop_cp,
        is_mated_after=is_mated,
        missed_winning_mate=missed_mate,
        matched_recommended=matched_rec,
        second_best_gap_cp=gap_cp,
        has_winning_mate=win_mate,
    )
    assert actual is expected


def test_classify_move_verdict_blunder_on_mate_disabled() -> None:
    th = ReviewThresholds(blunder_on_mate=False)
    actual = classify_move_verdict(
        score_drop_cp=50,
        is_mated_after=False,
        missed_winning_mate=True,
        matched_recommended=False,
        thresholds=th,
    )
    assert actual is MoveReviewVerdict.NORMAL


def test_select_focus_points_and_good_moves_deterministic() -> None:
    items = [
        _make_item(1, verdict=MoveReviewVerdict.GOOD, score_drop_cp=0, score_after_cp=50),
        _make_item(
            3,
            verdict=MoveReviewVerdict.GOOD,
            score_drop_cp=0,
            score_after_cp=200,
            played_move_usi="2g2f",
            recommended_move_usi="2g2f",
        ),
        _make_item(5, verdict=MoveReviewVerdict.QUESTION, score_drop_cp=150),
        _make_item(7, verdict=MoveReviewVerdict.BLUNDER, score_drop_cp=350),
        _make_item(9, verdict=MoveReviewVerdict.QUESTION, score_drop_cp=250),
        _make_item(
            11,
            verdict=MoveReviewVerdict.BLUNDER,
            score_drop_cp=100,
            is_mated_after=True,
        ),
        _make_item(13, verdict=MoveReviewVerdict.BLUNDER, score_drop_cp=500),
        _make_item(
            15,
            verdict=MoveReviewVerdict.BLUNDER,
            score_drop_cp=999,
            analysis_available=False,
        ),
    ]
    focus_a = select_focus_points(items, max_items=3)
    focus_b = select_focus_points(list(reversed(items)), max_items=3)
    assert [it.move_index for it in focus_a] == [7, 11, 13]
    assert [it.move_index for it in focus_b] == [7, 11, 13]

    good_a = select_good_moves(items, max_items=1)
    assert [it.move_index for it in good_a] == [3]

    tips = build_next_game_focus(items, focus_a, error_count=1)
    assert 1 <= len(tips) <= 3
    for tip in tips:
        _assert_no_forbidden_labels(tip)


def test_analyze_moves_uses_matsu_and_builds_facts() -> None:
    moves = ("7g7f", "3c3d", "2g2f", "8c8d")
    positions = _make_positions(moves)
    sfens = [position_to_sfen(p) for p in positions]

    responses = {
        # 1手目前（先手: 7g7f は 2 位候補、推奨は 2g2f、PV の末尾に非合法手を混ぜて検証）
        sfens[0]: EngineAnalysisResult(
            available=True,
            strength_level=StrengthLevel.MATSU,
            candidates=(
                _cand(1, "2g2f", "２六歩", 120, pv=("2g2f", "8c8d", "9z9z")),
                _cand(2, "7g7f", "７六歩", 80, pv=("7g7f", "3c3d")),
                _cand(3, "5g5f", "５六歩", 40, pv=("5g5f", "3c3d")),
            ),
            best_move="2g2f",
        ),
        # 1手目後（後手視点 -80 -> 先手視点 +80 -> drop = 40 -> NORMAL）
        sfens[1]: EngineAnalysisResult(
            available=True,
            strength_level=StrengthLevel.MATSU,
            candidates=(_cand(1, "3c3d", "３四歩", -80, pv=("3c3d", "2g2f")),),
            best_move="3c3d",
        ),
        # 3手目前（先手: 2g2f を指し推奨手一致かつ 2 位との差 110cp >= 100cp -> GOOD）
        sfens[2]: EngineAnalysisResult(
            available=True,
            strength_level=StrengthLevel.MATSU,
            candidates=(
                _cand(1, "2g2f", "２六歩", 150, pv=("2g2f", "8c8d")),
                _cand(2, "8h2b+", "２二角成", 40, pv=("8h2b+", "3a2b")),
            ),
            best_move="2g2f",
        ),
        # 3手目後（後手視点 +200 -> もし推奨不一致なら blunder 相当だが一致なので GOOD）
        sfens[3]: EngineAnalysisResult(
            available=True,
            strength_level=StrengthLevel.MATSU,
            candidates=(_cand(1, "8c8d", "８四歩", 200, pv=("8c8d", "2f2e")),),
            best_move="8c8d",
        ),
    }

    mock = _MockEngineAnalyzer(lambda pos, _lvl, _mpv: responses[position_to_sfen(pos)])
    analyzer = ReviewAnalyzer(mock)
    result = analyzer.analyze_moves(moves, target_turn=Turn.SENTE)

    assert result.completed is True
    assert result.cancelled is False
    assert result.error_count == 0
    assert result.strength_level is StrengthLevel.MATSU
    assert result.engine_id == DEFAULT_REVIEW_ENGINE_ID
    assert result.total_moves == 4
    assert [it.move_index for it in result.items] == [1, 3]
    assert all(lvl is StrengthLevel.MATSU for _, lvl, _ in mock.calls)

    # 1手目の検証
    item1 = result.items[0]
    assert item1.verdict is MoveReviewVerdict.NORMAL
    assert item1.score_drop_cp == 40
    assert item1.recommended_move_usi == "2g2f"
    assert item1.recommended_pv == ("2g2f", "8c8d")  # 非合法手 9z9z が除去される
    assert item1.actual_pv == ("3c3d", "2g2f")
    assert len(item1.other_candidates) == 2
    assert item1.recommended_arrow == BoardArrow(
        from_square=Square.from_usi("2g"),
        to_square=Square.from_usi("2f"),
        role=OverlayRole.OFFENSE,
        dashed=False,
    )
    assert item1.actual_arrow is not None
    assert item1.actual_arrow.dashed is True
    _assert_no_forbidden_labels(item1.summary_ja)
    _assert_no_forbidden_labels(item1.offline_commentary_ja)

    # 3手目（推奨一致で GOOD）
    item3 = result.items[1]
    assert item3.verdict is MoveReviewVerdict.GOOD
    assert item3.score_drop_cp == 0
    assert [it.move_index for it in result.good_moves] == [3]
    assert result.focus_points == ()


def test_analyze_moves_gote_and_empty() -> None:
    moves = ("7g7f", "3c3d")
    positions = _make_positions(moves)
    sfens = [position_to_sfen(p) for p in positions]
    responses = {
        sfens[1]: EngineAnalysisResult(
            available=True,
            strength_level=StrengthLevel.MATSU,
            candidates=(_cand(1, "8c8d", "８四歩", 200, pv=("8c8d",)),),
            best_move="8c8d",
        ),
        sfens[2]: EngineAnalysisResult(
            available=True,
            strength_level=StrengthLevel.MATSU,
            candidates=(_cand(1, "2g2f", "２六歩", 150, pv=("2g2f",)),),
            best_move="2g2f",
        ),
    }
    mock = _MockEngineAnalyzer(lambda pos, _lvl, _mpv: responses[position_to_sfen(pos)])
    analyzer = ReviewAnalyzer(mock)

    empty_res = analyzer.analyze_moves((), target_turn=Turn.SENTE)
    assert empty_res.completed is True
    assert empty_res.total_moves == 0
    assert empty_res.items == ()

    gote_res = analyzer.analyze_moves(moves, target_turn=Turn.GOTE)
    assert [it.move_index for it in gote_res.items] == [2]
    assert gote_res.items[0].turn is Turn.GOTE
    assert gote_res.items[0].score_drop_cp == 350
    assert gote_res.items[0].verdict is MoveReviewVerdict.BLUNDER
    assert gote_res.items[0].actual_arrow is not None
    assert gote_res.items[0].actual_arrow.role is OverlayRole.DANGER
    assert [it.move_index for it in gote_res.focus_points] == [2]


def test_analyze_moves_checkmate_final_move() -> None:
    # 1 手詰み局面: 先手玉なしにはしない。後手玉 1a、先手金 2c、持ち駒金（1b 打で詰み）
    pos = sfen_to_position("8k/9/7G1/9/9/9/9/9/K8 b G 1", validate_conservation=False)
    mate_move = "G*1b"
    mock = _MockEngineAnalyzer(
        lambda _pos, _lvl, _mpv: EngineAnalysisResult(
            available=True,
            strength_level=StrengthLevel.MATSU,
            candidates=(_cand(1, mate_move, "１二金打", None, mate_plies=1, pv=(mate_move,)),),
            best_move=mate_move,
        )
    )
    analyzer = ReviewAnalyzer(mock)
    result = analyzer.analyze_moves((mate_move,), target_turn=Turn.SENTE, initial_position=pos)
    assert result.completed is True
    assert result.error_count == 0
    assert len(result.items) == 1
    item = result.items[0]
    assert item.verdict is MoveReviewVerdict.GOOD
    assert item.mate_in_plies == 0
    assert item.is_mated_after is False
    assert item.analysis_available is True
    assert item.actual_arrow is not None
    assert item.actual_arrow.drop_piece is not None


def test_engine_error_and_exception_fallback() -> None:
    moves = ("7g7f", "3c3d", "2g2f")
    call_idx = {"n": 0}

    def _flaky(pos: Position, _lvl: StrengthLevel, _mpv: int) -> EngineAnalysisResult:
        call_idx["n"] += 1
        if call_idx["n"] == 1:
            raise RuntimeError("boom")
        if call_idx["n"] == 2:
            return EngineAnalysisResult(
                available=False,
                strength_level=StrengthLevel.MATSU,
                error_code="engine_timeout",
                error_message="timeout",
            )
        return EngineAnalysisResult(
            available=True,
            strength_level=StrengthLevel.MATSU,
            candidates=(_cand(1, "8c8d", "８四歩", 0, pv=("8c8d",)),),
            best_move="8c8d",
        )

    mock = _MockEngineAnalyzer(_flaky)
    analyzer = ReviewAnalyzer(mock)
    result = analyzer.analyze_moves(moves, target_turn=Turn.SENTE)

    assert result.completed is True
    assert result.error_count == 2
    assert len(result.items) == 2
    assert result.items[0].analysis_available is False
    assert result.items[0].error_code == "engine_error"
    assert result.items[1].analysis_available is False
    assert result.items[1].error_code == "engine_timeout"


def test_async_progress_cancel_generation_and_shutdown() -> None:
    moves = ("7g7f", "3c3d", "2g2f", "8c8d")
    first_started = threading.Event()
    release_first = threading.Event()
    stale_callbacks: list[int] = []
    fresh_progress: list[ReviewProgress] = []
    fresh_done: list[tuple[int, GameReviewResult]] = []
    done_event = threading.Event()

    first_call_flag = {"done": False}

    def _handler(pos: Position, _lvl: StrengthLevel, _mpv: int) -> EngineAnalysisResult:
        if not first_call_flag["done"]:
            first_call_flag["done"] = True
            first_started.set()
            release_first.wait(timeout=2.0)
        cand_usi = "2g2f" if pos.turn is Turn.SENTE else "3c3d"
        return EngineAnalysisResult(
            available=True,
            strength_level=StrengthLevel.MATSU,
            candidates=(_cand(1, cand_usi, "テスト手", 0, pv=(cand_usi,)),),
            best_move=cand_usi,
        )

    mock = _MockEngineAnalyzer(_handler)
    analyzer = ReviewAnalyzer(mock)

    gen1 = analyzer.start_analysis(
        moves,
        target_turn=Turn.SENTE,
        on_progress=lambda p: stale_callbacks.append(p.generation),
        on_complete=lambda g, _r: stale_callbacks.append(g),
    )
    assert first_started.wait(timeout=2.0)

    # 旧世代が実行中に新世代を開始する -> 旧世代は破棄されコールバックされない
    def _on_complete(g: int, r: GameReviewResult) -> None:
        fresh_done.append((g, r))
        done_event.set()

    gen2 = analyzer.start_analysis(
        moves,
        target_turn=Turn.SENTE,
        on_progress=fresh_progress.append,
        on_complete=_on_complete,
    )
    assert gen2 > gen1
    release_first.set()
    assert done_event.wait(timeout=3.0)
    assert analyzer.wait_for_idle(timeout_sec=2.0) is True

    assert stale_callbacks == []
    assert len(fresh_progress) == 2
    assert fresh_progress[0].partial_result.completed is False
    assert len(fresh_done) == 1
    assert fresh_done[0][0] == gen2
    assert fresh_done[0][1].completed is True

    # キャンセル確認
    cancel_started = threading.Event()
    cancel_release = threading.Event()

    def _blocking(_pos: Position, _lvl: StrengthLevel, _mpv: int) -> EngineAnalysisResult:
        cancel_started.set()
        cancel_release.wait(timeout=2.0)
        return EngineAnalysisResult(
            available=False,
            strength_level=StrengthLevel.MATSU,
            error_code="cancelled",
            error_message="cancelled",
        )

    mock2 = _MockEngineAnalyzer(_blocking)
    analyzer2 = ReviewAnalyzer(mock2)
    cancelled_done: list[GameReviewResult] = []
    analyzer2.start_analysis(
        moves,
        target_turn=Turn.SENTE,
        on_complete=lambda _g, r: cancelled_done.append(r),
    )
    assert cancel_started.wait(timeout=2.0)
    analyzer2.cancel_current_analysis()
    cancel_release.set()
    assert analyzer2.wait_for_idle(timeout_sec=2.0) is True
    assert cancelled_done == []
    assert mock2.cancel_count >= 1

    # shutdown の冪等性と close 呼び出し
    analyzer2.shutdown()
    analyzer2.shutdown()
    assert mock2.close_count == 2
    with pytest.raises(RuntimeError):
        analyzer2.start_analysis(moves, target_turn=Turn.SENTE)


def test_question_chip_responses_and_fact_payload() -> None:
    moves = ("7g7f", "3c3d", "2g2f")
    positions = _make_positions(moves)
    sfens = [position_to_sfen(p) for p in positions]
    responses = {
        sfens[0]: EngineAnalysisResult(
            available=True,
            strength_level=StrengthLevel.MATSU,
            candidates=(
                _cand(1, "2g2f", "２六歩", 120, pv=("2g2f", "8c8d")),
                _cand(2, "5g5f", "５六歩", 60, pv=("5g5f", "3c3d")),
                _cand(3, "7g7f", "７六歩", 50, pv=("7g7f", "3c3d")),
            ),
            best_move="2g2f",
        ),
        sfens[1]: EngineAnalysisResult(
            available=True,
            strength_level=StrengthLevel.MATSU,
            candidates=(_cand(1, "3c3d", "３四歩", -50, pv=("3c3d", "2g2f")),),
            best_move="3c3d",
        ),
        sfens[2]: EngineAnalysisResult(
            available=True,
            strength_level=StrengthLevel.MATSU,
            candidates=(_cand(1, "2g2f", "２六歩", 100, pv=("2g2f",)),),
            best_move="2g2f",
        ),
        sfens[3]: EngineAnalysisResult(
            available=True,
            strength_level=StrengthLevel.MATSU,
            candidates=(_cand(1, "8c8d", "８四歩", -100, pv=("8c8d",)),),
            best_move="8c8d",
        ),
    }
    mock = _MockEngineAnalyzer(lambda pos, _lvl, _mpv: responses[position_to_sfen(pos)])
    result = ReviewAnalyzer(mock).analyze_moves(moves, target_turn=Turn.SENTE)

    item1 = result.items[0]
    for kind in ReviewQuestionKind:
        resp = build_review_question_response(item1, kind)
        assert resp
        _assert_no_forbidden_labels(resp)
        payload = item1.to_mcp_fact_payload(kind)
        assert payload["question_kind"] == kind.value
        assert payload["offline_response_ja"] == resp

    assert "3四歩" in build_review_question_response(item1, ReviewQuestionKind.ACTUAL_CONTINUATION)
    assert "２六歩" in build_review_question_response(item1, ReviewQuestionKind.RECOMMENDED_AIM)
    assert "５六歩" in build_review_question_response(item1, ReviewQuestionKind.OTHER_CANDIDATES)

    # 推奨手一致時
    item3 = result.items[1]
    assert "最善候補と一致" in build_review_question_response(
        item3, ReviewQuestionKind.RECOMMENDED_AIM
    )

    # 解析不可時
    unavailable = _make_item(5, verdict=MoveReviewVerdict.NORMAL, analysis_available=False)
    assert "取得できなかった" in build_review_question_response(
        unavailable, ReviewQuestionKind.ACTUAL_CONTINUATION
    )


def test_review_cache_roundtrip_mismatch_corruption_and_traversal(tmp_path: Path) -> None:
    store = ReviewCacheStore(base_dir=tmp_path / "reviews")
    moves_sha = compute_moves_sha256(("7G7F", "3c3d"))
    assert moves_sha == compute_moves_sha256((Move.from_usi("7g7f"), Move.from_usi("3c3d")))

    item_good = _make_item(1, verdict=MoveReviewVerdict.GOOD, score_drop_cp=0)
    item_blunder = MoveReviewItem(
        move_index=3,
        turn=Turn.SENTE,
        played_move_usi="2g2f",
        played_move_ja="２六歩",
        recommended_move_usi="5g5f",
        recommended_move_ja="５六歩",
        score_before_cp=50,
        score_after_cp=-300,
        score_drop_cp=350,
        is_mated_after=False,
        mate_in_plies=None,
        missed_winning_mate=False,
        verdict=MoveReviewVerdict.BLUNDER,
        actual_pv=("8c8d",),
        actual_pv_ja=("８四歩",),
        recommended_pv=("5g5f",),
        recommended_pv_ja=("５六歩",),
        actual_arrow=BoardArrow(
            from_square=Square.from_usi("2g"),
            to_square=Square.from_usi("2f"),
            role=OverlayRole.DANGER,
            dashed=True,
        ),
        recommended_arrow=BoardArrow(
            from_square=Square.from_usi("5g"),
            to_square=Square.from_usi("5f"),
            role=OverlayRole.OFFENSE,
            dashed=False,
        ),
        summary_ja="3手目 ２六歩：評価値差 -350点相当（見直し推奨）",
        offline_commentary_ja="3手目 ２六歩：評価値差 -350点相当（見直し推奨）。",
        analysis_available=True,
    )
    res = GameReviewResult(
        target_turn=Turn.SENTE,
        moves_sha256=moves_sha,
        total_moves=4,
        items=(item_good, item_blunder),
        focus_points=(item_blunder,),
        good_moves=(item_good,),
        next_game_focus_ja=("代案読み筋を確認する。",),
        engine_id=DEFAULT_REVIEW_ENGINE_ID,
    )

    saved_path = store.save("rec_001-a", res)
    assert saved_path.is_file()
    loaded = store.load(
        "rec_001-a",
        expected_target_turn=Turn.SENTE,
        expected_moves_sha256=moves_sha,
        expected_engine_id=DEFAULT_REVIEW_ENGINE_ID,
        expected_thresholds=ReviewThresholds(),
    )
    assert loaded == res

    # 条件不一致は None（再解析フォールバック）
    assert store.load("rec_001-a", expected_target_turn=Turn.GOTE) is None
    assert store.load("rec_001-a", expected_moves_sha256="deadbeef") is None
    assert store.load("rec_001-a", expected_engine_id="other-engine") is None
    assert (
        store.load("rec_001-a", expected_thresholds=ReviewThresholds(good_max_loss_cp=10)) is None
    )

    # 破損 JSON / スキーマ不一致 / 参照 index 不正
    broken_path = store.cache_path("broken_json")
    broken_path.parent.mkdir(parents=True, exist_ok=True)
    broken_path.write_text("{not-json", encoding="utf-8")
    assert store.load("broken_json") is None

    bad_schema_data = res.to_dict()
    bad_schema_data["schema_version"] = REVIEW_CACHE_SCHEMA_VERSION + 99
    store.cache_path("bad_schema").write_text(json.dumps(bad_schema_data), encoding="utf-8")
    assert store.load("bad_schema") is None

    bad_index_data = res.to_dict()
    bad_index_data["focus_move_indices"] = [999]
    store.cache_path("bad_index").write_text(json.dumps(bad_index_data), encoding="utf-8")
    assert store.load("bad_index") is None

    # 削除
    assert store.delete("rec_001-a") is True
    assert store.delete("rec_001-a") is False
    assert store.load("rec_001-a") is None

    # パストラバーサル・不正 ID 拒否
    for bad_id in ("", "../evil", "a/b", "a\\b", "foo.json", "foo bar", "a" * 129):
        with pytest.raises(ValueError):
            validate_review_record_id(bad_id)
        with pytest.raises(ValueError):
            store.cache_path(bad_id)


def test_wait_for_idle_when_no_thread() -> None:
    mock = _MockEngineAnalyzer(
        lambda _p, _l, _m: EngineAnalysisResult(available=True, strength_level=StrengthLevel.MATSU)
    )
    analyzer = ReviewAnalyzer(mock)
    assert analyzer.is_running is False
    assert analyzer.wait_for_idle(timeout_sec=0.1) is True
    # time モジュールで少しだけスリープしないでも即戻る
    t0 = time.monotonic()
    analyzer.cancel_current_analysis()
    assert time.monotonic() - t0 < 1.0


def test_missed_winning_mate_and_no_30000_leakage() -> None:
    moves = ("7g7f", "3c3d")
    positions = _make_positions(moves)
    sfens = [position_to_sfen(p) for p in positions]

    # 推奨手(2g2f)とは別の手(7g7f)を指して勝ち詰みを逃したケース
    resp_miss = {
        sfens[0]: EngineAnalysisResult(
            available=True,
            strength_level=StrengthLevel.MATSU,
            candidates=(_cand(1, "2g2f", "2六歩", None, mate_plies=3, pv=("2g2f",)),),
            best_move="2g2f",
        ),
        sfens[1]: EngineAnalysisResult(
            available=True,
            strength_level=StrengthLevel.MATSU,
            candidates=(_cand(1, "3c3d", "3四歩", -100, mate_plies=None, pv=("3c3d",)),),
            best_move="3c3d",
        ),
    }
    res_miss = ReviewAnalyzer(
        _MockEngineAnalyzer(lambda p, _l, _m: resp_miss[position_to_sfen(p)])
    ).analyze_moves(moves[:1], target_turn=Turn.SENTE)
    item_miss = res_miss.items[0]
    assert item_miss.missed_winning_mate is True
    assert item_miss.verdict is MoveReviewVerdict.BLUNDER
    assert item_miss.score_drop_cp == 0
    rec_resp = build_review_question_response(item_miss, ReviewQuestionKind.RECOMMENDED_AIM)
    assert "30000" not in rec_resp
    assert "勝ちの詰み筋" in rec_resp
    for tip in res_miss.next_game_focus_ja:
        assert "30000" not in tip
        _assert_no_forbidden_labels(tip)

    # 推奨手(7g7f)一致時に探索揺らぎで着手後詰みが消えたケース -> BLUNDER 誤爆しない（NORMAL）
    resp_match = {
        sfens[0]: EngineAnalysisResult(
            available=True,
            strength_level=StrengthLevel.MATSU,
            candidates=(_cand(1, "7g7f", "7六歩", None, mate_plies=3, pv=("7g7f",)),),
            best_move="7g7f",
        ),
        sfens[1]: EngineAnalysisResult(
            available=True,
            strength_level=StrengthLevel.MATSU,
            candidates=(_cand(1, "3c3d", "3四歩", -100, mate_plies=None, pv=("3c3d",)),),
            best_move="3c3d",
        ),
    }
    res_match = ReviewAnalyzer(
        _MockEngineAnalyzer(lambda p, _l, _m: resp_match[position_to_sfen(p)])
    ).analyze_moves(moves[:1], target_turn=Turn.SENTE)
    assert res_match.items[0].missed_winning_mate is False
    assert res_match.items[0].verdict is MoveReviewVerdict.NORMAL
    assert res_match.items[0].score_drop_cp == 0


def test_was_already_mated_and_other_candidates_mate_display() -> None:
    moves = ("7g7f",)
    positions = _make_positions(moves)
    sfens = [position_to_sfen(p) for p in positions]
    responses = {
        sfens[0]: EngineAnalysisResult(
            available=True,
            strength_level=StrengthLevel.MATSU,
            candidates=(
                _cand(1, "2g2f", "2六歩", None, mate_plies=-5, pv=("2g2f",)),
                _cand(2, "5g5f", "5六歩", None, mate_plies=-3, pv=("5g5f",)),
                _cand(3, "7g7f", "7六歩", None, mate_plies=3, pv=("7g7f",)),
            ),
            best_move="2g2f",
        ),
        sfens[1]: EngineAnalysisResult(
            available=True,
            strength_level=StrengthLevel.MATSU,
            candidates=(_cand(1, "3c3d", "3四歩", None, mate_plies=3, pv=("3c3d",)),),
            best_move="3c3d",
        ),
    }
    res = ReviewAnalyzer(
        _MockEngineAnalyzer(lambda p, _l, _m: responses[position_to_sfen(p)])
    ).analyze_moves(moves, target_turn=Turn.SENTE)
    item = res.items[0]
    assert item.is_mated_after is False
    assert item.score_drop_cp == 0

    others_resp = build_review_question_response(item, ReviewQuestionKind.OTHER_CANDIDATES)
    assert "被詰み（3手）" in others_resp
    assert "詰み（3手）" in others_resp

    # ReviewCandidateSummary 単体での負の mate_plies 表示確認
    neg_item = MoveReviewItem(
        move_index=1,
        turn=Turn.SENTE,
        played_move_usi="7g7f",
        played_move_ja="7六歩",
        recommended_move_usi="2g2f",
        recommended_move_ja="2六歩",
        score_before_cp=None,
        score_after_cp=None,
        score_drop_cp=0,
        is_mated_after=False,
        mate_in_plies=None,
        missed_winning_mate=False,
        verdict=MoveReviewVerdict.NORMAL,
        other_candidates=(
            ReviewCandidateSummary(
                rank=2, move_usi="5g5f", move_ja="5六歩", score_cp=None, mate_plies=-3
            ),
        ),
    )
    assert "被詰み（3手）" in build_review_question_response(
        neg_item, ReviewQuestionKind.OTHER_CANDIDATES
    )


def test_cache_incomplete_cancelled_initial_sfen_and_arrow_dashed_strict(tmp_path: Path) -> None:
    store = ReviewCacheStore(base_dir=tmp_path / "reviews")
    moves_sha = compute_moves_sha256(("7g7f",))
    custom_sfen = "8k/9/7G1/9/9/9/9/9/K8 b G 1"

    base_res = GameReviewResult(
        target_turn=Turn.SENTE,
        moves_sha256=moves_sha,
        total_moves=1,
        initial_sfen=custom_sfen,
        completed=True,
        cancelled=False,
    )
    store.save("custom_pos", base_res)
    assert (
        store.load(
            "custom_pos",
            expected_moves_sha256=moves_sha,
            expected_initial_sfen=custom_sfen,
        )
        == base_res
    )
    assert (
        store.load(
            "custom_pos",
            expected_moves_sha256=moves_sha,
            expected_initial_sfen="lnsgkgsnl/1r5b1/ppppppppp/9/9/9/PPPPPPPPP/1B5R1/LNSGKGSNL b - 1",
        )
        is None
    )

    incomplete = GameReviewResult(
        target_turn=Turn.SENTE,
        moves_sha256=moves_sha,
        total_moves=1,
        completed=False,
        cancelled=False,
    )
    store.save("incomplete", incomplete)
    assert store.load("incomplete") is None

    cancelled = GameReviewResult(
        target_turn=Turn.SENTE,
        moves_sha256=moves_sha,
        total_moves=1,
        completed=True,
        cancelled=True,
    )
    store.save("cancelled", cancelled)
    assert store.load("cancelled") is None

    # arrow_from_dict の dashed 厳格検証
    valid_arrow = {
        "from_square_usi": "2g",
        "to_square_usi": "2f",
        "role": "offense",
        "dashed": True,
    }
    assert arrow_from_dict(valid_arrow) is not None
    assert arrow_from_dict({**valid_arrow, "dashed": "false"}) is None
    assert arrow_from_dict({**valid_arrow, "dashed": 1}) is None


def test_async_restart_after_cancel_and_shutdown_race() -> None:
    moves = ("7g7f", "3c3d")
    mock = _MockEngineAnalyzer(
        lambda pos, _lvl, _mpv: EngineAnalysisResult(
            available=True,
            strength_level=StrengthLevel.MATSU,
            candidates=(
                _cand(
                    1,
                    "2g2f" if pos.turn is Turn.SENTE else "3c3d",
                    "テスト手",
                    0,
                    pv=("2g2f" if pos.turn is Turn.SENTE else "3c3d",),
                ),
            ),
            best_move="2g2f" if pos.turn is Turn.SENTE else "3c3d",
        )
    )
    analyzer = ReviewAnalyzer(mock)
    analyzer.cancel_current_analysis()

    done_event = threading.Event()
    results: list[tuple[int, GameReviewResult]] = []

    def _on_complete(g: int, r: GameReviewResult) -> None:
        results.append((g, r))
        done_event.set()

    gen = analyzer.start_analysis(moves, target_turn=Turn.SENTE, on_complete=_on_complete)
    assert done_event.wait(timeout=3.0)
    assert analyzer.wait_for_idle(timeout_sec=2.0) is True
    assert len(results) == 1
    assert results[0][0] == gen
    assert results[0][1].completed is True

    # shutdown 並行呼び出しでもクラッシュ・孤立スレッドが起きない
    def _try_start() -> None:
        for _ in range(10):
            try:
                analyzer.start_analysis(moves, target_turn=Turn.SENTE)
            except RuntimeError:
                return

    t = threading.Thread(target=_try_start)
    t.start()
    analyzer.shutdown(timeout_sec=2.0)
    t.join(timeout=2.0)
    assert analyzer.wait_for_idle(timeout_sec=2.0) is True
    assert mock.close_count >= 1


def test_analyze_moves_non_standard_initial_position_linear() -> None:
    start_pos = sfen_to_position("8k/9/7G1/9/9/9/9/9/K8 b G 1", validate_conservation=False)
    moves = ("G*1b",)
    mock = _MockEngineAnalyzer(
        lambda _p, _l, _m: EngineAnalysisResult(
            available=True,
            strength_level=StrengthLevel.MATSU,
            candidates=(_cand(1, "G*1b", "1二金打", None, mate_plies=1, pv=("G*1b",)),),
            best_move="G*1b",
        )
    )
    res = ReviewAnalyzer(mock).analyze_moves(
        moves, target_turn=Turn.SENTE, initial_position=start_pos
    )
    assert res.initial_sfen == position_to_sfen(start_pos)
    assert res.completed is True
    assert res.items[0].mate_in_plies == 0
