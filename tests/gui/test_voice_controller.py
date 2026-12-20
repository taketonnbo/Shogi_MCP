"""VoiceController の非ブロッキング合成・最新優先割り込み・キャンセル・設定連動テスト (#104)."""

from __future__ import annotations

import threading
import time
from typing import Any
from unittest.mock import patch

from PySide6.QtCore import Qt

from shogi_mcp.application import (
    PERSONA_ID_CUSTOM,
    VOICE_ID_JF_ALPHA,
    VOICE_ID_JF_NEZUMI,
    VOICE_ID_JM_KUMO,
    AudioSettings,
)
from shogi_mcp.gui import AudioManager, PersonaSelectorWidget, VoiceController


class _MockTtsBackend:
    def __init__(
        self,
        *,
        available: bool = True,
        delay_sec: float = 0.0,
        raise_on_text: str | None = None,
        return_empty: bool = False,
    ) -> None:
        self.available = available
        self.delay_sec = delay_sec
        self.raise_on_text = raise_on_text
        self.return_empty = return_empty
        self.calls: list[tuple[str, str, float, int]] = []
        self._lock = threading.Lock()
        self.release_event = threading.Event()
        self.block_first = False
        self.first_started = threading.Event()

    def is_available(self) -> bool:
        return self.available

    def synthesize(self, text: str, voice_id: str, speed: float) -> bytes:
        thread_id = threading.get_ident()
        with self._lock:
            is_first = len(self.calls) == 0
            self.calls.append((text, voice_id, speed, thread_id))
        if self.block_first and is_first:
            self.first_started.set()
            self.release_event.wait(timeout=2.0)
        elif self.delay_sec > 0:
            time.sleep(self.delay_sec)
        if self.raise_on_text is not None and self.raise_on_text in text:
            raise RuntimeError("mock synthesis failure")
        if self.return_empty:
            return b""
        return f"WAV:{text}:{voice_id}:{speed:.2f}".encode()


def _make_recorder(played: list[bytes]) -> Any:
    def _record(data: bytes) -> bool:
        played.append(data)
        return True

    return _record


def test_voice_controller_runs_off_gui_thread_and_plays_wav(qtbot: Any) -> None:
    gui_thread_id = threading.get_ident()
    with patch("shogi_mcp.gui.audio_manager.has_audio_output_device", return_value=False):
        audio = AudioManager(settings=AudioSettings(tts_enabled=True, voice_volume=0.8))
        backend = _MockTtsBackend(delay_sec=0.02)
        controller = VoiceController(audio, tts_backend=backend)
        played: list[bytes] = []
        finished: list[int] = []

        with patch.object(audio, "play_voice_bytes", side_effect=_make_recorder(played)):
            controller.synthesis_finished.connect(finished.append)
            gen = controller.speak("▲７六歩です。", voice_id=VOICE_ID_JF_ALPHA, speed=1.05)
            assert gen == 1
            qtbot.waitUntil(lambda: len(finished) == 1, timeout=3000)

        assert len(backend.calls) == 1
        text, vid, spd, worker_tid = backend.calls[0]
        assert text == "ななろくふです。"
        assert vid == VOICE_ID_JF_ALPHA
        assert spd == 1.05
        assert worker_tid != gui_thread_id
        assert played == ["WAV:ななろくふです。:jf_alpha:1.05".encode()]
        controller.shutdown()
        audio.shutdown()


def test_voice_controller_skips_stale_requests_and_prioritizes_latest(qtbot: Any) -> None:
    with patch("shogi_mcp.gui.audio_manager.has_audio_output_device", return_value=False):
        audio = AudioManager(settings=AudioSettings(tts_enabled=True, voice_volume=0.8))
        backend = _MockTtsBackend()
        backend.block_first = True
        controller = VoiceController(audio, tts_backend=backend)
        played: list[bytes] = []
        finished: list[int] = []

        with patch.object(audio, "play_voice_bytes", side_effect=_make_recorder(played)):
            controller.synthesis_finished.connect(finished.append)
            gen1 = controller.speak("最初の発話", voice_id=VOICE_ID_JF_ALPHA, speed=1.0)
            assert backend.first_started.wait(timeout=2.0)
            gen2 = controller.speak("二番目の発話", voice_id=VOICE_ID_JF_ALPHA, speed=1.0)
            gen3 = controller.speak("最新の発話", voice_id=VOICE_ID_JM_KUMO, speed=0.95)
            assert gen1 < gen2 < gen3
            backend.release_event.set()
            qtbot.waitUntil(lambda: len(finished) == 1, timeout=3000)

        # 古い gen1・gen2 の結果は再生されず、最新 gen3 のみ再生されること
        assert finished == [gen3]
        assert played == ["WAV:最新の発話:jm_kumo:0.95".encode()]
        controller.shutdown()
        audio.shutdown()


