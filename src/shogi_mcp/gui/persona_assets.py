"""AI キャラクターの立ち絵・丸形アイコン画像ローダーおよび描画ヘルパー (#63)."""

from __future__ import annotations

import math
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, QSize, Qt
from PySide6.QtGui import QFont, QImage, QImageWriter, QPainter, QPainterPath, QPen, QPixmap

from shogi_mcp.application import (
    PERSONA_ID_ALICE,
    PERSONA_ID_CUSTOM,
    PERSONA_ID_DEFAULT,
    PERSONA_ID_KANADE,
    PERSONA_ID_SEBASTIAN,
    AgentPersona,
    AvatarCropRect,
    resolve_persona_expression_asset_path,
    resolve_persona_result_asset_path,
)
from shogi_mcp.domain import PersonaExpression, normalize_expression
from shogi_mcp.gui.theme import token_color

# プリセット 3 キャラクター別の顔寄りクロップ比率: (cx_ratio, cy_ratio, side_ratio)
# 既存 256x256 アセット上で目・眉・口が丸枠の大部分を占める約 1.92x 相当の値を定義する。
_PRESET_AVATAR_FACE_CROPS: dict[str, tuple[float, float, float]] = {
    PERSONA_ID_ALICE: (0.40, 0.49, 0.52),
    PERSONA_ID_KANADE: (0.44, 0.49, 0.52),
    PERSONA_ID_SEBASTIAN: (0.52, 0.44, 0.52),
}


def compute_face_crop_source_rect(
    image_width: int,
    image_height: int,
    face_crop: tuple[float, float, float],
) -> QRectF:
    """顔中心比率・辺比率 `(cx_ratio, cy_ratio, side_ratio)` からクランプ済み切り抜き矩形を返す."""
    w = float(max(1, image_width))
    h = float(max(1, image_height))
    cx_ratio, cy_ratio, side_ratio = face_crop
    if (
        not (math.isfinite(cx_ratio) and math.isfinite(cy_ratio) and math.isfinite(side_ratio))
        or side_ratio <= 0.0
    ):
        return compute_crop_source_rect(image_width, image_height, AvatarCropRect())
    safe_side_ratio = min(1.0, float(side_ratio))
    zoom = 1.0 / safe_side_ratio
    clamped_crop_probe = AvatarCropRect(zoom=zoom).clamped()
    crop_side = max(1.0, min(w, h) / clamped_crop_probe.zoom)
    max_dx = max(0.0, (w - crop_side) * 0.5)
    max_dy = max(0.0, (h - crop_side) * 0.5)
    offset_x = ((cx_ratio * w) - (w * 0.5)) / max_dx if max_dx > 0.0 else 0.0
    offset_y = ((cy_ratio * h) - (h * 0.5)) / max_dy if max_dy > 0.0 else 0.0
    return compute_crop_source_rect(
        image_width,
        image_height,
        AvatarCropRect(offset_x=offset_x, offset_y=offset_y, zoom=clamped_crop_probe.zoom),
    )


def compute_crop_source_rect(
    image_width: int,
    image_height: int,
    crop: AvatarCropRect,
) -> QRectF:
    """円内に空白が入らないクランプ済み切り抜き正方形領域を元画像座標で算出する."""
    w = float(max(1, image_width))
    h = float(max(1, image_height))
    clamped = crop.clamped()
    base_side = min(w, h)
    crop_side = max(1.0, base_side / clamped.zoom)
    half_side = crop_side * 0.5

    max_dx = max(0.0, (w - crop_side) * 0.5)
    max_dy = max(0.0, (h - crop_side) * 0.5)
    cx = (w * 0.5) + (clamped.offset_x * max_dx)
    cy = (h * 0.5) + (clamped.offset_y * max_dy)

    x0 = max(0.0, min(w - crop_side, cx - half_side))
    y0 = max(0.0, min(h - crop_side, cy - half_side))
    return QRectF(x0, y0, crop_side, crop_side)


def render_circular_avatar_image(
    source_image: QImage,
    crop: AvatarCropRect,
    *,
    output_size: int = 256,
) -> QImage:
    """立ち絵 `QImage` から指定位置・倍率でアンチエイリアス付き丸形アイコン `QImage` を切り出す."""
    size = max(16, output_size)
    result = QImage(size, size, QImage.Format.Format_ARGB32)
    result.fill(Qt.GlobalColor.transparent)
    if source_image.isNull() or source_image.width() <= 0 or source_image.height() <= 0:
        return result

    src_rect = compute_crop_source_rect(source_image.width(), source_image.height(), crop)
    painter = QPainter(result)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    clip_path = QPainterPath()
    clip_path.addEllipse(QRectF(0.0, 0.0, float(size), float(size)))
    painter.setClipPath(clip_path)
    painter.drawImage(QRectF(0.0, 0.0, float(size), float(size)), source_image, src_rect)
    painter.end()
    return result


def qimage_to_png_bytes(image: QImage) -> bytes:
    """`QImage` を PNG フォーマットのバイト列へエンコードする."""
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    try:
        writer = QImageWriter(buf, QByteArray(b"PNG"))
        if not writer.write(image):
            raise ValueError(f"画像の PNG エンコードに失敗しました: {writer.errorString()}")
        return bytes(buf.data().data())
    finally:
        buf.close()


