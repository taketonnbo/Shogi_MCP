"""対局画面上へ重ねて表示する終局リザルトオーバーレイ (CN-PLAY-006)."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QKeyEvent, QMouseEvent, QPainter, QPaintEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from shogi_mcp.domain import GameResult, Turn
from shogi_mcp.gui.theme import token_color


def format_overlay_headline_ja(result: GameResult, *, human_turn: Turn) -> str:
    """終局リザルトオーバーレイ用の勝敗見出し文字列を整形する."""
    if result.winner is None:
        return f"引き分け（{result.reason.display_ja}）"
    winner_side = result.winner.display_ja
    if result.winner is human_turn:
        return f"あなたの勝ち！（{winner_side}勝利）"
    return f"AI エージェントの勝ち（{winner_side}勝利）"


class GameOverOverlay(QWidget):
    """終局時に対局画面へ半透明暗幕と中央リザルトカードを重ねて表示するオーバーレイ.

    - `game_view` の子ウィジェットとして管理し、親リサイズ時に全面へ追従する。
    - アクションは「もう一度対局する」「閉じる」「ホームへ戻る」のミニマル構成とする。
    """

    rematch_requested = Signal()
    dismiss_requested = Signal()
    home_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setVisible(False)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 24)
        root.addStretch(1)

        center_row = QHBoxLayout()
        center_row.addStretch(1)

        self.card = QFrame(self)
        self.card.setProperty("panelRole", "overlayCard")
        self.card.setMinimumWidth(360)
        self.card.setMaximumWidth(460)
        card_layout = QVBoxLayout(self.card)
        card_layout.setContentsMargins(28, 24, 28, 24)
        card_layout.setSpacing(14)

        badge_row = QHBoxLayout()
        badge_row.addStretch(1)
        self.badge_label = QLabel("終局", self.card)
        self.badge_label.setProperty("badgeRole", "gameOver")
        badge_row.addWidget(self.badge_label)
        badge_row.addStretch(1)
        card_layout.addLayout(badge_row)

        self.headline_label = QLabel("", self.card)
        self.headline_label.setProperty("labelRole", "overlayTitle")
        self.headline_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.headline_label.setWordWrap(True)
        card_layout.addWidget(self.headline_label)

        meta_card = QFrame(self.card)
        meta_card.setProperty("panelRole", "overlayMeta")
        meta_layout = QVBoxLayout(meta_card)
        meta_layout.setContentsMargins(16, 10, 16, 10)
        meta_layout.setSpacing(4)

        self.reason_label = QLabel("", meta_card)
        self.reason_label.setProperty("labelRole", "overlaySubtitle")
        self.reason_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        meta_layout.addWidget(self.reason_label)

        self.move_count_label = QLabel("", meta_card)
        self.move_count_label.setProperty("labelRole", "overlaySubtitle")
        self.move_count_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        meta_layout.addWidget(self.move_count_label)
        card_layout.addWidget(meta_card)

        self.rematch_button = QPushButton("もう一度対局する", self.card)
        self.rematch_button.setProperty("btnRole", "primary")
        self.rematch_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.rematch_button.setMinimumHeight(42)
        self.rematch_button.clicked.connect(self.rematch_requested.emit)
        card_layout.addWidget(self.rematch_button)

        sub_actions = QHBoxLayout()
        sub_actions.setSpacing(10)

        self.close_button = QPushButton("閉じる", self.card)
        self.close_button.setProperty("btnRole", "secondary")
        self.close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_button.setMinimumHeight(36)
        self.close_button.clicked.connect(self._on_close_clicked)
        sub_actions.addWidget(self.close_button, 1)

        self.home_button = QPushButton("ホームへ戻る", self.card)
        self.home_button.setProperty("btnRole", "secondary")
        self.home_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.home_button.setMinimumHeight(36)
        self.home_button.clicked.connect(self._on_home_clicked)
        sub_actions.addWidget(self.home_button, 1)

        card_layout.addLayout(sub_actions)

        center_row.addWidget(self.card)
        center_row.addStretch(1)
        root.addLayout(center_row)
        root.addStretch(1)

        if parent is not None:
            parent.installEventFilter(self)
            self.sync_to_parent()

    def sync_to_parent(self) -> None:
        """親コンテナ（`game_view`）の全面サイズへ自身のジオメトリを追従させる."""
        parent = self.parentWidget()
        if parent is not None:
            self.setGeometry(parent.rect())

    def show_result(
        self,
        result: GameResult,
        *,
        human_turn: Turn,
        move_count: int,
    ) -> None:
        """勝敗見出し・終局理由・総手数を設定してオーバーレイを前面表示する."""
        self.headline_label.setText(format_overlay_headline_ja(result, human_turn=human_turn))
        self.reason_label.setText(f"終局理由: {result.reason.display_ja}")
        self.move_count_label.setText(f"総手数: {move_count}手")
        self.sync_to_parent()
        self.setVisible(True)
        self.raise_()
        if self.isVisible():
            self.setFocus(Qt.FocusReason.PopupFocusReason)

    def dismiss(self) -> None:
        """オーバーレイを非表示にする."""
        self.setVisible(False)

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
        """セマンティックトークン `surface-overlay` を用いて半透明バックドロップを描画する."""
        painter = QPainter(self)
        painter.fillRect(self.rect(), token_color("surface-overlay", alpha=145))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        """暗幕領域のクリックが背面ウィジェットへ貫通しないよう吸収する."""
        event.accept()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Escape キー押下でオーバーレイを閉じる."""
        if event.key() == Qt.Key.Key_Escape:
            self._on_close_clicked()
            event.accept()
            return
        super().keyPressEvent(event)

    def _on_close_clicked(self) -> None:
        self.dismiss()
        self.dismiss_requested.emit()

    def _on_home_clicked(self) -> None:
        self.dismiss()
        self.home_requested.emit()
