"""スレッド安全な対局進行・対話履歴・自動手番待機アプリケーションサービス."""

from __future__ import annotations

import logging
import math
import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime

from shogi_mcp.application.events import (
    DEFAULT_RECENT_MOVES_LIMIT,
    GameEvent,
    GameEventKind,
    GameSnapshot,
    MatchSummary,
    TurnWaitOutcome,
    TurnWaitStatus,
    build_match_summary,
)
from shogi_mcp.application.persona import (
    AgentPersona,
    get_default_persona,
    infer_expression_from_context,
)
from shogi_mcp.domain import (
    ChatMessage,
    Game,
    GameAlreadyFinishedError,
    GameInProgressError,
    Move,
    NotYourTurnError,
    Participant,
    PersonaExpression,
    PieceType,
    Turn,
    format_board_human,
    format_move_ja,
    is_in_check,
    position_to_sfen,
)
from shogi_mcp.engine import (
    DEFAULT_ANALYSIS_TIMEOUT_SEC,
    DEFAULT_STRENGTH_LEVEL,
    EngineAnalysisResult,
    EngineAnalyzer,
    StrengthLevel,
    UsiEngineClient,
)

logger = logging.getLogger(__name__)

GameEventListener = Callable[[GameEvent], None]


class GameApplicationService:
    """GUI と MCP サーバの双方から安全に共有される対局管理サービス.

    - `RLock` + `Condition` により二重着手や並行競合を排除する。
    - イベントはロック内で FIFO キューへ登録し、単一ドレインループでロック外直列配信することで
      デッドロックと配信順序逆転の双方を防止する。
    """

    def __init__(
        self,
        *,
        initial_human_turn: Turn = Turn.SENTE,
        initial_persona: AgentPersona | None = None,
        initial_strength_level: StrengthLevel = DEFAULT_STRENGTH_LEVEL,
        engine_analyzer: EngineAnalyzer | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._turn_cond = threading.Condition(self._lock)
        self._game_id = 1
        self._revision = 0
        self._game = Game.new_game(human_turn=initial_human_turn)
        self._agent_persona: AgentPersona = (
            initial_persona if initial_persona is not None else get_default_persona()
        )
        self._strength_level: StrengthLevel = StrengthLevel.from_raw(
            initial_strength_level,
            default=DEFAULT_STRENGTH_LEVEL,
        )
        self._engine_analyzer: EngineAnalyzer = (
            engine_analyzer if engine_analyzer is not None else UsiEngineClient()
        )
        self._chat_messages: list[ChatMessage] = []
        self._agent_seen_chat_index = 0
        self._last_human_move_was_check = False
        self._last_human_move_captured_major = False
        self._last_human_move_promoted = False
        self._listeners: list[GameEventListener] = []
        self._event_queue: deque[GameEvent] = deque()
        self._dispatching = False
        self._shutdown = False

    def subscribe(self, listener: GameEventListener) -> Callable[[], None]:
        """状態変化イベントの購読を登録し、購読解除関数を返す."""
        with self._lock:
            self._listeners.append(listener)

        def unsubscribe() -> None:
            with self._lock:
                if listener in self._listeners:
                    self._listeners.remove(listener)

        return unsubscribe

    def _build_snapshot_locked(self) -> GameSnapshot:
        pos = self._game.position
        return GameSnapshot(
            game_id=self._game_id,
            revision=self._revision,
            position=pos,
            sfen=position_to_sfen(pos),
            board_text=format_board_human(pos),
            human_turn=self._game.human_turn,
            agent_turn=self._game.agent_turn,
            current_participant=self._game.current_participant,
            last_move=self._game.last_move,
            move_history=tuple(self._game.move_history),
            legal_moves=self._game.legal_moves(),
            result=self._game.result,
            chat_messages=tuple(self._chat_messages),
            agent_persona=self._agent_persona,
            strength_level=self._strength_level,
        )

    def _enqueue_locked(self, events: list[GameEvent]) -> None:
        """ロック保持中にイベントを FIFO キューへ積む."""
        self._event_queue.extend(events)

    def _drain_events(self) -> None:
        """FIFO キュー内のイベントを単一ドレインループでロック外直列配信する."""
        with self._lock:
            if self._dispatching:
                return
            self._dispatching = True

        try:
            while True:
                with self._lock:
                    if not self._event_queue:
                        self._dispatching = False
                        return
                    event = self._event_queue.popleft()
                    listeners = tuple(self._listeners)

                for listener in listeners:
                    try:
                        listener(event)
                    except Exception:
                        logger.exception("GameEventListener で例外が発生しました: %s", event.kind)
        except BaseException:
            with self._lock:
                self._dispatching = False
            raise

    def get_snapshot(self) -> GameSnapshot:
        """現在の対局スナップショットをスレッド安全に取得する."""
        with self._lock:
            return self._build_snapshot_locked()

    def get_match_summary(
        self,
        *,
        recent_moves_limit: int = DEFAULT_RECENT_MOVES_LIMIT,
    ) -> MatchSummary | None:
        """終局済み対局の軽量サマリーを非破壊・スレッド安全に取得する."""
        snapshot = self.get_snapshot()
        return build_match_summary(snapshot, recent_moves_limit=recent_moves_limit)

    def get_persona(self) -> AgentPersona:
        """現在設定されている AI エージェントキャラクターをスレッド安全に取得する."""
        with self._lock:
            return self._agent_persona

    def set_persona(self, persona: AgentPersona) -> GameSnapshot:
        """AI エージェントキャラクターを更新し `PERSONA_CHANGED` イベントを配信する.

        盤面・持ち駒・手番・手数・対局結果・対話履歴には一切干渉しない
        (CN-DOM-INV-005, CN-APP-INV-003)。
        """
        with self._lock:
            self._agent_persona = persona
            self._revision += 1
            snapshot = self._build_snapshot_locked()
            self._enqueue_locked([GameEvent(kind=GameEventKind.PERSONA_CHANGED, snapshot=snapshot)])

        self._drain_events()
        return snapshot

    def get_strength_level(self) -> StrengthLevel:
        """現在設定されている AI 強さレベル（梅・竹・松）をスレッド安全に取得する."""
        with self._lock:
            return self._strength_level

    def set_strength_level(self, level: StrengthLevel | str) -> GameSnapshot:
        """AI 強さレベルを更新し `STRENGTH_LEVEL_CHANGED` イベントを配信する.

        進行中の盤面・持ち駒・手番・手数・対局結果・対話履歴には一切干渉しない
        (CN-PLAY-008, CN-PLAY-INV-004)。
        """
        resolved = StrengthLevel.from_raw(level, default=DEFAULT_STRENGTH_LEVEL)
        with self._lock:
            self._strength_level = resolved
            self._revision += 1
            snapshot = self._build_snapshot_locked()
            self._enqueue_locked(
                [GameEvent(kind=GameEventKind.STRENGTH_LEVEL_CHANGED, snapshot=snapshot)]
            )

        self._drain_events()
        return snapshot

    def analyze_current_position(
        self,
        *,
        multi_pv: int = 3,
        movetime_ms: int | None = None,
        timeout_sec: float = DEFAULT_ANALYSIS_TIMEOUT_SEC,
    ) -> tuple[GameSnapshot, EngineAnalysisResult]:
        """現在局面を読み取り専用で内蔵将棋エンジン解析する (CN-MCP-009, CN-MCP-INV-005).

        スナップショット取得直後にロックを解放して解析を実行するため、
        GUI 操作やチャット・手番制御を一切ブロックしない (CN-ENG-INV-002)。
        """
        with self._lock:
            snapshot = self._build_snapshot_locked()
            level = self._strength_level
            analyzer = self._engine_analyzer
            is_shutdown = self._shutdown

        if is_shutdown:
            return snapshot, EngineAnalysisResult(
                available=False,
                strength_level=level,
                error_code="server_shutdown",
                error_message="アプリケーション終了中のため局面解析を中止しました。",
            )

        try:
            result = analyzer.analyze(
                snapshot.position,
                strength_level=level,
                multi_pv=multi_pv,
                movetime_ms=movetime_ms,
                timeout_sec=timeout_sec,
            )
        except Exception as exc:
            logger.exception("局面解析中に予期しない例外が発生しました。")
            result = EngineAnalysisResult(
                available=False,
                strength_level=level,
                error_code="engine_error",
                error_message=f"内蔵将棋エンジンの解析でエラーが発生しました: {exc}",
            )
        return snapshot, result

    def cancel_engine_analysis(self) -> None:
        """進行中のエンジン解析を安全に中断する (CN-ENG-004, CN-ENG-INV-004)."""
        try:
            self._engine_analyzer.cancel_current_analysis()
        except Exception:
            logger.exception("エンジン解析の中断要求に失敗しました。")

    def is_game_in_progress(self) -> bool:
        """1 手以上進行中かつ未終局の対局が存在する場合 True を返す."""
        with self._lock:
            return (not self._game.is_finished) and len(self._game.move_history) > 0

    def is_shutdown(self) -> bool:
        """サービスがシャットダウン済みであれば True を返す."""
        with self._lock:
            return self._shutdown

    def start_new_game(
        self,
        *,
        human_turn: Turn = Turn.SENTE,
        force: bool = False,
        clear_chat: bool = True,
    ) -> GameSnapshot:
        """平手初期局面で新規対局を開始する (CN-RULE-001, CN-APP-INV-003).

        対局途中（1 手以上進行中かつ未終局）で `force=False` の場合は
        `GameInProgressError` を送出し、進行中の対局状態を破壊しない。
        """
        with self._lock:
            if (not force) and (not self._game.is_finished) and len(self._game.move_history) > 0:
                raise GameInProgressError()

            self._game_id += 1
            self._revision += 1
            self._game = Game.new_game(human_turn=human_turn)
            self._last_human_move_was_check = False
            self._last_human_move_captured_major = False
            self._last_human_move_promoted = False
            if clear_chat:
                self._chat_messages.clear()
                self._agent_seen_chat_index = 0
            else:
                self._agent_seen_chat_index = len(self._chat_messages)
            snapshot = self._build_snapshot_locked()
            self._enqueue_locked([GameEvent(kind=GameEventKind.GAME_STARTED, snapshot=snapshot)])
            self._turn_cond.notify_all()
            analyzer = self._engine_analyzer

        try:
            analyzer.notify_new_game()
        except Exception:
            logger.exception("新規対局時のエンジンリセットに失敗しました。")

        self._drain_events()
        return snapshot

    def apply_move(
        self,
        participant: Participant,
        move_or_usi: Move | str,
        *,
        comment: str | None = None,
        expression: PersonaExpression | str | None = None,
    ) -> GameSnapshot:
        """指定参加者の指し手を検証・適用し、任意コメントを同時記録する.

        - 排他ロックにより同時着手競合での二重着手・不整合を防止する (CN-MCP-INV-003)。
        - 終局・手番検証を先に評価したうえで USI 解析・合法手適用を行う。
        - 非合法手・手番違反・終局後の着手は例外を送出し、局面・対話履歴を一切変更しない。
        """
        trimmed_comment = comment.strip() if comment is not None else ""

        with self._lock:
            if self._game.is_finished:
                raise GameAlreadyFinishedError()
            if participant is not self._game.current_participant:
                raise NotYourTurnError(
                    f"現在は {self._game.current_participant.display_ja}"
                    f"（{self._game.position.turn.display_ja}）の手番です。"
                )

            move = Move.from_usi(move_or_usi) if isinstance(move_or_usi, str) else move_or_usi
            captured_before = self._game.position.board.get(move.to_square)
            captured_major = captured_before is not None and captured_before.piece_type in (
                PieceType.ROOK,
                PieceType.BISHOP,
            )

            self._game.make_move(move, participant=participant)
            gave_check = is_in_check(self._game.position.board, self._game.position.turn)

            added_chat: ChatMessage | None = None
            if trimmed_comment:
                resolved_expr: PersonaExpression | None = None
                if participant is Participant.AGENT:
                    resolved_expr = infer_expression_from_context(
                        explicit_expression=expression,
                        persona=self._agent_persona,
                        result=self._game.result,
                        human_turn=self._game.human_turn,
                        move_number=self._game.position.move_number,
                        is_agent_move=True,
                        agent_gave_check=gave_check,
                        human_last_move_was_check=self._last_human_move_was_check,
                        human_last_move_captured_major=self._last_human_move_captured_major,
                        human_last_move_promoted=self._last_human_move_promoted,
                    )
                added_chat = ChatMessage(
                    sender=participant,
                    text=trimmed_comment,
                    timestamp=datetime.now(UTC),
                    move_usi=move.to_usi(),
                    move_ja=format_move_ja(move, self._game.position),
                    expression=resolved_expr,
                )
                self._chat_messages.append(added_chat)

            if participant is Participant.HUMAN:
                self._last_human_move_was_check = gave_check
                self._last_human_move_captured_major = captured_major
                self._last_human_move_promoted = move.promote
            else:
                self._last_human_move_was_check = False
                self._last_human_move_captured_major = False
                self._last_human_move_promoted = False

            self._revision += 1
            snapshot = self._build_snapshot_locked()

            events: list[GameEvent] = [
                GameEvent(
                    kind=GameEventKind.MOVE_APPLIED,
                    snapshot=snapshot,
                    move=move,
                    chat_message=added_chat,
                )
            ]
            if added_chat is not None:
                events.append(
                    GameEvent(
                        kind=GameEventKind.CHAT_ADDED,
                        snapshot=snapshot,
                        chat_message=added_chat,
                    )
                )
            if snapshot.is_finished:
                events.append(GameEvent(kind=GameEventKind.GAME_FINISHED, snapshot=snapshot))

            self._enqueue_locked(events)
            self._turn_cond.notify_all()

        self._drain_events()
        return snapshot

    def resign(
        self,
        participant: Participant,
        *,
        comment: str | None = None,
        expression: PersonaExpression | str | None = None,
    ) -> GameSnapshot:
        """指定参加者の投了を処理し、終局を確定する (CN-RULE-008, CN-RULE-INV-004)."""
        trimmed_comment = comment.strip() if comment is not None else ""

        with self._lock:
            self._game.resign(participant)

            added_chat: ChatMessage | None = None
            if trimmed_comment:
                resolved_expr: PersonaExpression | None = None
                if participant is Participant.AGENT:
                    resolved_expr = infer_expression_from_context(
                        explicit_expression=expression,
                        persona=self._agent_persona,
                        result=self._game.result,
                        human_turn=self._game.human_turn,
                        move_number=self._game.position.move_number,
                    )
                added_chat = ChatMessage(
                    sender=participant,
                    text=trimmed_comment,
                    timestamp=datetime.now(UTC),
                    expression=resolved_expr,
                )
                self._chat_messages.append(added_chat)

            self._revision += 1
            snapshot = self._build_snapshot_locked()

            events: list[GameEvent] = []
            if added_chat is not None:
                events.append(
                    GameEvent(
                        kind=GameEventKind.CHAT_ADDED,
                        snapshot=snapshot,
                        chat_message=added_chat,
                    )
                )
            events.append(GameEvent(kind=GameEventKind.GAME_FINISHED, snapshot=snapshot))

            self._enqueue_locked(events)
            self._turn_cond.notify_all()

        self._drain_events()
        return snapshot

    def send_chat(
        self,
        participant: Participant,
        text: str,
        *,
        expression: PersonaExpression | str | None = None,
    ) -> ChatMessage:
        """対話メッセージを送信する (CN-DOM-INV-005).

        対話履歴のみを更新し、局面・持ち駒・手番・手数・対局結果には一切触れない。
        """
        cleaned = text.strip()
        if not cleaned:
            raise ValueError("空の対話メッセージは送信できません。")

        with self._lock:
            resolved_expr: PersonaExpression | None = None
            if participant is Participant.AGENT:
                resolved_expr = infer_expression_from_context(
                    explicit_expression=expression,
                    persona=self._agent_persona,
                    result=self._game.result,
                    human_turn=self._game.human_turn,
                    move_number=self._game.position.move_number,
                    is_agent_move=False,
                    human_last_move_was_check=self._last_human_move_was_check,
                    human_last_move_captured_major=self._last_human_move_captured_major,
                    human_last_move_promoted=self._last_human_move_promoted,
                )
            msg = ChatMessage(
                sender=participant,
                text=cleaned,
                timestamp=datetime.now(UTC),
                expression=resolved_expr,
            )
            self._chat_messages.append(msg)
            self._revision += 1
            snapshot = self._build_snapshot_locked()
            self._enqueue_locked(
                [
                    GameEvent(
                        kind=GameEventKind.CHAT_ADDED,
                        snapshot=snapshot,
                        chat_message=msg,
                    )
                ]
            )
            if participant is Participant.HUMAN:
                self._turn_cond.notify_all()

        self._drain_events()
        return msg

    def get_chat_messages(self, *, limit: int | None = None) -> tuple[ChatMessage, ...]:
        """対話履歴を時系列順で取得する（limit 指定時は直近 limit 件）."""
        with self._lock:
            if limit is None:
                return tuple(self._chat_messages)
            if limit <= 0:
                return ()
            return tuple(self._chat_messages[-limit:])

    def wait_for_agent_turn(
        self,
        *,
        timeout: float | None = None,
        expected_game_id: int | None = None,
        cancel_event: threading.Event | None = None,
    ) -> TurnWaitOutcome:
        """エージェントの手番到来・人間チャット受信・終局・新規対局・終了まで待機する.

        - 人間の着手後またはエージェント先手開始時に自動で手番到来を返す (CN-MCP-005, CN-MCP-006)。
        - 人間の手番中に人間から新規対話メッセージが届いた場合、手番を変えずに
          `TurnWaitStatus.CHAT_RECEIVED` と未読メッセージ一覧を即時返却する。
        - 終局・新規対局開始・シャットダウン・キャンセル時にハングせず理由付きで安全解除する。
        """
        if timeout is not None and (not math.isfinite(timeout) or timeout < 0):
            raise ValueError(f"timeout は 0 以上の有限数値である必要があります: {timeout}")

        deadline = None if timeout is None else (time.monotonic() + timeout)

        with self._lock:
            start_game_id = expected_game_id if expected_game_id is not None else self._game_id

            while True:
                if self._shutdown:
                    return TurnWaitOutcome(
                        status=TurnWaitStatus.SERVER_SHUTDOWN,
                        snapshot=self._build_snapshot_locked(),
                        reason="アプリケーション／MCP サーバの終了により待機を解除しました。",
                    )

                if cancel_event is not None and cancel_event.is_set():
                    return TurnWaitOutcome(
                        status=TurnWaitStatus.CANCELLED,
                        snapshot=self._build_snapshot_locked(),
                        reason="待機リクエストがキャンセルされたため安全に解除しました。",
                    )

                if self._game_id != start_game_id:
                    self._agent_seen_chat_index = len(self._chat_messages)
                    snap = self._build_snapshot_locked()
                    recent_human = tuple(
                        m for m in snap.chat_messages if m.sender is Participant.HUMAN
                    )
                    if snap.is_finished:
                        assert snap.result is not None
                        reason = (
                            f"新規対局が開始され既に終局しています: {snap.result.summary_ja} "
                            "必要に応じて `send_chat_message` で感想を送ったあと待機ループを"
                            "終了してください。"
                        )
                    elif snap.current_participant is Participant.AGENT:
                        reason = (
                            "新規対局が開始され、エージェントの先手番になりました。"
                            "ユーザーへ応答して終了せず、初手を `make_move` で着手したあと、"
                            "続けて `wait_for_turn` を呼び出して待機へ戻ってください。"
                        )
                    else:
                        reason = (
                            "新規対局が開始され、人間の手番になりました。"
                            "待機を終了してユーザーへ返答せず、必要なら `send_chat_message` で"
                            "挨拶したうえで即座に `wait_for_turn` を再呼び出しして"
                            "人間の初手を待機してください。"
                        )
                    return TurnWaitOutcome(
                        status=TurnWaitStatus.GAME_RESTARTED,
                        snapshot=snap,
                        reason=reason,
                        recent_human_messages=recent_human,
                    )

                if self._game.is_finished:
                    self._agent_seen_chat_index = len(self._chat_messages)
                    snap = self._build_snapshot_locked()
                    assert snap.result is not None
                    return TurnWaitOutcome(
                        status=TurnWaitStatus.GAME_FINISHED,
                        snapshot=snap,
                        reason=f"対局が終局しました: {snap.result.summary_ja}",
                    )

                if self._game.current_participant is Participant.AGENT:
                    snap = self._build_snapshot_locked()
                    new_human = tuple(
                        m
                        for m in self._chat_messages[self._agent_seen_chat_index :]
                        if m.sender is Participant.HUMAN
                    )
                    self._agent_seen_chat_index = len(self._chat_messages)
                    if not new_human:
                        past_human = [
                            m for m in self._chat_messages if m.sender is Participant.HUMAN
                        ]
                        new_human = (past_human[-1],) if past_human else ()
                    return TurnWaitOutcome(
                        status=TurnWaitStatus.TURN_ARRIVED,
                        snapshot=snap,
                        reason=(
                            "エージェントの手番です。合法手から次の指し手を選んで"
                            " `make_move`（または `resign`）を実行し、未終局であれば"
                            "ユーザーへ応答終了せず即座に `wait_for_turn` を呼び出して"
                            "次の手番を待機してください。"
                        ),
                        recent_human_messages=new_human,
                    )

                unread_human = tuple(
                    m
                    for m in self._chat_messages[self._agent_seen_chat_index :]
                    if m.sender is Participant.HUMAN
                )
                if unread_human:
                    self._agent_seen_chat_index = len(self._chat_messages)
                    return TurnWaitOutcome(
                        status=TurnWaitStatus.CHAT_RECEIVED,
                        snapshot=self._build_snapshot_locked(),
                        reason=(
                            "人間の手番中に人間から新しい対話メッセージが届きました。"
                            "現在は人間の手番のため `make_move` は呼ばず、"
                            "MCP クライアント側へ返答終了せずに `send_chat_message` で"
                            "アプリ内へ返答したあと、即座に `wait_for_turn` を"
                            "再呼び出しして手番を待機してください。"
                        ),
                        recent_human_messages=unread_human,
                    )

                wait_slice: float | None
                if deadline is not None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return TurnWaitOutcome(
                            status=TurnWaitStatus.TIMEOUT,
                            snapshot=self._build_snapshot_locked(),
                            reason=(
                                "手番待機がタイムアウトしましたが対局は継続中です。"
                                "待機を終了してユーザーへ返答せず、即座に `wait_for_turn` を"
                                "再呼び出しして待機を継続してください。"
                            ),
                        )
                    wait_slice = min(remaining, 0.1) if cancel_event is not None else remaining
                else:
                    wait_slice = 0.1 if cancel_event is not None else None

                self._turn_cond.wait(timeout=wait_slice)

    def shutdown(self) -> None:
        """終了状態へ遷移し、待機スレッド解除とエンジン子プロセス回収を行う."""
        with self._lock:
            if self._shutdown:
                return
            self._shutdown = True
            self._revision += 1
            snapshot = self._build_snapshot_locked()
            self._enqueue_locked([GameEvent(kind=GameEventKind.SHUTDOWN, snapshot=snapshot)])
            self._turn_cond.notify_all()
            analyzer = self._engine_analyzer

        try:
            analyzer.close()
        except Exception:
            logger.exception("終了時のエンジン子プロセス回収に失敗しました。")

        self._drain_events()
