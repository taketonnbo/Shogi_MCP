"""USI エンジンクライアント・強さ設定永続化・サービス統合の単体テスト (#93)."""

from __future__ import annotations

import ast
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from shogi_mcp.application import (
    DEFAULT_STRENGTH_LEVEL,
    EngineAnalysisResult,
    EngineSettings,
    EngineSettingsStore,
    GameApplicationService,
    GameEvent,
    GameEventKind,
    StrengthLevel,
)
from shogi_mcp.domain import (
    Participant,
    Position,
    Turn,
    create_initial_position,
    position_to_sfen,
)
from shogi_mcp.engine import CandidateMove, UsiEngineClient, resolve_engine_executable


def _write_fake_usi_script(tmp_path: Path, name: str, body: str) -> Path:
    """テスト用の擬似 USI エンジン Python スクリプトを生成する."""
    script = tmp_path / name
    script.write_text(textwrap.dedent(body).lstrip(), encoding="utf-8")
    return script


class _StubAnalyzer:
    """`GameApplicationService` ロック外実行・呼び出し記録用のスタブ解析器."""

    def __init__(self, *, delay_sec: float = 0.0) -> None:
        self.delay_sec = delay_sec
        self.calls: list[tuple[str, StrengthLevel, int, int | None]] = []
        self.new_game_count = 0
        self.cancel_count = 0
        self.close_count = 0
        self.started_event = threading.Event()
        self.release_event = threading.Event()
        self.block_until_release = False

    def analyze(
        self,
        position: Position,
        *,
        strength_level: StrengthLevel,
        multi_pv: int = 3,
        movetime_ms: int | None = None,
        timeout_sec: float = 10.0,
    ) -> EngineAnalysisResult:
        _ = timeout_sec
        self.calls.append((position_to_sfen(position), strength_level, multi_pv, movetime_ms))
        self.started_event.set()
        if self.block_until_release:
            self.release_event.wait(timeout=5.0)
        elif self.delay_sec > 0:
            time.sleep(self.delay_sec)
        return EngineAnalysisResult(
            available=True,
            strength_level=strength_level,
            candidates=(
                CandidateMove(
                    rank=1,
                    move_usi="7g7f",
                    move_ja="▲７六歩",
                    score_cp=35,
                    mate_plies=None,
                    pv=("7g7f", "3c3d"),
                    depth=6,
                ),
            ),
            best_move="7g7f",
            depth=6,
            nodes=1200,
            elapsed_ms=25,
        )

    def notify_new_game(self) -> None:
        self.new_game_count += 1

    def cancel_current_analysis(self) -> None:
        self.cancel_count += 1

    def close(self) -> None:
        self.close_count += 1


def test_strength_level_from_raw_and_labels() -> None:
    """`StrengthLevel` のパース・フォールバック・日本語ラベルを検証する."""
    assert StrengthLevel.from_raw("ume") is StrengthLevel.UME
    assert StrengthLevel.from_raw("梅") is StrengthLevel.UME
    assert StrengthLevel.from_raw("TAKE") is StrengthLevel.TAKE
    assert StrengthLevel.from_raw("竹") is StrengthLevel.TAKE
    assert StrengthLevel.from_raw("matsu") is StrengthLevel.MATSU
    assert StrengthLevel.from_raw("松") is StrengthLevel.MATSU
    assert StrengthLevel.from_raw("unknown") is DEFAULT_STRENGTH_LEVEL
    assert StrengthLevel.from_raw(None) is DEFAULT_STRENGTH_LEVEL
    assert StrengthLevel.from_raw(123) is DEFAULT_STRENGTH_LEVEL

    assert "梅" in StrengthLevel.UME.label_ja
    assert "竹" in StrengthLevel.TAKE.label_ja
    assert "松" in StrengthLevel.MATSU.label_ja


