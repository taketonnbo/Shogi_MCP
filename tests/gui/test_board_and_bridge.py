"""ShogiBoardWidget / CapturedPiecesWidget / PromotionDialog / GameSignalBridge の GUI テスト."""

from __future__ import annotations

import ast
import re
import threading
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

from shogi_mcp.application import GameApplicationService, GameSnapshot
from shogi_mcp.domain import (
    ChatMessage,
    Move,
    Participant,
    PieceType,
    Square,
    Turn,
)
from shogi_mcp.gui import (
    THEME_TOKENS,
    CapturedPiecesWidget,
    GameSignalBridge,
    PromotionDialog,
    ShogiBoardWidget,
    build_app_stylesheet,
)

_HEX_COLOR_RE = re.compile(r"#[0-9A-Fa-f]{6}\b|#[0-9A-Fa-f]{3}\b")
_GUI_DIR = Path(__file__).resolve().parents[2] / "src" / "shogi_mcp" / "gui"


def test_theme_stylesheet_contains_all_tokens_and_no_hardcoded_hex_in_other_gui_files() -> None:
    """`theme.py` が唯一のカラー定義正本であり、他 GUI ファイルに Hex 直書きがないこと."""
    qss = build_app_stylesheet()
    assert len(THEME_TOKENS) >= 30
    assert 'QPushButton[btnRole="boardCell"][cellState="selected"]:hover' in qss
    assert 'QPushButton[btnRole="handPiece"][selected="true"]:hover' in qss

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

    qtbot.mouseClick(board.button_at(sq_77), Qt.MouseButton.LeftButton)
    assert board.selected_square == sq_77
    assert board.highlighted_targets == frozenset({sq_76})
    assert board.button_at(sq_77).property("cellState") == "selected"
    assert board.button_at(sq_76).property("cellState") == "legal"

    qtbot.mouseClick(board.button_at(sq_76), Qt.MouseButton.LeftButton)
    assert emitted == [Move(from_square=sq_77, to_square=sq_76, promote=False)]
    assert board.selected_square is None
    assert board.highlighted_targets == frozenset()


def test_board_promotion_choice_promote_keep_and_cancel(qtbot: Any) -> None:
    """成り・不成の双方選択可能な移動で、成る／成らない／キャンセルが正しく分岐すること."""
    # 平手から 7g7f → 3c3d と進めると、先手 8 八角は 2 二へ成り・不成の双方で移動可能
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
    qtbot.mouseClick(board.button_at(sq_88), Qt.MouseButton.LeftButton)
    qtbot.mouseClick(board.button_at(sq_22), Qt.MouseButton.LeftButton)
    assert emitted[-1] == Move(from_square=sq_88, to_square=sq_22, promote=True)
    assert recorded_prompts[-1] == ("角", "馬")

    # 2. 成らない選択
    qtbot.mouseClick(board.button_at(sq_88), Qt.MouseButton.LeftButton)
    qtbot.mouseClick(board.button_at(sq_22), Qt.MouseButton.LeftButton)
    assert emitted[-1] == Move(from_square=sq_88, to_square=sq_22, promote=False)

    # 3. キャンセル時は着手シグナルを発火せず選択状態を維持する
    before_count = len(emitted)
    qtbot.mouseClick(board.button_at(sq_88), Qt.MouseButton.LeftButton)
    qtbot.mouseClick(board.button_at(sq_22), Qt.MouseButton.LeftButton)
    assert len(emitted) == before_count
    assert board.selected_square == sq_88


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
    # 飛車先歩交換で先手持ち駒に歩を持ち、2 筋に歩なし・7 筋に歩ありの局面を作る
    service = GameApplicationService()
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
    snapshot = service.get_snapshot()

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
        owner=Turn.SENTE,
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
    qtbot.mouseClick(board.button_at(Square(file=2, rank=5)), Qt.MouseButton.LeftButton)
    assert emitted == [Move(to_square=Square(file=2, rank=5), drop_piece=PieceType.PAWN)]
    assert captured_widget.selected_piece is None


def test_board_and_captured_reject_input_when_agent_turn_or_finished(qtbot: Any) -> None:
    """エージェント手番中・終局後は盤面・持ち駒クリックによる着手を拒否する (CN-PLAY-INV-001)."""
    service = GameApplicationService()
    service.apply_move(Participant.HUMAN, "7g7f")
    agent_turn_snapshot = service.get_snapshot()
    assert agent_turn_snapshot.current_participant is Participant.AGENT

    board = ShogiBoardWidget()
    captured = CapturedPiecesWidget("あなた")
    qtbot.addWidget(board)
    qtbot.addWidget(captured)
    board.update_snapshot(agent_turn_snapshot)
    captured.update_captured(
        agent_turn_snapshot.position.captured_for(Turn.SENTE),
        owner=Turn.SENTE,
        interactive=False,
    )

    emitted: list[Move] = []
    board.move_requested.connect(emitted.append)

    # エージェント手番中はクリックしても選択・着手が一切発生しない
    qtbot.mouseClick(board.button_at(Square(file=2, rank=7)), Qt.MouseButton.LeftButton)
    assert board.selected_square is None
    assert board.highlighted_targets == frozenset()
    assert emitted == []

    # 終局後も操作不可
    service.resign(Participant.HUMAN)
    finished_snapshot = service.get_snapshot()
    assert finished_snapshot.is_finished
    board.update_snapshot(finished_snapshot)
    qtbot.mouseClick(board.button_at(Square(file=2, rank=7)), Qt.MouseButton.LeftButton)
    assert board.selected_square is None
    assert emitted == []


def test_board_flips_perspective_when_human_is_gote(qtbot: Any) -> None:
    """人間が後手のとき盤面座標が後手視点（左上が 1 九・右下が 9 一）へ反転すること."""
    service = GameApplicationService()
    service.start_new_game(human_turn=Turn.GOTE)
    snapshot = service.get_snapshot()

    board = ShogiBoardWidget()
    qtbot.addWidget(board)
    board.update_snapshot(snapshot)

    assert board.button_at(Square(file=5, rank=1)).text() == "王"
    assert board.button_at(Square(file=5, rank=9)).text() == "▾玉"
    # 後手視点では 5 一が画面最下段（row=8, col=4）に、5 九が画面最上段（row=0, col=4）に配置される
    assert board.button_at(Square(file=5, rank=1)) is board._grid_buttons[8][4]
    assert board.button_at(Square(file=5, rank=9)) is board._grid_buttons[0][4]
    assert [lbl.text() for lbl in board._file_labels] == [str(i) for i in range(1, 10)]
    assert [lbl.text() for lbl in board._rank_labels] == [
        "九",
        "八",
        "七",
        "六",
        "五",
        "四",
        "三",
        "二",
        "一",
    ]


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
