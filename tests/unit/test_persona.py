"""AI エージェントキャラクターモデル・永続化ストア・同梱アセットの単体テスト (#62)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from shogi_mcp.application import (
    PERSONA_ID_ALICE,
    PERSONA_ID_CUSTOM,
    PERSONA_ID_DEFAULT,
    PERSONA_ID_KANADE,
    PERSONA_ID_SEBASTIAN,
    AvatarCropRect,
    CustomPersonaConfig,
    PersonaSettings,
    PersonaSettingsStore,
    build_custom_persona,
    default_persona_storage_dir,
    get_default_persona,
    get_preset_persona,
    list_preset_personas,
    resolve_persona_asset_path,
    resolve_persona_assets_dir,
)


def test_preset_personas_match_confirmed_profiles_and_separate_instructions() -> None:
    """3 プリセットの確定紹介文が一字一句一致し、内部指示プロンプトと明確分離されていること."""
    presets = list_preset_personas()
    assert [p.persona_id for p in presets] == [
        PERSONA_ID_ALICE,
        PERSONA_ID_SEBASTIAN,
        PERSONA_ID_KANADE,
    ]

    alice = get_preset_persona(PERSONA_ID_ALICE)
    assert alice.display_name == "アリス・白鷺"
    assert alice.subtitle == "名門・白鷺家の令嬢"
    assert alice.profile_text == (
        "大正ロマンの香り漂う名門・白鷺家の令嬢。"
        "蝶よ花よと育てられたことで、高慢な態度と容赦ない指し筋が身についてしまった"
        "世間知らずのお嬢様。和洋折衷の着物姿に扇子を携え、"
        "特にあなたのことを人一倍舐めている節がある。"
    )
    assert alice.has_roleplay_instruction
    assert alice.instruction_prompt != alice.profile_text
    assert "わたくし" in alice.instruction_prompt
    for token in (
        "素直な賞賛",
        "へりくだった態度",
        "1〜2 文",
        "【対局開始】",
        "【悪手】",
        "【好手】",
        "【優勢・王手】",
        "【劣勢・敗北】",
    ):
        assert token in alice.instruction_prompt
    assert not alice.is_custom

    sebastian = get_preset_persona(PERSONA_ID_SEBASTIAN)
    assert sebastian.display_name == "セバスチャン・桐生"
    assert sebastian.subtitle == "白鷺家の老執事"
    assert sebastian.profile_text == (
        "名門・白鷺家に長年仕え、数多の盤面と人間模様を見届けてきた老執事。"
        "物腰は柔らかく上品だが、相手の心理と緩手を静かに見抜く鋭い眼差しを持ち、"
        "礼節を崩さぬまま時折真っ直ぐな直言であなたに盤面の厳しさを教えてくれる。"
    )
    assert sebastian.has_roleplay_instruction
    assert sebastian.instruction_prompt != sebastian.profile_text
    for token in (
        "お世辞",
        "慇懃無礼",
        "7 割",
        "2〜3 割",
        "1〜2 文",
        "【対局開始】",
        "【悪手・緩手】",
        "【好手】",
        "【優勢・王手】",
        "【劣勢・敗北】",
    ):
        assert token in sebastian.instruction_prompt

    kanade = get_preset_persona(PERSONA_ID_KANADE)
    assert kanade.display_name == "如月 かなで"
    assert kanade.subtitle == "アリスのライバル"
    assert kanade.profile_text == (
        "名門・白鷺家のアリスと好敵手として渡り合う無口な少女。"
        "幼少期から将棋以外のことに興味を持てず、感情をほとんど表に出さないまま"
        "静かに盤面と向き合い続けてきた。しかし、対局を重ねるうちに、"
        "危なっかしい将棋を指すあなたのことをどうやら放っておけないらしく……"
    )
    assert kanade.has_roleplay_instruction
    assert kanade.instruction_prompt != kanade.profile_text
    for token in (
        "長い説明",
        "敬語",
        "感嘆符の多用",
        "毎ターン甘える",
        "7〜8 割",
        "2〜3 割",
        "クーデレ",
        "1〜2 文",
        "【対局開始】",
        "【悪手】",
        "【好手】",
        "【優勢・王手】",
        "【劣勢・敗北】",
    ):
        assert token in kanade.instruction_prompt

    default_p = get_default_persona()
    assert default_p.persona_id == PERSONA_ID_DEFAULT
    assert default_p.display_name == "AI エージェント"
    assert default_p.is_default
    assert default_p.instruction_prompt == ""
    assert not default_p.has_roleplay_instruction

    with pytest.raises(ValueError):
        get_preset_persona("unknown_id")


def test_bundled_preset_assets_exist_and_meipass_resolution(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """開発実行時に 3 キャラの立ち絵・丸形アイコン PNG が実在し、_MEIPASS も解決できること."""
    for preset in list_preset_personas():
        assert preset.standing_image_path is not None
        assert preset.avatar_image_path is not None
        standing = Path(preset.standing_image_path)
        avatar = Path(preset.avatar_image_path)
        assert standing.is_file(), f"立ち絵が存在しません: {standing}"
        assert avatar.is_file(), f"丸形アイコンが存在しません: {avatar}"
        assert standing.stat().st_size > 1024
        assert avatar.stat().st_size > 1024

    # 3 キャラ × 4 表情（計 12 枚）の PNG アセットが実在し、期待ファイル集合と一致すること
    assets_dir = resolve_persona_assets_dir()
    expected_files: set[str] = set()
    for pid in (PERSONA_ID_ALICE, PERSONA_ID_SEBASTIAN, PERSONA_ID_KANADE):
        expected_files.add(f"{pid}_standing.png")
        expected_files.add(f"{pid}_avatar.png")
        for expr in ("normal", "smug", "surprised", "frustrated"):
            expr_path = assets_dir / f"{pid}_{expr}.png"
            expected_files.add(expr_path.name)
            assert expr_path.is_file(), f"表情差分アセットが存在しません: {expr_path}"
            assert expr_path.stat().st_size > 1024
    actual_files = {p.name for p in assets_dir.iterdir() if p.is_file()}
    assert actual_files == expected_files
    assert list(assets_dir.glob("*turnaround*")) == []
    assert list(assets_dir.glob("*concept*")) == []
    assert list(assets_dir.glob("*.jpg")) == []

    # PyInstaller 冷凍実行 (_MEIPASS) 時のパス解決を検証
    fake_meipass = tmp_path / "meipass_bundle"
    frozen_assets = fake_meipass / "shogi_mcp" / "assets" / "personas"
    frozen_assets.mkdir(parents=True)
    (frozen_assets / "alice_standing.png").write_bytes(b"png")
    monkeypatch.setattr(sys, "_MEIPASS", str(fake_meipass), raising=False)
    assert resolve_persona_assets_dir() == frozen_assets
    assert (
        resolve_persona_asset_path("alice_standing.png")
        == (frozen_assets / "alice_standing.png").resolve()
    )

    # パストラバーサル・絶対パス・空文字入力を拒否すること
    for bad_name in ("", ".", "..", "../secret.txt", "sub/a.png", r"sub\a.png", "C:/Windows/a.ini"):
        with pytest.raises(ValueError):
            resolve_persona_asset_path(bad_name)


def test_custom_persona_builder_and_crop_clamping() -> None:
    """カスタムキャラクター構築とクロップ値の安全クランプが正しく動作すること."""
    clamped = AvatarCropRect(offset_x=5.0, offset_y=-3.0, zoom=9.9).clamped()
    assert clamped == AvatarCropRect(offset_x=1.0, offset_y=-1.0, zoom=3.0)

    nan_clamped = AvatarCropRect(
        offset_x=float("nan"),
        offset_y=float("inf"),
        zoom=float("-inf"),
    ).clamped()
    assert nan_clamped == AvatarCropRect(offset_x=0.0, offset_y=0.0, zoom=1.0)

    custom = build_custom_persona(
        CustomPersonaConfig(
            display_name="  黒猫の師匠  ",
            profile_text="  語尾に『にゃ』をつけて厳しくも優しく指導する。  ",
        )
    )
    assert custom.persona_id == PERSONA_ID_CUSTOM
    assert custom.is_custom
    assert custom.display_name == "黒猫の師匠"
    assert custom.profile_text == "語尾に『にゃ』をつけて厳しくも優しく指導する。"
    assert "黒猫の師匠" in custom.instruction_prompt
    assert "語尾に『にゃ』" in custom.instruction_prompt

    empty_custom = build_custom_persona(CustomPersonaConfig())
    assert empty_custom.display_name == "カスタムキャラクター"
    assert empty_custom.has_roleplay_instruction


def test_persona_settings_store_roundtrip_and_image_import(tmp_path: Path) -> None:
    """設定保存・再読み込み・カスタム立ち絵コピー・丸形アイコン保存が往復整合すること."""
    store = PersonaSettingsStore(base_dir=tmp_path / "appdata")
    assert store.load() == PersonaSettings()
    assert store.resolve_active_persona().persona_id == PERSONA_ID_DEFAULT

    src_img = tmp_path / "source_standing.jpg"
    src_img.write_bytes(b"\xff\xd8\xff\xe0fake-jpeg-data")
    copied_standing = store.import_custom_standing_image(src_img)
    assert copied_standing.is_file()
    assert copied_standing.parent == store.custom_assets_dir

    saved_avatar = store.save_custom_avatar_bytes(b"\x89PNG\r\n\x1a\nfake-png-data")
    assert saved_avatar.is_file()

    settings = PersonaSettings(
        selected_persona_id=PERSONA_ID_CUSTOM,
        custom=CustomPersonaConfig(
            display_name="テスト師匠",
            profile_text="いつも穏やかに励ましてくれる師匠。",
            standing_image_path=str(copied_standing),
            avatar_image_path=str(saved_avatar),
            crop=AvatarCropRect(offset_x=0.25, offset_y=-0.15, zoom=1.8),
        ),
    )
    store.save(settings)

    reloaded = store.load()
    assert reloaded == settings
    active = store.resolve_active_persona()
    assert active.persona_id == PERSONA_ID_CUSTOM
    assert active.display_name == "テスト師匠"
    assert active.standing_image_path == str(copied_standing)
    assert active.avatar_image_path == str(saved_avatar)

    # プリセット選択の保存・復元
    alice_settings = PersonaSettings(
        selected_persona_id=PERSONA_ID_ALICE,
        custom=reloaded.custom,
    )
    store.save(alice_settings)
    assert store.resolve_active_persona().persona_id == PERSONA_ID_ALICE


def test_persona_settings_store_safe_fallbacks_on_corruption_and_missing_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """設定ファイル破損・未知 ID・参照画像欠落時に例外を出さず安全復帰すること."""
    store = PersonaSettingsStore(base_dir=tmp_path / "broken")
    store.base_dir.mkdir(parents=True)

    # 1. 不正 JSON
    store.settings_path.write_text("{not valid json", encoding="utf-8")
    assert store.load() == PersonaSettings()

    # 2. ルートが辞書でない JSON
    store.settings_path.write_text("[1, 2, 3]", encoding="utf-8")
    assert store.load() == PersonaSettings()

    # 3. 未知 ID と欠落画像パス、範囲外クロップ
    store.settings_path.write_text(
        (
            '{"selected_persona_id": "invalid_xyz", '
            '"custom": {"display_name": "残存名", "profile_text": "紹介文", '
            '"standing_image_path": "C:/does/not/exist/standing.png", '
            '"avatar_image_path": "C:/does/not/exist/avatar.png", '
            '"crop": {"offset_x": 99, "offset_y": -99, "zoom": 0.1}}}'
        ),
        encoding="utf-8",
    )
    recovered = store.load()
    assert recovered.selected_persona_id == PERSONA_ID_DEFAULT
    assert recovered.custom.display_name == "残存名"
    assert recovered.custom.standing_image_path is None
    assert recovered.custom.avatar_image_path is None
    assert recovered.custom.crop == AvatarCropRect(offset_x=1.0, offset_y=-1.0, zoom=1.0)

    # 4. 非 UTF-8 バイト列破損と crop 内ブール値フォールバック
    store.settings_path.write_bytes(b"\xff\xfe\x00invalid-utf8")
    assert store.load() == PersonaSettings()

    store.settings_path.write_text(
        (
            '{"selected_persona_id": "custom", '
            '"custom": {"crop": {"offset_x": true, "offset_y": false, "zoom": true}}}'
        ),
        encoding="utf-8",
    )
    bool_recovered = store.load()
    assert bool_recovered.custom.crop == AvatarCropRect(offset_x=0.0, offset_y=0.0, zoom=1.0)

    # 5. 管理ディレクトリ外・相対パス・UNC パスの参照を除外すること
    outside_img = tmp_path / "outside.png"
    outside_img.write_bytes(b"\x89PNG\r\n\x1a\noutside")
    store.settings_path.write_text(
        (
            '{"selected_persona_id": "custom", '
            f'"custom": {{"standing_image_path": "{outside_img.as_posix()}", '
            '"avatar_image_path": "\\\\\\\\server\\\\share\\\\avatar.png"}}'
        ),
        encoding="utf-8",
    )
    isolated = store.load()
    assert isolated.custom.standing_image_path is None
    assert isolated.custom.avatar_image_path is None

    # 6. 既定ストレージディレクトリの APPDATA 解決
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    assert default_persona_storage_dir() == tmp_path / "Roaming" / "Shogi_MCP"


def test_import_custom_standing_image_atomic_replace_and_validation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """拡張子変更時の旧ファイル削除・未許可拡張子拒否・失敗時の既存画像保全を検証する."""
    store = PersonaSettingsStore(base_dir=tmp_path / "store")

    # 不存在ファイル・未許可拡張子・空アイコンバイト列を拒否
    with pytest.raises(FileNotFoundError):
        store.import_custom_standing_image(tmp_path / "missing.png")

    bad_ext = tmp_path / "note.txt"
    bad_ext.write_text("not an image", encoding="utf-8")
    with pytest.raises(ValueError):
        store.import_custom_standing_image(bad_ext)

    with pytest.raises(ValueError):
        store.save_custom_avatar_bytes(b"")

    # 1. 初回 JPG 取り込み
    jpg_src = tmp_path / "first.jpg"
    jpg_src.write_bytes(b"first-jpeg")
    first_dest = store.import_custom_standing_image(jpg_src)
    assert first_dest.name == "custom_standing.jpg"
    assert first_dest.read_bytes() == b"first-jpeg"

    # 2. コピー途中失敗時も既存の custom_standing.jpg が失われないこと
    png_src = tmp_path / "second.png"
    png_src.write_bytes(b"second-png")

    def _boom(_src: Path, _dst: Path) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("shogi_mcp.application.persona_store.shutil.copy2", _boom)
    with pytest.raises(OSError, match="disk full"):
        store.import_custom_standing_image(png_src)
    assert first_dest.is_file()
    assert first_dest.read_bytes() == b"first-jpeg"
    assert list(store.custom_assets_dir.glob(".custom_standing_*")) == []

    # 3. 正常な拡張子変更取り込み後は旧 .jpg が削除され .png へ切り替わること
    monkeypatch.undo()
    second_dest = store.import_custom_standing_image(png_src)
    assert second_dest.name == "custom_standing.png"
    assert second_dest.read_bytes() == b"second-png"
    assert not first_dest.exists()


def test_persona_voice_defaults_and_store_roundtrip(tmp_path: Path) -> None:
    """既定 3 ペルソナの声色・話速割当とカスタム声色設定の保存・復元・不正値復帰を検証する."""
    from shogi_mcp.application import (
        DEFAULT_VOICE_ID,
        DEFAULT_VOICE_SPEED,
        VOICE_ID_JF_ALPHA,
        VOICE_ID_JF_TEBUKURO,
        VOICE_ID_JM_KUMO,
    )

    kanade = get_preset_persona(PERSONA_ID_KANADE)
    alice = get_preset_persona(PERSONA_ID_ALICE)
    sebastian = get_preset_persona(PERSONA_ID_SEBASTIAN)
    assert (kanade.voice_id, kanade.voice_speed) == (VOICE_ID_JF_ALPHA, 1.05)
    assert (alice.voice_id, alice.voice_speed) == (VOICE_ID_JF_TEBUKURO, 1.1)
    assert (sebastian.voice_id, sebastian.voice_speed) == (VOICE_ID_JM_KUMO, 1.05)

    store = PersonaSettingsStore(base_dir=tmp_path / "voice_store")
    settings = PersonaSettings(
        selected_persona_id=PERSONA_ID_CUSTOM,
        custom=CustomPersonaConfig(
            display_name="ボイスカスタム",
            voice_id=VOICE_ID_JF_TEBUKURO,
            voice_speed=1.25,
        ),
    )
    store.save(settings)
    reloaded = store.load()
    assert reloaded.custom.voice_id == VOICE_ID_JF_TEBUKURO
    assert reloaded.custom.voice_speed == pytest.approx(1.25)
    active = store.resolve_active_persona()
    assert active.voice_id == VOICE_ID_JF_TEBUKURO
    assert active.voice_speed == pytest.approx(1.25)

    # 未知 voice_id・bool・非有限/範囲外 voice_speed の安全フォールバック
    store.settings_path.write_text(
        (
            '{"selected_persona_id": "custom", '
            '"custom": {"voice_id": "nonexistent", "voice_speed": 9.9}}'
        ),
        encoding="utf-8",
    )
    clamped = store.load()
    assert clamped.custom.voice_id == DEFAULT_VOICE_ID
    assert clamped.custom.voice_speed == pytest.approx(1.6)

    store.settings_path.write_text(
        ('{"selected_persona_id": "custom", "custom": {"voice_id": 123, "voice_speed": true}}'),
        encoding="utf-8",
    )
    bool_fallback = store.load()
    assert bool_fallback.custom.voice_id == DEFAULT_VOICE_ID
    assert bool_fallback.custom.voice_speed == pytest.approx(DEFAULT_VOICE_SPEED)


def test_post_game_fallback_comments_cover_all_personas_and_outcomes() -> None:
    """全 5 キャラクター種別 × 全 3 勝敗区分で口調に整合した定型終局感想が返ること."""
    from shogi_mcp.application import get_post_game_fallback_comment
    from shogi_mcp.domain import GameEndReason, GameResult, Turn

    alice = get_preset_persona(PERSONA_ID_ALICE)
    sebastian = get_preset_persona(PERSONA_ID_SEBASTIAN)
    kanade = get_preset_persona(PERSONA_ID_KANADE)
    custom = build_custom_persona(CustomPersonaConfig(display_name="黒猫の将棋師"))
    default_p = get_default_persona()

    outcomes = [
        GameResult(winner=Turn.SENTE, reason=GameEndReason.RESIGNATION),  # human win
        GameResult(winner=Turn.GOTE, reason=GameEndReason.CHECKMATE),  # agent win
        GameResult(winner=None, reason=GameEndReason.REPETITION),  # draw
    ]

    for persona in (alice, sebastian, kanade, custom, default_p):
        texts = [
            get_post_game_fallback_comment(persona, res, human_turn=Turn.SENTE) for res in outcomes
        ]
        assert all(text.strip() for text in texts)
        assert len(set(texts)) == 3

    # 口調の特徴チェック（#119 刷新後の設定に整合）
    alice_texts = [
        get_post_game_fallback_comment(alice, res, human_turn=Turn.SENTE) for res in outcomes
    ]
    assert all("ですわ" in t or "よろしくてよ" in t for t in alice_texts)

    sebastian_texts = [
        get_post_game_fallback_comment(sebastian, res, human_turn=Turn.SENTE) for res in outcomes
    ]
    assert all("ございま" in t or "参りました" in t for t in sebastian_texts)

    kanade_texts = [
        get_post_game_fallback_comment(kanade, res, human_turn=Turn.SENTE) for res in outcomes
    ]
    assert all("……" in t for t in kanade_texts)

    # 先後が逆転（人間が後手）でも勝敗判定が正しいこと
    gote_human_win = get_post_game_fallback_comment(
        alice,
        GameResult(winner=Turn.GOTE, reason=GameEndReason.CHECKMATE),
        human_turn=Turn.GOTE,
    )
    assert gote_human_win == alice_texts[0]

    # persona=None や result=None でも安全にフォールバックすること
    assert get_post_game_fallback_comment(None, None, human_turn=Turn.SENTE).strip()


def test_persona_expression_normalization_and_asset_resolution(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PersonaExpression 正規化・表情アセット解決・終局スチル解決と欠損フォールバック検証."""
    from shogi_mcp.application import (
        RESULT_OUTCOME_AGENT_WIN,
        RESULT_OUTCOME_DRAW,
        RESULT_OUTCOME_HUMAN_WIN,
        resolve_persona_expression_asset_path,
        resolve_persona_result_asset_path,
    )
    from shogi_mcp.domain import PersonaExpression, normalize_expression

    # 1. 正規化
    assert normalize_expression(PersonaExpression.SMUG) is PersonaExpression.SMUG
    assert normalize_expression("  SURPRISED ") is PersonaExpression.SURPRISED
    assert normalize_expression("normal") is PersonaExpression.NORMAL
    assert normalize_expression("frustrated") is PersonaExpression.FRUSTRATED
    for invalid in (None, "", "   ", "happy", 123, True):
        assert normalize_expression(invalid) is None

    # 2. 実同梱アセットの 3 キャラ × 4 表情解決
    for preset in list_preset_personas():
        assert "expression" in preset.instruction_prompt
        for expr in PersonaExpression:
            resolved = resolve_persona_expression_asset_path(preset, expr)
            assert resolved is not None
            assert Path(resolved).name == f"{preset.persona_id}_{expr.value}.png"
            assert Path(resolved).is_file()

        # 終局専用スチルは未配置なので通常立ち絵へフォールバックすること
        for outcome in (RESULT_OUTCOME_AGENT_WIN, RESULT_OUTCOME_HUMAN_WIN, RESULT_OUTCOME_DRAW):
            assert resolve_persona_result_asset_path(preset, outcome) == preset.standing_image_path

    # カスタム・標準キャラは既存 avatar_image_path / standing_image_path へフォールバック
    default_p = get_default_persona()
    assert resolve_persona_expression_asset_path(default_p, PersonaExpression.SMUG) is None
    assert resolve_persona_result_asset_path(default_p, RESULT_OUTCOME_AGENT_WIN) is None

    custom = build_custom_persona(
        CustomPersonaConfig(
            display_name="カスタム",
            standing_image_path=str(tmp_path / "custom_standing.png"),
            avatar_image_path=str(tmp_path / "custom_avatar.png"),
        )
    )
    assert (
        resolve_persona_expression_asset_path(custom, PersonaExpression.FRUSTRATED)
        == custom.avatar_image_path
    )
    assert (
        resolve_persona_result_asset_path(custom, RESULT_OUTCOME_HUMAN_WIN)
        == custom.standing_image_path
    )

    # 3. 専用ディレクトリ差し替えで「表情欠損フォールバック」と「終局スチル配置時優先」を検証
    fake_dir = tmp_path / "personas"
    fake_dir.mkdir()
    (fake_dir / "alice_standing.png").write_bytes(b"standing")
    (fake_dir / "alice_avatar.png").write_bytes(b"avatar")
    (fake_dir / "alice_normal.png").write_bytes(b"normal")
    (fake_dir / "alice_result_agent_win.png").write_bytes(b"win-still")
    monkeypatch.setattr(
        "shogi_mcp.application.persona.resolve_persona_assets_dir", lambda: fake_dir
    )

    alice = get_preset_persona(PERSONA_ID_ALICE)
    # smug 欠損時は avatar_image_path へフォールバック
    assert resolve_persona_expression_asset_path(alice, PersonaExpression.SMUG) == str(
        (fake_dir / "alice_avatar.png").resolve()
    )
    # agent_win スチル配置時は専用スチル、未配置の human_win・不正 outcome は立ち絵へフォールバック
    assert resolve_persona_result_asset_path(alice, RESULT_OUTCOME_AGENT_WIN) == str(
        (fake_dir / "alice_result_agent_win.png").resolve()
    )
    assert resolve_persona_result_asset_path(alice, RESULT_OUTCOME_HUMAN_WIN) == str(
        (fake_dir / "alice_standing.png").resolve()
    )
    assert resolve_persona_result_asset_path(alice, "invalid_outcome") == str(
        (fake_dir / "alice_standing.png").resolve()
    )


