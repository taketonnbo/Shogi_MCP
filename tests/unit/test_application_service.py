"""対局進行・対話管理アプリケーションサービスの単体・並行性テスト."""

from __future__ import annotations

import ast
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from shogi_mcp.application import (
    PERSONA_ID_ALICE,
    PERSONA_ID_DEFAULT,
    PERSONA_ID_SEBASTIAN,
    GameApplicationService,
    GameEvent,
    GameEventKind,
    TurnWaitStatus,
    get_preset_persona,
)
from shogi_mcp.domain import (
    Game,
    GameAlreadyFinishedError,
    GameEndReason,
    GameInProgressError,
    IllegalMoveError,
    NotYourTurnError,
    Participant,
    Turn,
    sfen_to_position,
)


def test_normal_play_and_chat_comment_flow() -> None:
    """人間とエージェントの交互着手・コメント併記・イベント通知が正しく動作すること."""
    svc = GameApplicationService(initial_human_turn=Turn.SENTE)
    received: list[GameEvent] = []
    unsub = svc.subscribe(received.append)

    snap0 = svc.get_snapshot()
    assert snap0.human_turn is Turn.SENTE
    assert snap0.agent_turn is Turn.GOTE
    assert snap0.current_participant is Participant.HUMAN
    assert not snap0.is_in_progress

    snap1 = svc.apply_move(Participant.HUMAN, "7g7f", comment="よろしくお願いします")
    assert snap1.position.move_number == 1
    assert snap1.current_participant is Participant.AGENT
    assert snap1.last_move is not None and snap1.last_move.to_usi() == "7g7f"
    assert len(snap1.chat_messages) == 1
    assert snap1.chat_messages[0].text == "よろしくお願いします"
    assert snap1.is_in_progress

    snap2 = svc.apply_move(Participant.AGENT, "3c3d", comment="お願いします！")
    assert snap2.position.move_number == 2
    assert snap2.current_participant is Participant.HUMAN
    assert len(snap2.chat_messages) == 2

    kinds = [e.kind for e in received]
    assert kinds.count(GameEventKind.MOVE_APPLIED) == 2
    assert kinds.count(GameEventKind.CHAT_ADDED) == 2

    unsub()
    svc.send_chat(Participant.HUMAN, "解除後のメッセージ")
    assert len(received) == 4


def test_chat_never_modifies_position_or_result() -> None:
    """対話メッセージ送受信が局面・持ち駒・手番・手数・結果を一切変更しないこと (CN-DOM-INV-005)."""
    svc = GameApplicationService(initial_human_turn=Turn.SENTE)
    svc.apply_move(Participant.HUMAN, "7g7f")
    before = svc.get_snapshot()

    msg_h = svc.send_chat(Participant.HUMAN, "長考中ですか？")
    msg_a = svc.send_chat(Participant.AGENT, "少し考えています！")
    after = svc.get_snapshot()

    assert after.position == before.position
    assert after.sfen == before.sfen
    assert after.result == before.result
    assert after.move_history == before.move_history
    assert svc.get_chat_messages(limit=2) == (msg_h, msg_a)
    assert svc.get_chat_messages(limit=0) == ()

    with pytest.raises(ValueError):
        svc.send_chat(Participant.HUMAN, "   ")


def test_new_game_protection_prevents_accidental_reset() -> None:
    """進行中の対局は force=True なしにリセットできないこと (CN-APP-INV-003)."""
    svc = GameApplicationService(initial_human_turn=Turn.SENTE)

    # 0 手目（着手前）は確認なしで先手・後手を切替可能
    s0 = svc.start_new_game(human_turn=Turn.GOTE, force=False)
    assert s0.human_turn is Turn.GOTE
    assert s0.current_participant is Participant.AGENT

    # 1 手進んだ対局途中では force=False が拒否され局面が保全される
    svc.apply_move(Participant.AGENT, "7g7f")
    mid = svc.get_snapshot()
    with pytest.raises(GameInProgressError):
        svc.start_new_game(human_turn=Turn.SENTE, force=False)
    assert svc.get_snapshot().game_id == mid.game_id
    assert svc.get_snapshot().position == mid.position

    # force=True で明示確認済みリセットが可能
    reset_snap = svc.start_new_game(human_turn=Turn.SENTE, force=True)
    assert reset_snap.game_id == mid.game_id + 1
    assert reset_snap.position.move_number == 0

    # 終局後は確認不要 (force=False) で新規対局開始可能
    svc.resign(Participant.HUMAN)
    assert svc.get_snapshot().is_finished
    after_end = svc.start_new_game(human_turn=Turn.SENTE, force=False)
    assert not after_end.is_finished


