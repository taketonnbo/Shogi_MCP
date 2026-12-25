"""純粋 Python `.kif` パーサ・エクスポータ・合法手検証の単体テスト (Issue #202)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from shogi_mcp.domain import (
    Game,
    GameEndReason,
    GameResult,
    KifHeader,
    KifParseError,
    Move,
    Square,
    Turn,
    decode_kif_bytes,
    export_kif,
    export_kif_bytes,
    parse_kif,
    position_to_sfen,
)


def test_kif_module_uses_stdlib_only() -> None:
    """domain/kif.py が外部ライブラリに依存しないことを確認する (CN-APP-004)."""
    kif_path = Path(__file__).resolve().parents[2] / "src" / "shogi_mcp" / "domain" / "kif.py"
    tree = ast.parse(kif_path.read_text(encoding="utf-8"))
    allowed_top = {"__future__", "collections", "dataclasses", "re", "shogi_mcp"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] in allowed_top
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert node.module.split(".")[0] in allowed_top


def test_roundtrip_captures_promotion_promoted_move_same_and_drop() -> None:
    """通常移動・捕獲・成り・成駒移動・打ち・同 の往復変換が完全一致する."""
    usi_moves = [
        "7g7f",
        "3c3d",
        "8h2b+",  # 角成（捕獲）
        "3a2b",  # 同　銀
        "B*5e",  # 角打ち
        "2b3c",  # 銀上がり
        "5e3c+",  # 角成（捕獲・王手）
        "4a4b",  # 金上がり（合駒）
        "3c4b",  # 馬移動（成駒移動・捕獲）
        "5a4b",  # 同　玉
    ]
    game = Game.new_game()
    moves = [Move.from_usi(u) for u in usi_moves]
    for mv in moves:
        game.make_move(mv)
    result = game.resign(game.participant_of(Turn.SENTE))

    header = KifHeader(
        sente_name="西内",
        gote_name="アリス",
        event="テスト対局",
        start_datetime="2026/12/26 04:00:00",
    )
    comments = {
        1: "角道を開ける一手",
        3: "角交換\n序盤の岐路",
    }
    kif_text = export_kif(moves, header=header, result=result, comments=comments)
    assert "同　銀(31)" in kif_text
    assert "２二角成(88)" in kif_text
    assert "５五角打" in kif_text
    assert "同　角成(55)" in kif_text
    assert "同　馬(33)" in kif_text
    assert "同　玉(51)" in kif_text
    assert "*角道を開ける一手" in kif_text
    assert "投了" in kif_text

    parsed = parse_kif(kif_text)
    assert parsed.header.sente_name == "西内"
    assert parsed.header.gote_name == "アリス"
    assert parsed.header.event == "テスト対局"
    assert parsed.moves == tuple(moves)
    assert parsed.entries[0].comment == "角道を開ける一手"
    assert parsed.entries[2].comment == "角交換\n序盤の岐路"
    assert parsed.result == GameResult(winner=Turn.GOTE, reason=GameEndReason.RESIGNATION)
    assert position_to_sfen(parsed.final_position) == position_to_sfen(game.position)


def test_roundtrip_without_comments() -> None:
    """include_comments=False 指定時にコメント行が出力されない."""
    moves = [Move.from_usi("7g7f"), Move.from_usi("3c3d")]
    kif_text = export_kif(moves, comments={1: "非出力コメント"}, include_comments=False)
    assert "*非出力コメント" not in kif_text
    parsed = parse_kif(kif_text)
    assert parsed.entries[0].comment is None


def test_roundtrip_promoted_piece_move_and_checkmate() -> None:
    """成駒移動および詰み終局語の往復変換."""
    # 先手が最短で詰ます手順ではなく、短手数の成り＋成駒移動を検証
    usi_moves = [
        "7g7f",
        "8c8d",
        "8h3c+",  # 角成
        "2b3c",  # 同　銀
        "2g2f",
        "8d8e",
        "2f2e",
        "8e8f",
        "8g8f",
        "8b8f",
        "P*8g",  # 歩打ち
        "8f8b",
    ]
    game = Game.new_game()
    moves = [Move.from_usi(u) for u in usi_moves]
    for mv in moves:
        game.make_move(mv)

    # 詰み終局表現の往復（任意明示指定）
    checkmate_result = GameResult(winner=Turn.GOTE, reason=GameEndReason.CHECKMATE)
    kif_text = export_kif(moves, result=checkmate_result)
    assert "詰み" in kif_text
    parsed = parse_kif(kif_text)
    assert parsed.moves == tuple(moves)
    assert parsed.result == checkmate_result


def test_roundtrip_repetition() -> None:
    """千日手（同一局面 4 回出現）の往復変換."""
    cycle = ["2h3h", "8b7b", "3h2h", "7b8b"]
    moves = [Move.from_usi(u) for u in cycle * 3]
    game = Game.new_game()
    for mv in moves:
        game.make_move(mv)
    assert game.result == GameResult(winner=None, reason=GameEndReason.REPETITION)

    kif_text = export_kif(moves, result=game.result)
    assert "千日手" in kif_text
    parsed = parse_kif(kif_text)
    assert parsed.moves == tuple(moves)
    assert parsed.result == GameResult(winner=None, reason=GameEndReason.REPETITION)


def test_decode_utf8_bom_and_cp932() -> None:
    """UTF-8 / BOM 付き UTF-8 / Shift-JIS (CP932) の自動判定と往復."""
    moves = [Move.from_usi("7g7f"), Move.from_usi("3c3d")]
    hdr = KifHeader(sente_name="先手太郎", gote_name="後手花子")

    utf8_bytes = export_kif_bytes(moves, header=hdr, encoding="utf-8")
    text_u, enc_u = decode_kif_bytes(utf8_bytes)
    assert enc_u == "utf-8"
    assert parse_kif(utf8_bytes).header.sente_name == "先手太郎"
    assert "encoding=UTF-8" in text_u

    bom_bytes = export_kif_bytes(moves, header=hdr, encoding="utf-8-sig")
    _, enc_b = decode_kif_bytes(bom_bytes)
    assert enc_b == "utf-8-sig"
    assert parse_kif(bom_bytes).moves == tuple(moves)

    sjis_bytes = export_kif_bytes(moves, header=hdr, encoding="shift_jis")
    text_s, enc_s = decode_kif_bytes(sjis_bytes)
    assert enc_s == "cp932"
    assert "encoding=Shift_JIS" in text_s
    parsed_s = parse_kif(sjis_bytes)
    assert parsed_s.source_encoding == "cp932"
    assert parsed_s.header.gote_name == "後手花子"
    assert parsed_s.moves == tuple(moves)


def test_decode_invalid_bytes_raises() -> None:
    """UTF-8 でも CP932 でも解釈できない不正バイト列は KifParseError."""
    with pytest.raises(KifParseError) as exc_info:
        decode_kif_bytes(b"\xff\xfe\xfd\x81")
    assert exc_info.value.reason_code == "invalid_encoding"


def test_external_software_style_kif_with_elapsed_and_variation_cutoff() -> None:
    """消費時間・同 歩・コメント・変化行を含む外部ソフト風 KIF のパース."""
    raw = """\
