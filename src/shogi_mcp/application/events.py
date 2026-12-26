"""アプリケーション層のイベント・スナップショット・手番待機結果型定義."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from shogi_mcp.application.coaching import (
    DEFAULT_SUPPORT_FREQUENCY,
    BlunderWarning,
    ChanceNotice,
    CoachingHighlightPoint,
    CoachingStats,
    HintStage,
    StagedHint,
    SupportFrequency,
)
from shogi_mcp.application.persona import AgentPersona, get_default_persona
from shogi_mcp.application.review_models import (
    MoveReviewItem,
    MoveReviewVerdict,
    ReviewCandidateSummary,
    ReviewQuestionKind,
)
from shogi_mcp.domain import (
    DEFAULT_GAME_MODE,
    ChatMessage,
    GameEndReason,
    GameMode,
    GameResult,
    Move,
    Participant,
    PersonaExpression,
    Position,
    ShogiError,
    Turn,
    apply_move,
    create_initial_position,
    format_move_ja,
    is_in_check,
)
from shogi_mcp.engine import DEFAULT_STRENGTH_LEVEL, StrengthLevel

DEFAULT_RECENT_MOVES_LIMIT = 6


class CoachingActionNotAllowedError(ShogiError):
    """現在の対局モード・状態では許可されないコーチング関連操作の例外.

    (CN-COACH-INV-001, CN-COACH-INV-003)
    """

    def __init__(
        self,
        message: str = "現在の対局状態ではこの操作を実行できません。",
        *,
        code: str = "coaching_action_not_allowed",
    ) -> None:
        super().__init__(message, code=code)


class GameEventKind(StrEnum):
    """対局アプリケーション層が配信するイベント種別."""

    GAME_STARTED = "game_started"
    MOVE_APPLIED = "move_applied"
    GAME_FINISHED = "game_finished"
    CHAT_ADDED = "chat_added"
    PERSONA_CHANGED = "persona_changed"
    STRENGTH_LEVEL_CHANGED = "strength_level_changed"
    COACHING_UPDATED = "coaching_updated"
    BLUNDER_DETECTED = "blunder_detected"
    HINT_UPDATED = "hint_updated"
    SUPPORT_FREQUENCY_CHANGED = "support_frequency_changed"
    MOVE_UNDONE = "move_undone"
    REVIEW_MODE_CHANGED = "review_mode_changed"
    REVIEW_QUESTION_ASKED = "review_question_asked"
    REVIEW_RESPONSE_RECEIVED = "review_response_received"
    SHUTDOWN = "shutdown"


class CoachingEventType(StrEnum):
    """コーチ専任 MCP エージェントへ配信する構造化イベント種別 (CN-COACH-003)."""

    BOT_MOVE_COMMENTARY = "bot_move_commentary"
    HINT_REQUESTED = "hint_requested"
    BLUNDER_WARNING = "blunder_warning"
    CHANCE_NOTICE = "chance_notice"
    INTENT_QUESTION = "intent_question"
    PROXY_MOVE_DONE = "proxy_move_done"
    MOVE_UNDONE = "move_undone"
    BOT_ERROR = "bot_error"


class TurnWaitStatus(StrEnum):
    """エージェント手番待機の終了ステータス (CN-MCP-005, CN-MCP-006, CN-MCP-008, CN-COACH-003)."""

    TURN_ARRIVED = "turn_arrived"
    CHAT_RECEIVED = "chat_received"
    COACHING_EVENT = "coaching_event"
    REVIEW_QUESTION = "review_question"
    GAME_FINISHED = "game_finished"
    GAME_RESTARTED = "game_restarted"
    SERVER_SHUTDOWN = "server_shutdown"
    CANCELLED = "cancelled"
    TIMEOUT = "timeout"


@dataclass(frozen=True)
class CoachingState:
    """コーチングモードの現在状態を表す不変スナップショット値オブジェクト."""

    hint_stage: HintStage = HintStage.OFF
    staged_hint: StagedHint | None = None
    pending_blunder: BlunderWarning | None = None
    chance_notice: ChanceNotice | None = None
    bot_thinking: bool = False
    analyzing_move: bool = False
    last_bot_move_usi: str | None = None
    last_bot_move_ja: str | None = None
    last_bot_pv_usi: tuple[str, ...] = ()
    last_bot_pv_ja: tuple[str, ...] = ()
    proactive_strategy_hint: StagedHint | None = None
    coaching_stats: CoachingStats = field(default_factory=CoachingStats)
    review_highlights: tuple[CoachingHighlightPoint, ...] = ()
    bot_error_message: str | None = None
    can_undo: bool = False

    @property
    def has_pending_blunder(self) -> bool:
        """「ちょっと待った！」保留中であれば True を返す."""
        return self.pending_blunder is not None

    def to_dict(self) -> dict[str, object]:
        """ネタバレ防止マスクを維持した JSON 互換辞書へ変換する (CN-COACH-INV-004/005)."""
        proactive_dict: dict[str, object] | None = None
        if (
            self.proactive_strategy_hint is not None
            and self.proactive_strategy_hint.stage is HintStage.STRATEGY
        ):
            proactive_dict = self.proactive_strategy_hint.to_dict()
        return {
            "hint_stage": self.hint_stage.code,
            "hint_stage_label_ja": self.hint_stage.label_ja,
            "hint_stage_dots": self.hint_stage.dots,
            "staged_hint": self.staged_hint.to_dict() if self.staged_hint is not None else None,
            "pending_blunder": (
                self.pending_blunder.to_dict() if self.pending_blunder is not None else None
            ),
            "chance_notice": (
                self.chance_notice.to_dict() if self.chance_notice is not None else None
            ),
            "bot_thinking": self.bot_thinking,
            "analyzing_move": self.analyzing_move,
            "last_bot_move_usi": self.last_bot_move_usi,
            "last_bot_move_ja": self.last_bot_move_ja,
            "last_bot_pv_usi": list(self.last_bot_pv_usi),
            "last_bot_pv_ja": list(self.last_bot_pv_ja),
            "proactive_strategy_hint": proactive_dict,
            "coaching_stats": self.coaching_stats.to_dict(),
            "review_highlights": [h.to_dict() for h in self.review_highlights],
            "bot_error_message": self.bot_error_message,
            "can_undo": self.can_undo,
        }


REVIEW_FACT_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "request_id",
        "move_index",
        "turn",
        "turn_ja",
        "verdict",
        "verdict_ja",
        "sfen",
        "question_text",
        "question_kind",
        "question_label_ja",
        "played_move_usi",
        "played_move_ja",
        "recommended_move_usi",
        "recommended_move_ja",
        "score_before_cp",
        "score_after_cp",
        "score_drop_cp",
        "is_mated_after",
        "mate_in_plies",
        "missed_winning_mate",
        "actual_pv",
        "actual_pv_ja",
        "recommended_pv",
        "recommended_pv_ja",
        "other_candidates",
        "summary_ja",
        "analysis_available",
        "offline_response_ja",
    }
)


@dataclass(frozen=True)
class ReviewQuestion:
    """振り返り画面から MCP エージェントへ送る検証済み事実ベースの質問イベント値オブジェクト.

    `CN-COACH-011`, `CN-COACH-INV-008` に従い、固定の原因ラベル等の推測項目は一切保持しない。
    """

    move_index: int
    sfen: str
    played_move_usi: str
    played_move_ja: str
    question_text: str
    request_id: str = ""
    turn: Turn | None = None
    verdict: MoveReviewVerdict | None = None
    question_kind: ReviewQuestionKind | None = None
    recommended_move_usi: str | None = None
    recommended_move_ja: str | None = None
    score_before_cp: int | None = None
    score_after_cp: int | None = None
    score_drop_cp: int = 0
    is_mated_after: bool = False
    mate_in_plies: int | None = None
    missed_winning_mate: bool = False
    actual_pv: tuple[str, ...] = ()
    actual_pv_ja: tuple[str, ...] = ()
    recommended_pv: tuple[str, ...] = ()
    recommended_pv_ja: tuple[str, ...] = ()
    other_candidates: tuple[ReviewCandidateSummary, ...] = ()
    summary_ja: str = ""
    analysis_available: bool = True
    offline_response_ja: str | None = None

    def __post_init__(self) -> None:
        if self.move_index < 1:
            raise ValueError(f"move_index は 1 以上である必要があります: {self.move_index}")
        if not self.sfen.strip():
            raise ValueError("sfen は空にできません。")
        if not self.played_move_usi.strip():
            raise ValueError("played_move_usi は空にできません。")
        if not self.question_text.strip():
            raise ValueError("question_text は空にできません。")
        if self.score_drop_cp < 0:
            raise ValueError(f"score_drop_cp は 0 以上である必要があります: {self.score_drop_cp}")

    @classmethod
    def from_review_item(
        cls,
        item: MoveReviewItem,
        *,
        sfen: str,
        question_text: str | None = None,
        question_kind: ReviewQuestionKind | None = None,
        request_id: str = "",
    ) -> ReviewQuestion:
        """`MoveReviewItem.to_mcp_fact_payload()` を経由して `ReviewQuestion` を構築する."""
        fact = item.to_mcp_fact_payload(question_kind=question_kind)
        resolved_question = (question_text or "").strip()
        if not resolved_question:
            label = fact.get("question_label_ja")
            resolved_question = (
                str(label)
                if isinstance(label, str) and label.strip()
                else "この局面について教えてください。"
            )
        offline_raw = fact.get("offline_response_ja")
        offline_text = str(offline_raw) if isinstance(offline_raw, str) else None
        return cls(
            request_id=request_id,
            move_index=item.move_index,
            sfen=sfen.strip(),
            played_move_usi=item.played_move_usi,
            played_move_ja=item.played_move_ja,
            question_text=resolved_question,
            turn=item.turn,
            verdict=item.verdict,
            question_kind=question_kind,
            recommended_move_usi=item.recommended_move_usi,
            recommended_move_ja=item.recommended_move_ja,
            score_before_cp=item.score_before_cp,
            score_after_cp=item.score_after_cp,
            score_drop_cp=item.score_drop_cp,
            is_mated_after=item.is_mated_after,
            mate_in_plies=item.mate_in_plies,
            missed_winning_mate=item.missed_winning_mate,
            actual_pv=item.actual_pv,
            actual_pv_ja=item.actual_pv_ja,
            recommended_pv=item.recommended_pv,
            recommended_pv_ja=item.recommended_pv_ja,
            other_candidates=item.other_candidates,
            summary_ja=item.summary_ja,
            analysis_available=item.analysis_available,
            offline_response_ja=offline_text,
        )

    def to_fact_payload(self) -> dict[str, object]:
        """ホワイトリスト準拠の検証済み事実ペイロード辞書を生成する (`CN-COACH-INV-008`)."""
        payload: dict[str, object] = {
            "request_id": self.request_id,
            "move_index": self.move_index,
            "turn": self.turn.value if self.turn is not None else None,
            "turn_ja": self.turn.display_ja if self.turn is not None else None,
            "verdict": self.verdict.value if self.verdict is not None else None,
            "verdict_ja": self.verdict.display_ja if self.verdict is not None else None,
            "sfen": self.sfen,
            "question_text": self.question_text,
            "played_move_usi": self.played_move_usi,
            "played_move_ja": self.played_move_ja,
            "recommended_move_usi": self.recommended_move_usi,
            "recommended_move_ja": self.recommended_move_ja,
            "score_before_cp": self.score_before_cp,
            "score_after_cp": self.score_after_cp,
            "score_drop_cp": self.score_drop_cp,
            "is_mated_after": self.is_mated_after,
            "mate_in_plies": self.mate_in_plies,
            "missed_winning_mate": self.missed_winning_mate,
            "actual_pv": list(self.actual_pv),
            "actual_pv_ja": list(self.actual_pv_ja),
            "recommended_pv": list(self.recommended_pv),
            "recommended_pv_ja": list(self.recommended_pv_ja),
            "other_candidates": [c.to_dict() for c in self.other_candidates],
            "summary_ja": self.summary_ja,
            "analysis_available": self.analysis_available,
        }
        if self.question_kind is not None:
            payload["question_kind"] = self.question_kind.value
            payload["question_label_ja"] = self.question_kind.label_ja
        if self.offline_response_ja is not None:
            payload["offline_response_ja"] = self.offline_response_ja
        return {k: v for k, v in payload.items() if k in REVIEW_FACT_ALLOWED_KEYS}


@dataclass(frozen=True)
class ReviewResponse:
    """振り返り質問に対して AI エージェントから返却された回答値オブジェクト.

    通常対局・コーチングの `ChatMessage` 履歴とは分離して GUI へ配信する。
    """

    request_id: str
    text: str
    timestamp: datetime
    expression: PersonaExpression | None = None
    move_index: int | None = None


@dataclass(frozen=True)
class GameSnapshot:
    """スレッド間で安全に共有できる不変の対局スナップショット."""

    game_id: int
    revision: int
    position: Position
    sfen: str
    board_text: str
    human_turn: Turn
    agent_turn: Turn
    current_participant: Participant
    last_move: Move | None
    move_history: tuple[Move, ...]
    legal_moves: tuple[Move, ...]
    result: GameResult | None
    chat_messages: tuple[ChatMessage, ...]
    agent_persona: AgentPersona = field(default_factory=get_default_persona)
    strength_level: StrengthLevel = DEFAULT_STRENGTH_LEVEL
    game_mode: GameMode = DEFAULT_GAME_MODE
    support_frequency: SupportFrequency = DEFAULT_SUPPORT_FREQUENCY
    coaching_state: CoachingState | None = None
    is_review_mode: bool = False
    review_advisor_persona: AgentPersona | None = None

    @property
    def effective_persona(self) -> AgentPersona:
        """振り返りモード中は専用アドバイザー設定、それ以外は対局ペルソナを返す."""
        if self.is_review_mode and self.review_advisor_persona is not None:
            return self.review_advisor_persona
        return self.agent_persona

    @property
    def is_finished(self) -> bool:
        """終局済みであれば True を返す."""
        return self.result is not None

    @property
    def is_in_progress(self) -> bool:
        """1 手以上進んでおり未終局の対局途中であれば True を返す."""
        return (not self.is_finished) and len(self.move_history) > 0

    @property
    def is_coaching_mode(self) -> bool:
        """コーチングモードであれば True を返す."""
        return self.game_mode is GameMode.COACHING


@dataclass(frozen=True)
class GameEvent:
    """状態変化通知イベント（GUI シグナル・MCP 通知の入力元）."""

    kind: GameEventKind
    snapshot: GameSnapshot
    move: Move | None = None
    chat_message: ChatMessage | None = None
    coaching_event_type: CoachingEventType | None = None
    coaching_payload: dict[str, object] | None = None
    review_question: ReviewQuestion | None = None
    review_response: ReviewResponse | None = None


@dataclass(frozen=True)
class TurnWaitOutcome:
    """エージェント手番待機 (`wait_for_agent_turn`) の結果."""

    status: TurnWaitStatus
    snapshot: GameSnapshot
    reason: str
    recent_human_messages: tuple[ChatMessage, ...] = ()
    coaching_event_type: CoachingEventType | None = None
    coaching_payload: dict[str, object] | None = None
    review_question: ReviewQuestion | None = None


@dataclass(frozen=True)
class MatchSummary:
    """終局スナップショットから算出する読み取り専用の対局サマリー."""

    human_turn: Turn
    agent_turn: Turn
    winner_participant: Participant | None
    winner_turn: Turn | None
    end_reason: GameEndReason
    summary_ja: str
    move_count: int
    recent_moves_usi: tuple[str, ...]
    recent_moves_ja: tuple[str, ...]
    check_count: int
    had_check: bool
    game_mode: GameMode = DEFAULT_GAME_MODE
    coaching_stats: CoachingStats | None = None
    review_highlights: tuple[CoachingHighlightPoint, ...] = ()

    def to_dict(self) -> dict[str, object]:
        """MCP 応答等で利用できる JSON 互換辞書へ変換する."""
        payload: dict[str, object] = {
            "human_turn": self.human_turn.value,
            "agent_turn": self.agent_turn.value,
            "winner_participant": (
                self.winner_participant.value if self.winner_participant is not None else None
            ),
            "winner_turn": self.winner_turn.value if self.winner_turn is not None else None,
            "end_reason": self.end_reason.value,
            "end_reason_ja": self.end_reason.display_ja,
            "summary_ja": self.summary_ja,
            "move_count": self.move_count,
            "recent_moves_usi": list(self.recent_moves_usi),
            "recent_moves_ja": list(self.recent_moves_ja),
            "check_count": self.check_count,
            "had_check": self.had_check,
            "game_mode": self.game_mode.value,
        }
        if self.coaching_stats is not None:
            payload["coaching_stats"] = self.coaching_stats.to_dict()
            payload["review_highlights"] = [h.to_dict() for h in self.review_highlights]
        return payload


def build_match_summary(
    snapshot: GameSnapshot,
    *,
    recent_moves_limit: int = DEFAULT_RECENT_MOVES_LIMIT,
) -> MatchSummary | None:
    """終局スナップショットから軽量な `MatchSummary` を非破壊で生成する.

    未終局スナップショット (`snapshot.result is None`) では `None` を返す。
    """
    result = snapshot.result
    if result is None:
        return None

    limit = max(0, recent_moves_limit)
    position = create_initial_position()
    moves_ja: list[str] = []
    check_count = 0

    for move in snapshot.move_history:
        mover_turn = position.turn
        position = apply_move(position, move)
        moves_ja.append(format_move_ja(move, position))
        if is_in_check(position.board, mover_turn.opponent):
            check_count += 1

    if limit == 0:
        recent_usi: tuple[str, ...] = ()
        recent_ja: tuple[str, ...] = ()
    else:
        recent_usi = tuple(m.to_usi() for m in snapshot.move_history[-limit:])
        recent_ja = tuple(moves_ja[-limit:])

    if result.winner is None:
        winner_participant: Participant | None = None
    elif result.winner is snapshot.human_turn:
        winner_participant = Participant.HUMAN
    else:
        winner_participant = Participant.AGENT

    coaching_stats: CoachingStats | None = None
    review_highlights: tuple[CoachingHighlightPoint, ...] = ()
    if snapshot.game_mode is GameMode.COACHING and snapshot.coaching_state is not None:
        coaching_stats = snapshot.coaching_state.coaching_stats
        review_highlights = snapshot.coaching_state.review_highlights

    return MatchSummary(
        human_turn=snapshot.human_turn,
        agent_turn=snapshot.agent_turn,
        winner_participant=winner_participant,
        winner_turn=result.winner,
        end_reason=result.reason,
        summary_ja=result.summary_ja,
        move_count=len(snapshot.move_history),
        recent_moves_usi=recent_usi,
        recent_moves_ja=recent_ja,
        check_count=check_count,
        had_check=check_count > 0,
        game_mode=snapshot.game_mode,
        coaching_stats=coaching_stats,
        review_highlights=review_highlights,
    )
