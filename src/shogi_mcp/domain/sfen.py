"""SFEN 相互変換・平手初期局面生成・人間向け盤面フォーマット (CN-RULE-001, CN-RULE-009)."""

from __future__ import annotations

from shogi_mcp.domain.board import Board, CapturedPieces, Position
from shogi_mcp.domain.errors import InvalidSfenError
from shogi_mcp.domain.types import HAND_PIECE_ORDER, Piece, PieceType, Square, Turn

# 標準平手初期局面の SFEN 表現
STARTING_SFEN = "lnsgkgsnl/1r5b1/ppppppppp/9/9/9/PPPPPPPPP/1B5R1/LNSGKGSNL b - 1"

_RANK_KANJI: tuple[str, ...] = ("一", "二", "三", "四", "五", "六", "七", "八", "九")


def create_initial_position() -> Position:
    """平手初期局面（手数 0・先手番・持ち駒なし）を生成する (CN-RULE-001)."""
    return sfen_to_position(STARTING_SFEN, validate_conservation=True)


def position_to_sfen(position: Position) -> str:
    """局面を標準 SFEN 文字列へ変換する (CN-RULE-009)."""
    rank_strs: list[str] = []
    for rank in range(1, 10):
        empty_run = 0
        parts: list[str] = []
        for file in range(9, 0, -1):
            piece = position.board.get(Square(file=file, rank=rank))
            if piece is None:
                empty_run += 1
            else:
                if empty_run > 0:
                    parts.append(str(empty_run))
                    empty_run = 0
                parts.append(piece.to_sfen())
        if empty_run > 0:
            parts.append(str(empty_run))
        rank_strs.append("".join(parts))

    board_part = "/".join(rank_strs)
    turn_part = position.turn.sfen_char
    hand_part = _hands_to_sfen(position.sente_captured, position.gote_captured)
    # 標準 SFEN の第 4 フィールドは「次の手数（1 始まり = move_number + 1）」
    move_part = str(position.move_number + 1)
    return f"{board_part} {turn_part} {hand_part} {move_part}"


def _hands_to_sfen(sente: CapturedPieces, gote: CapturedPieces) -> str:
    parts: list[str] = []
    for owner, hand in ((Turn.SENTE, sente), (Turn.GOTE, gote)):
        for pt in HAND_PIECE_ORDER:
            cnt = hand.count(pt)
            if cnt == 0:
                continue
            code = pt.value if owner is Turn.SENTE else pt.value.lower()
            parts.append(f"{cnt}{code}" if cnt > 1 else code)
    return "".join(parts) if parts else "-"


def sfen_to_position(sfen: str, *, validate_conservation: bool = True) -> Position:
    """標準 SFEN 文字列を解釈して Position を生成する (CN-RULE-009)."""
    parts = sfen.strip().split()
    if len(parts) not in (3, 4):
        raise InvalidSfenError(f"SFEN のフィールド数が不正です (期待 3 または 4): {sfen!r}")

    board_str, turn_str, hand_str = parts[0], parts[1], parts[2]
    move_str = parts[3] if len(parts) == 4 else "1"

    board = _parse_sfen_board(board_str)
    try:
        turn = Turn.from_sfen(turn_str)
    except ValueError as exc:
        raise InvalidSfenError(str(exc)) from exc

    sente_hand, gote_hand = _parse_sfen_hands(hand_str)

    if not (move_str.isascii() and move_str.isdigit()) or int(move_str) < 1:
        raise InvalidSfenError(
            f"SFEN の手数フィールドは 1 以上の ASCII 整数である必要があります: {move_str!r}"
        )
    move_number = int(move_str) - 1

    position = Position(
        board=board,
        sente_captured=sente_hand,
        gote_captured=gote_hand,
        turn=turn,
        move_number=move_number,
    )
    if validate_conservation:
        position.validate_piece_conservation()
    return position


