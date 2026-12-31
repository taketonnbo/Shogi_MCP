"""単色 SVG アイコンローダー・非キャラ丸アバター・文字フォーマット統一の GUI テスト (Issue 269)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from PySide6.QtCore import QSize
from pytestqt.qtbot import QtBot

from shogi_mcp.application import (
    PERSONA_ID_CUSTOM,
    AgentPersona,
    GameApplicationService,
    get_default_persona,
)
from shogi_mcp.gui import (
    PersonaAssetLoader,
    ShogiMainWindow,
    clear_icon_caches,
    load_emblem_pixmap,
    load_svg_icon,
    load_svg_icon_pixmap,
    resolve_icons_assets_dir,
)

REQUIRED_UI_ICONS: tuple[str, ...] = (
    "history",
    "volume_on",
    "volume_off",
    "match_normal",
    "coaching",
    "hint",
    "clipboard",
    "import_kif",
    "export_kif",
    "warning",
    "sparkle",
    "home",
    "pin",
    "settings_note",
    "undo",
    "play",
    "pause",
    "flip",
    "check",
    "close",
    "arrow_left",
    "arrow_right",
    "send",
)


def test_all_ui_svg_icons_render_with_theme_tokens(qtbot: QtBot) -> None:
    """全 23 種の単色 SVG アイコンが `THEME_TOKENS` 色で高 DPI 描画できること."""
    _ = qtbot
    clear_icon_caches()
    for name in REQUIRED_UI_ICONS:
        pm = load_svg_icon_pixmap(name, color_token="accent-primary", size_px=16, dpr=2.0)
        assert not pm.isNull(), f"{name}.svg の描画に失敗しました"
        assert pm.devicePixelRatio() == 2.0
        icon = load_svg_icon(
            name,
            color_token="text-primary",
            disabled_token="text-disabled",
            size_px=16,
        )
        assert not icon.isNull(), f"{name}.svg の QIcon 生成に失敗しました"


def test_icons_loader_frozen_path_and_cache_isolation(
    qtbot: QtBot,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """凍結実行時 `_MEIPASS` 解決とディレクトリ別キャッシュ分離が動作すること."""
    _ = qtbot
    clear_icon_caches()
    assert not load_svg_icon_pixmap("history", color_token="text-primary").isNull()

    empty_frozen = tmp_path / "shogi_mcp" / "assets" / "icons"
    empty_frozen.mkdir(parents=True)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert resolve_icons_assets_dir() == empty_frozen
    assert load_svg_icon_pixmap("history", color_token="text-primary").isNull()
    assert load_emblem_pixmap(
        "emblem_default_ai",
        primary_token="accent-primary",
        accent_token="cutin-gold",
        bg_token="accent-primary-soft",
        size_px=64,
    ).isNull()


def test_default_ai_and_custom_avatars_use_emblem_svgs(qtbot: QtBot) -> None:
    """「標準 AI」「カスタム」丸アバターと立ち絵プレースホルダーが非空画像で描画されること."""
    _ = qtbot
    clear_icon_caches()
    loader = PersonaAssetLoader()
    custom_persona = AgentPersona(
        persona_id=PERSONA_ID_CUSTOM,
        display_name="カスタム",
        subtitle="カスタムキャラクター",
        profile_text="",
        instruction_prompt="",
        is_custom=True,
    )
    for persona in (get_default_persona(), custom_persona):
        avatar_pm = loader.load_avatar_pixmap(persona, 56, dpr=2.0)
        assert not avatar_pm.isNull()
        standing_pm = loader.load_standing_pixmap(persona, QSize(120, 160), dpr=2.0)
        assert not standing_pm.isNull()

    assert not load_emblem_pixmap(
        "emblem_default_ai",
        primary_token="accent-primary",
        accent_token="cutin-gold",
        bg_token="accent-primary-soft",
        size_px=64,
    ).isNull()
    assert not load_emblem_pixmap(
        "emblem_custom",
        primary_token="accent-primary",
        accent_token="board-frame-accent",
        bg_token="persona-placeholder-bg",
        size_px=64,
    ).isNull()


def test_main_window_buttons_use_svg_icons_without_color_emojis(qtbot: QtBot) -> None:
    """ホーム・対局・履歴・振り返り主要ボタンから絵文字が除去され SVG アイコンを持つこと."""
    service = GameApplicationService()
    window = ShogiMainWindow(service)
    qtbot.addWidget(window)

    icon_buttons = [
        window.home_view.history_button,
        window.home_view.audio_mute_button,
        window.home_view.review_latest_button,
        window.home_view.quick_start_button,
        window.home_view.open_history_link_button,
        window.home_view.back_to_mode_button,
        window.home_view.back_to_persona_button,
        window.back_to_home_button,
        window.game_audio_mute_button,
        window.history_view.back_button,
        window.history_view.import_kif_button,
        window.history_view.reset_filter_button,
        window.coaching_action_bar.hint_button,
        window.coaching_action_bar.undo_button,
        window.coaching_action_bar.proxy_move_button,
        window.review_view.export_kif_button,
        window.review_view.summary_button,
    ]
    forbidden = ("📜", "🔊", "🔇", "⚔", "🎓", "💡", "📋", "📥", "📤", "⚠", "✨", "🏠", "📌", "⚙")
    for btn in icon_buttons:
        assert not btn.icon().isNull(), f"SVG アイコン未設定: {btn.text()!r}"
        for ch in forbidden:
            assert ch not in btn.text(), f"絵文字が残存しています: {btn.text()!r}"
