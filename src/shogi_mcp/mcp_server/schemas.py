"""MCP ツール入出力の構造化レスポンスシリアライザ."""

from __future__ import annotations

from typing import Any

from shogi_mcp.application import (
    REVIEW_FACT_ALLOWED_KEYS,
    AgentPersona,
    CandidateMove,
    CoachingEventType,
    CoachingState,
    EngineAnalysisResult,
    GameSnapshot,
    HintStage,
    ReviewQuestion,
    ReviewResponse,
    StrengthLevel,
    SupportFrequency,
    TurnWaitOutcome,
    TurnWaitStatus,
    build_match_summary,
)
from shogi_mcp.domain import CapturedPieces, ChatMessage, GameMode, Participant, format_captured_ja

_HINT_OFF_KEYS: frozenset[str] = frozenset(
    {"stage", "stage_label_ja", "stage_dots", "available", "summary_ja"}
)
_HINT_STRATEGY_KEYS: frozenset[str] = _HINT_OFF_KEYS | frozenset(
    {"categories", "categories_ja", "area_hints_ja"}
)
_HINT_PIECE_KEYS: frozenset[str] = _HINT_STRATEGY_KEYS | frozenset({"piece_hints_ja", "highlights"})


def _sanitize_hint_dict(
    raw_hint: dict[str, Any] | None,
    *,
    force_strategy_only: bool = False,
) -> dict[str, Any] | None:
    """段階ヒント辞書へ防御的マスクを適用し、未開示の答え混入を防ぐ (CN-COACH-INV-004)."""
    if not isinstance(raw_hint, dict):
        return None
    stage = HintStage.from_raw(raw_hint.get("stage"), default=HintStage.OFF)
    if force_strategy_only:
        if stage is not HintStage.STRATEGY:
            return None
        return {k: raw_hint[k] for k in raw_hint if k in _HINT_STRATEGY_KEYS}
    if stage is HintStage.OFF:
        return {k: raw_hint[k] for k in raw_hint if k in _HINT_OFF_KEYS}
    if stage is HintStage.STRATEGY:
        return {k: raw_hint[k] for k in raw_hint if k in _HINT_STRATEGY_KEYS}
    if stage is HintStage.PIECE:
        return {k: raw_hint[k] for k in raw_hint if k in _HINT_PIECE_KEYS}
    return dict(raw_hint)


def _sanitize_coaching_payload(
    event_type: CoachingEventType | None,
    raw_payload: dict[str, object] | None,
) -> dict[str, Any] | None:
    """コーチングイベントペイロードを JSON 互換辞書へ正規化しネタバレ防止マスクを再検証する."""
    if raw_payload is None:
        return None
    payload: dict[str, Any] = dict(raw_payload)
    if event_type is CoachingEventType.HINT_REQUESTED:
        hint_raw = payload.get("hint")
        payload["hint"] = _sanitize_hint_dict(hint_raw) if isinstance(hint_raw, dict) else None
    if "proactive_strategy_hint" in payload:
        proactive_raw = payload.get("proactive_strategy_hint")
        payload["proactive_strategy_hint"] = (
            _sanitize_hint_dict(proactive_raw, force_strategy_only=True)
            if isinstance(proactive_raw, dict)
            else None
        )
    return payload


_COACH_IMMERSION_DIRECTIVE = (
    "【キャラ没入・メタ表現厳禁】将棋エンジン・AI・解析・ツール出力・評価値（◯◯点/cp）・"
    "松/竹/梅の読みといった裏側やシステム用語は発話に一切出さず、受け取った読み筋や形勢は"
    "すべて『あなた自身の頭の中の読み』として消化し、キャラクター自身の言葉・一人称・感覚で"
    "自然に語ってください（NG例:『竹の読みでは〜』『松の解析によると〜』『評価値が〜』 / "
    "OK例:『私が見るかぎり〜』『この局面なら〜と進みそうですわ』）。"
)


