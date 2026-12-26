"""対局履歴一覧画面・棋譜振り返りアドバイス画面・まとめカルテ・画面遷移統合テスト (#207)."""

from __future__ import annotations

import re
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import QApplication

from shogi_mcp.application import (
    FileMatchHistoryStore,
    GameApplicationService,
    GameReviewResult,
    MatchHistorySource,
    MoveReviewItem,
    MoveReviewVerdict,
    OverlayRole,
    ReviewAnalyzer,
    ReviewCacheStore,
    ReviewCandidateSummary,
    ReviewQuestionKind,
)
from shogi_mcp.application.coaching import BoardArrow
from shogi_mcp.domain import (
    GameEndReason,
    GameResult,
    Move,
    Participant,
    Turn,
    export_kif,
)
from shogi_mcp.engine import CandidateMove, EngineAnalysisResult, StrengthLevel
from shogi_mcp.gui import (
    HomeStartConfig,
    LatestMatchSummary,
    McpConnectionInfo,
    ReviewReturnTarget,
    ShogiMainWindow,
    build_app_stylesheet,
)


class _FakeReviewEngine:
    """テスト用の決定論的フェイク解析エンジン."""

    def __init__(self, *, delay_sec: float = 0.0) -> None:
        self._delay_sec = delay_sec
        self.closed = False
        self.cancelled = False
        self._cancel_event = threading.Event()
        self.analyze_calls = 0

    def analyze(
        self,
        position: Any,
        *,
        strength_level: StrengthLevel = StrengthLevel.MATSU,
        multi_pv: int = 3,
        movetime_ms: int | None = None,
        timeout_sec: float = 10.0,
    ) -> EngineAnalysisResult:
        _ = (strength_level, multi_pv, movetime_ms, timeout_sec)
        self.analyze_calls += 1
        local_cancel = threading.Event()
        self._cancel_event = local_cancel
        if self._delay_sec > 0:
            local_cancel.wait(self._delay_sec)
        if local_cancel.is_set() or self.closed:
            return EngineAnalysisResult(
                available=False,
                strength_level=StrengthLevel.MATSU,
                error_code="cancelled",
                error_message="cancelled",
            )
        from shogi_mcp.domain import generate_legal_moves

        legals = generate_legal_moves(position)
        cands: list[CandidateMove] = []
        for rank, mv in enumerate(legals[:3], start=1):
            cands.append(
                CandidateMove(
                    rank=rank,
                    move_usi=mv.to_usi(),
                    move_ja=mv.to_usi(),
                    score_cp=150 - (rank - 1) * 80,
                    mate_plies=None,
                    depth=1,
                    pv=(mv.to_usi(),),
                )
            )
        return EngineAnalysisResult(
            available=True,
            strength_level=StrengthLevel.MATSU,
            candidates=tuple(cands),
            best_move=cands[0].move_usi if cands else None,
            depth=1,
        )

    def cancel_current_analysis(self) -> None:
        self.cancelled = True
        self._cancel_event.set()

    def notify_new_game(self) -> None:
        self._cancel_event.clear()

    def close(self) -> None:
        self.closed = True
        self._cancel_event.set()


def _sample_moves() -> tuple[Move, ...]:
    return (
        Move.from_usi("7g7f"),
        Move.from_usi("3c3d"),
        Move.from_usi("2g2f"),
        Move.from_usi("8c8d"),
    )


def _seed_history(store: FileMatchHistoryStore) -> list[str]:
    ids: list[str] = []
    # 1. 古い通常対局（負け）
    kif1 = (
        export_kif(
            (Move.from_usi("7g7f"), Move.from_usi("3c3d")),
            result=GameResult(winner=Turn.GOTE, reason=GameEndReason.RESIGNATION),
        )
        .replace("先手：先手", "先手：あなた")
        .replace("後手：後手", "後手：セバスチャン")
    )
    s1 = store.save_record(
        kif_text=kif1,
        source=MatchHistorySource.NORMAL,
        played_at=datetime(2026, 12, 20, 10, 0, tzinfo=UTC),
        human_turn=Turn.SENTE,
        allow_duplicate=True,
    )
    ids.append(s1.entry.record_id)

    # 2. コーチング対局（勝ち: 3手指して後手が投了）
    kif2 = (
        export_kif(
            _sample_moves()[:3],
            result=GameResult(winner=Turn.SENTE, reason=GameEndReason.RESIGNATION),
        )
        .replace("先手：先手", "先手：あなた")
        .replace("後手：後手", "後手：将棋BOT（竹）")
    )
    s2 = store.save_record(
        kif_text=kif2,
        source=MatchHistorySource.COACHING,
        played_at=datetime(2026, 12, 22, 12, 0, tzinfo=UTC),
        human_turn=Turn.SENTE,
        allow_duplicate=True,
    )
    ids.append(s2.entry.record_id)

    # 3. 最新の外部 .kif
    kif3 = (
        "#KIF version=2.0 encoding=UTF-8\n"
        "手合割：平手\n"
        "先手：太郎\n"
        "後手：花子\n"
        "棋戦：テスト名人戦\n"
        "手数----指手---------消費時間--\n"
        "   1 ７六歩(77)\n"
        "   2 ３四歩(33)\n"
        "   3 ２六歩(27)\n"
        "   4 投了\n"
    )
    s3 = store.save_record(
        kif_text=kif3,
        source=MatchHistorySource.KIF_IMPORT,
        played_at=datetime(2026, 12, 25, 14, 0, tzinfo=UTC),
        allow_duplicate=True,
    )
    ids.append(s3.entry.record_id)
    return ids


