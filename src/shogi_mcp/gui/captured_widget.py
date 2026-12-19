"""木目調駒台・持ち駒表示および選択ウィジェット (CN-PLAY-001, CN-PLAY-002, CN-PLAY-INV-001)."""

from __future__ import annotations

from functools import partial

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QFont, QFontMetricsF, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QWidget

from shogi_mcp.domain import HAND_PIECE_ORDER, CapturedPieces, PieceType
from shogi_mcp.gui.piece_renderer import draw_shogi_piece
from shogi_mcp.gui.theme import token_color


class HandPieceButton(QPushButton):
    """ミニ五角形駒アイコンと枚数バッジ（例: ×2）を描画する持ち駒選択ボタン."""

    def __init__(self, piece_type: PieceType, parent: QWidget | None = None) -> None:
        super().__init__("", parent)
        self._piece_type = piece_type
        self._count = 0
        self._selected = False

        self.setProperty("btnRole", "handPiece")
        self.setProperty("selected", "false")
        self.setFixedSize(46, 46)
        self.setVisible(False)

    @property
    def piece_type(self) -> PieceType:
        """このボタンが表す駒種を返す."""
        return self._piece_type

    @property
    def count(self) -> int:
        """現在の所持枚数を返す."""
        return self._count

    @property
    def badge_text(self) -> str:
        """2 枚以上のときに表示する枚数バッジ文字列（例: '×2'）を返す."""
        return f"×{self._count}" if self._count > 1 else ""

    @property
    def is_selected(self) -> bool:
        """現在選択中であれば True を返す."""
        return self._selected

    def sizeHint(self) -> QSize:
        """ミニ五角形駒とバッジが収まる推奨サイズを返す."""
        return QSize(46, 46)

    def set_state(
        self,
        count: int,
        *,
        selected: bool,
        interactive: bool,
    ) -> None:
        """所持枚数・選択状態・操作可否をまとめて更新する."""
        self._count = max(0, count)
        self._selected = selected and self._count > 0 and interactive
        visible = self._count > 0
        enabled = visible and interactive

        self.setVisible(visible)
        self.setEnabled(enabled)
        self.setCursor(Qt.CursorShape.PointingHandCursor if enabled else Qt.CursorShape.ArrowCursor)
        kanji = self._piece_type.kanji()
        label = f"{kanji} ×{self._count}" if self._count > 1 else kanji
        self.setAccessibleName(label)
        self.setToolTip(label if visible else "")
        self.setProperty("selected", "true" if self._selected else "false")
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        """選択状態タイル・ミニ五角形駒・枚数バッジを QPainter で描画する."""
        if self.width() <= 0 or self.height() <= 0:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        outer = QRectF(1.0, 1.0, float(self.width()) - 2.0, float(self.height()) - 2.0)
        hovered = self.underMouse() and self.isEnabled()
        pressed = self.isDown() and self.isEnabled()

        # 1. ボタンタイル背景（5 状態 + 選択中×ホバー分離）
        if self._selected:
            if pressed:
                bg_token = "accent-primary-pressed"
            elif hovered:
                bg_token = "hand-btn-selected-hover"
            else:
                bg_token = "hand-btn-selected"
            border_color = token_color("accent-primary-pressed")
            border_width = 2.0
        elif not self.isEnabled():
            bg_token = "hand-btn-bg"
            border_color = token_color("komadai-border", alpha=150)
            border_width = 1.0
        elif pressed:
            bg_token = "accent-secondary-pressed"
            border_color = token_color("komadai-border")
            border_width = 1.2
        elif hovered:
            bg_token = "hand-btn-hover"
            border_color = token_color("board-frame")
            border_width = 1.4
        else:
            bg_token = "hand-btn-bg"
            border_color = token_color("komadai-border", alpha=190)
            border_width = 1.0

        painter.setBrush(
            token_color(
                bg_token, alpha=215 if (not self.isEnabled() and not self._selected) else 255
            )
        )
        painter.setPen(QPen(border_color, border_width))
        painter.drawRoundedRect(outer, 6.0, 6.0)

        # 2. ミニ五角形黄楊風駒アイコン
        piece_bounds = outer.adjusted(3.5, 2.5, -3.5, -2.5)
        draw_shogi_piece(
            painter,
            piece_bounds,
            self._piece_type.kanji(),
            piece_type=self._piece_type,
            rotated=False,
            promoted=False,
            scale_override=0.90,
        )

        # 3. 枚数バッジ（2 枚以上のとき右下に pill 表示: 例 ×2）
        badge = self.badge_text
        if badge:
            badge_font = QFont("Yu Gothic UI")
            badge_font.setBold(True)
            badge_font.setPixelSize(10)
            painter.setFont(badge_font)
            fm = QFontMetricsF(badge_font)
            badge_w = max(18.0, fm.horizontalAdvance(badge) + 7.0)
            badge_h = 15.0
            badge_rect = QRectF(
                outer.right() - badge_w - 1.5,
                outer.bottom() - badge_h - 1.5,
                badge_w,
                badge_h,
            )
            painter.setPen(QPen(token_color("surface-panel", alpha=210), 1.0))
            painter.setBrush(token_color("hand-badge-bg"))
            painter.drawRoundedRect(badge_rect, badge_h * 0.5, badge_h * 0.5)
            painter.setPen(token_color("hand-badge-text"))
            painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, badge)