def _make_circular_pixmap(
    source: QPixmap,
    diameter: int,
    *,
    dpr: float = 2.0,
    face_crop: tuple[float, float, float] | None = None,
) -> QPixmap:
    """任意の `QPixmap` を正方形クロップ（任意で顔寄り）＋アンチエイリアス円形マスクで丸形化する."""
    px = max(1, int(round(diameter * dpr)))
    out = QPixmap(px, px)
    out.setDevicePixelRatio(dpr)
    out.fill(Qt.GlobalColor.transparent)

    painter = QPainter(out)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    rect = QRectF(0.0, 0.0, float(diameter), float(diameter))
    clip = QPainterPath()
    clip.addEllipse(rect)
    painter.setClipPath(clip)

    if face_crop is not None:
        src_rect = compute_face_crop_source_rect(source.width(), source.height(), face_crop)
    else:
        src_rect = compute_crop_source_rect(source.width(), source.height(), AvatarCropRect())
    painter.drawPixmap(rect, source, src_rect)

    painter.setClipping(False)
    painter.setPen(QPen(token_color("persona-avatar-ring"), 1.0))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawEllipse(rect.adjusted(0.5, 0.5, -0.5, -0.5))
    painter.end()
    return out


def _fallback_glyph(persona: AgentPersona) -> str:
    if persona.persona_id == PERSONA_ID_DEFAULT:
        return "☖"
    name = persona.display_name.strip()
    if persona.persona_id == PERSONA_ID_CUSTOM:
        return name[0] if name else "自"
    return name[0] if name else "棋"


def _draw_fallback_avatar(persona: AgentPersona, diameter: int, *, dpr: float = 2.0) -> QPixmap:
    """画像未設定・欠落時の和モダン調フォールバック丸形アイコンを描画する."""
    px = max(1, int(round(diameter * dpr)))
    out = QPixmap(px, px)
    out.setDevicePixelRatio(dpr)
    out.fill(Qt.GlobalColor.transparent)

    painter = QPainter(out)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

    rect = QRectF(1.0, 1.0, float(diameter) - 2.0, float(diameter) - 2.0)
    bg_token = (
        "accent-primary-soft"
        if persona.persona_id == PERSONA_ID_DEFAULT
        else "persona-placeholder-bg"
    )
    fg_token = (
        "status-connected-text"
        if persona.persona_id == PERSONA_ID_DEFAULT
        else "persona-placeholder-fg"
    )
    painter.setBrush(token_color(bg_token))
    painter.setPen(QPen(token_color("persona-avatar-ring"), 1.2))
    painter.drawEllipse(rect)

    glyph = _fallback_glyph(persona)

    font = QFont("Yu Gothic UI")
    font.setBold(True)
    font.setPixelSize(max(12, int(round(diameter * 0.44))))
    painter.setFont(font)
    painter.setPen(token_color(fg_token))
    painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, glyph)
    painter.end()
    return out


def _draw_fallback_standing(persona: AgentPersona, size: QSize, *, dpr: float = 2.0) -> QPixmap:
    """立ち絵未設定・欠落時の和モダン調プレースホルダーを描画する."""
    w = max(48, size.width())
    h = max(64, size.height())
    out = QPixmap(int(round(w * dpr)), int(round(h * dpr)))
    out.setDevicePixelRatio(dpr)
    out.fill(Qt.GlobalColor.transparent)

    painter = QPainter(out)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

    rect = QRectF(1.0, 1.0, float(w) - 2.0, float(h) - 2.0)
    painter.setBrush(token_color("persona-placeholder-bg"))
    painter.setPen(QPen(token_color("border-default"), 1.0))
    painter.drawRoundedRect(rect, 8.0, 8.0)

    symbol = "☖" if persona.persona_id == PERSONA_ID_DEFAULT else "画像"
    font = QFont("Yu Gothic UI")
    font.setBold(True)
    font.setPixelSize(max(14, int(round(min(w, h) * 0.28))))
    painter.setFont(font)
    painter.setPen(token_color("persona-placeholder-fg"))
    painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, symbol)
    painter.end()
    return out


def _file_cache_signature(path_str: str | None) -> tuple[str, int, int] | None:
    if not path_str:
        return None
    try:
        stat = Path(path_str).stat()
        return (path_str, stat.st_mtime_ns, stat.st_size)
    except OSError:
        return None


def _load_pixmap_from_file(path_str: str) -> QPixmap:
    """Qt グローバル `QPixmapCache` を経由せず `QImage` から直接 `QPixmap` を読み込む."""
    image = QImage(path_str)
    if image.isNull():
        return QPixmap()
    return QPixmap.fromImage(image)


