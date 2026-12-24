"""対話チャットパネル（文字サイズ切替・永続化）の GUI テスト."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QInputMethodEvent
from PySide6.QtWidgets import QApplication

from shogi_mcp.domain import ChatMessage, Participant
from shogi_mcp.gui import (
    ChatAvatarSize,
    ChatFontSize,
    ChatInputEdit,
    ChatPanel,
    build_app_stylesheet,
)
from shogi_mcp.gui.chat_panel import (
    CHAT_AVATAR_SIZE_SETTINGS_KEY,
    CHAT_FONT_SIZE_SETTINGS_KEY,
)


def _make_settings(tmp_path: Path, name: str = "chat_settings.ini") -> QSettings:
    """テスト用の独立した INI 形式 QSettings を生成する."""
    return QSettings(str(tmp_path / name), QSettings.Format.IniFormat)


def _sample_message(
    *,
    sender: Participant = Participant.AGENT,
    text: str = "よろしくお願いします。",
    move_usi: str | None = None,
    move_ja: str | None = None,
) -> ChatMessage:
    return ChatMessage(
        sender=sender,
        text=text,
        timestamp=datetime(2026, 12, 19, 12, 0, 0, tzinfo=UTC),
        move_usi=move_usi,
        move_ja=move_ja,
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
    assert panel.avatar_size is ChatAvatarSize.MEDIUM
    assert panel.avatar_size.image_px == 52
    assert panel.avatar_size.button_px == 56
    assert panel.display_settings_button.property("btnRole") == "displaySettings"
    assert panel.display_popover.property("panelRole") == "chatDisplayPopover"
    assert panel.font_size_segment.property("panelRole") == "fontSizeSegment"
    assert panel.avatar_size_segment.property("panelRole") == "avatarSizeSegment"

    for option, btn in panel.font_size_buttons.items():
        expected = "true" if option is ChatFontSize.MEDIUM else "false"
        assert btn.property("btnRole") == "fontSizeOption"
        assert btn.property("selected") == expected

    for avatar_opt, btn in panel.avatar_size_buttons.items():
        expected = "true" if avatar_opt is ChatAvatarSize.MEDIUM else "false"
        assert btn.property("btnRole") == "avatarSizeOption"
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
    assert 'QFrame[panelRole="avatarSizeSegment"]' in qss
    assert 'QFrame[panelRole="chatDisplayPopover"]' in qss
    assert 'QPushButton[btnRole="displaySettings"]' in qss
    assert 'QPushButton[btnRole="displaySettings"]:hover' in qss
    assert 'QPushButton[btnRole="displaySettings"]:pressed' in qss
    assert 'QPushButton[btnRole="displaySettings"][open="true"]' in qss
    assert 'QPushButton[btnRole="displaySettings"][open="true"]:hover' in qss
    assert 'QPushButton[btnRole="displaySettings"]:disabled' in qss
    assert 'QPushButton[btnRole="fontSizeOption"]' in qss
    assert 'QPushButton[btnRole="fontSizeOption"]:hover' in qss
    assert 'QPushButton[btnRole="fontSizeOption"]:pressed' in qss
    assert 'QPushButton[btnRole="fontSizeOption"][selected="true"]' in qss
    assert 'QPushButton[btnRole="fontSizeOption"][selected="true"]:hover' in qss
    assert 'QPushButton[btnRole="fontSizeOption"]:disabled' in qss
    assert 'QPushButton[btnRole="avatarSizeOption"]' in qss
    assert 'QPushButton[btnRole="avatarSizeOption"]:hover' in qss
    assert 'QPushButton[btnRole="avatarSizeOption"]:pressed' in qss
    assert 'QPushButton[btnRole="avatarSizeOption"][selected="true"]' in qss
    assert 'QPushButton[btnRole="avatarSizeOption"][selected="true"]:hover' in qss
    assert 'QPushButton[btnRole="avatarSizeOption"]:disabled' in qss


def test_chat_composer_multiline_enter_submit_shift_enter_newline_and_ime_guard(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    """Shift+Enter 改行・Enter 送信・空白改行のみ抑止・IME 変換中 Enter 保護を検証する."""
    panel = ChatPanel(settings=_make_settings(tmp_path, "composer_keys.ini"))
    qtbot.addWidget(panel)
    panel.show()

    assert isinstance(panel.input_edit, ChatInputEdit)
    submitted: list[str] = []
    panel.message_submitted.connect(submitted.append)

    panel.input_edit.setFocus()
    QApplication.processEvents()

    # 1. 空白・改行のみは Enter でも送信ボタンでも抑止される
    panel.input_edit.setPlainText("   \n  \n ")
    qtbot.keyClick(panel.input_edit, Qt.Key.Key_Return)
    qtbot.mouseClick(panel.send_button, Qt.MouseButton.LeftButton)
    assert submitted == []

    # 2. Shift+Enter で改行が入り送信されない
    panel.input_edit.setPlainText("1行目の感想")
    cursor = panel.input_edit.textCursor()
    cursor.movePosition(cursor.MoveOperation.End)
    panel.input_edit.setTextCursor(cursor)
    qtbot.keyClick(panel.input_edit, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    assert submitted == []
    assert panel.input_edit.toPlainText() == "1行目の感想\n"

    panel.input_edit.insertPlainText("2行目の質問")

    # 3. IME 変換未確定中の Enter では誤送信しない
    QApplication.sendEvent(panel.input_edit, QInputMethodEvent("へんかん", []))
    qtbot.keyClick(panel.input_edit, Qt.Key.Key_Return)
    assert submitted == []

    # 4. IME 変換終了後の Enter で複数行テキストが送信され、入力欄がクリアされる
    QApplication.sendEvent(panel.input_edit, QInputMethodEvent("", []))
    panel.input_edit.setPlainText("1行目の感想\n2行目の質問")
    qtbot.keyClick(panel.input_edit, Qt.Key.Key_Return)
    assert submitted == ["1行目の感想\n2行目の質問"]
    assert panel.input_edit.toPlainText() == ""


def test_chat_composer_focus_card_send_button_icon_and_font_height_scaling(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    """一体型カード・フォーカス枠線連動・送信ピルボタンアイコン・文字サイズ連動高さを検証する."""
    app = QApplication.instance()
    if isinstance(app, QApplication):
        app.setStyleSheet(build_app_stylesheet())

    panel = ChatPanel(settings=_make_settings(tmp_path, "composer_ui.ini"))
    qtbot.addWidget(panel)
    panel.show()

    assert panel.composer_frame.property("panelRole") == "chatComposer"
    assert panel.composer_divider.property("panelRole") == "chatComposerDivider"
    assert panel.composer_hint_label.property("labelRole") == "composerHint"
    assert "Shift+Enter" in panel.composer_hint_label.text()
    assert panel.send_button.property("btnRole") == "chatSend"
    assert panel.send_button.text() == "送信"
    assert not panel.send_button.icon().isNull()

    # フォーカスイン／アウトでコンポーザーカードの focused プロパティが連動すること
    panel.activateWindow()
    panel.input_edit.setFocus()
    QApplication.processEvents()
    assert panel.composer_frame.property("focused") == "true"

    panel.send_button.setFocus()
    QApplication.processEvents()
    assert panel.composer_frame.property("focused") == "false"

    # 文字サイズ変更に連動して入力欄の高さが 3 行相当で追従すること
    qtbot.mouseClick(panel.font_size_buttons[ChatFontSize.SMALL], Qt.MouseButton.LeftButton)
    small_height = panel.input_edit.height()
    qtbot.mouseClick(panel.font_size_buttons[ChatFontSize.XLARGE], Qt.MouseButton.LeftButton)
    xlarge_height = panel.input_edit.height()
    assert small_height >= 55
    assert xlarge_height > small_height


def test_theme_stylesheet_defines_composer_tokens() -> None:
    """テーマ QSS に一体型コンポーザー用スタイルが定義され旧 QLineEdit 指定が置換されていること."""
    qss = build_app_stylesheet()
    assert 'QFrame[panelRole="chatComposer"]' in qss
    assert 'QFrame[panelRole="chatComposer"][focused="true"]' in qss
    assert 'QFrame[panelRole="chatComposerDivider"]' in qss
    assert 'QLabel[labelRole="composerHint"]' in qss
    assert 'QPlainTextEdit[inputRole="chatInput"]' in qss
    assert 'QLineEdit[inputRole="chatInput"]' not in qss
    assert 'QPushButton[btnRole="chatSend"]' in qss


def test_chat_input_hides_placeholder_during_ime_preedit(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    """IME 変換未確定中（preedit）にプレースホルダーが重なって二重表示されないことを検証する."""
    panel = ChatPanel(settings=_make_settings(tmp_path, "ime_placeholder.ini"))
    qtbot.addWidget(panel)
    panel.show()

    expected_placeholder = "AI エージェントへメッセージを入力..."
    assert panel.input_edit.placeholderText() == expected_placeholder

    # IME 未確定文字列の入力中はプレースホルダーを一時非表示にする
    QApplication.sendEvent(panel.input_edit, QInputMethodEvent("こん", []))
    assert panel.input_edit.placeholderText() == ""

    # 変換終了（またはキャンセル）でプレースホルダーを復元する
    QApplication.sendEvent(panel.input_edit, QInputMethodEvent("", []))
    assert panel.input_edit.placeholderText() == expected_placeholder

    # 変換中にフォーカス喪失した場合もプレースホルダーが復元されること
    panel.activateWindow()
    panel.input_edit.setFocus()
    QApplication.processEvents()
    QApplication.sendEvent(panel.input_edit, QInputMethodEvent("テスト", []))
    assert panel.input_edit.placeholderText() == ""
    panel.send_button.setFocus()
    QApplication.processEvents()
    assert panel.input_edit.placeholderText() == expected_placeholder


def test_chat_bubble_move_tag_prefers_japanese_notation_and_falls_back_to_usi(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    """吹き出しの指し手タグは move_ja を優先表示し、未設定時は move_usi へフォールバックすること."""
    panel = ChatPanel(settings=_make_settings(tmp_path, "move_tag_ja.ini"))
    qtbot.addWidget(panel)
    panel.show()

    panel.append_message(
        _sample_message(
            sender=Participant.AGENT,
            text="角道を開けます。",
            move_usi="3c3d",
            move_ja="△3四歩(3三)",
        )
    )
    panel.append_message(
        _sample_message(
            sender=Participant.AGENT,
            text="後方互換フォールバック確認",
            move_usi="7g7f",
            move_ja=None,
        )
    )

    assert len(panel.bubbles) == 2
    assert panel.bubbles[0].move_tag_label is not None
    assert panel.bubbles[0].move_tag_label.text() == "指し手: △3四歩(3三)"
    assert panel.bubbles[1].move_tag_label is not None
    assert panel.bubbles[1].move_tag_label.text() == "指し手: 7g7f"


def test_chat_display_popover_toggle_labels_and_avatar_size_switching(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    """表示ポップアップ開閉・「アイコン」表記・3段階アイコンサイズ即時切替を検証する (#163)."""
    from shogi_mcp.application import PERSONA_ID_ALICE, get_preset_persona

    app = QApplication.instance()
    if isinstance(app, QApplication):
        app.setStyleSheet(build_app_stylesheet())

    alice = get_preset_persona(PERSONA_ID_ALICE)
    panel = ChatPanel(settings=_make_settings(tmp_path, "avatar_sizes.ini"), initial_persona=alice)
    qtbot.addWidget(panel)
    panel.resize(420, 600)
    panel.show()

    # 表示ボタンおよびポップアップ内に「アイコン」表記があり、「顔」表記が一切ないこと
    assert "表示" in panel.display_settings_button.text()
    assert "アイコン:中" in panel.display_settings_button.text()
    assert "文字:中" in panel.display_settings_button.text()
    assert "アイコン" in panel.display_settings_button.toolTip()
    assert "顔" not in panel.display_settings_button.text()
    assert "顔" not in panel.display_settings_button.toolTip()
    assert "アイコン" in panel.avatar_size_title_label.text()
    assert "顔" not in panel.avatar_size_title_label.text()
    assert "文字" in panel.font_size_title_label.text()

    # ポップアップ開閉トグルと open プロパティ連動
    assert not panel.display_popover.isVisible()
    assert panel.display_settings_button.property("open") == "false"

    qtbot.mouseClick(panel.display_settings_button, Qt.MouseButton.LeftButton)
    assert panel.display_popover.isVisible()
    assert panel.display_settings_button.property("open") == "true"

    qtbot.mouseClick(panel.display_settings_button, Qt.MouseButton.LeftButton)
    assert not panel.display_popover.isVisible()
    assert panel.display_settings_button.property("open") == "false"

    # 再度開いてアイコンサイズを 3 段階（小 36px / 中 52px / 大 72px）へ切替
    qtbot.mouseClick(panel.display_settings_button, Qt.MouseButton.LeftButton)
    assert panel.display_popover.isVisible()

    emitted: list[str] = []
    panel.avatar_size_changed.connect(emitted.append)

    panel.append_message(_sample_message(sender=Participant.AGENT, text="最初の発言ですわ。"))
    assert len(panel.agent_avatar_buttons) == 1
    assert panel.agent_avatar_buttons[0].width() == 56
    assert panel.agent_avatar_buttons[0].height() == 56
    assert panel.agent_avatar_buttons[0].iconSize().width() == 52
    assert panel.agent_avatar_buttons[0].property("avatarSize") == "medium"

    for target, expected_img, expected_btn in (
        (ChatAvatarSize.SMALL, 36, 40),
        (ChatAvatarSize.LARGE, 72, 76),
        (ChatAvatarSize.MEDIUM, 52, 56),
    ):
        qtbot.mouseClick(panel.avatar_size_buttons[target], Qt.MouseButton.LeftButton)
        assert panel.avatar_size is target
        assert emitted[-1] == target.value
        assert f"アイコン:{target.label}" in panel.display_settings_button.text()
        for opt, btn in panel.avatar_size_buttons.items():
            assert btn.property("selected") == ("true" if opt is target else "false")

        # 既存吹き出しアイコンのサイズ・iconSize・avatarSize プロパティが即時更新されること
        avatar_btn = panel.agent_avatar_buttons[0]
        assert avatar_btn.width() == expected_btn
        assert avatar_btn.height() == expected_btn
        assert avatar_btn.iconSize().width() == expected_img
        assert avatar_btn.iconSize().height() == expected_img
        assert avatar_btn.property("avatarSize") == target.value
        assert not avatar_btn.icon().isNull()

        # ヘッダー左上の丸形アイコンは省スペースのため 26px 固定であること
        assert panel.header_persona_button.iconSize().width() == 26
        assert panel.header_persona_button.iconSize().height() == 26

    assert emitted == ["small", "large", "medium"]

    # 同一サイズ再クリックでは再発火しない
    qtbot.mouseClick(panel.avatar_size_buttons[ChatAvatarSize.MEDIUM], Qt.MouseButton.LeftButton)
    assert emitted == ["small", "large", "medium"]

    # 大 (72px) へ切り替えたあとに新規追記した吹き出しへも 72/76px が適用されること
    qtbot.mouseClick(panel.avatar_size_buttons[ChatAvatarSize.LARGE], Qt.MouseButton.LeftButton)
    panel.append_message(_sample_message(sender=Participant.AGENT, text="大アイコンの新規発言。"))
    newest_btn = panel.agent_avatar_buttons[-1]
    assert newest_btn.width() == 76
    assert newest_btn.height() == 76
    assert newest_btn.iconSize().width() == 72
    assert newest_btn.property("avatarSize") == "large"

    panel.close_display_popover()
    assert not panel.display_popover.isVisible()

    # WA_NoMouseReplay・アンカー外クリック抑止・hideEvent 自動クローズを検証
    from PySide6.QtCore import QEvent, QPointF
    from PySide6.QtGui import QMouseEvent

    assert panel.display_popover.testAttribute(Qt.WidgetAttribute.WA_NoMouseReplay)
    panel.open_display_popover()
    assert panel.display_popover.isVisible()
    anchor_center_global = panel.display_settings_button.mapToGlobal(
        panel.display_settings_button.rect().center()
    )
    outside_local = panel.display_popover.mapFromGlobal(anchor_center_global)
    press_ev = QMouseEvent(
        QEvent.Type.MouseButtonPress,
        QPointF(outside_local),
        QPointF(anchor_center_global),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    panel.display_popover.mousePressEvent(press_ev)
    QApplication.processEvents()
    # イベントループを跨いだ後のリプレイ呼び出しでも再オープンしないこと
    panel._toggle_display_popover()
    assert not panel.display_popover.isVisible()
    assert panel.display_settings_button.property("open") == "false"

    # 親パネル hideEvent 時に開いているポップアップも自動クローズされること
    panel.open_display_popover()
    assert panel.display_popover.isVisible()
    panel.hide()
    QApplication.processEvents()
    assert not panel.display_popover.isVisible()
    assert panel.display_settings_button.property("open") == "false"


def test_chat_avatar_size_persistence_and_invalid_fallback(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    """選択したアイコンサイズが QSettings で永続化・復元され、不正値時は MEDIUM になること."""
    settings_path = tmp_path / "avatar_persisted.ini"

    panel1 = ChatPanel(settings=QSettings(str(settings_path), QSettings.Format.IniFormat))
    qtbot.addWidget(panel1)
    panel1.open_display_popover()
    qtbot.mouseClick(panel1.avatar_size_buttons[ChatAvatarSize.LARGE], Qt.MouseButton.LeftButton)
    assert panel1.avatar_size is ChatAvatarSize.LARGE
    panel1.close_display_popover()

    panel2 = ChatPanel(settings=QSettings(str(settings_path), QSettings.Format.IniFormat))
    qtbot.addWidget(panel2)
    assert panel2.avatar_size is ChatAvatarSize.LARGE
    assert panel2.avatar_size_buttons[ChatAvatarSize.LARGE].property("selected") == "true"
    assert panel2.avatar_size_buttons[ChatAvatarSize.MEDIUM].property("selected") == "false"
    panel2.append_message(_sample_message(sender=Participant.AGENT, text="復元テスト"))
    assert panel2.agent_avatar_buttons[0].width() == 76
    assert panel2.agent_avatar_buttons[0].iconSize().width() == 72

    # 不正値フォールバック
    bad_settings = _make_settings(tmp_path, "avatar_invalid.ini")
    bad_settings.setValue(CHAT_AVATAR_SIZE_SETTINGS_KEY, "huge_unknown")
    bad_settings.sync()
    panel3 = ChatPanel(settings=_make_settings(tmp_path, "avatar_invalid.ini"))
    qtbot.addWidget(panel3)
    assert panel3.avatar_size is ChatAvatarSize.MEDIUM
    assert panel3.avatar_size_buttons[ChatAvatarSize.MEDIUM].property("selected") == "true"

    assert ChatAvatarSize.from_value(None) is ChatAvatarSize.MEDIUM
    assert ChatAvatarSize.from_value(999) is ChatAvatarSize.MEDIUM
    assert ChatAvatarSize.from_value(" SMALL ") is ChatAvatarSize.SMALL
    assert ChatAvatarSize.from_value(ChatAvatarSize.LARGE) is ChatAvatarSize.LARGE


def test_chat_panel_narrow_width_with_large_avatar_prevents_overflow(
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """狭小画面（960px 相当・300px チャット幅）＋大アイコン (72px) でも見切れ・横溢れがないこと."""
    from shogi_mcp.application import (
        PERSONA_ID_SEBASTIAN,
        GameApplicationService,
        get_preset_persona,
    )
    from shogi_mcp.gui import ShogiMainWindow
    from shogi_mcp.gui import chat_panel as chat_panel_mod

    # ShogiMainWindow が生成する ChatPanel の QSettings を tmp_path INI へ隔離し実環境を汚染しない
    isolated_ini = tmp_path / "window_narrow.ini"
    monkeypatch.setattr(
        chat_panel_mod,
        "QSettings",
        lambda *_args, **_kwargs: QSettings(str(isolated_ini), QSettings.Format.IniFormat),
    )

    app = QApplication.instance()
    if isinstance(app, QApplication):
        app.setStyleSheet(build_app_stylesheet())

    sebastian = get_preset_persona(PERSONA_ID_SEBASTIAN)
    service = GameApplicationService(initial_persona=sebastian)
    window = ShogiMainWindow(service)
    qtbot.addWidget(window)
    window.resize(960, 700)
    window.show_game_view()
    window.show()
    QApplication.processEvents()

    panel = window.chat_panel
    panel.set_avatar_size(ChatAvatarSize.LARGE)
    panel.append_message(
        _sample_message(
            sender=Participant.AGENT,
            text="失礼を承知で申し上げますが、その一手は急ぎすぎでございます。守りの要が空いておりますよ。",
            move_usi="3c3d",
            move_ja="△3四歩(3三)",
        )
    )
    QApplication.processEvents()

    assert panel.minimumSizeHint().width() <= panel.width()
    assert panel.header_persona_button.text() != ""
    assert panel.display_settings_button.isVisible()
    # AI 行（アイコン 76px + 余白 + バブル最大幅）がビューポート幅を超過しないこと
    viewport_w = panel._scroll.viewport().width()
    assert panel.bubbles[-1].maximumWidth() + ChatAvatarSize.LARGE.button_px <= viewport_w

    # さらに狭い 300px パネル単体でも破綻せず、表示ボタンがコンパクト表記へ縮退すること
    narrow = ChatPanel(
        settings=_make_settings(tmp_path, "narrow.ini"),
        initial_persona=sebastian,
    )
    narrow.setStyleSheet(build_app_stylesheet())
    qtbot.addWidget(narrow)
    narrow.resize(300, 500)
    narrow.show()
    narrow.set_avatar_size(ChatAvatarSize.LARGE)
    narrow.append_message(_sample_message(sender=Participant.AGENT, text="狭小幅の折り返し確認"))
    QApplication.processEvents()
    assert narrow.minimumSizeHint().width() <= 300
    assert narrow.display_settings_button.text() == "表示 ▾"
    assert narrow.bubbles[0].maximumWidth() + ChatAvatarSize.LARGE.button_px <= (
        narrow._scroll.viewport().width()
    )


def test_chat_panel_preserves_past_bubble_expressions_and_syncs_latest_to_header_and_komadai(
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """過去発言の表情固定保持・サイズ/キャラ変更時の維持・ヘッダー＆相手駒台最新表情連動を検証."""
    from shogi_mcp.application import (
        PERSONA_ID_ALICE,
        PERSONA_ID_KANADE,
        GameApplicationService,
        get_preset_persona,
    )
    from shogi_mcp.domain import PersonaExpression, Turn
    from shogi_mcp.gui import ShogiMainWindow
    from shogi_mcp.gui import chat_panel as chat_panel_mod

    isolated_ini = tmp_path / "expr_sync.ini"
    monkeypatch.setattr(
        chat_panel_mod,
        "QSettings",
        lambda *_args, **_kwargs: QSettings(str(isolated_ini), QSettings.Format.IniFormat),
    )

    alice = get_preset_persona(PERSONA_ID_ALICE)
    panel = ChatPanel(settings=_make_settings(tmp_path, "expr_panel.ini"), initial_persona=alice)
    qtbot.addWidget(panel)
    panel.show()

    latest_events: list[str] = []
    panel.latest_expression_changed.connect(latest_events.append)

    def _latest(target: ChatPanel) -> PersonaExpression:
        return target.latest_agent_expression

    # 未発言時は normal
    assert _latest(panel) is PersonaExpression.NORMAL
    assert panel.header_persona_button.property("expression") == "normal"

    # 4 表情を連続受信: 各吹き出しが自身の表情を固定保持し、ヘッダーのみ最新表情へ追従
    sequence = [
        (PersonaExpression.NORMAL, "さあ始めますわ。"),
        (PersonaExpression.SMUG, "ふふっ、王手ですわ。"),
        (PersonaExpression.SURPRISED, "……っ、その手は予想外ですわね。"),
        (PersonaExpression.FRUSTRATED, "くっ……次は本気ですわよ！"),
    ]
    for expr, text in sequence:
        panel.append_message(
            ChatMessage(
                sender=Participant.AGENT,
                text=text,
                timestamp=datetime(2026, 12, 21, 12, 0, 0, tzinfo=UTC),
                expression=expr,
            )
        )
        assert panel.latest_agent_expression is expr
        assert panel.header_persona_button.property("expression") == expr.value

    assert latest_events == ["smug", "surprised", "frustrated"]
    assert panel.agent_avatar_expressions == (
        PersonaExpression.NORMAL,
        PersonaExpression.SMUG,
        PersonaExpression.SURPRISED,
        PersonaExpression.FRUSTRATED,
    )
    assert [btn.property("expression") for btn in panel.agent_avatar_buttons] == [
        "normal",
        "smug",
        "surprised",
        "frustrated",
    ]

    # 異なる表情の吹き出しアイコンは実際に異なる画像ピクセルを描画していること
    img_normal = panel.agent_avatar_buttons[0].icon().pixmap(52, 52).toImage()
    img_smug = panel.agent_avatar_buttons[1].icon().pixmap(52, 52).toImage()
    img_surprised = panel.agent_avatar_buttons[2].icon().pixmap(52, 52).toImage()
    assert img_normal != img_smug
    assert img_smug != img_surprised

    # アイコンサイズを小 (36px) / 大 (72px) へ変更しても各吹き出しの表情は固定維持されること
    for target_size in (ChatAvatarSize.SMALL, ChatAvatarSize.LARGE, ChatAvatarSize.MEDIUM):
        panel.set_avatar_size(target_size)
        assert panel.agent_avatar_expressions == (
            PersonaExpression.NORMAL,
            PersonaExpression.SMUG,
            PersonaExpression.SURPRISED,
            PersonaExpression.FRUSTRATED,
        )
        assert [btn.property("expression") for btn in panel.agent_avatar_buttons] == [
            "normal",
            "smug",
            "surprised",
            "frustrated",
        ]
        assert all(
            btn.iconSize().width() == target_size.image_px for btn in panel.agent_avatar_buttons
        )

    # キャラ切替しても各吹き出しの表情は保持され、ヘッダーは最新表情 (frustrated) を維持
    kanade = get_preset_persona(PERSONA_ID_KANADE)
    panel.set_persona(kanade)
    assert panel.agent_avatar_expressions == (
        PersonaExpression.NORMAL,
        PersonaExpression.SMUG,
        PersonaExpression.SURPRISED,
        PersonaExpression.FRUSTRATED,
    )
    assert _latest(panel) is PersonaExpression.FRUSTRATED
    assert panel.header_persona_button.property("expression") == "frustrated"

    # 履歴クリア（新規対局相当）でヘッダー最新表情が normal へ戻ること
    panel.set_messages(())
    assert _latest(panel) is PersonaExpression.NORMAL
    assert panel.header_persona_button.property("expression") == "normal"

    # ShogiMainWindow 統合: 相手駒台 (20px) が最新 AI 表情へ同期し新規対局で normal へ戻る
    svc = GameApplicationService(initial_human_turn=Turn.SENTE, initial_persona=alice)
    win = ShogiMainWindow(svc)
    qtbot.addWidget(win)
    win.show_game_view()
    win.show()
    QApplication.processEvents()

    assert win.agent_captured_widget.persona_avatar_button.property("expression") == "normal"
    assert win.agent_captured_widget.persona_avatar_button.iconSize().width() == 20

    svc.send_chat(Participant.AGENT, "ふふっ、お見通しですわ。", expression="smug")
    qtbot.waitUntil(
        lambda: win.agent_captured_widget.persona_avatar_button.property("expression") == "smug",
        timeout=3000,
    )
    assert _latest(win.chat_panel) is PersonaExpression.SMUG
    assert win.chat_panel.header_persona_button.property("expression") == "smug"

    # 新規対局開始でヘッダー・相手駒台ともに normal へ戻る
    svc.start_new_game(human_turn=Turn.SENTE, force=True)
    qtbot.waitUntil(
        lambda: win.agent_captured_widget.persona_avatar_button.property("expression") == "normal",
        timeout=3000,
    )
    assert _latest(win.chat_panel) is PersonaExpression.NORMAL


def test_chat_panel_bubble_and_header_match_badge_and_face_zoom_options(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    """吹き出し(36/52/72px)とヘッダー(26px)が顔寄りズーム＋バッジ＋リング仕様通り描画されること."""
    from PySide6.QtCore import QSize

    from shogi_mcp.application import PERSONA_ID_ALICE, PERSONA_ID_KANADE, get_preset_persona
    from shogi_mcp.domain import PersonaExpression
    from shogi_mcp.gui import PersonaAssetLoader

    alice = get_preset_persona(PERSONA_ID_ALICE)
    kanade = get_preset_persona(PERSONA_ID_KANADE)
    ref_loader = PersonaAssetLoader()

    panel = ChatPanel(
        settings=_make_settings(tmp_path, "badge_verify.ini"),
        initial_persona=alice,
    )
    qtbot.addWidget(panel)
    panel.show()

    # 1. smug → surprised 連続追加後も 1 件目の吹き出し画像・表情が上書きされない
    panel.append_message(
        ChatMessage(
            sender=Participant.AGENT,
            text="お見事ですわ。",
            timestamp=datetime(2026, 12, 24, 12, 0, 0, tzinfo=UTC),
            expression=PersonaExpression.SMUG,
        )
    )
    first_smug_img = panel.agent_avatar_buttons[0].icon().pixmap(QSize(52, 52), 2.0).toImage()
    expected_smug_52 = ref_loader.load_avatar_pixmap(
        alice,
        diameter=52,
        expression=PersonaExpression.SMUG,
        face_zoom=True,
        expression_ring=False,
        show_expression_badge=True,
    ).toImage()
    assert first_smug_img == expected_smug_52

    panel.append_message(
        ChatMessage(
            sender=Participant.AGENT,
            text="えっ、その手は！",
            timestamp=datetime(2026, 12, 24, 12, 0, 5, tzinfo=UTC),
            expression=PersonaExpression.SURPRISED,
        )
    )
    assert panel.agent_avatar_buttons[0].property("expression") == "smug"
    assert (
        panel.agent_avatar_buttons[0].icon().pixmap(QSize(52, 52), 2.0).toImage() == first_smug_img
    )
    assert panel.header_persona_button.property("expression") == "surprised"
    expected_header = ref_loader.load_avatar_pixmap(
        alice,
        diameter=26,
        expression=PersonaExpression.SURPRISED,
        face_zoom=True,
        expression_ring=True,
        show_expression_badge=True,
    ).toImage()
    assert (
        panel.header_persona_button.icon().pixmap(QSize(26, 26), 2.0).toImage() == expected_header
    )

    # 2. スコープ外のテキスト感情ラベルが吹き出し内に含まれないこと
    for bubble in panel.bubbles:
        for forbidden_label in ("得意", "驚き", "悔しさ"):
            assert forbidden_label not in bubble.sender_label.text()

    # 3. アイコンサイズ変更 (小 36px / 中 52px / 大 72px) でも各発言のバッジ＋顔ズームを維持
    for target_size in (ChatAvatarSize.SMALL, ChatAvatarSize.LARGE, ChatAvatarSize.MEDIUM):
        panel.set_avatar_size(target_size)
        d = target_size.image_px
        expected_first = ref_loader.load_avatar_pixmap(
            alice,
            diameter=d,
            expression=PersonaExpression.SMUG,
            face_zoom=True,
            expression_ring=False,
            show_expression_badge=True,
        ).toImage()
        expected_second = ref_loader.load_avatar_pixmap(
            alice,
            diameter=d,
            expression=PersonaExpression.SURPRISED,
            face_zoom=True,
            expression_ring=False,
            show_expression_badge=True,
        ).toImage()
        assert (
            panel.agent_avatar_buttons[0].icon().pixmap(QSize(d, d), 2.0).toImage()
            == expected_first
        )
        assert (
            panel.agent_avatar_buttons[1].icon().pixmap(QSize(d, d), 2.0).toImage()
            == expected_second
        )

    # 4. キャラ切替時も各過去吹き出しの表情・バッジを維持したまま新キャラ画像へ再適用
    panel.set_persona(kanade)
    expected_kanade_smug = ref_loader.load_avatar_pixmap(
        kanade,
        diameter=52,
        expression=PersonaExpression.SMUG,
        face_zoom=True,
        expression_ring=False,
        show_expression_badge=True,
    ).toImage()
    assert (
        panel.agent_avatar_buttons[0].icon().pixmap(QSize(52, 52), 2.0).toImage()
        == expected_kanade_smug
    )
    assert panel.agent_avatar_buttons[0].property("expression") == "smug"
    assert panel.header_persona_button.property("expression") == "surprised"
