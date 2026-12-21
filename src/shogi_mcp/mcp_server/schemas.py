"""MCP ツール入出力の構造化レスポンスシリアライザ."""

from __future__ import annotations

from typing import Any

from shogi_mcp.application import (
    AgentPersona,
    CandidateMove,
    EngineAnalysisResult,
    GameSnapshot,
    StrengthLevel,
    TurnWaitOutcome,
    TurnWaitStatus,
    build_match_summary,
)
from shogi_mcp.domain import CapturedPieces, ChatMessage, Participant, format_captured_ja

_EXPRESSION_DIRECTIVE = (
    "【表情指定ガイド (`expression` 任意引数: 'normal' / 'smug' / 'surprised' / 'frustrated')】"
    "対局開始時は全員 `normal`、通常進行の 6〜7 割は `normal` とし連発を抑えてください。"
    "場面別基準: `smug`（AI 王手・優勢・読み通り・AI 勝利）、"
    "`surprised`（人間の好手・予想外の手・大駒取り／成り）、"
    "`frustrated`（劣勢・AI 敗北・直言・強がり・心配）。"
    "人間の悪手へのキャラ別差分: アリス=`smug` / セバスチャン=`frustrated` / かなで=`frustrated`。"
    "省略・不正値時は盤面・勝敗ルールへ自動フォールバックされます。"
)


def _with_persona_directive(snapshot: GameSnapshot, base_action: str) -> str:
    """キャラクター設定が有効な場合、次アクション案内の先頭へロールプレイ厳守指示を付与する."""
    persona = snapshot.agent_persona
    if not persona.has_roleplay_instruction:
        return base_action
    return (
        f"【キャラクター厳守】あなたは「{persona.display_name}」です。"
        "通常の AI 口調は使わず、`send_chat_message` や `make_move` / `resign` の "
        "`comment` は必ず次のキャラクター設定・口調になりきって作成してください: "
        f"{persona.instruction_prompt} "
        f"{_EXPRESSION_DIRECTIVE} "
        f"【次に実行すべき操作】{base_action}"
    )


def _serialize_match_summary(snapshot: GameSnapshot) -> dict[str, Any] | None:
    """終局時のみ対局サマリー辞書を返す（未終局時は None）."""
    summary = build_match_summary(snapshot)
    return summary.to_dict() if summary is not None else None


def build_game_state_next_action(snapshot: GameSnapshot) -> str:
    """現在局面に応じたエージェントの次アクション案内を生成する."""
    if snapshot.is_finished:
        base = (
            "対局は終局しました。`match_summary` を参考に、"
            "1〜2 文程度の簡潔な振り返り・相手への一言を `send_chat_message` で"
            "必ず 1 通送信してから待機ループを終了してください。"
        )
    elif snapshot.current_participant is Participant.AGENT:
        base = (
            "現在エージェントの手番です。必要に応じて `analyze_position` で現在設定の強さ"
            f"（{snapshot.strength_level.label_ja}）の候補手・評価値・読み筋を参考にしつつ、"
            "合法手から選んで `make_move`（または `resign`）を実行し、未終局であれば直後に "
            "`wait_for_turn` を呼び出して待機を継続してください。"
        )
    else:
        base = (
            "現在人間の手番です。MCP クライアント側へ返答して終了せず、必要なら "
            "`send_chat_message` で挨拶・会話した直後に即座に `wait_for_turn` を呼び出して"
            "待機を継続してください。"
        )
    return _with_persona_directive(snapshot, base)


def _build_wait_outcome_next_action(outcome: TurnWaitOutcome) -> str:
    """待機結果ステータスに応じたエージェントの次アクション案内を生成する."""
    status = outcome.status
    if status is TurnWaitStatus.TURN_ARRIVED:
        return _with_persona_directive(
            outcome.snapshot,
            f"必要に応じて `analyze_position`（現在の強さ: "
            f"{outcome.snapshot.strength_level.label_ja}）で候補手・評価値・読み筋を参考に"
            "しつつ、合法手から選択して `make_move`（または `resign`）を実行し、未終局であれば"
            "ユーザーへ応答終了せず直後に `wait_for_turn` を再呼び出ししてください。",
        )
    if status is TurnWaitStatus.CHAT_RECEIVED:
        return _with_persona_directive(
            outcome.snapshot,
            "`make_move` は呼ばず、MCP クライアント側へ返答終了せずに `send_chat_message` で"
            "アプリ内へ返信した直後に即座に `wait_for_turn` を再呼び出ししてください。",
        )
    if status is TurnWaitStatus.GAME_RESTARTED:
        if outcome.snapshot.is_finished:
            return _with_persona_directive(
                outcome.snapshot,
                "新規対局は既に終局しています。`match_summary` を参考に、"
                "1〜2 文程度の簡潔な振り返り・相手への一言を `send_chat_message` で"
                "必ず 1 通送信してから待機ループを終了してください。",
            )
        if outcome.snapshot.current_participant is Participant.AGENT:
            return _with_persona_directive(
                outcome.snapshot,
                "MCP クライアント側へ返答して終了せず、初手を `make_move` で着手した直後に "
                "`wait_for_turn` を呼び出して待機を継続してください。",
            )
        return _with_persona_directive(
            outcome.snapshot,
            "MCP クライアント側へ返答して終了せず、必要なら `send_chat_message` で挨拶した"
            "直後に即座に `wait_for_turn` を再呼び出しして人間の初手を待機してください。",
        )
    if status is TurnWaitStatus.TIMEOUT:
        return (
            "対局は継続中です。MCP クライアント側へ返答して終了せず、即座に "
            "`wait_for_turn` を再呼び出しして待機を継続してください。"
        )
    if status is TurnWaitStatus.GAME_FINISHED:
        return _with_persona_directive(
            outcome.snapshot,
            "対局が終局しました。`match_summary` を参考に、"
            "1〜2 文程度の簡潔な振り返り・相手への一言を `send_chat_message` で"
            "必ず 1 通送信してから待機ループを終了してください。",
        )
    return "待機ループを終了してください。"


