"""ローカル対局履歴ストア（Protocol＋ファイル実装）と終局自動保存の単体テスト (#203)."""

from __future__ import annotations

import ast
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from shogi_mcp.application import (
    DEFAULT_MAX_HISTORY_RECORDS,
    HISTORY_INDEX_FILENAME,
    HISTORY_RECORDS_DIRNAME,
    HISTORY_REVIEWS_DIRNAME,
    FileMatchHistoryStore,
    GameApplicationService,
    GameEventKind,
    MatchHistoryEntry,
    MatchHistoryRecord,
    MatchHistoryRepository,
    MatchHistorySaveResult,
    MatchHistorySource,
    compute_moves_sha256,
    default_history_storage_dir,
    default_persona_storage_dir,
    get_preset_persona,
)
from shogi_mcp.domain import (
    Game,
    GameEndReason,
    GameMode,
    GameResult,
    KifHeader,
    KifParseError,
    Move,
    Participant,
    PieceType,
    Position,
    Square,
    Turn,
    export_kif,
    export_kif_bytes,
    parse_kif,
)
from shogi_mcp.engine import CandidateMove, EngineAnalysisResult, StrengthLevel


def _make_sample_kif(
    usi_moves: list[str],
    *,
    sente_name: str = "あなた",
    gote_name: str = "アリス・白鷺",
    event: str = "Shogi_MCP 対局",
    start_datetime: str | None = "2026/12/25 19:00:00",
    resign: bool = True,
    comments: dict[int, str] | None = None,
) -> str:
    game = Game.new_game()
    moves = [Move.from_usi(u) for u in usi_moves]
    for mv in moves:
        game.make_move(mv)
    result = game.resign(game.current_participant) if resign and not game.is_finished else None
    header = KifHeader(
        sente_name=sente_name,
        gote_name=gote_name,
        event=event,
        start_datetime=start_datetime,
    )
    return export_kif(moves, header=header, result=result, comments=comments)


