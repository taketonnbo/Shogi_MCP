"""コーチングモード GUI テスト (Issue #151 / CN-COACH-001, 004〜008, INV-001〜007)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Qt

from shogi_mcp.application import (
    BoardArrow,
    BoardHighlight,
    CandidateMove,
    EngineAnalysisResult,
    GameApplicationService,
    HintStage,
    OverlayRole,
    StrengthLevel,
    SupportFrequency,
)
from shogi_mcp.domain import (
    GameMode,
    PieceType,
    Position,
    Square,
    Turn,
    create_initial_position,
    generate_legal_moves,
)
from shogi_mcp.gui import (
    COACHING_QUICK_QUESTIONS,
    THEME_TOKENS,
    HomeStartConfig,
    HomeView,
    ShogiBoardWidget,
    ShogiMainWindow,
    build_app_stylesheet,
    overlay_role_tokens,
)

_FORBIDDEN_MODE_BADGE_WORDS = ("既存", "おすすめ", "推奨", "NEW")


_AnalysisHandler = Callable[[Position, StrengthLevel, int], EngineAnalysisResult]


def _make_candidate(
    *,
    rank: int,
    move_usi: str,
    score_cp: int,
    pv: tuple[str, ...] | None = None,
) -> CandidateMove:
    return CandidateMove(
        rank=rank,
        move_usi=move_usi,
        move_ja="",
        score_cp=score_cp,
        mate_plies=None,
        depth=4,
        pv=pv if pv is not None else (move_usi,),
    )


def _current_mode(home: HomeView) -> GameMode:
    return home.selected_game_mode


class _ScriptedAnalyzer:
    """局面 SFEN または呼出順で決定論的な解析結果を返すテスト用 `EngineAnalyzer`."""

    def __init__(self, handler: _AnalysisHandler) -> None:
        self._handler = handler
        self.calls: list[tuple[Position, StrengthLevel, int]] = []

    def analyze(
        self,
        position: Position,
        *,
        strength_level: StrengthLevel = StrengthLevel.TAKE,
        multi_pv: int = 3,
        movetime_ms: int | None = None,
        timeout_sec: float = 5.0,
    ) -> EngineAnalysisResult:
        del movetime_ms, timeout_sec
        self.calls.append((position, strength_level, multi_pv))
        return self._handler(position, strength_level, multi_pv)

    def notify_new_game(self) -> None:
        return None

    def cancel_current_analysis(self) -> None:
        return None

    def close(self) -> None:
        return None


def _default_legal_handler(
    position: Position,
    strength_level: StrengthLevel,
    multi_pv: int,
) -> EngineAnalysisResult:
    legal = generate_legal_moves(position)
    cands: list[CandidateMove] = []
    # 先手は 7g7f / 2g2f / 5i5h、後手は 3c3d / 8c8d を優先候補にする
    preferred = (
        ("7g7f", "2g2f", "5i5h") if position.turn is Turn.SENTE else ("3c3d", "8c8d", "5a5b")
    )
    legal_map = {m.to_usi(): m for m in legal}
    picked: list[str] = [u for u in preferred if u in legal_map]
    for m in legal:
        u = m.to_usi()
        if u not in picked:
            picked.append(u)
        if len(picked) >= max(1, multi_pv):
            break
    for idx, usi in enumerate(picked[: max(1, multi_pv)], start=1):
        cands.append(_make_candidate(rank=idx, move_usi=usi, score_cp=60 - (idx - 1) * 20))
    return EngineAnalysisResult(
        available=True,
        strength_level=strength_level,
        best_move=cands[0].move_usi if cands else None,
        candidates=tuple(cands),
    )


def _relative_luminance(hex_color: str) -> float:
    rgb = [int(hex_color[i : i + 2], 16) / 255.0 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    l1 = _relative_luminance(fg_hex)
    l2 = _relative_luminance(bg_hex)
    return (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05)


def test_coaching_theme_tokens_qss_selectors_and_contrast() -> None:
    """コーチング用セマンティックトークン・QSS セレクタ・WCAG AA コントラストを検証する."""
    qss = build_app_stylesheet()

    for role in OverlayRole:
        main_tok, soft_tok, stroke_tok = overlay_role_tokens(role.value)
        assert main_tok in THEME_TOKENS
        assert soft_tok in THEME_TOKENS
        assert stroke_tok in THEME_TOKENS

    for fg_key, bg_key in (
        ("banner-blunder-text", "banner-blunder-bg"),
        ("banner-chance-text", "banner-chance-bg"),
        ("coaching-hint-text", "coaching-hint-bg"),
        ("coaching-freq-chip-text", "coaching-freq-chip-bg"),
        ("text-on-accent", "status-blunder-hold"),
    ):
        ratio = _contrast_ratio(THEME_TOKENS[fg_key], THEME_TOKENS[bg_key])
        assert ratio >= 4.5, f"{fg_key} on {bg_key} contrast too low: {ratio:.2f}"

    for selector in (
        'QPushButton[btnRole="modeCard"]',
        'QPushButton[btnRole="modeCard"][selected="true"]:hover',
        'QPushButton[btnRole="modeCard"]:disabled',
        'QPushButton[btnRole="freqCard"][selected="true"]:hover',
        'QPushButton[btnRole="freqSeg"][selected="true"]:hover',
        'QPushButton[btnRole="quickChip"]:hover',
        'QPushButton[btnRole="coachingAction"][selected="true"]:hover',
        'QFrame[panelRole="blunderBanner"]',
        'QFrame[panelRole="chanceBanner"]',
        'QFrame[panelRole="botStatusBar"]',
        'QFrame[panelRole="coachingActionBar"]',
        'QLabel[statusRole="blunder_hold"]',
        'QLabel[badgeRole="coachFreqChip"]',
    ):
        assert selector in qss, f"Missing QSS selector: {selector}"


def test_home_view_equal_two_choice_mode_cards_without_bias_badges(qtbot: Any) -> None:
    """HOME 画面の対等な 2 択モードカード・優劣バッジ不在・開始設定送出を検証する (CN-COACH-001)."""
    home = HomeView()
    qtbot.addWidget(home)
    home.show()

    normal_text = home.normal_mode_card.text()
    coaching_text = home.coaching_mode_card.text()
    assert "通常対局" in normal_text
    assert "コーチングモード" in coaching_text
    for forbidden in _FORBIDDEN_MODE_BADGE_WORDS:
        assert forbidden not in normal_text
        assert forbidden not in coaching_text

    # 初期状態は通常対局（サポート頻度セクション非表示）
    assert _current_mode(home) is GameMode.NORMAL
    assert home.normal_mode_card.property("selected") == "true"
    assert home.coaching_mode_card.property("selected") == "false"
    assert not home.support_frequency_section.isVisible()

    # コーチングモード選択で見出しと頻度選択が切り替わる
    qtbot.mouseClick(home.coaching_mode_card, Qt.MouseButton.LeftButton)
    assert _current_mode(home) is GameMode.COACHING
    assert home.coaching_mode_card.property("selected") == "true"
    assert home.normal_mode_card.property("selected") == "false"
    assert home.support_frequency_section.isVisible()
    assert "コーチ" in home.persona_heading.text()
    assert "BOT" in home.strength_heading.text()
    assert "BOT" in home.gote_card.text()

    # 強さ（松）・頻度（手厚い）・後手を選んで開始シグナルを受信
    qtbot.mouseClick(
        home.strength_selector.button_for(StrengthLevel.MATSU),
        Qt.MouseButton.LeftButton,
    )
    qtbot.mouseClick(
        home.support_frequency_selector.button_for(SupportFrequency.HIGH),
        Qt.MouseButton.LeftButton,
    )
    qtbot.mouseClick(home.gote_card, Qt.MouseButton.LeftButton)

    configs: list[HomeStartConfig] = []
    turns: list[Turn] = []
    home.start_game_config_requested.connect(configs.append)
    home.start_game_requested.connect(turns.append)

    qtbot.mouseClick(home.start_game_button, Qt.MouseButton.LeftButton)
    assert turns == [Turn.GOTE]
    assert configs == [
        HomeStartConfig(
            human_turn=Turn.GOTE,
            game_mode=GameMode.COACHING,
            support_frequency=SupportFrequency.HIGH,
            strength_level=StrengthLevel.MATSU,
        )
    ]


def test_board_overlays_flipped_coordinates_and_preview_input_guard(qtbot: Any) -> None:
    """将棋盤の矢印・赤点線矢印・先後反転座標整合・プレビュー着手遮断を検証する."""
    svc_sente = GameApplicationService(initial_human_turn=Turn.SENTE)
    svc_gote = GameApplicationService(initial_human_turn=Turn.GOTE)
    board = ShogiBoardWidget()
    qtbot.addWidget(board)
    board.resize(540, 584)
    board.show()

    try:
        board.update_snapshot(svc_sente.get_snapshot())
        sq_from = Square(file=7, rank=7)
        sq_to = Square(file=7, rank=6)
        danger_arrow = BoardArrow(
            from_square=Square(file=3, rank=3),
            to_square=Square(file=3, rank=4),
            role=OverlayRole.DANGER,
            dashed=True,
        )
        drop_arrow = BoardArrow(
            from_square=None,
            to_square=Square(file=5, rank=5),
            role=OverlayRole.OFFENSE,
            drop_piece=PieceType.GOLD,
            dashed=False,
        )
        defense_arrow = BoardArrow(
            from_square=sq_from,
            to_square=sq_to,
            role=OverlayRole.DEFENSE,
            dashed=False,
        )
        board.set_coaching_overlays(
            highlights=(
                BoardHighlight(square=sq_to, role=OverlayRole.DEFENSE),
                BoardHighlight(square=Square(file=3, rank=4), role=OverlayRole.DANGER),
            ),
            arrows=(defense_arrow, drop_arrow, danger_arrow),
        )
        assert len(board.coaching_highlights) == 2
        assert len(board.coaching_arrows) == 3

        # 描画が例外なく完了し、先手視点での矢印座標が整合する
        pix_sente = board.grab()
        assert not pix_sente.isNull()
        sente_start, sente_end = board.arrow_endpoints(danger_arrow)

        # 後手視点へ反転すると盤中心に関して点対称座標へ一致する
        board.update_snapshot(svc_gote.get_snapshot())
        assert board.is_flipped
        pix_gote = board.grab()
        assert not pix_gote.isNull()
        gote_start, gote_end = board.arrow_endpoints(danger_arrow)
        center = board.grid_rect().center()
        assert abs((sente_start.x() + gote_start.x()) - 2.0 * center.x()) < 2.0
        assert abs((sente_start.y() + gote_start.y()) - 2.0 * center.y()) < 2.0
        assert abs((sente_end.x() + gote_end.x()) - 2.0 * center.x()) < 2.0
        assert abs((sente_end.y() + gote_end.y()) - 2.0 * center.y()) < 2.0

        # プレビューモード（読み取り専用）中は盤面クリック着手を完全に遮断する (CN-COACH-INV-007)
        board.update_snapshot(svc_sente.get_snapshot())
        emitted_moves: list[object] = []
        invalid_clicks: list[int] = []
        board.move_requested.connect(emitted_moves.append)
        board.invalid_action.connect(lambda: invalid_clicks.append(1))

        preview_pos = create_initial_position()
        board.set_preview_position(preview_pos)
        assert board.is_preview_mode
        assert not board.grab().isNull()

        qtbot.mouseClick(board, Qt.MouseButton.LeftButton, pos=board.square_center(sq_from))
        qtbot.mouseClick(board, Qt.MouseButton.LeftButton, pos=board.square_center(sq_to))
        assert board.selected_square is None
        assert emitted_moves == []
        assert invalid_clicks == []

        # プレビュー解除で通常操作へ復帰
        board.set_preview_position(None)
        assert not board.is_preview_mode
        qtbot.mouseClick(board, Qt.MouseButton.LeftButton, pos=board.square_center(sq_from))
        assert board.selected_square == sq_from
    finally:
        svc_sente.shutdown()
        svc_gote.shutdown()


def test_coaching_mode_ui_hint_cycle_and_normal_mode_non_regression(qtbot: Any) -> None:
    """コーチング開局・相手BOT/コーチ表示・段階ヒント循環（Lv表記なし）・通常対局非退行を検証."""
    analyzer = _ScriptedAnalyzer(_default_legal_handler)
    service = GameApplicationService(engine_analyzer=analyzer)
    window = ShogiMainWindow(service, confirm_callback=lambda _p, _t, _m: True)
    qtbot.addWidget(window)
    window.show()

    try:
        # 1. 通常対局を開始 → コーチング専用 UI はすべて非表示
        qtbot.mouseClick(window.home_view.start_game_button, Qt.MouseButton.LeftButton)
        assert window.is_game_view_active
        assert not window.bot_opponent_bar.isVisible()
        assert not window.coaching_action_bar.isVisible()
        assert not window.blunder_banner.isVisible()
        assert not window.chance_banner.isVisible()
        assert not window.chat_panel.coach_info_container.isVisible()
        assert not window.chat_panel.quick_chips_container.isVisible()
        assert window.agent_captured_widget.persona_avatar_button.isVisible()

        # 2. ホームへ戻りコーチングモードを選択して開始
        window.show_home_view()
        qtbot.mouseClick(window.home_view.coaching_mode_card, Qt.MouseButton.LeftButton)
        qtbot.mouseClick(window.home_view.start_game_button, Qt.MouseButton.LeftButton)

        assert window.is_game_view_active
        assert service.get_snapshot().game_mode is GameMode.COACHING
        assert window.bot_opponent_bar.isVisible()
        assert "BOT" in window.bot_opponent_bar.bot_title_label.text()
        assert not window.agent_captured_widget.persona_avatar_button.isVisible()
        assert "BOT" in window.agent_captured_widget.title_text
        assert window.coaching_action_bar.isVisible()
        assert window.chat_panel.coach_info_container.isVisible()
        assert "あなたのコーチ" in window.chat_panel.coach_role_label.text()
        assert window.chat_panel.coach_frequency_chip.text() == SupportFrequency.NORMAL.summary_ja
        assert window.chat_panel.quick_chips_container.isVisible()
        assert tuple(b.text() for b in window.chat_panel.quick_question_buttons) == (
            COACHING_QUICK_QUESTIONS
        )

        # 3. ヒントボタンの ○○○ → ●○○ → ●●○ → ●●● → ○○○ サイクルと Lv 表記不在を検証
        hint_btn = window.coaching_action_bar.hint_button
        assert hint_btn.text() == "💡 ヒント ○○○"

        expected_stages = (
            (HintStage.STRATEGY, "💡 方針 ●○○"),
            (HintStage.PIECE, "💡 駒 ●●○"),
            (HintStage.ARROW, "💡 矢印 ●●●"),
            (HintStage.OFF, "💡 ヒント ○○○"),
        )
        for expected_stage, expected_label in expected_stages:
            qtbot.mouseClick(hint_btn, Qt.MouseButton.LeftButton)
            qtbot.waitUntil(
                lambda st=expected_stage: (
                    window.coaching_action_bar.hint_stage is st
                    and not window._coaching_controller.is_busy
                ),
                timeout=3000,
            )
            assert hint_btn.text() == expected_label
            assert "Lv" not in hint_btn.text()
            assert "レベル" not in hint_btn.text()
            summary = window.coaching_action_bar.hint_summary_label.text()
            assert "Lv" not in summary
            assert "レベル" not in summary

            if expected_stage is HintStage.STRATEGY:
                assert window.coaching_action_bar.hint_summary_frame.isVisible()
                assert window.board_widget.coaching_highlights == ()
                assert window.board_widget.coaching_arrows == ()
                assert "7g7f" not in summary
            elif expected_stage is HintStage.PIECE:
                assert window.coaching_action_bar.hint_summary_frame.isVisible()
                assert len(window.board_widget.coaching_highlights) >= 1
                assert window.board_widget.coaching_arrows == ()
            elif expected_stage is HintStage.ARROW:
                assert window.coaching_action_bar.hint_summary_frame.isVisible()
                assert len(window.board_widget.coaching_arrows) >= 1
            else:
                assert not window.coaching_action_bar.hint_summary_frame.isVisible()
                assert window.board_widget.coaching_highlights == ()
                assert window.board_widget.coaching_arrows == ()
    finally:
        window.close()
        service.shutdown()