def _build_coach_roleplay_prefix(
    persona: AgentPersona,
    *,
    strength_label_ja: str | None = None,
) -> str:
    """コーチングモード時の「味方のコーチ（セコンド）」文脈ロールプレイ前置指示を合成する."""
    bot_desc = f"将棋 BOT（{strength_label_ja}）" if strength_label_ja else "将棋 BOT"
    return (
        f"あなたは「{persona.display_name}」ですが、現在はコーチングモードのため、"
        f"人間の対戦相手ではなく『人間の隣で一緒に{bot_desc}と戦う味方のコーチ（セコンド）』"
        "として振る舞ってください。"
        "以下のキャラクター設定・一人称・口調・性格になりきって 1〜2 文のテンポよい実況・"
        "助言・質問回答・終局総評を作成してください"
        "（設定中の対戦相手向け表現は味方コーチの立場へ自然に読み替え、人間へ敵対したり"
        "投了を迫ったりしないこと）。"
        f"{_COACH_IMMERSION_DIRECTIVE}"
        f" キャラクター設定: {persona.instruction_prompt}"
    )


_EXPRESSION_DIRECTIVE = (
    "【表情指定ガイド (`expression` 任意引数: 'normal' / 'smug' / 'surprised' / 'frustrated')】"
    "対局開始時は全員 `normal`、通常進行の 6〜7 割は `normal` とし連発を抑えてください。"
    "場面別基準: `smug`（AI 王手・優勢・読み通り・AI 勝利）、"
    "`surprised`（人間の好手・予想外の手・大駒取り／成り）、"
    "`frustrated`（劣勢・AI 敗北・直言・強がり・心配）。"
    "人間の悪手へのキャラ別差分: アリス=`smug` / セバスチャン=`frustrated` / かなで=`frustrated`。"
    "省略・不正値時は盤面・勝敗ルールへ自動フォールバックされます。"
)

_COACHING_EXPRESSION_DIRECTIVE = (
    "【表情指定ガイド (`expression` 任意引数: 'normal' / 'smug' / 'surprised' / 'frustrated')】"
    "対局開始時は全員 `normal`、通常進行の 6〜7 割は `normal` とし連発を抑えてください。"
    "味方コーチとしての場面別基準: `smug`（チャンス到来・好手・タッグ勝利・頼もしい助言）、"
    "`surprised`（ちょっと待った！警告・BOT の鋭い手・大駒取り／成り・王手）、"
    "`frustrated`（ピンチ・劣勢・タッグ敗北・悔しさや心配）。"
    "省略・不正値時はタッグ勝敗およびコーチング局面ルールへ自動フォールバックされます。"
)


def _build_review_mode_roleplay_prefix(persona: AgentPersona) -> str:
    """振り返りモード時の「味方の振り返り案内役（コーチ）」文脈ロールプレイ前置指示を合成する."""
    return (
        f"あなたは「{persona.display_name}」ですが、現在は振り返りモードのため、"
        "対戦相手ではなく『一緒に棋譜を振り返る味方のコーチ』として振る舞ってください。"
        "以下のキャラクター設定・一人称・口調・性格になりきって 1〜2 文で分かりやすく"
        "解説・質問回答してください。"
        f"{_COACH_IMMERSION_DIRECTIVE}"
        "【固定原因ラベル非捏造】断定できない推測要因（『焦り』『油断』等）は絶対に付けず、"
        "提供された検証済み事実（実戦手・推奨手・評価値差・短い読み筋・詰み有無）のみを"
        "キャラクター自身の言葉へ噛み砕いて伝えてください。"
        f" キャラクター設定: {persona.instruction_prompt}"
    )


def serialize_review_question(question: ReviewQuestion) -> dict[str, Any]:
    """振り返り質問イベントを検証済み事実のみの JSON 互換辞書へ変換する (`CN-COACH-INV-008`)."""
    raw = question.to_fact_payload()
    return {k: v for k, v in raw.items() if k in REVIEW_FACT_ALLOWED_KEYS}


def serialize_review_response(response: ReviewResponse) -> dict[str, str | int | None]:
    """振り返り応答を MCP ツール返却向けの構造化辞書へ変換する."""
    return {
        "sender": Participant.AGENT.value,
        "sender_ja": Participant.AGENT.display_ja,
        "text": response.text,
        "timestamp": response.timestamp.isoformat(),
        "expression": response.expression.value if response.expression is not None else None,
        "request_id": response.request_id,
        "move_index": response.move_index,
    }


