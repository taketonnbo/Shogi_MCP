"""SFEN / USI 相互変換および盤面フォーマットの単体テスト (CN-RULE-009)."""

from __future__ import annotations

import pytest

from shogi_mcp.domain import (
    STARTING_SFEN,
    InvalidSfenError,
    InvalidUsiError,
    Move,
    Piece,
    PieceType,
    Square,
    Turn,
    create_initial_position,
    format_board_human,
    position_to_sfen,
    sfen_to_position,
)


@pytest.mark.parametrize(
    "usi,expected_drop,expected_promote",
    [
        ("7g7f", None, False),
        ("8h2b+", None, True),
        ("P*5e", PieceType.PAWN, False),
        ("R*1a", PieceType.ROOK, False),
        ("G*9i", PieceType.GOLD, False),
    ],
)
def test_move_usi_roundtrip(
    usi: str,
    expected_drop: PieceType | None,
    expected_promote: bool,
) -> None:
    """標準 USI 指し手が Move へ一意に解釈・再シリアライズできること (CN-RULE-009)."""
    mv = Move.from_usi(usi)
    assert mv.drop_piece is expected_drop
    assert mv.promote is expected_promote
    assert mv.is_drop is (expected_drop is not None)
    assert mv.to_usi() == usi


@pytest.mark.parametrize(
    "bad_usi",
    [
        "",
        "   ",
        "7g",
        "0g7f",
        "7j7f",
        "7g7g",
        "7g7f-",
        "K*5e",
        "p*5e",
        "X*5e",
        "P*5e+",
        "7g7f++",
        "²g7f",
        "７g７f",
        "P*²e",
        "P*５e",
    ],
)
def test_move_from_usi_rejects_invalid_strings(bad_usi: str) -> None:
    """不正な USI 文字列（非 ASCII / 全角数字含む）が InvalidUsiError として拒否されること."""
    with pytest.raises(InvalidUsiError) as exc_info:
        Move.from_usi(bad_usi)
    assert exc_info.value.move_usi == bad_usi


def test_sfen_roundtrip_with_promoted_and_captured_pieces() -> None:
    """成駒・双方持ち駒・後手番・手数を含む SFEN が往復一致すること (CN-RULE-009)."""
    sfen = "lnsgkgsnl/1r5+B1/pppppp1pp/6p2/9/2P6/PP1PPPPPP/7R1/LNSGKGSNL w B 4"
    pos = sfen_to_position(sfen, validate_conservation=True)
    assert pos.turn is Turn.GOTE
    assert pos.move_number == 3
    assert pos.sente_captured.count(PieceType.BISHOP) == 1
    assert pos.board.get(Square(2, 2)) == Piece(Turn.SENTE, PieceType.BISHOP, promoted=True)
    assert position_to_sfen(pos) == sfen


def test_sfen_multi_digit_hand_count() -> None:
    """2 桁の持ち駒枚数（例: 18 枚以下の複数歩）を正しく往復変換できること."""
    sfen = "4k4/9/9/9/9/9/9/9/4K4 b 2R2B4G4S4N4L18P 12"
    pos = sfen_to_position(sfen, validate_conservation=True)
    assert pos.sente_captured.count(PieceType.PAWN) == 18
    assert pos.move_number == 11
    assert position_to_sfen(pos) == sfen


@pytest.mark.parametrize(
    "bad_sfen",
    [
        "",
        "invalid",
        "lnsgkgsnl/1r5b1/ppppppppp b - 1",  # 段数不足
        "lnsgkgsnl/1r5b1/ppppppppp/9/9/9/PPPPPPPPP/1B5R1/LNSGKGSNL x - 1",  # 手番不正
        "lnsgkgsnl/1r5b1/ppppppppp/9/9/9/PPPPPPPPP/1B5R1/LNSGKGSNL b K 1",  # 玉の持ち駒
        "lnsgkgsnl/1r5b1/ppppppppp/9/9/9/PPPPPPPPP/1B5R1/LNSGKGSNL b - 0",  # 手数 0
        "lnsgkgsnl/1r5b1/ppppppppp/9/9/9/PPPPPPPPP/1B5R1/LNSGKGSN2 b - 1",  # 10 マス超過
        "lnsgkgsnl/1r5b1/ppppppppp/9/9/9/PPPPPPPPP/1B5R1/LNSGKGSN+ b - 1",  # 末尾 +
        "lnsgkgsnl/1r5b1/ppppppppp/9/9/9/PPPPPPPPP/1B5R1/LNSGKGSNL b - ²",  # 非 ASCII 手数
        "lnsgkgsnl/1r5b1/ppppppppp/9/9/9/PPPPPPPPP/1B5R1/LNSGKGSNL b - １",  # 全角手数
        "lnsgkgsnl/1r5b1/ppppppppp/９/9/9/PPPPPPPPP/1B5R1/LNSGKGSNL b - 1",  # 全角空きマス
        "lnsgkgsnl/1r5b1/ppppppppp/²7/9/9/PPPPPPPPP/1B5R1/LNSGKGSNL b - 1",  # 非 ASCII 空きマス
        "lnsgkgsnl/1r5b1/ppppppppp/9/9/9/PPPPPPPPP/1B5R1/LNSGKGSNL b ²P 1",  # 非 ASCII 持ち駒数
        "lnsgkgsnl/1r5b1/ppppppppp/9/9/9/PPPPPPPPP/1B5R1/LNSGKGSNL b ２P 1",  # 全角持ち駒数
    ],
)
def test_sfen_to_position_rejects_invalid_sfen(bad_sfen: str) -> None:
    """不正な SFEN 文字列が InvalidSfenError で拒否されること."""
    with pytest.raises(InvalidSfenError):
        sfen_to_position(bad_sfen)


def test_format_board_human_contains_key_elements() -> None:
    """人間向けテキスト盤面表現に筋・段・持ち駒・手番・手数が含まれること."""
    pos = create_initial_position()
    text = format_board_human(pos)
    assert "9  8  7  6  5  4  3  2  1" in text
    assert "後手の持駒: なし" in text
    assert "先手の持駒: なし" in text
    assert "手番: 先手 / 手数: 0" in text
    assert "玉" in text
    assert "v王" in text
    assert position_to_sfen(pos) == STARTING_SFEN
