"""盤面 (Board)・持ち駒 (CapturedPieces)・局面 (Position) モデル."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass

from shogi_mcp.domain.errors import PieceConservationError
from shogi_mcp.domain.types import (
    HAND_PIECE_ORDER,
    STANDARD_PIECE_COUNTS,
    Piece,
    PieceType,
    Square,
    Turn,
)


@dataclass(frozen=True)
class CapturedPieces:
    """片方の手番が保持する持ち駒集合（イミュータブル・ハッシュ可能）."""

    _counts: tuple[int, ...] = (0, 0, 0, 0, 0, 0, 0)

    def __post_init__(self) -> None:
        if len(self._counts) != len(HAND_PIECE_ORDER):
            raise ValueError("持ち駒配列の長さが不正です。")
        if any(c < 0 for c in self._counts):
            raise ValueError("持ち駒枚数は 0 以上である必要があります。")

    @classmethod
    def empty(cls) -> CapturedPieces:
        """空の持ち駒集合を返す."""
        return cls()

    @classmethod
    def from_mapping(cls, mapping: Mapping[PieceType, int]) -> CapturedPieces:
        """辞書から持ち駒集合を生成する."""
        for pt, cnt in mapping.items():
            if not pt.is_droppable and cnt > 0:
                raise ValueError(f"駒種 {pt.value} は持ち駒にできません。")
            if cnt < 0:
                raise ValueError(f"駒種 {pt.value} の持ち駒枚数が負です: {cnt}")
        counts = tuple(int(mapping.get(pt, 0)) for pt in HAND_PIECE_ORDER)
        return cls(_counts=counts)

    def count(self, piece_type: PieceType) -> int:
        """指定駒種の持ち駒枚数を返す."""
        if not piece_type.is_droppable:
            return 0
        idx = HAND_PIECE_ORDER.index(piece_type)
        return self._counts[idx]

    def add(self, piece_type: PieceType, amount: int = 1) -> CapturedPieces:
        """指定駒種を加算した新しい CapturedPieces を返す."""
        if not piece_type.is_droppable:
            raise ValueError(f"駒種 {piece_type.value} は持ち駒に追加できません。")
        if amount < 1:
            raise ValueError("追加枚数は 1 以上である必要があります。")
        idx = HAND_PIECE_ORDER.index(piece_type)
        updated = list(self._counts)
        updated[idx] += amount
        return CapturedPieces(_counts=tuple(updated))

    def remove(self, piece_type: PieceType, amount: int = 1) -> CapturedPieces:
        """指定駒種を減算した新しい CapturedPieces を返す."""
        if not piece_type.is_droppable:
            raise ValueError(f"駒種 {piece_type.value} は持ち駒に存在しません。")
        if amount < 1:
            raise ValueError("減算枚数は 1 以上である必要があります。")
        idx = HAND_PIECE_ORDER.index(piece_type)
        if self._counts[idx] < amount:
            raise ValueError(f"持ち駒 {piece_type.value} が不足しています。")
        updated = list(self._counts)
        updated[idx] -= amount
        return CapturedPieces(_counts=tuple(updated))

    def is_empty(self) -> bool:
        """持ち駒が 0 枚であれば True."""
        return all(c == 0 for c in self._counts)

    def total_count(self) -> int:
        """持ち駒の合計枚数を返す."""
        return sum(self._counts)

    def to_dict(self) -> dict[PieceType, int]:
        """枚数が 1 以上の駒種のみを標準順の辞書で返す."""
        return {pt: self._counts[i] for i, pt in enumerate(HAND_PIECE_ORDER) if self._counts[i] > 0}

    def iter_available_types(self) -> Iterator[PieceType]:
        """1 枚以上所持している駒種を標準順で返す."""
        for i, pt in enumerate(HAND_PIECE_ORDER):
            if self._counts[i] > 0:
                yield pt


@dataclass(frozen=True)
class Board:
    """9 筋 × 9 段（81 マス）の盤面（イミュータブル・ハッシュ可能）."""

    _cells: tuple[Piece | None, ...]

    def __post_init__(self) -> None:
        if len(self._cells) != 81:
            raise ValueError(f"Board は 81 マスである必要があります: {len(self._cells)}")

    @classmethod
    def empty(cls) -> Board:
        """空の盤面を返す."""
        return cls(_cells=(None,) * 81)

    @classmethod
    def from_pieces(cls, pieces: Mapping[Square, Piece]) -> Board:
        """座標→駒の辞書から盤面を生成する."""
        cells: list[Piece | None] = [None] * 81
        for sq, piece in pieces.items():
            cells[sq.index] = piece
        return cls(_cells=tuple(cells))

    def get(self, square: Square) -> Piece | None:
        """指定マスの駒を返す（空きマスなら None）."""
        return self._cells[square.index]

    def with_piece(self, square: Square, piece: Piece | None) -> Board:
        """指定マスを置き換えた新しい Board を返す."""
        cells = list(self._cells)
        cells[square.index] = piece
        return Board(_cells=tuple(cells))

    def with_updates(self, updates: Mapping[Square, Piece | None]) -> Board:
        """複数マスを一括更新した新しい Board を返す."""
        cells = list(self._cells)
        for sq, piece in updates.items():
            cells[sq.index] = piece
        return Board(_cells=tuple(cells))

    def iter_pieces(self, owner: Turn | None = None) -> Iterator[tuple[Square, Piece]]:
        """盤上の駒を (Square, Piece) で列挙する（owner 指定時は該当手番のみ）."""
        for idx, piece in enumerate(self._cells):
            if piece is not None and (owner is None or piece.owner is owner):
                yield Square.from_index(idx), piece

    def find_king(self, owner: Turn) -> Square | None:
        """指定手番の玉の位置を返す."""
        for idx, piece in enumerate(self._cells):
            if piece is not None and piece.owner is owner and piece.piece_type is PieceType.KING:
                return Square.from_index(idx)
        return None


RepetitionKey = tuple[Board, CapturedPieces, CapturedPieces, Turn]


@dataclass(frozen=True)
class Position:
    """ある時点の局面（盤面・双方持ち駒・手番・手数）."""

    board: Board
    sente_captured: CapturedPieces
    gote_captured: CapturedPieces
    turn: Turn
    move_number: int = 0

    def __post_init__(self) -> None:
        if self.move_number < 0:
            raise ValueError(f"手数は 0 以上である必要があります: {self.move_number}")

    def captured_for(self, turn: Turn) -> CapturedPieces:
        """指定手番の持ち駒集合を返す."""
        return self.sente_captured if turn is Turn.SENTE else self.gote_captured

    def repetition_key(self) -> RepetitionKey:
        """千日手判定用の同一局面キー（盤面・双方持ち駒・手番）を返す."""
        return (self.board, self.sente_captured, self.gote_captured, self.turn)

    def piece_counts(self) -> dict[PieceType, int]:
        """盤上＋双方持ち駒の合計枚数を駒種別（成駒は元駒種）で集計する."""
        counts: dict[PieceType, int] = {pt: 0 for pt in PieceType}
        for _, piece in self.board.iter_pieces():
            counts[piece.piece_type] += 1
        for pt in HAND_PIECE_ORDER:
            counts[pt] += self.sente_captured.count(pt) + self.gote_captured.count(pt)
        return counts

    def validate_piece_conservation(self) -> None:
        """本将棋 40 枚保存不変条件 (CN-DOM-INV-001) を検証する."""
        counts = self.piece_counts()
        mismatches: list[str] = []
        for pt, expected in STANDARD_PIECE_COUNTS.items():
            actual = counts[pt]
            if actual != expected:
                mismatches.append(f"{pt.value}: 期待={expected}, 実際={actual}")

        # 玉は先手・後手それぞれ 1 枚ずつ盤上に存在すること
        sente_kings = sum(
            1 for _, p in self.board.iter_pieces(Turn.SENTE) if p.piece_type is PieceType.KING
        )
        gote_kings = sum(
            1 for _, p in self.board.iter_pieces(Turn.GOTE) if p.piece_type is PieceType.KING
        )
        if sente_kings != 1 or gote_kings != 1:
            mismatches.append(f"玉の配置が不正: 先手玉={sente_kings}, 後手玉={gote_kings}")

        if mismatches:
            raise PieceConservationError(
                "本将棋 40 枚保存不変条件 (CN-DOM-INV-001) に違反しています: "
                + ", ".join(mismatches)
            )
