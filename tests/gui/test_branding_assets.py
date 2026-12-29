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
    clear_branding_caches,
)


def test_branding_ico_contains_all_required_windows_sizes() -> None:
    """`Shogi_MCP.ico` が 16〜256px の 7 サイズを格納した有効な PNG 格納 ICO であること."""
    ico_path = resolve_branding_assets_dir() / APP_ICON_ICO_FILENAME
    raw = ico_path.read_bytes()
    assert len(raw) > 6
    reserved, icon_type, count = struct.unpack_from("<HHH", raw, 0)
    assert reserved == 0
    assert icon_type == 1
    sizes: set[int] = set()
    for i in range(count):
        width, height, _colors, _res, _planes, _bpp, byte_size, offset = struct.unpack_from(
            "<BBBBHHII", raw, 6 + i * 16
        )
        assert width == height
        expected = 256 if width == 0 else width
        sizes.add(expected)
        payload = raw[offset : offset + byte_size]
        assert payload[:8] == b"\x89PNG\r\n\x1a\n"
        ihdr_w, ihdr_h = struct.unpack_from(">II", payload, 16)
        assert (ihdr_w, ihdr_h) == (expected, expected)
    assert {16, 24, 32, 48, 64, 128, 256}.issubset(sizes)


def test_branding_images_dimensions_and_frozen_path_resolution(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """各種ブランド画像が想定解像度・形式であり、凍結時 `_MEIPASS` 解決が動作すること."""
    branding_dir = resolve_branding_assets_dir()
    assert (branding_dir / APP_ICON_SVG_FILENAME).is_file()

    master = QImage(str(branding_dir / APP_ICON_PNG_FILENAME))
    assert not master.isNull()
    assert master.width() == 512 and master.height() == 512

    logo = QImage(str(branding_dir / BRAND_LOGO_PNG_FILENAME))
    assert not logo.isNull()
    assert logo.width() >= 360 and logo.height() >= 88

    for fname, expected_dims in (
        ("installer_wizard.bmp", (164, 314)),
        ("installer_wizard_small.bmp", (55, 58)),
    ):
        bmp_path = branding_dir / fname
        bmp_bytes = bmp_path.read_bytes()
        assert bmp_bytes[:2] == b"BM"
        bmp_w, bmp_h, _planes, bpp, compression = struct.unpack_from("<iiHHI", bmp_bytes, 18)
        assert (bmp_w, abs(bmp_h)) == expected_dims
        assert bpp == 24
        assert compression == 0  # BI_RGB (非圧縮)
        img = QImage(str(bmp_path))
        assert not img.isNull()
        assert (img.width(), img.height()) == expected_dims

    frozen_branding = tmp_path / "shogi_mcp" / "assets" / "branding"
    frozen_branding.mkdir(parents=True)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert resolve_branding_assets_dir() == frozen_branding


def test_branding_loaders_cache_isolated_by_assets_dir_and_missing_fallback(
    qtbot: QtBot,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """キャッシュが解決先ディレクトリ単位で分離され、欠損時は空画像で安全に返ること."""
    _ = qtbot
    clear_branding_caches()
    assert not load_app_icon().isNull()
    assert not load_app_icon_pixmap(24, dpr=2.0).isNull()
    assert not load_brand_logo_pixmap(54, dpr=2.0).isNull()

    # 空の凍結アセットディレクトリへ切り替えても旧キャッシュが混入しないこと
    empty_frozen = tmp_path / "shogi_mcp" / "assets" / "branding"
    empty_frozen.mkdir(parents=True)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert load_app_icon().isNull()
    assert load_app_icon_pixmap(24, dpr=2.0).isNull()
    assert load_brand_logo_pixmap(54, dpr=2.0).isNull()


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
    assert home_icon_lbl.accessibleName() == ""

    hero_lbl = window.home_view.hero_title_label
    assert hero_lbl.text() == ""
    assert not hero_lbl.pixmap().isNull()
    assert hero_lbl.accessibleName() == "Shogi_MCP"

    game_icon_lbl = window.game_app_icon_label
    assert game_icon_lbl.text() == ""
    assert not game_icon_lbl.pixmap().isNull()
    assert game_icon_lbl.accessibleName() == ""
