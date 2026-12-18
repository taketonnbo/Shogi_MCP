"""純粋 Python 将棋ルール・盤面・合法手・終局判定・SFEN/USI 変換ドメイン層."""

from shogi_mcp.domain.board import Board, CapturedPieces, Position, RepetitionKey
from shogi_mcp.domain.errors import (
    GameAlreadyFinishedError,
    GameInProgressError,
    IllegalMoveError,
    InvalidSfenError,
    InvalidUsiError,
    NotYourTurnError,
    PieceConservationError,
    ShogiError,
)
from shogi_mcp.domain.move import Move
from shogi_mcp.domain.sfen import (
    STARTING_SFEN,
    create_initial_position,
    format_board_human,
    format_captured_ja,
    position_to_sfen,
    sfen_to_position,
)
from shogi_mcp.domain.types import (
    HAND_PIECE_ORDER,
    STANDARD_PIECE_COUNTS,
    ChatMessage,
    GameEndReason,
    GameResult,
    Participant,
    Piece,
    PieceType,
    Square,
    Turn,
)

__all__ = [
    "Board",
    "CapturedPieces",
    "ChatMessage",
    "GameAlreadyFinishedError",
    "GameEndReason",
    "GameInProgressError",
    "GameResult",
    "HAND_PIECE_ORDER",
    "IllegalMoveError",
    "InvalidSfenError",
    "InvalidUsiError",
    "Move",
    "NotYourTurnError",
    "Participant",
    "Piece",
    "PieceConservationError",
    "PieceType",
    "Position",
    "RepetitionKey",
    "STANDARD_PIECE_COUNTS",
    "STARTING_SFEN",
    "ShogiError",
    "Square",
    "Turn",
    "create_initial_position",
    "format_board_human",
    "format_captured_ja",
    "position_to_sfen",
    "sfen_to_position",
]
