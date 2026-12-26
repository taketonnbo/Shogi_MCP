"""BGM シーン連動・SE イベント連動・音声設定 UI・永続化の GUI テスト (CN-AUD-001〜004)."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from PySide6.QtCore import Qt

from shogi_mcp.application import (
    AudioSettings,
    AudioSettingsStore,
    FileMatchHistoryStore,
    GameApplicationService,
    GameSnapshot,
)
from shogi_mcp.domain import (
    Board,
    CapturedPieces,
    GameEndReason,
    GameMode,
    GameResult,
    Move,
    Participant,
    Piece,
    PieceType,
    Position,
    Square,
    Turn,
)
from shogi_mcp.gui import (
    BGM_TRACK_HOME,
    BGM_TRACK_MATCH_CLIMAX,
    BGM_TRACK_MATCH_COACHING,
    BGM_TRACK_MATCH_NORMAL,
    BGM_TRACK_RESULT_LOSE,
    BGM_TRACK_RESULT_WIN,
    BGM_TRACK_REVIEW,
    DEFAULT_DUCK_RATIO,
    SE_CHAT_RECEIVE,
    SE_CHECK,
    SE_GAME_OVER,
    SE_GAME_START,
    SE_INVALID,
    SE_MOVE_CAPTURE,
    SE_MOVE_NORMAL,
    SE_PROMOTE,
    SE_SELECT,
    AudioManager,
    AudioSettingsDialog,
    ReviewReturnTarget,
    ShogiMainWindow,
)


class _RecordingAudioManager(AudioManager):
    """再生要求を記録するテスト用 AudioManager（常にサイレント）."""

    def __init__(self, settings: AudioSettings | None = None) -> None:
        with patch("shogi_mcp.gui.audio_manager.has_audio_output_device", return_value=False):
            super().__init__(settings=settings)
        self.bgm_calls: list[tuple[str, bool]] = []
        self.se_calls: list[str] = []
        self.applied_settings: list[AudioSettings] = []
        self.shutdown_count = 0

    def play_bgm(self, track_id: str, *, loop: bool = True, fade_ms: int = 450) -> bool:
        self.bgm_calls.append((track_id, loop))
        self._current_bgm_track = track_id
        self._current_bgm_loop = loop
        return True

    def play_se(self, se_id: str) -> bool:
        if self._settings.se_muted or self._settings.effective_se_volume <= 0.0:
            return False
        self.se_calls.append(se_id)
        return True

    def apply_settings(self, settings: AudioSettings) -> None:
        super().apply_settings(settings)
        self.applied_settings.append(self._settings)

    def shutdown(self) -> None:
        self.shutdown_count += 1
        super().shutdown()


def _make_window(
    qtbot: Any,
    tmp_path: Path,
    *,
    service: GameApplicationService | None = None,
    initial_settings: AudioSettings | None = None,
) -> tuple[ShogiMainWindow, GameApplicationService, _RecordingAudioManager, AudioSettingsStore]:
    svc = service if service is not None else GameApplicationService()
    store = AudioSettingsStore(tmp_path)
    if initial_settings is not None:
        store.save(initial_settings)
    audio = _RecordingAudioManager(settings=initial_settings)
    window = ShogiMainWindow(
        svc,
        audio_manager=audio,
        audio_settings_store=store,
        confirm_callback=lambda _p, _t, _m: True,
        new_game_chooser=lambda _p, _t: Turn.SENTE,
    )
    qtbot.addWidget(window)
    return window, svc, audio, store


def _start_game_from_home(qtbot: Any, window: ShogiMainWindow) -> None:
    """ホーム画面のウィザード Step 1 -> 2 -> 3 を辿って対局を開始する."""
    hv = window.home_view
    qtbot.mouseClick(hv.normal_mode_card, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(hv.next_to_confirm_button, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(hv.start_game_button, Qt.MouseButton.LeftButton)


def test_bgm_transitions_home_match_result_and_shutdown(qtbot: Any, tmp_path: Path) -> None:
    window, svc, audio, _store = _make_window(qtbot, tmp_path)

    # 起動直後はホーム画面 BGM（ループ）
    assert window.is_home_view_active
    assert audio.bgm_calls[-1] == (BGM_TRACK_HOME, True)

    # 対局開始 → 通常対局 BGM（ループ）+ game_start SE
    audio.bgm_calls.clear()
    audio.se_calls.clear()
    _start_game_from_home(qtbot, window)
    assert window.is_game_view_active
    assert audio.bgm_calls[-1] == (BGM_TRACK_MATCH_NORMAL, True)
    assert SE_GAME_START in audio.se_calls

    # 投了（人間の敗北）→ result_lose BGM（ワンショット）+ game_over SE
    audio.bgm_calls.clear()
    audio.se_calls.clear()
    window._on_resign_clicked()
    assert audio.bgm_calls[-1] == (BGM_TRACK_RESULT_LOSE, False)
    assert SE_GAME_OVER in audio.se_calls

    # ホーム復帰 → home BGM（ループ）
    audio.bgm_calls.clear()
    window.show_home_view()
    assert audio.bgm_calls[-1] == (BGM_TRACK_HOME, True)

    # 新規対局を開始して AI 側投了（人間の勝利）→ result_win BGM（ワンショット）
    _start_game_from_home(qtbot, window)
    audio.bgm_calls.clear()
    audio.se_calls.clear()
    snap = svc.resign(Participant.AGENT)
    window._apply_snapshot(snap)
    assert audio.bgm_calls[-1] == (BGM_TRACK_RESULT_WIN, False)
    assert SE_GAME_OVER in audio.se_calls

    # 終了時に AudioManager.shutdown() が呼ばれる
    window.close()
    assert audio.shutdown_count >= 1


def test_climax_bgm_triggered_by_move_threshold(qtbot: Any, tmp_path: Path) -> None:
    window, svc, audio, _store = _make_window(qtbot, tmp_path)
    _start_game_from_home(qtbot, window)
    audio.bgm_calls.clear()

    base_snap = svc.get_snapshot()
    dummy_moves = tuple(Move(from_square=Square(7, 7), to_square=Square(7, 6)) for _ in range(60))
    climax_snap = replace(
        base_snap,
        revision=base_snap.revision + 1,
        move_history=dummy_moves,
        last_move=dummy_moves[-1],
    )
    window._apply_snapshot(climax_snap)
    assert audio.bgm_calls[-1] == (BGM_TRACK_MATCH_CLIMAX, True)


def test_bgm_transitions_coaching_mode_uses_coaching_track(qtbot: Any, tmp_path: Path) -> None:
    window, svc, audio, _store = _make_window(qtbot, tmp_path)

    # コーチングモード開始 → コーチング用 BGM（ループ）+ game_start SE
    audio.bgm_calls.clear()
    audio.se_calls.clear()
    hv = window.home_view
    qtbot.mouseClick(hv.coaching_mode_card, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(hv.next_to_confirm_button, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(hv.start_game_button, Qt.MouseButton.LeftButton)
    assert window.is_game_view_active
    assert svc.get_snapshot().game_mode is GameMode.COACHING
    assert audio.bgm_calls[-1] == (BGM_TRACK_MATCH_COACHING, True)
    assert SE_GAME_START in audio.se_calls

    # 通常対局へ切り替えると match_normal BGM（Refined Festive Salon）へ遷移
    audio.bgm_calls.clear()
    window.show_home_view()
    assert audio.bgm_calls[-1] == (BGM_TRACK_HOME, True)
    _start_game_from_home(qtbot, window)
    assert svc.get_snapshot().game_mode is GameMode.NORMAL
    assert audio.bgm_calls[-1] == (BGM_TRACK_MATCH_NORMAL, True)

    # 再度コーチングモードを開始し、王手・60 手到達時の climax BGM・終局 BGM 切替を確認
    audio.bgm_calls.clear()
    window.show_home_view()
    assert audio.bgm_calls[-1] == (BGM_TRACK_HOME, True)
    qtbot.mouseClick(hv.coaching_mode_card, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(hv.next_to_confirm_button, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(hv.start_game_button, Qt.MouseButton.LeftButton)
    assert svc.get_snapshot().game_mode is GameMode.COACHING
    assert audio.bgm_calls[-1] == (BGM_TRACK_MATCH_COACHING, True)

    # 王手発生時は 60 手未満でも climax BGM へ切替
    audio.bgm_calls.clear()
    base_snap = svc.get_snapshot()
    check_pos = Position(
        board=_board_with(
            {
                Square(5, 9): Piece(Turn.SENTE, PieceType.KING),
                Square(5, 1): Piece(Turn.GOTE, PieceType.KING),
                Square(5, 2): Piece(Turn.SENTE, PieceType.GOLD),
            }
        ),
        turn=Turn.GOTE,
        sente_captured=CapturedPieces.empty(),
        gote_captured=CapturedPieces.empty(),
    )
    check_snap = replace(
        base_snap,
        revision=base_snap.revision + 1,
        position=check_pos,
        move_history=(Move(from_square=Square(5, 3), to_square=Square(5, 2)),),
        last_move=Move(from_square=Square(5, 3), to_square=Square(5, 2)),
    )
    window._apply_snapshot(check_snap)
    assert audio.bgm_calls[-1] == (BGM_TRACK_MATCH_CLIMAX, True)

    # 60 手到達時もコーチングモードで climax BGM へ切替
    audio.bgm_calls.clear()
    dummy_moves = tuple(Move(from_square=Square(7, 7), to_square=Square(7, 6)) for _ in range(60))
    climax_snap = replace(
        base_snap,
        revision=base_snap.revision + 2,
        move_history=dummy_moves,
        last_move=dummy_moves[-1],
    )
    window._apply_snapshot(climax_snap)
    assert audio.bgm_calls[-1] == (BGM_TRACK_MATCH_CLIMAX, True)

    # 終局（人間勝利）→ result_win BGM（ワンショット）
    audio.bgm_calls.clear()
    win_snap = replace(
        base_snap,
        revision=base_snap.revision + 3,
        result=GameResult(winner=base_snap.human_turn, reason=GameEndReason.RESIGNATION),
    )
    window._apply_snapshot(win_snap)
    assert audio.bgm_calls[-1] == (BGM_TRACK_RESULT_WIN, False)


def test_bgm_transitions_review_view_and_return_targets(qtbot: Any, tmp_path: Path) -> None:
    history_store = FileMatchHistoryStore(tmp_path / "history")
    svc = GameApplicationService(history_repository=history_store)
    window, svc, audio, _store = _make_window(qtbot, tmp_path, service=svc)

    # 1 局対局して履歴レコードを作成する（敗北終局）
    _start_game_from_home(qtbot, window)
    snap = svc.resign(Participant.HUMAN)
    window._apply_snapshot(snap)
    assert audio.bgm_calls[-1] == (BGM_TRACK_RESULT_LOSE, False)
    latest = svc.get_latest_history_entry()
    assert latest is not None

    # 終局オーバーレイ → 振り返り画面 → review BGM（ループ）
    audio.bgm_calls.clear()
    assert window.open_review_for_current_game() is True
    assert window.is_review_view_active
    assert audio.bgm_calls[-1] == (BGM_TRACK_REVIEW, True)
    assert window._resolve_scene_bgm() == (BGM_TRACK_REVIEW, True)

    # 振り返り画面の review BGM 再生中にも既存ダッキング比率（0.30）が効くこと
    base_vol = audio.settings.effective_bgm_volume
    audio.set_ducking(True)
    assert audio.current_bgm_output_volume == pytest.approx(base_vol * DEFAULT_DUCK_RATIO)
    audio.set_ducking(False)
    assert audio.current_bgm_output_volume == pytest.approx(base_vol)

    # 終局画面へ戻る → 敗北終局 BGM（ワンショット）へ復帰
    audio.bgm_calls.clear()
    window._on_review_return_requested(ReviewReturnTarget.GAME_OVER)
    assert window.is_game_view_active
    assert audio.bgm_calls[-1] == (BGM_TRACK_RESULT_LOSE, False)

    # 勝利終局 → 振り返り画面 → 終局画面へ戻る → 勝利終局 BGM（ワンショット）
    _start_game_from_home(qtbot, window)
    win_snap = svc.resign(Participant.AGENT)
    window._apply_snapshot(win_snap)
    assert audio.bgm_calls[-1] == (BGM_TRACK_RESULT_WIN, False)
    audio.bgm_calls.clear()
    assert window.open_review_for_current_game() is True
    assert audio.bgm_calls[-1] == (BGM_TRACK_REVIEW, True)
    audio.bgm_calls.clear()
    window._on_review_return_requested(ReviewReturnTarget.GAME_OVER)
    assert audio.bgm_calls[-1] == (BGM_TRACK_RESULT_WIN, False)

    # ホーム画面 → home BGM → 直前振り返り → review BGM → ホームへ戻る → home BGM
    audio.bgm_calls.clear()
    window.show_home_view()
    assert window.is_home_view_active
    assert audio.bgm_calls[-1] == (BGM_TRACK_HOME, True)
    audio.bgm_calls.clear()
    assert window.review_latest_history() is True
    assert window.is_review_view_active
    assert audio.bgm_calls[-1] == (BGM_TRACK_REVIEW, True)
    audio.bgm_calls.clear()
    window._on_review_return_requested(ReviewReturnTarget.HOME)
    assert window.is_home_view_active
    assert audio.bgm_calls[-1] == (BGM_TRACK_HOME, True)

    # 履歴一覧画面 → home BGM → 振り返り画面 → review BGM → 履歴一覧へ戻る → home BGM
    audio.bgm_calls.clear()
    window.show_history_view()
    assert window.is_history_view_active
    assert audio.bgm_calls[-1] == (BGM_TRACK_HOME, True)
    assert window._resolve_scene_bgm() == (BGM_TRACK_HOME, True)
    audio.bgm_calls.clear()
    assert (
        window.open_review_for_record(
            latest.record_id,
            return_target=ReviewReturnTarget.HISTORY,
        )
        is True
    )
    assert window.is_review_view_active
    assert audio.bgm_calls[-1] == (BGM_TRACK_REVIEW, True)
    audio.bgm_calls.clear()
    window._on_review_return_requested(ReviewReturnTarget.HISTORY)
    assert window.is_history_view_active
    assert audio.bgm_calls[-1] == (BGM_TRACK_HOME, True)


def test_board_selection_normal_move_and_invalid_se(qtbot: Any, tmp_path: Path) -> None:
    window, svc, audio, _store = _make_window(qtbot, tmp_path)
    _start_game_from_home(qtbot, window)
    audio.se_calls.clear()

    # 自分の駒（7七歩）選択 → select SE
    pos_77 = window.board_widget.square_center(Square(7, 7))
    qtbot.mouseClick(window.board_widget, Qt.MouseButton.LeftButton, pos=pos_77)
    assert audio.se_calls[-1] == SE_SELECT

    # 選択中に移動不可マス（1一）をクリック → invalid SE
    audio.se_calls.clear()
    pos_11 = window.board_widget.square_center(Square(1, 1))
    qtbot.mouseClick(window.board_widget, Qt.MouseButton.LeftButton, pos=pos_11)
    assert audio.se_calls[-1] == SE_INVALID

    # 再び 7七歩を選択して 7六へ通常手 → move_normal SE
    audio.se_calls.clear()
    qtbot.mouseClick(window.board_widget, Qt.MouseButton.LeftButton, pos=pos_77)
    pos_76 = window.board_widget.square_center(Square(7, 6))
    qtbot.mouseClick(window.board_widget, Qt.MouseButton.LeftButton, pos=pos_76)
    assert SE_SELECT in audio.se_calls
    assert SE_MOVE_NORMAL in audio.se_calls

    # エージェント応答待ち中の盤面クリック → invalid SE
    audio.se_calls.clear()
    qtbot.mouseClick(window.board_widget, Qt.MouseButton.LeftButton, pos=pos_76)
    assert audio.se_calls[-1] == SE_INVALID

    # 不正手シグナル直接投入でも invalid SE
    audio.se_calls.clear()
    window._on_human_move(Move(from_square=Square(1, 1), to_square=Square(1, 2)))
    assert audio.se_calls[-1] == SE_INVALID


def _board_with(pieces: dict[Square, Piece]) -> Board:
    board = Board.empty()
    for sq, piece in pieces.items():
        board = board.with_piece(sq, piece)
    return board


def test_capture_promote_check_and_drop_se(qtbot: Any, tmp_path: Path) -> None:
    window, svc, audio, _store = _make_window(qtbot, tmp_path)
    _start_game_from_home(qtbot, window)

    kings = {
        Square(5, 1): Piece(Turn.GOTE, PieceType.KING),
        Square(5, 9): Piece(Turn.SENTE, PieceType.KING),
    }

    # 1. 駒取り SE の検証（prev の移動先に相手駒が存在）
    prev_pos = Position(
        board=_board_with(
            {
                **kings,
                Square(7, 6): Piece(Turn.GOTE, PieceType.PAWN),
                Square(7, 7): Piece(Turn.SENTE, PieceType.PAWN),
            }
        ),
        turn=Turn.SENTE,
        sente_captured=CapturedPieces.empty(),
        gote_captured=CapturedPieces.empty(),
    )
    after_capture = Position(
        board=_board_with({**kings, Square(7, 6): Piece(Turn.SENTE, PieceType.PAWN)}),
        turn=Turn.GOTE,
        sente_captured=CapturedPieces.empty().add(PieceType.PAWN),
        gote_captured=CapturedPieces.empty(),
    )
    capture_move = Move(from_square=Square(7, 7), to_square=Square(7, 6))
    base = svc.get_snapshot()
    prev_snap = replace(base, revision=100, position=prev_pos, move_history=(), last_move=None)
    cap_snap = replace(
        base,
        revision=101,
        position=after_capture,
        move_history=(capture_move,),
        last_move=capture_move,
    )
    audio.se_calls.clear()
    window._current_snapshot = prev_snap
    window._apply_snapshot(cap_snap)
    assert SE_MOVE_CAPTURE in audio.se_calls

    # 2. 持ち駒打ち SE の検証
    drop_move = Move(to_square=Square(5, 5), drop_piece=PieceType.PAWN)
    after_drop = Position(
        board=_board_with(
            {
                **kings,
                Square(5, 5): Piece(Turn.SENTE, PieceType.PAWN),
                Square(7, 6): Piece(Turn.SENTE, PieceType.PAWN),
            }
        ),
        turn=Turn.GOTE,
        sente_captured=CapturedPieces.empty(),
        gote_captured=CapturedPieces.empty(),
    )
    drop_snap = replace(
        base,
        revision=102,
        position=after_drop,
        move_history=(capture_move, drop_move),
        last_move=drop_move,
    )
    audio.se_calls.clear()
    window._apply_snapshot(drop_snap)
    assert SE_MOVE_CAPTURE in audio.se_calls

    # 3. 成り確定 SE の検証
    promote_move = Move(from_square=Square(7, 4), to_square=Square(7, 3), promote=True)
    after_promote = Position(
        board=_board_with(
            {
                **kings,
                Square(7, 3): Piece(Turn.SENTE, PieceType.PAWN, promoted=True),
                Square(5, 5): Piece(Turn.SENTE, PieceType.PAWN),
            }
        ),
        turn=Turn.GOTE,
        sente_captured=CapturedPieces.empty(),
        gote_captured=CapturedPieces.empty(),
    )
    promote_snap = replace(
        base,
        revision=103,
        position=after_promote,
        move_history=(capture_move, drop_move, promote_move),
        last_move=promote_move,
    )
    audio.se_calls.clear()
    window._apply_snapshot(promote_snap)
    assert SE_PROMOTE in audio.se_calls

    # 4. 王手 SE + #105 カットイン連携フック（check_detected シグナル）+ climax BGM
    detected_checks: list[GameSnapshot] = []
    window.check_detected.connect(lambda s: detected_checks.append(s))

    check_pos = Position(
        board=_board_with({**kings, Square(5, 2): Piece(Turn.SENTE, PieceType.ROOK)}),
        turn=Turn.GOTE,
        sente_captured=CapturedPieces.empty(),
        gote_captured=CapturedPieces.empty(),
    )
    check_move = Move(from_square=Square(5, 5), to_square=Square(5, 2))
    check_snap = replace(
        base,
        revision=104,
        position=check_pos,
        move_history=(capture_move, drop_move, promote_move, check_move),
        last_move=check_move,
    )
    audio.se_calls.clear()
    audio.bgm_calls.clear()
    window._apply_snapshot(check_snap)
    assert SE_CHECK in audio.se_calls
    assert audio.bgm_calls[-1] == (BGM_TRACK_MATCH_CLIMAX, True)
    assert len(detected_checks) == 1
    assert detected_checks[0].revision == 104

    # 5. 持ち駒選択 SE の検証
    hand_pos = Position(
        board=_board_with(kings),
        turn=Turn.SENTE,
        sente_captured=CapturedPieces.empty().add(PieceType.PAWN),
        gote_captured=CapturedPieces.empty(),
    )
    hand_snap = replace(
        base,
        revision=105,
        position=hand_pos,
        current_participant=Participant.HUMAN,
    )
    window._apply_snapshot(hand_snap)
    audio.se_calls.clear()
    pawn_btn = window.human_captured_widget.button_for(PieceType.PAWN)
    assert pawn_btn.isEnabled()
    qtbot.mouseClick(pawn_btn, Qt.MouseButton.LeftButton)
    assert audio.se_calls[-1] == SE_SELECT


def test_chat_receive_se_only_for_agent_and_not_during_voice(qtbot: Any, tmp_path: Path) -> None:
    window, svc, audio, _store = _make_window(qtbot, tmp_path)
    _start_game_from_home(qtbot, window)
    audio.se_calls.clear()

    # 人間の発言では chat_receive は鳴らない
    svc.send_chat(Participant.HUMAN, "よろしくお願いします")
    qtbot.waitUntil(lambda: len(window.chat_panel.messages) == 1, timeout=1000)
    assert SE_CHAT_RECEIVE not in audio.se_calls

    # AI 発言では chat_receive が鳴る
    svc.send_chat(Participant.AGENT, "こちらこそお願いします！")
    qtbot.waitUntil(lambda: len(window.chat_panel.messages) == 2, timeout=1000)
    assert audio.se_calls.count(SE_CHAT_RECEIVE) == 1

    # ボイス再生中は重複回避のため chat_receive をスキップする
    audio._is_voice_playing = True
    try:
        svc.send_chat(Participant.AGENT, "次は七六歩ですね。")
        qtbot.waitUntil(lambda: len(window.chat_panel.messages) == 3, timeout=1000)
    finally:
        audio._is_voice_playing = False
    assert audio.se_calls.count(SE_CHAT_RECEIVE) == 1


def test_audio_settings_dialog_and_quick_mute_persist(qtbot: Any, tmp_path: Path) -> None:
    window, _svc, audio, store = _make_window(qtbot, tmp_path)

    # ホーム画面から音声設定ダイアログを開く
    qtbot.mouseClick(window.home_view.audio_settings_button, Qt.MouseButton.LeftButton)
    dialog = window.active_audio_settings_dialog
    assert isinstance(dialog, AudioSettingsDialog)

    dialog.bgm_slider.setValue(35)
    dialog.se_slider.setValue(50)
    dialog.voice_slider.setValue(20)
    dialog.tts_enabled_checkbox.setChecked(False)
    dialog.cutin_enabled_checkbox.setChecked(False)

    # ボイス読み上げ OFF でスライダーとミュートが無効化される
    assert not dialog.voice_slider.isEnabled()
    assert not dialog.voice_mute_checkbox.isEnabled()

    # 即時反映＆永続化されていること
    assert audio.settings.bgm_volume == pytest.approx(0.35)
    assert audio.settings.se_volume == pytest.approx(0.50)
    assert audio.settings.voice_volume == pytest.approx(0.20)
    assert audio.settings.tts_enabled is False
    assert audio.settings.cutin_enabled is False

    reloaded = store.load()
    assert reloaded == audio.settings

    # 既定値リセット
    qtbot.mouseClick(dialog.reset_button, Qt.MouseButton.LeftButton)
    assert store.load() == AudioSettings()
    qtbot.mouseClick(dialog.close_button, Qt.MouseButton.LeftButton)
    assert window.active_audio_settings_dialog is None

    # 対局画面のクイックミュートで全ミュート ⇄ 解除がホームとも同期し永続化される
    _start_game_from_home(qtbot, window)
    qtbot.mouseClick(window.game_audio_mute_button, Qt.MouseButton.LeftButton)
    assert audio.settings.bgm_muted is True
    assert audio.settings.se_muted is True
    assert audio.settings.voice_muted is True
    assert window.home_view.audio_mute_button.property("muted") == "true"
    assert window.game_audio_mute_button.property("muted") == "true"
    assert store.load().bgm_muted is True
    assert audio.play_se(SE_SELECT) is False

    # 解除
    qtbot.mouseClick(window.home_view.audio_mute_button, Qt.MouseButton.LeftButton)
    assert audio.settings.bgm_muted is False
    assert audio.settings.se_muted is False
    assert audio.settings.voice_muted is False
    assert window.game_audio_mute_button.property("muted") == "false"
    assert store.load().se_muted is False


def test_quick_mute_restores_individual_mute_flags(qtbot: Any, tmp_path: Path) -> None:
    initial = AudioSettings(bgm_muted=True, se_muted=False, voice_muted=False)
    window, _svc, audio, _store = _make_window(qtbot, tmp_path, initial_settings=initial)
    assert audio.settings.bgm_muted is True

    # 一括ミュート → 解除で元の個別ミュート状態を復元する
    window.toggle_quick_mute()
    assert audio.settings.bgm_muted is True
    assert audio.settings.se_muted is True
    assert audio.settings.voice_muted is True

    window.toggle_quick_mute()
    assert audio.settings.bgm_muted is True
    assert audio.settings.se_muted is False
    assert audio.settings.voice_muted is False


def test_main_window_without_audio_di_works_safely(qtbot: Any) -> None:
    with patch("shogi_mcp.gui.audio_manager.has_audio_output_device", return_value=False):
        svc = GameApplicationService()
        window = ShogiMainWindow(svc)
        qtbot.addWidget(window)
        assert isinstance(window.audio_manager, AudioManager)
        assert window.audio_manager.current_bgm_track == BGM_TRACK_HOME
        window.close()


def test_draw_result_plays_lose_bgm_oneshot(qtbot: Any, tmp_path: Path) -> None:
    window, svc, audio, _store = _make_window(qtbot, tmp_path)
    _start_game_from_home(qtbot, window)
    audio.bgm_calls.clear()

    base = svc.get_snapshot()
    draw_snap = replace(
        base,
        revision=base.revision + 1,
        result=GameResult(winner=None, reason=GameEndReason.REPETITION),
    )
    window._apply_snapshot(draw_snap)
    assert audio.bgm_calls[-1] == (BGM_TRACK_RESULT_LOSE, False)


def test_game_over_se_suppressed_on_home_and_played_once_on_game_view(
    qtbot: Any, tmp_path: Path
) -> None:
    window, svc, audio, _store = _make_window(qtbot, tmp_path)
    assert window.is_home_view_active
    audio.se_calls.clear()
    audio.bgm_calls.clear()

    # ホーム画面表示中に終局しても SE_GAME_OVER は鳴らず、フラグも消費されない
    finished = svc.resign(Participant.AGENT)
    window._apply_snapshot(finished)
    window._on_game_finished(finished)
    assert SE_GAME_OVER not in audio.se_calls

    # 対局画面へ切り替えたタイミングで 1 回だけ SE_GAME_OVER が鳴り、勝利 BGM に切り替わる
    window.show_game_view()
    assert audio.se_calls.count(SE_GAME_OVER) == 1
    assert audio.bgm_calls[-1] == (BGM_TRACK_RESULT_WIN, False)

    # _on_game_finished の重複呼び出しや再表示でも二重再生されない
    window._on_game_finished(finished)
    window.show_home_view()
    window.show_game_view()
    assert audio.se_calls.count(SE_GAME_OVER) == 1


def test_chat_receive_se_suppressed_on_home_view(qtbot: Any, tmp_path: Path) -> None:
    window, svc, audio, _store = _make_window(qtbot, tmp_path)
    assert window.is_home_view_active
    audio.se_calls.clear()

    msg = svc.send_chat(Participant.AGENT, "ホーム滞在中のテスト発言")
    snap = svc.get_snapshot()
    window._current_snapshot = snap
    window._on_chat_added(msg)
    assert SE_CHAT_RECEIVE not in audio.se_calls


def test_slider_volume_change_debounces_and_flushes_save(qtbot: Any, tmp_path: Path) -> None:
    window, _svc, audio, store = _make_window(qtbot, tmp_path)
    qtbot.mouseClick(window.home_view.audio_settings_button, Qt.MouseButton.LeftButton)
    dialog = window.active_audio_settings_dialog
    assert isinstance(dialog, AudioSettingsDialog)

    with patch.object(store, "save", wraps=store.save) as mock_save:
        # 連続ドラッグを模擬: AudioManager には即時反映され、ファイル保存はデバウンスされる
        dialog.bgm_slider.setValue(40)
        dialog.bgm_slider.setValue(45)
        dialog.bgm_slider.setValue(55)
        assert audio.settings.bgm_volume == pytest.approx(0.55)
        assert mock_save.call_count == 0

        # スライダー解放で即座に 1 回だけフラッシュ保存される
        dialog.bgm_slider.sliderReleased.emit()
        assert mock_save.call_count == 1
        assert store.load().bgm_volume == pytest.approx(0.55)

        # さらに変更してダイアログを閉じたときも確実にフラッシュ保存される
        dialog.se_slider.setValue(25)
        assert mock_save.call_count == 1
        dialog.accept()
        assert mock_save.call_count == 2
        assert store.load().se_volume == pytest.approx(0.25)


def test_theme_checkbox_preserves_native_indicator() -> None:
    from shogi_mcp.gui import build_app_stylesheet

    qss = build_app_stylesheet()
    assert "QCheckBox::indicator" not in qss
    assert "QCheckBox {" in qss
    assert "QCheckBox:disabled {" in qss