def test_infer_expression_from_context_plan_c_priority_rules() -> None:
    """案 C（ハイブリッド）優先順位・対局開始全員 normal・終局キャラ別ルールを網羅検証."""
    from shogi_mcp.application import infer_expression_from_context
    from shogi_mcp.domain import GameEndReason, GameResult, PersonaExpression, Turn

    alice = get_preset_persona(PERSONA_ID_ALICE)
    sebastian = get_preset_persona(PERSONA_ID_SEBASTIAN)
    kanade = get_preset_persona(PERSONA_ID_KANADE)

    # 1. 明示指定は終局・王手・対局開始よりも常に最優先
    assert (
        infer_expression_from_context(
            explicit_expression="surprised",
            persona=alice,
            result=GameResult(winner=Turn.GOTE, reason=GameEndReason.CHECKMATE),
            human_turn=Turn.SENTE,
        )
        is PersonaExpression.SURPRISED
    )

    # 2. 対局開始時（未着手）は明示なし・不正値ともに全キャラ normal
    for p in (alice, sebastian, kanade):
        assert (
            infer_expression_from_context(explicit_expression="", persona=p, move_number=0)
            is PersonaExpression.NORMAL
        )
        assert (
            infer_expression_from_context(
                explicit_expression="unknown_value", persona=p, move_number=0
            )
            is PersonaExpression.NORMAL
        )

    # 3. 終局時ルール（AI 勝利=smug, 人間勝利=frustrated, 引き分け=アリスのみ frustrated）
    agent_win = GameResult(winner=Turn.GOTE, reason=GameEndReason.CHECKMATE)
    human_win = GameResult(winner=Turn.SENTE, reason=GameEndReason.RESIGNATION)
    draw = GameResult(winner=None, reason=GameEndReason.REPETITION)
    for p in (alice, sebastian, kanade):
        assert (
            infer_expression_from_context(persona=p, result=agent_win, human_turn=Turn.SENTE)
            is PersonaExpression.SMUG
        )
        assert (
            infer_expression_from_context(persona=p, result=human_win, human_turn=Turn.SENTE)
            is PersonaExpression.FRUSTRATED
        )
    assert (
        infer_expression_from_context(persona=alice, result=draw, human_turn=Turn.SENTE)
        is PersonaExpression.FRUSTRATED
    )
    assert (
        infer_expression_from_context(persona=sebastian, result=draw, human_turn=Turn.SENTE)
        is PersonaExpression.NORMAL
    )
    assert (
        infer_expression_from_context(persona=kanade, result=draw, human_turn=Turn.SENTE)
        is PersonaExpression.NORMAL
    )

    # 4. AI が王手した着手は smug（直前人間手のイベントより優先）
    assert (
        infer_expression_from_context(
            persona=alice,
            move_number=10,
            is_agent_move=True,
            agent_gave_check=True,
            human_last_move_promoted=True,
        )
        is PersonaExpression.SMUG
    )

    # 5. 直前の人間着手が王手 / 大駒取り / 成り のいずれかなら surprised
    assert (
        infer_expression_from_context(
            persona=kanade,
            move_number=12,
            human_last_move_was_check=True,
        )
        is PersonaExpression.SURPRISED
    )
    assert (
        infer_expression_from_context(
            persona=kanade,
            move_number=12,
            human_last_move_captured_major=True,
        )
        is PersonaExpression.SURPRISED
    )
    assert (
        infer_expression_from_context(
            persona=kanade,
            move_number=12,
            human_last_move_promoted=True,
        )
        is PersonaExpression.SURPRISED
    )

    # 6. それ以外の通常局面は normal
    assert (
        infer_expression_from_context(persona=sebastian, move_number=8, is_agent_move=True)
        is PersonaExpression.NORMAL
    )

    # 7. コーチングモード（味方タッグ）の終局・イベント連動ルール
    from shogi_mcp.domain import GameMode

    # タッグ勝利（human_turn 勝ち）= smug, タッグ敗北（BOT 勝ち）= frustrated
    for p in (alice, sebastian, kanade):
        assert (
            infer_expression_from_context(
                persona=p,
                result=human_win,
                human_turn=Turn.SENTE,
                game_mode=GameMode.COACHING,
            )
            is PersonaExpression.SMUG
        )
        assert (
            infer_expression_from_context(
                persona=p,
                result=agent_win,
                human_turn=Turn.SENTE,
                game_mode=GameMode.COACHING,
            )
            is PersonaExpression.FRUSTRATED
        )
    assert (
        infer_expression_from_context(
            persona=alice,
            result=draw,
            human_turn=Turn.SENTE,
            game_mode=GameMode.COACHING,
        )
        is PersonaExpression.FRUSTRATED
    )
    assert (
        infer_expression_from_context(
            persona=kanade,
            result=draw,
            human_turn=Turn.SENTE,
            game_mode=GameMode.COACHING,
        )
        is PersonaExpression.NORMAL
    )
    # 対局開始時は警告・チャンスフラグに関わらず normal
    assert (
        infer_expression_from_context(
            persona=alice,
            move_number=0,
            game_mode=GameMode.COACHING,
            coaching_has_pending_blunder=True,
            coaching_has_chance=True,
        )
        is PersonaExpression.NORMAL
    )
    # 未終局時: ちょっと待った！保留=surprised（チャンスより優先）, チャンス到来=smug
    assert (
        infer_expression_from_context(
            persona=alice,
            move_number=10,
            game_mode=GameMode.COACHING,
            coaching_has_pending_blunder=True,
            coaching_has_chance=True,
        )
        is PersonaExpression.SURPRISED
    )
    assert (
        infer_expression_from_context(
            persona=alice,
            move_number=10,
            game_mode=GameMode.COACHING,
            coaching_has_chance=True,
        )
        is PersonaExpression.SMUG
    )
    # 明示指定はコーチング終局ルールより最優先
    assert (
        infer_expression_from_context(
            explicit_expression="surprised",
            persona=kanade,
            result=human_win,
            human_turn=Turn.SENTE,
            game_mode=GameMode.COACHING,
        )
        is PersonaExpression.SURPRISED
    )