def test_wait_for_agent_turn_wakes_on_human_move_with_chat() -> None:
    """人間の着手により待機中エージェントが自動起床し最新局面と直前発言を受け取ること."""
    svc = GameApplicationService(initial_human_turn=Turn.SENTE)

    def human_action() -> None:
        svc.apply_move(Participant.HUMAN, "7g7f", comment="初手7六歩で行きます")

    timer = threading.Timer(0.05, human_action)
    timer.start()
    try:
        outcome = svc.wait_for_agent_turn(timeout=2.0)
    finally:
        timer.cancel()

    assert outcome.status is TurnWaitStatus.TURN_ARRIVED
    assert outcome.snapshot.position.move_number == 1
    assert outcome.snapshot.current_participant is Participant.AGENT
    assert len(outcome.snapshot.legal_moves) == 30
    assert any("初手7六歩" in m.text for m in outcome.recent_human_messages)


def test_wait_for_agent_turn_immediate_when_agent_is_sente() -> None:
    """エージェント先手で新規開始したとき即座に手番到来が返ること (CN-MCP-006)."""
    svc = GameApplicationService(initial_human_turn=Turn.GOTE)
    outcome = svc.wait_for_agent_turn(timeout=1.0)
    assert outcome.status is TurnWaitStatus.TURN_ARRIVED
    assert outcome.snapshot.agent_turn is Turn.SENTE
    assert outcome.snapshot.position.move_number == 0


def test_wait_for_agent_turn_wakes_on_human_chat_without_changing_turn() -> None:
    """人間の手番中のチャット送信で即時 CHAT_RECEIVED が返り、局面不変かつ誤起床しないこと."""
    svc = GameApplicationService(initial_human_turn=Turn.SENTE)
    before = svc.get_snapshot()

    # 1. 待機中に人間がチャット送信 → 手番を変えず即座に CHAT_RECEIVED が返る
    timer = threading.Timer(0.05, lambda: svc.send_chat(Participant.HUMAN, "こんにちは！"))
    timer.start()
    try:
        outcome = svc.wait_for_agent_turn(timeout=2.0)
    finally:
        timer.cancel()

    assert outcome.status is TurnWaitStatus.CHAT_RECEIVED
    assert len(outcome.recent_human_messages) == 1
    assert outcome.recent_human_messages[0].text == "こんにちは！"
    assert "make_move" in outcome.reason
    assert "send_chat_message" in outcome.reason
    assert "wait_for_turn" in outcome.reason

    # 局面・持ち駒・手番・手数・対局結果は一切変更されない (CN-DOM-INV-005, CN-PLAY-INV-003)
    after = svc.get_snapshot()
    assert after.position == before.position
    assert after.sfen == before.sfen
    assert after.current_participant is Participant.HUMAN
    assert after.result is None
    assert after.move_history == before.move_history

    # 人間の手番のままなのでエージェントの着手は安全に拒否される (CN-MCP-INV-002)
    with pytest.raises(NotYourTurnError):
        svc.apply_move(Participant.AGENT, "7g7f")

    # 2. エージェント自身の返信および既読メッセージでは CHAT_RECEIVED が発火しない
    svc.send_chat(Participant.AGENT, "こんにちは！よろしくお願いします。")
    t_agent = threading.Timer(0.02, lambda: svc.send_chat(Participant.AGENT, "いつでもどうぞ"))
    t_agent.start()
    try:
        timeout_out = svc.wait_for_agent_turn(timeout=0.08)
    finally:
        t_agent.cancel()
    assert timeout_out.status is TurnWaitStatus.TIMEOUT

    # 3. 再待機前に人間が連続送信しても未読カーソルにより取りこぼさず全件返却される
    svc.send_chat(Participant.HUMAN, "居飛車でいきます")
    svc.send_chat(Participant.HUMAN, "お手柔らかに！")
    queued_out = svc.wait_for_agent_turn(timeout=0.5)
    assert queued_out.status is TurnWaitStatus.CHAT_RECEIVED
    assert [m.text for m in queued_out.recent_human_messages] == [
        "居飛車でいきます",
        "お手柔らかに！",
    ]
    # 既読化されているため直後の再待機では無限ループしない
    assert svc.wait_for_agent_turn(timeout=0.05).status is TurnWaitStatus.TIMEOUT

    # 4. clear_chat=False の新規対局でも前対局のチャットで誤発火しない
    svc.start_new_game(human_turn=Turn.SENTE, force=True, clear_chat=False)
    assert svc.wait_for_agent_turn(timeout=0.05).status is TurnWaitStatus.TIMEOUT

    # 5. 人間が着手した場合は従来どおり TURN_ARRIVED が返る
    t_move = threading.Timer(0.05, lambda: svc.apply_move(Participant.HUMAN, "7g7f"))
    t_move.start()
    try:
        turn_out = svc.wait_for_agent_turn(timeout=2.0)
    finally:
        t_move.cancel()
    assert turn_out.status is TurnWaitStatus.TURN_ARRIVED
    assert turn_out.snapshot.position.move_number == 1
    assert turn_out.snapshot.current_participant is Participant.AGENT


