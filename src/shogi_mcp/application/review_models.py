"""振り返り解析の Enum・値オブジェクト・厳格 JSON 変換・手順ハッシュ.

本モジュールは `domain`・`engine` および `application.coaching` の共通値オブジェクトのみに
依存し、`PySide6` や `mcp` には一切依存しない
(`CN-ENG-003`, `CN-ENG-007`, `CN-COACH-010`, `CN-COACH-011`, `CN-COACH-INV-008`)。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from shogi_mcp.application.coaching import (
    DEFAULT_MAX_REVIEW_HIGHLIGHTS,
    DEFAULT_SHORT_PV_LENGTH,
    BoardArrow,
    OverlayRole,
)
from shogi_mcp.domain import STARTING_SFEN, InvalidUsiError, Move, PieceType, Square, Turn
from shogi_mcp.engine import DEFAULT_ANALYSIS_TIMEOUT_SEC, StrengthLevel

# 振り返り解析の固定・既定パラメータ
REVIEW_ENGINE_STRENGTH_LEVEL: StrengthLevel = StrengthLevel.MATSU
DEFAULT_REVIEW_ENGINE_ID: str = f"shogi-mcp-engine:{REVIEW_ENGINE_STRENGTH_LEVEL.value}"
REVIEW_HISTORY_DIRNAME: str = "history"
REVIEW_CACHE_DIRNAME: str = "reviews"
REVIEW_CACHE_SCHEMA_VERSION: int = 1
REVIEW_DEFAULT_MULTI_PV: int = 3
REVIEW_DEFAULT_MOVETIME_MS: int = 400
REVIEW_DEFAULT_TIMEOUT_SEC: float = DEFAULT_ANALYSIS_TIMEOUT_SEC

# 診断分類しきい値の既定値（評価値ロス cp / 好手判定に必要な 2 位候補との最小リード cp）
DEFAULT_REVIEW_GOOD_MAX_LOSS_CP: int = 30
DEFAULT_REVIEW_GOOD_MIN_LEAD_CP: int = 100
DEFAULT_REVIEW_NORMAL_MAX_LOSS_CP: int = 120
DEFAULT_REVIEW_QUESTION_MAX_LOSS_CP: int = 299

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
    good_min_lead_cp: int = DEFAULT_REVIEW_GOOD_MIN_LEAD_CP
    normal_max_loss_cp: int = DEFAULT_REVIEW_NORMAL_MAX_LOSS_CP
    question_max_loss_cp: int = DEFAULT_REVIEW_QUESTION_MAX_LOSS_CP
    blunder_on_mate: bool = True
    max_highlights: int = DEFAULT_MAX_REVIEW_HIGHLIGHTS
    short_pv_length: int = DEFAULT_SHORT_PV_LENGTH

    def __post_init__(self) -> None:
        if self.good_max_loss_cp < 0:
            raise ValueError("good_max_loss_cp は 0 以上である必要があります。")
        if self.good_min_lead_cp < 0:
            raise ValueError("good_min_lead_cp は 0 以上である必要があります。")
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
            "good_min_lead_cp": self.good_min_lead_cp,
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
        return cls(
            good_max_loss_cp=_require_int(raw, "good_max_loss_cp"),
            good_min_lead_cp=(
                _require_int(raw, "good_min_lead_cp")
                if "good_min_lead_cp" in raw
                else DEFAULT_REVIEW_GOOD_MIN_LEAD_CP
            ),
            normal_max_loss_cp=_require_int(raw, "normal_max_loss_cp"),
            question_max_loss_cp=_require_int(raw, "question_max_loss_cp"),
            blunder_on_mate=_require_bool(raw, "blunder_on_mate"),
            max_highlights=_require_int(raw, "max_highlights"),
            short_pv_length=_require_int(raw, "short_pv_length"),
        )


DEFAULT_REVIEW_THRESHOLDS: ReviewThresholds = ReviewThresholds()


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
            from shogi_mcp.application.review_diagnosis import build_review_question_response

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
            actual_arrow=arrow_from_dict(raw.get("actual_arrow")),
            recommended_arrow=arrow_from_dict(raw.get("recommended_arrow")),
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
    initial_sfen: str = STARTING_SFEN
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
        initial_sfen: str | None = None,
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
        if initial_sfen is not None and self.initial_sfen != initial_sfen:
            return False
        return not (thresholds is not None and self.thresholds != thresholds)

    def to_dict(self) -> dict[str, object]:
        """JSON 互換辞書へ変換する."""
        return {
            "schema_version": REVIEW_CACHE_SCHEMA_VERSION,
            "target_turn": self.target_turn.value,
            "moves_sha256": self.moves_sha256,
            "initial_sfen": self.initial_sfen,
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
            initial_sfen=_require_str(raw, "initial_sfen"),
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


def arrow_from_dict(raw: object) -> BoardArrow | None:
    """JSON 辞書から `BoardArrow` を厳格に復元する（不正値時は None）."""
    if raw is None or not isinstance(raw, dict):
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

    dashed_raw = raw.get("dashed", False)
    if not isinstance(dashed_raw, bool):
        return None
    if from_sq is not None and from_sq == to_sq:
        return None
    return BoardArrow(
        from_square=from_sq,
        to_square=to_sq,
        role=role,
        drop_piece=drop_piece,
        dashed=dashed_raw,
    )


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
