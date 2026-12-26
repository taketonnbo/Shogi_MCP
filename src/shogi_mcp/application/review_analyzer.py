"""内蔵将棋エンジン（松固定）による非同期・世代管理付き振り返り解析器.

`CN-ENG-003`, `CN-ENG-004`, `CN-ENG-006`, `CN-ENG-007`, `CN-ENG-INV-001`〜`005`,
`CN-COACH-009`〜`011`, `CN-COACH-INV-006`〜`008` に準拠する。
"""

from __future__ import annotations

import contextlib
import logging
import threading
from collections.abc import Callable, Sequence

from shogi_mcp.application.coaching import BoardArrow, OverlayRole
from shogi_mcp.application.coaching_coordinator import safe_analyze
from shogi_mcp.application.review_diagnosis import (
    build_next_game_focus,
    build_offline_commentary,
    classify_move_verdict,
    select_focus_points,
    select_good_moves,
)
from shogi_mcp.application.review_models import (
    DEFAULT_REVIEW_ENGINE_ID,
    DEFAULT_REVIEW_THRESHOLDS,
    REVIEW_DEFAULT_MOVETIME_MS,
    REVIEW_DEFAULT_MULTI_PV,
    REVIEW_DEFAULT_TIMEOUT_SEC,
    REVIEW_ENGINE_STRENGTH_LEVEL,
    GameReviewResult,
    MoveReviewItem,
    MoveReviewVerdict,
    ReviewCandidateSummary,
    ReviewProgress,
    ReviewThresholds,
    compute_moves_sha256,
)
from shogi_mcp.domain import (
    InvalidUsiError,
    Move,
    Position,
    ShogiError,
    Turn,
    apply_move,
    format_move_ja,
    is_checkmate,
    position_to_sfen,
    reconstruct_position_at,
)
from shogi_mcp.engine import EngineAnalysisResult, EngineAnalyzer

logger = logging.getLogger(__name__)

_MAX_OTHER_CANDIDATES: int = 2


def _build_arrow_for_move(
    move: Move,
    *,
    role: OverlayRole,
    dashed: bool,
) -> BoardArrow | None:
    if move.from_square is not None and move.from_square == move.to_square:
        return None
    return BoardArrow(
        from_square=move.from_square,
        to_square=move.to_square,
        role=role,
        drop_piece=move.drop_piece,
        dashed=dashed,
    )


