"""ローカル対局履歴ストア（Protocol＋index.json/.kif ファイル実装）.

既存の `*_settings.json` ストアと統一された `%APPDATA%/Shogi_MCP/history/` 構成
（非 Windows や `APPDATA` 未設定時は `~/.config/Shogi_MCP/history/`）で、
DB 不要の永続化と将来の SQLite 等への差し替え可能な `Protocol` 分離を提供する
(`CN-APP-001`, `CN-APP-003`, `CN-APP-INV-001`, `CN-COACH-INV-001`, `CN-COACH-INV-006`).

アプリケーション層の境界を厳守し、`domain`・`engine`・Python 標準ライブラリのみに依存する。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import tempfile
import threading
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from shogi_mcp.application.persona_store import default_persona_storage_dir
from shogi_mcp.domain import (
    GameEndReason,
    GameResult,
    KifHeader,
    KifParseError,
    KifRecord,
    Move,
    Turn,
    decode_kif_bytes,
    export_kif,
    parse_kif,
)
from shogi_mcp.engine import StrengthLevel

logger = logging.getLogger(__name__)

HISTORY_DIRNAME = "history"
HISTORY_INDEX_FILENAME = "index.json"
HISTORY_RECORDS_DIRNAME = "records"
HISTORY_REVIEWS_DIRNAME = "reviews"
DEFAULT_MAX_HISTORY_RECORDS = 200
HISTORY_SCHEMA_VERSION = 1

_COACHING_EVENT_LABEL = "Shogi_MCP コーチング"
_NORMAL_EVENT_LABEL = "Shogi_MCP 対局"

_SOURCE_LABELS_JA: dict[str, str] = {
    "normal": "通常対局",
    "coaching": "コーチング",
    "kif_import": "棋譜取込",
}

_TURN_VALUES: dict[str, Turn] = {
    Turn.SENTE.value: Turn.SENTE,
    Turn.GOTE.value: Turn.GOTE,
}

_END_REASON_VALUES: dict[str, GameEndReason] = {r.value: r for r in GameEndReason}


def default_history_storage_dir() -> Path:
    """既定の対局履歴保存ディレクトリ（`%APPDATA%/Shogi_MCP/history`）を返す."""
    return default_persona_storage_dir() / HISTORY_DIRNAME


class MatchHistorySource(StrEnum):
    """対局履歴の記録元種別."""

    NORMAL = "normal"
    COACHING = "coaching"
    KIF_IMPORT = "kif_import"

    @property
    def label_ja(self) -> str:
        """表示用の日本語ラベルを返す."""
        return _SOURCE_LABELS_JA[self.value]

    @classmethod
    def from_raw(
        cls,
        raw: object,
        *,
        default: MatchHistorySource | None = None,
    ) -> MatchHistorySource:
        """任意入力から `MatchHistorySource` を安全に復元する."""
        fallback = default if default is not None else cls.NORMAL
        if isinstance(raw, cls):
            return raw
        if not isinstance(raw, str):
            return fallback
        normalized = raw.strip().lower()
        for member in cls:
            if member.value == normalized:
                return member
        return fallback


def compute_moves_sha256(moves: Sequence[Move | str]) -> str:
    """正規化 USI 手順列の SHA-256 ダイジェスト（hex）を決定論的に算出する."""
    tokens = [m.to_usi() if isinstance(m, Move) else m.strip() for m in moves]
    payload = " ".join(tokens).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _is_safe_relative_filename(filename: str, *, suffix: str) -> bool:
    """指定ディレクトリ直下の安全な相対ファイル名（拡張子一致）か検証する."""
    if not filename or "\x00" in filename:
        return False
    if "/" in filename or "\\" in filename or ":" in filename:
        return False
    if filename in {".", ".."} or ".." in filename:
        return False
    path = Path(filename)
    if path.is_absolute() or path.name != filename:
        return False
    return filename.lower().endswith(suffix.lower())


def _resolve_safe_child_path(parent_dir: Path, filename: str, *, suffix: str) -> Path:
    """パストラバーサルおよびシンボリックリンク脱出を防いで子ファイルパスを解決する."""
    if not _is_safe_relative_filename(filename, suffix=suffix):
        raise ValueError(f"不正な履歴ファイル名です: {filename!r}")
    parent_resolved = parent_dir.resolve()
    candidate = (parent_dir / filename).resolve()
    if not candidate.is_relative_to(parent_resolved) or candidate.parent != parent_resolved:
        raise ValueError(f"許可ディレクトリ外へのパス参照は拒否されました: {filename!r}")
    return candidate


def _ensure_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _format_utc_iso(dt: datetime) -> str:
    return _ensure_utc(dt).isoformat()


def _parse_iso_datetime(raw: object) -> datetime | None:
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _parse_kif_start_datetime(raw: str | None) -> datetime | None:
    if not raw:
        return None
    text = raw.strip()
    for fmt in ("%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(text, fmt).astimezone(UTC)
        except ValueError:
            continue
    return _parse_iso_datetime(text)


def _atomic_write_text(path: Path, text: str, *, prefix: str) -> None:
    """UTF-8 テキストを一時ファイル＋`os.replace` でアトミックに書き込む."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=prefix, suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp_path, path)
    except Exception:
        with contextlib.suppress(OSError):
            tmp_path.unlink(missing_ok=True)
        raise