def test_application_service_expression_integration_and_fallbacks() -> None:
    """GameApplicationService の send_chat / apply_move / resign での案 C 表情決定を検証."""
    from shogi_mcp.application import GameApplicationService
    from shogi_mcp.domain import Participant, PersonaExpression, Turn

    alice = get_preset_persona(PERSONA_ID_ALICE)
    svc = GameApplicationService(initial_human_turn=Turn.SENTE, initial_persona=alice)

    # 1. 対局開始時の AI チャット（未指定・不正値）は normal、明示指定は優先
    opening_msg = svc.send_chat(Participant.AGENT, "さあ、始めますわよ。")
    assert opening_msg.expression is PersonaExpression.NORMAL
    invalid_msg = svc.send_chat(Participant.AGENT, "準備はよろしくて？", expression="invalid")
    assert invalid_msg.expression is PersonaExpression.NORMAL
    explicit_msg = svc.send_chat(Participant.AGENT, "ふふっ。", expression="smug")
    assert explicit_msg.expression is PersonaExpression.SMUG

    # 人間チャットは expression=None
    human_msg = svc.send_chat(Participant.HUMAN, "よろしくお願いします！")
    assert human_msg.expression is None

    # 2. 角交換（大駒取り＋成り）の直後：AI 着手コメント未指定なら surprised へフォールバック
    svc.apply_move(Participant.HUMAN, "7g7f")
    svc.apply_move(Participant.AGENT, "3c3d", comment="角道を開けますわ。")
    assert svc.get_chat_messages()[-1].expression is PersonaExpression.NORMAL

    # 人間が 8h2b+（角取り＋成り）を実行
    svc.apply_move(Participant.HUMAN, "8h2b+")
    snap = svc.apply_move(Participant.AGENT, "3a2b", comment="……っ、やりますわね。")
    assert snap.chat_messages[-1].expression is PersonaExpression.SURPRISED

    # AI 着手後は直前人間手のイベントがクリアされ、通常チャットは normal に戻る
    after_msg = svc.send_chat(Participant.AGENT, "落ち着いて指しますわ。")
    assert after_msg.expression is PersonaExpression.NORMAL

    # 3. AI 投了時のコメント未指定は frustrated、明示指定時は優先
    resign_snap = svc.resign(Participant.AGENT, comment="くっ……参りましたわ。")
    assert resign_snap.chat_messages[-1].expression is PersonaExpression.FRUSTRATED

    # 4. 新規対局開始で直前人間手フラグがリセットされ対局開始は normal へ戻る
    svc.start_new_game(human_turn=Turn.SENTE, force=True)
    restarted_msg = svc.send_chat(Participant.AGENT, "もう一局ですわね。")
    assert restarted_msg.expression is PersonaExpression.NORMAL
