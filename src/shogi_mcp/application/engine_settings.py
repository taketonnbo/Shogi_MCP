"""内蔵将棋エンジンの強さレベル（梅・竹・松）設定のローカル永続化ストア (CN-ENG-005).

既定保存先は Windows では `%APPDATA%/Shogi_MCP/engine_settings.json`（非 Windows 等は
`~/.config/Shogi_MCP/engine_settings.json`）とし、テスト時は DI で保存先を差し替えられる。
未保存・JSON 破損・未知値時は例外でクラッシュせず既定値（竹：中級）へ安全フォールバックする。
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from shogi_mcp.application.persona_store import default_persona_storage_dir
from shogi_mcp.engine import DEFAULT_STRENGTH_LEVEL, StrengthLevel

logger = logging.getLogger(__name__)

ENGINE_SETTINGS_FILENAME = "engine_settings.json"
_ENGINE_SETTINGS_SCHEMA_VERSION = 1


@dataclass(frozen=True)
class EngineSettings:
    """永続化される内蔵将棋エンジン設定."""

    strength_level: StrengthLevel = DEFAULT_STRENGTH_LEVEL


class EngineSettingsStore:
    """`engine_settings.json` の安全な読み込み・アトミック書き込みを担うストア."""

    def __init__(self, base_dir: Path | None = None) -> None:
        self._base_dir = base_dir if base_dir is not None else default_persona_storage_dir()

    @property
    def base_dir(self) -> Path:
        """設定保存先のルートディレクトリを返す."""
        return self._base_dir

    @property
    def settings_path(self) -> Path:
        """設定 JSON ファイルのフルパスを返す."""
        return self._base_dir / ENGINE_SETTINGS_FILENAME

    def load(self) -> EngineSettings:
        """保存済み設定を読み込む。未存在・破損・不正値時は安全に竹（中級）へ復帰する."""
        path = self.settings_path
        if not path.is_file():
            return EngineSettings()

        try:
            raw_text = path.read_text(encoding="utf-8")
            data = json.loads(raw_text)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            logger.warning(
                "エンジン強さ設定ファイルの読み込みに失敗したため既定値（竹）へ復帰します: %s",
                exc,
            )
            return EngineSettings()

        if not isinstance(data, dict):
            logger.warning("エンジン強さ設定ファイルの形式が不正のため既定値（竹）へ復帰します。")
            return EngineSettings()

        level = StrengthLevel.from_raw(data.get("strength_level"), default=DEFAULT_STRENGTH_LEVEL)
        return EngineSettings(strength_level=level)

    def save(self, settings: EngineSettings) -> None:
        """設定 JSON をアトミック書き込みで安全に保存する."""
        self._base_dir.mkdir(parents=True, exist_ok=True)
        level = StrengthLevel.from_raw(settings.strength_level, default=DEFAULT_STRENGTH_LEVEL)
        payload: dict[str, Any] = {
            "schema_version": _ENGINE_SETTINGS_SCHEMA_VERSION,
            "strength_level": level.value,
        }
        serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"

        fd, tmp_name = tempfile.mkstemp(
            prefix=".engine_settings_",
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

    def resolve_strength_level(self) -> StrengthLevel:
        """保存済み設定を読み込み、有効な `StrengthLevel` を返す."""
        return self.load().strength_level