def _distinct_opening_moves(index: int) -> list[str]:
    """ローテーション試験向けに互いに異なる合法 2 手手順を生成する."""
    sente_openings = [
        "7g7f",
        "2g2f",
        "3g3f",
        "4g4f",
        "5g5f",
        "6g6f",
        "1g1f",
        "9g9f",
        "7i6h",
        "3i4h",
    ]
    gote_replies = [
        "3c3d",
        "8c8d",
        "4c4d",
        "5c5d",
        "6c6d",
        "7c7d",
        "1c1d",
        "9c9d",
        "3a4b",
        "7a6b",
    ]
    return [
        sente_openings[index % len(sente_openings)],
        gote_replies[(index // len(sente_openings)) % len(gote_replies)],
    ]


class _FakeEngineAnalyzer:
    """コーチング終局テスト用の決定論的フェイク解析器."""

    def __init__(self, move_usi: str = "3c3d") -> None:
        self._move_usi = move_usi

    def analyze(
        self,
        position: Position,
        *,
        strength_level: StrengthLevel = StrengthLevel.TAKE,
        multi_pv: int = 3,
        movetime_ms: int | None = None,
        timeout_sec: float = 5.0,
    ) -> EngineAnalysisResult:
        _ = (position, multi_pv, movetime_ms, timeout_sec)
        return EngineAnalysisResult(
            available=True,
            strength_level=strength_level,
            candidates=(
                CandidateMove(
                    rank=1,
                    move_usi=self._move_usi,
                    move_ja="",
                    score_cp=0,
                    mate_plies=None,
                    pv=(self._move_usi,),
                    depth=2,
                ),
            ),
            best_move=self._move_usi,
        )

    def notify_new_game(self) -> None:
        return None

    def cancel_current_analysis(self) -> None:
        return None

    def close(self) -> None:
        return None


class _CycleFakeEngineAnalyzer:
    """飛車往復の千日手サイクルを決定論的に返すフェイク解析器."""

    def analyze(
        self,
        position: Position,
        *,
        strength_level: StrengthLevel = StrengthLevel.TAKE,
        multi_pv: int = 3,
        movetime_ms: int | None = None,
        timeout_sec: float = 5.0,
    ) -> EngineAnalysisResult:
        _ = (multi_pv, movetime_ms, timeout_sec)
        if position.turn is Turn.GOTE:
            piece = position.board.get(Square(file=8, rank=2))
            usi = "8b7b" if piece is not None and piece.piece_type is PieceType.ROOK else "7b8b"
        else:
            piece = position.board.get(Square(file=2, rank=8))
            usi = "2h3h" if piece is not None and piece.piece_type is PieceType.ROOK else "3h2h"
        return EngineAnalysisResult(
            available=True,
            strength_level=strength_level,
            candidates=(
                CandidateMove(
                    rank=1,
                    move_usi=usi,
                    move_ja="",
                    score_cp=0,
                    mate_plies=None,
                    pv=(usi,),
                    depth=2,
                ),
            ),
            best_move=usi,
        )

    def notify_new_game(self) -> None:
        return None

    def cancel_current_analysis(self) -> None:
        return None

    def close(self) -> None:
        return None


def test_history_store_respects_layer_boundary() -> None:
    """history_store.py が PySide6 や mcp に依存しないことを確認する."""
    target = (
        Path(__file__).resolve().parents[2]
        / "src"
        / "shogi_mcp"
        / "application"
        / "history_store.py"
    )
    tree = ast.parse(target.read_text(encoding="utf-8"))
    forbidden = {"PySide6", "PyQt6", "mcp", "uvicorn", "httpx"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in forbidden
        elif isinstance(node, ast.ImportFrom) and node.module:
            top = node.module.split(".")[0]
            assert top not in forbidden
            assert not node.module.startswith("shogi_mcp.gui")
            assert not node.module.startswith("shogi_mcp.mcp_server")


def test_default_history_storage_dir_and_protocol(tmp_path: Path) -> None:
    """既定保存先が default_persona_storage_dir()/history で Protocol を満たす."""
    assert default_history_storage_dir() == default_persona_storage_dir() / "history"
    store = FileMatchHistoryStore(base_dir=tmp_path)
    assert isinstance(store, MatchHistoryRepository)
    assert store.max_records == DEFAULT_MAX_HISTORY_RECORDS
    assert store.index_path == tmp_path / HISTORY_INDEX_FILENAME
    assert store.records_dir == tmp_path / HISTORY_RECORDS_DIRNAME
    assert store.reviews_dir == tmp_path / HISTORY_REVIEWS_DIRNAME
    assert store.count() == 0
    assert store.get_latest() is None
    assert store.list_entries() == ()


def test_save_list_latest_load_and_delete(tmp_path: Path) -> None:
    """保存・一覧（新しい順）・直前 1 局・読み込み・キャッシュ連動削除を検証する."""
    store = FileMatchHistoryStore(base_dir=tmp_path)
    t1 = datetime(2026, 12, 25, 10, 0, tzinfo=UTC)
    t2 = t1 + timedelta(minutes=10)

    kif1 = _make_sample_kif(["7g7f", "3c3d"], comments={1: "初手の角道"})
    kif2 = _make_sample_kif(
        ["2g2f", "8c8d", "2f2e"],
        gote_name="将棋BOT（竹）",
        event="Shogi_MCP コーチング",
    )

    res1 = store.save_record(
        kif_text=kif1,
        source=MatchHistorySource.NORMAL,
        played_at=t1,
        human_turn=Turn.SENTE,
        persona_id="alice",
        strength_level=StrengthLevel.TAKE,
    )
    res2 = store.save_record(
        kif_text=kif2,
        source=MatchHistorySource.COACHING,
        played_at=t2,
        human_turn=Turn.SENTE,
        persona_id="kanade",
        strength_level=StrengthLevel.MATSU,
    )

    assert not res1.duplicate
    assert not res2.duplicate
    assert store.count() == 2
    assert store.count(source=MatchHistorySource.NORMAL) == 1
    assert store.count(source=MatchHistorySource.COACHING) == 1

    entries = store.list_entries()
    assert [e.record_id for e in entries] == [res2.entry.record_id, res1.entry.record_id]
    latest = store.get_latest()
    assert latest is not None and latest.record_id == res2.entry.record_id
    latest_normal = store.get_latest(source=MatchHistorySource.NORMAL)
    assert latest_normal is not None and latest_normal.record_id == res1.entry.record_id
    assert store.list_entries(limit=1) == (res2.entry,)
    assert store.list_entries(limit=0) == ()

    loaded = store.load_record(res1.entry.record_id)
    assert loaded is not None
    assert loaded.entry.source is MatchHistorySource.NORMAL
    assert loaded.entry.move_count == 2
    assert loaded.entry.persona_id == "alice"
    assert loaded.entry.strength_level is StrengthLevel.TAKE
    assert "#KIF version=2.0 encoding=UTF-8" in loaded.kif_text
    assert "*初手の角道" in loaded.kif_text
    parsed = parse_kif(loaded.kif_text)
    assert [m.to_usi() for m in parsed.moves] == ["7g7f", "3c3d"]

    # 解析キャッシュファイルも連動削除されることを確認する
    cache_path = store.get_review_cache_path(res1.entry.record_id)
    assert cache_path is not None
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text('{"ok": true}\n', encoding="utf-8")
    kif_path = store.records_dir / res1.entry.kif_filename
    assert kif_path.is_file()
    assert cache_path.is_file()

    assert store.delete_record(res1.entry.record_id) is True
    assert store.delete_record(res1.entry.record_id) is False
    assert not kif_path.exists()
    assert not cache_path.exists()
    assert store.count() == 1


def test_duplicate_detection_by_moves_sha256(tmp_path: Path) -> None:
    """moves_sha256 一致時の重複検知と find_by_hash を検証する."""
    store = FileMatchHistoryStore(base_dir=tmp_path)
    kif = _make_sample_kif(["7g7f", "3c3d", "8h2b+", "3a2b"])
    expected_hash = compute_moves_sha256(["7g7f", "3c3d", "8h2b+", "3a2b"])

    first = store.save_record(kif_text=kif, source=MatchHistorySource.KIF_IMPORT)
    assert not first.duplicate
    assert first.entry.moves_sha256 == expected_hash

    found = store.find_by_hash(expected_hash)
    assert found is not None and found.record_id == first.entry.record_id
    assert store.find_by_hash("0" * 64) is None

    second = store.save_record(kif_text=kif, source=MatchHistorySource.KIF_IMPORT)
    assert second.duplicate is True
    assert second.entry.record_id == first.entry.record_id
    assert store.count() == 1

    forced = store.save_record(
        kif_text=kif,
        source=MatchHistorySource.NORMAL,
        allow_duplicate=True,
    )
    assert forced.duplicate is False
    assert forced.entry.record_id != first.entry.record_id
    assert store.count() == 2


def test_rotation_at_default_200_limit_removes_kif_and_review_cache(tmp_path: Path) -> None:
    """既定上限 200 局超過時に古い順にローテーションされ .kif とキャッシュが連動削除される."""
    store = FileMatchHistoryStore(base_dir=tmp_path)
    base_time = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    created_ids: list[str] = []
    created_kifs: list[Path] = []
    created_caches: list[Path] = []

    for idx in range(202):
        kif = _make_sample_kif(_distinct_opening_moves(idx))
        res = store.save_record(
            kif_text=kif,
            source=MatchHistorySource.NORMAL,
            played_at=base_time + timedelta(seconds=idx),
            allow_duplicate=True,
        )
        created_ids.append(res.entry.record_id)
        created_kifs.append(store.records_dir / res.entry.kif_filename)
        cache_path = store.reviews_dir / f"{res.entry.record_id}.json"
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps({"idx": idx}), encoding="utf-8")
        created_caches.append(cache_path)
        if idx < 200:
            assert res.evicted_ids == ()

    assert store.count() == 200
    assert not created_kifs[0].exists()
    assert not created_kifs[1].exists()
    assert not created_caches[0].exists()
    assert not created_caches[1].exists()
    assert created_kifs[2].exists()
    assert created_caches[2].exists()
    assert store.get_entry(created_ids[0]) is None
    assert store.get_entry(created_ids[1]) is None
    latest = store.get_latest()
    assert latest is not None and latest.record_id == created_ids[-1]


def test_max_records_validation(tmp_path: Path) -> None:
    """max_records < 1 は ValueError で拒否される."""
    with pytest.raises(ValueError):
        FileMatchHistoryStore(base_dir=tmp_path, max_records=0)


def test_path_traversal_entries_are_rejected(tmp_path: Path) -> None:
    """index.json 内のパストラバーサル kif_filename は無視・拒否され外部ファイルに触れない."""
    outside_kif = tmp_path.parent / f"{tmp_path.name}_secret.kif"
    outside_kif.write_text(_make_sample_kif(["7g7f"]), encoding="utf-8")
    store = FileMatchHistoryStore(base_dir=tmp_path)
    store.records_dir.mkdir(parents=True, exist_ok=True)
    valid = store.save_record(
        kif_text=_make_sample_kif(["2g2f"]),
        source=MatchHistorySource.NORMAL,
    )

    bad_payload = {
        "schema_version": 1,
        "entries": [
            {
                "record_id": "evil_parent",
                "kif_filename": f"../../{outside_kif.name}",
                "source": "kif_import",
                "played_at": "2026-12-25T12:00:00+00:00",
                "sente_name": "a",
                "gote_name": "b",
            },
            {
                "record_id": "evil_slash",
                "kif_filename": "sub/test.kif",
                "source": "kif_import",
                "played_at": "2026-12-25T12:00:00+00:00",
                "sente_name": "a",
                "gote_name": "b",
            },
            valid.entry.to_dict(),
        ],
    }
    store.index_path.write_text(json.dumps(bad_payload), encoding="utf-8")

    entries = store.list_entries()
    assert [e.record_id for e in entries] == [valid.entry.record_id]
    assert store.load_kif_text("evil_parent") is None
    assert store.delete_record("evil_parent") is False
    assert outside_kif.exists()
    outside_kif.unlink(missing_ok=True)


def test_corrupted_index_recovers_from_records_and_skips_broken_kif(tmp_path: Path) -> None:
    """index.json 破損時に records/*.kif から再スキャン復旧し破損 .kif は安全スキップする."""
    store = FileMatchHistoryStore(base_dir=tmp_path)
    saved = store.save_record(
        kif_text=_make_sample_kif(["7g7f", "3c3d"], event="Shogi_MCP コーチング"),
        source=MatchHistorySource.COACHING,
    )
    (store.records_dir / "broken.kif").write_bytes(b"\xff\xfe\x00invalid-kif")
    store.index_path.write_text("{broken json!!!", encoding="utf-8")

    entries = store.list_entries()
    assert len(entries) == 1
    assert entries[0].record_id == saved.entry.record_id
    assert entries[0].source is MatchHistorySource.COACHING
    assert store.load_kif_text("broken") is None

    restored = json.loads(store.index_path.read_text(encoding="utf-8"))
    assert len(restored["entries"]) == 1


def test_corrupted_individual_kif_returns_none_safely(tmp_path: Path) -> None:
    """個別 .kif 破損時も load_kif_text / load_record は例外なく None を返す."""
    store = FileMatchHistoryStore(base_dir=tmp_path)
    saved = store.save_record(
        kif_text=_make_sample_kif(["7g7f", "3c3d"]),
        source=MatchHistorySource.NORMAL,
    )
    (store.records_dir / saved.entry.kif_filename).write_text("壊れた棋譜内容\n", encoding="utf-8")
    assert store.load_kif_text(saved.entry.record_id) is None
    assert store.load_record(saved.entry.record_id) is None


def test_import_kif_cp932_copies_as_utf8_without_source_reference(tmp_path: Path) -> None:
    """外部 Shift-JIS `.kif` 取込時に元ファイル参照を持たず UTF-8 正規化コピー保存される."""
    store = FileMatchHistoryStore(base_dir=tmp_path / "history")
    service = GameApplicationService(history_repository=store)
    external_dir = tmp_path / "external"
    external_dir.mkdir()
    src_path = external_dir / "sample_sjis.kif"
    sjis_bytes = export_kif_bytes(
        [Move.from_usi("7g7f"), Move.from_usi("3c3d")],
        header=KifHeader(sente_name="先手太郎", gote_name="後手花子", event="外部棋譜"),
        encoding="cp932",
    )
    src_path.write_bytes(sjis_bytes)

    res = service.import_history_kif(src_path)
    assert not res.duplicate
    assert res.entry.source is MatchHistorySource.KIF_IMPORT
    assert res.entry.sente_name == "先手太郎"
    assert res.entry.gote_name == "後手花子"

    src_path.unlink()
    loaded = service.load_history_record(res.entry.record_id)
    assert loaded is not None
    assert "#KIF version=2.0 encoding=UTF-8" in loaded.kif_text
    assert str(external_dir) not in loaded.kif_text
    assert str(external_dir) not in store.index_path.read_text(encoding="utf-8")
    assert service.load_history_kif_text(res.entry.record_id) == loaded.kif_text

    # bytes による再取込は moves_sha256 重複検知される
    dup = service.import_history_kif(sjis_bytes)
    assert dup.duplicate is True
    assert dup.entry.record_id == res.entry.record_id


def test_service_auto_saves_on_resign_and_coaching_end(tmp_path: Path) -> None:
    """通常対局（投了）およびコーチングモード（投了）の終局時に自動保存される."""
    store = FileMatchHistoryStore(base_dir=tmp_path)
    service = GameApplicationService(
        initial_persona=get_preset_persona("alice"),
        initial_strength_level=StrengthLevel.MATSU,
        history_repository=store,
        engine_analyzer=_FakeEngineAnalyzer(),
        bot_min_move_delay_sec=0.0,
    )
    events: list[GameEventKind] = []
    seen_counts_on_finish: list[int] = []

    def _on_event(event: object) -> None:
        kind = event.kind  # type: ignore[attr-defined]
        events.append(kind)
        if kind is GameEventKind.GAME_FINISHED:
            seen_counts_on_finish.append(service.get_history_count())

    service.subscribe(_on_event)

    # 1. 通常対局の人間投了
    service.apply_move(Participant.HUMAN, "7g7f")
    service.apply_move(Participant.AGENT, "3c3d")
    snap_resign = service.resign(Participant.HUMAN)
    assert snap_resign.is_finished
    assert seen_counts_on_finish[-1] == 1
    latest = service.get_latest_history_entry()
    assert latest is not None
    assert latest.source is MatchHistorySource.NORMAL
    assert latest.end_reason is GameEndReason.RESIGNATION
    assert latest.winner_turn is Turn.GOTE
    assert latest.move_count == 2
    assert latest.persona_id == "alice"

    # 2. 通常対局のエージェント投了（相手手番中投了でもメタデータを失わず保存される）
    service.start_new_game(human_turn=Turn.SENTE, force=True, game_mode=GameMode.NORMAL)
    service.apply_move(Participant.HUMAN, "2g2f")
    service.apply_move(Participant.AGENT, "8c8d")
    snap_second = service.resign(Participant.AGENT)
    assert snap_second.is_finished
    assert service.get_history_count() == 2
    second_latest = service.get_latest_history_entry()
    assert second_latest is not None
    assert second_latest.end_reason is GameEndReason.RESIGNATION
    assert second_latest.winner_turn is Turn.SENTE
    second_kif = service.load_history_kif_text(second_latest.record_id)
    assert second_kif is not None and "相手手番中投了" in second_kif

    # 3. コーチングモードの投了
    service.start_new_game(human_turn=Turn.SENTE, force=True, game_mode=GameMode.COACHING)
    snap_coach = service.resign(Participant.HUMAN)
    assert snap_coach.is_finished
    assert service.get_history_count() == 3
    coach_latest = service.get_latest_history_entry()
    assert coach_latest is not None
    assert coach_latest.source is MatchHistorySource.COACHING
    assert coach_latest.strength_level is StrengthLevel.MATSU
    assert "将棋BOT" in coach_latest.sente_name or "将棋BOT" in coach_latest.gote_name
    assert events.count(GameEventKind.GAME_FINISHED) == 3

    service.shutdown()


def test_service_auto_saves_repetition_and_guards_same_game_id(tmp_path: Path) -> None:
    """千日手終局時に自動で `.kif` が保存・再読込でき、同一 game_id は二重保存しない."""
    store = FileMatchHistoryStore(base_dir=tmp_path)
    service = GameApplicationService(history_repository=store)
    rep_cycle = [
        (Participant.HUMAN, "2h3h"),
        (Participant.AGENT, "8b7b"),
        (Participant.HUMAN, "3h2h"),
        (Participant.AGENT, "7b8b"),
    ]
    snap = service.get_snapshot()
    for _ in range(3):
        for part, usi in rep_cycle:
            snap = service.apply_move(part, usi)
            if snap.is_finished:
                break
        if snap.is_finished:
            break

    assert snap.is_finished
    assert snap.result == GameResult(winner=None, reason=GameEndReason.REPETITION)
    assert service.get_history_count() == 1
    latest = service.get_latest_history_entry()
    assert latest is not None
    assert latest.end_reason is GameEndReason.REPETITION
    assert latest.winner_turn is None
    record = service.load_history_record(latest.record_id)
    assert record is not None
    assert parse_kif(record.kif_text).result == GameResult(
        winner=None, reason=GameEndReason.REPETITION
    )

    service._persist_finished_game_safe(snap)
    assert service.get_history_count() == 1


def test_service_auto_saves_on_coaching_bot_and_proxy_finish(tmp_path: Path) -> None:
    """コーチングの BOT 終局および 1手おまかせ終局でも自動保存される."""
    store = FileMatchHistoryStore(base_dir=tmp_path)
    service = GameApplicationService(
        initial_game_mode=GameMode.COACHING,
        history_repository=store,
        engine_analyzer=_CycleFakeEngineAnalyzer(),
        bot_min_move_delay_sec=0.0,
    )

    # 1. BOT の着手で千日手終局
    human_cycle = ["2h3h", "3h2h"]
    for idx in range(6):
        service.apply_move(Participant.HUMAN, human_cycle[idx % 2])
        assert service.wait_for_coaching_idle(timeout=5.0)
        if service.get_snapshot().is_finished:
            break

    snap = service.get_snapshot()
    assert snap.is_finished
    assert snap.result == GameResult(winner=None, reason=GameEndReason.REPETITION)
    assert service.get_history_count(source=MatchHistorySource.COACHING) == 1

    # 2. 1手おまかせ（execute_proxy_move）で千日手終局
    service.start_new_game(human_turn=Turn.GOTE, force=True, game_mode=GameMode.COACHING)
    for _ in range(7):
        assert service.wait_for_coaching_idle(timeout=5.0)
        if service.get_snapshot().is_finished:
            break
        service.execute_proxy_move()

    assert service.wait_for_coaching_idle(timeout=5.0)
    snap2 = service.get_snapshot()
    assert snap2.is_finished
    assert snap2.result == GameResult(winner=None, reason=GameEndReason.REPETITION)
    assert service.get_history_count(source=MatchHistorySource.COACHING) == 2
    service.shutdown()


def test_service_survives_history_save_failure(tmp_path: Path) -> None:
    """履歴保存が例外を送出しても対局結果・イベント配信・ロック整合性が壊れない."""

    class _FailingRepository:
        def list_entries(
            self,
            *,
            source: MatchHistorySource | None = None,
            limit: int | None = None,
        ) -> tuple[MatchHistoryEntry, ...]:
            _ = (source, limit)
            return ()

        def get_entry(self, record_id: str) -> MatchHistoryEntry | None:
            _ = record_id
            return None

        def get_latest(
            self,
            *,
            source: MatchHistorySource | None = None,
        ) -> MatchHistoryEntry | None:
            _ = source
            return None

        def load_kif_text(self, record_id: str) -> str | None:
            _ = record_id
            return None

        def load_record(self, record_id: str) -> MatchHistoryRecord | None:
            _ = record_id
            return None

        def find_by_hash(self, moves_sha256: str) -> MatchHistoryEntry | None:
            _ = moves_sha256
            return None

        def count(self, *, source: MatchHistorySource | None = None) -> int:
            _ = source
            return 0

        def save_record(
            self,
            *,
            kif_text: str,
            source: MatchHistorySource,
            played_at: datetime | None = None,
            human_turn: Turn | None = None,
            persona_id: str | None = None,
            strength_level: StrengthLevel | None = None,
            result_override: GameResult | None = None,
            allow_duplicate: bool = False,
        ) -> MatchHistorySaveResult:
            _ = (
                kif_text,
                source,
                played_at,
                human_turn,
                persona_id,
                strength_level,
                result_override,
                allow_duplicate,
            )
            raise OSError("disk full")

        def delete_record(self, record_id: str) -> bool:
            _ = record_id
            return False

    repo = _FailingRepository()
    assert isinstance(repo, MatchHistoryRepository)
    service = GameApplicationService(history_repository=repo)
    finished_events: list[GameEventKind] = []
    service.subscribe(
        lambda e: finished_events.append(e.kind) if e.kind is GameEventKind.GAME_FINISHED else None
    )

    service.apply_move(Participant.HUMAN, "7g7f")
    snap = service.resign(Participant.HUMAN)
    assert snap.is_finished
    assert finished_events == [GameEventKind.GAME_FINISHED]

    restarted = service.start_new_game(human_turn=Turn.GOTE, force=True)
    assert not restarted.is_finished
    assert restarted.move_history == ()
    assert tmp_path.exists()


def test_service_without_history_repository_returns_empty_safely() -> None:
    """history_repository 未注入時は安全に空結果を返し、import_history_kif は RuntimeError."""
    service = GameApplicationService()
    assert service.get_latest_history_entry() is None
    assert service.get_history_count() == 0
    assert service.list_history_entries() == ()
    assert service.load_history_kif_text("missing") is None
    assert service.load_history_record("missing") is None
    assert service.delete_history_record("missing") is False
    with pytest.raises(RuntimeError):
        service.import_history_kif(_make_sample_kif(["7g7f"]))


def test_import_invalid_kif_raises_parse_error(tmp_path: Path) -> None:
    """不正な `.kif` の取込は KifParseError で拒否され、履歴が増えない."""
    store = FileMatchHistoryStore(base_dir=tmp_path)
    service = GameApplicationService(history_repository=store)
    with pytest.raises(KifParseError):
        service.import_history_kif("手合割：二枚落ち\n1 ７六歩(77)\n")
    assert service.get_history_count() == 0


def test_game_finished_event_and_wait_block_until_history_save_completes(tmp_path: Path) -> None:
    """保存中に別スレッドが割り込んでも保存完了前に GAME_FINISHED が配信・起床されない."""
    import threading

    from shogi_mcp.application import TurnWaitStatus

    inner = FileMatchHistoryStore(base_dir=tmp_path)
    save_entered = threading.Event()
    allow_save_finish = threading.Event()
    save_completed = threading.Event()

    class _SlowRepository:
        def list_entries(
            self,
            *,
            source: MatchHistorySource | None = None,
            limit: int | None = None,
        ) -> tuple[MatchHistoryEntry, ...]:
            return inner.list_entries(source=source, limit=limit)

        def get_entry(self, record_id: str) -> MatchHistoryEntry | None:
            return inner.get_entry(record_id)

        def get_latest(
            self,
            *,
            source: MatchHistorySource | None = None,
        ) -> MatchHistoryEntry | None:
            return inner.get_latest(source=source)

        def load_kif_text(self, record_id: str) -> str | None:
            return inner.load_kif_text(record_id)

        def load_record(self, record_id: str) -> MatchHistoryRecord | None:
            return inner.load_record(record_id)

        def find_by_hash(self, moves_sha256: str) -> MatchHistoryEntry | None:
            return inner.find_by_hash(moves_sha256)

        def count(self, *, source: MatchHistorySource | None = None) -> int:
            return inner.count(source=source)

        def save_record(
            self,
            *,
            kif_text: str,
            source: MatchHistorySource,
            played_at: datetime | None = None,
            human_turn: Turn | None = None,
            persona_id: str | None = None,
            strength_level: StrengthLevel | None = None,
            result_override: GameResult | None = None,
            allow_duplicate: bool = False,
        ) -> MatchHistorySaveResult:
            save_entered.set()
            assert allow_save_finish.wait(timeout=5.0)
            res = inner.save_record(
                kif_text=kif_text,
                source=source,
                played_at=played_at,
                human_turn=human_turn,
                persona_id=persona_id,
                strength_level=strength_level,
                result_override=result_override,
                allow_duplicate=allow_duplicate,
            )
            save_completed.set()
            return res

        def delete_record(self, record_id: str) -> bool:
            return inner.delete_record(record_id)

    service = GameApplicationService(history_repository=_SlowRepository())
    finish_observations: list[tuple[bool, int]] = []
    wait_observations: list[tuple[TurnWaitStatus, bool, int]] = []

    def _on_event(event: object) -> None:
        kind = event.kind  # type: ignore[attr-defined]
        if kind is GameEventKind.GAME_FINISHED:
            finish_observations.append((save_completed.is_set(), service.get_history_count()))

    service.subscribe(_on_event)

    def _waiter() -> None:
        outcome = service.wait_for_agent_turn(timeout=5.0)
        wait_observations.append(
            (outcome.status, save_completed.is_set(), service.get_history_count())
        )

    waiter_thread = threading.Thread(target=_waiter, daemon=True)
    waiter_thread.start()

    resign_thread = threading.Thread(
        target=lambda: service.resign(Participant.HUMAN),
        daemon=True,
    )
    resign_thread.start()

    assert save_entered.wait(timeout=5.0)
    # 保存完了前に別スレッドからチャット送信＆_drain_events を割り込ませる
    service.send_chat(Participant.HUMAN, "割り込みテスト")
    service._drain_events()
    assert finish_observations == []
    assert wait_observations == []

    # 保存完了を許可すると、保存後に GAME_FINISHED 配信＆wait 起床が行われる
    allow_save_finish.set()
    resign_thread.join(timeout=5.0)
    waiter_thread.join(timeout=5.0)

    assert not resign_thread.is_alive()
    assert not waiter_thread.is_alive()
    assert finish_observations == [(True, 1)]
    assert wait_observations == [(TurnWaitStatus.GAME_FINISHED, True, 1)]


def test_load_record_reads_index_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """load_record() が index.json を 1 回だけ読み込むことを確認する."""
    store = FileMatchHistoryStore(base_dir=tmp_path)
    saved = store.save_record(
        kif_text=_make_sample_kif(["7g7f", "3c3d"]),
        source=MatchHistorySource.NORMAL,
    )

    orig_read_text = Path.read_text
    index_reads = 0

    def _counting_read_text(self: Path, *args: object, **kwargs: object) -> str:
        nonlocal index_reads
        if self == store.index_path:
            index_reads += 1
        return orig_read_text(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "read_text", _counting_read_text)
    loaded = store.load_record(saved.entry.record_id)
    assert loaded is not None
    assert loaded.entry.record_id == saved.entry.record_id
    assert index_reads == 1


def test_index_schema_error_and_duplicate_record_id_recovery(tmp_path: Path) -> None:
    """index.json ルート型異常・entries 型異常・重複 record_id を安全に処理する."""
    store = FileMatchHistoryStore(base_dir=tmp_path)
    saved = store.save_record(
        kif_text=_make_sample_kif(["7g7f", "3c3d"]),
        source=MatchHistorySource.NORMAL,
    )

    # 1. ルートがリスト型 → 再スキャン復旧
    store.index_path.write_text("[]", encoding="utf-8")
    assert len(store.list_entries()) == 1

    # 2. entries が dict 型 → 再スキャン復旧
    store.index_path.write_text('{"entries": {}}', encoding="utf-8")
    assert len(store.list_entries()) == 1

    # 3. 重複 record_id → 先頭 1 件のみ採用
    dup_payload = {
        "schema_version": 1,
        "entries": [saved.entry.to_dict(), saved.entry.to_dict()],
    }
    store.index_path.write_text(json.dumps(dup_payload), encoding="utf-8")
    entries = store.list_entries()
    assert len(entries) == 1
    assert entries[0].record_id == saved.entry.record_id


def test_symlink_escape_entry_is_rejected(tmp_path: Path) -> None:
    """records/ 配下のシンボリックリンクによる外部ファイル参照を拒否する."""
    outside_kif = tmp_path / "outside_secret.kif"
    outside_kif.write_text(_make_sample_kif(["7g7f"]), encoding="utf-8")
    store_dir = tmp_path / "store"
    store = FileMatchHistoryStore(base_dir=store_dir)
    store.records_dir.mkdir(parents=True, exist_ok=True)
    link_path = store.records_dir / "escape.kif"
    try:
        link_path.symlink_to(outside_kif)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"この環境ではシンボリックリンクを作成できません: {exc}")

    payload = {
        "schema_version": 1,
        "entries": [
            {
                "record_id": "escape",
                "kif_filename": "escape.kif",
                "source": "kif_import",
                "played_at": "2026-12-25T12:00:00+00:00",
                "sente_name": "a",
                "gote_name": "b",
            }
        ],
    }
    store.index_path.write_text(json.dumps(payload), encoding="utf-8")
    assert store.list_entries() == ()
    assert store.load_kif_text("escape") is None
    assert store.delete_record("escape") is False
    assert outside_kif.exists()
