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
    RESULT_OUTCOME_AGENT_WIN,
    RESULT_OUTCOME_DRAW,
    RESULT_OUTCOME_HUMAN_WIN,
    CoachingHighlightPoint,
    CoachingStats,
    CustomPersonaConfig,
    HighlightKind,
    StrengthLevel,
    build_custom_persona,
    get_coaching_post_game_fallback_comment,
    get_default_persona,
    get_post_game_fallback_comment,
    get_preset_persona,
)
from shogi_mcp.domain import GameEndReason, GameMode, GameResult, Turn
from shogi_mcp.gui.game_over_overlay import (
    GameOverOverlay,
    format_coaching_overlay_headlines_ja,
    format_next_level_button_text,
    format_overlay_headline_ja,
    next_bot_strength_level,
)
from shogi_mcp.gui.theme import THEME_TOKENS, build_app_stylesheet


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


def test_game_over_overlay_coaching_mode_summary_highlights_and_actions(qtbot: Any) -> None:
    """コーチング終局 UI のタッグ見出し・成長サマリ・3局面カード・4操作ボタンを検証する."""
    parent, overlay = _make_overlay(qtbot, width=1020, height=720)
    alice = get_preset_persona(PERSONA_ID_ALICE)
    win_res = GameResult(winner=Turn.SENTE, reason=GameEndReason.CHECKMATE)
    stats = CoachingStats(
        hint_count=3,
        blunder_warnings_count=2,
        blunder_avoided_count=1,
        undo_count=1,
        proxy_move_count=1,
        chance_count=1,
    )
    highlights = (
        CoachingHighlightPoint(
            move_index=12,
            kind=HighlightKind.BLUNDER_AVOIDED,
            summary_ja="ちょっと待った！で評価低下を回避しました。",
            move_usi="7g7f",
            move_ja="▲7六歩(7七)",
            score_swing_cp=520,
        ),
        CoachingHighlightPoint(
            move_index=24,
            kind=HighlightKind.CHANCE,
            summary_ja="相手の大悪手から一気に優位を広げました。",
            move_usi="8h2b+",
            move_ja="▲2二角成(8八)",
            score_swing_cp=480,
        ),
        CoachingHighlightPoint(
            move_index=45,
            kind=HighlightKind.TURNING_POINT,
            summary_ja="攻めの拠点を作って形勢を決定づけました。",
            move_usi="5e5d",
            move_ja="▲5四歩(5五)",
            score_swing_cp=350,
        ),
        CoachingHighlightPoint(
            move_index=60,
            kind=HighlightKind.GREAT_MOVE,
            summary_ja="4 件目は最大 3 件制限で表示されないことを確認します。",
            score_swing_cp=200,
        ),
    )

    preview_hits: list[int] = []
    low_hits: list[int] = []
    next_hits: list[int] = []
    dismiss_hits: list[int] = []
    home_hits: list[int] = []
    overlay.highlight_preview_requested.connect(preview_hits.append)
    overlay.rematch_low_support_requested.connect(lambda: low_hits.append(1))
    overlay.rematch_next_level_requested.connect(lambda: next_hits.append(1))
    overlay.dismiss_requested.connect(lambda: dismiss_hits.append(1))
    overlay.home_requested.connect(lambda: home_hits.append(1))

    # 応答待ち状態でコーチング終局表示
    overlay.set_review_waiting()
    overlay.show_result(
        win_res,
        human_turn=Turn.SENTE,
        move_count=67,
        persona=alice,
        game_mode=GameMode.COACHING,
        bot_strength_level=StrengthLevel.UME,
        coaching_stats=stats,
        review_highlights=highlights,
    )

    assert overlay.isVisible()
    assert overlay.is_coaching_mode is True
    assert overlay.current_result_outcome == RESULT_OUTCOME_AGENT_WIN
    assert overlay.badge_label.text() == "コーチング終局"
    assert "勝利！ 梅 BOT を撃破しました" in overlay.headline_label.text()
    assert (
        "あなた ＋ アリス・白鷺 のタッグ勝利（67手で詰み）"
        in overlay.coaching_tag_subtitle_label.text()
    )
    assert overlay.coaching_summary_section.isVisible()
    assert overlay.hint_stat_value_label.text() == "3回"
    assert overlay.blunder_stat_value_label.text() == "2回"
    assert overlay.proxy_stat_value_label.text() == "1回"
    assert not overlay.meta_card.isVisible()
    assert not overlay.normal_actions_container.isVisible()
    assert overlay.coaching_actions_container.isVisible()

    # 「MCP 感想」バッジ不在・応答待ち中も 4 操作ボタンは常時有効
    all_texts = [lbl.text() for lbl in overlay.findChildren(QLabel)]
    assert all("MCP 感想" not in text for text in all_texts)
    assert overlay.rematch_low_support_button.isEnabled()
    assert overlay.rematch_next_level_button.isEnabled()
    assert overlay.coaching_dismiss_button.isEnabled()
    assert overlay.coaching_home_button.isEnabled()
    assert overlay.rematch_next_level_button.text() == "次は「竹 BOT（中級）」に挑戦 →"

    # 3 局面リスト（最大 3 件へトリム）とクリックシグナル発火
    assert len(overlay.highlight_buttons) == 3
    assert not overlay.highlights_empty_label.isVisible()
    qtbot.mouseClick(overlay.highlight_buttons[1], Qt.MouseButton.LeftButton)
    assert preview_hits == [24]

    # プレビュー一時非表示 -> 復帰でローディング状態・総評が保持されること
    overlay.hide_for_preview()
    assert not overlay.isVisible()
    assert not overlay._loading_timer.isActive()
    overlay.reopen_from_preview()
    assert overlay.isVisible()
    assert overlay.is_review_waiting is True
    assert overlay._loading_timer.isActive()

    # 狭小幅 (700x600) でも見切れず、長文になりやすい次レベル挑戦ボタンへ十分な幅配分があること
    parent.resize(700, 600)
    qtbot.wait(20)
    assert overlay.card.width() <= parent.width()
    assert overlay.card.minimumSizeHint().width() <= parent.width()
    assert overlay.rematch_next_level_button.width() > overlay.rematch_low_support_button.width()
    assert overlay.rematch_next_level_button.toolTip().strip()

    # 0 件時は空カードを出さず控えめな案内を表示する
    overlay.show_result(
        GameResult(winner=Turn.GOTE, reason=GameEndReason.RESIGNATION),
        human_turn=Turn.SENTE,
        move_count=30,
        persona=get_preset_persona(PERSONA_ID_SEBASTIAN),
        game_mode=GameMode.COACHING,
        bot_strength_level=StrengthLevel.TAKE,
        coaching_stats=CoachingStats(),
        review_highlights=(),
    )
    assert overlay.highlight_buttons == []
    assert overlay.highlights_empty_label.isVisible()
    assert overlay.current_result_outcome == RESULT_OUTCOME_HUMAN_WIN
    assert "敗北… 竹 BOT に惜敗しました" in overlay.headline_label.text()
    assert overlay.rematch_next_level_button.text() == "次は「松 BOT（上級）」に挑戦 →"

    # 松 BOT 時は「もう一度「松 BOT（上級）」に挑戦 →」へ自然切替、引き分け表現も確認
    overlay.show_result(
        GameResult(winner=None, reason=GameEndReason.REPETITION),
        human_turn=Turn.SENTE,
        move_count=88,
        persona=get_preset_persona(PERSONA_ID_KANADE),
        game_mode=GameMode.COACHING,
        bot_strength_level=StrengthLevel.MATSU,
        coaching_stats=CoachingStats(),
        review_highlights=(),
    )
    assert "引き分け（松 BOT と熱戦）" in overlay.headline_label.text()
    assert overlay.current_result_outcome == RESULT_OUTCOME_DRAW
    assert "如月 かなで" in overlay.coaching_tag_subtitle_label.text()
    assert overlay.rematch_next_level_button.text() == "もう一度「松 BOT（上級）」に挑戦 →"
    assert "松 BOT" in overlay.rematch_next_level_button.toolTip()

    # 4 操作ボタンのシグナル発火確認
    qtbot.mouseClick(overlay.rematch_low_support_button, Qt.MouseButton.LeftButton)
    assert len(low_hits) == 1
    overlay.reopen_from_preview()
    qtbot.mouseClick(overlay.rematch_next_level_button, Qt.MouseButton.LeftButton)
    assert len(next_hits) == 1
    overlay.reopen_from_preview()
    qtbot.mouseClick(overlay.coaching_dismiss_button, Qt.MouseButton.LeftButton)
    assert len(dismiss_hits) == 1
    overlay.reopen_from_preview()
    qtbot.mouseClick(overlay.coaching_home_button, Qt.MouseButton.LeftButton)
    assert len(home_hits) == 1

    # 通常対局モードへ戻すと既存 UI が完全復元されること
    overlay.show_result(win_res, human_turn=Turn.SENTE, move_count=41, persona=alice)
    assert overlay.is_coaching_mode is False
    assert overlay.badge_label.text() == "終局"
    assert overlay.meta_card.isVisible()
    assert overlay.normal_actions_container.isVisible()
    assert not overlay.coaching_summary_section.isVisible()
    assert not overlay.coaching_highlights_section.isVisible()
    assert not overlay.coaching_actions_container.isVisible()


