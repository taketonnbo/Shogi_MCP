"""対局相手キャラクターの閲覧専用プロフィールモーダル (#64).

厳守ポリシー:
- 閲覧専用とし、モーダル内にキャラクター切替・編集 UI を一切配置しない。
- 「プリセット」表記および LLM 向け内部プロンプト（`instruction_prompt`）は一切表示しない。
- 表示要素は「立ち絵」「キャラクター名（＋一言肩書き）」「キャラクター紹介文」「閉じるボタン」のみ。
"""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from shogi_mcp.application import AgentPersona
from shogi_mcp.gui.mcp_status_widget import refresh_widget_style
from shogi_mcp.gui.persona_assets import PersonaAssetLoader

_STANDING_DISPLAY_SIZE = QSize(220, 294)


class PersonaProfileDialog(QDialog):
    """チャット丸形アイコンクリック時に開く閲覧専用キャラクタープロフィールモーダル."""

    def __init__(
        self,
        persona: AgentPersona,
        *,
        asset_loader: PersonaAssetLoader | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._asset_loader = asset_loader if asset_loader is not None else PersonaAssetLoader()
        self._persona = persona

        self.setModal(True)
        self.setProperty("dialogRole", "modal")
        self.setMinimumSize(560, 380)
        self.resize(600, 410)

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 18)
        root.setSpacing(16)

        # 和モダン 2 カラム構成（左: 立ち絵 / 右: キャラクター名・肩書き・紹介文）
        body_row = QHBoxLayout()
        body_row.setSpacing(20)

        standing_frame = QFrame(self)
        standing_frame.setProperty("panelRole", "personaProfileStanding")
        standing_layout = QVBoxLayout(standing_frame)
        standing_layout.setContentsMargins(10, 10, 10, 10)
        standing_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.standing_label = QLabel(standing_frame)
        self.standing_label.setFixedSize(_STANDING_DISPLAY_SIZE)
        self.standing_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        standing_layout.addWidget(self.standing_label)
        body_row.addWidget(standing_frame, 0, Qt.AlignmentFlag.AlignTop)

        right_col = QVBoxLayout()
        right_col.setSpacing(10)

        self.name_label = QLabel("", self)
        self.name_label.setProperty("labelRole", "personaProfileTitle")
        self.name_label.setTextFormat(Qt.TextFormat.PlainText)
        self.name_label.setWordWrap(True)
        right_col.addWidget(self.name_label)

        self.subtitle_label = QLabel("", self)
        self.subtitle_label.setProperty("labelRole", "personaSubtitle")
        self.subtitle_label.setTextFormat(Qt.TextFormat.PlainText)
        self.subtitle_label.setWordWrap(True)
        right_col.addWidget(self.subtitle_label)

        self.profile_scroll = QScrollArea(self)
        self.profile_scroll.setProperty("scrollRole", "personaProfileScroll")
        self.profile_scroll.setWidgetResizable(True)
        self.profile_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.profile_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        scroll_body = QWidget(self.profile_scroll)
        scroll_layout = QVBoxLayout(scroll_body)
        scroll_layout.setContentsMargins(0, 4, 6, 4)
        scroll_layout.setSpacing(0)

        self.profile_label = QLabel("", scroll_body)
        self.profile_label.setProperty("labelRole", "personaProfileBody")
        self.profile_label.setWordWrap(True)
        self.profile_label.setTextFormat(Qt.TextFormat.PlainText)
        self.profile_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.profile_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        scroll_layout.addWidget(self.profile_label)
        scroll_layout.addStretch(1)

        self.profile_scroll.setWidget(scroll_body)
        right_col.addWidget(self.profile_scroll, 1)

        body_row.addLayout(right_col, 1)
        root.addLayout(body_row, 1)

        # フッター: 「閉じる」ボタンのみ（閲覧専用）
        footer_row = QHBoxLayout()
        footer_row.addStretch(1)
        self.close_button = QPushButton("閉じる", self)
        self.close_button.setProperty("btnRole", "primary")
        self.close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_button.clicked.connect(self.accept)
        footer_row.addWidget(self.close_button)
        root.addLayout(footer_row)

        self.update_persona(persona)

    @property
    def persona(self) -> AgentPersona:
        """現在表示中の `AgentPersona` を返す."""
        return self._persona

    def update_persona(self, persona: AgentPersona) -> None:
        """表示対象の立ち絵・キャラクター名・肩書き・紹介文を同期更新する."""
        self._persona = persona
        self.setWindowTitle(f"{persona.display_name} — プロフィール")
        self.name_label.setText(persona.display_name)
        self.subtitle_label.setText(persona.subtitle)
        self.subtitle_label.setVisible(bool(persona.subtitle.strip()))

        profile_text = persona.profile_text.strip()
        if profile_text:
            self.profile_label.setText(profile_text)
            self.profile_label.setProperty("labelRole", "personaProfileBody")
        else:
            self.profile_label.setText("キャラクター紹介文は設定されていません。")
            self.profile_label.setProperty("labelRole", "muted")
        refresh_widget_style(self.profile_label)

        standing_pixmap = self._asset_loader.load_standing_pixmap(
            persona,
            _STANDING_DISPLAY_SIZE,
        )
        self.standing_label.setPixmap(standing_pixmap)
        self.profile_scroll.verticalScrollBar().setValue(0)
