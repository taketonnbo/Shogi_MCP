"""コーチングモードの非同期 BOT 思考・大悪手判定・後解析ワーカー調停器.

`GameApplicationService` のロック外でバックグラウンドスレッドを実行し、
`game_id`・世代番号・手数の厳密チェックによって古い非同期結果の誤適用と
デッドロックを防止する (`CN-COACH-002`, `CN-COACH-005`, `CN-COACH-INV-006`)。
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from shogi_mcp.application.coaching import (
    CoachingHighlightPoint,
    HighlightKind,
    HintStage,
    StagedHint,
    get_support_policy,
)
from shogi_mcp.application.coaching_runtime import (
    build_blunder_payload,
    build_bot_commentary_payload,
    build_bot_error_payload,
    build_chance_payload,
    compute_score_delta_human_cp,
    extract_verified_pv,
    is_major_piece_capture,
    select_legal_move_from_analysis,
    should_emit_bot_commentary,
)
from shogi_mcp.application.events import CoachingEventType, GameEvent, GameEventKind
from shogi_mcp.domain import (
    Move,
    Participant,
    Position,
    format_move_ja,
    is_in_check,
    position_to_sfen,
)
from shogi_mcp.engine import (
    DEFAULT_ANALYSIS_TIMEOUT_SEC,
    EngineAnalysisResult,
    EngineAnalyzer,
    StrengthLevel,
)

if TYPE_CHECKING:
    from shogi_mcp.application.service import GameApplicationService

logger = logging.getLogger(__name__)

_TURNING_POINT_SWING_CP = 250
_WORKER_JOIN_TIMEOUT_SEC = 2.0


@dataclass(frozen=True)
class _BotMoveContext:
    game_id: int
    generation: int
    move_count: int
    position_after: Position
    move: Move
    move_usi: str
    move_ja: str
    pv_usi: tuple[str, ...]
    pv_ja: tuple[str, ...]
    is_check: bool
    is_capture: bool
    is_major_capture: bool
    baseline_before_bot: EngineAnalysisResult


def safe_analyze(
    analyzer: EngineAnalyzer,
    position: Position,
    *,
    strength_level: StrengthLevel,
    multi_pv: int = 3,
    movetime_ms: int | None = None,
    timeout_sec: float = DEFAULT_ANALYSIS_TIMEOUT_SEC,
) -> EngineAnalysisResult:
    """ロック外で内蔵エンジン解析を実行し、いかなる例外も安全な失敗結果へ変換する."""
    try:
        return analyzer.analyze(
            position,
            strength_level=strength_level,
            multi_pv=multi_pv,
            movetime_ms=movetime_ms,
            timeout_sec=timeout_sec,
        )
    except Exception as exc:
        logger.exception("内蔵将棋エンジン解析で例外が発生しました。")
        return EngineAnalysisResult(
            available=False,
            strength_level=strength_level,
            error_code="engine_error",
            error_message=f"内蔵将棋エンジンの解析でエラーが発生しました: {exc}",
        )


class CoachingCoordinator:
    """コーチングモードの非同期ワーカー実行と世代保護を担う内部調停クラス."""

    def __init__(self, service: GameApplicationService) -> None:
        self._service = service
        self._worker_threads: set[threading.Thread] = set()

    def has_active_workers_locked(self) -> bool:
        """現在稼働中のバックグラウンドワーカーが存在すれば True（ロック保持下で呼ぶ）."""
        return bool(self._worker_threads)

    def snapshot_workers_locked(self) -> tuple[threading.Thread, ...]:
        """現在追跡中のワーカー一覧の不変スナップショットを返す（ロック保持下で呼ぶ）."""
        return tuple(self._worker_threads)

    def join_workers(self, workers: tuple[threading.Thread, ...]) -> None:
        """終了時に追跡済みワーカーを安全に待機・回収する."""
        current = threading.current_thread()
        for worker in workers:
            if worker is not current and worker.is_alive():
                worker.join(timeout=_WORKER_JOIN_TIMEOUT_SEC)

    def _valid_locked(self, game_id: int, generation: int, move_count: int) -> bool:
        return self._service._is_generation_valid_locked(
            game_id=game_id, generation=generation, move_count=move_count
        )

    def _spawn_worker(
        self,
        *,
        name: str,
        target: Callable[[], None],
        game_id: int,
        generation: int,
    ) -> bool:
        svc = self._service
        holder: list[threading.Thread] = []

        def _runner() -> None:
            try:
                target()
            except Exception:
                logger.exception("コーチングバックグラウンド処理で予期しない例外が発生しました。")
                with svc._lock:
                    if (
                        not svc._shutdown
                        and svc._game_id == game_id
                        and svc._coaching_generation == generation
                    ):
                        svc._coaching.bot_thinking = False
                        svc._coaching.analyzing_move = False
            finally:
                with svc._lock:
                    if holder:
                        self._worker_threads.discard(holder[0])
                    svc._turn_cond.notify_all()

        worker = threading.Thread(target=_runner, name=name, daemon=True)
        holder.append(worker)
        with svc._lock:
            if svc._shutdown:
                return False
            self._worker_threads.add(worker)
        worker.start()
        return True

    def spawn_post_human_move(
        self,
        *,
        expected_game_id: int,
        expected_generation: int,
        expected_move_count: int,
        position_before: Position,
        position_after: Position,
        played_move: Move,
        cached_analysis_before: EngineAnalysisResult | None,
    ) -> None:
        """人間着手後の大悪手判定＋BOT 応手ワーカーを起動する."""
        started = self._spawn_worker(
            name=f"coaching-post-human-g{expected_game_id}-m{expected_move_count}",
            game_id=expected_game_id,
            generation=expected_generation,
            target=lambda: self._run_post_human_move(
                expected_game_id,
                expected_generation,
                expected_move_count,
                position_before,
                position_after,
                played_move,
                cached_analysis_before,
            ),
        )
        if not started:
            with self._service._lock:
                if self._valid_locked(expected_game_id, expected_generation, expected_move_count):
                    self._service._coaching.analyzing_move = False
                    self._service._turn_cond.notify_all()

    def spawn_bot_turn(
        self,
        *,
        expected_game_id: int,
        expected_generation: int,
        expected_move_count: int,
        analysis_before_bot: EngineAnalysisResult | None,
    ) -> None:
        """BOT 思考＋着手後解析ワーカーを起動する."""
        started = self._spawn_worker(
            name=f"coaching-bot-g{expected_game_id}-m{expected_move_count}",
            game_id=expected_game_id,
            generation=expected_generation,
            target=lambda: self._run_bot_turn(
                expected_game_id,
                expected_generation,
                expected_move_count,
                analysis_before_bot,
            ),
        )
        if not started:
            with self._service._lock:
                if self._valid_locked(expected_game_id, expected_generation, expected_move_count):
                    self._service._coaching.bot_thinking = False
                    self._service._turn_cond.notify_all()

    def _run_post_human_move(
        self,
        game_id: int,
        generation: int,
        move_count: int,
        position_before: Position,
        position_after: Position,
        played_move: Move,
        cached_analysis_before: EngineAnalysisResult | None,
    ) -> None:
        svc = self._service
        with svc._lock:
            if not self._valid_locked(game_id, generation, move_count):
                return
            analyzer = svc._engine_analyzer
            coach_level = svc._coach_strength_level

        analysis_before = (
            cached_analysis_before
            if cached_analysis_before is not None and cached_analysis_before.available
            else safe_analyze(analyzer, position_before, strength_level=coach_level, multi_pv=3)
        )
        with svc._lock:
            if not self._valid_locked(game_id, generation, move_count):
                return

        analysis_after = safe_analyze(
            analyzer, position_after, strength_level=coach_level, multi_pv=1
        )
        proceed_to_bot = False
        with svc._lock:
            if not self._valid_locked(game_id, generation, move_count):
                return
            if svc._game.is_finished:
                svc._coaching.analyzing_move = False
                svc._turn_cond.notify_all()
                return

            blunder = svc._coaching_analyzer.evaluate_blunder(
                position_before,
                played_move,
                analysis_before,
                analysis_after,
                svc._support_frequency,
            )
            svc._coaching.analyzing_move = False

            if blunder is not None:
                svc._coaching.pending_blunder = blunder
                svc._coaching.pending_blunder_analysis_after = analysis_after
                svc._coaching.stats = svc._coaching.stats.with_increment(blunder_warning=1)
                payload = build_blunder_payload(
                    blunder=blunder,
                    move_number=svc._game.position.move_number,
                    support_frequency=svc._support_frequency,
                )
                svc._coaching.enqueue_event(CoachingEventType.BLUNDER_WARNING, payload)
                svc._revision += 1
                snap = svc._build_snapshot_locked()
                ev_type = CoachingEventType.BLUNDER_WARNING
                svc._enqueue_locked(
                    [
                        GameEvent(
                            GameEventKind.BLUNDER_DETECTED,
                            snap,
                            move=played_move,
                            coaching_event_type=ev_type,
                            coaching_payload=payload,
                        ),
                        GameEvent(
                            GameEventKind.COACHING_UPDATED,
                            snap,
                            coaching_event_type=ev_type,
                            coaching_payload=payload,
                        ),
                    ]
                )
            else:
                svc._coaching.bot_thinking = True
                svc._revision += 1
                snap = svc._build_snapshot_locked()
                svc._enqueue_locked([GameEvent(GameEventKind.COACHING_UPDATED, snap)])
                proceed_to_bot = True
            svc._turn_cond.notify_all()

        svc._drain_events()
        if proceed_to_bot:
            self._run_bot_turn(
                game_id,
                generation,
                move_count,
                analysis_after if analysis_after.available else None,
            )

    def _run_bot_turn(
        self,
        game_id: int,
        generation: int,
        move_count: int,
        analysis_before_bot: EngineAnalysisResult | None,
    ) -> None:
        del game_id, generation, move_count, analysis_before_bot
