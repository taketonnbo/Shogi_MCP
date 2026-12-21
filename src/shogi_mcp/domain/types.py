"""将棋ドメイン層の基本値オブジェクトおよび列挙型定義."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from shogi_mcp.domain.errors import InvalidUsiError


class Turn(StrEnum):
    """手番（先手・後手）."""

    SENTE = "sente"
    GOTE = "gote"

    @property
    def opponent(self) -> Turn:
        """相手番を返す."""
        return Turn.GOTE if self is Turn.SENTE else Turn.SENTE

    @property
    def sfen_char(self) -> str:
        """SFEN 表記の手番文字（先手='b', 後手='w'）を返す."""
        return "b" if self is Turn.SENTE else "w"

    @property
    def display_ja(self) -> str:
        """日本語表示名を返す."""
        return "先手" if self is Turn.SENTE else "後手"

    @property
    def symbol_ja(self) -> str:
        """日本語棋譜表記の先後記号（先手='▲', 後手='△'）を返す."""
        return "▲" if self is Turn.SENTE else "△"

    @classmethod
    def from_sfen(cls, char: str) -> Turn:
        """SFEN 手番文字から Turn を復元する."""
        if char == "b":
            return cls.SENTE
        if char == "w":
            return cls.GOTE
        raise ValueError(f"不正な SFEN 手番文字です: {char!r}")


class Participant(StrEnum):
    """対局参加者（人間・AI エージェント）."""

    HUMAN = "human"
    AGENT = "agent"

    @property
    def display_ja(self) -> str:
        """日本語表示名を返す."""
        return "人間" if self is Participant.HUMAN else "エージェント"


class GameMode(StrEnum):
    """対局モード（通常対局・コーチングモード） (CN-COACH-001)."""

    NORMAL = "normal"
    COACHING = "coaching"

    @property
    def display_ja(self) -> str:
        """日本語表示名を返す."""
        return _GAME_MODE_LABELS_JA[self]

    @classmethod
    def from_raw(cls, raw: object, *, default: GameMode | None = None) -> GameMode:
        """任意入力から `GameMode` を安全に復元する。不正値時は既定値へフォールバック."""
        fallback = default if default is not None else DEFAULT_GAME_MODE
        if isinstance(raw, cls):
            return raw
        if not isinstance(raw, str):
            return fallback
        normalized = raw.strip().lower()
        return _GAME_MODE_RAW_MAP.get(normalized, fallback)


DEFAULT_GAME_MODE: GameMode = GameMode.NORMAL
ALL_GAME_MODES: tuple[GameMode, ...] = (
    GameMode.NORMAL,
    GameMode.COACHING,
)

_GAME_MODE_LABELS_JA: dict[GameMode, str] = {
    GameMode.NORMAL: "通常対局",
    GameMode.COACHING: "コーチングモード",
}

_GAME_MODE_RAW_MAP: dict[str, GameMode] = {
    "normal": GameMode.NORMAL,
    "通常": GameMode.NORMAL,
    "通常対局": GameMode.NORMAL,
    "coaching": GameMode.COACHING,
    "coach": GameMode.COACHING,
    "コーチング": GameMode.COACHING,
    "コーチングモード": GameMode.COACHING,
}


class PieceType(StrEnum):
    """駒種（生駒の USI/SFEN 大文字コード）."""

    PAWN = "P"
    LANCE = "L"
    KNIGHT = "N"
    SILVER = "S"
    GOLD = "G"
    BISHOP = "B"
    ROOK = "R"
    KING = "K"

    @property
    def can_promote(self) -> bool:
        """成り可能な駒種であれば True を返す."""
        return self not in (PieceType.GOLD, PieceType.KING)

    @property
    def is_droppable(self) -> bool:
        """持ち駒として保持・打ち可能な駒種であれば True を返す."""
        return self is not PieceType.KING

    def kanji(self, *, promoted: bool = False, owner: Turn = Turn.SENTE) -> str:
        """1 文字の漢字表記を返す."""
        if promoted:
            if not self.can_promote:
                raise ValueError(f"駒種 {self.value} は成れません。")
            return _PROMOTED_KANJI[self]
        if self is PieceType.KING:
            return "玉" if owner is Turn.SENTE else "王"
        return _UNPROMOTED_KANJI[self]


_UNPROMOTED_KANJI: dict[PieceType, str] = {
    PieceType.PAWN: "歩",
    PieceType.LANCE: "香",
    PieceType.KNIGHT: "桂",
    PieceType.SILVER: "銀",
    PieceType.GOLD: "金",
    PieceType.BISHOP: "角",
    PieceType.ROOK: "飛",
    PieceType.KING: "玉",
}

_PROMOTED_KANJI: dict[PieceType, str] = {
    PieceType.PAWN: "と",
    PieceType.LANCE: "杏",
    PieceType.KNIGHT: "圭",
    PieceType.SILVER: "全",
    PieceType.BISHOP: "馬",
    PieceType.ROOK: "龍",
}

# SFEN 持ち駒の標準並び順（飛・角・金・銀・桂・香・歩）
HAND_PIECE_ORDER: tuple[PieceType, ...] = (
    PieceType.ROOK,
    PieceType.BISHOP,
    PieceType.GOLD,
    PieceType.SILVER,
    PieceType.KNIGHT,
    PieceType.LANCE,
    PieceType.PAWN,
)

# 本将棋 40 枚保存則の駒種別総数 (CN-DOM-INV-001)
STANDARD_PIECE_COUNTS: dict[PieceType, int] = {
    PieceType.KING: 2,
    PieceType.ROOK: 2,
    PieceType.BISHOP: 2,
    PieceType.GOLD: 4,
    PieceType.SILVER: 4,
    PieceType.KNIGHT: 4,
    PieceType.LANCE: 4,
    PieceType.PAWN: 18,
}


@dataclass(frozen=True)
class Piece:
    """盤上の駒（所有者・駒種・成り状態）."""

    owner: Turn
    piece_type: PieceType
    promoted: bool = False

    def __post_init__(self) -> None:
        if self.promoted and not self.piece_type.can_promote:
            raise ValueError(f"駒種 {self.piece_type.value} は成り状態を持てません。")

    def as_promoted(self) -> Piece:
        """成駒へ変換した新しい Piece を返す."""
        if self.promoted:
            raise ValueError("すでに成っている駒は再度成れません。")
        if not self.piece_type.can_promote:
            raise ValueError(f"駒種 {self.piece_type.value} は成れません。")
        return Piece(owner=self.owner, piece_type=self.piece_type, promoted=True)

    def demoted(self) -> Piece:
        """不成状態へ戻した新しい Piece を返す."""
        return Piece(owner=self.owner, piece_type=self.piece_type, promoted=False)

    def to_sfen(self) -> str:
        """SFEN 駒表記（例: 'P', '+P', 'p', '+r'）を返す."""
        base = self.piece_type.value if self.owner is Turn.SENTE else self.piece_type.value.lower()
        return f"+{base}" if self.promoted else base

    @property
    def kanji(self) -> str:
        """1 文字の漢字表記を返す."""
        return self.piece_type.kanji(promoted=self.promoted, owner=self.owner)

    @classmethod
    def from_sfen(cls, token: str) -> Piece:
        """SFEN の駒トークンから Piece を復元する."""
        promoted = token.startswith("+")
        ch = token[1:] if promoted else token
        if len(ch) != 1 or not ch.isalpha():
            raise ValueError(f"不正な SFEN 駒トークンです: {token!r}")
        owner = Turn.SENTE if ch.isupper() else Turn.GOTE
        try:
            piece_type = PieceType(ch.upper())
        except ValueError as exc:
            raise ValueError(f"未知の SFEN 駒種です: {token!r}") from exc
        return cls(owner=owner, piece_type=piece_type, promoted=promoted)


_RANK_KANJI: tuple[str, ...] = ("一", "二", "三", "四", "五", "六", "七", "八", "九")


@dataclass(frozen=True, order=True)
class Square:
    """将棋盤のマス座標（筋 1〜9、段 1〜9）."""

    file: int
    rank: int

    def __post_init__(self) -> None:
        if not (1 <= self.file <= 9):
            raise ValueError(f"筋 (file) は 1〜9 の範囲である必要があります: {self.file}")
        if not (1 <= self.rank <= 9):
            raise ValueError(f"段 (rank) は 1〜9 の範囲である必要があります: {self.rank}")

    @property
    def index(self) -> int:
        """0〜80 の線形インデックス（左上 9一=0、右上 1一=8、左下 9九=72、右下 1九=80）."""
        return (self.rank - 1) * 9 + (9 - self.file)

    @classmethod
    def from_index(cls, idx: int) -> Square:
        """0〜80 の線形インデックスから Square を生成する."""
        if not (0 <= idx < 81):
            raise ValueError(f"盤面インデックスは 0〜80 である必要があります: {idx}")
        rank = (idx // 9) + 1
        file = 9 - (idx % 9)
        return cls(file=file, rank=rank)

    def is_promotion_zone(self, owner: Turn) -> bool:
        """指定手番にとっての敵陣（先手 1〜3 段、後手 7〜9 段）であれば True."""
        return self.rank <= 3 if owner is Turn.SENTE else self.rank >= 7

    def to_usi(self) -> str:
        """USI 座標表記（例: '7g'）を返す."""
        rank_char = chr(ord("a") + self.rank - 1)
        return f"{self.file}{rank_char}"

    def to_ja(self) -> str:
        """盤面座標と一致する日本語表記（筋: 1〜9、段: 一〜九、例: '7六'）を返す."""
        return f"{self.file}{_RANK_KANJI[self.rank - 1]}"

    @classmethod
    def from_usi(cls, token: str) -> Square:
        """USI 座標文字列（例: '7g'）から Square を復元する."""
        if len(token) != 2 or not ("1" <= token[0] <= "9") or not ("a" <= token[1] <= "i"):
            raise InvalidUsiError(f"不正な USI 座標です: {token!r}", move_usi=token)
        file = ord(token[0]) - ord("0")
        rank = ord(token[1]) - ord("a") + 1
        return cls(file=file, rank=rank)


class GameEndReason(StrEnum):
    """終局理由 (CN-RULE-008)."""

    CHECKMATE = "checkmate"
    RESIGNATION = "resignation"
    REPETITION = "repetition"
    PERPETUAL_CHECK = "perpetual_check"

    @property
    def display_ja(self) -> str:
        """終局理由の日本語表記を返す."""
        return _END_REASON_JA[self]


_END_REASON_JA: dict[GameEndReason, str] = {
    GameEndReason.CHECKMATE: "詰み",
    GameEndReason.RESIGNATION: "投了",
    GameEndReason.REPETITION: "千日手",
    GameEndReason.PERPETUAL_CHECK: "連続王手の千日手（反則負け）",
}


@dataclass(frozen=True)
class GameResult:
    """対局結果（勝者と終局理由）."""

    winner: Turn | None
    reason: GameEndReason

    def __post_init__(self) -> None:
        if self.reason is GameEndReason.REPETITION:
            if self.winner is not None:
                raise ValueError("千日手（引き分け）では winner は None である必要があります。")
        elif self.winner is None:
            raise ValueError(f"終局理由 {self.reason.value} では winner の指定が必須です。")

    @property
    def is_draw(self) -> bool:
        """引き分けであれば True を返す."""
        return self.winner is None

    @property
    def summary_ja(self) -> str:
        """日本語の終局結果要約を返す."""
        if self.winner is None:
            return f"引き分け（{self.reason.display_ja}）"
        return f"{self.winner.display_ja}の勝ち（{self.reason.display_ja}）"


class PersonaExpression(StrEnum):
    """AI キャラクターの表情差分種別（最小 4 種）."""

    NORMAL = "normal"
    SMUG = "smug"
    SURPRISED = "surprised"
    FRUSTRATED = "frustrated"


def normalize_expression(value: object) -> PersonaExpression | None:
    """任意の入力値を `PersonaExpression` へ正規化し、未指定・不正値は `None` を返す."""
    if isinstance(value, PersonaExpression):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        for member in PersonaExpression:
            if member.value == normalized:
                return member
    return None


@dataclass(frozen=True)
class ChatMessage:
    """対局中の対話メッセージおよび操作システム記録 (CN-DOM-INV-005)."""

    sender: Participant
    text: str
    timestamp: datetime
    move_usi: str | None = None
    move_ja: str | None = None
    expression: PersonaExpression | None = None
    system_kind: str | None = None

    @property
    def is_system(self) -> bool:
        """会話吹き出しではなくシステム操作記録（待った等）であれば True を返す."""
        return self.system_kind is not None