def test_voice_controller_cancel_mute_tts_off_and_errors(qtbot: Any) -> None:
    with patch("shogi_mcp.gui.audio_manager.has_audio_output_device", return_value=False):
        audio = AudioManager(settings=AudioSettings(tts_enabled=True, voice_volume=0.8))
        backend = _MockTtsBackend(raise_on_text="失敗")
        controller = VoiceController(audio, tts_backend=backend)
        played: list[bytes] = []
        failed: list[tuple[int, str]] = []

        with patch.object(audio, "play_voice_bytes", side_effect=_make_recorder(played)):
            controller.synthesis_failed.connect(lambda gen, msg: failed.append((gen, msg)))

            # 合成例外時もクラッシュせず synthesis_failed で通知
            gen_err = controller.speak("失敗テスト", voice_id=VOICE_ID_JF_ALPHA, speed=1.0)
            qtbot.waitUntil(lambda: len(failed) == 1, timeout=3000)
            assert failed[0][0] == gen_err
            assert "mock synthesis failure" in failed[0][1]
            assert played == []

            # キャンセル時は完了通知・再生が行われない
            backend.block_first = True
            backend.calls.clear()
            gen_cancel = controller.speak("キャンセル対象", voice_id=VOICE_ID_JF_ALPHA, speed=1.0)
            assert backend.first_started.wait(timeout=2.0)
            controller.cancel()
            backend.release_event.set()
            assert controller.wait_for_done(2000)
            qtbot.wait(40)
            assert controller.current_generation > gen_cancel
            assert played == []

            # ミュート / TTS OFF / バックエンド利用不可時は即時スキップ
            audio.apply_settings(AudioSettings(voice_muted=True))
            assert controller.speak("ミュート中") == 0
            audio.apply_settings(AudioSettings(tts_enabled=False))
            assert controller.preview("オフ中") == 0
            audio.apply_settings(AudioSettings(tts_enabled=True, voice_muted=False))
            backend.available = False
            assert controller.speak("利用不可") == 0

        controller.shutdown()
        assert controller.speak("終了後") == 0
        audio.shutdown()


def test_persona_selector_custom_voice_controls_and_preview_signal(qtbot: Any) -> None:
    selector = PersonaSelectorWidget()
    qtbot.addWidget(selector)
    selector.show()

    qtbot.mouseClick(selector.persona_buttons[PERSONA_ID_CUSTOM], Qt.MouseButton.LeftButton)
    assert selector.custom_voice_combo.count() == 5

    previews: list[tuple[str, float]] = []
    selector.voice_preview_requested.connect(lambda vid, spd: previews.append((vid, spd)))

    idx = selector.custom_voice_combo.findData(VOICE_ID_JF_NEZUMI)
    assert idx >= 0
    selector.custom_voice_combo.setCurrentIndex(idx)
    selector.custom_speed_slider.setValue(120)

    assert selector.settings.custom.voice_id == VOICE_ID_JF_NEZUMI
    assert selector.settings.custom.voice_speed == 1.2
    assert selector.custom_speed_value_label.text() == "1.20x"

    # 名前を編集しても選択した声色・話速が失われないこと
    selector.custom_name_edit.setText("声色テスト")
    assert selector.settings.custom.voice_id == VOICE_ID_JF_NEZUMI
    assert selector.settings.custom.voice_speed == 1.2

    qtbot.mouseClick(selector.preview_voice_button, Qt.MouseButton.LeftButton)
    assert previews == [(VOICE_ID_JF_NEZUMI, 1.2)]


