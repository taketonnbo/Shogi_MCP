"""コーチングモード GUI テスト (Issue #151 / CN-COACH-001, 004〜008, INV-001〜007)."""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel

from shogi_mcp.application import (
    PERSONA_ID_ALICE,
    PERSONA_ID_DEFAULT,
    PERSONA_ID_KANADE,
    PERSONA_ID_SEBASTIAN,
    AgentPersona,
    AudioSettings,
    BoardArrow,
    BoardHighlight,
    CandidateMove,
    CoachingSettings,
    CoachingSettingsStore,
    CustomPersonaConfig,
    EngineAnalysisResult,
    GameApplicationService,
    HintStage,
    OverlayRole,
    StrengthLevel,
    SupportFrequency,
    build_custom_persona,
    get_preset_persona,
)
from shogi_mcp.domain import (
    GameMode,
    Move,
    Participant,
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
    ChatFontSize,
    GameSignalBridge,
    HomeStartConfig,
    HomeView,
    ShogiBoardWidget,
    ShogiMainWindow,
    build_app_stylesheet,
    compute_move_trail_squares,
    format_home_persona_short_name,
    format_home_start_summary,
    format_quick_start_chip_text,
    overlay_role_tokens,
)
from shogi_mcp.gui.audio_manager import SE_INVALID, SE_MOVE_NORMAL

_FORBIDDEN_MODE_BADGE_WORDS = ("既存", "おすすめ", "推奨", "NEW")
_FORBIDDEN_BLUNDER_CAUSE_LABELS = ("タダ取り", "王手放置", "大駒損", "駒損確定")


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


