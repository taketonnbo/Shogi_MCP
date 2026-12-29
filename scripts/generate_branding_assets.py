"""Shogi_MCP ブランドアセット生成スクリプト (CN-APP-001, CN-APP-004, CN-APP-005, #268).

採用案（新案 A: 駒 × 吹き出し `•••` / 深緑 × 黄楊 2 色構成）をもとに、
PySide6（Qt 6）の `QSvgRenderer` / `QPainter` と Python 標準ライブラリだけで
以下の静的ブランドアセット一式を決定論的に生成する（外部画像依存・GPL 依存ゼロ）:

- `src/shogi_mcp/assets/branding/app_icon.svg`
- `src/shogi_mcp/assets/branding/app_icon.png` (512x512)
- `src/shogi_mcp/assets/branding/Shogi_MCP.ico` (16/24/32/48/64/128/256 px, PNG 格納)
- `src/shogi_mcp/assets/branding/brand_logo.svg`
- `src/shogi_mcp/assets/branding/brand_logo.png` (高 DPI 2x)
- `src/shogi_mcp/assets/branding/installer_wizard.bmp` (WizardImageFile: 164x314)
- `src/shogi_mcp/assets/branding/installer_wizard_small.bmp` (WizardSmallImageFile: 55x58)
"""

from __future__ import annotations

import math
import os
import struct
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QImage,
    QImageWriter,
    QLinearGradient,
    QPainter,
    QPen,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication

PROJECT_ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = PROJECT_ROOT / "src" / "shogi_mcp" / "assets" / "branding"
ICO_SIZES: tuple[int, ...] = (16, 24, 32, 48, 64, 128, 256)

# 新案 A: 駒 × 吹き出し (•••) — 小サイズ (16px/24px) 視認性ファーストの 2 色構成
APP_ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128">
  <rect x="6" y="6" width="116" height="116" rx="26" fill="#2E7D5B"/>
  <path d="M64 20 L92 34 Q96 36 96.5 41 L102 90 Q102.5 96 96 96
           L83 96 L79 110 L65 96 L32 96 Q25.5 96 26 90 L31.5 41 Q32 36 36 34 Z"
        fill="#F6E6BC"/>
  <circle cx="48" cy="64" r="6.5" fill="#2E7D5B"/>
  <circle cx="64" cy="64" r="6.5" fill="#2E7D5B"/>
  <circle cx="80" cy="64" r="6.5" fill="#2E7D5B"/>
</svg>
"""

BRAND_LOGO_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 360 88">
  <g transform="translate(8,8) scale(0.5625)">
    <rect x="6" y="6" width="116" height="116" rx="26" fill="#2E7D5B"/>
    <path d="M64 20 L92 34 Q96 36 96.5 41 L102 90 Q102.5 96 96 96
             L83 96 L79 110 L65 96 L32 96 Q25.5 96 26 90 L31.5 41 Q32 36 36 34 Z"
          fill="#F6E6BC"/>
    <circle cx="48" cy="64" r="6.5" fill="#2E7D5B"/>
    <circle cx="64" cy="64" r="6.5" fill="#2E7D5B"/>
    <circle cx="80" cy="64" r="6.5" fill="#2E7D5B"/>
  </g>
  <text x="96" y="51" font-family="Yu Gothic UI, Meiryo, Segoe UI, sans-serif"
        font-size="38" font-weight="700" fill="#262A30" letter-spacing="0.5">Shogi_MCP</text>
  <text x="98" y="72" font-family="Yu Gothic UI, Meiryo, Segoe UI, sans-serif"
        font-size="13" font-weight="600" fill="#5E6269" letter-spacing="1.6">AI 対話将棋</text>
</svg>
"""

