"""棋譜（`.kif` 等）の振り返り非同期解析・診断分類・ハイブリッド解説データ生成.

本モジュールは `domain`・`engine` および `application` 内の共通値オブジェクトのみに依存し、
`PySide6` や `mcp` には一切依存しない
(`CN-ENG-003`, `CN-ENG-004`, `CN-ENG-006`, `CN-ENG-007`, `CN-ENG-INV-001`〜`005`,
`CN-COACH-009`〜`011`, `CN-COACH-INV-005`〜`008`)。

- 解析強さは常に内蔵将棋エンジンの松（`StrengthLevel.MATSU`）固定とする。
- 機械的に断定できない固定の原因ラベル（「焦り」「油断」等）は一切付与せず、
  検証済み事実データ（実戦手・推奨手・評価値差・短い読み筋・詰み有無）のみを提示する。
- 解析キャッシュは `reviews/<record_id>.json` にアトミック保存し、条件不一致・破損時は
  安全に `None` を返して再解析へフォールバックする。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import tempfile
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from shogi_mcp.application.coaching import (
    DEFAULT_MAX_REVIEW_HIGHLIGHTS,
    DEFAULT_SHORT_PV_LENGTH,
    BoardArrow,
    OverlayRole,
)
from shogi_mcp.application.coaching_coordinator import safe_analyze
from shogi_mcp.application.persona_store import default_persona_storage_dir
from shogi_mcp.domain import (
    InvalidUsiError,
    Move,
    PieceType,
    Position,
    ShogiError,
    Square,
    Turn,
    apply_move,
    format_move_ja,
    is_checkmate,
    reconstruct_position_at,
)
from shogi_mcp.engine import (
    DEFAULT_ANALYSIS_TIMEOUT_SEC,
    EngineAnalysisResult,
    EngineAnalyzer,
    StrengthLevel,
)

logger = logging.getLogger(__name__)

# 振り返り解析の固定・既定パラメータ
REVIEW_ENGINE_STRENGTH_LEVEL: StrengthLevel = StrengthLevel.MATSU
DEFAULT_REVIEW_ENGINE_ID: str = f"shogi-mcp-engine:{REVIEW_ENGINE_STRENGTH_LEVEL.value}"
REVIEW_HISTORY_DIRNAME: str = "history"
REVIEW_CACHE_DIRNAME: str = "reviews"
REVIEW_CACHE_SCHEMA_VERSION: int = 1
REVIEW_DEFAULT_MULTI_PV: int = 3
REVIEW_DEFAULT_MOVETIME_MS: int = 400
REVIEW_DEFAULT_TIMEOUT_SEC: float = DEFAULT_ANALYSIS_TIMEOUT_SEC

# 診断分類しきい値の既定値（評価値ロス cp）
DEFAULT_REVIEW_GOOD_MAX_LOSS_CP: int = 30
DEFAULT_REVIEW_NORMAL_MAX_LOSS_CP: int = 120
DEFAULT_REVIEW_QUESTION_MAX_LOSS_CP: int = 299

# 詰み評価値の比較用換算値
_MATE_SCORE_EQUIV_CP: int = 30000
_MAX_OTHER_CANDIDATES: int = 2
_MAX_NEXT_GAME_FOCUS_ITEMS: int = 3
_SAFE_RECORD_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_TURN_RAW_MAP: dict[str, Turn] = {
    "sente": Turn.SENTE,
    "b": Turn.SENTE,
    "先手": Turn.SENTE,
    "gote": Turn.GOTE,
    "w": Turn.GOTE,
    "後手": Turn.GOTE,
}
_VERDICT_LABELS_JA: dict[str, str] = {
    "good": "好手",
    "normal": "自然",
    "question": "やや疑問",
    "blunder": "見直し推奨",
}


class MoveReviewVerdict(StrEnum):
    """1 手ごとの振り返り診断分類."""

    GOOD = "good"
    NORMAL = "normal"
    QUESTION = "question"
    BLUNDER = "blunder"

    @property
    def display_ja(self) -> str:
        """日本語表示名を返す."""
        return _VERDICT_LABELS_JA[self.value]

    @classmethod
    def from_raw(
        cls,
        raw: object,
        *,
        default: MoveReviewVerdict | None = None,
    ) -> MoveReviewVerdict:
        """任意入力から `MoveReviewVerdict` を安全に復元する."""
        fallback = default if default is not None else cls.NORMAL
        if isinstance(raw, cls):
            return raw
        if not isinstance(raw, str):
            return fallback
        normalized = raw.strip().lower()
        for member in cls:
            if normalized in (member.value, member.display_ja):
                return member
        return fallback


class ReviewQuestionKind(StrEnum):
    """振り返り画面の定型質問チップ種別 (`CN-COACH-010`, `CN-COACH-011`)."""

    ACTUAL_CONTINUATION = "actual_continuation"
    RECOMMENDED_AIM = "recommended_aim"
    OTHER_CANDIDATES = "other_candidates"

    @property
    def label_ja(self) -> str:
        """質問チップの日本語ラベルを返す."""
        return _QUESTION_LABELS_JA[self]

    @classmethod
    def from_raw(
        cls,
        raw: object,
        *,
        default: ReviewQuestionKind | None = None,
    ) -> ReviewQuestionKind:
        """任意入力から `ReviewQuestionKind` を安全に復元する."""
        fallback = default if default is not None else cls.ACTUAL_CONTINUATION
        if isinstance(raw, cls):
            return raw
        if not isinstance(raw, str):
            return fallback
        normalized = raw.strip().lower()
        for member in cls:
            if normalized in (member.value, member.label_ja.lower()):
                return member
        return fallback


_QUESTION_LABELS_JA: dict[ReviewQuestionKind, str] = {
    ReviewQuestionKind.ACTUAL_CONTINUATION: "実戦手の続きは？",
    ReviewQuestionKind.RECOMMENDED_AIM: "代案の狙いは？",
    ReviewQuestionKind.OTHER_CANDIDATES: "他の候補は？",
}


@dataclass(frozen=True)
class ReviewThresholds:
    """診断分類・要点抽出に用いる決定論的しきい値ポリシー."""

    good_max_loss_cp: int = DEFAULT_REVIEW_GOOD_MAX_LOSS_CP
    normal_max_loss_cp: int = DEFAULT_REVIEW_NORMAL_MAX_LOSS_CP
    question_max_loss_cp: int = DEFAULT_REVIEW_QUESTION_MAX_LOSS_CP
    blunder_on_mate: bool = True
    max_highlights: int = DEFAULT_MAX_REVIEW_HIGHLIGHTS
    short_pv_length: int = DEFAULT_SHORT_PV_LENGTH

    def __post_init__(self) -> None:
        if self.good_max_loss_cp < 0:
            raise ValueError("good_max_loss_cp は 0 以上である必要があります。")
        if self.normal_max_loss_cp < self.good_max_loss_cp:
            raise ValueError("normal_max_loss_cp は good_max_loss_cp 以上である必要があります。")
        if self.question_max_loss_cp < self.normal_max_loss_cp:
            raise ValueError(
                "question_max_loss_cp は normal_max_loss_cp 以上である必要があります。"
            )
        if self.max_highlights < 0:
            raise ValueError("max_highlights は 0 以上である必要があります。")
        if self.short_pv_length < 1:
            raise ValueError("short_pv_length は 1 以上である必要があります。")

    def to_dict(self) -> dict[str, object]:
        """JSON 互換辞書へ変換する."""
        return {
            "good_max_loss_cp": self.good_max_loss_cp,
            "normal_max_loss_cp": self.normal_max_loss_cp,
            "question_max_loss_cp": self.question_max_loss_cp,
            "blunder_on_mate": self.blunder_on_mate,
            "max_highlights": self.max_highlights,
            "short_pv_length": self.short_pv_length,
        }

    @classmethod
    def from_dict(cls, raw: object) -> ReviewThresholds:
        """JSON 辞書から厳格に復元する（不正値・型不一致時は `ValueError`）."""
        if not isinstance(raw, dict):
            raise ValueError("thresholds は辞書である必要があります。")
        good = _require_int(raw, "good_max_loss_cp")
        normal = _require_int(raw, "normal_max_loss_cp")
        question = _require_int(raw, "question_max_loss_cp")
        blunder_on_mate = _require_bool(raw, "blunder_on_mate")
        max_highlights = _require_int(raw, "max_highlights")
        short_pv_length = _require_int(raw, "short_pv_length")
        return cls(
            good_max_loss_cp=good,
            normal_max_loss_cp=normal,
            question_max_loss_cp=question,
            blunder_on_mate=blunder_on_mate,
            max_highlights=max_highlights,
            short_pv_length=short_pv_length,
        )


@dataclass(frozen=True)
class ReviewCandidateSummary:
    """振り返り比較用の候補手サマリ."""

    rank: int
    move_usi: str
    move_ja: str
    score_cp: int | None
    mate_plies: int | None
    pv: tuple[str, ...] = ()
    pv_ja: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        """JSON 互換辞書へ変換する."""
        return {
            "rank": self.rank,
            "move_usi": self.move_usi,
            "move_ja": self.move_ja,
            "score_cp": self.score_cp,
            "mate_plies": self.mate_plies,
            "pv": list(self.pv),
            "pv_ja": list(self.pv_ja),
        }

    @classmethod
    def from_dict(cls, raw: object) -> ReviewCandidateSummary:
        """JSON 辞書から厳格に復元する."""
        if not isinstance(raw, dict):
            raise ValueError("candidate は辞書である必要があります。")
        return cls(
            rank=_require_int(raw, "rank"),
            move_usi=_require_str(raw, "move_usi"),
            move_ja=_require_str(raw, "move_ja"),
            score_cp=_optional_int(raw, "score_cp"),
            mate_plies=_optional_int(raw, "mate_plies"),
            pv=_require_str_tuple(raw, "pv"),
            pv_ja=_require_str_tuple(raw, "pv_ja"),
        )


@dataclass(frozen=True)
class MoveReviewItem:
    """診断対象側の 1 手分の振り返り診断データ (`CN-COACH-010`, `CN-COACH-INV-008`)."""

    move_index: int
    turn: Turn
    played_move_usi: str
    played_move_ja: str
    recommended_move_usi: str | None
    recommended_move_ja: str | None
    score_before_cp: int | None
    score_after_cp: int | None
    score_drop_cp: int
    is_mated_after: bool
    mate_in_plies: int | None
    missed_winning_mate: bool
    verdict: MoveReviewVerdict
    actual_pv: tuple[str, ...] = ()
    actual_pv_ja: tuple[str, ...] = ()
    recommended_pv: tuple[str, ...] = ()
    recommended_pv_ja: tuple[str, ...] = ()
    other_candidates: tuple[ReviewCandidateSummary, ...] = ()
    actual_arrow: BoardArrow | None = None
    recommended_arrow: BoardArrow | None = None
    summary_ja: str = ""
    offline_commentary_ja: str = ""
    analysis_available: bool = True
    error_code: str | None = None

    def __post_init__(self) -> None:
        if self.move_index < 1:
            raise ValueError(f"move_index は 1 以上である必要があります: {self.move_index}")
        if self.score_drop_cp < 0:
            raise ValueError(f"score_drop_cp は 0 以上である必要があります: {self.score_drop_cp}")

    def to_dict(self) -> dict[str, object]:
        """JSON 互換辞書へ変換する."""
        return {
            "move_index": self.move_index,
            "turn": self.turn.value,
            "played_move_usi": self.played_move_usi,
            "played_move_ja": self.played_move_ja,
            "recommended_move_usi": self.recommended_move_usi,
            "recommended_move_ja": self.recommended_move_ja,
            "score_before_cp": self.score_before_cp,
            "score_after_cp": self.score_after_cp,
            "score_drop_cp": self.score_drop_cp,
            "is_mated_after": self.is_mated_after,
            "mate_in_plies": self.mate_in_plies,
            "missed_winning_mate": self.missed_winning_mate,
            "verdict": self.verdict.value,
            "actual_pv": list(self.actual_pv),
            "actual_pv_ja": list(self.actual_pv_ja),
            "recommended_pv": list(self.recommended_pv),
            "recommended_pv_ja": list(self.recommended_pv_ja),
            "other_candidates": [c.to_dict() for c in self.other_candidates],
            "actual_arrow": self.actual_arrow.to_dict() if self.actual_arrow is not None else None,
            "recommended_arrow": (
                self.recommended_arrow.to_dict() if self.recommended_arrow is not None else None
            ),
            "summary_ja": self.summary_ja,
            "offline_commentary_ja": self.offline_commentary_ja,
            "analysis_available": self.analysis_available,
            "error_code": self.error_code,
        }

    def to_mcp_fact_payload(
        self,
        question_kind: ReviewQuestionKind | None = None,
    ) -> dict[str, object]:
        """質問チップ・MCP コーチ連携用の検証済み事実ペイロードを生成する."""
        payload: dict[str, object] = {
            "move_index": self.move_index,
            "turn": self.turn.value,
            "turn_ja": self.turn.display_ja,
            "verdict": self.verdict.value,
            "verdict_ja": self.verdict.display_ja,
            "played_move_usi": self.played_move_usi,
            "played_move_ja": self.played_move_ja,
            "recommended_move_usi": self.recommended_move_usi,
            "recommended_move_ja": self.recommended_move_ja,
            "score_before_cp": self.score_before_cp,
            "score_after_cp": self.score_after_cp,
            "score_drop_cp": self.score_drop_cp,
            "is_mated_after": self.is_mated_after,
            "mate_in_plies": self.mate_in_plies,
            "missed_winning_mate": self.missed_winning_mate,
            "actual_pv": list(self.actual_pv),
            "actual_pv_ja": list(self.actual_pv_ja),
            "recommended_pv": list(self.recommended_pv),
            "recommended_pv_ja": list(self.recommended_pv_ja),
            "other_candidates": [c.to_dict() for c in self.other_candidates],
            "summary_ja": self.summary_ja,
            "analysis_available": self.analysis_available,
        }
        if question_kind is not None:
            payload["question_kind"] = question_kind.value
            payload["question_label_ja"] = question_kind.label_ja
            payload["offline_response_ja"] = build_review_question_response(self, question_kind)
        return payload

    @classmethod
    def from_dict(cls, raw: object) -> MoveReviewItem:
        """JSON 辞書から厳格に復元する."""
        if not isinstance(raw, dict):
            raise ValueError("MoveReviewItem は辞書である必要があります。")
        turn_raw = _require_str(raw, "turn")
        turn = _TURN_RAW_MAP.get(turn_raw.strip().lower())
        if turn is None:
            raise ValueError(f"不正な turn 値です: {turn_raw!r}")

        verdict_raw = _require_str(raw, "verdict")
        try:
            verdict = MoveReviewVerdict(verdict_raw)
        except ValueError as exc:
            raise ValueError(f"不正な verdict 値です: {verdict_raw!r}") from exc

        others_raw = raw.get("other_candidates", [])
        if not isinstance(others_raw, list):
            raise ValueError("other_candidates は配列である必要があります。")
        other_candidates = tuple(ReviewCandidateSummary.from_dict(c) for c in others_raw)

        return cls(
            move_index=_require_int(raw, "move_index"),
            turn=turn,
            played_move_usi=_require_str(raw, "played_move_usi"),
            played_move_ja=_require_str(raw, "played_move_ja"),
            recommended_move_usi=_optional_str(raw, "recommended_move_usi"),
            recommended_move_ja=_optional_str(raw, "recommended_move_ja"),
            score_before_cp=_optional_int(raw, "score_before_cp"),
            score_after_cp=_optional_int(raw, "score_after_cp"),
            score_drop_cp=_require_int(raw, "score_drop_cp"),
            is_mated_after=_require_bool(raw, "is_mated_after"),
            mate_in_plies=_optional_int(raw, "mate_in_plies"),
            missed_winning_mate=_require_bool(raw, "missed_winning_mate"),
            verdict=verdict,
            actual_pv=_require_str_tuple(raw, "actual_pv"),
            actual_pv_ja=_require_str_tuple(raw, "actual_pv_ja"),
            recommended_pv=_require_str_tuple(raw, "recommended_pv"),
            recommended_pv_ja=_require_str_tuple(raw, "recommended_pv_ja"),
            other_candidates=other_candidates,
            actual_arrow=_arrow_from_dict(raw.get("actual_arrow")),
            recommended_arrow=_arrow_from_dict(raw.get("recommended_arrow")),
            summary_ja=_require_str(raw, "summary_ja"),
            offline_commentary_ja=_require_str(raw, "offline_commentary_ja"),
            analysis_available=_require_bool(raw, "analysis_available"),
            error_code=_optional_str(raw, "error_code"),
        )


@dataclass(frozen=True)
class GameReviewResult:
    """1 対局分の振り返り解析結果 (`CN-ENG-007`, `CN-COACH-010`)."""

    target_turn: Turn
    moves_sha256: str
    total_moves: int
    items: tuple[MoveReviewItem, ...] = ()
    focus_points: tuple[MoveReviewItem, ...] = ()
    good_moves: tuple[MoveReviewItem, ...] = ()
    next_game_focus_ja: tuple[str, ...] = ()
    engine_id: str = DEFAULT_REVIEW_ENGINE_ID
    strength_level: StrengthLevel = REVIEW_ENGINE_STRENGTH_LEVEL
    thresholds: ReviewThresholds = field(default_factory=ReviewThresholds)
    completed: bool = True
    cancelled: bool = False
    error_count: int = 0

    @property
    def analyzed_count(self) -> int:
        """診断済み（エンジン解析成功）手数を返す."""
        return sum(1 for item in self.items if item.analysis_available)

    def is_compatible_with(
        self,
        *,
        target_turn: Turn | None = None,
        moves_sha256: str | None = None,
        engine_id: str | None = None,
        thresholds: ReviewThresholds | None = None,
    ) -> bool:
        """キャッシュ再利用条件と完全一致すれば True を返す."""
        if not self.completed or self.cancelled:
            return False
        if target_turn is not None and self.target_turn is not target_turn:
            return False
        if moves_sha256 is not None and self.moves_sha256 != moves_sha256:
            return False
        if engine_id is not None and self.engine_id != engine_id:
            return False
        return not (thresholds is not None and self.thresholds != thresholds)

    def to_dict(self) -> dict[str, object]:
        """JSON 互換辞書へ変換する."""
        return {
            "schema_version": REVIEW_CACHE_SCHEMA_VERSION,
            "target_turn": self.target_turn.value,
            "moves_sha256": self.moves_sha256,
            "total_moves": self.total_moves,
            "engine_id": self.engine_id,
            "strength_level": self.strength_level.value,
            "thresholds": self.thresholds.to_dict(),
            "completed": self.completed,
            "cancelled": self.cancelled,
            "error_count": self.error_count,
            "items": [item.to_dict() for item in self.items],
            "focus_move_indices": [item.move_index for item in self.focus_points],
            "good_move_indices": [item.move_index for item in self.good_moves],
            "next_game_focus_ja": list(self.next_game_focus_ja),
        }

    def to_json(self) -> str:
        """整形済み UTF-8 JSON 文字列へシリアライズする."""
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=2) + "\n"

    @classmethod
    def from_dict(cls, raw: object) -> GameReviewResult:
        """JSON 辞書から厳格に復元する（スキーマ不一致・破損時は `ValueError`）."""
        if not isinstance(raw, dict):
            raise ValueError("GameReviewResult は辞書である必要があります。")
        schema_version = _require_int(raw, "schema_version")
        if schema_version != REVIEW_CACHE_SCHEMA_VERSION:
            raise ValueError(f"未対応の schema_version です: {schema_version}")

        turn_raw = _require_str(raw, "target_turn")
        target_turn = _TURN_RAW_MAP.get(turn_raw.strip().lower())
        if target_turn is None:
            raise ValueError(f"不正な target_turn です: {turn_raw!r}")

        strength_raw = _require_str(raw, "strength_level")
        if strength_raw not in (level.value for level in StrengthLevel):
            raise ValueError(f"不正な strength_level です: {strength_raw!r}")
        strength_level = StrengthLevel(strength_raw)

        thresholds = ReviewThresholds.from_dict(raw.get("thresholds"))

        items_raw = raw.get("items")
        if not isinstance(items_raw, list):
            raise ValueError("items は配列である必要があります。")
        items = tuple(MoveReviewItem.from_dict(entry) for entry in items_raw)
        item_by_index = {item.move_index: item for item in items}

        focus_indices = _require_int_tuple(raw, "focus_move_indices")
        good_indices = _require_int_tuple(raw, "good_move_indices")
        try:
            focus_points = tuple(item_by_index[idx] for idx in focus_indices)
            good_moves = tuple(item_by_index[idx] for idx in good_indices)
        except KeyError as exc:
            raise ValueError(f"参照された move_index が items に存在しません: {exc}") from exc

        total_moves = _require_int(raw, "total_moves")
        error_count = _require_int(raw, "error_count")
        if total_moves < 0 or error_count < 0:
            raise ValueError("total_moves / error_count は 0 以上である必要があります。")

        return cls(
            target_turn=target_turn,
            moves_sha256=_require_str(raw, "moves_sha256"),
            total_moves=total_moves,
            items=items,
            focus_points=focus_points,
            good_moves=good_moves,
            next_game_focus_ja=_require_str_tuple(raw, "next_game_focus_ja"),
            engine_id=_require_str(raw, "engine_id"),
            strength_level=strength_level,
            thresholds=thresholds,
            completed=_require_bool(raw, "completed"),
            cancelled=_require_bool(raw, "cancelled"),
            error_count=error_count,
        )

    @classmethod
    def from_json(cls, text: str) -> GameReviewResult:
        """JSON 文字列から厳格に復元する（破損時は `ValueError`）."""
        try:
            raw = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"JSON の構文が不正です: {exc}") from exc
        return cls.from_dict(raw)


@dataclass(frozen=True)
class ReviewProgress:
    """非同期振り返り解析の進捗通知データ."""

    generation: int
    completed_steps: int
    total_steps: int
    current_move_index: int
    latest_item: MoveReviewItem | None
    partial_result: GameReviewResult


def compute_moves_sha256(moves: Sequence[Move | str]) -> str:
    """正規化 USI 手順の SHA-256（16 進文字列）を決定論的に算出する."""
    tokens = [m.to_usi() if isinstance(m, Move) else m.strip().lower() for m in moves]
    canonical = " ".join(tokens)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def validate_review_record_id(record_id: str) -> str:
    """解析キャッシュの `record_id` をパストラバーサル防止のため厳格検証する."""
    if not isinstance(record_id, str) or not _SAFE_RECORD_ID_RE.fullmatch(record_id):
        raise ValueError(f"不正な record_id です: {record_id!r}")
    return record_id


def classify_move_verdict(
    *,
    score_drop_cp: int,
    is_mated_after: bool,
    missed_winning_mate: bool,
    matched_recommended: bool,
    thresholds: ReviewThresholds = ReviewThresholds(),
) -> MoveReviewVerdict:
    """評価値差・詰み状況・推奨手一致から決定論的に 4 段階診断を返す."""
    if is_mated_after:
        return MoveReviewVerdict.BLUNDER
    if thresholds.blunder_on_mate and missed_winning_mate:
        return MoveReviewVerdict.BLUNDER
    if matched_recommended:
        return MoveReviewVerdict.GOOD
    drop = max(0, score_drop_cp)
    if drop > thresholds.question_max_loss_cp:
        return MoveReviewVerdict.BLUNDER
    if drop > thresholds.normal_max_loss_cp:
        return MoveReviewVerdict.QUESTION
    if drop > thresholds.good_max_loss_cp:
        return MoveReviewVerdict.NORMAL
    return MoveReviewVerdict.GOOD


def select_focus_points(
    items: Sequence[MoveReviewItem],
    *,
    max_items: int = DEFAULT_MAX_REVIEW_HIGHLIGHTS,
) -> tuple[MoveReviewItem, ...]:
    """「見直したい最大 3 局面」を決定論的に抽出し手数昇順で返す."""
    if max_items <= 0 or not items:
        return ()
    candidates = [
        item
        for item in items
        if item.analysis_available
        and item.verdict in (MoveReviewVerdict.BLUNDER, MoveReviewVerdict.QUESTION)
    ]
    if not candidates:
        return ()

    def _sort_key(item: MoveReviewItem) -> tuple[int, int, int, int, int, str]:
        return (
            0 if item.verdict is MoveReviewVerdict.BLUNDER else 1,
            0 if item.is_mated_after else 1,
            0 if item.missed_winning_mate else 1,
            -item.score_drop_cp,
            item.move_index,
            item.played_move_usi,
        )

    chosen = sorted(candidates, key=_sort_key)[:max_items]
    chosen.sort(key=lambda item: (item.move_index, item.played_move_usi))
    return tuple(chosen)


def select_good_moves(
    items: Sequence[MoveReviewItem],
    *,
    max_items: int = DEFAULT_MAX_REVIEW_HIGHLIGHTS,
) -> tuple[MoveReviewItem, ...]:
    """好手ピックアップ（最大 3 手）を決定論的に抽出し手数昇順で返す."""
    if max_items <= 0 or not items:
        return ()
    candidates = [
        item for item in items if item.analysis_available and item.verdict is MoveReviewVerdict.GOOD
    ]
    if not candidates:
        return ()

    def _sort_key(item: MoveReviewItem) -> tuple[int, int, int, int, str]:
        matched_best = (
            item.recommended_move_usi is not None
            and item.played_move_usi == item.recommended_move_usi
        )
        score_after = item.score_after_cp if item.score_after_cp is not None else -100000
        return (
            0 if matched_best else 1,
            item.score_drop_cp,
            -score_after,
            item.move_index,
            item.played_move_usi,
        )

    chosen = sorted(candidates, key=_sort_key)[:max_items]
    chosen.sort(key=lambda item: (item.move_index, item.played_move_usi))
    return tuple(chosen)


def build_next_game_focus(
    items: Sequence[MoveReviewItem],
    focus_points: Sequence[MoveReviewItem],
    *,
    error_count: int = 0,
) -> tuple[str, ...]:
    """検証済み事実のみから「次の対局で意識すること」（最大 3 件）を組み立てる."""
    tips: list[str] = []
    mated_items = [item for item in focus_points if item.is_mated_after]
    if mated_items:
        moves_label = "・".join(f"{item.move_index}手目" for item in mated_items[:2])
        tips.append(f"詰みが生じる変化を事前に確認する（対象: {moves_label}）。")

    blunder_items = [item for item in focus_points if item.verdict is MoveReviewVerdict.BLUNDER]
    non_mated_blunders = [item for item in blunder_items if not item.is_mated_after]
    if non_mated_blunders:
        worst = max(non_mated_blunders, key=lambda item: (item.score_drop_cp, -item.move_index))
        tips.append(
            f"{worst.move_index}手目（評価差 -{worst.score_drop_cp}点相当）のように"
            "大きく変動した局面の代案読み筋を確認する。"
        )

    question_items = [item for item in focus_points if item.verdict is MoveReviewVerdict.QUESTION]
    if question_items and len(tips) < _MAX_NEXT_GAME_FOCUS_ITEMS:
        tips.append("やや疑問と判定された局面で、推奨手と他の有力候補の読み筋を比較する。")

    if not tips and items:
        has_available = any(item.analysis_available for item in items)
        if has_available:
            tips.append(
                "大きな評価低下は検出されませんでした。好手となった局面の読み筋を再現してみましょう。"
            )

    if error_count > 0 and len(tips) < _MAX_NEXT_GAME_FOCUS_ITEMS:
        tips.append(f"一部の局面（{error_count}件）は解析できなかったため、再解析で確認できます。")

    return tuple(tips[:_MAX_NEXT_GAME_FOCUS_ITEMS])


def build_review_question_response(
    item: MoveReviewItem,
    question_kind: ReviewQuestionKind | str,
) -> str:
    """質問チップに対する検証済み事実ベースのオフライン定型応答を生成する.

    `CN-COACH-INV-008` 遵守: 断定・推測の原因ラベルは一切含めない。
    """
    kind = ReviewQuestionKind.from_raw(question_kind)
    if not item.analysis_available:
        return "この局面はエンジン解析データを取得できなかったため、詳細を案内できません。"

    if kind is ReviewQuestionKind.ACTUAL_CONTINUATION:
        if item.actual_pv_ja:
            pv_text = " → ".join(item.actual_pv_ja)
            if item.is_mated_after:
                mate_note = (
                    f"（相手からの詰み筋あり・約{item.mate_in_plies}手）"
                    if item.mate_in_plies is not None and item.mate_in_plies > 0
                    else "（相手からの詰み筋あり）"
                )
                return f"{item.played_move_ja}の続きの読み筋は「{pv_text}」です{mate_note}。"
            score_note = (
                f"（着手後の評価値: {item.score_after_cp:+d}点相当）"
                if item.score_after_cp is not None
                else ""
            )
            return f"{item.played_move_ja}の続きの読み筋は「{pv_text}」です{score_note}。"
        if item.is_mated_after:
            return f"{item.played_move_ja}の後は相手からの詰み筋が確認されています。"
        return f"{item.played_move_ja}の続きの読み筋データは記録されていません。"

    if kind is ReviewQuestionKind.RECOMMENDED_AIM:
        if item.recommended_move_usi is None or item.recommended_move_ja is None:
            return "この局面の推奨手データは記録されていません。"
        if item.recommended_move_usi == item.played_move_usi:
            pv_note = (
                f" 読み筋は「{' → '.join(item.recommended_pv_ja)}」です。"
                if item.recommended_pv_ja
                else ""
            )
            return f"実戦手（{item.played_move_ja}）が最善候補と一致しています。{pv_note}"
        pv_text = (
            f" 読み筋は「{' → '.join(item.recommended_pv_ja)}」です。"
            if item.recommended_pv_ja
            else ""
        )
        diff_note = f"（評価値差: -{item.score_drop_cp}点相当）" if item.score_drop_cp > 0 else ""
        return f"代案の推奨手は「{item.recommended_move_ja}」です{diff_note}。{pv_text}"

    # OTHER_CANDIDATES
    if not item.other_candidates:
        return "この局面の他の有力候補データは記録されていません。"
    parts: list[str] = []
    for cand in item.other_candidates:
        if cand.mate_plies is not None and cand.mate_plies > 0:
            score_text = f"詰み（{cand.mate_plies}手）"
        elif cand.score_cp is not None:
            score_text = f"{cand.score_cp:+d}点相当"
        else:
            score_text = "評価値なし"
        if cand.pv_ja:
            pv_str = " → ".join(cand.pv_ja)
            parts.append(f"{cand.rank}位候補「{cand.move_ja}」（{score_text}、読み筋: {pv_str}）")
        else:
            parts.append(f"{cand.rank}位候補「{cand.move_ja}」（{score_text}）")
    return "他の有力候補は " + " / ".join(parts) + " です。"


def _build_offline_commentary(
    *,
    move_index: int,
    played_move_ja: str,
    recommended_move_ja: str | None,
    matched_recommended: bool,
    verdict: MoveReviewVerdict,
    score_drop_cp: int,
    is_mated_after: bool,
    mate_in_plies: int | None,
    missed_winning_mate: bool,
    recommended_pv_ja: tuple[str, ...],
) -> tuple[str, str]:
    """検証済み事実のみに基づく `(summary_ja, offline_commentary_ja)` を返す."""
    if is_mated_after:
        mate_note = f"（{mate_in_plies}手詰み相当）" if mate_in_plies else ""
        summary = f"{move_index}手目 {played_move_ja}：詰み筋が生じる局面{mate_note}"
        rec_part = (
            f" 推奨手は「{recommended_move_ja}」です。"
            if recommended_move_ja and not matched_recommended
            else ""
        )
        return summary, f"{summary}。{rec_part}"

    if missed_winning_mate:
        summary = f"{move_index}手目 {played_move_ja}：勝ちの詰み筋を逃した局面"
        rec_part = (
            f" 推奨手は「{recommended_move_ja}」です。"
            if recommended_move_ja and not matched_recommended
            else ""
        )
        return summary, f"{summary}。{rec_part}"

    if matched_recommended:
        summary = f"{move_index}手目 {played_move_ja}：推奨手と一致（{verdict.display_ja}）"
        pv_part = f" 読み筋は「{' → '.join(recommended_pv_ja)}」です。" if recommended_pv_ja else ""
        return summary, f"{summary}。{pv_part}"

    if verdict is MoveReviewVerdict.GOOD:
        summary = f"{move_index}手目 {played_move_ja}：評価値差 -{score_drop_cp}点相当（好手）"
    else:
        summary = (
            f"{move_index}手目 {played_move_ja}："
            f"評価値差 -{score_drop_cp}点相当（{verdict.display_ja}）"
        )

    rec_part = (
        f" 推奨手は「{recommended_move_ja}」です。" if recommended_move_ja is not None else ""
    )
    pv_part = (
        f" 推奨手の読み筋は「{' → '.join(recommended_pv_ja)}」です。"
        if recommended_pv_ja and verdict in (MoveReviewVerdict.QUESTION, MoveReviewVerdict.BLUNDER)
        else ""
    )
    return summary, f"{summary}。{rec_part}{pv_part}"


def _build_arrow_for_move(
    move: Move,
    *,
    role: OverlayRole,
    dashed: bool,
) -> BoardArrow | None:
    if move.from_square is not None and move.from_square == move.to_square:
        return None
    return BoardArrow(
        from_square=move.from_square,
        to_square=move.to_square,
        role=role,
        drop_piece=move.drop_piece,
        dashed=dashed,
    )


def _arrow_from_dict(raw: object) -> BoardArrow | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        return None
    to_usi = raw.get("to_square_usi")
    role_raw = raw.get("role")
    if not isinstance(to_usi, str) or not isinstance(role_raw, str):
        return None
    try:
        to_sq = Square.from_usi(to_usi)
        role = OverlayRole(role_raw)
    except (InvalidUsiError, ValueError):
        return None

    from_sq: Square | None = None
    from_usi = raw.get("from_square_usi")
    if from_usi is not None:
        if not isinstance(from_usi, str):
            return None
        try:
            from_sq = Square.from_usi(from_usi)
        except (InvalidUsiError, ValueError):
            return None

    drop_piece: PieceType | None = None
    drop_raw = raw.get("drop_piece")
    if drop_raw is not None:
        if not isinstance(drop_raw, str):
            return None
        try:
            drop_piece = PieceType(drop_raw)
        except ValueError:
            return None

    dashed = bool(raw.get("dashed", False))
    if from_sq is not None and from_sq == to_sq:
        return None
    return BoardArrow(
        from_square=from_sq,
        to_square=to_sq,
        role=role,
        drop_piece=drop_piece,
        dashed=dashed,
    )


def _effective_score_cp(
    score_cp: int | None,
    mate_plies: int | None,
    *,
    invert: bool = False,
) -> int | None:
    """手番視点の評価値・詰み手数を比較用の centipawn スケールへ正規化する."""
    sign = -1 if invert else 1
    if mate_plies is not None:
        if mate_plies > 0:
            return sign * (_MATE_SCORE_EQUIV_CP - min(mate_plies, 1000))
        if mate_plies < 0:
            return -sign * (_MATE_SCORE_EQUIV_CP - min(abs(mate_plies), 1000))
    if score_cp is not None:
        return sign * score_cp
    return None


def _sanitize_pv_and_format_ja(
    position: Position,
    pv_usi: Sequence[str],
    *,
    max_plies: int,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """USI 読み筋列を現在局面から順に合法検証し、有効な先頭部分のみの USI/日本語タプルを返す."""
    cur = position
    valid_usi: list[str] = []
    valid_ja: list[str] = []
    for token in pv_usi[: max(0, max_plies)]:
        try:
            move = Move.from_usi(token)
            nxt = apply_move(cur, move)
        except (InvalidUsiError, ShogiError, ValueError):
            break
        valid_usi.append(move.to_usi())
        valid_ja.append(format_move_ja(move, nxt))
        cur = nxt
    return tuple(valid_usi), tuple(valid_ja)


def _parse_moves(moves: Sequence[Move | str]) -> tuple[Move, ...]:
    parsed: list[Move] = []
    for item in moves:
        parsed.append(Move.from_usi(item) if isinstance(item, str) else item)
    return tuple(parsed)


def _require_int(raw: dict[str, Any], key: str) -> int:
    value = raw.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{key} は整数である必要があります。")
    return value


def _optional_int(raw: dict[str, Any], key: str) -> int | None:
    value = raw.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{key} は整数または null である必要があります。")
    return value


def _require_bool(raw: dict[str, Any], key: str) -> bool:
    value = raw.get(key)
    if not isinstance(value, bool):
        raise ValueError(f"{key} は真偽値である必要があります。")
    return value


def _require_str(raw: dict[str, Any], key: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str):
        raise ValueError(f"{key} は文字列である必要があります。")
    return value


def _optional_str(raw: dict[str, Any], key: str) -> str | None:
    value = raw.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{key} は文字列または null である必要があります。")
    return value


def _require_str_tuple(raw: dict[str, Any], key: str) -> tuple[str, ...]:
    value = raw.get(key)
    if not isinstance(value, list) or not all(isinstance(elem, str) for elem in value):
        raise ValueError(f"{key} は文字列配列である必要があります。")
    return tuple(value)


def _require_int_tuple(raw: dict[str, Any], key: str) -> tuple[int, ...]:
    value = raw.get(key)
    if not isinstance(value, list) or not all(
        isinstance(elem, int) and not isinstance(elem, bool) for elem in value
    ):
        raise ValueError(f"{key} は整数配列である必要があります。")
    return tuple(value)


class ReviewAnalyzer:
    """内蔵将棋エンジン（松固定）による非同期・世代管理付き振り返り解析器.

    - `analyze_moves()` で同期解析を実行できる（単体テスト・ワーカー内部向け）。
    - `start_analysis()` で非ブロッキングなバックグラウンド解析を開始し、
      進捗通知・途中結果閲覧・キャンセル・世代破棄・アプリ終了時の子プロセス回収を提供する。
    """

    def __init__(
        self,
        engine_analyzer: EngineAnalyzer,
        *,
        thresholds: ReviewThresholds = ReviewThresholds(),
        engine_id: str = DEFAULT_REVIEW_ENGINE_ID,
        multi_pv: int = REVIEW_DEFAULT_MULTI_PV,
        movetime_ms: int | None = REVIEW_DEFAULT_MOVETIME_MS,
        timeout_sec: float = REVIEW_DEFAULT_TIMEOUT_SEC,
    ) -> None:
        self._engine_analyzer = engine_analyzer
        self._thresholds = thresholds
        self._engine_id = engine_id
        self._multi_pv = max(1, min(10, multi_pv))
        self._movetime_ms = movetime_ms
        self._timeout_sec = max(0.5, timeout_sec)

        self._state_lock = threading.Lock()
        self._worker_exec_lock = threading.Lock()
        self._generation = 0
        self._active_cancel_event: threading.Event | None = None
        self._active_thread: threading.Thread | None = None
        self._closed = False

    @property
    def thresholds(self) -> ReviewThresholds:
        """適用中の診断しきい値ポリシーを返す."""
        return self._thresholds

    @property
    def engine_id(self) -> str:
        """キャッシュ互換判定に用いるエンジン識別子を返す."""
        return self._engine_id

    @property
    def active_generation(self) -> int:
        """現在の最新解析世代番号を返す."""
        with self._state_lock:
            return self._generation

    @property
    def is_running(self) -> bool:
        """バックグラウンド解析スレッドが現在稼働中であれば True を返す."""
        with self._state_lock:
            thread = self._active_thread
        return thread is not None and thread.is_alive()

    def _is_generation_active(self, generation: int, cancel_event: threading.Event) -> bool:
        with self._state_lock:
            return not self._closed and self._generation == generation and not cancel_event.is_set()

    def _analyze_position_matsu(
        self,
        position: Position,
        *,
        cancel_event: threading.Event | None = None,
    ) -> EngineAnalysisResult:
        if cancel_event is not None and cancel_event.is_set():
            return EngineAnalysisResult(
                available=False,
                strength_level=REVIEW_ENGINE_STRENGTH_LEVEL,
                error_code="cancelled",
                error_message="振り返り解析が中断されました。",
            )
        return safe_analyze(
            self._engine_analyzer,
            position,
            strength_level=REVIEW_ENGINE_STRENGTH_LEVEL,
            multi_pv=self._multi_pv,
            movetime_ms=self._movetime_ms,
            timeout_sec=self._timeout_sec,
        )

    def _build_item_from_analyses(
        self,
        *,
        move_index: int,
        position_before: Position,
        played_move: Move,
        position_after: Position,
        analysis_before: EngineAnalysisResult,
        analysis_after: EngineAnalysisResult | None,
        after_is_checkmate: bool,
    ) -> MoveReviewItem:
        played_usi = played_move.to_usi()
        played_ja = format_move_ja(played_move, position_after)
        turn = position_before.turn

        if not analysis_before.available or not analysis_before.candidates:
            err_code = analysis_before.error_code or "analysis_unavailable"
            return MoveReviewItem(
                move_index=move_index,
                turn=turn,
                played_move_usi=played_usi,
                played_move_ja=played_ja,
                recommended_move_usi=None,
                recommended_move_ja=None,
                score_before_cp=None,
                score_after_cp=None,
                score_drop_cp=0,
                is_mated_after=False,
                mate_in_plies=None,
                missed_winning_mate=False,
                verdict=MoveReviewVerdict.NORMAL,
                summary_ja=f"{move_index}手目 {played_ja}：解析データ未取得（{err_code}）",
                offline_commentary_ja=(
                    f"{move_index}手目 {played_ja} のエンジン解析データを取得できませんでした。"
                ),
                analysis_available=False,
                error_code=err_code,
            )

        best_cand = analysis_before.candidates[0]
        rec_usi = best_cand.move_usi
        rec_move: Move | None = None
        rec_ja = best_cand.move_ja
        rec_pv_usi: tuple[str, ...] = ()
        rec_pv_ja: tuple[str, ...] = ()
        try:
            parsed_rec = Move.from_usi(rec_usi)
            after_rec = apply_move(position_before, parsed_rec)
            rec_move = parsed_rec
            rec_usi = parsed_rec.to_usi()
            rec_ja = best_cand.move_ja or format_move_ja(parsed_rec, after_rec)
            raw_rec_pv = best_cand.pv if best_cand.pv else (rec_usi,)
            rec_pv_usi, rec_pv_ja = _sanitize_pv_and_format_ja(
                position_before, raw_rec_pv, max_plies=self._thresholds.short_pv_length
            )
        except (InvalidUsiError, ShogiError, ValueError):
            rec_move = None

        other_candidates: list[ReviewCandidateSummary] = []
        for cand in analysis_before.candidates[1 : 1 + _MAX_OTHER_CANDIDATES]:
            try:
                cand_move = Move.from_usi(cand.move_usi)
                after_cand = apply_move(position_before, cand_move)
                cand_ja = cand.move_ja or format_move_ja(cand_move, after_cand)
                raw_cand_pv = cand.pv if cand.pv else (cand_move.to_usi(),)
                cand_pv_usi, cand_pv_ja = _sanitize_pv_and_format_ja(
                    position_before, raw_cand_pv, max_plies=self._thresholds.short_pv_length
                )
            except (InvalidUsiError, ShogiError, ValueError):
                continue
            other_candidates.append(
                ReviewCandidateSummary(
                    rank=cand.rank,
                    move_usi=cand_move.to_usi(),
                    move_ja=cand_ja,
                    score_cp=cand.score_cp,
                    mate_plies=cand.mate_plies,
                    pv=cand_pv_usi,
                    pv_ja=cand_pv_ja,
                )
            )

        matched_recommended = played_usi == rec_usi
        before_eff = _effective_score_cp(best_cand.score_cp, best_cand.mate_plies, invert=False)
        was_already_mated = best_cand.mate_plies is not None and best_cand.mate_plies < 0
        had_winning_mate = best_cand.mate_plies is not None and best_cand.mate_plies > 0

        # 着手後が詰み（着手側の勝ち終局）なら解析不可エラーにせず好手確定とする
        if after_is_checkmate:
            actual_arrow = _build_arrow_for_move(played_move, role=OverlayRole.CHANCE, dashed=False)
            rec_arrow = (
                _build_arrow_for_move(rec_move, role=OverlayRole.OFFENSE, dashed=False)
                if rec_move is not None
                else None
            )
            summary = f"{move_index}手目 {played_ja}：詰み（好手）"
            commentary = f"{summary}。相手玉を詰ませて終局しました。"
            return MoveReviewItem(
                move_index=move_index,
                turn=turn,
                played_move_usi=played_usi,
                played_move_ja=played_ja,
                recommended_move_usi=rec_usi,
                recommended_move_ja=rec_ja,
                score_before_cp=best_cand.score_cp,
                score_after_cp=None,
                score_drop_cp=0,
                is_mated_after=False,
                mate_in_plies=0,
                missed_winning_mate=False,
                verdict=MoveReviewVerdict.GOOD,
                actual_pv=(),
                actual_pv_ja=(),
                recommended_pv=rec_pv_usi,
                recommended_pv_ja=rec_pv_ja,
                other_candidates=tuple(other_candidates),
                actual_arrow=actual_arrow,
                recommended_arrow=rec_arrow,
                summary_ja=summary,
                offline_commentary_ja=commentary,
                analysis_available=True,
                error_code=None,
            )

        if analysis_after is None or not analysis_after.available or not analysis_after.candidates:
            err_code = (
                analysis_after.error_code
                if analysis_after is not None and analysis_after.error_code
                else "analysis_unavailable"
            )
            return MoveReviewItem(
                move_index=move_index,
                turn=turn,
                played_move_usi=played_usi,
                played_move_ja=played_ja,
                recommended_move_usi=rec_usi,
                recommended_move_ja=rec_ja,
                score_before_cp=best_cand.score_cp,
                score_after_cp=None,
                score_drop_cp=0,
                is_mated_after=False,
                mate_in_plies=None,
                missed_winning_mate=False,
                verdict=MoveReviewVerdict.GOOD if matched_recommended else MoveReviewVerdict.NORMAL,
                recommended_pv=rec_pv_usi,
                recommended_pv_ja=rec_pv_ja,
                other_candidates=tuple(other_candidates),
                recommended_arrow=(
                    _build_arrow_for_move(rec_move, role=OverlayRole.OFFENSE, dashed=False)
                    if rec_move is not None
                    else None
                ),
                summary_ja=f"{move_index}手目 {played_ja}：着手後解析データ未取得（{err_code}）",
                offline_commentary_ja=(
                    f"{move_index}手目 {played_ja} の着手後解析データを取得できませんでした。"
                ),
                analysis_available=False,
                error_code=err_code,
            )

        opp_best = analysis_after.candidates[0]
        after_eff = _effective_score_cp(opp_best.score_cp, opp_best.mate_plies, invert=True)
        score_after_mover = -opp_best.score_cp if opp_best.score_cp is not None else None

        opp_has_mate = opp_best.mate_plies is not None and opp_best.mate_plies > 0
        is_mated_after = opp_has_mate and not was_already_mated
        still_has_winning_mate = opp_best.mate_plies is not None and opp_best.mate_plies < 0
        missed_winning_mate = had_winning_mate and not still_has_winning_mate

        if not is_mated_after and not missed_winning_mate and matched_recommended:
            score_drop_cp = 0
        elif before_eff is not None and after_eff is not None:
            score_drop_cp = max(0, before_eff - after_eff)
        else:
            score_drop_cp = 0

        verdict = classify_move_verdict(
            score_drop_cp=score_drop_cp,
            is_mated_after=is_mated_after,
            missed_winning_mate=missed_winning_mate,
            matched_recommended=matched_recommended,
            thresholds=self._thresholds,
        )

        raw_actual_pv = opp_best.pv if opp_best.pv else (opp_best.move_usi,)
        actual_pv_usi, actual_pv_ja = _sanitize_pv_and_format_ja(
            position_after, raw_actual_pv, max_plies=self._thresholds.short_pv_length
        )

        if verdict in (MoveReviewVerdict.BLUNDER, MoveReviewVerdict.QUESTION):
            actual_arrow = _build_arrow_for_move(played_move, role=OverlayRole.DANGER, dashed=True)
        elif verdict is MoveReviewVerdict.GOOD:
            actual_arrow = _build_arrow_for_move(played_move, role=OverlayRole.CHANCE, dashed=False)
        else:
            actual_arrow = _build_arrow_for_move(played_move, role=OverlayRole.DEFENSE, dashed=True)

        rec_arrow = (
            _build_arrow_for_move(rec_move, role=OverlayRole.OFFENSE, dashed=False)
            if rec_move is not None
            else None
        )

        mate_in_plies: int | None = None
        if is_mated_after:
            mate_in_plies = opp_best.mate_plies
        elif still_has_winning_mate and opp_best.mate_plies is not None:
            mate_in_plies = abs(opp_best.mate_plies)

        summary_ja, offline_commentary_ja = _build_offline_commentary(
            move_index=move_index,
            played_move_ja=played_ja,
            recommended_move_ja=rec_ja,
            matched_recommended=matched_recommended,
            verdict=verdict,
            score_drop_cp=score_drop_cp,
            is_mated_after=is_mated_after,
            mate_in_plies=mate_in_plies,
            missed_winning_mate=missed_winning_mate,
            recommended_pv_ja=rec_pv_ja,
        )

        return MoveReviewItem(
            move_index=move_index,
            turn=turn,
            played_move_usi=played_usi,
            played_move_ja=played_ja,
            recommended_move_usi=rec_usi,
            recommended_move_ja=rec_ja,
            score_before_cp=best_cand.score_cp,
            score_after_cp=score_after_mover,
            score_drop_cp=score_drop_cp,
            is_mated_after=is_mated_after,
            mate_in_plies=mate_in_plies,
            missed_winning_mate=missed_winning_mate,
            verdict=verdict,
            actual_pv=actual_pv_usi,
            actual_pv_ja=actual_pv_ja,
            recommended_pv=rec_pv_usi,
            recommended_pv_ja=rec_pv_ja,
            other_candidates=tuple(other_candidates),
            actual_arrow=actual_arrow,
            recommended_arrow=rec_arrow,
            summary_ja=summary_ja,
            offline_commentary_ja=offline_commentary_ja,
            analysis_available=True,
            error_code=None,
        )

    def _assemble_result(
        self,
        *,
        target_turn: Turn,
        moves_sha256: str,
        total_moves: int,
        items: Sequence[MoveReviewItem],
        completed: bool,
        cancelled: bool,
        error_count: int,
    ) -> GameReviewResult:
        items_tuple = tuple(items)
        focus_points = select_focus_points(items_tuple, max_items=self._thresholds.max_highlights)
        good_moves = select_good_moves(items_tuple, max_items=self._thresholds.max_highlights)
        next_focus = build_next_game_focus(items_tuple, focus_points, error_count=error_count)
        return GameReviewResult(
            target_turn=target_turn,
            moves_sha256=moves_sha256,
            total_moves=total_moves,
            items=items_tuple,
            focus_points=focus_points,
            good_moves=good_moves,
            next_game_focus_ja=next_focus,
            engine_id=self._engine_id,
            strength_level=REVIEW_ENGINE_STRENGTH_LEVEL,
            thresholds=self._thresholds,
            completed=completed,
            cancelled=cancelled,
            error_count=error_count,
        )

    def analyze_moves(
        self,
        moves: Sequence[Move | str],
        *,
        target_turn: Turn,
        initial_position: Position | None = None,
        cancel_event: threading.Event | None = None,
        generation: int = 0,
        on_progress: Callable[[ReviewProgress], None] | None = None,
    ) -> GameReviewResult:
        """手順を順次解析して `GameReviewResult` を返す（読み取り専用・決定論的）."""
        parsed_moves = _parse_moves(moves)
        moves_sha256 = compute_moves_sha256(parsed_moves)
        total_moves = len(parsed_moves)

        if total_moves == 0:
            return self._assemble_result(
                target_turn=target_turn,
                moves_sha256=moves_sha256,
                total_moves=0,
                items=(),
                completed=True,
                cancelled=False,
                error_count=0,
            )

        # domain.reconstruct_position_at を用いて各手目の局面を決定論的に復元
        positions: list[Position] = [
            reconstruct_position_at(parsed_moves, idx, initial_position=initial_position)
            for idx in range(total_moves + 1)
        ]

        target_move_indices = [
            idx + 1 for idx in range(total_moves) if positions[idx].turn is target_turn
        ]
        total_steps = len(target_move_indices)

        pos_cache: dict[int, EngineAnalysisResult] = {}
        items: list[MoveReviewItem] = []
        error_count = 0
        cancelled = False

        for step_num, move_index in enumerate(target_move_indices, start=1):
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                break

            before_idx = move_index - 1
            after_idx = move_index
            pos_before = positions[before_idx]
            pos_after = positions[after_idx]
            played_move = parsed_moves[before_idx]

            analysis_before = pos_cache.get(before_idx)
            if analysis_before is None:
                analysis_before = self._analyze_position_matsu(
                    pos_before, cancel_event=cancel_event
                )
                if analysis_before.error_code == "cancelled":
                    cancelled = True
                    break
                pos_cache[before_idx] = analysis_before

            after_is_checkmate = is_checkmate(pos_after)
            analysis_after: EngineAnalysisResult | None = None
            if not after_is_checkmate and analysis_before.available and analysis_before.candidates:
                analysis_after = pos_cache.get(after_idx)
                if analysis_after is None:
                    analysis_after = self._analyze_position_matsu(
                        pos_after, cancel_event=cancel_event
                    )
                    if analysis_after.error_code == "cancelled":
                        cancelled = True
                        break
                    pos_cache[after_idx] = analysis_after

            item = self._build_item_from_analyses(
                move_index=move_index,
                position_before=pos_before,
                played_move=played_move,
                position_after=pos_after,
                analysis_before=analysis_before,
                analysis_after=analysis_after,
                after_is_checkmate=after_is_checkmate,
            )
            if not item.analysis_available:
                error_count += 1
            items.append(item)

            if on_progress is not None and (cancel_event is None or not cancel_event.is_set()):
                partial = self._assemble_result(
                    target_turn=target_turn,
                    moves_sha256=moves_sha256,
                    total_moves=total_moves,
                    items=items,
                    completed=False,
                    cancelled=False,
                    error_count=error_count,
                )
                on_progress(
                    ReviewProgress(
                        generation=generation,
                        completed_steps=step_num,
                        total_steps=total_steps,
                        current_move_index=move_index,
                        latest_item=item,
                        partial_result=partial,
                    )
                )

        return self._assemble_result(
            target_turn=target_turn,
            moves_sha256=moves_sha256,
            total_moves=total_moves,
            items=items,
            completed=not cancelled,
            cancelled=cancelled,
            error_count=error_count,
        )

    def start_analysis(
        self,
        moves: Sequence[Move | str],
        *,
        target_turn: Turn,
        initial_position: Position | None = None,
        on_progress: Callable[[ReviewProgress], None] | None = None,
        on_complete: Callable[[int, GameReviewResult], None] | None = None,
    ) -> int:
        """非同期で振り返り解析を開始し、採番した世代番号を返す (`CN-ENG-007`, `CN-ENG-INV-005`).

        進行中の旧世代解析が存在する場合は自動的にキャンセル・世代無効化する。
        """
        parsed_moves = _parse_moves(moves)
        cancel_event = threading.Event()
        with self._state_lock:
            if self._closed:
                raise RuntimeError("ReviewAnalyzer はすでに終了済みです。")
            self._generation += 1
            generation = self._generation
            prev_cancel = self._active_cancel_event
            self._active_cancel_event = cancel_event

        if prev_cancel is not None:
            prev_cancel.set()
            with contextlib.suppress(Exception):
                self._engine_analyzer.cancel_current_analysis()

        def _guarded_progress(progress: ReviewProgress) -> None:
            if on_progress is None:
                return
            if not self._is_generation_active(generation, cancel_event):
                return
            on_progress(progress)

        def _worker() -> None:
            result: GameReviewResult | None = None
            with self._worker_exec_lock:
                if not self._is_generation_active(generation, cancel_event):
                    return
                try:
                    result = self.analyze_moves(
                        parsed_moves,
                        target_turn=target_turn,
                        initial_position=initial_position,
                        cancel_event=cancel_event,
                        generation=generation,
                        on_progress=_guarded_progress if on_progress is not None else None,
                    )
                except Exception:
                    logger.exception("振り返り非同期解析ワーカーで予期しない例外が発生しました。")
                    result = self._assemble_result(
                        target_turn=target_turn,
                        moves_sha256=compute_moves_sha256(parsed_moves),
                        total_moves=len(parsed_moves),
                        items=(),
                        completed=False,
                        cancelled=cancel_event.is_set(),
                        error_count=1,
                    )

            if (
                on_complete is not None
                and result is not None
                and self._is_generation_active(generation, cancel_event)
            ):
                on_complete(generation, result)

        thread = threading.Thread(
            target=_worker,
            name=f"shogi-review-analyzer-{generation}",
            daemon=True,
        )
        with self._state_lock:
            if self._generation == generation and not self._closed:
                self._active_thread = thread
        thread.start()
        return generation

    def cancel_current_analysis(self) -> None:
        """進行中の解析を非ブロッキングで中断し、現行世代を無効化する."""
        with self._state_lock:
            self._generation += 1
            cancel_event = self._active_cancel_event
            self._active_cancel_event = None
        if cancel_event is not None:
            cancel_event.set()
        with contextlib.suppress(Exception):
            self._engine_analyzer.cancel_current_analysis()

    def wait_for_idle(self, timeout_sec: float | None = None) -> bool:
        """現在追跡中の解析スレッド終了を待機する（完了時 True）."""
        with self._state_lock:
            thread = self._active_thread
        if thread is None:
            return True
        thread.join(timeout=timeout_sec)
        return not thread.is_alive()

    def shutdown(self, timeout_sec: float = 2.0) -> None:
        """進行中解析を中断してワーカーを回収し、エンジン子プロセスを確実に終了する（冪等）."""
        with self._state_lock:
            self._closed = True
            self._generation += 1
            cancel_event = self._active_cancel_event
            self._active_cancel_event = None
            thread = self._active_thread
        if cancel_event is not None:
            cancel_event.set()
        with contextlib.suppress(Exception):
            self._engine_analyzer.cancel_current_analysis()
        if thread is not None and thread.is_alive():
            thread.join(timeout=max(0.1, timeout_sec))
        with contextlib.suppress(Exception):
            self._engine_analyzer.close()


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