def _sanitize_pv_and_format_ja(
    position: Position,
    pv_usi: Sequence[str],
    *,
    max_plies: int,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """USI 読み筋列を現在局面から順に合法検証し、有効な先頭部分のみの USI/日本語タプルを返す."""
    cur = position
    valid_usi: list[str] = []
    valid_ja: list[str] = []
    for token in pv_usi[: max(0, max_plies)]:
        try:
            move = Move.from_usi(token)
            nxt = apply_move(cur, move)
        except (InvalidUsiError, ShogiError, ValueError):
            break
        valid_usi.append(move.to_usi())
        valid_ja.append(format_move_ja(move, nxt))
        cur = nxt
    return tuple(valid_usi), tuple(valid_ja)


def _parse_moves(moves: Sequence[Move | str]) -> tuple[Move, ...]:
    return tuple(Move.from_usi(item) if isinstance(item, str) else item for item in moves)


def _compute_display_score_drop_cp(
    *,
    score_before_cp: int | None,
    before_mate_plies: int | None,
    score_after_mover_cp: int | None,
    after_opp_mate_plies: int | None,
    is_mated_after: bool,
    missed_winning_mate: bool,
    matched_recommended: bool,
) -> int:
    """内部詰み換算定数を漏出させずに表示用の非負評価値低下（cp）を算出する."""
    if not is_mated_after and not missed_winning_mate and matched_recommended:
        return 0
    if is_mated_after or missed_winning_mate:
        return 0
    if (
        before_mate_plies is None
        and after_opp_mate_plies is None
        and score_before_cp is not None
        and score_after_mover_cp is not None
    ):
        return max(0, score_before_cp - score_after_mover_cp)
    return 0


class ReviewAnalyzer:
    """内蔵将棋エンジン（松固定）による非同期・世代管理付き振り返り解析器.

    - `analyze_moves()` で同期解析を実行できる（単体テスト・ワーカー内部向け）。
    - `start_analysis()` で非ブロッキングなバックグラウンド解析を開始し、
      進捗通知・途中結果閲覧・キャンセル・世代破棄・アプリ終了時の子プロセス回収を提供する。
    """

    def __init__(
        self,
        engine_analyzer: EngineAnalyzer,
        *,
        thresholds: ReviewThresholds = DEFAULT_REVIEW_THRESHOLDS,
        engine_id: str = DEFAULT_REVIEW_ENGINE_ID,
        multi_pv: int = REVIEW_DEFAULT_MULTI_PV,
        movetime_ms: int | None = REVIEW_DEFAULT_MOVETIME_MS,
        timeout_sec: float = REVIEW_DEFAULT_TIMEOUT_SEC,
    ) -> None:
        self._engine_analyzer = engine_analyzer
        self._thresholds = thresholds
        self._engine_id = engine_id
        self._multi_pv = max(1, min(10, multi_pv))
        self._movetime_ms = movetime_ms
        self._timeout_sec = max(0.5, timeout_sec)

        self._state_lock = threading.Lock()
        self._worker_exec_lock = threading.Lock()
        self._generation = 0
        self._active_cancel_event: threading.Event | None = None
        self._active_thread: threading.Thread | None = None
        self._closed = False

    @property
    def thresholds(self) -> ReviewThresholds:
        """適用中の診断しきい値ポリシーを返す."""
        return self._thresholds

    @property
    def engine_id(self) -> str:
        """キャッシュ互換判定に用いるエンジン識別子を返す."""
        return self._engine_id

    @property
    def active_generation(self) -> int:
        """現在の最新解析世代番号を返す."""
        with self._state_lock:
            return self._generation

    @property
    def is_running(self) -> bool:
        """バックグラウンド解析スレッドが現在稼働中であれば True を返す."""
        with self._state_lock:
            thread = self._active_thread
        return thread is not None and thread.is_alive()

    def _is_generation_active(self, generation: int, cancel_event: threading.Event) -> bool:
        with self._state_lock:
            return not self._closed and self._generation == generation and not cancel_event.is_set()

    def _analyze_position_matsu(
        self,
        position: Position,
        *,
        cancel_event: threading.Event | None = None,
    ) -> EngineAnalysisResult:
        if cancel_event is not None and cancel_event.is_set():
            return EngineAnalysisResult(
                available=False,
                strength_level=REVIEW_ENGINE_STRENGTH_LEVEL,
                error_code="cancelled",
                error_message="振り返り解析が中断されました。",
            )
        return safe_analyze(
            self._engine_analyzer,
            position,
            strength_level=REVIEW_ENGINE_STRENGTH_LEVEL,
            multi_pv=self._multi_pv,
            movetime_ms=self._movetime_ms,
            timeout_sec=self._timeout_sec,
        )

    def _build_item_from_analyses(
        self,
        *,
        move_index: int,
        position_before: Position,
        played_move: Move,
        position_after: Position,
        analysis_before: EngineAnalysisResult,
        analysis_after: EngineAnalysisResult | None,
        after_is_checkmate: bool,
    ) -> MoveReviewItem:
        played_usi = played_move.to_usi()
        played_ja = format_move_ja(played_move, position_after)
        turn = position_before.turn

        if not analysis_before.available or not analysis_before.candidates:
            err_code = analysis_before.error_code or "analysis_unavailable"
            return MoveReviewItem(
                move_index=move_index,
                turn=turn,
                played_move_usi=played_usi,
                played_move_ja=played_ja,
                recommended_move_usi=None,
                recommended_move_ja=None,
                score_before_cp=None,
                score_after_cp=None,
                score_drop_cp=0,
                is_mated_after=False,
                mate_in_plies=None,
                missed_winning_mate=False,
                verdict=MoveReviewVerdict.NORMAL,
                summary_ja=f"{move_index}手目 {played_ja}：解析データ未取得（{err_code}）",
                offline_commentary_ja=(
                    f"{move_index}手目 {played_ja} のエンジン解析データを取得できませんでした。"
                ),
                analysis_available=False,
                error_code=err_code,
            )

        best_cand = analysis_before.candidates[0]
        rec_usi = best_cand.move_usi
        rec_move: Move | None = None
        rec_ja = best_cand.move_ja
        rec_pv_usi: tuple[str, ...] = ()
        rec_pv_ja: tuple[str, ...] = ()
        try:
            parsed_rec = Move.from_usi(rec_usi)
            after_rec = apply_move(position_before, parsed_rec)
            rec_move = parsed_rec
            rec_usi = parsed_rec.to_usi()
            rec_ja = best_cand.move_ja or format_move_ja(parsed_rec, after_rec)
            raw_rec_pv = best_cand.pv if best_cand.pv else (rec_usi,)
            rec_pv_usi, rec_pv_ja = _sanitize_pv_and_format_ja(
                position_before, raw_rec_pv, max_plies=self._thresholds.short_pv_length
            )
        except (InvalidUsiError, ShogiError, ValueError):
            rec_move = None

        other_candidates: list[ReviewCandidateSummary] = []
        for cand in analysis_before.candidates[1 : 1 + _MAX_OTHER_CANDIDATES]:
            try:
                cand_move = Move.from_usi(cand.move_usi)
                after_cand = apply_move(position_before, cand_move)
                cand_ja = cand.move_ja or format_move_ja(cand_move, after_cand)
                raw_cand_pv = cand.pv if cand.pv else (cand_move.to_usi(),)
                cand_pv_usi, cand_pv_ja = _sanitize_pv_and_format_ja(
                    position_before, raw_cand_pv, max_plies=self._thresholds.short_pv_length
                )
            except (InvalidUsiError, ShogiError, ValueError):
                continue
            other_candidates.append(
                ReviewCandidateSummary(
                    rank=cand.rank,
                    move_usi=cand_move.to_usi(),
                    move_ja=cand_ja,
                    score_cp=cand.score_cp,
                    mate_plies=cand.mate_plies,
                    pv=cand_pv_usi,
                    pv_ja=cand_pv_ja,
                )
            )

        matched_recommended = played_usi == rec_usi
        was_already_mated = best_cand.mate_plies is not None and best_cand.mate_plies < 0
        had_winning_mate = best_cand.mate_plies is not None and best_cand.mate_plies > 0
        rec_arrow = (
            _build_arrow_for_move(rec_move, role=OverlayRole.OFFENSE, dashed=False)
            if rec_move is not None
            else None
        )

        # 着手後が詰み（着手側の勝ち終局）なら解析不可エラーにせず好手確定とする
        if after_is_checkmate:
            actual_arrow = _build_arrow_for_move(played_move, role=OverlayRole.CHANCE, dashed=False)
            summary = f"{move_index}手目 {played_ja}：詰み（好手）"
            return MoveReviewItem(
                move_index=move_index,
                turn=turn,
                played_move_usi=played_usi,
                played_move_ja=played_ja,
                recommended_move_usi=rec_usi,
                recommended_move_ja=rec_ja,
                score_before_cp=best_cand.score_cp,
                score_after_cp=None,
                score_drop_cp=0,
                is_mated_after=False,
                mate_in_plies=0,
                missed_winning_mate=False,
                verdict=MoveReviewVerdict.GOOD,
                recommended_pv=rec_pv_usi,
                recommended_pv_ja=rec_pv_ja,
                other_candidates=tuple(other_candidates),
                actual_arrow=actual_arrow,
                recommended_arrow=rec_arrow,
                summary_ja=summary,
                offline_commentary_ja=f"{summary}。相手玉を詰ませて終局しました。",
                analysis_available=True,
                error_code=None,
            )

        if analysis_after is None or not analysis_after.available or not analysis_after.candidates:
            err_code = (
                analysis_after.error_code
                if analysis_after is not None and analysis_after.error_code
                else "analysis_unavailable"
            )
            return MoveReviewItem(
                move_index=move_index,
                turn=turn,
                played_move_usi=played_usi,
                played_move_ja=played_ja,
                recommended_move_usi=rec_usi,
                recommended_move_ja=rec_ja,
                score_before_cp=best_cand.score_cp,
                score_after_cp=None,
                score_drop_cp=0,
                is_mated_after=False,
                mate_in_plies=None,
                missed_winning_mate=False,
                verdict=MoveReviewVerdict.NORMAL,
                recommended_pv=rec_pv_usi,
                recommended_pv_ja=rec_pv_ja,
                other_candidates=tuple(other_candidates),
                recommended_arrow=rec_arrow,
                summary_ja=f"{move_index}手目 {played_ja}：着手後解析データ未取得（{err_code}）",
                offline_commentary_ja=(
                    f"{move_index}手目 {played_ja} の着手後解析データを取得できませんでした。"
                ),
                analysis_available=False,
                error_code=err_code,
            )

        opp_best = analysis_after.candidates[0]
        score_after_mover = -opp_best.score_cp if opp_best.score_cp is not None else None
        opp_has_mate = opp_best.mate_plies is not None and opp_best.mate_plies > 0
        is_mated_after = opp_has_mate and not was_already_mated
        still_has_winning_mate = opp_best.mate_plies is not None and opp_best.mate_plies < 0
        # 推奨手一致時は探索深さ揺らぎによる勝ち詰み逃し誤判定を防ぐ
        missed_winning_mate = (
            had_winning_mate and not still_has_winning_mate and not matched_recommended
        )

        score_drop_cp = _compute_display_score_drop_cp(
            score_before_cp=best_cand.score_cp,
            before_mate_plies=best_cand.mate_plies,
            score_after_mover_cp=score_after_mover,
            after_opp_mate_plies=opp_best.mate_plies,
            is_mated_after=is_mated_after,
            missed_winning_mate=missed_winning_mate,
            matched_recommended=matched_recommended,
        )

        second_best_gap_cp: int | None = None
        if other_candidates:
            second = other_candidates[0]
            if (
                best_cand.mate_plies is not None
                and best_cand.mate_plies > 0
                and (second.mate_plies is None or second.mate_plies <= 0)
            ):
                second_best_gap_cp = self._thresholds.good_min_lead_cp
            elif best_cand.score_cp is not None and second.score_cp is not None:
                second_best_gap_cp = max(0, best_cand.score_cp - second.score_cp)

        verdict = classify_move_verdict(
            score_drop_cp=score_drop_cp,
            is_mated_after=is_mated_after,
            missed_winning_mate=missed_winning_mate,
            matched_recommended=matched_recommended,
            second_best_gap_cp=second_best_gap_cp,
            has_winning_mate=still_has_winning_mate and not is_mated_after,
            thresholds=self._thresholds,
        )

        raw_actual_pv = opp_best.pv if opp_best.pv else (opp_best.move_usi,)
        actual_pv_usi, actual_pv_ja = _sanitize_pv_and_format_ja(
            position_after, raw_actual_pv, max_plies=self._thresholds.short_pv_length
        )

        if verdict in (MoveReviewVerdict.BLUNDER, MoveReviewVerdict.QUESTION):
            actual_arrow = _build_arrow_for_move(played_move, role=OverlayRole.DANGER, dashed=True)
        elif verdict is MoveReviewVerdict.GOOD:
            actual_arrow = _build_arrow_for_move(played_move, role=OverlayRole.CHANCE, dashed=False)
        else:
            actual_arrow = _build_arrow_for_move(played_move, role=OverlayRole.DEFENSE, dashed=True)

        mate_in_plies: int | None = None
        if is_mated_after:
            mate_in_plies = opp_best.mate_plies
        elif still_has_winning_mate and opp_best.mate_plies is not None:
            mate_in_plies = abs(opp_best.mate_plies)

        summary_ja, offline_commentary_ja = build_offline_commentary(
            move_index=move_index,
            played_move_ja=played_ja,
            recommended_move_ja=rec_ja,
            matched_recommended=matched_recommended,
            verdict=verdict,
            score_drop_cp=score_drop_cp,
            is_mated_after=is_mated_after,
            mate_in_plies=mate_in_plies,
            missed_winning_mate=missed_winning_mate,
            recommended_pv_ja=rec_pv_ja,
        )

        return MoveReviewItem(
            move_index=move_index,
            turn=turn,
            played_move_usi=played_usi,
            played_move_ja=played_ja,
            recommended_move_usi=rec_usi,
            recommended_move_ja=rec_ja,
            score_before_cp=best_cand.score_cp,
            score_after_cp=score_after_mover,
            score_drop_cp=score_drop_cp,
            is_mated_after=is_mated_after,
            mate_in_plies=mate_in_plies,
            missed_winning_mate=missed_winning_mate,
            verdict=verdict,
            actual_pv=actual_pv_usi,
            actual_pv_ja=actual_pv_ja,
            recommended_pv=rec_pv_usi,
            recommended_pv_ja=rec_pv_ja,
            other_candidates=tuple(other_candidates),
            actual_arrow=actual_arrow,
            recommended_arrow=rec_arrow,
            summary_ja=summary_ja,
            offline_commentary_ja=offline_commentary_ja,
            analysis_available=True,
            error_code=None,
        )

    def _assemble_result(
        self,
        *,
        target_turn: Turn,
        moves_sha256: str,
        initial_sfen: str,
        total_moves: int,
        items: Sequence[MoveReviewItem],
        completed: bool,
        cancelled: bool,
        error_count: int,
    ) -> GameReviewResult:
        items_tuple = tuple(items)
        focus_points = select_focus_points(items_tuple, max_items=self._thresholds.max_highlights)
        good_moves = select_good_moves(items_tuple, max_items=self._thresholds.max_highlights)
        next_focus = build_next_game_focus(items_tuple, focus_points, error_count=error_count)
        return GameReviewResult(
            target_turn=target_turn,
            moves_sha256=moves_sha256,
            total_moves=total_moves,
            items=items_tuple,
            focus_points=focus_points,
            good_moves=good_moves,
            next_game_focus_ja=next_focus,
            engine_id=self._engine_id,
            strength_level=REVIEW_ENGINE_STRENGTH_LEVEL,
            thresholds=self._thresholds,
            initial_sfen=initial_sfen,
            completed=completed,
            cancelled=cancelled,
            error_count=error_count,
        )

    def analyze_moves(
        self,
        moves: Sequence[Move | str],
        *,
        target_turn: Turn,
        initial_position: Position | None = None,
        cancel_event: threading.Event | None = None,
        generation: int = 0,
        on_progress: Callable[[ReviewProgress], None] | None = None,
    ) -> GameReviewResult:
        """手順を順次解析して `GameReviewResult` を返す（読み取り専用・決定論的・O(N) 復元）."""
        parsed_moves = _parse_moves(moves)
        moves_sha256 = compute_moves_sha256(parsed_moves)
        total_moves = len(parsed_moves)
        start_pos = reconstruct_position_at(parsed_moves, 0, initial_position=initial_position)
        initial_sfen = position_to_sfen(start_pos)

        if total_moves == 0:
            return self._assemble_result(
                target_turn=target_turn,
                moves_sha256=moves_sha256,
                initial_sfen=initial_sfen,
                total_moves=0,
                items=(),
                completed=True,
                cancelled=False,
                error_count=0,
            )

        # 初期局面から 1 手ずつ適用し O(N) で全局面を構築する
        positions: list[Position] = [start_pos]
        current_pos = start_pos
        for move in parsed_moves:
            current_pos = apply_move(current_pos, move)
            positions.append(current_pos)

        target_move_indices = [
            idx + 1 for idx in range(total_moves) if positions[idx].turn is target_turn
        ]
        total_steps = len(target_move_indices)

        pos_cache: dict[int, EngineAnalysisResult] = {}
        items: list[MoveReviewItem] = []
        error_count = 0
        cancelled = False

        for step_num, move_index in enumerate(target_move_indices, start=1):
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                break

            before_idx = move_index - 1
            after_idx = move_index
            pos_before = positions[before_idx]
            pos_after = positions[after_idx]
            played_move = parsed_moves[before_idx]

            analysis_before = pos_cache.get(before_idx)
            if analysis_before is None:
                analysis_before = self._analyze_position_matsu(
                    pos_before, cancel_event=cancel_event
                )
                if analysis_before.error_code == "cancelled":
                    cancelled = True
                    break
                pos_cache[before_idx] = analysis_before

            after_is_checkmate = is_checkmate(pos_after)
            analysis_after: EngineAnalysisResult | None = None
            if not after_is_checkmate and analysis_before.available and analysis_before.candidates:
                analysis_after = pos_cache.get(after_idx)
                if analysis_after is None:
                    analysis_after = self._analyze_position_matsu(
                        pos_after, cancel_event=cancel_event
                    )
                    if analysis_after.error_code == "cancelled":
                        cancelled = True
                        break
                    pos_cache[after_idx] = analysis_after

            item = self._build_item_from_analyses(
                move_index=move_index,
                position_before=pos_before,
                played_move=played_move,
                position_after=pos_after,
                analysis_before=analysis_before,
                analysis_after=analysis_after,
                after_is_checkmate=after_is_checkmate,
            )
            if not item.analysis_available:
                error_count += 1
            items.append(item)

            if on_progress is not None and (cancel_event is None or not cancel_event.is_set()):
                partial = self._assemble_result(
                    target_turn=target_turn,
                    moves_sha256=moves_sha256,
                    initial_sfen=initial_sfen,
                    total_moves=total_moves,
                    items=items,
                    completed=False,
                    cancelled=False,
                    error_count=error_count,
                )
                on_progress(
                    ReviewProgress(
                        generation=generation,
                        completed_steps=step_num,
                        total_steps=total_steps,
                        current_move_index=move_index,
                        latest_item=item,
                        partial_result=partial,
                    )
                )

        return self._assemble_result(
            target_turn=target_turn,
            moves_sha256=moves_sha256,
            initial_sfen=initial_sfen,
            total_moves=total_moves,
            items=items,
            completed=not cancelled,
            cancelled=cancelled,
            error_count=error_count,
        )

    def start_analysis(
        self,
        moves: Sequence[Move | str],
        *,
        target_turn: Turn,
        initial_position: Position | None = None,
        on_progress: Callable[[ReviewProgress], None] | None = None,
        on_complete: Callable[[int, GameReviewResult], None] | None = None,
    ) -> int:
        """非同期で振り返り解析を開始し、採番した世代番号を返す (`CN-ENG-007`, `CN-ENG-INV-005`).

        進行中の旧世代解析が存在する場合は自動的にキャンセル・世代無効化する。
        """
        parsed_moves = _parse_moves(moves)
        cancel_event = threading.Event()
        with self._state_lock:
            if self._closed:
                raise RuntimeError("ReviewAnalyzer はすでに終了済みです。")
            self._generation += 1
            generation = self._generation
            prev_cancel = self._active_cancel_event
            self._active_cancel_event = cancel_event

        if prev_cancel is not None:
            prev_cancel.set()
            with contextlib.suppress(Exception):
                self._engine_analyzer.cancel_current_analysis()

        def _guarded_progress(progress: ReviewProgress) -> None:
            if on_progress is None:
                return
            if not self._is_generation_active(generation, cancel_event):
                return
            on_progress(progress)

        def _worker() -> None:
            result: GameReviewResult | None = None
            with self._worker_exec_lock:
                if not self._is_generation_active(generation, cancel_event):
                    return
                try:
                    result = self.analyze_moves(
                        parsed_moves,
                        target_turn=target_turn,
                        initial_position=initial_position,
                        cancel_event=cancel_event,
                        generation=generation,
                        on_progress=_guarded_progress if on_progress is not None else None,
                    )
                except Exception:
                    logger.exception("振り返り非同期解析ワーカーで予期しない例外が発生しました。")
                    start_pos = reconstruct_position_at(
                        parsed_moves, 0, initial_position=initial_position
                    )
                    result = self._assemble_result(
                        target_turn=target_turn,
                        moves_sha256=compute_moves_sha256(parsed_moves),
                        initial_sfen=position_to_sfen(start_pos),
                        total_moves=len(parsed_moves),
                        items=(),
                        completed=False,
                        cancelled=cancel_event.is_set(),
                        error_count=1,
                    )

            if (
                on_complete is not None
                and result is not None
                and self._is_generation_active(generation, cancel_event)
            ):
                on_complete(generation, result)

        thread = threading.Thread(
            target=_worker,
            name=f"shogi-review-analyzer-{generation}",
            daemon=True,
        )
        # shutdown() との並行競合で終了後に start() しないようロック内で開始可否を決定する
        should_start = False
        with self._state_lock:
            if self._generation == generation and not self._closed:
                self._active_thread = thread
                should_start = True
        if should_start:
            thread.start()
        return generation

    def cancel_current_analysis(self) -> None:
        """進行中の解析を非ブロッキングで中断し、現行世代を無効化する."""
        with self._state_lock:
            self._generation += 1
            cancel_event = self._active_cancel_event
            self._active_cancel_event = None
        if cancel_event is not None:
            cancel_event.set()
        with contextlib.suppress(Exception):
            self._engine_analyzer.cancel_current_analysis()

    def wait_for_idle(self, timeout_sec: float | None = None) -> bool:
        """現在追跡中の解析スレッド終了を待機する（完了時 True）."""
        with self._state_lock:
            thread = self._active_thread
        if thread is None:
            return True
        thread.join(timeout=timeout_sec)
        return not thread.is_alive()

    def shutdown(self, timeout_sec: float = 2.0) -> None:
        """進行中解析を中断してワーカーを回収し、エンジン子プロセスを確実に終了する（冪等）."""
        with self._state_lock:
            self._closed = True
            self._generation += 1
            cancel_event = self._active_cancel_event
            self._active_cancel_event = None
            thread = self._active_thread
        if cancel_event is not None:
            cancel_event.set()
        with contextlib.suppress(Exception):
            self._engine_analyzer.cancel_current_analysis()
        if thread is not None and thread.is_alive():
            thread.join(timeout=max(0.1, timeout_sec))
        with contextlib.suppress(Exception):
            self._engine_analyzer.close()
