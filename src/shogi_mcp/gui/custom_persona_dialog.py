"""カスタムキャラクター編集用モーダルダイアログ (Issue 179).

UI 表示ポリシー（厳守）:
- UI 上のどこにも LLM 向け内部プロンプトや「プリセット」文言を露出させない。
- 立ち絵画像選択（PNG/JPG/WebP/BMP）直後に `AvatarCropDialog` を自動起動する。
- キャンセル時は元の `PersonaSettings` およびディスク上の既存画像を一切破壊しない。
- 保存時のみ変更を反映し、`defer_store_writes=False` かつストア指定時のみ永続化する。
"""

from __future__ import annotations

import contextlib
import os
import tempfile
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QImage, QPixmap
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
    QSlider,
    QVBoxLayout,
    QWidget,
)

from shogi_mcp.application import (
    DEFAULT_VOICE_ID,
    DEFAULT_VOICE_SPEED,
    MAX_VOICE_SPEED,
    MIN_VOICE_SPEED,
    PERSONA_ID_CUSTOM,
    AvatarCropRect,
    CustomPersonaConfig,
    PersonaSettings,
    PersonaSettingsStore,
    build_custom_persona,
    clamp_voice_speed,
    normalize_voice_id,
)
from shogi_mcp.audio.tts_backend import JAPANESE_VOICE_OPTIONS
from shogi_mcp.gui.avatar_crop_dialog import AvatarCropDialog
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

IMAGE_FILE_FILTER = "画像ファイル (*.png *.jpg *.jpeg *.webp *.bmp)"
SUPPORTED_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp"})

_STANDING_PREVIEW_SIZE = QSize(96, 128)
_AVATAR_PREVIEW_DIAMETER = 56


def default_image_file_picker(parent: QWidget) -> str | None:
    """立ち絵画像ファイルを選択する既定のファイルダイアログ."""
    path_str, _ = QFileDialog.getOpenFileName(
        parent,
        "立ち絵画像を選択",
        "",
        IMAGE_FILE_FILTER,
    )
    return path_str.strip() or None


def default_crop_dialog_runner(
    parent: QWidget,
    source_image: QImage,
    initial_crop: AvatarCropRect,
) -> tuple[AvatarCropRect, QImage] | None:
    """丸形アイコントリミングダイアログを起動する既定ランナー."""
    dialog = AvatarCropDialog(source_image, initial_crop=initial_crop, parent=parent)
    if dialog.exec() == QDialog.DialogCode.Accepted and dialog.cropped_avatar_image is not None:
        return (dialog.current_crop, dialog.cropped_avatar_image)
    return None


def _backup_custom_asset_files(assets_dir: Path) -> dict[Path, bytes]:
    """既存のカスタム立ち絵・アイコンファイルをメモリへ退避する."""
    backups: dict[Path, bytes] = {}
    if not assets_dir.is_dir():
        return backups
    for path in assets_dir.glob("custom_standing.*"):
        if path.is_file():
            backups[path] = path.read_bytes()
    avatar_path = assets_dir / "custom_avatar.png"
    if avatar_path.is_file():
        backups[avatar_path] = avatar_path.read_bytes()
    return backups


def _restore_custom_asset_files(assets_dir: Path, backups: dict[Path, bytes]) -> None:
    """保存失敗時に退避済みカスタム画像ファイルを復元し、途中作成ファイルを削除する."""
    backup_resolved = {path.resolve() for path in backups}
    if assets_dir.is_dir():
        current_paths = [
            *assets_dir.glob("custom_standing.*"),
            assets_dir / "custom_avatar.png",
        ]
        for path in current_paths:
            if path.is_file() and path.resolve() not in backup_resolved:
                with contextlib.suppress(OSError):
                    path.unlink(missing_ok=True)
    for path, content in backups.items():
        with contextlib.suppress(OSError):
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                prefix=f".restore_{path.stem}_",
                suffix=".tmp",
                dir=str(path.parent),
            )
            tmp_path = Path(tmp_name)
            try:
                with os.fdopen(fd, "wb") as fh:
                    fh.write(content)
                os.replace(tmp_path, path)
            except Exception:
                with contextlib.suppress(OSError):
                    tmp_path.unlink(missing_ok=True)


