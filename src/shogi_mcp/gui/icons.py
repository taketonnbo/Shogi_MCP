"""UI 単色 SVG アイコンおよびエンブレムの共通ローダー・キャッシュ (Issue 269)."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QAbstractButton

from shogi_mcp.gui.theme import THEME_TOKENS

_pixmap_cache: dict[tuple[str, str, str, int, float], QPixmap] = {}
_icon_cache: dict[tuple[str, str, str, str, str, int, float], QIcon] = {}
_emblem_cache: dict[tuple[str, str, str, str, str, int, float], QPixmap] = {}
_svg_text_cache: dict[str, str] = {}


def resolve_icons_assets_dir() -> Path:
    """同梱 SVG アイコンディレクトリを開発起動・PyInstaller 凍結実行の双方で解決する."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        frozen_dir = Path(str(meipass)) / "shogi_mcp" / "assets" / "icons"
        if frozen_dir.is_dir():
            return frozen_dir
    return Path(__file__).resolve().parents[1] / "assets" / "icons"


def clear_icon_caches() -> None:
    """SVG テキストおよび描画済み `QPixmap` / `QIcon` キャッシュを破棄する."""
    _pixmap_cache.clear()
    _icon_cache.clear()
    _emblem_cache.clear()
    _svg_text_cache.clear()


def _read_svg_text(svg_path: Path) -> str | None:
    key = str(svg_path)
    cached = _svg_text_cache.get(key)
    if cached is not None:
        return cached
    if not svg_path.is_file():
        return None
    text = svg_path.read_text(encoding="utf-8")
    _svg_text_cache[key] = text
    return text


def render_svg_bytes_pixmap(
    svg_text: str,
    width: int,
    height: int,
    *,
    dpr: float = 2.0,
) -> QPixmap:
    """SVG 文字列を指定論理解像度・DPR の透過 `QPixmap` へ鮮明に描画する."""
    safe_w = max(1, int(width))
    safe_h = max(1, int(height))
    safe_dpr = max(1.0, float(dpr))
    renderer = QSvgRenderer(QByteArray(svg_text.encode("utf-8")))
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


def load_svg_icon_pixmap(
    icon_name: str,
    *,
    color_token: str = "text-primary",
    size_px: int = 16,
    dpr: float = 2.0,
) -> QPixmap:
    """単色 SVG アイコンを `THEME_TOKENS` の色で動的着色した `QPixmap` を返す."""
    assets_dir = resolve_icons_assets_dir()
    safe_size = max(8, int(size_px))
    safe_dpr = round(max(1.0, float(dpr)), 2)
    hex_color = THEME_TOKENS[color_token]
    cache_key = (str(assets_dir), icon_name, hex_color, safe_size, safe_dpr)
    cached = _pixmap_cache.get(cache_key)
    if cached is not None and not cached.isNull():
        return cached

    svg_text = _read_svg_text(assets_dir / f"{icon_name}.svg")
    if svg_text is None:
        return QPixmap()
    colored_svg = svg_text.replace("currentColor", hex_color)
    pixmap = render_svg_bytes_pixmap(colored_svg, safe_size, safe_size, dpr=safe_dpr)
    if not pixmap.isNull():
        _pixmap_cache[cache_key] = pixmap
    return pixmap


def load_svg_icon(
    icon_name: str,
    *,
    color_token: str = "text-primary",
    disabled_token: str = "text-disabled",
    active_token: str | None = None,
    selected_token: str | None = None,
    size_px: int = 16,
    dpr: float = 2.0,
) -> QIcon:
    """状態別トークン色（通常／無効／アクティブ／選択）を持つ `QIcon` を返す."""
    assets_dir = resolve_icons_assets_dir()
    safe_size = max(8, int(size_px))
    safe_dpr = round(max(1.0, float(dpr)), 2)
    eff_active = active_token or color_token
    eff_selected = selected_token or eff_active
    cache_key = (
        str(assets_dir),
        icon_name,
        color_token,
        disabled_token,
        f"{eff_active}:{eff_selected}",
        safe_size,
        safe_dpr,
    )
    cached = _icon_cache.get(cache_key)
    if cached is not None and not cached.isNull():
        return cached

    normal_pm = load_svg_icon_pixmap(
        icon_name, color_token=color_token, size_px=safe_size, dpr=safe_dpr
    )
    if normal_pm.isNull():
        return QIcon()

    icon = QIcon()
    icon.addPixmap(normal_pm, QIcon.Mode.Normal, QIcon.State.Off)
    disabled_pm = load_svg_icon_pixmap(
        icon_name, color_token=disabled_token, size_px=safe_size, dpr=safe_dpr
    )
    if not disabled_pm.isNull():
        icon.addPixmap(disabled_pm, QIcon.Mode.Disabled, QIcon.State.Off)
    active_pm = load_svg_icon_pixmap(
        icon_name, color_token=eff_active, size_px=safe_size, dpr=safe_dpr
    )
    if not active_pm.isNull():
        icon.addPixmap(active_pm, QIcon.Mode.Active, QIcon.State.Off)
    selected_pm = load_svg_icon_pixmap(
        icon_name, color_token=eff_selected, size_px=safe_size, dpr=safe_dpr
    )
    if not selected_pm.isNull():
        icon.addPixmap(selected_pm, QIcon.Mode.Selected, QIcon.State.Off)
        icon.addPixmap(selected_pm, QIcon.Mode.Normal, QIcon.State.On)

    _icon_cache[cache_key] = icon
    return icon


def apply_button_icon(
    button: QAbstractButton,
    icon_name: str,
    *,
    color_token: str = "text-primary",
    disabled_token: str = "text-disabled",
    active_token: str | None = None,
    size_px: int = 16,
) -> None:
    """ボタンへ単色 SVG アイコンとサイズを一括適用する."""
    icon = load_svg_icon(
        icon_name,
        color_token=color_token,
        disabled_token=disabled_token,
        active_token=active_token,
        size_px=size_px,
    )
    if not icon.isNull():
        button.setIcon(icon)
        button.setIconSize(QSize(size_px, size_px))


def load_emblem_pixmap(
    emblem_name: str,
    *,
    primary_token: str,
    accent_token: str,
    bg_token: str,
    size_px: int = 64,
    dpr: float = 2.0,
) -> QPixmap:
    """標準 AI／カスタム等の多色和モダンエンブレム SVG を `THEME_TOKENS` 色で描画する."""
    assets_dir = resolve_icons_assets_dir()
    safe_size = max(12, int(size_px))
    safe_dpr = round(max(1.0, float(dpr)), 2)
    primary_hex = THEME_TOKENS[primary_token]
    accent_hex = THEME_TOKENS[accent_token]
    bg_hex = THEME_TOKENS[bg_token]
    cache_key = (str(assets_dir), emblem_name, primary_hex, accent_hex, bg_hex, safe_size, safe_dpr)
    cached = _emblem_cache.get(cache_key)
    if cached is not None and not cached.isNull():
        return cached

    svg_text = _read_svg_text(assets_dir / f"{emblem_name}.svg")
    if svg_text is None:
        return QPixmap()
    colored = (
        svg_text.replace("{{PRIMARY}}", primary_hex)
        .replace("{{ACCENT}}", accent_hex)
        .replace("{{BG}}", bg_hex)
    )
    pixmap = render_svg_bytes_pixmap(colored, safe_size, safe_size, dpr=safe_dpr)
    if not pixmap.isNull():
        _emblem_cache[cache_key] = pixmap
    return pixmap
