"""ホーム案 A・終局オーバーレイ導線・.kif モーダル・トークンの GUI テスト (Issue #206)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDragLeaveEvent, QDropEvent
from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from shogi_mcp.application import PERSONA_ID_ALICE, StrengthLevel, get_preset_persona
from shogi_mcp.domain import (
    GameEndReason,
    GameMode,
    GameResult,
    KifHeader,
    Move,
    Turn,
    parse_kif,
)
from shogi_mcp.gui import (
    KIF_DIALOG_MODE_EXPORT,
    KIF_DIALOG_MODE_IMPORT,
    THEME_TOKENS,
    GameOverOverlay,
    HomeStartConfig,
    HomeView,
    KifExportResult,
    KifImportResult,
    KifIoDialog,
    LatestMatchSummary,
    McpConnectionInfo,
    build_app_stylesheet,
    build_export_preview_text,
    format_history_count_badge,
    review_badge_tokens,
)
from shogi_mcp.gui.kif_io_dialog import MAX_KIF_FILE_BYTES

_SAMPLE_UTF8_KIF = """#KIF version=2.0 encoding=UTF-8
手合割：平手
先手：太郎
後手：花子
手数----指手---------消費時間--
   1 ７六歩(77)
*初手の角道オープン
   2 ３四歩(33)
   3 ２六歩(27)
   4 投了
"""

_SAMPLE_ILLEGAL_KIF = """#KIF version=2.0 encoding=UTF-8
手合割：平手
先手：太郎
後手：花子
手数----指手---------消費時間--
   1 ７五歩(77)
"""

_SAMPLE_HANDICAP_KIF = """#KIF version=2.0 encoding=UTF-8
手合割：二枚落ち
上手：師匠
下手の先手：弟子
手数----指手---------消費時間--
   1 ６二銀(71)
