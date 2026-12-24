"""キャラクター選択 UI・カスタム立ち絵丸形トリミング・ホーム統合の GUI テスト (#63)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QLabel, QLineEdit, QPlainTextEdit, QPushButton, QWidget

from shogi_mcp.application import (
    PERSONA_ID_ALICE,
    PERSONA_ID_CUSTOM,
    PERSONA_ID_DEFAULT,
    PERSONA_ID_KANADE,
    PERSONA_ID_SEBASTIAN,
    AvatarCropRect,
    CustomPersonaConfig,
    GameApplicationService,
    PersonaSettings,
    PersonaSettingsStore,
    get_preset_persona,
    list_preset_personas,
)
from shogi_mcp.domain import Turn
from shogi_mcp.gui import (
    AvatarCropDialog,
    NewGameDialog,
    PersonaAssetLoader,
    PersonaSelectorWidget,
    ShogiMainWindow,
    qimage_to_png_bytes,
)


def _collect_all_visible_text(root: QWidget) -> str:
    """配下のラベル・ボタン・入力欄から UI 上の文字列をすべて収集する."""
    chunks: list[str] = []
    for label in root.findChildren(QLabel):
        chunks.append(label.text())
    for btn in root.findChildren(QPushButton):
        chunks.append(btn.text())
        chunks.append(btn.toolTip())
    for edit in root.findChildren(QLineEdit):
        chunks.append(edit.text())
        chunks.append(edit.placeholderText())
    for plain in root.findChildren(QPlainTextEdit):
        chunks.append(plain.toPlainText())
        chunks.append(plain.placeholderText())
    return "\n".join(chunks)


def _create_sample_standing_image(path: Path, width: int = 300, height: int = 400) -> QImage:
    """位置差分を判定しやすい 2 色グラデーション風のテスト立ち絵 PNG を生成する."""
    img = QImage(width, height, QImage.Format.Format_ARGB32)
    img.fill(QColor(220, 180, 140))
    for y in range(height // 2):
        for x in range(width):
            img.setPixelColor(x, y, QColor(80, 140, 210))
    for y in range(height // 2, height):
        for x in range(width):
            img.setPixelColor(x, y, QColor(190, 90, 80))
    assert img.save(str(path))
    return img


def test_persona_selector_switches_five_modes_and_hides_internal_prompts(
    qtbot: Any,
) -> None:
    """5 択切替・確定紹介文表示・内部プロンプトおよび「プリセット」文言非露出を検証する."""
    selector = PersonaSelectorWidget()
    qtbot.addWidget(selector)
    selector.show()

    presets = list_preset_personas()
    for preset in presets:
        qtbot.mouseClick(selector.persona_buttons[preset.persona_id], Qt.MouseButton.LeftButton)
        assert selector.settings.selected_persona_id == preset.persona_id
        assert selector.detail_stack.currentWidget() is selector.info_page
        assert selector.detail_name_label.text() == preset.display_name
        assert selector.detail_subtitle_label.text() == preset.subtitle
        assert selector.detail_profile_label.text() == preset.profile_text

        all_text = _collect_all_visible_text(selector)
        assert "プリセット" not in all_text
        assert preset.instruction_prompt not in all_text
        assert "わたくし" not in all_text

    # 標準モード
    qtbot.mouseClick(selector.persona_buttons[PERSONA_ID_DEFAULT], Qt.MouseButton.LeftButton)
    assert selector.settings.selected_persona_id == PERSONA_ID_DEFAULT
    assert selector.detail_stack.currentWidget() is selector.info_page
    assert "プリセット" not in _collect_all_visible_text(selector)

    # カスタムモード
    qtbot.mouseClick(selector.persona_buttons[PERSONA_ID_CUSTOM], Qt.MouseButton.LeftButton)
    assert selector.settings.selected_persona_id == PERSONA_ID_CUSTOM
    assert selector.detail_stack.currentWidget() is selector.custom_page
    assert not selector.adjust_crop_button.isEnabled()
    assert "プリセット" not in _collect_all_visible_text(selector)


def test_avatar_crop_dialog_pan_zoom_clamp_export_and_cancel(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    """丸形トリミングの移動・ズーム・クランプ・透過円形出力・キャンセル非破壊を検証する."""
    img_path = tmp_path / "standing.png"
    src_img = _create_sample_standing_image(img_path)

    dialog = AvatarCropDialog(src_img, output_size=256)
    qtbot.addWidget(dialog)
    dialog.show()

    # ズーム 2.0x へ変更し大きくドラッグしても [-1.0, 1.0] に安全クランプされる
    dialog.zoom_slider.setValue(200)
    assert dialog.current_crop.zoom == 2.0
    assert dialog.zoom_value_label.text() == "2.00x"

    dialog.canvas.pan_by_pixels(5000.0, 5000.0)
    assert dialog.current_crop.offset_x == -1.0
    assert dialog.current_crop.offset_y == -1.0
    top_cropped = dialog.canvas.render_cropped_avatar(output_size=256)

    dialog.canvas.pan_by_pixels(-9000.0, -9000.0)
    assert dialog.current_crop.offset_x == 1.0
    assert dialog.current_crop.offset_y == 1.0
    bottom_cropped = dialog.canvas.render_cropped_avatar(output_size=256)

    # 上端クロップ（青系）と下端クロップ（赤系）で中心画素が異なること
    assert top_cropped.pixelColor(128, 128) != bottom_cropped.pixelColor(128, 128)

    # リセットボタンで初期位置へ戻る
    qtbot.mouseClick(dialog.reset_button, Qt.MouseButton.LeftButton)
    assert dialog.current_crop == AvatarCropRect(offset_x=0.0, offset_y=0.0, zoom=1.0)

    # キャンセル時は cropped_avatar_image が None のまま
    qtbot.mouseClick(dialog.cancel_button, Qt.MouseButton.LeftButton)
    assert dialog.cropped_avatar_image is None

    # 決定時は 256x256 透過円形 PNG 向け QImage が生成される（四隅透明・中央不透明）
    dialog2 = AvatarCropDialog(
        src_img, initial_crop=AvatarCropRect(0.2, -0.5, 1.8), output_size=256
    )
    qtbot.addWidget(dialog2)
    qtbot.mouseClick(dialog2.confirm_button, Qt.MouseButton.LeftButton)
    exported = dialog2.cropped_avatar_image
    assert exported is not None
    assert exported.width() == 256
    assert exported.height() == 256
    assert exported.pixelColor(0, 0).alpha() == 0
    assert exported.pixelColor(255, 255).alpha() == 0
    assert exported.pixelColor(128, 128).alpha() == 255


def test_custom_standing_image_picker_and_persistence_roundtrip(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    """カスタム立ち絵選択→トリミング→永続化→再起動復元がホーム画面とサービスへ同期すること."""
    store = PersonaSettingsStore(base_dir=tmp_path / "appdata")
    sample_path = tmp_path / "my_character.png"
    _create_sample_standing_image(sample_path)

    crop_invocations: list[AvatarCropRect] = []

    def fake_crop_runner(
        _parent: QWidget,
        source_image: QImage,
        initial_crop: AvatarCropRect,
    ) -> tuple[AvatarCropRect, QImage] | None:
        crop_invocations.append(initial_crop)
        dlg = AvatarCropDialog(source_image, initial_crop=AvatarCropRect(0.1, -0.4, 1.6))
        qtbot.addWidget(dlg)
        qtbot.mouseClick(dlg.confirm_button, Qt.MouseButton.LeftButton)
        assert dlg.cropped_avatar_image is not None
        return (dlg.current_crop, dlg.cropped_avatar_image)

    service = GameApplicationService()
    window = ShogiMainWindow(service, persona_store=store)
    qtbot.addWidget(window)
    window.show()

    selector = window.home_view.persona_selector
    selector._image_file_picker = lambda _parent: str(sample_path)
    selector._crop_dialog_runner = fake_crop_runner

    # カスタムを選択して編集ダイアログで名前・紹介文・立ち絵を設定・保存
    window.home_view.go_to_step(1)
    qtbot.mouseClick(selector.persona_buttons[PERSONA_ID_CUSTOM], Qt.MouseButton.LeftButton)
    dlg = selector.create_custom_persona_dialog()
    qtbot.addWidget(dlg)
    dlg.name_edit.setText("将棋の魔女")
    dlg.profile_edit.setPlainText("不思議な言い回しでヒントをくれる魔女。")
    qtbot.mouseClick(dlg.select_standing_button, Qt.MouseButton.LeftButton)

    assert len(crop_invocations) == 1
    assert dlg.adjust_crop_button.isEnabled()
    qtbot.mouseClick(dlg.save_button, Qt.MouseButton.LeftButton)
    selector._asset_loader.clear_cache()
    selector.set_settings(dlg.result_settings, emit=True)

    # サービスおよび永続化ストアへ即時反映されていること
    active = service.get_persona()
    assert active.persona_id == PERSONA_ID_CUSTOM
    assert active.display_name == "将棋の魔女"
    assert active.standing_image_path is not None and Path(active.standing_image_path).is_file()
    assert active.avatar_image_path is not None and Path(active.avatar_image_path).is_file()

    reloaded = store.load()
    assert reloaded.selected_persona_id == PERSONA_ID_CUSTOM
    assert reloaded.custom.display_name == "将棋の魔女"
    assert reloaded.custom.crop == AvatarCropRect(0.1, -0.4, 1.6)

    # アプリ再起動相当: 新サービス＋新ウィンドウで同じカスタムキャラクターが復元される
    restarted_service = GameApplicationService(initial_persona=store.resolve_active_persona())
    restarted_window = ShogiMainWindow(restarted_service, persona_store=store)
    qtbot.addWidget(restarted_window)
    assert restarted_window.persona_settings.selected_persona_id == PERSONA_ID_CUSTOM
    assert (
        restarted_window.home_view.persona_selector.gallery_custom_name_label.text() == "将棋の魔女"
    )
    restarted_dlg = restarted_window.home_view.persona_selector.create_custom_persona_dialog()
    qtbot.addWidget(restarted_dlg)
    assert restarted_dlg.name_edit.text() == "将棋の魔女"
    assert restarted_dlg.adjust_crop_button.isEnabled()

    # 破損・読込不可ファイル選択時は既存画像を破壊せずエラーを表示する
    bad_file = tmp_path / "broken.png"
    bad_file.write_bytes(b"not-a-valid-png")
    selector._image_file_picker = lambda _parent: str(bad_file)
    bad_dlg = selector.create_custom_persona_dialog()
    qtbot.addWidget(bad_dlg)
    bad_dlg.show()
    qtbot.mouseClick(bad_dlg.select_standing_button, Qt.MouseButton.LeftButton)
    assert bad_dlg.error_label.isVisible()
    assert selector.settings.custom.standing_image_path == active.standing_image_path


def test_bridge_persona_changed_and_new_game_dialog_integration(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    """GameSignalBridge.persona_changed 同期と NewGameDialog のキャラ選択連動を検証する."""
    store = PersonaSettingsStore(base_dir=tmp_path / "appdata2")
    service = GameApplicationService()
    window = ShogiMainWindow(service, persona_store=store)
    qtbot.addWidget(window)
    window.show()

    # サービス側からの set_persona がブリッジ経由でホーム選択へ同期される
    kanade = get_preset_persona(PERSONA_ID_KANADE)
    service.set_persona(kanade)
    qtbot.waitUntil(
        lambda: window.home_view.persona_settings.selected_persona_id == PERSONA_ID_KANADE,
        timeout=3000,
    )
    assert window.persona_settings.selected_persona_id == PERSONA_ID_KANADE

    # NewGameDialog で手番とキャラクター（セバスチャン）を変更して確定できる
    dlg = NewGameDialog(
        default_turn=Turn.SENTE,
        initial_persona_settings=PersonaSettings(selected_persona_id=PERSONA_ID_ALICE),
        persona_store=store,
        asset_loader=PersonaAssetLoader(),
    )
    qtbot.addWidget(dlg)
    dlg.gote_radio.setChecked(True)
    qtbot.mouseClick(
        dlg.persona_selector.persona_buttons[PERSONA_ID_SEBASTIAN],
        Qt.MouseButton.LeftButton,
    )
    assert dlg.selected_human_turn is Turn.GOTE
    assert dlg.selected_persona_settings.selected_persona_id == PERSONA_ID_SEBASTIAN
    assert "プリセット" not in _collect_all_visible_text(dlg)


def test_new_persona_gui_modules_do_not_hardcode_hex_colors() -> None:
    """theme.py 以外のキャラクター UI モジュールに Hex カラー直書きがないこと."""
    gui_dir = Path(__file__).resolve().parents[2] / "src" / "shogi_mcp" / "gui"
    hex_pattern = re.compile(r"#[0-9A-Fa-f]{6}\b")
    for name in (
        "persona_assets.py",
        "avatar_crop_dialog.py",
        "custom_persona_dialog.py",
        "persona_selector_widget.py",
        "persona_profile_dialog.py",
    ):
        content = (gui_dir / name).read_text(encoding="utf-8")
        assert hex_pattern.search(content) is None, f"{name} に Hex カラー直書きが見つかりました"


def test_custom_text_editing_survives_bridge_echo_and_empty_name_restarts(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    """カスタム名空欄化・紹介文の末尾改行が persona_changed エコーで破壊されないこと."""
    store = PersonaSettingsStore(base_dir=tmp_path / "echo_store")
    service = GameApplicationService()
    window = ShogiMainWindow(service, persona_store=store)
    qtbot.addWidget(window)
    window.show()

    window.home_view.go_to_step(1)
    selector = window.home_view.persona_selector
    qtbot.mouseClick(selector.persona_buttons[PERSONA_ID_CUSTOM], Qt.MouseButton.LeftButton)

    # 編集ダイアログ内で名前を空欄化し、紹介文へ末尾改行を入力して保存しても保持されること
    dlg = selector.create_custom_persona_dialog()
    qtbot.addWidget(dlg)
    dlg.name_edit.setText("一時名")
    qtbot.wait(30)
    dlg.name_edit.clear()
    qtbot.wait(30)
    assert dlg.name_edit.text() == ""

    dlg.profile_edit.setPlainText("1行目\n")
    qtbot.wait(30)
    assert dlg.profile_edit.toPlainText() == "1行目\n"
    qtbot.mouseClick(dlg.save_button, Qt.MouseButton.LeftButton)
    selector.set_settings(dlg.result_settings, emit=True)
    qtbot.wait(30)

    # 空名のまま再起動相当の復元を行っても "カスタムキャラクター" で入力欄が上書きされないこと
    restarted_service = GameApplicationService(initial_persona=store.resolve_active_persona())
    restarted_window = ShogiMainWindow(restarted_service, persona_store=store)
    qtbot.addWidget(restarted_window)
    restarted_dlg = restarted_window.home_view.persona_selector.create_custom_persona_dialog()
    qtbot.addWidget(restarted_dlg)
    assert restarted_dlg.name_edit.text() == ""
    assert restarted_dlg.profile_edit.toPlainText() == "1行目\n"


def test_new_game_dialog_cancel_preserves_disk_images_and_readjust_crop_works(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    """NewGameDialog キャンセル時にディスク上の既存立ち絵・アイコンを一切破壊しないこと."""
    store = PersonaSettingsStore(base_dir=tmp_path / "cancel_store")
    first_jpg = tmp_path / "first.jpg"
    img1 = _create_sample_standing_image(tmp_path / "tmp1.png", width=240, height=320)
    assert img1.save(str(first_jpg))
    second_png = tmp_path / "second.png"
    _create_sample_standing_image(second_png, width=200, height=200)

    # 事前にカスタム立ち絵 (.jpg) と丸形アイコン (.png) を保存
    saved_standing = store.import_custom_standing_image(first_jpg)
    dlg_init = AvatarCropDialog(QImage(str(saved_standing)), output_size=128)
    qtbot.addWidget(dlg_init)
    qtbot.mouseClick(dlg_init.confirm_button, Qt.MouseButton.LeftButton)
    assert dlg_init.cropped_avatar_image is not None
    saved_avatar = store.save_custom_avatar_bytes(
        qimage_to_png_bytes(dlg_init.cropped_avatar_image)
    )
    initial_settings = PersonaSettings(
        selected_persona_id=PERSONA_ID_CUSTOM,
        custom=CustomPersonaConfig(
            display_name="既存キャラ",
            profile_text="元の紹介文",
            standing_image_path=str(saved_standing),
            avatar_image_path=str(saved_avatar),
            crop=AvatarCropRect(0.0, 0.0, 1.0),
        ),
    )
    store.save(initial_settings)
    orig_standing_bytes = saved_standing.read_bytes()
    orig_avatar_bytes = saved_avatar.read_bytes()

    # NewGameDialog で別拡張子画像を選択＋トリミング決定したあと「キャンセル」を押す
    dlg = NewGameDialog(
        default_turn=Turn.SENTE,
        initial_persona_settings=initial_settings,
        persona_store=store,
        asset_loader=PersonaAssetLoader(),
    )
    qtbot.addWidget(dlg)

    def _confirm_crop(
        _parent: QWidget,
        src: QImage,
        _init: AvatarCropRect,
    ) -> tuple[AvatarCropRect, QImage] | None:
        cd = AvatarCropDialog(src, initial_crop=AvatarCropRect(0.5, 0.5, 2.2), output_size=128)
        qtbot.addWidget(cd)
        qtbot.mouseClick(cd.confirm_button, Qt.MouseButton.LeftButton)
        assert cd.cropped_avatar_image is not None
        return (cd.current_crop, cd.cropped_avatar_image)

    dlg.persona_selector._image_file_picker = lambda _parent: str(second_png)
    dlg.persona_selector._crop_dialog_runner = _confirm_crop
    qtbot.mouseClick(dlg.persona_selector.select_standing_button, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(dlg.cancel_button, Qt.MouseButton.LeftButton)

    # ディスク上の既存 .jpg / .png が一切上書き・削除されていないこと
    assert saved_standing.is_file()
    assert saved_standing.read_bytes() == orig_standing_bytes
    assert saved_avatar.read_bytes() == orig_avatar_bytes
    assert not (store.custom_assets_dir / "custom_standing.png").exists()

    # 未対応拡張子はトリミングダイアログを起動せずエラー表示で拒否すること
    bad_txt = tmp_path / "readme.txt"
    bad_txt.write_text("hello", encoding="utf-8")
    crop_called = False

    def _should_not_run(
        _parent: QWidget,
        _src: QImage,
        _init: AvatarCropRect,
    ) -> tuple[AvatarCropRect, QImage] | None:
        nonlocal crop_called
        crop_called = True
        return None

    selector = PersonaSelectorWidget(
        initial_settings=initial_settings,
        persona_store=store,
        image_file_picker=lambda _parent: str(bad_txt),
        crop_dialog_runner=_should_not_run,
    )
    qtbot.addWidget(selector)
    selector.show()
    qtbot.mouseClick(selector.select_standing_button, Qt.MouseButton.LeftButton)
    assert not crop_called
    assert selector.custom_error_label.isVisible()

    # 「アイコン位置を調整」ボタンから既存立ち絵の再トリミングが成功すること
    selector._crop_dialog_runner = _confirm_crop
    qtbot.mouseClick(selector.adjust_crop_button, Qt.MouseButton.LeftButton)
    assert selector.settings.custom.crop == AvatarCropRect(0.5, 0.5, 2.2)


def test_same_extension_image_replacement_in_new_game_dialog_refreshes_home_view(
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """同一拡張子(.png)かつ同一クロップ値で立ち絵を差し替えた場合もホーム画像と通知が更新されること."""
    store = PersonaSettingsStore(base_dir=tmp_path / "replace_store")
    blue_png = tmp_path / "blue.png"
    red_png = tmp_path / "red.png"
    blue_img = QImage(200, 200, QImage.Format.Format_ARGB32)
    blue_img.fill(QColor(0, 0, 255))
    assert blue_img.save(str(blue_png))
    red_img = QImage(200, 200, QImage.Format.Format_ARGB32)
    red_img.fill(QColor(255, 0, 0))
    assert red_img.save(str(red_png))

    saved_standing = store.import_custom_standing_image(blue_png)
    saved_avatar = store.save_custom_avatar_bytes(qimage_to_png_bytes(blue_img))
    initial = PersonaSettings(
        selected_persona_id=PERSONA_ID_CUSTOM,
        custom=CustomPersonaConfig(
            display_name="同拡張子テスト",
            profile_text="青から赤へ差し替え",
            standing_image_path=str(saved_standing),
            avatar_image_path=str(saved_avatar),
            crop=AvatarCropRect(0.0, 0.0, 1.0),
        ),
    )
    store.save(initial)

    service = GameApplicationService(initial_persona=store.resolve_active_persona())
    window = ShogiMainWindow(service, persona_store=store)
    qtbot.addWidget(window)
    window.show()

    before_color = (
        window.home_view.persona_selector.custom_avatar_label.pixmap().toImage().pixelColor(24, 24)
    )
    assert before_color.blue() > 200 and before_color.red() < 50

    received_persona_events: list[object] = []
    service.subscribe(
        lambda ev: (
            received_persona_events.append(ev) if ev.kind.value == "persona_changed" else None
        )
    )

    # NewGameDialog 実行時に red.png へ同一クロップ値で差し替えて「対局開始」確定する
    def fake_exec(dlg: NewGameDialog) -> int:
        dlg.persona_selector._image_file_picker = lambda _parent: str(red_png)
        dlg.persona_selector._crop_dialog_runner = lambda _parent, _src, _init: (
            AvatarCropRect(0.0, 0.0, 1.0),
            red_img,
        )
        qtbot.mouseClick(dlg.persona_selector.select_standing_button, Qt.MouseButton.LeftButton)
        assert dlg.has_staged_persona_images
        return int(NewGameDialog.DialogCode.Accepted)

    monkeypatch.setattr(NewGameDialog, "exec", fake_exec)
    window._on_new_game_clicked()

    after_color = (
        window.home_view.persona_selector.custom_avatar_label.pixmap().toImage().pixelColor(24, 24)
    )
    assert after_color.red() > 200 and after_color.blue() < 50
    standing_img = window.home_view.persona_selector.custom_standing_label.pixmap().toImage()
    standing_center = standing_img.pixelColor(
        standing_img.width() // 2,
        standing_img.height() // 2,
    )
    assert standing_center.red() > 200 and standing_center.blue() < 50
    assert len(received_persona_events) == 1


def test_persona_profile_dialog_is_read_only_and_hides_internal_terms(qtbot: Any) -> None:
    """PersonaProfileDialog が立ち絵・名前・紹介文のみ表示し編集UIや内部文言を持たないこと."""
    from shogi_mcp.gui import PersonaProfileDialog

    for preset in list_preset_personas():
        dlg = PersonaProfileDialog(preset)
        qtbot.addWidget(dlg)
        dlg.show()

        assert dlg.name_label.text() == preset.display_name
        assert dlg.subtitle_label.text() == preset.subtitle
        assert dlg.profile_label.text() == preset.profile_text
        assert not dlg.standing_label.pixmap().isNull()

        # 編集・切替コントロールが存在しないこと（ボタンは「閉じる」1 個のみ）
        assert dlg.findChildren(QLineEdit) == []
        assert dlg.findChildren(QPlainTextEdit) == []
        buttons = dlg.findChildren(QPushButton)
        assert [b.text() for b in buttons] == ["閉じる"]

        # 「プリセット」文言・内部プロンプトが一切露出しないこと
        all_text = _collect_all_visible_text(dlg)
        assert "プリセット" not in all_text
        assert preset.instruction_prompt not in all_text
        assert "わたくし" not in all_text


def test_chat_panel_shows_avatar_buttons_persona_name_and_header_click(
    qtbot: Any,
    monkeypatch: Any,
) -> None:
    """ChatPanel のヘッダー・AI吹き出し横の丸形アイコン表示とクリック通知を検証する."""
    from datetime import UTC, datetime

    from shogi_mcp.domain import ChatMessage, Participant
    from shogi_mcp.gui import ChatPanel, build_app_stylesheet

    alice = get_preset_persona(PERSONA_ID_ALICE)
    panel = ChatPanel(initial_persona=alice)
    panel.setStyleSheet(build_app_stylesheet())
    qtbot.addWidget(panel)
    panel.show()

    clicked_count = 0

    def _on_clicked() -> None:
        nonlocal clicked_count
        clicked_count += 1

    panel.persona_icon_clicked.connect(_on_clicked)

    # AI 発言 0 件の段階でもヘッダーからクリック可能
    assert panel.header_persona_button.text() == "アリス・白鷺"
    assert not panel.header_persona_button.icon().isNull()
    qtbot.mouseClick(panel.header_persona_button, Qt.MouseButton.LeftButton)
    assert clicked_count == 1

    # 人間・AI の発言追加後、AI 吹き出しのみ左横丸形アイコンとキャラ名が付く
    panel.append_message(
        ChatMessage(
            sender=Participant.HUMAN, text="よろしくお願いします", timestamp=datetime.now(UTC)
        )
    )
    panel.append_message(
        ChatMessage(
            sender=Participant.AGENT,
            text="お手柔らかにお願いいたしますわ。",
            timestamp=datetime.now(UTC),
        )
    )
    assert len(panel.agent_avatar_buttons) == 1
    assert panel.bubbles[1].sender_label.text() == "アリス・白鷺"
    assert not panel.agent_avatar_buttons[0].icon().isNull()
    qtbot.mouseClick(panel.agent_avatar_buttons[0], Qt.MouseButton.LeftButton)
    assert clicked_count == 2

    # 長すぎるカスタム名でも幅 300px で動的省略され最小幅を超過しないこと
    from shogi_mcp.application import build_custom_persona, get_default_persona
    from shogi_mcp.gui import PersonaProfileDialog

    long_custom = build_custom_persona(
        CustomPersonaConfig(display_name="とてもとても長いカスタムキャラクター名テスト")
    )
    panel.resize(300, 500)
    panel.set_persona(long_custom)
    assert panel.minimumSizeHint().width() <= 300
    assert panel.header_persona_button.text().endswith("…")
    assert panel.header_persona_button.accessibleName() == (
        "とてもとても長いカスタムキャラクター名テスト のプロフィールを表示"
    )
    assert panel.bubbles[1].sender_label.text() == "とてもとても長いカスタムキャラクター名テスト"

    # 標準キャラ・空紹介文カスタムでのプロフィールモーダル表示および PlainText 保護を検証
    default_dlg = PersonaProfileDialog(get_default_persona())
    qtbot.addWidget(default_dlg)
    assert default_dlg.name_label.textFormat() == Qt.TextFormat.PlainText
    assert default_dlg.subtitle_label.textFormat() == Qt.TextFormat.PlainText
    assert not default_dlg.subtitle_label.isVisible()

    empty_custom = build_custom_persona(
        CustomPersonaConfig(display_name="<b>タグ名</b>", profile_text="")
    )
    default_dlg.update_persona(empty_custom)
    assert default_dlg.name_label.text() == "<b>タグ名</b>"
    assert "設定されていません" in default_dlg.profile_label.text()
    assert default_dlg.profile_scroll.verticalScrollBar().value() == 0

    # 長大カスタム名でも相手駒台タイトルが省略され、通常着手時に set_persona が重複しないこと
    svc = GameApplicationService(initial_persona=long_custom)
    win = ShogiMainWindow(svc)
    qtbot.addWidget(win)
    assert win.agent_captured_widget.title_text.startswith("とてもとても長いカスタ…")
    assert "とてもとても長いカスタムキャラクター名テスト" in win.agent_captured_widget.toolTip()

    call_count = 0
    orig_set_persona = win.chat_panel.set_persona

    def _counting_set_persona(p: Any) -> None:
        nonlocal call_count
        call_count += 1
        orig_set_persona(p)

    monkeypatch.setattr(win.chat_panel, "set_persona", _counting_set_persona)
    svc.apply_move(Participant.HUMAN, "7g7f")
    qtbot.wait(30)
    assert call_count == 0


def test_fullname_personas_layout_cards_profile_chat_captured_and_cutin(qtbot: Any) -> None:
    """フルネーム化 3 キャラの各 UI（カード・詳細・プロフィール・チャット等）表示崩れなしを検証."""
    from shogi_mcp.gui import (
        ChatPanel,
        PersonaProfileDialog,
        build_app_stylesheet,
    )
    from shogi_mcp.gui.check_cutin_overlay import CheckCutInOverlay

    expected_short_labels = {
        PERSONA_ID_ALICE: "アリス",
        PERSONA_ID_SEBASTIAN: "セバスチャン",
        PERSONA_ID_KANADE: "かなで",
    }
    expected_full_names = {
        PERSONA_ID_ALICE: "アリス・白鷺",
        PERSONA_ID_SEBASTIAN: "セバスチャン・桐生",
        PERSONA_ID_KANADE: "如月 かなで",
    }

    # 1. 通常・コンパクト双方の 5 択カード短縮ラベルと詳細パネルのフルネーム整合
    for compact in (False, True):
        selector = PersonaSelectorWidget(compact=compact)
        selector.setStyleSheet(build_app_stylesheet())
        qtbot.addWidget(selector)
        selector.resize(520 if compact else 720, 320)
        selector.show()
        for preset in list_preset_personas():
            qtbot.mouseClick(selector.persona_buttons[preset.persona_id], Qt.MouseButton.LeftButton)
            btn = selector.persona_buttons[preset.persona_id]
            assert btn.text() == expected_short_labels[preset.persona_id]
            assert selector.detail_name_label.text() == expected_full_names[preset.persona_id]
            assert selector.detail_subtitle_label.text() == preset.subtitle
            assert selector.detail_profile_label.text() == preset.profile_text
            assert btn.width() >= btn.sizeHint().width()

    # 2. プロフィールモーダルのウィンドウタイトル・見出し・肩書き・立ち絵サイズ整合
    for preset in list_preset_personas():
        dlg = PersonaProfileDialog(preset)
        dlg.setStyleSheet(build_app_stylesheet())
        qtbot.addWidget(dlg)
        dlg.show()
        assert dlg.windowTitle() == f"{expected_full_names[preset.persona_id]} — プロフィール"
        assert dlg.name_label.text() == expected_full_names[preset.persona_id]
        assert dlg.subtitle_label.text() == preset.subtitle
        assert dlg.standing_label.width() == 220
        assert dlg.standing_label.height() == 294

    # 3. 狭幅チャットパネル（300px）での省略・最小幅・アクセシビリティ名整合
    panel = ChatPanel()
    panel.setStyleSheet(build_app_stylesheet())
    qtbot.addWidget(panel)
    panel.resize(300, 500)
    panel.show()
    for preset in list_preset_personas():
        panel.set_persona(preset)
        full_name = expected_full_names[preset.persona_id]
        assert panel.minimumSizeHint().width() <= 300
        assert panel.header_persona_button.accessibleName() == f"{full_name} のプロフィールを表示"
        header_text = panel.header_persona_button.text()
        assert header_text == full_name or header_text.endswith("…")

    # 4. 相手駒台ヘッダーと王手カットインサブテキストのフルネーム表示整合
    for preset in list_preset_personas():
        full_name = expected_full_names[preset.persona_id]
        svc = GameApplicationService(initial_persona=preset)
        win = ShogiMainWindow(svc)
        qtbot.addWidget(win)
        assert full_name in win.agent_captured_widget.title_text
        assert full_name in win.agent_captured_widget.toolTip()

        overlay = CheckCutInOverlay(win)
        qtbot.addWidget(overlay)
        overlay.show_check(preset, attacker_is_human=False)
        assert overlay.has_standing_portrait is True
        assert overlay._resolve_subtitle_text() == f"{full_name}の王手"
        overlay.shutdown()


def test_persona_asset_loader_expression_cache_and_result_portrait_fallback(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """PersonaAssetLoader の表情キャッシュ分離・破損安全復帰・終局スチルフォールバックを検証."""
    from PySide6.QtCore import QSize

    from shogi_mcp.application import RESULT_OUTCOME_AGENT_WIN, RESULT_OUTCOME_HUMAN_WIN
    from shogi_mcp.domain import PersonaExpression

    loader = PersonaAssetLoader()
    alice = get_preset_persona(PERSONA_ID_ALICE)

    # 1. 同梱 4 表情が別々の QPixmap としてキャッシュ・解決されること
    pix_normal = loader.load_avatar_pixmap(alice, diameter=52, expression=PersonaExpression.NORMAL)
    pix_smug = loader.load_avatar_pixmap(alice, diameter=52, expression=PersonaExpression.SMUG)
    pix_surprised = loader.load_avatar_pixmap(
        alice, diameter=52, expression=PersonaExpression.SURPRISED
    )
    pix_frustrated = loader.load_avatar_pixmap(
        alice, diameter=52, expression=PersonaExpression.FRUSTRATED
    )
    for pix in (pix_normal, pix_smug, pix_surprised, pix_frustrated):
        assert not pix.isNull()
        assert pix.width() == 104  # 52 * dpr(2.0)

    # キャッシュヒット時は同一オブジェクト、異なる表情は異なるオブジェクト
    assert loader.load_avatar_pixmap(alice, diameter=52, expression="smug") is pix_smug
    assert pix_normal is not pix_smug
    assert pix_smug is not pix_surprised
    assert pix_surprised is not pix_frustrated

    # 2. 表情画像破損時は通常アバターへ安全フォールバック、スチル配置時は専用スチル優先
    fake_dir = tmp_path / "fake_personas"
    fake_dir.mkdir()
    standing_img = QImage(120, 160, QImage.Format.Format_ARGB32)
    standing_img.fill(QColor(20, 180, 40))  # 緑: 通常立ち絵
    assert standing_img.save(str(fake_dir / "alice_standing.png"))

    avatar_img = QImage(128, 128, QImage.Format.Format_ARGB32)
    avatar_img.fill(QColor(40, 80, 220))  # 青: 通常アバター
    assert avatar_img.save(str(fake_dir / "alice_avatar.png"))
    assert avatar_img.save(str(fake_dir / "alice_normal.png"))

    # smug は破損ファイル
    (fake_dir / "alice_smug.png").write_bytes(b"corrupted-not-png")

    # agent_win スチルのみ赤画像で配置、human_win スチルは破損ファイル
    win_img = QImage(120, 160, QImage.Format.Format_ARGB32)
    win_img.fill(QColor(220, 40, 40))  # 赤: 勝利スチル
    assert win_img.save(str(fake_dir / "alice_result_agent_win.png"))
    (fake_dir / "alice_result_human_win.png").write_bytes(b"corrupted-still")

    monkeypatch.setattr(
        "shogi_mcp.application.persona.resolve_persona_assets_dir", lambda: fake_dir
    )
    fake_alice = get_preset_persona(PERSONA_ID_ALICE)
    loader2 = PersonaAssetLoader()

    # 破損 smug は青の通常アバターへフォールバックすること
    fb_smug = loader2.load_avatar_pixmap(
        fake_alice, diameter=40, expression=PersonaExpression.SMUG, dpr=1.0
    )
    assert not fb_smug.isNull()
    c_smug = fb_smug.toImage().pixelColor(20, 20)
    assert c_smug.blue() > 180 and c_smug.red() < 80

    # agent_win は赤スチル、破損 human_win は緑の通常立ち絵へフォールバックすること
    win_pix = loader2.load_result_portrait_pixmap(
        fake_alice, RESULT_OUTCOME_AGENT_WIN, QSize(120, 160), dpr=1.0
    )
    c_win = win_pix.toImage().pixelColor(60, 80)
    assert c_win.red() > 180 and c_win.green() < 80

    lose_pix = loader2.load_result_portrait_pixmap(
        fake_alice, RESULT_OUTCOME_HUMAN_WIN, QSize(120, 160), dpr=1.0
    )
    c_lose = lose_pix.toImage().pixelColor(60, 80)
    assert c_lose.green() > 150 and c_lose.red() < 80


def test_custom_and_default_personas_handle_expression_messages_without_crash(
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """カスタム・標準キャラで表情付きメッセージを受信してもフォールバック表示され破綻しないこと."""
    from datetime import UTC, datetime

    from PySide6.QtCore import QSettings

    from shogi_mcp.application import build_custom_persona, get_default_persona
    from shogi_mcp.domain import ChatMessage, Participant, PersonaExpression
    from shogi_mcp.gui import PersonaProfileDialog
    from shogi_mcp.gui import chat_panel as chat_panel_mod

    isolated_ini = tmp_path / "custom_expr.ini"
    monkeypatch.setattr(
        chat_panel_mod,
        "QSettings",
        lambda *_args, **_kwargs: QSettings(str(isolated_ini), QSettings.Format.IniFormat),
    )

    custom_p = build_custom_persona(
        CustomPersonaConfig(display_name="カスタム師匠", profile_text="自由設定テスト")
    )
    default_p = get_default_persona()

    for persona in (custom_p, default_p):
        svc = GameApplicationService(initial_persona=persona)
        win = ShogiMainWindow(svc)
        qtbot.addWidget(win)
        win.show_game_view()
        win.show()

        for expr in PersonaExpression:
            win.chat_panel.append_message(
                ChatMessage(
                    sender=Participant.AGENT,
                    text=f"{expr.value} テスト発言",
                    timestamp=datetime(2026, 12, 21, 12, 0, 0, tzinfo=UTC),
                    expression=expr,
                )
            )
            assert not win.chat_panel.agent_avatar_buttons[-1].icon().isNull()
            assert not win.chat_panel.header_persona_button.icon().isNull()
            assert not win.agent_captured_widget.persona_avatar_button.icon().isNull()

        # プロフィールモーダルは常に通常立ち絵で固定表示されること
        profile_dlg = PersonaProfileDialog(persona)
        qtbot.addWidget(profile_dlg)
        assert not profile_dlg.standing_label.pixmap().isNull()


def test_custom_persona_dialog_save_cancel_crop_and_voice_preview(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    """CustomPersonaDialog の保存・キャンセル非破壊・トリミング・試し聴きを検証する (Issue 179)."""
    from shogi_mcp.application import VOICE_ID_JF_NEZUMI
    from shogi_mcp.gui import CustomPersonaDialog

    store = PersonaSettingsStore(base_dir=tmp_path / "custom_dlg_store")
    orig_png = tmp_path / "orig.png"
    new_png = tmp_path / "new.png"
    _create_sample_standing_image(orig_png, width=200, height=260)
    new_img = QImage(200, 260, QImage.Format.Format_ARGB32)
    new_img.fill(QColor(220, 40, 40))
    assert new_img.save(str(new_png))

    saved_standing = store.import_custom_standing_image(orig_png)
    saved_avatar = store.save_custom_avatar_bytes(qimage_to_png_bytes(new_img))
    orig_standing_bytes = saved_standing.read_bytes()
    orig_avatar_bytes = saved_avatar.read_bytes()

    initial = PersonaSettings(
        selected_persona_id=PERSONA_ID_CUSTOM,
        custom=CustomPersonaConfig(
            display_name="元の名前",
            profile_text="元の紹介文",
            standing_image_path=str(saved_standing),
            avatar_image_path=str(saved_avatar),
            crop=AvatarCropRect(0.0, 0.0, 1.0),
        ),
    )
    store.save(initial)

    crop_calls: list[AvatarCropRect] = []

    def fake_crop(
        _parent: QWidget,
        src: QImage,
        init_crop: AvatarCropRect,
    ) -> tuple[AvatarCropRect, QImage] | None:
        crop_calls.append(init_crop)
        dlg_crop = AvatarCropDialog(
            src, initial_crop=AvatarCropRect(0.2, -0.3, 1.5), output_size=128
        )
        qtbot.addWidget(dlg_crop)
        qtbot.mouseClick(dlg_crop.confirm_button, Qt.MouseButton.LeftButton)
        assert dlg_crop.cropped_avatar_image is not None
        return (dlg_crop.current_crop, dlg_crop.cropped_avatar_image)

    # 1. キャンセル時は元 PersonaSettings およびディスク上の既存画像を一切破壊しないこと
    dlg_cancel = CustomPersonaDialog(
        initial,
        persona_store=store,
        image_file_picker=lambda _p: str(new_png),
        crop_dialog_runner=fake_crop,
        defer_store_writes=False,
    )
    qtbot.addWidget(dlg_cancel)
    dlg_cancel.show()
    assert "プリセット" not in _collect_all_visible_text(dlg_cancel)

    dlg_cancel.name_edit.setText("変更後の名前")
    dlg_cancel.profile_edit.setPlainText("変更後の紹介文")
    qtbot.mouseClick(dlg_cancel.select_standing_button, Qt.MouseButton.LeftButton)
    assert len(crop_calls) == 1

    # 試し聴きシグナルが現在のボイス・話速で発火すること
    preview_events: list[tuple[str, float]] = []
    dlg_cancel.voice_preview_requested.connect(lambda vid, spd: preview_events.append((vid, spd)))
    voice_idx = dlg_cancel.voice_combo.findData(VOICE_ID_JF_NEZUMI)
    assert voice_idx >= 0
    dlg_cancel.voice_combo.setCurrentIndex(voice_idx)
    dlg_cancel.speed_slider.setValue(125)
    assert dlg_cancel.speed_value_label.text() == "1.25x"
    qtbot.mouseClick(dlg_cancel.preview_voice_button, Qt.MouseButton.LeftButton)
    assert preview_events == [(VOICE_ID_JF_NEZUMI, 1.25)]

    qtbot.mouseClick(dlg_cancel.cancel_button, Qt.MouseButton.LeftButton)
    assert dlg_cancel.result_settings == initial
    assert store.load() == initial
    assert saved_standing.read_bytes() == orig_standing_bytes
    assert saved_avatar.read_bytes() == orig_avatar_bytes

    # 2. 保存時は設定と画像が永続化されること
    dlg_save = CustomPersonaDialog(
        initial,
        persona_store=store,
        image_file_picker=lambda _p: str(new_png),
        crop_dialog_runner=fake_crop,
        defer_store_writes=False,
    )
    qtbot.addWidget(dlg_save)
    dlg_save.name_edit.setText("黒猫の師匠")
    dlg_save.profile_edit.setPlainText("静かに一手を示す師匠。")
    dlg_save.voice_combo.setCurrentIndex(dlg_save.voice_combo.findData(VOICE_ID_JF_NEZUMI))
    dlg_save.speed_slider.setValue(115)
    qtbot.mouseClick(dlg_save.select_standing_button, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(dlg_save.save_button, Qt.MouseButton.LeftButton)

    saved = store.load()
    assert dlg_save.result_settings == saved
    assert saved.selected_persona_id == PERSONA_ID_CUSTOM
    assert saved.custom.display_name == "黒猫の師匠"
    assert saved.custom.profile_text == "静かに一手を示す師匠。"
    assert saved.custom.voice_id == VOICE_ID_JF_NEZUMI
    assert saved.custom.voice_speed == 1.15
    assert saved.custom.crop == AvatarCropRect(0.2, -0.3, 1.5)
    assert saved.custom.standing_image_path is not None
    assert Path(saved.custom.standing_image_path).read_bytes() == new_png.read_bytes()
    assert saved.custom.avatar_image_path is not None
    saved_avatar_path = Path(saved.custom.avatar_image_path)
    assert saved_avatar_path.is_file()
    assert saved_avatar_path.read_bytes() != orig_avatar_bytes
    assert not QImage(str(saved_avatar_path)).isNull()

    # 3. 未対応画像形式エラー・トリミングキャンセル非破壊・再トリミング連携
    gif_path = tmp_path / "unsupported.gif"
    gif_path.write_bytes(b"GIF89a")
    dlg_edge = CustomPersonaDialog(
        saved,
        persona_store=store,
        image_file_picker=lambda _p: str(gif_path),
        crop_dialog_runner=lambda _p, _src, _crop: None,
        defer_store_writes=False,
    )
    qtbot.addWidget(dlg_edge)
    dlg_edge.show()
    qtbot.mouseClick(dlg_edge.select_standing_button, Qt.MouseButton.LeftButton)
    assert dlg_edge.error_label.isVisible()
    assert "未対応の画像形式" in dlg_edge.error_label.text()
    assert not dlg_edge.has_staged_images

    # トリミング画面キャンセル時はステージングされず既存設定も維持されること
    dlg_crop_cancel = CustomPersonaDialog(
        saved,
        persona_store=store,
        image_file_picker=lambda _p: str(orig_png),
        crop_dialog_runner=lambda _p, _src, _crop: None,
        defer_store_writes=False,
    )
    qtbot.addWidget(dlg_crop_cancel)
    qtbot.mouseClick(dlg_crop_cancel.select_standing_button, Qt.MouseButton.LeftButton)
    assert not dlg_crop_cancel.has_staged_images
    assert dlg_crop_cancel.result_settings == saved

    # adjust_crop_button からの再トリミングで前回 crop が初期値として渡ること
    recrop_inputs: list[AvatarCropRect] = []

    def recrop_runner(
        _parent: QWidget,
        src: QImage,
        init_crop: AvatarCropRect,
    ) -> tuple[AvatarCropRect, QImage] | None:
        recrop_inputs.append(init_crop)
        dlg_crop = AvatarCropDialog(
            src, initial_crop=AvatarCropRect(-0.1, 0.2, 2.0), output_size=128
        )
        qtbot.addWidget(dlg_crop)
        qtbot.mouseClick(dlg_crop.confirm_button, Qt.MouseButton.LeftButton)
        assert dlg_crop.cropped_avatar_image is not None
        return (dlg_crop.current_crop, dlg_crop.cropped_avatar_image)

    dlg_recrop = CustomPersonaDialog(
        saved,
        persona_store=store,
        crop_dialog_runner=recrop_runner,
        defer_store_writes=True,
    )
    qtbot.addWidget(dlg_recrop)
    qtbot.mouseClick(dlg_recrop.adjust_crop_button, Qt.MouseButton.LeftButton)
    assert recrop_inputs == [AvatarCropRect(0.2, -0.3, 1.5)]
    assert dlg_recrop.has_staged_images

    # 4. defer_store_writes=True の場合は保存押下後もディスクへ書き込まずステージング保持すること
    dlg_defer = CustomPersonaDialog(
        saved,
        persona_store=store,
        image_file_picker=lambda _p: str(orig_png),
        crop_dialog_runner=fake_crop,
        defer_store_writes=True,
    )
    qtbot.addWidget(dlg_defer)
    dlg_defer.name_edit.setText("遅延保存テスト")
    qtbot.mouseClick(dlg_defer.select_standing_button, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(dlg_defer.save_button, Qt.MouseButton.LeftButton)
    assert dlg_defer.has_staged_images
    assert dlg_defer.result_settings.custom.display_name == "遅延保存テスト"
    assert store.load().custom.display_name == "黒猫の師匠"


def test_persona_selector_gallery_mode_and_custom_dialog_launch(
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """PersonaSelectorWidget(gallery=True) のギャラリー・試し聴き・編集ダイアログ連携を検証する."""
    from shogi_mcp.gui import CustomPersonaDialog, build_app_stylesheet

    store = PersonaSettingsStore(base_dir=tmp_path / "gallery_store")
    selector = PersonaSelectorWidget(
        persona_store=store,
        gallery=True,
    )
    selector.setStyleSheet(build_app_stylesheet())
    qtbot.addWidget(selector)
    selector.resize(680, 320)
    selector.show()

    assert selector.is_gallery is True
    assert selector.findChildren(QLineEdit) == []
    assert selector.findChildren(QPlainTextEdit) == []

    # 5 択切替とボイス試し聴きシグナル
    preview_events: list[tuple[str, float]] = []
    selector.voice_preview_requested.connect(lambda vid, spd: preview_events.append((vid, spd)))

    for preset in list_preset_personas():
        qtbot.mouseClick(selector.persona_buttons[preset.persona_id], Qt.MouseButton.LeftButton)
        assert selector.settings.selected_persona_id == preset.persona_id
        assert selector.detail_stack.currentWidget() is selector.info_page
        assert selector.detail_name_label.text() == preset.display_name
        assert selector.persona_buttons[preset.persona_id].property("selected") == "true"
        assert "プリセット" not in _collect_all_visible_text(selector)
        assert preset.instruction_prompt not in _collect_all_visible_text(selector)

    alice = get_preset_persona(PERSONA_ID_ALICE)
    qtbot.mouseClick(selector.persona_buttons[PERSONA_ID_ALICE], Qt.MouseButton.LeftButton)
    qtbot.mouseClick(selector.info_preview_voice_button, Qt.MouseButton.LeftButton)
    assert preview_events[-1] == (alice.voice_id, alice.voice_speed)

    # カスタム選択時は埋め込みフォームを出さず、コンパクト要約＋編集ダイアログ起動ボタンを表示
    qtbot.mouseClick(selector.persona_buttons[PERSONA_ID_CUSTOM], Qt.MouseButton.LeftButton)
    assert selector.detail_stack.currentWidget() is selector.gallery_custom_page
    assert selector.edit_custom_button.isVisible()
    assert selector.findChildren(QLineEdit) == []
    assert selector.findChildren(QPlainTextEdit) == []
    assert "プリセット" not in _collect_all_visible_text(selector)

    # 編集ダイアログのキャンセル時は変更されないこと
    monkeypatch.setattr(
        CustomPersonaDialog,
        "exec",
        lambda dlg: (
            dlg.name_edit.setText("キャンセル予定"),
            int(CustomPersonaDialog.DialogCode.Rejected),
        )[1],
    )
    qtbot.mouseClick(selector.edit_custom_button, Qt.MouseButton.LeftButton)
    assert selector.settings.custom.display_name == ""

    # 編集ダイアログの保存時は名前・紹介文・声色が反映・永続化されること
    def accept_edit(dlg: CustomPersonaDialog) -> int:
        dlg.name_edit.setText("ギャラリー師匠")
        dlg.profile_edit.setPlainText("穏やかに教えてくれる。")
        dlg.speed_slider.setValue(90)
        qtbot.mouseClick(dlg.save_button, Qt.MouseButton.LeftButton)
        return int(dlg.result())

    monkeypatch.setattr(CustomPersonaDialog, "exec", accept_edit)
    qtbot.mouseClick(selector.edit_custom_button, Qt.MouseButton.LeftButton)
    assert selector.settings.custom.display_name == "ギャラリー師匠"
    assert selector.gallery_custom_name_label.text() == "ギャラリー師匠"
    assert selector.gallery_custom_profile_label.text() == "穏やかに教えてくれる。"
    assert store.load().custom.display_name == "ギャラリー師匠"

    # ギャラリーカスタムカードからの試し聴き
    qtbot.mouseClick(selector.gallery_custom_preview_voice_button, Qt.MouseButton.LeftButton)
    assert preview_events[-1][1] == 0.90


def test_persona_selector_defer_store_writes_preserves_staged_images_on_reopen(
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """defer_store_writes=True で画像保存後に名前のみ再編集・保存しても画像が失われない."""
    from shogi_mcp.gui import CustomPersonaDialog

    store = PersonaSettingsStore(base_dir=tmp_path / "defer_reopen_store")
    new_png = tmp_path / "reopen_standing.png"
    standing_img = QImage(180, 240, QImage.Format.Format_ARGB32)
    standing_img.fill(QColor(40, 140, 220))
    assert standing_img.save(str(new_png))

    def fake_crop(
        _parent: QWidget,
        src: QImage,
        _init_crop: AvatarCropRect,
    ) -> tuple[AvatarCropRect, QImage] | None:
        cropped = QImage(128, 128, QImage.Format.Format_ARGB32)
        cropped.fill(QColor(15, 200, 120))
        return (AvatarCropRect(0.1, -0.2, 1.4), cropped)

    selector = PersonaSelectorWidget(
        persona_store=store,
        gallery=True,
        defer_store_writes=True,
        image_file_picker=lambda _p: str(new_png),
        crop_dialog_runner=fake_crop,
    )
    qtbot.addWidget(selector)
    qtbot.mouseClick(selector.persona_buttons[PERSONA_ID_CUSTOM], Qt.MouseButton.LeftButton)

    # 1 回目: 立ち絵・切り抜き画像を選んで保存（ディスク未書込）
    def first_edit(dlg: CustomPersonaDialog) -> int:
        dlg.name_edit.setText("仮名")
        qtbot.mouseClick(dlg.select_standing_button, Qt.MouseButton.LeftButton)
        qtbot.mouseClick(dlg.save_button, Qt.MouseButton.LeftButton)
        return int(dlg.result())

    monkeypatch.setattr(CustomPersonaDialog, "exec", first_edit)
    qtbot.mouseClick(selector.edit_custom_button, Qt.MouseButton.LeftButton)
    assert selector.has_staged_images
    assert store.load().custom.standing_image_path is None

    # 2 回目: commit_staged_images() 前に再オープンして名前だけ変更・保存
    def second_edit(dlg: CustomPersonaDialog) -> int:
        assert dlg.has_staged_images
        dlg.name_edit.setText("確定名")
        qtbot.mouseClick(dlg.save_button, Qt.MouseButton.LeftButton)
        return int(dlg.result())

    monkeypatch.setattr(CustomPersonaDialog, "exec", second_edit)
    qtbot.mouseClick(selector.edit_custom_button, Qt.MouseButton.LeftButton)
    assert selector.has_staged_images
    assert selector.settings.custom.display_name == "確定名"

    committed = selector.commit_staged_images(store)
    store.save(committed)
    loaded = store.load()
    assert loaded.custom.display_name == "確定名"
    assert loaded.custom.standing_image_path is not None
    assert Path(loaded.custom.standing_image_path).read_bytes() == new_png.read_bytes()
    assert loaded.custom.avatar_image_path is not None
    assert Path(loaded.custom.avatar_image_path).is_file()
    assert not QImage(loaded.custom.avatar_image_path).isNull()


def test_custom_persona_dialog_rollback_on_save_failure(
    qtbot: Any,
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    """保存途中で失敗した場合、ディスク上の既存画像とステージング状態が復元される."""
    from shogi_mcp.gui import CustomPersonaDialog

    store = PersonaSettingsStore(base_dir=tmp_path / "rollback_store")
    orig_png = tmp_path / "orig_rb.png"
    new_jpg = tmp_path / "new_rb.jpg"
    _create_sample_standing_image(orig_png, width=180, height=240)
    new_img = QImage(180, 240, QImage.Format.Format_ARGB32)
    new_img.fill(QColor(210, 80, 30))
    assert new_img.save(str(new_jpg))

    saved_standing = store.import_custom_standing_image(orig_png)
    saved_avatar = store.save_custom_avatar_bytes(qimage_to_png_bytes(new_img))
    orig_standing_bytes = saved_standing.read_bytes()
    orig_avatar_bytes = saved_avatar.read_bytes()

    initial = PersonaSettings(
        selected_persona_id=PERSONA_ID_CUSTOM,
        custom=CustomPersonaConfig(
            display_name="保持名",
            profile_text="保持紹介文",
            standing_image_path=str(saved_standing),
            avatar_image_path=str(saved_avatar),
            crop=AvatarCropRect(0.0, 0.0, 1.0),
        ),
    )
    store.save(initial)

    def fake_crop(
        _parent: QWidget,
        _src: QImage,
        _init_crop: AvatarCropRect,
    ) -> tuple[AvatarCropRect, QImage] | None:
        cropped = QImage(128, 128, QImage.Format.Format_ARGB32)
        cropped.fill(QColor(20, 220, 60))
        return (AvatarCropRect(0.1, 0.1, 1.3), cropped)

    # 1. save_custom_avatar_bytes が途中失敗した場合（立ち絵拡張子 .png -> .jpg 切替直後）
    dlg_avatar_fail = CustomPersonaDialog(
        initial,
        persona_store=store,
        image_file_picker=lambda _p: str(new_jpg),
        crop_dialog_runner=fake_crop,
        defer_store_writes=False,
    )
    qtbot.addWidget(dlg_avatar_fail)
    dlg_avatar_fail.show()
    dlg_avatar_fail.name_edit.setText("失敗予定")
    qtbot.mouseClick(dlg_avatar_fail.select_standing_button, Qt.MouseButton.LeftButton)

    def fail_avatar(_png_bytes: bytes) -> Path:
        raise OSError("avatar disk full")

    monkeypatch.setattr(store, "save_custom_avatar_bytes", fail_avatar)
    qtbot.mouseClick(dlg_avatar_fail.save_button, Qt.MouseButton.LeftButton)
    assert dlg_avatar_fail.error_label.isVisible()
    assert "avatar disk full" in dlg_avatar_fail.error_label.text()
    assert dlg_avatar_fail.has_staged_images
    assert saved_standing.read_bytes() == orig_standing_bytes
    assert saved_avatar.read_bytes() == orig_avatar_bytes
    assert not (store.custom_assets_dir / "custom_standing.jpg").exists()

    # キャンセルしても元状態・既存画像が完全維持されること
    qtbot.mouseClick(dlg_avatar_fail.cancel_button, Qt.MouseButton.LeftButton)
    assert dlg_avatar_fail.result_settings == initial
    assert store.load() == initial
    monkeypatch.undo()

    # 2. 画像コミット完了後に store.save() が失敗した場合
    dlg_save_fail = CustomPersonaDialog(
        initial,
        persona_store=store,
        image_file_picker=lambda _p: str(new_jpg),
        crop_dialog_runner=fake_crop,
        defer_store_writes=False,
    )
    qtbot.addWidget(dlg_save_fail)
    dlg_save_fail.show()
    dlg_save_fail.name_edit.setText("JSON保存失敗")
    qtbot.mouseClick(dlg_save_fail.select_standing_button, Qt.MouseButton.LeftButton)

    def fail_store_save(_settings: PersonaSettings) -> None:
        raise OSError("json write failed")

    monkeypatch.setattr(store, "save", fail_store_save)
    qtbot.mouseClick(dlg_save_fail.save_button, Qt.MouseButton.LeftButton)
    assert dlg_save_fail.error_label.isVisible()
    assert "json write failed" in dlg_save_fail.error_label.text()
    assert dlg_save_fail.has_staged_images
    assert saved_standing.read_bytes() == orig_standing_bytes
    assert saved_avatar.read_bytes() == orig_avatar_bytes
    assert not (store.custom_assets_dir / "custom_standing.jpg").exists()
    monkeypatch.undo()
    assert store.load() == initial


def test_wizard_step_qss_disabled_specificity_and_pending_states() -> None:
    """wizardStep の各状態 (:disabled および pending の hover/pressed) が定義されていること."""
    from shogi_mcp.gui import build_app_stylesheet

    qss = build_app_stylesheet()
    for selector in (
        'QPushButton[btnRole="wizardStep"][stepState="pending"]:hover',
        'QPushButton[btnRole="wizardStep"][stepState="pending"]:pressed',
        'QPushButton[btnRole="wizardStep"][stepState="pending"]:disabled',
        'QPushButton[btnRole="wizardStep"][stepState="active"]:disabled',
        'QPushButton[btnRole="wizardStep"][stepState="done"]:disabled',
    ):
        assert selector in qss, f"Missing QSS selector: {selector}"


def test_preset_avatar_face_zoom_crop_clamping_cache_and_custom_no_double_zoom(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    """プリセット 3 キャラ×4 表情の顔寄りズーム・境界クランプ・キャッシュ分離を検証."""
    _ = qtbot
    from shogi_mcp.application import build_custom_persona
    from shogi_mcp.domain import PersonaExpression
    from shogi_mcp.gui.persona_assets import (
        _PRESET_AVATAR_FACE_CROPS,
        compute_face_crop_source_rect,
    )

    # 1. 境界クランプ・異常値安全フォールバック
    for pid in (PERSONA_ID_ALICE, PERSONA_ID_KANADE, PERSONA_ID_SEBASTIAN):
        assert pid in _PRESET_AVATAR_FACE_CROPS
        rect = compute_face_crop_source_rect(256, 256, _PRESET_AVATAR_FACE_CROPS[pid])
        assert rect.left() >= 0.0 and rect.top() >= 0.0
        assert rect.right() <= 256.0 and rect.bottom() <= 256.0
        assert 100.0 <= rect.width() <= 160.0
        assert abs(rect.width() - rect.height()) < 1e-6

    edge_rect = compute_face_crop_source_rect(256, 256, (-1.0, 2.0, 0.5))
    assert edge_rect.left() >= 0.0 and edge_rect.top() >= 0.0
    assert edge_rect.right() <= 256.0 and edge_rect.bottom() <= 256.0

    nan_rect = compute_face_crop_source_rect(256, 256, (float("nan"), 0.5, 0.5))
    assert nan_rect.left() == 0.0 and nan_rect.top() == 0.0
    assert nan_rect.width() == 256.0 and nan_rect.height() == 256.0

    # 非有限値 (inf/-inf)・side_ratio <= 0・極小値・非正方形・0x0/1x1 の境界安全性
    for bad_crop in (
        (float("inf"), 0.5, 0.5),
        (0.5, float("-inf"), 0.5),
        (0.5, 0.5, 0.0),
        (0.5, 0.5, -0.5),
    ):
        fb = compute_face_crop_source_rect(256, 256, bad_crop)
        assert fb.left() == 0.0 and fb.top() == 0.0
        assert fb.width() == 256.0 and fb.height() == 256.0

    tiny_ratio = compute_face_crop_source_rect(256, 256, (0.5, 0.5, 1e-6))
    assert tiny_ratio.left() >= 0.0 and tiny_ratio.right() <= 256.0
    assert tiny_ratio.width() == tiny_ratio.height()

    non_sq = compute_face_crop_source_rect(400, 200, (0.5, 0.5, 0.5))
    assert non_sq.left() >= 0.0 and non_sq.top() >= 0.0
    assert non_sq.right() <= 400.0 and non_sq.bottom() <= 200.0
    assert abs(non_sq.width() - non_sq.height()) < 1e-6

    for dim in ((0, 0), (1, 1)):
        deg = compute_face_crop_source_rect(dim[0], dim[1], (0.4, 0.49, 0.52))
        assert deg.left() >= 0.0 and deg.top() >= 0.0
        assert deg.width() == deg.height() == 1.0

    # 2. 3 キャラ×4 表情で顔寄りズームと通常クロップのキャッシュ分離・画素差分を検証
    loader = PersonaAssetLoader()
    for pid in (PERSONA_ID_ALICE, PERSONA_ID_KANADE, PERSONA_ID_SEBASTIAN):
        persona = get_preset_persona(pid)
        for expr in (
            PersonaExpression.NORMAL,
            PersonaExpression.SMUG,
            PersonaExpression.SURPRISED,
            PersonaExpression.FRUSTRATED,
        ):
            zoomed = loader.load_avatar_pixmap(
                persona, diameter=52, expression=expr, dpr=2.0, face_zoom=True
            )
            full = loader.load_avatar_pixmap(
                persona, diameter=52, expression=expr, dpr=2.0, face_zoom=False
            )
            assert not zoomed.isNull() and not full.isNull()
            assert zoomed.width() == 104 and full.width() == 104
            assert zoomed is not full
            assert zoomed.toImage() != full.toImage()
            assert (
                loader.load_avatar_pixmap(
                    persona, diameter=52, expression=expr, dpr=2.0, face_zoom=True
                )
                is zoomed
            )
            assert (
                loader.load_avatar_pixmap(
                    persona, diameter=52, expression=expr, dpr=2.0, face_zoom=False
                )
                is full
            )

    # 3. 20/26/36/52/72px の各サイズで正しく描画されること
    alice = get_preset_persona(PERSONA_ID_ALICE)
    for d in (20, 26, 36, 52, 72):
        pix = loader.load_avatar_pixmap(
            alice, diameter=d, expression=PersonaExpression.SMUG, dpr=2.0, face_zoom=True
        )
        assert not pix.isNull()
        assert pix.width() == d * 2
        assert pix.height() == d * 2

    # 4. カスタムキャラクターはユーザー指定トリミング済み画像へ二重ズームしない
    custom_avatar_path = tmp_path / "custom_avatar.png"
    custom_img = QImage(128, 128, QImage.Format.Format_ARGB32)
    custom_img.fill(QColor(20, 200, 60))
    for y in range(44, 84):
        for x in range(44, 84):
            custom_img.setPixelColor(x, y, QColor(220, 40, 40))
    assert custom_img.save(str(custom_avatar_path))

    custom_persona = build_custom_persona(
        CustomPersonaConfig(
            display_name="カスタムテスト",
            avatar_image_path=str(custom_avatar_path),
            crop=AvatarCropRect(0.0, 0.0, 1.5),
        )
    )
    custom_zoom_true = loader.load_avatar_pixmap(
        custom_persona, diameter=52, dpr=2.0, face_zoom=True
    )
    custom_zoom_false = loader.load_avatar_pixmap(
        custom_persona, diameter=52, dpr=2.0, face_zoom=False
    )
    assert custom_zoom_true is custom_zoom_false
    assert custom_zoom_true.toImage() == custom_zoom_false.toImage()

    # 5. 標準キャラ同一挙動・dpr 別キャッシュ分離・立ち絵フォールバック非顔ズームを検証
    from dataclasses import replace

    from shogi_mcp.application import get_default_persona

    default_persona = get_default_persona()
    default_t = loader.load_avatar_pixmap(default_persona, diameter=40, dpr=2.0, face_zoom=True)
    default_f = loader.load_avatar_pixmap(default_persona, diameter=40, dpr=2.0, face_zoom=False)
    assert default_t is default_f

    dpr1 = loader.load_avatar_pixmap(
        alice, diameter=40, expression=PersonaExpression.NORMAL, dpr=1.0, face_zoom=True
    )
    dpr2 = loader.load_avatar_pixmap(
        alice, diameter=40, expression=PersonaExpression.NORMAL, dpr=2.0, face_zoom=True
    )
    assert dpr1 is not dpr2
    assert dpr1.width() == 40 and dpr2.width() == 80

    standing_only_path = tmp_path / "alice_standing_only.png"
    standing_only_img = QImage(200, 260, QImage.Format.Format_ARGB32)
    standing_only_img.fill(QColor(30, 120, 200))
    for y in range(80, 140):
        for x in range(60, 140):
            standing_only_img.setPixelColor(x, y, QColor(230, 190, 60))
    assert standing_only_img.save(str(standing_only_path))

    missing_avatar_dir = tmp_path / "empty_personas"
    missing_avatar_dir.mkdir()
    standing_fallback_persona = replace(
        alice,
        avatar_image_path=None,
        standing_image_path=str(standing_only_path),
    )
    from unittest.mock import patch

    with patch(
        "shogi_mcp.application.persona.resolve_persona_assets_dir",
        return_value=missing_avatar_dir,
    ):
        st_zoom_true = loader.load_avatar_pixmap(
            standing_fallback_persona,
            diameter=48,
            expression=PersonaExpression.NORMAL,
            dpr=2.0,
            face_zoom=True,
        )
        st_zoom_false = loader.load_avatar_pixmap(
            standing_fallback_persona,
            diameter=48,
            expression=PersonaExpression.NORMAL,
            dpr=2.0,
            face_zoom=False,
        )
    assert st_zoom_true is st_zoom_false
    assert st_zoom_true.toImage() == st_zoom_false.toImage()


def test_theme_expression_tokens_and_qss_selectors() -> None:
    """theme.py の全表情トークン定義・ヘルパー・QSS セレクタ順序を検証."""
    from shogi_mcp.domain import PersonaExpression
    from shogi_mcp.gui import build_app_stylesheet
    from shogi_mcp.gui.theme import (
        THEME_TOKENS,
        expression_badge_bg_token,
        expression_ring_token,
    )

    for key in (
        "expression-normal-ring",
        "expression-smug-ring",
        "expression-smug-badge-bg",
        "expression-surprised-ring",
        "expression-surprised-badge-bg",
        "expression-frustrated-ring",
        "expression-frustrated-badge-bg",
        "expression-badge-fg",
    ):
        assert key in THEME_TOKENS
        assert THEME_TOKENS[key].startswith("#")

    assert expression_ring_token(PersonaExpression.NORMAL) == "expression-normal-ring"
    assert expression_ring_token(PersonaExpression.SMUG) == "expression-smug-ring"
    assert expression_ring_token("surprised") == "expression-surprised-ring"
    assert expression_ring_token("frustrated") == "expression-frustrated-ring"
    assert expression_ring_token("unknown") == "expression-normal-ring"
    assert expression_ring_token(None) == "expression-normal-ring"

    assert expression_badge_bg_token(PersonaExpression.NORMAL) is None
    assert expression_badge_bg_token(None) is None
    assert expression_badge_bg_token("unknown") is None
    assert expression_badge_bg_token(PersonaExpression.SMUG) == "expression-smug-badge-bg"
    assert expression_badge_bg_token("surprised") == "expression-surprised-badge-bg"
    assert expression_badge_bg_token("frustrated") == "expression-frustrated-badge-bg"

    qss = build_app_stylesheet()
    for role in ("personaAvatar", "komadaiAvatar"):
        last_expr_idx = -1
        for expr_val in ("normal", "smug", "surprised", "frustrated"):
            sel = f'QPushButton[btnRole="{role}"][expression="{expr_val}"]'
            idx = qss.find(sel)
            assert idx != -1, f"Missing QSS selector: {sel}"
            last_expr_idx = max(last_expr_idx, idx)
        for pseudo in (":hover", ":pressed", ":disabled"):
            p_sel = f'QPushButton[btnRole="{role}"]{pseudo}'
            p_idx = qss.find(p_sel)
            assert p_idx > last_expr_idx, f"{p_sel} must appear after [expression=...] selectors"

    # smug バッジ背景と白前景色で WCAG AA (4.5:1 以上) のコントラストを確保していること
    def _rel_lum(hex_color: str) -> float:
        channels = [int(hex_color[i : i + 2], 16) / 255.0 for i in (1, 3, 5)]
        lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

    fg_lum = _rel_lum(THEME_TOKENS["expression-badge-fg"])
    for bg_key in (
        "expression-smug-badge-bg",
        "expression-surprised-badge-bg",
        "expression-frustrated-badge-bg",
    ):
        bg_lum = _rel_lum(THEME_TOKENS[bg_key])
        high, low = max(fg_lum, bg_lum), min(fg_lum, bg_lum)
        assert (high + 0.05) / (low + 0.05) >= 4.5, f"Low contrast for {bg_key}"


def test_expression_badge_and_ring_rendering_and_cache(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    """ベクターバッジ描画・normal 非表示・リング色反映・キャッシュ分離を検証."""
    _ = qtbot
    from shogi_mcp.application import build_custom_persona
    from shogi_mcp.domain import PersonaExpression

    loader = PersonaAssetLoader()
    alice = get_preset_persona(PERSONA_ID_ALICE)

    # normal はバッジ ON/OFF で画素変化なし（バッジ非表示）
    n_off = loader.load_avatar_pixmap(
        alice,
        diameter=52,
        expression=PersonaExpression.NORMAL,
        dpr=2.0,
        expression_ring=True,
        show_expression_badge=False,
    )
    n_on = loader.load_avatar_pixmap(
        alice,
        diameter=52,
        expression=PersonaExpression.NORMAL,
        dpr=2.0,
        expression_ring=True,
        show_expression_badge=True,
    )
    assert n_off is not n_on
    assert n_off.toImage() == n_on.toImage()

    # smug / surprised / frustrated はバッジ ON で右下領域に明確な描画差分が生じる
    for expr in (
        PersonaExpression.SMUG,
        PersonaExpression.SURPRISED,
        PersonaExpression.FRUSTRATED,
    ):
        b_off = loader.load_avatar_pixmap(
            alice,
            diameter=52,
            expression=expr,
            dpr=2.0,
            expression_ring=True,
            show_expression_badge=False,
        )
        b_on = loader.load_avatar_pixmap(
            alice,
            diameter=52,
            expression=expr,
            dpr=2.0,
            expression_ring=True,
            show_expression_badge=True,
        )
        assert b_off is not b_on
        assert b_off.toImage() != b_on.toImage()

    # expression_ring の有無でキャッシュが分離され、非 normal では画素差分が生じる
    r_off = loader.load_avatar_pixmap(
        alice,
        diameter=52,
        expression=PersonaExpression.FRUSTRATED,
        dpr=2.0,
        expression_ring=False,
        show_expression_badge=False,
    )
    r_on = loader.load_avatar_pixmap(
        alice,
        diameter=52,
        expression=PersonaExpression.FRUSTRATED,
        dpr=2.0,
        expression_ring=True,
        show_expression_badge=False,
    )
    assert r_off is not r_on
    assert r_off.toImage() != r_on.toImage()

    # 各アイコンサイズ (20/26/36/52/72) の高 DPI 寸法維持
    for d in (20, 26, 36, 52, 72):
        pix = loader.load_avatar_pixmap(
            alice,
            diameter=d,
            expression=PersonaExpression.SURPRISED,
            dpr=2.0,
            expression_ring=True,
            show_expression_badge=(d >= 26),
        )
        assert not pix.isNull()
        assert pix.width() == d * 2 and pix.height() == d * 2

    # 画像欠損フォールバック時でもリング・バッジ付きで安全描画されること
    missing_persona = build_custom_persona(
        CustomPersonaConfig(
            display_name="欠損テスト",
            avatar_image_path=str(tmp_path / "does_not_exist.png"),
        )
    )
    fb_off = loader.load_avatar_pixmap(
        missing_persona,
        diameter=52,
        expression=PersonaExpression.SMUG,
        dpr=2.0,
        expression_ring=True,
        show_expression_badge=False,
    )
    fb_on = loader.load_avatar_pixmap(
        missing_persona,
        diameter=52,
        expression=PersonaExpression.SMUG,
        dpr=2.0,
        expression_ring=True,
        show_expression_badge=True,
    )
    assert not fb_on.isNull()
    assert fb_off.toImage() != fb_on.toImage()

    # 欠損フォールバックのリング有無キャッシュ分離・画像差分を検証
    fb_ring_off = loader.load_avatar_pixmap(
        missing_persona,
        diameter=52,
        expression=PersonaExpression.FRUSTRATED,
        dpr=2.0,
        expression_ring=False,
        show_expression_badge=False,
    )
    fb_ring_on = loader.load_avatar_pixmap(
        missing_persona,
        diameter=52,
        expression=PersonaExpression.FRUSTRATED,
        dpr=2.0,
        expression_ring=True,
        show_expression_badge=False,
    )
    assert fb_ring_off is not fb_ring_on
    assert fb_ring_off.toImage() != fb_ring_on.toImage()

    # 3 種の非 normal バッジ形状・背景色が互いに異なること（同一元画像相当で比較）
    badge_images = {
        expr: loader.load_avatar_pixmap(
            missing_persona,
            diameter=52,
            expression=expr,
            dpr=2.0,
            expression_ring=True,
            show_expression_badge=True,
        ).toImage()
        for expr in (
            PersonaExpression.SMUG,
            PersonaExpression.SURPRISED,
            PersonaExpression.FRUSTRATED,
        )
    }
    assert badge_images[PersonaExpression.SMUG] != badge_images[PersonaExpression.SURPRISED]
    assert badge_images[PersonaExpression.SURPRISED] != badge_images[PersonaExpression.FRUSTRATED]
    assert badge_images[PersonaExpression.SMUG] != badge_images[PersonaExpression.FRUSTRATED]

    # expression=None と PersonaExpression.NORMAL は同一キャッシュエントリを共有すること
    none_pix = loader.load_avatar_pixmap(
        alice, diameter=52, expression=None, dpr=2.0, expression_ring=True
    )
    norm_pix = loader.load_avatar_pixmap(
        alice,
        diameter=52,
        expression=PersonaExpression.NORMAL,
        dpr=2.0,
        expression_ring=True,
    )
    assert none_pix is norm_pix

    # 低 DPI (dpr=1.0) の 26px / 36px でバッジ外枠が端ピクセルにクリッピングされないこと
    for d in (26, 36):
        low_dpi = loader.load_avatar_pixmap(
            alice,
            diameter=d,
            expression=PersonaExpression.SURPRISED,
            dpr=1.0,
            expression_ring=True,
            show_expression_badge=True,
        ).toImage()
        edge = d - 1
        badge_corner_alpha = low_dpi.pixelColor(edge, edge).alpha()
        assert badge_corner_alpha == 0


def test_komadai_avatar_ring_only_and_coaching_hides_it_with_safe_fallback(
    qtbot: Any,
    tmp_path: Path,
) -> None:
    """相手駒台 20px が枠色のみ・コーチング非表示・標準/カスタム/欠損フォールバック維持を検証."""
    from PySide6.QtCore import QSize

    from shogi_mcp.application import build_custom_persona, get_default_persona
    from shogi_mcp.domain import GameMode, Participant, PersonaExpression

    ref_loader = PersonaAssetLoader()
    alice = get_preset_persona(PERSONA_ID_ALICE)
    svc = GameApplicationService(initial_human_turn=Turn.SENTE, initial_persona=alice)
    win = ShogiMainWindow(svc)
    qtbot.addWidget(win)
    win.show_game_view()
    win.show()

    # 1. 通常対局: 相手駒台 20px は顔寄りズームあり・バッジなし（枠色のみ）
    svc.send_chat(Participant.AGENT, "お見通しでございますわ。", expression="smug")
    qtbot.waitUntil(
        lambda: win.agent_captured_widget.persona_avatar_button.property("expression") == "smug",
        timeout=3000,
    )
    komadai_btn = win.agent_captured_widget.persona_avatar_button
    assert komadai_btn.isVisible()
    expected_komadai_smug = ref_loader.load_avatar_pixmap(
        alice,
        diameter=20,
        expression=PersonaExpression.SMUG,
        face_zoom=True,
        expression_ring=False,
        show_expression_badge=False,
    ).toImage()
    assert komadai_btn.icon().pixmap(QSize(20, 20), 2.0).toImage() == expected_komadai_smug

    # 2. コーチングモード: 相手駒台アイコンは非表示・属性クリア、チャット側は案A・B維持
    svc.start_new_game(human_turn=Turn.SENTE, game_mode=GameMode.COACHING, force=True)
    qtbot.waitUntil(
        lambda: not win.agent_captured_widget.persona_avatar_button.isVisible(),
        timeout=3000,
    )
    assert komadai_btn.property("expression") == ""
    assert komadai_btn.accessibleName() == ""
    svc.send_chat(Participant.AGENT, "いい手ですね。", expression="surprised")
    qtbot.waitUntil(
        lambda: win.chat_panel.header_persona_button.property("expression") == "surprised",
        timeout=3000,
    )
    assert not komadai_btn.isVisible()

    # 3. 通常対局へ戻し、標準キャラ・画像欠損カスタムでも安全にフォールバック動作する
    svc.start_new_game(human_turn=Turn.SENTE, game_mode=GameMode.NORMAL, force=True)
    qtbot.waitUntil(
        lambda: win.agent_captured_widget.persona_avatar_button.isVisible(),
        timeout=3000,
    )
    for fallback_persona in (
        get_default_persona(),
        build_custom_persona(
            CustomPersonaConfig(
                display_name="欠損カスタム",
                avatar_image_path=str(tmp_path / "missing_avatar.png"),
            )
        ),
    ):
        svc.set_persona(fallback_persona)
        svc.send_chat(Participant.AGENT, "むむ……。", expression="frustrated")
        qtbot.waitUntil(
            lambda p=fallback_persona: (
                win.chat_panel.header_persona_button.property("expression") == "frustrated"
                and not win.agent_captured_widget.persona_avatar_button.icon().isNull()
                and p.display_name in win.agent_captured_widget.toolTip()
            ),
            timeout=3000,
        )
