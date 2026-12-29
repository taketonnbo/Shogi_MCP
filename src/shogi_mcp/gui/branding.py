"""Shogi_MCP ブランドアセット（アプリアイコン・ロゴ）の共通ローダー (Issue 268)."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

APP_ICON_ICO_FILENAME = "Shogi_MCP.ico"
APP_ICON_SVG_FILENAME = "app_icon.svg"
APP_ICON_PNG_FILENAME = "app_icon.png"
BRAND_LOGO_PNG_FILENAME = "brand_logo.png"

_ICON_RASTER_SIZES: tuple[int, ...] = (16, 24, 32, 48, 64, 128, 256)

_app_icon_cache: dict[str, QIcon] = {}
_app_icon_pixmap_cache: dict[tuple[str, int, float], QPixmap] = {}
_brand_logo_pixmap_cache: dict[tuple[str, int, float], QPixmap] = {}


def clear_branding_caches() -> None:
    """ブランドアセットのメモリキャッシュを破棄する（テスト・再解決用）."""
    _app_icon_cache.clear()
    _app_icon_pixmap_cache.clear()
    _brand_logo_pixmap_cache.clear()


def resolve_branding_assets_dir() -> Path:
    """同梱ブランドアセットディレクトリを開発起動・PyInstaller 凍結実行の双方で解決する."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        frozen_dir = Path(str(meipass)) / "shogi_mcp" / "assets" / "branding"
        if frozen_dir.is_dir():
            return frozen_dir
    return Path(__file__).resolve().parents[1] / "assets" / "branding"


def resolve_branding_asset_path(filename: str) -> Path:
    """指定されたブランドアセットファイルの解決済みパスを返す."""
    return resolve_branding_assets_dir() / filename


def _render_svg_pixmap(svg_path: Path, width: int, height: int, *, dpr: float = 1.0) -> QPixmap:
    """SVG ファイルを指定論理解像度・DPR の透過 `QPixmap` へ鮮明に描画する."""
    safe_w = max(1, int(width))
    safe_h = max(1, int(height))
    safe_dpr = max(1.0, float(dpr))
    renderer = QSvgRenderer(str(svg_path))
    if not renderer.isValid():
        return QPixmap()
    pixmap = QPixmap(int(round(safe_w * safe_dpr)), int(round(safe_h * safe_dpr)))
    pixmap.setDevicePixelRatio(safe_dpr)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    renderer.render(painter, QRectF(0.0, 0.0, float(safe_w), float(safe_h)))
    painter.end()
    return pixmap


def load_app_icon() -> QIcon:
    """ウィンドウ／タスクバー向けマルチサイズ `QIcon` を返す（SVG 優先・ICO/PNG フォールバック）."""
    assets_dir = resolve_branding_assets_dir()
    dir_key = str(assets_dir)
    cached = _app_icon_cache.get(dir_key)
    if cached is not None and not cached.isNull():
        return cached

    icon = QIcon()
    svg_path = assets_dir / APP_ICON_SVG_FILENAME
    if svg_path.is_file():
        for size in _ICON_RASTER_SIZES:
            pm = _render_svg_pixmap(svg_path, size, size, dpr=1.0)
            if not pm.isNull():
                icon.addPixmap(pm)

    if icon.isNull():
        ico_path = assets_dir / APP_ICON_ICO_FILENAME
        if ico_path.is_file():
            icon = QIcon(str(ico_path))

    if icon.isNull():
        png_path = assets_dir / APP_ICON_PNG_FILENAME
        if png_path.is_file():
            icon = QIcon(str(png_path))

    if not icon.isNull():
        _app_icon_cache[dir_key] = icon
    return icon


def load_app_icon_pixmap(size_px: int = 24, *, dpr: float = 2.0) -> QPixmap:
    """ヘッダー左上など UI 内表示向けの高 DPI アプリアイコン `QPixmap` を返す.

    既定 `dpr=2.0` とし、125%〜200% 環境で縮小アンチエイリアスによる鮮明性を確保する。
    """
    assets_dir = resolve_branding_assets_dir()
    safe_size = max(12, int(size_px))
    safe_dpr = round(max(1.0, float(dpr)), 2)
    cache_key = (str(assets_dir), safe_size, safe_dpr)
    cached = _app_icon_pixmap_cache.get(cache_key)
    if cached is not None and not cached.isNull():
        return cached

    pm = QPixmap()
    svg_path = assets_dir / APP_ICON_SVG_FILENAME
    if svg_path.is_file():
        pm = _render_svg_pixmap(svg_path, safe_size, safe_size, dpr=safe_dpr)

    if pm.isNull():
        png_path = assets_dir / APP_ICON_PNG_FILENAME
        if png_path.is_file():
            raw = QPixmap(str(png_path))
            if not raw.isNull():
                target_px = int(round(safe_size * safe_dpr))
                pm = raw.scaled(
                    QSize(target_px, target_px),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                pm.setDevicePixelRatio(safe_dpr)

    if not pm.isNull():
        _app_icon_pixmap_cache[cache_key] = pm
    return pm


def load_brand_logo_pixmap(target_height: int = 44, *, dpr: float = 2.0) -> QPixmap:
    """ホーム画面タイトル向けの高 DPI 横組みブランドロゴ `QPixmap` を返す.

    既定 `dpr=2.0` とし、125%〜200% 環境で縮小アンチエイリアスによる鮮明性を確保する。
    """
    assets_dir = resolve_branding_assets_dir()
    safe_h = max(20, int(target_height))
    safe_dpr = round(max(1.0, float(dpr)), 2)
    cache_key = (str(assets_dir), safe_h, safe_dpr)
    cached = _brand_logo_pixmap_cache.get(cache_key)
    if cached is not None and not cached.isNull():
        return cached

    pm = QPixmap()
    png_path = assets_dir / BRAND_LOGO_PNG_FILENAME
    if png_path.is_file():
        raw = QPixmap(str(png_path))
        if not raw.isNull():
            target_px_h = int(round(safe_h * safe_dpr))
            pm = raw.scaledToHeight(
                target_px_h,
                Qt.TransformationMode.SmoothTransformation,
            )
            pm.setDevicePixelRatio(safe_dpr)

    if not pm.isNull():
        _brand_logo_pixmap_cache[cache_key] = pm
    return pm
