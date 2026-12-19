"""ShogiBoardWidget / CapturedPiecesWidget / PromotionDialog / GameSignalBridge の GUI テスト."""

from __future__ import annotations

import ast
import re
import threading
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QPoint, Qt
from PySide6.QtWidgets import QWidget

from shogi_mcp.application import GameApplicationService, GameSnapshot
from shogi_mcp.domain import (
    CapturedPieces,
    ChatMessage,
    Move,
    Participant,
    PieceType,
    Square,
    Turn,
    format_board_human,
    generate_legal_moves,
    sfen_to_position,
)
from shogi_mcp.gui import (
    THEME_TOKENS,
    CapturedPiecesWidget,
    GameSignalBridge,
    PromotionDialog,
    ShogiBoardWidget,
    build_app_stylesheet,
    token_color,
)

_HEX_COLOR_RE = re.compile(r"#[0-9A-Fa-f]{6}\b|#[0-9A-Fa-f]{3}\b")
_GUI_DIR = Path(__file__).resolve().parents[2] / "src" / "shogi_mcp" / "gui"


def _advance_to_pawn_in_hand(service: GameApplicationService) -> GameSnapshot:
    """飛車先歩交換で先手持ち駒に歩を持ち、2 筋に歩なし・7 筋に歩ありの局面を作る."""
    for participant, usi in (
        (Participant.HUMAN, "7g7f"),
        (Participant.AGENT, "8c8d"),
        (Participant.HUMAN, "2g2f"),
        (Participant.AGENT, "8d8e"),
        (Participant.HUMAN, "2f2e"),
        (Participant.AGENT, "3c3d"),
        (Participant.HUMAN, "2e2d"),
        (Participant.AGENT, "2c2d"),
        (Participant.HUMAN, "2h2d"),
        (Participant.AGENT, "8e8f"),
    ):
        service.apply_move(participant, usi)
    return service.get_snapshot()


