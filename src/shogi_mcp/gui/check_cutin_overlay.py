"""王手カットイン演出オーバーレイ（案 B: 和紙巻物・墨筆一閃型）."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QObject,
    QPointF,
    QRectF,
    QSize,
    Qt,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QFont,
    QFontDatabase,
    QImageReader,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPixmap,
    QPolygonF,
    QRadialGradient,
)
from PySide6.QtWidgets import QWidget

from shogi_mcp.application import AgentPersona
from shogi_mcp.gui.persona_assets import PersonaAssetLoader
from shogi_mcp.gui.theme import token_color

# アニメーションタイムライン（合計約 1.15 秒）
CUTIN_DURATION_MS = 1150
_ENTER_END = 0.18 / 1.15  # 0.00〜0.18 秒: 登場
_HOLD_END = 0.85 / 1.15  # 0.18〜0.85 秒: タメ（0.85〜1.15 秒: 退場）

# 毛筆風・明朝系フォント候補（利用可能な先頭を採用）
_BRUSH_FONT_CANDIDATES: tuple[str, ...] = (
    "HG行書体",
    "HGP行書体",
    "HGS行書体",
    "Yu Mincho",
    "游明朝",
    "MS PMincho",
    "MS Mincho",
    "Noto Serif CJK JP",
    "Yu Gothic UI",
)
_SUB_FONT_CANDIDATES: tuple[str, ...] = (
    "Yu Mincho",
    "游明朝",
    "Yu Gothic UI",
    "Meiryo",
)

# 決定論的な墨飛沫アクセント定義: (x比率, y比率, 半径px, alpha)
_INK_SPLASH_SPECS: tuple[tuple[float, float, float, int], ...] = (
    (0.46, -0.34, 5.5, 195),
    (0.50, -0.22, 3.0, 165),
    (0.56, -0.40, 7.0, 175),
    (0.62, -0.28, 2.5, 150),
    (0.76, -0.36, 4.5, 185),
    (0.84, -0.24, 3.2, 160),
    (0.90, -0.38, 6.0, 170),
    (0.52, 0.34, 4.2, 175),
    (0.60, 0.42, 6.5, 160),
    (0.72, 0.35, 3.0, 155),
    (0.81, 0.40, 5.0, 180),
    (0.88, 0.28, 2.8, 145),
    (0.94, 0.36, 4.0, 165),
    (0.42, 0.26, 2.6, 140),
    (0.96, -0.18, 3.5, 150),
)

# 和紙繊維アクセントの決定論的定義: (x1比率, y1比率, dx比率, dy比率, alpha)
_WASHI_FIBER_SPECS: tuple[tuple[float, float, float, float, int], ...] = (
    (0.03, 0.18, 0.08, 0.03, 22),
    (0.14, 0.72, 0.10, -0.02, 18),
    (0.28, 0.30, 0.07, 0.02, 16),
    (0.36, 0.84, 0.09, -0.03, 20),
    (0.48, 0.14, 0.11, 0.02, 18),
    (0.57, 0.64, 0.08, 0.03, 22),
    (0.66, 0.24, 0.12, -0.02, 16),
    (0.74, 0.78, 0.09, 0.02, 20),
    (0.83, 0.38, 0.10, -0.03, 18),
    (0.91, 0.62, 0.06, 0.02, 16),
)

# 立ち絵取得用の論理ソースサイズ
_STANDING_FETCH_SIZE = QSize(640, 960)


def _out_cubic(t: float) -> float:
    clamped = max(0.0, min(1.0, t))
    inv = 1.0 - clamped
    return 1.0 - (inv * inv * inv)


def _in_quad(t: float) -> float:
    clamped = max(0.0, min(1.0, t))
    return clamped * clamped


def _resolve_font_family(candidates: tuple[str, ...]) -> str:
    available = set(QFontDatabase.families())
    for name in candidates:
        if name in available:
            return name
    return candidates[-1]


def _has_readable_standing_image(persona: AgentPersona | None) -> bool:
    if persona is None or not persona.standing_image_path:
        return False
    path = Path(persona.standing_image_path)
    if not path.is_file():
        return False
    return QImageReader(str(path)).canRead()


def _compute_portrait_source_rect(
    img_w: float, img_h: float, target_w: float, target_h: float
) -> QRectF:
    """立ち絵画像の上半身〜目元を自然に切り抜く cover 方式のソース矩形を算出する."""
    if img_w <= 0.0 or img_h <= 0.0 or target_w <= 0.0 or target_h <= 0.0:
        return QRectF(0.0, 0.0, max(1.0, img_w), max(1.0, img_h))
    target_ratio = target_w / target_h
    img_ratio = img_w / img_h
    if img_ratio > target_ratio:
        # 横長画像: 中央付近を左右クロップ
        src_h = img_h * 0.85
        src_w = min(img_w, src_h * target_ratio)
        src_h = src_w / target_ratio
        sx = (img_w - src_w) * 0.5
        sy = max(0.0, min(img_h - src_h, img_h * 0.04))
    else:
        # 縦長立ち絵: 上半身〜目元フォーカスで切り抜き
        src_w = img_w
        src_h = min(img_h, src_w / target_ratio)
        sx = 0.0
        sy = max(0.0, min(img_h - src_h, img_h * 0.05))
    return QRectF(sx, sy, src_w, src_h)


def _compute_motion_state(
    progress: float,
) -> tuple[float, float, float, float, float, float, float, float]:
    """正規化進捗（0.0〜1.0）から各描画要素の補間パラメータを算出する.

    Returns:
        `(global_alpha, band_scale_y, portrait_dx, portrait_alpha,
          text_dx, text_scale, text_alpha, seal_scale)`
    """
    p = max(0.0, min(1.0, progress))
    if p < _ENTER_END:
        e = _out_cubic(p / _ENTER_END)
        global_alpha = min(1.0, e * 1.15)
        band_scale_y = 0.08 + (0.92 * e)
        portrait_dx = -72.0 * (1.0 - e)
        portrait_alpha = e
        text_dx = 40.0 * (1.0 - e)
        text_scale = 1.38 - (0.38 * e)
        text_alpha = e
        seal_u = max(0.0, min(1.0, (p / _ENTER_END - 0.35) / 0.65))
        seal_scale = 1.65 - (0.65 * _out_cubic(seal_u))
        return (
            global_alpha,
            band_scale_y,
            portrait_dx,
            portrait_alpha,
            text_dx,
            text_scale,
            text_alpha,
            seal_scale,
        )

    if p < _HOLD_END:
        u = (p - _ENTER_END) / (_HOLD_END - _ENTER_END)
        # タメ区間: 立ち絵と文字がごくゆっくり逆方向へ微動ドリフト
        return (
            1.0,
            1.0,
            10.0 * u,
            1.0,
            -10.0 * u,
            1.0,
            1.0,
            1.0,
        )

    u = (p - _HOLD_END) / max(1e-6, 1.0 - _HOLD_END)
    e = _in_quad(u)
    return (
        max(0.0, 1.0 - e),
        1.0,
        10.0 + (18.0 * e),
        max(0.0, 1.0 - e),
        -10.0 - (18.0 * e),
        1.0 + (0.04 * e),
        max(0.0, 1.0 - e),
        1.0,
    )


class CheckCutInOverlay(QWidget):
    """対局画面上へ重ねる王手カットイン演出オーバーレイ（クリック完全透過）.

    - `game_view` の子ウィジェットとして全面リサイズ追従する。
    - `WA_TransparentForMouseEvents = True` により盤面・チャット・投了操作を一切阻害しない。
    - 連続王手時は進行中アニメーションを即座に停止して最初からリスタートする。
    """

    finished = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        asset_loader: PersonaAssetLoader | None = None,
        duration_ms: int = CUTIN_DURATION_MS,
    ) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setVisible(False)

        self._asset_loader = asset_loader if asset_loader is not None else PersonaAssetLoader()
        self._duration_ms = max(50, int(duration_ms))
        self._progress: float = 0.0
        self._persona: AgentPersona | None = None
        self._attacker_is_human: bool = False
        self._standing_pixmap: QPixmap = QPixmap()
        self._has_standing: bool = False
        self._event_filter_installed: bool = False
        self._brush_font_family: str | None = None
        self._sub_font_family: str | None = None
        self._shutdown_done: bool = False
        self._stopping: bool = False

        self._anim = QVariantAnimation(self)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setDuration(self._duration_ms)
        self._anim.setEasingCurve(QEasingCurve.Type.Linear)
        self._anim.valueChanged.connect(self._on_anim_value_changed)
        self._anim.finished.connect(self._on_anim_finished)

        if parent is not None:
            parent.installEventFilter(self)
            self._event_filter_installed = True
            self.sync_to_parent()

    @property
    def is_playing(self) -> bool:
        """現在カットインアニメーション再生中かつ可視であれば True を返す."""
        return self.isVisible() and self._anim.state() == QVariantAnimation.State.Running

    @property
    def progress(self) -> float:
        """現在のアニメーション正規化進捗（0.0〜1.0）を返す."""
        return self._progress

    @property
    def current_attacker_is_human(self) -> bool:
        """直近のカットインが人間側の王手であれば True を返す."""
        return self._attacker_is_human

    @property
    def current_persona(self) -> AgentPersona | None:
        """直近のカットインに設定された相手キャラクターを返す."""
        return self._persona

    @property
    def has_standing_portrait(self) -> bool:
        """直近のカットインで実画像の立ち絵を使用している場合 True を返す."""
        return self._has_standing

    @property
    def duration_ms(self) -> int:
        """カットインアニメーションの総時間（ミリ秒）を返す."""
        return self._duration_ms

    def sync_to_parent(self) -> None:
        """親コンテナ（`game_view`）の全面サイズへ自身のジオメトリを追従させる."""
        parent = self.parentWidget()
        if parent is not None:
            self.setGeometry(parent.rect())

    def show_check(
        self,
        persona: AgentPersona | None = None,
        *,
        attacker_is_human: bool = False,
    ) -> None:
        """王手カットイン演出を開始する（再生中なら即座に割り込みリスタート）."""
        if self._shutdown_done:
            return
        # 割り込み時は completed 扱いにせずアニメーションだけ停止する
        self._stop_animation_silent()
        self._persona = persona
        self._attacker_is_human = bool(attacker_is_human)
        self._load_portrait(persona)

        self._progress = 0.0
        self.sync_to_parent()
        self.setVisible(True)
        self.raise_()
        self._anim.setDuration(self._duration_ms)
        self._anim.start()
        self.update()

    def dismiss(self) -> None:
        """進行中アニメーションを停止し、オーバーレイを即座に非表示にする."""
        self._stop_animation_silent()
        self._progress = 0.0
        self.setVisible(False)
        self.update()

    def _stop_animation_silent(self) -> None:
        self._stopping = True
        try:
            self._anim.stop()
        finally:
            self._stopping = False

    def shutdown(self) -> None:
        """アプリ終了時にアニメーションとイベントフィルタを安全に停止・解除する."""
        if self._shutdown_done:
            return
        self._shutdown_done = True
        self.dismiss()
        self._standing_pixmap = QPixmap()
        parent = self.parentWidget()
        if parent is not None and self._event_filter_installed:
            parent.removeEventFilter(self)
            self._event_filter_installed = False

    def _load_portrait(self, persona: AgentPersona | None) -> None:
        if persona is not None and _has_readable_standing_image(persona):
            pixmap = self._asset_loader.load_standing_pixmap(
                persona,
                _STANDING_FETCH_SIZE,
                dpr=1.0,
            )
            if not pixmap.isNull():
                self._standing_pixmap = pixmap
                self._has_standing = True
                return
        self._standing_pixmap = QPixmap()
        self._has_standing = False

    def _on_anim_value_changed(self, value: object) -> None:
        if isinstance(value, (int, float)):
            self._progress = max(0.0, min(1.0, float(value)))
            self.update()

    def _on_anim_finished(self) -> None:
        if self._stopping:
            return
        self._progress = 1.0
        self.setVisible(False)
        self.finished.emit()

    def _brush_font(self, pixel_size: int) -> QFont:
        if self._brush_font_family is None:
            self._brush_font_family = _resolve_font_family(_BRUSH_FONT_CANDIDATES)
        font = QFont(self._brush_font_family)
        font.setBold(True)
        font.setPixelSize(max(24, pixel_size))
        return font

    def _sub_font(self, pixel_size: int) -> QFont:
        if self._sub_font_family is None:
            self._sub_font_family = _resolve_font_family(_SUB_FONT_CANDIDATES)
        font = QFont(self._sub_font_family)
        font.setBold(True)
        font.setPixelSize(max(12, pixel_size))
        return font

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """親ウィジェットのリサイズ・表示イベントに追従して全面ジオメトリを更新する."""
        if watched is self.parentWidget() and event.type() in (
            QEvent.Type.Resize,
            QEvent.Type.Show,
        ):
            self.sync_to_parent()
            if self.isVisible():
                self.raise_()
        return super().eventFilter(watched, event)

    def paintEvent(self, event: QPaintEvent) -> None:
        """案 B（和紙巻物・墨筆一閃型）の王手カットインを描画する."""
        w = float(self.width())
        h = float(self.height())
        if w <= 2.0 or h <= 2.0:
            return

        (
            global_alpha,
            band_scale_y,
            portrait_dx,
            portrait_alpha,
            text_dx,
            text_scale,
            text_alpha,
            seal_scale,
        ) = _compute_motion_state(self._progress)
        if global_alpha <= 0.005:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        # ごく薄い暗幕で視線を中央の和紙巻物帯へ誘導（盤面の視認性を損なわない）
        painter.fillRect(
            self.rect(), token_color("cutin-band-edge", alpha=int(round(58 * global_alpha)))
        )

        full_band_h = max(132.0, min(220.0, h * 0.28))
        band_h = max(8.0, full_band_h * band_scale_y)
        center_y = h * 0.5
        band_rect = QRectF(0.0, center_y - (band_h * 0.5), w, band_h)

        # 1. 墨色・和紙風の水平帯＋上下金箔細枠ライン
        self._draw_scroll_band(painter, band_rect, global_alpha)

        # 帯内部の要素は band_rect でクリップ（展開時に上下からはみ出さない）
        painter.save()
        painter.setClipRect(band_rect)

        # 2. 墨飛沫アクセント＆筆一閃の斜めライン
        self._draw_ink_accents(painter, band_rect, global_alpha)

        # 3. タメ区間の控えめな金箔光沢シマー
        if _ENTER_END <= self._progress < _HOLD_END:
            shimmer_u = (self._progress - _ENTER_END) / (_HOLD_END - _ENTER_END)
            self._draw_gold_shimmer(painter, band_rect, shimmer_u, global_alpha)

        # 4. 左側: キャラクター立ち絵（欠損時は和風紋章フォールバック）
        self._draw_portrait_section(
            painter,
            band_rect,
            portrait_dx=portrait_dx,
            alpha=portrait_alpha * global_alpha,
        )

        # 5. 右側: 毛筆風「王手」タイポグラフィ＋サブテキスト＋朱印（落款）
        self._draw_typography_section(
            painter,
            band_rect,
            text_dx=text_dx,
            text_scale=text_scale,
            alpha=text_alpha * global_alpha,
            seal_scale=seal_scale,
        )

        painter.restore()
        painter.end()

    def _draw_scroll_band(self, painter: QPainter, band_rect: QRectF, alpha: float) -> None:
        w = band_rect.width()
        top = band_rect.top()
        bottom = band_rect.bottom()

        # 上下エッジの柔らかい落ち影
        shadow_h = 18.0
        top_shadow = QLinearGradient(0.0, top - shadow_h, 0.0, top)
        top_shadow.setColorAt(0.0, token_color("cutin-band-edge", alpha=0))
        top_shadow.setColorAt(1.0, token_color("cutin-band-edge", alpha=int(round(120 * alpha))))
        painter.fillRect(QRectF(0.0, top - shadow_h, w, shadow_h), top_shadow)

        bottom_shadow = QLinearGradient(0.0, bottom, 0.0, bottom + shadow_h)
        bottom_shadow.setColorAt(0.0, token_color("cutin-band-edge", alpha=int(round(120 * alpha))))
        bottom_shadow.setColorAt(1.0, token_color("cutin-band-edge", alpha=0))
        painter.fillRect(QRectF(0.0, bottom, w, shadow_h), bottom_shadow)

        # 墨色・和紙風グラデーション水平帯
        band_grad = QLinearGradient(0.0, top, w, bottom)
        band_grad.setColorAt(0.0, token_color("cutin-band-bg", alpha=int(round(238 * alpha))))
        band_grad.setColorAt(0.45, token_color("cutin-band-washi", alpha=int(round(232 * alpha))))
        band_grad.setColorAt(1.0, token_color("cutin-band-bg", alpha=int(round(240 * alpha))))
        painter.fillRect(band_rect, band_grad)

        # 和紙の繊維テクスチャ（決定論的な極細線）
        painter.save()
        painter.setClipRect(band_rect)
        for x1_r, y1_r, dx_r, dy_r, base_a in _WASHI_FIBER_SPECS:
            pen_color = token_color("cutin-text", alpha=int(round(base_a * alpha)))
            painter.setPen(QPen(pen_color, 1.0))
            p1 = QPointF(x1_r * w, top + (y1_r * band_rect.height()))
            p2 = QPointF((x1_r + dx_r) * w, top + ((y1_r + dy_r) * band_rect.height()))
            painter.drawLine(p1, p2)
        painter.restore()

        # 人間王手時は帯右側に朱色の緊迫ラジアル光彩を重ねる
        if self._attacker_is_human:
            glow = QRadialGradient(QPointF(w * 0.72, band_rect.center().y()), max(w * 0.35, 160.0))
            glow.setColorAt(0.0, token_color("cutin-vermilion", alpha=int(round(75 * alpha))))
            glow.setColorAt(1.0, token_color("cutin-vermilion", alpha=0))
            painter.fillRect(band_rect, glow)

        # 上下の金箔細枠ライン（二重線）
        gold_main = QPen(token_color("cutin-gold", alpha=int(round(240 * alpha))), 2.2)
        gold_fine = QPen(token_color("cutin-gold-bright", alpha=int(round(170 * alpha))), 0.9)
        painter.setPen(gold_main)
        painter.drawLine(QPointF(0.0, top + 1.0), QPointF(w, top + 1.0))
        painter.drawLine(QPointF(0.0, bottom - 1.0), QPointF(w, bottom - 1.0))
        painter.setPen(gold_fine)
        painter.drawLine(QPointF(0.0, top + 5.5), QPointF(w, top + 5.5))
        painter.drawLine(QPointF(0.0, bottom - 5.5), QPointF(w, bottom - 5.5))

        if self._attacker_is_human:
            vermilion_pen = QPen(
                token_color("cutin-vermilion-light", alpha=int(round(190 * alpha))),
                1.2,
            )
            painter.setPen(vermilion_pen)
            painter.drawLine(QPointF(0.0, top + 8.5), QPointF(w, top + 8.5))
            painter.drawLine(QPointF(0.0, bottom - 8.5), QPointF(w, bottom - 8.5))

    def _draw_ink_accents(self, painter: QPainter, band_rect: QRectF, alpha: float) -> None:
        w = band_rect.width()
        bh = band_rect.height()
        cy = band_rect.center().y()

        # 斜めに走る墨筆一閃のテーパー帯
        slash = QPainterPath()
        slash.moveTo(w * 0.34, band_rect.bottom() + 4.0)
        slash.quadTo(w * 0.56, cy - (bh * 0.08), w * 0.96, band_rect.top() + (bh * 0.14))
        slash.lineTo(w * 0.98, band_rect.top() + (bh * 0.28))
        slash.quadTo(w * 0.60, cy + (bh * 0.12), w * 0.39, band_rect.bottom() + 4.0)
        slash.closeSubpath()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(token_color("cutin-ink-splash", alpha=int(round(135 * alpha))))
        painter.drawPath(slash)

        # 金箔一閃の極細アクセントライン
        accent_pen = QPen(
            token_color(
                "cutin-vermilion-light" if self._attacker_is_human else "cutin-gold-bright",
                alpha=int(round(125 * alpha)),
            ),
            1.4,
        )
        painter.setPen(accent_pen)
        painter.drawLine(
            QPointF(w * 0.40, band_rect.bottom() - (bh * 0.16)),
            QPointF(w * 0.94, band_rect.top() + (bh * 0.22)),
        )

        # 墨飛沫ドット
        painter.setPen(Qt.PenStyle.NoPen)
        for xr, yr, radius, base_a in _INK_SPLASH_SPECS:
            color = token_color("cutin-ink-splash", alpha=int(round(base_a * alpha)))
            painter.setBrush(color)
            cx = xr * w
            py = cy + (yr * bh)
            painter.drawEllipse(QPointF(cx, py), radius, radius * 0.85)

    def _draw_gold_shimmer(
        self,
        painter: QPainter,
        band_rect: QRectF,
        shimmer_u: float,
        alpha: float,
    ) -> None:
        w = band_rect.width()
        x_center = -120.0 + ((w + 240.0) * shimmer_u)
        shimmer = QLinearGradient(
            x_center - 80.0, band_rect.top(), x_center + 80.0, band_rect.bottom()
        )
        shimmer.setColorAt(0.0, token_color("cutin-gold-bright", alpha=0))
        shimmer.setColorAt(0.5, token_color("cutin-gold-bright", alpha=int(round(28 * alpha))))
        shimmer.setColorAt(1.0, token_color("cutin-gold-bright", alpha=0))
        painter.fillRect(band_rect, shimmer)

    def _draw_portrait_section(
        self,
        painter: QPainter,
        band_rect: QRectF,
        *,
        portrait_dx: float,
        alpha: float,
    ) -> None:
        w = band_rect.width()
        top = band_rect.top()
        bottom = band_rect.bottom()
        bh = band_rect.height()

        right_top_x = max(180.0, min(420.0, w * 0.40))
        right_bot_x = right_top_x - 36.0
        slant_poly = QPolygonF(
            [
                QPointF(-4.0, top),
                QPointF(right_top_x + max(0.0, portrait_dx * 0.35), top),
                QPointF(right_bot_x + max(0.0, portrait_dx * 0.35), bottom),
                QPointF(-4.0, bottom),
            ]
        )

        painter.save()
        clip_path = QPainterPath()
        clip_path.addPolygon(slant_poly)
        painter.setClipPath(clip_path)
        painter.setOpacity(max(0.0, min(1.0, alpha)))

        # 左端の隙間を防ぐため、ドリフト時も常に帯左端を覆う領域を確保する
        clip_right = right_top_x + max(0.0, portrait_dx * 0.35)
        if self._has_standing and not self._standing_pixmap.isNull():
            # 立ち絵背面の控えめな和紙調ハイライト
            bg_grad = QLinearGradient(0.0, top, clip_right, bottom)
            bg_grad.setColorAt(0.0, token_color("cutin-band-washi", alpha=210))
            bg_grad.setColorAt(1.0, token_color("cutin-band-bg", alpha=235))
            painter.fillRect(QRectF(0.0, top, clip_right, bh), bg_grad)

            # 立ち絵本体をスライド＆微動ドリフトさせる（退場最大 +28px でも左端隙間を防ぐ）
            draw_rect = QRectF(portrait_dx - 32.0, top, right_top_x + 48.0, bh)
            src_rect = _compute_portrait_source_rect(
                float(self._standing_pixmap.width()),
                float(self._standing_pixmap.height()),
                draw_rect.width(),
                draw_rect.height(),
            )
            painter.drawPixmap(draw_rect, self._standing_pixmap, src_rect)

            if self._attacker_is_human:
                # 人間の王手時は相手立ち絵へ控えめな緊迫暗調トーンを重ねる
                painter.fillRect(
                    QRectF(0.0, top, clip_right, bh), token_color("cutin-band-edge", alpha=95)
                )

            # 右端を帯背景へ自然に溶け込ませるフェード
            fade = QLinearGradient(clip_right - 68.0, top, clip_right, top)
            fade.setColorAt(0.0, token_color("cutin-band-bg", alpha=0))
            fade.setColorAt(1.0, token_color("cutin-band-bg", alpha=165))
            painter.fillRect(QRectF(0.0, top, clip_right, bh), fade)
        else:
            self._draw_portrait_fallback(
                painter,
                QRectF(0.0, top, clip_right, bh),
                content_dx=portrait_dx * 0.5,
            )

        painter.restore()

        # 屏風風の斜め金箔エッジライン
        edge_dx = max(0.0, portrait_dx * 0.35)
        edge_pen = QPen(
            token_color(
                "cutin-vermilion-light" if self._attacker_is_human else "cutin-gold",
                alpha=int(round(220 * alpha)),
            ),
            2.0,
        )
        painter.setPen(edge_pen)
        painter.drawLine(
            QPointF(right_top_x + edge_dx, top + 2.0),
            QPointF(right_bot_x + edge_dx, bottom - 2.0),
        )

    def _draw_portrait_fallback(
        self,
        painter: QPainter,
        rect: QRectF,
        *,
        content_dx: float = 0.0,
    ) -> None:
        """立ち絵欠損・標準キャラ時の和モダン円形枠＋駒モチーフ（☗/☖）フォールバック描画."""
        painter.fillRect(rect, token_color("cutin-band-washi", alpha=210))
        cx = rect.center().x() - 10.0 + content_dx
        cy = rect.center().y()
        ring_r = min(rect.width(), rect.height()) * 0.36

        painter.setPen(QPen(token_color("cutin-gold", alpha=130), 1.8))
        painter.setBrush(token_color("cutin-band-bg", alpha=180))
        painter.drawEllipse(QPointF(cx, cy), ring_r, ring_r)

        glyph = "☗" if self._attacker_is_human else "☖"
        font = self._brush_font(int(round(ring_r * 1.15)))
        painter.setFont(font)
        painter.setPen(
            token_color("cutin-vermilion-light" if self._attacker_is_human else "cutin-gold-bright")
        )
        painter.drawText(
            QRectF(cx - ring_r, cy - ring_r, ring_r * 2.0, ring_r * 2.0),
            Qt.AlignmentFlag.AlignCenter,
            glyph,
        )

    def _draw_typography_section(
        self,
        painter: QPainter,
        band_rect: QRectF,
        *,
        text_dx: float,
        text_scale: float,
        alpha: float,
        seal_scale: float,
    ) -> None:
        w = band_rect.width()
        bh = band_rect.height()
        cy = band_rect.center().y()
        area_left = max(180.0, min(420.0, w * 0.40))
        area_w = max(180.0, w - area_left)
        anchor_x = area_left + (area_w * 0.46) + text_dx
        anchor_y = cy - (bh * 0.04)

        main_px = int(round(max(52.0, min(94.0, bh * 0.56))))
        sub_px = int(round(max(13.0, min(18.0, bh * 0.11))))
        sub_text = self._resolve_subtitle_text()

        painter.save()
        painter.setOpacity(max(0.0, min(1.0, alpha)))
        painter.translate(anchor_x, anchor_y)
        painter.scale(text_scale, text_scale)

        font = self._brush_font(main_px)
        painter.setFont(font)
        text_rect = QRectF(-200.0, -main_px * 0.72, 400.0, main_px * 1.25)

        # 落ち影（右下に濃い墨影）
        painter.setPen(token_color("cutin-text-shadow", alpha=215))
        painter.drawText(
            text_rect.translated(4.5, 5.0),
            Qt.AlignmentFlag.AlignCenter,
            "王手",
        )
        # 微細な周囲縁取り
        for ox, oy in ((-1.8, 0.0), (1.8, 0.0), (0.0, -1.5), (0.0, 1.5)):
            painter.setPen(token_color("cutin-ink-splash", alpha=165))
            painter.drawText(text_rect.translated(ox, oy), Qt.AlignmentFlag.AlignCenter, "王手")
        # 本体（和紙生成り色）
        painter.setPen(token_color("cutin-text"))
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, "王手")

        # 朱印（落款）ワンポイント
        seal_size = max(24.0, min(36.0, bh * 0.21))
        seal_center = QPointF(main_px * 1.30, main_px * 0.22)
        self._draw_vermilion_seal(painter, seal_center, seal_size, seal_scale)

        # サブテキスト（攻撃側ラベル）
        sub_font = self._sub_font(sub_px)
        painter.setFont(sub_font)
        sub_rect = QRectF(-220.0, main_px * 0.44, 440.0, sub_px * 1.7)
        painter.setPen(token_color("cutin-text-shadow", alpha=180))
        painter.drawText(sub_rect.translated(1.5, 1.5), Qt.AlignmentFlag.AlignCenter, sub_text)
        painter.setPen(token_color("cutin-text-sub"))
        painter.drawText(sub_rect, Qt.AlignmentFlag.AlignCenter, sub_text)

        painter.restore()

    def _draw_vermilion_seal(
        self,
        painter: QPainter,
        center: QPointF,
        size: float,
        seal_scale: float,
    ) -> None:
        painter.save()
        painter.translate(center)
        painter.scale(seal_scale, seal_scale)
        half = size * 0.5
        rect = QRectF(-half, -half, size, size)

        painter.setBrush(token_color("cutin-vermilion", alpha=235))
        painter.setPen(QPen(token_color("cutin-text", alpha=185), 1.2))
        painter.drawRoundedRect(rect, 3.0, 3.0)

        # 内側のかすれ風細枠
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(token_color("cutin-vermilion-light", alpha=140), 0.9))
        painter.drawRoundedRect(rect.adjusted(2.5, 2.5, -2.5, -2.5), 1.5, 1.5)

        seal_char = "王" if self._attacker_is_human else "将"
        seal_font = self._brush_font(int(round(size * 0.62)))
        painter.setFont(seal_font)
        painter.setPen(token_color("cutin-text"))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, seal_char)
        painter.restore()

    def _resolve_subtitle_text(self) -> str:
        if self._attacker_is_human:
            return "あなたの王手"
        if self._persona is not None:
            name = self._persona.display_name.strip()
            if name:
                short_name = name if len(name) <= 14 else f"{name[:13]}…"
                return f"{short_name}の王手"
        return "AI エージェントの王手"