class CapturedPiecesWidget(QFrame):
    """木目調駒台上に持ち駒を表示し、人間の手番中のみ打ち駒選択を受け付けるウィジェット."""

    piece_selected = Signal(object)

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("panelRole", "komadai")
        self._interactive = False
        self._selected_piece: PieceType | None = None
        self._captured = CapturedPieces.empty()
        self._buttons: dict[PieceType, HandPieceButton] = {}

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 6)
        layout.setSpacing(6)

        self._title_label = QLabel(title, self)
        self._title_label.setProperty("labelRole", "komadaiTitle")
        layout.addWidget(self._title_label)

        self._empty_label = QLabel("なし", self)
        self._empty_label.setProperty("labelRole", "komadaiMuted")
        layout.addWidget(self._empty_label)

        for pt in HAND_PIECE_ORDER:
            btn = HandPieceButton(pt, self)
            btn.clicked.connect(partial(self._on_piece_clicked, pt))
            layout.addWidget(btn)
            self._buttons[pt] = btn

        layout.addStretch(1)

    @property
    def selected_piece(self) -> PieceType | None:
        """現在選択中の持ち駒種を返す."""
        return self._selected_piece

    def set_title(self, title: str) -> None:
        """持ち駒パネルの見出しを更新する."""
        self._title_label.setText(title)

    def update_captured(
        self,
        captured: CapturedPieces,
        *,
        interactive: bool,
    ) -> None:
        """持ち駒表示と操作可否を更新する."""
        self._captured = captured
        self._interactive = interactive
        if not interactive or (
            self._selected_piece is not None and captured.count(self._selected_piece) <= 0
        ):
            self._selected_piece = None

        self._empty_label.setVisible(captured.is_empty())
        for pt, btn in self._buttons.items():
            cnt = captured.count(pt)
            btn.set_state(
                cnt,
                selected=(self._selected_piece is pt),
                interactive=interactive,
            )

    def clear_selection(self) -> None:
        """持ち駒の選択状態を解除する."""
        if self._selected_piece is None:
            return
        self._selected_piece = None
        for pt, btn in self._buttons.items():
            btn.set_state(
                self._captured.count(pt),
                selected=False,
                interactive=self._interactive,
            )

    def button_for(self, piece_type: PieceType) -> HandPieceButton:
        """指定駒種の持ち駒ボタンを返す."""
        return self._buttons[piece_type]

    def _on_piece_clicked(self, piece_type: PieceType) -> None:
        if not self._interactive or self._captured.count(piece_type) <= 0:
            return
        if self._selected_piece is piece_type:
            self._selected_piece = None
        else:
            self._selected_piece = piece_type
        for pt, btn in self._buttons.items():
            btn.set_state(
                self._captured.count(pt),
                selected=(self._selected_piece is pt),
                interactive=self._interactive,
            )
        self.piece_selected.emit(self._selected_piece)
