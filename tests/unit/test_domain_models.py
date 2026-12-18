"""将棋ドメインモデル基礎・40 枚保存不変条件の単体テスト (CN-DOM-INV-001, CN-RULE-001)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from shogi_mcp.domain import (
    STARTING_SFEN,
    Board,
    CapturedPieces,
    GameEndReason,
    GameResult,
    Participant,
    Piece,
    PieceConservationError,
    PieceType,
    Position,
    Square,
    Turn,
    create_initial_position,
    position_to_sfen,
)


def test_initial_position_matches_standard_hirate() -> None:
    """平手初期局面が標準配置・手数 0・先手番・持ち駒なしで生成されること (CN-RULE-001)."""
    pos = create_initial_position()
    assert pos.turn is Turn.SENTE
    assert pos.move_number == 0
    assert pos.sente_captured.is_empty()
    assert pos.gote_captured.is_empty()
    assert position_to_sfen(pos) == STARTING_SFEN

    # 代表的な初期配置の確認
    assert pos.board.get(Square(5, 9)) == Piece(Turn.SENTE, PieceType.KING)
    assert pos.board.get(Square(5, 1)) == Piece(Turn.GOTE, PieceType.KING)
    assert pos.board.get(Square(2, 8)) == Piece(Turn.SENTE, PieceType.ROOK)
    assert pos.board.get(Square(8, 8)) == Piece(Turn.SENTE, PieceType.BISHOP)
    assert pos.board.get(Square(8, 2)) == Piece(Turn.GOTE, PieceType.ROOK)
    assert pos.board.get(Square(2, 2)) == Piece(Turn.GOTE, PieceType.BISHOP)
    assert pos.board.get(Square(5, 5)) is None

    # 40 枚保存不変条件 (CN-DOM-INV-001)
    pos.validate_piece_conservation()
    assert sum(pos.piece_counts().values()) == 40


def test_piece_conservation_detects_missing_or_extra_pieces() -> None:
    """40 枚保存則違反（駒の欠落・過剰・玉の欠落）を検出すること (CN-DOM-INV-001)."""
    pos = create_initial_position()

    # 歩が 1 枚欠落した盤面
    missing_pawn_board = pos.board.with_piece(Square(7, 7), None)
    broken = Position(
        board=missing_pawn_board,
        sente_captured=CapturedPieces.empty(),
        gote_captured=CapturedPieces.empty(),
        turn=Turn.SENTE,
    )
    with pytest.raises(PieceConservationError):
        broken.validate_piece_conservation()

    # 持ち駒に歩を 1 枚戻せば 40 枚保存が回復する
    recovered = Position(
        board=missing_pawn_board,
        sente_captured=CapturedPieces.empty().add(PieceType.PAWN),
        gote_captured=CapturedPieces.empty(),
        turn=Turn.SENTE,
    )
    recovered.validate_piece_conservation()

    # 成駒も元の駒種として計上される
    promoted_board = pos.board.with_piece(Square(7, 7), Piece(Turn.SENTE, PieceType.PAWN, True))
    promoted_pos = Position(
        board=promoted_board,
        sente_captured=CapturedPieces.empty(),
        gote_captured=CapturedPieces.empty(),
        turn=Turn.SENTE,
    )
    promoted_pos.validate_piece_conservation()

    # 玉が片方 2 枚（先手玉2・後手玉0）は違反
    two_sente_kings = pos.board.with_piece(Square(5, 1), Piece(Turn.SENTE, PieceType.KING))
    invalid_kings = Position(
        board=two_sente_kings,
        sente_captured=CapturedPieces.empty(),
        gote_captured=CapturedPieces.empty(),
        turn=Turn.SENTE,
    )
    with pytest.raises(PieceConservationError):
        invalid_kings.validate_piece_conservation()


def test_piece_promotion_constraints() -> None:
    """金・玉は成り不可、その他の駒種は成り・不成変換できること."""
    for pt in (PieceType.GOLD, PieceType.KING):
        assert not pt.can_promote
        with pytest.raises(ValueError):
            Piece(Turn.SENTE, pt, promoted=True)

    pawn = Piece(Turn.SENTE, PieceType.PAWN)
    tokin = pawn.as_promoted()
    assert tokin.promoted is True
    assert tokin.kanji == "と"
    assert tokin.demoted() == pawn


def test_captured_pieces_operations() -> None:
    """持ち駒の加減算・イミュータブル性・玉追加拒否を確認する."""
    empty = CapturedPieces.empty()
    h1 = empty.add(PieceType.PAWN, 2).add(PieceType.ROOK)
    assert empty.is_empty()
    assert h1.count(PieceType.PAWN) == 2
    assert h1.count(PieceType.ROOK) == 1
    assert h1.total_count() == 3
    assert list(h1.to_dict().keys()) == [PieceType.ROOK, PieceType.PAWN]

    h2 = h1.remove(PieceType.PAWN)
    assert h2.count(PieceType.PAWN) == 1
    with pytest.raises(ValueError):
        h2.remove(PieceType.GOLD)
    with pytest.raises(ValueError):
        empty.add(PieceType.KING)


def test_square_and_board_boundaries() -> None:
    """座標境界・敵陣判定・盤面ハッシュ可能性を確認する."""
    with pytest.raises(ValueError):
        Square(0, 1)
    with pytest.raises(ValueError):
        Square(1, 10)

    sq = Square(7, 7)
    assert Square.from_index(sq.index) == sq
    assert Square(5, 3).is_promotion_zone(Turn.SENTE)
    assert not Square(5, 4).is_promotion_zone(Turn.SENTE)
    assert Square(5, 7).is_promotion_zone(Turn.GOTE)
    assert not Square(5, 6).is_promotion_zone(Turn.GOTE)

    b1 = Board.empty().with_piece(Square(5, 5), Piece(Turn.SENTE, PieceType.GOLD))
    b2 = Board.empty().with_piece(Square(5, 5), Piece(Turn.SENTE, PieceType.GOLD))
    assert b1 == b2
    assert hash(b1) == hash(b2)


def test_enums_and_game_result_display() -> None:
    """手番・参加者・終局結果の表示属性を確認する."""
    assert Turn.SENTE.opponent is Turn.GOTE
    assert Turn.GOTE.opponent is Turn.SENTE
    assert Participant.HUMAN.display_ja == "人間"
    assert Participant.AGENT.display_ja == "エージェント"

    win = GameResult(winner=Turn.SENTE, reason=GameEndReason.CHECKMATE)
    assert not win.is_draw
    assert "先手の勝ち" in win.summary_ja
    draw = GameResult(winner=None, reason=GameEndReason.REPETITION)
    assert draw.is_draw
    assert "引き分け" in draw.summary_ja


def test_domain_layer_has_no_external_framework_imports() -> None:
    """domain 層が PySide6 / mcp / application / gui へ一切依存しないこと (レイヤー境界規約)."""
    domain_dir = Path(__file__).resolve().parents[2] / "src" / "shogi_mcp" / "domain"
    forbidden_roots = {"PySide6", "mcp", "uvicorn", "httpx", "starlette"}
    forbidden_internal = {"shogi_mcp.application", "shogi_mcp.mcp_server", "shogi_mcp.gui"}

    for py_file in domain_dir.glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in forbidden_roots
                    assert not any(alias.name.startswith(p) for p in forbidden_internal)
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert node.module.split(".")[0] not in forbidden_roots
                assert not any(node.module.startswith(p) for p in forbidden_internal)
