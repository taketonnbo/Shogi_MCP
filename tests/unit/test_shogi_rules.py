"""本将棋ルールエンジンの単体テスト (CN-RULE-001〜007, CN-RULE-INV-001〜003)."""

from __future__ import annotations

import pytest

from shogi_mcp.domain import (
    HAND_PIECE_ORDER,
    IllegalMoveError,
    Move,
    Piece,
    PieceType,
    Position,
    Square,
    Turn,
    apply_move,
    create_initial_position,
    generate_legal_moves,
    is_checkmate,
    is_in_check,
    is_square_attacked,
    list_attackers,
    list_piece_attack_squares,
    sfen_to_position,
    validate_move,
)


def test_initial_position_has_exactly_30_legal_moves() -> None:
    """平手初期局面の合法手が決定論的に正確に 30 手であること (CN-RULE-001, CN-RULE-INV-003)."""
    pos = create_initial_position()
    moves_a = generate_legal_moves(pos)
    moves_b = generate_legal_moves(pos)
    assert moves_a == moves_b
    assert len(moves_a) == 30
    usis = [m.to_usi() for m in moves_a]
    assert usis == sorted(usis)
    assert "7g7f" in usis
    assert "2g2f" in usis
    assert "2h6h" in usis


def test_capture_demotes_promoted_piece_into_hand() -> None:
    """成駒を捕獲したとき元の駒種に戻って手番側の持ち駒へ加わること (CN-RULE-002)."""
    # 先手飛車 5e が後手龍 5b (+r) を捕獲する局面
    pos = sfen_to_position("4k4/4+r4/9/9/4R4/9/9/9/4K4 b - 1", validate_conservation=False)
    next_pos = apply_move(pos, Move.from_usi("5e5b+"))
    assert next_pos.board.get(Square(5, 5)) is None
    assert next_pos.board.get(Square(5, 2)) == Piece(Turn.SENTE, PieceType.ROOK, promoted=True)
    assert next_pos.sente_captured.count(PieceType.ROOK) == 1
    assert next_pos.turn is Turn.GOTE
    assert next_pos.move_number == 1


def test_promotion_optional_and_forced_rules() -> None:
    """敵陣成り／不成および強制成り（歩・香の最終段、桂の最終 2 段）を検証する (CN-RULE-003)."""
    # 1. 先手歩 5b -> 5a: 強制成り（不成は非合法）
    pos_pawn = sfen_to_position("3k5/4P4/9/9/9/9/9/9/4K4 b - 1", validate_conservation=False)
    with pytest.raises(IllegalMoveError) as exc_info:
        apply_move(pos_pawn, Move.from_usi("5b5a"))
    assert exc_info.value.code == "must_promote"
    next_p = apply_move(pos_pawn, Move.from_usi("5b5a+"))
    assert next_p.board.get(Square(5, 1)) == Piece(Turn.SENTE, PieceType.PAWN, promoted=True)

    # 2. 先手香 1b -> 1a: 強制成り
    pos_lance = sfen_to_position("4k4/8L/9/9/9/9/9/9/4K4 b - 1", validate_conservation=False)
    with pytest.raises(IllegalMoveError) as exc_l:
        apply_move(pos_lance, Move.from_usi("1b1a"))
    assert exc_l.value.code == "must_promote"
    apply_move(pos_lance, Move.from_usi("1b1a+"))

    # 3. 先手桂 5d -> 4b: 2 段目は強制成り、5e -> 4c は任意
    pos_knight = sfen_to_position("4k4/9/9/4N4/9/9/9/9/4K4 b - 1", validate_conservation=False)
    with pytest.raises(IllegalMoveError) as exc_n:
        apply_move(pos_knight, Move.from_usi("5d4b"))
    assert exc_n.value.code == "must_promote"
    apply_move(pos_knight, Move.from_usi("5d4b+"))

    # 4. 敵陣進入・退出での成り任意（銀 5d -> 5c は成り・不成どちらも合法）
    pos_silver = sfen_to_position("4k4/9/9/4S4/9/9/9/9/4K4 b - 1", validate_conservation=False)
    apply_move(pos_silver, Move.from_usi("5d5c"))
    apply_move(pos_silver, Move.from_usi("5d5c+"))

    # 5. 敵陣から出る移動での成り任意（銀 5c -> 6d）
    pos_exit = sfen_to_position("4k4/9/4S4/9/9/9/9/9/4K4 b - 1", validate_conservation=False)
    apply_move(pos_exit, Move.from_usi("5c6d"))
    apply_move(pos_exit, Move.from_usi("5c6d+"))

    # 6. 金・敵陣外・既成駒への成り指定は非合法
    pos_gold = sfen_to_position("4k4/9/4G4/9/9/9/9/9/4K4 b - 1", validate_conservation=False)
    with pytest.raises(IllegalMoveError) as exc_g:
        apply_move(pos_gold, Move.from_usi("5c5b+"))
    assert exc_g.value.code == "cannot_promote"

    pos_out = sfen_to_position("4k4/9/9/9/4S4/9/9/9/4K4 b - 1", validate_conservation=False)
    with pytest.raises(IllegalMoveError) as exc_o:
        apply_move(pos_out, Move.from_usi("5e5d+"))
    assert exc_o.value.code == "cannot_promote"

    pos_already = sfen_to_position("4k4/9/4+P4/9/9/9/9/9/4K4 b - 1", validate_conservation=False)
    with pytest.raises(IllegalMoveError) as exc_a:
        apply_move(pos_already, Move.from_usi("5c5b+"))
    assert exc_a.value.code == "cannot_promote"


