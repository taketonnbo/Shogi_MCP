"""AudioManager の音量計算・ミュート・ダッキング・欠損／ヘッドレス安全動作テスト."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest
from pytestqt.qtbot import QtBot

from shogi_mcp.application import AudioSettings
from shogi_mcp.gui import (
    BGM_FILES,
    BGM_TRACK_HOME,
    BGM_TRACK_MATCH_NORMAL,
    SE_CHECK,
    SE_FILES,
    AudioManager,
    resolve_audio_assets_dir,
)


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
