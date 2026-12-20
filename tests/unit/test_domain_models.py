"""将棋ドメインモデル基礎・40 枚保存不変条件の単体テスト (CN-DOM-INV-001, CN-RULE-001)."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

from shogi_mcp.domain import (
    ALL_GAME_MODES,
    DEFAULT_GAME_MODE,
    STARTING_SFEN,
    Board,
    CapturedPieces,
    GameEndReason,
    GameMode,
    GameResult,
    Move,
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
    assert win.summary_ja == "先手の勝ち（詰み）"
    draw = GameResult(winner=None, reason=GameEndReason.REPETITION)
    assert draw.is_draw
    assert draw.summary_ja == "引き分け（千日手）"

    with pytest.raises(ValueError):
        GameResult(winner=Turn.SENTE, reason=GameEndReason.REPETITION)
    with pytest.raises(ValueError):
        GameResult(winner=None, reason=GameEndReason.CHECKMATE)
    with pytest.raises(ValueError):
        Move(to_square=Square(7, 7), from_square=Square(7, 7))


def test_domain_layer_only_imports_stdlib_and_domain() -> None:
    """domain 層が Python 標準ライブラリおよび自パッケージのみに依存すること (レイヤー境界規約)."""
    domain_dir = Path(__file__).resolve().parents[2] / "src" / "shogi_mcp" / "domain"
    allowed_roots = set(sys.stdlib_module_names)

    for py_file in domain_dir.rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    assert root in allowed_roots or alias.name.startswith("shogi_mcp.domain")
            elif isinstance(node, ast.ImportFrom):
                if node.level > 0:
                    # 相対親パッケージ参照 (level >= 2) は禁止
                    assert node.level == 1
                    continue
                assert node.module is not None
                root = node.module.split(".")[0]
                assert root in allowed_roots or node.module.startswith("shogi_mcp.domain")


def test_game_mode_enum_display_and_from_raw_fallback() -> None:
    """GameMode の値・日本語表示名・安全なパースとフォールバックを検証する (CN-COACH-001)."""
    assert GameMode.NORMAL.value == "normal"
    assert GameMode.COACHING.value == "coaching"
    assert GameMode.NORMAL.display_ja == "通常対局"
    assert GameMode.COACHING.display_ja == "コーチングモード"
    assert DEFAULT_GAME_MODE is GameMode.NORMAL
    assert ALL_GAME_MODES == (GameMode.NORMAL, GameMode.COACHING)

    # 正常パース（列挙値・英語・大小文字・空白・日本語別名）
    assert GameMode.from_raw(GameMode.COACHING) is GameMode.COACHING
    assert GameMode.from_raw(GameMode.NORMAL) is GameMode.NORMAL
    for raw_normal in ("normal", "NORMAL", "  Normal  ", "通常", "通常対局"):
        assert GameMode.from_raw(raw_normal) is GameMode.NORMAL
    for raw_coaching in ("coaching", "COACHING", "  coach ", "コーチング", "コーチングモード"):
        assert GameMode.from_raw(raw_coaching) is GameMode.COACHING

    # 不正値・非文字列時は安全な既定値（または指定 default）へフォールバック
    for invalid in ("", "unknown", "vs_bot", None, 123, ["coaching"]):
        assert GameMode.from_raw(invalid) is GameMode.NORMAL
        assert GameMode.from_raw(invalid, default=GameMode.COACHING) is GameMode.COACHING