def test_drop_rules_and_no_future_moves_restriction() -> None:
    """持ち駒打ちの空きマス制約・行き所のない段禁止を検証する (CN-RULE-004)."""
    pos = sfen_to_position("4k4/9/9/9/9/9/9/9/4K4 b PLN 1", validate_conservation=False)

    # 歩・香の 1 段目打ちは禁止、2 段目は合法
    for usi in ("P*1a", "L*1a", "N*1a", "N*1b"):
        with pytest.raises(IllegalMoveError) as exc:
            apply_move(pos, Move.from_usi(usi))
        assert exc.value.code == "no_future_moves_drop"

    apply_move(pos, Move.from_usi("P*1b"))
    apply_move(pos, Move.from_usi("L*1b"))
    apply_move(pos, Move.from_usi("N*1c"))

    # 駒のあるマスへの打ちは禁止
    with pytest.raises(IllegalMoveError) as exc_occ:
        apply_move(pos, Move.from_usi("P*5a"))
    assert exc_occ.value.code == "occupied_target"

    # 所持していない駒の打ちは禁止
    with pytest.raises(IllegalMoveError) as exc_miss:
        apply_move(pos, Move.from_usi("G*5e"))
    assert exc_miss.value.code == "missing_captured_piece"


def test_nifu_prohibited_but_tokin_file_allowed() -> None:
    """二歩は禁止、と金が存在する筋への歩打ちは合法であること (CN-RULE-006)."""
    # 5 筋に未成歩、4 筋にと金がある局面
    pos = sfen_to_position("4k4/9/9/9/4P+P3/9/9/9/4K4 b P 1", validate_conservation=False)
    with pytest.raises(IllegalMoveError) as exc_nifu:
        apply_move(pos, Move.from_usi("P*5d"))
    assert exc_nifu.value.code == "nifu"
    assert Move.from_usi("P*5d") not in generate_legal_moves(pos)

    # と金のある 4 筋へは歩を打てる
    ok_move = Move.from_usi("P*4d")
    assert ok_move in generate_legal_moves(pos)
    apply_move(pos, ok_move)


