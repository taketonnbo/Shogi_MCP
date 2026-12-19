"""新規対局の先手・後手および対局相手キャラクター選択ダイアログ (CN-PLAY-005)."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from shogi_mcp.application import (
    DEFAULT_STRENGTH_LEVEL,
    PersonaSettings,
    PersonaSettingsStore,
    StrengthLevel,
)
from shogi_mcp.domain import Turn
from shogi_mcp.gui.persona_assets import PersonaAssetLoader
from shogi_mcp.gui.persona_selector_widget import PersonaSelectorWidget
from shogi_mcp.gui.strength_selector_widget import StrengthSelectorWidget


class NewGameDialog(QDialog):
    """新規対局開始時に人間の先手／後手および対局相手キャラクターを選択するモーダルダイアログ."""

    def __init__(
        self,
        *,
        default_turn: Turn = Turn.SENTE,
        initial_persona_settings: PersonaSettings | None = None,
        persona_store: PersonaSettingsStore | None = None,
        asset_loader: PersonaAssetLoader | None = None,
        initial_strength_level: StrengthLevel = DEFAULT_STRENGTH_LEVEL,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("新規対局の開始")
        self.setModal(True)
        self.setProperty("dialogRole", "modal")
        self.setMinimumWidth(560)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        turn_heading = QLabel("あなたの担当手番を選択してください。", self)
        turn_heading.setProperty("labelRole", "sectionTitle")
        layout.addWidget(turn_heading)

        self.sente_radio = QRadioButton("先手（あなたが初手を指す）", self)
        self.gote_radio = QRadioButton("後手（AI エージェントが初手を指す）", self)
        if default_turn is Turn.GOTE:
            self.gote_radio.setChecked(True)
        else:
            self.sente_radio.setChecked(True)

        layout.addWidget(self.sente_radio)
        layout.addWidget(self.gote_radio)

        persona_heading = QLabel("対局相手を選択", self)
        persona_heading.setProperty("labelRole", "sectionTitle")
        layout.addWidget(persona_heading)

        self._persona_store = persona_store
        self.persona_selector = PersonaSelectorWidget(
            initial_settings=initial_persona_settings,
            persona_store=persona_store,
            asset_loader=asset_loader,
            compact=True,
            defer_store_writes=True,
            parent=self,
        )
        layout.addWidget(self.persona_selector)

        strength_row = QHBoxLayout()
        strength_row.setSpacing(10)
        strength_heading = QLabel("AI の強さ", self)
        strength_heading.setProperty("labelRole", "sectionTitle")
        strength_row.addWidget(strength_heading)
        self.strength_selector = StrengthSelectorWidget(
            initial_level=initial_strength_level,
            compact=True,
            parent=self,
        )
        strength_row.addWidget(self.strength_selector)
        strength_row.addStretch(1)
        layout.addLayout(strength_row)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.start_button = QPushButton("対局開始", self)
        self.start_button.setProperty("btnRole", "primary")
        self.start_button.clicked.connect(self.accept)

        self.cancel_button = QPushButton("キャンセル", self)
        self.cancel_button.setProperty("btnRole", "secondary")
        self.cancel_button.clicked.connect(self.reject)

        btn_row.addWidget(self.start_button)
        btn_row.addWidget(self.cancel_button)
        layout.addLayout(btn_row)

    @property
    def selected_human_turn(self) -> Turn:
        """選択されている人間の担当手番を返す."""
        return Turn.GOTE if self.gote_radio.isChecked() else Turn.SENTE

    @property
    def selected_persona_settings(self) -> PersonaSettings:
        """選択・編集されているキャラクター設定を返す."""
        return self.persona_selector.settings

    @property
    def selected_strength_level(self) -> StrengthLevel:
        """選択されている AI の強さレベルを返す."""
        return self.strength_selector.strength_level

    @property
    def has_staged_persona_images(self) -> bool:
        """未コミットのカスタム立ち絵・アイコン変更がある場合は True を返す."""
        return self.persona_selector.has_staged_images

    def commit_staged_persona_images(
        self,
        store: PersonaSettingsStore | None = None,
    ) -> PersonaSettings:
        """ダイアログ確定後にステージング済みカスタム画像を永続化ストアへ反映する."""
        return self.persona_selector.commit_staged_images(
            store if store is not None else self._persona_store
        )

    @classmethod
    def ask(cls, parent: QWidget | None, *, default_turn: Turn = Turn.SENTE) -> Turn | None:
        """ダイアログを表示し、開始確定時は選択手番・キャンセル時は None を返す."""
        dialog = cls(default_turn=default_turn, parent=parent)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            return dialog.selected_human_turn
        return None

    @classmethod
    def ask_with_persona(
        cls,
        parent: QWidget | None,
        *,
        default_turn: Turn = Turn.SENTE,
        initial_persona_settings: PersonaSettings | None = None,
        persona_store: PersonaSettingsStore | None = None,
        asset_loader: PersonaAssetLoader | None = None,
    ) -> tuple[Turn, PersonaSettings] | None:
        """ダイアログを表示し、確定時は (選択手番, キャラクター設定)・キャンセル時は None を返す."""
        dialog = cls(
            default_turn=default_turn,
            initial_persona_settings=initial_persona_settings,
            persona_store=persona_store,
            asset_loader=asset_loader,
            parent=parent,
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            committed = dialog.commit_staged_persona_images(persona_store)
            return (dialog.selected_human_turn, committed)
        return None
