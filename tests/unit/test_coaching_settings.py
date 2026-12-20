"""コーチング設定モデルと永続化ストアの単体テスト (#148, CN-COACH-006)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from shogi_mcp.application import (
    COACHING_SETTINGS_FILENAME,
    DEFAULT_COACH_STRENGTH_LEVEL,
    DEFAULT_STRENGTH_LEVEL,
    DEFAULT_SUPPORT_FREQUENCY,
    CoachingSettings,
    CoachingSettingsStore,
    SupportFrequency,
)
from shogi_mcp.domain import DEFAULT_GAME_MODE, GameMode
from shogi_mcp.engine import StrengthLevel


def test_coaching_settings_defaults_and_missing_file(tmp_path: Path) -> None:
    """未保存時は安全な既定値（`SupportFrequency.NORMAL` 等）を返すこと."""
    store = CoachingSettingsStore(base_dir=tmp_path)
    assert store.base_dir == tmp_path
    assert store.settings_path == tmp_path / COACHING_SETTINGS_FILENAME

    loaded = store.load()
    assert loaded == CoachingSettings()
    assert loaded.support_frequency is DEFAULT_SUPPORT_FREQUENCY
    assert loaded.last_game_mode is DEFAULT_GAME_MODE
    assert loaded.bot_strength_level is DEFAULT_STRENGTH_LEVEL
    assert loaded.coach_strength_level is DEFAULT_COACH_STRENGTH_LEVEL
    assert store.resolve_support_frequency() is SupportFrequency.NORMAL
    assert store.resolve_last_game_mode() is GameMode.NORMAL


def test_coaching_settings_save_and_load_roundtrip(tmp_path: Path) -> None:
    """全設定フィールドの保存・復元とアトミック一時ファイル非残留を検証する."""
    store = CoachingSettingsStore(base_dir=tmp_path)
    expected = CoachingSettings(
        support_frequency=SupportFrequency.HIGH,
        last_game_mode=GameMode.COACHING,
        bot_strength_level=StrengthLevel.UME,
        coach_strength_level=StrengthLevel.TAKE,
    )
    store.save(expected)
    assert store.settings_path.is_file()
    # 一時ファイル（.tmp）が残留していないこと
    assert list(tmp_path.glob("*.tmp")) == []

    # コーチ側の解析強さは常に賢さ最大（松）固定へ正規化される
    loaded = store.load()
    assert loaded == expected.normalized()
    assert loaded.coach_strength_level is StrengthLevel.MATSU
    assert store.resolve_support_frequency() is SupportFrequency.HIGH
    assert store.resolve_last_game_mode() is GameMode.COACHING

    # 上書き保存で値が更新されること
    updated = CoachingSettings(
        support_frequency=SupportFrequency.LOW,
        last_game_mode=GameMode.NORMAL,
        bot_strength_level=StrengthLevel.MATSU,
        coach_strength_level=StrengthLevel.MATSU,
    )
    store.save(updated)
    assert store.load() == updated


@pytest.mark.parametrize(
    "raw_content",
    [
        "{broken json!!!",
        "[]",
        '"not-an-object"',
        "",
        "null",
    ],
)
def test_coaching_settings_corrupt_json_falls_back_safely(
    tmp_path: Path,
    raw_content: str,
) -> None:
    """破損 JSON や不正形式でも例外でクラッシュせず安全な既定値へ復帰すること."""
    store = CoachingSettingsStore(base_dir=tmp_path)
    store.settings_path.write_text(raw_content, encoding="utf-8")
    assert store.load() == CoachingSettings()


def test_coaching_settings_sanitizes_unknown_and_mixed_fields(tmp_path: Path) -> None:
    """未知値や型不正フィールドのみ既定値へフォールバックし正常フィールドは維持すること."""
    store = CoachingSettingsStore(base_dir=tmp_path)
    payload = {
        "schema_version": 1,
        "support_frequency": "ultra_pro",
        "last_game_mode": "coaching",
        "bot_strength_level": 999,
        "coach_strength_level": "梅",
    }
    store.settings_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    loaded = store.load()
    assert loaded.support_frequency is SupportFrequency.NORMAL
    assert loaded.last_game_mode is GameMode.COACHING
    assert loaded.bot_strength_level is DEFAULT_STRENGTH_LEVEL
    # 保存 JSON に梅・竹が入っていてもコーチ側解析強さは常に松（最大）固定へ正規化される
    assert loaded.coach_strength_level is StrengthLevel.MATSU


def test_coaching_settings_atomic_save_cleans_up_temp_on_replace_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """アトミック置換 (`os.replace`) が失敗した際に既存設定を壊さず一時ファイルを掃除すること."""
    store = CoachingSettingsStore(base_dir=tmp_path)
    initial = CoachingSettings(
        support_frequency=SupportFrequency.LOW,
        last_game_mode=GameMode.COACHING,
    )
    store.save(initial)

    def _fail_replace(src: object, dst: object) -> None:
        _ = (src, dst)
        raise OSError("simulated atomic replace failure")

    monkeypatch.setattr("shogi_mcp.application.coaching_settings.os.replace", _fail_replace)

    with pytest.raises(OSError, match="simulated atomic replace failure"):
        store.save(CoachingSettings(support_frequency=SupportFrequency.HIGH))

    # 既存設定が破壊されておらず、一時ファイルも残留していないこと
    assert store.load() == initial
    assert list(tmp_path.glob("*.tmp")) == []
