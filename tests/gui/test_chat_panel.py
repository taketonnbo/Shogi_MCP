"""対話チャットパネル（文字サイズ切替・永続化）の GUI テスト."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication

from shogi_mcp.domain import ChatMessage, Participant
from shogi_mcp.gui import ChatFontSize, ChatPanel, build_app_stylesheet
from shogi_mcp.gui.chat_panel import CHAT_FONT_SIZE_SETTINGS_KEY


def _make_settings(tmp_path: Path, name: str = "chat_settings.ini") -> QSettings:
    """テスト用の独立した INI 形式 QSettings を生成する."""
    return QSettings(str(tmp_path / name), QSettings.Format.IniFormat)


def _sample_message(
    *,
    sender: Participant = Participant.AGENT,
    text: str = "よろしくお願いします。",
    move_usi: str | None = None,
) -> ChatMessage:
    return ChatMessage(
        sender=sender,
        text=text,
        timestamp=datetime(2026, 12, 19, 12, 0, 0, tzinfo=UTC),
        move_usi=move_usi,
    )


def test_chat_panel_default_font_size_is_medium_15px(qtbot: Any, tmp_path: Path) -> None:
    """未保存時の初期デフォルト文字サイズが 15px（中）であることを検証する."""
    app = QApplication.instance()
    if isinstance(app, QApplication):
        app.setStyleSheet(build_app_stylesheet())

    panel = ChatPanel(settings=_make_settings(tmp_path))
    qtbot.addWidget(panel)
    panel.show()

    assert panel.font_size is ChatFontSize.MEDIUM
    assert panel.font_size.body_px == 15
    assert panel.font_size.meta_px == 12
    assert panel.font_size_segment.property("panelRole") == "fontSizeSegment"

    for option, btn in panel.font_size_buttons.items():
        expected = "true" if option is ChatFontSize.MEDIUM else "false"
        assert btn.property("btnRole") == "fontSizeOption"
        assert btn.property("selected") == expected

    assert panel.input_edit.font().pixelSize() == 15

    panel.append_message(
        _sample_message(sender=Participant.AGENT, text="先手7六歩ですね。", move_usi="7g7f")
    )
    assert len(panel.bubbles) == 1
    bubble = panel.bubbles[0]
    assert bubble.body_label.font().pixelSize() == 15
    assert bubble.sender_label.font().pixelSize() == 12
    assert bubble.time_label.font().pixelSize() == 12
    assert bubble.move_tag_label is not None
    assert bubble.move_tag_label.font().pixelSize() == 12


def test_chat_panel_segment_buttons_update_existing_new_bubbles_and_input(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    """[小 | 中 | 大 | 特大] ボタンクリックで既存・新規吹き出しと入力欄が即時更新されること."""
    app = QApplication.instance()
    if isinstance(app, QApplication):
        app.setStyleSheet(build_app_stylesheet())

    panel = ChatPanel(settings=_make_settings(tmp_path))
    qtbot.addWidget(panel)
    panel.show()

    emitted: list[str] = []
    panel.font_size_changed.connect(emitted.append)

    panel.append_message(_sample_message(sender=Participant.HUMAN, text="よろしくお願いします！"))
    panel.append_message(
        _sample_message(sender=Participant.AGENT, text="角道を開けます。", move_usi="3c3d")
    )

    # 4 段階を順にクリックして検証（中 → 小 → 大 → 特大 → 中）
    click_order = [
        ChatFontSize.SMALL,
        ChatFontSize.LARGE,
        ChatFontSize.XLARGE,
        ChatFontSize.MEDIUM,
    ]
    for target in click_order:
        qtbot.mouseClick(panel.font_size_buttons[target], Qt.MouseButton.LeftButton)
        assert panel.font_size is target
        assert emitted[-1] == target.value

        for option, btn in panel.font_size_buttons.items():
            assert btn.property("selected") == ("true" if option is target else "false")

        assert panel.input_edit.font().pixelSize() == target.body_px
        for bubble in panel.bubbles:
            assert bubble.body_label.font().pixelSize() == target.body_px
            assert bubble.sender_label.font().pixelSize() == target.meta_px
            assert bubble.time_label.font().pixelSize() == target.meta_px
            if bubble.move_tag_label is not None:
                assert bubble.move_tag_label.font().pixelSize() == target.meta_px

    assert emitted == ["small", "large", "xlarge", "medium"]

    # 同じサイズを再クリックしても font_size_changed は再発火しない
    qtbot.mouseClick(panel.font_size_buttons[ChatFontSize.MEDIUM], Qt.MouseButton.LeftButton)
    assert emitted == ["small", "large", "xlarge", "medium"]

    # 特大へ切り替えたあとに新規追記した吹き出しにも特大サイズが自動適用される
    qtbot.mouseClick(panel.font_size_buttons[ChatFontSize.XLARGE], Qt.MouseButton.LeftButton)
    panel.append_message(
        _sample_message(sender=Participant.AGENT, text="新規メッセージ", move_usi="2g2f")
    )
    newest = panel.bubbles[-1]
    assert newest.body_label.font().pixelSize() == 20
    assert newest.sender_label.font().pixelSize() == 16
    assert newest.time_label.font().pixelSize() == 16
    assert newest.move_tag_label is not None
    assert newest.move_tag_label.font().pixelSize() == 16


def test_chat_panel_font_size_persistence_and_invalid_fallback(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    """選択した文字サイズが永続化・復元され、不正値時は MEDIUM (15px) へフォールバックすること."""
    settings_path = tmp_path / "persisted.ini"

    # 1. 保存
    panel1 = ChatPanel(settings=QSettings(str(settings_path), QSettings.Format.IniFormat))
    qtbot.addWidget(panel1)
    qtbot.mouseClick(panel1.font_size_buttons[ChatFontSize.LARGE], Qt.MouseButton.LeftButton)
    assert panel1.font_size is ChatFontSize.LARGE

    # 2. 別インスタンスで復元
    panel2 = ChatPanel(settings=QSettings(str(settings_path), QSettings.Format.IniFormat))
    qtbot.addWidget(panel2)
    assert panel2.font_size is ChatFontSize.LARGE
    assert panel2.font_size_buttons[ChatFontSize.LARGE].property("selected") == "true"
    assert panel2.font_size_buttons[ChatFontSize.MEDIUM].property("selected") == "false"
    assert panel2.input_edit.font().pixelSize() == 17

    panel2.append_message(_sample_message(text="復元後メッセージ"))
    assert panel2.bubbles[0].body_label.font().pixelSize() == 17

    # 3. 不正値フォールバック
    bad_settings = _make_settings(tmp_path, "invalid.ini")
    bad_settings.setValue(CHAT_FONT_SIZE_SETTINGS_KEY, "gigantic_invalid_size")
    bad_settings.sync()

    panel3 = ChatPanel(settings=_make_settings(tmp_path, "invalid.ini"))
    qtbot.addWidget(panel3)
    assert panel3.font_size is ChatFontSize.MEDIUM
    assert panel3.font_size_buttons[ChatFontSize.MEDIUM].property("selected") == "true"
    assert panel3.input_edit.font().pixelSize() == 15

    # Enum ユーティリティの直接テスト
    assert ChatFontSize.from_value(None) is ChatFontSize.MEDIUM
    assert ChatFontSize.from_value(123) is ChatFontSize.MEDIUM
    assert ChatFontSize.from_value(" XLARGE ") is ChatFontSize.XLARGE
    assert ChatFontSize.from_value(ChatFontSize.SMALL) is ChatFontSize.SMALL


def test_theme_stylesheet_defines_font_size_segment_five_states() -> None:
    """テーマ QSS に文字サイズセグメントと 5 状態分離が定義されていること."""
    qss = build_app_stylesheet()
    assert 'QFrame[panelRole="fontSizeSegment"]' in qss
    assert 'QPushButton[btnRole="fontSizeOption"]' in qss
    assert 'QPushButton[btnRole="fontSizeOption"]:hover' in qss
    assert 'QPushButton[btnRole="fontSizeOption"]:pressed' in qss
    assert 'QPushButton[btnRole="fontSizeOption"][selected="true"]' in qss
    assert 'QPushButton[btnRole="fontSizeOption"][selected="true"]:hover' in qss
    assert 'QPushButton[btnRole="fontSizeOption"]:disabled' in qss