def test_wait_for_agent_turn_releases_safely_on_finish_restart_shutdown_cancel() -> None:
    """終局・新規開始・シャットダウン・キャンセル・タイムアウトで安全解除すること."""
    # 1. 終局による解除
    svc1 = GameApplicationService(initial_human_turn=Turn.SENTE)
    t1 = threading.Timer(0.05, lambda: svc1.resign(Participant.HUMAN))
    t1.start()
    try:
        out1 = svc1.wait_for_agent_turn(timeout=2.0)
    finally:
        t1.cancel()
    assert out1.status is TurnWaitStatus.GAME_FINISHED
    assert out1.snapshot.result is not None
    assert out1.snapshot.result.reason is GameEndReason.RESIGNATION

    # 2. 新規対局開始（エージェント先手）による解除
    svc2 = GameApplicationService(initial_human_turn=Turn.SENTE)
    t2 = threading.Timer(0.05, lambda: svc2.start_new_game(human_turn=Turn.GOTE, force=True))
    t2.start()
    try:
        out2 = svc2.wait_for_agent_turn(timeout=2.0)
    finally:
        t2.cancel()
    assert out2.status is TurnWaitStatus.GAME_RESTARTED
    assert out2.snapshot.current_participant is Participant.AGENT
    assert "make_move" in out2.reason
    assert "wait_for_turn" in out2.reason

    # 2b. 新規対局開始（人間先手）による解除でも待機継続ガイダンスを返す
    svc2_human = GameApplicationService(initial_human_turn=Turn.SENTE)
    t2_human = threading.Timer(
        0.05, lambda: svc2_human.start_new_game(human_turn=Turn.SENTE, force=True)
    )
    t2_human.start()
    try:
        out2_human = svc2_human.wait_for_agent_turn(timeout=2.0)
    finally:
        t2_human.cancel()
    assert out2_human.status is TurnWaitStatus.GAME_RESTARTED
    assert out2_human.snapshot.current_participant is Participant.HUMAN
    assert "wait_for_turn" in out2_human.reason
    assert "send_chat_message" in out2_human.reason

    # 3. シャットダウンによる解除
    svc3 = GameApplicationService(initial_human_turn=Turn.SENTE)
    t3 = threading.Timer(0.05, svc3.shutdown)
    t3.start()
    try:
        out3 = svc3.wait_for_agent_turn(timeout=2.0)
    finally:
        t3.cancel()
    assert out3.status is TurnWaitStatus.SERVER_SHUTDOWN
    assert svc3.is_shutdown()
    # shutdown 後の再呼び出しも即座に解除される
    assert svc3.wait_for_agent_turn(timeout=0.5).status is TurnWaitStatus.SERVER_SHUTDOWN

    # 4. cancel_event による解除（サーバ稼働中のため CANCELLED を返す）
    svc4 = GameApplicationService(initial_human_turn=Turn.SENTE)
    cancel = threading.Event()
    t4 = threading.Timer(0.05, cancel.set)
    t4.start()
    try:
        out4 = svc4.wait_for_agent_turn(timeout=2.0, cancel_event=cancel)
    finally:
        t4.cancel()
    assert out4.status is TurnWaitStatus.CANCELLED
    assert not svc4.is_shutdown()

    # 5. タイムアウト解除および非有限値 timeout の拒否
    svc5 = GameApplicationService(initial_human_turn=Turn.SENTE)
    out5 = svc5.wait_for_agent_turn(timeout=0.02)
    assert out5.status is TurnWaitStatus.TIMEOUT
    assert "wait_for_turn" in out5.reason
    for bad_timeout in (-1.0, float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError):
            svc5.wait_for_agent_turn(timeout=bad_timeout)

    # 6. 人間が詰みを指して終局した場合、手番は AGENT に移るが GAME_FINISHED が優先される
    svc6 = GameApplicationService(initial_human_turn=Turn.SENTE)
    mate_pos = sfen_to_position("3lkl3/9/4P4/9/9/9/9/9/4K4 b G 1", validate_conservation=False)
    svc6._game = Game(human_turn=Turn.SENTE, position=mate_pos)
    t6 = threading.Timer(0.05, lambda: svc6.apply_move(Participant.HUMAN, "G*5b"))
    t6.start()
    try:
        out6 = svc6.wait_for_agent_turn(timeout=2.0)
    finally:
        t6.cancel()
    assert out6.status is TurnWaitStatus.GAME_FINISHED
    assert out6.snapshot.result is not None
    assert out6.snapshot.result.reason is GameEndReason.CHECKMATE


