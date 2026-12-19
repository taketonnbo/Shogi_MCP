"""Shogi_MCP の公式 MCP サーバ定義とツール登録 (CN-MCP-001〜008, CN-MCP-INV-001〜004)."""

from __future__ import annotations

import asyncio
import math
import threading
from typing import Any

from mcp.server.mcpserver import MCPServer

from shogi_mcp import __version__
from shogi_mcp.application import GameApplicationService
from shogi_mcp.domain import Participant, ShogiError
from shogi_mcp.mcp_server.schemas import (
    serialize_chat_message,
    serialize_game_state,
    serialize_legal_moves,
    serialize_move_rejection,
    serialize_wait_outcome,
)

_SERVER_INSTRUCTIONS = (
    "Shogi_MCP は人間と対話しながら本将棋を対局するためのローカル MCP サーバです。"
    "自分の手番を待つには `wait_for_turn` を呼び出してください。"
    "`status == 'turn_arrived'` で手番が来たら、返却された `legal_moves` の中から USI 形式の"
    "合法手を選んで `make_move` で着手（任意で `comment` を添付）します。"
    "人間の手番中に人間からチャットが届いた場合は `status == 'chat_received'` と新規メッセージ"
    "（`recent_human_messages`）が返却されます。このときは人間の手番のままなので `make_move` は"
    "呼ばず、`send_chat_message` で返信したあと再び `wait_for_turn` を呼び出して待機に戻ります。"
    "対局中の会話のみ送りたい場合は `send_chat_message`、投了する場合は `resign` を使用します。"
)

_MAX_WAIT_TIMEOUT_SEC = 3600.0


def create_shogi_mcp_server(service: GameApplicationService) -> MCPServer:
    """`GameApplicationService` へ接続された `MCPServer` インスタンスを構築する.

    ルールを破る操作（盤面・持ち駒の直接改ざん、手番スキップ、強制勝利宣言、無断リセット）
    のツールは一切公開しない (CN-MCP-INV-001, CN-APP-INV-003)。
    """
    mcp = MCPServer(
        name="Shogi_MCP",
        title="Shogi MCP Server",
        description="人間と対話しながら本将棋を対局できるローカル MCP サーバ",
        instructions=_SERVER_INSTRUCTIONS,
        version=__version__,
    )

    @mcp.tool(
        name="get_game_state",
        description=(
            "現在の将棋盤面（人間可読テキストと SFEN）・双方の持ち駒・手番・手数・"
            "直前の指し手・対局ステータス・終局結果・直近の対話メッセージを取得します。"
        ),
    )
    def get_game_state(chat_limit: int = 20) -> dict[str, Any]:
        snapshot = service.get_snapshot()
        return serialize_game_state(snapshot, chat_limit=chat_limit)

    @mcp.tool(
        name="get_legal_moves",
        description="現在局面におけるすべての合法手を USI 形式の配列で過不足なく取得します。",
    )
    def get_legal_moves() -> dict[str, Any]:
        snapshot = service.get_snapshot()
        return serialize_legal_moves(snapshot)

    @mcp.tool(
        name="make_move",
        description=(
            "エージェントの手番で USI 形式の指し手（例: '7g7f', '8h2b+', 'P*5e'）を着手します。"
            "任意の対話コメントを添えられます。非合法手や手番違反時は局面を変更せず、"
            "拒否理由と現在局面の合法手一覧を返却します。"
        ),
    )
    def make_move(move_usi: str, comment: str = "") -> dict[str, Any]:
        try:
            snapshot = service.apply_move(
                Participant.AGENT,
                move_usi,
                comment=comment or None,
            )
            applied_usi = (
                snapshot.last_move.to_usi() if snapshot.last_move is not None else move_usi.strip()
            )
            return {
                "accepted": True,
                "applied_move": applied_usi,
                "game_state": serialize_game_state(snapshot),
            }
        except ShogiError as exc:
            snapshot = service.get_snapshot()
            return serialize_move_rejection(
                snapshot,
                error_code=exc.code,
                reason=exc.message,
                attempted_move=move_usi,
            )

    @mcp.tool(
        name="resign",
        description="エージェントが投了し、エージェントの負けとして終局を確定します。",
    )
    def resign(comment: str = "") -> dict[str, Any]:
        try:
            snapshot = service.resign(Participant.AGENT, comment=comment or None)
            return {
                "accepted": True,
                "game_state": serialize_game_state(snapshot),
            }
        except ShogiError as exc:
            snapshot = service.get_snapshot()
            return {
                "accepted": False,
                "error_code": exc.code,
                "reason": exc.message,
                "game_state": serialize_game_state(snapshot),
            }

    @mcp.tool(
        name="wait_for_turn",
        description=(
            "人間の着手またはエージェント先手での新規対局開始により、エージェントの手番が到来するまで"
            "非ブロッキング待機し、最新局面・合法手一覧・人間の直前コメントを自動返却します。"
            "人間の手番中に人間から新しい対話メッセージが届いた場合は `status == 'chat_received'` "
            "と新規メッセージ（`recent_human_messages`）を即時返却するため、`make_move` は呼ばずに"
            "`send_chat_message` で返信したあと再び `wait_for_turn` を呼び出して待機に戻ります。"
            "待機中に終局・新規対局開始・アプリ終了が発生した場合は終了理由とともに安全に解除されます。"
        ),
    )
    async def wait_for_turn(
        timeout_sec: float = 120.0,
        expected_game_id: int | None = None,
    ) -> dict[str, Any]:
        if (
            (not math.isfinite(timeout_sec))
            or timeout_sec < 0
            or timeout_sec > _MAX_WAIT_TIMEOUT_SEC
        ):
            snapshot = service.get_snapshot()
            return {
                "status": "invalid_parameter",
                "reason": (
                    f"timeout_sec は 0 以上 {_MAX_WAIT_TIMEOUT_SEC:g} 以下の"
                    f"有限数値で指定してください: {timeout_sec}"
                ),
                "game_state": serialize_game_state(snapshot),
                "legal_moves": [m.to_usi() for m in snapshot.legal_moves],
                "legal_moves_count": len(snapshot.legal_moves),
                "recent_human_messages": [],
            }

        cancel_event = threading.Event()
        try:
            outcome = await asyncio.to_thread(
                service.wait_for_agent_turn,
                timeout=timeout_sec,
                expected_game_id=expected_game_id,
                cancel_event=cancel_event,
            )
            return serialize_wait_outcome(outcome)
        except BaseException:
            cancel_event.set()
            raise

    @mcp.tool(
        name="send_chat_message",
        description=(
            "対局中いつでも人間へ対話メッセージを送信します。"
            "盤面・持ち駒・手番・手数・対局結果には一切影響しません。"
        ),
    )
    def send_chat_message(message: str) -> dict[str, Any]:
        try:
            chat_msg = service.send_chat(Participant.AGENT, message)
            return {
                "accepted": True,
                "message": serialize_chat_message(chat_msg),
            }
        except ValueError as exc:
            return {
                "accepted": False,
                "error_code": "invalid_message",
                "reason": str(exc),
            }

    @mcp.tool(
        name="get_chat_messages",
        description="人間とエージェントの対話履歴を時系列順で取得します。",
    )
    def get_chat_messages(limit: int = 20) -> dict[str, Any]:
        messages = service.get_chat_messages(limit=limit)
        return {
            "messages": [serialize_chat_message(m) for m in messages],
            "count": len(messages),
        }

    return mcp