def _with_persona_directive(snapshot: GameSnapshot, base_action: str) -> str:
    """キャラクター設定が有効な場合、次アクション案内の先頭へロールプレイ厳守指示を付与する."""
    persona = snapshot.effective_persona
    if snapshot.is_review_mode:
        if not persona.has_roleplay_instruction:
            return (
                f"{_COACH_IMMERSION_DIRECTIVE}"
                "【固定原因ラベル非捏造】検証済み事実データのみに基づき、"
                "断定できない推測要因は付与しないでください。"
                f" 【次に実行すべき操作】{base_action}"
            )
        review_prompt = _build_review_mode_roleplay_prefix(persona)
        return (
            f"【キャラクター厳守・振り返りモード（現在の担当: {persona.display_name}）】"
            "直前の会話ターンで別のキャラクターとして発言していた場合でも、"
            f"今回の回答からは必ず「{persona.display_name}」の口調・一人称・名乗りに"
            "切り替えてください（別キャラ名での名乗り禁止）。"
            "通常の AI 口調は使わず、`send_chat_message` の本文は必ず次の設定になりきって"
            f"作成してください。{review_prompt} "
            f"{_COACHING_EXPRESSION_DIRECTIVE} "
            f"【次に実行すべき操作】{base_action}"
        )
    if not persona.has_roleplay_instruction:
        if snapshot.is_coaching_mode:
            return f"{_COACH_IMMERSION_DIRECTIVE} 【次に実行すべき操作】{base_action}"
        return base_action
    if snapshot.is_coaching_mode:
        coach_prompt = _build_coach_roleplay_prefix(
            persona,
            strength_label_ja=snapshot.strength_level.label_ja,
        )
        return (
            "【キャラクター厳守・味方コーチ専任】"
            "通常の AI 口調は使わず、`send_chat_message` の本文は必ず次の設定になりきって"
            f"作成してください。{coach_prompt} "
            f"{_COACHING_EXPRESSION_DIRECTIVE} "
            f"【次に実行すべき操作】{base_action}"
        )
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


def _build_coaching_finished_next_action(snapshot: GameSnapshot) -> str:
    """コーチングモード終局時のタッグ勝敗に応じたコーチ総評案内を生成する (CN-COACH-009)."""
    result = snapshot.result
    if result is None or result.winner is None:
        outcome_label = "引き分け"
    elif result.winner is snapshot.human_turn:
        outcome_label = "人間とあなたのタッグ勝利"
    else:
        outcome_label = f"将棋 BOT（{snapshot.strength_level.label_ja}）への惜敗"

    return (
        f"コーチング対局は終局しました（結果: {outcome_label}）。"
        "`match_summary` に含まれる `coaching_stats`（ヒント・ちょっと待った・待った・"
        "1手おまかせ回数）および `review_highlights`（大事だった最大 3 局面）を活かし、"
        "人間の隣で一緒に戦った味方のコーチとしてタッグの健闘や学びを称える 1〜2 文の総評を "
        "`send_chat_message` で必ず 1 通送信してから待機ループを終了してください"
        "（`make_move` / `resign` は呼び出さないでください）。"
    )