def _build_precomputed_review(moves: tuple[Move, ...]) -> GameReviewResult:
    item1 = MoveReviewItem(
        move_index=1,
        turn=Turn.SENTE,
        played_move_usi="7g7f",
        played_move_ja="７六歩",
        recommended_move_usi="7g7f",
        recommended_move_ja="７六歩",
        score_before_cp=50,
        score_after_cp=50,
        score_drop_cp=0,
        is_mated_after=False,
        mate_in_plies=None,
        missed_winning_mate=False,
        verdict=MoveReviewVerdict.GOOD,
        actual_pv=("3c3d",),
        actual_pv_ja=("３四歩",),
        recommended_pv=("7g7f", "3c3d"),
        recommended_pv_ja=("７六歩", "３四歩"),
        other_candidates=(
            ReviewCandidateSummary(
                rank=2,
                move_usi="2g2f",
                move_ja="２六歩",
                score_cp=30,
                mate_plies=None,
                pv=("2g2f",),
                pv_ja=("２六歩",),
            ),
        ),
        actual_arrow=BoardArrow(
            from_square=Move.from_usi("7g7f").from_square,
            to_square=Move.from_usi("7g7f").to_square,
            role=OverlayRole.DANGER,
            dashed=True,
        ),
        recommended_arrow=BoardArrow(
            from_square=Move.from_usi("7g7f").from_square,
            to_square=Move.from_usi("7g7f").to_square,
            role=OverlayRole.OFFENSE,
            dashed=False,
        ),
        summary_ja="1手目 ７六歩：推奨手と一致（好手）",
        offline_commentary_ja="1手目 ７六歩は最善候補と一致しています。",
    )
    item3 = MoveReviewItem(
        move_index=3,
        turn=Turn.SENTE,
        played_move_usi="2g2f",
        played_move_ja="２六歩",
        recommended_move_usi="2h2f",
        recommended_move_ja="８八角成",
        score_before_cp=120,
        score_after_cp=-220,
        score_drop_cp=340,
        is_mated_after=False,
        mate_in_plies=None,
        missed_winning_mate=False,
        verdict=MoveReviewVerdict.BLUNDER,
        actual_pv=("8c8d",),
        actual_pv_ja=("８四歩",),
        recommended_pv=("2g2f", "8c8d"),
        recommended_pv_ja=("２六歩", "８四歩"),
        other_candidates=(
            ReviewCandidateSummary(
                rank=2,
                move_usi="6g6f",
                move_ja="６六歩",
                score_cp=60,
                mate_plies=None,
                pv=("6g6f",),
                pv_ja=("６六歩",),
            ),
        ),
        actual_arrow=BoardArrow(
            from_square=Move.from_usi("2g2f").from_square,
            to_square=Move.from_usi("2g2f").to_square,
            role=OverlayRole.DANGER,
            dashed=True,
        ),
        recommended_arrow=BoardArrow(
            from_square=Move.from_usi("8h2b").from_square,
            to_square=Move.from_usi("8h2b").to_square,
            role=OverlayRole.OFFENSE,
            dashed=False,
        ),
        summary_ja="3手目 ２六歩：評価値差 -340点相当（見直し推奨）",
        offline_commentary_ja="3手目 ２六歩は評価値差 -340点相当です。",
    )
    return GameReviewResult(
        target_turn=Turn.SENTE,
        moves_sha256="abc",
        total_moves=len(moves),
        items=(item1, item3),
        focus_points=(item3,),
        good_moves=(item1,),
        next_game_focus_ja=("3手目（評価差 -340点相当）の代案読み筋を確認する。",),
        completed=True,
        cancelled=False,
        error_count=0,
    )


def _create_window(
    tmp_path: Path,
    *,
    fake_engine: _FakeReviewEngine | None = None,
    confirm_result: bool = True,
    mcp_info: McpConnectionInfo | None = None,
) -> tuple[ShogiMainWindow, GameApplicationService, FileMatchHistoryStore, _FakeReviewEngine]:
    history_store = FileMatchHistoryStore(tmp_path / "history")
    cache_store = ReviewCacheStore(history_store.reviews_dir)
    engine = fake_engine if fake_engine is not None else _FakeReviewEngine()
    analyzer = ReviewAnalyzer(engine)
    service = GameApplicationService(
        engine_analyzer=_FakeReviewEngine(),
        history_repository=history_store,
        auto_start_bot=False,
    )
    window = ShogiMainWindow(
        service,
        mcp_info=mcp_info,
        review_analyzer=analyzer,
        review_cache_store=cache_store,
        confirm_callback=lambda _w, _t, _m: confirm_result,
    )
    return window, service, history_store, engine


def test_zero_hex_colors_in_all_gui_modules() -> None:
    """theme.py 以外の全 GUI モジュールに Hex 直書きがゼロであること."""
    gui_dir = Path(__file__).resolve().parents[2] / "src" / "shogi_mcp" / "gui"
    hex_pattern = re.compile(r"#[0-9a-fA-F]{3,8}\b")
    offenders: list[str] = []
    for py_file in sorted(gui_dir.glob("*.py")):
        if py_file.name == "theme.py":
            continue
        for lineno, line in enumerate(py_file.read_text(encoding="utf-8").splitlines(), start=1):
            if hex_pattern.search(line):
                offenders.append(f"{py_file.name}:{lineno}: {line.strip()}")
    assert offenders == [], f"theme.py 以外に Hex カラー直書きがあります: {offenders}"


def test_home_plan_a_and_quick_start_preserved(
    qapp: QApplication,
    qtbot: Any,
    tmp_path: Path,
) -> None:
    """ホーム案 A の 4 状態と既存「同じ設定ですぐ開始 →」非破壊を検証する."""
    prev = qapp.styleSheet()
    qapp.setStyleSheet(build_app_stylesheet())
    window, service, store, _engine = _create_window(tmp_path)
    qtbot.addWidget(window)
    try:
        window.resize(960, 760)
        window.show()
        QApplication.processEvents()

        # 状態 1: 履歴 0 件
        assert window.is_home_view_active
        assert window.home_view.history_count == 0
        assert not window.home_view.review_latest_button.isEnabled()

        # 既存「同じ設定ですぐ開始 →」で対局画面へ遷移できること
        started: list[HomeStartConfig] = []
        window.home_view.start_game_config_requested.connect(started.append)
        qtbot.mouseClick(window.home_view.quick_start_button, Qt.MouseButton.LeftButton)
        assert len(started) == 1
        assert window.is_game_view_active

        # 1 手進めてホームへ戻る → 状態 3: 進行中復帰ストリップあり
        service.apply_move(Participant.HUMAN, Move.from_usi("7g7f"))
        QApplication.processEvents()
        window.show_home_view()
        assert window.is_home_view_active
        assert window.home_view.active_game_strip.isVisible()

        # 外部 .kif を追加して同期 → 状態 4: 直近外部 .kif
        _seed_history(store)
        window.sync_history_state()
        assert window.home_view.history_count == 3
        assert window.home_view.latest_match_source_badge.isVisible()
        assert window.home_view.review_latest_button.isEnabled()

        # 状態 2: 通常表示（サマリー直接設定）
        window.home_view.set_history_state(
            history_count=2,
            latest_match=LatestMatchSummary(
                summary_text="あなた vs アリス · 30手 · 勝ち",
                is_external_kif=False,
            ),
        )
        assert not window.home_view.latest_match_source_badge.isVisible()
    finally:
        window.close()
        service.shutdown()
        qapp.setStyleSheet(prev)


