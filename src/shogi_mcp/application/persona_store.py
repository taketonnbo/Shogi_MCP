"""キャラクター選択およびカスタム立ち絵・アイコン設定のローカル永続化ストア.

既定保存先は Windows では `%APPDATA%/Shogi_MCP/`（非 Windows や未設定時は
`~/.config/Shogi_MCP/`）とし、テスト時は DI で任意のベースディレクトリを差し替えられる。
設定ファイル未存在・破損・参照画像欠落時は例外でクラッシュせず既定値へ安全フォールバックする。
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from shogi_mcp.application.persona import (
    ALL_PERSONA_IDS,
    DEFAULT_VOICE_ID,
    DEFAULT_VOICE_SPEED,
    PERSONA_ID_CUSTOM,
    PERSONA_ID_DEFAULT,
    AgentPersona,
    AvatarCropRect,
    CustomPersonaConfig,
    build_custom_persona,
    clamp_voice_speed,
    get_default_persona,
    get_preset_persona,
    normalize_voice_id,
)

logger = logging.getLogger(__name__)

SETTINGS_FILENAME = "persona_settings.json"
CUSTOM_ASSETS_DIRNAME = "persona_assets"
_SETTINGS_SCHEMA_VERSION = 1
_ALLOWED_IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp"})


def default_persona_storage_dir() -> Path:
    """ローカル設定保存ディレクトリ（既定: Windows では `%APPDATA%/Shogi_MCP`）を返す."""
    appdata = os.environ.get("APPDATA", "").strip()
    if appdata:
        return Path(appdata) / "Shogi_MCP"
    return Path.home() / ".config" / "Shogi_MCP"


@dataclass(frozen=True)
class PersonaSettings:
    """永続化されるキャラクター選択状態とカスタム設定一式."""

    selected_persona_id: str = PERSONA_ID_DEFAULT
    custom: CustomPersonaConfig = CustomPersonaConfig()

    def resolve_active_persona(self) -> AgentPersona:
        """現在の選択 ID に応じた有効な `AgentPersona` を構築する."""
        if self.selected_persona_id == PERSONA_ID_CUSTOM:
            return build_custom_persona(self.custom)
        if self.selected_persona_id in ALL_PERSONA_IDS:
            return get_preset_persona(self.selected_persona_id)
        return get_default_persona()


def _safe_float(value: object, default: float) -> float:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return float(value)
    return default


def _existing_file_or_none(raw: object, *, allowed_dir: Path) -> str | None:
    """`allowed_dir` 配下の絶対パスかつ実在ファイルのみを許可し、それ以外は None を返す."""
    if not isinstance(raw, str):
        return None
    trimmed = raw.strip()
    if not trimmed or trimmed.startswith(("\\\\", "//")):
        return None
    try:
        path = Path(trimmed)
        if not path.is_absolute():
            return None
        resolved_allowed = allowed_dir.resolve()
        resolved_path = path.resolve()
        if not resolved_path.is_relative_to(resolved_allowed):
            return None
        if resolved_path.is_file():
            return str(resolved_path)
    except OSError:
        return None
    return None


class PersonaSettingsStore:
    """`persona_settings.json` およびカスタム画像ファイルの安全な読み書きを担うストア."""

    def __init__(self, base_dir: Path | None = None) -> None:
        self._base_dir = base_dir if base_dir is not None else default_persona_storage_dir()

    @property
    def base_dir(self) -> Path:
        """設定ファイル・カスタム画像のルートディレクトリを返す."""
        return self._base_dir

    @property
    def settings_path(self) -> Path:
        """設定 JSON ファイルのフルパスを返す."""
        return self._base_dir / SETTINGS_FILENAME

    @property
    def custom_assets_dir(self) -> Path:
        """カスタム立ち絵・切り抜き丸形アイコンの保存先ディレクトリを返す."""
        return self._base_dir / CUSTOM_ASSETS_DIRNAME

    def load(self) -> PersonaSettings:
        """保存済み設定を読み込む。未存在・破損・欠落時は安全にフォールバックする."""
        path = self.settings_path
        if not path.is_file():
            return PersonaSettings()

        try:
            raw_text = path.read_text(encoding="utf-8")
            data = json.loads(raw_text)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            logger.warning(
                "キャラクター設定ファイルの読み込みに失敗したため既定値へ復帰します: %s",
                exc,
            )
            return PersonaSettings()

        if not isinstance(data, dict):
            logger.warning("キャラクター設定ファイルのルート形式が不正のため既定値へ復帰します。")
            return PersonaSettings()

        selected_raw = data.get("selected_persona_id", PERSONA_ID_DEFAULT)
        selected_id = (
            selected_raw
            if isinstance(selected_raw, str) and selected_raw in ALL_PERSONA_IDS
            else PERSONA_ID_DEFAULT
        )

        custom_raw = data.get("custom")
        custom_config = self._parse_custom_config(custom_raw)
        return PersonaSettings(selected_persona_id=selected_id, custom=custom_config)

    def _parse_custom_config(self, raw: object) -> CustomPersonaConfig:
        if not isinstance(raw, dict):
            return CustomPersonaConfig()

        name_raw = raw.get("display_name", "")
        profile_raw = raw.get("profile_text", "")
        display_name = name_raw if isinstance(name_raw, str) else ""
        profile_text = profile_raw if isinstance(profile_raw, str) else ""

        standing_path = _existing_file_or_none(
            raw.get("standing_image_path"),
            allowed_dir=self.custom_assets_dir,
        )
        avatar_path = _existing_file_or_none(
            raw.get("avatar_image_path"),
            allowed_dir=self.custom_assets_dir,
        )

        crop_raw = raw.get("crop")
        if isinstance(crop_raw, dict):
            crop = AvatarCropRect(
                offset_x=_safe_float(crop_raw.get("offset_x"), 0.0),
                offset_y=_safe_float(crop_raw.get("offset_y"), 0.0),
                zoom=_safe_float(crop_raw.get("zoom"), 1.0),
            ).clamped()
        else:
            crop = AvatarCropRect()

        return CustomPersonaConfig(
            display_name=display_name,
            profile_text=profile_text,
            standing_image_path=standing_path,
            avatar_image_path=avatar_path,
            crop=crop,
            voice_id=normalize_voice_id(raw.get("voice_id"), default=DEFAULT_VOICE_ID),
            voice_speed=clamp_voice_speed(raw.get("voice_speed"), default=DEFAULT_VOICE_SPEED),
        )

    def save(self, settings: PersonaSettings) -> None:
        """設定 JSON をアトミック書き込みで安全に保存する."""
        self._base_dir.mkdir(parents=True, exist_ok=True)
        clamped_crop = settings.custom.crop.clamped()
        selected_id = (
            settings.selected_persona_id
            if settings.selected_persona_id in ALL_PERSONA_IDS
            else PERSONA_ID_DEFAULT
        )
        payload: dict[str, Any] = {
            "schema_version": _SETTINGS_SCHEMA_VERSION,
            "selected_persona_id": selected_id,
            "custom": {
                "display_name": settings.custom.display_name,
                "profile_text": settings.custom.profile_text,
                "standing_image_path": settings.custom.standing_image_path,
                "avatar_image_path": settings.custom.avatar_image_path,
                "crop": {
                    "offset_x": clamped_crop.offset_x,
                    "offset_y": clamped_crop.offset_y,
                    "zoom": clamped_crop.zoom,
                },
                "voice_id": normalize_voice_id(settings.custom.voice_id),
                "voice_speed": clamp_voice_speed(settings.custom.voice_speed),
            },
        }
        serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"

        fd, tmp_name = tempfile.mkstemp(
            prefix=".persona_settings_",
            suffix=".tmp",
            dir=str(self._base_dir),
        )
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(serialized)
            os.replace(tmp_path, self.settings_path)
        except Exception:
            with contextlib.suppress(OSError):
                tmp_path.unlink(missing_ok=True)
            raise

    def resolve_active_persona(self) -> AgentPersona:
        """保存済み設定を読み込み、現在有効な `AgentPersona` を返す."""
        return self.load().resolve_active_persona()

    def import_custom_standing_image(self, source_path: Path) -> Path:
        """ユーザーが選択した立ち絵画像をローカル保存先へアトミックにコピーしてパスを返す."""
        if not source_path.is_file():
            raise FileNotFoundError(f"立ち絵画像が見つかりません: {source_path}")
        suffix = source_path.suffix.lower()
        if suffix not in _ALLOWED_IMAGE_SUFFIXES:
            allowed = ", ".join(sorted(_ALLOWED_IMAGE_SUFFIXES))
            raise ValueError(
                f"未対応の画像形式です（{source_path.suffix or '拡張子なし'}）。対応形式: {allowed}"
            )
        self.custom_assets_dir.mkdir(parents=True, exist_ok=True)
        dest_path = self.custom_assets_dir / f"custom_standing{suffix}"
        if source_path.resolve() != dest_path.resolve():
            fd, tmp_name = tempfile.mkstemp(
                prefix=".custom_standing_",
                suffix=f"{suffix}.tmp",
                dir=str(self.custom_assets_dir),
            )
            os.close(fd)
            tmp_path = Path(tmp_name)
            try:
                shutil.copy2(source_path, tmp_path)
                os.replace(tmp_path, dest_path)
            except Exception:
                with contextlib.suppress(OSError):
                    tmp_path.unlink(missing_ok=True)
                raise

        # 置換成功後にのみ旧拡張子の立ち絵ファイルを整理する
        for old_file in self.custom_assets_dir.glob("custom_standing.*"):
            if old_file.resolve() != dest_path.resolve():
                with contextlib.suppress(OSError):
                    old_file.unlink()
        return dest_path

    def save_custom_avatar_bytes(self, png_bytes: bytes) -> Path:
        """切り抜き済み丸形アイコンの PNG バイト列をローカル保存先へ書き込む."""
        if not png_bytes:
            raise ValueError("空のアイコン画像データは保存できません。")
        self.custom_assets_dir.mkdir(parents=True, exist_ok=True)
        dest_path = self.custom_assets_dir / "custom_avatar.png"
        fd, tmp_name = tempfile.mkstemp(
            prefix=".custom_avatar_",
            suffix=".tmp",
            dir=str(self.custom_assets_dir),
        )
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(png_bytes)
            os.replace(tmp_path, dest_path)
        except Exception:
            with contextlib.suppress(OSError):
                tmp_path.unlink(missing_ok=True)
            raise
        return dest_path