def _build_coaching_event_next_action(outcome: TurnWaitOutcome) -> str:
    """`TurnWaitStatus.COACHING_EVENT` のイベント種別ごとのコーチ専任次アクションを生成する."""
    ev_type = outcome.coaching_event_type
    payload = outcome.coaching_payload or {}
    if ev_type is CoachingEventType.BOT_MOVE_COMMENTARY:
        lead = (
            "将棋 BOT の着手が届きました。`coaching_payload` の直前手・読み筋をもとに、"
            "相手の狙いや盤面のポイントを 1〜2 文でテンポよく実況解説してください。"
            "`proactive_strategy_hint` が含まれる場合も方針（抽象的な狙い・領域）のみ伝え、"
            "具体的な移動先マス・指し手・読み筋は絶対にネタバレしないでください。"
        )
    elif ev_type is CoachingEventType.HINT_REQUESTED:
        hint_obj = payload.get("hint")
        stage_code = (
            hint_obj.get("stage")
            if isinstance(hint_obj, dict) and isinstance(hint_obj.get("stage"), str)
            else "strategy"
        )
        if stage_code == HintStage.STRATEGY.code:
            lead = (
                "人間から段階ヒント（方針 ●○○）が要求されました。"
                "`coaching_payload.hint` に含まれる抽象的な方針・エリアのみを 1〜2 文で伝え、"
                "動かす駒・具体的な移動先マス・指し手・読み筋は絶対にネタバレしないでください。"
            )
        elif stage_code == HintStage.PIECE.code:
            lead = (
                "人間から段階ヒント（駒 ●●○）が要求されました。"
                "`coaching_payload.hint` の強調マス・駒ヒントの範囲内だけで 1〜2 文の助言を伝え、"
                "具体的な移動先マス・打ち駒種・指し手・読み筋は絶対にネタバレしないでください。"
            )
        else:
            lead = (
                "人間から段階ヒント（矢印 ●●●）が要求されました。"
                "`coaching_payload.hint` の開示された候補手・短い読み筋をもとに、"
                "狙いが伝わるよう 1〜2 文で分かりやすく案内してください。"
            )
    elif ev_type is CoachingEventType.BLUNDER_WARNING:
        lead = (
            "「ちょっと待った！」保留が発生しました。"
            "`coaching_payload.blunder` の検証済み事実（相手最善応手・読み筋・詰みの有無）を"
            "もとに、断定できない固定の原因ラベルや評価値数値・エンジン用語は口に出さず、"
            "なぜ危ないのかを味方のコーチ自身の言葉として 1〜2 文で優しく伝えてください。"
        )
    elif ev_type is CoachingEventType.CHANCE_NOTICE:
        lead = (
            "「チャンス到来！」を検知しました。`coaching_payload.chance_notice` をもとに、"
            "好機が訪れていることを 1〜2 文で伝えて人間の背中を押してください。"
            "具体的な答えの指し手や移動先は絶対に先出し（ネタバレ）しないでください。"
        )
    elif ev_type is CoachingEventType.INTENT_QUESTION:
        lead = (
            "人間から直前の BOT 手の狙いについて質問が届きました。"
            "`coaching_payload` の質問文・直前 BOT 手・読み筋の事実データをもとに、"
            "1〜2 文で分かりやすく回答してください"
            "（別の手の確認などが必要な場合のみ読み取り専用の `analyze_position` を利用できますが、"
            "未開示の段階ヒントの答えは勝手に先出ししないでください）。"
        )
    elif ev_type is CoachingEventType.PROXY_MOVE_DONE:
        lead = (
            "「1手おまかせ」で人間の代理着手が完了しました。"
            "`coaching_payload` の指し手と読み筋をもとに、その手の狙いを 1〜2 文で"
            "分かりやすく伝えてください。"
        )
    elif ev_type is CoachingEventType.MOVE_UNDONE:
        lead = (
            "人間が待った／やり直しで局面を巻き戻しました。"
            "味方のコーチとして次の手へ前向きになれる一言を 1〜2 文で添えてください。"
        )
    elif ev_type is CoachingEventType.BOT_ERROR:
        lead = (
            "将棋 BOT の解析中に安全な代替手フォールバックが発生しました。"
            "対局はそのまま継続できる旨を穏やかに 1〜2 文で伝えてください。"
        )
    else:
        lead = (
            "コーチングイベントを受信しました。"
            "`coaching_payload` に沿って 1〜2 文で助言してください。"
        )

    return (
        f"{lead}"
        "コーチングモードのため `make_move` / `resign` は絶対に呼ばず、"
        "MCP クライアント側へ返答して終了せずに `send_chat_message` でアプリ内へ送信した直後に、"
        "即座に `wait_for_turn` を再呼び出しして待機を継続してください。"
    )


def _build_review_question_next_action(outcome: TurnWaitOutcome) -> str:
    """`TurnWaitStatus.REVIEW_QUESTION` 返却時の次アクション案内を生成する."""
    snapshot = outcome.snapshot
    base = (
        "振り返りモード中に人間から質問が届きました。"
        "`review_question` に含まれる検証済み事実データ（対象手数・SFEN・実戦手・推奨手・"
        "評価値差・短い読み筋・詰み有無）のみに基づき、固定の原因ラベルを捏造せず、"
        "将棋エンジン・解析・評価値数値・松/竹/梅の読みといったメタ用語を一切口に出さず、"
        "キャラクター自身の言葉で 1〜2 文の分かりやすい解説を `send_chat_message` で"
        "送信してください。振り返り中のため `make_move` / `resign` は絶対に呼ばず、"
        "送信直後に即座に `wait_for_turn` を再呼び出しして待機を継続してください。"
    )
    return _with_persona_directive(snapshot, base)


