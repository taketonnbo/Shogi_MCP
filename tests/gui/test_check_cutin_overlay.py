"""王手カットイン演出オーバーレイ（案 B: 和紙巻物・墨筆一閃型）の GUI テスト."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QWidget

from shogi_mcp.application import (
    AgentPersona,
    AudioSettings,
    AudioSettingsStore,
    GameApplicationService,
    get_preset_persona,
)
from shogi_mcp.domain import (
    Board,
    CapturedPieces,
    GameEndReason,
    GameResult,
    Move,
    Participant,
    Piece,
    PieceType,
    Position,
    Square,
    Turn,
)
from shogi_mcp.gui import SE_CHECK, AudioManager, CheckCutInOverlay, ShogiMainWindow


class _RecordingAudioManager(AudioManager):
    """再生要求を記録するサイレントテスト用 AudioManager."""

    def __init__(self, settings: AudioSettings | None = None) -> None:
        with patch("shogi_mcp.gui.audio_manager.has_audio_output_device", return_value=False):
            super().__init__(settings=settings)
        self.se_calls: list[str] = []

    def play_bgm(self, track_id: str, *, loop: bool = True, fade_ms: int = 450) -> bool:
        self._current_bgm_track = track_id
        self._current_bgm_loop = loop
        return True

    def play_se(self, se_id: str) -> bool:
        if self._settings.se_muted or self._settings.effective_se_volume <= 0.0:
            return False
        self.se_calls.append(se_id)
        return True


def _board_with(pieces: dict[Square, Piece]) -> Board:
    board = Board.empty()
    for sq, piece in pieces.items():
        board = board.with_piece(sq, piece)
    return board


def _make_check_snapshot(
    service: GameApplicationService,
    *,
    revision: int,
    attacker_turn: Turn,
    persona: AgentPersona | None = None,
    result: GameResult | None = None,
) -> Any:
    base = service.get_snapshot()
    kings = {
        Square(5, 1): Piece(Turn.GOTE, PieceType.KING),
        Square(5, 9): Piece(Turn.SENTE, PieceType.KING),
    }
    if attacker_turn is Turn.SENTE:
        board = _board_with({**kings, Square(5, 2): Piece(Turn.SENTE, PieceType.ROOK)})
        defender_turn = Turn.GOTE
        move = Move(from_square=Square(5, 5), to_square=Square(5, 2))
    else:
        board = _board_with({**kings, Square(5, 8): Piece(Turn.GOTE, PieceType.ROOK)})
        defender_turn = Turn.SENTE
        move = Move(from_square=Square(5, 5), to_square=Square(5, 8))
    pos = Position(
        board=board,
        turn=defender_turn,
        sente_captured=CapturedPieces.empty(),
        gote_captured=CapturedPieces.empty(),
    )
    return replace(
        base,
        revision=revision,
        position=pos,
        move_history=tuple(
            Move(from_square=Square(7, 7), to_square=Square(7, 6)) for _ in range(revision)
        )
        + (move,),
        last_move=move,
        agent_persona=persona if persona is not None else base.agent_persona,
        result=result,
    )


def _make_window(
    qtbot: Any,
    tmp_path: Path,
    *,
    initial_settings: AudioSettings | None = None,
) -> tuple[ShogiMainWindow, GameApplicationService, _RecordingAudioManager, AudioSettingsStore]:
    svc = GameApplicationService()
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


def test_cutin_overlay_transparent_resize_and_completion(qtbot: Any) -> None:
    parent = QWidget()
    parent.resize(960, 640)
    qtbot.addWidget(parent)
    overlay = CheckCutInOverlay(parent, duration_ms=140)
    parent.show()

    # クリック完全透過・フォーカス非取得（盤面・ボタン操作を阻害しない）
    assert overlay.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents) is True
    assert overlay.focusPolicy() == Qt.FocusPolicy.NoFocus
    assert overlay.isVisible() is False

    alice = get_preset_persona("alice")
    finished_events: list[bool] = []
    overlay.finished.connect(lambda: finished_events.append(True))

    overlay.show_check(alice, attacker_is_human=False)
    assert overlay.isVisible() is True
    assert overlay.is_playing is True
    assert overlay.geometry() == parent.rect()
    assert overlay.has_standing_portrait is True
    assert overlay.current_attacker_is_human is False

    # 親リサイズ追従
    parent.resize(1200, 760)
    qtbot.wait(20)
    assert overlay.geometry() == parent.rect()

    # オフスクリーン描画で例外が出ないこと
    overlay.grab()

    # アニメーション完了で自動非表示 & finished シグナル 1 回発行
    qtbot.waitUntil(lambda: len(finished_events) == 1, timeout=1500)
    assert overlay.isVisible() is False
    assert overlay.is_playing is False


def test_cutin_overlay_interrupt_restart_on_consecutive_checks(qtbot: Any) -> None:
    parent = QWidget()
    parent.resize(900, 600)
    qtbot.addWidget(parent)
    overlay = CheckCutInOverlay(parent, duration_ms=260)
    parent.show()

    finished_count = 0

    def _on_finished() -> None:
        nonlocal finished_count
        finished_count += 1

    overlay.finished.connect(_on_finished)

    alice = get_preset_persona("alice")
    overlay.show_check(alice, attacker_is_human=False)
    qtbot.wait(90)
    assert overlay.is_playing is True
    assert overlay.progress > 0.1

    # 連続王手: 割り込みでリスタートし、finished は 1 回目では発火しない
    overlay.show_check(alice, attacker_is_human=True)
    assert overlay.is_playing is True
    assert overlay.current_attacker_is_human is True
    assert overlay.progress < 0.15
    assert finished_count == 0
    overlay.grab()

    qtbot.waitUntil(lambda: finished_count == 1, timeout=1500)
    assert overlay.isVisible() is False


def test_cutin_overlay_fallback_without_standing_and_corrupted_file(
    qtbot: Any, tmp_path: Path
) -> None:
    parent = QWidget()
    parent.resize(960, 600)
    qtbot.addWidget(parent)
    overlay = CheckCutInOverlay(parent, duration_ms=160)
    parent.show()

    # 標準キャラ（立ち絵なし）→ 安全にフォールバック描画
    default_persona = get_preset_persona("default")
    overlay.show_check(default_persona, attacker_is_human=False)
    assert overlay.has_standing_portrait is False
    assert overlay.isVisible() is True
    overlay.grab()
    overlay.dismiss()
    assert overlay.isVisible() is False

    # 破損画像パス → 安全にフォールバック描画
    broken_path = tmp_path / "broken_standing.png"
    broken_path.write_bytes(b"not-a-valid-png")
    broken_persona = AgentPersona(
        persona_id="custom",
        display_name="破損テスト",
        subtitle="",
        profile_text="テスト",
        instruction_prompt="",
        standing_image_path=str(broken_path),
    )
    overlay.show_check(broken_persona, attacker_is_human=True)
    assert overlay.has_standing_portrait is False
    assert overlay.isVisible() is True
    overlay.grab()
    overlay.shutdown()
    assert overlay.isVisible() is False

    # 有効なカスタム立ち絵 → 実画像トリミング描画（横長・縦長の両方をカバー）
    wide_path = tmp_path / "wide_standing.png"
    wide_img = QImage(800, 400, QImage.Format.Format_ARGB32)
    wide_img.fill(Qt.GlobalColor.darkCyan)
    assert wide_img.save(str(wide_path))
    wide_persona = AgentPersona(
        persona_id="custom",
        display_name="カスタム横長",
        subtitle="",
        profile_text="テスト",
        instruction_prompt="",
        standing_image_path=str(wide_path),
    )
    overlay2 = CheckCutInOverlay(parent, duration_ms=120)
    overlay2.show_check(wide_persona, attacker_is_human=False)
    assert overlay2.has_standing_portrait is True
    overlay2.grab()
    overlay2.shutdown()


def _start_game_from_home(qtbot: Any, window: ShogiMainWindow) -> None:
    """ホーム画面のウィザード Step 1 -> 2 -> 3 を辿って対局を開始する."""
    hv = window.home_view
    qtbot.mouseClick(hv.normal_mode_card, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(hv.next_to_confirm_button, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(hv.start_game_button, Qt.MouseButton.LeftButton)


def test_main_window_check_cutin_sync_and_guards(qtbot: Any, tmp_path: Path) -> None:
    window, svc, audio, _store = _make_window(qtbot, tmp_path)
    window.show()
    _start_game_from_home(qtbot, window)
    assert window.is_game_view_active

    # 1. 人間の王手: SE_CHECK と同期してカットイン表示（attacker_is_human=True）
    alice = get_preset_persona("alice")
    svc.set_persona(alice)
    base_rev = window._current_snapshot.revision if window._current_snapshot else 1
    human_check = _make_check_snapshot(
        svc,
        revision=base_rev + 1,
        attacker_turn=Turn.SENTE,
        persona=alice,
    )
    audio.se_calls.clear()
    window._apply_snapshot(human_check)
    assert SE_CHECK in audio.se_calls
    assert window.check_cutin_overlay.isVisible() is True
    assert window.check_cutin_overlay.current_attacker_is_human is True
    assert (
        window.check_cutin_overlay.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        is True
    )

    # 2. AI の王手: 連続王手割り込みで attacker_is_human=False に更新
    ai_check = _make_check_snapshot(
        svc,
        revision=base_rev + 2,
        attacker_turn=Turn.GOTE,
        persona=alice,
    )
    window._apply_snapshot(ai_check)
    assert window.check_cutin_overlay.isVisible() is True
    assert window.check_cutin_overlay.current_attacker_is_human is False

    # 3. 終局（詰み等）時はカットインを抑止・非表示にして GameOverOverlay を妨げない
    mate_snap = _make_check_snapshot(
        svc,
        revision=base_rev + 3,
        attacker_turn=Turn.SENTE,
        persona=alice,
        result=GameResult(winner=Turn.SENTE, reason=GameEndReason.CHECKMATE),
    )
    audio.se_calls.clear()
    window._apply_snapshot(mate_snap)
    assert SE_CHECK not in audio.se_calls
    assert window.check_cutin_overlay.isVisible() is False
    assert window.game_over_overlay.isVisible() is True

    # 4. 新規対局開始でカットイン非表示維持
    new_snap = replace(
        svc.start_new_game(human_turn=Turn.SENTE, force=True),
        revision=base_rev + 4,
    )
    window._apply_snapshot(new_snap)
    assert window.check_cutin_overlay.isVisible() is False
    assert window.game_over_overlay.isVisible() is False

    # 5. ホーム復帰で再生中カットインが確実にクリアされる
    check_again = _make_check_snapshot(
        svc,
        revision=new_snap.revision + 1,
        attacker_turn=Turn.SENTE,
        persona=alice,
    )
    window._apply_snapshot(check_again)
    assert window.check_cutin_overlay.isVisible() is True
    window.show_home_view()
    assert window.check_cutin_overlay.isVisible() is False

    # 6. ホーム滞在中の王手はカットイン非表示
    window._apply_snapshot(
        _make_check_snapshot(
            svc,
            revision=new_snap.revision + 2,
            attacker_turn=Turn.GOTE,
            persona=alice,
        )
    )
    assert window.check_cutin_overlay.isVisible() is False

    window.close()


def test_main_window_cutin_disabled_setting_suppresses_and_dismisses(
    qtbot: Any, tmp_path: Path
) -> None:
    window, svc, audio, _store = _make_window(qtbot, tmp_path)
    window.show()
    _start_game_from_home(qtbot, window)

    base_rev = window._current_snapshot.revision if window._current_snapshot else 1
    alice = get_preset_persona("alice")

    # 再生中に設定で cutin_enabled=False に変更すると即座に非表示
    window._apply_snapshot(
        _make_check_snapshot(
            svc,
            revision=base_rev + 1,
            attacker_turn=Turn.GOTE,
            persona=alice,
        )
    )
    assert window.check_cutin_overlay.isVisible() is True

    window._on_audio_settings_changed(AudioSettings(cutin_enabled=False))
    assert window.check_cutin_overlay.isVisible() is False

    # cutin_enabled=False の間は王手発生時もカットインを表示しない（SE は鳴る）
    audio.se_calls.clear()
    window._apply_snapshot(
        _make_check_snapshot(
            svc,
            revision=base_rev + 2,
            attacker_turn=Turn.SENTE,
            persona=alice,
        )
    )
    assert SE_CHECK in audio.se_calls
    assert window.check_cutin_overlay.isVisible() is False

    # 終了時も安全に shutdown（例外なし）
    window.close()


def test_main_window_cutin_dismissed_when_game_changed_by_service(
    qtbot: Any, tmp_path: Path
) -> None:
    window, svc, _audio, _store = _make_window(qtbot, tmp_path)
    window.show()
    _start_game_from_home(qtbot, window)
    alice = get_preset_persona("alice")
    base_rev = window._current_snapshot.revision if window._current_snapshot else 1
    window._apply_snapshot(
        _make_check_snapshot(
            svc,
            revision=base_rev + 1,
            attacker_turn=Turn.SENTE,
            persona=alice,
        )
    )
    assert window.check_cutin_overlay.isVisible() is True

    # 可視状態のカットインから直接 start_new_game(force=True) を適用し game_changed 単独クリアを検証
    next_snap = replace(
        svc.start_new_game(human_turn=Turn.SENTE, force=True),
        revision=base_rev + 2,
    )
    window._apply_snapshot(next_snap)
    assert window.check_cutin_overlay.isVisible() is False

    # 終局時（resign）もカットインが確実にクリアされる
    window._apply_snapshot(
        _make_check_snapshot(
            svc,
            revision=base_rev + 3,
            attacker_turn=Turn.GOTE,
            persona=alice,
        )
    )
    assert window.check_cutin_overlay.isVisible() is True
    resigned = replace(svc.resign(Participant.HUMAN), revision=base_rev + 4)
    window._apply_snapshot(resigned)
    assert window.check_cutin_overlay.isVisible() is False
    window.close()


def test_cutin_overlay_ignores_show_check_after_shutdown(qtbot: Any) -> None:
    parent = QWidget()
    parent.resize(960, 600)
    qtbot.addWidget(parent)
    overlay = CheckCutInOverlay(parent, duration_ms=120)
    parent.show()

    overlay.shutdown()
    overlay.show_check(get_preset_persona("alice"), attacker_is_human=False)
    assert overlay.isVisible() is False
    assert overlay.is_playing is False
