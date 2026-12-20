"""コーチングモードの中核解析器・サポート頻度ポリシー・段階ヒントマスク・値オブジェクト.

本モジュールは `domain` および `engine` の値オブジェクト・プロトコルのみに依存し、
`PySide6` や `mcp` には一切依存しない (CN-COACH-004, CN-COACH-005, CN-COACH-006, CN-COACH-009)。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import IntEnum, StrEnum

from shogi_mcp.domain import (
    InvalidUsiError,
    Move,
    Piece,
    PieceType,
    Position,
    ShogiError,
    Square,
    Turn,
    apply_move,
    format_move_ja,
    generate_legal_moves,
    is_in_check,
    list_attackers,
    list_piece_attack_squares,
)
from shogi_mcp.engine import (
    DEFAULT_ANALYSIS_TIMEOUT_SEC,
    DEFAULT_STRENGTH_LEVEL,
    CandidateMove,
    EngineAnalysisResult,
    EngineAnalyzer,
    StrengthLevel,
)

# 詰み評価値を centipawn スケール比較へ換算する際の基準値
_MATE_SCORE_EQUIV_CP = 30000
# 段階ヒントで上位候補を採用する際の最善手との許容評価値差 (cp)
DEFAULT_HINT_SCORE_GAP_CP = 180
# 段階ヒント・読み筋の最大表示手数
DEFAULT_SHORT_PV_LENGTH = 4
# 終局振り返りで抽出する最大局面数 (CN-COACH-009)
DEFAULT_MAX_REVIEW_HIGHLIGHTS = 3

# 攻め/守り・両取り判定に使う簡易駒価値（歩=100基準）
_PIECE_VALUES: dict[PieceType, int] = {
    PieceType.PAWN: 100,
    PieceType.LANCE: 300,
    PieceType.KNIGHT: 350,
    PieceType.SILVER: 500,
    PieceType.GOLD: 600,
    PieceType.BISHOP: 800,
    PieceType.ROOK: 950,
    PieceType.KING: 10000,
}


class BotCommentaryMode(StrEnum):
    """BOT の手に対する自動解説モード (CN-COACH-006)."""

    CRITICAL_ONLY = "critical_only"
    KEY_MOMENTS = "key_moments"
    EVERY_MOVE = "every_move"

    @property
    def display_ja(self) -> str:
        """日本語表示名を返す."""
        return _COMMENTARY_MODE_LABELS_JA[self]


_COMMENTARY_MODE_LABELS_JA: dict[BotCommentaryMode, str] = {
    BotCommentaryMode.CRITICAL_ONLY: "重要局面のみ",
    BotCommentaryMode.KEY_MOMENTS: "要所のみ",
    BotCommentaryMode.EVERY_MOVE: "毎手解説＋方針先回り",
}


class SupportFrequency(StrEnum):
    """コーチングのサポート頻度 3 段階 (CN-COACH-006)."""

    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"

    @property
    def display_ja(self) -> str:
        """日本語表示名を返す."""
        return _SUPPORT_FREQ_LABELS_JA[self]

    @property
    def summary_ja(self) -> str:
        """UI の頻度チップ等で利用する短い動作概要を返す."""
        return _SUPPORT_FREQ_SUMMARIES_JA[self]

    @property
    def policy(self) -> SupportPolicy:
        """このサポート頻度に対応するしきい値・挙動ポリシーを返す."""
        return SUPPORT_POLICIES[self]

    @classmethod
    def from_raw(
        cls,
        raw: object,
        *,
        default: SupportFrequency | None = None,
    ) -> SupportFrequency:
        """任意入力から `SupportFrequency` を安全に復元する。不正値時は既定値へフォールバック."""
        fallback = default if default is not None else DEFAULT_SUPPORT_FREQUENCY
        if isinstance(raw, cls):
            return raw
        if not isinstance(raw, str):
            return fallback
        normalized = raw.strip().lower()
        return _SUPPORT_FREQ_RAW_MAP.get(normalized, fallback)


DEFAULT_SUPPORT_FREQUENCY: SupportFrequency = SupportFrequency.NORMAL
ALL_SUPPORT_FREQUENCIES: tuple[SupportFrequency, ...] = (
    SupportFrequency.LOW,
    SupportFrequency.NORMAL,
    SupportFrequency.HIGH,
)

_SUPPORT_FREQ_LABELS_JA: dict[SupportFrequency, str] = {
    SupportFrequency.LOW: "控えめ",
    SupportFrequency.NORMAL: "標準",
    SupportFrequency.HIGH: "手厚い",
}

_SUPPORT_FREQ_SUMMARIES_JA: dict[SupportFrequency, str] = {
    SupportFrequency.LOW: "控えめ：重要局面のみ解説・大きな悪手で停止",
    SupportFrequency.NORMAL: "標準：要所で解説・明らかな悪手で停止",
    SupportFrequency.HIGH: "手厚い：毎手解説＋方針先回り・細かく助言",
}

_SUPPORT_FREQ_RAW_MAP: dict[str, SupportFrequency] = {
    "low": SupportFrequency.LOW,
    "控えめ": SupportFrequency.LOW,
    "ひかえめ": SupportFrequency.LOW,
    "normal": SupportFrequency.NORMAL,
    "標準": SupportFrequency.NORMAL,
    "ひょうじゅん": SupportFrequency.NORMAL,
    "high": SupportFrequency.HIGH,
    "手厚い": SupportFrequency.HIGH,
    "てあつい": SupportFrequency.HIGH,
}


@dataclass(frozen=True)
class SupportPolicy:
    """サポート頻度ごとの 4 観点しきい値・動作ポリシー (CN-COACH-006)."""

    frequency: SupportFrequency
    blunder_drop_cp: int
    chance_gain_cp: int | None
    commentary_mode: BotCommentaryMode
    proactive_strategy_hint: bool
    blunder_on_mate: bool = True

    def to_dict(self) -> dict[str, object]:
        """JSON 互換辞書へ変換する."""
        return {
            "frequency": self.frequency.value,
            "frequency_ja": self.frequency.display_ja,
            "blunder_drop_cp": self.blunder_drop_cp,
            "blunder_on_mate": self.blunder_on_mate,
            "chance_gain_cp": self.chance_gain_cp,
            "commentary_mode": self.commentary_mode.value,
            "commentary_mode_ja": self.commentary_mode.display_ja,
            "proactive_strategy_hint": self.proactive_strategy_hint,
        }


SUPPORT_POLICIES: Mapping[SupportFrequency, SupportPolicy] = {
    SupportFrequency.LOW: SupportPolicy(
        frequency=SupportFrequency.LOW,
        blunder_drop_cp=600,
        chance_gain_cp=None,
        commentary_mode=BotCommentaryMode.CRITICAL_ONLY,
        proactive_strategy_hint=False,
        blunder_on_mate=True,
    ),
    SupportFrequency.NORMAL: SupportPolicy(
        frequency=SupportFrequency.NORMAL,
        blunder_drop_cp=400,
        chance_gain_cp=400,
        commentary_mode=BotCommentaryMode.KEY_MOMENTS,
        proactive_strategy_hint=False,
        blunder_on_mate=True,
    ),
    SupportFrequency.HIGH: SupportPolicy(
        frequency=SupportFrequency.HIGH,
        blunder_drop_cp=250,
        chance_gain_cp=250,
        commentary_mode=BotCommentaryMode.EVERY_MOVE,
        proactive_strategy_hint=True,
        blunder_on_mate=True,
    ),
}


def get_support_policy(frequency: SupportFrequency | str) -> SupportPolicy:
    """指定サポート頻度に対応する `SupportPolicy` を返す."""
    resolved = SupportFrequency.from_raw(frequency, default=DEFAULT_SUPPORT_FREQUENCY)
    return SUPPORT_POLICIES[resolved]


class HintStage(IntEnum):
    """段階ヒントの開示段階 (CN-COACH-004, CN-COACH-INV-004).

    強さや難易度と誤解されるレベル表記（Lv 等）は一切使用しない。
    """

    OFF = 0
    STRATEGY = 1
    PIECE = 2
    ARROW = 3

    @property
    def code(self) -> str:
        """MCP ペイロード等で用いる機械可読コードを返す."""
        return _HINT_STAGE_CODES[self]

    @property
    def label_ja(self) -> str:
        """段階名の日本語表記（レベル表記なし）を返す."""
        return _HINT_STAGE_LABELS_JA[self]

    @property
    def dots(self) -> str:
        """段階ドット表記（○○○〜●●●）を返す."""
        return _HINT_STAGE_DOTS[self]

    @property
    def button_label_ja(self) -> str:
        """アクションボタン向けの日本語＋ドット表記を返す."""
        return f"{self.label_ja} {self.dots}"

    def next_stage(self) -> HintStage:
        """次の開示段階へ循環遷移する（OFF → STRATEGY → PIECE → ARROW → OFF）."""
        return HintStage((int(self) + 1) % 4)

    @classmethod
    def from_raw(cls, raw: object, *, default: HintStage | None = None) -> HintStage:
        """任意入力から `HintStage` を安全に復元する."""
        fallback = default if default is not None else cls.OFF
        if isinstance(raw, cls):
            return raw
        if isinstance(raw, int) and not isinstance(raw, bool):
            try:
                return cls(raw)
            except ValueError:
                return fallback
        if isinstance(raw, str):
            normalized = raw.strip().lower()
            return _HINT_STAGE_RAW_MAP.get(normalized, fallback)
        return fallback


_HINT_STAGE_CODES: dict[HintStage, str] = {
    HintStage.OFF: "off",
    HintStage.STRATEGY: "strategy",
    HintStage.PIECE: "piece",
    HintStage.ARROW: "arrow",
}

_HINT_STAGE_LABELS_JA: dict[HintStage, str] = {
    HintStage.OFF: "ヒント",
    HintStage.STRATEGY: "方針",
    HintStage.PIECE: "駒",
    HintStage.ARROW: "矢印",
}

_HINT_STAGE_DOTS: dict[HintStage, str] = {
    HintStage.OFF: "○○○",
    HintStage.STRATEGY: "●○○",
    HintStage.PIECE: "●●○",
    HintStage.ARROW: "●●●",
}

_HINT_STAGE_RAW_MAP: dict[str, HintStage] = {
    "0": HintStage.OFF,
    "off": HintStage.OFF,
    "ヒント": HintStage.OFF,
    "1": HintStage.STRATEGY,
    "strategy": HintStage.STRATEGY,
    "方針": HintStage.STRATEGY,
    "2": HintStage.PIECE,
    "piece": HintStage.PIECE,
    "駒": HintStage.PIECE,
    "3": HintStage.ARROW,
    "arrow": HintStage.ARROW,
    "矢印": HintStage.ARROW,
}


class CandidateCategory(StrEnum):
    """ヒント候補手の戦術分類（攻め／守り） (CN-COACH-004)."""

    OFFENSE = "offense"
    DEFENSE = "defense"

    @property
    def display_ja(self) -> str:
        """日本語表示名を返す."""
        return "攻め" if self is CandidateCategory.OFFENSE else "守り"


class OverlayRole(StrEnum):
    """将棋盤オーバーレイの意味ロール（UI 側トークンへマップされる）."""

    OFFENSE = "offense"
    DEFENSE = "defense"
    DANGER = "danger"
    CHANCE = "chance"


class HighlightKind(StrEnum):
    """終局振り返りの重要局面種別 (CN-COACH-009)."""

    BLUNDER_AVOIDED = "blunder_avoided"
    BLUNDER_PLAYED = "blunder_played"
    CHANCE = "chance"
    GREAT_MOVE = "great_move"
    TURNING_POINT = "turning_point"

    @property
    def display_ja(self) -> str:
        """日本語表示名を返す."""
        return _HIGHLIGHT_KIND_LABELS_JA[self]


_HIGHLIGHT_KIND_LABELS_JA: dict[HighlightKind, str] = {
    HighlightKind.BLUNDER_AVOIDED: "ちょっと待った回避",
    HighlightKind.BLUNDER_PLAYED: "大きな分岐点",
    HighlightKind.CHANCE: "チャンス到来",
    HighlightKind.GREAT_MOVE: "好手",
    HighlightKind.TURNING_POINT: "形勢転換",
}

_HIGHLIGHT_KIND_BASE_PRIORITY: dict[HighlightKind, int] = {
    HighlightKind.BLUNDER_AVOIDED: 320,
    HighlightKind.CHANCE: 260,
    HighlightKind.BLUNDER_PLAYED: 230,
    HighlightKind.GREAT_MOVE: 200,
    HighlightKind.TURNING_POINT: 150,
}


@dataclass(frozen=True)
class BoardHighlight:
    """将棋盤のマス強調オーバーレイ用値オブジェクト."""

    square: Square
    role: OverlayRole

    def to_dict(self) -> dict[str, object]:
        """JSON 互換辞書へ変換する."""
        return {
            "square_usi": self.square.to_usi(),
            "square_ja": self.square.to_ja(),
            "role": self.role.value,
        }


@dataclass(frozen=True)
class BoardArrow:
    """将棋盤の矢印オーバーレイ用値オブジェクト.

    持ち駒の打ち手では `from_square=None`, `drop_piece=<駒種>` となる。
    `CN-COACH-INV-005` 遵守のため、固定の原因ラベル文字列フィールドは持たせない。
    """

    to_square: Square
    role: OverlayRole
    from_square: Square | None = None
    drop_piece: PieceType | None = None
    dashed: bool = False

    def __post_init__(self) -> None:
        if self.from_square is not None and self.from_square == self.to_square:
            raise ValueError("矢印の始点と終点に同一マスは指定できません。")

    def to_dict(self) -> dict[str, object]:
        """JSON 互換辞書へ変換する."""
        return {
            "from_square_usi": self.from_square.to_usi() if self.from_square is not None else None,
            "from_square_ja": self.from_square.to_ja() if self.from_square is not None else None,
            "to_square_usi": self.to_square.to_usi(),
            "to_square_ja": self.to_square.to_ja(),
            "drop_piece": self.drop_piece.value if self.drop_piece is not None else None,
            "role": self.role.value,
            "dashed": self.dashed,
        }


@dataclass(frozen=True)
class HintCandidate:
    """攻め／守り分類済みのヒント候補手."""

    rank: int
    move_usi: str
    move_ja: str
    category: CandidateCategory
    score_cp: int | None
    mate_plies: int | None
    pv: tuple[str, ...] = ()
    pv_ja: tuple[str, ...] = ()
    from_square: Square | None = None
    to_square: Square | None = None
    drop_piece: PieceType | None = None
    area_hint_ja: str = ""
    strategy_summary_ja: str = ""
    offense_score: int = 0
    defense_score: int = 0

    def to_dict(self) -> dict[str, object]:
        """`ARROW` 段階でのみ開示される候補詳細を JSON 互換辞書へ変換する."""
        return {
            "rank": self.rank,
            "move_usi": self.move_usi,
            "move_ja": self.move_ja,
            "category": self.category.value,
            "category_ja": self.category.display_ja,
            "score_cp": self.score_cp,
            "mate_plies": self.mate_plies,
            "pv": list(self.pv),
            "pv_ja": list(self.pv_ja),
            "area_hint_ja": self.area_hint_ja,
        }


@dataclass(frozen=True)
class StagedHint:
    """段階ヒントマスク適用後の開示データ (CN-COACH-004, CN-COACH-INV-004).

    - `OFF`: すべて空
    - `STRATEGY`: `categories`, `area_hints_ja`, `summary_ja` のみ（マス・矢印・具体手・PV は空）
    - `PIECE`: 上記＋`highlights`（移動元または打ち先）＋`piece_hints_ja`（矢印・具体手・PV は空）
    - `ARROW`: 矢印・候補手・読み筋を全開示
    """

    stage: HintStage
    available: bool = True
    summary_ja: str = ""
    categories: tuple[CandidateCategory, ...] = ()
    area_hints_ja: tuple[str, ...] = ()
    piece_hints_ja: tuple[str, ...] = ()
    highlights: tuple[BoardHighlight, ...] = ()
    arrows: tuple[BoardArrow, ...] = ()
    candidates: tuple[HintCandidate, ...] = ()

    @classmethod
    def empty(cls, *, available: bool = True) -> StagedHint:
        """未表示（`HintStage.OFF`）状態の空ヒントを返す."""
        return cls(stage=HintStage.OFF, available=available)

    def to_dict(self) -> dict[str, object]:
        """段階に応じたマスク済み JSON 互換辞書へ変換する (CN-COACH-INV-004)."""
        base: dict[str, object] = {
            "stage": self.stage.code,
            "stage_label_ja": self.stage.label_ja,
            "stage_dots": self.stage.dots,
            "available": self.available,
            "summary_ja": self.summary_ja,
        }
        if self.stage is HintStage.OFF:
            return base

        base["categories"] = [c.value for c in self.categories]
        base["categories_ja"] = [c.display_ja for c in self.categories]
        base["area_hints_ja"] = list(self.area_hints_ja)

        if self.stage is HintStage.STRATEGY:
            return base

        base["piece_hints_ja"] = list(self.piece_hints_ja)
        base["highlights"] = [h.to_dict() for h in self.highlights]

        if self.stage is HintStage.PIECE:
            return base

        base["arrows"] = [a.to_dict() for a in self.arrows]
        base["candidates"] = [c.to_dict() for c in self.candidates]
        return base


@dataclass(frozen=True)
class BlunderWarning:
    """「ちょっと待った！」保留時の事実データ (CN-COACH-005, CN-COACH-INV-005).

    固定の原因ラベル（「タダ取り！」等）は一切含めず、検証済みの事実データと
    相手最善応手の行き先を示す赤矢印／赤ハイライトのみを保持する。
    """

    played_move_usi: str
    played_move_ja: str
    score_before_cp: int | None
    score_after_cp: int | None
    score_drop_cp: int
    is_mated: bool
    mate_in_plies: int | None = None
    opp_best_usi: str | None = None
    opp_best_ja: str | None = None
    opp_to_square: Square | None = None
    pv: tuple[str, ...] = ()
    pv_ja: tuple[str, ...] = ()
    arrow: BoardArrow | None = None
    highlight: BoardHighlight | None = None
    summary_ja: str = ""

    def to_dict(self) -> dict[str, object]:
        """MCP ペイロード等で用いる JSON 互換辞書へ変換する."""
        return {
            "played_move_usi": self.played_move_usi,
            "played_move_ja": self.played_move_ja,
            "score_before_cp": self.score_before_cp,
            "score_after_cp": self.score_after_cp,
            "score_drop_cp": self.score_drop_cp,
            "is_mated": self.is_mated,
            "mate_in_plies": self.mate_in_plies,
            "opp_best_usi": self.opp_best_usi,
            "opp_best_ja": self.opp_best_ja,
            "opp_to_square_usi": (
                self.opp_to_square.to_usi() if self.opp_to_square is not None else None
            ),
            "opp_to_square_ja": (
                self.opp_to_square.to_ja() if self.opp_to_square is not None else None
            ),
            "pv": list(self.pv),
            "pv_ja": list(self.pv_ja),
            "arrow": self.arrow.to_dict() if self.arrow is not None else None,
            "highlight": self.highlight.to_dict() if self.highlight is not None else None,
            "summary_ja": self.summary_ja,
        }


@dataclass(frozen=True)
class ChanceNotice:
    """「チャンス到来！」検知時の事実データ (CN-COACH-006).

    ネタバレ防止のため、具体的な答えの指し手は含めず好機発生の事実のみを保持する。
    """

    score_before_cp: int | None
    score_after_cp: int | None
    score_gain_cp: int
    is_mate_chance: bool = False
    mate_in_plies: int | None = None
    has_check_opportunity: bool = False
    has_fork_opportunity: bool = False
    trigger_move_usi: str | None = None
    trigger_move_ja: str | None = None
    summary_ja: str = ""

    def to_dict(self) -> dict[str, object]:
        """JSON 互換辞書へ変換する."""
        return {
            "score_before_cp": self.score_before_cp,
            "score_after_cp": self.score_after_cp,
            "score_gain_cp": self.score_gain_cp,
            "is_mate_chance": self.is_mate_chance,
            "mate_in_plies": self.mate_in_plies,
            "has_check_opportunity": self.has_check_opportunity,
            "has_fork_opportunity": self.has_fork_opportunity,
            "trigger_move_usi": self.trigger_move_usi,
            "trigger_move_ja": self.trigger_move_ja,
            "summary_ja": self.summary_ja,
        }


@dataclass(frozen=True)
class CoachingHighlightPoint:
    """終局後に振り返る重要局面 1 件の記録 (CN-COACH-009)."""

    move_index: int
    kind: HighlightKind
    summary_ja: str
    move_usi: str | None = None
    move_ja: str | None = None
    score_swing_cp: int = 0
    importance: int = 0

    def __post_init__(self) -> None:
        if self.move_index < 0:
            raise ValueError(f"move_index は 0 以上である必要があります: {self.move_index}")

    def to_dict(self) -> dict[str, object]:
        """JSON 互換辞書へ変換する."""
        return {
            "move_index": self.move_index,
            "kind": self.kind.value,
            "kind_ja": self.kind.display_ja,
            "summary_ja": self.summary_ja,
            "move_usi": self.move_usi,
            "move_ja": self.move_ja,
            "score_swing_cp": self.score_swing_cp,
        }


@dataclass(frozen=True)
class CoachingStats:
    """1 対局中のコーチング利用統計（成長サマリ用） (CN-COACH-009)."""

    hint_count: int = 0
    blunder_warnings_count: int = 0
    blunder_avoided_count: int = 0
    undo_count: int = 0
    proxy_move_count: int = 0
    chance_count: int = 0

    def with_increment(
        self,
        *,
        hint: int = 0,
        blunder_warning: int = 0,
        blunder_avoided: int = 0,
        undo: int = 0,
        proxy_move: int = 0,
        chance: int = 0,
    ) -> CoachingStats:
        """指定カウンタを加算した新しい `CoachingStats` を返す."""
        return CoachingStats(
            hint_count=max(0, self.hint_count + hint),
            blunder_warnings_count=max(0, self.blunder_warnings_count + blunder_warning),
            blunder_avoided_count=max(0, self.blunder_avoided_count + blunder_avoided),
            undo_count=max(0, self.undo_count + undo),
            proxy_move_count=max(0, self.proxy_move_count + proxy_move),
            chance_count=max(0, self.chance_count + chance),
        )

    def to_dict(self) -> dict[str, int]:
        """JSON 互換辞書へ変換する."""
        return {
            "hint_count": self.hint_count,
            "blunder_warnings_count": self.blunder_warnings_count,
            "blunder_avoided_count": self.blunder_avoided_count,
            "undo_count": self.undo_count,
            "proxy_move_count": self.proxy_move_count,
            "chance_count": self.chance_count,
        }


def _chebyshev_distance(a: Square, b: Square) -> int:
    """2 マス間のチェビシェフ距離（王の移動歩数）を返す."""
    return max(abs(a.file - b.file), abs(a.rank - b.rank))


def _squares_within_radius(center: Square, radius: int) -> tuple[Square, ...]:
    """指定マスからチェビシェフ距離 `radius` 以内の盤内マス一覧を返す."""
    squares: list[Square] = []
    for f in range(max(1, center.file - radius), min(9, center.file + radius) + 1):
        for r in range(max(1, center.rank - radius), min(9, center.rank + radius) + 1):
            squares.append(Square(file=f, rank=r))
    return tuple(squares)


def _piece_value(piece: Piece) -> int:
    """駒の簡易価値（成駒ボーナス含む）を返す."""
    base = _PIECE_VALUES[piece.piece_type]
    if piece.promoted:
        if piece.piece_type in (
            PieceType.PAWN,
            PieceType.LANCE,
            PieceType.KNIGHT,
            PieceType.SILVER,
        ):
            return max(base, 550)
        return base + 250
    return base


def _effective_score_cp(
    score_cp: int | None,
    mate_plies: int | None,
    *,
    invert: bool = False,
) -> int | None:
    """手番視点の評価値または詰み手数を比較用の centipawn スケールへ正規化する."""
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
    max_plies: int = DEFAULT_SHORT_PV_LENGTH,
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


def _count_zone_attacks(position: Position, zone: Sequence[Square], by_turn: Turn) -> int:
    """指定ゾーン内マスへの `by_turn` 側の利き総数を数える."""
    total = 0
    for sq in zone:
        total += len(list_attackers(position.board, sq, by_turn))
    return total


def _build_abstract_area_hint(
    position: Position,
    move: Move,
    category: CandidateCategory,
) -> tuple[str, str]:
    """具体マス座標を一切含まない抽象エリアと方針要約文を生成する (CN-COACH-INV-004)."""
    turn = position.turn
    opp = turn.opponent
    own_king = position.board.find_king(turn)
    opp_king = position.board.find_king(opp)
    to_sq = move.to_square

    if opp_king is not None and _chebyshev_distance(to_sq, opp_king) <= 2:
        area = "相手玉のまわり"
    elif own_king is not None and _chebyshev_distance(to_sq, own_king) <= 2:
        area = "自玉のまわり"
    elif to_sq.file >= 7:
        area = "左サイド（7〜9筋あたり）" if turn is Turn.SENTE else "7〜9筋あたり"
    elif to_sq.file <= 3:
        area = "右サイド（1〜3筋あたり）" if turn is Turn.SENTE else "1〜3筋あたり"
    else:
        area = "中央（4〜6筋あたり）"

    if category is CandidateCategory.OFFENSE:
        strategy = f"{area}から攻めの形を作る方針"
    else:
        strategy = f"{area}の守りを整える方針"
    return area, strategy


def _category_to_overlay_role(category: CandidateCategory) -> OverlayRole:
    return OverlayRole.OFFENSE if category is CandidateCategory.OFFENSE else OverlayRole.DEFENSE


def _select_representative_candidates(
    candidates: Sequence[HintCandidate],
) -> tuple[HintCandidate, ...]:
    """段階ヒント表示用の代表候補（最大 2 手）を選ぶ.

    攻め・守りの双方が含まれていれば各カテゴリの最上位 1 手ずつを選び、
    一方に偏っている場合は無理に 2 色にせず同一カテゴリの上位最大 2 手を返す。
    """
    if not candidates:
        return ()

    first_offense = next(
        (c for c in candidates if c.category is CandidateCategory.OFFENSE),
        None,
    )
    first_defense = next(
        (c for c in candidates if c.category is CandidateCategory.DEFENSE),
        None,
    )
    if first_offense is not None and first_defense is not None:
        pair = sorted((first_offense, first_defense), key=lambda c: c.rank)
        return tuple(pair)

    return tuple(candidates[:2])


def _detect_fork_opportunity(next_position: Position, move: Move, mover: Turn) -> bool:
    """適用後局面で動かした／打った駒が価値ある敵駒 2 枚以上へ同時当たり（両取り）になっているか."""
    opp = mover.opponent
    attacked_squares = list_piece_attack_squares(
        next_position.board,
        move.to_square,
        include_friendly_occupied=False,
    )
    valuable_targets: list[Piece] = []
    for sq in attacked_squares:
        target = next_position.board.get(sq)
        if target is None or target.owner is not opp:
            continue
        if target.piece_type is PieceType.PAWN and not target.promoted:
            continue
        valuable_targets.append(target)

    if len(valuable_targets) < 2:
        return False

    # 少なくとも 1 枚が玉（王手両取り）または金銀・大駒以上の価値ある駒であること
    return any(_piece_value(p) >= 500 for p in valuable_targets)


class CoachingAnalyzer:
    """コーチングモードの局面解析・候補分類・段階マスク・悪手/好機判定・振り返り抽出器.

    `EngineAnalyzer` は任意で DI でき、`EngineAnalysisResult` を直接渡す純粋メソッドにより
    決定論的かつ高速に単体テストできる。
    """

    def __init__(self, engine_analyzer: EngineAnalyzer | None = None) -> None:
        self._engine_analyzer = engine_analyzer

    def analyze_position(
        self,
        position: Position,
        *,
        strength_level: StrengthLevel = DEFAULT_STRENGTH_LEVEL,
        multi_pv: int = 3,
        movetime_ms: int | None = None,
        timeout_sec: float = DEFAULT_ANALYSIS_TIMEOUT_SEC,
    ) -> EngineAnalysisResult:
        """DI された `EngineAnalyzer` を用いて読み取り専用 MultiPV 解析を行う."""
        if self._engine_analyzer is None:
            return EngineAnalysisResult(
                available=False,
                strength_level=strength_level,
                error_code="analyzer_not_configured",
                error_message="コーチング解析用のエンジンアナライザが未設定です。",
            )
        return self._engine_analyzer.analyze(
            position,
            strength_level=strength_level,
            multi_pv=multi_pv,
            movetime_ms=movetime_ms,
            timeout_sec=timeout_sec,
        )

    def classify_candidates(
        self,
        position: Position,
        analysis: EngineAnalysisResult,
        *,
        max_score_gap_cp: int = DEFAULT_HINT_SCORE_GAP_CP,
        max_candidates: int = 3,
    ) -> tuple[HintCandidate, ...]:
        """MultiPV 上位候補手を盤面・利き特徴から「攻め」「守り」へ分類する (CN-COACH-004).

        全候補が一方に偏っている局面では無理に 2 色へ振り分けず自然な分類に留める。
        """
        if not analysis.available or not analysis.candidates or max_candidates <= 0:
            return ()

        legal_map: dict[str, Move] = {m.to_usi(): m for m in generate_legal_moves(position)}
        valid_pairs: list[tuple[CandidateMove, Move]] = []
        seen_usi: set[str] = set()
        for cand in analysis.candidates:
            move = legal_map.get(cand.move_usi)
            if move is None or cand.move_usi in seen_usi:
                continue
            seen_usi.add(cand.move_usi)
            valid_pairs.append((cand, move))

        if not valid_pairs:
            return ()

        best_cand = valid_pairs[0][0]
        best_eff = _effective_score_cp(best_cand.score_cp, best_cand.mate_plies)

        filtered: list[tuple[CandidateMove, Move]] = []
        for idx, (cand, move) in enumerate(valid_pairs):
            if idx > 0 and best_eff is not None:
                cand_eff = _effective_score_cp(cand.score_cp, cand.mate_plies)
                if cand_eff is not None and (best_eff - cand_eff) > max_score_gap_cp:
                    continue
            filtered.append((cand, move))
            if len(filtered) >= max_candidates:
                break

        classified: list[HintCandidate] = []
        for rank_idx, (cand, move) in enumerate(filtered, start=1):
            offense_score, defense_score, category = self._score_move_category(position, move)
            next_pos = apply_move(position, move)
            move_ja = cand.move_ja or format_move_ja(move, next_pos)
            raw_pv = cand.pv[:DEFAULT_SHORT_PV_LENGTH] if cand.pv else (move.to_usi(),)
            pv_tokens, pv_ja = _sanitize_pv_and_format_ja(
                position, raw_pv, max_plies=DEFAULT_SHORT_PV_LENGTH
            )
            if not pv_tokens:
                pv_tokens, pv_ja = _sanitize_pv_and_format_ja(
                    position, (move.to_usi(),), max_plies=1
                )
            area_hint_ja, strategy_summary_ja = _build_abstract_area_hint(position, move, category)
            classified.append(
                HintCandidate(
                    rank=rank_idx,
                    move_usi=move.to_usi(),
                    move_ja=move_ja,
                    category=category,
                    score_cp=cand.score_cp,
                    mate_plies=cand.mate_plies,
                    pv=pv_tokens,
                    pv_ja=pv_ja,
                    from_square=move.from_square,
                    to_square=move.to_square,
                    drop_piece=move.drop_piece,
                    area_hint_ja=area_hint_ja,
                    strategy_summary_ja=strategy_summary_ja,
                    offense_score=offense_score,
                    defense_score=defense_score,
                )
            )
        return tuple(classified)

    def _score_move_category(
        self,
        position: Position,
        move: Move,
    ) -> tuple[int, int, CandidateCategory]:
        """1 手の攻め／守りスコアとカテゴリを `domain/rules.py` の利き情報から算出する."""
        turn = position.turn
        opp = turn.opponent
        board = position.board
        own_king = board.find_king(turn)
        opp_king = board.find_king(opp)
        next_pos = apply_move(position, move)
        next_board = next_pos.board

        offense = 0
        defense = 0

        # 1. 王手対応（着手前に自玉へ王手がかかっていたら守り寄り）
        if is_in_check(board, turn):
            defense += 5

        # 2. 相手玉への王手
        if is_in_check(next_board, opp):
            offense += 5

        # 3. 駒取りの評価（自玉近傍の脅威排除か、攻めの駒取りか）
        captured = board.get(move.to_square)
        if captured is not None and captured.owner is opp:
            val = _piece_value(captured)
            near_own_king = (
                own_king is not None and _chebyshev_distance(move.to_square, own_king) <= 2
            )
            if near_own_king:
                defense += 4
                offense += 1
            else:
                offense += 4 if val >= 500 else 3

        # 4. 成り
        if move.promote:
            offense += 3

        # 5. 敵玉周辺への利き増加・接近
        if opp_king is not None:
            opp_zone = _squares_within_radius(opp_king, 2)
            before_opp_atk = _count_zone_attacks(position, opp_zone, turn)
            after_opp_atk = _count_zone_attacks(next_pos, opp_zone, turn)
            delta_opp_atk = after_opp_atk - before_opp_atk
            if delta_opp_atk > 0:
                offense += min(4, 1 + delta_opp_atk)
            if _chebyshev_distance(move.to_square, opp_king) <= 2:
                offense += 2

        # 6. 自玉周辺の守り強化・相手利き遮断
        if own_king is not None:
            next_own_king = next_board.find_king(turn) or own_king
            own_zone_before = _squares_within_radius(own_king, 2)
            own_zone_after = _squares_within_radius(next_own_king, 2)

            before_own_def = _count_zone_attacks(position, own_zone_before, turn)
            after_own_def = _count_zone_attacks(next_pos, own_zone_after, turn)
            if after_own_def > before_own_def:
                defense += min(4, 1 + (after_own_def - before_own_def))

            before_opp_threat = _count_zone_attacks(position, own_zone_before, opp)
            after_opp_threat = _count_zone_attacks(next_pos, own_zone_after, opp)
            if after_opp_threat < before_opp_threat:
                defense += min(5, 2 + (before_opp_threat - after_opp_threat))

        # 7. 移動駒・打ち駒固有の特徴
        if move.from_square is not None:
            moving_piece = board.get(move.from_square)
            if moving_piece is not None:
                # 自玉の移動（囲い・早逃げ）
                if moving_piece.piece_type is PieceType.KING:
                    defense += 4

                # 狙われていた自駒の退避
                opp_attackers_before = list_attackers(board, move.from_square, opp)
                own_defenders_before = list_attackers(board, move.from_square, turn)
                if opp_attackers_before and len(opp_attackers_before) >= len(own_defenders_before):
                    opp_attackers_after = list_attackers(next_board, move.to_square, opp)
                    own_defenders_after = list_attackers(next_board, move.to_square, turn)
                    if not opp_attackers_after or len(own_defenders_after) >= len(
                        opp_attackers_after
                    ):
                        defense += 3

                # 攻め駒の前進 / 自陣での引き・固め
                forward_delta = (
                    move.from_square.rank - move.to_square.rank
                    if turn is Turn.SENTE
                    else move.to_square.rank - move.from_square.rank
                )
                if forward_delta > 0:
                    if move.to_square.is_promotion_zone(turn):
                        offense += 2
                    elif (turn is Turn.SENTE and move.to_square.rank <= 6) or (
                        turn is Turn.GOTE and move.to_square.rank >= 4
                    ):
                        offense += 1
                elif (
                    forward_delta <= 0
                    and own_king is not None
                    and (_chebyshev_distance(move.to_square, own_king) <= 2)
                ):
                    defense += 2
        else:
            # 持ち駒打ち: 敵陣なら攻め寄り、自玉近傍・自陣なら守り寄り
            if move.to_square.is_promotion_zone(turn):
                offense += 2
            elif own_king is not None and _chebyshev_distance(move.to_square, own_king) <= 2:
                defense += 3
            elif (turn is Turn.SENTE and move.to_square.rank >= 7) or (
                turn is Turn.GOTE and move.to_square.rank <= 3
            ):
                defense += 2

        # 8. 移動先からの新たな敵駒攻撃・味方駒への紐付け
        attacked_after = list_piece_attack_squares(
            next_board,
            move.to_square,
            include_friendly_occupied=True,
        )
        enemy_targets = 0
        supported_threatened_allies = 0
        for sq in attacked_after:
            occ = next_board.get(sq)
            if occ is None:
                continue
            if occ.owner is opp:
                enemy_targets += 1
            elif occ.owner is turn and sq != move.to_square:
                # 以前から相手利きがあり防衛不足だった自駒に紐を付けた場合
                opp_cnt = len(list_attackers(board, sq, opp))
                own_cnt_before = len(list_attackers(board, sq, turn))
                if opp_cnt > 0 and own_cnt_before < opp_cnt:
                    supported_threatened_allies += 1

        if enemy_targets >= 2:
            offense += 3
        elif enemy_targets == 1:
            offense += 1
        if supported_threatened_allies > 0:
            defense += 3

        # 9. 最終カテゴリ決定（偏り局面でも無理に2色にしない）
        if defense > offense:
            category = CandidateCategory.DEFENSE
        elif offense > defense:
            category = CandidateCategory.OFFENSE
        else:
            # 同点時は自玉近傍かつ自陣なら守り、それ以外は攻め
            in_own_camp = (
                move.to_square.rank >= 7 if turn is Turn.SENTE else move.to_square.rank <= 3
            )
            near_own_king = (
                own_king is not None and _chebyshev_distance(move.to_square, own_king) <= 2
            )
            category = (
                CandidateCategory.DEFENSE
                if (in_own_camp and near_own_king)
                else CandidateCategory.OFFENSE
            )
        return offense, defense, category

    def build_staged_hint(
        self,
        position: Position,
        analysis: EngineAnalysisResult,
        stage: HintStage,
        *,
        classified: Sequence[HintCandidate] | None = None,
    ) -> StagedHint:
        """1 回の MultiPV 解析結果から指定 `HintStage` に応じたマスク済みヒントを生成する.

        `CN-COACH-INV-004` を厳守し、`STRATEGY` / `PIECE` 段階では移動先マス・具体手・PV・矢印を
        構造的に一切出力しない。
        """
        if stage is HintStage.OFF:
            return StagedHint.empty(available=analysis.available)

        if not analysis.available:
            return StagedHint(
                stage=stage,
                available=False,
                summary_ja="現在ヒントを算出できませんでした。",
            )

        all_candidates = (
            tuple(classified)
            if classified is not None
            else self.classify_candidates(position, analysis)
        )
        selected = _select_representative_candidates(all_candidates)
        if not selected:
            return StagedHint(
                stage=stage,
                available=False,
                summary_ja="候補手が見つかりませんでした。",
            )

        categories = tuple(dict.fromkeys(c.category for c in selected))
        area_hints = tuple(dict.fromkeys(c.area_hint_ja for c in selected if c.area_hint_ja))

        if stage is HintStage.STRATEGY:
            return StagedHint(
                stage=HintStage.STRATEGY,
                available=True,
                summary_ja=self._format_strategy_summary(selected),
                categories=categories,
                area_hints_ja=area_hints,
                piece_hints_ja=(),
                highlights=(),
                arrows=(),
                candidates=(),
            )

        if stage is HintStage.PIECE:
            highlights: list[BoardHighlight] = []
            seen_squares: set[Square] = set()
            piece_hints: list[str] = []
            for cand in selected:
                role = _category_to_overlay_role(cand.category)
                if cand.from_square is not None:
                    # 盤上移動: 移動元マスのみ強調（移動先マスは絶対に伏せる）
                    if cand.from_square not in seen_squares:
                        seen_squares.add(cand.from_square)
                        highlights.append(BoardHighlight(square=cand.from_square, role=role))
                    piece = position.board.get(cand.from_square)
                    piece_name = piece.kanji if piece is not None else "駒"
                    hint_text = (
                        f"{cand.from_square.to_ja()}の{piece_name}を動かす手"
                        f"（{cand.category.display_ja}）"
                    )
                    if hint_text not in piece_hints:
                        piece_hints.append(hint_text)
                elif cand.drop_piece is not None and cand.to_square is not None:
                    # 打ち駒: 打ち先マスのみ強調し、駒種・具体指し手・PV は伏せる (CN-COACH-INV-004)
                    if cand.to_square not in seen_squares:
                        seen_squares.add(cand.to_square)
                        highlights.append(BoardHighlight(square=cand.to_square, role=role))
                    hint_text = f"持ち駒を打つ手（{cand.category.display_ja}）"
                    if hint_text not in piece_hints:
                        piece_hints.append(hint_text)

            summary = (
                " / ".join(piece_hints) + "が有力です。"
                if piece_hints
                else "強調されたマスに注目してみてください。"
            )
            return StagedHint(
                stage=HintStage.PIECE,
                available=True,
                summary_ja=summary,
                categories=categories,
                area_hints_ja=area_hints,
                piece_hints_ja=tuple(piece_hints),
                highlights=tuple(highlights),
                arrows=(),
                candidates=(),
            )

        # HintStage.ARROW: 攻め（青）／守り（緑）矢印＋具体的な指し手・短い読み筋を開示
        arrows: list[BoardArrow] = []
        arrow_highlights: list[BoardHighlight] = []
        seen_hl: set[Square] = set()
        for cand in selected:
            if cand.to_square is None:
                continue
            role = _category_to_overlay_role(cand.category)
            arrows.append(
                BoardArrow(
                    from_square=cand.from_square,
                    to_square=cand.to_square,
                    role=role,
                    drop_piece=cand.drop_piece,
                    dashed=False,
                )
            )
            if cand.to_square not in seen_hl:
                seen_hl.add(cand.to_square)
                arrow_highlights.append(BoardHighlight(square=cand.to_square, role=role))

        move_parts = [f"{c.category.display_ja}：{c.move_ja}" for c in selected]
        summary_arrow = " / ".join(move_parts)
        return StagedHint(
            stage=HintStage.ARROW,
            available=True,
            summary_ja=summary_arrow,
            categories=categories,
            area_hints_ja=area_hints,
            piece_hints_ja=(),
            highlights=tuple(arrow_highlights),
            arrows=tuple(arrows),
            candidates=selected,
        )

    @staticmethod
    def _format_strategy_summary(selected: Sequence[HintCandidate]) -> str:
        """具体マスを含まない方針段階の要約文を組み立てる."""
        parts: list[str] = []
        seen_keys: set[tuple[CandidateCategory, str]] = set()
        for cand in selected:
            key = (cand.category, cand.area_hint_ja)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            parts.append(f"{cand.category.display_ja}は{cand.area_hint_ja}")
        if not parts:
            return "盤面全体を見直して方針を組み立てましょう。"
        return "、".join(parts) + "に注目する方針が有力です。"

    def evaluate_blunder(
        self,
        position_before: Position,
        played_move: Move | str,
        analysis_before: EngineAnalysisResult,
        analysis_after: EngineAnalysisResult,
        support_frequency: SupportFrequency = DEFAULT_SUPPORT_FREQUENCY,
    ) -> BlunderWarning | None:
        """着手前後の評価値ロス・被詰みから「ちょっと待った！」保留判定を行う.

        - `analysis_before`: 人間手番（`position_before`）の解析結果（人間視点）
        - `analysis_after`: 人間着手後（相手手番 `position_after`）の解析結果（相手視点）
        - `CN-COACH-INV-005` 遵守: 赤矢印は相手最善応手の行き先のみとし、
          固定の原因ラベルは付与しない。
        """
        if not analysis_before.available or not analysis_after.available:
            return None
        if not analysis_before.candidates or not analysis_after.candidates:
            return None

        try:
            move = Move.from_usi(played_move) if isinstance(played_move, str) else played_move
            position_after = apply_move(position_before, move)
        except (InvalidUsiError, ShogiError, ValueError):
            return None

        before_best = analysis_before.candidates[0]
        opp_best = analysis_after.candidates[0]

        before_eff = _effective_score_cp(before_best.score_cp, before_best.mate_plies, invert=False)
        after_eff = _effective_score_cp(opp_best.score_cp, opp_best.mate_plies, invert=True)

        was_already_mated = before_best.mate_plies is not None and before_best.mate_plies < 0
        opp_has_mate = opp_best.mate_plies is not None and opp_best.mate_plies > 0
        newly_mated = opp_has_mate and not was_already_mated

        # 着手前の最善手そのものを指しており新規被詰みでもなければ探索揺らぎでの誤警告を防ぐ
        if (
            not newly_mated
            and analysis_before.best_move is not None
            and move.to_usi() == analysis_before.best_move
        ):
            return None

        score_drop_cp = 0
        if before_eff is not None and after_eff is not None:
            score_drop_cp = max(0, before_eff - after_eff)

        policy = get_support_policy(support_frequency)
        triggered = (policy.blunder_on_mate and newly_mated) or (
            score_drop_cp >= policy.blunder_drop_cp
        )
        if not triggered:
            return None

        played_move_ja = format_move_ja(move, position_after)
        opp_move: Move | None = None
        opp_best_usi: str | None = None
        opp_best_ja: str | None = None
        opp_to_square: Square | None = None
        arrow: BoardArrow | None = None
        highlight: BoardHighlight | None = None
        pv_tokens: tuple[str, ...] = ()
        pv_ja: tuple[str, ...] = ()

        try:
            parsed_opp = Move.from_usi(opp_best.move_usi)
            after_opp = apply_move(position_after, parsed_opp)
            opp_move = parsed_opp
            opp_best_usi = parsed_opp.to_usi()
            opp_best_ja = opp_best.move_ja or format_move_ja(parsed_opp, after_opp)
            opp_to_square = parsed_opp.to_square
            arrow = BoardArrow(
                from_square=parsed_opp.from_square,
                to_square=parsed_opp.to_square,
                role=OverlayRole.DANGER,
                drop_piece=parsed_opp.drop_piece,
                dashed=True,
            )
            highlight = BoardHighlight(square=parsed_opp.to_square, role=OverlayRole.DANGER)
        except (InvalidUsiError, ShogiError, ValueError):
            opp_move = None

        if opp_move is not None:
            raw_pv = opp_best.pv[:DEFAULT_SHORT_PV_LENGTH] if opp_best.pv else (opp_move.to_usi(),)
            pv_tokens, pv_ja = _sanitize_pv_and_format_ja(
                position_after, raw_pv, max_plies=DEFAULT_SHORT_PV_LENGTH
            )
            if not pv_tokens:
                pv_tokens, pv_ja = _sanitize_pv_and_format_ja(
                    position_after, (opp_move.to_usi(),), max_plies=1
                )

        score_after_human = -opp_best.score_cp if opp_best.score_cp is not None else None
        mate_in_plies = opp_best.mate_plies if newly_mated else None

        had_winning_mate = before_best.mate_plies is not None and before_best.mate_plies > 0
        still_has_winning_mate = opp_best.mate_plies is not None and opp_best.mate_plies < 0
        missed_winning_mate = had_winning_mate and not still_has_winning_mate

        # CN-COACH-INV-005: 固定の原因ラベルは付けず検証済みの事実のみを表す
        if newly_mated:
            summary_ja = "詰みが生じる危険な手です。"
        elif missed_winning_mate:
            summary_ja = "詰みを逃すなど、評価が大きく下がる手です。"
        else:
            summary_ja = f"評価が大きく下がる手です（-{score_drop_cp}点相当）。"

        return BlunderWarning(
            played_move_usi=move.to_usi(),
            played_move_ja=played_move_ja,
            score_before_cp=before_best.score_cp,
            score_after_cp=score_after_human,
            score_drop_cp=score_drop_cp,
            is_mated=newly_mated,
            mate_in_plies=mate_in_plies,
            opp_best_usi=opp_best_usi,
            opp_best_ja=opp_best_ja,
            opp_to_square=opp_to_square,
            pv=pv_tokens,
            pv_ja=pv_ja,
            arrow=arrow,
            highlight=highlight,
            summary_ja=summary_ja,
        )

    def evaluate_chance(
        self,
        position_after_bot: Position,
        analysis_before_bot: EngineAnalysisResult,
        analysis_after_bot: EngineAnalysisResult,
        support_frequency: SupportFrequency = DEFAULT_SUPPORT_FREQUENCY,
        *,
        bot_move: Move | str | None = None,
        bot_move_ja: str | None = None,
    ) -> ChanceNotice | None:
        """BOT 着手後の評価値急上昇・詰み・王手/両取り機会から「チャンス到来！」を判定する.

        - `SupportFrequency.LOW` ではポリシー通り常に `None` を返す (CN-COACH-006)。
        - `analysis_before_bot`: BOT 手番の解析結果（BOT 視点）
        - `analysis_after_bot`: BOT 着手後の人間手番（`position_after_bot`）解析結果（人間視点）
        """
        policy = get_support_policy(support_frequency)
        if policy.chance_gain_cp is None:
            return None
        if not analysis_before_bot.available or not analysis_after_bot.available:
            return None
        if not analysis_before_bot.candidates or not analysis_after_bot.candidates:
            return None

        before_bot_best = analysis_before_bot.candidates[0]
        after_human_best = analysis_after_bot.candidates[0]

        before_human_eff = _effective_score_cp(
            before_bot_best.score_cp, before_bot_best.mate_plies, invert=True
        )
        after_human_eff = _effective_score_cp(
            after_human_best.score_cp, after_human_best.mate_plies, invert=False
        )

        was_already_winning_mate = (
            before_bot_best.mate_plies is not None and before_bot_best.mate_plies < 0
        )
        human_has_mate = after_human_best.mate_plies is not None and after_human_best.mate_plies > 0
        is_mate_chance = human_has_mate and not was_already_winning_mate

        score_gain_cp = 0
        if before_human_eff is not None and after_human_eff is not None:
            score_gain_cp = max(0, after_human_eff - before_human_eff)

        has_check_opportunity = False
        has_fork_opportunity = False
        try:
            best_human_move = Move.from_usi(after_human_best.move_usi)
            after_best = apply_move(position_after_bot, best_human_move)
            has_check_opportunity = is_in_check(after_best.board, position_after_bot.turn.opponent)
            has_fork_opportunity = _detect_fork_opportunity(
                after_best, best_human_move, position_after_bot.turn
            )
        except (InvalidUsiError, ShogiError, ValueError):
            pass

        tactical_trigger = (
            has_fork_opportunity
            and after_human_eff is not None
            and after_human_eff >= 150
            and score_gain_cp >= max(150, policy.chance_gain_cp // 2)
        )
        triggered = is_mate_chance or score_gain_cp >= policy.chance_gain_cp or tactical_trigger
        if not triggered:
            return None

        trigger_usi = bot_move.to_usi() if isinstance(bot_move, Move) else bot_move
        score_before_human = (
            -before_bot_best.score_cp if before_bot_best.score_cp is not None else None
        )

        if is_mate_chance:
            summary_ja = "チャンス到来！ 相手玉を詰ませる好機です。"
        elif has_fork_opportunity:
            summary_ja = "チャンス到来！ 複数の駒を狙える好機です。"
        elif has_check_opportunity:
            summary_ja = "チャンス到来！ 王手を絡めて攻め込める好機です。"
        else:
            summary_ja = "チャンス到来！ 形勢を大きく良くできる好機です。"

        return ChanceNotice(
            score_before_cp=score_before_human,
            score_after_cp=after_human_best.score_cp,
            score_gain_cp=score_gain_cp,
            is_mate_chance=is_mate_chance,
            mate_in_plies=after_human_best.mate_plies if is_mate_chance else None,
            has_check_opportunity=has_check_opportunity,
            has_fork_opportunity=has_fork_opportunity,
            trigger_move_usi=trigger_usi,
            trigger_move_ja=bot_move_ja,
            summary_ja=summary_ja,
        )

    def select_review_highlights(
        self,
        events: Sequence[CoachingHighlightPoint],
        *,
        max_items: int = DEFAULT_MAX_REVIEW_HIGHLIGHTS,
    ) -> tuple[CoachingHighlightPoint, ...]:
        """対局中のハイライト候補から終局後に振り返る最大 3 局面を決定論的に抽出する.

        - 同一 `move_index` の重複は最も優先度の高い 1 件へ集約する。
        - 重要度上位 `max_items` 件を選出し、振り返りやすいよう `move_index` 昇順で返す。
        """
        if not events or max_items <= 0:
            return ()

        def _priority(point: CoachingHighlightPoint) -> tuple[int, int, int, str, str, str]:
            score = (
                point.importance
                if point.importance > 0
                else _HIGHLIGHT_KIND_BASE_PRIORITY[point.kind] + abs(point.score_swing_cp)
            )
            # 降順ソートのため重要度系は符号反転、完全同点時も入力順非依存で決定論的一意化
            return (
                -score,
                -abs(point.score_swing_cp),
                point.move_index,
                point.kind.value,
                point.move_usi or "",
                point.summary_ja,
            )

        # 同一手数の重複は最も優先度が高い 1 件へ統合
        best_by_move: dict[int, CoachingHighlightPoint] = {}
        for point in events:
            existing = best_by_move.get(point.move_index)
            if existing is None or _priority(point) < _priority(existing):
                best_by_move[point.move_index] = point

        ranked = sorted(best_by_move.values(), key=_priority)
        chosen = ranked[:max_items]
        chosen.sort(key=lambda p: (p.move_index, p.kind.value))
        return tuple(chosen)
