"""コーチングモード UI の状態同期・非ブロッキング操作調停コントローラ.

`ShogiMainWindow` の肥大化を防ぎつつ、バックグラウンド実行が必要な段階ヒント・
1手おまかせを `Qt.ConnectionType.QueuedConnection` 経由で安全に調停する
(CN-APP-INV-001, CN-COACH-004〜008, CN-COACH-INV-004〜006)。
"""

from __future__ import annotations

import contextlib
import logging
import threading
from collections.abc import Callable

from PySide6.QtCore import QObject, Qt, Signal

from shogi_mcp.application import (
    BlunderWarning,
    ChanceNotice,
    GameApplicationService,
    GameSnapshot,
    HintStage,
)
from shogi_mcp.domain import Participant, ShogiError
from shogi_mcp.gui.board_widget import ShogiBoardWidget
from shogi_mcp.gui.chat_panel import ChatPanel
from shogi_mcp.gui.coaching_widgets import (
    BlunderBannerWidget,
    BotOpponentBar,
    ChanceBannerWidget,
    CoachingActionBar,
)

logger = logging.getLogger(__name__)


def resolve_coaching_turn_status(snapshot: GameSnapshot) -> tuple[str, str] | None:
    """コーチングモード時の手番ステータス表示 `(text, statusRole)` を決定する."""
    if not snapshot.is_coaching_mode or snapshot.is_finished:
        return None
    cs = snapshot.coaching_state
    if cs is not None and cs.has_pending_blunder:
        return ("ちょっと待った！確認待ち", "blunder_hold")
    if cs is not None and cs.analyzing_move:
        return ("局面確認中...", "agent_wait")
    if (cs is not None and cs.bot_thinking) or snapshot.current_participant is Participant.AGENT:
        turn_ja = snapshot.position.turn.display_ja
        return (
            f"{snapshot.strength_level.short_ja} BOT 思考中...（{turn_ja}）",
            "agent_wait",
        )
    return (f"あなたの手番（{snapshot.position.turn.display_ja}）", "human_turn")