def test_voice_controller_shutdown_guards_close_on_timeout_and_external_pool(qtbot: Any) -> None:
    from PySide6.QtCore import QThreadPool

    class _ClosableMockBackend(_MockTtsBackend):
        def __init__(self) -> None:
            super().__init__()
            self.close_count = 0

        def close(self) -> None:
            self.close_count += 1

    with patch("shogi_mcp.gui.audio_manager.has_audio_output_device", return_value=False):
        audio = AudioManager(settings=AudioSettings(tts_enabled=True, voice_volume=0.8))

        # 1. 所有プールで waitForDone(3000) が False（タイムアウト）の場合は close() しない
        backend_timeout = _ClosableMockBackend()
        ctrl_timeout = VoiceController(audio, tts_backend=backend_timeout)
        with (
            patch.object(ctrl_timeout._thread_pool, "clear"),
            patch.object(ctrl_timeout._thread_pool, "waitForDone", return_value=False),
        ):
            ctrl_timeout.shutdown()
        assert backend_timeout.close_count == 0

        # 2. 外部注入プール利用時は clear() / waitForDone() / close() を呼ばない
        ext_pool = QThreadPool()
        backend_ext = _ClosableMockBackend()
        ctrl_ext = VoiceController(audio, tts_backend=backend_ext, thread_pool=ext_pool)
        with (
            patch.object(ext_pool, "clear") as mock_clear,
            patch.object(ext_pool, "waitForDone") as mock_wait,
        ):
            ctrl_ext.shutdown()
        mock_clear.assert_not_called()
        mock_wait.assert_not_called()
        assert backend_ext.close_count == 0

        # 3. 所有プールで waitForDone() が True の場合のみ close() が 1 回呼ばれる
        backend_ok = _ClosableMockBackend()
        ctrl_ok = VoiceController(audio, tts_backend=backend_ok)
        ctrl_ok.shutdown()
        assert backend_ok.close_count == 1
        audio.shutdown()


def test_main_window_voice_controller_wiring(qtbot: Any) -> None:
    """ShogiMainWindow 配線: AI発話・重複抑止・試し聴き・終局/新規/ホーム復帰cancel・shutdown."""
    from unittest.mock import MagicMock

    from shogi_mcp.application import GameApplicationService, get_preset_persona
    from shogi_mcp.domain import Participant
    from shogi_mcp.gui import ShogiMainWindow

    with patch("shogi_mcp.gui.audio_manager.has_audio_output_device", return_value=False):
        audio = AudioManager(settings=AudioSettings(tts_enabled=True, voice_volume=0.8))
        mock_vc = MagicMock(spec=VoiceController)
        svc = GameApplicationService()
        persona = get_preset_persona("kanade")
        svc.set_persona(persona)

        window = ShogiMainWindow(
            svc,
            audio_manager=audio,
            voice_controller=mock_vc,
            confirm_callback=lambda _p, _t, _m: True,
        )
        qtbot.addWidget(window)
        assert window.voice_controller is mock_vc

        # 初期スナップショット適用時の cancel をクリア
        mock_vc.reset_mock()

        # 1. ホーム画面の試し聴きシグナルが preview() へ接続されていること
        window.home_view.persona_selector.voice_preview_requested.emit(VOICE_ID_JF_NEZUMI, 1.15)
        mock_vc.preview.assert_called_once_with(
            "対局よろしくお願いします。",
            voice_id=VOICE_ID_JF_NEZUMI,
            speed=1.15,
        )
        mock_vc.reset_mock()

        # 2. ホーム滞在中の AI チャットは読み上げない
        svc.send_chat(Participant.AGENT, "ホーム滞在中のメッセージ")
        qtbot.waitUntil(lambda: len(window.chat_panel.messages) == 1, timeout=1000)
        mock_vc.speak.assert_not_called()

        # 3. 対局開始（game_changed）で cancel() が呼ばれる
        qtbot.mouseClick(window.home_view.start_game_button, Qt.MouseButton.LeftButton)
        assert window.is_game_view_active
        assert mock_vc.cancel.call_count >= 1
        mock_vc.reset_mock()

        # 4. 人間のチャット送信は無視される
        svc.send_chat(Participant.HUMAN, "よろしくお願いします。")
        qtbot.waitUntil(lambda: len(window.chat_panel.messages) == 1, timeout=1000)
        mock_vc.speak.assert_not_called()

        # 5. AI チャット受信時は 1 回だけ speak() が呼ばれ、同一メッセージ再通知でも重複しない
        agent_msg = svc.send_chat(Participant.AGENT, "よろしくお願いします！")
        qtbot.waitUntil(lambda: len(window.chat_panel.messages) == 2, timeout=1000)
        mock_vc.speak.assert_called_once_with(
            "よろしくお願いします！",
            voice_id=persona.voice_id,
            speed=persona.voice_speed,
        )
        # _on_chat_added を再度呼んでも二重発火しないこと
        window._on_chat_added(agent_msg)
        assert mock_vc.speak.call_count == 1
        mock_vc.reset_mock()

        # 6. 終局時は cancel() が呼ばれ、終局後の AI あいさつは cancel されず再生される
        window._on_resign_clicked()
        assert mock_vc.cancel.call_count == 1
        mock_vc.reset_mock()
        svc.send_chat(Participant.AGENT, "ありがとうございました。")
        qtbot.waitUntil(lambda: len(window.chat_panel.messages) == 3, timeout=1000)
        mock_vc.cancel.assert_not_called()
        mock_vc.speak.assert_called_once_with(
            "ありがとうございました。",
            voice_id=persona.voice_id,
            speed=persona.voice_speed,
        )
        mock_vc.reset_mock()

        # 7. ホーム復帰時は cancel() が呼ばれる
        window.show_home_view()
        assert mock_vc.cancel.call_count == 1
        mock_vc.reset_mock()

        # 8. closeEvent() で VoiceController.shutdown() → AudioManager.shutdown() の順に呼ばれる
        shutdown_order: list[str] = []
        mock_vc.shutdown.side_effect = lambda: shutdown_order.append("voice")
        with patch.object(
            audio,
            "shutdown",
            side_effect=lambda: shutdown_order.append("audio"),
        ):
            window.close()
        assert shutdown_order == ["voice", "audio"]
        audio.shutdown()


