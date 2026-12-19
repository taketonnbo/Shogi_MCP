"""強さレベル（梅・竹・松）選択 UI・対局中非破壊切替・永続化の GUI テスト (#93)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QRect, Qt
from PySide6.QtWidgets import QApplication

from shogi_mcp.application import (
    EngineSettingsStore,
    GameApplicationService,
    StrengthLevel,
)
from shogi_mcp.domain import Participant, Turn
from shogi_mcp.gui import (
    McpConnectionInfo,
    NewGameDialog,
    ShogiMainWindow,
    StrengthSelectorWidget,
    build_app_stylesheet,
)


def _current_level(widget: Any) -> StrengthLevel:
    """テスト中の UI クリックによる状態変化を mypy の過剰な Literal 狭小化なく取得する."""
    level = widget.strength_level
    assert isinstance(level, StrengthLevel)
    return level


def test_strength_selector_widget_modes_and_signals(qtbot: Any) -> None:
    """`StrengthSelectorWidget` のカード形式・コンパクト形式・シグナル送出を検証する."""
    card_selector = StrengthSelectorWidget(initial_level=StrengthLevel.TAKE, compact=False)
    qtbot.addWidget(card_selector)
    card_selector.show()

    emitted: list[StrengthLevel] = []
    card_selector.strength_level_changed.connect(emitted.append)

    assert _current_level(card_selector) is StrengthLevel.TAKE
    assert card_selector.button_for(StrengthLevel.TAKE).property("selected") == "true"
    assert card_selector.button_for(StrengthLevel.UME).property("selected") == "false"

    # 梅クリックで選択変更＆シグナル発火
    qtbot.mouseClick(card_selector.button_for(StrengthLevel.UME), Qt.MouseButton.LeftButton)
    assert _current_level(card_selector) is StrengthLevel.UME
    assert emitted == [StrengthLevel.UME]
    assert card_selector.button_for(StrengthLevel.UME).property("selected") == "true"

    # 同一レベル再クリックは重複発火しない
    qtbot.mouseClick(card_selector.button_for(StrengthLevel.UME), Qt.MouseButton.LeftButton)
    assert emitted == [StrengthLevel.UME]

    # コンパクト形式のボタン表記確認（梅・竹・松）
    compact = StrengthSelectorWidget(initial_level=StrengthLevel.MATSU, compact=True)
    qtbot.addWidget(compact)
    assert compact.button_for(StrengthLevel.UME).text() == "梅"
    assert compact.button_for(StrengthLevel.TAKE).text() == "竹"
    assert compact.button_for(StrengthLevel.MATSU).text() == "松"
    assert compact.button_for(StrengthLevel.MATSU).property("selected") == "true"


def test_main_window_strength_selector_sync_persistence_and_non_destructive_switch(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    """ホーム＆対局ヘッダー同期・永続化＆再起動復元・対局中非破壊切替を検証する."""
    engine_store = EngineSettingsStore(base_dir=tmp_path)
    service = GameApplicationService(
        initial_human_turn=Turn.SENTE,
        initial_strength_level=engine_store.resolve_strength_level(),
    )
    window = ShogiMainWindow(
        service,
        engine_store=engine_store,
        confirm_callback=lambda _p, _t, _m: True,
    )
    qtbot.addWidget(window)
    window.show()

    try:
        # 初期状態は竹（中級）
        assert _current_level(window) is StrengthLevel.TAKE
        assert _current_level(window.home_view) is StrengthLevel.TAKE
        assert _current_level(window.game_strength_selector) is StrengthLevel.TAKE

        # ホーム画面で「松」を選択 → サービス・ヘッダー・ストアへ即時同期
        qtbot.mouseClick(
            window.home_view.strength_selector.button_for(StrengthLevel.MATSU),
            Qt.MouseButton.LeftButton,
        )
        assert _current_level(window) is StrengthLevel.MATSU
        assert _current_level(window.game_strength_selector) is StrengthLevel.MATSU
        assert service.get_strength_level() is StrengthLevel.MATSU
        assert engine_store.resolve_strength_level() is StrengthLevel.MATSU

        # 対局を開始し、1 手進めてチャットを送る
        qtbot.mouseClick(window.home_view.start_game_button, Qt.MouseButton.LeftButton)
        assert window.is_game_view_active
        assert window.game_strength_selector.isVisible()

        service.apply_move(Participant.HUMAN, "7g7f", comment="初手7六歩です")
        qtbot.waitUntil(lambda: len(window.chat_panel.messages) == 1, timeout=2000)

        snap_before = service.get_snapshot()
        assert snap_before.position.move_number == 1
        assert snap_before.current_participant is Participant.AGENT

        # 対局画面スリムヘッダーから「梅」へ 1 クリック切替（対局中・エージェント手番待ち）
        qtbot.mouseClick(
            window.game_strength_selector.button_for(StrengthLevel.UME),
            Qt.MouseButton.LeftButton,
        )
        assert _current_level(window) is StrengthLevel.UME
        assert _current_level(window.home_view) is StrengthLevel.UME
        assert service.get_strength_level() is StrengthLevel.UME
        assert engine_store.resolve_strength_level() is StrengthLevel.UME

        # 盤面・持ち駒・手番・手数・対話履歴が一切破壊されていないこと (CN-PLAY-INV-004)
        snap_after = service.get_snapshot()
        assert snap_after.sfen == snap_before.sfen
        assert snap_after.position.move_number == snap_before.position.move_number
        assert snap_after.current_participant == snap_before.current_participant
        assert snap_after.chat_messages == snap_before.chat_messages
        assert len(window.chat_panel.messages) == 1
        assert window.is_game_view_active

        # アプリ再起動を模擬して永続化設定（「梅」）が復元されること (CN-ENG-005)
        restarted_level = engine_store.resolve_strength_level()
        assert restarted_level is StrengthLevel.UME
        restarted_service = GameApplicationService(initial_strength_level=restarted_level)
        restarted_window = ShogiMainWindow(restarted_service, engine_store=engine_store)
        qtbot.addWidget(restarted_window)
        try:
            assert restarted_window.strength_level is StrengthLevel.UME
            assert restarted_window.home_view.strength_level is StrengthLevel.UME
            assert restarted_window.game_strength_selector.strength_level is StrengthLevel.UME
        finally:
            restarted_window.close()
            restarted_service.shutdown()
    finally:
        window.close()
        service.shutdown()


def test_game_header_fits_narrow_screen_and_keeps_move_info_visible(qtbot: Any) -> None:
    """実アプリ QSS 適用・AI 接続済み＋応答待ち状態でも 960px 画面へ収縮し直前手が見えること."""
    mcp_info = McpConnectionInfo(
        running=True,
        host="127.0.0.1",
        port=8765,
        endpoint_url="http://127.0.0.1:8765/mcp",
        agent_connected=True,
        connected_client_name="Claude Desktop",
        active_session_count=1,
    )
    service = GameApplicationService(initial_human_turn=Turn.GOTE)
    window = ShogiMainWindow(service, mcp_info=mcp_info)
    window.setStyleSheet(build_app_stylesheet())
    qtbot.addWidget(window)
    window.show()
    window.show_game_view()
    QApplication.processEvents()

    try:
        # 既定サイズ 1120x760 で move_info_label と強さセレクタの双方が十分な幅で表示されること
        window.resize(1120, 760)
        QApplication.processEvents()
        assert window.move_info_label.isVisible()
        assert window.move_info_label.width() >= 100
        assert window.game_strength_selector.isVisible()

        # 狭小画面 (960x640) へも最小幅超過なく収縮できること
        small_avail = QRect(0, 0, 960, 640)
        window.ensure_visible_on_screen(
            center=True,
            resize_to_fit=True,
            available_geometry=small_avail,
        )
        QApplication.processEvents()
        assert window.width() <= small_avail.width()
        assert window.move_info_label.width() >= 100
    finally:
        window.close()
        service.shutdown()


def test_new_game_dialog_strength_selection_accept_and_cancel(qtbot: Any) -> None:
    """`NewGameDialog` での強さ変更（確定／キャンセル）が期待通り反映されること."""
    dlg = NewGameDialog(
        default_turn=Turn.SENTE,
        initial_strength_level=StrengthLevel.TAKE,
    )
    qtbot.addWidget(dlg)
    dlg.show()

    assert _current_level(dlg.strength_selector) is StrengthLevel.TAKE
    qtbot.mouseClick(
        dlg.strength_selector.button_for(StrengthLevel.MATSU),
        Qt.MouseButton.LeftButton,
    )
    assert dlg.selected_strength_level is StrengthLevel.MATSU

    # キャンセル時は reject される
    qtbot.mouseClick(dlg.cancel_button, Qt.MouseButton.LeftButton)
    assert dlg.result() == NewGameDialog.DialogCode.Rejected

    # 確定時は選択レベルが取得できる
    dlg2 = NewGameDialog(
        default_turn=Turn.GOTE,
        initial_strength_level=StrengthLevel.TAKE,
    )
    qtbot.addWidget(dlg2)
    dlg2.show()
    qtbot.mouseClick(
        dlg2.strength_selector.button_for(StrengthLevel.UME),
        Qt.MouseButton.LeftButton,
    )
    qtbot.mouseClick(dlg2.start_button, Qt.MouseButton.LeftButton)
    assert dlg2.result() == NewGameDialog.DialogCode.Accepted
    assert dlg2.selected_strength_level is StrengthLevel.UME
