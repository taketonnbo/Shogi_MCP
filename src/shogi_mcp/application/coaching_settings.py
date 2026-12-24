"""コーチングモード設定のローカル永続化ストア (CN-COACH-006).

既定保存先は Windows では `%APPDATA%/Shogi_MCP/coaching_settings.json`（非 Windows 等は
`~/.config/Shogi_MCP/coaching_settings.json`）とし、テスト時は DI で保存先を差し替えられる。
未保存・JSON 破損・未知値時は例外でクラッシュせず安全な既定値
（`SupportFrequency.NORMAL` 等）へフォールバックする。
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

from shogi_mcp.application.coaching import DEFAULT_SUPPORT_FREQUENCY, SupportFrequency
from shogi_mcp.application.persona_store import default_persona_storage_dir
from shogi_mcp.domain import DEFAULT_GAME_MODE, GameMode, Turn
from shogi_mcp.engine import DEFAULT_STRENGTH_LEVEL, StrengthLevel

logger = logging.getLogger(__name__)

COACHING_SETTINGS_FILENAME = "coaching_settings.json"
DEFAULT_COACH_STRENGTH_LEVEL: StrengthLevel = StrengthLevel.MATSU
DEFAULT_HUMAN_TURN: Turn = Turn.SENTE
_COACHING_SETTINGS_SCHEMA_VERSION = 1

_HUMAN_TURN_RAW_MAP: dict[str, Turn] = {
    "sente": Turn.SENTE,
    "b": Turn.SENTE,
    "先手": Turn.SENTE,
    "gote": Turn.GOTE,
    "w": Turn.GOTE,
    "後手": Turn.GOTE,
}


def _normalize_human_turn(raw: object, *, default: Turn = DEFAULT_HUMAN_TURN) -> Turn:
    """任意入力から担当手番 `Turn` を安全に復元する。不正値時は既定値へフォールバック."""
    if isinstance(raw, Turn):
        return raw
    if not isinstance(raw, str):
        return default
    return _HUMAN_TURN_RAW_MAP.get(raw.strip().lower(), default)


@dataclass(frozen=True)
class CoachingSettings:
    """永続化されるコーチングモード設定 (CN-COACH-006)."""

    support_frequency: SupportFrequency = DEFAULT_SUPPORT_FREQUENCY
    last_game_mode: GameMode = DEFAULT_GAME_MODE
    bot_strength_level: StrengthLevel = DEFAULT_STRENGTH_LEVEL
    coach_strength_level: StrengthLevel = DEFAULT_COACH_STRENGTH_LEVEL
    last_human_turn: Turn = DEFAULT_HUMAN_TURN

    def normalized(self) -> CoachingSettings:
        """各フィールドを安全な許容値へ正規化した `CoachingSettings` を返す.

        コーチ側の解析強さは常に賢さ最大（松: `StrengthLevel.MATSU`）固定とする。
        """
        return CoachingSettings(
            support_frequency=SupportFrequency.from_raw(
                self.support_frequency,
                default=DEFAULT_SUPPORT_FREQUENCY,
            ),
            last_game_mode=GameMode.from_raw(
                self.last_game_mode,
                default=DEFAULT_GAME_MODE,
            ),
            bot_strength_level=StrengthLevel.from_raw(
                self.bot_strength_level,
                default=DEFAULT_STRENGTH_LEVEL,
            ),
            coach_strength_level=DEFAULT_COACH_STRENGTH_LEVEL,
            last_human_turn=_normalize_human_turn(
                self.last_human_turn,
                default=DEFAULT_HUMAN_TURN,
            ),
        )


class CoachingSettingsStore:
    """`coaching_settings.json` の安全な読み込み・アトミック書き込みを担うストア."""

    def __init__(self, base_dir: Path | None = None) -> None:
        self._base_dir = base_dir if base_dir is not None else default_persona_storage_dir()

    @property
    def base_dir(self) -> Path:
        """設定保存先のルートディレクトリを返す."""
        return self._base_dir

    @property
    def settings_path(self) -> Path:
        """設定 JSON ファイルのフルパスを返す."""
        return self._base_dir / COACHING_SETTINGS_FILENAME

    def load(self) -> CoachingSettings:
        """保存済み設定を読み込む。未存在・破損・不正値時は安全な既定値へ復帰する."""
        path = self.settings_path
        if not path.is_file():
            return CoachingSettings()

        try:
            raw_text = path.read_text(encoding="utf-8")
            data = json.loads(raw_text)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            logger.warning(
                "コーチング設定ファイルの読み込みに失敗したため既定値へ復帰します: %s",
                exc,
            )
            return CoachingSettings()

        if not isinstance(data, dict):
            logger.warning("コーチング設定ファイルの形式が不正のため既定値へ復帰します。")
            return CoachingSettings()

        return CoachingSettings(
            support_frequency=SupportFrequency.from_raw(
                data.get("support_frequency"),
                default=DEFAULT_SUPPORT_FREQUENCY,
            ),
            last_game_mode=GameMode.from_raw(
                data.get("last_game_mode"),
                default=DEFAULT_GAME_MODE,
            ),
            bot_strength_level=StrengthLevel.from_raw(
                data.get("bot_strength_level"),
                default=DEFAULT_STRENGTH_LEVEL,
            ),
            coach_strength_level=DEFAULT_COACH_STRENGTH_LEVEL,
            last_human_turn=_normalize_human_turn(
                data.get("last_human_turn"),
                default=DEFAULT_HUMAN_TURN,
            ),
        )

    def save(self, settings: CoachingSettings) -> None:
        """設定 JSON をアトミック書き込みで安全に保存する."""
        self._base_dir.mkdir(parents=True, exist_ok=True)
        normalized = settings.normalized()
        payload: dict[str, Any] = {
            "schema_version": _COACHING_SETTINGS_SCHEMA_VERSION,
            "support_frequency": normalized.support_frequency.value,
            "last_game_mode": normalized.last_game_mode.value,
            "bot_strength_level": normalized.bot_strength_level.value,
            "coach_strength_level": normalized.coach_strength_level.value,
            "last_human_turn": normalized.last_human_turn.value,
        }
        serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"

        fd, tmp_name = tempfile.mkstemp(
            prefix=".coaching_settings_",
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

    def resolve_support_frequency(self) -> SupportFrequency:
        """保存済み設定を読み込み、有効な `SupportFrequency` を返す."""
        return self.load().support_frequency

    def resolve_last_game_mode(self) -> GameMode:
        """保存済み設定を読み込み、最後に選択した `GameMode` を返す."""
        return self.load().last_game_mode

    def resolve_last_human_turn(self) -> Turn:
        """保存済み設定を読み込み、最後に選択した担当手番 `Turn` を返す."""
        return self.load().last_human_turn
