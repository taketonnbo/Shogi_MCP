"""指し手 (Move) 値オブジェクトおよび USI 相互変換 (CN-RULE-009)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from shogi_mcp.domain.errors import InvalidUsiError
from shogi_mcp.domain.types import PieceType, Square

if TYPE_CHECKING:
    from shogi_mcp.domain.board import Position


@dataclass(frozen=True)
class Move:
    """1 手の行動（盤上移動または持ち駒打ち）."""

    to_square: Square
    from_square: Square | None = None
    drop_piece: PieceType | None = None
    promote: bool = False

    def __post_init__(self) -> None:
        if self.from_square is None and self.drop_piece is None:
            raise ValueError(
                "Move は from_square または drop_piece のいずれかを持つ必要があります。"
            )
        if self.from_square is not None and self.drop_piece is not None:
            raise ValueError("Move は from_square と drop_piece を同時に持てません。")
        if self.from_square is not None and self.from_square == self.to_square:
            raise ValueError("移動元と移動先に同一マスは指定できません。")
        if self.drop_piece is not None:
            if not self.drop_piece.is_droppable:
                raise ValueError(f"駒種 {self.drop_piece.value} は打てません。")
            if self.promote:
                raise ValueError("持ち駒の打ち手では成り指定できません。")

    @property
    def is_drop(self) -> bool:
        """持ち駒を打つ手であれば True."""
        return self.drop_piece is not None

    def to_usi(self) -> str:
        """標準 USI 形式（例: '7g7f', '8h2b+', 'P*5e'）へ変換する."""
        if self.from_square is not None and self.from_square == self.to_square:
            raise ValueError("移動元と移動先に同一マスは指定できません。")
        if self.drop_piece is not None:
            return f"{self.drop_piece.value}*{self.to_square.to_usi()}"
        assert self.from_square is not None
        suffix = "+" if self.promote else ""
        return f"{self.from_square.to_usi()}{self.to_square.to_usi()}{suffix}"

    @classmethod
    def from_usi(cls, usi: str) -> Move:
        """標準 USI 文字列を解釈して Move を生成する."""
        raw = usi.strip()
        if not raw:
            raise InvalidUsiError("指し手 (USI) が空です。", move_usi=usi)

        # 持ち駒打ち: 例 "P*5e"
        if len(raw) == 4 and raw[1] == "*":
            piece_char = raw[0]
            if not (piece_char.isascii() and piece_char.isupper()):
                raise InvalidUsiError(
                    f"打ち手の駒種は大文字 USI コードである必要があります: {raw!r}",
                    move_usi=usi,
                )
            try:
                piece_type = PieceType(piece_char)
            except ValueError as exc:
                raise InvalidUsiError(
                    f"未知の打ち駒種です: {raw!r}",
                    move_usi=usi,
                ) from exc
            if not piece_type.is_droppable:
                raise InvalidUsiError(
                    f"玉は持ち駒として打てません: {raw!r}",
                    move_usi=usi,
                )
            try:
                to_sq = Square.from_usi(raw[2:4])
            except InvalidUsiError as exc:
                raise InvalidUsiError(exc.message, move_usi=usi) from exc
            return cls(to_square=to_sq, drop_piece=piece_type)

        # 盤上移動: 例 "7g7f", "8h2b+"
        if len(raw) in (4, 5):
            promote = False
            if len(raw) == 5:
                if raw[4] != "+":
                    raise InvalidUsiError(
                        f"不正な USI 末尾文字です: {raw!r}",
                        move_usi=usi,
                    )
                promote = True
            try:
                from_sq = Square.from_usi(raw[0:2])
                to_sq = Square.from_usi(raw[2:4])
            except InvalidUsiError as exc:
                raise InvalidUsiError(exc.message, move_usi=usi) from exc
            if from_sq == to_sq:
                raise InvalidUsiError(
                    f"移動元と移動先が同一マスです: {raw!r}",
                    move_usi=usi,
                )
            return cls(to_square=to_sq, from_square=from_sq, promote=promote)

        raise InvalidUsiError(f"不正な USI 指し手形式です: {raw!r}", move_usi=usi)


def format_move_ja(move: Move, position_after: Position) -> str:
    """指し手と適用後局面から日本語将棋表記を生成する.

    - 盤上移動（不成・通常）: `▲7六歩(7七)`, `△2二銀(3一)`
    - 盤上移動（成り）: `▲2二角成(8八)`（成駒の移動は `▲5五馬(2二)` のように成を重複させない）
    - 持ち駒打ち: `▲5五歩打`
    """
    piece = position_after.board.get(move.to_square)
    mover = piece.owner if piece is not None else position_after.turn.opponent
    to_ja = move.to_square.to_ja()

    if move.drop_piece is not None:
        kanji = move.drop_piece.kanji(promoted=False, owner=mover)
        return f"{mover.symbol_ja}{to_ja}{kanji}打"

    assert move.from_square is not None
    from_ja = move.from_square.to_ja()
    if piece is None:
        promote_suffix = "成" if move.promote else ""
        return f"{mover.symbol_ja}{to_ja}{promote_suffix}({from_ja})"

    if move.promote:
        piece_name = f"{piece.piece_type.kanji(promoted=False, owner=mover)}成"
    else:
        piece_name = piece.kanji
    return f"{mover.symbol_ja}{to_ja}{piece_name}({from_ja})"
