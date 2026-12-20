"""音声・演出設定モーダルダイアログ（BGM・SE・ボイス個別制御と即時反映: CN-AUD-004）."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from shogi_mcp.application.audio_settings import AudioSettings


@dataclass(frozen=True)
class _VolumeChannelWidgets:
    """1 チャンネル（BGM / SE / ボイス）の音量・ミュート操作ウィジェット組."""

    slider: QSlider
    value_label: QLabel
    mute_checkbox: QCheckBox


class AudioSettingsDialog(QDialog):
    """BGM・効果音・キャラボイス音量、ミュート、読み上げ・王手カットイン ON/OFF 設定モーダル."""

    settings_changed = Signal(object)
    save_flush_requested = Signal()

    def __init__(
        self,
        initial_settings: AudioSettings | None = None,
        *,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("音声・演出設定")
        self.setModal(True)
        self.setProperty("dialogRole", "modal")
        self.setMinimumWidth(440)

        self._updating_ui = False
        self._settings = (initial_settings or AudioSettings()).normalized()

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(14)

        title_label = QLabel("音声・演出設定", self)
        title_label.setProperty("labelRole", "sectionTitle")
        root.addWidget(title_label)

        subtitle_label = QLabel(
            "変更内容は即座に反映され、次回起動時にも引き継がれます。",
            self,
        )
        subtitle_label.setProperty("labelRole", "muted")
        subtitle_label.setWordWrap(True)
        root.addWidget(subtitle_label)

        # 音量・ミュートセクション
        volume_card = QFrame(self)
        volume_card.setProperty("panelRole", "audioSection")
        volume_layout = QVBoxLayout(volume_card)
        volume_layout.setContentsMargins(14, 12, 14, 12)
        volume_layout.setSpacing(12)

        volume_heading = QLabel("音量とミュート", volume_card)
        volume_heading.setProperty("labelRole", "cardCaption")
        volume_layout.addWidget(volume_heading)

        self._bgm_channel = self._create_volume_row(volume_card, volume_layout, "BGM")
        self._se_channel = self._create_volume_row(volume_card, volume_layout, "効果音 (SE)")
        self._voice_channel = self._create_volume_row(volume_card, volume_layout, "キャラボイス")

        self.bgm_slider = self._bgm_channel.slider
        self.bgm_value_label = self._bgm_channel.value_label
        self.bgm_mute_checkbox = self._bgm_channel.mute_checkbox

        self.se_slider = self._se_channel.slider
        self.se_value_label = self._se_channel.value_label
        self.se_mute_checkbox = self._se_channel.mute_checkbox

        self.voice_slider = self._voice_channel.slider
        self.voice_value_label = self._voice_channel.value_label
        self.voice_mute_checkbox = self._voice_channel.mute_checkbox

        root.addWidget(volume_card)

        # 演出・読み上げ切替セクション
        effects_card = QFrame(self)
        effects_card.setProperty("panelRole", "audioSection")
        effects_layout = QVBoxLayout(effects_card)
        effects_layout.setContentsMargins(14, 12, 14, 12)
        effects_layout.setSpacing(8)

        effects_heading = QLabel("ボイス・演出", effects_card)
        effects_heading.setProperty("labelRole", "cardCaption")
        effects_layout.addWidget(effects_heading)

        self.tts_enabled_checkbox = QCheckBox(
            "キャラボイス読み上げを有効にする",
            effects_card,
        )
        self.tts_enabled_checkbox.toggled.connect(self._on_control_changed)
        effects_layout.addWidget(self.tts_enabled_checkbox)

        self.cutin_enabled_checkbox = QCheckBox(
            "王手カットイン演出を有効にする",
            effects_card,
        )
        self.cutin_enabled_checkbox.toggled.connect(self._on_control_changed)
        effects_layout.addWidget(self.cutin_enabled_checkbox)

        root.addWidget(effects_card)

        # フッターボタン
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        self.reset_button = QPushButton("既定値に戻す", self)
        self.reset_button.setProperty("btnRole", "secondary")
        self.reset_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_button.clicked.connect(self._on_reset_clicked)
        btn_row.addWidget(self.reset_button)

        btn_row.addStretch(1)

        self.close_button = QPushButton("閉じる", self)
        self.close_button.setProperty("btnRole", "primary")
        self.close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_button.clicked.connect(self.accept)
        btn_row.addWidget(self.close_button)

        root.addLayout(btn_row)

        self.update_settings(self._settings)

    def _create_volume_row(
        self,
        parent: QWidget,
        container_layout: QVBoxLayout,
        label_text: str,
    ) -> _VolumeChannelWidgets:
        row_box = QVBoxLayout()
        row_box.setSpacing(4)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)

        name_label = QLabel(label_text, parent)
        name_label.setProperty("labelRole", "guideStep")
        header.addWidget(name_label)
        header.addStretch(1)

        value_label = QLabel("0%", parent)
        value_label.setProperty("labelRole", "volumeValue")
        value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        value_label.setMinimumWidth(76)
        header.addWidget(value_label)

        mute_checkbox = QCheckBox("ミュート", parent)
        mute_checkbox.toggled.connect(self._on_control_changed)
        header.addWidget(mute_checkbox)

        row_box.addLayout(header)

        slider = QSlider(Qt.Orientation.Horizontal, parent)
        slider.setRange(0, 100)
        slider.setSingleStep(5)
        slider.setPageStep(10)
        slider.valueChanged.connect(self._on_control_changed)
        slider.sliderReleased.connect(self.save_flush_requested.emit)
        row_box.addWidget(slider)

        container_layout.addLayout(row_box)
        return _VolumeChannelWidgets(
            slider=slider,
            value_label=value_label,
            mute_checkbox=mute_checkbox,
        )

    @property
    def settings(self) -> AudioSettings:
        """現在ダイアログに表示されている音声・演出設定を返す."""
        return self._settings

    def update_settings(self, settings: AudioSettings) -> None:
        """外部変更をシグナル抑止付きで UI コントロールへ反映する."""
        normalized = settings.normalized()
        self._settings = normalized
        self._updating_ui = True
        try:
            self._apply_channel_ui(
                self._bgm_channel,
                normalized.bgm_volume,
                normalized.bgm_muted,
            )
            self._apply_channel_ui(
                self._se_channel,
                normalized.se_volume,
                normalized.se_muted,
            )
            self._apply_channel_ui(
                self._voice_channel,
                normalized.voice_volume,
                normalized.voice_muted,
            )
            self.tts_enabled_checkbox.setChecked(normalized.tts_enabled)
            self.cutin_enabled_checkbox.setChecked(normalized.cutin_enabled)
            self._sync_voice_enabled_state(normalized)
        finally:
            self._updating_ui = False

    @staticmethod
    def _apply_channel_ui(
        channel: _VolumeChannelWidgets,
        volume: float,
        muted: bool,
    ) -> None:
        percent = max(0, min(100, round(volume * 100)))
        channel.slider.setValue(percent)
        channel.value_label.setText(f"{percent}%" if not muted else f"{percent}% (消音)")
        channel.mute_checkbox.setChecked(muted)

    def _sync_voice_enabled_state(self, settings: AudioSettings) -> None:
        voice_active = settings.tts_enabled
        self._voice_channel.slider.setEnabled(voice_active)
        self._voice_channel.mute_checkbox.setEnabled(voice_active)

    def _build_settings_from_ui(self) -> AudioSettings:
        return AudioSettings(
            bgm_volume=self.bgm_slider.value() / 100.0,
            se_volume=self.se_slider.value() / 100.0,
            voice_volume=self.voice_slider.value() / 100.0,
            bgm_muted=self.bgm_mute_checkbox.isChecked(),
            se_muted=self.se_mute_checkbox.isChecked(),
            voice_muted=self.voice_mute_checkbox.isChecked(),
            tts_enabled=self.tts_enabled_checkbox.isChecked(),
            cutin_enabled=self.cutin_enabled_checkbox.isChecked(),
        ).normalized()

    def _on_control_changed(self) -> None:
        if self._updating_ui:
            return
        updated = self._build_settings_from_ui()
        self._settings = updated
        self._updating_ui = True
        try:
            self._apply_channel_ui(self._bgm_channel, updated.bgm_volume, updated.bgm_muted)
            self._apply_channel_ui(self._se_channel, updated.se_volume, updated.se_muted)
            self._apply_channel_ui(self._voice_channel, updated.voice_volume, updated.voice_muted)
            self._sync_voice_enabled_state(updated)
        finally:
            self._updating_ui = False
        self.settings_changed.emit(updated)

    def _on_reset_clicked(self) -> None:
        defaults = AudioSettings()
        self.update_settings(defaults)
        self.settings_changed.emit(defaults)
        self.save_flush_requested.emit()