def test_uchifuzume_prohibited_but_tsukifuzume_allowed() -> None:
    """打ち歩詰めは禁止、突き歩詰めおよび詰まない歩打ちは合法であること (CN-RULE-007)."""
    # 後手玉 5a、後手香 6a/4a（左右封鎖）、先手金 5c（5b へ利く）→ P*5b は打ち歩詰め！
    pos_drop_mate = sfen_to_position("3lkl3/9/4G4/9/9/9/9/9/4K4 b P 1", validate_conservation=False)
    with pytest.raises(IllegalMoveError) as exc:
        apply_move(pos_drop_mate, Move.from_usi("P*5b"))
    assert exc.value.code == "uchifuzume"
    assert Move.from_usi("P*5b") not in generate_legal_moves(pos_drop_mate)

    # 一方、5c に盤上の歩・両脇 6c/4c に先手金がいる局面で 5c5b（突き歩詰め）は合法！
    pos_push_mate = sfen_to_position(
        "3lkl3/9/3GPG3/9/9/9/9/9/4K4 b - 1", validate_conservation=False
    )
    push = Move.from_usi("5c5b")
    assert push in generate_legal_moves(pos_push_mate)
    after_push = apply_move(pos_push_mate, push)
    assert is_checkmate(after_push)

    # 打ち歩でも後手に金（4b に利く位置、例: 4a が金）があり取れるなら打ち歩詰めではないので合法
    pos_capturable = sfen_to_position(
        "3lkg3/9/4G4/9/9/9/9/9/4K4 b P 1", validate_conservation=False
    )
    assert Move.from_usi("P*5b") in generate_legal_moves(pos_capturable)
    apply_move(pos_capturable, Move.from_usi("P*5b"))


def test_check_evasion_and_self_check_prohibition() -> None:
    """王手放置および自殺手（ピンされた駒の移動・玉の利き進入）が禁止されること (CN-RULE-005)."""
    # 後手飛車を 5b へ配置して 5e 銀が先手玉 5i に対してピン状態を作る
    pos_pin = sfen_to_position("3kr4/4r4/9/9/4S4/9/9/9/4K4 b - 1", validate_conservation=False)
    # 5e 銀が 4d へ動くと 5b 飛車の利きが開いて自殺手
    with pytest.raises(IllegalMoveError) as exc_pin:
        apply_move(pos_pin, Move.from_usi("5e4d"))
    assert exc_pin.value.code == "leaves_king_in_check"
    # 5e 銀が 5d へまっすぐ進めばピン維持で合法
    apply_move(pos_pin, Move.from_usi("5e5d"))

    # 王手放置の禁止: 5b 飛車が 5i 玉へ直接王手
    pos_checked = sfen_to_position("3k5/4r4/9/9/9/9/9/8P/4K4 b - 1", validate_conservation=False)
    assert is_in_check(pos_checked.board, Turn.SENTE)
    with pytest.raises(IllegalMoveError) as exc_ignore:
        apply_move(pos_checked, Move.from_usi("1h1g"))
    assert exc_ignore.value.code == "leaves_king_in_check"
    # 玉が 4i へ逃げれば合法
    apply_move(pos_checked, Move.from_usi("5i4i"))


def _assert_generator_matches_validator(position: Position) -> None:
    """全候補手に対して generate_legal_moves と validate_move が完全一致することを全数検証."""
    generated = set(generate_legal_moves(position))

    # 1. 生成された合法手はすべて validate_move / apply_move を通過すること
    for mv in generated:
        validate_move(position, mv)
        next_pos = apply_move(position, mv)
        assert next_pos.turn is position.turn.opponent
        assert next_pos.move_number == position.move_number + 1

    # 2. 盤上の全自駒移動および全持ち駒打ち候補について、生成集合と検証結果が完全一致すること
    all_squares = [Square.from_index(i) for i in range(81)]
    for from_sq, _ in position.board.iter_pieces(position.turn):
        for to_sq in all_squares:
            if from_sq == to_sq:
                continue
            for promote in (False, True):
                mv = Move(to_square=to_sq, from_square=from_sq, promote=promote)
                if mv in generated:
                    validate_move(position, mv)
                else:
                    with pytest.raises(IllegalMoveError):
                        validate_move(position, mv)

    for pt in HAND_PIECE_ORDER:
        for to_sq in all_squares:
            mv = Move(to_square=to_sq, drop_piece=pt)
            if mv in generated:
                validate_move(position, mv)
            else:
                with pytest.raises(IllegalMoveError):
                    validate_move(position, mv)


