"""ブランドアセット（アプリアイコン・ロゴ・インストーラー画像）の GUI 組み込みテスト (#268)."""

from __future__ import annotations

import struct
import sys
from pathlib import Path

import pytest
from PySide6.QtGui import QImage
from pytestqt.qtbot import QtBot

from shogi_mcp.application import GameApplicationService
from shogi_mcp.gui import (
    ShogiMainWindow,
    load_app_icon,
    load_app_icon_pixmap,
    load_brand_logo_pixmap,
    resolve_branding_assets_dir,
)
from shogi_mcp.gui.branding import (
    APP_ICON_ICO_FILENAME,
    APP_ICON_PNG_FILENAME,
    APP_ICON_SVG_FILENAME,
    BRAND_LOGO_PNG_FILENAME,
)


def test_branding_ico_contains_all_required_windows_sizes() -> None:
    """`Shogi_MCP.ico` が 16〜256px の 7 サイズを格納した有効な ICO であること."""
    ico_path = resolve_branding_assets_dir() / APP_ICON_ICO_FILENAME
    raw = ico_path.read_bytes()
    assert len(raw) > 6
    reserved, icon_type, count = struct.unpack_from("<HHH", raw, 0)
    assert reserved == 0
    assert icon_type == 1
    sizes: set[int] = set()
    for i in range(count):
        width, height = struct.unpack_from("<BB", raw, 6 + i * 16)
        assert width == height
        sizes.add(256 if width == 0 else width)
    assert {16, 24, 32, 48, 64, 128, 256}.issubset(sizes)


def test_branding_images_dimensions_and_frozen_path_resolution(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """各種ブランド画像が想定解像度であり、凍結実行時 `_MEIPASS` 解決が動作すること."""
    branding_dir = resolve_branding_assets_dir()
    assert (branding_dir / APP_ICON_SVG_FILENAME).is_file()

    master = QImage(str(branding_dir / APP_ICON_PNG_FILENAME))
    assert not master.isNull()
    assert master.width() == 512 and master.height() == 512

    logo = QImage(str(branding_dir / BRAND_LOGO_PNG_FILENAME))
    assert not logo.isNull()
    assert logo.width() >= 360 and logo.height() >= 88

    wizard = QImage(str(branding_dir / "installer_wizard.bmp"))
    assert not wizard.isNull()
    assert (wizard.width(), wizard.height()) == (164, 314)

    wizard_small = QImage(str(branding_dir / "installer_wizard_small.bmp"))
    assert not wizard_small.isNull()
    assert (wizard_small.width(), wizard_small.height()) == (55, 58)

    frozen_branding = tmp_path / "shogi_mcp" / "assets" / "branding"
    frozen_branding.mkdir(parents=True)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert resolve_branding_assets_dir() == frozen_branding


def test_branding_loaders_and_high_dpi_pixmaps(qtbot: QtBot) -> None:
    """アプリアイコン・ロゴローダーが高 DPI 指定で非空の画像を返すこと."""
    _ = qtbot
    icon = load_app_icon()
    assert not icon.isNull()
    assert len(icon.availableSizes()) >= 5

    for dpr in (1.25, 1.5, 2.0):
        pm = load_app_icon_pixmap(24, dpr=dpr)
        assert not pm.isNull()
        assert pm.devicePixelRatio() == round(dpr, 2)
        logo_pm = load_brand_logo_pixmap(54, dpr=dpr)
        assert not logo_pm.isNull()
        assert logo_pm.devicePixelRatio() == round(dpr, 2)


def test_main_window_and_home_view_display_branding_assets(qtbot: QtBot) -> None:
    """ホーム画面・対局画面ヘッダーが文字 `☗` ではなく統一アイコンとロゴを表示すること."""
    service = GameApplicationService()
    window = ShogiMainWindow(service)
    qtbot.addWidget(window)

    assert not window.windowIcon().isNull()

    home_icon_lbl = window.home_view.app_icon_label
    assert home_icon_lbl.text() == ""
    assert not home_icon_lbl.pixmap().isNull()
    assert home_icon_lbl.accessibleName() == "Shogi_MCP"

    hero_lbl = window.home_view.hero_title_label
    assert hero_lbl.text() == ""
    assert not hero_lbl.pixmap().isNull()
    assert hero_lbl.accessibleName() == "Shogi_MCP"

    game_icon_lbl = window.game_app_icon_label
    assert game_icon_lbl.text() == ""
    assert not game_icon_lbl.pixmap().isNull()
    assert game_icon_lbl.accessibleName() == "Shogi_MCP"