def test_main_window_new_game_dialog_preview_cancel_resume_and_shutdown_guard(qtbot: Any) -> None:
    """NewGameDialog 試し聴き配線・キャンセル/復帰 cancel・shutdown 例外保護を検証する."""
    from unittest.mock import MagicMock

    from shogi_mcp.application import GameApplicationService
    from shogi_mcp.gui import NewGameDialog, ShogiMainWindow

    with patch("shogi_mcp.gui.audio_manager.has_audio_output_device", return_value=False):
        audio = AudioManager(settings=AudioSettings(tts_enabled=True, voice_volume=0.8))
        mock_vc = MagicMock(spec=VoiceController)
        svc = GameApplicationService()
        window = ShogiMainWindow(
            svc,
            audio_manager=audio,
            voice_controller=mock_vc,
            confirm_callback=lambda _p, _t, _m: True,
        )
        qtbot.addWidget(window)
        mock_vc.reset_mock()

        # 対局開始 → ホーム復帰 → 再開で試し聴きをキャンセル
        qtbot.mouseClick(window.home_view.start_game_button, Qt.MouseButton.LeftButton)
        window.show_home_view()
        mock_vc.reset_mock()
        window._on_home_resume_game()
        assert window.is_game_view_active
        assert mock_vc.cancel.call_count == 1
        mock_vc.reset_mock()

        # NewGameDialog 内の試し聴きシグナル配線とキャンセル時の cancel() を確認
        def _fake_exec(dlg: NewGameDialog) -> int:
            dlg.persona_selector.voice_preview_requested.emit(VOICE_ID_JM_KUMO, 0.9)
            return int(NewGameDialog.DialogCode.Rejected)

        with patch.object(NewGameDialog, "exec", _fake_exec):
            window._on_new_game_clicked()

        mock_vc.preview.assert_called_once_with(
            "対局よろしくお願いします。",
            voice_id=VOICE_ID_JM_KUMO,
            speed=0.9,
        )
        assert mock_vc.cancel.call_count == 1

        # VoiceController.shutdown() が例外を送出しても AudioManager.shutdown() は実行される
        mock_vc.shutdown.side_effect = RuntimeError("mock shutdown error")
        with patch.object(audio, "shutdown") as mock_audio_shutdown:
            window.close()
        mock_audio_shutdown.assert_called_once()
        audio.shutdown()


