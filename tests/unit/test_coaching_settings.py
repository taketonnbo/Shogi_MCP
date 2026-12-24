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
    PERSONA_ID_ALICE,
    PERSONA_ID_DEFAULT,
    PERSONA_ID_KANADE,
    PERSONA_ID_SEBASTIAN,
    CoachingSettings,
    CoachingSettingsStore,
    CustomPersonaConfig,
    GameApplicationService,
    SupportFrequency,
    build_custom_persona,
    get_preset_persona,
)
from shogi_mcp.domain import DEFAULT_GAME_MODE, GameMode, Turn
from shogi_mcp.engine import StrengthLevel
from shogi_mcp.gui.home_view import (
    HomeStartConfig,
    format_home_persona_short_name,
    format_home_start_summary,
    format_quick_start_chip_text,
)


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
    assert loaded.last_human_turn is Turn.SENTE
    assert store.resolve_support_frequency() is SupportFrequency.NORMAL
    assert store.resolve_last_game_mode() is GameMode.NORMAL
    assert store.resolve_last_human_turn() is Turn.SENTE


def test_coaching_settings_save_and_load_roundtrip(tmp_path: Path) -> None:
    """全設定フィールドの保存・復元とアトミック一時ファイル非残留を検証する."""
    store = CoachingSettingsStore(base_dir=tmp_path)
    expected = CoachingSettings(
        support_frequency=SupportFrequency.HIGH,
        last_game_mode=GameMode.COACHING,
        bot_strength_level=StrengthLevel.UME,
        coach_strength_level=StrengthLevel.TAKE,
        last_human_turn=Turn.GOTE,
    )
    store.save(expected)
    assert store.settings_path.is_file()
    # 一時ファイル（.tmp）が残留していないこと
    assert list(tmp_path.glob("*.tmp")) == []

    # コーチ側の解析強さは常に賢さ最大（松）固定へ正規化される
    loaded = store.load()
    assert loaded == expected.normalized()
    assert loaded.coach_strength_level is StrengthLevel.MATSU
    assert loaded.last_human_turn is Turn.GOTE
    assert store.resolve_support_frequency() is SupportFrequency.HIGH
    assert store.resolve_last_game_mode() is GameMode.COACHING
    assert store.resolve_last_human_turn() is Turn.GOTE

    # 上書き保存で値が更新されること
    updated = CoachingSettings(
        support_frequency=SupportFrequency.LOW,
        last_game_mode=GameMode.NORMAL,
        bot_strength_level=StrengthLevel.MATSU,
        coach_strength_level=StrengthLevel.MATSU,
        last_human_turn=Turn.SENTE,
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


def test_coaching_settings_legacy_schema_without_last_human_turn_falls_back(
    tmp_path: Path,
) -> None:
    """`last_human_turn` を含まない旧スキーマ JSON でも例外なく先手へフォールバックすること."""
    store = CoachingSettingsStore(base_dir=tmp_path)
    legacy_payload = {
        "schema_version": 1,
        "support_frequency": "high",
        "last_game_mode": "coaching",
        "bot_strength_level": "ume",
        "coach_strength_level": "matsu",
    }
    store.settings_path.write_text(
        json.dumps(legacy_payload, ensure_ascii=False),
        encoding="utf-8",
    )

    loaded = store.load()
    assert loaded.support_frequency is SupportFrequency.HIGH
    assert loaded.last_game_mode is GameMode.COACHING
    assert loaded.bot_strength_level is StrengthLevel.UME
    assert loaded.coach_strength_level is StrengthLevel.MATSU
    assert loaded.last_human_turn is Turn.SENTE
    assert store.resolve_last_human_turn() is Turn.SENTE


@pytest.mark.parametrize(
    "raw_turn",
    ["sideways", "", 123, True, None, ["gote"]],
)
def test_coaching_settings_invalid_last_human_turn_falls_back_to_sente(
    tmp_path: Path,
    raw_turn: object,
) -> None:
    """`last_human_turn` の未知値・型不正時は先手へフォールバックし正常項目は維持すること."""
    store = CoachingSettingsStore(base_dir=tmp_path)
    payload = {
        "schema_version": 1,
        "support_frequency": "low",
        "last_game_mode": "coaching",
        "bot_strength_level": "matsu",
        "coach_strength_level": "matsu",
        "last_human_turn": raw_turn,
    }
    store.settings_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    loaded = store.load()
    assert loaded.last_human_turn is Turn.SENTE
    assert loaded.support_frequency is SupportFrequency.LOW
    assert loaded.last_game_mode is GameMode.COACHING
    assert loaded.bot_strength_level is StrengthLevel.MATSU


@pytest.mark.parametrize(
    ("raw_turn", "expected"),
    [
        ("sente", Turn.SENTE),
        ("SENTE", Turn.SENTE),
        ("b", Turn.SENTE),
        ("先手", Turn.SENTE),
        ("gote", Turn.GOTE),
        (" Gote ", Turn.GOTE),
        ("w", Turn.GOTE),
        ("後手", Turn.GOTE),
    ],
)
def test_coaching_settings_normalizes_last_human_turn_aliases(
    tmp_path: Path,
    raw_turn: str,
    expected: Turn,
) -> None:
    """`last_human_turn` の別表記が安全に `Turn` へ正規化されること."""
    store = CoachingSettingsStore(base_dir=tmp_path)
    payload = {"schema_version": 1, "last_human_turn": raw_turn}
    store.settings_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    assert store.load().last_human_turn is expected


def test_game_service_persists_last_human_turn_across_start_and_frequency_change(
    tmp_path: Path,
) -> None:
    """`start_new_game` での手番永続化と `set_support_frequency` 時の保持を検証する."""
    store = CoachingSettingsStore(base_dir=tmp_path)
    svc = GameApplicationService(
        coaching_settings_store=store,
        auto_start_bot=False,
    )
    try:
        assert svc.get_coaching_settings().last_human_turn is Turn.SENTE
        svc.start_new_game(
            human_turn=Turn.GOTE,
            game_mode=GameMode.NORMAL,
            support_frequency=SupportFrequency.NORMAL,
            strength_level=StrengthLevel.TAKE,
        )
        assert store.resolve_last_human_turn() is Turn.GOTE
        assert svc.get_coaching_settings().last_human_turn is Turn.GOTE

        # サポート頻度のみ変更しても last_human_turn が上書き消失しないこと
        svc.set_support_frequency(SupportFrequency.HIGH)
        assert store.resolve_last_human_turn() is Turn.GOTE
        assert store.resolve_support_frequency() is SupportFrequency.HIGH
    finally:
        svc.shutdown()


def test_home_start_summary_and_quick_start_chip_helpers() -> None:
    """通常対局・コーチングモードの最終サマリー文言と即開始チップ文言を検証する."""
    alice = get_preset_persona(PERSONA_ID_ALICE)
    sebastian = get_preset_persona(PERSONA_ID_SEBASTIAN)
    kanade = get_preset_persona(PERSONA_ID_KANADE)
    default_persona = get_preset_persona(PERSONA_ID_DEFAULT)
    custom = build_custom_persona(
        CustomPersonaConfig(
            display_name="蒼井\nれん",
            profile_text="静かな棋士",
        )
    )

    assert format_home_persona_short_name(alice) == "アリス"
    assert format_home_persona_short_name(sebastian) == "セバスチャン"
    assert format_home_persona_short_name(kanade) == "かなで"
    assert format_home_persona_short_name(default_persona) == "標準 AI"
    assert format_home_persona_short_name(custom) == "蒼井 れん"
    assert format_home_persona_short_name("アリス・白鷺") == "アリス"

    normal_cfg = HomeStartConfig(
        human_turn=Turn.SENTE,
        game_mode=GameMode.NORMAL,
        support_frequency=SupportFrequency.HIGH,
        strength_level=StrengthLevel.TAKE,
    )
    normal_summary = format_home_start_summary(normal_cfg, alice)
    assert normal_summary == "あなた vs アリス（竹） / ☗ あなた先手"
    assert "サポート" not in normal_summary
    assert format_quick_start_chip_text(normal_cfg, alice) == (
        "同じ設定ですぐ開始：あなた vs アリス（竹） / ☗ あなた先手"
    )

    coaching_cfg = HomeStartConfig(
        human_turn=Turn.SENTE,
        game_mode=GameMode.COACHING,
        support_frequency=SupportFrequency.NORMAL,
        strength_level=StrengthLevel.TAKE,
    )
    coaching_summary = format_home_start_summary(coaching_cfg, alice)
    assert coaching_summary == "あなた ＋ アリス vs 竹 BOT / ☗ あなた先手・サポート：標準"
    assert format_quick_start_chip_text(coaching_cfg, alice) == (
        "同じ設定ですぐ開始：あなた ＋ アリス vs 竹 BOT / ☗ あなた先手・サポート：標準"
    )

    gote_coaching_cfg = HomeStartConfig(
        human_turn=Turn.GOTE,
        game_mode=GameMode.COACHING,
        support_frequency=SupportFrequency.LOW,
        strength_level=StrengthLevel.MATSU,
    )
    gote_summary = format_home_start_summary(gote_coaching_cfg, custom)
    assert gote_summary == "あなた ＋ 蒼井 れん vs 松 BOT / ☖ あなた後手・サポート：控えめ"

    for text in (normal_summary, coaching_summary, gote_summary):
        for forbidden in ("プリセット", "おすすめ", "推奨", "初心者向け", "ロールプレイ"):
            assert forbidden not in text
        assert custom.instruction_prompt not in text