def test_coaching_overlay_helpers_and_tag_fallback_comments() -> None:
    """次レベル遷移・タッグ見出し・全キャラ別タッグ定型総評および QSS セレクタを検証する."""
    assert next_bot_strength_level(StrengthLevel.UME) is StrengthLevel.TAKE
    assert next_bot_strength_level(StrengthLevel.TAKE) is StrengthLevel.MATSU
    assert next_bot_strength_level(StrengthLevel.MATSU) is StrengthLevel.MATSU
    assert "竹 BOT" in format_next_level_button_text(StrengthLevel.UME)
    assert "松 BOT" in format_next_level_button_text(StrengthLevel.TAKE)
    assert "もう一度" in format_next_level_button_text(StrengthLevel.MATSU)

    win = GameResult(winner=Turn.SENTE, reason=GameEndReason.CHECKMATE)
    lose = GameResult(winner=Turn.GOTE, reason=GameEndReason.RESIGNATION)
    draw = GameResult(winner=None, reason=GameEndReason.REPETITION)

    headline, sub = format_coaching_overlay_headlines_ja(
        win,
        human_turn=Turn.SENTE,
        move_count=51,
        coach_name="アリス・白鷺",
        bot_strength_level=StrengthLevel.UME,
    )
    assert headline == "勝利！ 梅 BOT を撃破しました"
    assert sub == "あなた ＋ アリス・白鷺 のタッグ勝利（51手で詰み）"

    personas = [
        get_preset_persona(PERSONA_ID_ALICE),
        get_preset_persona(PERSONA_ID_SEBASTIAN),
        get_preset_persona(PERSONA_ID_KANADE),
        build_custom_persona(CustomPersonaConfig(display_name="カスタム師匠")),
        get_default_persona(),
        None,
    ]
    for persona in personas:
        for res in (win, lose, draw):
            coach_text = get_coaching_post_game_fallback_comment(
                persona, res, human_turn=Turn.SENTE
            )
            via_dispatcher = get_post_game_fallback_comment(
                persona, res, human_turn=Turn.SENTE, game_mode=GameMode.COACHING
            )
            normal_text = get_post_game_fallback_comment(
                persona, res, human_turn=Turn.SENTE, game_mode=GameMode.NORMAL
            )
            assert coach_text.strip()
            assert via_dispatcher == coach_text
            assert coach_text != normal_text

    # 新設 QSS セレクタとコントラスト基準確認
    qss = build_app_stylesheet()
    for selector in (
        'QLabel[labelRole="overlayTagSubtitle"]',
        'QFrame[panelRole="overlayStatsCard"]',
        'QPushButton[btnRole="reviewHighlightCard"]',
        'QPushButton[btnRole="reviewHighlightCard"]:hover',
        'QPushButton[btnRole="reviewHighlightCard"]:disabled',
        'QFrame[panelRole="previewReturnBar"]',
        'QLabel[labelRole="previewReturnTitle"]',
    ):
        assert selector in qss, f"Missing QSS selector: {selector}"
    assert "accent-primary-soft" in THEME_TOKENS
    assert "status-connected-text" in THEME_TOKENS
