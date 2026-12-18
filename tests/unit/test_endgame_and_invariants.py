"""終局判定・対局集約・ドメイン不変条件の単体テスト."""

from __future__ import annotations

import random

import pytest

from shogi_mcp.domain import (
    Game,
    GameAlreadyFinishedError,
    GameEndReason,
    IllegalMoveError,
    Move,
    NotYourTurnError,
    Participant,
    Turn,
    sfen_to_position,
)


def test_game_checkmate_and_post_finish_immutability() -> None:
    """詰みにより即時終局し、終局後は着手・投了ともに拒否され局面・結果が不変であること."""
    # 先手頭金 5b で即詰みになる局面
    pos = sfen_to_position("3lkl3/9/4P4/9/9/9/9/9/4K4 b G 1", validate_conservation=False)
    game = Game(human_turn=Turn.SENTE, position=pos)
    game.make_move(Move.from_usi("G*5b"), participant=Participant.HUMAN)

    assert game.is_finished
    assert game.result is not None
    assert game.result.winner is Turn.SENTE
    assert game.result.reason is GameEndReason.CHECKMATE
    assert game.legal_moves() == ()

    snapshot_pos = game.position
    snapshot_result = game.result

    # 終局後の着手・投了はすべて拒否され状態不変 (CN-DOM-INV-004, CN-RULE-INV-004)
    with pytest.raises(GameAlreadyFinishedError):
        game.make_move(Move.from_usi("5a5b"), participant=Participant.AGENT)
    with pytest.raises(GameAlreadyFinishedError):
        game.resign(Participant.AGENT)
    assert game.position == snapshot_pos
    assert game.result == snapshot_result


def test_game_resignation_both_sides() -> None:
    """先手・後手（人間・エージェント）それぞれの投了で相手勝ちが確定すること (CN-RULE-008)."""
    g1 = Game.new_game(human_turn=Turn.SENTE)
    res1 = g1.resign(Participant.HUMAN)
    assert res1.winner is Turn.GOTE
    assert res1.reason is GameEndReason.RESIGNATION

    g2 = Game.new_game(human_turn=Turn.GOTE)
    res2 = g2.resign(Participant.AGENT)
    assert res2.winner is Turn.GOTE
    assert res2.reason is GameEndReason.RESIGNATION


def test_sennichite_draw_on_fourth_occurrence() -> None:
    """同一局面 4 回出現（連続王手でない）で千日手引き分けが確定すること (CN-RULE-008)."""
    game = Game.new_game(human_turn=Turn.SENTE)
    # 飛車を往復させて 4 回同じ初期局面へ戻す（1 サイクル 4 手 × 3 回 = 12 手で 4 回目出現）
    cycle = ["2h3h", "8b7b", "3h2h", "7b8b"]
    for rep in range(3):
        for idx, usi in enumerate(cycle):
            participant = game.current_participant
            game.make_move(Move.from_usi(usi), participant=participant)
            if rep == 2 and idx == 3:
                assert game.is_finished
            else:
                assert not game.is_finished

    assert game.result is not None
    assert game.result.winner is None
    assert game.result.reason is GameEndReason.REPETITION


def test_perpetual_check_sennichite_causes_checker_loss() -> None:
    """連続王手の千日手では王手をかけ続けた側（先手・後手）の反則負けとなること."""
    # 1. 先手が連続王手するケース -> 後手勝ち (PERPETUAL_CHECK)
    pos_pc = sfen_to_position("2p1k1p2/9/9/3R5/9/9/9/9/4K4 b - 1", validate_conservation=False)
    game = Game(human_turn=Turn.SENTE, position=pos_pc)
    game.make_move(Move.from_usi("6d5d"))
    assert not game.is_finished
    cycle = ["5a4a", "5d4d", "4a5a", "4d5d"]
    for rep in range(3):
        for idx, usi in enumerate(cycle):
            game.make_move(Move.from_usi(usi))
            if rep == 2 and idx == 3:
                assert game.is_finished
            else:
                assert not game.is_finished

    assert game.result is not None
    assert game.result.winner is Turn.GOTE
    assert game.result.reason is GameEndReason.PERPETUAL_CHECK

    # 2. 後手が連続王手するケース -> 先手勝ち (PERPETUAL_CHECK)
    pos_gote_pc = sfen_to_position("4k4/9/9/9/9/3r5/9/9/2P1K1P2 w - 1", validate_conservation=False)
    game2 = Game(human_turn=Turn.SENTE, position=pos_gote_pc)
    game2.make_move(Move.from_usi("6f5f"))
    cycle2 = ["5i4i", "5f4f", "4i5i", "4f5f"]
    for rep in range(3):
        for idx, usi in enumerate(cycle2):
            game2.make_move(Move.from_usi(usi))
            if rep == 2 and idx == 3:
                assert game2.is_finished
            else:
                assert not game2.is_finished

    assert game2.result is not None
    assert game2.result.winner is Turn.SENTE
    assert game2.result.reason is GameEndReason.PERPETUAL_CHECK


