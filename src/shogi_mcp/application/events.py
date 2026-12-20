"""アプリケーション層のイベント・スナップショット・手番待機結果型定義."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from shogi_mcp.application.persona import AgentPersona, get_default_persona
from shogi_mcp.domain import (
    ChatMessage,
    GameEndReason,
    GameResult,
    Move,
    Participant,
    Position,
    Turn,
    apply_move,
    create_initial_position,
    format_move_ja,
    is_in_check,
)
from shogi_mcp.engine import DEFAULT_STRENGTH_LEVEL, StrengthLevel

DEFAULT_RECENT_MOVES_LIMIT = 6


class GameEventKind(StrEnum):
    """対局アプリケーション層が配信するイベント種別."""

    GAME_STARTED = "game_started"
    MOVE_APPLIED = "move_applied"
    GAME_FINISHED = "game_finished"
    CHAT_ADDED = "chat_added"
    PERSONA_CHANGED = "persona_changed"
    STRENGTH_LEVEL_CHANGED = "strength_level_changed"
    SHUTDOWN = "shutdown"


class TurnWaitStatus(StrEnum):
    """エージェント手番待機の終了ステータス (CN-MCP-005, CN-MCP-006, CN-MCP-008)."""

    TURN_ARRIVED = "turn_arrived"
    CHAT_RECEIVED = "chat_received"
    GAME_FINISHED = "game_finished"
    GAME_RESTARTED = "game_restarted"
    SERVER_SHUTDOWN = "server_shutdown"
    CANCELLED = "cancelled"
    TIMEOUT = "timeout"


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

    @property
    def is_finished(self) -> bool:
        """終局済みであれば True を返す."""
        return self.result is not None

    @property
    def is_in_progress(self) -> bool:
        """1 手以上進んでおり未終局の対局途中であれば True を返す."""
        return (not self.is_finished) and len(self.move_history) > 0


@dataclass(frozen=True)
class GameEvent:
    """状態変化通知イベント（GUI シグナル・MCP 通知の入力元）."""

    kind: GameEventKind
    snapshot: GameSnapshot
    move: Move | None = None
    chat_message: ChatMessage | None = None


@dataclass(frozen=True)
class TurnWaitOutcome:
    """エージェント手番待機 (`wait_for_agent_turn`) の結果."""

    status: TurnWaitStatus
    snapshot: GameSnapshot
    reason: str
    recent_human_messages: tuple[ChatMessage, ...] = ()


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

    def to_dict(self) -> dict[str, object]:
        """MCP 応答等で利用できる JSON 互換辞書へ変換する."""
        return {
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
        }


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
    )