def _current_freq(window: ShogiMainWindow) -> SupportFrequency:
    return window.support_frequency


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

    normal_text = " ".join(
        [
            home.normal_mode_card.text(),
            home.normal_mode_card.accessibleName(),
            *(lbl.text() for lbl in home.normal_mode_card.findChildren(QLabel)),
        ]
    )
    coaching_text = " ".join(
        [
            home.coaching_mode_card.text(),
            home.coaching_mode_card.accessibleName(),
            *(lbl.text() for lbl in home.coaching_mode_card.findChildren(QLabel)),
        ]
    )
    assert "通常対局" in normal_text
    assert "コーチングモード" in coaching_text
    for forbidden in _FORBIDDEN_MODE_BADGE_WORDS:
        assert forbidden not in normal_text
        assert forbidden not in coaching_text

    # 初期状態は Step 1・通常対局（サポート頻度セクション非表示）
    assert home.current_step == 0
    assert _current_mode(home) is GameMode.NORMAL
    assert home.normal_mode_card.property("selected") == "true"
    assert home.coaching_mode_card.property("selected") == "false"
    assert not home.support_frequency_section.isVisible()

    # コーチングモード選択で Step 2 へ自動遷移し、見出しが切り替わる
    qtbot.mouseClick(home.coaching_mode_card, Qt.MouseButton.LeftButton)
    assert home.current_step == 1
    assert _current_mode(home) is GameMode.COACHING
    assert home.coaching_mode_card.property("selected") == "true"
    assert home.normal_mode_card.property("selected") == "false"
    assert "コーチ" in home.persona_heading.text()

    # Step 3 へ進むと強さ・サポート頻度・後手カードが表示される
    qtbot.mouseClick(home.next_to_confirm_button, Qt.MouseButton.LeftButton)
    assert home.current_step == 2
    assert home.support_frequency_section.isVisible()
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
        qtbot.mouseClick(window.home_view.normal_mode_card, Qt.MouseButton.LeftButton)
        qtbot.mouseClick(window.home_view.next_to_confirm_button, Qt.MouseButton.LeftButton)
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
        qtbot.mouseClick(window.home_view.next_to_confirm_button, Qt.MouseButton.LeftButton)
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
        assert hint_btn.text() == "ヒント ○○○"

        expected_stages = (
            (HintStage.STRATEGY, "方針 ●○○"),
            (HintStage.PIECE, "駒 ●●○"),
            (HintStage.ARROW, "矢印 ●●●"),
            (HintStage.OFF, "ヒント ○○○"),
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


def test_blunder_banner_undo_and_confirm_and_chance_banner(qtbot: Any) -> None:
    """大悪手保留（「ちょっと待った！」）のやり直し／そのまま指す、および好機バナーを検証."""
    trigger_chance = {"enabled": False}

    def handler(
        position: Position,
        strength_level: StrengthLevel,
        multi_pv: int,
    ) -> EngineAnalysisResult:
        del multi_pv
        # 初期局面（人間手番・move_number=0）: 人間 +100、最善は 7g7f
        if position.turn is Turn.SENTE and position.move_number == 0:
            return EngineAnalysisResult(
                available=True,
                strength_level=strength_level,
                best_move="7g7f",
                candidates=(_make_candidate(rank=1, move_usi="7g7f", score_cp=100),),
            )
        # 1 手目 9g9f 後の相手手番（move_number=1）: 相手 +650（人間 -750 ロスで大悪手発動）
        if position.turn is Turn.GOTE and position.move_number == 1:
            return EngineAnalysisResult(
                available=True,
                strength_level=strength_level,
                best_move="3c3d",
                candidates=(_make_candidate(rank=1, move_usi="3c3d", score_cp=650),),
            )
        # BOT 着手後の人間手番（move_number=2）: 人間 +500（大幅好転でチャンス到来発動）
        if trigger_chance["enabled"] and position.turn is Turn.SENTE and position.move_number == 2:
            return EngineAnalysisResult(
                available=True,
                strength_level=strength_level,
                best_move="7g7f",
                candidates=(_make_candidate(rank=1, move_usi="7g7f", score_cp=500),),
            )
        return _default_legal_handler(position, strength_level, 1)

    analyzer = _ScriptedAnalyzer(handler)
    service = GameApplicationService(
        initial_game_mode=GameMode.COACHING,
        initial_support_frequency=SupportFrequency.NORMAL,
        engine_analyzer=analyzer,
    )
    bridge = GameSignalBridge(service)
    blunder_signals: list[object] = []
    undone_signals: list[object] = []
    bridge.blunder_detected.connect(blunder_signals.append)
    bridge.move_undone.connect(undone_signals.append)

    window = ShogiMainWindow(service, confirm_callback=lambda _p, _t, _m: True)
    qtbot.addWidget(window)
    window.show()
    window.show_game_view()

    try:
        # 悪手（9g9f）を指す → 「ちょっと待った！」保留＋赤点線矢印表示
        service.apply_move(Participant.HUMAN, "9g9f")
        qtbot.waitUntil(lambda: window.blunder_banner.isVisible(), timeout=3000)

        assert window.turn_status_label.property("statusRole") == "blunder_hold"
        assert "ちょっと待った！" in window.blunder_banner.title_label.text()
        detail = window.blunder_banner.detail_label.text()
        for forbidden in _FORBIDDEN_BLUNDER_CAUSE_LABELS:
            assert forbidden not in detail
        assert len(window.board_widget.coaching_arrows) == 1
        assert window.board_widget.coaching_arrows[0].role is OverlayRole.DANGER
        assert window.board_widget.coaching_arrows[0].dashed is True
        assert len(blunder_signals) >= 1

        # 保留中は盤面クリック着手を拒否する (CN-PLAY-INV-001)
        qtbot.mouseClick(
            window.board_widget,
            Qt.MouseButton.LeftButton,
            pos=window.board_widget.square_center(Square(file=7, rank=7)),
        )
        assert window.board_widget.selected_square is None

        # 「↩ やり直す」で 1 手巻き戻し・バナーと赤矢印を消去
        qtbot.mouseClick(window.blunder_banner.undo_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: not window.blunder_banner.isVisible(), timeout=3000)
        assert len(service.get_snapshot().move_history) == 0
        assert len(window.board_widget.coaching_arrows) == 0
        qtbot.waitUntil(lambda: len(undone_signals) >= 1, timeout=2000)

        # 再度 9g9f → 「そのまま指す」確定 → BOT が 3c3d を応手 → チャンスバナー表示
        trigger_chance["enabled"] = True
        service.apply_move(Participant.HUMAN, "9g9f")
        qtbot.waitUntil(lambda: window.blunder_banner.isVisible(), timeout=3000)

        qtbot.mouseClick(window.blunder_banner.confirm_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: len(service.get_snapshot().move_history) == 2, timeout=3000)
        qtbot.waitUntil(
            lambda: (
                not window.blunder_banner.isVisible()
                and window.chance_banner.isVisible()
                and service.get_snapshot().current_participant is Participant.HUMAN
            ),
            timeout=3000,
        )
        assert "チャンス到来！" in window.chance_banner.title_label.text()
    finally:
        bridge.dispose()
        window.close()
        service.shutdown()


def test_coaching_frequency_switch_quick_chips_undo_proxy_and_audio_sync(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    """頻度非破壊切替＆永続化・クイック質問・1手おまかせ・待った・音声連動・再戦APIを検証."""
    store = CoachingSettingsStore(base_dir=tmp_path)
    analyzer = _ScriptedAnalyzer(_default_legal_handler)
    service = GameApplicationService(
        initial_game_mode=GameMode.COACHING,
        coaching_settings_store=store,
        engine_analyzer=analyzer,
    )
    mock_audio = MagicMock()
    mock_audio.settings = AudioSettings()
    mock_audio.is_voice_playing = False
    mock_audio.voice_started = MagicMock()
    mock_audio.voice_finished = MagicMock()

    mock_voice = MagicMock()
    mock_voice.has_pending_chunks = False
    mock_voice.speak.return_value = 1

    window = ShogiMainWindow(
        service,
        audio_manager=mock_audio,
        voice_controller=mock_voice,
        confirm_callback=lambda _p, _t, _m: True,
    )
    qtbot.addWidget(window)
    window.show()
    window.show_game_view()

    try:
        # 1. 「✨ 1手おまかせ」で人間手＋BOT応手が自動進行し SE が鳴り、1 行システムログが残る
        qtbot.mouseClick(window.coaching_action_bar.proxy_move_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(
            lambda: (
                len(service.get_snapshot().move_history) == 2
                and service.get_snapshot().current_participant is Participant.HUMAN
                and not window._coaching_controller.is_busy
            ),
            timeout=3000,
        )
        se_calls = [call.args[0] for call in mock_audio.play_se.call_args_list]
        assert SE_MOVE_NORMAL in se_calls
        qtbot.waitUntil(lambda: len(window.chat_panel.system_logs) == 1, timeout=2000)
        sys_proxy = window.chat_panel.system_logs[0]
        assert sys_proxy.system_kind == "proxy_move"
        assert sys_proxy.log_label.property("labelRole") == "chatSystemProxy"
        assert sys_proxy.prefix_line.text() == "───"
        assert (
            sys_proxy.icon_label.pixmap() is not None and not sys_proxy.icon_label.pixmap().isNull()
        )
        assert "1手おまかせ" in sys_proxy.log_label.text()

        # 2. クイック質問チップ: 「次に何を目指す？」でチャット送信、コーチ返答で TTS 読み上げ
        chip_next = window.chat_panel.quick_question_buttons[1]
        assert chip_next.text() == "次に何を目指す？"
        qtbot.mouseClick(chip_next, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: len(window.chat_panel.messages) == 2, timeout=2000)
        assert window.chat_panel.messages[1].text == "次に何を目指す？"

        service.send_chat(Participant.AGENT, "まずは飛車先の歩を伸ばす形を目指しましょう。")
        qtbot.waitUntil(lambda: len(window.chat_panel.messages) == 3, timeout=2000)
        assert mock_voice.speak.called

        # 「？ 相手の狙いは」ボタンと「相手の狙いは？」クイックチップで
        # チャットに「あなた」のメッセージとして表示されつつ INTENT_QUESTION を発行する
        assert window.coaching_action_bar.intent_button.isEnabled()
        qtbot.mouseClick(window.coaching_action_bar.intent_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: len(window.chat_panel.messages) == 4, timeout=2000)
        assert window.chat_panel.messages[3].sender is Participant.HUMAN
        assert window.chat_panel.messages[3].text == "相手の狙いは？"

        chip_intent = window.chat_panel.quick_question_buttons[0]
        assert chip_intent.text() == "相手の狙いは？"
        qtbot.mouseClick(chip_intent, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: len(window.chat_panel.messages) == 5, timeout=2000)
        assert window.chat_panel.messages[4].sender is Participant.HUMAN
        assert window.chat_panel.messages[4].text == "相手の狙いは？"

        # 3. サポート頻度切替（非破壊＋永続化＋チャットチップ＋ブリッジ同期: CN-COACH-006）
        freq_signals: list[object] = []
        coaching_signals: list[object] = []
        hint_signals: list[object] = []
        bridge = GameSignalBridge(service)
        bridge.support_frequency_changed.connect(freq_signals.append)
        bridge.coaching_updated.connect(coaching_signals.append)
        bridge.hint_updated.connect(hint_signals.append)
        try:
            snap_before = service.get_snapshot()
            qtbot.mouseClick(
                window.coaching_action_bar.frequency_selector.button_for(SupportFrequency.HIGH),
                Qt.MouseButton.LeftButton,
            )
            qtbot.waitUntil(lambda: len(freq_signals) >= 1, timeout=2000)
            assert freq_signals[-1] is SupportFrequency.HIGH
            assert _current_freq(window) is SupportFrequency.HIGH
            assert window.home_view.selected_support_frequency is SupportFrequency.HIGH
            assert window.chat_panel.coach_frequency_chip.text() == SupportFrequency.HIGH.summary_ja
            assert store.load().support_frequency is SupportFrequency.HIGH

            snap_after = service.get_snapshot()
            assert snap_after.sfen == snap_before.sfen
            assert snap_after.move_history == snap_before.move_history
            assert snap_after.chat_messages == snap_before.chat_messages

            # ヒント更新のブリッジシグナル配信確認
            service.set_hint_stage(HintStage.STRATEGY)
            qtbot.waitUntil(lambda: len(hint_signals) >= 1, timeout=2000)
            service.set_hint_stage(HintStage.OFF)

            # 4. 「↩ 待った」で直前の人間手番（0 手目）へ安全巻き戻し (CN-COACH-007)
            assert window.coaching_action_bar.undo_button.isEnabled()
            qtbot.mouseClick(window.coaching_action_bar.undo_button, Qt.MouseButton.LeftButton)
            qtbot.waitUntil(lambda: len(service.get_snapshot().move_history) == 0, timeout=2000)
            qtbot.waitUntil(lambda: len(coaching_signals) >= 1, timeout=2000)
            assert service.get_snapshot().current_participant is Participant.HUMAN
        finally:
            bridge.dispose()

        # 5. 後続 #152 向け再戦 API（ヒント控えめ＆次レベル BOT）の動作検証
        rematch_snap = window.start_coaching_rematch(
            support_frequency=SupportFrequency.LOW,
            strength_level=StrengthLevel.MATSU,
            human_turn=Turn.SENTE,
        )
        assert rematch_snap is not None
        assert rematch_snap.game_mode is GameMode.COACHING
        assert rematch_snap.support_frequency is SupportFrequency.LOW
        assert rematch_snap.strength_level is StrengthLevel.MATSU
        assert _current_freq(window) is SupportFrequency.LOW
        assert window.strength_level is StrengthLevel.MATSU
    finally:
        window.close()
        service.shutdown()


def test_coaching_worker_generation_guard_on_new_game_and_shutdown(qtbot: Any) -> None:
    """ワーカー実行中の新規対局切替および shutdown 後の遅延通知破棄を検証する (CN-COACH-INV-006)."""
    started = threading.Event()
    release = threading.Event()

    def blocking_handler(
        position: Position,
        strength_level: StrengthLevel,
        multi_pv: int,
    ) -> EngineAnalysisResult:
        started.set()
        release.wait(timeout=3.0)
        return _default_legal_handler(position, strength_level, multi_pv)

    analyzer = _ScriptedAnalyzer(blocking_handler)
    service = GameApplicationService(
        initial_game_mode=GameMode.COACHING,
        engine_analyzer=analyzer,
    )
    mock_audio = MagicMock()
    mock_audio.settings = AudioSettings()
    mock_audio.is_voice_playing = False
    mock_audio.voice_started = MagicMock()
    mock_audio.voice_finished = MagicMock()
    mock_voice = MagicMock()
    mock_voice.has_pending_chunks = False

    window = ShogiMainWindow(
        service,
        audio_manager=mock_audio,
        voice_controller=mock_voice,
        confirm_callback=lambda _p, _t, _m: True,
    )
    qtbot.addWidget(window)
    window.show()
    window.show_game_view()

    try:
        # 1. 1手おまかせのワーカー稼働中に新規対局へ切り替えると即座にロック解除される
        qtbot.mouseClick(window.coaching_action_bar.proxy_move_button, Qt.MouseButton.LeftButton)
        assert started.wait(timeout=2.0)
        assert window._coaching_controller.is_busy is True

        new_snap = window.start_coaching_rematch(
            support_frequency=SupportFrequency.NORMAL,
            strength_level=StrengthLevel.TAKE,
            human_turn=Turn.SENTE,
        )
        assert new_snap is not None
        assert window._coaching_controller.is_busy is False
        assert window.coaching_action_bar.hint_button.isEnabled()

        # 旧ワーカーを解放しても古いエラー SE や旧世代エラーメッセージは適用されない
        mock_audio.play_se.reset_mock()
        release.set()
        qtbot.wait(100)
        QApplication.processEvents()
        se_calls = [call.args[0] for call in mock_audio.play_se.call_args_list]
        assert SE_INVALID not in se_calls
        assert "中止" not in window.statusBar().currentMessage()

        # 2. ワーカー稼働中に closeEvent -> shutdown() された後の遅延完了も安全に破棄される
        started.clear()
        release.clear()
        qtbot.mouseClick(window.coaching_action_bar.hint_button, Qt.MouseButton.LeftButton)
        assert started.wait(timeout=2.0)
        mock_audio.play_se.reset_mock()
        window.close()
        release.set()
        qtbot.wait(100)
        QApplication.processEvents()
        se_after_close = [call.args[0] for call in mock_audio.play_se.call_args_list]
        assert SE_INVALID not in se_after_close
    finally:
        release.set()
        window.close()
        service.shutdown()


def test_chance_banner_dismiss_stays_hidden_across_same_turn_updates(qtbot: Any) -> None:
    """「✨ チャンス到来！」バナーを × で閉じた後、同一手番内の更新で再表示されないことを検証."""

    def handler(
        position: Position,
        strength_level: StrengthLevel,
        multi_pv: int,
    ) -> EngineAnalysisResult:
        del multi_pv
        if position.turn is Turn.SENTE and position.move_number == 0:
            return EngineAnalysisResult(
                available=True,
                strength_level=strength_level,
                best_move="7g7f",
                candidates=(_make_candidate(rank=1, move_usi="7g7f", score_cp=0),),
            )
        if position.turn is Turn.GOTE and position.move_number == 1:
            return EngineAnalysisResult(
                available=True,
                strength_level=strength_level,
                best_move="3c3d",
                candidates=(_make_candidate(rank=1, move_usi="3c3d", score_cp=0),),
            )
        if position.turn is Turn.SENTE and position.move_number == 2:
            return EngineAnalysisResult(
                available=True,
                strength_level=strength_level,
                best_move="2g2f",
                candidates=(_make_candidate(rank=1, move_usi="2g2f", score_cp=550),),
            )
        return _default_legal_handler(position, strength_level, 1)

    service = GameApplicationService(
        initial_game_mode=GameMode.COACHING,
        initial_support_frequency=SupportFrequency.NORMAL,
        engine_analyzer=_ScriptedAnalyzer(handler),
    )
    window = ShogiMainWindow(service, confirm_callback=lambda _p, _t, _m: True)
    qtbot.addWidget(window)
    window.show()
    window.show_game_view()

    try:
        service.apply_move(Participant.HUMAN, "7g7f")
        qtbot.waitUntil(
            lambda: (
                len(service.get_snapshot().move_history) == 2
                and window.chance_banner.isVisible()
                and service.get_snapshot().current_participant is Participant.HUMAN
            ),
            timeout=3000,
        )

        # 「×」ボタンで閉じる
        qtbot.mouseClick(window.chance_banner.dismiss_button, Qt.MouseButton.LeftButton)
        assert not window.chance_banner.isVisible()

        # 同一手番内でチャット送信・サポート頻度切替・段階ヒント更新を行っても再表示されない
        service.send_chat(Participant.HUMAN, "攻め筋を考え中です。")
        qtbot.waitUntil(lambda: len(window.chat_panel.messages) == 1, timeout=2000)
        assert not window.chance_banner.isVisible()

        service.set_support_frequency(SupportFrequency.HIGH)
        QApplication.processEvents()
        assert not window.chance_banner.isVisible()

        service.set_hint_stage(HintStage.STRATEGY)
        QApplication.processEvents()
        assert not window.chance_banner.isVisible()

        # 新規対局で同じ好機が再発生した際は再度表示される（閉じ済みキャッシュがリセットされる）
        window.start_coaching_rematch(
            support_frequency=SupportFrequency.NORMAL,
            strength_level=StrengthLevel.TAKE,
            human_turn=Turn.SENTE,
        )
        service.apply_move(Participant.HUMAN, "7g7f")
        qtbot.waitUntil(
            lambda: (
                len(service.get_snapshot().move_history) == 2 and window.chance_banner.isVisible()
            ),
            timeout=3000,
        )
    finally:
        window.close()
        service.shutdown()


def test_preview_position_syncs_captured_pieces_and_restores_on_exit(qtbot: Any) -> None:
    """プレビュー中に上下持ち駒がプレビュー局面へ同期され、解除で復元されることを検証."""
    service = GameApplicationService(initial_game_mode=GameMode.NORMAL)
    # 角交換（▲7六歩 △3四歩 ▲2二角成 △同銀）で双方に角の持ち駒を作る
    service.apply_move(Participant.HUMAN, "7g7f")
    service.apply_move(Participant.AGENT, "3c3d")
    service.apply_move(Participant.HUMAN, "8h2b+")
    service.apply_move(Participant.AGENT, "3a2b")

    window = ShogiMainWindow(service, confirm_callback=lambda _p, _t, _m: True)
    qtbot.addWidget(window)
    window.show()
    window.show_game_view()

    try:
        assert window.human_captured_widget.button_for(PieceType.BISHOP).count == 1
        assert window.agent_captured_widget.button_for(PieceType.BISHOP).count == 1
        assert window.human_captured_widget.button_for(PieceType.BISHOP).isEnabled()

        # 持ち駒が空の初期局面をプレビュー表示 → 上下駒台ともに 0 枚かつ操作不可になる
        preview_pos = create_initial_position()
        window.set_board_preview_position(preview_pos)
        assert window.board_widget.is_preview_mode
        assert window.human_captured_widget.button_for(PieceType.BISHOP).count == 0
        assert window.agent_captured_widget.button_for(PieceType.BISHOP).count == 0
        assert not window.human_captured_widget.button_for(PieceType.BISHOP).isEnabled()

        # プレビュー中のチャット追加（_apply_snapshot 再実行）でもプレビュー持ち駒が維持される
        service.send_chat(Participant.HUMAN, "初手前の局面を確認中です。")
        qtbot.waitUntil(lambda: len(window.chat_panel.messages) == 1, timeout=2000)
        assert window.human_captured_widget.button_for(PieceType.BISHOP).count == 0
        assert window.agent_captured_widget.button_for(PieceType.BISHOP).count == 0

        # プレビュー解除で現在局面の持ち駒（双方 角×1）と操作可否が復元される
        window.set_board_preview_position(None)
        assert not window.board_widget.is_preview_mode
        assert window.human_captured_widget.button_for(PieceType.BISHOP).count == 1
        assert window.agent_captured_widget.button_for(PieceType.BISHOP).count == 1
        assert window.human_captured_widget.button_for(PieceType.BISHOP).isEnabled()
    finally:
        window.close()
        service.shutdown()


def test_main_entrypoint_wires_coaching_settings_store_for_persistence(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """`shogi_mcp.main.main()` が `CoachingSettingsStore` をサービスへ結線し復元・保存できること."""
    import shogi_mcp.main as app_main
    from shogi_mcp.application import (
        AudioSettingsStore,
        EngineSettingsStore,
        PersonaSettingsStore,
    )

    coaching_store = CoachingSettingsStore(base_dir=tmp_path)
    coaching_store.save(CoachingSettings(support_frequency=SupportFrequency.HIGH))

    captured: dict[str, Any] = {}

    class _DummyServer:
        host = "127.0.0.1"
        port = 8765
        endpoint_url = "http://127.0.0.1:8765/mcp"

        def __init__(self, service: GameApplicationService, **_kwargs: Any) -> None:
            captured["service"] = service

        def start(self) -> None:
            return None

        def stop(self) -> None:
            return None

        def get_connection_state(self) -> Any:
            return MagicMock(
                running=False,
                agent_connected=False,
                connected_client_name=None,
                active_session_count=0,
                last_activity_at=None,
            )

    class _DummyWindow:
        def __init__(self, service: GameApplicationService, **_kwargs: Any) -> None:
            captured["window_service"] = service

        def show(self) -> None:
            return None

    def _fake_exec() -> int:
        # 起動直後にサポート頻度が復元されており、変更するとローカルへ永続化されること
        svc: GameApplicationService = captured["service"]
        assert svc.get_support_frequency() is SupportFrequency.HIGH
        svc.set_support_frequency(SupportFrequency.LOW)
        return 0

    monkeypatch.setattr(app_main, "PersonaSettingsStore", lambda: PersonaSettingsStore(tmp_path))
    monkeypatch.setattr(app_main, "EngineSettingsStore", lambda: EngineSettingsStore(tmp_path))
    monkeypatch.setattr(app_main, "AudioSettingsStore", lambda: AudioSettingsStore(tmp_path))
    monkeypatch.setattr(app_main, "CoachingSettingsStore", lambda: coaching_store)
    monkeypatch.setattr(app_main, "EmbeddedMcpServer", _DummyServer)
    monkeypatch.setattr(app_main, "ShogiMainWindow", _DummyWindow)
    monkeypatch.setattr(app_main, "AudioManager", lambda **_kw: MagicMock())
    monkeypatch.setattr(qapp, "exec", _fake_exec)

    exit_code = app_main.main(["--port", "0"])
    assert exit_code == 0
    assert coaching_store.load().support_frequency is SupportFrequency.LOW


def test_chat_system_log_row_renders_undo_and_blunder_undo_in_style_c(qtbot: Any) -> None:
    """案C: 通常待った・ちょっと待ったやり直しが背景なし 1 行ログでチャット表示されること."""

    def blunder_handler(pos: Position, lvl: StrengthLevel, mpv: int) -> EngineAnalysisResult:
        del mpv
        if pos.move_number == 0:
            return EngineAnalysisResult(
                available=True,
                strength_level=lvl,
                best_move="7g7f",
                candidates=(_make_candidate(rank=1, move_usi="7g7f", score_cp=100),),
            )
        if pos.move_number == 1 and pos.board.get(Square(file=9, rank=6)) is not None:
            return EngineAnalysisResult(
                available=True,
                strength_level=lvl,
                best_move="3c3d",
                candidates=(_make_candidate(rank=1, move_usi="3c3d", score_cp=650),),
            )
        return _default_legal_handler(pos, lvl, 1)

    service = GameApplicationService(
        initial_human_turn=Turn.SENTE,
        initial_game_mode=GameMode.COACHING,
        engine_analyzer=_ScriptedAnalyzer(blunder_handler),
        bot_min_move_delay_sec=0.0,
    )
    window = ShogiMainWindow(service, confirm_callback=lambda _p, _t, _m: True)
    qtbot.addWidget(window)
    window.show()
    window.show_game_view()

    try:
        # 1. ちょっと待ったやり直し → 吹き出しではなく system_logs へ 1 行ログ表示
        service.apply_move(Participant.HUMAN, "9g9f")
        qtbot.waitUntil(lambda: window.blunder_banner.isVisible(), timeout=3000)
        qtbot.mouseClick(window.blunder_banner.undo_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: len(window.chat_panel.system_logs) == 1, timeout=2000)
        assert len(window.chat_panel.bubbles) == 0
        sys_blunder = window.chat_panel.system_logs[0]
        assert sys_blunder.system_kind == "blunder_undo"
        assert sys_blunder.log_label.property("labelRole") == "chatSystemBlunder"
        assert sys_blunder.prefix_line.text() == "───"
        assert (
            sys_blunder.icon_label.pixmap() is not None
            and not sys_blunder.icon_label.pixmap().isNull()
        )
        assert "ちょっと待った" in sys_blunder.log_label.text()

        # 2. 通常待った → system_logs へ 2 件目（通常待ったスタイル）
        service.apply_move(Participant.HUMAN, "7g7f")
        qtbot.waitUntil(
            lambda: (
                len(service.get_snapshot().move_history) == 2
                and service.get_snapshot().current_participant is Participant.HUMAN
                and window.coaching_action_bar.undo_button.isEnabled()
            ),
            timeout=3000,
        )
        qtbot.mouseClick(window.coaching_action_bar.undo_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: len(window.chat_panel.system_logs) == 2, timeout=2000)
        sys_undo = window.chat_panel.system_logs[1]
        assert sys_undo.system_kind == "undo"
        assert sys_undo.log_label.property("labelRole") == "chatSystemUndo"
        assert sys_undo.prefix_line.text() == "───"
        assert (
            sys_undo.icon_label.pixmap() is not None and not sys_undo.icon_label.pixmap().isNull()
        )
        assert "待った" in sys_undo.log_label.text()

        # 3. 文字サイズ変更にもシステムログが追従すること
        window.chat_panel.set_font_size(ChatFontSize.LARGE)
        assert sys_undo.log_label.font().pixelSize() == ChatFontSize.LARGE.meta_px
    finally:
        window.close()
        service.shutdown()


def test_opponent_move_trail_highlights_full_path_for_both_bot_and_normal_mode(
    qtbot: Any,
) -> None:
    """案1: 相手手の全経路薄赤軌跡がコーチング BOT と通常対局の相手双方で描画されること."""
    # 1. compute_move_trail_squares の単体検証（斜め・直線・桂馬・打ち駒）
    diag_trail = compute_move_trail_squares(Move.from_usi("2b8h+"))
    assert diag_trail == (
        Square(2, 2),
        Square(3, 3),
        Square(4, 4),
        Square(5, 5),
        Square(6, 6),
        Square(7, 7),
        Square(8, 8),
    )
    straight_trail = compute_move_trail_squares(Move.from_usi("2h2d"))
    assert straight_trail == (
        Square(2, 8),
        Square(2, 7),
        Square(2, 6),
        Square(2, 5),
        Square(2, 4),
    )
    knight_trail = compute_move_trail_squares(Move.from_usi("8i7g"))
    assert knight_trail == (Square(8, 9), Square(7, 7))
    drop_trail = compute_move_trail_squares(Move.from_usi("P*5e"))
    assert drop_trail == (Square(5, 5),)

    # 2. 通常対局の相手（AGENT）の角長距離移動 2b8h+ で全経路軌跡が有効になること
    normal_svc = GameApplicationService(
        initial_human_turn=Turn.SENTE,
        initial_game_mode=GameMode.NORMAL,
    )
    board = ShogiBoardWidget()
    qtbot.addWidget(board)
    board.resize(460, 460)
    board.show()
    try:
        # 先手 7g7f（人間手）→ 相手軌跡は空
        normal_svc.apply_move(Participant.HUMAN, "7g7f")
        board.update_snapshot(normal_svc.get_snapshot())
        assert board.opponent_trail_squares() == ()

        # 後手 3c3d（相手手）→ 2 マス軌跡
        normal_svc.apply_move(Participant.AGENT, "3c3d")
        board.update_snapshot(normal_svc.get_snapshot())
        assert board.opponent_trail_squares() == (Square(3, 3), Square(3, 4))
        assert not board.grab().isNull()

        # 先手 2g2f → 後手 2b8h+（角の 7 マス全経路赤軌跡）
        normal_svc.apply_move(Participant.HUMAN, "2g2f")
        board.update_snapshot(normal_svc.get_snapshot())
        assert board.opponent_trail_squares() == ()

        normal_svc.apply_move(Participant.AGENT, "2b8h+")
        board.update_snapshot(normal_svc.get_snapshot())
        assert board.opponent_trail_squares() == diag_trail
        assert not board.grab().isNull()

        # プレビューモード中は終局／現在局面の相手軌跡を被せないこと
        board.set_preview_position(create_initial_position())
        assert board.opponent_trail_squares() == ()
        board.set_preview_position(None)
        assert board.opponent_trail_squares() == diag_trail
    finally:
        normal_svc.shutdown()

    # 3. コーチングモードの BOT 着手でも全経路軌跡が有効になること
    coach_svc = GameApplicationService(
        initial_human_turn=Turn.GOTE,
        initial_game_mode=GameMode.COACHING,
        engine_analyzer=_ScriptedAnalyzer(
            lambda pos, lvl, _mpv: EngineAnalysisResult(
                available=True,
                strength_level=lvl,
                best_move="7g7f",
                candidates=(_make_candidate(rank=1, move_usi="7g7f", score_cp=0),),
            )
        ),
        bot_min_move_delay_sec=0.0,
    )
    try:
        assert coach_svc.wait_for_coaching_idle(timeout=3.0)
        board.update_snapshot(coach_svc.get_snapshot())
        assert board.is_flipped
        assert board.opponent_trail_squares() == (Square(7, 7), Square(7, 6))
        assert not board.grab().isNull()
    finally:
        coach_svc.shutdown()


def test_main_window_restores_and_persists_last_human_turn(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    """起動時に前回 `last_human_turn` をホームへ復元し、対局開始確定時に永続化すること."""
    store = CoachingSettingsStore(base_dir=tmp_path)
    store.save(
        CoachingSettings(
            support_frequency=SupportFrequency.NORMAL,
            last_game_mode=GameMode.NORMAL,
            bot_strength_level=StrengthLevel.TAKE,
            last_human_turn=Turn.GOTE,
        )
    )
    service = GameApplicationService(
        coaching_settings_store=store,
        auto_start_bot=False,
    )
    mock_audio = MagicMock()
    mock_audio.settings = AudioSettings()
    mock_audio.is_voice_playing = False
    mock_audio.voice_started = MagicMock()
    mock_audio.voice_finished = MagicMock()
    window = ShogiMainWindow(
        service,
        audio_manager=mock_audio,
        new_game_chooser=lambda _parent, _default: Turn.SENTE,
        confirm_callback=lambda _parent, _title, _msg: True,
    )
    qtbot.addWidget(window)
    window.show()
    try:
        assert window.home_view.selected_turn is Turn.GOTE
        qtbot.mouseClick(window.home_view.normal_mode_card, Qt.MouseButton.LeftButton)
        qtbot.mouseClick(window.home_view.next_to_confirm_button, Qt.MouseButton.LeftButton)
        assert window.home_view.gote_card.property("selected") == "true"

        # ホーム画面で先手に切り替えて開始 -> 永続化されること
        qtbot.mouseClick(window.home_view.sente_card, Qt.MouseButton.LeftButton)
        qtbot.mouseClick(window.home_view.start_game_button, Qt.MouseButton.LeftButton)
        assert store.resolve_last_human_turn() is Turn.SENTE
        assert service.get_coaching_settings().last_human_turn is Turn.SENTE

        # 再度後手にして開始 -> 永続化されること
        qtbot.mouseClick(window.back_to_home_button, Qt.MouseButton.LeftButton)
        qtbot.mouseClick(window.home_view.normal_mode_card, Qt.MouseButton.LeftButton)
        qtbot.mouseClick(window.home_view.next_to_confirm_button, Qt.MouseButton.LeftButton)
        qtbot.mouseClick(window.home_view.gote_card, Qt.MouseButton.LeftButton)
        qtbot.mouseClick(window.home_view.start_game_button, Qt.MouseButton.LeftButton)
        assert store.resolve_last_human_turn() is Turn.GOTE
        assert window.home_view.selected_turn.value == Turn.GOTE.value

        # 対局画面の新規対局（chooser が先手を返す） -> 永続化とホーム手番同期
        window._on_new_game_clicked()
        assert store.resolve_last_human_turn() is Turn.SENTE
        assert window.home_view.selected_turn.value == Turn.SENTE.value

        # コーチング再戦（後手指定） -> 永続化とホーム手番同期
        rematch_snapshot = window.start_coaching_rematch(human_turn=Turn.GOTE)
        assert rematch_snapshot is not None
        assert store.resolve_last_human_turn() is Turn.GOTE
        assert service.get_coaching_settings().last_human_turn is Turn.GOTE
        assert window.home_view.selected_turn.value == Turn.GOTE.value
    finally:
        window.close()
        service.shutdown()


def test_home_start_summary_and_quick_start_chip_helpers() -> None:
    """通常対局・コーチングモードの最終サマリー文言と即開始チップ文言を検証する."""
    alice = get_preset_persona(PERSONA_ID_ALICE)
    sebastian = get_preset_persona(PERSONA_ID_SEBASTIAN)
    kanade = get_preset_persona(PERSONA_ID_KANADE)
    default_persona = get_preset_persona(PERSONA_ID_DEFAULT)
    custom = build_custom_persona(
        CustomPersonaConfig(
            display_name="蒼井\nれん",
            profile_text="静かな棋士",
        )
    )
    unregistered_preset = AgentPersona(
        persona_id="future_preset",
        display_name="凛・東雲",
        subtitle="",
        profile_text="",
        instruction_prompt="",
        is_custom=False,
    )
    custom_with_dot = build_custom_persona(
        CustomPersonaConfig(
            display_name="蒼井・れん",
            profile_text="中黒を含むカスタム名",
        )
    )
    blank_custom = AgentPersona(
        persona_id="custom_blank",
        display_name="   \n\t  ",
        subtitle="",
        profile_text="",
        instruction_prompt="",
        is_custom=True,
    )
    blank_preset = AgentPersona(
        persona_id="preset_blank",
        display_name="   ",
        subtitle="",
        profile_text="",
        instruction_prompt="",
        is_custom=False,
    )

    assert format_home_persona_short_name(alice) == "アリス"
    assert format_home_persona_short_name(sebastian) == "セバスチャン"
    assert format_home_persona_short_name(kanade) == "かなで"
    assert format_home_persona_short_name(default_persona) == "標準 AI"
    assert format_home_persona_short_name(custom) == "蒼井 れん"
    assert format_home_persona_short_name("アリス・白鷺") == "アリス"
    assert format_home_persona_short_name(unregistered_preset) == "凛"
    assert format_home_persona_short_name(custom_with_dot) == "蒼井・れん"
    assert format_home_persona_short_name("あいうえおかきくけこさしす") == "あいうえおかきくけこさ…"
    assert format_home_persona_short_name("あいうえおかきくけこさし") == "あいうえおかきくけこさし"
    assert format_home_persona_short_name(blank_custom) == "カスタム"
    assert format_home_persona_short_name(blank_preset) == "標準 AI"
    assert format_home_persona_short_name("   ") == "標準 AI"

    normal_cfg = HomeStartConfig(
        human_turn=Turn.SENTE,
        game_mode=GameMode.NORMAL,
        support_frequency=SupportFrequency.HIGH,
        strength_level=StrengthLevel.TAKE,
    )
    normal_summary = format_home_start_summary(normal_cfg, alice)
    assert normal_summary == "あなた vs アリス（竹） / ☗ あなた先手"
    assert "サポート" not in normal_summary
    assert format_quick_start_chip_text(normal_cfg, alice) == (
        "同じ設定ですぐ開始: あなた vs アリス（竹） / ☗ あなた先手"
    )

    coaching_cfg = HomeStartConfig(
        human_turn=Turn.SENTE,
        game_mode=GameMode.COACHING,
        support_frequency=SupportFrequency.NORMAL,
        strength_level=StrengthLevel.TAKE,
    )
    coaching_summary = format_home_start_summary(coaching_cfg, alice)
    assert coaching_summary == "あなた ＋ アリス vs 竹 BOT / ☗ あなた先手・サポート: 標準"
    assert format_quick_start_chip_text(coaching_cfg, alice) == (
        "同じ設定ですぐ開始: あなた ＋ アリス vs 竹 BOT / ☗ あなた先手・サポート: 標準"
    )

    gote_coaching_cfg = HomeStartConfig(
        human_turn=Turn.GOTE,
        game_mode=GameMode.COACHING,
        support_frequency=SupportFrequency.LOW,
        strength_level=StrengthLevel.MATSU,
    )
    gote_summary = format_home_start_summary(gote_coaching_cfg, custom)
    assert gote_summary == "あなた ＋ 蒼井 れん vs 松 BOT / ☖ あなた後手・サポート: 控えめ"

    for text in (normal_summary, coaching_summary, gote_summary):
        for forbidden in ("プリセット", "おすすめ", "推奨", "初心者向け", "ロールプレイ"):
            assert forbidden not in text
        assert custom.instruction_prompt not in text


def test_home_wizard_quick_start_persona_consistency_cancel_and_stepper_reset(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    """即開始チップのキャラ単一情報源・破棄キャンセル保護・ステッパー制御・復帰重複解消を検証."""
    from shogi_mcp.gui import ShogiMainWindow

    store = CoachingSettingsStore(base_dir=tmp_path / "wizard_cfg")
    store.save(
        CoachingSettings(
            support_frequency=SupportFrequency.LOW,
            last_game_mode=GameMode.COACHING,
            bot_strength_level=StrengthLevel.MATSU,
            last_human_turn=Turn.GOTE,
        )
    )
    service = GameApplicationService(
        initial_persona=get_preset_persona(PERSONA_ID_ALICE),
        coaching_settings_store=store,
    )
    confirm_answers: list[bool] = []
    window = ShogiMainWindow(
        service,
        confirm_callback=lambda _p, _t, _m: confirm_answers.pop(0),
    )
    qtbot.addWidget(window)
    window.show()
    try:
        hv = window.home_view
        # 起動直後はモードカードと即開始チップのモード参照元が一致
        assert hv.last_start_config.game_mode is hv.selected_game_mode
        assert hv.current_step == 0
        assert hv.step_mode_button.isEnabled()
        assert not hv.step_persona_button.isEnabled()
        assert not hv.step_confirm_button.isEnabled()
        assert "アリス" in hv.quick_start_summary_label.text()

        # Step 1 -> 2 -> 3 到達・戻り・再前進・reset_progress による未到達化
        qtbot.mouseClick(hv.normal_mode_card, Qt.MouseButton.LeftButton)
        assert hv.current_step == 1
        assert hv.step_persona_button.isEnabled()
        assert not hv.step_confirm_button.isEnabled()
        qtbot.mouseClick(hv.next_to_confirm_button, Qt.MouseButton.LeftButton)
        assert hv.current_step == 2
        assert hv.step_confirm_button.isEnabled()
        qtbot.mouseClick(hv.step_mode_button, Qt.MouseButton.LeftButton)
        assert hv.current_step == 0
        assert hv.step_confirm_button.isEnabled()
        hv.go_to_step(0, reset_progress=True)
        assert not hv.step_persona_button.isEnabled()
        assert not hv.step_confirm_button.isEnabled()

        # 1 局目開始（アリス・通常対局・先手）
        hv.set_selected_turn(Turn.SENTE)
        hv.go_to_step(2)
        qtbot.mouseClick(hv.start_game_button, Qt.MouseButton.LeftButton)
        assert window.is_game_view_active
        service.apply_move(Participant.HUMAN, "7g7f")
        in_progress_sfen = service.get_snapshot().sfen
        qtbot.waitUntil(lambda: "1手目" in window.move_info_label.text(), timeout=3000)

        # ホーム復帰時は Step 1 へ戻り、復帰ストリップ見出しとボタンで summary が重複しない
        qtbot.mouseClick(window.back_to_home_button, Qt.MouseButton.LeftButton)
        assert hv.current_step == 0
        assert hv.active_game_strip.isVisible()
        assert "1手目" in hv.resume_game_button.text()
        assert "1手目" not in hv.active_game_strip_label.text()
        assert "アリス" in hv.quick_start_summary_label.text()

        # Step 2 でセバスチャンへ変更して Step 1 へ戻ると即開始チップも即座に一致
        qtbot.mouseClick(hv.normal_mode_card, Qt.MouseButton.LeftButton)
        qtbot.mouseClick(
            hv.persona_selector.persona_buttons[PERSONA_ID_SEBASTIAN],
            Qt.MouseButton.LeftButton,
        )
        qtbot.mouseClick(hv.step_mode_button, Qt.MouseButton.LeftButton)
        assert "セバスチャン" in hv.quick_start_summary_label.text()
        assert "セバスチャン" in hv.quick_start_chip_text
        assert "アリス" not in hv.quick_start_summary_label.text()

        # 進行中対局がある状態で即開始→キャンセル時は完全非破壊
        before_chip = hv.quick_start_chip_text
        confirm_answers.append(False)
        qtbot.mouseClick(hv.quick_start_button, Qt.MouseButton.LeftButton)
        assert window.is_home_view_active
        assert service.get_snapshot().sfen == in_progress_sfen
        assert hv.quick_start_chip_text == before_chip

        # 承認して即開始するとチップ表示と同じセバスチャンで対局開始される
        confirm_answers.append(True)
        qtbot.mouseClick(hv.quick_start_button, Qt.MouseButton.LeftButton)
        assert window.is_game_view_active
        started = service.get_snapshot()
        assert started.agent_persona.persona_id == PERSONA_ID_SEBASTIAN
        assert started.game_mode is hv.last_start_config.game_mode
        assert started.human_turn is hv.last_start_config.human_turn
        assert started.strength_level is hv.last_start_config.strength_level
        assert started.support_frequency is hv.last_start_config.support_frequency
    finally:
        window.close()