@pytest.mark.parametrize(
    "sfen",
    [
        "lnsgkgsnl/1r5b1/ppppppppp/9/9/9/PPPPPPPPP/1B5R1/LNSGKGSNL b - 1",
        "3lkl3/9/4G4/9/9/9/9/9/4K4 b P 1",  # 打ち歩詰め境界
        "3k5/4P4/4+r4/9/4S4/9/9/9/4K4 b PNLG 10",  # 王手＋強制成り＋打ち境界
        "4k4/9/4P4/9/9/9/9/9/4K4 w pgn 20",  # 後手番の各種境界
    ],
)
def test_generator_and_validator_are_identical(sfen: str) -> None:
    """合法手生成と適用検証が完全に一致すること (CN-RULE-INV-003)."""
    pos = sfen_to_position(sfen, validate_conservation=False)
    _assert_generator_matches_validator(pos)


def test_is_square_attacked_includes_defended_friendly_pieces() -> None:
    """自駒に紐がついているマスでも is_square_attacked が True を返すこと."""
    pos = sfen_to_position("4k4/9/9/9/4P4/4G4/9/9/4K4 b - 1", validate_conservation=False)
    # 5f の先手金が 5e の先手歩に紐をつけている
    assert is_square_attacked(pos.board, Square(5, 5), Turn.SENTE)
    assert not is_square_attacked(pos.board, Square(5, 5), Turn.GOTE)


def test_no_piece_and_not_own_piece_errors_and_promoted_sliders() -> None:
    """空きマス指定・相手駒指定のエラーコードおよび馬・龍の複合利きを検証する."""
    pos = sfen_to_position("4k4/9/9/9/4+B4/9/9/4+R4/4K4 b - 1", validate_conservation=False)
    with pytest.raises(IllegalMoveError) as exc_empty:
        validate_move(pos, Move.from_usi("1e1d"))
    assert exc_empty.value.code == "no_piece"

    with pytest.raises(IllegalMoveError) as exc_enemy:
        validate_move(pos, Move.from_usi("5a5b"))
    assert exc_enemy.value.code == "not_own_piece"

    # 馬 5e は斜め飛び (2b) と上下左右 1 マス (5d, 4e) の両方へ移動可能
    apply_move(pos, Move.from_usi("5e2b"))
    apply_move(pos, Move.from_usi("5e5d"))
    apply_move(pos, Move.from_usi("5e4e"))
    # 龍 5h は縦横飛び (1h) と斜め 1 マス (4g) へ移動可能
    apply_move(pos, Move.from_usi("5h1h"))
    apply_move(pos, Move.from_usi("5h4g"))


def test_gote_side_boundaries_and_pinned_defender_uchifuzume() -> None:
    """後手側の強制成り・打ち禁止・二歩・打ち歩詰め、およびピン下での打ち歩詰めを検証する."""
    # 後手歩 5h -> 5i は強制成り、桂 5f -> 4h は強制成り
    pos_gote_prom = sfen_to_position(
        "4k4/9/9/9/9/4n4/9/4p4/3K5 w pln 1", validate_conservation=False
    )
    with pytest.raises(IllegalMoveError) as exc_gp:
        apply_move(pos_gote_prom, Move.from_usi("5h5i"))
    assert exc_gp.value.code == "must_promote"
    apply_move(pos_gote_prom, Move.from_usi("5h5i+"))

    with pytest.raises(IllegalMoveError) as exc_gn:
        apply_move(pos_gote_prom, Move.from_usi("5f4h"))
    assert exc_gn.value.code == "must_promote"
    apply_move(pos_gote_prom, Move.from_usi("5f4h+"))

    # 後手の行き所のない打ち（9 段目の歩・香、8〜9 段目の桂）と二歩（5 筋に後手歩あり）
    for usi in ("P*1i", "L*1i", "N*1i", "N*1h"):
        with pytest.raises(IllegalMoveError) as exc_gd:
            apply_move(pos_gote_prom, Move.from_usi(usi))
        assert exc_gd.value.code == "no_future_moves_drop"

    with pytest.raises(IllegalMoveError) as exc_gnifu:
        apply_move(pos_gote_prom, Move.from_usi("P*5e"))
    assert exc_gnifu.value.code == "nifu"

    # 後手の打ち歩詰め禁止: 先手玉 5i、先手香 6i/4i、後手金 5g -> P*5h は打ち歩詰め
    pos_gote_uchi = sfen_to_position("4k4/9/9/9/9/9/4g4/9/3LKL3 w p 1", validate_conservation=False)
    with pytest.raises(IllegalMoveError) as exc_gu:
        apply_move(pos_gote_uchi, Move.from_usi("P*5h"))
    assert exc_gu.value.code == "uchifuzume"

    # ピン下の打ち歩詰め: 4a の後手金は 5b に利いているが、1a の先手飛車にピンされているため
    # 5b の歩を取ると後手玉 5a に横から王手がかかり取れない -> P*5b は打ち歩詰め！
    pos_pin_mate = sfen_to_position("3lkg2R/9/4G4/9/9/9/9/9/4K4 b P 1", validate_conservation=False)
    with pytest.raises(IllegalMoveError) as exc_pu:
        apply_move(pos_pin_mate, Move.from_usi("P*5b"))
    assert exc_pu.value.code == "uchifuzume"


