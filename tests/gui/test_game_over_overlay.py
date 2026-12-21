"""GameOverOverlay（立ち絵横並び・応答待ちローディング・読み上げボタン）の GUI 単体テスト."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QWidget

from shogi_mcp.application import (
    PERSONA_ID_ALICE,
    PERSONA_ID_KANADE,
    PERSONA_ID_SEBASTIAN,
    CustomPersonaConfig,
    build_custom_persona,
    get_default_persona,
    get_preset_persona,
)
from shogi_mcp.domain import GameEndReason, GameResult, Turn
from shogi_mcp.gui.game_over_overlay import GameOverOverlay, format_overlay_headline_ja
from shogi_mcp.gui.theme import build_app_stylesheet


def _make_overlay(
    qtbot: Any, width: int = 1120, height: int = 760
) -> tuple[QWidget, GameOverOverlay]:
    parent = QWidget()
    parent.setStyleSheet(build_app_stylesheet())
    parent.resize(width, height)
    qtbot.addWidget(parent)
    overlay = GameOverOverlay(parent)
    parent.show()
    return parent, overlay


def test_game_over_overlay_renders_all_presets_and_fallbacks(qtbot: Any, tmp_path: Path) -> None:
    """プリセット 3 キャラ・標準・カスタム破損パスで立ち絵/フォールバックが崩れず描画されること."""
    parent, overlay = _make_overlay(qtbot, width=960, height=680)
    res_win = GameResult(winner=Turn.GOTE, reason=GameEndReason.CHECKMATE)

    for pid in (PERSONA_ID_ALICE, PERSONA_ID_SEBASTIAN, PERSONA_ID_KANADE):
        persona = get_preset_persona(pid)
        overlay.show_result(res_win, human_turn=Turn.SENTE, move_count=42, persona=persona)
        assert overlay.isVisible()
        assert overlay.persona_name_label.text() == persona.display_name
        assert overlay.persona_subtitle_label.isVisible()
        assert overlay.persona_subtitle_label.text() == persona.subtitle
        assert not overlay.portrait_label.pixmap().isNull()
        assert persona.display_name in overlay.headline_label.text()
        assert overlay.card.width() <= parent.width()

    # 標準（persona=None 後方互換）
    overlay.show_result(res_win, human_turn=Turn.SENTE, move_count=10)
    assert overlay.persona_name_label.text() == get_default_persona().display_name
    assert not overlay.persona_subtitle_label.isVisible()
    assert not overlay.portrait_label.pixmap().isNull()
    assert "AI エージェント" in overlay.headline_label.text()

    # 破損パス付きカスタムキャラでも例外を出さずフォールバック描画される
    broken_file = tmp_path / "broken.png"
    broken_file.write_bytes(b"not-a-valid-png")
    broken_persona = build_custom_persona(
        CustomPersonaConfig(display_name="破損テスト", standing_image_path=str(broken_file))
    )
    overlay.show_result(res_win, human_turn=Turn.SENTE, move_count=5, persona=broken_persona)
    assert overlay.persona_name_label.text() == "破損テスト"
    assert not overlay.portrait_label.pixmap().isNull()

    # 親リサイズ追従（狭小幅・長文終局理由でも見切れないこと）
    perpetual_res = GameResult(winner=Turn.SENTE, reason=GameEndReason.PERPETUAL_CHECK)
    overlay.show_result(
        perpetual_res,
        human_turn=Turn.SENTE,
        move_count=123,
        persona=get_preset_persona(PERSONA_ID_ALICE),
    )
    parent.resize(700, 600)
    qtbot.wait(20)
    assert overlay.geometry() == parent.rect()
    assert overlay.card.width() <= parent.width()
    assert overlay.card.minimumSizeHint().width() <= parent.width()
    assert overlay.reason_label.wordWrap() is True

    # format_overlay_headline_ja 後方互換性
    draw_res = GameResult(winner=None, reason=GameEndReason.REPETITION)
    assert "引き分け" in format_overlay_headline_ja(draw_res, human_turn=Turn.SENTE)
    human_win = GameResult(winner=Turn.SENTE, reason=GameEndReason.RESIGNATION)
    assert "あなたの勝ち" in format_overlay_headline_ja(human_win, human_turn=Turn.SENTE)


def test_game_over_overlay_has_no_mcp_badge_and_buttons_always_clickable(
    qtbot: Any,
) -> None:
    """「MCP 感想」バッジが存在せず、応答待ち中も 3 操作ボタンが有効・操作可能であること."""
    _parent, overlay = _make_overlay(qtbot)
    res = GameResult(winner=Turn.SENTE, reason=GameEndReason.RESIGNATION)
    alice = get_preset_persona(PERSONA_ID_ALICE)

    overlay.set_review_waiting()
    overlay.show_result(res, human_turn=Turn.SENTE, move_count=21, persona=alice)

    assert overlay.is_review_waiting is True
    assert overlay.comment_stack.currentWidget() is overlay.waiting_page
    assert overlay._loading_timer.isActive()
    assert "対局を振り返っています" in overlay.waiting_label.text()
    assert not overlay.voice_button.isEnabled()

    # 「MCP 感想」などの発信元バッジが一切存在しないこと
    all_texts = [lbl.text() for lbl in overlay.findChildren(QLabel)]
    assert all("MCP 感想" not in text for text in all_texts)

    # ローディング中も 3 操作ボタンは常に有効
    assert overlay.rematch_button.isEnabled()
    assert overlay.close_button.isEnabled()
    assert overlay.home_button.isEnabled()

    # ローディングドットがタイマーで進行すること
    initial_active = [d.property("active") for d in overlay.loading_dots]
    overlay._advance_loading_dots()
    next_active = [d.property("active") for d in overlay.loading_dots]
    assert next_active != initial_active

    # 感想到着でローディング停止・本文表示・読み上げボタン有効化
    review = "くっ……少し油断して差し上げただけですわ！ 次は本気で参りますのよ！"
    overlay.set_review_text(review)
    assert overlay.is_review_waiting is False
    assert not overlay._loading_timer.isActive()
    assert overlay.comment_stack.currentWidget() is overlay.text_page
    assert overlay.current_review_text == review
    assert overlay.comment_label.text() == review
    assert overlay.voice_button.isEnabled()

    # 再び「MCP 感想」バッジが存在しないことを確認
    all_texts_after = [lbl.text() for lbl in overlay.findChildren(QLabel)]
    assert all("MCP 感想" not in text for text in all_texts_after)

    # 読み上げボタン・再生状態表示切替
    replay_count = 0

    def _on_replay() -> None:
        nonlocal replay_count
        replay_count += 1

    overlay.replay_voice_requested.connect(_on_replay)
    qtbot.mouseClick(overlay.voice_button, Qt.MouseButton.LeftButton)
    assert replay_count == 1
    assert overlay.voice_button.text() == "読み上げ"

    overlay.set_voice_playing(True)
    assert overlay.is_voice_playing is True
    assert overlay.voice_button.text() == "再生中"
    assert overlay.voice_button.property("playing") == "true"

    overlay.set_voice_playing(False)
    assert overlay.is_voice_playing is False
    assert overlay.voice_button.text() == "読み上げ"
    assert overlay.voice_button.property("playing") == "false"


def test_game_over_overlay_signals_escape_and_shutdown_stop_timers(qtbot: Any) -> None:
    """各種操作シグナル・Escape 閉じ・dismiss/shutdown 時のタイマー停止を検証する."""
    _parent, overlay = _make_overlay(qtbot)
    res = GameResult(winner=Turn.GOTE, reason=GameEndReason.RESIGNATION)

    rematch_hits: list[int] = []
    dismiss_hits: list[int] = []
    home_hits: list[int] = []
    overlay.rematch_requested.connect(lambda: rematch_hits.append(1))
    overlay.dismiss_requested.connect(lambda: dismiss_hits.append(1))
    overlay.home_requested.connect(lambda: home_hits.append(1))

    overlay.set_review_waiting()
    overlay.show_result(res, human_turn=Turn.SENTE, move_count=15)
    assert overlay._loading_timer.isActive()

    # もう一度対局する
    qtbot.mouseClick(overlay.rematch_button, Qt.MouseButton.LeftButton)
    assert len(rematch_hits) == 1

    # Escape キーで閉じ、タイマー停止・dismiss_requested 発火
    qtbot.keyPress(overlay, Qt.Key.Key_Escape)
    assert not overlay.isVisible()
    assert not overlay._loading_timer.isActive()
    assert len(dismiss_hits) == 1

    # ホームへ戻る
    overlay.show_result(res, human_turn=Turn.SENTE, move_count=15)
    assert overlay._loading_timer.isActive()
    qtbot.mouseClick(overlay.home_button, Qt.MouseButton.LeftButton)
    assert not overlay.isVisible()
    assert not overlay._loading_timer.isActive()
    assert len(home_hits) == 1

    # shutdown() で待ち状態・再生状態表示・タイマーを安全停止
    overlay.set_review_waiting()
    overlay.show_result(res, human_turn=Turn.SENTE, move_count=15)
    overlay.set_voice_playing(True)
    overlay.shutdown()
    assert not overlay.isVisible()
    assert not overlay.is_review_waiting
    assert not overlay.is_voice_playing
    assert not overlay._loading_timer.isActive()

    # 空文字の感想設定時は読み上げボタン無効化および再生中表示リセット
    overlay.set_voice_playing(True)
    overlay.set_review_text("   ")
    assert overlay.current_review_text == ""
    assert not overlay.voice_button.isEnabled()
    assert not overlay.is_voice_playing

    # 暗幕クリックが背面へ貫通しない（accept される）こと
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QMouseEvent

    mouse_event = QMouseEvent(
        QMouseEvent.Type.MouseButtonPress,
        QPointF(4.0, 4.0),
        QPointF(4.0, 4.0),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    mouse_event.ignore()
    overlay.mousePressEvent(mouse_event)
    assert mouse_event.isAccepted()


def test_game_over_overlay_result_portrait_swap_and_standing_fallback(
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """勝敗区分別スチル差し替え呼び出し・専用スチル優先表示・未配置時通常立ち絵フォールバック検証."""
    from PySide6.QtGui import QColor, QImage

    from shogi_mcp.application import (
        RESULT_OUTCOME_AGENT_WIN,
        RESULT_OUTCOME_DRAW,
        RESULT_OUTCOME_HUMAN_WIN,
    )
    from shogi_mcp.gui.persona_assets import PersonaAssetLoader

    # 1. 実アセット（スチル未配置）で 3 勝敗区分すべて通常立ち絵へフォールバックし outcome を記録
    _parent, overlay = _make_overlay(qtbot)
    alice = get_preset_persona(PERSONA_ID_ALICE)

    recorded_outcomes: list[str | None] = []
    orig_loader = overlay._asset_loader.load_result_portrait_pixmap

    def _spy_load(persona: Any, outcome: str | None, size: Any, **kwargs: Any) -> Any:
        recorded_outcomes.append(outcome)
        return orig_loader(persona, outcome, size, **kwargs)

    monkeypatch.setattr(overlay._asset_loader, "load_result_portrait_pixmap", _spy_load)

    overlay.show_result(
        GameResult(winner=Turn.GOTE, reason=GameEndReason.CHECKMATE),
        human_turn=Turn.SENTE,
        move_count=30,
        persona=alice,
    )
    assert overlay.current_result_outcome == RESULT_OUTCOME_AGENT_WIN
    assert not overlay.portrait_label.pixmap().isNull()

    overlay.show_result(
        GameResult(winner=Turn.SENTE, reason=GameEndReason.RESIGNATION),
        human_turn=Turn.SENTE,
        move_count=31,
        persona=alice,
    )
    assert overlay.current_result_outcome == RESULT_OUTCOME_HUMAN_WIN
    assert not overlay.portrait_label.pixmap().isNull()

    overlay.show_result(
        GameResult(winner=None, reason=GameEndReason.REPETITION),
        human_turn=Turn.SENTE,
        move_count=60,
        persona=alice,
    )
    assert overlay.current_result_outcome == RESULT_OUTCOME_DRAW
    assert not overlay.portrait_label.pixmap().isNull()

    # 先後逆転（人間が後手・後手勝ち）は human_win
    overlay.show_result(
        GameResult(winner=Turn.GOTE, reason=GameEndReason.CHECKMATE),
        human_turn=Turn.GOTE,
        move_count=25,
        persona=alice,
    )
    assert overlay.current_result_outcome == RESULT_OUTCOME_HUMAN_WIN
    assert recorded_outcomes == [
        RESULT_OUTCOME_AGENT_WIN,
        RESULT_OUTCOME_HUMAN_WIN,
        RESULT_OUTCOME_DRAW,
        RESULT_OUTCOME_HUMAN_WIN,
    ]

    # 2. 専用スチル配置時は色識別できる専用画像を表示、未配置時は通常立ち絵を表示すること
    fake_dir = tmp_path / "overlay_stills"
    fake_dir.mkdir()
    standing = QImage(188, 250, QImage.Format.Format_ARGB32)
    standing.fill(QColor(30, 170, 60))  # 緑: 通常立ち絵
    assert standing.save(str(fake_dir / "alice_standing.png"))
    win_still = QImage(188, 250, QImage.Format.Format_ARGB32)
    win_still.fill(QColor(220, 40, 40))  # 赤: AI 勝利専用スチル
    assert win_still.save(str(fake_dir / "alice_result_agent_win.png"))
    (fake_dir / "alice_avatar.png").write_bytes(b"stub")

    monkeypatch.setattr(
        "shogi_mcp.application.persona.resolve_persona_assets_dir", lambda: fake_dir
    )
    fake_alice = get_preset_persona(PERSONA_ID_ALICE)
    parent2 = QWidget()
    parent2.resize(960, 680)
    qtbot.addWidget(parent2)
    overlay2 = GameOverOverlay(parent2, asset_loader=PersonaAssetLoader())
    parent2.show()

    overlay2.show_result(
        GameResult(winner=Turn.GOTE, reason=GameEndReason.CHECKMATE),
        human_turn=Turn.SENTE,
        move_count=20,
        persona=fake_alice,
    )
    img_win = overlay2.portrait_label.pixmap().toImage()
    c_win = img_win.pixelColor(img_win.width() // 2, img_win.height() // 2)
    assert c_win.red() > 180 and c_win.green() < 80

    overlay2.show_result(
        GameResult(winner=Turn.SENTE, reason=GameEndReason.RESIGNATION),
        human_turn=Turn.SENTE,
        move_count=21,
        persona=fake_alice,
    )
    img_lose = overlay2.portrait_label.pixmap().toImage()
    c_lose = img_lose.pixelColor(img_lose.width() // 2, img_lose.height() // 2)
    assert c_lose.green() > 140 and c_lose.red() < 80