def test_concurrent_agent_moves_only_one_succeeds() -> None:
    """同時着手リクエストが到達しても排他制御で 1 件のみ成功し整合性を保つこと (CN-MCP-INV-003)."""
    svc = GameApplicationService(initial_human_turn=Turn.SENTE)
    svc.apply_move(Participant.HUMAN, "7g7f")

    barrier = threading.Barrier(6)
    candidate_moves = ["3c3d", "8c8d", "4c4d", "7c7d", "5c5d", "6c6d"]

    def attempt(usi: str) -> str:
        barrier.wait(timeout=2.0)
        try:
            svc.apply_move(Participant.AGENT, usi)
            return "ok"
        except NotYourTurnError:
            return "not_your_turn"

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(attempt, candidate_moves))

    assert results.count("ok") == 1
    assert results.count("not_your_turn") == 5
    snap = svc.get_snapshot()
    assert snap.position.move_number == 2
    assert snap.current_participant is Participant.HUMAN
    snap.position.validate_piece_conservation()


def test_illegal_move_and_finished_resign_preserve_state_and_chat() -> None:
    """非合法手や終局後操作で対局状態・対話履歴が一切汚染されないこと."""
    svc = GameApplicationService(initial_human_turn=Turn.SENTE)
    with pytest.raises(IllegalMoveError):
        svc.apply_move(Participant.HUMAN, "7g7e", comment="失敗コメントは残らないこと")
    assert svc.get_snapshot().position.move_number == 0
    assert svc.get_chat_messages() == ()

    svc.resign(Participant.HUMAN, comment="負けました")
    assert len(svc.get_chat_messages()) == 1
    with pytest.raises(GameAlreadyFinishedError):
        svc.resign(Participant.AGENT, comment="終局後は追加されない")
    # 終局後・手番外では不正 USI より状態エラーが優先される
    with pytest.raises(GameAlreadyFinishedError):
        svc.apply_move(Participant.HUMAN, "invalid-usi")
    assert len(svc.get_chat_messages()) == 1

    svc_turn = GameApplicationService(initial_human_turn=Turn.SENTE)
    with pytest.raises(NotYourTurnError):
        svc_turn.apply_move(Participant.AGENT, "invalid-usi")


def test_event_delivery_order_never_inverts_under_concurrency() -> None:
    """並行スレッドからの連続操作でもリスナーへ届く snapshot.revision が逆転しないこと."""
    svc = GameApplicationService(initial_human_turn=Turn.SENTE)
    revisions: list[int] = []
    rec_lock = threading.Lock()

    def listener(event: GameEvent) -> None:
        # わずかな処理時間があっても FIFO ドレインにより順序が保たれることを検証
        with rec_lock:
            revisions.append(event.snapshot.revision)

    svc.subscribe(listener)

    def send_batch(prefix: str) -> None:
        for i in range(15):
            svc.send_chat(Participant.HUMAN, f"{prefix}-{i}")

    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(send_batch, f"t{n}") for n in range(4)]
        for f in futs:
            f.result()

    assert len(revisions) == 60
    assert revisions == sorted(revisions)
    assert revisions[-1] == 60