def test_list_attackers_and_piece_attack_squares_sliders_blockers_and_empty() -> None:
    """飛車・角・香の遮蔽駒（敵味方）、空きマス、紐付けマスを正確に列挙すること."""
    # 先手飛車 5e、遮蔽駒として 5c に先手歩（自駒）、3e に後手歩（敵駒）、
    # 5h に先手香（5e の飛車が遮蔽）、7g に先手角（5e の飛車が遮蔽）
    pos = sfen_to_position(
        "4k4/9/4P4/9/4R1p2/9/2B6/4L4/4K4 b - 1",
        validate_conservation=False,
    )
    board = pos.board

    # 空きマスは空タプル
    assert list_piece_attack_squares(board, Square(1, 1)) == ()

    # 先手飛車 (5,5) の利き:
    # 上: 5d, 5c(自駒歩まで・5b/5a は遮蔽)
    # 下: 5f, 5g, 5h(自駒香まで・5i 玉は遮蔽)
    # 右(file減): 4e, 3e(敵駒歩まで・2e/1e は遮蔽)
    # 左(file増): 6e, 7e, 8e, 9e
    rook_attacks = set(list_piece_attack_squares(board, Square(5, 5)))
    expected_rook = {
        Square(5, 4),
        Square(5, 3),
        Square(5, 6),
        Square(5, 7),
        Square(5, 8),
        Square(4, 5),
        Square(3, 5),
        Square(6, 5),
        Square(7, 5),
        Square(8, 5),
        Square(9, 5),
    }
    assert rook_attacks == expected_rook
    assert Square(5, 2) not in rook_attacks
    assert Square(2, 5) not in rook_attacks

    # include_friendly_occupied=False では自駒マス (5,3), (5,8) が除外される
    rook_moves_only = set(
        list_piece_attack_squares(board, Square(5, 5), include_friendly_occupied=False)
    )
    assert Square(5, 3) not in rook_moves_only
    assert Square(5, 8) not in rook_moves_only
    assert Square(3, 5) in rook_moves_only

    # 先手香 (5,8) は 5g, 5f, 5e(飛車で停止) のみ利く
    assert list_piece_attack_squares(board, Square(5, 8)) == (
        Square(5, 5),
        Square(5, 6),
        Square(5, 7),
    )

    # 先手角 (7,7) は (6,6), (5,5)(飛車で停止) へ利くが (4,4) へは遮蔽されて利かない
    bishop_attacks = set(list_piece_attack_squares(board, Square(7, 7)))
    assert Square(6, 6) in bishop_attacks
    assert Square(5, 5) in bishop_attacks
    assert Square(4, 4) not in bishop_attacks

    # 5e（先手飛車）へ利いている先手の紐駒は 5h(香) と 7g(角) の 2 枚（決定論的昇順）
    assert list_attackers(board, Square(5, 5), Turn.SENTE) == (Square(5, 8), Square(7, 7))
    # 5b には遮蔽駒の先手歩 (5,3) のみが利いており、5e 飛車は遮蔽されている
    assert list_attackers(board, Square(5, 2), Turn.SENTE) == (Square(5, 3),)
    # 5a（歩のさらに奥）および 2e（敵歩 3e の奥）へはどの先手駒も利いていない
    assert list_attackers(board, Square(5, 1), Turn.SENTE) == ()
    assert list_attackers(board, Square(2, 5), Turn.SENTE) == ()
    # 5c（先手歩）へは 5e 飛車が紐を付けている
    assert list_attackers(board, Square(5, 3), Turn.SENTE) == (Square(5, 5),)