class PersonaAssetLoader:
    """キャラクターの立ち絵および丸形アイコン `QPixmap` を生成・キャッシュするローダー."""

    def __init__(self) -> None:
        self._avatar_cache: dict[tuple[object, ...], QPixmap] = {}
        self._standing_cache: dict[tuple[object, ...], QPixmap] = {}

    def clear_cache(self) -> None:
        """保持している画像キャッシュをすべて破棄する."""
        self._avatar_cache.clear()
        self._standing_cache.clear()

    def load_avatar_pixmap(
        self,
        persona: AgentPersona,
        diameter: int = 44,
        *,
        expression: PersonaExpression | str | None = None,
        dpr: float = 2.0,
        face_zoom: bool = True,
    ) -> QPixmap:
        """指定キャラクター・表情のアンチエイリアス丸形アイコン `QPixmap` を返す."""
        resolved_expr = normalize_expression(expression)
        expr_key = resolved_expr.value if resolved_expr is not None else None
        preset_face_crop = (
            _PRESET_AVATAR_FACE_CROPS.get(persona.persona_id)
            if (face_zoom and not persona.is_custom)
            else None
        )

        candidates: list[tuple[str, bool]] = []
        expr_path = resolve_persona_expression_asset_path(persona, resolved_expr)
        for p, is_avatar_asset in (
            (expr_path, True),
            (persona.avatar_image_path, True),
            (persona.standing_image_path, False),
        ):
            if p and all(existing_path != p for existing_path, _ in candidates):
                candidates.append((p, is_avatar_asset))

        for path_candidate, is_avatar_asset in candidates:
            sig = _file_cache_signature(path_candidate)
            if sig is None:
                continue
            applied_crop = preset_face_crop if is_avatar_asset else None
            file_key: tuple[object, ...] = ("file", expr_key, sig, diameter, dpr, applied_crop)
            cached = self._avatar_cache.get(file_key)
            if cached is not None:
                return cached
            loaded = _load_pixmap_from_file(path_candidate)
            if not loaded.isNull():
                pixmap = _make_circular_pixmap(
                    loaded,
                    diameter,
                    dpr=dpr,
                    face_crop=applied_crop,
                )
                self._avatar_cache[file_key] = pixmap
                return pixmap

        fallback_key: tuple[object, ...] = (
            "fallback",
            persona.persona_id,
            expr_key,
            _fallback_glyph(persona),
            diameter,
            dpr,
        )
        cached_fb = self._avatar_cache.get(fallback_key)
        if cached_fb is not None:
            return cached_fb

        pixmap = _draw_fallback_avatar(persona, diameter, dpr=dpr)
        self._avatar_cache[fallback_key] = pixmap
        return pixmap

    def load_result_portrait_pixmap(
        self,
        persona: AgentPersona,
        outcome: str | None,
        size: QSize,
        *,
        dpr: float = 2.0,
        fallback_on_missing: bool = True,
    ) -> QPixmap:
        """終局勝敗区分に応じたポートレート `QPixmap` を返す（未配置・破損時は通常立ち絵）."""
        result_path = resolve_persona_result_asset_path(persona, outcome)
        if result_path and result_path != persona.standing_image_path:
            sig = _file_cache_signature(result_path)
            if sig is not None:
                key: tuple[object, ...] = (
                    "result",
                    persona.persona_id,
                    outcome,
                    sig,
                    size.width(),
                    size.height(),
                    dpr,
                )
                cached = self._standing_cache.get(key)
                if cached is not None:
                    return cached
                loaded = _load_pixmap_from_file(result_path)
                if not loaded.isNull():
                    target_w = max(1, int(round(size.width() * dpr)))
                    target_h = max(1, int(round(size.height() * dpr)))
                    scaled = loaded.scaled(
                        target_w,
                        target_h,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                    scaled.setDevicePixelRatio(dpr)
                    self._standing_cache[key] = scaled
                    return scaled

        return self.load_standing_pixmap(
            persona,
            size,
            dpr=dpr,
            fallback_on_missing=fallback_on_missing,
        )

    def load_standing_pixmap(
        self,
        persona: AgentPersona,
        size: QSize,
        *,
        dpr: float = 2.0,
        fallback_on_missing: bool = True,
    ) -> QPixmap:
        """指定キャラクターの立ち絵 `QPixmap`（アスペクト比維持）を返す."""
        path_candidate = persona.standing_image_path
        sig = _file_cache_signature(path_candidate)
        key: tuple[object, ...] = (
            persona.persona_id,
            sig,
            size.width(),
            size.height(),
            dpr,
            fallback_on_missing,
        )
        cached = self._standing_cache.get(key)
        if cached is not None:
            return cached

        pixmap: QPixmap | None = None
        if sig is not None and path_candidate is not None:
            loaded = _load_pixmap_from_file(path_candidate)
            if not loaded.isNull():
                target_w = max(1, int(round(size.width() * dpr)))
                target_h = max(1, int(round(size.height() * dpr)))
                scaled = loaded.scaled(
                    target_w,
                    target_h,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                scaled.setDevicePixelRatio(dpr)
                pixmap = scaled

        if pixmap is None:
            pixmap = (
                _draw_fallback_standing(persona, size, dpr=dpr)
                if fallback_on_missing
                else QPixmap()
            )

        self._standing_cache[key] = pixmap
        return pixmap
