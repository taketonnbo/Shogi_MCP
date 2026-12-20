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

        # 1. 所有プールで waitForDone(1500) が False（タイムアウト）の場合は close() しない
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