def _optional_str(raw: object) -> str | None:
    if isinstance(raw, str):
        trimmed = raw.strip()
        return trimmed if trimmed else None
    return None


@dataclass(frozen=True)
class MatchHistoryEntry:
    """対局履歴インデックスに保持される 1 局分のメタデータ値オブジェクト."""

    record_id: str
    kif_filename: str
    source: MatchHistorySource
    played_at: str
    sente_name: str
    gote_name: str
    human_turn: Turn | None = None
    winner_turn: Turn | None = None
    end_reason: GameEndReason | None = None
    move_count: int = 0
    moves_sha256: str = ""
    event: str | None = None
    persona_id: str | None = None
    strength_level: StrengthLevel | None = None
    review_filename: str | None = None
    result_summary_ja: str = ""

    def to_dict(self) -> dict[str, Any]:
        """JSON 永続化可能な辞書へ変換する."""
        return {
            "record_id": self.record_id,
            "kif_filename": self.kif_filename,
            "source": self.source.value,
            "played_at": self.played_at,
            "sente_name": self.sente_name,
            "gote_name": self.gote_name,
            "human_turn": self.human_turn.value if self.human_turn is not None else None,
            "winner_turn": self.winner_turn.value if self.winner_turn is not None else None,
            "end_reason": self.end_reason.value if self.end_reason is not None else None,
            "move_count": self.move_count,
            "moves_sha256": self.moves_sha256,
            "event": self.event,
            "persona_id": self.persona_id,
            "strength_level": (
                self.strength_level.value if self.strength_level is not None else None
            ),
            "review_filename": self.review_filename,
            "result_summary_ja": self.result_summary_ja,
        }

    @classmethod
    def from_dict(cls, raw: object) -> MatchHistoryEntry | None:
        """JSON 辞書から安全に復元する。必須項目欠落や不正パス時は `None` を返す."""
        if not isinstance(raw, dict):
            return None
        record_id = _optional_str(raw.get("record_id"))
        kif_filename = _optional_str(raw.get("kif_filename"))
        if record_id is None or kif_filename is None:
            return None
        if not _is_safe_relative_filename(kif_filename, suffix=".kif"):
            logger.warning("不正な kif_filename を検知したためスキップします: %r", kif_filename)
            return None

        review_raw = _optional_str(raw.get("review_filename"))
        if review_raw is not None and not _is_safe_relative_filename(review_raw, suffix=".json"):
            logger.warning("不正な review_filename を検知したため無視します: %r", review_raw)
            review_raw = None

        played_dt = _parse_iso_datetime(raw.get("played_at"))
        played_at = _format_utc_iso(played_dt) if played_dt is not None else ""
        if not played_at:
            return None

        move_count_raw = raw.get("move_count", 0)
        if isinstance(move_count_raw, bool) or not isinstance(move_count_raw, int):
            move_count = 0
        else:
            move_count = max(0, move_count_raw)

        human_turn_raw = raw.get("human_turn")
        human_turn = _TURN_VALUES.get(human_turn_raw) if isinstance(human_turn_raw, str) else None

        winner_raw = raw.get("winner_turn")
        winner_turn = _TURN_VALUES.get(winner_raw) if isinstance(winner_raw, str) else None

        end_reason_raw = raw.get("end_reason")
        end_reason = (
            _END_REASON_VALUES.get(end_reason_raw) if isinstance(end_reason_raw, str) else None
        )

        strength_raw = raw.get("strength_level")
        strength_level: StrengthLevel | None = None
        if isinstance(strength_raw, str) and strength_raw.strip():
            candidate = strength_raw.strip().lower()
            if candidate in {lvl.value for lvl in StrengthLevel}:
                strength_level = StrengthLevel(candidate)

        moves_hash = _optional_str(raw.get("moves_sha256")) or ""
        sente_name = _optional_str(raw.get("sente_name")) or "先手"
        gote_name = _optional_str(raw.get("gote_name")) or "後手"
        summary_ja = raw.get("result_summary_ja")
        result_summary_ja = summary_ja if isinstance(summary_ja, str) else ""

        return cls(
            record_id=record_id,
            kif_filename=kif_filename,
            source=MatchHistorySource.from_raw(raw.get("source")),
            played_at=played_at,
            sente_name=sente_name,
            gote_name=gote_name,
            human_turn=human_turn,
            winner_turn=winner_turn,
            end_reason=end_reason,
            move_count=move_count,
            moves_sha256=moves_hash,
            event=_optional_str(raw.get("event")),
            persona_id=_optional_str(raw.get("persona_id")),
            strength_level=strength_level,
            review_filename=review_raw,
            result_summary_ja=result_summary_ja,
        )


