"""振り返り開始前のミニ選択モーダル（アドバイザー＆視点選択・案 B）."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from shogi_mcp.application import (
    PERSONA_ID_ALICE,
    PERSONA_ID_CUSTOM,
    PERSONA_ID_DEFAULT,
    PERSONA_ID_KANADE,
    PERSONA_ID_SEBASTIAN,
    AgentPersona,
    PersonaSettings,
    build_custom_persona,
    get_preset_persona,
)
from shogi_mcp.domain import PersonaExpression, Turn
from shogi_mcp.gui.mcp_status_widget import refresh_widget_style
from shogi_mcp.gui.persona_assets import PersonaAssetLoader

_OPTION_ICON_PX = 28
_ADVISOR_ORDER: tuple[str, ...] = (
    PERSONA_ID_ALICE,
    PERSONA_ID_SEBASTIAN,
    PERSONA_ID_KANADE,
    PERSONA_ID_CUSTOM,
    PERSONA_ID_DEFAULT,
)
_ADVISOR_TAGLINES: dict[str, str] = {
    PERSONA_ID_ALICE: "名門・白鷺家の令嬢",
    PERSONA_ID_SEBASTIAN: "白鷺家の老執事",
    PERSONA_ID_KANADE: "アリスのライバル",
    PERSONA_ID_CUSTOM: "設定中のカスタム",
    PERSONA_ID_DEFAULT: "キャラ設定なし",
}


def _is_custom_configured(settings: PersonaSettings) -> bool:
    custom = settings.custom
    return bool(
        custom.display_name.strip()
        or custom.profile_text.strip()
        or custom.standing_image_path
        or custom.avatar_image_path
    )


def build_review_advisor_map(settings: PersonaSettings) -> dict[str, AgentPersona]:
    """振り返りモーダルで選択可能なアドバイザー一覧辞書を構築する."""
    personas: dict[str, AgentPersona] = {
        PERSONA_ID_ALICE: get_preset_persona(PERSONA_ID_ALICE),
        PERSONA_ID_SEBASTIAN: get_preset_persona(PERSONA_ID_SEBASTIAN),
        PERSONA_ID_KANADE: get_preset_persona(PERSONA_ID_KANADE),
        PERSONA_ID_DEFAULT: get_preset_persona(PERSONA_ID_DEFAULT),
    }
    if _is_custom_configured(settings):
        personas[PERSONA_ID_CUSTOM] = build_custom_persona(settings.custom)
    return personas


def _format_start_button_label(persona: AgentPersona) -> str:
    if persona.persona_id == PERSONA_ID_DEFAULT or not persona.has_roleplay_instruction:
        return "振り返りを開始"
    short = persona.display_name.split("・", 1)[0].strip() or persona.display_name
    return f"{short}と振り返る"


class ReviewSetupDialog(QDialog):
    """振り返り画面へ入る前にアドバイザーと視点（先手/後手）を確定するモーダル."""

    def __init__(
        self,
        *,
        match_title: str,
        move_count: int,
        persona_settings: PersonaSettings,
        initial_persona: AgentPersona,
        initial_turn: Turn,
        asset_loader: PersonaAssetLoader | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("振り返りの準備")
        self.setModal(True)
        self.setMinimumWidth(420)

        self._asset_loader = asset_loader if asset_loader is not None else PersonaAssetLoader()
        self._personas = build_review_advisor_map(persona_settings)
        if initial_persona.is_custom and PERSONA_ID_CUSTOM not in self._personas:
            self._personas[PERSONA_ID_CUSTOM] = initial_persona
        self._selected_persona_id = (
            initial_persona.persona_id
            if initial_persona.persona_id in self._personas
            else PERSONA_ID_DEFAULT
        )
        self._selected_turn: Turn = initial_turn

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        title = QLabel("振り返りの準備", self)
        title.setProperty("labelRole", "sectionTitle")
        root.addWidget(title)

        summary_text = f"「{match_title}」（{move_count}手）を誰と振り返りますか？"
        self.summary_label = QLabel(summary_text, self)
        self.summary_label.setProperty("labelRole", "muted")
        self.summary_label.setWordWrap(True)
        root.addWidget(self.summary_label)

        # アドバイザー選択
        advisor_caption = QLabel("アドバイザー", self)
        advisor_caption.setProperty("labelRole", "cardCaption")
        root.addWidget(advisor_caption)

        advisor_frame = QFrame(self)
        advisor_frame.setProperty("panelRole", "reviewAdvisorPopover")
        advisor_grid = QGridLayout(advisor_frame)
        advisor_grid.setContentsMargins(10, 10, 10, 10)
        advisor_grid.setSpacing(8)
        self.advisor_buttons: dict[str, QPushButton] = {}
        for idx, pid in enumerate(_ADVISOR_ORDER):
            btn = QPushButton("", advisor_frame)
            btn.setProperty("btnRole", "reviewAdvisorOption")
            btn.setProperty("selected", "false")
            btn.setIconSize(QSize(_OPTION_ICON_PX, _OPTION_ICON_PX))
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(
                lambda _checked=False, target_id=pid: self.select_advisor(target_id)
            )
            advisor_grid.addWidget(btn, idx // 2, idx % 2)
            self.advisor_buttons[pid] = btn
        root.addWidget(advisor_frame)

        # 視点選択
        turn_caption = QLabel("振り返る視点", self)
        turn_caption.setProperty("labelRole", "cardCaption")
        root.addWidget(turn_caption)

        turn_segment = QFrame(self)
        turn_segment.setProperty("panelRole", "filterSegmentGroup")
        turn_layout = QHBoxLayout(turn_segment)
        turn_layout.setContentsMargins(3, 3, 3, 3)
        turn_layout.setSpacing(4)
        self.turn_buttons: dict[Turn, QPushButton] = {}
        for turn_opt, label in ((Turn.SENTE, "☗ 先手視点"), (Turn.GOTE, "☖ 後手視点")):
            tbtn = QPushButton(label, turn_segment)
            tbtn.setProperty("btnRole", "filterSegment")
            tbtn.setProperty("selected", "false")
            tbtn.setCursor(Qt.CursorShape.PointingHandCursor)
            tbtn.clicked.connect(lambda _checked=False, t=turn_opt: self.select_turn(t))
            turn_layout.addWidget(tbtn, 1)
            self.turn_buttons[turn_opt] = tbtn
        root.addWidget(turn_segment)

        # アクションボタン
        actions = QHBoxLayout()
        actions.setContentsMargins(0, 4, 0, 0)
        actions.setSpacing(8)
        actions.addStretch(1)

        self.cancel_button = QPushButton("キャンセル", self)
        self.cancel_button.setProperty("btnRole", "secondary")
        self.cancel_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_button.clicked.connect(self.reject)
        actions.addWidget(self.cancel_button)

        self.start_button = QPushButton("", self)
        self.start_button.setProperty("btnRole", "primary")
        self.start_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.start_button.setDefault(True)
        self.start_button.clicked.connect(self.accept)
        actions.addWidget(self.start_button)
        root.addLayout(actions)

        self._refresh_ui()

    @property
    def selected_persona(self) -> AgentPersona:
        """選択中のアドバイザーキャラクターを返す."""
        return self._personas[self._selected_persona_id]

    @property
    def selected_turn(self) -> Turn:
        """選択中の振り返り視点（先手／後手）を返す."""
        return self._selected_turn

    def select_advisor(self, persona_id: str) -> bool:
        """指定 ID のアドバイザーを選択状態にする."""
        if persona_id not in self._personas:
            return False
        self._selected_persona_id = persona_id
        self._refresh_ui()
        return True

    def select_turn(self, turn: Turn) -> None:
        """振り返る視点（先手／後手）を選択状態にする."""
        self._selected_turn = turn
        self._refresh_ui()

    def _refresh_ui(self) -> None:
        for pid, btn in self.advisor_buttons.items():
            persona = self._personas.get(pid)
            tagline = _ADVISOR_TAGLINES.get(pid, "")
            if persona is None:
                btn.setEnabled(False)
                btn.setIcon(QIcon())
                btn.setText("カスタム（未設定）")
                btn.setProperty("selected", "false")
                btn.setToolTip("ホーム画面でカスタムキャラを作成すると選択できます")
            else:
                btn.setEnabled(True)
                pixmap = self._asset_loader.load_avatar_pixmap(
                    persona,
                    diameter=_OPTION_ICON_PX,
                    expression=PersonaExpression.NORMAL,
                )
                btn.setIcon(QIcon(pixmap))
                short_name = (
                    persona.display_name
                    if len(persona.display_name) <= 10
                    else f"{persona.display_name[:9]}…"
                )
                btn.setText(f"{short_name}\n{tagline}" if tagline else short_name)
                is_selected = pid == self._selected_persona_id
                btn.setProperty("selected", "true" if is_selected else "false")
                btn.setToolTip(
                    f"{persona.display_name} — {tagline}" if tagline else persona.display_name
                )
            refresh_widget_style(btn)

        for turn_opt, tbtn in self.turn_buttons.items():
            tbtn.setProperty("selected", "true" if turn_opt is self._selected_turn else "false")
            refresh_widget_style(tbtn)

        self.start_button.setText(_format_start_button_label(self.selected_persona))
