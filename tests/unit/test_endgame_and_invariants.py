"""終局判定・対局集約・ドメイン不変条件の単体テスト."""

from __future__ import annotations

import random

import pytest

from shogi_mcp.domain import (
    Game,
    GameAlreadyFinishedError,
    GameEndReason,
    GameMode,
    IllegalMoveError,
    Move,
    NotYourTurnError,
    Participant,
    Turn,
    UndoNotAllowedError,
    reconstruct_position_at,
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


def test_reconstruct_position_at_is_pure_read_only_including_after_finish() -> None:
    """任意手数の局面復元が現在状態・終局結果を改変せず正確に復元すること."""
    game = Game.new_game(human_turn=Turn.SENTE, mode=GameMode.COACHING)
    snapshots = [game.position]
    opening = ["7g7f", "3c3d", "8h2b+", "3a2b", "2g2f", "8c8d"]
    for usi in opening:
        game.make_move(Move.from_usi(usi))
        snapshots.append(game.position)

    # 終局状態へ遷移させる（投了）
    game.resign(Participant.HUMAN)
    assert game.is_finished
    final_pos = game.position
    final_result = game.result
    final_history = list(game.move_history)

    # 0 手目〜最終手まですべて決定論的に復元一致し、状態変化なし
    for idx, expected in enumerate(snapshots):
        restored_method = game.reconstruct_position_at(idx)
        restored_func = reconstruct_position_at(tuple(game.move_history), idx)
        assert restored_method == expected
        assert restored_func == expected
        restored_method.validate_piece_conservation()

    assert game.position == final_pos
    assert game.result == final_result
    assert game.move_history == final_history

    # 範囲外インデックスは ValueError で拒否され状態不変
    for bad_idx in (-1, len(opening) + 1, 999):
        with pytest.raises(ValueError):
            game.reconstruct_position_at(bad_idx)
        with pytest.raises(ValueError):
            reconstruct_position_at(game.move_history, bad_idx)
    assert game.position == final_pos
    assert game.result == final_result


def test_reconstruct_position_at_with_custom_initial_position() -> None:
    """カスタム初期局面から開始した Game でも reconstruct_position_at が正確に復元すること."""
    start_pos = sfen_to_position("3lkl3/9/4P4/9/9/9/9/9/4K4 b G 1", validate_conservation=False)
    game = Game(human_turn=Turn.SENTE, position=start_pos, mode=GameMode.COACHING)
    game.make_move(Move.from_usi("G*5b"))
    assert game.is_finished
    assert game.reconstruct_position_at(0) == start_pos
    assert game.reconstruct_position_at(1) == game.position
    assert (
        reconstruct_position_at(game.move_history, 1, initial_position=start_pos) == game.position
    )


def test_undo_moves_restores_board_hands_turn_and_conservation() -> None:
    """undo_moves が 1 手・複数手・全戻しで盤面・持ち駒・40 枚保存を整合復元すること."""
    game = Game.new_game(human_turn=Turn.SENTE, mode=GameMode.COACHING)
    snapshots = [game.position]
    # 角交換（捕獲・成り・持ち駒増減）を含む 5 手進行
    moves = ["7g7f", "3c3d", "8h2b+", "3a2b", "B*5e"]
    for usi in moves:
        game.make_move(Move.from_usi(usi))
        snapshots.append(game.position)

    # 1 手戻し（角打ち取り消し -> 先手持ち駒に角が戻る）
    pos_after_1 = game.undo_moves(1)
    assert pos_after_1 == snapshots[4]
    assert game.position == snapshots[4]
    assert game.position.move_number == 4
    assert game.position.turn is Turn.SENTE
    assert game.last_move == Move.from_usi("3a2b")
    game.position.validate_piece_conservation()

    # 2 手戻し（2 手目時点へ）
    pos_after_2 = game.undo_moves(2)
    assert pos_after_2 == snapshots[2]
    assert game.position.move_number == 2
    assert game.position.turn is Turn.SENTE
    assert game.position.sente_captured.is_empty()
    assert game.position.gote_captured.is_empty()
    game.position.validate_piece_conservation()

    # 残り全戻し（初期局面 0 手目へ完全復帰）
    pos_initial = game.undo_moves(2)
    assert pos_initial == snapshots[0]
    assert game.position.move_number == 0
    assert game.position.turn is Turn.SENTE
    assert game.move_history == []
    assert game.last_move is None
    assert game.result is None
    game.position.validate_piece_conservation()


def test_undo_moves_rebuilds_repetition_and_perpetual_check_histories() -> None:
    """巻き戻し後に千日手出現回数および連続王手履歴が完全に再整合すること (CN-COACH-INV-002)."""
    # 1. 通常千日手履歴の再整合: 2 サイクル（3 回出現）から 1 サイクル（4 手）巻き戻す
    game = Game.new_game(human_turn=Turn.SENTE, mode=GameMode.COACHING)
    cycle = ["2h3h", "8b7b", "3h2h", "7b8b"]
    for _ in range(2):
        for usi in cycle:
            game.make_move(Move.from_usi(usi))
    assert not game.is_finished
    assert len(game.move_history) == 8

    # 1 サイクル（4 手）巻き戻す -> 初期局面の出現回数は 2 回へ減るはず
    game.undo_moves(4)
    assert len(game.move_history) == 4
    assert not game.is_finished

    # もう 1 サイクル（4 手）進めても 3 回目出現なので未終局のまま
    for usi in cycle:
        game.make_move(Move.from_usi(usi))
    assert not game.is_finished

    # さらに 1 サイクル（4 手）進めて初めて 4 回目出現で千日手引き分けとなる
    for idx, usi in enumerate(cycle):
        game.make_move(Move.from_usi(usi))
        if idx < 3:
            assert not game.is_finished
    assert game.is_finished
    assert game.result is not None
    assert game.result.winner is None
    assert game.result.reason is GameEndReason.REPETITION

    # 2. 連続王手の千日手履歴の再整合: 3 回出現直前から巻き戻し後、再度連続王手で反則負け
    pos_pc = sfen_to_position("2p1k1p2/9/9/3R5/9/9/9/9/4K4 b - 1", validate_conservation=False)
    pc_game = Game(human_turn=Turn.SENTE, position=pos_pc, mode=GameMode.COACHING)
    pc_game.make_move(Move.from_usi("6d5d"))
    pc_cycle = ["5a4a", "5d4d", "4a5a", "4d5d"]
    for _ in range(2):
        for usi in pc_cycle:
            pc_game.make_move(Move.from_usi(usi))
    assert not pc_game.is_finished

    # 1 サイクル（4 手）戻して王手でない手を挟み元に戻すと、連続王手が途切れることを確認
    pc_game.undo_moves(4)
    assert not pc_game.is_finished
    # 再び連続王手を 2 サイクル続ければ 4 回目出現で先手反則負け (PERPETUAL_CHECK)
    for rep in range(2):
        for idx, usi in enumerate(pc_cycle):
            pc_game.make_move(Move.from_usi(usi))
            if rep == 1 and idx == 3:
                assert pc_game.is_finished
            else:
                assert not pc_game.is_finished
    assert pc_game.result is not None
    assert pc_game.result.winner is Turn.GOTE
    assert pc_game.result.reason is GameEndReason.PERPETUAL_CHECK

    # 3. 連続王手履歴を巻き戻し後に王手なし手を挟むと通常の千日手引き分けになること
    pc_game2 = Game(human_turn=Turn.SENTE, position=pos_pc, mode=GameMode.COACHING)
    pc_game2.make_move(Move.from_usi("6d5d"))
    for usi in pc_cycle:
        pc_game2.make_move(Move.from_usi(usi))
    # 5d での王手局面（2 回目）から初手前（0 手目）まで全戻しし、非連続王手サイクルを 3 回繰り返す
    pc_game2.undo_moves(len(pc_game2.move_history))
    non_pc_cycle = ["6d5d", "5a4a", "5d6d", "4a5a"]
    for _ in range(3):
        for usi in non_pc_cycle:
            pc_game2.make_move(Move.from_usi(usi))
    assert pc_game2.is_finished
    assert pc_game2.result is not None
    assert pc_game2.result.winner is None
    assert pc_game2.result.reason is GameEndReason.REPETITION


def test_undo_moves_rejects_normal_mode_finished_game_and_invalid_counts() -> None:
    """通常対局・終局後・不正回数・履歴不足での巻き戻しが例外で拒否され状態不変であること."""
    # 1. 通常対局モードでは常に拒否 (CN-COACH-INV-001)
    normal_game = Game.new_game(human_turn=Turn.SENTE)
    assert normal_game.mode is GameMode.NORMAL
    normal_game.make_move(Move.from_usi("7g7f"))
    normal_game.make_move(Move.from_usi("3c3d"))
    snap_normal = normal_game.position
    assert not normal_game.can_undo_to_last_human_turn()
    with pytest.raises(UndoNotAllowedError) as exc_mode:
        normal_game.undo_moves(1)
    assert exc_mode.value.code == "undo_not_allowed_in_mode"
    with pytest.raises(UndoNotAllowedError):
        normal_game.undo_to_last_human_turn()
    assert normal_game.position == snap_normal
    assert len(normal_game.move_history) == 2

    # 2. コーチングモードでも不正回数 (0, -1) と履歴不足は拒否し状態不変
    coach_game = Game.new_game(human_turn=Turn.SENTE, mode=GameMode.COACHING)
    with pytest.raises(UndoNotAllowedError) as exc_zero:
        coach_game.undo_moves(0)
    assert exc_zero.value.code == "invalid_undo_count"
    with pytest.raises(UndoNotAllowedError) as exc_neg:
        coach_game.undo_moves(-2)
    assert exc_neg.value.code == "invalid_undo_count"
    with pytest.raises(UndoNotAllowedError) as exc_empty:
        coach_game.undo_moves(1)
    assert exc_empty.value.code == "insufficient_move_history"

    coach_game.make_move(Move.from_usi("7g7f"))
    snap_1 = coach_game.position
    with pytest.raises(UndoNotAllowedError) as exc_short:
        coach_game.undo_moves(2)
    assert exc_short.value.code == "insufficient_move_history"
    assert coach_game.position == snap_1
    assert len(coach_game.move_history) == 1

    # 3. 終局後（投了・詰み）は GameAlreadyFinishedError で拒否し状態不変 (CN-DOM-INV-004)
    coach_game.resign(Participant.HUMAN)
    finished_pos = coach_game.position
    finished_res = coach_game.result
    assert not coach_game.can_undo_to_last_human_turn()
    with pytest.raises(GameAlreadyFinishedError):
        coach_game.undo_moves(1)
    with pytest.raises(GameAlreadyFinishedError):
        coach_game.undo_to_last_human_turn()
    assert coach_game.position == finished_pos
    assert coach_game.result == finished_res

    mate_pos = sfen_to_position("3lkl3/9/4P4/9/9/9/9/9/4K4 b G 1", validate_conservation=False)
    mate_game = Game(human_turn=Turn.SENTE, position=mate_pos, mode=GameMode.COACHING)
    mate_game.make_move(Move.from_usi("G*5b"))
    assert mate_game.is_finished
    with pytest.raises(GameAlreadyFinishedError):
        mate_game.undo_moves(1)
    with pytest.raises(GameAlreadyFinishedError):
        mate_game.undo_to_last_human_turn()
    assert mate_game.is_finished


def test_undo_to_last_human_turn_sente_and_gote_boundaries() -> None:
    """人間先手・後手の双方で直前人間手番への巻き戻し手数と境界拒否が正確であること."""
    # --- ケース 1: 人間先手 ---
    g_sente = Game.new_game(human_turn=Turn.SENTE, mode=GameMode.COACHING)
    assert not g_sente.can_undo_to_last_human_turn()
    with pytest.raises(UndoNotAllowedError) as exc_s0:
        g_sente.undo_to_last_human_turn()
    assert exc_s0.value.code == "no_human_turn_to_undo"

    # 1 手目（人間着手直後・BOT 手番） -> 1 手戻しで 0 手目（人間手番）
    g_sente.make_move(Move.from_usi("7g7f"))
    assert g_sente.can_undo_to_last_human_turn()
    pos, undone = g_sente.undo_to_last_human_turn()
    assert undone == 1
    assert pos.move_number == 0
    assert pos.turn is Turn.SENTE

    # 2 手目（人間着手＋BOT 応手・人間手番） -> 2 手戻しで 0 手目（人間手番）
    g_sente.make_move(Move.from_usi("7g7f"))
    g_sente.make_move(Move.from_usi("3c3d"))
    assert g_sente.can_undo_to_last_human_turn()
    pos, undone = g_sente.undo_to_last_human_turn()
    assert undone == 2
    assert pos.move_number == 0
    assert pos.turn is Turn.SENTE

    # 4 手目から 2 手戻し -> 2 手目（人間手番）
    for usi in ("7g7f", "3c3d", "2g2f", "8c8d"):
        g_sente.make_move(Move.from_usi(usi))
    pos, undone = g_sente.undo_to_last_human_turn()
    assert undone == 2
    assert pos.move_number == 2
    assert pos.turn is Turn.SENTE
    pos.validate_piece_conservation()

    # --- ケース 2: 人間後手 ---
    g_gote = Game.new_game(human_turn=Turn.GOTE, mode=GameMode.COACHING)
    # 0 手目（BOT 先手番） -> 不可
    assert not g_gote.can_undo_to_last_human_turn()
    with pytest.raises(UndoNotAllowedError):
        g_gote.undo_to_last_human_turn()

    # 1 手目（BOT 初手直後・人間手番だが人間はまだ未着手） -> 不可かつ状態不変
    g_gote.make_move(Move.from_usi("7g7f"))
    snap_g1 = g_gote.position
    assert not g_gote.can_undo_to_last_human_turn()
    with pytest.raises(UndoNotAllowedError) as exc_g1:
        g_gote.undo_to_last_human_turn()
    assert exc_g1.value.code == "no_human_turn_to_undo"
    assert g_gote.position == snap_g1

    # 2 手目（人間初手直後・BOT 手番） -> 1 手戻しで 1 手目（人間手番）
    g_gote.make_move(Move.from_usi("3c3d"))
    assert g_gote.can_undo_to_last_human_turn()
    pos, undone = g_gote.undo_to_last_human_turn()
    assert undone == 1
    assert pos.move_number == 1
    assert pos.turn is Turn.GOTE

    # 3 手目（BOT 2 手目後・人間手番） -> 2 手戻しで 1 手目（人間手番）
    g_gote.make_move(Move.from_usi("3c3d"))
    g_gote.make_move(Move.from_usi("2g2f"))
    assert g_gote.can_undo_to_last_human_turn()
    pos, undone = g_gote.undo_to_last_human_turn()
    assert undone == 2
    assert pos.move_number == 1
    assert pos.turn is Turn.GOTE
    pos.validate_piece_conservation()