def test_engine_settings_store_persistence_and_corruption_fallback(tmp_path: Path) -> None:
    """`EngineSettingsStore` の保存・復元・破損/未知値フォールバックを検証する (CN-ENG-005)."""
    store = EngineSettingsStore(base_dir=tmp_path)

    # 初期状態（ファイル未存在）は竹（中級）
    assert store.resolve_strength_level() is StrengthLevel.TAKE

    # 松・梅の保存と復元
    store.save(EngineSettings(strength_level=StrengthLevel.MATSU))
    assert store.settings_path.is_file()
    assert store.resolve_strength_level() is StrengthLevel.MATSU

    store.save(EngineSettings(strength_level=StrengthLevel.UME))
    assert store.resolve_strength_level() is StrengthLevel.UME

    # JSON 破損時も例外でクラッシュせず既定値（竹）へ復帰
    store.settings_path.write_text("{broken json!!!", encoding="utf-8")
    assert store.resolve_strength_level() is StrengthLevel.TAKE

    # 未知値や型不正も安全に既定値（竹）へ復帰
    store.settings_path.write_text('{"strength_level": "legendary"}', encoding="utf-8")
    assert store.resolve_strength_level() is StrengthLevel.TAKE
    store.settings_path.write_text('["not-a-dict"]', encoding="utf-8")
    assert store.resolve_strength_level() is StrengthLevel.TAKE


