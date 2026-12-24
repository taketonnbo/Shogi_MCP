"""コーチングモード統合 E2E テスト (Issue #152 / CN-COACH-001〜009, CN-COACH-INV-001〜007).

HOME 2 択選択 → コーチング開局 → BOT 自動着手 → 段階ヒント（○○○→●○○→●●○→●●●）
→ ちょっと待った（やり直す／そのまま指す）→ 待った → 1手おまかせ
→ 終局 3 局面振り返り → 盤面プレビュー往復（着手遮断・上下持ち駒同期・終局局面無改変）
→ ホームに戻る / ヒント控えめで再戦 / 次レベル BOT に挑戦（梅→竹→松→松）
および MCP 接続時（ハイブリッド総評＋ボイス読み上げ）・オフライン単体・通常対局非退行を検証する。
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel

from shogi_mcp.application import (
    PERSONA_ID_ALICE,
    AudioSettings,
    CandidateMove,
    CoachingSettingsStore,
    EngineAnalysisResult,
    GameApplicationService,
    HintStage,
    StrengthLevel,
    SupportFrequency,
    get_coaching_post_game_fallback_comment,
    get_preset_persona,
)
from shogi_mcp.domain import (
    GameMode,
    Participant,
    PieceType,
    Position,
    Square,
    Turn,
    generate_legal_moves,
    reconstruct_position_at,
)
from shogi_mcp.gui import (
    McpConnectionInfo,
    ShogiMainWindow,
    build_app_stylesheet,
)
from shogi_mcp.mcp_server import EmbeddedMcpServer

_AnalysisHandler = Callable[[Position, StrengthLevel, int], EngineAnalysisResult]


def _cand(
    *,
    rank: int,
    move_usi: str,
    score_cp: int,
    pv: tuple[str, ...] | None = None,
) -> CandidateMove:
    return CandidateMove(
        rank=rank,
        move_usi=move_usi,
        move_ja="",
        score_cp=score_cp,
        mate_plies=None,
        depth=5,
        pv=pv if pv is not None else (move_usi,),
    )


class _ScriptedAnalyzer:
    """局面状態に応じて決定論的な解析結果を返す E2E 用 `EngineAnalyzer`."""

    def __init__(self, handler: _AnalysisHandler) -> None:
        self._handler = handler

    def analyze(
        self,
        position: Position,
        *,
        strength_level: StrengthLevel = StrengthLevel.TAKE,
        multi_pv: int = 3,
        movetime_ms: int | None = None,
        timeout_sec: float = 5.0,
    ) -> EngineAnalysisResult:
        del movetime_ms, timeout_sec
        return self._handler(position, strength_level, multi_pv)

    def notify_new_game(self) -> None:
        return None

    def cancel_current_analysis(self) -> None:
        return None

    def close(self) -> None:
        return None


def _pick_legal_fallback(
    position: Position,
    strength_level: StrengthLevel,
    multi_pv: int,
    preferred: tuple[str, ...] = (),
) -> EngineAnalysisResult:
    legal = generate_legal_moves(position)
    legal_map = {m.to_usi(): m for m in legal}
    picked: list[str] = [u for u in preferred if u in legal_map]
    for m in legal:
        u = m.to_usi()
        if u not in picked:
            picked.append(u)
        if len(picked) >= max(1, multi_pv):
            break
    cands = tuple(
        _cand(rank=idx, move_usi=u, score_cp=40 - (idx - 1) * 20)
        for idx, u in enumerate(picked[: max(1, multi_pv)], start=1)
    )
    return EngineAnalysisResult(
        available=True,
        strength_level=strength_level,
        best_move=cands[0].move_usi if cands else None,
        candidates=cands,
    )


def _build_mock_audio_and_voice() -> tuple[MagicMock, MagicMock]:
    mock_audio = MagicMock()
    mock_audio.settings = AudioSettings()
    mock_audio.is_voice_playing = False
    mock_audio.voice_started = MagicMock()
    mock_audio.voice_finished = MagicMock()

    mock_voice = MagicMock()
    mock_voice.has_pending_chunks = False
    mock_voice.speak.return_value = 1
    return mock_audio, mock_voice


def test_coaching_e2e_full_gameplay_review_preview_and_rematch_flows(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    """オフライン単体で開局→ヒント→ちょっと待った→待った→おまかせ→3局面プレビュー→再戦全導線を検証."""
    app = QApplication.instance()
    if isinstance(app, QApplication):
        app.setStyleSheet(build_app_stylesheet())

    # 決定論的シナリオ:
    # 0手目 (先手): +100, 推奨 7g7f / 2g2f / 5i5h
    # 1手目 9g9f 後 (後手): 後手 +650 (人間 -750 -> 「ちょっと待った！」発動)
    # 1手目 7g7f 後 (後手): 後手 0, BOT 応手 3c3d
    # 2手目 (先手): +50, 推奨 8h2b+ (角交換で先手持ち駒に角が入る)
    # 3手目 8h2b+ 後 (後手): 後手 +40, BOT 応手 3a2b (後手持ち駒に角が入る)
    # 4手目 (先手): +520 (チャンス到来 + おまかせ推奨 2g2f)
    # 5手目 2g2f 後 (後手): BOT 応手 8c8d
    def scenario_handler(
        position: Position,
        strength_level: StrengthLevel,
        multi_pv: int,
    ) -> EngineAnalysisResult:
        ply = position.move_number
        if ply == 0 and position.turn is Turn.SENTE:
            return _pick_legal_fallback(
                position, strength_level, multi_pv, ("7g7f", "2g2f", "5i5h")
            )
        if ply == 1 and position.turn is Turn.GOTE:
            # 9g9f が指された局面（9六に先手歩がある）だけ大悪手扱い
            if position.board.get(Square(file=9, rank=6)) is not None:
                return EngineAnalysisResult(
                    available=True,
                    strength_level=strength_level,
                    best_move="3c3d",
                    candidates=(_cand(rank=1, move_usi="3c3d", score_cp=650, pv=("3c3d", "7g7f")),),
                )
            return EngineAnalysisResult(
                available=True,
                strength_level=strength_level,
                best_move="3c3d",
                candidates=(_cand(rank=1, move_usi="3c3d", score_cp=0, pv=("3c3d", "8h2b+")),),
            )
        if ply == 2 and position.turn is Turn.SENTE:
            return EngineAnalysisResult(
                available=True,
                strength_level=strength_level,
                best_move="8h2b+",
                candidates=(
                    _cand(rank=1, move_usi="8h2b+", score_cp=50, pv=("8h2b+", "3a2b")),
                    _cand(rank=2, move_usi="2g2f", score_cp=20, pv=("2g2f",)),
                )[: max(1, multi_pv)],
            )
        if ply == 3 and position.turn is Turn.GOTE:
            return EngineAnalysisResult(
                available=True,
                strength_level=strength_level,
                best_move="3a2b",
                candidates=(_cand(rank=1, move_usi="3a2b", score_cp=40, pv=("3a2b",)),),
            )
        if ply == 4 and position.turn is Turn.SENTE:
            return EngineAnalysisResult(
                available=True,
                strength_level=strength_level,
                best_move="2g2f",
                candidates=(_cand(rank=1, move_usi="2g2f", score_cp=520, pv=("2g2f", "8c8d")),),
            )
        if ply == 5 and position.turn is Turn.GOTE:
            return EngineAnalysisResult(
                available=True,
                strength_level=strength_level,
                best_move="8c8d",
                candidates=(_cand(rank=1, move_usi="8c8d", score_cp=-100, pv=("8c8d",)),),
            )
        return _pick_legal_fallback(
            position,
            strength_level,
            multi_pv,
            ("7g7f", "2g2f") if position.turn is Turn.SENTE else ("3c3d", "8c8d"),
        )

    store = CoachingSettingsStore(base_dir=tmp_path)
    analyzer = _ScriptedAnalyzer(scenario_handler)
    service = GameApplicationService(
        initial_persona=get_preset_persona(PERSONA_ID_ALICE),
        coaching_settings_store=store,
        engine_analyzer=analyzer,
        bot_min_move_delay_sec=0.0,
    )
    mock_audio, mock_voice = _build_mock_audio_and_voice()
    window = ShogiMainWindow(
        service,
        audio_manager=mock_audio,
        voice_controller=mock_voice,
        confirm_callback=lambda _p, _t, _m: True,
    )
    qtbot.addWidget(window)
    window.show()

    try:
        # 1. HOME 2 択選択（コーチングモード・梅 BOT・標準頻度・先手）→ 開局
        assert window.is_home_view_active
        qtbot.mouseClick(window.home_view.coaching_mode_card, Qt.MouseButton.LeftButton)
        assert window.home_view.current_step == 1
        qtbot.mouseClick(window.home_view.next_to_confirm_button, Qt.MouseButton.LeftButton)
        assert window.home_view.current_step == 2
        qtbot.mouseClick(
            window.home_view.strength_selector.button_for(StrengthLevel.UME),
            Qt.MouseButton.LeftButton,
        )
        qtbot.mouseClick(
            window.home_view.support_frequency_selector.button_for(SupportFrequency.NORMAL),
            Qt.MouseButton.LeftButton,
        )
        qtbot.mouseClick(window.home_view.sente_card, Qt.MouseButton.LeftButton)
        qtbot.mouseClick(window.home_view.start_game_button, Qt.MouseButton.LeftButton)

        assert window.is_game_view_active
        assert service.get_snapshot().game_mode is GameMode.COACHING
        assert service.get_snapshot().strength_level is StrengthLevel.UME

        # 2. 段階ヒント循環（○○○ → ●○○ → ●●○ → ●●● → ○○○）
        hint_btn = window.coaching_action_bar.hint_button
        for expected_stage, expected_label in (
            (HintStage.STRATEGY, "💡 方針 ●○○"),
            (HintStage.PIECE, "💡 駒 ●●○"),
            (HintStage.ARROW, "💡 矢印 ●●●"),
            (HintStage.OFF, "💡 ヒント ○○○"),
        ):
            qtbot.mouseClick(hint_btn, Qt.MouseButton.LeftButton)
            qtbot.waitUntil(
                lambda st=expected_stage: (
                    window.coaching_action_bar.hint_stage is st
                    and not window._coaching_controller.is_busy
                ),
                timeout=3000,
            )
            assert hint_btn.text() == expected_label

        # 3. 悪手 9g9f → 「ちょっと待った！」保留 → 「↩ やり直す」で回避
        service.apply_move(Participant.HUMAN, "9g9f")
        qtbot.waitUntil(lambda: window.blunder_banner.isVisible(), timeout=3000)
        qtbot.mouseClick(window.blunder_banner.undo_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(
            lambda: (
                not window.blunder_banner.isVisible()
                and len(service.get_snapshot().move_history) == 0
            ),
            timeout=3000,
        )

        # 4. 再度 9g9f → 「そのまま指す」で確定 → BOT が 3c3d 応手 → 「↩ 待った」で 0 手目へ戻す
        service.apply_move(Participant.HUMAN, "9g9f")
        qtbot.waitUntil(lambda: window.blunder_banner.isVisible(), timeout=3000)
        qtbot.mouseClick(window.blunder_banner.confirm_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(
            lambda: (
                len(service.get_snapshot().move_history) == 2
                and service.get_snapshot().current_participant is Participant.HUMAN
                and not window.blunder_banner.isVisible()
            ),
            timeout=3000,
        )
        qtbot.mouseClick(window.coaching_action_bar.undo_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: len(service.get_snapshot().move_history) == 0, timeout=3000)

        # 5. 本筋: 7g7f -> BOT 3c3d -> 8h2b+ (角取り) -> BOT 3a2b (同銀で双方持ち駒に角)
        service.apply_move(Participant.HUMAN, "7g7f")
        qtbot.waitUntil(
            lambda: (
                len(service.get_snapshot().move_history) == 2
                and service.get_snapshot().current_participant is Participant.HUMAN
            ),
            timeout=3000,
        )
        service.apply_move(Participant.HUMAN, "8h2b+")
        qtbot.waitUntil(
            lambda: (
                len(service.get_snapshot().move_history) == 4
                and service.get_snapshot().current_participant is Participant.HUMAN
            ),
            timeout=3000,
        )
        # 4 手目時点でチャンス到来バナー表示＆双方持ち駒に角あり
        assert service.get_snapshot().position.captured_for(Turn.SENTE).count(PieceType.BISHOP) == 1
        assert service.get_snapshot().position.captured_for(Turn.GOTE).count(PieceType.BISHOP) == 1

        # 6. 「✨ 1手おまかせ」で 5 手目（2g2f）＋BOT 6 手目（8c8d）進行
        qtbot.mouseClick(window.coaching_action_bar.proxy_move_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(
            lambda: (
                len(service.get_snapshot().move_history) == 6
                and service.get_snapshot().current_participant is Participant.HUMAN
                and not window._coaching_controller.is_busy
            ),
            timeout=3000,
        )

        # 7. 投了で終局 → コーチング終局・3 局面振り返りオーバーレイ起動
        qtbot.mouseClick(window.resign_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: window.game_over_overlay.isVisible(), timeout=3000)

        finished_snap = service.get_snapshot()
        assert finished_snap.is_finished
        assert finished_snap.result is not None
        finished_sfen = finished_snap.sfen
        finished_history = finished_snap.move_history
        finished_result = finished_snap.result

        overlay = window.game_over_overlay
        assert overlay.is_coaching_mode is True
        assert "梅 BOT" in overlay.headline_label.text()
        assert "アリス・白鷺" in overlay.coaching_tag_subtitle_label.text()
        assert overlay.is_review_waiting is False
        expected_fallback = get_coaching_post_game_fallback_comment(
            finished_snap.agent_persona,
            finished_snap.result,
            human_turn=Turn.SENTE,
        )
        assert overlay.current_review_text == expected_fallback
        assert overlay.hint_stat_value_label.text() == "1回"
        assert overlay.blunder_stat_value_label.text() == "2回"
        assert overlay.proxy_stat_value_label.text() == "1回"
        assert 1 <= len(overlay.highlight_buttons) <= 3

        # 8. 全振り返りカードで盤面プレビュー往復（上下持ち駒同期・着手遮断・終局無改変）を検証
        for idx, target_highlight in enumerate(overlay.current_highlights):
            expected_preview_pos = reconstruct_position_at(
                finished_history, target_highlight.move_index
            )
            qtbot.mouseClick(overlay.highlight_buttons[idx], Qt.MouseButton.LeftButton)

            assert not overlay.isVisible()
            assert window.preview_return_bar.isVisible()
            assert window.preview_return_bar.move_index == target_highlight.move_index
            assert window.board_widget.is_preview_mode is True
            assert window.board_widget.preview_position == expected_preview_pos
            for pt in (
                PieceType.ROOK,
                PieceType.BISHOP,
                PieceType.GOLD,
                PieceType.SILVER,
                PieceType.PAWN,
            ):
                assert window.human_captured_widget.button_for(
                    pt
                ).count == expected_preview_pos.captured_for(Turn.SENTE).count(pt)
                assert window.agent_captured_widget.button_for(
                    pt
                ).count == expected_preview_pos.captured_for(Turn.GOTE).count(pt)
                assert not window.human_captured_widget.button_for(pt).isEnabled()
            assert not window.coaching_action_bar.hint_button.isEnabled()

            # プレビュー中の盤面クリックは完全に遮断され終局状態を改変しない (CN-COACH-INV-007)
            qtbot.mouseClick(
                window.board_widget,
                Qt.MouseButton.LeftButton,
                pos=window.board_widget.square_center(Square(file=7, rank=6)),
            )
            assert window.board_widget.selected_square is None
            after_click_snap = service.get_snapshot()
            assert after_click_snap.sfen == finished_sfen
            assert after_click_snap.move_history == finished_history
            assert after_click_snap.result == finished_result

            # 「振り返りへ戻る」でプレビュー解除し終局オーバーレイへ即復帰
            qtbot.mouseClick(window.preview_return_bar.return_button, Qt.MouseButton.LeftButton)
            assert not window.preview_return_bar.isVisible()
            assert not window.board_widget.is_preview_mode
            assert overlay.isVisible()
            assert overlay.current_review_text == expected_fallback

        # プレビュー中にヘッダー「← ホーム」を押してもプレビュー状態が安全解除される
        qtbot.mouseClick(overlay.highlight_buttons[0], Qt.MouseButton.LeftButton)
        assert window.preview_return_bar.isVisible()
        qtbot.mouseClick(window.back_to_home_button, Qt.MouseButton.LeftButton)
        assert window.is_home_view_active
        assert not window.preview_return_bar.isVisible()
        assert not window.board_widget.is_preview_mode
        window.show_game_view()
        overlay.reopen_from_preview()
        assert overlay.isVisible()

        # 9. 「ヒント控えめで再戦」→ 同 BOT（梅）＋ SupportFrequency.LOW で新規対局開始
        qtbot.mouseClick(overlay.rematch_low_support_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(
            lambda: (
                not overlay.isVisible()
                and not service.get_snapshot().is_finished
                and service.get_snapshot().support_frequency is SupportFrequency.LOW
            ),
            timeout=3000,
        )
        assert service.get_snapshot().game_mode is GameMode.COACHING
        assert service.get_snapshot().strength_level is StrengthLevel.UME
        assert window.support_frequency is SupportFrequency.LOW
        assert store.load().support_frequency is SupportFrequency.LOW

        # 10. 「次レベル BOT に挑戦」（梅 → 竹 → 松 → 松）を順次 E2E 検証
        for expected_btn_substr, expected_next_level in (
            ("竹 BOT", StrengthLevel.TAKE),
            ("松 BOT", StrengthLevel.MATSU),
            ("もう一度", StrengthLevel.MATSU),
        ):
            service.resign(Participant.HUMAN)
            qtbot.waitUntil(lambda: overlay.isVisible(), timeout=3000)
            assert expected_btn_substr in overlay.rematch_next_level_button.text()
            qtbot.mouseClick(overlay.rematch_next_level_button, Qt.MouseButton.LeftButton)
            qtbot.waitUntil(
                lambda lv=expected_next_level: (
                    not overlay.isVisible()
                    and not service.get_snapshot().is_finished
                    and service.get_snapshot().strength_level is lv
                ),
                timeout=3000,
            )
            assert service.get_snapshot().game_mode is GameMode.COACHING

        # 11. 「← 対局画面に戻る」でオーバーレイ非表示・終局バナー確認
        service.resign(Participant.HUMAN)
        qtbot.waitUntil(lambda: overlay.isVisible(), timeout=3000)
        qtbot.mouseClick(overlay.coaching_dismiss_button, Qt.MouseButton.LeftButton)
        assert not overlay.isVisible()
        assert window.result_banner.isVisible()
        assert not window.board_widget.is_preview_mode

        # 12. プレビュー経由から「🏠 ホームに戻る」で音声・タイマー・プレビュー全解放しホーム復帰
        overlay.reopen_from_preview()
        assert overlay.isVisible()
        qtbot.mouseClick(overlay.coaching_home_button, Qt.MouseButton.LeftButton)
        assert window.is_home_view_active
        assert not overlay.isVisible()
        assert not window.preview_return_bar.isVisible()
        assert not window.board_widget.is_preview_mode
        assert not window._review_fallback_timer.isActive()
        assert not window._review_voice_delay_timer.isActive()
        assert mock_voice.cancel.called
    finally:
        window.close()
        service.shutdown()


def test_coaching_e2e_mcp_connected_hybrid_review_and_voice_playback(qtbot: Any) -> None:
    """MCP 接続時のコーチ専任ハイブリッド総評到着＋読み上げ＆タイムアウトフォールバックを検証."""
    analyzer = _ScriptedAnalyzer(
        lambda pos, lv, mpv: _pick_legal_fallback(
            pos, lv, mpv, ("7g7f",) if pos.turn is Turn.SENTE else ("3c3d",)
        )
    )
    alice = get_preset_persona(PERSONA_ID_ALICE)
    service = GameApplicationService(
        initial_game_mode=GameMode.COACHING,
        initial_persona=alice,
        engine_analyzer=analyzer,
    )
    mcp_server = EmbeddedMcpServer(service, host="127.0.0.1", port=0)
    mcp_server.start()

    connected_info = McpConnectionInfo(
        running=True,
        host=mcp_server.host,
        port=mcp_server.port,
        endpoint_url=mcp_server.endpoint_url,
        agent_connected=True,
    )
    window = ShogiMainWindow(
        service,
        mcp_info=connected_info,
        confirm_callback=lambda _p, _t, _m: True,
    )
    qtbot.addWidget(window)
    window.show()
    window.show_game_view()

    coach_ready = threading.Event()
    allow_review_send = threading.Event()
    coach_done = threading.Event()
    coach_errors: list[BaseException] = []
    coach_review_text = "ふふっ、要所の歩突きがとても良かったわ！ 次は竹 BOT にも勝てますわよ！"

    def run_coach_agent() -> None:
        async def _coro() -> None:
            async with (
                streamable_http_client(mcp_server.endpoint_url) as (read_s, write_s),
                ClientSession(read_s, write_s) as session,
            ):
                await session.initialize()
                coach_ready.set()
                while True:
                    res = await session.call_tool("wait_for_turn", {"timeout_sec": 8.0})
                    sc = res.structured_content
                    assert sc is not None
                    if sc["status"] == "game_finished":
                        assert sc["match_summary"]["game_mode"] == "coaching"
                        await asyncio.to_thread(allow_review_send.wait, 8.0)
                        send_res = await session.call_tool(
                            "send_chat_message",
                            {"message": coach_review_text},
                        )
                        assert not send_res.is_error
                        assert send_res.structured_content is not None
                        assert send_res.structured_content["accepted"] is True
                        assert send_res.structured_content["game_mode"] == "coaching"
                        break

        try:
            asyncio.run(_coro())
        except BaseException as exc:  # pragma: no cover - 障害時調査用
            coach_errors.append(exc)
        finally:
            coach_done.set()

    try:
        t = threading.Thread(target=run_coach_agent, daemon=True)
        t.start()
        assert coach_ready.wait(timeout=5.0)

        speak_calls: list[str] = []

        def _fake_speak(text: str, *, voice_id: str, speed: float) -> int:
            del voice_id, speed
            speak_calls.append(text)
            return len(speak_calls)

        with patch.object(window._voice_controller, "speak", side_effect=_fake_speak):
            # 1 手進めて BOT 応手後に投了
            service.apply_move(Participant.HUMAN, "7g7f")
            qtbot.waitUntil(
                lambda: (
                    len(service.get_snapshot().move_history) == 2
                    and service.get_snapshot().current_participant is Participant.HUMAN
                ),
                timeout=3000,
            )
            service.resign(Participant.HUMAN)
            qtbot.waitUntil(lambda: window.game_over_overlay.isVisible(), timeout=3000)

            overlay = window.game_over_overlay
            # 待機ローディング中も「MCP 感想」バッジ不在＆4 操作ボタン有効
            assert overlay.is_coaching_mode is True
            assert overlay.is_review_waiting is True
            assert window._review_fallback_timer.isActive()
            assert all("MCP 感想" not in lbl.text() for lbl in overlay.findChildren(QLabel))
            assert overlay.rematch_low_support_button.isEnabled()
            assert overlay.rematch_next_level_button.isEnabled()
            assert overlay.coaching_dismiss_button.isEnabled()
            assert overlay.coaching_home_button.isEnabled()

            # コーチエージェントから MCP 経由で総評を送信 → ローディング停止・総評反映・1 回読み上げ
            allow_review_send.set()
            assert coach_done.wait(timeout=10.0)
            assert coach_errors == []

            qtbot.waitUntil(
                lambda: overlay.current_review_text == coach_review_text,
                timeout=3000,
            )
            assert overlay.is_review_waiting is False
            assert not window._review_fallback_timer.isActive()
            assert overlay.voice_button.isEnabled()
            assert speak_calls == [coach_review_text]

            # タイムアウト発生時はタッグ向けキャラ別定型総評へフォールバックすること
            window.start_coaching_rematch(
                support_frequency=SupportFrequency.NORMAL,
                strength_level=StrengthLevel.TAKE,
                human_turn=Turn.SENTE,
            )
            finished2 = service.resign(Participant.HUMAN)
            qtbot.waitUntil(lambda: overlay.isVisible(), timeout=3000)
            assert overlay.is_review_waiting is True
            window._review_fallback_timer.stop()
            window._on_review_fallback_timeout()
            expected_timeout_text = get_coaching_post_game_fallback_comment(
                alice,
                finished2.result,
                human_turn=Turn.SENTE,
            )
            assert overlay.is_review_waiting is False
            assert overlay.current_review_text == expected_timeout_text
    finally:
        allow_review_send.set()
        window.close()
        service.shutdown()
        mcp_server.stop()


def test_normal_mode_game_over_overlay_non_regression_e2e(qtbot: Any) -> None:
    """通常対局モードの既存終局オーバーレイ挙動がコーチング導入後も退行していないことを検証."""
    service = GameApplicationService(initial_persona=get_preset_persona(PERSONA_ID_ALICE))
    mock_audio, mock_voice = _build_mock_audio_and_voice()
    window = ShogiMainWindow(
        service,
        audio_manager=mock_audio,
        voice_controller=mock_voice,
        confirm_callback=lambda _p, _t, _m: True,
        new_game_chooser=lambda _p, _d: Turn.SENTE,
    )
    qtbot.addWidget(window)
    window.show()

    try:
        # HOME で通常対局を開始
        assert window.home_view.selected_game_mode is GameMode.NORMAL
        qtbot.mouseClick(window.home_view.normal_mode_card, Qt.MouseButton.LeftButton)
        qtbot.mouseClick(window.home_view.next_to_confirm_button, Qt.MouseButton.LeftButton)
        qtbot.mouseClick(window.home_view.start_game_button, Qt.MouseButton.LeftButton)
        assert window.is_game_view_active

        # 終局
        service.resign(Participant.AGENT)
        qtbot.waitUntil(lambda: window.game_over_overlay.isVisible(), timeout=3000)

        overlay = window.game_over_overlay
        assert overlay.is_coaching_mode is False
        assert overlay.badge_label.text() == "終局"
        assert "あなたの勝ち！" in overlay.headline_label.text()
        assert overlay.meta_card.isVisible()
        assert overlay.normal_actions_container.isVisible()
        assert not overlay.coaching_tag_subtitle_label.isVisible()
        assert not overlay.coaching_summary_section.isVisible()
        assert not overlay.coaching_highlights_section.isVisible()
        assert not overlay.coaching_actions_container.isVisible()
        assert not window.preview_return_bar.isVisible()

        # 既存の「もう一度対局する」ボタンで通常対局が再開すること
        qtbot.mouseClick(overlay.rematch_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: not service.get_snapshot().is_finished, timeout=3000)
        assert service.get_snapshot().game_mode is GameMode.NORMAL
        assert not overlay.isVisible()
    finally:
        window.close()
        service.shutdown()


def test_coaching_e2e_preview_boundary_out_of_range_and_async_review_update(
    qtbot: Any,
) -> None:
    """プレビュー範囲外 move_index ガードおよびプレビュー中の総評到着／タイムアウト復帰を検証."""
    analyzer = _ScriptedAnalyzer(
        lambda pos, lv, mpv: _pick_legal_fallback(
            pos, lv, mpv, ("7g7f",) if pos.turn is Turn.SENTE else ("3c3d",)
        )
    )
    alice = get_preset_persona(PERSONA_ID_ALICE)
    service = GameApplicationService(
        initial_game_mode=GameMode.COACHING,
        initial_persona=alice,
        engine_analyzer=analyzer,
    )
    connected_info = McpConnectionInfo(
        running=True,
        host="127.0.0.1",
        port=8765,
        endpoint_url="http://127.0.0.1:8765/mcp",
        agent_connected=True,
    )
    mock_audio, mock_voice = _build_mock_audio_and_voice()
    window = ShogiMainWindow(
        service,
        mcp_info=connected_info,
        audio_manager=mock_audio,
        voice_controller=mock_voice,
        confirm_callback=lambda _p, _t, _m: True,
    )
    qtbot.addWidget(window)
    window.show()
    window.show_game_view()

    try:
        # 2 手進めて終局（MCP 接続状態のため応答待ちローディングで開始）
        service.apply_move(Participant.HUMAN, "7g7f")
        qtbot.waitUntil(
            lambda: (
                len(service.get_snapshot().move_history) == 2
                and service.get_snapshot().current_participant is Participant.HUMAN
            ),
            timeout=3000,
        )
        finished = service.resign(Participant.HUMAN)
        qtbot.waitUntil(lambda: window.game_over_overlay.isVisible(), timeout=3000)

        overlay = window.game_over_overlay
        assert overlay.is_review_waiting is True

        # 1. 範囲外 move_index（負値・手数超過）はプレビューへ遷移せず安全に無視されること
        for invalid_idx in (-1, len(finished.move_history) + 1):
            overlay.highlight_preview_requested.emit(invalid_idx)
            QApplication.processEvents()
            assert overlay.isVisible()
            assert not window.board_widget.is_preview_mode
            assert not window.preview_return_bar.isVisible()
            assert service.get_snapshot().sfen == finished.sfen

        # 2. プレビュー中に MCP 総評が到着しても勝手に再表示されず、「振り返りへ戻る」で反映される
        overlay.highlight_preview_requested.emit(1)
        assert not overlay.isVisible()
        assert window.board_widget.is_preview_mode is True
        assert window.preview_return_bar.isVisible()

        arrived_review = "プレビュー中に届いたコーチからの総評ですわ！"
        service.send_chat(Participant.AGENT, arrived_review)
        qtbot.waitUntil(lambda: overlay.current_review_text == arrived_review, timeout=3000)
        # 勝手にオーバーレイを再表示しない
        assert not overlay.isVisible()
        assert window.board_widget.is_preview_mode is True

        qtbot.mouseClick(window.preview_return_bar.return_button, Qt.MouseButton.LeftButton)
        assert overlay.isVisible()
        assert not window.board_widget.is_preview_mode
        assert not window.preview_return_bar.isVisible()
        assert overlay.is_review_waiting is False
        assert overlay.current_review_text == arrived_review

        # 3. プレビュー中のタイムアウトでも勝手に再表示されず、「振り返りへ戻る」で定型総評を表示
        window.start_coaching_rematch(
            support_frequency=SupportFrequency.NORMAL,
            strength_level=StrengthLevel.TAKE,
            human_turn=Turn.SENTE,
        )
        service.apply_move(Participant.HUMAN, "7g7f")
        qtbot.waitUntil(
            lambda: (
                len(service.get_snapshot().move_history) == 2
                and service.get_snapshot().current_participant is Participant.HUMAN
            ),
            timeout=3000,
        )
        finished2 = service.resign(Participant.HUMAN)
        qtbot.waitUntil(lambda: overlay.isVisible(), timeout=3000)
        assert overlay.is_review_waiting is True

        overlay.highlight_preview_requested.emit(1)
        assert not overlay.isVisible()
        assert window.board_widget.is_preview_mode is True

        window._review_fallback_timer.stop()
        window._on_review_fallback_timeout()
        expected_fallback = get_coaching_post_game_fallback_comment(
            alice,
            finished2.result,
            human_turn=Turn.SENTE,
        )
        assert not overlay.isVisible()
        assert overlay.is_review_waiting is False
        assert overlay.current_review_text == expected_fallback

        qtbot.mouseClick(window.preview_return_bar.return_button, Qt.MouseButton.LeftButton)
        assert overlay.isVisible()
        assert not window.board_widget.is_preview_mode
        assert overlay.current_review_text == expected_fallback
    finally:
        window.close()
        service.shutdown()