class CustomPersonaDialog(QDialog):
    """カスタムキャラクター（立ち絵・アイコン・名前・紹介文・声色・話速）を編集するモーダル."""

    voice_preview_requested = Signal(str, float)

    def __init__(
        self,
        initial_settings: PersonaSettings,
        *,
        persona_store: PersonaSettingsStore | None = None,
        asset_loader: PersonaAssetLoader | None = None,
        image_file_picker: ImageFilePicker | None = None,
        crop_dialog_runner: CropDialogRunner | None = None,
        defer_store_writes: bool = False,
        initial_staged_standing_source: Path | None = None,
        initial_staged_avatar_image: QImage | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("カスタムキャラクターを編集")
        self.setModal(True)
        self.setProperty("dialogRole", "modal")
        self.setMinimumWidth(580)

        self._initial_settings = initial_settings
        self._result_settings = initial_settings
        self._working_custom = initial_settings.custom
        self._store = persona_store
        self._defer_store_writes = defer_store_writes
        self._asset_loader = asset_loader if asset_loader is not None else PersonaAssetLoader()
        self._image_file_picker: ImageFilePicker = image_file_picker or default_image_file_picker
        self._crop_dialog_runner: CropDialogRunner = (
            crop_dialog_runner or default_crop_dialog_runner
        )
        self._staged_standing_source: Path | None = initial_staged_standing_source
        self._staged_avatar_image: QImage | None = (
            initial_staged_avatar_image.copy()
            if initial_staged_avatar_image is not None and not initial_staged_avatar_image.isNull()
            else None
        )
        self._syncing = False

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 18)
        root.setSpacing(14)

        guide_label = QLabel(
            "立ち絵画像・名前・紹介文・声色を自由に設定できます。キャンセルすると変更は破棄されます。",
            self,
        )
        guide_label.setProperty("labelRole", "muted")
        guide_label.setWordWrap(True)
        root.addWidget(guide_label)

        body_frame = QFrame(self)
        body_frame.setProperty("panelRole", "customPersonaSection")
        body_row = QHBoxLayout(body_frame)
        body_row.setContentsMargins(16, 14, 16, 14)
        body_row.setSpacing(18)

        # 左カラム: 立ち絵・丸形アイコンプレビュー＋画像選択／トリミングボタン
        left_col = QVBoxLayout()
        left_col.setSpacing(10)

        preview_pair = QHBoxLayout()
        preview_pair.setSpacing(10)

        self.standing_preview_label = QLabel(body_frame)
        self.standing_preview_label.setFixedSize(_STANDING_PREVIEW_SIZE)
        self.standing_preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview_pair.addWidget(self.standing_preview_label, 0, Qt.AlignmentFlag.AlignVCenter)

        self.avatar_preview_label = QLabel(body_frame)
        self.avatar_preview_label.setFixedSize(_AVATAR_PREVIEW_DIAMETER, _AVATAR_PREVIEW_DIAMETER)
        self.avatar_preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview_pair.addWidget(self.avatar_preview_label, 0, Qt.AlignmentFlag.AlignVCenter)
        left_col.addLayout(preview_pair)

        self.select_standing_button = QPushButton("立ち絵画像を選択…", body_frame)
        self.select_standing_button.setProperty("btnRole", "secondary")
        self.select_standing_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.select_standing_button.clicked.connect(self._on_select_standing_clicked)
        left_col.addWidget(self.select_standing_button)

        self.adjust_crop_button = QPushButton("アイコン位置を調整", body_frame)
        self.adjust_crop_button.setProperty("btnRole", "ghost")
        self.adjust_crop_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.adjust_crop_button.clicked.connect(self._on_adjust_crop_clicked)
        left_col.addWidget(self.adjust_crop_button)

        format_hint = QLabel("対応形式: PNG / JPG / WebP / BMP", body_frame)
        format_hint.setProperty("labelRole", "customPersonaHint")
        format_hint.setWordWrap(True)
        left_col.addWidget(format_hint)
        left_col.addStretch(1)
        body_row.addLayout(left_col)

        # 右カラム: 名前・紹介文・ボイス選択・話速・試し聴き
        right_col = QVBoxLayout()
        right_col.setSpacing(8)

        name_cap = QLabel("キャラクター名", body_frame)
        name_cap.setProperty("labelRole", "cardCaption")
        right_col.addWidget(name_cap)

        self.name_edit = QLineEdit(body_frame)
        self.name_edit.setPlaceholderText("例: 黒猫の師匠")
        self.name_edit.setText(self._working_custom.display_name)
        self.name_edit.textChanged.connect(self._on_text_edited)
        right_col.addWidget(self.name_edit)

        profile_cap = QLabel("キャラクター設定・紹介文", body_frame)
        profile_cap.setProperty("labelRole", "cardCaption")
        right_col.addWidget(profile_cap)

        self.profile_edit = QPlainTextEdit(body_frame)
        self.profile_edit.setPlaceholderText("性格・口調・背景などを自由に入力してください...")
        self.profile_edit.setMinimumHeight(92)
        self.profile_edit.setMaximumHeight(140)
        self.profile_edit.setPlainText(self._working_custom.profile_text)
        self.profile_edit.textChanged.connect(self._on_text_edited)
        right_col.addWidget(self.profile_edit, 1)

        voice_cap = QLabel("声色・話速", body_frame)
        voice_cap.setProperty("labelRole", "cardCaption")
        right_col.addWidget(voice_cap)

        voice_row = QHBoxLayout()
        voice_row.setSpacing(8)
        self.voice_combo = QComboBox(body_frame)
        for option in JAPANESE_VOICE_OPTIONS:
            self.voice_combo.addItem(option.label, option.voice_id)
        normalized_voice = normalize_voice_id(
            self._working_custom.voice_id,
            default=DEFAULT_VOICE_ID,
        )
        voice_idx = self.voice_combo.findData(normalized_voice)
        if voice_idx >= 0:
            self.voice_combo.setCurrentIndex(voice_idx)
        self.voice_combo.currentIndexChanged.connect(self._on_voice_changed)
        voice_row.addWidget(self.voice_combo, 1)

        self.preview_voice_button = QPushButton("試し聴き", body_frame)
        self.preview_voice_button.setProperty("btnRole", "ghost")
        self.preview_voice_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.preview_voice_button.clicked.connect(self._on_preview_voice_clicked)
        voice_row.addWidget(self.preview_voice_button)
        right_col.addLayout(voice_row)

        speed_row = QHBoxLayout()
        speed_row.setSpacing(8)
        speed_cap = QLabel("話速", body_frame)
        speed_cap.setProperty("labelRole", "cardCaption")
        speed_row.addWidget(speed_cap)

        clamped_speed = clamp_voice_speed(
            self._working_custom.voice_speed,
            default=DEFAULT_VOICE_SPEED,
        )
        self.speed_slider = QSlider(Qt.Orientation.Horizontal, body_frame)
        self.speed_slider.setRange(
            round(MIN_VOICE_SPEED * 100),
            round(MAX_VOICE_SPEED * 100),
        )
        self.speed_slider.setSingleStep(5)
        self.speed_slider.setPageStep(10)
        self.speed_slider.setValue(round(clamped_speed * 100))
        self.speed_slider.valueChanged.connect(self._on_voice_changed)
        speed_row.addWidget(self.speed_slider, 1)

        self.speed_value_label = QLabel(f"{clamped_speed:.2f}x", body_frame)
        self.speed_value_label.setProperty("labelRole", "cardCaption")
        self.speed_value_label.setMinimumWidth(44)
        self.speed_value_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        speed_row.addWidget(self.speed_value_label)
        right_col.addLayout(speed_row)

        self.error_label = QLabel("", body_frame)
        self.error_label.setProperty("statusSubtextRole", "error")
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)
        right_col.addWidget(self.error_label)

        body_row.addLayout(right_col, 1)
        root.addWidget(body_frame, 1)

        # フッター: キャンセル / 保存
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)

        self.cancel_button = QPushButton("キャンセル", self)
        self.cancel_button.setProperty("btnRole", "secondary")
        self.cancel_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_button.clicked.connect(self._on_cancel_clicked)
        btn_row.addWidget(self.cancel_button)

        self.save_button = QPushButton("保存", self)
        self.save_button.setProperty("btnRole", "primary")
        self.save_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_button.clicked.connect(self._on_save_clicked)
        btn_row.addWidget(self.save_button)
        root.addLayout(btn_row)

        self._refresh_previews()

    @property
    def initial_settings(self) -> PersonaSettings:
        """ダイアログ起動時に渡された元の `PersonaSettings` を返す."""
        return self._initial_settings

    @property
    def result_settings(self) -> PersonaSettings:
        """保存確定時は更新後の設定、未保存・キャンセル時は元の設定を返す."""
        return self._result_settings

    @property
    def has_staged_images(self) -> bool:
        """未コミットの立ち絵・アイコン変更が存在すれば True を返す."""
        return self._staged_standing_source is not None or self._staged_avatar_image is not None

    @property
    def staged_standing_source(self) -> Path | None:
        """ステージング中の立ち絵元ファイルパスを返す."""
        return self._staged_standing_source

    @property
    def staged_avatar_image(self) -> QImage | None:
        """ステージング中の丸形アイコン画像を返す."""
        return self._staged_avatar_image

    def _selected_voice_id(self) -> str:
        return normalize_voice_id(self.voice_combo.currentData(), default=DEFAULT_VOICE_ID)

    def _selected_voice_speed(self) -> float:
        return clamp_voice_speed(self.speed_slider.value() / 100.0)

    def _current_standing_source_path(self) -> Path | None:
        if self._staged_standing_source is not None and self._staged_standing_source.is_file():
            return self._staged_standing_source
        stored = self._working_custom.standing_image_path
        if stored and Path(stored).is_file():
            return Path(stored)
        return None

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.setVisible(bool(message))

    def _load_preview_avatar(self) -> QPixmap:
        if self._staged_avatar_image is not None and not self._staged_avatar_image.isNull():
            scaled = self._staged_avatar_image.scaled(
                _AVATAR_PREVIEW_DIAMETER * 2,
                _AVATAR_PREVIEW_DIAMETER * 2,
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            pix = QPixmap.fromImage(scaled)
            pix.setDevicePixelRatio(2.0)
            return pix
        custom_persona = build_custom_persona(self._working_custom)
        return self._asset_loader.load_avatar_pixmap(
            custom_persona,
            diameter=_AVATAR_PREVIEW_DIAMETER,
        )

    def _refresh_previews(self) -> None:
        standing_path = self._working_custom.standing_image_path
        if self._staged_standing_source is not None and self._staged_standing_source.is_file():
            standing_path = str(self._staged_standing_source)
        custom_persona = build_custom_persona(
            CustomPersonaConfig(
                display_name=self._working_custom.display_name,
                profile_text=self._working_custom.profile_text,
                standing_image_path=standing_path,
                avatar_image_path=self._working_custom.avatar_image_path,
                crop=self._working_custom.crop,
                voice_id=self._working_custom.voice_id,
                voice_speed=self._working_custom.voice_speed,
            )
        )
        standing_pix = self._asset_loader.load_standing_pixmap(
            custom_persona,
            _STANDING_PREVIEW_SIZE,
        )
        self.standing_preview_label.setPixmap(standing_pix)
        self.avatar_preview_label.setPixmap(self._load_preview_avatar())
        self.adjust_crop_button.setEnabled(self._current_standing_source_path() is not None)

    def _on_text_edited(self) -> None:
        if self._syncing:
            return
        self._working_custom = CustomPersonaConfig(
            display_name=self.name_edit.text(),
            profile_text=self.profile_edit.toPlainText(),
            standing_image_path=self._working_custom.standing_image_path,
            avatar_image_path=self._working_custom.avatar_image_path,
            crop=self._working_custom.crop,
            voice_id=self._selected_voice_id(),
            voice_speed=self._selected_voice_speed(),
        )
        self.avatar_preview_label.setPixmap(self._load_preview_avatar())

    def _on_voice_changed(self) -> None:
        speed = self._selected_voice_speed()
        self.speed_value_label.setText(f"{speed:.2f}x")
        if self._syncing:
            return
        self._working_custom = CustomPersonaConfig(
            display_name=self.name_edit.text(),
            profile_text=self.profile_edit.toPlainText(),
            standing_image_path=self._working_custom.standing_image_path,
            avatar_image_path=self._working_custom.avatar_image_path,
            crop=self._working_custom.crop,
            voice_id=self._selected_voice_id(),
            voice_speed=speed,
        )

    def _on_preview_voice_clicked(self) -> None:
        self.voice_preview_requested.emit(
            self._selected_voice_id(),
            self._selected_voice_speed(),
        )

    def _on_select_standing_clicked(self) -> None:
        self._show_error("")
        picked = self._image_file_picker(self)
        if not picked:
            return
        src_path = Path(picked)
        if src_path.suffix.lower() not in SUPPORTED_IMAGE_SUFFIXES:
            allowed = ", ".join(sorted(SUPPORTED_IMAGE_SUFFIXES))
            self._show_error(
                f"未対応の画像形式です（{src_path.suffix or '拡張子なし'}）。対応形式: {allowed}"
            )
            return
        source_image = QImage(str(src_path))
        if source_image.isNull():
            self._show_error("選択した画像ファイルを読み込めませんでした。")
            return

        # 立ち絵選択直後に丸形アイコントリミングダイアログを自動起動する
        crop_result = self._crop_dialog_runner(self, source_image, AvatarCropRect())
        if crop_result is None:
            return
        new_crop, cropped_avatar = crop_result
        self._stage_custom_images(src_path, new_crop, cropped_avatar)

    def _on_adjust_crop_clicked(self) -> None:
        self._show_error("")
        src_path = self._current_standing_source_path()
        if src_path is None:
            self._show_error("先に立ち絵画像を選択してください。")
            return
        source_image = QImage(str(src_path))
        if source_image.isNull():
            self._show_error("立ち絵画像を読み込めませんでした。")
            return

        crop_result = self._crop_dialog_runner(self, source_image, self._working_custom.crop)
        if crop_result is None:
            return
        new_crop, cropped_avatar = crop_result
        self._stage_custom_images(src_path, new_crop, cropped_avatar)

    def _stage_custom_images(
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
        # キャンセル時にディスク副作用が発生しないよう、保存押下までメモリ上へ保持する
        self._staged_standing_source = standing_source
        self._staged_avatar_image = resolved_avatar
        self._asset_loader.clear_cache()
        self._working_custom = CustomPersonaConfig(
            display_name=self.name_edit.text(),
            profile_text=self.profile_edit.toPlainText(),
            standing_image_path=str(standing_source),
            avatar_image_path=self._working_custom.avatar_image_path,
            crop=crop.clamped(),
            voice_id=self._selected_voice_id(),
            voice_speed=self._selected_voice_speed(),
        )
        self._refresh_previews()

    def commit_staged_images(
        self,
        store: PersonaSettingsStore | None = None,
    ) -> PersonaSettings:
        """ステージングされた画像を永続化ストアへ確定保存し、更新後設定を返す."""
        target_store = store if store is not None else self._store
        if target_store is None or (
            self._staged_standing_source is None and self._staged_avatar_image is None
        ):
            return self._result_settings

        standing_saved_path = self._working_custom.standing_image_path
        avatar_saved_path = self._working_custom.avatar_image_path
        if self._staged_standing_source is not None:
            copied = target_store.import_custom_standing_image(self._staged_standing_source)
            standing_saved_path = str(copied)
        if self._staged_avatar_image is not None and not self._staged_avatar_image.isNull():
            png_bytes = qimage_to_png_bytes(self._staged_avatar_image)
            avatar_saved_path = str(target_store.save_custom_avatar_bytes(png_bytes))

        self._staged_standing_source = None
        self._staged_avatar_image = None
        self._asset_loader.clear_cache()
        updated_custom = CustomPersonaConfig(
            display_name=self.name_edit.text(),
            profile_text=self.profile_edit.toPlainText(),
            standing_image_path=standing_saved_path,
            avatar_image_path=avatar_saved_path,
            crop=self._working_custom.crop.clamped(),
            voice_id=self._selected_voice_id(),
            voice_speed=self._selected_voice_speed(),
        )
        self._working_custom = updated_custom
        self._result_settings = PersonaSettings(
            selected_persona_id=PERSONA_ID_CUSTOM,
            custom=updated_custom,
        )
        self._refresh_previews()
        return self._result_settings

    def _on_cancel_clicked(self) -> None:
        self._result_settings = self._initial_settings
        self.reject()

    def _on_save_clicked(self) -> None:
        self._show_error("")
        updated_custom = CustomPersonaConfig(
            display_name=self.name_edit.text(),
            profile_text=self.profile_edit.toPlainText(),
            standing_image_path=self._working_custom.standing_image_path,
            avatar_image_path=self._working_custom.avatar_image_path,
            crop=self._working_custom.crop.clamped(),
            voice_id=self._selected_voice_id(),
            voice_speed=self._selected_voice_speed(),
        )
        self._working_custom = updated_custom
        candidate = PersonaSettings(
            selected_persona_id=PERSONA_ID_CUSTOM,
            custom=updated_custom,
        )

        if not self._defer_store_writes and self._store is not None:
            prev_staged_standing = self._staged_standing_source
            prev_staged_avatar = self._staged_avatar_image
            prev_working_custom = self._working_custom
            prev_result_settings = self._result_settings
            asset_backups: dict[Path, bytes] | None = None
            try:
                if self.has_staged_images:
                    asset_backups = _backup_custom_asset_files(self._store.custom_assets_dir)
                    self._result_settings = candidate
                    candidate = self.commit_staged_images(self._store)
                self._store.save(candidate)
            except (OSError, ValueError) as exc:
                if asset_backups is not None:
                    _restore_custom_asset_files(self._store.custom_assets_dir, asset_backups)
                self._staged_standing_source = prev_staged_standing
                self._staged_avatar_image = prev_staged_avatar
                self._working_custom = prev_working_custom
                self._result_settings = prev_result_settings
                self._asset_loader.clear_cache()
                self._refresh_previews()
                self._show_error(f"設定の保存に失敗しました: {exc}")
                return

        self._result_settings = candidate
        self.accept()