"""


def _sample_moves() -> tuple[Move, ...]:
    return (
        Move.from_usi("7g7f"),
        Move.from_usi("3c3d"),
        Move.from_usi("2g2f"),
    )


def test_theme_tokens_and_zero_hex_in_other_gui_files() -> None:
    """theme.py 以外の GUI ファイルに Hex 直書きがなく、新規トークン・QSS が存在すること."""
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

    # 新規トークン・ヘルパー確認
    for token_key in (
        "review-badge-good-bg",
        "review-badge-natural-bg",
        "review-badge-dubious-bg",
        "review-badge-blunder-bg",
        "history-row-bg",
        "history-row-selected-bg",
        "history-row-selected-hover",
        "history-count-badge-bg",
        "history-source-kif-bg",
        "review-actual-bg",
        "review-actual-border",
        "review-actual-arrow",
        "review-best-bg",
        "review-best-border",
        "review-best-arrow",
        "dropzone-bg",
        "dropzone-hover-border",
    ):
        assert token_key in THEME_TOKENS

    for kind in ("good", "natural", "dubious", "blunder"):
        bg, border, text = review_badge_tokens(kind)
        assert bg in THEME_TOKENS and border in THEME_TOKENS and text in THEME_TOKENS
    assert review_badge_tokens("unknown") == review_badge_tokens("natural")

    qss = build_app_stylesheet()
    for selector in (
        'QPushButton[btnRole="historyHeader"]',
        'QLabel[badgeRole="historyCount"]',
        'QPushButton[btnRole="textLink"]',
        'QFrame[panelRole="historyRow"]',
        'QLabel[reviewBadge="good"]',
        'QLabel[reviewBadge="natural"]',
        'QLabel[reviewBadge="dubious"]',
        'QLabel[reviewBadge="blunder"]',
        'QFrame[panelRole="reviewCompareActual"]',
        'QFrame[panelRole="reviewCompareBest"]',
        'QFrame[panelRole="kifDropZone"]',
        'QFrame[panelRole="kifPreviewCard"]',
        'QFrame[panelRole="kifErrorCard"]',
    ):
        assert selector in qss, f"Missing QSS selector: {selector}"


def test_home_view_plan_a_four_states_and_signals(qapp: QApplication, qtbot: Any) -> None:
    """ホーム画面案 A の 4 状態・既存即開始ボタン非破壊・新規シグナルを検証する."""
    prev_sheet = qapp.styleSheet()
    qapp.setStyleSheet(build_app_stylesheet())
    stopped_info = McpConnectionInfo(
        running=False,
        host="127.0.0.1",
        port=8765,
        endpoint_url="http://127.0.0.1:8765/mcp",
        error_message="ポート 8765 は既に使用中です。",
    )
    home = HomeView(mcp_info=stopped_info)
    qtbot.addWidget(home)
    try:
        home.resize(960, 760)
        home.show()
        QApplication.processEvents()

        open_history_hits: list[int] = []
        review_latest_hits: list[int] = []
        quick_start_configs: list[HomeStartConfig] = []
        home.open_history_requested.connect(lambda: open_history_hits.append(1))
        home.review_latest_requested.connect(lambda: review_latest_hits.append(1))
        home.start_game_config_requested.connect(quick_start_configs.append)

        # 状態 1: 初回起動（履歴 0 件）— 直前ボタン非活性＋案内表示
        assert home.history_count == 0
        assert home.history_count_label.text() == "0"
        assert home.history_count_label.property("empty") == "true"
        assert not home.review_latest_button.isEnabled()
        assert not home.latest_match_source_badge.isVisible()
        assert "まだ対局履歴がありません" in home.latest_match_summary_label.text()
        qtbot.mouseClick(home.review_latest_button, Qt.MouseButton.LeftButton)
        assert review_latest_hits == []

        # 既存「同じ設定ですぐ開始 →」はそのまま動作
        assert home.quick_start_button.text() == "同じ設定ですぐ開始 →"
        qtbot.mouseClick(home.quick_start_button, Qt.MouseButton.LeftButton)
        assert len(quick_start_configs) == 1

        # ヘッダーの対局履歴ボタン・下部リンク双方からシグナル発火
        qtbot.mouseClick(home.history_button, Qt.MouseButton.LeftButton)
        qtbot.mouseClick(home.open_history_link_button, Qt.MouseButton.LeftButton)
        assert len(open_history_hits) == 2

        # 状態 2: 通常（履歴あり・復帰ストリップなし）
        home.set_history_state(
            history_count=7,
            latest_match=LatestMatchSummary(
                summary_text="あなた vs アリス（竹） · 67手 · 勝ち · 2026-12-25",
                is_external_kif=False,
                match_id="m-007",
            ),
        )
        home.set_has_active_game(False)
        QApplication.processEvents()
        assert home.history_count_label.text() == "7"
        assert home.history_count_label.property("empty") == "false"
        assert home.review_latest_button.isEnabled()
        assert home.latest_match_caption_label.text() == "直前の対局"
        assert not home.latest_match_source_badge.isVisible()
        assert "67手" in home.latest_match_summary_label.text()
        qtbot.mouseClick(home.review_latest_button, Qt.MouseButton.LeftButton)
        assert len(review_latest_hits) == 1

        # 状態 3: 進行中復帰ストリップあり + 960px 狭小幅で見切れ・スクロール不要
        home.set_has_active_game(True, summary="コーチング・12手目・あなた=先手")
        QApplication.processEvents()
        assert home.active_game_strip.isVisible()
        assert home.body_scroll.verticalScrollBar().maximum() == 0
        assert home.body_scroll.horizontalScrollBar().maximum() == 0

        # ヘッダー内の全ボタン・バッジが見切れず収まること
        header = home.history_button.parentWidget()
        assert header is not None
        for widget in (
            home.history_button,
            home.history_count_label,
            home.audio_mute_button,
            home.audio_settings_button,
            home.mcp_badge,
        ):
            tl = widget.mapTo(header, widget.rect().topLeft())
            br = widget.mapTo(header, widget.rect().bottomRight())
            assert header.rect().contains(tl) and header.rect().contains(br), (
                f"ヘッダー要素が見切れ: {widget.objectName() or widget}, "
                f"tl={tl}, br={br}, header={header.rect()}"
            )

        # quick_start_frame 内全要素も見切れず収まること
        qs_rect = home.quick_start_frame.rect()
        for btn in (
            home.review_latest_button,
            home.quick_start_button,
            home.open_history_link_button,
        ):
            tl = btn.mapTo(home.quick_start_frame, btn.rect().topLeft())
            br = btn.mapTo(home.quick_start_frame, btn.rect().bottomRight())
            assert qs_rect.contains(tl) and qs_rect.contains(br)

        # 状態 4: 直近が外部 .kif
        home.set_history_state(
            history_count=128,
            latest_match=LatestMatchSummary(
                summary_text="sample.kif · 太郎 vs 花子 · 58手",
                is_external_kif=True,
                match_id="kif-128",
            ),
        )
        QApplication.processEvents()
        assert home.history_count_label.text() == "99+"
        assert format_history_count_badge(-3) == "0"
        assert home.latest_match_caption_label.text() == "直近の棋譜"
        assert home.latest_match_source_badge.isVisible()
        assert home.latest_match_source_badge.text() == "外部 .kif"
        assert home.review_latest_button.isEnabled()
    finally:
        home.close()
        qapp.setStyleSheet(prev_sheet)


def test_game_over_overlay_review_and_export_buttons_both_modes(
    qapp: QApplication,
    qtbot: Any,
) -> None:
    """終局オーバーレイ（通常・コーチング双方）に振り返り・.kif 書出導線があること."""
    prev_sheet = qapp.styleSheet()
    qapp.setStyleSheet(build_app_stylesheet())
    parent = QWidget()
    parent.resize(1020, 720)
    qtbot.addWidget(parent)
    overlay = GameOverOverlay(parent)
    parent.show()

    review_hits: list[int] = []
    export_hits: list[int] = []
    overlay.review_game_requested.connect(lambda: review_hits.append(1))
    overlay.export_kif_requested.connect(lambda: export_hits.append(1))

    res = GameResult(winner=Turn.SENTE, reason=GameEndReason.CHECKMATE)
    alice = get_preset_persona(PERSONA_ID_ALICE)
    try:
        # 通常対局モード（応答待ち中も新規ボタン含む全ボタン有効）
        overlay.set_review_waiting()
        overlay.show_result(res, human_turn=Turn.SENTE, move_count=41, persona=alice)
        assert overlay.review_game_button.isVisible()
        assert overlay.export_kif_button.isVisible()
        assert overlay.review_game_button.isEnabled()
        assert overlay.export_kif_button.isEnabled()
        assert overlay.rematch_button.isEnabled()
        assert overlay.close_button.isEnabled()
        assert overlay.home_button.isEnabled()

        qtbot.mouseClick(overlay.review_game_button, Qt.MouseButton.LeftButton)
        qtbot.mouseClick(overlay.export_kif_button, Qt.MouseButton.LeftButton)
        assert len(review_hits) == 1
        assert len(export_hits) == 1

        # コーチングモード
        overlay.show_result(
            res,
            human_turn=Turn.SENTE,
            move_count=67,
            persona=alice,
            game_mode=GameMode.COACHING,
            bot_strength_level=StrengthLevel.UME,
        )
        assert overlay.coaching_review_game_button.isVisible()
        assert overlay.coaching_export_kif_button.isVisible()
        assert overlay.coaching_review_game_button.isEnabled()
        assert overlay.coaching_export_kif_button.isEnabled()

        qtbot.mouseClick(overlay.coaching_review_game_button, Qt.MouseButton.LeftButton)
        qtbot.mouseClick(overlay.coaching_export_kif_button, Qt.MouseButton.LeftButton)
        assert len(review_hits) == 2
        assert len(export_hits) == 2

        # 狭小幅 (700x600) でも見切れないこと
        parent.resize(700, 600)
        qtbot.wait(20)
        assert overlay.card.width() <= parent.width()
        assert overlay.card.minimumSizeHint().width() <= parent.width()
        assert all(
            btn.isVisible()
            for btn in (
                overlay.coaching_review_game_button,
                overlay.coaching_export_kif_button,
            )
        )
    finally:
        overlay.shutdown()
        parent.close()
        qapp.setStyleSheet(prev_sheet)


def test_kif_io_dialog_import_encodings_dnd_and_actions(qtbot: Any, tmp_path: Path) -> None:
    """読込モーダル: UTF-8 / UTF-8-BOM / Shift-JIS 自動判定・D&D・対象選択・確定."""
    sjis_path = tmp_path / "game_sjis.kif"
    sjis_path.write_bytes(_SAMPLE_UTF8_KIF.encode("cp932"))

    bom_path = tmp_path / "game_bom.kif"
    bom_path.write_bytes(_SAMPLE_UTF8_KIF.encode("utf-8-sig"))

    picked = {"path": str(sjis_path)}
    dlg = KifIoDialog(
        mode=KIF_DIALOG_MODE_IMPORT,
        open_file_picker=lambda _parent: picked["path"],
    )
    qtbot.addWidget(dlg)
    dlg.show()

    results: list[KifImportResult] = []
    dlg.import_confirmed.connect(results.append)

    # 初期状態は確定ボタン無効
    assert not dlg.import_add_only_button.isEnabled()
    assert not dlg.import_and_review_button.isEnabled()

    # ファイル選択経由で Shift-JIS を読み込み
    qtbot.mouseClick(dlg.select_file_button, Qt.MouseButton.LeftButton)
    assert dlg.preview_card.isVisible()
    assert not dlg.error_card.isVisible()
    assert "Shift-JIS" in dlg.encoding_badge.text()
    assert "3手" in dlg.preview_meta_label.text()
    assert "平手" in dlg.preview_meta_label.text()
    assert "合格" in dlg.validation_status_label.text()
    assert dlg.import_add_only_button.isEnabled()
    assert dlg.import_and_review_button.isEnabled()

    # D&D イベントで UTF-8 BOM ファイルを読み込み
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(bom_path))])
    enter_ev = QDragEnterEvent(
        QPointF(10.0, 10.0),
        Qt.DropAction.CopyAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    dlg.drop_zone.dragEnterEvent(enter_ev)
    assert enter_ev.isAccepted()
    assert dlg.drop_zone.property("dragActive") == "true"

    dlg.drop_zone.dragLeaveEvent(QDragLeaveEvent())
    assert dlg.drop_zone.property("dragActive") == "false"

    drop_ev = QDropEvent(
        QPointF(10.0, 10.0),
        Qt.DropAction.CopyAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    dlg.drop_zone.dropEvent(drop_ev)
    assert drop_ev.isAccepted()
    assert "UTF-8 (BOM)" in dlg.encoding_badge.text()

    # 後手を選択して「履歴に追加のみ」
    dlg.advice_gote_radio.setChecked(True)
    qtbot.mouseClick(dlg.import_add_only_button, Qt.MouseButton.LeftButton)
    assert len(results) == 1
    assert results[0].advice_target_turn is Turn.GOTE
    assert results[0].open_review_immediately is False
    assert results[0].encoding == "utf-8-sig"
    assert results[0].record.total_moves == 3

    # 別インスタンスで UTF-8 読み込み → 「追加してすぐ振り返る →」
    dlg2 = KifIoDialog(mode=KIF_DIALOG_MODE_IMPORT)
    qtbot.addWidget(dlg2)
    dlg2.show()
    results2: list[KifImportResult] = []
    dlg2.import_confirmed.connect(results2.append)
    assert dlg2.load_from_bytes(_SAMPLE_UTF8_KIF.encode("utf-8"), source_name="u.kif") is True
    assert dlg2.encoding_badge.text() == "UTF-8"
    qtbot.mouseClick(dlg2.import_and_review_button, Qt.MouseButton.LeftButton)
    assert len(results2) == 1
    assert results2[0].advice_target_turn is Turn.SENTE
    assert results2[0].open_review_immediately is True


def test_kif_io_dialog_import_error_cases(qtbot: Any, tmp_path: Path) -> None:
    """読込モーダル: 非合法手・非対応手合割・デコード不可・ファイル不在で安全に拒否."""
    dlg = KifIoDialog(mode=KIF_DIALOG_MODE_IMPORT)
    qtbot.addWidget(dlg)
    dlg.show()

    # 1. 非合法手
    assert dlg.load_from_text(_SAMPLE_ILLEGAL_KIF, source_name="illegal.kif") is False
    assert dlg.error_card.isVisible()
    assert not dlg.preview_card.isVisible()
    assert not dlg.import_add_only_button.isEnabled()
    assert not dlg.import_and_review_button.isEnabled()
    assert dlg.error_detail_label.text().strip()

    # 2. 非対応手合割
    assert dlg.load_from_text(_SAMPLE_HANDICAP_KIF, source_name="handicap.kif") is False
    assert dlg.error_card.isVisible()
    assert "平手" in dlg.error_detail_label.text()

    # 3. デコード不可バイト列
    assert dlg.load_from_bytes(b"\x81\x00\xff\xfe\xfd", source_name="broken.kif") is False
    assert dlg.error_card.isVisible()
    assert "デコード" in dlg.error_detail_label.text()

    # 4. 存在しないファイルパス
    assert dlg.load_from_path(tmp_path / "does_not_exist.kif") is False
    assert dlg.error_card.isVisible()
    assert "開けませんでした" in dlg.error_detail_label.text()

    # 5. 空ファイル（0 バイト / 空白のみ）・0 手空棋譜
    for empty_bytes in (b"", b"   \r\n\t  "):
        assert dlg.load_from_bytes(empty_bytes, source_name="empty.kif") is False
        assert dlg.error_card.isVisible()
        assert not dlg.preview_card.isVisible()
        assert not dlg.import_add_only_button.isEnabled()
        assert not dlg.import_and_review_button.isEnabled()
        assert "空" in dlg.error_detail_label.text()

    for empty_text in ("", "  \n  "):
        assert dlg.load_from_text(empty_text, source_name="empty.kif") is False
        assert dlg.error_card.isVisible()
        assert "空" in dlg.error_detail_label.text()

    header_only = "#KIF version=2.0 encoding=UTF-8\n手合割：平手\n先手：A\n後手：B\n"
    assert dlg.load_from_text(header_only, source_name="zero_moves.kif") is False
    assert dlg.error_card.isVisible()
    assert "指し手" in dlg.error_detail_label.text()
    assert not dlg.import_add_only_button.isEnabled()

    # 6. ディレクトリ（非ファイル）およびサイズ上限超過の拒否
    subdir = tmp_path / "folder.kif"
    subdir.mkdir()
    assert dlg.load_from_path(subdir) is False
    assert dlg.error_card.isVisible()
    assert "非通常ファイル" in dlg.error_detail_label.text()

    oversized = tmp_path / "oversized.kif"
    with oversized.open("wb") as fp:
        fp.seek(MAX_KIF_FILE_BYTES)
        fp.write(b"a")
    assert dlg.load_from_path(oversized) is False
    assert dlg.error_card.isVisible()
    assert "サイズが大きすぎます" in dlg.error_detail_label.text()


def test_kif_io_dialog_export_options_preview_and_roundtrip(qtbot: Any, tmp_path: Path) -> None:
    """書出モーダル: 文字コード切替・コメント行有無・抜粋プレビュー・保存往復整合."""
    out_utf8 = tmp_path / "out_utf8.kif"
    out_sjis = tmp_path / "out_sjis.kif"
    save_target = {"path": str(out_utf8)}
    header = KifHeader(sente_name="先手テスト", gote_name="後手テスト")
    comments = {0: "序盤の振り返りメモ", 1: "角道を開けた好手"}

    dlg = KifIoDialog(
        mode=KIF_DIALOG_MODE_EXPORT,
        export_moves=_sample_moves(),
        export_header=header,
        export_result=GameResult(winner=Turn.SENTE, reason=GameEndReason.RESIGNATION),
        export_comments=comments,
        save_file_picker=lambda _parent, _name: save_target["path"],
    )
    qtbot.addWidget(dlg)
    dlg.show()

    exported: list[KifExportResult] = []
    dlg.export_confirmed.connect(exported.append)

    # 既定は UTF-8 + コメントあり
    assert dlg.selected_export_encoding == "utf-8"
    assert dlg.include_comments_enabled is True
    preview_default = dlg.export_preview_edit.toPlainText()
    assert "encoding=UTF-8" in preview_default
    assert "*序盤の振り返りメモ" in preview_default
    assert "*角道を開けた好手" in preview_default

    # コメント OFF でプレビューから * 行が消える
    dlg.include_comments_checkbox.setChecked(False)
    preview_no_comment = dlg.export_preview_edit.toPlainText()
    assert "*序盤の振り返りメモ" not in preview_no_comment
    assert "*角道を開けた好手" not in preview_no_comment

    # 保存（UTF-8）
    qtbot.mouseClick(dlg.export_save_button, Qt.MouseButton.LeftButton)
    assert len(exported) == 1
    assert out_utf8.exists()
    parsed_utf8 = parse_kif(out_utf8.read_bytes())
    assert parsed_utf8.source_encoding == "utf-8"
    assert parsed_utf8.total_moves == 3
    assert parsed_utf8.header_comment is None

    # Shift-JIS + コメントありで書き出し → 往復検証
    dlg2 = KifIoDialog(
        mode=KIF_DIALOG_MODE_EXPORT,
        export_moves=_sample_moves(),
        export_header=header,
        export_result=GameResult(winner=Turn.SENTE, reason=GameEndReason.RESIGNATION),
        export_comments=comments,
    )
    qtbot.addWidget(dlg2)
    dlg2.show()
    dlg2.export_sjis_radio.setChecked(True)
    assert dlg2.selected_export_encoding == "cp932"
    assert "encoding=Shift_JIS" in dlg2.export_preview_edit.toPlainText()
    assert dlg2.export_to_path(out_sjis) is True
    parsed_sjis = parse_kif(out_sjis.read_bytes())
    assert parsed_sjis.source_encoding == "cp932"
    assert parsed_sjis.header_comment == "序盤の振り返りメモ"
    assert parsed_sjis.entries[0].comment == "角道を開けた好手"

    # Shift-JIS で表現できない絵文字コメントはプレビュー時点で検知・無効化される
    dlg3 = KifIoDialog(
        mode=KIF_DIALOG_MODE_EXPORT,
        export_moves=_sample_moves(),
        export_header=header,
        export_comments={1: "好手🔥"},
    )
    qtbot.addWidget(dlg3)
    dlg3.show()
    assert not dlg3.export_error_card.isVisible()
    assert dlg3.export_save_button.isEnabled()

    dlg3.export_sjis_radio.setChecked(True)
    assert dlg3.export_error_card.isVisible()
    assert not dlg3.export_save_button.isEnabled()
    assert dlg3.export_to_path(tmp_path / "fail_sjis.kif") is False
    assert not (tmp_path / "fail_sjis.kif").exists()

    # コメント出力 OFF または UTF-8 復帰でエラー解消・ボタン再有効化
    dlg3.export_utf8_radio.setChecked(True)
    assert not dlg3.export_error_card.isVisible()
    assert dlg3.export_save_button.isEnabled()

    # ヘッダー文字コード置換は先頭 1 回のみに限定される（コメント内文字列を誤置換しない）
    preview_once = build_export_preview_text(
        _sample_moves(),
        header=header,
        comments={1: "参照: #KIF version=2.0 encoding=UTF-8"},
        encoding="cp932",
    )
    lines_once = preview_once.splitlines()
    assert lines_once[0] == "#KIF version=2.0 encoding=Shift_JIS"
    assert any(line == "*参照: #KIF version=2.0 encoding=UTF-8" for line in lines_once)
    assert isinstance(dlg3.cancel_button, QPushButton)