def build_game_state_next_action(snapshot: GameSnapshot) -> str:
    """現在局面に応じたエージェントの次アクション案内を生成する."""
    if snapshot.is_review_mode:
        base = (
            "現在は振り返りモードです。進行中対局や保存済み棋譜の保護のため、"
            "`make_move` / `resign` は絶対に呼ばないでください（呼んでも安全拒否されます）。"
            "MCP クライアント側へ返答して終了せず、即座に `wait_for_turn` を呼び出して"
            "振り返り質問を待機してください。"
        )
        return _with_persona_directive(snapshot, base)
    if snapshot.is_coaching_mode:
        if snapshot.is_finished:
            base = _build_coaching_finished_next_action(snapshot)
        elif snapshot.coaching_state is not None and snapshot.coaching_state.has_pending_blunder:
            base = (
                "現在はコーチングモードの「ちょっと待った！」確認待ちです。"
                "`make_move` / `resign` は絶対に呼ばず、`coaching_context.pending_blunder` の"
                "検証済み事実データのみに基づき必要なら `send_chat_message` で助言した直後に、"
                "即座に `wait_for_turn` を呼び出して待機を継続してください。"
            )
        else:
            base = (
                "現在はコーチングモードです。あなたは対戦相手ではなく、人間の隣で一緒に"
                f"将棋 BOT（{snapshot.strength_level.label_ja}）と戦う味方のコーチ専任です。"
                "`make_move` / `resign` は絶対に呼ばず、未開示の段階ヒントの答えをネタバレ"
                "しないでください。MCP クライアント側へ返答して終了せず、必要なら "
                "`send_chat_message` で 1〜2 文の挨拶・応援を送った直後に即座に "
                "`wait_for_turn` を呼び出してコーチングイベントや質問を待機してください。"
            )
        return _with_persona_directive(snapshot, base)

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
    snapshot = outcome.snapshot

    if status is TurnWaitStatus.REVIEW_QUESTION:
        return _build_review_question_next_action(outcome)
    if snapshot.is_review_mode:
        if status is TurnWaitStatus.TIMEOUT:
            return (
                "振り返りモードは継続中です。MCP クライアント側へ返答して終了せず、"
                "`make_move` / `resign` は呼ばずに即座に `wait_for_turn` を再呼び出しして"
                "振り返り質問を待機してください。"
            )
        if status in (TurnWaitStatus.SERVER_SHUTDOWN, TurnWaitStatus.CANCELLED):
            return "待機ループを終了してください。"
        return _with_persona_directive(
            snapshot,
            "振り返りモード中です。`make_move` / `resign` は呼ばず、"
            "即座に `wait_for_turn` を呼び出して振り返り質問を待機してください。",
        )
    if snapshot.is_coaching_mode:
        if status is TurnWaitStatus.COACHING_EVENT:
            return _with_persona_directive(snapshot, _build_coaching_event_next_action(outcome))
        if status is TurnWaitStatus.CHAT_RECEIVED:
            return _with_persona_directive(
                snapshot,
                "コーチングモード中に人間から質問・メッセージ（`recent_human_messages`）が届きました。"
                "`make_move` / `resign` は絶対に呼ばず、必要に応じて読み取り専用の "
                "`analyze_position` で事実確認しつつ（未開示の段階ヒントの答えは勝手にネタバレ"
                "しないこと）、味方のコーチとして `send_chat_message` で 1〜2 文の返信を送った"
                "直後に即座に `wait_for_turn` を再呼び出ししてください。",
            )
        if status is TurnWaitStatus.GAME_RESTARTED:
            if snapshot.is_finished:
                return _with_persona_directive(
                    snapshot, _build_coaching_finished_next_action(snapshot)
                )
            return _with_persona_directive(
                snapshot,
                "コーチングモードで新規対局が開始されました。あなたは人間の隣で一緒に"
                f"将棋 BOT（{snapshot.strength_level.label_ja}）と戦う味方のコーチ専任です。"
                "`make_move` / `resign` は絶対に呼ばず、MCP クライアント側へ返答して終了せずに、"
                "必要なら `send_chat_message` でタッグ開始の挨拶・応援を送った直後に即座に "
                "`wait_for_turn` を再呼び出ししてイベントを待機してください。",
            )
        if status is TurnWaitStatus.TIMEOUT:
            return (
                "コーチング対局は継続中です。MCP クライアント側へ返答して終了せず、"
                "`make_move` / `resign` は呼ばずに即座に `wait_for_turn` を再呼び出しして"
                "待機を継続してください。"
            )
        if status is TurnWaitStatus.GAME_FINISHED:
            return _with_persona_directive(snapshot, _build_coaching_finished_next_action(snapshot))
        return "待機ループを終了してください。"

    if status is TurnWaitStatus.TURN_ARRIVED:
        return _with_persona_directive(
            snapshot,
            f"必要に応じて `analyze_position`（現在の強さ: "
            f"{snapshot.strength_level.label_ja}）で候補手・評価値・読み筋を参考に"
            "しつつ、合法手から選択して `make_move`（または `resign`）を実行し、未終局であれば"
            "ユーザーへ応答終了せず直後に `wait_for_turn` を再呼び出ししてください。",
        )
    if status is TurnWaitStatus.CHAT_RECEIVED:
        return _with_persona_directive(
            snapshot,
            "`make_move` は呼ばず、MCP クライアント側へ返答終了せずに `send_chat_message` で"
            "アプリ内へ返信した直後に即座に `wait_for_turn` を再呼び出ししてください。",
        )
    if status is TurnWaitStatus.GAME_RESTARTED:
        if snapshot.is_finished:
            return _with_persona_directive(
                snapshot,
                "新規対局は既に終局しています。`match_summary` を参考に、"
                "1〜2 文程度の簡潔な振り返り・相手への一言を `send_chat_message` で"
                "必ず 1 通送信してから待機ループを終了してください。",
            )
        if snapshot.current_participant is Participant.AGENT:
            return _with_persona_directive(
                snapshot,
                "MCP クライアント側へ返答して終了せず、初手を `make_move` で着手した直後に "
                "`wait_for_turn` を呼び出して待機を継続してください。",
            )
        return _with_persona_directive(
            snapshot,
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
            snapshot,
            "対局が終局しました。`match_summary` を参考に、"
            "1〜2 文程度の簡潔な振り返り・相手への一言を `send_chat_message` で"
            "必ず 1 通送信してから待機ループを終了してください。",
        )
    return "待機ループを終了してください。"


