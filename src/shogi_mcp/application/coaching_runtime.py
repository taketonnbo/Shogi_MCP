"""コーチングモード実行時の状態コンテナ・合法手フォールバック・イベントペイロード補助.

`GameApplicationService` のロック保護下で保持するランタイム状態と、
検証済み事実データのペイロード構築・BOT 自動解説判定などの純粋関数を提供する。
`PySide6` や `mcp` には一切依存しない。
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from shogi_mcp.application.coaching import (
    DEFAULT_SHORT_PV_LENGTH,
    BlunderWarning,
    BotCommentaryMode,
    ChanceNotice,
    CoachingHighlightPoint,
    CoachingStats,
    HintCandidate,
    HintStage,
    StagedHint,
    SupportFrequency,
)
from shogi_mcp.application.events import CoachingEventType, CoachingState
from shogi_mcp.domain import (
    InvalidUsiError,
    Move,
    PieceType,
    Position,
    ShogiError,
    apply_move,
    format_move_ja,
    generate_legal_moves,
)
from shogi_mcp.engine import EngineAnalysisResult

_MATE_SCORE_EQUIV_CP = 30000
_KEY_MOMENT_SWING_CP = 150
_CRITICAL_SWING_CP = 300
_MAJOR_PIECE_TYPES: frozenset[PieceType] = frozenset({PieceType.ROOK, PieceType.BISHOP})
MAX_PENDING_COACHING_EVENTS = 32

STALE_POSITION_EVENT_TYPES: tuple[CoachingEventType, ...] = (
    CoachingEventType.BLUNDER_WARNING,
    CoachingEventType.HINT_REQUESTED,
    CoachingEventType.CHANCE_NOTICE,
    CoachingEventType.BOT_MOVE_COMMENTARY,
)

STALE_UNDO_EVENT_TYPES: tuple[CoachingEventType, ...] = (
    CoachingEventType.BLUNDER_WARNING,
    CoachingEventType.HINT_REQUESTED,
    CoachingEventType.CHANCE_NOTICE,
    CoachingEventType.BOT_MOVE_COMMENTARY,
    CoachingEventType.INTENT_QUESTION,
    CoachingEventType.PROXY_MOVE_DONE,
)


@dataclass(frozen=True)
class PositionAnalysisCache:
    """同一局面の段階ヒント・悪手判定向け MultiPV 解析キャッシュ."""

    game_id: int
    move_count: int
    sfen: str
    analysis: EngineAnalysisResult
    classified: tuple[HintCandidate, ...] | None = None


@dataclass
class CoachingRuntimeState:
    """`GameApplicationService` がロック内で管理するコーチング実行時状態."""

    hint_stage: HintStage = HintStage.OFF
    staged_hint: StagedHint | None = None
    pending_blunder: BlunderWarning | None = None
    pending_blunder_analysis_after: EngineAnalysisResult | None = None
    chance_notice: ChanceNotice | None = None
    bot_thinking: bool = False
    analyzing_move: bool = False
    last_bot_move_usi: str | None = None
    last_bot_move_ja: str | None = None
    last_bot_pv_usi: tuple[str, ...] = ()
    last_bot_pv_ja: tuple[str, ...] = ()
    proactive_strategy_hint: StagedHint | None = None
    stats: CoachingStats = field(default_factory=CoachingStats)
    highlight_candidates: list[CoachingHighlightPoint] = field(default_factory=list)
    review_highlights: tuple[CoachingHighlightPoint, ...] = ()
    bot_error_message: str | None = None
    analysis_cache: PositionAnalysisCache | None = None
    pending_events: deque[tuple[CoachingEventType, dict[str, object]]] = field(
        default_factory=lambda: deque(maxlen=MAX_PENDING_COACHING_EVENTS)
    )
    intent_chat_indices: set[int] = field(default_factory=set)

    def reset(self) -> None:
        """新規対局開始時にすべてのコーチング実行状態を初期化する."""
        fresh = CoachingRuntimeState()
        self.__dict__.update(fresh.__dict__)

    def clear_turn_overlays(self) -> None:
        """手番遷移・巻き戻し時に現在局面限定のヒントや一時表示をクリアする."""
        self.hint_stage = HintStage.OFF
        self.staged_hint = None
        self.proactive_strategy_hint = None
        self.chance_notice = None

    def get_cached_analysis(
        self,
        *,
        game_id: int,
        move_count: int,
        sfen: str,
    ) -> PositionAnalysisCache | None:
        """指定局面と完全一致する有効キャッシュがあれば返す."""
        cache = self.analysis_cache
        if cache is None:
            return None
        if cache.game_id == game_id and cache.move_count == move_count and cache.sfen == sfen:
            return cache
        return None

    def store_cached_analysis(
        self,
        *,
        game_id: int,
        move_count: int,
        sfen: str,
        analysis: EngineAnalysisResult,
        classified: tuple[HintCandidate, ...] | None = None,
    ) -> None:
        """有効な局面解析結果をキャッシュへ保存する."""
        if not analysis.available:
            return
        self.analysis_cache = PositionAnalysisCache(
            game_id=game_id,
            move_count=move_count,
            sfen=sfen,
            analysis=analysis,
            classified=classified,
        )

    def prune_highlights_after(self, move_count: int) -> None:
        """巻き戻し後に存在しなくなった未来手数のハイライト候補を除外する."""
        self.highlight_candidates = [
            pt for pt in self.highlight_candidates if pt.move_index <= move_count
        ]

    def enqueue_event(self, event_type: CoachingEventType, payload: dict[str, object]) -> None:
        """コーチ専任エージェント向けの未配信イベントを FIFO キューへ追加する."""
        self.pending_events.append((event_type, dict(payload)))

    def discard_pending_events(self, *event_types: CoachingEventType) -> int:
        """指定種別の未配信イベントを FIFO 順序を保ったまま破棄し、除去件数を返す."""
        if not event_types or not self.pending_events:
            return 0
        targets = frozenset(event_types)
        before_len = len(self.pending_events)
        kept = [item for item in self.pending_events if item[0] not in targets]
        removed = before_len - len(kept)
        if removed > 0:
            self.pending_events = deque(kept, maxlen=MAX_PENDING_COACHING_EVENTS)
        return removed

    def to_snapshot_state(self, *, can_undo: bool) -> CoachingState:
        """不変の `CoachingState` スナップショットを生成する."""
        return CoachingState(
            hint_stage=self.hint_stage,
            staged_hint=self.staged_hint,
            pending_blunder=self.pending_blunder,
            chance_notice=self.chance_notice,
            bot_thinking=self.bot_thinking,
            analyzing_move=self.analyzing_move,
            last_bot_move_usi=self.last_bot_move_usi,
            last_bot_move_ja=self.last_bot_move_ja,
            last_bot_pv_usi=self.last_bot_pv_usi,
            last_bot_pv_ja=self.last_bot_pv_ja,
            proactive_strategy_hint=self.proactive_strategy_hint,
            coaching_stats=self.stats,
            review_highlights=self.review_highlights,
            bot_error_message=self.bot_error_message,
            can_undo=can_undo,
        )


def select_legal_move_from_analysis(
    position: Position,
    analysis: EngineAnalysisResult,
) -> tuple[Move | None, bool, str | None]:
    """解析結果から最善合法手を抽出し、異常時は安全フォールバック合法手を返す."""
    legal_moves = generate_legal_moves(position)
    if not legal_moves:
        return None, False, None

    legal_map: dict[str, Move] = {m.to_usi(): m for m in legal_moves}
    if analysis.available:
        tokens: list[str] = []
        if analysis.best_move:
            tokens.append(analysis.best_move)
        for cand in analysis.candidates:
            if cand.move_usi and cand.move_usi not in tokens:
                tokens.append(cand.move_usi)
        for token in tokens:
            matched = legal_map.get(token)
            if matched is not None:
                return matched, False, None
        reason = (
            "内蔵将棋エンジンから有効な合法手を取得できなかったため、安全な代替手を選択しました。"
        )
        return legal_moves[0], True, reason

    detail = analysis.error_message or analysis.error_code or "エンジン応答なし"
    reason = f"内蔵将棋エンジンの解析に失敗したため、安全な代替手を選択しました（{detail}）。"
    return legal_moves[0], True, reason


def extract_verified_pv(
    position: Position,
    analysis: EngineAnalysisResult,
    chosen_move: Move,
    *,
    max_plies: int = DEFAULT_SHORT_PV_LENGTH,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """採用手に整合する読み筋を現在局面から順に合法検証し USI / 日本語タプルを返す."""
    chosen_usi = chosen_move.to_usi()
    raw_pv: tuple[str, ...] = (chosen_usi,)
    if analysis.available:
        for cand in analysis.candidates:
            if cand.move_usi == chosen_usi and cand.pv:
                raw_pv = cand.pv[: max(1, max_plies)]
                break

    cur = position
    valid_usi: list[str] = []
    valid_ja: list[str] = []
    for token in raw_pv[: max(1, max_plies)]:
        try:
            move = Move.from_usi(token)
            nxt = apply_move(cur, move)
        except (InvalidUsiError, ShogiError, ValueError):
            break
        valid_usi.append(move.to_usi())
        valid_ja.append(format_move_ja(move, nxt))
        cur = nxt

    if not valid_usi:
        nxt = apply_move(position, chosen_move)
        return (chosen_usi,), (format_move_ja(chosen_move, nxt),)
    return tuple(valid_usi), tuple(valid_ja)


def _effective_cp(
    score_cp: int | None,
    mate_plies: int | None,
    *,
    invert: bool = False,
) -> int | None:
    sign = -1 if invert else 1
    if mate_plies is not None:
        if mate_plies > 0:
            return sign * (_MATE_SCORE_EQUIV_CP - min(mate_plies, 1000))
        if mate_plies < 0:
            return -sign * (_MATE_SCORE_EQUIV_CP - min(abs(mate_plies), 1000))
    return sign * score_cp if score_cp is not None else None


def compute_score_delta_human_cp(
    analysis_before_bot: EngineAnalysisResult | None,
    analysis_after_bot: EngineAnalysisResult | None,
) -> int:
    """BOT 着手前（BOT 視点）と着手後（人間視点）から人間視点の評価値変化量 (cp) を算出する."""
    if (
        analysis_before_bot is None
        or analysis_after_bot is None
        or not analysis_before_bot.available
        or not analysis_after_bot.available
        or not analysis_before_bot.candidates
        or not analysis_after_bot.candidates
    ):
        return 0
    b0 = analysis_before_bot.candidates[0]
    a0 = analysis_after_bot.candidates[0]
    before_h = _effective_cp(b0.score_cp, b0.mate_plies, invert=True)
    after_h = _effective_cp(a0.score_cp, a0.mate_plies, invert=False)
    return (after_h - before_h) if (before_h is not None and after_h is not None) else 0


def is_major_piece_capture(position_before: Position, move: Move) -> bool:
    """指定手が大駒（飛・角）を取る手であれば True を返す."""
    captured = position_before.board.get(move.to_square)
    return captured is not None and captured.piece_type in _MAJOR_PIECE_TYPES


def should_emit_bot_commentary(
    mode: BotCommentaryMode,
    *,
    move_count: int,
    is_check: bool,
    is_capture: bool,
    is_major_capture: bool,
    is_promotion: bool,
    score_swing_cp: int,
) -> bool:
    """サポート頻度の解説ポリシーに従い BOT 着手の自動解説イベントを発行するか判定する."""
    if mode is BotCommentaryMode.EVERY_MOVE:
        return True
    if mode is BotCommentaryMode.KEY_MOMENTS:
        return (
            is_check
            or is_capture
            or is_promotion
            or abs(score_swing_cp) >= _KEY_MOMENT_SWING_CP
            or move_count <= 2
        )
    return is_check or is_major_capture or abs(score_swing_cp) >= _CRITICAL_SWING_CP


def _strategy_only_dict(hint: StagedHint | None) -> dict[str, object] | None:
    if hint is not None and hint.stage is HintStage.STRATEGY:
        return hint.to_dict()
    return None


def build_blunder_payload(
    *,
    blunder: BlunderWarning,
    move_number: int,
    support_frequency: SupportFrequency,
) -> dict[str, object]:
    """「ちょっと待った！」通知用の検証済み事実ペイロードを生成する (CN-COACH-INV-005)."""
    return {
        "event_type": CoachingEventType.BLUNDER_WARNING.value,
        "move_number": move_number,
        "support_frequency": support_frequency.value,
        "blunder": blunder.to_dict(),
    }


def build_bot_commentary_payload(
    *,
    bot_move_usi: str,
    bot_move_ja: str,
    bot_pv_usi: tuple[str, ...],
    bot_pv_ja: tuple[str, ...],
    move_number: int,
    support_frequency: SupportFrequency,
    commentary_mode: BotCommentaryMode,
    is_check: bool,
    is_capture: bool,
    score_delta_human_cp: int,
    proactive_strategy_hint: StagedHint | None,
) -> dict[str, object]:
    """BOT 着手解説イベント用の事実ペイロードを生成する (CN-COACH-INV-004)."""
    return {
        "event_type": CoachingEventType.BOT_MOVE_COMMENTARY.value,
        "move_number": move_number,
        "bot_move_usi": bot_move_usi,
        "bot_move_ja": bot_move_ja,
        "bot_pv_usi": list(bot_pv_usi),
        "bot_pv_ja": list(bot_pv_ja),
        "support_frequency": support_frequency.value,
        "commentary_mode": commentary_mode.value,
        "is_check": is_check,
        "is_capture": is_capture,
        "score_delta_human_cp": score_delta_human_cp,
        "proactive_strategy_hint": _strategy_only_dict(proactive_strategy_hint),
    }


def build_chance_payload(
    *,
    chance: ChanceNotice,
    bot_move_usi: str,
    bot_move_ja: str,
    bot_pv_usi: tuple[str, ...],
    bot_pv_ja: tuple[str, ...],
    move_number: int,
    support_frequency: SupportFrequency,
    proactive_strategy_hint: StagedHint | None,
) -> dict[str, object]:
    """「チャンス到来！」通知用の事実ペイロードを生成する (CN-COACH-INV-004)."""
    return {
        "event_type": CoachingEventType.CHANCE_NOTICE.value,
        "move_number": move_number,
        "bot_move_usi": bot_move_usi,
        "bot_move_ja": bot_move_ja,
        "bot_pv_usi": list(bot_pv_usi),
        "bot_pv_ja": list(bot_pv_ja),
        "support_frequency": support_frequency.value,
        "chance_notice": chance.to_dict(),
        "proactive_strategy_hint": _strategy_only_dict(proactive_strategy_hint),
    }


def build_hint_payload(*, staged_hint: StagedHint, move_number: int) -> dict[str, object]:
    """段階ヒント要求イベント用のマスク済みペイロードを生成する (CN-COACH-INV-004)."""
    return {
        "event_type": CoachingEventType.HINT_REQUESTED.value,
        "move_number": move_number,
        "hint": staged_hint.to_dict(),
    }


def build_intent_question_payload(
    *,
    question: str,
    bot_move_usi: str,
    bot_move_ja: str | None,
    bot_pv_usi: tuple[str, ...],
    bot_pv_ja: tuple[str, ...],
    move_number: int,
    sfen: str,
) -> dict[str, object]:
    """「相手の狙いは？」質問イベント用の事実ペイロードを生成する (CN-COACH-008)."""
    return {
        "event_type": CoachingEventType.INTENT_QUESTION.value,
        "question": question,
        "move_number": move_number,
        "bot_move_usi": bot_move_usi,
        "bot_move_ja": bot_move_ja,
        "bot_pv_usi": list(bot_pv_usi),
        "bot_pv_ja": list(bot_pv_ja),
        "sfen": sfen,
    }


def build_proxy_move_payload(
    *,
    move_usi: str,
    move_ja: str,
    pv_usi: tuple[str, ...],
    pv_ja: tuple[str, ...],
    move_number: int,
    fallback_used: bool,
) -> dict[str, object]:
    """「1手おまかせ」完了イベント用の事実ペイロードを生成する (CN-COACH-008)."""
    return {
        "event_type": CoachingEventType.PROXY_MOVE_DONE.value,
        "move_number": move_number,
        "move_usi": move_usi,
        "move_ja": move_ja,
        "pv_usi": list(pv_usi),
        "pv_ja": list(pv_ja),
        "fallback_used": fallback_used,
    }


def build_move_undone_payload(
    *,
    undone_moves: int,
    move_number: int,
    from_blunder_undo: bool,
) -> dict[str, object]:
    """待った／やり直し完了イベント用の事実ペイロードを生成する."""
    return {
        "event_type": CoachingEventType.MOVE_UNDONE.value,
        "undone_moves": undone_moves,
        "move_number": move_number,
        "from_blunder_undo": from_blunder_undo,
    }


def build_bot_error_payload(*, error_message: str, move_number: int) -> dict[str, object]:
    """BOT エンジン異常フォールバック通知用の事実ペイロードを生成する (CN-ENG-006)."""
    return {
        "event_type": CoachingEventType.BOT_ERROR.value,
        "move_number": move_number,
        "error_message": error_message,
    }


_COACHING_WAIT_REASONS: dict[CoachingEventType, str] = {
    CoachingEventType.BLUNDER_WARNING: (
        "「ちょっと待った！」保留が発生しました。"
        "ペイロードの検証済み事実（評価値低下・相手最善応手・読み筋・被詰み有無）のみに基づき、"
        "固定の原因ラベルを断定せず危険性を優しく伝えてください。"
    ),
    CoachingEventType.HINT_REQUESTED: (
        "人間から段階ヒントが要求されました。"
        "開示段階のマスク範囲を厳守し、未開示の移動先・具体指し手・読み筋を絶対に"
        "ネタバレせずヒントを伝えてください。"
    ),
    CoachingEventType.CHANCE_NOTICE: (
        "「チャンス到来！」を検知しました。"
        "具体的な答えの指し手を先出しせず、好機が訪れていることを伝えて背中を押してください。"
    ),
    CoachingEventType.INTENT_QUESTION: (
        "人間から直前の BOT の手の狙いについて質問が届きました。"
        "ペイロードの直前手と読み筋の事実データをもとに分かりやすく回答してください。"
    ),
    CoachingEventType.PROXY_MOVE_DONE: (
        "「1手おまかせ」で推奨手を代理着手しました。"
        "選んだ手の狙いを 1〜2 文で分かりやすく伝えてください。"
    ),
    CoachingEventType.BOT_MOVE_COMMENTARY: (
        "将棋 BOT が着手しました。"
        "直前手・読み筋および方針先回り情報（存在時のみ、具体手はネタバレ禁止）をもとに"
        "簡潔に解説してください。"
    ),
    CoachingEventType.MOVE_UNDONE: (
        "人間が待った（やり直し）を実行して局面を巻き戻しました。"
        "次の手に向けて前向きな一言を添えてください。"
    ),
    CoachingEventType.BOT_ERROR: "将棋 BOT の解析中にフォールバックが発生しました。",
}

_COACHING_WAIT_TAIL = (
    "コーチングモードのため `make_move` / `resign` は呼ばず、"
    "`send_chat_message` で人間へ 1〜2 文の簡潔な助言・解説を送った直後に "
    "`wait_for_turn` を再呼び出しして待機を継続してください。"
)


def build_coaching_wait_reason(event_type: CoachingEventType) -> str:
    """`TurnWaitStatus.COACHING_EVENT` 返却時のコーチ向け行動ガイダンス文言を返す."""
    return _COACHING_WAIT_REASONS[event_type] + _COACHING_WAIT_TAIL
