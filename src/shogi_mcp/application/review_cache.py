"""振り返り解析キャッシュ（`reviews/<record_id>.json`）の安全な永続化ストア."""

from __future__ import annotations

import contextlib
import logging
import os
import re
import tempfile
from pathlib import Path

from shogi_mcp.application.persona_store import default_persona_storage_dir
from shogi_mcp.application.review_models import (
    REVIEW_CACHE_DIRNAME,
    REVIEW_HISTORY_DIRNAME,
    GameReviewResult,
    ReviewThresholds,
)
from shogi_mcp.domain import Turn

logger = logging.getLogger(__name__)

_SAFE_RECORD_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def validate_review_record_id(record_id: str) -> str:
    """解析キャッシュの `record_id` をパストラバーサル防止のため厳格検証する."""
    if not isinstance(record_id, str) or not _SAFE_RECORD_ID_RE.fullmatch(record_id):
        raise ValueError(f"不正な record_id です: {record_id!r}")
    return record_id


class ReviewCacheStore:
    """`reviews/<record_id>.json` の安全なアトミック保存・読み込みストア."""

    def __init__(self, base_dir: Path | None = None) -> None:
        self._base_dir = (
            base_dir
            if base_dir is not None
            else default_persona_storage_dir() / REVIEW_HISTORY_DIRNAME / REVIEW_CACHE_DIRNAME
        )

    @property
    def base_dir(self) -> Path:
        """キャッシュ保存先ディレクトリを返す."""
        return self._base_dir

    def cache_path(self, record_id: str) -> Path:
        """検証済み `record_id` に対応するキャッシュ JSON パスを返す（トラバーサル拒否）."""
        safe_id = validate_review_record_id(record_id)
        candidate = (self._base_dir / f"{safe_id}.json").resolve()
        resolved_base = self._base_dir.resolve()
        if not candidate.is_relative_to(resolved_base):
            raise ValueError(f"キャッシュ保存先外のパスは指定できません: {record_id!r}")
        return candidate

    def save(self, record_id: str, result: GameReviewResult) -> Path:
        """解析結果をアトミック書き込みで保存する."""
        path = self.cache_path(record_id)
        self._base_dir.mkdir(parents=True, exist_ok=True)
        serialized = result.to_json()

        fd, tmp_name = tempfile.mkstemp(
            prefix=".review_cache_",
            suffix=".tmp",
            dir=str(self._base_dir),
        )
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(serialized)
            os.replace(tmp_path, path)
        except Exception:
            with contextlib.suppress(OSError):
                tmp_path.unlink(missing_ok=True)
            raise
        return path

    def load(
        self,
        record_id: str,
        *,
        expected_target_turn: Turn | None = None,
        expected_moves_sha256: str | None = None,
        expected_engine_id: str | None = None,
        expected_thresholds: ReviewThresholds | None = None,
        expected_initial_sfen: str | None = None,
    ) -> GameReviewResult | None:
        """保存済み解析結果を読み込む。未存在・破損・条件不一致時は `None` を返す."""
        path = self.cache_path(record_id)
        if not path.is_file():
            return None

        try:
            raw_text = path.read_text(encoding="utf-8")
            result = GameReviewResult.from_json(raw_text)
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            logger.warning(
                "振り返り解析キャッシュの読込に失敗したため再解析へ復帰します (%s): %s",
                path.name,
                exc,
            )
            return None

        if not result.is_compatible_with(
            target_turn=expected_target_turn,
            moves_sha256=expected_moves_sha256,
            engine_id=expected_engine_id,
            thresholds=expected_thresholds,
            initial_sfen=expected_initial_sfen,
        ):
            logger.info(
                "振り返り解析キャッシュの条件が一致しないため再解析へフォールバックします (%s)",
                path.name,
            )
            return None
        return result

    def delete(self, record_id: str) -> bool:
        """キャッシュファイルが存在すれば削除して True を返す."""
        path = self.cache_path(record_id)
        if not path.is_file():
            return False
        path.unlink()
        return True