def test_list_attackers_promoted_pieces_and_turn_directions() -> None:
    """成駒（と金・馬・龍）と先後方向の利き取得が正確であること."""
    # 先手と金 5e、先手馬 3c、後手と金 7e、後手龍 7g、後手桂 6c
    pos = sfen_to_position(
        "4k4/9/3n2+B2/9/2+p1+P4/9/2+r6/9/4K4 b - 1",
        validate_conservation=False,
    )
    board = pos.board

    # 先手と金 (5,5) は先手金と同じ 6 マス（斜め後ろ 6f, 4f には利かない）
    sente_tokin = set(list_piece_attack_squares(board, Square(5, 5)))
    assert sente_tokin == {
        Square(6, 4),
        Square(5, 4),
        Square(4, 4),
        Square(6, 5),
        Square(4, 5),
        Square(5, 6),
    }

    # 後手と金 (7,5) は後手金と同じ 6 マス（斜め後ろ 8d, 6d には利かない）
    gote_tokin = set(list_piece_attack_squares(board, Square(7, 5)))
    assert gote_tokin == {
        Square(8, 6),
        Square(7, 6),
        Square(6, 6),
        Square(8, 5),
        Square(6, 5),
        Square(7, 4),
    }

    # 先手馬 (3,3) は斜め飛び (1,1), (5,5) と縦横 1 マス (3,2), (3,4), (2,3), (4,3) に利く
    horse_attacks = set(list_piece_attack_squares(board, Square(3, 3)))
    for sq in (Square(1, 1), Square(5, 5), Square(3, 2), Square(3, 4), Square(2, 3), Square(4, 3)):
        assert sq in horse_attacks

    # 後手龍 (7,7) は縦横飛び (7,5 と金で停止 / 1,7) と斜め 1 マス (6,6), (8,8) に利く
    dragon_attacks = set(list_piece_attack_squares(board, Square(7, 7)))
    assert Square(7, 5) in dragon_attacks
    assert Square(7, 4) not in dragon_attacks
    assert Square(1, 7) in dragon_attacks
    assert Square(6, 6) in dragon_attacks
    assert Square(8, 8) in dragon_attacks

    # 後手桂 (6,3) は後手方向（+2 段）の (7,5) と (5,5) に利く
    assert list_piece_attack_squares(board, Square(6, 3)) == (Square(5, 5), Square(7, 5))
    # (5,5) へ利いている後手駒は 6c(桂)
    assert list_attackers(board, Square(5, 5), Turn.GOTE) == (Square(6, 3),)
    # (7,5) へ利いている後手駒は 6c(桂) と 7g(龍)
    assert list_attackers(board, Square(7, 5), Turn.GOTE) == (Square(6, 3), Square(7, 7))


@pytest.mark.parametrize(
    "sfen",
    [
        "lnsgkgsnl/1r5b1/ppppppppp/9/9/9/PPPPPPPPP/1B5R1/LNSGKGSNL b - 1",
        "3k5/4P4/4+r4/9/4+B4/9/9/4+R4/4K4 b - 1",
    ],
)
def test_list_attackers_matches_is_square_attacked_for_all_81_squares(sfen: str) -> None:
    """全 81 マス・両手番について bool(list_attackers) と is_square_attacked が完全一致すること."""
    pos = sfen_to_position(sfen, validate_conservation=False)
    for idx in range(81):
        sq = Square.from_index(idx)
        for turn in (Turn.SENTE, Turn.GOTE):
            attackers = list_attackers(pos.board, sq, turn)
            assert bool(attackers) is is_square_attacked(pos.board, sq, turn)
            assert attackers == tuple(sorted(attackers))
