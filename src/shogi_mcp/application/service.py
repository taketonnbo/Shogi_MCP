"""スレッド安全な対局進行・対話履歴・自動手番待機アプリケーションサービス."""

from __future__ import annotations

import logging
import math
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from shogi_mcp.application import coaching_actions
from shogi_mcp.application.coaching import (
    DEFAULT_SUPPORT_FREQUENCY,
    CoachingAnalyzer,
    HintStage,
    SupportFrequency,
    get_support_policy,
)
from shogi_mcp.application.coaching_coordinator import (
    DEFAULT_BOT_MIN_MOVE_DELAY_SEC,
    CoachingCoordinator,
    safe_analyze,
)
from shogi_mcp.application.coaching_runtime import (
    STALE_POSITION_EVENT_TYPES,
    CoachingRuntimeState,
    build_coaching_wait_reason,
)
from shogi_mcp.application.coaching_settings import (
    DEFAULT_COACH_STRENGTH_LEVEL,
    CoachingSettings,
    CoachingSettingsStore,
)
from shogi_mcp.application.events import (
    DEFAULT_RECENT_MOVES_LIMIT,
    CoachingActionNotAllowedError,
    GameEvent,
    GameEventKind,
    GameSnapshot,
    MatchSummary,
    ReviewQuestion,
    ReviewResponse,
    TurnWaitOutcome,
    TurnWaitStatus,
    build_match_summary,
)
from shogi_mcp.application.history_store import (
    MatchHistoryEntry,
    MatchHistoryRecord,
    MatchHistoryRepository,
    MatchHistorySaveResult,
    MatchHistorySource,
)
from shogi_mcp.application.persona import (
    AgentPersona,
    get_default_persona,
    infer_expression_from_context,
)
from shogi_mcp.application.review_models import MoveReviewItem, ReviewQuestionKind
from shogi_mcp.domain import (
    DEFAULT_GAME_MODE,
    ChatMessage,
    Game,
    GameAlreadyFinishedError,
    GameEndReason,
    GameInProgressError,
    GameMode,
    KifHeader,
    Move,
    NotYourTurnError,
    Participant,
    PersonaExpression,
    PieceType,
    Position,
    Turn,
    decode_kif_bytes,
    export_kif,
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
_MAX_PENDING_REVIEW_QUESTIONS = 16
_REVIEW_WAIT_REASON = (
    "振り返りモード中に人間から質問が届きました。"
    "`review_question` の検証済み事実データ（対象手数・SFEN・実戦手・推奨手・"
    "評価値差・短い読み筋・詰み有無）のみに基づき、固定の原因ラベルを捏造せず、"
    "将棋エンジン／解析／評価値数値等の裏側・メタ用語を口に出さず、"
    "キャラクター自身の言葉として 1〜2 文で分かりやすく回答してください。"
    "振り返り中のため `make_move` / `resign` は絶対に呼ばず、"
    "`send_chat_message` で回答を送った直後に `wait_for_turn` を再呼び出しして"
    "待機を継続してください。"
)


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
        initial_game_mode: GameMode = DEFAULT_GAME_MODE,
        initial_support_frequency: SupportFrequency | None = None,
        coaching_settings_store: CoachingSettingsStore | None = None,
        coaching_analyzer: CoachingAnalyzer | None = None,
        coach_strength_level: StrengthLevel | None = None,
        history_repository: MatchHistoryRepository | None = None,
        auto_start_bot: bool = True,
        bot_min_move_delay_sec: float = DEFAULT_BOT_MIN_MOVE_DELAY_SEC,
    ) -> None:
        self._lock = threading.RLock()
        self._turn_cond = threading.Condition(self._lock)
        self._game_id = 1
        self._revision = 0
        self._coaching_generation = 0
        self._history_repository: MatchHistoryRepository | None = history_repository
        self._last_saved_history_game_id: int = 0
        self._pending_history_save_game_ids: set[int] = set()

        resolved_mode = GameMode.from_raw(initial_game_mode, default=DEFAULT_GAME_MODE)
        self._coaching_settings_store = coaching_settings_store
        loaded = self._load_coaching_settings_safe(coaching_settings_store)
        self._support_frequency: SupportFrequency = (
            SupportFrequency.from_raw(initial_support_frequency, default=DEFAULT_SUPPORT_FREQUENCY)
            if initial_support_frequency is not None
            else loaded.support_frequency
        )
        # コーチ側の解析強さ（ヒント・悪手検知・おまかせ・MCP 局面確認）は常に松（最大）固定
        _ = coach_strength_level
        self._coach_strength_level: StrengthLevel = DEFAULT_COACH_STRENGTH_LEVEL
        self._last_human_turn: Turn = loaded.last_human_turn
        self._bot_min_move_delay_sec: float = max(0.0, float(bot_min_move_delay_sec))

        self._game = Game.new_game(human_turn=initial_human_turn, mode=resolved_mode)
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
        self._coaching_analyzer: CoachingAnalyzer = (
            coaching_analyzer
            if coaching_analyzer is not None
            else CoachingAnalyzer(self._engine_analyzer)
        )
        self._coaching = CoachingRuntimeState()
        self._coordinator = CoachingCoordinator(self)
        self._chat_messages: list[ChatMessage] = []
        self._agent_seen_chat_index = 0
        self._review_mode_active = False
        self._current_review_context: dict[str, object] | None = None
        self._review_advisor_persona: AgentPersona | None = None
        self._pending_review_questions: deque[ReviewQuestion] = deque(
            maxlen=_MAX_PENDING_REVIEW_QUESTIONS
        )
        self._active_review_questions: deque[tuple[str, int]] = deque(
            maxlen=_MAX_PENDING_REVIEW_QUESTIONS
        )
        self._review_question_seq = 0
        self._review_responses: list[ReviewResponse] = []
        self._last_human_move_was_check = False
        self._last_human_move_captured_major = False
        self._last_human_move_promoted = False
        self._listeners: list[GameEventListener] = []
        self._event_queue: deque[GameEvent] = deque()
        self._dispatching = False
        self._shutdown = False

        if (
            auto_start_bot
            and resolved_mode is GameMode.COACHING
            and self._game.current_participant is Participant.AGENT
            and not self._game.is_finished
        ):
            self._coaching.bot_thinking = True
            self._coordinator.spawn_bot_turn(
                expected_game_id=self._game_id,
                expected_generation=self._coaching_generation,
                expected_move_count=0,
                analysis_before_bot=None,
            )

    @staticmethod
    def _load_coaching_settings_safe(store: CoachingSettingsStore | None) -> CoachingSettings:
        if store is None:
            return CoachingSettings()
        try:
            return store.load()
        except Exception:
            logger.warning("コーチング設定ストアの読込に失敗したため既定値を使用します。")
            return CoachingSettings()

    def _persist_coaching_settings_safe(self, settings: CoachingSettings) -> None:
        store = self._coaching_settings_store
        if store is None:
            return
        try:
            store.save(settings)
        except Exception:
            logger.warning("コーチング設定の永続化に失敗しました。")

    def _begin_history_save_locked(self, snapshot: GameSnapshot) -> bool:
        """終局スナップショットの履歴保存を予約し、呼び出し元が保存を担うべきなら True を返す.

        予約中は `_pending_history_save_game_ids` により `GAME_FINISHED` の先行配信および
        `wait_for_agent_turn` の保存完了前起床を抑制する。
        """
        if snapshot.result is None or self._history_repository is None:
            return False
        if (
            snapshot.game_id in self._pending_history_save_game_ids
            or snapshot.game_id <= self._last_saved_history_game_id
        ):
            return False
        self._last_saved_history_game_id = snapshot.game_id
        self._pending_history_save_game_ids.add(snapshot.game_id)
        return True

    def _persist_finished_game_safe(
        self,
        snapshot: GameSnapshot,
        *,
        already_reserved: bool = False,
    ) -> None:
        """終局スナップショットをロック外で非破壊に履歴ストアへ自動保存する."""
        if snapshot.result is None:
            return
        with self._lock:
            repo = self._history_repository
            if repo is None:
                self._pending_history_save_game_ids.discard(snapshot.game_id)
                self._turn_cond.notify_all()
                return
            if not already_reserved and not self._begin_history_save_locked(snapshot):
                return

        try:
            played_at = datetime.now(UTC)
            is_coaching = snapshot.game_mode is GameMode.COACHING
            source = MatchHistorySource.COACHING if is_coaching else MatchHistorySource.NORMAL
            opponent_name = (
                f"将棋BOT（{snapshot.strength_level.short_ja}）"
                if is_coaching
                else snapshot.agent_persona.display_name
            )
            if snapshot.human_turn is Turn.SENTE:
                sente_name, gote_name = "あなた", opponent_name
            else:
                sente_name, gote_name = opponent_name, "あなた"
            event_name = "Shogi_MCP コーチング" if is_coaching else "Shogi_MCP 対局"
            header = KifHeader(
                sente_name=sente_name,
                gote_name=gote_name,
                handicap="平手",
                event=event_name,
                start_datetime=played_at.astimezone().strftime("%Y/%m/%d %H:%M:%S"),
            )
            result = snapshot.result
            is_out_of_turn_resign = (
                result.reason is GameEndReason.RESIGNATION
                and result.winner is not snapshot.position.turn.opponent
            )
            if is_out_of_turn_resign:
                # KIF 仕様の厳格検証と整合させるため本体は result=None＋コメントで保存する。
                # index.json 破損後の再スキャン復旧時は result_summary_ja が「中断・未終局」になる。
                kif_text = export_kif(
                    snapshot.move_history,
                    header=header,
                    result=None,
                    comments={len(snapshot.move_history): f"{result.summary_ja}（相手手番中投了）"},
                    include_comments=True,
                )
            else:
                kif_text = export_kif(
                    snapshot.move_history,
                    header=header,
                    result=result,
                    include_comments=True,
                )
            repo.save_record(
                kif_text=kif_text,
                source=source,
                played_at=played_at,
                human_turn=snapshot.human_turn,
                persona_id=snapshot.agent_persona.persona_id,
                strength_level=snapshot.strength_level,
                result_override=result if is_out_of_turn_resign else None,
                allow_duplicate=True,
            )
        except Exception:
            logger.warning(
                "終局対局履歴の自動保存に失敗しました（対局進行には影響しません）。",
                exc_info=True,
            )
        finally:
            with self._lock:
                self._pending_history_save_game_ids.discard(snapshot.game_id)
                self._turn_cond.notify_all()

    def get_latest_history_entry(
        self,
        *,
        source: MatchHistorySource | None = None,
    ) -> MatchHistoryEntry | None:
        """直前の対局履歴メタデータ 1 件を取得する."""
        repo = self._history_repository
        if repo is None:
            return None
        return repo.get_latest(source=source)

    def get_history_count(self, *, source: MatchHistorySource | None = None) -> int:
        """保存済みの対局履歴件数を取得する."""
        repo = self._history_repository
        if repo is None:
            return 0
        return repo.count(source=source)

    def list_history_entries(
        self,
        *,
        source: MatchHistorySource | None = None,
        limit: int | None = None,
    ) -> tuple[MatchHistoryEntry, ...]:
        """新しい順の対局履歴一覧を取得する."""
        repo = self._history_repository
        if repo is None:
            return ()
        return repo.list_entries(source=source, limit=limit)

    def load_history_kif_text(self, record_id: str) -> str | None:
        """指定履歴 ID の UTF-8 正規化済み `.kif` 本文を取得する."""
        repo = self._history_repository
        if repo is None:
            return None
        return repo.load_kif_text(record_id)

    def load_history_record(self, record_id: str) -> MatchHistoryRecord | None:
        """指定履歴 ID のメタデータと `.kif` 本文を取得する."""
        repo = self._history_repository
        if repo is None:
            return None
        return repo.load_record(record_id)

    def delete_history_record(self, record_id: str) -> bool:
        """指定履歴 ID の記録および関連キャッシュを削除する."""
        repo = self._history_repository
        if repo is None:
            return False
        return repo.delete_record(record_id)

    def import_history_kif(
        self,
        source_data: str | bytes | Path,
        *,
        played_at: datetime | None = None,
        allow_duplicate: bool = False,
    ) -> MatchHistorySaveResult:
        """外部 `.kif`（ファイルパス・バイト列・文字列）を検証して履歴へコピー取込する.

        元ファイルパスへの参照は一切保持せず、UTF-8 正規化したコピーを内部保存する。
        """
        repo = self._history_repository
        if repo is None:
            raise RuntimeError("対局履歴ストアが設定されていません。")
        if isinstance(source_data, Path):
            raw_bytes = source_data.read_bytes()
            kif_text, _ = decode_kif_bytes(raw_bytes)
        elif isinstance(source_data, bytes):
            kif_text, _ = decode_kif_bytes(source_data)
        else:
            kif_text = source_data
        return repo.save_record(
            kif_text=kif_text,
            source=MatchHistorySource.KIF_IMPORT,
            played_at=played_at,
            allow_duplicate=allow_duplicate,
        )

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
        coaching_state = (
            self._coaching.to_snapshot_state(can_undo=self._game.can_undo_to_last_human_turn())
            if self._game.mode is GameMode.COACHING
            else None
        )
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
            game_mode=self._game.mode,
            support_frequency=self._support_frequency,
            coaching_state=coaching_state,
            is_review_mode=self._review_mode_active,
            review_advisor_persona=self._review_advisor_persona,
        )

    def _is_generation_valid_locked(
        self,
        *,
        game_id: int,
        generation: int,
        move_count: int,
    ) -> bool:
        return (
            (not self._shutdown)
            and self._game.mode is GameMode.COACHING
            and self._game_id == game_id
            and self._coaching_generation == generation
            and len(self._game.move_history) == move_count
        )

    def _finalize_coaching_review_locked(self) -> None:
        if self._game.mode is not GameMode.COACHING or not self._game.is_finished:
            return
        self._coaching.bot_thinking = False
        self._coaching.analyzing_move = False
        self._coaching.pending_blunder = None
        self._coaching.pending_blunder_analysis_after = None
        self._coaching.prune_highlights_after(len(self._game.move_history))
        self._coaching.review_highlights = self._coaching_analyzer.select_review_highlights(
            self._coaching.highlight_candidates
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
                    head = self._event_queue[0]
                    if (
                        head.kind is GameEventKind.GAME_FINISHED
                        and head.snapshot.game_id in self._pending_history_save_game_ids
                    ):
                        # 履歴保存完了前に他スレッドが GAME_FINISHED を先行配信しないよう
                        # キューへ残したまま非ブロッキングで抜け、保存完了後の drain に委ねる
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

    def get_support_frequency(self) -> SupportFrequency:
        """現在設定されているコーチングサポート頻度をスレッド安全に取得する."""
        with self._lock:
            return self._support_frequency

    def get_coaching_settings(self) -> CoachingSettings:
        """現在のコーチング設定一式を不変オブジェクトとして取得する."""
        with self._lock:
            return CoachingSettings(
                support_frequency=self._support_frequency,
                last_game_mode=self._game.mode,
                bot_strength_level=self._strength_level,
                coach_strength_level=self._coach_strength_level,
                last_human_turn=self._last_human_turn,
            )

    def set_support_frequency(self, frequency: SupportFrequency | str) -> GameSnapshot:
        """サポート頻度を対局中も非破壊で更新・永続化しイベント配信する (CN-COACH-006)."""
        resolved = SupportFrequency.from_raw(frequency, default=DEFAULT_SUPPORT_FREQUENCY)
        with self._lock:
            self._support_frequency = resolved
            if not get_support_policy(resolved).proactive_strategy_hint:
                self._coaching.proactive_strategy_hint = None
            self._revision += 1
            snapshot = self._build_snapshot_locked()
            settings_to_save = CoachingSettings(
                support_frequency=self._support_frequency,
                last_game_mode=self._game.mode,
                bot_strength_level=self._strength_level,
                coach_strength_level=self._coach_strength_level,
                last_human_turn=self._last_human_turn,
            )
            self._enqueue_locked(
                [GameEvent(kind=GameEventKind.SUPPORT_FREQUENCY_CHANGED, snapshot=snapshot)]
            )

        self._persist_coaching_settings_safe(settings_to_save)
        self._drain_events()
        return snapshot

    def wait_for_coaching_idle(self, *, timeout: float = 5.0) -> bool:
        """進行中の BOT 思考・着手解析・後処理ワーカーがすべて完了するまで待機する."""
        deadline = time.monotonic() + max(0.0, timeout)
        with self._lock:
            while True:
                if (
                    (not self._coaching.bot_thinking)
                    and (not self._coaching.analyzing_move)
                    and (not self._coordinator.has_active_workers_locked())
                ):
                    return True
                if self._shutdown:
                    return True
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                self._turn_cond.wait(timeout=remaining)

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
            level = (
                self._coach_strength_level
                if self._game.mode is GameMode.COACHING
                else self._strength_level
            )
            analyzer = self._engine_analyzer
            is_shutdown = self._shutdown

        if is_shutdown:
            return snapshot, EngineAnalysisResult(
                available=False,
                strength_level=level,
                error_code="server_shutdown",
                error_message="アプリケーション終了中のため局面解析を中止しました。",
            )

        result = safe_analyze(
            analyzer,
            snapshot.position,
            strength_level=level,
            multi_pv=multi_pv,
            movetime_ms=movetime_ms,
            timeout_sec=timeout_sec,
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

    def is_review_mode_active(self) -> bool:
        """振り返りモード中であれば True を返す."""
        with self._lock:
            return self._review_mode_active

    def set_review_advisor_persona(self, persona: AgentPersona | None) -> None:
        """振り返り画面専用のアドバイザーキャラクターを設定する（対局設定とは独立）."""
        with self._lock:
            prev_effective = (
                self._review_advisor_persona
                if self._review_advisor_persona is not None
                else self._agent_persona
            )
            self._review_advisor_persona = persona
            next_effective = (
                self._review_advisor_persona
                if self._review_advisor_persona is not None
                else self._agent_persona
            )
            if next_effective.persona_id != prev_effective.persona_id or (
                next_effective.display_name != prev_effective.display_name
            ):
                # 旧アドバイザー宛の未回答・待機中質問を破棄し、旧キャラ口調の混入を防ぐ
                self._pending_review_questions.clear()
                self._active_review_questions.clear()

    def get_review_advisor_persona(self) -> AgentPersona:
        """振り返り時に有効なアドバイザー（専用設定があれば優先、未設定時は対局設定）を返す."""
        with self._lock:
            return (
                self._review_advisor_persona
                if self._review_advisor_persona is not None
                else self._agent_persona
            )

    def set_review_context(self, context: dict[str, object] | None) -> None:
        """現在表示中の振り返り局面ファクト辞書を読み取り専用参照用に更新する."""
        with self._lock:
            self._current_review_context = dict(context) if context is not None else None

    def get_review_context(self) -> tuple[bool, dict[str, object] | None]:
        """`(振り返りモード中か, 現在表示中の局面ファクト辞書コピー)` を返す."""
        with self._lock:
            ctx = (
                dict(self._current_review_context)
                if self._review_mode_active and self._current_review_context is not None
                else None
            )
            return self._review_mode_active, ctx

    def enter_review_mode(self) -> GameSnapshot:
        """振り返りモードへ遷移する（進行中対局の盤面・手番・履歴・結果へ一切非干渉）."""
        with self._lock:
            if self._review_mode_active:
                return self._build_snapshot_locked()
            self._review_mode_active = True
            self._current_review_context = None
            self._pending_review_questions.clear()
            self._active_review_questions.clear()
            self._revision += 1
            snapshot = self._build_snapshot_locked()
            self._enqueue_locked(
                [GameEvent(kind=GameEventKind.REVIEW_MODE_CHANGED, snapshot=snapshot)]
            )
            self._turn_cond.notify_all()

        self._drain_events()
        return snapshot

    def exit_review_mode(self) -> GameSnapshot:
        """振り返りモードを終了し通常／コーチング待機判定へ安全に復帰する."""
        with self._lock:
            if not self._review_mode_active:
                return self._build_snapshot_locked()
            self._review_mode_active = False
            self._current_review_context = None
            self._pending_review_questions.clear()
            self._active_review_questions.clear()
            self._revision += 1
            snapshot = self._build_snapshot_locked()
            self._enqueue_locked(
                [GameEvent(kind=GameEventKind.REVIEW_MODE_CHANGED, snapshot=snapshot)]
            )
            self._turn_cond.notify_all()

        self._drain_events()
        return snapshot

    def ask_review_question(
        self,
        item_or_question: MoveReviewItem | ReviewQuestion,
        *,
        sfen: str | None = None,
        question_text: str | None = None,
        question_kind: ReviewQuestionKind | None = None,
    ) -> ReviewQuestion:
        """振り返り質問イベントを送信し `wait_for_agent_turn` を起床させる (`CN-COACH-011`).

        進行中対局の盤面・持ち駒・手番・履歴・結果・通常チャット履歴には一切混入させない。
        """
        with self._lock:
            if not self._review_mode_active:
                raise CoachingActionNotAllowedError(
                    "振り返り質問は振り返りモード中のみ送信できます。",
                    code="review_mode_required",
                )
            self._review_question_seq += 1
            generated_id = f"review-{self._review_question_seq}"
            if isinstance(item_or_question, MoveReviewItem):
                if sfen is None or not sfen.strip():
                    raise ValueError("MoveReviewItem から質問を作成する場合は sfen が必須です。")
                question = ReviewQuestion.from_review_item(
                    item_or_question,
                    sfen=sfen,
                    question_text=question_text,
                    question_kind=question_kind,
                    request_id=generated_id,
                )
            else:
                req_id = item_or_question.request_id.strip() or generated_id
                resolved_sfen = (
                    sfen.strip() if sfen is not None and sfen.strip() else item_or_question.sfen
                )
                resolved_text = (
                    question_text.strip()
                    if question_text is not None and question_text.strip()
                    else item_or_question.question_text
                )
                resolved_kind = (
                    question_kind if question_kind is not None else item_or_question.question_kind
                )
                question = replace(
                    item_or_question,
                    request_id=req_id,
                    sfen=resolved_sfen,
                    question_text=resolved_text,
                    question_kind=resolved_kind,
                )

            self._pending_review_questions.append(question)
            snapshot = self._build_snapshot_locked()
            self._enqueue_locked(
                [
                    GameEvent(
                        kind=GameEventKind.REVIEW_QUESTION_ASKED,
                        snapshot=snapshot,
                        review_question=question,
                    )
                ]
            )
            self._turn_cond.notify_all()

        self._drain_events()
        return question

    def _build_review_response_locked(
        self,
        text: str,
        *,
        request_id: str | None = None,
        expression: PersonaExpression | str | None = None,
    ) -> tuple[ReviewResponse, GameSnapshot]:
        cleaned = text.strip()
        if not cleaned:
            raise ValueError("空の振り返り応答は送信できません。")
        target_req = ""
        move_index: int | None = None
        if request_id is not None and request_id.strip():
            explicit_req = request_id.strip()
            target_req = explicit_req
            matched_idx: int | None = None
            for idx, (queued_id, queued_move_index) in enumerate(self._active_review_questions):
                if queued_id == explicit_req:
                    matched_idx = idx
                    move_index = queued_move_index
                    break
            if matched_idx is not None:
                del self._active_review_questions[matched_idx]
        elif self._active_review_questions:
            target_req, move_index = self._active_review_questions.popleft()
        review_persona = (
            self._review_advisor_persona
            if self._review_advisor_persona is not None
            else self._agent_persona
        )
        resolved_expr = infer_expression_from_context(
            explicit_expression=expression,
            persona=review_persona,
            result=None,
            human_turn=self._game.human_turn,
            move_number=move_index or 1,
            is_agent_move=False,
            game_mode=GameMode.COACHING,
        )
        response = ReviewResponse(
            request_id=target_req,
            text=cleaned,
            timestamp=datetime.now(UTC),
            expression=resolved_expr,
            move_index=move_index,
        )
        self._review_responses.append(response)
        snapshot = self._build_snapshot_locked()
        self._enqueue_locked(
            [
                GameEvent(
                    kind=GameEventKind.REVIEW_RESPONSE_RECEIVED,
                    snapshot=snapshot,
                    review_response=response,
                )
            ]
        )
        return response, snapshot

    def send_review_response(
        self,
        text: str,
        *,
        request_id: str | None = None,
        expression: PersonaExpression | str | None = None,
    ) -> ReviewResponse:
        """振り返り質問への応答を通常チャット履歴と分離して GUI へ配信する."""
        with self._lock:
            response, _ = self._build_review_response_locked(
                text,
                request_id=request_id,
                expression=expression,
            )

        self._drain_events()
        return response

    def send_agent_mcp_message(
        self,
        text: str,
        *,
        request_id: str | None = None,
        expression: PersonaExpression | str | None = None,
    ) -> tuple[ChatMessage | None, ReviewResponse | None]:
        """MCP `send_chat_message` からの送信をモードに応じてアトミックに振り分ける.

        振り返りモード中は通常対局のチャット履歴を汚さず `ReviewResponse` として配信する。
        """
        with self._lock:
            if self._review_mode_active:
                response, _ = self._build_review_response_locked(
                    text,
                    request_id=request_id,
                    expression=expression,
                )
                chat_msg: ChatMessage | None = None
            else:
                chat_msg = self._append_chat_locked(
                    Participant.AGENT,
                    text,
                    expression=expression,
                )
                response = None

        self._drain_events()
        return chat_msg, response

    def get_review_responses(self, *, request_id: str | None = None) -> tuple[ReviewResponse, ...]:
        """保存済みの振り返り応答一覧を取得する（`request_id` 指定時は一致分のみ）."""
        with self._lock:
            if request_id is None:
                return tuple(self._review_responses)
            target = request_id.strip()
            return tuple(r for r in self._review_responses if r.request_id == target)

    def start_new_game(
        self,
        *,
        human_turn: Turn = Turn.SENTE,
        force: bool = False,
        clear_chat: bool = True,
        game_mode: GameMode | str = DEFAULT_GAME_MODE,
        support_frequency: SupportFrequency | str | None = None,
        strength_level: StrengthLevel | str | None = None,
    ) -> GameSnapshot:
        """平手初期局面で新規対局を開始する (CN-RULE-001, CN-APP-INV-003, CN-COACH-001).

        対局途中（1 手以上進行中かつ未終局）で `force=False` の場合は
        `GameInProgressError` を送出し、進行中の対局状態を破壊しない。
        """
        resolved_mode = GameMode.from_raw(game_mode, default=DEFAULT_GAME_MODE)
        resolved_freq = (
            SupportFrequency.from_raw(support_frequency, default=DEFAULT_SUPPORT_FREQUENCY)
            if support_frequency is not None
            else None
        )
        resolved_strength = (
            StrengthLevel.from_raw(strength_level, default=DEFAULT_STRENGTH_LEVEL)
            if strength_level is not None
            else None
        )

        with self._lock:
            if (not force) and (not self._game.is_finished) and len(self._game.move_history) > 0:
                raise GameInProgressError()

            self._game_id += 1
            self._revision += 1
            self._coaching_generation += 1
            if resolved_freq is not None:
                self._support_frequency = resolved_freq
            if resolved_strength is not None:
                self._strength_level = resolved_strength

            self._game = Game.new_game(human_turn=human_turn, mode=resolved_mode)
            self._last_human_turn = human_turn
            self._review_mode_active = False
            self._current_review_context = None
            self._pending_review_questions.clear()
            self._active_review_questions.clear()
            self._coaching.reset()
            self._last_human_move_was_check = False
            self._last_human_move_captured_major = False
            self._last_human_move_promoted = False
            if clear_chat:
                self._chat_messages.clear()
                self._agent_seen_chat_index = 0
            else:
                self._agent_seen_chat_index = len(self._chat_messages)

            should_start_bot = (
                resolved_mode is GameMode.COACHING
                and self._game.current_participant is Participant.AGENT
                and not self._shutdown
            )
            if should_start_bot:
                self._coaching.bot_thinking = True

            snapshot = self._build_snapshot_locked()
            settings_to_save = CoachingSettings(
                support_frequency=self._support_frequency,
                last_game_mode=self._game.mode,
                bot_strength_level=self._strength_level,
                coach_strength_level=self._coach_strength_level,
                last_human_turn=self._last_human_turn,
            )
            self._enqueue_locked([GameEvent(kind=GameEventKind.GAME_STARTED, snapshot=snapshot)])
            self._turn_cond.notify_all()
            analyzer = self._engine_analyzer
            start_game_id = self._game_id
            start_generation = self._coaching_generation

        self._persist_coaching_settings_safe(settings_to_save)
        try:
            analyzer.notify_new_game()
        except Exception:
            logger.exception("新規対局時のエンジンリセットに失敗しました。")

        self._drain_events()

        if should_start_bot:
            self._coordinator.spawn_bot_turn(
                expected_game_id=start_game_id,
                expected_generation=start_generation,
                expected_move_count=0,
                analysis_before_bot=None,
            )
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
        - コーチングモードでは AI エージェント側着手を拒否し、人間の未終局着手後は
          バックグラウンドで大悪手判定（「ちょっと待った！」保留）および BOT 応手へ進む。
        """
        trimmed_comment = comment.strip() if comment is not None else ""
        post_human_task: (
            tuple[int, int, int, Position, Position, Move, EngineAnalysisResult | None] | None
        ) = None

        with self._lock:
            if self._review_mode_active and participant is Participant.AGENT:
                raise CoachingActionNotAllowedError(
                    "振り返りモード中は AI エージェントによる着手はできません。",
                    code="review_mode_move_not_allowed",
                )
            if self._game.mode is GameMode.COACHING and participant is Participant.AGENT:
                raise CoachingActionNotAllowedError(
                    "コーチングモードでは AI エージェントはコーチ専任のため着手できません。",
                    code="coaching_mode_move_not_allowed",
                )
            if self._game.is_finished:
                raise GameAlreadyFinishedError()
            if self._game.mode is GameMode.COACHING:
                if self._coaching.pending_blunder is not None:
                    raise CoachingActionNotAllowedError(
                        "「ちょっと待った！」の確認待ちです。やり直すか、そのまま指すを選択してください。",
                        code="pending_blunder_confirmation",
                    )
                if self._coaching.analyzing_move or self._coaching.bot_thinking:
                    raise NotYourTurnError(
                        "現在 BOT の思考・局面確認中です。完了するまでお待ちください。"
                    )
            if participant is not self._game.current_participant:
                raise NotYourTurnError(
                    f"現在は {self._game.current_participant.display_ja}"
                    f"（{self._game.position.turn.display_ja}）の手番です。"
                )

            position_before = self._game.position
            sfen_before = position_to_sfen(position_before)
            move_count_before = len(self._game.move_history)
            cached_before = (
                self._coaching.get_cached_analysis(
                    game_id=self._game_id,
                    move_count=move_count_before,
                    sfen=sfen_before,
                )
                if self._game.mode is GameMode.COACHING
                else None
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

            if self._game.mode is GameMode.COACHING:
                self._coaching.clear_turn_overlays()
                self._coaching.discard_pending_events(*STALE_POSITION_EVENT_TYPES)
                self._coaching.bot_error_message = None
                if self._game.is_finished:
                    self._finalize_coaching_review_locked()
                elif not self._shutdown:
                    self._coaching.analyzing_move = True
                    post_human_task = (
                        self._game_id,
                        self._coaching_generation,
                        len(self._game.move_history),
                        position_before,
                        self._game.position,
                        move,
                        cached_before.analysis if cached_before is not None else None,
                    )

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
            should_save_history = False
            if snapshot.is_finished:
                should_save_history = self._begin_history_save_locked(snapshot)
                events.append(GameEvent(kind=GameEventKind.GAME_FINISHED, snapshot=snapshot))

            self._enqueue_locked(events)
            self._turn_cond.notify_all()

        if should_save_history:
            self._persist_finished_game_safe(snapshot, already_reserved=True)
        self._drain_events()

        if post_human_task is not None:
            (
                game_id,
                generation,
                move_count,
                pos_before,
                pos_after,
                played_move,
                analysis_before_cached,
            ) = post_human_task
            self._coordinator.spawn_post_human_move(
                expected_game_id=game_id,
                expected_generation=generation,
                expected_move_count=move_count,
                position_before=pos_before,
                position_after=pos_after,
                played_move=played_move,
                cached_analysis_before=analysis_before_cached,
            )
        return snapshot

    def undo_pending_blunder(self) -> GameSnapshot:
        """「ちょっと待った！」保留を解除し、直前の人間着手を 1 手巻き戻す (CN-COACH-005)."""
        snap = coaching_actions.undo_pending_blunder(self)
        with self._lock:
            self._last_human_move_was_check = False
            self._last_human_move_captured_major = False
            self._last_human_move_promoted = False
        return snap

    def confirm_pending_blunder(self) -> GameSnapshot:
        """「ちょっと待った！」保留を確定し、BOT の応手へ進行する (CN-COACH-005)."""
        return coaching_actions.confirm_pending_blunder(self)

    def cycle_hint(self) -> GameSnapshot:
        """段階ヒントを `OFF → STRATEGY → PIECE → ARROW → OFF` で循環切替する (CN-COACH-004)."""
        with self._lock:
            if self._game.mode is not GameMode.COACHING:
                raise CoachingActionNotAllowedError(
                    "段階ヒントはコーチングモードでのみ利用できます。",
                    code="coaching_mode_required",
                )
            next_stage = self._coaching.hint_stage.next_stage()
        return self.set_hint_stage(next_stage)

    def set_hint_stage(self, stage: HintStage | str | int) -> GameSnapshot:
        """指定段階のヒントを表示・更新する（同一局面では MultiPV 解析をキャッシュ再利用）."""
        return coaching_actions.set_hint_stage(self, stage)

    def undo_last_human_turn(self) -> GameSnapshot:
        """コーチングモード限定で人間の直前手番へ巻き戻す (CN-COACH-007, CN-COACH-INV-001)."""
        snap = coaching_actions.undo_last_human_turn(self)
        with self._lock:
            self._last_human_move_was_check = False
            self._last_human_move_captured_major = False
            self._last_human_move_promoted = False
        return snap

    def execute_proxy_move(self) -> GameSnapshot:
        """1手おまかせ: 推奨合法手を人間手番として適用し BOT 応手へ進める (CN-COACH-008)."""
        return coaching_actions.execute_proxy_move(self)

    def ask_opponent_intent(self, question: str | None = None) -> GameSnapshot:
        """直前 BOT 手の読み筋・事実データを添えてコーチへ質問イベントを発行する (CN-COACH-008)."""
        return coaching_actions.ask_opponent_intent(self, question)

    def resign(
        self,
        participant: Participant,
        *,
        comment: str | None = None,
        expression: PersonaExpression | str | None = None,
    ) -> GameSnapshot:
        """指定参加者の投了を処理し終局を確定する (CN-RULE-008, CN-COACH-INV-003)."""
        trimmed_comment = comment.strip() if comment is not None else ""
        cancel_needed = False

        with self._lock:
            if self._review_mode_active and participant is Participant.AGENT:
                raise CoachingActionNotAllowedError(
                    "振り返りモード中は AI エージェントによる投了はできません。",
                    code="review_mode_resign_not_allowed",
                )
            if self._game.mode is GameMode.COACHING and participant is Participant.AGENT:
                raise CoachingActionNotAllowedError(
                    "コーチングモードでは AI エージェントはコーチ専任のため投了できません。",
                    code="coaching_mode_resign_not_allowed",
                )
            self._game.resign(participant)

            if self._game.mode is GameMode.COACHING:
                self._coaching_generation += 1
                self._finalize_coaching_review_locked()
                cancel_needed = True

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
            should_save_history = (
                self._begin_history_save_locked(snapshot) if snapshot.is_finished else False
            )
            events.append(GameEvent(kind=GameEventKind.GAME_FINISHED, snapshot=snapshot))

            self._enqueue_locked(events)
            self._turn_cond.notify_all()

        if cancel_needed:
            self.cancel_engine_analysis()
        if should_save_history:
            self._persist_finished_game_safe(snapshot, already_reserved=True)
        self._drain_events()
        return snapshot

    def _append_chat_locked(
        self,
        participant: Participant,
        text: str,
        *,
        expression: PersonaExpression | str | None = None,
    ) -> ChatMessage:
        cleaned = text.strip()
        if not cleaned:
            raise ValueError("空の対話メッセージは送信できません。")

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
                game_mode=self._game.mode,
                coaching_has_pending_blunder=self._coaching.pending_blunder is not None,
                coaching_has_chance=self._coaching.chance_notice is not None,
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
        return msg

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
        with self._lock:
            msg = self._append_chat_locked(participant, text, expression=expression)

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

                if self._review_mode_active:
                    if self._pending_review_questions:
                        question = self._pending_review_questions.popleft()
                        self._active_review_questions.append(
                            (question.request_id, question.move_index)
                        )
                        snap = self._build_snapshot_locked()
                        eff = snap.effective_persona
                        reason = _REVIEW_WAIT_REASON
                        if eff.has_roleplay_instruction:
                            reason = (
                                f"【担当キャラ: {eff.display_name}】"
                                f"前ターンが別キャラでも必ず「{eff.display_name}」として"
                                f"名乗り・口調を切り替えてください。{reason}"
                            )
                        return TurnWaitOutcome(
                            status=TurnWaitStatus.REVIEW_QUESTION,
                            snapshot=snap,
                            reason=reason,
                            review_question=question,
                        )
                    if self._game_id == start_game_id:
                        review_wait_slice: float | None
                        if deadline is not None:
                            remaining = deadline - time.monotonic()
                            if remaining <= 0:
                                return TurnWaitOutcome(
                                    status=TurnWaitStatus.TIMEOUT,
                                    snapshot=self._build_snapshot_locked(),
                                    reason=(
                                        "振り返り待機がタイムアウトしましたが振り返りモードは"
                                        "継続中です。即座に `wait_for_turn` を再呼び出しして"
                                        "質問を待機してください。"
                                    ),
                                )
                            review_wait_slice = (
                                min(remaining, 0.1) if cancel_event is not None else remaining
                            )
                        else:
                            review_wait_slice = 0.1 if cancel_event is not None else None
                        self._turn_cond.wait(timeout=review_wait_slice)
                        continue

                if self._game_id != start_game_id:
                    self._agent_seen_chat_index = len(self._chat_messages)
                    snap = self._build_snapshot_locked()
                    recent_human = tuple(
                        m
                        for m in snap.chat_messages
                        if m.sender is Participant.HUMAN and not m.is_system
                    )
                    if snap.is_finished:
                        assert snap.result is not None
                        reason = (
                            f"新規対局が開始され既に終局しています: {snap.result.summary_ja} "
                            "必要に応じて `send_chat_message` で感想を送ったあと待機ループを"
                            "終了してください。"
                        )
                    elif snap.game_mode is GameMode.COACHING:
                        reason = (
                            "コーチングモードで新規対局が開始されました。"
                            "あなたは人間の隣で一緒に戦う味方のコーチ専任です。"
                            "`make_move` / `resign` は呼ばず、必要なら `send_chat_message` で"
                            "挨拶したうえで即座に `wait_for_turn` を再呼び出ししてください。"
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
                    if self._game_id not in self._pending_history_save_game_ids:
                        self._agent_seen_chat_index = len(self._chat_messages)
                        snap = self._build_snapshot_locked()
                        assert snap.result is not None
                        return TurnWaitOutcome(
                            status=TurnWaitStatus.GAME_FINISHED,
                            snapshot=snap,
                            reason=f"対局が終局しました: {snap.result.summary_ja}",
                        )
                    save_wait_slice: float | None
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
                        save_wait_slice = (
                            min(remaining, 0.1) if cancel_event is not None else remaining
                        )
                    else:
                        save_wait_slice = 0.1 if cancel_event is not None else None
                    self._turn_cond.wait(timeout=save_wait_slice)
                    continue

                if self._game.mode is GameMode.COACHING:
                    if self._coaching.pending_events:
                        ev_type, ev_payload = self._coaching.pending_events.popleft()
                        snap = self._build_snapshot_locked()
                        return TurnWaitOutcome(
                            status=TurnWaitStatus.COACHING_EVENT,
                            snapshot=snap,
                            reason=build_coaching_wait_reason(ev_type),
                            coaching_event_type=ev_type,
                            coaching_payload=ev_payload,
                        )
                elif self._game.current_participant is Participant.AGENT:
                    snap = self._build_snapshot_locked()
                    new_human = tuple(
                        m
                        for m in self._chat_messages[self._agent_seen_chat_index :]
                        if m.sender is Participant.HUMAN and not m.is_system
                    )
                    self._agent_seen_chat_index = len(self._chat_messages)
                    if not new_human:
                        past_human = [
                            m
                            for m in self._chat_messages
                            if m.sender is Participant.HUMAN and not m.is_system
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
                    for idx, m in enumerate(
                        self._chat_messages[self._agent_seen_chat_index :],
                        start=self._agent_seen_chat_index,
                    )
                    if m.sender is Participant.HUMAN
                    and not m.is_system
                    and idx not in self._coaching.intent_chat_indices
                )
                if unread_human:
                    self._agent_seen_chat_index = len(self._chat_messages)
                    chat_reason = (
                        "コーチングモード中に人間から新しい対話メッセージが届きました。"
                        "`make_move` / `resign` は呼ばず、コーチとして `send_chat_message` で"
                        "アプリ内へ返答したあと、即座に `wait_for_turn` を再呼び出しして"
                        "待機を継続してください。"
                        if self._game.mode is GameMode.COACHING
                        else (
                            "人間の手番中に人間から新しい対話メッセージが届きました。"
                            "現在は人間の手番のため `make_move` は呼ばず、"
                            "MCP クライアント側へ返答終了せずに `send_chat_message` で"
                            "アプリ内へ返答したあと、即座に `wait_for_turn` を"
                            "再呼び出しして手番を待機してください。"
                        )
                    )
                    return TurnWaitOutcome(
                        status=TurnWaitStatus.CHAT_RECEIVED,
                        snapshot=self._build_snapshot_locked(),
                        reason=chat_reason,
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
        """終了状態へ遷移し、待機スレッド・コーチングワーカー解除とエンジン子プロセス回収を行う."""
        with self._lock:
            if self._shutdown:
                return
            self._shutdown = True
            self._coaching_generation += 1
            self._coaching.bot_thinking = False
            self._coaching.analyzing_move = False
            self._revision += 1
            snapshot = self._build_snapshot_locked()
            self._enqueue_locked([GameEvent(kind=GameEventKind.SHUTDOWN, snapshot=snapshot)])
            self._turn_cond.notify_all()
            analyzer = self._engine_analyzer
            workers = self._coordinator.snapshot_workers_locked()

        try:
            analyzer.cancel_current_analysis()
        except Exception:
            logger.exception("終了時のエンジン解析中断に失敗しました。")

        try:
            analyzer.close()
        except Exception:
            logger.exception("終了時のエンジン子プロセス回収に失敗しました。")

        self._coordinator.join_workers(workers)
        self._drain_events()
