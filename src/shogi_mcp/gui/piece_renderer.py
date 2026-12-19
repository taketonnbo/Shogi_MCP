"""五角形黄楊風将棋駒の共通 QPainter 描画ヘルパー."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QFont, QLinearGradient, QPainter, QPen, QPolygonF

from shogi_mcp.domain import PieceType
from shogi_mcp.gui.theme import token_color

# 本将棋の駒サイズ序列（玉・飛・角がわずかに大きく、歩がわずかに小ぶり）
_PIECE_SIZE_SCALE: dict[PieceType, float] = {
    PieceType.KING: 0.90,
    PieceType.ROOK: 0.88,
    PieceType.BISHOP: 0.88,
    PieceType.GOLD: 0.85,
    PieceType.SILVER: 0.85,
    PieceType.KNIGHT: 0.82,
    PieceType.LANCE: 0.82,
    PieceType.PAWN: 0.78,
}

# 将棋駒の標準アスペクト比（幅 / 高さ）
_PIECE_ASPECT_RATIO = 0.88


def piece_size_scale(piece_type: PieceType | None) -> float:
    """駒種ごとの相対サイズ係数を返す."""
    if piece_type is None:
        return 0.84
    return _PIECE_SIZE_SCALE.get(piece_type, 0.84)


def build_piece_polygon(width: float, height: float) -> QPolygonF:
    """原点中心・上向きの五角形将棋駒ポリゴンを生成する."""
    return QPolygonF(
        [
            QPointF(0.0, -0.49 * height),
            QPointF(0.36 * width, -0.31 * height),
            QPointF(0.45 * width, 0.48 * height),
            QPointF(-0.45 * width, 0.48 * height),
            QPointF(-0.36 * width, -0.31 * height),
        ]
    )


def draw_shogi_piece(
    painter: QPainter,
    bounds: QRectF,
    kanji: str,
    *,
    piece_type: PieceType | None = None,
    rotated: bool = False,
    promoted: bool = False,
    scale_override: float | None = None,
) -> None:
    """指定矩形内へ黄楊風の五角形駒（影・グラデーション・縁取り・漢字）を描画する.

    相手側の駒は `▼` 記号を使わず `painter.rotate(180.0)` で正確に 180 度回転描画し、
    成駒は朱色トークン（`piece-promoted`）で描画する。
    """
    if bounds.width() <= 2.0 or bounds.height() <= 2.0:
        return

    scale = scale_override if scale_override is not None else piece_size_scale(piece_type)
    max_w = bounds.width() * scale
    max_h = bounds.height() * scale
    piece_h = min(max_h, max_w / _PIECE_ASPECT_RATIO)
    piece_w = piece_h * _PIECE_ASPECT_RATIO
    polygon = build_piece_polygon(piece_w, piece_h)

    center = bounds.center()
    shadow_offset = max(1.0, piece_h * 0.04)

    # 1. 微細な落ち影（光源を常に左上固定とするため回転前のスクリーン空間でオフセット）
    painter.save()
    painter.translate(center.x() + shadow_offset * 0.55, center.y() + shadow_offset)
    if rotated:
        painter.rotate(180.0)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(token_color("piece-shadow", alpha=62))
    painter.drawPolygon(polygon)
    painter.restore()

    # 2. 五角形の黄楊風本体・縁取り・漢字
    painter.save()
    painter.translate(center)
    if rotated:
        painter.rotate(180.0)

    gradient = QLinearGradient(0.0, -0.49 * piece_h, 0.0, 0.48 * piece_h)
    gradient.setColorAt(0.0, token_color("piece-body-light"))
    gradient.setColorAt(1.0, token_color("piece-body-dark"))

    border_width = max(1.0, piece_w * 0.03)
    painter.setBrush(gradient)
    painter.setPen(
        QPen(
            token_color("piece-border"),
            border_width,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )
    )
    painter.drawPolygon(polygon)

    # 上辺の微細な面取りハイライト
    bevel_pen = QPen(token_color("surface-panel", alpha=105), max(0.8, border_width * 0.7))
    painter.setPen(bevel_pen)
    painter.drawLine(
        QPointF(-0.32 * piece_w, -0.28 * piece_h),
        QPointF(0.0, -0.44 * piece_h),
    )
    painter.drawLine(
        QPointF(0.0, -0.44 * piece_h),
        QPointF(0.32 * piece_w, -0.28 * piece_h),
    )

    # 駒漢字（明朝系優先・太字・成駒は朱色）
    font = QFont("Yu Mincho")
    font.setStyleHint(QFont.StyleHint.Serif)
    font.setBold(True)
    font.setPixelSize(max(8, round(piece_h * 0.50)))
    painter.setFont(font)

    if promoted:
        text_color = token_color("piece-promoted")
    elif rotated:
        text_color = token_color("piece-gote")
    else:
        text_color = token_color("piece-sente")
    painter.setPen(text_color)

    text_rect = QRectF(
        -0.44 * piece_w,
        -0.30 * piece_h,
        0.88 * piece_w,
        0.74 * piece_h,
    )
    painter.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, kanji)
    painter.restore()