@dataclass(frozen=True)
class MatchHistoryRecord:
    """メタデータと UTF-8 正規化済み `.kif` 本文の組."""

    entry: MatchHistoryEntry
    kif_text: str


@dataclass(frozen=True)
class MatchHistorySaveResult:
    """対局履歴保存の実行結果."""

    entry: MatchHistoryEntry
    duplicate: bool = False
    evicted_ids: tuple[str, ...] = ()


@runtime_checkable
class MatchHistoryRepository(Protocol):
    """将来 SQLite 等へ差し替え可能な対局履歴リポジトリ抽象インターフェース."""

    def list_entries(
        self,
        *,
        source: MatchHistorySource | None = None,
        limit: int | None = None,
    ) -> tuple[MatchHistoryEntry, ...]:
        """新しい順の対局履歴一覧を返す."""
        ...

    def get_entry(self, record_id: str) -> MatchHistoryEntry | None:
        """指定 ID の履歴メタデータを返す（存在しない場合は `None`）."""
        ...

    def get_latest(
        self,
        *,
        source: MatchHistorySource | None = None,
    ) -> MatchHistoryEntry | None:
        """最新の履歴メタデータ 1 件を返す（0 件時は `None`）."""
        ...

    def load_kif_text(self, record_id: str) -> str | None:
        """指定 ID の UTF-8 正規化済み `.kif` 本文を返す（破損・欠損時は `None`）."""
        ...

    def load_record(self, record_id: str) -> MatchHistoryRecord | None:
        """指定 ID のメタデータ＋`.kif` 本文を返す（破損・欠損時は `None`）."""
        ...

    def find_by_hash(self, moves_sha256: str) -> MatchHistoryEntry | None:
        """正規化 USI 手順ハッシュが一致する既存エントリを返す."""
        ...

    def count(self, *, source: MatchHistorySource | None = None) -> int:
        """有効な履歴件数を返す."""
        ...

    def save_record(
        self,
        *,
        kif_text: str,
        source: MatchHistorySource,
        played_at: datetime | None = None,
        human_turn: Turn | None = None,
        persona_id: str | None = None,
        strength_level: StrengthLevel | None = None,
        result_override: GameResult | None = None,
        allow_duplicate: bool = False,
    ) -> MatchHistorySaveResult:
        """検証済み `.kif` を保存し、保存結果（重複検知・ローテーション情報含む）を返す."""
        ...

    def delete_record(self, record_id: str) -> bool:
        """指定 ID の履歴および関連キャッシュを削除する（存在した場合は `True`）."""
        ...


