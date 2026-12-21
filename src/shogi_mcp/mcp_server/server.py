"""Shogi_MCP の公式 MCP サーバ定義とツール登録 (CN-MCP-001〜009, CN-MCP-INV-001〜005)."""

from __future__ import annotations

import asyncio
import math
import threading
from typing import Any

from mcp.server.mcpserver import MCPServer

from shogi_mcp import __version__
from shogi_mcp.application import EngineAnalysisResult, GameApplicationService
from shogi_mcp.domain import Participant, ShogiError, normalize_expression
from shogi_mcp.mcp_server.schemas import (
    build_game_state_next_action,
    serialize_agent_persona,
    serialize_analysis_result,
    serialize_chat_message,
    serialize_game_state,
    serialize_legal_moves,
    serialize_move_rejection,
    serialize_wait_outcome,
)

_SERVER_INSTRUCTIONS = (
    "Shogi_MCP は人間と対話しながら本将棋を対局するためのローカル MCP サーバです。"
    "【自律対局・待機継続ルール（厳守）】"
    "対局開始時（初回接続時）および対局進行中は、終局（`game_finished`）・サーバ終了"
    "（`server_shutdown`）・明示的キャンセル（`cancelled`）まで、"
    "MCP クライアント側のチャットへ応答テキストを返してツール呼び出しループを終了してはなりません。"
    "挨拶・雑談・感想・コメントは MCP クライアント側への返答ではなく、必ずアプリ内チャットツール"
    "（`send_chat_message` または `make_move` の `comment`）で送信し、送信後ただちに "
    "`wait_for_turn` を呼び出して待機を継続してください。"
    "初回接続時に `get_game_state` で確認した結果、人間の手番（`is_agent_turn == false`）かつ"
    "未終局だった場合も、ユーザーへ返答して終了せず、必要なら `send_chat_message` で対局挨拶を"
    "送った直後に即座に `wait_for_turn` を呼び出して人間の初手を待機してください。"
    "【`wait_for_turn` の返却ステータス別必須アクション】"
    "- `turn_arrived`: 返却された `legal_moves` から USI 形式の合法手を選択して `make_move`"
    "（任意で `comment` を添付）または `resign` を実行し、"
    "未終局（`game_state.status != 'finished'`）であれば"
    "ユーザーへ応答終了せず即座に `wait_for_turn` を再呼び出しする。"
    "- `chat_received`: 人間の手番中に新規チャット（`recent_human_messages`）が届いた状態です。"
    "`make_move` は呼ばず、`send_chat_message` でアプリ内へ返信した直後に即座に "
    "`wait_for_turn` を再呼び出しする。"
    "- `game_restarted`: 待機をやめてクライアント側へ返答せず、"
    "`game_state.status` と `game_state.is_agent_turn` を確認する。"
    "既に終局している場合（`game_state.status == 'finished'`）は `match_summary` を参考に"
    "1〜2 文程度の簡潔な振り返り・相手への一言を `send_chat_message` で必ず 1 通送信してから"
    "待機ループを終了する。"
    "未終局で `is_agent_turn == true`（エージェント先手）なら初手を `make_move` で着手して"
    "直後に `wait_for_turn`、`false`（人間先手）なら必要に応じ `send_chat_message` で"
    "挨拶したうえで即座に `wait_for_turn` を再呼び出しする。"
    "- `timeout`: 対局継続中（`game_state.status != 'finished'`）であれば"
    "ユーザーへ返答して終了せず、即座に `wait_for_turn` を再呼び出しして待機を継続する。"
    "- `game_finished`: 終局時は `match_summary` を参考に、1〜2 文程度の簡潔な振り返り・"
    "相手への一言を `send_chat_message` で必ず 1 通送信してから待機ループを終了する"
    "（`agent_persona` が設定されている場合は口調を厳守する）。"
    "- `server_shutdown` / `cancelled`: ここで待機ループを終了する。"
    "【内蔵将棋エンジン解析（`analyze_position`）の活用指針】"
    "アプリ側で選択されている強さ設定（`strength_level`: 梅 `ume` / 竹 `take` / 松 `matsu`）に"
    "合わせて、手番到来時に読み取り専用ツール `analyze_position` を呼び出すことで、"
    "内蔵将棋エンジンによる上位候補手・評価値（センチポーン / 詰み手数）・読み筋（PV）を"
    "取得できます。候補手を参考にしつつ、対話の流れやキャラクターの棋風・口調を活かして"
    "最終的な一手を自ら決定し `make_move` で着手してください。"
    "万一 `analyze_position` が `available == false` を返した場合もエラーで対局を止めず、"
    "`fallback_legal_moves` または `get_legal_moves` から自力で合法手を選んで通常対局を"
    "継続してください。"
    "【キャラクター対話ロールプレイ指針】"
    "`get_game_state` の `agent_persona` や `wait_for_turn` の `game_state.agent_persona` が "
    "`null` でない場合は、"
    "`send_chat_message` や `make_move` / `resign` の `comment` で `agent_persona.name` および "
    "`agent_persona.roleplay_instruction` に従い、そのキャラクターの性格・口調になりきって"
    "自然なテンポで人間と対話してください。"
    'あわせて任意引数 `expression`（許可値: `"normal"` / `"smug"` / `"surprised"` / '
    '`"frustrated"`、省略可）でセリフの感情に合う表情を指定できます'
    '（対局開始時は全員 `"normal"`、通常進行の 6〜7 割は `"normal"` とし、省略・不正値時は'
    "局面・勝敗に応じたフォールバック表情が自動選択されます）。"
    "`agent_persona` が `null` の場合はキャラクター指定なしとして自然な口調で対話してください。"
    "ただし、いかなるキャラクター設定であっても将棋ルール厳守・合法手選択および "
    "`wait_for_turn` 待機継続プロトコルを最優先とします。"
)

