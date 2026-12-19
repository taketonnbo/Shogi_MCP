"""カスタム立ち絵から丸形アイコンを切り取るドラッグ＆ズーム対応ダイアログ (#63).

外部画像ライブラリ（Pillow 等）へ依存せず、PySide6 の `QImage` / `QPainter` / `QPainterPath` のみで
円形ガイド・クランプ付きドラッグ移動・拡大縮小・リアルタイムプレビューを提供する。
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QImage,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from shogi_mcp.application import MAX_AVATAR_ZOOM, MIN_AVATAR_ZOOM, AvatarCropRect
from shogi_mcp.gui.persona_assets import compute_crop_source_rect, render_circular_avatar_image
from shogi_mcp.gui.theme import token_color

_CANVAS_SIZE = 280
_CIRCLE_MARGIN = 22.0
_ZOOM_SLIDER_MIN = int(round(MIN_AVATAR_ZOOM * 100))
_ZOOM_SLIDER_MAX = int(round(MAX_AVATAR_ZOOM * 100))


class AvatarCropCanvas(QWidget):
    """立ち絵画像のドラッグ移動・ズーム・円形ガイドマスクを描画するプレビューキャンバス."""

    crop_changed = Signal(object)

    def __init__(
        self,
        source_image: QImage,
        *,
        initial_crop: AvatarCropRect | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._source_image = source_image
        self._crop = (initial_crop if initial_crop is not None else AvatarCropRect()).clamped()
        self._dragging = False
        self._last_drag_pos = QPointF()

        self.setFixedSize(_CANVAS_SIZE, _CANVAS_SIZE)
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    @property
    def crop(self) -> AvatarCropRect:
        """現在のクランプ済みクロップ設定を返す."""
        return self._crop

    @property
    def circle_diameter(self) -> float:
        """キャンバス上に描画する円形ガイドの直径（px）を返す."""
        return float(min(self.width(), self.height())) - (_CIRCLE_MARGIN * 2.0)

    def set_crop(self, crop: AvatarCropRect) -> None:
        """クロップ位置・倍率をクランプして更新し、再描画とシグナル通知を行う."""
        clamped = crop.clamped()
        if clamped == self._crop:
            return
        self._crop = clamped
        self.update()
        self.crop_changed.emit(self._crop)

    def set_zoom(self, zoom: float) -> None:
        """拡大率（1.0x〜3.0x）を更新する."""
        self.set_crop(
            AvatarCropRect(
                offset_x=self._crop.offset_x,
                offset_y=self._crop.offset_y,
                zoom=zoom,
            )
        )

    def pan_by_pixels(self, dx: float, dy: float) -> None:
        """キャンバス上のドラッグ移動量（px）を元画像オフセットへ変換してクランプ適用する."""
        if self._source_image.isNull():
            return
        w = float(max(1, self._source_image.width()))
        h = float(max(1, self._source_image.height()))
        diameter = max(1.0, self.circle_diameter)
        crop_side = max(1.0, min(w, h) / self._crop.zoom)
        scale = diameter / crop_side

        max_dx = max(0.0, (w - crop_side) * 0.5)
        max_dy = max(0.0, (h - crop_side) * 0.5)

        new_ox = self._crop.offset_x
        new_oy = self._crop.offset_y
        if max_dx > 0.0:
            new_ox -= (dx / scale) / max_dx
        else:
            new_ox = 0.0
        if max_dy > 0.0:
            new_oy -= (dy / scale) / max_dy
        else:
            new_oy = 0.0

        self.set_crop(AvatarCropRect(offset_x=new_ox, offset_y=new_oy, zoom=self._crop.zoom))

    def render_cropped_avatar(self, output_size: int = 256) -> QImage:
        """現在の切り取り位置・倍率で透過丸形アイコン `QImage` を生成する."""
        return render_circular_avatar_image(
            self._source_image,
            self._crop,
            output_size=output_size,
        )

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._last_drag_pos = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._dragging:
            pos = event.position()
            delta = pos - self._last_drag_pos
            self._last_drag_pos = pos
            self.pan_by_pixels(delta.x(), delta.y())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._dragging:
            self._dragging = False
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        canvas_rect = QRectF(0.0, 0.0, float(self.width()), float(self.height()))
        painter.fillRect(canvas_rect, token_color("crop-canvas-bg"))

        diameter = self.circle_diameter
        circle_rect = QRectF(
            (canvas_rect.width() - diameter) * 0.5,
            (canvas_rect.height() - diameter) * 0.5,
            diameter,
            diameter,
        )

        if not self._source_image.isNull() and self._source_image.width() > 0:
            src_rect = compute_crop_source_rect(
                self._source_image.width(),
                self._source_image.height(),
                self._crop,
            )
            scale = diameter / max(1.0, src_rect.width())
            img_x = circle_rect.left() - (src_rect.left() * scale)
            img_y = circle_rect.top() - (src_rect.top() * scale)
            img_w = float(self._source_image.width()) * scale
            img_h = float(self._source_image.height()) * scale
            painter.drawImage(QRectF(img_x, img_y, img_w, img_h), self._source_image)

        # 円形ガイド外の半透明マスク（OddEvenFill）
        mask_path = QPainterPath()
        mask_path.setFillRule(Qt.FillRule.OddEvenFill)
        mask_path.addRect(canvas_rect)
        mask_path.addEllipse(circle_rect)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(token_color("surface-overlay", alpha=150))
        painter.drawPath(mask_path)

        # 白い円形ガイド枠
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(token_color("crop-guide-ring"), 2.0))
        painter.drawEllipse(circle_rect)
        painter.end()


class AvatarCropDialog(QDialog):
    """カスタム立ち絵から丸形アイコンを切り取るモーダルダイアログ."""

    def __init__(
        self,
        source_image: QImage,
        *,
        initial_crop: AvatarCropRect | None = None,
        output_size: int = 256,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("丸形アイコンの切り取り位置を調整")
        self.setModal(True)
        self.setProperty("dialogRole", "modal")
        self._source_image = source_image
        self._output_size = max(32, output_size)
        self._cropped_image: QImage | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(14)

        guide_label = QLabel(
            "画像をドラッグして位置を調整し、スライダーで拡大率を指定してください。",
            self,
        )
        guide_label.setProperty("labelRole", "muted")
        guide_label.setWordWrap(True)
        root.addWidget(guide_label)

        body_row = QHBoxLayout()
        body_row.setSpacing(18)

        # 左カラム: キャンバス＋ズームスライダー
        left_col = QVBoxLayout()
        left_col.setSpacing(10)

        self.canvas = AvatarCropCanvas(source_image, initial_crop=initial_crop, parent=self)
        self.canvas.crop_changed.connect(self._on_crop_changed)
        left_col.addWidget(self.canvas, 0, Qt.AlignmentFlag.AlignHCenter)

        zoom_row = QHBoxLayout()
        zoom_row.setSpacing(8)
        zoom_caption = QLabel("拡大率", self)
        zoom_caption.setProperty("labelRole", "cardCaption")
        zoom_row.addWidget(zoom_caption)

        self.zoom_slider = QSlider(Qt.Orientation.Horizontal, self)
        self.zoom_slider.setRange(_ZOOM_SLIDER_MIN, _ZOOM_SLIDER_MAX)
        self.zoom_slider.setValue(int(round(self.canvas.crop.zoom * 100)))
        self.zoom_slider.valueChanged.connect(self._on_zoom_slider_changed)
        zoom_row.addWidget(self.zoom_slider, 1)

        self.zoom_value_label = QLabel(f"{self.canvas.crop.zoom:.2f}x", self)
        self.zoom_value_label.setProperty("labelRole", "cardCaption")
        self.zoom_value_label.setMinimumWidth(42)
        self.zoom_value_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        zoom_row.addWidget(self.zoom_value_label)

        self.reset_button = QPushButton("リセット", self)
        self.reset_button.setProperty("btnRole", "ghost")
        self.reset_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_button.clicked.connect(self._on_reset_clicked)
        zoom_row.addWidget(self.reset_button)

        left_col.addLayout(zoom_row)
        body_row.addLayout(left_col)

        # 右カラム: 仕上がり丸形アイコンプレビュー（ホームサイズ / チャットサイズ）
        preview_card = QFrame(self)
        preview_card.setProperty("panelRole", "personaPreviewBox")
        preview_card.setMinimumWidth(148)
        preview_layout = QVBoxLayout(preview_card)
        preview_layout.setContentsMargins(14, 14, 14, 14)
        preview_layout.setSpacing(12)

        preview_title = QLabel("仕上がりプレビュー", preview_card)
        preview_title.setProperty("labelRole", "cardCaption")
        preview_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview_layout.addWidget(preview_title)

        self.home_preview_label = QLabel(preview_card)
        self.home_preview_label.setFixedSize(64, 64)
        self.home_preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview_layout.addWidget(self.home_preview_label, 0, Qt.AlignmentFlag.AlignHCenter)

        home_cap = QLabel("ホーム表示 (64px)", preview_card)
        home_cap.setProperty("labelRole", "muted")
        home_cap.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview_layout.addWidget(home_cap)

        self.chat_preview_label = QLabel(preview_card)
        self.chat_preview_label.setFixedSize(36, 36)
        self.chat_preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview_layout.addWidget(self.chat_preview_label, 0, Qt.AlignmentFlag.AlignHCenter)

        chat_cap = QLabel("チャット表示 (36px)", preview_card)
        chat_cap.setProperty("labelRole", "muted")
        chat_cap.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview_layout.addWidget(chat_cap)

        preview_layout.addStretch(1)
        body_row.addWidget(preview_card)

        root.addLayout(body_row)

        # 下部ボタン行
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.cancel_button = QPushButton("キャンセル", self)
        self.cancel_button.setProperty("btnRole", "secondary")
        self.cancel_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_button.clicked.connect(self.reject)
        btn_row.addWidget(self.cancel_button)

        self.confirm_button = QPushButton("この位置で決定", self)
        self.confirm_button.setProperty("btnRole", "primary")
        self.confirm_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.confirm_button.clicked.connect(self._on_confirm_clicked)
        btn_row.addWidget(self.confirm_button)
        root.addLayout(btn_row)

        self._refresh_previews()

    @property
    def current_crop(self) -> AvatarCropRect:
        """キャンバス上の現在クロップ設定を返す."""
        return self.canvas.crop

    @property
    def cropped_avatar_image(self) -> QImage | None:
        """確定済み切り抜き丸形アイコン `QImage` を返す（未確定・キャンセル時は None）."""
        return self._cropped_image

    def _on_zoom_slider_changed(self, value: int) -> None:
        zoom = float(value) / 100.0
        self.zoom_value_label.setText(f"{zoom:.2f}x")
        self.canvas.set_zoom(zoom)

    def _on_reset_clicked(self) -> None:
        self.zoom_slider.blockSignals(True)
        self.zoom_slider.setValue(_ZOOM_SLIDER_MIN)
        self.zoom_slider.blockSignals(False)
        self.zoom_value_label.setText(f"{MIN_AVATAR_ZOOM:.2f}x")
        self.canvas.set_crop(AvatarCropRect())

    def _on_crop_changed(self, _crop: object) -> None:
        self._refresh_previews()

    def _refresh_previews(self) -> None:
        cropped = self.canvas.render_cropped_avatar(output_size=128)
        home_pix = QPixmap.fromImage(
            cropped.scaled(
                64,
                64,
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )
        chat_pix = QPixmap.fromImage(
            cropped.scaled(
                36,
                36,
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )
        self.home_preview_label.setPixmap(home_pix)
        self.chat_preview_label.setPixmap(chat_pix)

    def _on_confirm_clicked(self) -> None:
        self._cropped_image = self.canvas.render_cropped_avatar(output_size=self._output_size)
        self.accept()
