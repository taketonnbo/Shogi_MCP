"""純粋 Python による `.kif` (KIF v2.0) パーサ・エクスポータおよび厳格合法手検証.

Python 標準ライブラリのみに依存し、外部 GPL ライブラリを一切使用しない (CN-APP-004)。
平手初期局面のみを対象とし、全手を既存の `validate_move` / `apply_move` 経由で
厳格検証して非合法手・非対応手合割・不正形式を `KifParseError` で安全に拒否する
(CN-RULE-001〜009, CN-RULE-INV-001〜004, CN-PLAY-010)。
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from shogi_mcp.domain.board import Position
from shogi_mcp.domain.errors import ShogiError
from shogi_mcp.domain.game import Game
from shogi_mcp.domain.move import Move
from shogi_mcp.domain.types import GameEndReason, GameResult, PieceType, Square, Turn

# 全角数字 <-> 半角数字
_FULLWIDTH_DIGITS: dict[str, str] = {
    "１": "1",
    "２": "2",
    "３": "3",
    "４": "4",
    "５": "5",
    "６": "6",
    "７": "7",
    "８": "8",
    "９": "9",
    "０": "0",
}
_TO_FULLWIDTH_DIGIT: dict[int, str] = {
    1: "１",
    2: "２",
    3: "３",
    4: "４",
    5: "５",
    6: "６",
    7: "７",
    8: "８",
    9: "９",
}
_RANK_KANJI_TO_INT: dict[str, int] = {
    "一": 1,
    "二": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}
_INT_TO_RANK_KANJI: dict[int, str] = {v: k for k, v in _RANK_KANJI_TO_INT.items()}

# KIF 駒名 -> (PieceType, promoted)
_KIF_PIECE_MAP: dict[str, tuple[PieceType, bool]] = {
    "歩": (PieceType.PAWN, False),
    "香": (PieceType.LANCE, False),
    "桂": (PieceType.KNIGHT, False),
    "銀": (PieceType.SILVER, False),
    "金": (PieceType.GOLD, False),
    "角": (PieceType.BISHOP, False),
    "飛": (PieceType.ROOK, False),
    "玉": (PieceType.KING, False),
    "王": (PieceType.KING, False),
    "と": (PieceType.PAWN, True),
    "成香": (PieceType.LANCE, True),
    "杏": (PieceType.LANCE, True),
    "成桂": (PieceType.KNIGHT, True),
    "圭": (PieceType.KNIGHT, True),
    "成銀": (PieceType.SILVER, True),
    "全": (PieceType.SILVER, True),
    "馬": (PieceType.BISHOP, True),
    "龍": (PieceType.ROOK, True),
    "竜": (PieceType.ROOK, True),
}

_KIF_PIECE_EXPORT: dict[tuple[PieceType, bool], str] = {
    (PieceType.PAWN, False): "歩",
    (PieceType.LANCE, False): "香",
    (PieceType.KNIGHT, False): "桂",
    (PieceType.SILVER, False): "銀",
    (PieceType.GOLD, False): "金",
    (PieceType.BISHOP, False): "角",
    (PieceType.ROOK, False): "飛",
    (PieceType.KING, False): "玉",
    (PieceType.PAWN, True): "と",
    (PieceType.LANCE, True): "成香",
    (PieceType.KNIGHT, True): "成桂",
    (PieceType.SILVER, True): "成銀",
    (PieceType.BISHOP, True): "馬",
    (PieceType.ROOK, True): "龍",
}

_END_WORDS: dict[str, GameEndReason | None] = {
    "詰み": GameEndReason.CHECKMATE,
    "投了": GameEndReason.RESIGNATION,
    "千日手": GameEndReason.REPETITION,
    "中断": None,
    "持将棋": None,
    "時間切れ": None,
    "反則勝ち": None,
    "反則負け": None,
    "入玉勝ち": None,
    "切れ負け": None,
}

_HEADER_RE = re.compile(r"^([^:：]+?)\s*[:：]\s*(.*)$")
_MOVE_LINE_RE = re.compile(r"^\s*([0-9]+)\s+(同[　 ]*\S+|\S+)(?:\s+\(\s*([^)]*)\s*\))?\s*\+?\s*$")
_MOVE_BODY_RE = re.compile(
    r"^(?:(同)\s*|([１-９1-9])([一二三四五六七八九１-９1-9]))"
    r"(成香|成桂|成銀|[歩香桂銀金角飛玉王と杏圭全馬龍竜])"
    r"(成|不成|打)?"
    r"(?:\(([1-9])([1-9])\))?$"
)
_SEPARATOR_RE = re.compile(r"^手数[-─]+指手")
_BOARD_HEADER_RE = re.compile(r"^(?:後手の持駒|先手の持駒|上手の持駒|下手の持駒|\+[-+]+\+)")


class KifParseError(ShogiError):
    """`.kif` のデコード・構文解析・手合割検証・合法手検証に失敗した際の例外."""

    def __init__(
        self,
        message: str,
        *,
        line_number: int | None = None,
        code: str = "kif_parse_error",
    ) -> None:
        prefix = f"{line_number} 行目: " if line_number is not None else ""
        super().__init__(f"{prefix}{message}", code=code)
        self.line_number = line_number
        self.reason_code = code


@dataclass(frozen=True)
class KifHeader:
    """KIF v2.0 ヘッダー情報."""

    sente_name: str = "先手"
    gote_name: str = "後手"
    handicap: str = "平手"
    event: str | None = None
    start_datetime: str | None = None
    extra: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class KifMoveEntry:
    """KIF 形式における 1 手分の記録."""

    move_number: int
    move: Move
    move_text: str
    comment: str | None = None
    elapsed: str | None = None


@dataclass(frozen=True)
class KifRecord:
    """検証済みの KIF 棋譜レコード."""

    header: KifHeader
    entries: tuple[KifMoveEntry, ...]
    result: GameResult | None
    final_position: Position
    source_encoding: str | None = None
    header_comment: str | None = None

    @property
    def moves(self) -> tuple[Move, ...]:
        """手順を `Move` のタプルで返す."""
        return tuple(entry.move for entry in self.entries)

    @property
    def total_moves(self) -> int:
        """総手数を返す."""
        return len(self.entries)


def decode_kif_bytes(data: bytes) -> tuple[str, str]:
    """バイト列を UTF-8（BOM 有無）または Shift-JIS（CP932）として厳格デコードする.

    戻り値: `(decoded_text, encoding_name)`。
    """
    if data.startswith(b"\xef\xbb\xbf"):
        try:
            return data.decode("utf-8-sig"), "utf-8-sig"
        except UnicodeDecodeError as exc:
            raise KifParseError(
                f"BOM 付き UTF-8 としてデコードできませんでした: {exc}",
                code="invalid_encoding",
            ) from exc

    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        pass

    try:
        return data.decode("cp932"), "cp932"
    except UnicodeDecodeError as exc:
        raise KifParseError(
            "UTF-8 および Shift-JIS（CP932）のいずれでもデコードできませんでした。",
            code="invalid_encoding",
        ) from exc


def _normalize_digit(ch: str) -> int:
    normalized = _FULLWIDTH_DIGITS.get(ch, ch)
    if normalized.isdigit() and "1" <= normalized <= "9":
        return int(normalized)
    if ch in _RANK_KANJI_TO_INT:
        return _RANK_KANJI_TO_INT[ch]
    raise ValueError(f"不正な座標文字です: {ch!r}")


def _format_kif_move_body(
    move: Move,
    position_before: Position,
    prev_to_square: Square | None,
) -> str:
    """1 手の KIF 指し手表記（例: `７六歩(77)`, `同　歩打`, `２二角成(88)`）を生成する."""
    if prev_to_square is not None and move.to_square == prev_to_square:
        dest = "同　"
    else:
        file_str = _TO_FULLWIDTH_DIGIT[move.to_square.file]
        rank_str = _INT_TO_RANK_KANJI[move.to_square.rank]
        dest = f"{file_str}{rank_str}"

    if move.drop_piece is not None:
        piece_name = _KIF_PIECE_EXPORT[(move.drop_piece, False)]
        return f"{dest}{piece_name}打"

    assert move.from_square is not None
    moving = position_before.board.get(move.from_square)
    if moving is None:
        raise KifParseError(
            f"移動元 {move.from_square.to_usi()} に駒が存在しないため KIF 出力できません。",
            code="invalid_export_position",
        )
    piece_name = _KIF_PIECE_EXPORT[(moving.piece_type, moving.promoted)]
    prom_str = "成" if move.promote else ""
    origin = f"({move.from_square.file}{move.from_square.rank})"
    return f"{dest}{piece_name}{prom_str}{origin}"


def export_kif(
    moves: Sequence[Move],
    *,
    header: KifHeader | None = None,
    result: GameResult | None = None,
    comments: Mapping[int, str] | None = None,
    include_comments: bool = True,
) -> str:
    """平手対局の手順を KIF v2.0 形式の文字列として書き出す."""
    hdr = header if header is not None else KifHeader()
    if hdr.handicap.strip() != "平手":
        raise KifParseError(
            f"非対応の手合割です（平手のみ対応）: {hdr.handicap}",
            code="unsupported_handicap",
        )

    lines: list[str] = [
        "#KIF version=2.0 encoding=UTF-8",
    ]
    if hdr.start_datetime:
        lines.append(f"開始日時：{hdr.start_datetime}")
    if hdr.event:
        lines.append(f"棋戦：{hdr.event}")
    lines.append(f"手合割：{hdr.handicap}")
    lines.append(f"先手：{hdr.sente_name}")
    lines.append(f"後手：{hdr.gote_name}")
    for key, val in hdr.extra:
        lines.append(f"{key}：{val}")
    lines.append("手数----指手---------消費時間--")

    game = Game.new_game()
    prev_to: Square | None = None

    if include_comments and comments and 0 in comments:
        for comment_line in comments[0].splitlines():
            lines.append(f"*{comment_line}")

    for idx, move in enumerate(moves, start=1):
        before = game.position
        try:
            body = _format_kif_move_body(move, before, prev_to)
            game.make_move(move)
        except ShogiError as exc:
            raise KifParseError(
                f"{idx} 手目の書き出し検証に失敗しました: {exc.message}",
                code=exc.code,
            ) from exc
        prev_to = move.to_square
        lines.append(f"{idx:4d} {body}")
        if include_comments and comments and idx in comments:
            for comment_line in comments[idx].splitlines():
                lines.append(f"*{comment_line}")

    effective_result = result if result is not None else game.result
    if effective_result is not None:
        if result is not None and result.reason in (
            GameEndReason.CHECKMATE,
            GameEndReason.RESIGNATION,
        ):
            expected_winner = game.position.turn.opponent
            if result.winner is not expected_winner:
                raise KifParseError(
                    f"終局結果の勝者（{result.winner}）が手番整合"
                    f"（期待勝者: {expected_winner}）と一致しません。",
                    code="inconsistent_result",
                )
        end_idx = len(moves) + 1
        end_word = _result_to_kif_end_word(effective_result)
        lines.append(f"{end_idx:4d} {end_word}")
        if (
            include_comments
            and effective_result.reason is GameEndReason.PERPETUAL_CHECK
            and (comments is None or end_idx not in comments)
        ):
            lines.append(f"*{effective_result.summary_ja}")

    return "\n".join(lines) + "\n"


def _result_to_kif_end_word(result: GameResult) -> str:
    if result.reason is GameEndReason.CHECKMATE:
        return "詰み"
    if result.reason is GameEndReason.RESIGNATION:
        return "投了"
    return "千日手"


def export_kif_bytes(
    moves: Sequence[Move],
    *,
    header: KifHeader | None = None,
    result: GameResult | None = None,
    comments: Mapping[int, str] | None = None,
    include_comments: bool = True,
    encoding: str = "utf-8",
) -> bytes:
    """KIF v2.0 形式を指定文字コード（`utf-8` / `cp932` / `shift_jis`）のバイト列で書き出す."""
    normalized = encoding.strip().lower()
    if normalized in ("shift_jis", "shift-jis", "sjis", "cp932"):
        target_enc = "cp932"
        header_enc = "Shift_JIS"
    elif normalized in ("utf-8", "utf8"):
        target_enc = "utf-8"
        header_enc = "UTF-8"
    elif normalized in ("utf-8-sig",):
        target_enc = "utf-8-sig"
        header_enc = "UTF-8"
    else:
        raise KifParseError(f"非対応の文字コードです: {encoding!r}", code="unsupported_encoding")

    text = export_kif(
        moves,
        header=header,
        result=result,
        comments=comments,
        include_comments=include_comments,
    )
    text = text.replace(
        "#KIF version=2.0 encoding=UTF-8", f"#KIF version=2.0 encoding={header_enc}"
    )
    try:
        return text.encode(target_enc)
    except UnicodeEncodeError as exc:
        raise KifParseError(
            f"文字コード {target_enc} でエンコードできない文字が含まれています: {exc}",
            code="encoding_error",
        ) from exc


def _resolve_move_from_body(
    body: str,
    position: Position,
    prev_to_square: Square | None,
    *,
    line_number: int,
) -> Move:
    """KIF の指し手本文（例: `７六歩(77)`, `同　銀(31)`）を `Move` へ変換する."""
    compact = body.replace("\u3000", " ").strip()
    match = _MOVE_BODY_RE.match(compact)
    if match is None:
        raise KifParseError(
            f"指し手表記を解釈できませんでした: {body!r}",
            line_number=line_number,
            code="invalid_move_syntax",
        )

    same_marker, file_ch, rank_ch, piece_kanji, suffix, orig_file_ch, orig_rank_ch = match.groups()
    if same_marker is not None:
        if prev_to_square is None:
            raise KifParseError(
                "初手に「同」は使用できません。",
                line_number=line_number,
                code="invalid_same_square",
            )
        to_sq = prev_to_square
    else:
        try:
            to_sq = Square(file=_normalize_digit(file_ch), rank=_normalize_digit(rank_ch))
        except ValueError as exc:
            raise KifParseError(
                str(exc),
                line_number=line_number,
                code="invalid_square",
            ) from exc

    piece_type, is_promoted = _KIF_PIECE_MAP[piece_kanji]

    if suffix == "打":
        if orig_file_ch is not None or orig_rank_ch is not None:
            raise KifParseError(
                f"打ち手に移動元座標は指定できません: {body!r}",
                line_number=line_number,
                code="invalid_drop_syntax",
            )
        if is_promoted:
            raise KifParseError(
                f"成駒は打てません: {body!r}",
                line_number=line_number,
                code="invalid_drop_piece",
            )
        if not piece_type.is_droppable:
            raise KifParseError(
                f"玉は持ち駒として打てません: {body!r}",
                line_number=line_number,
                code="invalid_drop_piece",
            )
        return Move(to_square=to_sq, drop_piece=piece_type)

    promote = suffix == "成"
    if orig_file_ch is not None and orig_rank_ch is not None:
        from_sq = Square(file=int(orig_file_ch), rank=int(orig_rank_ch))
        if from_sq == to_sq:
            raise KifParseError(
                f"移動元と移動先が同一マスです: {body!r}",
                line_number=line_number,
                code="invalid_move_syntax",
            )
        origin_piece = position.board.get(from_sq)
        if origin_piece is None:
            raise KifParseError(
                f"移動元マス {from_sq.to_usi()} に駒が存在しません: {body!r}",
                line_number=line_number,
                code="no_piece",
            )
        if origin_piece.owner is not position.turn:
            raise KifParseError(
                f"移動元マス {from_sq.to_usi()} の駒は相手の駒です: {body!r}",
                line_number=line_number,
                code="not_own_piece",
            )
        if origin_piece.piece_type is not piece_type or origin_piece.promoted is not is_promoted:
            raise KifParseError(
                f"指定された駒名（{piece_kanji}）が移動元マス"
                f" {from_sq.to_usi()} の実駒（{origin_piece.kanji}）と一致しません: {body!r}",
                line_number=line_number,
                code="piece_mismatch",
            )
        return Move(to_square=to_sq, from_square=from_sq, promote=promote)

    # 移動元省略形式の互換解決: 盤上の同一所有者・駒種・成り状態から候補を絞る
    candidates: list[Move] = []
    for sq, piece in position.board.iter_pieces(position.turn):
        if sq != to_sq and piece.piece_type is piece_type and piece.promoted is is_promoted:
            candidates.append(Move(to_square=to_sq, from_square=sq, promote=promote))

    legal_set = set(Game(position=position).legal_moves())
    matched = [m for m in candidates if m in legal_set]
    if len(matched) == 1:
        return matched[0]
    if len(matched) > 1:
        raise KifParseError(
            f"移動元が省略されており指し手を一意に特定できません: {body!r}",
            line_number=line_number,
            code="ambiguous_move",
        )
    raise KifParseError(
        f"移動元を特定できる合法手が見つかりませんでした: {body!r}",
        line_number=line_number,
        code="illegal_move",
    )


def _append_comment(comments: dict[int, list[str]], move_number: int, text: str) -> None:
    comments.setdefault(move_number, []).append(text)


def _build_header(
    raw_headers: dict[str, str],
    extra: list[tuple[str, str]],
) -> KifHeader:
    return KifHeader(
        sente_name=raw_headers.get("sente", "先手"),
        gote_name=raw_headers.get("gote", "後手"),
        handicap=raw_headers.get("handicap", "平手"),
        event=raw_headers.get("event"),
        start_datetime=raw_headers.get("start_datetime"),
        extra=tuple(extra),
    )


def parse_kif(source: str | bytes) -> KifRecord:
    """KIF v2.0 文字列またはバイト列を解析し、全手を厳格検証した `KifRecord` を返す."""
    if isinstance(source, bytes):
        text, encoding = decode_kif_bytes(source)
    else:
        text, encoding = source, None

    normalized_text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized_text.split("\n")

    raw_headers: dict[str, str] = {}
    extra_headers: list[tuple[str, str]] = []
    comments: dict[int, list[str]] = {}
    entries_raw: list[tuple[int, Move, str, str | None]] = []
    in_moves = False
    in_end_comments = False
    end_comments: list[str] = []
    game = Game.new_game()
    prev_to: Square | None = None
    parsed_result: GameResult | None = None

    for line_no, raw_line in enumerate(lines, start=1):
        stripped = raw_line.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            continue
        if stripped.startswith("*"):
            if in_end_comments:
                end_comments.append(stripped[1:])
            else:
                _append_comment(comments, len(entries_raw), stripped[1:])
            continue
        if in_end_comments:
            break
        if stripped.startswith("変化：") or stripped.startswith("変化:"):
            # 変化手順はスコープ外のため本譜のみを採用して終了する
            break
        if _SEPARATOR_RE.match(stripped):
            in_moves = True
            continue

        if not in_moves and _BOARD_HEADER_RE.match(stripped):
            raise KifParseError(
                "平手初期局面以外の盤面図開始（任意局面・駒落ち）には対応していません。",
                line_number=line_no,
                code="unsupported_initial_position",
            )

        move_match = _MOVE_LINE_RE.match(raw_line)
        if move_match is not None and (in_moves or move_match.group(1) == "1"):
            in_moves = True
            move_num_str, body, elapsed = move_match.groups()
            move_num = int(move_num_str)
            expected_num = len(entries_raw) + 1

            # 終局語判定
            body_clean = body.replace("\u3000", "").strip()
            if body_clean in _END_WORDS:
                if move_num != expected_num:
                    raise KifParseError(
                        f"終局行の手数が不連続です（期待: {expected_num}, 実際: {move_num}）。",
                        line_number=line_no,
                        code="invalid_move_number",
                    )
                end_reason = _END_WORDS[body_clean]
                if game.result is not None:
                    parsed_result = game.result
                elif end_reason is GameEndReason.REPETITION:
                    parsed_result = GameResult(winner=None, reason=GameEndReason.REPETITION)
                elif end_reason is not None:
                    winner: Turn = game.position.turn.opponent
                    parsed_result = GameResult(winner=winner, reason=end_reason)
                else:
                    parsed_result = None
                in_end_comments = True
                continue

            if move_num != expected_num:
                raise KifParseError(
                    f"手数が不連続です（期待: {expected_num}, 実際: {move_num}）。",
                    line_number=line_no,
                    code="invalid_move_number",
                )

            move = _resolve_move_from_body(
                body,
                game.position,
                prev_to,
                line_number=line_no,
            )
            try:
                game.make_move(move)
            except ShogiError as exc:
                raise KifParseError(
                    f"非合法手です: {exc.message}",
                    line_number=line_no,
                    code=exc.code,
                ) from exc

            prev_to = move.to_square
            entries_raw.append((move_num, move, body.strip(), elapsed.strip() if elapsed else None))
            continue

        if not in_moves:
            header_match = _HEADER_RE.match(stripped)
            if header_match is not None:
                key, value = header_match.group(1).strip(), header_match.group(2).strip()
                if key == "手合割":
                    compact_val = value.replace("\u3000", "").replace(" ", "")
                    if compact_val != "平手":
                        raise KifParseError(
                            f"非対応の手合割です（平手のみ対応）: {value}",
                            line_number=line_no,
                            code="unsupported_handicap",
                        )
                    raw_headers["handicap"] = "平手"
                elif key in ("先手", "下手"):
                    raw_headers["sente"] = value or "先手"
                elif key in ("後手", "上手"):
                    raw_headers["gote"] = value or "後手"
                elif key == "棋戦":
                    raw_headers["event"] = value
                elif key == "開始日時":
                    raw_headers["start_datetime"] = value
                else:
                    extra_headers.append((key, value))
                continue

        raise KifParseError(
            f"解釈できない行です: {stripped!r}",
            line_number=line_no,
            code="invalid_syntax",
        )

    entries = tuple(
        KifMoveEntry(
            move_number=num,
            move=mv,
            move_text=text_body,
            comment="\n".join(comments[num]) if num in comments else None,
            elapsed=elapsed,
        )
        for num, mv, text_body, elapsed in entries_raw
    )
    final_result = parsed_result if parsed_result is not None else game.result
    if (
        final_result is not None
        and final_result.reason is GameEndReason.REPETITION
        and end_comments
    ):
        joined_end = "\n".join(end_comments)
        if "連続王手の千日手" in joined_end:
            if "先手の勝ち" in joined_end:
                final_result = GameResult(winner=Turn.SENTE, reason=GameEndReason.PERPETUAL_CHECK)
            elif "後手の勝ち" in joined_end:
                final_result = GameResult(winner=Turn.GOTE, reason=GameEndReason.PERPETUAL_CHECK)

    header_comment = "\n".join(comments[0]) if 0 in comments else None
    return KifRecord(
        header=_build_header(raw_headers, extra_headers),
        entries=entries,
        result=final_result,
        final_position=game.position,
        source_encoding=encoding,
        header_comment=header_comment,
    )