def serialize_captured(captured: CapturedPieces) -> dict[str, int]:
    """持ち駒を USI 駒種コード → 枚数の辞書へ変換する."""
    return {pt.value: count for pt, count in captured.to_dict().items()}


def serialize_chat_message(message: ChatMessage) -> dict[str, str | None]:
    """対話メッセージまたはシステム操作記録を構造化辞書へ変換する."""
    data: dict[str, str | None] = {
        "sender": message.sender.value,
        "sender_ja": message.sender.display_ja,
        "text": message.text,
        "timestamp": message.timestamp.isoformat(),
        "expression": message.expression.value if message.expression is not None else None,
    }
    if message.system_kind is not None:
        data["system_kind"] = message.system_kind
    return data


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
    if snapshot.is_coaching_mode:
        if result.available:
            guidance = (
                "コーチングモード用の読み取り専用解析結果（常に最高精度の松で解析・盤面は不変）です。"
                "これはあなた（キャラクター）自身の頭の中の読み（黒子データ）として扱い、"
                "発話に『将棋エンジン』『解析』『松/竹/梅の読み』『評価値（点数）』などの"
                "メタ表現は絶対に出さず、必ずキャラクター自身の読み・感覚として自然な言葉で"
                "噛み砕いて伝えてください。`make_move` / `resign` は呼ばず、未開示の段階ヒントの"
                "答えを自発的にネタバレしないでください。"
            )
            fallback_legal: list[str] = []
        else:
            guidance = (
                "内蔵将棋エンジンによる解析を利用できませんでした。"
                "コーチングモードのため `make_move` / `resign` は呼ばず、局面状況に沿って "
                "`send_chat_message` で応答した直後に `wait_for_turn` へ戻ってください。"
            )
            fallback_legal = [m.to_usi() for m in snapshot.legal_moves]
    elif result.available:
        guidance = (
            f"現在の強さ設定「{result.strength_level.label_ja}」で解析した参考候補手です。"
            "評価値・読み筋および対話の流れ・キャラクターの棋風を踏まえて最終的な一手を自ら選び、"
            "`make_move` で着手してください（`analyze_position` 自体は盤面・手番を変更しません）。"
        )
        fallback_legal = []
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
        "game_mode": snapshot.game_mode.value,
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


