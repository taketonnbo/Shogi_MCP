"""アプリケーション層のイベント・スナップショット・手番待機結果型定義."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from shogi_mcp.application.persona import AgentPersona, get_default_persona
from shogi_mcp.domain import (
    ChatMessage,
    GameResult,
    Move,
    Participant,
    Position,
    Turn,
)
from shogi_mcp.engine import DEFAULT_STRENGTH_LEVEL, StrengthLevel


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
