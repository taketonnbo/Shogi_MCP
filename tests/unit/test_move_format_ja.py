"""日本語将棋表記フォーマッター (Square.to_ja / Turn.symbol_ja / format_move_ja) の単体テスト."""

from __future__ import annotations

import pytest

from shogi_mcp.domain import (
    Game,
    Move,
    Participant,
    Square,
    Turn,
    apply_move,
    create_initial_position,
    format_move_ja,
    sfen_to_position,
)


@pytest.mark.parametrize(
    "file,rank,expected",
    [
        (1, 1, "1一"),
        (2, 2, "2二"),
        (3, 3, "3三"),
        (4, 4, "4四"),
        (5, 5, "5五"),
        (6, 6, "6六"),
        (7, 7, "7七"),
        (8, 8, "8八"),
        (9, 9, "9九"),
    ],
)
def test_square_to_ja(file: int, rank: int, expected: str) -> None:
    """Square.to_ja() が盤面座標と一致する「筋(算用数字)+段(漢数字)」を返すこと."""
    assert Square(file=file, rank=rank).to_ja() == expected


def test_turn_symbol_ja() -> None:
    """Turn.symbol_ja が先手='▲'・後手='△' を返すこと."""
    assert Turn.SENTE.symbol_ja == "▲"
    assert Turn.GOTE.symbol_ja == "△"


def test_format_move_ja_normal_moves_sente_and_gote() -> None:
    """通常移動（先手・後手）が `{先後}{移動先}{駒}({移動元})` 形式で整形されること."""
    pos0 = create_initial_position()
    m1 = Move.from_usi("7g7f")
    pos1 = apply_move(pos0, m1)
    assert format_move_ja(m1, pos1) == "▲7六歩(7七)"

    m2 = Move.from_usi("3c3d")
    pos2 = apply_move(pos1, m2)
    assert format_move_ja(m2, pos2) == "△3四歩(3三)"

    # 後手の銀移動 (3a2b -> △2二銀(3一))
    pos_silver_before = sfen_to_position(
        "lnsgkgsnl/1r7/pppppp1pp/6p2/9/2P6/PP1PPPPPP/1B5R1/LNSGKGSNL w b 4",
        validate_conservation=True,
    )
    m_silver = Move.from_usi("3a2b")
    pos_silver_after = apply_move(pos_silver_before, m_silver)
    assert format_move_ja(m_silver, pos_silver_after) == "△2二銀(3一)"


def test_format_move_ja_promotion_and_promoted_piece_movement() -> None:
    """成り移動は「成る前の駒種+成」、成駒の移動は成駒名のみで `成` が重複しないこと."""
    # 先手角が 8八 -> 2二 へ成る (▲2二角成(8八))
    pos_before_promo = sfen_to_position(
        "lnsgkgsnl/1r5b1/pppppp1pp/6p2/9/2P6/PP1PPPPPP/1B5R1/LNSGKGSNL b - 3",
        validate_conservation=True,
    )
    m_promo = Move.from_usi("8h2b+")
    pos_after_promo = apply_move(pos_before_promo, m_promo)
    assert format_move_ja(m_promo, pos_after_promo) == "▲2二角成(8八)"

    # 後手が1手指したあと、先手の馬が 2二 -> 5五 へ移動 (▲5五馬(2二))
    pos_after_gote = apply_move(pos_after_promo, Move.from_usi("3a3b"))
    m_horse = Move.from_usi("2b5e")
    pos_after_horse = apply_move(pos_after_gote, m_horse)
    assert format_move_ja(m_horse, pos_after_horse) == "▲5五馬(2二)"

    # 後手の歩成 (△5八歩成(5七)) と 成駒「と」の移動
    pos_gote_pawn = sfen_to_position(
        "4k4/9/9/9/9/9/4p4/9/8K w - 10",
        validate_conservation=False,
    )
    m_gote_promo = Move.from_usi("5g5h+")
    pos_gote_after = apply_move(pos_gote_pawn, m_gote_promo)
    assert format_move_ja(m_gote_promo, pos_gote_after) == "△5八歩成(5七)"

    pos_sente_pass = apply_move(pos_gote_after, Move.from_usi("1i2i"))
    m_tokin = Move.from_usi("5h5i")
    pos_tokin_after = apply_move(pos_sente_pass, m_tokin)
    assert format_move_ja(m_tokin, pos_tokin_after) == "△5九と(5八)"


def test_format_move_ja_drops() -> None:
    """持ち駒打ち（先手・後手）が `{先後}{打つ先}{駒}打` 形式で整形されること."""
    pos_drop_sente = sfen_to_position(
        "4k4/9/9/9/9/9/9/9/4K4 b P 1",
        validate_conservation=False,
    )
    m_drop_p = Move.from_usi("P*5e")
    pos_after_p = apply_move(pos_drop_sente, m_drop_p)
    assert format_move_ja(m_drop_p, pos_after_p) == "▲5五歩打"

    pos_drop_gote = sfen_to_position(
        "4k4/9/9/9/9/9/9/9/4K4 w s 2",
        validate_conservation=False,
    )
    m_drop_s = Move.from_usi("S*4d")
    pos_after_s = apply_move(pos_drop_gote, m_drop_s)
    assert format_move_ja(m_drop_s, pos_after_s) == "△4四銀打"


def test_format_move_ja_king_kanji_sente_and_gote() -> None:
    """先手は「玉」、後手は「王」で整形されること."""
    pos_sente_king = sfen_to_position(
        "4k4/9/9/9/9/9/9/9/4K4 b - 1",
        validate_conservation=False,
    )
    m_sente_king = Move.from_usi("5i6h")
    pos_after_sk = apply_move(pos_sente_king, m_sente_king)
    assert format_move_ja(m_sente_king, pos_after_sk) == "▲6八玉(5九)"

    m_gote_king = Move.from_usi("5a4b")
    pos_after_gk = apply_move(pos_after_sk, m_gote_king)
    assert format_move_ja(m_gote_king, pos_after_gk) == "△4二王(5一)"


def test_format_move_ja_preserved_after_resign() -> None:
    """投了後も直前手の先後記号・駒名が崩れないこと."""
    game = Game.new_game(human_turn=Turn.SENTE)
    game.make_move(Move.from_usi("7g7f"), participant=Participant.HUMAN)
    game.resign(Participant.AGENT)
    assert game.last_move is not None
    assert format_move_ja(game.last_move, game.position) == "▲7六歩(7七)"


def test_format_move_ja_fallback_when_destination_square_is_empty() -> None:
    """移動先に駒が存在しない不整合局面でも例外を送出せずフォールバック文字列を返すこと."""
    empty_pos = sfen_to_position("4k4/9/9/9/9/9/9/9/4K4 w - 2", validate_conservation=False)
    move = Move.from_usi("7g7f")
    result = format_move_ja(move, empty_pos)
    assert result == "▲7六(7七)"