def serialize_captured(captured: CapturedPieces) -> dict[str, int]:
    """持ち駒を USI 駒種コード → 枚数の辞書へ変換する."""
    return {pt.value: count for pt, count in captured.to_dict().items()}


def serialize_chat_message(message: ChatMessage) -> dict[str, str | None]:
    """対話メッセージを構造化辞書へ変換する."""
    return {
        "sender": message.sender.value,
        "sender_ja": message.sender.display_ja,
        "text": message.text,
        "timestamp": message.timestamp.isoformat(),
        "expression": message.expression.value if message.expression is not None else None,
    }


def serialize_strength_level(level: StrengthLevel) -> dict[str, str]:
    """現在選択中の AI 強さレベル（梅・竹・松）を MCP ツール応答向け辞書へ変換する."""
    return {
        "level": level.value,
        "label_ja": level.label_ja,
        "short_ja": level.short_ja,
        "description_ja": level.description_ja,
    }


def serialize_candidate_move(candidate: CandidateMove) -> dict[str, Any]:
    """内蔵将棋エンジン MultiPV の 1 候補手を構造化辞書へ変換する."""
    return {
        "rank": candidate.rank,
        "move_usi": candidate.move_usi,
        "move_ja": candidate.move_ja,
        "score_cp": candidate.score_cp,
        "mate_plies": candidate.mate_plies,
        "pv": list(candidate.pv),
        "depth": candidate.depth,
    }


def serialize_analysis_result(
    snapshot: GameSnapshot,
    result: EngineAnalysisResult,
) -> dict[str, Any]:
    """内蔵将棋エンジンによる読み取り専用局面解析結果を構造化辞書へ変換する (CN-MCP-009)."""
    if result.available:
        guidance = (
            f"現在の強さ設定「{result.strength_level.label_ja}」で解析した参考候補手です。"
            "評価値・読み筋および対話の流れ・キャラクターの棋風を踏まえて最終的な一手を自ら選び、"
            "`make_move` で着手してください（`analyze_position` 自体は盤面・手番を変更しません）。"
        )
        fallback_legal: list[str] = []
    else:
        guidance = (
            "内蔵将棋エンジンによる解析を利用できませんでした。"
            "`fallback_legal_moves`（または `get_legal_moves`）の合法手一覧から自ら一手を選んで"
            "通常対局を継続してください。"
        )
        fallback_legal = [m.to_usi() for m in snapshot.legal_moves]

    return {
        "available": result.available,
        "game_id": snapshot.game_id,
        "revision": snapshot.revision,
        "turn": snapshot.position.turn.value,
        "turn_ja": snapshot.position.turn.display_ja,
        "move_number": snapshot.position.move_number,
        "sfen": snapshot.sfen,
        "strength_level": result.strength_level.value,
        "strength_level_ja": result.strength_level.label_ja,
        "strength_level_info": serialize_strength_level(result.strength_level),
        "best_move": result.best_move,
        "depth": result.depth,
        "nodes": result.nodes,
        "elapsed_ms": result.elapsed_ms,
        "candidates": [serialize_candidate_move(c) for c in result.candidates],
        "candidates_count": len(result.candidates),
        "error_code": result.error_code,
        "error_message": result.error_message,
        "fallback_legal_moves": fallback_legal,
        "guidance": guidance,
    }


def serialize_agent_persona(persona: AgentPersona) -> dict[str, Any] | None:
    """設定中 AI キャラクター情報を MCP ツール応答向け辞書へ変換する.

    標準（キャラクター指定なし）の場合は `None` を返し、キャラクター設定時は
    `id` / `name` / `roleplay_instruction` を含める。
    """
    if not persona.has_roleplay_instruction:
        return None
    return {
        "id": persona.persona_id,
        "name": persona.display_name,
        "roleplay_instruction": persona.instruction_prompt,
    }


def serialize_game_state(
    snapshot: GameSnapshot,
    *,
    chat_limit: int = 20,
    _match_summary: dict[str, Any] | None = None,
    _match_summary_provided: bool = False,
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
        recent_chat: list[dict[str, str | None]] = []
    else:
        recent_chat = [serialize_chat_message(m) for m in snapshot.chat_messages[-chat_limit:]]

    match_summary = (
        _match_summary if _match_summary_provided else _serialize_match_summary(snapshot)
    )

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
        "match_summary": match_summary,
        "recent_chat": recent_chat,
        "agent_persona": serialize_agent_persona(snapshot.agent_persona),
        "strength_level": snapshot.strength_level.value,
        "strength_level_ja": snapshot.strength_level.label_ja,
        "strength_level_info": serialize_strength_level(snapshot.strength_level),
        "next_action": build_game_state_next_action(snapshot),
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
    match_summary = _serialize_match_summary(outcome.snapshot)
    return {
        "status": outcome.status.value,
        "reason": outcome.reason,
        "match_summary": match_summary,
        "agent_persona": serialize_agent_persona(outcome.snapshot.agent_persona),
        "strength_level": outcome.snapshot.strength_level.value,
        "strength_level_ja": outcome.snapshot.strength_level.label_ja,
        "next_action": _build_wait_outcome_next_action(outcome),
        "game_state": serialize_game_state(
            outcome.snapshot,
            _match_summary=match_summary,
            _match_summary_provided=True,
        ),
        "legal_moves": legal,
        "legal_moves_count": len(legal),
        "recent_human_messages": [serialize_chat_message(m) for m in outcome.recent_human_messages],
    }
