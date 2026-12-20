"""音声・演出設定モデルと永続化ストアの単体テスト (CN-AUD-004)."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from shogi_mcp.application import (
    AUDIO_SETTINGS_FILENAME,
    DEFAULT_BGM_VOLUME,
    DEFAULT_SE_VOLUME,
    DEFAULT_VOICE_VOLUME,
    AudioSettings,
    AudioSettingsStore,
)


def test_audio_settings_defaults_and_effective_volumes() -> None:
    s = AudioSettings()
    assert s.bgm_volume == pytest.approx(DEFAULT_BGM_VOLUME)
    assert s.se_volume == pytest.approx(DEFAULT_SE_VOLUME)
    assert s.voice_volume == pytest.approx(DEFAULT_VOICE_VOLUME)
    assert not s.bgm_muted
    assert not s.se_muted
    assert not s.voice_muted
    assert s.tts_enabled
    assert s.cutin_enabled

    assert s.effective_bgm_volume == pytest.approx(DEFAULT_BGM_VOLUME)
    assert s.effective_se_volume == pytest.approx(DEFAULT_SE_VOLUME)
    assert s.effective_voice_volume == pytest.approx(DEFAULT_VOICE_VOLUME)

    muted = AudioSettings(bgm_muted=True, se_muted=True, voice_muted=True)
    assert muted.effective_bgm_volume == 0.0
    assert muted.effective_se_volume == 0.0
    assert muted.effective_voice_volume == 0.0

    tts_off = AudioSettings(tts_enabled=False, voice_volume=0.8)
    assert tts_off.effective_voice_volume == 0.0


def test_audio_settings_normalized_clamps_and_handles_invalid_values() -> None:
    s = AudioSettings(
        bgm_volume=-0.5,
        se_volume=1.8,
        voice_volume=math.nan,
    ).normalized()
    assert s.bgm_volume == 0.0
    assert s.se_volume == 1.0
    assert s.voice_volume == pytest.approx(DEFAULT_VOICE_VOLUME)

    inf_s = AudioSettings(bgm_volume=math.inf, se_volume=-math.inf).normalized()
    assert inf_s.bgm_volume == pytest.approx(DEFAULT_BGM_VOLUME)
    assert inf_s.se_volume == pytest.approx(DEFAULT_SE_VOLUME)


def test_store_load_missing_returns_defaults(tmp_path: Path) -> None:
    store = AudioSettingsStore(base_dir=tmp_path)
    assert store.settings_path == tmp_path / AUDIO_SETTINGS_FILENAME
    assert store.load() == AudioSettings()


def test_store_save_and_load_roundtrip(tmp_path: Path) -> None:
    store = AudioSettingsStore(base_dir=tmp_path)
    expected = AudioSettings(
        bgm_volume=0.42,
        se_volume=0.65,
        voice_volume=0.88,
        bgm_muted=True,
        se_muted=False,
        voice_muted=True,
        tts_enabled=False,
        cutin_enabled=False,
    )
    store.save(expected)
    assert store.settings_path.is_file()
    loaded = store.load()
    assert loaded == expected


def test_store_save_normalizes_out_of_range_values(tmp_path: Path) -> None:
    store = AudioSettingsStore(base_dir=tmp_path)
    store.save(AudioSettings(bgm_volume=2.5, se_volume=-1.0, voice_volume=math.nan))
    loaded = store.load()
    assert loaded.bgm_volume == 1.0
    assert loaded.se_volume == 0.0
    assert loaded.voice_volume == pytest.approx(DEFAULT_VOICE_VOLUME)


@pytest.mark.parametrize(
    "raw_content",
    [
        "{broken json",
        "[]",
        '"hello"',
        "",
    ],
)
def test_store_load_corrupt_json_falls_back_to_defaults(tmp_path: Path, raw_content: str) -> None:
    store = AudioSettingsStore(base_dir=tmp_path)
    store.settings_path.write_text(raw_content, encoding="utf-8")
    assert store.load() == AudioSettings()


def test_store_load_sanitizes_bad_field_types(tmp_path: Path) -> None:
    store = AudioSettingsStore(base_dir=tmp_path)
    payload = {
        "schema_version": 1,
        "bgm_volume": "loud",
        "se_volume": True,
        "voice_volume": 5.0,
        "bgm_muted": "yes",
        "se_muted": 1,
        "voice_muted": True,
        "tts_enabled": "no",
        "cutin_enabled": False,
    }
    store.settings_path.write_text(json.dumps(payload), encoding="utf-8")
    loaded = store.load()
    assert loaded.bgm_volume == pytest.approx(DEFAULT_BGM_VOLUME)
    assert loaded.se_volume == pytest.approx(DEFAULT_SE_VOLUME)
    assert loaded.voice_volume == 1.0
    assert loaded.bgm_muted is False
    assert loaded.se_muted is False
    assert loaded.voice_muted is True
    assert loaded.tts_enabled is True
    assert loaded.cutin_enabled is False


def test_store_load_handles_json_nan_and_infinity(tmp_path: Path) -> None:
    store = AudioSettingsStore(base_dir=tmp_path)
    store.settings_path.write_text(
        '{"bgm_volume": NaN, "se_volume": Infinity, "voice_volume": -Infinity}',
        encoding="utf-8",
    )
    loaded = store.load()
    assert loaded.bgm_volume == pytest.approx(DEFAULT_BGM_VOLUME)
    assert loaded.se_volume == pytest.approx(DEFAULT_SE_VOLUME)
    assert loaded.voice_volume == pytest.approx(DEFAULT_VOICE_VOLUME)