def _normalize_kif_utf8(parsed: KifRecord, *, fallback_start_datetime: str | None = None) -> str:
    """解析済み KIF レコードをコメント・ヘッダー保持のまま UTF-8 KIF v2.0 へ正規化する."""
    header = parsed.header
    if not header.start_datetime and fallback_start_datetime:
        header = KifHeader(
            sente_name=header.sente_name,
            gote_name=header.gote_name,
            handicap=header.handicap,
            event=header.event,
            start_datetime=fallback_start_datetime,
            extra=header.extra,
        )
    comments: dict[int, str] = {}
    if parsed.header_comment:
        comments[0] = parsed.header_comment
    for entry in parsed.entries:
        if entry.comment:
            comments[entry.move_number] = entry.comment
    return export_kif(
        parsed.moves,
        header=header,
        result=parsed.result,
        comments=comments or None,
        include_comments=True,
    )


def _infer_source_from_header(header: KifHeader) -> MatchHistorySource:
    if header.event == _COACHING_EVENT_LABEL:
        return MatchHistorySource.COACHING
    if header.event == _NORMAL_EVENT_LABEL:
        return MatchHistorySource.NORMAL
    return MatchHistorySource.KIF_IMPORT


def _build_entry_from_parsed(
    *,
    record_id: str,
    kif_filename: str,
    parsed: KifRecord,
    source: MatchHistorySource,
    played_at: datetime,
    human_turn: Turn | None = None,
    persona_id: str | None = None,
    strength_level: StrengthLevel | None = None,
    review_filename: str | None = None,
    result_override: GameResult | None = None,
) -> MatchHistoryEntry:
    result = parsed.result if parsed.result is not None else result_override
    summary_ja = result.summary_ja if result is not None else "中断・未終局"
    return MatchHistoryEntry(
        record_id=record_id,
        kif_filename=kif_filename,
        source=source,
        played_at=_format_utc_iso(played_at),
        sente_name=parsed.header.sente_name,
        gote_name=parsed.header.gote_name,
        human_turn=human_turn,
        winner_turn=result.winner if result is not None else None,
        end_reason=result.reason if result is not None else None,
        move_count=parsed.total_moves,
        moves_sha256=compute_moves_sha256(parsed.moves),
        event=parsed.header.event,
        persona_id=persona_id,
        strength_level=strength_level,
        review_filename=review_filename,
        result_summary_ja=summary_ja,
    )


def _sort_entries_newest_first(entries: Sequence[MatchHistoryEntry]) -> list[MatchHistoryEntry]:
    return sorted(
        entries,
        key=lambda e: (e.played_at, e.record_id),
        reverse=True,
    )


