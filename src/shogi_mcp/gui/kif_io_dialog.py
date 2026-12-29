"""`.kif` (KIF v2.0) 読み込み／書き出し共通モーダルダイアログ (CN-PLAY-010)."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QDragEnterEvent, QDragLeaveEvent, QDropEvent
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from shogi_mcp.domain import (
    GameResult,
    KifHeader,
    KifParseError,
    KifRecord,
    Move,
    Turn,
    export_kif,
    export_kif_bytes,
    parse_kif,
)
from shogi_mcp.gui.icons import apply_button_icon, load_svg_icon_pixmap
from shogi_mcp.gui.mcp_status_widget import refresh_widget_style

KIF_DIALOG_MODE_IMPORT = "import"
KIF_DIALOG_MODE_EXPORT = "export"
MAX_KIF_FILE_BYTES = 2 * 1024 * 1024
_MAX_PREVIEW_LINES = 24


@dataclass(frozen=True)
class KifImportResult:
    """`.kif` 読込モーダル確定時の結果オブジェクト."""

    record: KifRecord
    source_path: str | None
    encoding: str
    advice_target_turn: Turn
    open_review_immediately: bool


@dataclass(frozen=True)
class KifExportResult:
    """`.kif` 書出モーダル確定時の結果オブジェクト."""

    output_path: str | None
    encoding: str
    include_comments: bool
    data: bytes


def format_encoding_label_ja(encoding: str | None) -> str:
    """文字コード識別子を表示用の日本語ラベルへ整形する."""
    if not encoding:
        return "UTF-8"
    lowered = encoding.strip().lower()
    if lowered == "utf-8-sig":
        return "UTF-8 (BOM)"
    if lowered in ("utf-8", "utf8"):
        return "UTF-8"
    if lowered in ("cp932", "shift_jis", "shift-jis", "sjis"):
        return "Shift-JIS (CP932)"
    return encoding


def build_export_preview_text(
    moves: Sequence[Move],
    *,
    header: KifHeader | None = None,
    result: GameResult | None = None,
    comments: Mapping[int, str] | None = None,
    include_comments: bool = True,
    encoding: str = "utf-8",
    max_lines: int = _MAX_PREVIEW_LINES,
) -> str:
    """書出モーダルの内容抜粋プレビュー文字列を生成する."""
    text = export_kif(
        moves,
        header=header,
        result=result,
        comments=comments,
        include_comments=include_comments,
    )
    if encoding.strip().lower() in ("cp932", "shift_jis", "shift-jis", "sjis"):
        text = text.replace(
            "#KIF version=2.0 encoding=UTF-8",
            "#KIF version=2.0 encoding=Shift_JIS",
            1,
        )
    lines = text.splitlines()
    if len(lines) <= max_lines:
        return "\n".join(lines)
    omitted = len(lines) - max_lines
    return "\n".join([*lines[:max_lines], f"...（以下 {omitted} 行を省略）"])


def _default_open_file_picker(parent: QWidget) -> str:
    path, _ = QFileDialog.getOpenFileName(
        parent,
        ".kif 棋譜ファイルを選択",
        "",
        "KIF 棋譜 (*.kif *.kifu);;すべてのファイル (*.*)",
    )
    return path


def _default_save_file_picker(parent: QWidget, default_filename: str) -> str:
    path, _ = QFileDialog.getSaveFileName(
        parent,
        ".kif 棋譜ファイルの保存先を選択",
        default_filename,
        "KIF 棋譜 (*.kif);;すべてのファイル (*.*)",
    )
    return path


class KifDropZone(QFrame):
    """ドラッグ & ドロップおよびファイル選択を受け付ける `.kif` 読込ゾーン."""

    file_dropped = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("panelRole", "kifDropZone")
        self.setProperty("dragActive", "false")
        self.setAcceptDrops(True)

    def _set_drag_active(self, active: bool) -> None:
        self.setProperty("dragActive", "true" if active else "false")
        refresh_widget_style(self)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        mime = event.mimeData()
        if mime.hasUrls() and any(url.isLocalFile() for url in mime.urls()):
            self._set_drag_active(True)
            event.acceptProposedAction()
            return
        event.ignore()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:
        self._set_drag_active(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        self._set_drag_active(False)
        mime = event.mimeData()
        for url in mime.urls():
            if url.isLocalFile():
                local_path = url.toLocalFile()
                if local_path:
                    event.acceptProposedAction()
                    self.file_dropped.emit(local_path)
                    return
        event.ignore()


class KifIoDialog(QDialog):
    """`.kif` 棋譜ファイルの読込（検証プレビュー付き）／書出を行う共通モーダル."""

    import_confirmed = Signal(object)
    export_confirmed = Signal(object)

    def __init__(
        self,
        *,
        mode: str = KIF_DIALOG_MODE_IMPORT,
        export_moves: Sequence[Move] = (),
        export_header: KifHeader | None = None,
        export_result: GameResult | None = None,
        export_comments: Mapping[int, str] | None = None,
        default_export_filename: str = "shogi_match.kif",
        open_file_picker: Callable[[QWidget], str] | None = None,
        save_file_picker: Callable[[QWidget, str], str] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        if mode not in (KIF_DIALOG_MODE_IMPORT, KIF_DIALOG_MODE_EXPORT):
            raise ValueError(f"Unsupported KifIoDialog mode: {mode!r}")

        self._mode = mode
        self._open_file_picker = (
            open_file_picker if open_file_picker is not None else _default_open_file_picker
        )
        self._save_file_picker = (
            save_file_picker if save_file_picker is not None else _default_save_file_picker
        )

        # 読込モード状態
        self._loaded_record: KifRecord | None = None
        self._loaded_source_path: str | None = None
        self._loaded_encoding: str = "utf-8"
        self._import_result: KifImportResult | None = None

        # 書出モード状態
        self._export_moves: tuple[Move, ...] = tuple(export_moves)
        self._export_header = export_header if export_header is not None else KifHeader()
        self._export_result = export_result
        self._export_comments: dict[int, str] = (
            dict(export_comments) if export_comments is not None else {}
        )
        self._default_export_filename = default_export_filename
        self._export_output_result: KifExportResult | None = None

        self.setProperty("dialogRole", "modal")
        self.setModal(True)
        self.setMinimumWidth(560)

        if self._mode == KIF_DIALOG_MODE_IMPORT:
            self.setWindowTitle(".kif 棋譜を読み込む")
            self._build_import_ui()
        else:
            self.setWindowTitle(".kif 棋譜を書き出す")
            self._build_export_ui()

    @property
    def mode(self) -> str:
        """ダイアログの表示モード（`import` / `export`）."""
        return self._mode

    @property
    def loaded_record(self) -> KifRecord | None:
        """現在読込・検証成功済みの `KifRecord`（未読込・エラー時は None）."""
        return self._loaded_record

    @property
    def selected_advice_turn(self) -> Turn:
        """読込モードで選択中のアドバイス対象手番（先手／後手）."""
        if self._mode == KIF_DIALOG_MODE_IMPORT and self.advice_gote_radio.isChecked():
            return Turn.GOTE
        return Turn.SENTE

    @property
    def selected_export_encoding(self) -> str:
        """書出モードで選択中の文字コード識別子（`utf-8` / `cp932`）."""
        if self._mode == KIF_DIALOG_MODE_EXPORT and self.export_sjis_radio.isChecked():
            return "cp932"
        return "utf-8"

    @property
    def include_comments_enabled(self) -> bool:
        """書出モードで振り返りコメント行出力が有効かどうか."""
        if self._mode == KIF_DIALOG_MODE_EXPORT:
            return self.include_comments_checkbox.isChecked()
        return True

    @property
    def import_result(self) -> KifImportResult | None:
        """確定した読込結果（未確定時は None）."""
        return self._import_result

    @property
    def export_result_data(self) -> KifExportResult | None:
        """確定した書出結果（未確定時は None）."""
        return self._export_output_result

    def _build_import_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        heading_row = QHBoxLayout()
        heading_row.setSpacing(6)
        heading_icon = QLabel(self)
        heading_icon.setFixedSize(18, 18)
        heading_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        imp_pm = load_svg_icon_pixmap("import_kif", color_token="text-primary", size_px=16)
        if not imp_pm.isNull():
            heading_icon.setPixmap(imp_pm)
        heading_row.addWidget(heading_icon)
        heading = QLabel(".kif 棋譜を読み込む", self)
        heading.setProperty("labelRole", "sectionTitle")
        heading_row.addWidget(heading, 1)
        root.addLayout(heading_row)

        desc = QLabel(
            "平手初期局面の .kif ファイル（UTF-8 / Shift-JIS 自動判定）を読み込み、"
            "全手の合法手を検証して対局履歴へ取り込みます。",
            self,
        )
        desc.setProperty("labelRole", "muted")
        desc.setWordWrap(True)
        root.addWidget(desc)

        # ドロップゾーン + ファイル選択
        self.drop_zone = KifDropZone(self)
        self.drop_zone.file_dropped.connect(self.load_from_path)
        dz_layout = QVBoxLayout(self.drop_zone)
        dz_layout.setContentsMargins(16, 18, 16, 18)
        dz_layout.setSpacing(8)
        dz_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        dz_label = QLabel("ここに .kif ファイルをドラッグ＆ドロップ", self.drop_zone)
        dz_label.setProperty("labelRole", "sectionTitle")
        dz_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        dz_layout.addWidget(dz_label)

        dz_sub = QLabel("または", self.drop_zone)
        dz_sub.setProperty("labelRole", "muted")
        dz_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        dz_layout.addWidget(dz_sub)

        self.select_file_button = QPushButton("ファイルを選択…", self.drop_zone)
        self.select_file_button.setProperty("btnRole", "secondary")
        self.select_file_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.select_file_button.clicked.connect(self._on_pick_import_file)
        dz_layout.addWidget(self.select_file_button, 0, Qt.AlignmentFlag.AlignHCenter)
        root.addWidget(self.drop_zone)

        # エラー表示カード（不正形式・非合法手・非対応手合割等）
        self.error_card = QFrame(self)
        self.error_card.setProperty("panelRole", "kifErrorCard")
        err_layout = QVBoxLayout(self.error_card)
        err_layout.setContentsMargins(14, 10, 14, 10)
        err_layout.setSpacing(4)

        err_title_row = QHBoxLayout()
        err_title_row.setSpacing(6)
        err_icon = QLabel(self.error_card)
        err_icon.setFixedSize(16, 16)
        err_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        err_pm = load_svg_icon_pixmap("warning", color_token="status-error-text", size_px=15)
        if not err_pm.isNull():
            err_icon.setPixmap(err_pm)
        err_title_row.addWidget(err_icon)
        self.error_title_label = QLabel("棋譜を読み込めませんでした", self.error_card)
        self.error_title_label.setProperty("statusTextRole", "error")
        err_title_row.addWidget(self.error_title_label, 1)
        err_layout.addLayout(err_title_row)

        self.error_detail_label = QLabel("", self.error_card)
        self.error_detail_label.setProperty("labelRole", "kifErrorText")
        self.error_detail_label.setWordWrap(True)
        err_layout.addWidget(self.error_detail_label)
        self.error_card.setVisible(False)
        root.addWidget(self.error_card)

        # 検証プレビューカード
        self.preview_card = QFrame(self)
        self.preview_card.setProperty("panelRole", "kifPreviewCard")
        prev_layout = QVBoxLayout(self.preview_card)
        prev_layout.setContentsMargins(14, 12, 14, 12)
        prev_layout.setSpacing(6)

        header_row = QHBoxLayout()
        header_row.setSpacing(8)
        self.source_name_label = QLabel("", self.preview_card)
        self.source_name_label.setProperty("labelRole", "sectionTitle")
        header_row.addWidget(self.source_name_label, 1)

        self.encoding_badge = QLabel("", self.preview_card)
        self.encoding_badge.setProperty("badgeRole", "kifEncoding")
        header_row.addWidget(self.encoding_badge)
        prev_layout.addLayout(header_row)

        self.preview_meta_label = QLabel("", self.preview_card)
        self.preview_meta_label.setProperty("labelRole", "muted")
        self.preview_meta_label.setWordWrap(True)
        prev_layout.addWidget(self.preview_meta_label)

        self.preview_players_label = QLabel("", self.preview_card)
        self.preview_players_label.setProperty("labelRole", "muted")
        self.preview_players_label.setWordWrap(True)
        prev_layout.addWidget(self.preview_players_label)

        self.validation_status_label = QLabel("", self.preview_card)
        self.validation_status_label.setProperty("labelRole", "kifSuccessText")
        self.validation_status_label.setWordWrap(True)
        prev_layout.addWidget(self.validation_status_label)
        self.preview_card.setVisible(False)
        root.addWidget(self.preview_card)

        # アドバイス対象（先手／後手）選択
        advice_card = QFrame(self)
        advice_card.setProperty("panelRole", "card")
        advice_layout = QHBoxLayout(advice_card)
        advice_layout.setContentsMargins(14, 10, 14, 10)
        advice_layout.setSpacing(12)

        advice_caption = QLabel("アドバイス対象（あなた視点）", advice_card)
        advice_caption.setProperty("labelRole", "cardCaption")
        advice_layout.addWidget(advice_caption)

        self.advice_group = QButtonGroup(self)
        self.advice_sente_radio = QRadioButton("☗ 先手", advice_card)
        self.advice_gote_radio = QRadioButton("☖ 後手", advice_card)
        self.advice_sente_radio.setChecked(True)
        self.advice_group.addButton(self.advice_sente_radio)
        self.advice_group.addButton(self.advice_gote_radio)
        advice_layout.addWidget(self.advice_sente_radio)
        advice_layout.addWidget(self.advice_gote_radio)
        advice_layout.addStretch(1)
        root.addWidget(advice_card)

        # フッターボタン
        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.cancel_button = QPushButton("キャンセル", self)
        self.cancel_button.setProperty("btnRole", "secondary")
        self.cancel_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_button.clicked.connect(self.reject)
        footer.addWidget(self.cancel_button)
        footer.addStretch(1)

        self.import_add_only_button = QPushButton("履歴に追加のみ", self)
        self.import_add_only_button.setProperty("btnRole", "secondary")
        self.import_add_only_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.import_add_only_button.setEnabled(False)
        self.import_add_only_button.clicked.connect(lambda: self._confirm_import(False))
        footer.addWidget(self.import_add_only_button)

        self.import_and_review_button = QPushButton("追加してすぐ振り返る", self)
        apply_button_icon(
            self.import_and_review_button,
            "arrow_right",
            color_token="text-on-accent",
            size_px=14,
        )
        self.import_and_review_button.setProperty("btnRole", "primary")
        self.import_and_review_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.import_and_review_button.setEnabled(False)
        self.import_and_review_button.clicked.connect(lambda: self._confirm_import(True))
        footer.addWidget(self.import_and_review_button)
        root.addLayout(footer)

    def _build_export_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        heading_row = QHBoxLayout()
        heading_row.setSpacing(6)
        heading_icon = QLabel(self)
        heading_icon.setFixedSize(18, 18)
        heading_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        exp_pm = load_svg_icon_pixmap("export_kif", color_token="text-primary", size_px=16)
        if not exp_pm.isNull():
            heading_icon.setPixmap(exp_pm)
        heading_row.addWidget(heading_icon)
        heading = QLabel(".kif 棋譜を書き出す", self)
        heading.setProperty("labelRole", "sectionTitle")
        heading_row.addWidget(heading, 1)
        root.addLayout(heading_row)

        options_card = QFrame(self)
        options_card.setProperty("panelRole", "card")
        opt_layout = QVBoxLayout(options_card)
        opt_layout.setContentsMargins(14, 12, 14, 12)
        opt_layout.setSpacing(10)

        enc_row = QHBoxLayout()
        enc_row.setSpacing(12)
        enc_caption = QLabel("文字コード", options_card)
        enc_caption.setProperty("labelRole", "cardCaption")
        enc_row.addWidget(enc_caption)

        self.encoding_group = QButtonGroup(self)
        self.export_utf8_radio = QRadioButton("UTF-8（推奨）", options_card)
        self.export_sjis_radio = QRadioButton("Shift-JIS（CP932）", options_card)
        self.export_utf8_radio.setChecked(True)
        self.encoding_group.addButton(self.export_utf8_radio)
        self.encoding_group.addButton(self.export_sjis_radio)
        self.export_utf8_radio.toggled.connect(lambda _checked: self._refresh_export_preview())
        self.export_sjis_radio.toggled.connect(lambda _checked: self._refresh_export_preview())
        enc_row.addWidget(self.export_utf8_radio)
        enc_row.addWidget(self.export_sjis_radio)
        enc_row.addStretch(1)
        opt_layout.addLayout(enc_row)

        self.include_comments_checkbox = QCheckBox(
            "振り返りコメント行（*）を出力する",
            options_card,
        )
        self.include_comments_checkbox.setChecked(True)
        self.include_comments_checkbox.toggled.connect(
            lambda _checked: self._refresh_export_preview()
        )
        opt_layout.addWidget(self.include_comments_checkbox)
        root.addWidget(options_card)

        preview_caption = QLabel("内容抜粋プレビュー", self)
        preview_caption.setProperty("labelRole", "cardCaption")
        root.addWidget(preview_caption)

        self.export_preview_edit = QPlainTextEdit(self)
        self.export_preview_edit.setReadOnly(True)
        self.export_preview_edit.setMinimumHeight(180)
        root.addWidget(self.export_preview_edit)

        self.export_error_card = QFrame(self)
        self.export_error_card.setProperty("panelRole", "kifErrorCard")
        err_layout = QVBoxLayout(self.export_error_card)
        err_layout.setContentsMargins(14, 10, 14, 10)
        self.export_error_label = QLabel("", self.export_error_card)
        self.export_error_label.setProperty("labelRole", "kifErrorText")
        self.export_error_label.setWordWrap(True)
        err_layout.addWidget(self.export_error_label)
        self.export_error_card.setVisible(False)
        root.addWidget(self.export_error_card)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.cancel_button = QPushButton("キャンセル", self)
        self.cancel_button.setProperty("btnRole", "secondary")
        self.cancel_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_button.clicked.connect(self.reject)
        footer.addWidget(self.cancel_button)
        footer.addStretch(1)

        self.export_save_button = QPushButton("保存先を選んで書き出す…", self)
        self.export_save_button.setProperty("btnRole", "primary")
        self.export_save_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.export_save_button.clicked.connect(self._on_pick_export_file)
        footer.addWidget(self.export_save_button)
        root.addLayout(footer)

        self._refresh_export_preview()

    def _set_import_error(self, message: str) -> None:
        self._loaded_record = None
        self._loaded_source_path = None
        self.preview_card.setVisible(False)
        self.error_detail_label.setText(message)
        self.error_card.setVisible(True)
        self.import_add_only_button.setEnabled(False)
        self.import_and_review_button.setEnabled(False)

    def _set_import_record(
        self,
        record: KifRecord,
        *,
        source_name: str,
        source_path: str | None,
    ) -> None:
        self._loaded_record = record
        self._loaded_source_path = source_path
        self._loaded_encoding = record.source_encoding or "utf-8"

        self.error_card.setVisible(False)
        self.source_name_label.setText(source_name)
        self.encoding_badge.setText(format_encoding_label_ja(self._loaded_encoding))

        result_text = record.result.summary_ja if record.result is not None else "未終局／不明"
        self.preview_meta_label.setText(
            f"手合割: {record.header.handicap} ／ 総手数: {record.total_moves}手 ／ "
            f"終局: {result_text}"
        )
        self.preview_players_label.setText(
            f"☗ 先手: {record.header.sente_name}　／　☖ 後手: {record.header.gote_name}"
        )
        self.validation_status_label.setText(f"全 {record.total_moves}手の合法手検証に合格しました")
        self.preview_card.setVisible(True)
        self.import_add_only_button.setEnabled(True)
        self.import_and_review_button.setEnabled(True)

    def _validate_non_empty_record(self, record: KifRecord) -> bool:
        """0 手かつ終局情報なしの空棋譜を拒否する."""
        if record.total_moves == 0 and record.result is None:
            self._set_import_error(
                "棋譜に指し手が含まれていません。1手以上の手順または終局情報を含む"
                " .kif ファイルを選択してください。"
            )
            return False
        return True

    def load_from_bytes(
        self,
        data: bytes,
        *,
        source_name: str = "棋譜.kif",
        source_path: str | None = None,
    ) -> bool:
        """バイト列を自動文字コード判定・厳格検証して読込プレビューへ反映する."""
        if self._mode != KIF_DIALOG_MODE_IMPORT:
            raise RuntimeError("load_from_bytes is only available in import mode.")
        if not data.strip():
            self._set_import_error("ファイルが空です。有効な .kif 棋譜を選択してください。")
            return False
        try:
            record = parse_kif(data)
        except KifParseError as exc:
            self._set_import_error(exc.message)
            return False
        if not self._validate_non_empty_record(record):
            return False
        self._set_import_record(record, source_name=source_name, source_path=source_path)
        return True

    def load_from_text(
        self,
        text: str,
        *,
        source_name: str = "棋譜.kif",
        source_path: str | None = None,
    ) -> bool:
        """UTF-8 文字列を厳格検証して読込プレビューへ反映する."""
        if self._mode != KIF_DIALOG_MODE_IMPORT:
            raise RuntimeError("load_from_text is only available in import mode.")
        if not text.strip():
            self._set_import_error("棋譜データが空です。有効な .kif 棋譜を選択してください。")
            return False
        try:
            record = parse_kif(text)
        except KifParseError as exc:
            self._set_import_error(exc.message)
            return False
        if not self._validate_non_empty_record(record):
            return False
        self._set_import_record(record, source_name=source_name, source_path=source_path)
        return True

    def load_from_path(self, path: str | Path) -> bool:
        """ローカル `.kif` ファイルを読み込み、文字コード判定・合法手検証を行う."""
        if self._mode != KIF_DIALOG_MODE_IMPORT:
            raise RuntimeError("load_from_path is only available in import mode.")
        target = Path(path)
        try:
            if not target.exists():
                self._set_import_error(f"ファイルを開けませんでした: {target.name}")
                return False
            if not target.is_file():
                self._set_import_error(f"フォルダや非通常ファイルは読み込めません: {target.name}")
                return False
            file_size = target.stat().st_size
            if file_size > MAX_KIF_FILE_BYTES:
                limit_mib = MAX_KIF_FILE_BYTES / (1024 * 1024)
                actual_mib = file_size / (1024 * 1024)
                self._set_import_error(
                    f"ファイルサイズが大きすぎます（{actual_mib:.1f} MiB / "
                    f"上限 {limit_mib:.1f} MiB）。"
                )
                return False
            raw = target.read_bytes()
        except OSError as exc:
            self._set_import_error(f"ファイルを開けませんでした: {exc}")
            return False
        return self.load_from_bytes(raw, source_name=target.name, source_path=str(target))

    def _on_pick_import_file(self) -> None:
        selected = self._open_file_picker(self)
        if selected:
            self.load_from_path(selected)

    def _confirm_import(self, open_review_immediately: bool) -> None:
        if self._loaded_record is None:
            return
        result = KifImportResult(
            record=self._loaded_record,
            source_path=self._loaded_source_path,
            encoding=self._loaded_encoding,
            advice_target_turn=self.selected_advice_turn,
            open_review_immediately=open_review_immediately,
        )
        self._import_result = result
        self.import_confirmed.emit(result)
        self.accept()

    def _refresh_export_preview(self) -> None:
        encoding = self.selected_export_encoding
        include_comments = self.include_comments_checkbox.isChecked()
        try:
            preview = build_export_preview_text(
                self._export_moves,
                header=self._export_header,
                result=self._export_result,
                comments=self._export_comments,
                include_comments=include_comments,
                encoding=encoding,
            )
        except KifParseError as exc:
            self.export_preview_edit.setPlainText("")
            self.export_error_label.setText(exc.message)
            self.export_error_card.setVisible(True)
            self.export_save_button.setEnabled(False)
            return

        self.export_preview_edit.setPlainText(preview)
        try:
            export_kif_bytes(
                self._export_moves,
                header=self._export_header,
                result=self._export_result,
                comments=self._export_comments,
                include_comments=include_comments,
                encoding=encoding,
            )
        except KifParseError as exc:
            self.export_error_label.setText(exc.message)
            self.export_error_card.setVisible(True)
            self.export_save_button.setEnabled(False)
            return

        self.export_error_card.setVisible(False)
        self.export_save_button.setEnabled(True)

    def build_export_bytes(self) -> bytes:
        """現在の書出オプションで KIF バイト列を生成する."""
        if self._mode != KIF_DIALOG_MODE_EXPORT:
            raise RuntimeError("build_export_bytes is only available in export mode.")
        return export_kif_bytes(
            self._export_moves,
            header=self._export_header,
            result=self._export_result,
            comments=self._export_comments,
            include_comments=self.include_comments_checkbox.isChecked(),
            encoding=self.selected_export_encoding,
        )

    def export_to_path(self, path: str | Path) -> bool:
        """現在の書出オプションで指定パスへ `.kif` を保存し、成功時に確定通知を発火する."""
        if self._mode != KIF_DIALOG_MODE_EXPORT:
            raise RuntimeError("export_to_path is only available in export mode.")
        encoding = self.selected_export_encoding
        include_comments = self.include_comments_checkbox.isChecked()
        try:
            data = self.build_export_bytes()
            target = Path(path)
            target.write_bytes(data)
        except (KifParseError, OSError) as exc:
            message = (
                exc.message if isinstance(exc, KifParseError) else f"保存に失敗しました: {exc}"
            )
            self.export_error_label.setText(message)
            self.export_error_card.setVisible(True)
            return False

        self.export_error_card.setVisible(False)
        result = KifExportResult(
            output_path=str(target),
            encoding=encoding,
            include_comments=include_comments,
            data=data,
        )
        self._export_output_result = result
        self.export_confirmed.emit(result)
        self.accept()
        return True

    def _on_pick_export_file(self) -> None:
        selected = self._save_file_picker(self, self._default_export_filename)
        if selected:
            self.export_to_path(selected)