def test_voice_controller_warmup_non_blocking_skip_and_dedup(qtbot: Any) -> None:
    gui_tid = threading.get_ident()

    class _WarmupMockBackend(_MockTtsBackend):
        def __init__(self, *, available: bool = True) -> None:
            super().__init__(available=available)
            self.warmup_threads: list[int] = []

        def warmup(self) -> bool:
            self.warmup_threads.append(threading.get_ident())
            return True

    with patch("shogi_mcp.gui.audio_manager.has_audio_output_device", return_value=False):
        # 1. TTS OFF 時はウォームアップをスキップ
        audio_off = AudioManager(settings=AudioSettings(tts_enabled=False))
        be_off = _WarmupMockBackend(available=True)
        ctrl_off = VoiceController(audio_off, tts_backend=be_off)
        assert ctrl_off.warmup() is False
        assert be_off.warmup_threads == []
        ctrl_off.shutdown()
        audio_off.shutdown()

        # 2. モデル利用不可時は安全にスキップ
        audio_on = AudioManager(settings=AudioSettings(tts_enabled=True, voice_volume=0.8))
        be_unavail = _WarmupMockBackend(available=False)
        ctrl_unavail = VoiceController(audio_on, tts_backend=be_unavail)
        assert ctrl_unavail.warmup() is False
        assert be_unavail.warmup_threads == []
        ctrl_unavail.shutdown()

        # 3. 通常時はワーカースレッドで 1 回のみ実行（二重起動抑止）
        be_ok = _WarmupMockBackend(available=True)
        ctrl_ok = VoiceController(audio_on, tts_backend=be_ok)
        results: list[bool] = []
        ctrl_ok.warmup_finished.connect(results.append)
        assert ctrl_ok.warmup() is True
        assert ctrl_ok.warmup() is False
        qtbot.waitUntil(lambda: results == [True], timeout=3000)
        assert ctrl_ok.is_warmed_up is True
        assert len(be_ok.warmup_threads) == 1
        assert be_ok.warmup_threads[0] != gui_tid
        ctrl_ok.shutdown()
        audio_on.shutdown()


def test_voice_controller_sentence_pipeline_immediate_first_and_interrupt(qtbot: Any) -> None:
    """複数文で第 1 文を即時再生しつつ第 2 文以降を先行合成・順次再生・割り込み停止できる."""

    class _GatedBackend(_MockTtsBackend):
        def __init__(self) -> None:
            super().__init__()
            self.second_started = threading.Event()
            self.release_second = threading.Event()
            self.call_texts: list[str] = []

        def synthesize(self, text: str, voice_id: str, speed: float) -> bytes:
            with self._lock:
                self.call_texts.append(text)
            if "二文目" in text:
                self.second_started.set()
                self.release_second.wait(timeout=2.0)
            return f"WAV:{text}".encode()

    with patch("shogi_mcp.gui.audio_manager.has_audio_output_device", return_value=False):
        audio = AudioManager(settings=AudioSettings(tts_enabled=True, voice_volume=0.8))
        backend = _GatedBackend()
        controller = VoiceController(audio, tts_backend=backend)
        played: list[bytes] = []
        finished: list[int] = []
        failed: list[tuple[int, str]] = []

        def _fake_play(wav: bytes) -> bool:
            played.append(wav)
            audio._is_voice_playing = True
            return True

        controller.synthesis_finished.connect(finished.append)
        controller.synthesis_failed.connect(lambda g, m: failed.append((g, m)))

        with (
            patch.object(audio, "play_voice_bytes", side_effect=_fake_play),
            patch.object(
                audio, "stop_voice", side_effect=lambda: setattr(audio, "_is_voice_playing", False)
            ),
        ):
            # 第 1 文は第 2 文の合成完了を待たずに即座に再生開始すること
            gen1 = controller.speak(
                "一文目です。二文目です。三文目です。", voice_id=VOICE_ID_JF_ALPHA
            )
            qtbot.waitUntil(lambda: len(played) == 1, timeout=3000)
            assert played == ["WAV:一文目です。".encode()]
            assert backend.second_started.wait(timeout=2.0)
            assert finished == []

            # 第 2 文・第 3 文を先行合成し、第 1 文再生完了シグナルで順次再生されること
            backend.release_second.set()
            qtbot.waitUntil(lambda: finished == [gen1], timeout=3000)
            assert len(played) == 1
            assert len(controller._pending_chunks) == 2

            audio._is_voice_playing = False
            audio.voice_finished.emit()
            assert played == ["WAV:一文目です。".encode(), "WAV:二文目です。".encode()]

            audio._is_voice_playing = False
            audio.voice_finished.emit()
            assert played == [
                "WAV:一文目です。".encode(),
                "WAV:二文目です。".encode(),
                "WAV:三文目です。".encode(),
            ]
            assert failed == []

            # 割り込み時は古い世代の未再生・後続文が破棄されること
            backend.second_started.clear()
            backend.release_second.clear()
            played.clear()
            finished.clear()
            gen2 = controller.speak("先頭。二文目です。末尾。", voice_id=VOICE_ID_JF_ALPHA)
            qtbot.waitUntil(lambda: played == ["WAV:先頭。".encode()], timeout=3000)
            assert backend.second_started.wait(timeout=2.0)
            gen3 = controller.speak("新しい発話。", voice_id=VOICE_ID_JM_KUMO)
            assert gen3 > gen2
            backend.release_second.set()
            qtbot.waitUntil(lambda: finished == [gen3], timeout=3000)
            assert played[-1] == "WAV:新しい発話。".encode()
            assert "WAV:末尾。".encode() not in played

        controller.shutdown()
        audio.shutdown()