def test_interrupted_check_repetition_is_draw_not_perpetual_check() -> None:
    """途中で王手が途切れる千日手は連続王手ではなく引き分けとなること."""
    # 先手飛車 6d が 5d(王手) -> 4d(王手でない) -> 6d を含むサイクルで 4 回目出現
    pos = sfen_to_position("2p1k1p2/9/9/3R5/9/9/9/9/4K4 b - 1", validate_conservation=False)
    game = Game(human_turn=Turn.SENTE, position=pos)
    # 6d5d(王手), 5a4a, 5d6d(王手でない), 4a5a の 4 手サイクルを 3 回繰り返す
    cycle = ["6d5d", "5a4a", "5d6d", "4a5a"]
    for _ in range(3):
        for usi in cycle:
            game.make_move(Move.from_usi(usi))

    assert game.is_finished
    assert game.result is not None
    assert game.result.winner is None
    assert game.result.reason is GameEndReason.REPETITION


def test_mutual_perpetual_check_resolution_is_symmetric_draw() -> None:
    """双方の連続逆王手（相王手）が対称に千日手引き分けと判定されること."""
    game = Game.new_game(human_turn=Turn.SENTE)
    # 履歴を直接構築して排他判定の対称性を検証する
    rep_key = game.position.repetition_key()
    gote_key = (rep_key[0], rep_key[1], rep_key[2], Turn.GOTE)
    sente_key = (rep_key[0], rep_key[1], rep_key[2], Turn.SENTE)
    game._position_history = [sente_key, gote_key, sente_key, gote_key, sente_key]
    game._check_history = [False, True, True, True, True]
    res = game._resolve_repetition_result(0, 4)
    assert res.winner is None
    assert res.reason is GameEndReason.REPETITION


def test_illegal_move_and_wrong_turn_leave_state_unchanged() -> None:
    """非合法手・手番違反が拒否されたとき局面・手番・手数が変化しないこと."""
    game = Game.new_game(human_turn=Turn.SENTE)
    before_pos = game.position

    # エージェント（後手）が先手番に指そうとすると NotYourTurnError
    with pytest.raises(NotYourTurnError):
        game.make_move(Move.from_usi("7g7f"), participant=Participant.AGENT)
    assert game.position == before_pos
    assert game.move_history == []

    # 人間が非合法手を指すと IllegalMoveError
    with pytest.raises(IllegalMoveError):
        game.make_move(Move.from_usi("7g7e"), participant=Participant.HUMAN)
    assert game.position == before_pos
    assert game.move_history == []


def test_random_playout_preserves_invariants_every_ply() -> None:
    """平手初期局面からのランダム合法手プレイアウトで毎手 40 枚保存と手番交互が保たれること."""
    rng = random.Random(42)
    game = Game.new_game(human_turn=Turn.SENTE)

    for expected_ply in range(1, 61):
        if game.is_finished:
            break
        moves = game.legal_moves()
        assert len(moves) > 0
        prev_turn = game.position.turn
        chosen = rng.choice(moves)
        game.make_move(chosen, participant=game.current_participant)

        assert game.position.move_number == expected_ply
        assert game.position.turn is prev_turn.opponent
        game.position.validate_piece_conservation()