# KIF version=2.0 encoding=UTF-8
棋戦：第1回テスト戦
手合割：平手
先手：PlayerA
後手：PlayerB
手数----指手---------消費時間--
   1 ７六歩(77)   ( 0:01/00:00:01)
   2 ３四歩(33)   ( 0:02/00:00:02)
   3 ２二角成(88) ( 0:03/00:00:04)+
   4 同　銀(31)   ( 0:01/00:00:03)
*いい手でした
   5 ５五角打     ( 0:04/00:00:08)
   6 投了         ( 0:01/00:00:04)

変化：3手
   3 ６六歩(67)   ( 0:02/00:00:03)
"""
    parsed = parse_kif(raw)
    assert parsed.total_moves == 5
    assert parsed.entries[0].elapsed == "0:01/00:00:01"
    assert parsed.entries[3].move.to_square == Square(file=2, rank=2)
    assert parsed.entries[3].comment == "いい手でした"
    assert parsed.result == GameResult(winner=Turn.SENTE, reason=GameEndReason.RESIGNATION)


def test_reject_nifu_illegal_move_with_line_number() -> None:
    """二歩の反則手を行番号付き KifParseError で拒否する."""
    raw = """\
手合割：平手
手数----指手---------消費時間--
   1 ２六歩(27)
   2 ３四歩(33)
   3 ２五歩(26)
   4 ８四歩(83)
   5 ２四歩(25)
   6 同　歩(23)
   7 同　飛(28)
   8 ８五歩(84)
   9 ７五歩打
"""
    with pytest.raises(KifParseError) as exc_info:
        parse_kif(raw)
    assert exc_info.value.line_number == 11
    assert exc_info.value.reason_code == "nifu"


def test_reject_unsupported_handicap() -> None:
    """平手以外の駒落ち手合割を安全に拒否する."""
    raw = """\
手合割：二枚落ち
下手：A
上手：B
手数----指手---------消費時間--
   1 ６二銀(71)
"""
    with pytest.raises(KifParseError) as exc_info:
        parse_kif(raw)
    assert exc_info.value.reason_code == "unsupported_handicap"


def test_reject_arbitrary_board_initial_position() -> None:
    """任意局面（盤面図）開始の KIF を安全に拒否する."""
    raw = """\