def test_voice_controller_headless_play_false_still_finishes_cleanly(qtbot: Any) -> None:
    """音声デバイス不在で play_voice_bytes が False でも合成成功なら synthesis_finished になる."""
    with patch("shogi_mcp.gui.audio_manager.has_audio_output_device", return_value=False):
        audio = AudioManager(settings=AudioSettings(tts_enabled=True, voice_volume=0.8))
        backend = _MockTtsBackend()
        controller = VoiceController(audio, tts_backend=backend)
        finished: list[int] = []
        failed: list[tuple[int, str]] = []
        controller.synthesis_finished.connect(finished.append)
        controller.synthesis_failed.connect(lambda g, m: failed.append((g, m)))

        gen = controller.speak("ヘッドレス再生テスト。")
        qtbot.waitUntil(lambda: finished == [gen], timeout=3000)
        assert failed == []
        controller.shutdown()
        audio.shutdown()


def test_main_window_schedules_non_blocking_warmup(qtbot: Any) -> None:
    from unittest.mock import MagicMock

    from shogi_mcp.application import GameApplicationService
    from shogi_mcp.gui import ShogiMainWindow

    with patch("shogi_mcp.gui.audio_manager.has_audio_output_device", return_value=False):
        audio = AudioManager(settings=AudioSettings(tts_enabled=True, voice_volume=0.8))
        mock_vc = MagicMock(spec=VoiceController)
        window = ShogiMainWindow(
            GameApplicationService(),
            audio_manager=audio,
            voice_controller=mock_vc,
        )
        qtbot.addWidget(window)
        # __init__ 中は同期呼び出ししない
        mock_vc.warmup.assert_not_called()
        qtbot.waitUntil(lambda: mock_vc.warmup.call_count == 1, timeout=1500)
        window.close()
        audio.shutdown()


def test_voice_controller_splits_multiline_messages_after_normalization(qtbot: Any) -> None:
    """改行区切り（句点なし）の複数行メッセージが実経路で文単位に分割されコードブロックも除去される."""
    with patch("shogi_mcp.gui.audio_manager.has_audio_output_device", return_value=False):
        audio = AudioManager(settings=AudioSettings(tts_enabled=True, voice_volume=0.8))
        backend = _MockTtsBackend()
        controller = VoiceController(audio, tts_backend=backend)
        played: list[bytes] = []
        finished: list[int] = []
        controller.synthesis_finished.connect(finished.append)

        raw = "一行目です\n```python\nprint('skip')\n```\n二行目です\n▲７六歩"
        with patch.object(audio, "play_voice_bytes", side_effect=_make_recorder(played)):
            gen = controller.speak(raw, voice_id=VOICE_ID_JF_ALPHA, speed=1.0)
            qtbot.waitUntil(lambda: finished == [gen], timeout=3000)

        synthesized_texts = [call[0] for call in backend.calls]
        assert synthesized_texts == ["一行目です", "二行目です", "ななろくふ"]
        assert len(played) == 3
        controller.shutdown()
        audio.shutdown()