def test_three_return_paths_and_state_preservation(
    qapp: QApplication,
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ホーム／対局履歴一覧／終局オーバーレイの 3 経路からの戻り先切替と状態保持."""
    prev = qapp.styleSheet()
    qapp.setStyleSheet(build_app_stylesheet())
    window, service, store, _engine = _create_window(tmp_path)
    qtbot.addWidget(window)
    try:
        setup_prompts: list[str] = []

        def _accept_setup(
            *,
            match_title: str,
            move_count: int,
            initial_turn: Turn,
        ) -> tuple[Any, Turn]:
            setup_prompts.append(match_title)
            return (service.get_persona(), initial_turn)

        monkeypatch.setattr(window, "_prompt_review_setup", _accept_setup)
        ids = _seed_history(store)
        window.sync_history_state()
        window.resize(1120, 760)
        window.show()
        QApplication.processEvents()

        # --- 経路 1: ホーム画面 → 直前を振り返る → ← ホームへ戻る ---
        qtbot.mouseClick(window.home_view.review_latest_button, Qt.MouseButton.LeftButton)
        assert window.is_review_view_active
        assert window.review_view.back_button.text() == "← ホームへ戻る"
        assert str(window.review_view.return_target) == ReviewReturnTarget.HOME.value
        assert service.is_review_mode_active()
        qtbot.mouseClick(window.review_view.back_button, Qt.MouseButton.LeftButton)
        assert window.is_home_view_active
        assert not service.is_review_mode_active()

        # --- 経路 2: 対局履歴一覧（フィルタ・検索・スクロール設定） → 振り返る → 維持復帰 ---
        qtbot.mouseClick(window.home_view.history_button, Qt.MouseButton.LeftButton)
        assert window.is_history_view_active
        window.history_view.search_input.setText("テスト名人戦")
        qtbot.mouseClick(
            window.history_view.source_buttons[MatchHistorySource.KIF_IMPORT.value],
            Qt.MouseButton.LeftButton,
        )
        QApplication.processEvents()
        assert len(window.history_view.visible_entries) == 1
        assert window.history_view.reset_filter_button.isVisible()
        row = window.history_view.row_widgets[0]
        qtbot.mouseClick(row.review_button, Qt.MouseButton.LeftButton)
        assert window.is_review_view_active
        assert window.review_view.back_button.text() == "← 対局履歴へ戻る"
        assert str(window.review_view.return_target) == ReviewReturnTarget.HISTORY.value
        qtbot.mouseClick(window.review_view.back_button, Qt.MouseButton.LeftButton)
        assert window.is_history_view_active
        assert window.history_view.search_text == "テスト名人戦"
        assert window.history_view.selected_source_filter == MatchHistorySource.KIF_IMPORT.value
        assert len(window.history_view.visible_entries) == 1

        # フィルタ解除して 3 件すべて存在すること
        window.history_view.reset_filters()
        assert len(window.history_view.visible_entries) == 3
        assert ids[-1] == window.history_view.visible_entries[0].record_id

        # --- 経路 3: 終局オーバーレイ → この対局を振り返る → ← 終局画面へ戻る（感想保持） ---
        service.start_new_game(human_turn=Turn.SENTE, force=True)
        service.apply_move(Participant.HUMAN, Move.from_usi("7g7f"))
        service.apply_move(Participant.AGENT, Move.from_usi("3c3d"))
        service.resign(Participant.HUMAN)
        QApplication.processEvents()
        window.show_game_view()
        window.game_over_overlay.set_review_text("とても良い一局でした！")
        QApplication.processEvents()
        assert window.game_over_overlay.isVisible()

        qtbot.mouseClick(window.game_over_overlay.review_game_button, Qt.MouseButton.LeftButton)
        assert window.is_review_view_active
        assert window.review_view.back_button.text() == "← 終局画面へ戻る"
        assert str(window.review_view.return_target) == ReviewReturnTarget.GAME_OVER.value
        assert len(setup_prompts) == 3
        assert not window.game_over_overlay.isVisible()

        qtbot.mouseClick(window.review_view.back_button, Qt.MouseButton.LeftButton)
        assert window.is_game_view_active
        assert window.game_over_overlay.isVisible()
        assert window.game_over_overlay.current_review_text == "とても良い一局でした！"
    finally:
        window.close()
        service.shutdown()
        qapp.setStyleSheet(prev)


def test_history_filter_and_confirmed_delete(
    qapp: QApplication,
    qtbot: Any,
    tmp_path: Path,
) -> None:
    """履歴フィルタ（勝敗・種別・検索）と確認付き削除（キャンセル保持／確定削除）."""
    prev = qapp.styleSheet()
    qapp.setStyleSheet(build_app_stylesheet())
    confirm_flag = {"allow": False}
    history_store = FileMatchHistoryStore(tmp_path / "history")
    _seed_history(history_store)
    service = GameApplicationService(
        engine_analyzer=_FakeReviewEngine(),
        history_repository=history_store,
        auto_start_bot=False,
    )
    window = ShogiMainWindow(
        service,
        review_analyzer=ReviewAnalyzer(_FakeReviewEngine()),
        review_cache_store=ReviewCacheStore(history_store.reviews_dir),
        confirm_callback=lambda _w, _t, _m: confirm_flag["allow"],
    )
    qtbot.addWidget(window)
    try:
        window.show_history_view()
        QApplication.processEvents()
        assert len(window.history_view.visible_entries) == 3

        # 初期状態ではクリアボタンは非表示
        assert window.history_view.reset_filter_button.isHidden()

        # 勝敗フィルタ: 勝ち（セグメントボタン 1 クリック）
        qtbot.mouseClick(window.history_view.outcome_buttons["win"], Qt.MouseButton.LeftButton)
        assert window.history_view.outcome_buttons["win"].property("selected") == "true"
        assert window.history_view.outcome_buttons["all"].property("selected") == "false"
        assert not window.history_view.reset_filter_button.isHidden()
        assert len(window.history_view.visible_entries) == 1
        assert window.history_view.visible_entries[0].source is MatchHistorySource.COACHING

        # 勝敗フィルタ: 負け
        qtbot.mouseClick(window.history_view.outcome_buttons["loss"], Qt.MouseButton.LeftButton)
        assert window.history_view.outcome_buttons["loss"].property("selected") == "true"
        assert len(window.history_view.visible_entries) == 1
        assert window.history_view.visible_entries[0].source is MatchHistorySource.NORMAL

        # フィルタ解除 → 削除キャンセル時は件数維持・クリアボタン非表示
        window.history_view.reset_filters()
        assert window.history_view.reset_filter_button.isHidden()
        assert len(window.history_view.visible_entries) == 3
        first_id = window.history_view.visible_entries[0].record_id
        qtbot.mouseClick(
            window.history_view.row_widgets[0].delete_button,
            Qt.MouseButton.LeftButton,
        )
        assert service.get_history_count() == 3

        # 削除確定時はストアと一覧双方から削除
        confirm_flag["allow"] = True
        qtbot.mouseClick(
            window.history_view.row_widgets[0].delete_button,
            Qt.MouseButton.LeftButton,
        )
        assert service.get_history_count() == 2
        assert all(e.record_id != first_id for e in window.history_view.visible_entries)
    finally:
        window.close()
        service.shutdown()
        qapp.setStyleSheet(prev)


def test_review_playback_arrows_keys_flip_summary_and_readonly(
    qapp: QApplication,
    qtbot: Any,
    tmp_path: Path,
) -> None:
    """再生バー・見直しチップ・←/→キー・盤面反転・比較矢印・まとめカルテ・読み取り専用."""
    prev = qapp.styleSheet()
    qapp.setStyleSheet(build_app_stylesheet())
    window, service, _store, _engine = _create_window(tmp_path)
    qtbot.addWidget(window)
    try:
        # 進行中対局を 1 手進めておき、振り返り操作が一切影響しないことを検証
        service.start_new_game(human_turn=Turn.SENTE, force=True)
        before_snap = service.apply_move(Participant.HUMAN, Move.from_usi("7g7f"))
        before_sfen = before_snap.sfen
        before_history = before_snap.move_history
        before_chats = before_snap.chat_messages

        sample = _sample_moves()
        precomputed = _build_precomputed_review(sample)
        window.review_view.load_game(
            moves=sample,
            target_turn=Turn.SENTE,
            return_target=ReviewReturnTarget.HISTORY,
            match_title="太郎 vs 花子",
            precomputed_result=precomputed,
            auto_analyze=False,
        )
        window.view_stack.setCurrentWidget(window.review_view)
        window.resize(960, 760)
        window.show()
        QApplication.processEvents()

        rv = window.review_view
        window.view_stack.setCurrentWidget(rv)
        window.resize(1080, 780)
        window.show()
        QApplication.processEvents()
        assert rv.current_move_index == 0
        assert rv.board_widget.is_preview_mode

        # 見直しチップ（! 1手 / ?? 3手）
        chip_indices = [idx for idx, _btn in rv.verdict_chip_buttons]
        assert chip_indices == [1, 3]
        qtbot.mouseClick(rv.verdict_chip_buttons[1][1], Qt.MouseButton.LeftButton)
        assert rv.current_move_index == 3
        assert rv.board_widget.review_actual_arrow is not None
        assert rv.board_widget.review_recommended_arrow is not None
        assert rv.board_widget.review_arrows_visible

        # 比較矢印描画がクラッシュせず実行できること
        pix = QPixmap(rv.board_widget.size())
        painter = QPainter(pix)
        rv.board_widget.render(painter, pix.rect().topLeft())
        painter.end()

        # 比較矢印 ON/OFF トグル
        qtbot.mouseClick(rv.compare_arrows_button, Qt.MouseButton.LeftButton)
        assert not rv.compare_arrows_enabled
        assert not rv.board_widget.review_arrows_visible
        qtbot.mouseClick(rv.compare_arrows_button, Qt.MouseButton.LeftButton)
        assert rv.compare_arrows_enabled
        assert rv.board_widget.review_arrows_visible

        # ← / → キー移動（自由質問入力欄フォーカス時は横取りしない）
        rv.setFocus()
        qtbot.keyClick(rv, Qt.Key.Key_Left)
        assert rv.current_move_index == 2
        qtbot.keyClick(rv, Qt.Key.Key_Right)
        assert rv.current_move_index == 3
        rv.question_input.setFocus()
        qtbot.keyClick(rv.question_input, Qt.Key.Key_Left)
        assert rv.current_move_index == 3

        # 盤面反転で上下持ち駒タイトルと board_widget が連動
        assert not rv.is_board_flipped
        qtbot.mouseClick(rv.flip_button, Qt.MouseButton.LeftButton)
        assert rv.is_board_flipped
        assert rv.board_widget.is_flipped
        assert "先手" in rv.top_captured_widget.title_text
        assert "後手" in rv.bottom_captured_widget.title_text

        # スライダー / 初手 / 最終手
        rv.move_slider.setValue(1)
        assert rv.current_move_index == 1
        qtbot.mouseClick(rv.last_button, Qt.MouseButton.LeftButton)
        assert rv.current_move_index == len(sample)
        qtbot.mouseClick(rv.first_button, Qt.MouseButton.LeftButton)
        assert rv.current_move_index == 0

        # オフライン質問チップ応答（案 1: 解析メモ枠に表示し、キャラ吹き出しとは分離）
        rv.go_to_move(3)
        qtbot.mouseClick(
            rv.question_chip_buttons[ReviewQuestionKind.RECOMMENDED_AIM],
            Qt.MouseButton.LeftButton,
        )
        assert "８八角成" in rv.analysis_note_label.text()
        assert rv.commentary_card.property("bubbleState") == "offline"
        assert "８八角成" not in rv.commentary_label.text()

        # まとめカルテダイアログ表示・コピー・ジャンプ
        summary_dlg = rv.open_summary_dialog()
        QApplication.processEvents()
        assert summary_dlg.isVisible()
        assert len(summary_dlg.focus_jump_buttons) == 1
        qtbot.mouseClick(summary_dlg.copy_button, Qt.MouseButton.LeftButton)
        assert "まとめカルテ" in (QApplication.clipboard().text() or "")
        rv.go_to_move(0)
        qtbot.mouseClick(summary_dlg.focus_jump_buttons[0], Qt.MouseButton.LeftButton)
        assert rv.current_move_index == 3

        # 960px 狭小幅で横見切れなし
        header = rv.back_button.parentWidget()
        assert header is not None
        for widget in (
            rv.back_button,
            rv.compare_arrows_button,
            rv.export_kif_button,
            rv.summary_button,
        ):
            tl = widget.mapTo(header, widget.rect().topLeft())
            br = widget.mapTo(header, widget.rect().bottomRight())
            assert header.rect().contains(tl) and header.rect().contains(br)

        # 読み取り専用不変性: 進行中対局が一切改変されていない
        after_snap = service.get_snapshot()
        assert after_snap.sfen == before_sfen
        assert after_snap.move_history == before_history
        assert after_snap.chat_messages == before_chats
    finally:
        window.close()
        service.shutdown()
        qapp.setStyleSheet(prev)


def test_review_mcp_question_response_and_cache_and_shutdown(
    qapp: QApplication,
    qtbot: Any,
    tmp_path: Path,
) -> None:
    """MCP 振り返り質問・応答分離、非同期解析キャッシュ保存/再利用、終了回収を検証."""
    prev = qapp.styleSheet()
    qapp.setStyleSheet(build_app_stylesheet())
    connected_info = McpConnectionInfo(
        running=True,
        host="127.0.0.1",
        port=8765,
        endpoint_url="http://127.0.0.1:8765/mcp",
        agent_connected=True,
        connected_client_name="TestCoach",
        active_session_count=1,
    )
    fake_engine = _FakeReviewEngine(delay_sec=0.01)
    history_store = FileMatchHistoryStore(tmp_path / "history")
    cache_store = ReviewCacheStore(history_store.reviews_dir)
    analyzer = ReviewAnalyzer(fake_engine)
    service = GameApplicationService(
        engine_analyzer=_FakeReviewEngine(),
        history_repository=history_store,
        auto_start_bot=False,
    )
    window = ShogiMainWindow(
        service,
        mcp_info=connected_info,
        review_analyzer=analyzer,
        review_cache_store=cache_store,
    )
    qtbot.addWidget(window)
    try:
        ids = _seed_history(history_store)
        target_id = ids[-1]
        window.sync_history_state()
        window.show()

        # 非同期解析開始 → 完了待ち → キャッシュファイル保存
        assert window.open_review_for_record(
            target_id,
            return_target=ReviewReturnTarget.HISTORY,
            target_turn_override=Turn.SENTE,
        )
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            QApplication.processEvents()
            if (
                window.review_view.review_result is not None
                and window.review_view.review_result.completed
            ):
                break
            time.sleep(0.02)
        assert window.review_view.review_result is not None
        assert window.review_view.review_result.completed
        assert cache_store.cache_path(target_id).is_file()

        # 2 回目はキャッシュヒット（エンジン呼び出し回数増加なし）
        calls_before = fake_engine.analyze_calls
        assert window.open_review_for_record(
            target_id,
            return_target=ReviewReturnTarget.HISTORY,
            target_turn_override=Turn.SENTE,
        )
        QApplication.processEvents()
        assert fake_engine.analyze_calls == calls_before
        assert "キャッシュ読込" in window.review_view.analysis_status_label.text()

        # MCP 接続状態で質問チップ送信 → ReviewResponse 受信（通常チャット履歴非混入）
        chats_before = len(service.get_chat_messages())
        window.review_view.go_to_move(1)
        qtbot.mouseClick(
            window.review_view.question_chip_buttons[ReviewQuestionKind.ACTUAL_CONTINUATION],
            Qt.MouseButton.LeftButton,
        )
        assert "コーチの回答を待っています" in window.review_view.commentary_label.text()

        # 実際に service.send_review_response 経由（GameSignalBridge）で GUI へ反映されること
        req_id = window.review_view._pending_question_request_id or ""
        service.send_review_response(
            "この手は角道を開ける自然な一手でした。",
            request_id=req_id,
        )
        deadline_resp = time.monotonic() + 2.0
        while time.monotonic() < deadline_resp:
            QApplication.processEvents()
            if "角道を開ける自然な一手" in window.review_view.commentary_label.text():
                break
            time.sleep(0.01)
        assert "角道を開ける自然な一手" in window.review_view.commentary_label.text()
        assert len(service.get_chat_messages()) == chats_before

        # 外部注入アナライザーは window.close() 時に cancel のみ（所有者側で shutdown）
        window.close()
        assert not service.is_review_mode_active()
        analyzer.shutdown()
        assert fake_engine.closed
    finally:
        analyzer.shutdown()
        service.shutdown()
        qapp.setStyleSheet(prev)


def test_review_pre_move_board_matches_comparison_arrows(
    qapp: QApplication,
    qtbot: Any,
    tmp_path: Path,
) -> None:
    """High-1 回帰: 比較矢印 ON 時は着手直前局面を表示し移動元駒が存在すること."""
    prev = qapp.styleSheet()
    qapp.setStyleSheet(build_app_stylesheet())
    window, service, _store, _engine = _create_window(tmp_path)
    qtbot.addWidget(window)
    try:
        from shogi_mcp.domain import Square

        moves = (Move.from_usi("7g7f"), Move.from_usi("3c3d"))
        item1 = MoveReviewItem(
            move_index=1,
            turn=Turn.SENTE,
            played_move_usi="7g7f",
            played_move_ja="７六歩",
            recommended_move_usi="7g7e",
            recommended_move_ja="７五歩",
            score_before_cp=20,
            score_after_cp=0,
            score_drop_cp=20,
            is_mated_after=False,
            mate_in_plies=None,
            missed_winning_mate=False,
            verdict=MoveReviewVerdict.QUESTION,
            actual_arrow=BoardArrow(
                from_square=Square.from_usi("7g"),
                to_square=Square.from_usi("7f"),
                role=OverlayRole.DANGER,
                dashed=True,
            ),
            recommended_arrow=BoardArrow(
                from_square=Square.from_usi("7g"),
                to_square=Square.from_usi("7e"),
                role=OverlayRole.OFFENSE,
                dashed=False,
            ),
            summary_ja="1手目 ７六歩",
            offline_commentary_ja="同じ駒の別マス比較テスト",
        )
        review_res = GameReviewResult(
            target_turn=Turn.SENTE,
            moves_sha256="pre",
            total_moves=len(moves),
            items=(item1,),
            focus_points=(item1,),
            completed=True,
        )
        rv = window.review_view
        window.view_stack.setCurrentWidget(rv)
        window.resize(1080, 780)
        window.show()
        QApplication.processEvents()
        rv.load_game(
            moves=moves,
            target_turn=Turn.SENTE,
            return_target=ReviewReturnTarget.HISTORY,
            match_title="比較整合テスト",
            precomputed_result=review_res,
            auto_analyze=False,
        )
        rv.go_to_move(1)
        assert rv.is_showing_pre_move_position
        # 比較矢印 ON 時は着手直前局面: 7g に先手の歩が存在し、7f は空マス
        assert rv.board_widget.piece_at(Square.from_usi("7g")) is not None
        assert rv.board_widget.piece_at(Square.from_usi("7f")) is None

        # 比較矢印 OFF 時は着手後局面: 7g が空マスになり、7f に歩が移動済み
        rv.set_compare_arrows_enabled(False)
        assert not rv.is_showing_pre_move_position
        assert rv.board_widget.piece_at(Square.from_usi("7g")) is None
        assert rv.board_widget.piece_at(Square.from_usi("7f")) is not None
    finally:
        window.close()
        service.shutdown()
        qapp.setStyleSheet(prev)


def test_review_drop_arrows_share_direction_and_render(
    qapp: QApplication,
    qtbot: Any,
    tmp_path: Path,
) -> None:
    """High-2 回帰: 同一打ち手で上下逆向きに分離せず共通方向で描画されること."""
    prev = qapp.styleSheet()
    qapp.setStyleSheet(build_app_stylesheet())
    window, service, _store, _engine = _create_window(tmp_path)
    qtbot.addWidget(window)
    try:
        from shogi_mcp.domain import PieceType, Square, create_initial_position

        bw = window.review_view.board_widget
        bw.resize(520, 560)
        bw.set_preview_position(create_initial_position())

        actual_drop = BoardArrow(
            from_square=None,
            to_square=Square.from_usi("5e"),
            role=OverlayRole.DANGER,
            drop_piece=PieceType.PAWN,
            dashed=True,
        )
        best_same_drop = BoardArrow(
            from_square=None,
            to_square=Square.from_usi("5e"),
            role=OverlayRole.OFFENSE,
            drop_piece=PieceType.PAWN,
            dashed=False,
        )
        # role が異なっても打ち手の始点・終点方向が完全一致する
        assert bw.review_arrow_endpoints(actual_drop) == bw.review_arrow_endpoints(best_same_drop)

        bw.set_review_arrows(actual_arrow=actual_drop, recommended_arrow=best_same_drop)
        pix = QPixmap(bw.size())
        painter = QPainter(pix)
        bw.render(painter, pix.rect().topLeft())
        painter.end()

        # 別の打ち手同士でも共通方向で描画可能（クラッシュしない）
        other_drop = BoardArrow(
            from_square=None,
            to_square=Square.from_usi("4d"),
            role=OverlayRole.OFFENSE,
            drop_piece=PieceType.SILVER,
            dashed=False,
        )
        bw.set_review_arrows(actual_arrow=actual_drop, recommended_arrow=other_drop)
        painter2 = QPainter(pix)
        bw.render(painter2, pix.rect().topLeft())
        painter2.end()
    finally:
        window.close()
        service.shutdown()
        qapp.setStyleSheet(prev)


def test_review_ignores_stale_delayed_mcp_responses(
    qapp: QApplication,
    qtbot: Any,
    tmp_path: Path,
) -> None:
    """Medium-1 回帰: タイムアウト後・手数移動後・別棋譜切替後の遅延応答を破棄する."""
    from shogi_mcp.application import ReviewResponse

    prev = qapp.styleSheet()
    qapp.setStyleSheet(build_app_stylesheet())
    connected_info = McpConnectionInfo(
        running=True,
        host="127.0.0.1",
        port=8765,
        endpoint_url="http://127.0.0.1:8765/mcp",
        agent_connected=True,
        connected_client_name="TestCoach",
        active_session_count=1,
    )
    window, service, _store, _engine = _create_window(tmp_path, mcp_info=connected_info)
    qtbot.addWidget(window)
    try:
        sample = _sample_moves()
        precomputed = _build_precomputed_review(sample)
        rv = window.review_view
        window.view_stack.setCurrentWidget(rv)
        window.resize(1080, 780)
        window.show()
        QApplication.processEvents()
        service.enter_review_mode()
        rv.load_game(
            moves=sample,
            target_turn=Turn.SENTE,
            return_target=ReviewReturnTarget.HISTORY,
            match_title="遅延応答テスト",
            precomputed_result=precomputed,
            auto_analyze=False,
        )
        rv.go_to_move(1)

        # 1. 質問送信 → タイムアウト → 古い ID の遅延応答が届いてもオフライン回答を維持
        qtbot.mouseClick(
            rv.question_chip_buttons[ReviewQuestionKind.RECOMMENDED_AIM],
            Qt.MouseButton.LeftButton,
        )
        timed_out_id = rv._pending_question_request_id
        assert timed_out_id
        rv._on_question_timeout()
        offline_note = rv.analysis_note_label.text()
        offline_bubble = rv.commentary_label.text()
        assert rv.commentary_card.property("bubbleState") == "idle"
        rv.receive_agent_response(
            ReviewResponse(
                request_id=timed_out_id,
                text="古いタイムアウト後応答",
                timestamp=datetime.now(UTC),
                move_index=1,
            )
        )
        assert rv.analysis_note_label.text() == offline_note
        assert rv.commentary_label.text() == offline_bubble
        assert "古いタイムアウト後応答" not in rv.commentary_label.text()

        # 2. 質問送信 → 手数移動 → 古い ID の遅延応答・空 ID 応答が届いても上書きしない
        qtbot.mouseClick(
            rv.question_chip_buttons[ReviewQuestionKind.ACTUAL_CONTINUATION],
            Qt.MouseButton.LeftButton,
        )
        moved_id = rv._pending_question_request_id
        assert moved_id
        rv.go_to_move(3)
        move3_text = rv.commentary_label.text()
        rv.receive_agent_response(
            ReviewResponse(
                request_id=moved_id,
                text="別手数の遅延応答",
                timestamp=datetime.now(UTC),
                move_index=1,
            )
        )
        rv.receive_agent_response(
            ReviewResponse(
                request_id="",
                text="IDなしの不要応答",
                timestamp=datetime.now(UTC),
            )
        )
        assert rv.commentary_label.text() == move3_text

        # 3. 質問送信 → 別棋譜切替 → 古い ID の遅延応答が届いても上書きしない
        qtbot.mouseClick(
            rv.question_chip_buttons[ReviewQuestionKind.OTHER_CANDIDATES],
            Qt.MouseButton.LeftButton,
        )
        switched_id = rv._pending_question_request_id
        assert switched_id
        rv.load_game(
            moves=sample[:2],
            target_turn=Turn.SENTE,
            return_target=ReviewReturnTarget.HISTORY,
            match_title="切替後棋譜",
            auto_analyze=False,
        )
        fresh_text = rv.commentary_label.text()
        rv.receive_agent_response(
            ReviewResponse(
                request_id=switched_id,
                text="旧棋譜の遅延応答",
                timestamp=datetime.now(UTC),
                move_index=3,
            )
        )
        assert rv.commentary_label.text() == fresh_text
    finally:
        window.close()
        service.shutdown()
        qapp.setStyleSheet(prev)


def test_export_kif_from_review_preserves_game_result(
    qapp: QApplication,
    qtbot: Any,
    tmp_path: Path,
) -> None:
    """Medium-2 回帰: 振り返り画面からの .kif 書出で終局結果が欠落しないこと."""
    prev = qapp.styleSheet()
    qapp.setStyleSheet(build_app_stylesheet())
    window, service, store, _engine = _create_window(tmp_path)
    qtbot.addWidget(window)
    try:
        ids = _seed_history(store)
        window.sync_history_state()
        window.show()

        # 経路 A: 終局手（投了）を含む保存済み .kif から振り返り画面 → 書出プレビュー
        assert window.open_review_for_record(
            ids[-1],
            return_target=ReviewReturnTarget.HISTORY,
        )
        dlg_from_record = window.open_export_kif_for_review()
        assert dlg_from_record is not None
        assert "投了" in dlg_from_record.export_preview_edit.toPlainText()
        dlg_from_record.reject()

        # 経路 B: 終局オーバーレイから振り返り画面 → 書出プレビュー
        service.start_new_game(human_turn=Turn.SENTE, force=True)
        service.apply_move(Participant.HUMAN, Move.from_usi("7g7f"))
        service.apply_move(Participant.AGENT, Move.from_usi("3c3d"))
        service.resign(Participant.HUMAN)
        QApplication.processEvents()
        window.show_game_view()
        assert window.open_review_for_current_game()
        dlg_from_game = window.open_export_kif_for_review()
        assert dlg_from_game is not None
        assert "投了" in dlg_from_game.export_preview_edit.toPlainText()
        dlg_from_game.reject()
    finally:
        window.close()
        service.shutdown()
        qapp.setStyleSheet(prev)


def test_history_view_restores_saved_scroll_value_after_hide(
    qapp: QApplication,
    qtbot: Any,
    tmp_path: Path,
) -> None:
    """Low-1 回帰: 非表示中のスクロールバー値 0 でも保存済みスクロール位置を復元すること."""
    prev = qapp.styleSheet()
    qapp.setStyleSheet(build_app_stylesheet())
    window, service, store, _engine = _create_window(tmp_path)
    qtbot.addWidget(window)
    try:
        # スクロールが発生するよう十分な件数を登録
        for i in range(18):
            kif = (
                export_kif(
                    (Move.from_usi("7g7f"), Move.from_usi("3c3d")),
                    result=GameResult(winner=Turn.GOTE, reason=GameEndReason.RESIGNATION),
                )
                .replace("先手：先手", f"先手：テスト{i}")
                .replace("後手：後手", "後手：相手")
            )
            store.save_record(
                kif_text=kif,
                source=MatchHistorySource.NORMAL,
                played_at=datetime(2026, 12, 1, 0, i, tzinfo=UTC),
                human_turn=Turn.SENTE,
                allow_duplicate=True,
            )
        window.resize(960, 480)
        window.show()
        window.show_history_view(preserve_state=False)
        QApplication.processEvents()

        sb = window.history_view.list_scroll.verticalScrollBar()
        assert sb.maximum() > 0
        target_scroll = min(150, sb.maximum())
        sb.setValue(target_scroll)
        saved = window.history_view.save_scroll_position()
        assert saved == target_scroll

        # 非表示中のレイアウト変化で値が一時的に 0 に落ちたケースを模擬
        sb.setValue(0)
        window.history_view.set_entries(service.list_history_entries(), preserve_state=True)
        QApplication.processEvents()
        assert sb.value() == target_scroll

        # リセット時は保存値も 0 にクリアされること
        window.history_view.reset_filters()
        assert window.history_view._saved_scroll_value == 0
    finally:
        window.close()
        service.shutdown()
        qapp.setStyleSheet(prev)


def test_review_plan_a_persona_and_scrollable_chips_over_12(
    qapp: QApplication,
    qtbot: Any,
) -> None:
    """案 A キャラアバター・表情連動（読み上げなし）と案 1 全件横スクロールチップ検証."""
    from shogi_mcp.application import (
        PERSONA_ID_ALICE,
        MoveReviewItem,
        MoveReviewVerdict,
        get_preset_persona,
    )
    from shogi_mcp.domain import PersonaExpression
    from shogi_mcp.gui.review_view import ReviewView

    prev = qapp.styleSheet()
    qapp.setStyleSheet(build_app_stylesheet())
    alice = get_preset_persona(PERSONA_ID_ALICE)
    view = ReviewView(initial_persona=alice)
    qtbot.addWidget(view)
    try:
        assert view.advisor_name_label.text() == alice.display_name
        assert not view.advisor_avatar_label.pixmap().isNull()

        # 34 手分の手順と 16 件の注目手（12 件上限撤廃で全件表示）
        long_moves = tuple(
            Move.from_usi(u)
            for u in (
                "7g7f",
                "3c3d",
                "2g2f",
                "8c8d",
                "2f2e",
                "8d8e",
                "6i7h",
                "4a3b",
                "3i3h",
                "7a6b",
                "5i5h",
                "5a5b",
                "9g9f",
                "9c9d",
                "1g1f",
                "1c1d",
                "4g4f",
                "4c4d",
                "6g6f",
                "6c6d",
                "3g3f",
                "3b4c",
                "3h3g",
                "6b6c",
                "5h4h",
                "5b4b",
                "7i6h",
                "8b9b",
                "2h3h",
                "9b8b",
                "3h2h",
                "8b9b",
                "2h3h",
                "9b8b",
            )
        )
        verdicts = (
            MoveReviewVerdict.BLUNDER,
            MoveReviewVerdict.QUESTION,
            MoveReviewVerdict.GOOD,
        )
        items = tuple(
            MoveReviewItem(
                move_index=i * 2 + 1,
                turn=Turn.SENTE,
                played_move_usi=long_moves[i * 2].to_usi(),
                played_move_ja=f"▲テスト{i * 2 + 1}",
                recommended_move_usi=long_moves[i * 2].to_usi(),
                recommended_move_ja=f"▲推奨{i * 2 + 1}",
                score_before_cp=100,
                score_after_cp=0 if i % 3 == 0 else 100,
                score_drop_cp=350 if i % 3 == 0 else (150 if i % 3 == 1 else 0),
                is_mated_after=False,
                mate_in_plies=None,
                missed_winning_mate=False,
                verdict=verdicts[i % 3],
                summary_ja=f"診断{i}",
                offline_commentary_ja=f"解説{i}",
                analysis_available=True,
            )
            for i in range(16)
        )
        result = GameReviewResult(
            target_turn=Turn.SENTE,
            moves_sha256="dummy",
            total_moves=len(long_moves),
            items=items,
            completed=True,
        )
        view.load_game(
            record_id="rec-scroll",
            match_title="スクロール検証",
            moves=long_moves,
            target_turn=Turn.SENTE,
            return_target=ReviewReturnTarget.HOME,
            precomputed_result=result,
            auto_analyze=False,
        )
        QApplication.processEvents()

        # 12 件上限撤廃で全 16 件表示される
        assert len(view.verdict_chip_buttons) == 16
        assert "すべて (16)" in view.verdict_filter_buttons["all"].text()

        # 種別ミニフィルタ（?? / ? / !）
        qtbot.mouseClick(view.verdict_filter_buttons["blunder"], Qt.MouseButton.LeftButton)
        assert len(view.verdict_chip_buttons) == 6
        qtbot.mouseClick(view.verdict_filter_buttons["question"], Qt.MouseButton.LeftButton)
        assert len(view.verdict_chip_buttons) == 5
        qtbot.mouseClick(view.verdict_filter_buttons["good"], Qt.MouseButton.LeftButton)
        assert len(view.verdict_chip_buttons) == 5
        qtbot.mouseClick(view.verdict_filter_buttons["all"], Qt.MouseButton.LeftButton)
        assert len(view.verdict_chip_buttons) == 16

        # 診断連動表情（BLUNDER -> FRUSTRATED / QUESTION -> SURPRISED / GOOD -> SMUG）
        view.go_to_move(1)  # BLUNDER
        assert view.advisor_expression is PersonaExpression.FRUSTRATED
        assert view.advisor_expr_tag.text() == "惜しい"
        view.go_to_move(3)  # QUESTION
        assert view.advisor_expression is PersonaExpression.SURPRISED
        assert view.advisor_expr_tag.text() == "むむっ"
        view.go_to_move(5)  # GOOD
        assert view.advisor_expression is PersonaExpression.SMUG
        assert view.advisor_expr_tag.text() == "お見事"
    finally:
        view.shutdown()
        qapp.setStyleSheet(prev)


def test_review_plan_b_setup_dialog_and_locked_session(
    qapp: QApplication,
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """案 B 開始前モーダル（アドバイザー・視点選択）と振り返り中の固定・離脱解除を検証."""
    from shogi_mcp.application import (
        PERSONA_ID_ALICE,
        PERSONA_ID_CUSTOM,
        PERSONA_ID_KANADE,
        PERSONA_ID_SEBASTIAN,
        CustomPersonaConfig,
        PersonaSettings,
        get_preset_persona,
    )
    from shogi_mcp.gui.review_setup_dialog import ReviewSetupDialog

    prev = qapp.styleSheet()
    qapp.setStyleSheet(build_app_stylesheet())
    window, service, store, _engine = _create_window(tmp_path)
    qtbot.addWidget(window)
    try:
        ids = _seed_history(store)
        alice = get_preset_persona(PERSONA_ID_ALICE)
        sebastian = get_preset_persona(PERSONA_ID_SEBASTIAN)
        kanade = get_preset_persona(PERSONA_ID_KANADE)
        service.set_persona(alice)
        window._sync_persona_widgets(alice, force=True)

        # ダイアログ単体: カスタム未設定は無効、選択したキャラと視点が確定ボタン文言へ反映
        dlg = ReviewSetupDialog(
            match_title="あなた vs アリス・白鷺",
            move_count=12,
            persona_settings=PersonaSettings(),
            initial_persona=alice,
            initial_turn=Turn.SENTE,
        )
        qtbot.addWidget(dlg)
        assert not dlg.advisor_buttons[PERSONA_ID_CUSTOM].isEnabled()
        qtbot.mouseClick(dlg.advisor_buttons[PERSONA_ID_SEBASTIAN], Qt.MouseButton.LeftButton)
        qtbot.mouseClick(dlg.turn_buttons[Turn.GOTE], Qt.MouseButton.LeftButton)
        assert dlg.selected_persona.persona_id == PERSONA_ID_SEBASTIAN
        assert dlg.selected_turn is Turn.GOTE
        assert dlg.start_button.text() == "セバスチャンと振り返る"

        # カスタム設定済みの場合は選択可能
        dlg_custom = ReviewSetupDialog(
            match_title="テスト対局",
            move_count=4,
            persona_settings=PersonaSettings(
                selected_persona_id=PERSONA_ID_CUSTOM,
                custom=CustomPersonaConfig(display_name="自作先生", profile_text="丁寧な先生"),
            ),
            initial_persona=alice,
            initial_turn=Turn.SENTE,
        )
        qtbot.addWidget(dlg_custom)
        assert dlg_custom.advisor_buttons[PERSONA_ID_CUSTOM].isEnabled()
        qtbot.mouseClick(dlg_custom.advisor_buttons[PERSONA_ID_CUSTOM], Qt.MouseButton.LeftButton)
        assert dlg_custom.selected_persona.display_name == "自作先生"

        # キャンセル時は振り返り画面へ遷移しない
        monkeypatch.setattr(window, "_prompt_review_setup", lambda **_kw: None)
        assert not window.open_review_for_record(
            ids[-1],
            return_target=ReviewReturnTarget.HISTORY,
            prompt_setup=True,
        )
        assert not service.is_review_mode_active()

        # 確定時は選んだアドバイザー・視点で開始し、セッション中は対局側変更で上書きされない
        monkeypatch.setattr(
            window,
            "_prompt_review_setup",
            lambda **_kw: (sebastian, Turn.GOTE),
        )
        assert window.open_review_for_record(
            ids[-1],
            return_target=ReviewReturnTarget.HISTORY,
            prompt_setup=True,
        )
        rv = window.review_view
        assert rv.is_advisor_locked
        assert rv.advisor_persona.persona_id == PERSONA_ID_SEBASTIAN
        assert rv.advisor_name_label.text() == sebastian.display_name
        assert service.get_persona().persona_id == PERSONA_ID_ALICE
        assert service.get_review_advisor_persona().persona_id == PERSONA_ID_SEBASTIAN
        assert "後手" in rv.perspective_label.text()

        # 対局側をかなでへ変更しても振り返り中はセバスチャン固定を維持
        service.set_persona(kanade)
        window._sync_persona_widgets(kanade, force=True)
        assert rv.advisor_persona.persona_id == PERSONA_ID_SEBASTIAN

        # キャラアイコンクリックで振り返り担当（セバスチャン）の説明ダイアログを開く
        qtbot.mouseClick(rv.advisor_avatar_label, Qt.MouseButton.LeftButton)
        QApplication.processEvents()
        profile_dlg = window.active_persona_profile_dialog
        assert profile_dlg is not None
        assert profile_dlg.persona.persona_id == PERSONA_ID_SEBASTIAN
        profile_dlg.reject()

        # 振り返り画面から離脱すると固定解除・review_advisor_persona クリア
        window._leave_review_view_if_active()
        assert not rv.is_advisor_locked
        assert service.get_review_advisor_persona().persona_id == PERSONA_ID_KANADE
    finally:
        window.close()
        service.shutdown()
        qapp.setStyleSheet(prev)


def test_review_font_size_sync_and_reply_tts_once(
    qapp: QApplication,
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """文字サイズ変更（回答・解析メモ・質問欄）の双方向同期と返信時 1 回読み上げを検証."""
    from shogi_mcp.application import (
        PERSONA_ID_SEBASTIAN,
        AgentPersona,
        ReviewResponse,
        get_preset_persona,
    )
    from shogi_mcp.gui.chat_panel import ChatFontSize

    prev = qapp.styleSheet()
    qapp.setStyleSheet(build_app_stylesheet())
    connected_info = McpConnectionInfo(
        running=True,
        host="127.0.0.1",
        port=8765,
        endpoint_url="http://127.0.0.1:8765/mcp",
        agent_connected=True,
        connected_client_name="TestCoach",
        active_session_count=1,
    )
    window, service, _store, _engine = _create_window(tmp_path, mcp_info=connected_info)
    qtbot.addWidget(window)
    try:
        rv = window.review_view
        window.view_stack.setCurrentWidget(rv)
        window.resize(1080, 780)
        window.show()
        QApplication.processEvents()

        # 文字サイズ切替（大 → 回答吹き出し・解析メモ・質問入力欄すべて反映 & ChatPanel 同期）
        qtbot.mouseClick(rv.font_size_buttons[ChatFontSize.LARGE], Qt.MouseButton.LeftButton)
        assert rv.chat_font_size is ChatFontSize.LARGE
        assert window.chat_panel.font_size is ChatFontSize.LARGE
        assert rv.commentary_label.font().pixelSize() == ChatFontSize.LARGE.body_px
        assert rv.analysis_note_label.font().pixelSize() == ChatFontSize.LARGE.body_px
        assert rv.question_input.font().pixelSize() == ChatFontSize.LARGE.body_px

        # ChatPanel 側変更 → ReviewView 側へも同期
        window.chat_panel.set_font_size(ChatFontSize.SMALL)
        assert rv.chat_font_size.value == ChatFontSize.SMALL.value
        assert rv.commentary_label.font().pixelSize() == ChatFontSize.SMALL.body_px
        assert rv.question_input.font().pixelSize() == ChatFontSize.SMALL.body_px

        # 読み上げ: 有効な MCP 返信時のみ選択中アドバイザーで 1 回だけ呼び出し、重複・遅延は無視
        spoken: list[tuple[str, str]] = []

        def _fake_speak(text: str, persona: AgentPersona) -> int:
            spoken.append((text, persona.persona_id))
            return 1

        monkeypatch.setattr(window, "_speak_review_voice", _fake_speak)
        sebastian = get_preset_persona(PERSONA_ID_SEBASTIAN)
        rv.set_persona(sebastian, locked=True)
        sample = _sample_moves()
        precomputed = _build_precomputed_review(sample)
        service.enter_review_mode()
        rv.load_game(
            moves=sample,
            target_turn=Turn.SENTE,
            return_target=ReviewReturnTarget.HISTORY,
            match_title="読み上げテスト",
            precomputed_result=precomputed,
            auto_analyze=False,
        )
        rv.go_to_move(1)
        rv.set_chat_font_size(ChatFontSize.XLARGE)
        qtbot.mouseClick(
            rv.question_chip_buttons[ReviewQuestionKind.RECOMMENDED_AIM],
            Qt.MouseButton.LeftButton,
        )
        # 質問送信直後（waiting 状態）でも選択中文字サイズがリセットされない
        assert rv.commentary_label.font().pixelSize() == ChatFontSize.XLARGE.body_px
        assert rv.commentary_caption_label.font().pixelSize() == ChatFontSize.XLARGE.meta_px
        req_id = rv._pending_question_request_id or ""
        assert req_id
        resp = ReviewResponse(
            request_id=req_id,
            text="良い一手かと存じます。",
            timestamp=datetime.now(UTC),
            move_index=1,
        )
        window._on_review_response_received(resp)
        assert spoken == [("良い一手かと存じます。", sebastian.persona_id)]
        # 返信反映後（replied 状態）でも選択中文字サイズが維持される
        assert rv.commentary_label.font().pixelSize() == ChatFontSize.XLARGE.body_px
        assert rv.commentary_caption_label.font().pixelSize() == ChatFontSize.XLARGE.meta_px

        # 同一 request_id の重複受信・不一致 ID では読み上げない
        window._on_review_response_received(resp)
        window._on_review_response_received(
            ReviewResponse(
                request_id="stale-id",
                text="古い回答",
                timestamp=datetime.now(UTC),
                move_index=1,
            )
        )
        assert len(spoken) == 1

        # 回答待ち中に別セッションとしてアドバイザーを再設定した場合、旧応答は破棄される
        qtbot.mouseClick(
            rv.question_chip_buttons[ReviewQuestionKind.RECOMMENDED_AIM],
            Qt.MouseButton.LeftButton,
        )
        old_req_id = rv._pending_question_request_id or ""
        assert old_req_id
        rv.set_persona(get_preset_persona("alice"), locked=True)
        assert rv._pending_question_request_id is None
        window._on_review_response_received(
            ReviewResponse(
                request_id=old_req_id,
                text="遅れて届いた旧セッションの回答",
                timestamp=datetime.now(UTC),
                move_index=1,
            )
        )
        assert "旧セッションの回答" not in rv.commentary_label.text()
        assert len(spoken) == 1
    finally:
        window.close()
        service.shutdown()
        qapp.setStyleSheet(prev)