def test_listener_reentrancy_and_exception_isolation() -> None:
    """リスナー内での get_snapshot 呼び出しでデッドロックせず、例外が他リスナーへ波及しないこと."""
    svc = GameApplicationService(initial_human_turn=Turn.SENTE)
    observed: list[int] = []

    def broken_listener(_event: GameEvent) -> None:
        raise RuntimeError("simulated listener error")

    def healthy_listener(event: GameEvent) -> None:
        # ロック解放後に呼ばれるため再入しても安全
        snap = svc.get_snapshot()
        observed.append(snap.position.move_number)
        assert event.snapshot.game_id == snap.game_id

    svc.subscribe(broken_listener)
    svc.subscribe(healthy_listener)
    svc.apply_move(Participant.HUMAN, "7g7f")
    assert observed == [1]


def test_application_layer_only_imports_stdlib_and_domain() -> None:
    """application 層が標準ライブラリ・domain・engine・自層のみに依存すること (レイヤー境界規約)."""
    app_dir = Path(__file__).resolve().parents[2] / "src" / "shogi_mcp" / "application"
    allowed_roots = set(sys.stdlib_module_names)
    allowed_prefixes = ("shogi_mcp.domain", "shogi_mcp.engine", "shogi_mcp.application")

    for py_file in app_dir.rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    assert root in allowed_roots or alias.name.startswith(allowed_prefixes)
            elif isinstance(node, ast.ImportFrom):
                if node.level > 0:
                    assert node.level == 1
                    continue
                assert node.module is not None
                root = node.module.split(".")[0]
                assert root in allowed_roots or node.module.startswith(allowed_prefixes)


def test_set_persona_emits_event_without_modifying_game_state() -> None:
    """set_persona がスナップショット更新・PERSONA_CHANGED 通知を行い対局状態へ非干渉であること."""
    alice = get_preset_persona(PERSONA_ID_ALICE)
    sebastian = get_preset_persona(PERSONA_ID_SEBASTIAN)

    svc = GameApplicationService(initial_human_turn=Turn.SENTE, initial_persona=alice)
    assert svc.get_persona() == alice
    assert svc.get_snapshot().agent_persona == alice

    svc.apply_move(Participant.HUMAN, "7g7f", comment="初手です")
    before = svc.get_snapshot()

    events: list[GameEvent] = []
    svc.subscribe(events.append)

    updated = svc.set_persona(sebastian)
    assert svc.get_persona() == sebastian
    assert updated.agent_persona == sebastian
    assert updated.revision == before.revision + 1

    # 盤面・持ち駒・手番・手数・結果・チャット履歴へ一切干渉しない (CN-DOM-INV-005 / CN-APP-INV-003)
    assert updated.game_id == before.game_id
    assert updated.position == before.position
    assert updated.sfen == before.sfen
    assert updated.move_history == before.move_history
    assert updated.current_participant is before.current_participant
    assert updated.result == before.result
    assert updated.chat_messages == before.chat_messages

    assert len(events) == 1
    assert events[0].kind is GameEventKind.PERSONA_CHANGED
    assert events[0].snapshot.agent_persona == sebastian

    # 新規対局を開始しても設定済みキャラクターが維持されること
    restarted = svc.start_new_game(human_turn=Turn.GOTE, force=True)
    assert restarted.agent_persona == sebastian
    assert svc.get_persona() == sebastian

    # 初期指定なし時は標準 (default) になる
    default_svc = GameApplicationService()
    assert default_svc.get_persona().persona_id == PERSONA_ID_DEFAULT