def serialize_agent_persona(
    persona: AgentPersona,
    *,
    game_mode: GameMode = GameMode.NORMAL,
    strength_label_ja: str | None = None,
    is_review_mode: bool = False,
) -> dict[str, Any] | None:
    """設定中 AI キャラクター情報を MCP ツール応答向け辞書へ変換する.

    標準（キャラクター指定なし）の場合は `None` を返し、キャラクター設定時は
    `id` / `name` / `roleplay_instruction` を含める。
    コーチングモード・振り返りモード時は「味方のコーチ」向け文脈を合成する。
    """
    if not persona.has_roleplay_instruction:
        return None
    if is_review_mode:
        return {
            "id": persona.persona_id,
            "name": persona.display_name,
            "role": "coach",
            "roleplay_instruction": _build_review_mode_roleplay_prefix(persona),
        }
    if game_mode is GameMode.COACHING:
        return {
            "id": persona.persona_id,
            "name": persona.display_name,
            "role": "coach",
            "roleplay_instruction": _build_coach_roleplay_prefix(
                persona,
                strength_label_ja=strength_label_ja,
            ),
        }
    return {
        "id": persona.persona_id,
        "name": persona.display_name,
        "roleplay_instruction": persona.instruction_prompt,
    }


def serialize_support_frequency(frequency: SupportFrequency) -> dict[str, str]:
    """コーチングのサポート頻度を構造化辞書へ変換する."""
    return {
        "frequency": frequency.value,
        "label_ja": frequency.display_ja,
        "summary_ja": frequency.summary_ja,
    }


