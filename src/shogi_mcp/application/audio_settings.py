"""音声・演出設定（BGM・SE・キャラボイス音量／ミュート／演出 ON-OFF）のローカル永続化ストア.

既定保存先は Windows では `%APPDATA%/Shogi_MCP/audio_settings.json`（非 Windows 等は
`~/.config/Shogi_MCP/audio_settings.json`）とし、テスト時は DI で保存先を差し替えられる。
未保存・JSON 破損・不正値時は例外でクラッシュせず安全な既定値へフォールバックする (CN-AUD-004).
"""

from __future__ import annotations

import contextlib
import json
import logging
import math
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from shogi_mcp.application.persona_store import default_persona_storage_dir

logger = logging.getLogger(__name__)

AUDIO_SETTINGS_FILENAME = "audio_settings.json"
_AUDIO_SETTINGS_SCHEMA_VERSION = 1

DEFAULT_BGM_VOLUME = 0.7
DEFAULT_SE_VOLUME = 0.8
DEFAULT_VOICE_VOLUME = 0.9


def _clamp_volume(value: Any, *, default: float) -> float:
    """任意の値を 0.0〜1.0 の有限な浮動小数へ正規化する."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    numeric = float(value)
    if not math.isfinite(numeric):
        return default
    if numeric < 0.0:
        return 0.0
    if numeric > 1.0:
        return 1.0
    return numeric


def _parse_bool(value: Any, *, default: bool) -> bool:
    """任意の値を真偽値へ正規化する（bool 以外は既定値へ復帰）."""
    if isinstance(value, bool):
        return value
    return default


@dataclass(frozen=True)
class AudioSettings:
    """永続化される音声・演出設定一式 (CN-AUD-004)."""

    bgm_volume: float = DEFAULT_BGM_VOLUME
    se_volume: float = DEFAULT_SE_VOLUME
    voice_volume: float = DEFAULT_VOICE_VOLUME
    bgm_muted: bool = False
    se_muted: bool = False
    voice_muted: bool = False
    tts_enabled: bool = True
    cutin_enabled: bool = True

    def normalized(self) -> AudioSettings:
        """各フィールドを安全な範囲・型へ正規化したインスタンスを返す."""
        return AudioSettings(
            bgm_volume=_clamp_volume(self.bgm_volume, default=DEFAULT_BGM_VOLUME),
            se_volume=_clamp_volume(self.se_volume, default=DEFAULT_SE_VOLUME),
            voice_volume=_clamp_volume(self.voice_volume, default=DEFAULT_VOICE_VOLUME),
            bgm_muted=_parse_bool(self.bgm_muted, default=False),
            se_muted=_parse_bool(self.se_muted, default=False),
            voice_muted=_parse_bool(self.voice_muted, default=False),
            tts_enabled=_parse_bool(self.tts_enabled, default=True),
            cutin_enabled=_parse_bool(self.cutin_enabled, default=True),
        )

    @property
    def effective_bgm_volume(self) -> float:
        """ミュート状態を反映した実効 BGM 音量（0.0〜1.0）を返す."""
        if self.bgm_muted:
            return 0.0
        return _clamp_volume(self.bgm_volume, default=DEFAULT_BGM_VOLUME)

    @property
    def effective_se_volume(self) -> float:
        """ミュート状態を反映した実効 SE 音量（0.0〜1.0）を返す."""
        if self.se_muted:
            return 0.0
        return _clamp_volume(self.se_volume, default=DEFAULT_SE_VOLUME)

    @property
    def effective_voice_volume(self) -> float:
        """ミュートおよび TTS 有効状態を反映した実効ボイス音量（0.0〜1.0）を返す."""
        if self.voice_muted or not self.tts_enabled:
            return 0.0
        return _clamp_volume(self.voice_volume, default=DEFAULT_VOICE_VOLUME)


class AudioSettingsStore:
    """`audio_settings.json` の安全な読み込み・アトミック書き込みを担うストア."""

    def __init__(self, base_dir: Path | None = None) -> None:
        self._base_dir = base_dir if base_dir is not None else default_persona_storage_dir()

    @property
    def base_dir(self) -> Path:
        """設定保存先のルートディレクトリを返す."""
        return self._base_dir

    @property
    def settings_path(self) -> Path:
        """設定 JSON ファイルのフルパスを返す."""
        return self._base_dir / AUDIO_SETTINGS_FILENAME

    def load(self) -> AudioSettings:
        """保存済み設定を読み込む。未存在・破損・不正値時は既定値へ安全復帰する."""
        path = self.settings_path
        if not path.is_file():
            return AudioSettings()

        try:
            raw_text = path.read_text(encoding="utf-8")
            data = json.loads(raw_text)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            logger.warning(
                "音声・演出設定ファイルの読み込みに失敗したため既定値へ復帰します: %s",
                exc,
            )
            return AudioSettings()

        if not isinstance(data, dict):
            logger.warning("音声・演出設定ファイルの形式が不正のため既定値へ復帰します。")
            return AudioSettings()

        return AudioSettings(
            bgm_volume=_clamp_volume(data.get("bgm_volume"), default=DEFAULT_BGM_VOLUME),
            se_volume=_clamp_volume(data.get("se_volume"), default=DEFAULT_SE_VOLUME),
            voice_volume=_clamp_volume(data.get("voice_volume"), default=DEFAULT_VOICE_VOLUME),
            bgm_muted=_parse_bool(data.get("bgm_muted"), default=False),
            se_muted=_parse_bool(data.get("se_muted"), default=False),
            voice_muted=_parse_bool(data.get("voice_muted"), default=False),
            tts_enabled=_parse_bool(data.get("tts_enabled"), default=True),
            cutin_enabled=_parse_bool(data.get("cutin_enabled"), default=True),
        )

    def save(self, settings: AudioSettings) -> None:
        """設定 JSON をアトミック書き込みで安全に保存する."""
        normalized = settings.normalized()
        self._base_dir.mkdir(parents=True, exist_ok=True)
        payload: dict[str, Any] = {
            "schema_version": _AUDIO_SETTINGS_SCHEMA_VERSION,
            "bgm_volume": normalized.bgm_volume,
            "se_volume": normalized.se_volume,
            "voice_volume": normalized.voice_volume,
            "bgm_muted": normalized.bgm_muted,
            "se_muted": normalized.se_muted,
            "voice_muted": normalized.voice_muted,
            "tts_enabled": normalized.tts_enabled,
            "cutin_enabled": normalized.cutin_enabled,
        }
        serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"

        fd, tmp_name = tempfile.mkstemp(
            prefix=".audio_settings_",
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
