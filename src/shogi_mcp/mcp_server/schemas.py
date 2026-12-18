"""MCP ツール入出力の構造化レスポンスシリアライザ."""

from __future__ import annotations

from typing import Any

from shogi_mcp.application import GameSnapshot, TurnWaitOutcome
from shogi_mcp.domain import CapturedPieces, ChatMessage, Participant, format_captured_ja


def serialize_captured(captured: CapturedPieces) -> dict[str, int]:
    """持ち駒を USI 駒種コード → 枚数の辞書へ変換する."""
    return {pt.value: count for pt, count in captured.to_dict().items()}


def serialize_chat_message(message: ChatMessage) -> dict[str, str]:
    """対話メッセージを構造化辞書へ変換する."""
    return {
        "sender": message.sender.value,
        "sender_ja": message.sender.display_ja,
        "text": message.text,
        "timestamp": message.timestamp.isoformat(),
    }


def serialize_game_state(
    snapshot: GameSnapshot,
    *,
    chat_limit: int = 20,
) -> dict[str, Any]:
    """現在局面・対局状態・直近対話メッセージを構造化辞書へ変換する (CN-MCP-002)."""
    pos = snapshot.position
    if snapshot.is_finished:
        status = "finished"
        status_ja = "終局"
    elif snapshot.current_participant is Participant.AGENT:
        status = "agent_turn"
        status_ja = "エージェントの手番"
    else:
        status = "human_turn"
        status_ja = "人間の手番"

    result_payload: dict[str, Any] | None = None
    if snapshot.result is not None:
        result_payload = {
            "winner": snapshot.result.winner.value if snapshot.result.winner is not None else None,
            "winner_ja": (
                snapshot.result.winner.display_ja
                if snapshot.result.winner is not None
                else "引き分け"
            ),
            "reason": snapshot.result.reason.value,
            "reason_ja": snapshot.result.reason.display_ja,
            "summary_ja": snapshot.result.summary_ja,
        }

    if chat_limit <= 0:
        recent_chat: list[dict[str, str]] = []
    else:
        recent_chat = [serialize_chat_message(m) for m in snapshot.chat_messages[-chat_limit:]]

    return {
        "game_id": snapshot.game_id,
        "revision": snapshot.revision,
        "status": status,
        "status_ja": status_ja,
        "turn": pos.turn.value,
        "turn_ja": pos.turn.display_ja,
        "human_turn": snapshot.human_turn.value,
        "agent_turn": snapshot.agent_turn.value,
        "current_participant": snapshot.current_participant.value,
        "is_agent_turn": (not snapshot.is_finished)
        and (snapshot.current_participant is Participant.AGENT),
        "move_number": pos.move_number,
        "last_move": snapshot.last_move.to_usi() if snapshot.last_move is not None else None,
        "sfen": snapshot.sfen,
        "board_text": snapshot.board_text,
        "captured": {
            "sente": serialize_captured(pos.sente_captured),
            "sente_ja": format_captured_ja(pos.sente_captured),
            "gote": serialize_captured(pos.gote_captured),
            "gote_ja": format_captured_ja(pos.gote_captured),
        },
        "result": result_payload,
        "recent_chat": recent_chat,
    }


def serialize_legal_moves(snapshot: GameSnapshot) -> dict[str, Any]:
    """現在局面の全合法手一覧を USI 形式で構造化返却する (CN-MCP-003)."""
    moves = [m.to_usi() for m in snapshot.legal_moves]
    return {
        "game_id": snapshot.game_id,
        "revision": snapshot.revision,
        "turn": snapshot.position.turn.value,
        "turn_ja": snapshot.position.turn.display_ja,
        "current_participant": snapshot.current_participant.value,
        "move_number": snapshot.position.move_number,
        "sfen": snapshot.sfen,
        "legal_moves": moves,
        "count": len(moves),
    }


def serialize_move_rejection(
    snapshot: GameSnapshot,
    *,
    error_code: str,
    reason: str,
    attempted_move: str | None = None,
) -> dict[str, Any]:
    """非合法手・手番違反・終局後着手のガイド付き拒否ペイロードを生成する (CN-MCP-007)."""
    legal = [m.to_usi() for m in snapshot.legal_moves]
    return {
        "accepted": False,
        "error_code": error_code,
        "reason": reason,
        "attempted_move": attempted_move,
        "legal_moves": legal,
        "legal_moves_count": len(legal),
        "game_state": serialize_game_state(snapshot),
    }


def serialize_wait_outcome(outcome: TurnWaitOutcome) -> dict[str, Any]:
    """エージェント手番待機結果を構造化辞書へ変換する (CN-MCP-005, CN-MCP-006, CN-MCP-008)."""
    legal = [m.to_usi() for m in outcome.snapshot.legal_moves]
    return {
        "status": outcome.status.value,
        "reason": outcome.reason,
        "game_state": serialize_game_state(outcome.snapshot),
        "legal_moves": legal,
        "legal_moves_count": len(legal),
        "recent_human_messages": [serialize_chat_message(m) for m in outcome.recent_human_messages],
    }