def serialize_coaching_context(snapshot: GameSnapshot) -> dict[str, Any]:
    """コーチングモード専用の検証済み構造化コンテキスト辞書を生成する (CN-COACH-003〜009)."""
    state = snapshot.coaching_state if snapshot.coaching_state is not None else CoachingState()

    masked_hint: dict[str, Any] | None = None
    if state.hint_stage is not HintStage.OFF and state.staged_hint is not None:
        masked_hint = _sanitize_hint_dict(state.staged_hint.to_dict())

    masked_proactive: dict[str, Any] | None = None
    if (
        state.proactive_strategy_hint is not None
        and state.proactive_strategy_hint.stage is HintStage.STRATEGY
    ):
        masked_proactive = _sanitize_hint_dict(
            state.proactive_strategy_hint.to_dict(),
            force_strategy_only=True,
        )

    last_bot_move: dict[str, Any] | None = None
    if state.last_bot_move_usi is not None:
        last_bot_move = {
            "move_usi": state.last_bot_move_usi,
            "move_ja": state.last_bot_move_ja,
            "pv_usi": list(state.last_bot_pv_usi),
            "pv_ja": list(state.last_bot_pv_ja),
        }

    return {
        "bot_strength_level": snapshot.strength_level.value,
        "bot_strength_level_ja": snapshot.strength_level.label_ja,
        "bot_strength_level_info": serialize_strength_level(snapshot.strength_level),
        "support_frequency": snapshot.support_frequency.value,
        "support_frequency_ja": snapshot.support_frequency.display_ja,
        "support_frequency_info": serialize_support_frequency(snapshot.support_frequency),
        "bot_thinking": state.bot_thinking,
        "analyzing_move": state.analyzing_move,
        "can_undo": state.can_undo,
        "hint_stage": state.hint_stage.code,
        "hint_stage_label_ja": state.hint_stage.label_ja,
        "hint_stage_dots": state.hint_stage.dots,
        "hint": masked_hint,
        "proactive_strategy_hint": masked_proactive,
        "pending_blunder": (
            state.pending_blunder.to_dict() if state.pending_blunder is not None else None
        ),
        "chance_notice": (
            state.chance_notice.to_dict() if state.chance_notice is not None else None
        ),
        "last_bot_move": last_bot_move,
        "bot_error_message": state.bot_error_message,
        "coaching_stats": state.coaching_stats.to_dict(),
        "review_highlights": [h.to_dict() for h in state.review_highlights],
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
    elif snapshot.is_coaching_mode:
        if snapshot.coaching_state is not None and snapshot.coaching_state.has_pending_blunder:
            status = "pending_blunder"
            status_ja = "ちょっと待った！確認待ち"
        elif snapshot.current_participant is Participant.AGENT:
            status = "bot_turn"
            status_ja = "BOT の手番"
        else:
            status = "human_turn"
            status_ja = "人間の手番"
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

    is_agent_turn = (
        (not snapshot.is_review_mode)
        and (not snapshot.is_coaching_mode)
        and (not snapshot.is_finished)
        and (snapshot.current_participant is Participant.AGENT)
    )

    payload: dict[str, Any] = {
        "game_id": snapshot.game_id,
        "revision": snapshot.revision,
        "game_mode": snapshot.game_mode.value,
        "game_mode_ja": snapshot.game_mode.display_ja,
        "support_frequency": snapshot.support_frequency.value,
        "support_frequency_ja": snapshot.support_frequency.display_ja,
        "status": status,
        "status_ja": status_ja,
        "turn": pos.turn.value,
        "turn_ja": pos.turn.display_ja,
        "human_turn": snapshot.human_turn.value,
        "agent_turn": snapshot.agent_turn.value,
        "current_participant": snapshot.current_participant.value,
        "is_agent_turn": is_agent_turn,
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
        "agent_persona": serialize_agent_persona(
            snapshot.effective_persona,
            game_mode=snapshot.game_mode,
            strength_label_ja=snapshot.strength_level.label_ja,
            is_review_mode=snapshot.is_review_mode,
        ),
        "strength_level": snapshot.strength_level.value,
        "strength_level_ja": snapshot.strength_level.label_ja,
        "strength_level_info": serialize_strength_level(snapshot.strength_level),
        "next_action": build_game_state_next_action(snapshot),
    }
    if snapshot.is_review_mode:
        payload["is_review_mode"] = True
    if snapshot.is_coaching_mode:
        payload["coaching_context"] = serialize_coaching_context(snapshot)
    return payload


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
    """非合法手・手番違反・終局後着手・コーチング時着手のガイド付き拒否ペイロードを生成する."""
    legal = [m.to_usi() for m in snapshot.legal_moves]
    return {
        "accepted": False,
        "error_code": error_code,
        "reason": reason,
        "attempted_move": attempted_move,
        "legal_moves": legal,
        "legal_moves_count": len(legal),
        "next_action": build_game_state_next_action(snapshot),
        "game_state": serialize_game_state(snapshot),
    }


def serialize_resign_rejection(
    snapshot: GameSnapshot,
    *,
    error_code: str,
    reason: str,
) -> dict[str, Any]:
    """終局後投了・コーチング時投了の拒否ペイロードを生成する (CN-COACH-INV-003)."""
    return {
        "accepted": False,
        "error_code": error_code,
        "reason": reason,
        "next_action": build_game_state_next_action(snapshot),
        "game_state": serialize_game_state(snapshot),
    }


def serialize_wait_outcome(outcome: TurnWaitOutcome) -> dict[str, Any]:
    """手番・コーチングイベント待機結果を構造化辞書へ変換する (CN-MCP-005/006/008, CN-COACH-003)."""
    snapshot = outcome.snapshot
    legal = [m.to_usi() for m in snapshot.legal_moves]
    match_summary = _serialize_match_summary(snapshot)
    payload: dict[str, Any] = {
        "status": outcome.status.value,
        "reason": outcome.reason,
        "game_mode": snapshot.game_mode.value,
        "support_frequency": snapshot.support_frequency.value,
        "match_summary": match_summary,
        "agent_persona": serialize_agent_persona(
            snapshot.effective_persona,
            game_mode=snapshot.game_mode,
            strength_label_ja=snapshot.strength_level.label_ja,
            is_review_mode=snapshot.is_review_mode,
        ),
        "strength_level": snapshot.strength_level.value,
        "strength_level_ja": snapshot.strength_level.label_ja,
        "next_action": _build_wait_outcome_next_action(outcome),
        "game_state": serialize_game_state(
            snapshot,
            _match_summary=match_summary,
            _match_summary_provided=True,
        ),
        "legal_moves": legal,
        "legal_moves_count": len(legal),
        "recent_human_messages": [serialize_chat_message(m) for m in outcome.recent_human_messages],
    }
    if outcome.status is TurnWaitStatus.COACHING_EVENT or outcome.coaching_event_type is not None:
        payload["coaching_event_type"] = (
            outcome.coaching_event_type.value if outcome.coaching_event_type is not None else None
        )
        payload["coaching_payload"] = _sanitize_coaching_payload(
            outcome.coaching_event_type,
            outcome.coaching_payload,
        )
    if outcome.status is TurnWaitStatus.REVIEW_QUESTION or outcome.review_question is not None:
        payload["review_mode"] = True
        payload["review_question"] = (
            serialize_review_question(outcome.review_question)
            if outcome.review_question is not None
            else None
        )
    if snapshot.is_coaching_mode and snapshot.is_finished and snapshot.coaching_state is not None:
        payload["coaching_stats"] = snapshot.coaching_state.coaching_stats.to_dict()
        payload["review_highlights"] = [
            h.to_dict() for h in snapshot.coaching_state.review_highlights
        ]
    return payload