def test_build_match_summary_for_all_end_states_and_non_destructive() -> None:
    """match_summary が各終局状態で正確に算出され非破壊であること."""
    from dataclasses import replace

    from shogi_mcp.application import build_match_summary
    from shogi_mcp.domain import GameResult

    # 未終局では None
    svc = GameApplicationService(initial_human_turn=Turn.SENTE)
    assert svc.get_match_summary() is None
    assert build_match_summary(svc.get_snapshot()) is None

    # 0 手投了（人間投了 -> AI 勝利）
    snap_0 = svc.resign(Participant.HUMAN)
    sum_0 = build_match_summary(snap_0)
    assert sum_0 is not None
    assert sum_0.winner_participant is Participant.AGENT
    assert sum_0.winner_turn is Turn.GOTE
    assert sum_0.end_reason is GameEndReason.RESIGNATION
    assert sum_0.move_count == 0
    assert sum_0.recent_moves_usi == ()
    assert sum_0.recent_moves_ja == ()
    assert sum_0.check_count == 0
    assert sum_0.had_check is False
    assert sum_0.to_dict()["winner_participant"] == "agent"

    # 2 手投了（AI 投了 -> 人間勝利）
    svc2 = GameApplicationService(initial_human_turn=Turn.SENTE)
    svc2.apply_move(Participant.HUMAN, "7g7f")
    svc2.apply_move(Participant.AGENT, "3c3d")
    before_resign = svc2.get_snapshot()
    snap_2 = svc2.resign(Participant.AGENT)
    sum_2 = svc2.get_match_summary(recent_moves_limit=6)
    assert sum_2 is not None
    assert sum_2.winner_participant is Participant.HUMAN
    assert sum_2.winner_turn is Turn.SENTE
    assert sum_2.move_count == 2
    assert sum_2.recent_moves_usi == ("7g7f", "3c3d")
    assert len(sum_2.recent_moves_ja) == 2
    assert sum_2.recent_moves_ja[0].startswith("▲7六歩")
    assert sum_2.had_check is False
    # 非破壊確認
    after_snap = svc2.get_snapshot()
    assert after_snap == snap_2
    assert after_snap.position == before_resign.position
    assert after_snap.chat_messages == before_resign.chat_messages

    # 王手あり（8h3c+ が後手玉 5a に王手）
    svc_chk = GameApplicationService(initial_human_turn=Turn.SENTE)
    svc_chk.apply_move(Participant.HUMAN, "7g7f")
    svc_chk.apply_move(Participant.AGENT, "8c8d")
    svc_chk.apply_move(Participant.HUMAN, "8h3c+")
    snap_chk = svc_chk.resign(Participant.AGENT)
    sum_chk = build_match_summary(snap_chk, recent_moves_limit=2)
    assert sum_chk is not None
    assert sum_chk.move_count == 3
    assert sum_chk.recent_moves_usi == ("8c8d", "8h3c+")
    assert sum_chk.check_count == 1
    assert sum_chk.had_check is True

    # 詰み（CHECKMATE）区分
    snap_mate = replace(
        snap_chk,
        result=GameResult(winner=Turn.SENTE, reason=GameEndReason.CHECKMATE),
    )
    sum_mate = build_match_summary(snap_mate, recent_moves_limit=0)
    assert sum_mate is not None
    assert sum_mate.end_reason is GameEndReason.CHECKMATE
    assert sum_mate.winner_participant is Participant.HUMAN
    assert sum_mate.recent_moves_usi == ()
    assert sum_mate.recent_moves_ja == ()

    # 千日手（同一局面 4 回出現 -> 引き分け）
    svc_rep = GameApplicationService(initial_human_turn=Turn.SENTE)
    cycle = [
        (Participant.HUMAN, "2h3h"),
        (Participant.AGENT, "8b7b"),
        (Participant.HUMAN, "3h2h"),
        (Participant.AGENT, "7b8b"),
    ]
    for _ in range(3):
        for participant, move_usi in cycle:
            if svc_rep.get_snapshot().is_finished:
                break
            svc_rep.apply_move(participant, move_usi)
    snap_rep = svc_rep.get_snapshot()
    assert snap_rep.is_finished
    sum_rep = build_match_summary(snap_rep)
    assert sum_rep is not None
    assert sum_rep.end_reason is GameEndReason.REPETITION
    assert sum_rep.winner_participant is None
    assert sum_rep.winner_turn is None
    assert sum_rep.move_count == 12
    assert len(sum_rep.recent_moves_usi) == 6
    assert sum_rep.to_dict()["winner_participant"] is None
