"""コーチングモードの同期ユーザーアクション実装（保留解決・段階ヒント・待った・おまかせ・質問）.

`GameApplicationService` の公開 API から委譲され、排他ロック・世代保護・
イベント配信規約を守って各コーチング操作を実行する。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from shogi_mcp.application.coaching import (
    BlunderWarning,
    CoachingHighlightPoint,
    HighlightKind,
    HintStage,
    StagedHint,
)
from shogi_mcp.application.coaching_coordinator import safe_analyze
from shogi_mcp.application.coaching_runtime import (
    STALE_POSITION_EVENT_TYPES,
    STALE_UNDO_EVENT_TYPES,
    build_hint_payload,
    build_intent_question_payload,
    build_move_undone_payload,
    build_proxy_move_payload,
    extract_verified_pv,
    select_legal_move_from_analysis,
)
from shogi_mcp.application.events import (
    CoachingActionNotAllowedError,
    CoachingEventType,
    GameEvent,
    GameEventKind,
    GameSnapshot,
)
from shogi_mcp.domain import (
    ChatMessage,
    GameAlreadyFinishedError,
    GameMode,
    NotYourTurnError,
    Participant,
    format_move_ja,
    position_to_sfen,
)

if TYPE_CHECKING:
    from shogi_mcp.application.service import GameApplicationService

_DEFAULT_INTENT_QUESTION_JA = "相手の狙いは？"


def _require_coaching_active_locked(svc: GameApplicationService, label: str) -> None:
    if svc._game.mode is not GameMode.COACHING:
        raise CoachingActionNotAllowedError(
            f"{label}はコーチングモードでのみ利用できます。",
            code="coaching_mode_required",
        )
    if svc._game.is_finished:
        raise GameAlreadyFinishedError()


def _require_pending_blunder_locked(svc: GameApplicationService) -> BlunderWarning:
    _require_coaching_active_locked(svc, "「ちょっと待った！」")
    blunder = svc._coaching.pending_blunder
    if blunder is None:
        raise CoachingActionNotAllowedError(
            "現在「ちょっと待った！」の保留状態ではありません。",
            code="no_pending_blunder",
        )
    return blunder


def _require_human_turn_locked(svc: GameApplicationService, label: str) -> None:
    _require_coaching_active_locked(svc, label)
    if svc._coaching.pending_blunder is not None:
        raise CoachingActionNotAllowedError(
            f"「ちょっと待った！」の確認中は{label}を実行できません。",
            code="pending_blunder_confirmation",
        )
    if svc._coaching.analyzing_move or svc._coaching.bot_thinking:
        raise NotYourTurnError(f"現在 BOT の思考・局面確認中のため{label}を実行できません。")
    if svc._game.current_participant is not Participant.HUMAN:
        raise NotYourTurnError(f"{label}は人間の手番でのみ利用できます。")


def _clear_blunder_and_flags_locked(svc: GameApplicationService) -> None:
    svc._coaching.pending_blunder = None
    svc._coaching.pending_blunder_analysis_after = None
    svc._coaching.analyzing_move = False
    svc._coaching.bot_thinking = False
    svc._coaching.bot_error_message = None
    svc._coaching.clear_turn_overlays()


def _emit_undo_events_locked(
    svc: GameApplicationService,
    *,
    undone_moves: int,
    from_blunder_undo: bool,
    system_message: ChatMessage | None = None,
) -> GameSnapshot:
    payload = build_move_undone_payload(
        undone_moves=undone_moves,
        move_number=svc._game.position.move_number,
        from_blunder_undo=from_blunder_undo,
    )
    svc._coaching.enqueue_event(CoachingEventType.MOVE_UNDONE, payload)
    svc._revision += 1
    snap = svc._build_snapshot_locked()
    events: list[GameEvent] = []
    if system_message is not None:
        events.append(
            GameEvent(
                GameEventKind.CHAT_ADDED,
                snap,
                chat_message=system_message,
            )
        )
    events.extend(
        [
            GameEvent(
                GameEventKind.MOVE_UNDONE,
                snap,
                coaching_event_type=CoachingEventType.MOVE_UNDONE,
                coaching_payload=payload,
            ),
            GameEvent(GameEventKind.COACHING_UPDATED, snap),
        ]
    )
    svc._enqueue_locked(events)
    svc._turn_cond.notify_all()
    return snap


def _append_system_chat_locked(
    svc: GameApplicationService,
    *,
    text: str,
    system_kind: str,
    move_usi: str | None = None,
    move_ja: str | None = None,
) -> ChatMessage:
    chat_index = len(svc._chat_messages)
    msg = ChatMessage(
        sender=Participant.HUMAN,
        text=text,
        timestamp=datetime.now(UTC),
        move_usi=move_usi,
        move_ja=move_ja,
        system_kind=system_kind,
    )
    svc._chat_messages.append(msg)
    if svc._agent_seen_chat_index == chat_index:
        svc._agent_seen_chat_index = len(svc._chat_messages)
    return msg


def undo_pending_blunder(svc: GameApplicationService) -> GameSnapshot:
    """「ちょっと待った！」保留を解除し、直前の人間着手を 1 手巻き戻す (CN-COACH-005)."""
    with svc._lock:
        blunder = _require_pending_blunder_locked(svc)
        svc._game.undo_moves(1)
        svc._coaching_generation += 1
        _clear_blunder_and_flags_locked(svc)
        svc._coaching.discard_pending_events(CoachingEventType.BLUNDER_WARNING)
        svc._coaching.stats = svc._coaching.stats.with_increment(blunder_avoided=1)

        move_count = len(svc._game.move_history)
        svc._coaching.prune_highlights_after(move_count)
        svc._coaching.highlight_candidates.append(
            CoachingHighlightPoint(
                move_index=move_count,
                kind=HighlightKind.BLUNDER_AVOIDED,
                summary_ja=f"{blunder.played_move_ja} の危険を回避しました。",
                move_usi=blunder.played_move_usi,
                move_ja=blunder.played_move_ja,
                score_swing_cp=blunder.score_drop_cp,
            )
        )
        sys_msg = _append_system_chat_locked(
            svc,
            text=f"ちょっと待った！でやり直しました（{blunder.played_move_ja}）",
            system_kind="blunder_undo",
            move_usi=blunder.played_move_usi,
            move_ja=blunder.played_move_ja,
        )
        snap = _emit_undo_events_locked(
            svc,
            undone_moves=1,
            from_blunder_undo=True,
            system_message=sys_msg,
        )

    svc.cancel_engine_analysis()
    svc._drain_events()
    return snap


def confirm_pending_blunder(svc: GameApplicationService) -> GameSnapshot:
    """「ちょっと待った！」保留を確定し、BOT の応手へ進行する (CN-COACH-005)."""
    with svc._lock:
        blunder = _require_pending_blunder_locked(svc)
        analysis_before_bot = svc._coaching.pending_blunder_analysis_after
        move_count = len(svc._game.move_history)
        svc._coaching.highlight_candidates.append(
            CoachingHighlightPoint(
                move_index=move_count,
                kind=HighlightKind.BLUNDER_PLAYED,
                summary_ja=f"{blunder.played_move_ja} が大きな分岐点となりました。",
                move_usi=blunder.played_move_usi,
                move_ja=blunder.played_move_ja,
                score_swing_cp=blunder.score_drop_cp,
            )
        )
        svc._coaching.pending_blunder = None
        svc._coaching.pending_blunder_analysis_after = None
        svc._coaching.bot_error_message = None
        svc._coaching.discard_pending_events(CoachingEventType.BLUNDER_WARNING)

        should_start_bot = not svc._shutdown
        if should_start_bot:
            svc._coaching.bot_thinking = True

        svc._revision += 1
        snap = svc._build_snapshot_locked()
        svc._enqueue_locked([GameEvent(GameEventKind.COACHING_UPDATED, snap)])
        svc._turn_cond.notify_all()
        game_id = svc._game_id
        generation = svc._coaching_generation

    svc._drain_events()
    if should_start_bot:
        svc._coordinator.spawn_bot_turn(
            expected_game_id=game_id,
            expected_generation=generation,
            expected_move_count=move_count,
            analysis_before_bot=analysis_before_bot,
        )
    return snap


def _apply_staged_hint_locked(
    svc: GameApplicationService,
    target_stage: HintStage,
    staged_hint: StagedHint,
) -> GameSnapshot:
    prev_stage = svc._coaching.hint_stage
    svc._coaching.hint_stage = target_stage
    svc._coaching.staged_hint = staged_hint
    if prev_stage is HintStage.OFF and target_stage is not HintStage.OFF:
        svc._coaching.stats = svc._coaching.stats.with_increment(hint=1)

    payload = build_hint_payload(
        staged_hint=staged_hint, move_number=svc._game.position.move_number
    )
    # 段階ヒント切替は盤面オーバーレイとヒントチップ表示で完結させ、
    # 切替のたびにキャラクターが自動発話してしつこくならないよう MCP 待機イベントは積まない。
    svc._coaching.discard_pending_events(CoachingEventType.HINT_REQUESTED)
    svc._revision += 1
    snap = svc._build_snapshot_locked()
    svc._enqueue_locked(
        [
            GameEvent(
                GameEventKind.HINT_UPDATED,
                snap,
                coaching_event_type=CoachingEventType.HINT_REQUESTED,
                coaching_payload=payload,
            )
        ]
    )
    svc._turn_cond.notify_all()
    return snap


def set_hint_stage(svc: GameApplicationService, stage: HintStage | str | int) -> GameSnapshot:
    """指定段階のヒントを表示・更新する（同一局面では MultiPV 解析をキャッシュ再利用）."""
    target_stage = HintStage.from_raw(stage, default=HintStage.OFF)

    with svc._lock:
        _require_human_turn_locked(svc, "段階ヒント")
        if target_stage is HintStage.OFF:
            svc._coaching.hint_stage = HintStage.OFF
            svc._coaching.staged_hint = None
            svc._coaching.discard_pending_events(CoachingEventType.HINT_REQUESTED)
            svc._revision += 1
            snap = svc._build_snapshot_locked()
            svc._enqueue_locked([GameEvent(GameEventKind.HINT_UPDATED, snap)])
            svc._turn_cond.notify_all()
            need_analyze = False
        else:
            pos = svc._game.position
            move_count = len(svc._game.move_history)
            sfen = position_to_sfen(pos)
            game_id = svc._game_id
            generation = svc._coaching_generation
            cached = svc._coaching.get_cached_analysis(
                game_id=game_id, move_count=move_count, sfen=sfen
            )
            if cached is not None:
                classified = (
                    cached.classified
                    if cached.classified is not None
                    else svc._coaching_analyzer.classify_candidates(pos, cached.analysis)
                )
                if cached.classified is None:
                    svc._coaching.store_cached_analysis(
                        game_id=game_id,
                        move_count=move_count,
                        sfen=sfen,
                        analysis=cached.analysis,
                        classified=classified,
                    )
                staged = svc._coaching_analyzer.build_staged_hint(
                    pos, cached.analysis, target_stage, classified=classified
                )
                snap = _apply_staged_hint_locked(svc, target_stage, staged)
                need_analyze = False
            else:
                analyzer = svc._engine_analyzer
                coach_level = svc._coach_strength_level
                need_analyze = True

    if not need_analyze:
        svc._drain_events()
        return snap

    analysis = safe_analyze(analyzer, pos, strength_level=coach_level, multi_pv=3)
    with svc._lock:
        if not svc._is_generation_valid_locked(
            game_id=game_id, generation=generation, move_count=move_count
        ):
            return svc._build_snapshot_locked()
        if (
            svc._game.is_finished
            or svc._coaching.pending_blunder is not None
            or svc._game.current_participant is not Participant.HUMAN
            or position_to_sfen(svc._game.position) != sfen
        ):
            return svc._build_snapshot_locked()

        classified_new = (
            svc._coaching_analyzer.classify_candidates(pos, analysis) if analysis.available else ()
        )
        if analysis.available:
            svc._coaching.store_cached_analysis(
                game_id=game_id,
                move_count=move_count,
                sfen=sfen,
                analysis=analysis,
                classified=classified_new,
            )
        staged_new = svc._coaching_analyzer.build_staged_hint(
            pos,
            analysis,
            target_stage,
            classified=classified_new if analysis.available else None,
        )
        snap = _apply_staged_hint_locked(svc, target_stage, staged_new)

    svc._drain_events()
    return snap


def undo_last_human_turn(svc: GameApplicationService) -> GameSnapshot:
    """コーチングモード限定で人間の直前手番へ安全巻き戻しする (CN-COACH-007)."""
    with svc._lock:
        _, undone_count = svc._game.undo_to_last_human_turn()
        svc._coaching_generation += 1
        _clear_blunder_and_flags_locked(svc)
        svc._coaching.discard_pending_events(*STALE_UNDO_EVENT_TYPES)
        svc._coaching.analysis_cache = None

        svc._coaching.prune_highlights_after(len(svc._game.move_history))
        last_move = svc._game.last_move
        svc._coaching.last_bot_pv_usi = ()
        svc._coaching.last_bot_pv_ja = ()
        if last_move is not None and svc._game.current_participant is Participant.HUMAN:
            svc._coaching.last_bot_move_usi = last_move.to_usi()
            svc._coaching.last_bot_move_ja = format_move_ja(last_move, svc._game.position)
        else:
            svc._coaching.last_bot_move_usi = None
            svc._coaching.last_bot_move_ja = None

        svc._coaching.stats = svc._coaching.stats.with_increment(undo=1)
        sys_msg = _append_system_chat_locked(
            svc,
            text=f"待ったを実行しました（{undone_count}手戻し）",
            system_kind="undo",
        )
        snap = _emit_undo_events_locked(
            svc,
            undone_moves=undone_count,
            from_blunder_undo=False,
            system_message=sys_msg,
        )

    svc.cancel_engine_analysis()
    svc._drain_events()
    return snap


def execute_proxy_move(svc: GameApplicationService) -> GameSnapshot:
    """1手おまかせ: 推奨合法手を人間手番として適用し BOT 応手へ進める (CN-COACH-008)."""
    with svc._lock:
        _require_human_turn_locked(svc, "1手おまかせ")

        pos = svc._game.position
        sfen = position_to_sfen(pos)
        move_count = len(svc._game.move_history)
        game_id = svc._game_id
        generation = svc._coaching_generation
        cached = svc._coaching.get_cached_analysis(
            game_id=game_id, move_count=move_count, sfen=sfen
        )
        analyzer = svc._engine_analyzer
        coach_level = svc._coach_strength_level
        svc._coaching.analyzing_move = True

    try:
        analysis = (
            cached.analysis
            if cached is not None
            else safe_analyze(analyzer, pos, strength_level=coach_level, multi_pv=1)
        )
        chosen, used_fb, fb_err = select_legal_move_from_analysis(pos, analysis)
        if chosen is None:
            raise CoachingActionNotAllowedError(
                "現在局面に合法手が存在しないため 1手おまかせを実行できません。",
                code="no_legal_moves",
            )
        pv_usi, pv_ja = extract_verified_pv(pos, analysis, chosen)
    except Exception:
        with svc._lock:
            if svc._is_generation_valid_locked(
                game_id=game_id, generation=generation, move_count=move_count
            ):
                svc._coaching.analyzing_move = False
                svc._turn_cond.notify_all()
        raise

    bot_task: tuple[int, int, int] | None = None
    with svc._lock:
        if (
            not svc._is_generation_valid_locked(
                game_id=game_id, generation=generation, move_count=move_count
            )
            or svc._game.is_finished
            or svc._coaching.pending_blunder is not None
            or svc._game.current_participant is not Participant.HUMAN
        ):
            if svc._is_generation_valid_locked(
                game_id=game_id, generation=generation, move_count=move_count
            ):
                svc._coaching.analyzing_move = False
                svc._turn_cond.notify_all()
            raise CoachingActionNotAllowedError(
                "1手おまかせの算出中に対局状態が変化したため適用を中止しました。",
                code="state_changed_during_proxy_move",
            )

        svc._game.make_move(chosen, participant=Participant.HUMAN)
        move_ja = format_move_ja(chosen, svc._game.position)
        svc._coaching.analyzing_move = False
        svc._coaching.clear_turn_overlays()
        svc._coaching.discard_pending_events(*STALE_POSITION_EVENT_TYPES)
        svc._coaching.bot_error_message = fb_err if used_fb else None
        svc._coaching.stats = svc._coaching.stats.with_increment(proxy_move=1)

        sys_msg = _append_system_chat_locked(
            svc,
            text=f"1手おまかせを実行しました（{move_ja}）",
            system_kind="proxy_move",
            move_usi=chosen.to_usi(),
            move_ja=move_ja,
        )

        payload = build_proxy_move_payload(
            move_usi=chosen.to_usi(),
            move_ja=move_ja,
            pv_usi=pv_usi,
            pv_ja=pv_ja,
            move_number=svc._game.position.move_number,
            fallback_used=used_fb,
        )
        if svc._game.is_finished:
            svc._finalize_coaching_review_locked()
        else:
            svc._coaching.enqueue_event(CoachingEventType.PROXY_MOVE_DONE, payload)
            if not svc._shutdown:
                svc._coaching.bot_thinking = True
                bot_task = (svc._game_id, svc._coaching_generation, len(svc._game.move_history))

        svc._revision += 1
        snap = svc._build_snapshot_locked()
        ev_type = CoachingEventType.PROXY_MOVE_DONE
        events = [
            GameEvent(
                GameEventKind.MOVE_APPLIED,
                snap,
                move=chosen,
                coaching_event_type=ev_type,
                coaching_payload=payload,
            ),
            GameEvent(
                GameEventKind.CHAT_ADDED,
                snap,
                chat_message=sys_msg,
            ),
            GameEvent(
                GameEventKind.COACHING_UPDATED,
                snap,
                coaching_event_type=ev_type,
                coaching_payload=payload,
            ),
        ]
        should_save_history = False
        if snap.is_finished:
            should_save_history = svc._begin_history_save_locked(snap)
            events.append(GameEvent(GameEventKind.GAME_FINISHED, snap))
        svc._enqueue_locked(events)
        svc._turn_cond.notify_all()

    if should_save_history:
        svc._persist_finished_game_safe(snap, already_reserved=True)
    svc._drain_events()
    if bot_task is not None:
        svc._coordinator.spawn_bot_turn(
            expected_game_id=bot_task[0],
            expected_generation=bot_task[1],
            expected_move_count=bot_task[2],
            analysis_before_bot=None,
        )
    return snap


def ask_opponent_intent(svc: GameApplicationService, question: str | None = None) -> GameSnapshot:
    """直前 BOT 手の読み筋・事実データを添えてコーチへ質問イベントを発行する (CN-COACH-008).

    チャット履歴にも人間の質問メッセージとして記録しつつ、`CHAT_RECEIVED` との二重起床を
    避けるため既読インデックスを同期し、`INTENT_QUESTION` 1 回のみでコーチへ伝達する。
    """
    trimmed = question.strip() if question is not None else ""
    question_text = trimmed or _DEFAULT_INTENT_QUESTION_JA
    with svc._lock:
        _require_coaching_active_locked(svc, "相手の狙い質問")
        bot_move_usi = svc._coaching.last_bot_move_usi
        if bot_move_usi is None:
            raise CoachingActionNotAllowedError(
                "まだ相手の着手がないため、相手の狙いを質問できません。",
                code="no_bot_move_yet",
            )

        chat_index = len(svc._chat_messages)
        chat_msg = ChatMessage(
            sender=Participant.HUMAN,
            text=question_text,
            timestamp=datetime.now(UTC),
        )
        svc._chat_messages.append(chat_msg)
        svc._coaching.intent_chat_indices.add(chat_index)
        if svc._agent_seen_chat_index == chat_index:
            svc._agent_seen_chat_index = len(svc._chat_messages)

        payload = build_intent_question_payload(
            question=question_text,
            bot_move_usi=bot_move_usi,
            bot_move_ja=svc._coaching.last_bot_move_ja,
            bot_pv_usi=svc._coaching.last_bot_pv_usi,
            bot_pv_ja=svc._coaching.last_bot_pv_ja,
            move_number=svc._game.position.move_number,
            sfen=position_to_sfen(svc._game.position),
        )
        svc._coaching.enqueue_event(CoachingEventType.INTENT_QUESTION, payload)
        svc._revision += 1
        snap = svc._build_snapshot_locked()
        svc._enqueue_locked(
            [
                GameEvent(
                    GameEventKind.CHAT_ADDED,
                    snap,
                    chat_message=chat_msg,
                ),
                GameEvent(
                    GameEventKind.COACHING_UPDATED,
                    snap,
                    coaching_event_type=CoachingEventType.INTENT_QUESTION,
                    coaching_payload=payload,
                ),
            ]
        )
        svc._turn_cond.notify_all()

    svc._drain_events()
    return snap