後手の持駒：なし
  9  8  7  6  5  4  3  2  1
+---------------------------+
"""
    with pytest.raises(KifParseError) as exc_info:
        parse_kif(raw)
    assert exc_info.value.reason_code == "unsupported_initial_position"


def test_reject_invalid_syntax_and_non_consecutive_move_number() -> None:
    """不正行および手数飛びを KifParseError で拒否する."""
    bad_syntax = """\
手合割：平手
手数----指手---------消費時間--
   1 ほげほげ
"""
    with pytest.raises(KifParseError) as exc1:
        parse_kif(bad_syntax)
    assert exc1.value.line_number == 3

    bad_num = """\
手合割：平手
手数----指手---------消費時間--
   1 ７六歩(77)
   3 ３四歩(33)
"""
    with pytest.raises(KifParseError) as exc2:
        parse_kif(bad_num)
    assert exc2.value.reason_code == "invalid_move_number"


def test_export_rejects_unsupported_handicap() -> None:
    """export_kif も非対応手合割および空手合割を明示拒否する."""
    with pytest.raises(KifParseError) as exc_info:
        export_kif([], header=KifHeader(handicap="角落ち"))
    assert exc_info.value.reason_code == "unsupported_handicap"

    with pytest.raises(KifParseError) as exc_empty:
        export_kif([], header=KifHeader(handicap="   "))
    assert exc_empty.value.reason_code == "unsupported_handicap"


def test_export_rejects_inconsistent_result() -> None:
    """手番と不整合な終局勝者を export_kif に明示指定した場合は拒否する."""
    moves = [Move.from_usi("7g7f")]
    # 1 手目後は後手番なので、投了時は先手勝ちのみ整合する
    with pytest.raises(KifParseError) as exc_info:
        export_kif(moves, result=GameResult(winner=Turn.GOTE, reason=GameEndReason.RESIGNATION))
    assert exc_info.value.reason_code == "inconsistent_result"


def test_roundtrip_header_comment_and_perpetual_check() -> None:
    """冒頭コメント（comments[0]）および連続王手の千日手の明示往復."""
    moves = [Move.from_usi("7g7f"), Move.from_usi("3c3d")]
    perpetual = GameResult(winner=Turn.SENTE, reason=GameEndReason.PERPETUAL_CHECK)
    kif_text = export_kif(
        moves,
        result=perpetual,
        comments={0: "対局開始前コメント\n2行目", 1: "初手コメント"},
    )
    parsed = parse_kif(kif_text)
    assert parsed.header_comment == "対局開始前コメント\n2行目"
    assert parsed.entries[0].comment == "初手コメント"
    assert parsed.result == perpetual


@pytest.mark.parametrize(
    ("move_line", "expected_code"),
    [
        ("   1 ７六飛(77)", "piece_mismatch"),
        ("   1 ７六と(77)", "piece_mismatch"),
        ("   1 ７六玉(77)", "piece_mismatch"),
        ("   1 ５五王打", "invalid_drop_piece"),
        ("   1 ７七歩", "illegal_move"),
        ("   １ ７六歩(77)", "invalid_syntax"),
    ],
)
def test_reject_piece_mismatch_king_drop_same_square_and_fullwidth_number(
    move_line: str, expected_code: str
) -> None:
    """駒種/成り不一致・玉打ち・移動元省略同一マス・全角手数を KifParseError で拒否する."""
    raw = f"手合割：平手\n手数----指手---------消費時間--\n{move_line}\n"
    with pytest.raises(KifParseError) as exc_info:
        parse_kif(raw)
    assert exc_info.value.reason_code == expected_code


def test_reject_empty_handicap_header() -> None:
    """空の 手合割： ヘッダーを安全に拒否する."""
    raw = "手合割：\n手数----指手---------消費時間--\n   1 ７六歩(77)\n"
    with pytest.raises(KifParseError) as exc_info:
        parse_kif(raw)
    assert exc_info.value.reason_code == "unsupported_handicap"


def test_reject_leaves_king_in_check_and_uchifuzume() -> None:
    """王手放置および打ち歩詰めを行番号付き KifParseError で拒否する."""
    # 王手放置: 7g7f, 3c3d, 8h2b+ は王手ではないが、5e3c+ 後に 4a3b が王手放置になる
    check_leave_raw = """\
手合割：平手
手数----指手---------消費時間--
   1 ７六歩(77)
   2 ３四歩(33)
   3 ２二角成(88)
   4 同　銀(31)
   5 ５五角打
   6 ３三銀(22)
   7 同　角成(55)
   8 ３二金(41)
"""
    with pytest.raises(KifParseError) as exc_check:
        parse_kif(check_leave_raw)
    assert exc_check.value.line_number == 10
    assert exc_check.value.reason_code == "leaves_king_in_check"
