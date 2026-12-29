"""ホーム画面 3 ステップ・ウィザード（案B）網羅 UI テスト (Issue #181).

対象原典: CN-PLAY-005, CN-PLAY-007, CN-PLAY-008, CN-COACH-001, CN-COACH-002, CN-APP-INV-003.
既存 `test_coaching_ui.py` の単体テストと重複を最小化しつつ、
ウィザード実遷移・見切れ／スクロール不要・MCP 3 状態・復帰導線・情報非露出を網羅する。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget

from shogi_mcp.application import (
    ALL_PERSONA_IDS,
    PERSONA_ID_ALICE,
    PERSONA_ID_CUSTOM,
    PERSONA_ID_KANADE,
    CoachingSettings,
    CoachingSettingsStore,
    CustomPersonaConfig,
    GameApplicationService,
    PersonaSettings,
    StrengthLevel,
    SupportFrequency,
    build_custom_persona,
    get_preset_persona,
)
from shogi_mcp.domain import GameMode, Participant, Turn
from shogi_mcp.gui import (
    HomeView,
    McpConnectionInfo,
    ShogiMainWindow,
    build_app_stylesheet,
)
from shogi_mcp.gui.home_view import (
    WIZARD_STEP_CONFIRM,
    WIZARD_STEP_MODE,
    WIZARD_STEP_PERSONA,
)

_FORBIDDEN_BIAS_WORDS = ("既存", "おすすめ", "推奨", "NEW", "初心者向け")
_FORBIDDEN_HIDDEN_WORDS = ("プリセット", "ロールプレイ", "プロンプト")


def _collect_visible_ui_strings(root: QWidget) -> list[str]:
    """ウィジェット配下のラベル・ボタン文字列・ToolTip・AccessibleName を収集する."""
    texts: list[str] = []
    for widget in [root, *root.findChildren(QWidget)]:
        if isinstance(widget, (QLabel, QPushButton)):
            t = widget.text().strip()
            if t:
                texts.append(t)
        tip = widget.toolTip().strip()
        if tip:
            texts.append(tip)
        acc = widget.accessibleName().strip()
        if acc:
            texts.append(acc)
    return texts


def _advance_to_step3_and_start(
    qtbot: Any,
    home: HomeView,
    *,
    mode: GameMode,
    turn: Turn = Turn.SENTE,
    strength: StrengthLevel | None = None,
    support_frequency: SupportFrequency | None = None,
) -> None:
    """Step 1 から可視操作のみを辿って Step 3 の対局開始ボタンを押す."""
    assert home.current_step == WIZARD_STEP_MODE
    card = home.coaching_mode_card if mode is GameMode.COACHING else home.normal_mode_card
    assert card.isVisible()
    qtbot.mouseClick(card, Qt.MouseButton.LeftButton)

    assert home.current_step == WIZARD_STEP_PERSONA
    assert home.next_to_confirm_button.isVisible()
    qtbot.mouseClick(home.next_to_confirm_button, Qt.MouseButton.LeftButton)

    assert home.current_step == WIZARD_STEP_CONFIRM
    turn_btn = home.gote_card if turn is Turn.GOTE else home.sente_card
    assert turn_btn.isVisible()
    qtbot.mouseClick(turn_btn, Qt.MouseButton.LeftButton)
    if strength is not None:
        strength_btn = home.strength_selector.button_for(strength)
        assert strength_btn.isVisible()
        qtbot.mouseClick(strength_btn, Qt.MouseButton.LeftButton)
    if mode is GameMode.COACHING and support_frequency is not None:
        freq_btn = home.support_frequency_selector.button_for(support_frequency)
        assert freq_btn.isVisible()
        qtbot.mouseClick(freq_btn, Qt.MouseButton.LeftButton)

    assert home.start_game_button.isVisible()
    qtbot.mouseClick(home.start_game_button, Qt.MouseButton.LeftButton)


def test_wizard_full_flow_normal_and_coaching_with_stepper_state(qtbot: Any) -> None:
    """通常／コーチング双方の Step 1→2→3→開始、戻り・再前進・未到達 disabled を検証."""
    service = GameApplicationService(
        initial_persona=get_preset_persona(PERSONA_ID_ALICE),
        auto_start_bot=False,
    )
    window = ShogiMainWindow(service, confirm_callback=lambda _p, _t, _m: True)
    qtbot.addWidget(window)
    window.show()
    try:
        hv = window.home_view
        step_events: list[int] = []
        hv.step_changed.connect(step_events.append)

        # 初期状態: Step 1 のみ到達可能・ステッパー状態とコネクタ状態を検証
        assert hv.current_step == WIZARD_STEP_MODE
        assert hv.step_mode_button.property("stepState") == "active"
        assert hv.step_persona_button.property("stepState") == "pending"
        assert hv.step_confirm_button.property("stepState") == "pending"
        assert not hv.step_persona_button.isEnabled()
        assert not hv.step_confirm_button.isEnabled()
        assert all(c.property("done") == "false" for c in hv.step_connectors)

        # 通常対局: Step 1 → Step 2 → 戻る → Step 2 → Step 3 → 戻る → Step 3 → 開始
        qtbot.mouseClick(hv.normal_mode_card, Qt.MouseButton.LeftButton)
        assert hv.current_step == WIZARD_STEP_PERSONA
        assert hv.step_mode_button.property("stepState") == "done"
        assert hv.step_persona_button.property("stepState") == "active"
        assert hv.step_connectors[0].property("done") == "true"
        assert hv.step_connectors[1].property("done") == "false"
        assert hv.step_persona_button.text() == "② 相手選択"
        assert "対局相手" in hv.persona_heading.text()

        # フッター「← モードに戻る」で Step 1 へ戻っても Step 2 ボタンは到達済みで有効
        assert hv.back_to_mode_button.isVisible()
        qtbot.mouseClick(hv.back_to_mode_button, Qt.MouseButton.LeftButton)
        assert hv.current_step == WIZARD_STEP_MODE
        assert hv.step_persona_button.isEnabled()
        assert not hv.step_confirm_button.isEnabled()

        # ステッパーから Step 2 へ再前進し、キャラ変更（かなで）して Step 3 へ進む
        qtbot.mouseClick(hv.step_persona_button, Qt.MouseButton.LeftButton)
        assert hv.current_step == WIZARD_STEP_PERSONA
        qtbot.mouseClick(
            hv.persona_selector.persona_buttons[PERSONA_ID_KANADE],
            Qt.MouseButton.LeftButton,
        )
        qtbot.mouseClick(hv.next_to_confirm_button, Qt.MouseButton.LeftButton)
        assert hv.current_step == WIZARD_STEP_CONFIRM
        assert hv.step_mode_button.property("stepState") == "done"
        assert hv.step_persona_button.property("stepState") == "done"
        assert hv.step_confirm_button.property("stepState") == "active"
        assert all(c.property("done") == "true" for c in hv.step_connectors)
        assert not hv.support_frequency_section.isVisible()
        assert hv.start_game_button.text() == "対局を開始する"
        assert "かなで" in hv.summary_detail_label.text()

        # Step 3「← 戻る」で Step 2 へ戻っても選択（かなで）と Step 3 到達状態が維持される
        assert hv.back_to_persona_button.isVisible()
        qtbot.mouseClick(hv.back_to_persona_button, Qt.MouseButton.LeftButton)
        assert hv.current_step == WIZARD_STEP_PERSONA
        assert hv.persona_settings.selected_persona_id == PERSONA_ID_KANADE
        assert hv.step_confirm_button.isEnabled()

        # ステッパーで Step 3 へ戻り通常対局を開始
        qtbot.mouseClick(hv.step_confirm_button, Qt.MouseButton.LeftButton)
        qtbot.mouseClick(
            hv.strength_selector.button_for(StrengthLevel.MATSU), Qt.MouseButton.LeftButton
        )
        qtbot.mouseClick(hv.gote_card, Qt.MouseButton.LeftButton)
        assert "かなで（松）" in hv.summary_detail_label.text()
        assert "☖ あなた後手" in hv.summary_detail_label.text()
        qtbot.mouseClick(hv.start_game_button, Qt.MouseButton.LeftButton)

        assert window.is_game_view_active
        normal_snap = service.get_snapshot()
        assert normal_snap.game_mode is GameMode.NORMAL
        assert normal_snap.human_turn is Turn.GOTE
        assert normal_snap.strength_level is StrengthLevel.MATSU
        assert normal_snap.agent_persona.persona_id == PERSONA_ID_KANADE

        # 同一ステップへの go_to_step は step_changed を重複発火しない
        count_before = len(step_events)
        hv.go_to_step(WIZARD_STEP_CONFIRM)
        assert len(step_events) == count_before

        # ホーム復帰時は Step 1 リセット＋未到達 disabled 化
        qtbot.mouseClick(window.back_to_home_button, Qt.MouseButton.LeftButton)
        assert hv.current_step == WIZARD_STEP_MODE
        assert not hv.step_persona_button.isEnabled()
        assert not hv.step_confirm_button.isEnabled()

        # コーチングモードで Step 1 → Step 2 → Step 3 → 開始（見出し・頻度表示切替連動）
        qtbot.mouseClick(hv.coaching_mode_card, Qt.MouseButton.LeftButton)
        assert hv.current_step == WIZARD_STEP_PERSONA
        assert hv.step_persona_button.text() == "② コーチ選択"
        assert "コーチ" in hv.persona_heading.text()
        assert "助言" in hv.persona_subtitle_label.text()
        qtbot.mouseClick(hv.next_to_confirm_button, Qt.MouseButton.LeftButton)
        assert hv.current_step == WIZARD_STEP_CONFIRM
        assert hv.support_frequency_section.isVisible()
        assert "BOT" in hv.strength_heading.text()
        assert "BOT" in hv.gote_card.text()
        assert hv.start_game_button.text() == "コーチング対局を開始する"

        qtbot.mouseClick(
            hv.strength_selector.button_for(StrengthLevel.UME),
            Qt.MouseButton.LeftButton,
        )
        qtbot.mouseClick(
            hv.support_frequency_selector.button_for(SupportFrequency.HIGH),
            Qt.MouseButton.LeftButton,
        )
        qtbot.mouseClick(hv.sente_card, Qt.MouseButton.LeftButton)
        assert "あなた ＋ かなで vs 梅 BOT" in hv.summary_detail_label.text()
        assert "サポート: 手厚い" in hv.summary_detail_label.text()
        qtbot.mouseClick(hv.start_game_button, Qt.MouseButton.LeftButton)

        assert window.is_game_view_active
        coaching_snap = service.get_snapshot()
        assert coaching_snap.game_mode is GameMode.COACHING
        assert coaching_snap.human_turn is Turn.SENTE
        assert coaching_snap.strength_level is StrengthLevel.UME
        assert coaching_snap.support_frequency is SupportFrequency.HIGH
    finally:
        window.close()
        service.shutdown()


def test_equal_mode_cards_and_no_preset_or_prompt_leak_across_all_steps(qtbot: Any) -> None:
    """CN-COACH-001 対等 2 択（形状・文言）および全ステップ・全キャラでの非露出を検証."""
    custom_cfg = CustomPersonaConfig(
        display_name="黒猫の師匠",
        profile_text="静かに見守る猫の棋士",
    )
    built_custom = build_custom_persona(custom_cfg)
    custom_prompt_fragments = ("通常の AI 口調は使わず", "【キャラクター設定】")
    for frag in custom_prompt_fragments:
        assert frag in built_custom.instruction_prompt

    home = HomeView(
        initial_persona_settings=PersonaSettings(
            selected_persona_id=PERSONA_ID_ALICE,
            custom=custom_cfg,
        )
    )
    qtbot.addWidget(home)
    home.resize(1120, 760)
    home.show()
    QApplication.processEvents()

    # Step 1: 対等 2 択カードのサイズ対等性 & Step 1（ステッパー含む）の優劣・推奨文言不在
    normal_rect = home.normal_mode_card.geometry()
    coaching_rect = home.coaching_mode_card.geometry()
    assert abs(normal_rect.width() - coaching_rect.width()) <= 2
    assert abs(normal_rect.height() - coaching_rect.height()) <= 2
    for text in (
        *_collect_visible_ui_strings(home.step_mode_page),
        *_collect_visible_ui_strings(home.wizard_stepper),
    ):
        for bias in _FORBIDDEN_BIAS_WORDS:
            assert bias not in text, f"Step 1 に優劣・推奨文言が混入: {bias} in {text}"
    # ヘッダー・ステッパー含む全体で禁止文言・カスタム内部プロンプトが非露出
    for text in _collect_visible_ui_strings(home):
        for hidden in _FORBIDDEN_HIDDEN_WORDS:
            assert hidden not in text, f"Step 1 全体に禁止文言が混入: {hidden} in {text}"
        for frag in custom_prompt_fragments:
            assert frag not in text, f"Step 1 全体に内部プロンプト断片が露出: {frag}"

    # Step 2: 全 5 キャラ切替下でヘッダー・ステッパー含む全体に内部プロンプト等が非露出
    qtbot.mouseClick(home.normal_mode_card, Qt.MouseButton.LeftButton)
    for pid in ALL_PERSONA_IDS:
        qtbot.mouseClick(home.persona_selector.persona_buttons[pid], Qt.MouseButton.LeftButton)
        QApplication.processEvents()
        step2_texts = _collect_visible_ui_strings(home)
        for text in step2_texts:
            for hidden in _FORBIDDEN_HIDDEN_WORDS:
                assert hidden not in text, f"Step 2 ({pid}) に禁止文言が混入: {hidden} in {text}"
            for frag in custom_prompt_fragments:
                assert frag not in text, f"Step 2 ({pid}) に内部プロンプト断片が露出: {frag}"
        persona = home.persona_selector.active_persona
        if persona.instruction_prompt:
            prompt_head = persona.instruction_prompt.strip().splitlines()[0][:24]
            if len(prompt_head) >= 8:
                for text in step2_texts:
                    assert prompt_head not in text, (
                        f"Step 2 ({pid}) に内部プロンプト断片が露出: {prompt_head}"
                    )
        if pid == PERSONA_ID_CUSTOM:
            assert home.persona_selector.edit_custom_button.isVisible()

    # Step 3: 通常／コーチング双方でヘッダー・ステッパー含む全体に禁止文言が非露出
    qtbot.mouseClick(home.next_to_confirm_button, Qt.MouseButton.LeftButton)
    for mode in (GameMode.NORMAL, GameMode.COACHING):
        home.set_selected_game_mode(mode, emit=False)
        QApplication.processEvents()
        step3_texts = _collect_visible_ui_strings(home)
        for text in step3_texts:
            for hidden in _FORBIDDEN_HIDDEN_WORDS:
                assert hidden not in text, f"Step 3 ({mode}) に禁止文言が混入: {hidden} in {text}"
            for frag in custom_prompt_fragments:
                assert frag not in text, f"Step 3 ({mode}) に内部プロンプト断片が露出: {frag}"


def test_quick_start_coaching_and_custom_persona_chip_consistency(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    """コーチング設定・カスタムキャラ時の即開始チップ整合と破棄キャンセル非破壊を検証."""
    store = CoachingSettingsStore(base_dir=tmp_path)
    store.save(
        CoachingSettings(
            support_frequency=SupportFrequency.LOW,
            last_game_mode=GameMode.COACHING,
            bot_strength_level=StrengthLevel.MATSU,
            last_human_turn=Turn.GOTE,
        )
    )
    # 起動時は initial_snapshot.game_mode（既定 NORMAL）と last_human_turn（GOTE）で整合
    service = GameApplicationService(
        initial_persona=get_preset_persona(PERSONA_ID_ALICE),
        coaching_settings_store=store,
        auto_start_bot=False,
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
        assert hv.selected_game_mode is GameMode.NORMAL
        assert hv.last_start_config.game_mode is GameMode.NORMAL
        assert hv.selected_turn is Turn.GOTE
        assert hv.last_start_config.human_turn is Turn.GOTE

        # コーチング・先手・梅・手厚い で 1 局目開始 → 1 手進めて進行中状態を作る
        _advance_to_step3_and_start(
            qtbot,
            hv,
            mode=GameMode.COACHING,
            turn=Turn.SENTE,
            strength=StrengthLevel.UME,
            support_frequency=SupportFrequency.HIGH,
        )
        assert window.is_game_view_active
        service.apply_move(Participant.HUMAN, "7g7f")
        qtbot.waitUntil(lambda: len(service.get_snapshot().move_history) == 1, timeout=3000)

        # ホームへ戻り Step 2 でカスタムキャラへ変更し、Step 1 へ戻るとチップも即反映
        qtbot.mouseClick(window.back_to_home_button, Qt.MouseButton.LeftButton)
        assert "あなた ＋ アリス vs 梅 BOT" in hv.quick_start_summary_label.text()
        assert "☗ あなた先手・サポート: 手厚い" in hv.quick_start_summary_label.text()

        custom_settings = PersonaSettings(
            selected_persona_id=PERSONA_ID_CUSTOM,
            custom=CustomPersonaConfig(
                display_name="銀狼コーチ",
                profile_text="落ち着いた指導役",
            ),
        )
        qtbot.mouseClick(hv.coaching_mode_card, Qt.MouseButton.LeftButton)
        hv.persona_selector.set_settings(custom_settings, emit=True)
        qtbot.mouseClick(hv.step_mode_button, Qt.MouseButton.LeftButton)
        assert "銀狼コーチ" in hv.quick_start_summary_label.text()
        assert "銀狼コーチ" in hv.quick_start_chip_text
        assert "アリス" not in hv.quick_start_summary_label.text()

        # 進行中対局（1手以上・未終局）がある状態で即開始→キャンセルは完全非破壊
        before_sfen = service.get_snapshot().sfen
        before_game_id = service.get_snapshot().game_id
        before_chip = hv.quick_start_chip_text
        confirm_answers.append(False)
        qtbot.mouseClick(hv.quick_start_button, Qt.MouseButton.LeftButton)
        assert window.is_home_view_active
        assert service.get_snapshot().game_id == before_game_id
        assert service.get_snapshot().sfen == before_sfen
        assert hv.quick_start_chip_text == before_chip

        # 進行中対局が無い状態（終局後）に即開始すると確認なしで 1 クリック開始
        service.resign(Participant.HUMAN)
        qtbot.waitUntil(lambda: service.get_snapshot().is_finished, timeout=2000)
        qtbot.mouseClick(hv.quick_start_button, Qt.MouseButton.LeftButton)
        assert window.is_game_view_active
        started = service.get_snapshot()
        assert started.game_id != before_game_id
        assert started.game_mode is GameMode.COACHING
        assert started.human_turn is Turn.SENTE
        assert started.strength_level is StrengthLevel.UME
        assert started.support_frequency is SupportFrequency.HIGH
        assert started.agent_persona.persona_id == PERSONA_ID_CUSTOM
        assert started.agent_persona.display_name == "銀狼コーチ"
    finally:
        window.close()
        service.shutdown()


def test_mcp_three_states_compact_banner_and_offline_notice(qtbot: Any) -> None:
    """MCP 3 状態（接続済み 1 行化／待機／停止）と CN-COACH-002 オフライン案内を検証."""
    connected = McpConnectionInfo(
        running=True,
        host="127.0.0.1",
        port=8765,
        endpoint_url="http://127.0.0.1:8765/mcp",
        agent_connected=True,
        connected_client_name="Claude Desktop",
        active_session_count=1,
    )
    waiting = McpConnectionInfo(
        running=True,
        host="127.0.0.1",
        port=8765,
        endpoint_url="http://127.0.0.1:8765/mcp",
        agent_connected=False,
    )
    stopped = McpConnectionInfo(
        running=False,
        host="127.0.0.1",
        port=8765,
        endpoint_url="http://127.0.0.1:8765/mcp",
        error_message="ポート 8765 は既に使用中です。",
    )

    home = HomeView(mcp_info=connected)
    qtbot.addWidget(home)
    home.resize(1120, 760)
    home.show()
    QApplication.processEvents()

    # 1. 接続済み: 1 行コンパクト化（詳細非表示）＋Step 3 オフライン案内非表示
    assert home.connection_banner.property("statusCardRole") == "connected"
    assert not home.banner_detail_label.isVisible()
    assert home.open_mcp_button.text() == "接続設定を確認"
    connected_height = home.connection_banner.height()

    home.go_to_step(WIZARD_STEP_CONFIRM)
    assert not home.offline_notice_frame.isVisible()

    # 2. 接続待ち: 詳細表示＋高さが接続済みより大きい＋Step 3 オフライン案内がモード別表示
    home.go_to_step(WIZARD_STEP_MODE)
    home.update_connection_info(waiting)
    QApplication.processEvents()
    assert home.connection_banner.property("statusCardRole") == "waiting"
    assert home.banner_detail_label.isVisible()
    assert home.open_mcp_button.text() == "接続設定を開く"
    assert home.connection_banner.height() > connected_height

    home.go_to_step(WIZARD_STEP_CONFIRM)
    assert home.offline_notice_frame.isVisible()
    assert "後から接続" in home.offline_notice_label.text()

    home.set_selected_game_mode(GameMode.COACHING, emit=False)
    assert home.offline_notice_frame.isVisible()
    assert "内蔵エンジン BOT とそのまま対局" in home.offline_notice_label.text()

    # Step 3 表示中のまま接続済みへ変化するとオフライン案内が即消去される
    home.update_connection_info(connected)
    assert not home.offline_notice_frame.isVisible()

    # 3. 停止中: エラー詳細表示＋オフライン案内再表示
    home.update_connection_info(stopped)
    assert home.offline_notice_frame.isVisible()
    assert "内蔵エンジン BOT とそのまま対局" in home.offline_notice_label.text()

    home.go_to_step(WIZARD_STEP_MODE)
    QApplication.processEvents()
    assert home.connection_banner.property("statusCardRole") == "error"
    assert home.banner_detail_label.isVisible()
    assert "ポート 8765" in home.banner_detail_label.text()
    assert home.open_mcp_button.text() == "エラー詳細・設定"


@pytest.mark.parametrize("size", [(1120, 760), (960, 760)])
@pytest.mark.parametrize("mode", [GameMode.NORMAL, GameMode.COACHING])
def test_wizard_fits_without_scrollbars_or_clipping(
    qapp: QApplication,
    qtbot: Any,
    size: tuple[int, int],
    mode: GameMode,
) -> None:
    """1120×760 / 960×760 × 通常 / コーチング × Step 0〜2 で縦横スクロール不要・見切れなし."""
    prev_sheet = qapp.styleSheet()
    qapp.setStyleSheet(build_app_stylesheet())
    stopped_info = McpConnectionInfo(
        running=False,
        host="127.0.0.1",
        port=8765,
        endpoint_url="http://127.0.0.1:8765/mcp",
        error_message="ポート 8765 は既に使用中です。接続設定からポートを変更してください。",
    )
    service = GameApplicationService(auto_start_bot=False)
    window = ShogiMainWindow(service, mcp_info=stopped_info)
    qtbot.addWidget(window)
    try:
        window.resize(*size)
        window.show()
        hv = window.home_view
        hv.set_selected_game_mode(mode, emit=False)
        hv.set_has_active_game(True, summary="コーチング・12手目・あなた=先手")

        for step in (WIZARD_STEP_MODE, WIZARD_STEP_PERSONA, WIZARD_STEP_CONFIRM):
            hv.go_to_step(step)
            QApplication.processEvents()
            body_layout = hv.body_scroll.layout()
            if body_layout is not None:
                body_layout.activate()
            QApplication.processEvents()

            vbar = hv.body_scroll.verticalScrollBar()
            hbar = hv.body_scroll.horizontalScrollBar()
            assert vbar.maximum() == 0, (
                f"縦スクロールが発生: size={size}, mode={mode.value}, step={step}, "
                f"max={vbar.maximum()}"
            )
            assert hbar.maximum() == 0, (
                f"横スクロールが発生: size={size}, mode={mode.value}, step={step}, "
                f"max={hbar.maximum()}"
            )

            # 主要操作ボタンが home_card 内（見切れなし）に収まること
            card_rect = hv.home_card.rect()
            targets: tuple[QPushButton, ...]
            if step == WIZARD_STEP_MODE:
                targets = (
                    hv.normal_mode_card,
                    hv.coaching_mode_card,
                    hv.resume_game_button,
                    hv.quick_start_button,
                )
            elif step == WIZARD_STEP_PERSONA:
                targets = (
                    hv.back_to_mode_button,
                    hv.next_to_confirm_button,
                    *hv.persona_selector.persona_buttons.values(),
                )
                hero = hv.persona_selector.hero_standing_label
                assert hero is not None and hero.isVisible()
                assert hero.width() == 270 and hero.height() == 360
                # 全ギャラリーカードでアイコンと名前が絶対に重ならないことを幾何検証
                for pid, btn in hv.persona_selector.persona_buttons.items():
                    avatar = hv.persona_selector._gallery_avatar_labels[pid]
                    name = hv.persona_selector._gallery_name_labels[pid]
                    avatar_rect = avatar.geometry()
                    name_rect = name.geometry()
                    assert not avatar_rect.intersects(name_rect), (
                        f"アイコンと名前が重複: pid={pid}, size={size}, "
                        f"avatar={avatar_rect}, name={name_rect}, btn={btn.rect()}"
                    )
                    assert btn.rect().contains(name_rect.topLeft()) and btn.rect().contains(
                        name_rect.bottomRight()
                    ), f"名前ラベル見切れ: pid={pid}, name={name_rect}, btn={btn.rect()}"
            else:
                step3_targets: list[QPushButton] = [
                    hv.sente_card,
                    hv.gote_card,
                    *(hv.strength_selector.button_for(lvl) for lvl in StrengthLevel),
                    hv.back_to_persona_button,
                    hv.start_game_button,
                ]
                if mode is GameMode.COACHING:
                    step3_targets.extend(
                        hv.support_frequency_selector.button_for(freq) for freq in SupportFrequency
                    )
                targets = tuple(step3_targets)
            for btn in targets:
                assert btn.isVisible(), (
                    f"ボタン非表示: text={btn.text()!r}, size={size}, mode={mode.value}, "
                    f"step={step}"
                )
                top_left = btn.mapTo(hv.home_card, btn.rect().topLeft())
                bottom_right = btn.mapTo(hv.home_card, btn.rect().bottomRight())
                assert card_rect.contains(top_left) and card_rect.contains(bottom_right), (
                    f"ボタン見切れ: text={btn.text()!r}, size={size}, mode={mode.value}, "
                    f"step={step}, tl={top_left}, br={bottom_right}, card={card_rect}"
                )
    finally:
        window.close()
        service.shutdown()
        qapp.setStyleSheet(prev_sheet)


def test_return_to_home_from_header_and_game_over_overlay_resets_step_and_strip(
    qtbot: Any,
) -> None:
    """`← ホーム` および終局オーバーレイ「ホームへ戻る」で Step 1 リセット＋復帰帯切替を検証."""
    service = GameApplicationService(auto_start_bot=False)
    window = ShogiMainWindow(service, confirm_callback=lambda _p, _t, _m: True)
    qtbot.addWidget(window)
    window.show()
    try:
        hv = window.home_view
        _advance_to_step3_and_start(qtbot, hv, mode=GameMode.NORMAL, turn=Turn.SENTE)
        assert window.is_game_view_active

        # 進行中に 1 手進めてヘッダー「← ホーム」押下 → Step 1 リセット＋復帰ストリップ表示
        service.apply_move(Participant.HUMAN, "7g7f")
        qtbot.waitUntil(lambda: "1手目" in window.move_info_label.text(), timeout=3000)
        in_progress_sfen = service.get_snapshot().sfen

        qtbot.mouseClick(window.back_to_home_button, Qt.MouseButton.LeftButton)
        assert window.is_home_view_active
        assert hv.current_step == WIZARD_STEP_MODE
        assert not hv.step_persona_button.isEnabled()
        assert not hv.step_confirm_button.isEnabled()
        assert hv.active_game_strip.isVisible()
        assert hv.resume_game_button.isVisible()
        assert "1手目" in hv.resume_game_button.text()

        # 復帰ボタンで対局へ戻り、投了で終局 → 終局オーバーレイ「ホームへ戻る」押下
        qtbot.mouseClick(hv.resume_game_button, Qt.MouseButton.LeftButton)
        assert window.is_game_view_active
        assert service.get_snapshot().sfen == in_progress_sfen

        service.resign(Participant.AGENT)
        qtbot.waitUntil(lambda: window.game_over_overlay.isVisible(), timeout=3000)
        qtbot.mouseClick(window.game_over_overlay.home_button, Qt.MouseButton.LeftButton)

        assert window.is_home_view_active
        assert not window.game_over_overlay.isVisible()
        assert hv.current_step == WIZARD_STEP_MODE
        assert not hv.step_persona_button.isEnabled()
        assert not hv.step_confirm_button.isEnabled()
        assert not hv.active_game_strip.isVisible()
        assert not hv.resume_game_button.isVisible()
    finally:
        window.close()
        service.shutdown()