def _relative_luminance(hex_color: str) -> float:
    """WCAG 2.1 相対輝度を算出する."""
    rgb = [int(hex_color[i : i + 2], 16) / 255.0 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    """WCAG 2.1 コントラスト比を算出する."""
    l1 = _relative_luminance(fg_hex)
    l2 = _relative_luminance(bg_hex)
    lighter, darker = max(l1, l2), min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


def test_theme_stylesheet_contains_all_tokens_and_no_hardcoded_hex_in_other_gui_files() -> None:
    """`theme.py` が唯一のカラー正本であり、和モダン QSS・コントラスト・Hex 禁止を満たすこと."""
    qss = build_app_stylesheet()
    assert len(THEME_TOKENS) >= 50
    assert THEME_TOKENS["surface-window"] == "#F7F4EE"
    assert THEME_TOKENS["board-surface"] == "#E6C17A"
    assert THEME_TOKENS["board-frame-accent"] == "#B8864B"
    assert THEME_TOKENS["accent-primary"] == "#2E7D5B"
    assert THEME_TOKENS["accent-warning"] == "#D97706"
    assert THEME_TOKENS["text-primary"] == "#262A30"
    assert token_color("accent-primary").isValid()
    assert token_color("accent-primary", alpha=128).alpha() == 128

    # 主要ステータスバッジ・チャット・選択カードの WCAG AA コントラスト基準（4.5:1 以上）を検証
    for fg_key, bg_key in (
        ("text-on-accent", "status-human"),
        ("text-on-accent", "status-agent-wait"),
        ("text-on-accent", "status-finished"),
        ("status-connected-text", "status-connected-bg"),
        ("status-connected-text", "accent-primary-soft"),
        ("status-connected-text", "chat-human-bg"),
        ("text-primary", "chat-human-bg"),
        ("text-primary", "chat-agent-bg"),
        ("text-secondary", "chat-agent-bg"),
        ("status-waiting-text", "status-waiting-bg"),
        ("status-waiting-text", "surface-panel"),
        ("status-error-text", "status-error-bg"),
    ):
        ratio = _contrast_ratio(THEME_TOKENS[fg_key], THEME_TOKENS[bg_key])
        assert ratio >= 4.5, f"{fg_key} on {bg_key} contrast ratio too low: {ratio:.2f}"

    for selector in (
        'QFrame[panelRole="homeCard"]',
        'QFrame[panelRole="slimHeader"]',
        'QFrame[panelRole="modalCard"]',
        'QFrame[panelRole="overlayCard"]',
        'QFrame[panelRole="overlayMeta"]',
        'QFrame[panelRole="chatPanel"]',
        'QFrame[panelRole="chatGuideBar"]',
        'QFrame[panelRole="komadai"]',
        'QFrame[bubbleRole="human"]',
        'QFrame[bubbleRole="agent"]',
        'QLabel[badgeRole="moveTag"]',
        'QLabel[badgeRole="gameOver"]',
        'QPushButton[badgeRole="connected"]',
        'QPushButton[badgeRole="waiting"]',
        'QPushButton[badgeRole="error"]',
        'QPushButton[btnRole="guideAction"]',
        'QPushButton[btnRole="chatSend"]',
        'QPlainTextEdit[inputRole="chatInput"]',
        'QFrame[panelRole="chatComposer"]',
        'QFrame[statusCardRole="connected"]',
        'QFrame[statusCardRole="waiting"]',
        'QFrame[statusCardRole="error"]',
        'QLabel[statusTextRole="connected"]',
        'QLabel[statusTextRole="waiting"]',
        'QLabel[statusTextRole="error"]',
        'QPushButton[btnRole="turnCard"][selected="true"]:hover',
        'QPushButton[btnRole="handPiece"][selected="true"]:hover',
        'QPushButton[btnRole="handPiece"]:pressed',
        'QPushButton[btnRole="handPiece"]:disabled',
    ):
        assert selector in qss, f"Missing QSS selector: {selector}"

    for py_file in _GUI_DIR.glob("*.py"):
        if py_file.name == "theme.py":
            continue
        source = py_file.read_text(encoding="utf-8")
        assert _HEX_COLOR_RE.search(source) is None, f"Hex color found in {py_file.name}"


def test_gui_layer_does_not_import_mcp_server() -> None:
    """GUI 層が `shogi_mcp.mcp_server` を直接 import しないレイヤー境界検証."""
    for py_file in _GUI_DIR.glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("shogi_mcp.mcp_server")
            elif isinstance(node, ast.ImportFrom) and node.module is not None:
                assert not node.module.startswith("shogi_mcp.mcp_server")


def test_board_selects_piece_highlights_legal_moves_and_emits_move(qtbot: Any) -> None:
    """盤上の自駒選択で合法移動先のみハイライトし、移動先クリックで着手シグナルを発火すること."""
    service = GameApplicationService()
    snapshot = service.get_snapshot()

    board = ShogiBoardWidget()
    qtbot.addWidget(board)
    board.update_snapshot(snapshot)

    emitted: list[Move] = []
    board.move_requested.connect(emitted.append)

    sq_77 = Square(file=7, rank=7)
    sq_76 = Square(file=7, rank=6)

    qtbot.mouseClick(board, Qt.MouseButton.LeftButton, pos=board.square_center(sq_77))
    assert board.selected_square == sq_77
    assert board.highlighted_targets == frozenset({sq_76})
    assert board.cell_state(sq_77) == "selected"
    assert board.cell_state(sq_76) == "legal"

    qtbot.mouseClick(board, Qt.MouseButton.LeftButton, pos=board.square_center(sq_76))
    assert emitted == [Move(from_square=sq_77, to_square=sq_76, promote=False)]
    assert board.selected_square is None
    assert board.highlighted_targets == frozenset()

    # 盤外クリックでも選択解除されること
    qtbot.mouseClick(board, Qt.MouseButton.LeftButton, pos=board.square_center(sq_77))
    assert board.selected_square == sq_77
    qtbot.mouseClick(board, Qt.MouseButton.LeftButton, pos=QPoint(1, 1))
    assert board.selected_square is None


def test_board_promotion_choice_promote_keep_and_cancel(qtbot: Any) -> None:
    """成り・不成の双方選択可能な移動で、成る／成らない／キャンセルが正しく分岐すること."""
    service = GameApplicationService()
    service.apply_move(Participant.HUMAN, "7g7f")
    service.apply_move(Participant.AGENT, "3c3d")
    snapshot = service.get_snapshot()

    choices: list[bool | None] = [True, False, None]
    recorded_prompts: list[tuple[str, str]] = []

    def fake_chooser(_parent: QWidget | None, base_kanji: str, promoted_kanji: str) -> bool | None:
        recorded_prompts.append((base_kanji, promoted_kanji))
        return choices.pop(0)

    board = ShogiBoardWidget(promotion_chooser=fake_chooser)
    qtbot.addWidget(board)
    board.update_snapshot(snapshot)

    emitted: list[Move] = []
    board.move_requested.connect(emitted.append)

    sq_88 = Square(file=8, rank=8)
    sq_22 = Square(file=2, rank=2)

    # 1. 成る選択
    qtbot.mouseClick(board, Qt.MouseButton.LeftButton, pos=board.square_center(sq_88))
    qtbot.mouseClick(board, Qt.MouseButton.LeftButton, pos=board.square_center(sq_22))
    assert emitted[-1] == Move(from_square=sq_88, to_square=sq_22, promote=True)
    assert recorded_prompts[-1] == ("角", "馬")

    # 2. 成らない選択
    qtbot.mouseClick(board, Qt.MouseButton.LeftButton, pos=board.square_center(sq_88))
    qtbot.mouseClick(board, Qt.MouseButton.LeftButton, pos=board.square_center(sq_22))
    assert emitted[-1] == Move(from_square=sq_88, to_square=sq_22, promote=False)

    # 3. キャンセル時は着手シグナルを発火せず選択状態を維持する
    before_count = len(emitted)
    qtbot.mouseClick(board, Qt.MouseButton.LeftButton, pos=board.square_center(sq_88))
    qtbot.mouseClick(board, Qt.MouseButton.LeftButton, pos=board.square_center(sq_22))
    assert len(emitted) == before_count
    assert board.selected_square == sq_88


def test_board_mandatory_promotion_emits_without_dialog(qtbot: Any) -> None:
    """強制成り（1 二の歩が 1 一へ進む）はダイアログを出さず promote=True を発火すること."""
    # 本将棋 40 枚保存則を満たす強制成り局面（1 一空き・1 二先手歩・後手持ち駒に香 1）
    sfen = "lnsgkgsn1/1r5bP/ppppppppp/9/9/9/PPPPPPPP1/1B5R1/LNSGKGSNL b l 1"
    pos = sfen_to_position(sfen)
    snapshot = GameSnapshot(
        game_id=1,
        revision=1,
        position=pos,
        sfen=sfen,
        board_text=format_board_human(pos),
        human_turn=Turn.SENTE,
        agent_turn=Turn.GOTE,
        current_participant=Participant.HUMAN,
        last_move=None,
        move_history=(),
        legal_moves=generate_legal_moves(pos),
        result=None,
        chat_messages=(),
    )

    called = False

    def fail_if_called(_parent: QWidget | None, _base: str, _promoted: str) -> bool | None:
        nonlocal called
        called = True
        return True

    board = ShogiBoardWidget(promotion_chooser=fail_if_called)
    qtbot.addWidget(board)
    board.update_snapshot(snapshot)

    emitted: list[Move] = []
    board.move_requested.connect(emitted.append)

    sq_12 = Square(file=1, rank=2)
    sq_11 = Square(file=1, rank=1)
    qtbot.mouseClick(board, Qt.MouseButton.LeftButton, pos=board.square_center(sq_12))
    qtbot.mouseClick(board, Qt.MouseButton.LeftButton, pos=board.square_center(sq_11))

    assert not called
    assert emitted == [Move(from_square=sq_12, to_square=sq_11, promote=True)]


def test_board_promotion_guard_aborts_if_game_changes_during_dialog(qtbot: Any) -> None:
    """成り選択ダイアログ表示中に対局切替が発生した場合、旧局面の着手を破棄すること."""
    service = GameApplicationService()
    service.apply_move(Participant.HUMAN, "7g7f")
    service.apply_move(Participant.AGENT, "3c3d")
    old_snapshot = service.get_snapshot()

    board = ShogiBoardWidget()
    qtbot.addWidget(board)

    def switcher_chooser(_parent: QWidget | None, _base: str, _promoted: str) -> bool | None:
        # ダイアログ待機中に新規対局へ切り替わった状況を模擬
        new_snapshot = service.start_new_game(human_turn=Turn.SENTE, force=True)
        board.update_snapshot(new_snapshot)
        return True

    board._promotion_chooser = switcher_chooser
    board.update_snapshot(old_snapshot)

    emitted: list[Move] = []
    board.move_requested.connect(emitted.append)

    qtbot.mouseClick(
        board, Qt.MouseButton.LeftButton, pos=board.square_center(Square(file=8, rank=8))
    )
    qtbot.mouseClick(
        board, Qt.MouseButton.LeftButton, pos=board.square_center(Square(file=2, rank=2))
    )
    assert emitted == []


def test_promotion_dialog_buttons(qtbot: Any) -> None:
    """`PromotionDialog` の各ボタン押下で True / False / None が設定されること."""
    dlg_promote = PromotionDialog("角", "馬")
    qtbot.addWidget(dlg_promote)
    qtbot.mouseClick(dlg_promote.promote_button, Qt.MouseButton.LeftButton)
    assert dlg_promote.choice is True

    dlg_keep = PromotionDialog("角", "馬")
    qtbot.addWidget(dlg_keep)
    qtbot.mouseClick(dlg_keep.keep_button, Qt.MouseButton.LeftButton)
    assert dlg_keep.choice is False

    dlg_cancel = PromotionDialog("角", "馬")
    qtbot.addWidget(dlg_cancel)
    qtbot.mouseClick(dlg_cancel.cancel_button, Qt.MouseButton.LeftButton)
    assert dlg_cancel.choice is None


def test_captured_piece_drop_selection_and_board_highlight(qtbot: Any) -> None:
    """持ち駒の選択で合法打ち先のみハイライトし、クリックで打ち着手を発火すること."""
    service = GameApplicationService()
    snapshot = _advance_to_pawn_in_hand(service)

    captured_widget = CapturedPiecesWidget("あなたの持ち駒")
    board = ShogiBoardWidget()
    qtbot.addWidget(captured_widget)
    qtbot.addWidget(board)
    captured_widget.show()
    board.show()

    captured_widget.piece_selected.connect(board.select_drop_piece)
    board.selection_cleared.connect(captured_widget.clear_selection)

    board.update_snapshot(snapshot)
    captured_widget.update_captured(
        snapshot.position.captured_for(Turn.SENTE),
        interactive=True,
    )

    emitted: list[Move] = []
    board.move_requested.connect(emitted.append)

    # 歩を選択 → 二歩となる 7 筋のマス（7 五）や 1 段目はハイライトされないが、2 五は合法
    pawn_btn = captured_widget.button_for(PieceType.PAWN)
    assert pawn_btn.isVisible()
    qtbot.mouseClick(pawn_btn, Qt.MouseButton.LeftButton)
    assert captured_widget.selected_piece is PieceType.PAWN
    assert Square(file=7, rank=5) not in board.highlighted_targets
    assert Square(file=2, rank=1) not in board.highlighted_targets
    assert Square(file=2, rank=5) in board.highlighted_targets

    # 合法マス 2 五をクリックすると打ち着手シグナル発火＆持ち駒選択解除
    qtbot.mouseClick(
        board, Qt.MouseButton.LeftButton, pos=board.square_center(Square(file=2, rank=5))
    )
    assert emitted == [Move(to_square=Square(file=2, rank=5), drop_piece=PieceType.PAWN)]
    assert captured_widget.selected_piece is None


def test_chat_update_preserves_selection_and_state_change_clears_synchronously(qtbot: Any) -> None:
    """チャット追加のみでは選択状態を維持し、局面変化時は selection_cleared で同期解除すること."""
    service = GameApplicationService()
    snapshot = _advance_to_pawn_in_hand(service)

    captured_widget = CapturedPiecesWidget("あなたの持ち駒")
    board = ShogiBoardWidget()
    qtbot.addWidget(captured_widget)
    qtbot.addWidget(board)
    captured_widget.show()
    board.show()

    captured_widget.piece_selected.connect(board.select_drop_piece)
    board.selection_cleared.connect(captured_widget.clear_selection)

    board.update_snapshot(snapshot)
    captured_widget.update_captured(
        snapshot.position.captured_for(Turn.SENTE),
        interactive=True,
    )

    # 持ち駒の歩を選択した状態でチャットのみ追加 → 選択とハイライトが維持される (CN-PLAY-INV-003)
    qtbot.mouseClick(captured_widget.button_for(PieceType.PAWN), Qt.MouseButton.LeftButton)
    assert board.selected_drop is PieceType.PAWN
    assert captured_widget.selected_piece is PieceType.PAWN

    service.send_chat(Participant.AGENT, "長考中ですね。")
    chat_snapshot = service.get_snapshot()
    board.update_snapshot(chat_snapshot)
    assert board.selected_drop is PieceType.PAWN
    assert Square(file=2, rank=5) in board.highlighted_targets
    assert captured_widget.selected_piece is PieceType.PAWN

    # 対局状態が変化（新規対局）すると board が selection_cleared を発火し持ち駒選択も解除
    restarted = service.start_new_game(human_turn=Turn.SENTE, force=True)
    board.update_snapshot(restarted)
    assert board.selected_drop is None
    assert captured_widget.selected_piece is None


def test_board_and_captured_reject_input_when_agent_turn_or_finished(qtbot: Any) -> None:
    """エージェント手番中・終局後は盤面・持ち駒クリックによる着手を拒否する (CN-PLAY-INV-001)."""
    service = GameApplicationService()
    _advance_to_pawn_in_hand(service)
    # 持ち駒に歩を持つ状態で人間が 8 六同歩を指し、エージェント手番へ遷移
    service.apply_move(Participant.HUMAN, "8g8f")
    agent_turn_snapshot = service.get_snapshot()
    assert agent_turn_snapshot.current_participant is Participant.AGENT
    assert agent_turn_snapshot.position.captured_for(Turn.SENTE).count(PieceType.PAWN) >= 1

    board = ShogiBoardWidget()
    captured = CapturedPiecesWidget("あなた")
    qtbot.addWidget(board)
    qtbot.addWidget(captured)
    board.show()
    captured.show()

    board.update_snapshot(agent_turn_snapshot)
    captured.update_captured(
        agent_turn_snapshot.position.captured_for(Turn.SENTE),
        interactive=False,
    )

    emitted_moves: list[Move] = []
    emitted_drops: list[PieceType | None] = []
    board.move_requested.connect(emitted_moves.append)
    captured.piece_selected.connect(emitted_drops.append)

    # エージェント手番中は盤面・持ち駒ともにクリックを拒否
    pawn_btn = captured.button_for(PieceType.PAWN)
    assert pawn_btn.isVisible()
    assert not pawn_btn.isEnabled()
    qtbot.mouseClick(pawn_btn, Qt.MouseButton.LeftButton)
    assert captured.selected_piece is None
    assert emitted_drops == []

    qtbot.mouseClick(
        board, Qt.MouseButton.LeftButton, pos=board.square_center(Square(file=2, rank=4))
    )
    assert board.selected_square is None
    assert board.highlighted_targets == frozenset()
    assert emitted_moves == []

    # 終局後も盤面・持ち駒ともに操作不可
    service.resign(Participant.HUMAN)
    finished_snapshot = service.get_snapshot()
    assert finished_snapshot.is_finished
    board.update_snapshot(finished_snapshot)
    captured.update_captured(
        finished_snapshot.position.captured_for(Turn.SENTE),
        interactive=False,
    )
    assert not pawn_btn.isEnabled()
    qtbot.mouseClick(pawn_btn, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(
        board, Qt.MouseButton.LeftButton, pos=board.square_center(Square(file=2, rank=4))
    )
    assert board.selected_square is None
    assert emitted_moves == []
    assert emitted_drops == []


def test_board_flips_perspective_when_human_is_gote(qtbot: Any) -> None:
    """後手視点で盤面座標が反転（左上 1 九・右下 9 一）し、相手駒のみ 180 度回転すること."""
    service = GameApplicationService()
    service.start_new_game(human_turn=Turn.GOTE)
    snapshot = service.get_snapshot()

    board = ShogiBoardWidget()
    qtbot.addWidget(board)
    board.update_snapshot(snapshot)

    assert board.is_flipped is True
    king_gote = board.piece_at(Square(file=5, rank=1))
    king_sente = board.piece_at(Square(file=5, rank=9))
    assert king_gote is not None and king_gote.kanji == "王"
    assert king_sente is not None and king_sente.kanji == "玉"
    assert board.is_piece_rotated(Square(file=5, rank=1)) is False
    assert board.is_piece_rotated(Square(file=5, rank=9)) is True
    assert (
        board.square_rect(Square(file=5, rank=1)).top()
        > board.square_rect(Square(file=5, rank=9)).top()
    )
    assert board.file_labels() == ("1", "2", "3", "4", "5", "6", "7", "8", "9")
    assert board.rank_labels() == ("九", "八", "七", "六", "五", "四", "三", "二", "一")

    # 反転時のクリック座標逆算が正確であること
    for sq in (Square(file=1, rank=9), Square(file=9, rank=1), Square(file=5, rank=5)):
        assert board.square_at(board.square_center(sq)) == sq


def test_board_responsive_resize_preserves_aspect_ratio_centering_and_renders(qtbot: Any) -> None:
    """通常サイズ〜最大化の任意リサイズでアスペクト比・中央配置・座標判定・描画が崩れないこと."""
    service = GameApplicationService()
    service.apply_move(Participant.HUMAN, "7g7f")
    service.apply_move(Participant.AGENT, "3c3d")
    snapshot = service.get_snapshot()

    board = ShogiBoardWidget()
    qtbot.addWidget(board)
    board.update_snapshot(snapshot)
    board.show()

    # 選択＋合法手ガイド表示状態で複数サイズへリサイズ・描画検証
    qtbot.mouseClick(
        board, Qt.MouseButton.LeftButton, pos=board.square_center(Square(file=8, rank=8))
    )
    assert board.selected_square == Square(file=8, rank=8)

    ratios: list[float] = []
    widths: list[float] = []
    for w, h in ((320, 340), (540, 584), (1280, 760), (1920, 1080), (420, 900)):
        board.resize(w, h)
        pixmap = board.grab()
        assert not pixmap.isNull()

        rect = board.board_rect()
        assert rect.width() > 0 and rect.height() > 0
        ratios.append(rect.height() / rect.width())
        widths.append(rect.width())

        # 中央配置の確認（±1.5px 以内）
        assert abs(rect.center().x() - w * 0.5) <= 1.5
        assert abs(rect.center().y() - h * 0.5) <= 1.5

        # 全角・中央マスのクリック逆算がリサイズ後も一致すること
        for sq in (Square(file=9, rank=1), Square(file=1, rank=9), Square(file=5, rank=5)):
            assert board.square_at(board.square_center(sq)) == sq

    # アスペクト比が一貫しており、ウィンドウ拡大に合わせて盤面が拡大されること
    assert max(ratios) - min(ratios) < 0.02
    assert widths[3] > widths[1] > widths[0]

    # minimumSizeHint 未満の極小リサイズでも盤面矩形がウィジェット境界内へ収まり描画できること
    for tiny_w, tiny_h in ((120, 120), (140, 160)):
        board.resize(tiny_w, tiny_h)
        assert not board.grab().isNull()
        tiny_rect = board.board_rect()
        assert tiny_rect.left() >= 0.0
        assert tiny_rect.top() >= 0.0
        assert tiny_rect.right() <= float(tiny_w) + 0.5
        assert tiny_rect.bottom() <= float(tiny_h) + 0.5


def test_board_renders_promoted_pieces_last_move_and_capture_guides(qtbot: Any) -> None:
    """成駒（朱色）・直前手ハイライト・相手駒取りの合法手リングを含む描画が安全に完了すること."""
    # 先手龍・後手と金を含む本将棋 40 枚保存則準拠局面（盤上歩 16 + 持ち駒 Pp = 18）
    sfen = "lnsgkgsnl/1r5b1/pppppp1pp/6+R2/9/2+p6/PP1PPP1PP/1B7/LNSGKGSNL b Pp 1"
    pos = sfen_to_position(sfen)
    last_move = Move(
        from_square=Square(file=7, rank=5), to_square=Square(file=7, rank=6), promote=True
    )
    snapshot = GameSnapshot(
        game_id=1,
        revision=1,
        position=pos,
        sfen=sfen,
        board_text=format_board_human(pos),
        human_turn=Turn.SENTE,
        agent_turn=Turn.GOTE,
        current_participant=Participant.HUMAN,
        last_move=last_move,
        move_history=(last_move,),
        legal_moves=generate_legal_moves(pos),
        result=None,
        chat_messages=(),
    )

    board = ShogiBoardWidget()
    qtbot.addWidget(board)
    board.update_snapshot(snapshot)
    board.show()

    sq_dragon = Square(file=3, rank=4)
    dragon = board.piece_at(sq_dragon)
    assert dragon is not None and dragon.promoted and dragon.kanji == "龍"
    assert board.cell_state(Square(file=7, rank=6)) == "last_move"

    # 龍を選択すると空きマス（3 五）と相手駒（2 三歩）の双方が合法手になり両方描画される
    qtbot.mouseClick(board, Qt.MouseButton.LeftButton, pos=board.square_center(sq_dragon))
    assert board.selected_square == sq_dragon
    assert Square(file=3, rank=5) in board.highlighted_targets
    assert Square(file=2, rank=3) in board.highlighted_targets
    # 選択中マス・合法手マス上でのホバー描画パスも安全に完了すること
    qtbot.mouseMove(board, pos=board.square_center(sq_dragon))
    assert not board.grab().isNull()
    qtbot.mouseMove(board, pos=board.square_center(Square(file=2, rank=3)))
    assert not board.grab().isNull()


def test_captured_widget_komadai_mini_pieces_and_count_badges(qtbot: Any) -> None:
    """木目調駒台がミニ五角形駒と枚数バッジ（×2 等）を描画・更新し選択状態を切替できること."""
    widget = CapturedPiecesWidget("あなたの持ち駒")
    qtbot.addWidget(widget)
    widget.show()

    assert widget.property("panelRole") == "komadai"

    captured = CapturedPieces.from_mapping({PieceType.ROOK: 1, PieceType.PAWN: 2})
    widget.update_captured(captured, interactive=True)

    rook_btn = widget.button_for(PieceType.ROOK)
    pawn_btn = widget.button_for(PieceType.PAWN)
    gold_btn = widget.button_for(PieceType.GOLD)

    assert rook_btn.isVisible() and rook_btn.count == 1 and rook_btn.badge_text == ""
    assert pawn_btn.isVisible() and pawn_btn.count == 2 and pawn_btn.badge_text == "×2"
    assert not gold_btn.isVisible()
    assert pawn_btn.testAttribute(Qt.WidgetAttribute.WA_Hover)
    assert pawn_btn.tile_bg_token() == "hand-btn-bg"

    # クリックで選択・フォーカス描画・再クリックで解除、描画クラッシュなし
    qtbot.mouseClick(pawn_btn, Qt.MouseButton.LeftButton)
    assert widget.selected_piece is PieceType.PAWN
    assert pawn_btn.is_selected is True
    assert pawn_btn.property("selected") == "true"
    assert pawn_btn.tile_bg_token() == "hand-btn-selected"
    pawn_btn.setFocus()
    assert not widget.grab().isNull()

    qtbot.mouseClick(pawn_btn, Qt.MouseButton.LeftButton)
    assert widget.selected_piece is None
    assert pawn_btn.is_selected is False
    assert pawn_btn.property("selected") == "false"
    assert pawn_btn.tile_bg_token() == "hand-btn-bg"

    # 操作不可（相手手番／相手駒台）は無効専用トークンへ切り替わり描画が安全に完了すること
    widget.update_captured(captured, interactive=False)
    assert not pawn_btn.isEnabled()
    assert pawn_btn.tile_bg_token() == "surface-disabled"
    assert not widget.grab().isNull()


def test_signal_bridge_delivers_worker_thread_events_safely_and_stops_after_dispose(
    qtbot: Any,
) -> None:
    """別スレッドの着手＋コメント・終局がメインスレッドへ届き、dispose() 後は停止すること."""
    service = GameApplicationService()
    bridge = GameSignalBridge(service)

    received_snapshots: list[GameSnapshot] = []
    received_chats: list[ChatMessage] = []
    finished_snapshots: list[GameSnapshot] = []

    bridge.snapshot_updated.connect(received_snapshots.append)
    bridge.chat_added.connect(received_chats.append)
    bridge.game_finished.connect(finished_snapshots.append)

    def worker() -> None:
        # 同一 revision で MOVE_APPLIED + CHAT_ADDED が同時発火するケースも検証
        service.apply_move(Participant.HUMAN, "7g7f", comment="初手7六歩です。")
        service.send_chat(Participant.AGENT, "よろしくお願いいたします。")
        service.resign(Participant.AGENT, comment="参りました。")

    t = threading.Thread(target=worker)
    t.start()
    t.join(timeout=5.0)
    assert not t.is_alive()

    qtbot.waitUntil(lambda: len(finished_snapshots) == 1, timeout=3000)
    assert len(received_snapshots) == 3
    assert [s.revision for s in received_snapshots] == [1, 2, 3]
    assert [m.text for m in received_chats] == [
        "初手7六歩です。",
        "よろしくお願いいたします。",
        "参りました。",
    ]
    assert finished_snapshots[0].is_finished

    # dispose() 後はイベント配信されない（冪等呼び出しも安全）
    count_before = len(received_snapshots)
    bridge.dispose()
    bridge.dispose()
    service.start_new_game(human_turn=Turn.SENTE, force=True)
    qtbot.wait(100)
    assert len(received_snapshots) == count_before


def test_signal_bridge_unsubscribes_on_parent_destroy_and_stops_reentrant_dispose(
    qtbot: Any,
) -> None:
    """親 QObject 破棄時の自動購読解除と snapshot_updated 内 dispose() 時の後続抑止を検証."""
    service = GameApplicationService()
    parent = QObject()
    bridge = GameSignalBridge(service, parent=parent)

    received_chats: list[ChatMessage] = []

    def dispose_in_slot(_snap: GameSnapshot) -> None:
        bridge.dispose()

    bridge.snapshot_updated.connect(dispose_in_slot)
    bridge.chat_added.connect(received_chats.append)

    service.apply_move(Participant.HUMAN, "7g7f", comment="破棄直前コメント")
    qtbot.wait(100)
    assert received_chats == []

    # 親破棄時に明示的 dispose() がなくても購読が自動解除される
    parent2 = QObject()
    _bridge2 = GameSignalBridge(service, parent=parent2)
    assert len(service._listeners) == 1
    parent2.deleteLater()
    qtbot.waitUntil(lambda: len(service._listeners) == 0, timeout=3000)


def test_mcp_connection_signal_bridge_transfers_from_worker_and_stops_after_dispose(
    qtbot: Any,
) -> None:
    """`McpConnectionSignalBridge` のスレッド間安全転送・dispose 抑止・親破棄解除を検証する."""
    from collections.abc import Callable
    from datetime import UTC, datetime

    from PySide6.QtCore import QThread

    from shogi_mcp.gui import McpConnectionInfo, McpConnectionSignalBridge

    # 後方互換デフォルト値の検証
    default_info = McpConnectionInfo(
        running=True,
        host="127.0.0.1",
        port=8765,
        endpoint_url="http://127.0.0.1:8765/mcp",
    )
    assert default_info.agent_connected is False
    assert default_info.connected_client_name is None
    assert default_info.active_session_count == 0
    assert default_info.last_activity_at is None

    listeners: list[Callable[[McpConnectionInfo], None]] = []

    def subscribe(cb: Callable[[McpConnectionInfo], None]) -> Callable[[], None]:
        listeners.append(cb)

        def unsubscribe() -> None:
            if cb in listeners:
                listeners.remove(cb)

        return unsubscribe

    bridge = McpConnectionSignalBridge(subscribe)
    assert len(listeners) == 1

    received: list[McpConnectionInfo] = []
    received_threads: list[QThread | None] = []
    main_thread = bridge.thread()

    def on_updated(info: object) -> None:
        assert isinstance(info, McpConnectionInfo)
        received.append(info)
        received_threads.append(QThread.currentThread())

    bridge.connection_info_updated.connect(on_updated)

    now = datetime.now(UTC)
    connected_info = McpConnectionInfo(
        running=True,
        host="127.0.0.1",
        port=8765,
        endpoint_url="http://127.0.0.1:8765/mcp",
        agent_connected=True,
        connected_client_name="Cursor",
        active_session_count=1,
        last_activity_at=now,
    )
    disconnected_info = McpConnectionInfo(
        running=True,
        host="127.0.0.1",
        port=8765,
        endpoint_url="http://127.0.0.1:8765/mcp",
        agent_connected=False,
        connected_client_name=None,
        active_session_count=0,
        last_activity_at=now,
    )

    def worker() -> None:
        for cb in tuple(listeners):
            cb(connected_info)
            cb(disconnected_info)

    t = threading.Thread(target=worker)
    t.start()
    t.join(timeout=5.0)
    assert not t.is_alive()

    qtbot.waitUntil(lambda: len(received) == 2, timeout=3000)
    assert received == [connected_info, disconnected_info]
    assert all(th is main_thread for th in received_threads)

    # dispose() 後は購読解除され、以降の通知は届かない（冪等）
    bridge.dispose()
    bridge.dispose()
    assert len(listeners) == 0
    bridge._on_connection_info(connected_info)
    qtbot.wait(100)
    assert len(received) == 2

    # 親 QObject 破棄時に明示的 dispose() なしでも購読自動解除される
    parent = QObject()
    _child_bridge = McpConnectionSignalBridge(subscribe, parent=parent)
    assert len(listeners) == 1
    parent.deleteLater()
    qtbot.waitUntil(lambda: len(listeners) == 0, timeout=3000)


def test_create_mcp_connection_bridge_updates_main_window_on_agent_connect_and_disconnect(
    qtbot: Any,
) -> None:
    """`main.py` のブリッジ配線で実 MCP 接続・切断が `ShogiMainWindow` へ反映されること."""
    import asyncio

    from mcp.client.session import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    from mcp.types import Implementation

    from shogi_mcp.gui import ShogiMainWindow
    from shogi_mcp.main import build_mcp_connection_info, create_mcp_connection_bridge
    from shogi_mcp.mcp_server import EmbeddedMcpServer

    service = GameApplicationService()
    mcp_server = EmbeddedMcpServer(service, host="127.0.0.1", port=0)
    mcp_server.start()

    window = ShogiMainWindow(service, mcp_info=build_mcp_connection_info(mcp_server))
    bridge = create_mcp_connection_bridge(mcp_server, window)
    qtbot.addWidget(window)
    window.show()

    try:
        initial = window.mcp_connection_info
        assert initial is not None
        assert initial.running is True
        assert initial.agent_connected is False
        assert window.home_view.mcp_badge.property("badgeRole") == "waiting"
        assert window.game_mcp_badge.property("badgeRole") == "waiting"
        assert window.home_view.connection_banner.property("statusCardRole") == "waiting"

        dialog = window.open_mcp_connection_dialog()
        assert dialog.server_card.property("statusCardRole") == "connected"
        assert dialog.agent_card.property("statusCardRole") == "waiting"

        connected_ready = threading.Event()
        allow_disconnect = threading.Event()
        client_done = threading.Event()
        errors: list[BaseException] = []

        def run_client() -> None:
            async def _coro() -> None:
                async with (
                    streamable_http_client(
                        mcp_server.endpoint_url,
                        terminate_on_close=True,
                    ) as (read_s, write_s),
                    ClientSession(
                        read_s,
                        write_s,
                        client_info=Implementation(name="Test Agent", version="1.0"),
                    ) as session,
                ):
                    await session.initialize()
                    connected_ready.set()
                    await asyncio.to_thread(allow_disconnect.wait, 5.0)

            try:
                asyncio.run(_coro())
            except BaseException as exc:  # pragma: no cover
                errors.append(exc)
            finally:
                client_done.set()

        t = threading.Thread(target=run_client, daemon=True)
        t.start()
        assert connected_ready.wait(timeout=5.0)

        qtbot.waitUntil(
            lambda: (
                window.mcp_connection_info is not None
                and window.mcp_connection_info.agent_connected is True
                and window.mcp_connection_info.connected_client_name == "Test Agent"
            ),
            timeout=5000,
        )
        assert window.home_view.mcp_badge.property("badgeRole") == "connected"
        assert "Test Agent" in window.home_view.mcp_badge.text()
        assert window.game_mcp_badge.property("badgeRole") == "connected"
        assert "Test Agent" in window.home_view.banner_title_label.text()
        assert dialog.agent_card.property("statusCardRole") == "connected"
        assert "Test Agent" in dialog.agent_detail_label.text()

        allow_disconnect.set()
        assert client_done.wait(timeout=5.0)
        assert errors == []

        qtbot.waitUntil(
            lambda: (
                window.mcp_connection_info is not None
                and window.mcp_connection_info.agent_connected is False
            ),
            timeout=5000,
        )
        assert window.home_view.mcp_badge.property("badgeRole") == "waiting"
        assert window.game_mcp_badge.property("badgeRole") == "waiting"
        assert dialog.agent_card.property("statusCardRole") == "waiting"
    finally:
        bridge.dispose()
        window.close()
        mcp_server.stop()
