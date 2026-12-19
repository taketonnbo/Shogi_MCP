"""AI 強さレベル（梅・竹・松）選択ウィジェット (CN-PLAY-008, CN-PLAY-INV-004, CN-ENG-005)."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QWidget,
)

from shogi_mcp.application import (
    ALL_STRENGTH_LEVELS,
    DEFAULT_STRENGTH_LEVEL,
    StrengthLevel,
)
from shogi_mcp.gui.mcp_status_widget import refresh_widget_style

_CARD_CAPTIONS: dict[StrengthLevel, str] = {
    StrengthLevel.UME: "梅（初級）\nやさしく楽しく指せる",
    StrengthLevel.TAKE: "竹（中級）\n標準バランス（おすすめ）",
    StrengthLevel.MATSU: "松（上級）\n深い読みで手応え十分",
}


class StrengthSelectorWidget(QWidget):
    """AI の強さレベル（梅・竹・松）を 1 クリックで選択・表示するウィジェット.

    - `compact=False`: ホーム画面向けの 3 枚カード形式（ラベル＋特徴説明付き）
    - `compact=True`: 対局画面スリムヘッダー・ダイアログ向けのコンパクト 3 段セグメント形式
    """

    strength_level_changed = Signal(object)

    def __init__(
        self,
        *,
        initial_level: StrengthLevel = DEFAULT_STRENGTH_LEVEL,
        compact: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._compact = compact
        self._level: StrengthLevel = StrengthLevel.from_raw(
            initial_level,
            default=DEFAULT_STRENGTH_LEVEL,
        )
        self._buttons: dict[StrengthLevel, QPushButton] = {}

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        if compact:
            self.segment_frame = QFrame(self)
            self.segment_frame.setProperty("panelRole", "strengthSegment")
            seg_layout = QHBoxLayout(self.segment_frame)
            seg_layout.setContentsMargins(4, 2, 3, 2)
            seg_layout.setSpacing(1)

            self.prefix_label = QLabel("強さ", self.segment_frame)
            self.prefix_label.setProperty("labelRole", "strengthPrefix")
            seg_layout.addWidget(self.prefix_label)

            for level in ALL_STRENGTH_LEVELS:
                btn = QPushButton(level.short_ja, self.segment_frame)
                btn.setProperty("btnRole", "strengthSeg")
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.setToolTip(f"AI の強さ — {level.label_ja}: {level.description_ja}")
                btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
                btn.setMinimumWidth(24)
                btn.clicked.connect(lambda _checked=False, lv=level: self._on_button_clicked(lv))
                seg_layout.addWidget(btn)
                self._buttons[level] = btn

            root.addWidget(self.segment_frame)
        else:
            self.segment_frame = QFrame(self)
            self.segment_frame.setFrameShape(QFrame.Shape.NoFrame)
            card_row = QHBoxLayout(self.segment_frame)
            card_row.setContentsMargins(0, 0, 0, 0)
            card_row.setSpacing(10)

            self.prefix_label = QLabel("", self.segment_frame)
            self.prefix_label.setVisible(False)

            for level in ALL_STRENGTH_LEVELS:
                btn = QPushButton(_CARD_CAPTIONS[level], self.segment_frame)
                btn.setProperty("btnRole", "strengthCard")
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.setMinimumHeight(64)
                btn.setToolTip(f"{level.label_ja}: {level.description_ja}")
                btn.clicked.connect(lambda _checked=False, lv=level: self._on_button_clicked(lv))
                card_row.addWidget(btn, 1)
                self._buttons[level] = btn

            root.addWidget(self.segment_frame, 1)

        self._apply_selection_style()

    @property
    def strength_level(self) -> StrengthLevel:
        """現在選択されている強さレベルを返す."""
        return self._level

    @property
    def compact(self) -> bool:
        """コンパクトセグメント表示かどうかを返す."""
        return self._compact

    def button_for(self, level: StrengthLevel) -> QPushButton:
        """指定レベルのボタンウィジェットを返す（テスト・アクセシビリティ用）."""
        return self._buttons[level]

    def set_strength_level(self, level: StrengthLevel | str, *, emit: bool = False) -> None:
        """選択中の強さレベルを更新する（既定ではシグナルを再送出しない）."""
        resolved = StrengthLevel.from_raw(level, default=DEFAULT_STRENGTH_LEVEL)
        changed = resolved is not self._level
        self._level = resolved
        self._apply_selection_style()
        if emit and changed:
            self.strength_level_changed.emit(self._level)

    def _on_button_clicked(self, level: StrengthLevel) -> None:
        if level is self._level:
            return
        self._level = level
        self._apply_selection_style()
        self.strength_level_changed.emit(self._level)

    def _apply_selection_style(self) -> None:
        for lv, btn in self._buttons.items():
            btn.setProperty("selected", "true" if lv is self._level else "false")
            refresh_widget_style(btn)
