"""AudioManager の音量計算・ミュート・ダッキング・欠損／ヘッドレス安全動作テスト."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
from pytestqt.qtbot import QtBot

from shogi_mcp.application import (
    DEFAULT_BGM_VOLUME,
    DEFAULT_SE_VOLUME,
    DEFAULT_VOICE_VOLUME,
    AudioSettings,
)
from shogi_mcp.gui import (
    BGM_FILES,
    BGM_TRACK_HOME,
    BGM_TRACK_MATCH_NORMAL,
    SE_CHECK,
    SE_FILES,
    AudioManager,
    resolve_audio_assets_dir,
)
from shogi_mcp.gui.audio_manager import DEFAULT_DUCK_RATIO


def test_bundled_audio_assets_exist() -> None:
    assets_dir = resolve_audio_assets_dir()
    for filename in BGM_FILES.values():
        path = assets_dir / "bgm" / filename
        assert path.is_file(), f"Missing BGM asset: {path}"
        assert path.stat().st_size > 10_000

    for filename in SE_FILES.values():
        path = assets_dir / "se" / filename
        assert path.is_file(), f"Missing SE asset: {path}"
        assert path.stat().st_size > 1_000


def test_audio_manager_silent_fallback_without_device(qtbot: QtBot) -> None:
    with patch("shogi_mcp.gui.audio_manager.has_audio_output_device", return_value=False):
        manager = AudioManager(settings=AudioSettings(bgm_volume=0.8, se_volume=0.7))
        assert not manager.audio_available
        assert manager.play_bgm(BGM_TRACK_HOME, loop=True, fade_ms=0) is True
        assert manager.current_bgm_track == BGM_TRACK_HOME
        assert manager.current_bgm_output_volume == pytest.approx(0.8)

        # デバイス不在でも例外を出さず安全にスキップする
        assert manager.play_se(SE_CHECK) is False
        assert manager.play_voice_bytes(b"RIFFdummy") is False
        manager.stop_bgm(fade_ms=0)
        assert manager.current_bgm_track is None
        manager.shutdown()


def test_audio_manager_volume_mute_and_ducking(qtbot: QtBot) -> None:
    with patch("shogi_mcp.gui.audio_manager.has_audio_output_device", return_value=False):
        manager = AudioManager(
            settings=AudioSettings(bgm_volume=0.8, se_volume=0.6, voice_volume=0.9),
            duck_ratio=0.25,
        )
        assert manager.play_bgm(BGM_TRACK_MATCH_NORMAL, loop=True, fade_ms=0) is True
        assert manager.current_bgm_output_volume == pytest.approx(0.8)

        # ダッキング ON で BGM 音量が ratio 分低下し、解除で復帰
        manager.set_ducking(True)
        assert manager.is_ducking is True
        assert manager.current_bgm_output_volume == pytest.approx(0.2)

        manager.set_ducking(False)
        assert manager.is_ducking is False
        assert manager.current_bgm_output_volume == pytest.approx(0.8)

        # ミュート時は 0.0、SE も False を返す
        manager.apply_settings(AudioSettings(bgm_volume=0.8, bgm_muted=True, se_muted=True))
        assert manager.current_bgm_output_volume == 0.0
        assert manager.play_se(SE_CHECK) is False
        manager.shutdown()


def test_audio_manager_missing_assets_and_unknown_ids(qtbot: QtBot, tmp_path: Path) -> None:
    with patch("shogi_mcp.gui.audio_manager.has_audio_output_device", return_value=False):
        manager = AudioManager(assets_dir=tmp_path)
        assert manager.play_bgm("unknown_track") is False
        assert manager.play_bgm(BGM_TRACK_HOME) is False
        assert manager.play_se("unknown_se") is False
        assert manager.play_se(SE_CHECK) is False
        manager.shutdown()


def test_audio_manager_shutdown_blocks_further_playback(qtbot: QtBot) -> None:
    with patch("shogi_mcp.gui.audio_manager.has_audio_output_device", return_value=False):
        manager = AudioManager()
        manager.shutdown()
        assert manager.play_bgm(BGM_TRACK_HOME, fade_ms=0) is False
        assert manager.play_se(SE_CHECK) is False
        assert manager.play_voice_bytes(b"RIFFdummy") is False
        # 二重 shutdown も安全
        manager.shutdown()


def test_audio_manager_switch_bgm_with_fade_completes(qtbot: QtBot) -> None:
    with patch("shogi_mcp.gui.audio_manager.has_audio_output_device", return_value=False):
        manager = AudioManager(settings=AudioSettings(bgm_volume=0.6))
        assert manager.play_bgm(BGM_TRACK_HOME, loop=True, fade_ms=0) is True
        assert manager.play_bgm(BGM_TRACK_MATCH_NORMAL, loop=True, fade_ms=100) is True

        qtbot.waitUntil(
            lambda: (
                manager.current_bgm_track == BGM_TRACK_MATCH_NORMAL
                and manager.current_bgm_output_volume == pytest.approx(0.6, abs=0.02)
            ),
            timeout=2000,
        )
        manager.shutdown()


def test_audio_manager_stop_bgm_fade_out_completes(qtbot: QtBot) -> None:
    with patch("shogi_mcp.gui.audio_manager.has_audio_output_device", return_value=False):
        manager = AudioManager(settings=AudioSettings(bgm_volume=0.8))
        assert manager.play_bgm(BGM_TRACK_HOME, loop=True, fade_ms=0) is True
        manager.stop_bgm(fade_ms=100)
        qtbot.waitUntil(
            lambda: manager.current_bgm_track is None and manager.current_bgm_output_volume == 0.0,
            timeout=2000,
        )
        manager.shutdown()


class _FakeOutput:
    def __init__(self) -> None:
        self.volume = 0.0

    def setVolume(self, vol: float) -> None:
        self.volume = vol


class _FakeVoicePlayer:
    def __init__(self, on_play_sync_stop: bool = False) -> None:
        self.sources: list[str] = []
        self.source_devices: list[tuple[object, str]] = []
        self.stopped = 0
        self.played = 0
        self._on_play_sync_stop = on_play_sync_stop
        self.state_callback = None

    def setSource(self, url) -> None:  # type: ignore[no-untyped-def]
        self.sources.append(url.toString())

    def setSourceDevice(self, device, url) -> None:  # type: ignore[no-untyped-def]
        self.source_devices.append((device, url.toString()))

    def play(self) -> None:
        self.played += 1
        if self._on_play_sync_stop and self.state_callback is not None:
            from PySide6.QtMultimedia import QMediaPlayer

            self.state_callback(QMediaPlayer.PlaybackState.StoppedState)

    def stop(self) -> None:
        self.stopped += 1


class _FakeSoundEffect:
    def __init__(self) -> None:
        self.volume = 0.0
        self.play_count = 0

    def setVolume(self, vol: float) -> None:
        self.volume = vol

    def isPlaying(self) -> bool:
        return False

    def stop(self) -> None:
        pass

    def play(self) -> None:
        self.play_count += 1


def test_audio_manager_voice_lifecycle_and_temp_cleanup(qtbot: QtBot) -> None:
    from PySide6.QtMultimedia import QMediaPlayer

    with patch("shogi_mcp.gui.audio_manager.has_audio_output_device", return_value=False):
        manager = AudioManager(
            settings=AudioSettings(bgm_volume=0.8, voice_volume=0.9),
            duck_ratio=0.25,
        )
        fake_player = _FakeVoicePlayer()
        fake_output = _FakeOutput()
        manager._voice_player = fake_player  # type: ignore[assignment]
        manager._voice_output = fake_output  # type: ignore[assignment]

        events: list[str] = []
        manager.voice_started.connect(lambda: events.append("started"))
        manager.voice_finished.connect(lambda: events.append("finished"))

        assert manager.play_bgm(BGM_TRACK_HOME, fade_ms=0) is True
        assert manager.play_voice_bytes(b"RIFFdummywav") is True
        buf = manager._voice_buffer
        assert buf is not None and buf.isOpen()
        assert bytes(buf.data().data()) == b"RIFFdummywav"
        assert fake_player.source_devices[-1] == (buf, "voice.wav")
        assert manager.is_ducking is True
        assert manager.current_bgm_output_volume == pytest.approx(0.2)
        assert events == ["started"]

        # 自然終了時にも setSource(QUrl()) でデタッチしメモリバッファを解放する
        # （Windows Qt 6 FFmpeg の setSourceDevice(None) ハングを回避）
        manager._on_voice_state_changed(QMediaPlayer.PlaybackState.StoppedState)
        assert not buf.isOpen()
        assert manager._voice_buffer is None
        assert manager._voice_bytes is None
        assert fake_player.sources[-1] == ""
        assert manager.is_ducking is False
        assert manager.current_bgm_output_volume == pytest.approx(0.8)
        assert events == ["started", "finished"]
        manager.shutdown()


def test_audio_manager_voice_sync_stop_does_not_emit_started_after_finished(qtbot: QtBot) -> None:
    with patch("shogi_mcp.gui.audio_manager.has_audio_output_device", return_value=False):
        manager = AudioManager(settings=AudioSettings(voice_volume=0.9))
        fake_player = _FakeVoicePlayer(on_play_sync_stop=True)
        fake_player.state_callback = manager._on_voice_state_changed  # type: ignore[assignment]
        manager._voice_player = fake_player  # type: ignore[assignment]
        manager._voice_output = _FakeOutput()  # type: ignore[assignment]

        events: list[str] = []
        manager.voice_started.connect(lambda: events.append("started"))
        manager.voice_finished.connect(lambda: events.append("finished"))

        assert manager.play_voice_bytes(b"RIFFdummywav") is False
        assert events == ["finished"]
        assert manager.is_voice_playing is False
        assert manager.is_ducking is False
        assert manager._voice_buffer is None
        assert manager._voice_bytes is None
        manager.shutdown()


def test_audio_manager_apply_settings_stops_active_voice(qtbot: QtBot) -> None:
    with patch("shogi_mcp.gui.audio_manager.has_audio_output_device", return_value=False):
        manager = AudioManager(settings=AudioSettings(voice_volume=0.9))
        fake_player = _FakeVoicePlayer()
        manager._voice_player = fake_player  # type: ignore[assignment]
        manager._voice_output = _FakeOutput()  # type: ignore[assignment]

        assert manager.play_voice_bytes(b"RIFFdummywav") is True
        buf = manager._voice_buffer
        assert buf is not None and buf.isOpen()
        stopped_before = fake_player.stopped

        manager.apply_settings(AudioSettings(voice_muted=True))
        assert manager.is_voice_playing is False
        assert not buf.isOpen()
        assert manager._voice_buffer is None
        assert fake_player.stopped == stopped_before + 1
        assert fake_player.sources[-1] == ""

        assert manager.play_voice_bytes(b"RIFFdummywav") is False
        manager.apply_settings(AudioSettings(voice_muted=False, tts_enabled=True))
        assert manager.play_voice_bytes(b"RIFFdummywav") is True
        manager.apply_settings(AudioSettings(tts_enabled=False))
        assert manager.is_voice_playing is False
        manager.shutdown()


def test_audio_manager_play_se_uses_preloaded_effect_without_disk_stat(qtbot: QtBot) -> None:
    with patch("shogi_mcp.gui.audio_manager.has_audio_output_device", return_value=False):
        manager = AudioManager(settings=AudioSettings(se_volume=0.5))
        fake_effect = _FakeSoundEffect()
        manager._se_effects[SE_CHECK] = fake_effect  # type: ignore[assignment]

        with patch.object(manager, "resolve_se_path") as mock_resolve:
            assert manager.play_se(SE_CHECK) is True
            mock_resolve.assert_not_called()
        assert fake_effect.play_count == 1
        assert fake_effect.volume == pytest.approx(0.5)
        manager.shutdown()


def test_audio_manager_default_volume_and_ducking_balance(qtbot: QtBot) -> None:
    with patch("shogi_mcp.gui.audio_manager.has_audio_output_device", return_value=False):
        manager = AudioManager()
        fake_voice_player = _FakeVoicePlayer()
        fake_voice_output = _FakeOutput()
        fake_effect = _FakeSoundEffect()
        manager._voice_player = fake_voice_player  # type: ignore[assignment]
        manager._voice_output = fake_voice_output  # type: ignore[assignment]
        manager._se_effects[SE_CHECK] = fake_effect  # type: ignore[assignment]

        assert manager.play_bgm(BGM_TRACK_HOME, loop=True, fade_ms=0) is True
        assert manager.current_bgm_output_volume == pytest.approx(DEFAULT_BGM_VOLUME)

        assert manager.play_se(SE_CHECK) is True
        assert fake_effect.volume == pytest.approx(DEFAULT_SE_VOLUME)

        assert manager.play_voice_bytes(b"RIFFdummywav") is True
        assert fake_voice_output.volume == pytest.approx(DEFAULT_VOICE_VOLUME)
        assert manager.is_ducking is True
        assert manager.current_bgm_output_volume == pytest.approx(
            DEFAULT_BGM_VOLUME * DEFAULT_DUCK_RATIO
        )
        manager.shutdown()


def test_audio_manager_play_voice_exception_detaches_source_before_buffer_close(
    qtbot: QtBot,
) -> None:
    """setSourceDevice 後の例外時にも stop() → setSource(QUrl()) → buf.close() の順で解放する."""
    order: list[str] = []

    class _RaisingVoicePlayer(_FakeVoicePlayer):
        def setSource(self, url) -> None:  # type: ignore[no-untyped-def]
            super().setSource(url)
            if url.toString() == "":
                order.append("detach")

        def setSourceDevice(self, device, url) -> None:  # type: ignore[no-untyped-def]
            super().setSourceDevice(device, url)
            order.clear()

        def stop(self) -> None:
            super().stop()
            order.append("stop")

        def play(self) -> None:
            raise RuntimeError("mock play failure")

    with patch("shogi_mcp.gui.audio_manager.has_audio_output_device", return_value=False):
        manager = AudioManager(settings=AudioSettings(bgm_volume=0.8, voice_volume=0.9))
        fake_player = _RaisingVoicePlayer()
        manager._voice_player = fake_player  # type: ignore[assignment]
        manager._voice_output = _FakeOutput()  # type: ignore[assignment]

        assert manager.play_voice_bytes(b"RIFFdummywav") is False
        assert fake_player.source_devices
        buf = fake_player.source_devices[-1][0]
        assert hasattr(buf, "isOpen") and not buf.isOpen()
        assert order == ["stop", "detach"]
        assert manager._voice_buffer is None
        assert manager._voice_bytes is None
        assert manager.is_voice_playing is False
        assert manager.is_ducking is False
        manager.shutdown()