def test_resolve_engine_executable_supports_env_override(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """環境変数 `SHOGI_MCP_ENGINE_PATH` による明示パス解決を検証する."""
    fake_bin = tmp_path / "custom-engine.exe"
    fake_bin.write_bytes(b"stub")

    monkeypatch.setenv("SHOGI_MCP_ENGINE_PATH", str(fake_bin))
    assert resolve_engine_executable() == fake_bin


def test_usi_client_handles_missing_binary_gracefully(tmp_path: Path) -> None:
    """エンジンバイナリ未存在時にクラッシュせず `available=False` を返すこと (CN-ENG-006)."""
    missing = tmp_path / "does-not-exist-engine.exe"
    client = UsiEngineClient(executable_path=missing)
    try:
        res = client.analyze(create_initial_position(), strength_level=StrengthLevel.TAKE)
        assert res.available is False
        assert res.error_code == "engine_not_found"
        assert res.candidates == ()
    finally:
        client.close()


def test_usi_client_filters_illegal_moves_with_domain_double_validation(tmp_path: Path) -> None:
    """エンジンが非合法手を返しても `domain` 二重検証で確実に除外されること (CN-ENG-INV-001)."""
    fake_script = _write_fake_usi_script(
        tmp_path,
        "fake_illegal_engine.py",
        """
        import sys
        for raw in sys.stdin:
            cmd = raw.strip()
            if cmd == "usi":
                print("id name FakeIllegalEngine", flush=True)
                print("usiok", flush=True)
            elif cmd == "isready":
                print("readyok", flush=True)
            elif cmd.startswith("go "):
                # multipv 1 は非合法手 (1a9i)、multipv 2 は合法手 (7g7f)、multipv 3 も合法手 (2g2f)
                print("info depth 4 nodes 100 multipv 1 score cp 999 pv 1a9i", flush=True)
                print("info depth 4 nodes 120 multipv 2 score cp 42 pv 7g7f 3c3d", flush=True)
                print("info depth 4 nodes 140 multipv 3 score cp 20 pv 2g2f 8c8d", flush=True)
                print("bestmove 1a9i", flush=True)
            elif cmd == "quit":
                break
        """,
    )
    client = UsiEngineClient(command=[sys.executable, "-u", str(fake_script)])
    try:
        res = client.analyze(
            create_initial_position(),
            strength_level=StrengthLevel.TAKE,
            multi_pv=3,
            movetime_ms=200,
            timeout_sec=5.0,
        )
        assert res.available is True
        candidate_moves = [c.move_usi for c in res.candidates]
        assert "1a9i" not in candidate_moves
        assert candidate_moves == ["7g7f", "2g2f"]
        # bestmove も非合法なら合法候補1位へフォールバック
        assert res.best_move == "7g7f"
        assert [c.rank for c in res.candidates] == [1, 2]
    finally:
        client.close()


def test_usi_client_handles_timeout_and_crash_safely(tmp_path: Path) -> None:
    """タイムアウトやクラッシュ時もハングせず `available=False` を返しプロセス回収すること."""
    hang_script = _write_fake_usi_script(
        tmp_path,
        "fake_hang_engine.py",
        """
        import sys, time
        for raw in sys.stdin:
            cmd = raw.strip()
            if cmd == "usi":
                print("usiok", flush=True)
            elif cmd == "isready":
                print("readyok", flush=True)
            elif cmd == "go" or cmd.startswith("go "):
                time.sleep(30)
            elif cmd == "quit":
                break
        """,
    )
    client_hang = UsiEngineClient(command=[sys.executable, "-u", str(hang_script)])
    try:
        res = client_hang.analyze(
            create_initial_position(),
            strength_level=StrengthLevel.MATSU,
            timeout_sec=0.4,
        )
        assert res.available is False
        assert res.error_code == "engine_timeout"
        assert client_hang.is_running is False
    finally:
        client_hang.close()

    crash_script = _write_fake_usi_script(
        tmp_path,
        "fake_crash_engine.py",
        """
        import sys
        for raw in sys.stdin:
            cmd = raw.strip()
            if cmd == "usi":
                print("usiok", flush=True)
            elif cmd == "isready":
                print("readyok", flush=True)
            elif cmd == "go" or cmd.startswith("go "):
                sys.exit(2)
        """,
    )
    client_crash = UsiEngineClient(command=[sys.executable, "-u", str(crash_script)])
    try:
        res2 = client_crash.analyze(
            create_initial_position(),
            strength_level=StrengthLevel.UME,
            timeout_sec=3.0,
        )
        assert res2.available is False
        assert res2.error_code == "engine_crashed"
        assert client_crash.is_running is False
    finally:
        client_crash.close()


def test_service_strength_level_non_destructive_and_lock_free_analysis() -> None:
    """強さ切替の非破壊性・解析の読み取り専用性とロック非占有・ライフサイクル連携を検証する."""
    stub = _StubAnalyzer()
    svc = GameApplicationService(
        initial_human_turn=Turn.SENTE,
        initial_strength_level=StrengthLevel.TAKE,
        engine_analyzer=stub,
    )
    events: list[GameEvent] = []
    svc.subscribe(events.append)

    # 1 手進めてチャットを送った状態で強さを切り替えても盤面・手番・対話履歴が不変
    svc.apply_move(Participant.HUMAN, "7g7f", comment="よろしく！")
    before = svc.get_snapshot()
    updated = svc.set_strength_level(StrengthLevel.MATSU)

    assert updated.strength_level is StrengthLevel.MATSU
    assert updated.sfen == before.sfen
    assert updated.position.move_number == before.position.move_number
    assert updated.current_participant == before.current_participant
    assert updated.chat_messages == before.chat_messages
    assert any(ev.kind is GameEventKind.STRENGTH_LEVEL_CHANGED for ev in events)

    # 解析実行中もロックを占有しないため、並行してチャット送信やスナップショット取得が可能
    stub.block_until_release = True
    analysis_holder: list[tuple[object, EngineAnalysisResult]] = []

    def _run_analysis() -> None:
        analysis_holder.append(svc.analyze_current_position(multi_pv=2, movetime_ms=300))

    worker = threading.Thread(target=_run_analysis)
    worker.start()
    try:
        assert stub.started_event.wait(timeout=2.0)
        # 解析中にチャット送信とスナップショット取得がブロックされず即座に完了すること
        msg = svc.send_chat(Participant.HUMAN, "長考中ですね")
        assert msg.text == "長考中ですね"
        snap_during = svc.get_snapshot()
        assert snap_during.sfen == before.sfen
    finally:
        stub.release_event.set()
        worker.join(timeout=3.0)

    assert len(analysis_holder) == 1
    _, res = analysis_holder[0]
    assert res.available is True
    assert res.strength_level is StrengthLevel.MATSU
    assert stub.calls[-1][1] is StrengthLevel.MATSU

    # 新規対局・キャンセル・終了でエンジンライフサイクルフックが呼ばれる
    svc.cancel_engine_analysis()
    assert stub.cancel_count == 1
    svc.start_new_game(human_turn=Turn.GOTE, force=True)
    assert stub.new_game_count == 1
    svc.shutdown()
    assert stub.close_count == 1


def test_usi_client_notify_new_game_and_close_do_not_block_on_hung_engine(
    tmp_path: Path,
) -> None:
    """ハングエンジン解析中でも `notify_new_game()` / `close()` が長時間ブロックせず回収すること."""
    hang_script = _write_fake_usi_script(
        tmp_path,
        "fake_hung_for_interrupt.py",
        """
        import sys, time
        for raw in sys.stdin:
            cmd = raw.strip()
            if cmd == "usi":
                print("usiok", flush=True)
            elif cmd == "isready":
                print("readyok", flush=True)
            elif cmd == "go" or cmd.startswith("go "):
                print("info depth 1 nodes 10 score cp 0 pv 7g7f", flush=True)
                time.sleep(30)
            elif cmd == "quit":
                break
        """,
    )
    client = UsiEngineClient(command=[sys.executable, "-u", str(hang_script)])
    results: list[EngineAnalysisResult] = []
    worker = threading.Thread(
        target=lambda: results.append(
            client.analyze(
                create_initial_position(),
                strength_level=StrengthLevel.MATSU,
                timeout_sec=15.0,
            )
        )
    )
    worker.start()
    try:
        # 起動して探索開始されるまで短時間待つ
        deadline = time.monotonic() + 3.0
        while not client.is_running and time.monotonic() < deadline:
            time.sleep(0.05)
        time.sleep(0.15)

        # notify_new_game() は _io_lock 無制限待機せず即座に返ること (CN-ENG-INV-002)
        t0 = time.monotonic()
        client.notify_new_game()
        notify_elapsed = time.monotonic() - t0
        assert notify_elapsed < 0.5, f"notify_new_game がブロックしました: {notify_elapsed:.2f}s"

        worker.join(timeout=3.0)
        assert not worker.is_alive()
        assert len(results) == 1
        assert results[0].available is False
        assert results[0].error_code == "cancelled"
        assert client.is_running is False
    finally:
        t_close = time.monotonic()
        client.close()
        assert time.monotonic() - t_close < 2.5

    # close() もハング解析中に有限時間でプロセスを強制回収して終了すること (CN-ENG-INV-004)
    client2 = UsiEngineClient(command=[sys.executable, "-u", str(hang_script)])
    results2: list[EngineAnalysisResult] = []
    worker2 = threading.Thread(
        target=lambda: results2.append(
            client2.analyze(
                create_initial_position(),
                strength_level=StrengthLevel.TAKE,
                timeout_sec=15.0,
            )
        )
    )
    worker2.start()
    try:
        deadline2 = time.monotonic() + 3.0
        while not client2.is_running and time.monotonic() < deadline2:
            time.sleep(0.05)
        time.sleep(0.15)

        t1 = time.monotonic()
        client2.close()
        close_elapsed = time.monotonic() - t1
        assert close_elapsed < 2.5, f"close() が長時間ブロックしました: {close_elapsed:.2f}s"
        worker2.join(timeout=3.0)
        assert not worker2.is_alive()
        assert client2.is_running is False
    finally:
        client2.close()


def test_engine_layer_only_depends_on_domain_and_stdlib() -> None:
    """`engine` 層が PySide6 / mcp / gui / application / mcp_server へ依存しないこと."""
    engine_dir = Path(__file__).resolve().parents[2] / "src" / "shogi_mcp" / "engine"
    forbidden = (
        "PySide6",
        "mcp",
        "shogi_mcp.gui",
        "shogi_mcp.application",
        "shogi_mcp.mcp_server",
    )
    for py_file in engine_dir.rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith(forbidden)
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith(forbidden)