class FileMatchHistoryStore:
    """`index.json` + `records/*.kif` + `reviews/*.json` によるローカル対局履歴ストア."""

    def __init__(
        self,
        base_dir: Path | None = None,
        *,
        max_records: int = DEFAULT_MAX_HISTORY_RECORDS,
    ) -> None:
        if max_records < 1:
            raise ValueError(f"max_records は 1 以上である必要があります: {max_records}")
        self._base_dir = base_dir if base_dir is not None else default_history_storage_dir()
        self._max_records = max_records
        self._lock = threading.RLock()

    @property
    def base_dir(self) -> Path:
        """履歴保存ルートディレクトリを返す."""
        return self._base_dir

    @property
    def index_path(self) -> Path:
        """`index.json` のフルパスを返す."""
        return self._base_dir / HISTORY_INDEX_FILENAME

    @property
    def records_dir(self) -> Path:
        """`records/` ディレクトリのフルパスを返す."""
        return self._base_dir / HISTORY_RECORDS_DIRNAME

    @property
    def reviews_dir(self) -> Path:
        """`reviews/` ディレクトリのフルパスを返す."""
        return self._base_dir / HISTORY_REVIEWS_DIRNAME

    @property
    def max_records(self) -> int:
        """保持上限件数を返す."""
        return self._max_records

    def _safe_kif_path(self, filename: str) -> Path:
        return _resolve_safe_child_path(self.records_dir, filename, suffix=".kif")

    def _safe_review_path(self, filename: str) -> Path:
        return _resolve_safe_child_path(self.reviews_dir, filename, suffix=".json")

    def _write_index_locked(self, entries: Sequence[MatchHistoryEntry]) -> None:
        payload: dict[str, Any] = {
            "schema_version": HISTORY_SCHEMA_VERSION,
            "entries": [entry.to_dict() for entry in entries],
        }
        serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        _atomic_write_text(self.index_path, serialized, prefix=".history_index_")

    def _rescan_records_locked(self) -> list[MatchHistoryEntry]:
        """`records/*.kif` を再スキャンしてインデックスを再構築する（破損 `.kif` はスキップ）."""
        if not self.records_dir.is_dir():
            return []
        recovered: list[MatchHistoryEntry] = []
        for candidate in sorted(self.records_dir.iterdir()):
            if not candidate.is_file():
                continue
            if not _is_safe_relative_filename(candidate.name, suffix=".kif"):
                continue
            try:
                safe_path = self._safe_kif_path(candidate.name)
                raw_bytes = safe_path.read_bytes()
                text, _ = decode_kif_bytes(raw_bytes)
                parsed = parse_kif(text)
            except (OSError, ValueError, KifParseError) as exc:
                logger.warning(
                    "破損した棋譜ファイルを復旧スキャン中にスキップしました (%s): %s",
                    candidate.name,
                    exc,
                )
                continue

            played_dt = _parse_kif_start_datetime(parsed.header.start_datetime)
            if played_dt is None:
                try:
                    played_dt = datetime.fromtimestamp(safe_path.stat().st_mtime, tz=UTC)
                except OSError:
                    played_dt = datetime.now(UTC)

            record_id = safe_path.stem
            review_name = f"{record_id}.json"
            review_filename: str | None = None
            if _is_safe_relative_filename(review_name, suffix=".json"):
                try:
                    if self._safe_review_path(review_name).is_file():
                        review_filename = review_name
                except (OSError, ValueError):
                    review_filename = None

            recovered.append(
                _build_entry_from_parsed(
                    record_id=record_id,
                    kif_filename=safe_path.name,
                    parsed=parsed,
                    source=_infer_source_from_header(parsed.header),
                    played_at=played_dt,
                    review_filename=review_filename,
                )
            )
        return _sort_entries_newest_first(recovered)

    def _load_entries_locked(self, *, persist_on_recover: bool = True) -> list[MatchHistoryEntry]:
        path = self.index_path
        if not path.is_file():
            if self.records_dir.is_dir():
                recovered = self._rescan_records_locked()
                if recovered and persist_on_recover:
                    with contextlib.suppress(OSError):
                        self._write_index_locked(recovered)
                return recovered
            return []

        try:
            raw_text = path.read_text(encoding="utf-8")
            data = json.loads(raw_text)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            logger.warning(
                "対局履歴インデックスが破損しているため records/*.kif から復旧を試みます: %s",
                exc,
            )
            recovered = self._rescan_records_locked()
            if persist_on_recover:
                with contextlib.suppress(OSError):
                    self._write_index_locked(recovered)
            return recovered

        if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
            logger.warning(
                "対局履歴インデックスの形式が不正のため records/*.kif から復旧を試みます。"
            )
            recovered = self._rescan_records_locked()
            if persist_on_recover:
                with contextlib.suppress(OSError):
                    self._write_index_locked(recovered)
            return recovered

        seen_ids: set[str] = set()
        valid: list[MatchHistoryEntry] = []
        for raw_item in data["entries"]:
            entry = MatchHistoryEntry.from_dict(raw_item)
            if entry is None or entry.record_id in seen_ids:
                continue
            try:
                kif_path = self._safe_kif_path(entry.kif_filename)
            except ValueError as exc:
                logger.warning("不正な履歴エントリパスをスキップしました: %s", exc)
                continue
            if not kif_path.is_file():
                logger.warning(
                    "参照先の棋譜ファイルが存在しないためスキップします: %s",
                    entry.kif_filename,
                )
                continue
            seen_ids.add(entry.record_id)
            valid.append(entry)
        return _sort_entries_newest_first(valid)

    def _remove_entry_files_locked(self, entry: MatchHistoryEntry) -> None:
        try:
            kif_path = self._safe_kif_path(entry.kif_filename)
            kif_path.unlink(missing_ok=True)
        except (OSError, ValueError) as exc:
            logger.warning("棋譜ファイルの削除に失敗しました (%s): %s", entry.kif_filename, exc)

        review_candidates: list[str] = []
        if entry.review_filename:
            review_candidates.append(entry.review_filename)
        default_review = f"{entry.record_id}.json"
        if default_review not in review_candidates:
            review_candidates.append(default_review)

        for name in review_candidates:
            if not _is_safe_relative_filename(name, suffix=".json"):
                continue
            try:
                review_path = self._safe_review_path(name)
                review_path.unlink(missing_ok=True)
            except (OSError, ValueError) as exc:
                logger.warning("解析キャッシュの削除に失敗しました (%s): %s", name, exc)

    def _generate_unique_record_id(
        self,
        played_at: datetime,
        existing_ids: set[str],
    ) -> str:
        utc = _ensure_utc(played_at)
        stamp = utc.strftime("%Y%m%d_%H%M%S_%f")
        while True:
            candidate = f"{stamp}_{uuid.uuid4().hex[:8]}"
            if candidate not in existing_ids:
                return candidate

    def list_entries(
        self,
        *,
        source: MatchHistorySource | None = None,
        limit: int | None = None,
    ) -> tuple[MatchHistoryEntry, ...]:
        """新しい順の対局履歴一覧を返す."""
        with self._lock:
            entries = self._load_entries_locked(persist_on_recover=True)
        if source is not None:
            entries = [e for e in entries if e.source is source]
        if limit is not None:
            if limit <= 0:
                return ()
            entries = entries[:limit]
        return tuple(entries)

    def get_entry(self, record_id: str) -> MatchHistoryEntry | None:
        """指定 ID の履歴メタデータを返す."""
        with self._lock:
            entries = self._load_entries_locked(persist_on_recover=True)
        for entry in entries:
            if entry.record_id == record_id:
                return entry
        return None

    def get_latest(
        self,
        *,
        source: MatchHistorySource | None = None,
    ) -> MatchHistoryEntry | None:
        """最新の履歴メタデータ 1 件を返す（0 件時は `None`）."""
        items = self.list_entries(source=source, limit=1)
        return items[0] if items else None

    def find_by_hash(self, moves_sha256: str) -> MatchHistoryEntry | None:
        """正規化 USI 手順ハッシュが一致する最新エントリを返す."""
        target = moves_sha256.strip().lower()
        if not target:
            return None
        with self._lock:
            entries = self._load_entries_locked(persist_on_recover=True)
        for entry in entries:
            if entry.moves_sha256.lower() == target:
                return entry
        return None

    def count(self, *, source: MatchHistorySource | None = None) -> int:
        """有効な履歴件数を返す."""
        return len(self.list_entries(source=source))

    def _load_kif_text_for_entry_locked(self, entry: MatchHistoryEntry) -> str | None:
        try:
            kif_path = self._safe_kif_path(entry.kif_filename)
            if not kif_path.is_file():
                return None
            text = kif_path.read_text(encoding="utf-8")
            parse_kif(text)
            return text
        except (OSError, UnicodeDecodeError, ValueError, KifParseError) as exc:
            logger.warning("棋譜ファイルの読み込みに失敗しました (%s): %s", entry.kif_filename, exc)
            return None

    def _find_entry_by_id_locked(self, record_id: str) -> MatchHistoryEntry | None:
        entries = self._load_entries_locked(persist_on_recover=True)
        for entry in entries:
            if entry.record_id == record_id:
                return entry
        return None

    def load_kif_text(self, record_id: str) -> str | None:
        """指定 ID の UTF-8 正規化済み `.kif` 本文を読み込む（破損・欠損時は `None`）."""
        with self._lock:
            entry = self._find_entry_by_id_locked(record_id)
            if entry is None:
                return None
            return self._load_kif_text_for_entry_locked(entry)

    def load_record(self, record_id: str) -> MatchHistoryRecord | None:
        """指定 ID のメタデータと検証済み `.kif` 本文を返す（破損・欠損時は `None`）."""
        with self._lock:
            entry = self._find_entry_by_id_locked(record_id)
            if entry is None:
                return None
            kif_text = self._load_kif_text_for_entry_locked(entry)
            if kif_text is None:
                return None
            return MatchHistoryRecord(entry=entry, kif_text=kif_text)

    def save_record(
        self,
        *,
        kif_text: str,
        source: MatchHistorySource,
        played_at: datetime | None = None,
        human_turn: Turn | None = None,
        persona_id: str | None = None,
        strength_level: StrengthLevel | None = None,
        result_override: GameResult | None = None,
        allow_duplicate: bool = False,
    ) -> MatchHistorySaveResult:
        """検証済み `.kif` を UTF-8 正規化して保存し、上限超過時は古い順にローテーションする."""
        parsed = parse_kif(kif_text)
        moves_hash = compute_moves_sha256(parsed.moves)
        resolved_played_at = _ensure_utc(played_at if played_at is not None else datetime.now(UTC))

        fallback_dt_str = resolved_played_at.astimezone().strftime("%Y/%m/%d %H:%M:%S")
        normalized_kif = _normalize_kif_utf8(parsed, fallback_start_datetime=fallback_dt_str)

        with self._lock:
            existing_entries = self._load_entries_locked(persist_on_recover=False)
            if not allow_duplicate:
                for existing in existing_entries:
                    if existing.moves_sha256.lower() == moves_hash.lower():
                        return MatchHistorySaveResult(entry=existing, duplicate=True)

            existing_ids = {e.record_id for e in existing_entries}
            record_id = self._generate_unique_record_id(resolved_played_at, existing_ids)
            kif_filename = f"{record_id}.kif"
            kif_path = self._safe_kif_path(kif_filename)

            entry = _build_entry_from_parsed(
                record_id=record_id,
                kif_filename=kif_filename,
                parsed=parsed,
                source=source,
                played_at=resolved_played_at,
                human_turn=human_turn,
                persona_id=persona_id,
                strength_level=strength_level,
                result_override=result_override,
            )

            # `.kif` 書き込み完了後に `index.json` をアトミック更新する
            _atomic_write_text(kif_path, normalized_kif, prefix=".history_kif_")

            merged = _sort_entries_newest_first([entry, *existing_entries])
            kept = merged[: self._max_records]
            evicted = merged[self._max_records :]

            try:
                self._write_index_locked(kept)
            except Exception:
                with contextlib.suppress(OSError):
                    kif_path.unlink(missing_ok=True)
                raise

            # `index.json` 更新成功後にのみ古い棋譜・解析キャッシュを削除する
            for old_entry in evicted:
                self._remove_entry_files_locked(old_entry)

            return MatchHistorySaveResult(
                entry=entry,
                duplicate=False,
                evicted_ids=tuple(e.record_id for e in evicted),
            )

    def delete_record(self, record_id: str) -> bool:
        """指定 ID の履歴エントリおよび関連 `.kif` / `reviews/*.json` を削除する."""
        with self._lock:
            existing_entries = self._load_entries_locked(persist_on_recover=False)
            target: MatchHistoryEntry | None = None
            remaining: list[MatchHistoryEntry] = []
            for entry in existing_entries:
                if entry.record_id == record_id and target is None:
                    target = entry
                else:
                    remaining.append(entry)
            if target is None:
                return False

            self._write_index_locked(remaining)
            self._remove_entry_files_locked(target)
            return True

    def import_kif_bytes(
        self,
        data: bytes,
        *,
        played_at: datetime | None = None,
        allow_duplicate: bool = False,
    ) -> MatchHistorySaveResult:
        """外部 `.kif` バイト列（UTF-8 / CP932）を検証・UTF-8 正規化してコピー保存する."""
        text, _ = decode_kif_bytes(data)
        return self.save_record(
            kif_text=text,
            source=MatchHistorySource.KIF_IMPORT,
            played_at=played_at,
            allow_duplicate=allow_duplicate,
        )

    def get_review_cache_path(self, record_id: str) -> Path | None:
        """指定履歴に対応する解析キャッシュ JSON パス（`reviews/<id>.json`）を安全に返す."""
        entry = self.get_entry(record_id)
        if entry is None:
            return None
        filename = entry.review_filename or f"{entry.record_id}.json"
        try:
            return self._safe_review_path(filename)
        except ValueError:
            return None