_MAX_WAIT_TIMEOUT_SEC = 3600.0
_MIN_ANALYZE_MULTI_PV = 1
_MAX_ANALYZE_MULTI_PV = 5
_MIN_ANALYZE_MOVETIME_MS = 50
_MAX_ANALYZE_MOVETIME_MS = 30_000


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
            "直前の指し手・対局ステータス・終局結果・"
            "終局時対局サマリー（`match_summary`: 未終局時は `null`）・"
            "直近の対話メッセージ・設定中キャラクター"
            "（`agent_persona`）・現在の AI 強さレベル（`strength_level`: `ume`/`take`/`matsu`）"
            "を取得します。"
            "`agent_persona` が `null` でない場合は、以降のすべてのチャット・コメントで必ず "
            "`agent_persona.roleplay_instruction` の性格・口調になりきって対話してください。"
            "確認の結果 `is_agent_turn` が `false`（人間の手番）かつ未終局"
            "（`status != 'finished'`）の場合は、MCP クライアント側へ応答終了せず、"
            "必要なら `send_chat_message` で挨拶した直後に即座に `wait_for_turn` を"
            "呼び出して待機に入ってください。"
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
        name="analyze_position",
        description=(
            "内蔵将棋エンジンで現在局面を読み取り専用で解析し、アプリで設定中の強さレベル"
            "（梅 `ume` / 竹 `take` / 松 `matsu`）に応じた上位候補手（USI 形式・日本語表記）・"
            "評価値（センチポーンまたは詰み手数）・読み筋（PV）を返却します。"
            "このツールは盤面・持ち駒・手番・手数・対話履歴を一切変更しません。"
            "返却された候補手から対話の流れやキャラクターの棋風に合う一手を自ら選んで "
            "`make_move` で着手してください。エンジンが利用不可（`available == false`）の場合は "
            "`fallback_legal_moves` や `get_legal_moves` から自力で合法手を選んで"
            "対局を継続できます。"
        ),
    )
    async def analyze_position(
        multi_pv: int = 3,
        movetime_ms: int | None = None,
    ) -> dict[str, Any]:
        snapshot = service.get_snapshot()
        level = snapshot.strength_level

        if (
            isinstance(multi_pv, bool)
            or not isinstance(multi_pv, int)
            or multi_pv < _MIN_ANALYZE_MULTI_PV
            or multi_pv > _MAX_ANALYZE_MULTI_PV
        ):
            return serialize_analysis_result(
                snapshot,
                EngineAnalysisResult(
                    available=False,
                    strength_level=level,
                    error_code="invalid_parameter",
                    error_message=(
                        f"multi_pv は {_MIN_ANALYZE_MULTI_PV} 以上 "
                        f"{_MAX_ANALYZE_MULTI_PV} 以下の整数で指定してください: {multi_pv}"
                    ),
                ),
            )

        if movetime_ms is not None and (
            isinstance(movetime_ms, bool)
            or not isinstance(movetime_ms, int)
            or movetime_ms < _MIN_ANALYZE_MOVETIME_MS
            or movetime_ms > _MAX_ANALYZE_MOVETIME_MS
        ):
            return serialize_analysis_result(
                snapshot,
                EngineAnalysisResult(
                    available=False,
                    strength_level=level,
                    error_code="invalid_parameter",
                    error_message=(
                        f"movetime_ms は {_MIN_ANALYZE_MOVETIME_MS} 以上 "
                        f"{_MAX_ANALYZE_MOVETIME_MS} 以下の整数で指定してください: {movetime_ms}"
                    ),
                ),
            )

        if snapshot.is_finished:
            return serialize_analysis_result(
                snapshot,
                EngineAnalysisResult(
                    available=False,
                    strength_level=level,
                    error_code="game_finished",
                    error_message="対局は既に終局しているため局面解析を行いません。",
                ),
            )

        if not snapshot.legal_moves:
            return serialize_analysis_result(
                snapshot,
                EngineAnalysisResult(
                    available=False,
                    strength_level=level,
                    error_code="no_legal_moves",
                    error_message="現在局面に合法手が存在しないため解析できません。",
                ),
            )

        timeout_sec = max(10.0, (movetime_ms / 1000.0) + 5.0) if movetime_ms is not None else 15.0
        try:
            analyzed_snapshot, analysis = await asyncio.to_thread(
                service.analyze_current_position,
                multi_pv=multi_pv,
                movetime_ms=movetime_ms,
                timeout_sec=timeout_sec,
            )
            return serialize_analysis_result(analyzed_snapshot, analysis)
        except BaseException:
            service.cancel_engine_analysis()
            raise

    @mcp.tool(
        name="make_move",
        description=(
            "エージェントの手番で USI 形式の指し手（例: '7g7f', '8h2b+', 'P*5e'）を着手します。"
            "任意の対話コメント `comment` と任意の表情指定 `expression`（省略可、許可値: "
            "'normal' / 'smug' / 'surprised' / 'frustrated'、空文字・不正値時は盤面ルールへ"
            "フォールバック）を添えられます（`agent_persona` が設定されている場合は通常の AI "
            "口調を使わず、必ず `agent_persona.roleplay_instruction` の口調・性格になりきって "
            "`comment` を作成してください）。非合法手や手番違反時は局面を変更せず、"
            "拒否理由と現在局面の合法手一覧を返却します。"
            "着手成功後（`accepted == true` かつ `game_state.status != 'finished'`）は、"
            "MCP クライアント側へ応答終了せず即座に `wait_for_turn` を呼び出して"
            "次の手番・チャットを待機してください"
            "（この着手で終局した場合は `match_summary` を参考に 1〜2 文の感想を "
            "`send_chat_message` で 1 通送信してから待機ループを終了してください）。"
        ),
    )
    def make_move(
        move_usi: str,
        comment: str = "",
        expression: str | None = None,
    ) -> dict[str, Any]:
        """USI 指し手を着手し、任意のコメントと表情（normal/smug/surprised/frustrated）を添える."""
        try:
            snapshot = service.apply_move(
                Participant.AGENT,
                move_usi,
                comment=comment or None,
                expression=normalize_expression(expression),
            )
            applied_usi = (
                snapshot.last_move.to_usi() if snapshot.last_move is not None else move_usi.strip()
            )
            return {
                "accepted": True,
                "applied_move": applied_usi,
                "next_action": build_game_state_next_action(snapshot),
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
        description=(
            "エージェントが投了し、エージェントの負けとして終局を確定します。"
            "任意のコメント `comment` と任意の表情指定 `expression`（省略可、許可値: "
            "'normal' / 'smug' / 'surprised' / 'frustrated'、空文字・不正値時は勝敗ルールへ"
            "フォールバック）を添えられます。"
            "`agent_persona` が設定されている場合は、投了時の `comment` も必ずそのキャラクターの"
            "口調・性格になりきって作成してください。"
            "投了後は `match_summary` を参考に 1〜2 文の感想を `send_chat_message` で"
            "1 通送信してから待機ループを終了してください。"
        ),
    )
    def resign(comment: str = "", expression: str | None = None) -> dict[str, Any]:
        """エージェントが投了し、任意のコメントと表情（normal/smug/surprised/frustrated）を添える."""
        try:
            snapshot = service.resign(
                Participant.AGENT,
                comment=comment or None,
                expression=normalize_expression(expression),
            )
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
            "非ブロッキング待機し、最新局面・合法手一覧・人間の直前コメント・設定中キャラクター"
            "（`agent_persona`）・現在の AI 強さレベル（`strength_level`）を自動返却します。"
            "`agent_persona` が `null` でない場合は、通常の AI 口調を使わず必ず "
            "`agent_persona.roleplay_instruction` の口調・性格になりきって返信・コメントを作成"
            "してください。"
            "初回待機時・`turn_arrived`・`chat_received`・`game_restarted`・`timeout` の"
            "いずれの場合も、`game_finished` / `server_shutdown` / `cancelled` に到達するまで"
            "MCP クライアント側へ返答して待機ループを終了してはなりません。"
            "`turn_arrived` 時は `make_move`（または `resign`）後に未終局なら即座に再待機、"
            "`chat_received` 時は `make_move` を呼ばず `send_chat_message` で返信後に即座に再待機、"
            "`game_restarted` 時は `game_state.is_agent_turn` が `true` なら初手 `make_move` 後に"
            "再待機・`false` なら必要に応じ挨拶して即座に再待機（既に終局している場合は "
            "`match_summary` を参考に感想を 1 通 `send_chat_message` で送ってから終了）、"
            "`game_finished` 時は `match_summary` を参考に 1〜2 文の感想を `send_chat_message` で"
            "必ず 1 通送信してから待機ループを終了、`timeout` 時は未終局なら"
            "即座に `wait_for_turn` を再呼び出しして待機を継続してください。"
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
                "next_action": (
                    f"timeout_sec に 0 以上 {_MAX_WAIT_TIMEOUT_SEC:g} 以下の数値を指定して "
                    "`wait_for_turn` を再呼び出ししてください。"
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
            "任意の表情指定 `expression`（省略可、許可値: 'normal' / 'smug' / 'surprised' / "
            "'frustrated'、空文字・不正値時は局面・勝敗ルールへフォールバック）を指定できます。"
            "`agent_persona` が設定されている場合は通常の AI 口調を絶対に使わず、必ず "
            "`agent_persona.roleplay_instruction` のキャラクター性格・一人称・口調になりきって "
            "`message` を作成してください。"
            "送信完了後も対局継続中（未終局）であれば、MCP クライアント側へ応答終了せず"
            "即座に `wait_for_turn` を呼び出して待機を継続してください"
            "（終局後の感想を 1 通送信したあとは待機ループを終了してください）。"
        ),
    )
    def send_chat_message(message: str, expression: str | None = None) -> dict[str, Any]:
        """人間へ対話メッセージを送信する（expression は 4 表情から任意指定可）."""
        try:
            chat_msg = service.send_chat(
                Participant.AGENT,
                message,
                expression=normalize_expression(expression),
            )
            snapshot = service.get_snapshot()
            next_action = (
                "終局後の感想を送信しました。待機ループを終了してください。"
                if snapshot.is_finished
                else build_game_state_next_action(snapshot)
            )
            return {
                "accepted": True,
                "message": serialize_chat_message(chat_msg),
                "agent_persona": serialize_agent_persona(snapshot.agent_persona),
                "next_action": next_action,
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