def _parse_sfen_board(board_str: str) -> Board:
    ranks = board_str.split("/")
    if len(ranks) != 9:
        raise InvalidSfenError(f"SFEN 盤面の段数が 9 ではありません: {len(ranks)}")

    pieces: dict[Square, Piece] = {}
    for rank_idx, rank_str in enumerate(ranks, start=1):
        col = 0
        i = 0
        while i < len(rank_str):
            ch = rank_str[i]
            if ch.isascii() and ch.isdigit():
                step = int(ch)
                if step < 1 or step > 9:
                    raise InvalidSfenError(f"SFEN 盤面の空きマス数が不正です: {ch!r}")
                col += step
                i += 1
            elif ch == "+":
                if i + 1 >= len(rank_str):
                    raise InvalidSfenError(f"SFEN の '+' の後に駒文字がありません: {rank_str!r}")
                token = rank_str[i : i + 2]
                file = 9 - col
                if not (1 <= file <= 9):
                    raise InvalidSfenError(
                        f"SFEN の {rank_idx} 段目のマス数が 9 を超過しています。"
                    )
                try:
                    pieces[Square(file=file, rank=rank_idx)] = Piece.from_sfen(token)
                except ValueError as exc:
                    raise InvalidSfenError(str(exc)) from exc
                col += 1
                i += 2
            else:
                file = 9 - col
                if not (1 <= file <= 9):
                    raise InvalidSfenError(
                        f"SFEN の {rank_idx} 段目のマス数が 9 を超過しています。"
                    )
                try:
                    pieces[Square(file=file, rank=rank_idx)] = Piece.from_sfen(ch)
                except ValueError as exc:
                    raise InvalidSfenError(str(exc)) from exc
                col += 1
                i += 1

        if col != 9:
            raise InvalidSfenError(
                f"SFEN の {rank_idx} 段目のマス数が 9 ではありません: {col} ({rank_str!r})"
            )

    return Board.from_pieces(pieces)


def _parse_sfen_hands(hand_str: str) -> tuple[CapturedPieces, CapturedPieces]:
    if hand_str == "-":
        return CapturedPieces.empty(), CapturedPieces.empty()

    sente_counts: dict[PieceType, int] = {}
    gote_counts: dict[PieceType, int] = {}
    i = 0
    while i < len(hand_str):
        num_start = i
        while i < len(hand_str) and hand_str[i].isascii() and hand_str[i].isdigit():
            i += 1
        count_str = hand_str[num_start:i]
        if count_str:
            count = int(count_str)
            if count < 1:
                raise InvalidSfenError(f"SFEN 持ち駒の枚数が不正です: {count_str!r}")
        else:
            count = 1

        if i >= len(hand_str):
            raise InvalidSfenError(f"SFEN 持ち駒の枚数後に駒文字がありません: {hand_str!r}")

        ch = hand_str[i]
        i += 1
        if not (ch.isascii() and ch.isalpha()):
            raise InvalidSfenError(f"SFEN 持ち駒に不正な文字が含まれます: {ch!r}")
        try:
            pt = PieceType(ch.upper())
        except ValueError as exc:
            raise InvalidSfenError(f"SFEN 持ち駒に未知の駒種が含まれます: {ch!r}") from exc
        if not pt.is_droppable:
            raise InvalidSfenError(f"玉は持ち駒に含められません: {ch!r}")

        target = sente_counts if ch.isupper() else gote_counts
        target[pt] = target.get(pt, 0) + count

    return CapturedPieces.from_mapping(sente_counts), CapturedPieces.from_mapping(gote_counts)


def format_captured_ja(captured: CapturedPieces) -> str:
    """持ち駒を日本語テキスト（例: '飛 金2 歩3' または 'なし'）へ整形する."""
    if captured.is_empty():
        return "なし"
    items: list[str] = []
    for pt, cnt in captured.to_dict().items():
        kanji = pt.kanji()
        items.append(f"{kanji}{cnt}" if cnt > 1 else kanji)
    return " ".join(items)


def format_board_human(position: Position) -> str:
    """人間および AI エージェントが読みやすいテキスト盤面表現を生成する."""
    lines: list[str] = [
        f"後手の持駒: {format_captured_ja(position.gote_captured)}",
        "  9  8  7  6  5  4  3  2  1",
        "+---------------------------+",
    ]
    for rank in range(1, 10):
        cells: list[str] = []
        for file in range(9, 0, -1):
            piece = position.board.get(Square(file=file, rank=rank))
            if piece is None:
                cells.append(" ・")
            elif piece.owner is Turn.SENTE:
                cells.append(f" {piece.kanji}")
            else:
                cells.append(f"v{piece.kanji}")
        lines.append(f"|{''.join(cells)}|{_RANK_KANJI[rank - 1]}")
    lines.append("+---------------------------+")
    lines.append(f"先手の持駒: {format_captured_ja(position.sente_captured)}")
    lines.append(f"手番: {position.turn.display_ja} / 手数: {position.move_number}")
    return "\n".join(lines)