class CoachingUiController(QObject):
    """コーチング UI ウィジェット群と `GameApplicationService` を橋渡しするコントローラ."""

    _worker_done = Signal(int, str, bool)

    def __init__(
        self,
        *,
        service: GameApplicationService,
        board_widget: ShogiBoardWidget,
        chat_panel: ChatPanel,
        bot_opponent_bar: BotOpponentBar,
        blunder_banner: BlunderBannerWidget,
        chance_banner: ChanceBannerWidget,
        coaching_action_bar: CoachingActionBar,
        apply_snapshot: Callable[[GameSnapshot], None],
        show_status: Callable[[str, int], None],
        play_invalid_se: Callable[[], None],
        send_human_chat: Callable[[str], None],
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._board = board_widget
        self._chat_panel = chat_panel
        self._bot_bar = bot_opponent_bar
        self._blunder_banner = blunder_banner
        self._chance_banner = chance_banner
        self._action_bar = coaching_action_bar
        self._apply_snapshot = apply_snapshot
        self._show_status = show_status
        self._play_invalid_se = play_invalid_se
        self._send_human_chat = send_human_chat

        self._busy = False
        self._closed = False
        self._action_generation = 0
        self._last_bot_error_message: str | None = None
        self._dismissed_chance_key: tuple[int, int, ChanceNotice] | None = None
        self._current_snapshot: GameSnapshot | None = None

        self._chance_banner.dismissed.connect(self._on_chance_banner_dismissed)
        self._worker_done.connect(self._on_worker_done, Qt.ConnectionType.QueuedConnection)

    @property
    def is_busy(self) -> bool:
        """非同期のヒント算出・1手おまかせワーカーが稼働中であれば True を返す."""
        return self._busy

    def reset_for_new_game(self) -> None:
        """新規対局開始時に世代番号を更新し非同期ロック・通知抑止キャッシュを初期化する."""
        self._action_generation += 1
        self._busy = False
        self._last_bot_error_message = None
        self._dismissed_chance_key = None

    def shutdown(self) -> None:
        """終了後のシグナル送信および遅延スロット実行を抑止する."""
        self._closed = True
        self._action_generation += 1
        self._busy = False

    def _on_chance_banner_dismissed(self) -> None:
        """現在手番の「チャンス到来！」通知を閉じ済みとして記録し再表示を抑止する."""
        snap = self._current_snapshot
        if (
            snap is not None
            and snap.coaching_state is not None
            and snap.coaching_state.chance_notice is not None
        ):
            self._dismissed_chance_key = (
                snap.game_id,
                len(snap.move_history),
                snap.coaching_state.chance_notice,
            )

    def sync_ui(self, snapshot: GameSnapshot) -> None:
        """最新スナップショットに合わせてコーチング専用 UI と盤面オーバーレイを同期する."""
        self._current_snapshot = snapshot
        is_coaching = snapshot.is_coaching_mode
        cs = snapshot.coaching_state

        self._chat_panel.set_coaching_mode(
            is_coaching,
            support_frequency=snapshot.support_frequency,
        )
        self._bot_bar.setVisible(is_coaching)
        self._action_bar.setVisible(is_coaching)

        if not is_coaching or cs is None:
            self._blunder_banner.clear_warning()
            self._chance_banner.clear_notice()
            self._board.clear_coaching_overlays()
            return

        self._bot_bar.update_state(
            strength_level=snapshot.strength_level,
            bot_turn=snapshot.agent_turn,
            bot_thinking=cs.bot_thinking,
            analyzing_move=cs.analyzing_move,
        )
        self._action_bar.update_state(
            snapshot,
            busy=self._busy,
            preview_active=self._board.is_preview_mode,
        )

        # バナー表示: 大悪手保留を最優先し、保留解除時のみ好機バナーを表示
        if cs.chance_notice is None:
            self._dismissed_chance_key = None

        if cs.pending_blunder is not None and not snapshot.is_finished:
            self._blunder_banner.show_warning(cs.pending_blunder)
            self._chance_banner.clear_notice()
        else:
            self._blunder_banner.clear_warning()
            if cs.chance_notice is not None and not snapshot.is_finished:
                notice_key = (snapshot.game_id, len(snapshot.move_history), cs.chance_notice)
                if self._dismissed_chance_key == notice_key:
                    self._chance_banner.clear_notice()
                else:
                    self._chance_banner.show_notice(cs.chance_notice)
            else:
                self._chance_banner.clear_notice()

        # 盤面オーバーレイ: 大悪手保留（赤点線矢印＋赤枠）＞ 段階ヒント（PIECE/ARROW のみ）
        if cs.pending_blunder is not None and not snapshot.is_finished:
            highlights = (
                (cs.pending_blunder.highlight,) if cs.pending_blunder.highlight is not None else ()
            )
            arrows = (cs.pending_blunder.arrow,) if cs.pending_blunder.arrow is not None else ()
            self._board.set_coaching_overlays(highlights, arrows)
        elif (
            cs.hint_stage is not HintStage.OFF
            and cs.staged_hint is not None
            and not snapshot.is_finished
        ):
            self._board.set_coaching_overlays(
                cs.staged_hint.highlights,
                cs.staged_hint.arrows,
            )
        else:
            self._board.clear_coaching_overlays()

        if cs.bot_error_message and cs.bot_error_message != self._last_bot_error_message:
            self._last_bot_error_message = cs.bot_error_message
            self._show_status(cs.bot_error_message, 6000)

    def refresh_action_bar(self, snapshot: GameSnapshot | None) -> None:
        """プレビュー切替等の直後にアクションバー有効状態を再計算する."""
        if snapshot is not None and snapshot.is_coaching_mode:
            self._action_bar.update_state(
                snapshot,
                busy=self._busy,
                preview_active=self._board.is_preview_mode,
            )

    def _run_async_action(self, action: Callable[[], GameSnapshot]) -> None:
        """エンジン解析を伴う操作を非ブロッキングにバックグラウンド実行する."""
        if self._busy or self._closed:
            return
        self._action_generation += 1
        generation = self._action_generation
        self._busy = True
        self.refresh_action_bar(self._current_snapshot)

        def _worker() -> None:
            err_msg = ""
            is_shogi_err = False
            try:
                action()
            except ShogiError as exc:
                err_msg = str(exc)
                is_shogi_err = True
            except Exception:
                logger.exception("コーチング操作のバックグラウンド実行で例外が発生しました。")
                err_msg = "コーチング処理の実行中にエラーが発生しました。"
            if not self._closed:
                with contextlib.suppress(RuntimeError):
                    self._worker_done.emit(generation, err_msg, is_shogi_err)

        threading.Thread(
            target=_worker,
            name="shogi-coaching-ui-action",
            daemon=True,
        ).start()

    def _on_worker_done(self, generation: int, error_message: str, is_shogi_error: bool) -> None:
        """非同期操作の完了をメインスレッドで受け取りボタン状態を再同期する."""
        if self._closed or generation != self._action_generation:
            return
        self._busy = False
        if error_message:
            if is_shogi_error:
                self._play_invalid_se()
            self._show_status(error_message, 5000)
        latest = self._service.get_snapshot()
        self._apply_snapshot(latest)
        self.refresh_action_bar(self._current_snapshot)

    def on_hint_clicked(self) -> None:
        """段階ヒントを OFF → 方針 → 駒 → 矢印 → OFF で非ブロッキング循環する."""
        self._run_async_action(self._service.cycle_hint)

    def on_proxy_move_clicked(self) -> None:
        """1手おまかせの代理着手を非ブロッキング実行する."""
        self._run_async_action(self._service.execute_proxy_move)

    def on_undo_clicked(self) -> None:
        """「待った」で人間の直前手番へ巻き戻す (CN-COACH-007)."""
        try:
            snapshot = self._service.undo_last_human_turn()
            self._apply_snapshot(snapshot)
            self._show_status("直前のあなたの手番へ戻しました。", 4000)
        except ShogiError as exc:
            self._play_invalid_se()
            self._show_status(str(exc), 5000)

    def on_ask_intent_clicked(self) -> None:
        """「？ 相手の狙いは」で直前 BOT 手の狙いをコーチへ質問する (CN-COACH-008)."""
        try:
            snapshot = self._service.ask_opponent_intent()
            self._apply_snapshot(snapshot)
            cs = snapshot.coaching_state
            move_label = cs.last_bot_move_ja if (cs and cs.last_bot_move_ja) else "直前の手"
            self._show_status(f"相手の{move_label}の狙いをコーチへ質問しました。", 4000)
        except ShogiError as exc:
            self._play_invalid_se()
            self._show_status(str(exc), 5000)

    def on_blunder_undo_clicked(self) -> None:
        """「ちょっと待った！」バナーの「↩ やり直す」で直前着手を巻き戻す (CN-COACH-005)."""
        try:
            snapshot = self._service.undo_pending_blunder()
            self._apply_snapshot(snapshot)
            self._show_status("直前の手をやり直しました。", 4000)
        except ShogiError as exc:
            self._play_invalid_se()
            self._show_status(str(exc), 5000)

    def on_blunder_confirm_clicked(self) -> None:
        """「ちょっと待った！」バナーの「そのまま指す」で着手を確定し BOT 応手へ進む."""
        try:
            snapshot = self._service.confirm_pending_blunder()
            self._apply_snapshot(snapshot)
            self._show_status("着手を確定しました。BOT が応手を考えています。", 4000)
        except ShogiError as exc:
            self._play_invalid_se()
            self._show_status(str(exc), 5000)

    def on_quick_question_clicked(self, question: str) -> None:
        """クイック質問チップ押下時に適切なコーチ質問またはチャット送信を実行する."""
        snap = self._current_snapshot
        if (
            question == "相手の狙いは？"
            and snap is not None
            and snap.is_coaching_mode
            and snap.coaching_state is not None
            and snap.coaching_state.last_bot_move_usi is not None
            and not snap.is_finished
        ):
            try:
                updated = self._service.ask_opponent_intent(question)
                self._apply_snapshot(updated)
                self._show_status("相手の狙いをコーチへ質問しました。", 4000)
                return
            except ShogiError:
                pass
        self._send_human_chat(question)

    def on_blunder_detected(self, warning: object, *, is_game_view_active: bool) -> None:
        """`GameSignalBridge.blunder_detected` 受信時の通知フィードバック."""
        if isinstance(warning, BlunderWarning) and is_game_view_active:
            self._show_status(f"⚠️ ちょっと待った！ {warning.summary_ja}", 6000)