# 駒×吹き出し単体シルエット（インストーラーバナー用）
PIECE_EMBLEM_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128">
  <path d="M64 16 L95 32 Q100 34.5 100.5 40 L107 95 Q107.5 102 100 102
           L85 102 L80 118 L64 102 L28 102 Q20.5 102 21 95 L27.5 40 Q28 34.5 33 32 Z"
        fill="#F6E6BC" stroke="#D4AF5A" stroke-width="3.5" stroke-linejoin="round"/>
  <circle cx="46" cy="66" r="7" fill="#1F563E"/>
  <circle cx="64" cy="66" r="7" fill="#1F563E"/>
  <circle cx="82" cy="66" r="7" fill="#1F563E"/>
</svg>
"""


def _render_svg_to_image(svg_text: str, width: int, height: int) -> QImage:
    """SVG 文字列を透過 RGBA `QImage` へアンチエイリアス描画する."""
    img = QImage(width, height, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    renderer = QSvgRenderer(QByteArray(svg_text.encode("utf-8")))
    if not renderer.isValid():
        raise ValueError("SVG データのパースに失敗しました")
    painter = QPainter(img)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    renderer.render(painter, QRectF(0.0, 0.0, float(width), float(height)))
    painter.end()
    return img


def _image_to_png_bytes(image: QImage) -> bytes:
    """`QImage` を PNG バイト列へ変換する."""
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    try:
        writer = QImageWriter(buf, QByteArray(b"PNG"))
        if not writer.write(image):
            raise RuntimeError(f"PNG エンコードに失敗しました: {writer.errorString()}")
        return bytes(buf.data().data())
    finally:
        buf.close()


def _save_image(image: QImage, path: Path, fmt: bytes) -> None:
    """`QImageWriter` を使って型安全かつ確実に画像を保存する."""
    writer = QImageWriter(str(path), QByteArray(fmt))
    if not writer.write(image):
        raise RuntimeError(f"保存に失敗しました ({path}): {writer.errorString()}")


def _write_ico(images_by_size: list[tuple[int, bytes]], out_path: Path) -> None:
    """PNG 格納型の Windows マルチサイズ `.ico` ファイルを書き出す."""
    count = len(images_by_size)
    header = struct.pack("<HHH", 0, 1, count)
    offset = 6 + 16 * count
    entries: list[bytes] = []
    payloads: list[bytes] = []

    for size, png_bytes in images_by_size:
        dim = 0 if size >= 256 else size
        entry = struct.pack(
            "<BBBBHHII",
            dim,
            dim,
            0,  # color count
            0,  # reserved
            1,  # planes
            32,  # bit count
            len(png_bytes),
            offset,
        )
        entries.append(entry)
        payloads.append(png_bytes)
        offset += len(png_bytes)

    out_path.write_bytes(header + b"".join(entries) + b"".join(payloads))


def _load_jp_font_family() -> str:
    """オフスクリーン描画でも日本語が豆腐にならないよう Windows システムフォントを読み込む."""
    for font_path in (r"C:\Windows\Fonts\YuGothB.ttc", r"C:\Windows\Fonts\YuGothM.ttc"):
        if Path(font_path).is_file():
            font_id = QFontDatabase.addApplicationFont(font_path)
            families = QFontDatabase.applicationFontFamilies(font_id)
            if families:
                return families[0]
    return "Yu Gothic UI"


def _render_brand_logo_png(jp_family: str, scale: int = 2) -> QImage:
    """ホーム画面向け横組みブランドロゴをシステムフォントで鮮明に描画する."""
    w, h = 360 * scale, 88 * scale
    img = QImage(w, h, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    icon_sz = 68 * scale
    icon_img = _render_svg_to_image(APP_ICON_SVG, icon_sz, icon_sz)
    p.drawImage(int(12 * scale), int(10 * scale), icon_img)

    title_font = QFont(jp_family)
    title_font.setPixelSize(36 * scale)
    title_font.setWeight(QFont.Weight.Bold)
    p.setFont(title_font)
    p.setPen(QColor("#262A30"))
    p.drawText(
        QRectF(96 * scale, 10 * scale, 256 * scale, 46 * scale),
        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        "Shogi_MCP",
    )

    sub_font = QFont(jp_family)
    sub_font.setPixelSize(13 * scale)
    sub_font.setWeight(QFont.Weight.DemiBold)
    sub_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.4 * scale)
    p.setFont(sub_font)
    p.setPen(QColor("#5E6269"))
    p.drawText(
        QRectF(98 * scale, 52 * scale, 250 * scale, 24 * scale),
        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        "AI 対話将棋",
    )
    p.end()
    return img


def _draw_asanoha_pattern(
    painter: QPainter,
    rect: QRectF,
    radius: float,
    color: QColor,
) -> None:
    """和モダンな麻の葉の幾何学線パターンを上部へ薄く描画する."""
    pen = QPen(color, 1.1)
    painter.setPen(pen)
    step_x = radius * math.sqrt(3.0)
    step_y = radius * 1.5
    rows = int(rect.height() / step_y) + 2
    cols = int(rect.width() / step_x) + 2

    for row in range(rows):
        cy = rect.top() + row * step_y
        fade = max(0.0, 1.0 - (cy - rect.top()) / max(1.0, rect.height()))
        if fade <= 0.05:
            continue
        row_col = QColor(color)
        row_col.setAlpha(int(color.alpha() * fade))
        painter.setPen(QPen(row_col, 1.0))
        x_offset = (step_x * 0.5) if (row % 2 == 1) else 0.0
        for col in range(-1, cols + 1):
            cx = rect.left() + col * step_x + x_offset
            center = QPointF(cx, cy)
            pts: list[QPointF] = []
            for k in range(6):
                angle = math.radians(60.0 * k - 90.0)
                pts.append(QPointF(cx + radius * math.cos(angle), cy + radius * math.sin(angle)))
            for k in range(6):
                painter.drawLine(QLineF(center, pts[k]))
                painter.drawLine(QLineF(pts[k], pts[(k + 1) % 6]))


def _render_installer_wizard_bmp(width: int = 164, height: int = 314) -> QImage:
    """Inno Setup `WizardImageFile` 用の縦長和モダンバナー (24bit RGB BMP) を生成する."""
    scale = 2
    img = QImage(width * scale, height * scale, QImage.Format.Format_RGB32)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    grad = QLinearGradient(0.0, 0.0, 0.0, float(height * scale))
    grad.setColorAt(0.0, QColor("#2E7D5B"))
    grad.setColorAt(0.55, QColor("#1F5A41"))
    grad.setColorAt(1.0, QColor("#153A2B"))
    p.fillRect(0, 0, width * scale, height * scale, grad)

    # 上部にフェードする麻の葉文様
    p.save()
    p.setClipRect(QRectF(0.0, 0.0, float(width * scale), float(height * scale) * 0.56))
    _draw_asanoha_pattern(
        p,
        QRectF(0.0, 0.0, float(width * scale), float(height * scale) * 0.56),
        radius=26.0 * scale,
        color=QColor(212, 175, 90, 95),
    )
    p.restore()

    # 下部に薄い黄金の盤格子ライン
    grid_pen = QPen(QColor(212, 175, 90, 58), 1.0 * scale)
    p.setPen(grid_pen)
    for gx in range(1, 5):
        x = (width * scale) * gx / 5.0
        p.drawLine(QLineF(x, height * scale * 0.42, x, float(height * scale)))
    for gy in range(5):
        y = height * scale * (0.48 + gy * 0.115)
        p.drawLine(QLineF(0.0, y, float(width * scale), y))

    # 下部中央に新案 A 駒エンブレム
    emblem_sz = 92 * scale
    emblem = _render_svg_to_image(PIECE_EMBLEM_SVG, emblem_sz, emblem_sz)
    ex = (width * scale - emblem_sz) / 2.0
    ey = height * scale * 0.58
    p.drawImage(int(ex), int(ey), emblem)

    # 右端に繊細な金茶アクセント線
    p.setPen(QPen(QColor(212, 175, 90, 140), 1.5 * scale))
    p.drawLine(QLineF(width * scale - 1.0, 0.0, width * scale - 1.0, float(height * scale)))
    p.end()

    return img.scaled(
        width,
        height,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    ).convertToFormat(QImage.Format.Format_RGB888)


def _render_installer_small_bmp(width: int = 55, height: int = 58) -> QImage:
    """Inno Setup `WizardSmallImageFile` 用の右上小型アイコン (24bit RGB BMP) を生成する."""
    scale = 4
    img = QImage(width * scale, height * scale, QImage.Format.Format_RGB32)
    img.fill(QColor("#FFFFFF"))
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    icon_sz = 46 * scale
    icon = _render_svg_to_image(APP_ICON_SVG, icon_sz, icon_sz)
    ix = (width * scale - icon_sz) / 2.0
    iy = (height * scale - icon_sz) / 2.0
    p.drawImage(int(ix), int(iy), icon)
    p.end()

    return img.scaled(
        width,
        height,
        Qt.AspectRatioMode.IgnoreAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    ).convertToFormat(QImage.Format.Format_RGB888)


def generate_all(output_dir: Path = OUTPUT_DIR) -> list[Path]:
    """全ブランドアセットを生成して出力ファイル一覧を返す."""
    output_dir.mkdir(parents=True, exist_ok=True)
    generated: list[Path] = []

    app_icon_svg_path = output_dir / "app_icon.svg"
    app_icon_svg_path.write_text(APP_ICON_SVG, encoding="utf-8", newline="\n")
    generated.append(app_icon_svg_path)

    brand_logo_svg_path = output_dir / "brand_logo.svg"
    brand_logo_svg_path.write_text(BRAND_LOGO_SVG, encoding="utf-8", newline="\n")
    generated.append(brand_logo_svg_path)

    # 高解像度マスター PNG (512x512)
    master_png = _render_svg_to_image(APP_ICON_SVG, 512, 512)
    master_png_path = output_dir / "app_icon.png"
    _save_image(master_png, master_png_path, b"PNG")
    generated.append(master_png_path)

    # Windows マルチサイズ .ico (16 / 24 / 32 / 48 / 64 / 128 / 256)
    ico_frames: list[tuple[int, bytes]] = []
    for sz in ICO_SIZES:
        frame_img = _render_svg_to_image(APP_ICON_SVG, sz, sz)
        ico_frames.append((sz, _image_to_png_bytes(frame_img)))
    ico_path = output_dir / "Shogi_MCP.ico"
    _write_ico(ico_frames, ico_path)
    generated.append(ico_path)

    # ホーム画面ブランドロゴ PNG (2x)
    jp_family = _load_jp_font_family()
    logo_png = _render_brand_logo_png(jp_family, scale=2)
    logo_png_path = output_dir / "brand_logo.png"
    _save_image(logo_png, logo_png_path, b"PNG")
    generated.append(logo_png_path)

    # Inno Setup ウィザード画像 (24bit BMP)
    wizard_bmp = _render_installer_wizard_bmp(164, 314)
    wizard_bmp_path = output_dir / "installer_wizard.bmp"
    _save_image(wizard_bmp, wizard_bmp_path, b"BMP")
    generated.append(wizard_bmp_path)

    wizard_small_bmp = _render_installer_small_bmp(55, 58)
    wizard_small_bmp_path = output_dir / "installer_wizard_small.bmp"
    _save_image(wizard_small_bmp, wizard_small_bmp_path, b"BMP")
    generated.append(wizard_small_bmp_path)

    return generated


def main() -> int:
    app = QApplication.instance()
    created_app = False
    if app is None:
        app = QApplication(sys.argv)
        created_app = True
    try:
        paths = generate_all()
        for path in paths:
            print(f"GENERATED: {path.relative_to(PROJECT_ROOT)} ({path.stat().st_size} bytes)")
        return 0
    finally:
        if created_app:
            del app


if __name__ == "__main__":
    raise SystemExit(main())
