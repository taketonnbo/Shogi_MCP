"""ホーム画面・新規対局ダイアログ共通のキャラクター選択ウィジェット (#63).

UI 表示ポリシー（厳守）:
- UI 上のどこにも LLM 向け内部プロンプトや「プリセット」文言を露出させない。
- アリス・セバスチャン・かなで・標準選択時は、立ち絵サムネイルと
  確定キャラクター紹介文のみを表示する。
- カスタム選択時は、立ち絵画像 1 枚の選択→丸形アイコントリミングダイアログ起動と、
  キャラクター名・設定テキストの自由記述を提供する。
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QIcon, QImage, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from shogi_mcp.application import (
    ALL_PERSONA_IDS,
    DEFAULT_VOICE_ID,
    DEFAULT_VOICE_SPEED,
    MAX_VOICE_SPEED,
    MIN_VOICE_SPEED,
    PERSONA_ID_ALICE,
    PERSONA_ID_CUSTOM,
    PERSONA_ID_DEFAULT,
    PERSONA_ID_KANADE,
    PERSONA_ID_SEBASTIAN,
    AgentPersona,
    AvatarCropRect,
    CustomPersonaConfig,
    PersonaSettings,
    PersonaSettingsStore,
    build_custom_persona,
    clamp_voice_speed,
    get_default_persona,
    get_preset_persona,
    normalize_voice_id,
)
from shogi_mcp.audio.tts_backend import JAPANESE_VOICE_OPTIONS
from shogi_mcp.gui.avatar_crop_dialog import AvatarCropDialog
from shogi_mcp.gui.mcp_status_widget import refresh_widget_style
from shogi_mcp.gui.persona_assets import (
    PersonaAssetLoader,
    qimage_to_png_bytes,
    render_circular_avatar_image,
)

ImageFilePicker = Callable[[QWidget], str | None]
CropDialogRunner = Callable[
    [QWidget, QImage, AvatarCropRect],
    tuple[AvatarCropRect, QImage] | None,
]

_IMAGE_FILE_FILTER = "画像ファイル (*.png *.jpg *.jpeg *.webp *.bmp)"
_SUPPORTED_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp"})

_CARD_SHORT_LABELS: dict[str, str] = {
    PERSONA_ID_ALICE: "アリス",
    PERSONA_ID_SEBASTIAN: "セバスチャン",
    PERSONA_ID_KANADE: "かなで",
    PERSONA_ID_CUSTOM: "カスタム",
    PERSONA_ID_DEFAULT: "標準",
}


def _default_image_file_picker(parent: QWidget) -> str | None:
    path_str, _ = QFileDialog.getOpenFileName(
        parent,
        "立ち絵画像を選択",
        "",
        _IMAGE_FILE_FILTER,
    )
    return path_str.strip() or None


def _default_crop_dialog_runner(
    parent: QWidget,
    source_image: QImage,
    initial_crop: AvatarCropRect,
) -> tuple[AvatarCropRect, QImage] | None:
    dialog = AvatarCropDialog(source_image, initial_crop=initial_crop, parent=parent)
    if dialog.exec() == QDialog.DialogCode.Accepted and dialog.cropped_avatar_image is not None:
        return (dialog.current_crop, dialog.cropped_avatar_image)
    return None


class PersonaSelectorWidget(QWidget):
    """5 択キャラクター選択カードと詳細／カスタム編集パネルを統合したウィジェット."""

    settings_changed = Signal(object)
    voice_preview_requested = Signal(str, float)

    def __init__(
        self,
        *,
        initial_settings: PersonaSettings | None = None,
        persona_store: PersonaSettingsStore | None = None,
        asset_loader: PersonaAssetLoader | None = None,
        image_file_picker: ImageFilePicker | None = None,
        crop_dialog_runner: CropDialogRunner | None = None,
        compact: bool = False,
        defer_store_writes: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._store = persona_store
        self._defer_store_writes = defer_store_writes
        self._staged_standing_source: Path | None = None
        self._staged_avatar_image: QImage | None = None
        self._asset_loader = asset_loader if asset_loader is not None else PersonaAssetLoader()
        self._image_file_picker: ImageFilePicker = image_file_picker or _default_image_file_picker
        self._crop_dialog_runner: CropDialogRunner = (
            crop_dialog_runner or _default_crop_dialog_runner
        )
        self._compact = compact
        self._syncing = False
        self._settings = initial_settings if initial_settings is not None else PersonaSettings()

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        # 上部: 5 択キャラクター選択カード行
        cards_row = QHBoxLayout()
        cards_row.setSpacing(8)
        self.persona_buttons: dict[str, QPushButton] = {}
        icon_px = 36 if compact else 42
        for pid in ALL_PERSONA_IDS:
            btn = QPushButton(_CARD_SHORT_LABELS[pid], self)
            btn.setProperty("btnRole", "personaCard")
            btn.setProperty("selected", "false")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setIconSize(QSize(icon_px, icon_px))
            btn.setMinimumHeight(54 if compact else 60)
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            btn.clicked.connect(lambda _checked=False, target=pid: self.select_persona_id(target))
            cards_row.addWidget(btn, 1)
            self.persona_buttons[pid] = btn
        root.addLayout(cards_row)

        # 下部: 詳細パネル（通常キャラ紹介表示 / カスタム編集パネル）
        self.detail_frame = QFrame(self)
        self.detail_frame.setProperty("panelRole", "personaDetail")
        detail_outer = QVBoxLayout(self.detail_frame)
        detail_outer.setContentsMargins(14, 12, 14, 12)
        detail_outer.setSpacing(0)

        self.detail_stack = QStackedWidget(self.detail_frame)
        detail_outer.addWidget(self.detail_stack)

        # Page 0: アリス・セバスチャン・かなで・標準の立ち絵サムネイル＋キャラクター紹介文
        self.info_page = QWidget(self.detail_stack)
        info_row = QHBoxLayout(self.info_page)
        info_row.setContentsMargins(0, 0, 0, 0)
        info_row.setSpacing(14)

        thumb_w = 78 if compact else 96
        thumb_h = 104 if compact else 128
        self._info_thumb_size = QSize(thumb_w, thumb_h)
        self.standing_preview_label = QLabel(self.info_page)
        self.standing_preview_label.setFixedSize(thumb_w, thumb_h)
        self.standing_preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        info_row.addWidget(self.standing_preview_label, 0, Qt.AlignmentFlag.AlignTop)

        info_text_col = QVBoxLayout()
        info_text_col.setSpacing(5)
        name_row = QHBoxLayout()
        name_row.setSpacing(8)

        self.detail_name_label = QLabel("", self.info_page)
        self.detail_name_label.setProperty("labelRole", "personaName")
        name_row.addWidget(self.detail_name_label)

        self.detail_subtitle_label = QLabel("", self.info_page)
        self.detail_subtitle_label.setProperty("labelRole", "personaSubtitle")
        name_row.addWidget(self.detail_subtitle_label)
        name_row.addStretch(1)
        info_text_col.addLayout(name_row)

        self.detail_profile_label = QLabel("", self.info_page)
        self.detail_profile_label.setProperty("labelRole", "personaProfile")
        self.detail_profile_label.setWordWrap(True)
        self.detail_profile_label.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
        )
        info_text_col.addWidget(self.detail_profile_label, 1)
        info_row.addLayout(info_text_col, 1)
        self.detail_stack.addWidget(self.info_page)

        # Page 1: カスタム編集パネル（立ち絵選択・丸形トリミング・名前・紹介／設定文）
        self.custom_page = QWidget(self.detail_stack)
        custom_row = QHBoxLayout(self.custom_page)
        custom_row.setContentsMargins(0, 0, 0, 0)
        custom_row.setSpacing(14)

        custom_left = QVBoxLayout()
        custom_left.setSpacing(8)
        preview_pair = QHBoxLayout()
        preview_pair.setSpacing(8)

        self._custom_thumb_size = QSize(72, 96) if compact else QSize(84, 112)
        self.custom_standing_label = QLabel(self.custom_page)
        self.custom_standing_label.setFixedSize(self._custom_thumb_size)
        self.custom_standing_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview_pair.addWidget(self.custom_standing_label, 0, Qt.AlignmentFlag.AlignVCenter)

        self.custom_avatar_label = QLabel(self.custom_page)
        self.custom_avatar_label.setFixedSize(48, 48)
        self.custom_avatar_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview_pair.addWidget(self.custom_avatar_label, 0, Qt.AlignmentFlag.AlignVCenter)
        custom_left.addLayout(preview_pair)

        self.select_standing_button = QPushButton("立ち絵画像を選択…", self.custom_page)
        self.select_standing_button.setProperty("btnRole", "secondary")
        self.select_standing_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.select_standing_button.clicked.connect(self._on_select_standing_clicked)
        custom_left.addWidget(self.select_standing_button)

        self.adjust_crop_button = QPushButton("アイコン位置を調整", self.custom_page)
        self.adjust_crop_button.setProperty("btnRole", "ghost")
        self.adjust_crop_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.adjust_crop_button.clicked.connect(self._on_adjust_crop_clicked)
        custom_left.addWidget(self.adjust_crop_button)
        custom_left.addStretch(1)
        custom_row.addLayout(custom_left)

        custom_right = QVBoxLayout()
        custom_right.setSpacing(6)
        name_cap = QLabel("キャラクター名", self.custom_page)
        name_cap.setProperty("labelRole", "cardCaption")
        custom_right.addWidget(name_cap)

        self.custom_name_edit = QLineEdit(self.custom_page)
        self.custom_name_edit.setPlaceholderText("例: 黒猫の師匠")
        self.custom_name_edit.textChanged.connect(self._on_custom_text_edited)
        custom_right.addWidget(self.custom_name_edit)

        profile_cap = QLabel("キャラクター設定・紹介文", self.custom_page)
        profile_cap.setProperty("labelRole", "cardCaption")
        custom_right.addWidget(profile_cap)

        self.custom_profile_edit = QPlainTextEdit(self.custom_page)
        self.custom_profile_edit.setPlaceholderText(
            "性格・口調・背景などを自由に入力してください..."
        )
        self.custom_profile_edit.setMinimumHeight(70 if compact else 88)
        self.custom_profile_edit.setMaximumHeight(96 if compact else 120)
        self.custom_profile_edit.textChanged.connect(self._on_custom_text_edited)
        custom_right.addWidget(self.custom_profile_edit, 1)

        # ボイス設定行（日本語 5 ボイス選択・話速スライダー・試し聴き）
        voice_cap = QLabel("声色・話速", self.custom_page)
        voice_cap.setProperty("labelRole", "cardCaption")
        custom_right.addWidget(voice_cap)

        voice_row = QHBoxLayout()
        voice_row.setSpacing(6)
        self.custom_voice_combo = QComboBox(self.custom_page)
        for option in JAPANESE_VOICE_OPTIONS:
            self.custom_voice_combo.addItem(option.label, option.voice_id)
        self.custom_voice_combo.currentIndexChanged.connect(self._on_custom_voice_changed)
        voice_row.addWidget(self.custom_voice_combo, 1)

        self.preview_voice_button = QPushButton("試し聴き", self.custom_page)
        self.preview_voice_button.setProperty("btnRole", "ghost")
        self.preview_voice_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.preview_voice_button.clicked.connect(self._on_preview_voice_clicked)
        voice_row.addWidget(self.preview_voice_button)
        custom_right.addLayout(voice_row)

        speed_row = QHBoxLayout()
        speed_row.setSpacing(6)
        speed_label = QLabel("話速", self.custom_page)
        speed_label.setProperty("labelRole", "cardCaption")
        speed_row.addWidget(speed_label)

        self.custom_speed_slider = QSlider(Qt.Orientation.Horizontal, self.custom_page)
        self.custom_speed_slider.setRange(
            round(MIN_VOICE_SPEED * 100),
            round(MAX_VOICE_SPEED * 100),
        )
        self.custom_speed_slider.setSingleStep(5)
        self.custom_speed_slider.setPageStep(10)
        self.custom_speed_slider.setValue(round(DEFAULT_VOICE_SPEED * 100))
        self.custom_speed_slider.valueChanged.connect(self._on_custom_voice_changed)
        speed_row.addWidget(self.custom_speed_slider, 1)

        self.custom_speed_value_label = QLabel(f"{DEFAULT_VOICE_SPEED:.2f}x", self.custom_page)
        self.custom_speed_value_label.setProperty("labelRole", "cardCaption")
        self.custom_speed_value_label.setMinimumWidth(42)
        self.custom_speed_value_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        speed_row.addWidget(self.custom_speed_value_label)
        custom_right.addLayout(speed_row)

        self.custom_error_label = QLabel("", self.custom_page)
        self.custom_error_label.setProperty("statusSubtextRole", "error")
        self.custom_error_label.setWordWrap(True)
        self.custom_error_label.setVisible(False)
        custom_right.addWidget(self.custom_error_label)

        custom_row.addLayout(custom_right, 1)
        self.detail_stack.addWidget(self.custom_page)

        root.addWidget(self.detail_frame)
        self.set_settings(self._settings, emit=False)

    @property
    def settings(self) -> PersonaSettings:
        """現在編集・選択中の `PersonaSettings` を返す."""
        return self._settings

    @property
    def active_persona(self) -> AgentPersona:
        """現在選択中の有効な `AgentPersona` を返す."""
        return self._settings.resolve_active_persona()

    @property
    def has_staged_images(self) -> bool:
        """遅延書き込みモードで未コミットの立ち絵・アイコン変更が存在すれば True を返す."""
        return self._staged_standing_source is not None or self._staged_avatar_image is not None

    def set_settings(self, settings: PersonaSettings, *, emit: bool = False) -> None:
        """外部から `PersonaSettings` を反映し、全カード・詳細表示を同期する."""
        self._syncing = True
        try:
            self._settings = settings
            if self.custom_name_edit.text() != settings.custom.display_name:
                self.custom_name_edit.setText(settings.custom.display_name)
            if self.custom_profile_edit.toPlainText() != settings.custom.profile_text:
                self.custom_profile_edit.setPlainText(settings.custom.profile_text)
            normalized_voice = normalize_voice_id(
                settings.custom.voice_id,
                default=DEFAULT_VOICE_ID,
            )
            voice_idx = self.custom_voice_combo.findData(normalized_voice)
            if voice_idx >= 0 and self.custom_voice_combo.currentIndex() != voice_idx:
                self.custom_voice_combo.setCurrentIndex(voice_idx)
            clamped_speed = clamp_voice_speed(
                settings.custom.voice_speed,
                default=DEFAULT_VOICE_SPEED,
            )
            slider_val = round(clamped_speed * 100)
            if self.custom_speed_slider.value() != slider_val:
                self.custom_speed_slider.setValue(slider_val)
            self.custom_speed_value_label.setText(f"{clamped_speed:.2f}x")
            self._refresh_ui()
        finally:
            self._syncing = False
        if emit:
            self.settings_changed.emit(self._settings)

    def select_persona_id(self, persona_id: str) -> None:
        """指定キャラクター ID を選択状態にし、変更シグナルを発火する."""
        if persona_id not in ALL_PERSONA_IDS:
            return
        if self._settings.selected_persona_id == persona_id:
            return
        self._settings = PersonaSettings(
            selected_persona_id=persona_id,
            custom=self._settings.custom,
        )
        self._refresh_ui()
        self.settings_changed.emit(self._settings)

    def _persona_for_card(self, pid: str) -> AgentPersona:
        if pid == PERSONA_ID_CUSTOM:
            return build_custom_persona(self._settings.custom)
        if pid == PERSONA_ID_DEFAULT:
            return get_default_persona()
        return get_preset_persona(pid)

    def _load_custom_avatar_pixmap(self, custom_persona: AgentPersona, diameter: int) -> QPixmap:
        """ステージング中の切り抜き画像があれば優先し、なければローダーから取得する."""
        if self._staged_avatar_image is not None and not self._staged_avatar_image.isNull():
            scaled = self._staged_avatar_image.scaled(
                diameter * 2,
                diameter * 2,
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            pix = QPixmap.fromImage(scaled)
            pix.setDevicePixelRatio(2.0)
            return pix
        return self._asset_loader.load_avatar_pixmap(custom_persona, diameter=diameter)

    def _refresh_ui(self) -> None:
        selected_id = self._settings.selected_persona_id
        icon_px = 36 if self._compact else 42

        for pid, btn in self.persona_buttons.items():
            persona = self._persona_for_card(pid)
            if pid == PERSONA_ID_CUSTOM:
                pix = self._load_custom_avatar_pixmap(persona, icon_px)
            else:
                pix = self._asset_loader.load_avatar_pixmap(persona, diameter=icon_px)
            btn.setIcon(QIcon(pix))
            btn.setProperty("selected", "true" if pid == selected_id else "false")
            refresh_widget_style(btn)

        if selected_id == PERSONA_ID_CUSTOM:
            self.detail_stack.setCurrentWidget(self.custom_page)
            custom_persona = build_custom_persona(self._settings.custom)
            standing_pix = self._asset_loader.load_standing_pixmap(
                custom_persona,
                self._custom_thumb_size,
            )
            avatar_pix = self._load_custom_avatar_pixmap(custom_persona, 48)
            self.custom_standing_label.setPixmap(standing_pix)
            self.custom_avatar_label.setPixmap(avatar_pix)
            has_standing = bool(
                self._settings.custom.standing_image_path
                and Path(self._settings.custom.standing_image_path).is_file()
            )
            self.adjust_crop_button.setEnabled(has_standing)
        else:
            self.detail_stack.setCurrentWidget(self.info_page)
            persona = self._persona_for_card(selected_id)
            standing_pix = self._asset_loader.load_standing_pixmap(
                persona,
                self._info_thumb_size,
            )
            self.standing_preview_label.setPixmap(standing_pix)
            self.detail_name_label.setText(persona.display_name)
            self.detail_subtitle_label.setText(persona.subtitle)
            self.detail_subtitle_label.setVisible(bool(persona.subtitle))
            self.detail_profile_label.setText(persona.profile_text)

    def _selected_custom_voice_id(self) -> str:
        data = self.custom_voice_combo.currentData()
        return normalize_voice_id(data, default=DEFAULT_VOICE_ID)

    def _selected_custom_voice_speed(self) -> float:
        return clamp_voice_speed(self.custom_speed_slider.value() / 100.0)

    def _on_custom_voice_changed(self) -> None:
        speed = self._selected_custom_voice_speed()
        self.custom_speed_value_label.setText(f"{speed:.2f}x")
        if self._syncing:
            return
        updated_custom = CustomPersonaConfig(
            display_name=self.custom_name_edit.text(),
            profile_text=self.custom_profile_edit.toPlainText(),
            standing_image_path=self._settings.custom.standing_image_path,
            avatar_image_path=self._settings.custom.avatar_image_path,
            crop=self._settings.custom.crop,
            voice_id=self._selected_custom_voice_id(),
            voice_speed=speed,
        )
        self._settings = PersonaSettings(
            selected_persona_id=self._settings.selected_persona_id,
            custom=updated_custom,
        )
        self.settings_changed.emit(self._settings)

    def _on_preview_voice_clicked(self) -> None:
        self.voice_preview_requested.emit(
            self._selected_custom_voice_id(),
            self._selected_custom_voice_speed(),
        )

    def _on_custom_text_edited(self) -> None:
        if self._syncing:
            return
        updated_custom = CustomPersonaConfig(
            display_name=self.custom_name_edit.text(),
            profile_text=self.custom_profile_edit.toPlainText(),
            standing_image_path=self._settings.custom.standing_image_path,
            avatar_image_path=self._settings.custom.avatar_image_path,
            crop=self._settings.custom.crop,
            voice_id=self._settings.custom.voice_id,
            voice_speed=self._settings.custom.voice_speed,
        )
        self._settings = PersonaSettings(
            selected_persona_id=self._settings.selected_persona_id,
            custom=updated_custom,
        )
        # カスタムカードアイコン（ステージング画像または文字フォールバック）を同期
        custom_persona = build_custom_persona(updated_custom)
        icon_px = 36 if self._compact else 42
        self.persona_buttons[PERSONA_ID_CUSTOM].setIcon(
            QIcon(self._load_custom_avatar_pixmap(custom_persona, icon_px))
        )
        self.custom_avatar_label.setPixmap(self._load_custom_avatar_pixmap(custom_persona, 48))
        self.settings_changed.emit(self._settings)

    def _show_custom_error(self, message: str) -> None:
        self.custom_error_label.setText(message)
        self.custom_error_label.setVisible(bool(message))

    def _on_select_standing_clicked(self) -> None:
        self._show_custom_error("")
        picked = self._image_file_picker(self)
        if not picked:
            return
        src_path = Path(picked)
        if src_path.suffix.lower() not in _SUPPORTED_IMAGE_SUFFIXES:
            allowed = ", ".join(sorted(_SUPPORTED_IMAGE_SUFFIXES))
            self._show_custom_error(
                f"未対応の画像形式です（{src_path.suffix or '拡張子なし'}）。対応形式: {allowed}"
            )
            return
        source_image = QImage(str(src_path))
        if source_image.isNull():
            self._show_custom_error("選択した画像ファイルを読み込めませんでした。")
            return

        # 立ち絵選択直後に丸形アイコントリミングダイアログを自動起動する
        crop_result = self._crop_dialog_runner(self, source_image, AvatarCropRect())
        if crop_result is None:
            return
        new_crop, cropped_avatar = crop_result
        self._apply_custom_images(src_path, new_crop, cropped_avatar)

    def _on_adjust_crop_clicked(self) -> None:
        self._show_custom_error("")
        standing_path_str = self._settings.custom.standing_image_path
        if not standing_path_str or not Path(standing_path_str).is_file():
            self._show_custom_error("先に立ち絵画像を選択してください。")
            return
        source_image = QImage(standing_path_str)
        if source_image.isNull():
            self._show_custom_error("保存済みの立ち絵画像を読み込めませんでした。")
            return

        crop_result = self._crop_dialog_runner(self, source_image, self._settings.custom.crop)
        if crop_result is None:
            return
        new_crop, cropped_avatar = crop_result
        self._apply_custom_images(Path(standing_path_str), new_crop, cropped_avatar)

    def commit_staged_images(
        self,
        store: PersonaSettingsStore | None = None,
    ) -> PersonaSettings:
        """遅延書き込みモードでステージングされた立ち絵・丸形アイコンをストアへ確定保存する."""
        target_store = store if store is not None else self._store
        if target_store is None or (
            self._staged_standing_source is None and self._staged_avatar_image is None
        ):
            return self._settings

        standing_src = self._staged_standing_source
        avatar_img = self._staged_avatar_image
        standing_saved_path = self._settings.custom.standing_image_path
        avatar_saved_path = self._settings.custom.avatar_image_path

        if standing_src is not None:
            copied = target_store.import_custom_standing_image(standing_src)
            standing_saved_path = str(copied)
        if avatar_img is not None and not avatar_img.isNull():
            png_bytes = qimage_to_png_bytes(avatar_img)
            avatar_saved_path = str(target_store.save_custom_avatar_bytes(png_bytes))

        self._staged_standing_source = None
        self._staged_avatar_image = None
        self._asset_loader.clear_cache()

        updated_custom = CustomPersonaConfig(
            display_name=self.custom_name_edit.text(),
            profile_text=self.custom_profile_edit.toPlainText(),
            standing_image_path=standing_saved_path,
            avatar_image_path=avatar_saved_path,
            crop=self._settings.custom.crop.clamped(),
            voice_id=self._selected_custom_voice_id(),
            voice_speed=self._selected_custom_voice_speed(),
        )
        self._settings = PersonaSettings(
            selected_persona_id=self._settings.selected_persona_id,
            custom=updated_custom,
        )
        self._refresh_ui()
        return self._settings

    def _apply_custom_images(
        self,
        standing_source: Path,
        crop: AvatarCropRect,
        cropped_avatar: QImage,
    ) -> None:
        resolved_avatar = (
            cropped_avatar
            if not cropped_avatar.isNull()
            else render_circular_avatar_image(QImage(str(standing_source)), crop)
        )
        standing_saved_path: str
        avatar_saved_path: str | None
        if self._defer_store_writes or self._store is None:
            # ダイアログキャンセル時のディスク副作用を防ぐためメモリ上へステージングする
            self._staged_standing_source = standing_source
            self._staged_avatar_image = resolved_avatar
            standing_saved_path = str(standing_source)
            avatar_saved_path = self._settings.custom.avatar_image_path
        else:
            try:
                copied = self._store.import_custom_standing_image(standing_source)
                standing_saved_path = str(copied)
                png_bytes = qimage_to_png_bytes(resolved_avatar)
                avatar_saved_path = str(self._store.save_custom_avatar_bytes(png_bytes))
            except (OSError, ValueError) as exc:
                self._show_custom_error(f"画像の保存に失敗しました: {exc}")
                return
            self._staged_standing_source = None
            self._staged_avatar_image = None

        self._asset_loader.clear_cache()
        updated_custom = CustomPersonaConfig(
            display_name=self.custom_name_edit.text(),
            profile_text=self.custom_profile_edit.toPlainText(),
            standing_image_path=standing_saved_path,
            avatar_image_path=avatar_saved_path,
            crop=crop.clamped(),
            voice_id=self._selected_custom_voice_id(),
            voice_speed=self._selected_custom_voice_speed(),
        )
        self._settings = PersonaSettings(
            selected_persona_id=PERSONA_ID_CUSTOM,
            custom=updated_custom,
        )
        self._refresh_ui()
        self.settings_changed.emit(self._settings)
