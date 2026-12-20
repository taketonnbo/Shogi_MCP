"""コーチング解析器・サポート頻度ポリシー・段階ヒントマスク・3局面抽出の単体テスト (#148)."""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from shogi_mcp.application import (
    ALL_SUPPORT_FREQUENCIES,
    DEFAULT_SUPPORT_FREQUENCY,
    BlunderWarning,
    BoardArrow,
    BotCommentaryMode,
    CandidateCategory,
    CoachingAnalyzer,
    CoachingHighlightPoint,
    CoachingStats,
    HighlightKind,
    HintCandidate,
    HintStage,
    OverlayRole,
    SupportFrequency,
    get_support_policy,
)
from shogi_mcp.domain import (
    Board,
    CapturedPieces,
    Move,
    Piece,
    PieceType,
    Position,
    Square,
    Turn,
    create_initial_position,
    sfen_to_position,
)
from shogi_mcp.engine import CandidateMove, EngineAnalysisResult, StrengthLevel


def _make_analysis(
    candidates: tuple[CandidateMove, ...],
    *,
    available: bool = True,
    strength_level: StrengthLevel = StrengthLevel.MATSU,
    best_move: str | None = None,
) -> EngineAnalysisResult:
    resolved_best = best_move
    if resolved_best is None and candidates:
        resolved_best = candidates[0].move_usi
    return EngineAnalysisResult(
        available=available,
        strength_level=strength_level,
        candidates=candidates,
        best_move=resolved_best,
        depth=8,
        nodes=4000,
        elapsed_ms=120,
    )


class _StubEngineAnalyzer:
    """`CoachingAnalyzer` の DI 検証用モックエンジン."""

    def __init__(self, result: EngineAnalysisResult) -> None:
        self._result = result
        self.call_count = 0

    def analyze(
        self,
        position: Position,
        *,
        strength_level: StrengthLevel,
        multi_pv: int = 3,
        movetime_ms: int | None = None,
        timeout_sec: float = 10.0,
    ) -> EngineAnalysisResult:
        _ = (position, strength_level, multi_pv, movetime_ms, timeout_sec)
        self.call_count += 1
        return self._result

    def notify_new_game(self) -> None:
        pass

    def cancel_current_analysis(self) -> None:
        pass

    def close(self) -> None:
        pass


def test_coaching_modules_have_no_ui_or_mcp_dependencies() -> None:
    """`coaching.py` / `coaching_settings.py` が PySide6 や mcp 等へ一切依存しないこと."""
    app_dir = Path(__file__).resolve().parents[2] / "src" / "shogi_mcp" / "application"
    forbidden = ("PySide6", "mcp", "shogi_mcp.gui", "shogi_mcp.mcp_server")
    for filename in ("coaching.py", "coaching_settings.py"):
        tree = ast.parse((app_dir / filename).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith(forbidden)
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith(forbidden)


def test_support_frequency_policies_and_from_raw() -> None:
    """サポート頻度 3 段階のしきい値ポリシー・ラベル・フォールバックを検証する (CN-COACH-006)."""
    assert DEFAULT_SUPPORT_FREQUENCY is SupportFrequency.NORMAL
    assert ALL_SUPPORT_FREQUENCIES == (
        SupportFrequency.LOW,
        SupportFrequency.NORMAL,
        SupportFrequency.HIGH,
    )

    # from_raw の正常復元・安全フォールバック
    assert SupportFrequency.from_raw("low") is SupportFrequency.LOW
    assert SupportFrequency.from_raw("控えめ") is SupportFrequency.LOW
    assert SupportFrequency.from_raw("NORMAL") is SupportFrequency.NORMAL
    assert SupportFrequency.from_raw("標準") is SupportFrequency.NORMAL
    assert SupportFrequency.from_raw("high") is SupportFrequency.HIGH
    assert SupportFrequency.from_raw("手厚い") is SupportFrequency.HIGH
    assert SupportFrequency.from_raw("unknown") is SupportFrequency.NORMAL
    assert SupportFrequency.from_raw(None) is SupportFrequency.NORMAL
    assert SupportFrequency.from_raw(123) is SupportFrequency.NORMAL
    assert SupportFrequency.from_raw("bad", default=SupportFrequency.LOW) is SupportFrequency.LOW

    # 控えめポリシー
    low = get_support_policy(SupportFrequency.LOW)
    assert low.blunder_drop_cp == 600
    assert low.blunder_on_mate is True
    assert low.chance_gain_cp is None
    assert low.commentary_mode is BotCommentaryMode.CRITICAL_ONLY
    assert low.proactive_strategy_hint is False
    assert SupportFrequency.LOW.display_ja == "控えめ"

    # 標準ポリシー
    normal = SupportFrequency.NORMAL.policy
    assert normal.blunder_drop_cp == 400
    assert normal.blunder_on_mate is True
    assert normal.chance_gain_cp == 400
    assert normal.commentary_mode is BotCommentaryMode.KEY_MOMENTS
    assert normal.proactive_strategy_hint is False
    assert SupportFrequency.NORMAL.display_ja == "標準"

    # 手厚いポリシー
    high = SupportFrequency.HIGH.policy
    assert high.blunder_drop_cp == 250
    assert high.blunder_on_mate is True
    assert high.chance_gain_cp == 250
    assert high.commentary_mode is BotCommentaryMode.EVERY_MOVE
    assert high.proactive_strategy_hint is True
    assert SupportFrequency.HIGH.display_ja == "手厚い"
    assert high.to_dict()["proactive_strategy_hint"] is True


def test_hint_stage_cycle_and_no_level_wording() -> None:
    """`HintStage` の循環遷移と、レベル表記を一切使用しない表示仕様を検証する (CN-COACH-004)."""
    assert HintStage.OFF.next_stage() is HintStage.STRATEGY
    assert HintStage.STRATEGY.next_stage() is HintStage.PIECE
    assert HintStage.PIECE.next_stage() is HintStage.ARROW
    assert HintStage.ARROW.next_stage() is HintStage.OFF

    assert HintStage.OFF.button_label_ja == "ヒント ○○○"
    assert HintStage.STRATEGY.button_label_ja == "方針 ●○○"
    assert HintStage.PIECE.button_label_ja == "駒 ●●○"
    assert HintStage.ARROW.button_label_ja == "矢印 ●●●"

    forbidden_words = ("lv", "level", "レベル")
    for stage in HintStage:
        combined = f"{stage.code} {stage.label_ja} {stage.dots} {stage.button_label_ja}".lower()
        for word in forbidden_words:
            assert word not in combined

    assert HintStage.from_raw("strategy") is HintStage.STRATEGY
    assert HintStage.from_raw("駒") is HintStage.PIECE
    assert HintStage.from_raw(3) is HintStage.ARROW
    assert HintStage.from_raw(True) is HintStage.OFF
    assert HintStage.from_raw(99) is HintStage.OFF


def test_classify_candidates_separates_offense_and_defense() -> None:
    """攻め候補（敵陣成り・王手）と守り候補（自玉移動・守り強化）を正しく分類すること."""
    # 先手玉 5九、先手飛車 2四（2三歩を取って成り＋王手）、先手玉 5九→6八（囲い・安全移動）
    # 後手玉 2一、後手歩 2三、後手金 4一
    board = Board.from_pieces(
        {
            Square(2, 1): Piece(Turn.GOTE, PieceType.KING),
            Square(2, 3): Piece(Turn.GOTE, PieceType.PAWN),
            Square(4, 1): Piece(Turn.GOTE, PieceType.GOLD),
            Square(5, 9): Piece(Turn.SENTE, PieceType.KING),
            Square(6, 9): Piece(Turn.SENTE, PieceType.GOLD),
            Square(2, 4): Piece(Turn.SENTE, PieceType.ROOK),
        }
    )
    pos = Position(
        board=board,
        sente_captured=CapturedPieces.empty(),
        gote_captured=CapturedPieces.empty(),
        turn=Turn.SENTE,
        move_number=31,
    )
    analysis = _make_analysis(
        (
            CandidateMove(
                rank=1,
                move_usi="2d2c+",
                move_ja="",
                score_cp=220,
                mate_plies=None,
                pv=("2d2c+", "2a3b"),
                depth=8,
            ),
            CandidateMove(
                rank=2,
                move_usi="5i6h",
                move_ja="",
                score_cp=150,
                mate_plies=None,
                pv=("5i6h", "4a3b"),
                depth=8,
            ),
            # 評価差が大きすぎる候補は除外される
            CandidateMove(
                rank=3,
                move_usi="6i7h",
                move_ja="",
                score_cp=-400,
                mate_plies=None,
                pv=("6i7h",),
                depth=8,
            ),
            # 非合法手も除外される
            CandidateMove(
                rank=4,
                move_usi="1a9i",
                move_ja="",
                score_cp=999,
                mate_plies=None,
                pv=("1a9i",),
                depth=8,
            ),
        )
    )

    analyzer = CoachingAnalyzer()
    classified = analyzer.classify_candidates(pos, analysis)
    assert len(classified) == 2
    by_move = {c.move_usi: c for c in classified}
    assert by_move["2d2c+"].category is CandidateCategory.OFFENSE
    assert by_move["5i6h"].category is CandidateCategory.DEFENSE
    assert "2三" not in by_move["2d2c+"].area_hint_ja
    assert "6八" not in by_move["5i6h"].area_hint_ja


def test_classify_candidates_does_not_force_two_colors_on_skewed_positions() -> None:
    """全候補が偏っている局面では無理に 2 色にせず自然な単一分類に留めること (CN-COACH-004)."""
    analyzer = CoachingAnalyzer()

    # 1) 全候補が攻め（敵玉への王手・駒取り）
    offense_board = Board.from_pieces(
        {
            Square(5, 1): Piece(Turn.GOTE, PieceType.KING),
            Square(5, 3): Piece(Turn.GOTE, PieceType.PAWN),
            Square(4, 3): Piece(Turn.GOTE, PieceType.SILVER),
            Square(5, 9): Piece(Turn.SENTE, PieceType.KING),
            Square(5, 4): Piece(Turn.SENTE, PieceType.ROOK),
            Square(3, 4): Piece(Turn.SENTE, PieceType.GOLD),
        }
    )
    offense_pos = Position(
        board=offense_board,
        sente_captured=CapturedPieces.empty(),
        gote_captured=CapturedPieces.empty(),
        turn=Turn.SENTE,
        move_number=45,
    )
    offense_analysis = _make_analysis(
        (
            CandidateMove(1, "5d5c+", "", 350, None, ("5d5c+",), 8),
            CandidateMove(2, "3d4c", "", 300, None, ("3d4c",), 8),
        )
    )
    offense_classified = analyzer.classify_candidates(offense_pos, offense_analysis)
    assert len(offense_classified) == 2
    assert all(c.category is CandidateCategory.OFFENSE for c in offense_classified)

    # 2) 全候補が守り（自玉に王手がかかっており回避・合駒のみ）
    defense_board = Board.from_pieces(
        {
            Square(5, 1): Piece(Turn.GOTE, PieceType.KING),
            Square(5, 5): Piece(Turn.GOTE, PieceType.ROOK),
            Square(5, 9): Piece(Turn.SENTE, PieceType.KING),
            Square(4, 8): Piece(Turn.SENTE, PieceType.GOLD),
        }
    )
    defense_pos = Position(
        board=defense_board,
        sente_captured=CapturedPieces.from_mapping({PieceType.SILVER: 1}),
        gote_captured=CapturedPieces.empty(),
        turn=Turn.SENTE,
        move_number=61,
    )
    defense_analysis = _make_analysis(
        (
            CandidateMove(1, "5i6i", "", -100, None, ("5i6i",), 8),
            CandidateMove(2, "S*5h", "", -140, None, ("S*5h",), 8),
        )
    )
    defense_classified = analyzer.classify_candidates(defense_pos, defense_analysis)
    assert len(defense_classified) == 2
    assert all(c.category is CandidateCategory.DEFENSE for c in defense_classified)


def test_build_staged_hint_masks_answer_strictly_at_strategy_and_piece_stages() -> None:
    """`STRATEGY` / `PIECE` 段階で移動先・具体手・PV・矢印が漏れないこと (CN-COACH-INV-004)."""
    pos = create_initial_position()
    analysis = _make_analysis(
        (
            CandidateMove(
                rank=1,
                move_usi="7g7f",
                move_ja="▲7六歩(7七)",
                score_cp=40,
                mate_plies=None,
                pv=("7g7f", "3c3d", "2g2f"),
                depth=8,
            ),
            CandidateMove(
                rank=2,
                move_usi="6i7h",
                move_ja="▲7八金(6九)",
                score_cp=10,
                mate_plies=None,
                pv=("6i7h", "8c8d"),
                depth=8,
            ),
        )
    )
    analyzer = CoachingAnalyzer()
    classified = analyzer.classify_candidates(pos, analysis)

    # OFF 段階
    hint_off = analyzer.build_staged_hint(pos, analysis, HintStage.OFF, classified=classified)
    assert hint_off.stage is HintStage.OFF
    assert hint_off.highlights == ()
    assert hint_off.arrows == ()
    assert hint_off.candidates == ()
    assert hint_off.categories == ()

    # STRATEGY 段階: 盤面強調・矢印・具体マス・指し手・PV を一切含めない
    hint_strategy = analyzer.build_staged_hint(
        pos, analysis, HintStage.STRATEGY, classified=classified
    )
    assert hint_strategy.stage is HintStage.STRATEGY
    assert hint_strategy.available is True
    assert hint_strategy.highlights == ()
    assert hint_strategy.arrows == ()
    assert hint_strategy.candidates == ()
    assert hint_strategy.piece_hints_ja == ()
    assert len(hint_strategy.categories) >= 1
    assert len(hint_strategy.area_hints_ja) >= 1

    strategy_json = json.dumps(hint_strategy.to_dict(), ensure_ascii=False)
    for leaked in ("7g7f", "6i7h", "7g", "7f", "6i", "7h", "7七", "7六", "6九", "7八", "3c3d"):
        assert leaked not in strategy_json

    # PIECE 段階: 移動元マスのみ強調、行き先・矢印・具体手・PV は絶対に漏れない
    hint_piece = analyzer.build_staged_hint(pos, analysis, HintStage.PIECE, classified=classified)
    assert hint_piece.stage is HintStage.PIECE
    assert hint_piece.arrows == ()
    assert hint_piece.candidates == ()
    highlighted_squares = {h.square for h in hint_piece.highlights}
    assert highlighted_squares == {Square(7, 7), Square(6, 9)}

    piece_json = json.dumps(hint_piece.to_dict(), ensure_ascii=False)
    for leaked in (
        "7g7f",
        "6i7h",
        "7f",
        "7h",
        "7六",
        "7八",
        "3c3d",
        "8c8d",
        "arrows",
        "candidates",
    ):
        assert leaked not in piece_json

    # ARROW 段階: 矢印と具体手・短い読み筋が開示される
    hint_arrow = analyzer.build_staged_hint(pos, analysis, HintStage.ARROW, classified=classified)
    assert hint_arrow.stage is HintStage.ARROW
    assert len(hint_arrow.arrows) == 2
    assert len(hint_arrow.candidates) == 2
    assert {a.to_square for a in hint_arrow.arrows} == {Square(7, 6), Square(7, 8)}
    assert all(len(c.pv) >= 1 and len(c.pv_ja) >= 1 for c in hint_arrow.candidates)
    arrow_dict = hint_arrow.to_dict()
    assert len(arrow_dict["arrows"]) == 2  # type: ignore[arg-type]
    assert len(arrow_dict["candidates"]) == 2  # type: ignore[arg-type]


def test_build_staged_hint_piece_stage_handles_drop_move_without_leaking_pv() -> None:
    """持ち駒打ちでは `PIECE` 段階で打ち先マスのみ強調し駒種・具体手・PV を伏せること."""
    board = Board.from_pieces(
        {
            Square(5, 1): Piece(Turn.GOTE, PieceType.KING),
            Square(5, 9): Piece(Turn.SENTE, PieceType.KING),
        }
    )
    pos = Position(
        board=board,
        sente_captured=CapturedPieces.from_mapping({PieceType.GOLD: 1}),
        gote_captured=CapturedPieces.empty(),
        turn=Turn.SENTE,
        move_number=51,
    )
    analysis = _make_analysis(
        (
            CandidateMove(
                rank=1,
                move_usi="G*5b",
                move_ja="▲5二金打",
                score_cp=800,
                mate_plies=None,
                pv=("G*5b", "5a6a"),
                depth=6,
            ),
        )
    )
    analyzer = CoachingAnalyzer()
    hint_piece = analyzer.build_staged_hint(pos, analysis, HintStage.PIECE)
    assert len(hint_piece.highlights) == 1
    assert hint_piece.highlights[0].square == Square(5, 2)
    assert hint_piece.arrows == ()
    assert hint_piece.candidates == ()
    assert hint_piece.piece_hints_ja == ("持ち駒を打つ手（攻め）",)
    serialized = json.dumps(hint_piece.to_dict(), ensure_ascii=False)
    # 打ち先マス強調と同時に駒種が露出すると具体手が一意特定されるため厳禁 (CN-COACH-INV-004)
    for leaked in ("G*5b", "5a6a", "金", "▲5二金打"):
        assert leaked not in serialized

    hint_arrow = analyzer.build_staged_hint(pos, analysis, HintStage.ARROW)
    assert len(hint_arrow.arrows) == 1
    assert hint_arrow.arrows[0].from_square is None
    assert hint_arrow.arrows[0].to_square == Square(5, 2)
    assert hint_arrow.arrows[0].drop_piece is PieceType.GOLD


@pytest.mark.parametrize(
    ("frequency", "drop_cp", "expected_triggered"),
    [
        (SupportFrequency.LOW, 599, False),
        (SupportFrequency.LOW, 600, True),
        (SupportFrequency.NORMAL, 399, False),
        (SupportFrequency.NORMAL, 400, True),
        (SupportFrequency.HIGH, 249, False),
        (SupportFrequency.HIGH, 250, True),
    ],
)
def test_evaluate_blunder_threshold_boundaries(
    frequency: SupportFrequency,
    drop_cp: int,
    expected_triggered: bool,
) -> None:
    """サポート頻度 3 段階の「ちょっと待った！」損失しきい値境界を検証する (CN-COACH-005)."""
    pos = create_initial_position()
    # 人間が 7g7f ではなく悪手 2g2f を指した想定（着手前 +100、着手後相手視点 +(drop_cp - 100)）
    before_analysis = _make_analysis(
        (CandidateMove(1, "7g7f", "▲7六歩(7七)", 100, None, ("7g7f",), 8),)
    )
    opp_score = drop_cp - 100
    after_analysis = _make_analysis(
        (CandidateMove(1, "3c3d", "△3四歩(3三)", opp_score, None, ("3c3d", "7g7f"), 8),)
    )

    analyzer = CoachingAnalyzer()
    warning = analyzer.evaluate_blunder(
        pos,
        Move.from_usi("2g2f"),
        before_analysis,
        after_analysis,
        frequency,
    )
    if not expected_triggered:
        assert warning is None
    else:
        assert isinstance(warning, BlunderWarning)
        assert warning.score_drop_cp == drop_cp
        assert warning.is_mated is False
        assert warning.opp_best_usi == "3c3d"
        assert warning.opp_to_square == Square(3, 4)
        # 赤矢印は相手最善応手の行き先のみ、固定原因ラベルを持たない (CN-COACH-INV-005)
        assert warning.arrow is not None
        assert warning.arrow == BoardArrow(
            from_square=Square(3, 3),
            to_square=Square(3, 4),
            role=OverlayRole.DANGER,
            drop_piece=None,
            dashed=True,
        )
        assert warning.highlight is not None
        assert warning.highlight.square == Square(3, 4)
        assert warning.highlight.role is OverlayRole.DANGER
        assert warning.pv == ("3c3d", "7g7f")
        assert len(warning.pv_ja) == 2

        dumped = json.dumps(warning.to_dict(), ensure_ascii=False)
        for forbidden_label in ("タダ取り", "駒損", "銀損", "角損", "飛車損", "王手飛車"):
            assert forbidden_label not in dumped


def test_evaluate_blunder_triggers_unconditionally_on_new_mate_even_at_low_frequency() -> None:
    """被詰み新規発生時は `LOW` でも無条件発動し、既詰み局面では誤発動しないこと."""
    pos = create_initial_position()
    analyzer = CoachingAnalyzer()

    # 着手前は互角だが、着手後に相手からの 3 手詰み（mate_plies=+3）が発生
    before_normal = _make_analysis((CandidateMove(1, "7g7f", "", 0, None, ("7g7f",), 8),))
    after_mated = _make_analysis((CandidateMove(1, "3c3d", "", None, 3, ("3c3d",), 8),))

    warning = analyzer.evaluate_blunder(
        pos, "2g2f", before_normal, after_mated, SupportFrequency.LOW
    )
    assert warning is not None
    assert warning.is_mated is True
    assert warning.mate_in_plies == 3
    assert "詰み" in warning.summary_ja

    # 着手前からすでに被詰み（mate_plies=-5）なら、被詰み新規発生とはみなさない
    before_already_mated = _make_analysis((CandidateMove(1, "7g7f", "", None, -5, ("7g7f",), 8),))
    warning_already = analyzer.evaluate_blunder(
        pos, "2g2f", before_already_mated, after_mated, SupportFrequency.LOW
    )
    assert warning_already is None


def test_evaluate_chance_frequency_boundaries_and_low_suppressed() -> None:
    """「チャンス到来！」判定で `LOW` が常に None、標準/手厚いで境界通りに発動すること."""
    pos = create_initial_position()
    analyzer = CoachingAnalyzer()

    # BOT 着手前は互角 (0)、BOT 着手後に人間視点で +gain cp
    before_bot = _make_analysis((CandidateMove(1, "3c3d", "", 0, None, ("3c3d",), 8),))

    # LOW は大幅上昇・詰みでも常に None
    after_huge = _make_analysis((CandidateMove(1, "7g7f", "", 1200, None, ("7g7f",), 8),))
    assert analyzer.evaluate_chance(pos, before_bot, after_huge, SupportFrequency.LOW) is None
    after_mate = _make_analysis((CandidateMove(1, "7g7f", "", None, 3, ("7g7f",), 8),))
    assert analyzer.evaluate_chance(pos, before_bot, after_mate, SupportFrequency.LOW) is None

    # NORMAL: 399 -> None, 400 -> ChanceNotice
    assert (
        analyzer.evaluate_chance(
            pos,
            before_bot,
            _make_analysis((CandidateMove(1, "7g7f", "", 399, None, ("7g7f",), 8),)),
            SupportFrequency.NORMAL,
        )
        is None
    )
    notice_normal = analyzer.evaluate_chance(
        pos,
        before_bot,
        _make_analysis((CandidateMove(1, "7g7f", "", 400, None, ("7g7f",), 8),)),
        SupportFrequency.NORMAL,
        bot_move="3c3d",
        bot_move_ja="△3四歩(3三)",
    )
    assert notice_normal is not None
    assert notice_normal.score_gain_cp == 400
    assert notice_normal.trigger_move_usi == "3c3d"
    # 答えの指し手をネタバレしない
    assert "7g7f" not in json.dumps(notice_normal.to_dict(), ensure_ascii=False)

    # HIGH: 249 -> None, 250 -> ChanceNotice
    assert (
        analyzer.evaluate_chance(
            pos,
            before_bot,
            _make_analysis((CandidateMove(1, "7g7f", "", 249, None, ("7g7f",), 8),)),
            SupportFrequency.HIGH,
        )
        is None
    )
    notice_high = analyzer.evaluate_chance(
        pos,
        before_bot,
        _make_analysis((CandidateMove(1, "7g7f", "", 250, None, ("7g7f",), 8),)),
        SupportFrequency.HIGH,
    )
    assert notice_high is not None
    assert notice_high.score_gain_cp == 250


def test_evaluate_chance_detects_fork_and_check_opportunities() -> None:
    """両取り（王手飛車など）および王手チャンスを正確に検知すること."""
    # 先手持ち駒に角。5五角打で 3三後手玉と 7三後手飛車の両取り（王手＋飛車取り）
    board = Board.from_pieces(
        {
            Square(3, 3): Piece(Turn.GOTE, PieceType.KING),
            Square(7, 3): Piece(Turn.GOTE, PieceType.ROOK),
            Square(5, 9): Piece(Turn.SENTE, PieceType.KING),
        }
    )
    pos = Position(
        board=board,
        sente_captured=CapturedPieces.from_mapping({PieceType.BISHOP: 1}),
        gote_captured=CapturedPieces.empty(),
        turn=Turn.SENTE,
        move_number=43,
    )
    before_bot = _make_analysis((CandidateMove(1, "3b3c", "", 0, None, ("3b3c",), 8),))
    # 評価値上昇は +220 cp（NORMAL の通常しきい値 400 未満だが両取り戦術条件を満たす）
    after_bot = _make_analysis((CandidateMove(1, "B*5e", "", 220, None, ("B*5e",), 8),))

    analyzer = CoachingAnalyzer()
    notice = analyzer.evaluate_chance(pos, before_bot, after_bot, SupportFrequency.NORMAL)
    assert notice is not None
    assert notice.has_check_opportunity is True
    assert notice.has_fork_opportunity is True
    assert "B*5e" not in json.dumps(notice.to_dict(), ensure_ascii=False)


def test_select_review_highlights_handles_empty_few_duplicates_and_many_deterministically() -> None:
    """3 局面抽出が 0 件・少数・重複・多数に対して決定論的に最大 3 件を時系列順で返すこと."""
    analyzer = CoachingAnalyzer()

    # 0 件
    assert analyzer.select_review_highlights([]) == ()

    # 少数（2 件・順不同入力 → move_index 昇順）
    p1 = CoachingHighlightPoint(
        move_index=25,
        kind=HighlightKind.CHANCE,
        summary_ja="中盤のチャンス",
        move_usi="7g7f",
        score_swing_cp=420,
    )
    p2 = CoachingHighlightPoint(
        move_index=12,
        kind=HighlightKind.GREAT_MOVE,
        summary_ja="序盤の好手",
        move_usi="2g2f",
        score_swing_cp=180,
    )
    few = analyzer.select_review_highlights([p1, p2])
    assert [p.move_index for p in few] == [12, 25]

    # 同一 move_index の重複は優先度が高い 1 件へ集約
    dup_low = CoachingHighlightPoint(
        move_index=30,
        kind=HighlightKind.TURNING_POINT,
        summary_ja="小さな揺れ",
        score_swing_cp=120,
    )
    dup_high = CoachingHighlightPoint(
        move_index=30,
        kind=HighlightKind.BLUNDER_AVOIDED,
        summary_ja="大悪手を回避",
        score_swing_cp=700,
    )
    deduped = analyzer.select_review_highlights([dup_low, dup_high])
    assert len(deduped) == 1
    assert deduped[0].kind is HighlightKind.BLUNDER_AVOIDED

    # 多数（6 件）から最大 3 件を決定論的に抽出（入力順序が変わっても同一結果）
    many = [
        CoachingHighlightPoint(10, HighlightKind.TURNING_POINT, "序盤", score_swing_cp=150),
        CoachingHighlightPoint(22, HighlightKind.BLUNDER_AVOIDED, "危機回避", score_swing_cp=650),
        CoachingHighlightPoint(35, HighlightKind.GREAT_MOVE, "好手", score_swing_cp=200),
        CoachingHighlightPoint(48, HighlightKind.CHANCE, "好機到来", score_swing_cp=520),
        CoachingHighlightPoint(59, HighlightKind.BLUNDER_PLAYED, "分岐点", score_swing_cp=480),
        CoachingHighlightPoint(64, HighlightKind.TURNING_POINT, "終盤", score_swing_cp=180),
    ]
    selected_a = analyzer.select_review_highlights(many)
    selected_b = analyzer.select_review_highlights(list(reversed(many)))
    assert selected_a == selected_b
    assert len(selected_a) == 3
    # 重要度上位 3 件（22: 320+650=970, 48: 260+520=780, 59: 230+480=710）が手数昇順で返る
    assert [p.move_index for p in selected_a] == [22, 48, 59]


def test_coaching_stats_and_di_engine_analyzer() -> None:
    """`CoachingStats` の不変更新と `CoachingAnalyzer` の `EngineAnalyzer` DI を検証する."""
    stats = CoachingStats()
    updated = stats.with_increment(hint=1, blunder_warning=2, blunder_avoided=1, proxy_move=1)
    assert stats.hint_count == 0
    assert updated.to_dict() == {
        "hint_count": 1,
        "blunder_warnings_count": 2,
        "blunder_avoided_count": 1,
        "undo_count": 0,
        "proxy_move_count": 1,
        "chance_count": 0,
    }

    # EngineAnalyzer 未設定時の安全フォールバック
    pos = sfen_to_position("lnsgkgsnl/1r5b1/ppppppppp/9/9/9/PPPPPPPPP/1B5R1/LNSGKGSNL b - 1")
    unconfigured = CoachingAnalyzer()
    res_none = unconfigured.analyze_position(pos)
    assert res_none.available is False
    assert res_none.error_code == "analyzer_not_configured"
    unavailable_hint = unconfigured.build_staged_hint(pos, res_none, HintStage.STRATEGY)
    assert unavailable_hint.available is False

    # モック DI による決定論的エンドツーエンド動作
    stub_result = _make_analysis(
        (CandidateMove(1, "7g7f", "▲7六歩(7七)", 35, None, ("7g7f", "3c3d"), 8),)
    )
    stub = _StubEngineAnalyzer(stub_result)
    configured = CoachingAnalyzer(engine_analyzer=stub)
    analyzed = configured.analyze_position(pos, strength_level=StrengthLevel.MATSU, multi_pv=3)
    assert stub.call_count == 1
    assert analyzed.available is True
    hint = configured.build_staged_hint(pos, analyzed, HintStage.ARROW)
    assert hint.available is True
    assert len(hint.arrows) == 1
    assert hint.arrows[0].to_square == Square(7, 6)


def test_evaluate_blunder_supports_drop_countermove_and_skips_played_best_move() -> None:
    """相手最善応手が打ち駒でも赤矢印・赤強調が行き先のみで生成され、最善手着手時は誤発動しないこと."""
    board = Board.from_pieces(
        {
            Square(5, 1): Piece(Turn.GOTE, PieceType.KING),
            Square(5, 9): Piece(Turn.SENTE, PieceType.KING),
            Square(7, 7): Piece(Turn.SENTE, PieceType.PAWN),
        }
    )
    pos = Position(
        board=board,
        sente_captured=CapturedPieces.empty(),
        gote_captured=CapturedPieces.from_mapping({PieceType.GOLD: 1}),
        turn=Turn.SENTE,
        move_number=65,
    )
    analyzer = CoachingAnalyzer()

    before = _make_analysis((CandidateMove(1, "5i6i", "", 50, None, ("5i6i",), 8),))
    after_drop_counter = _make_analysis(
        (CandidateMove(1, "G*5h", "", 650, None, ("G*5h", "5i6i"), 8),)
    )

    # 悪手 7g7f に対する相手の打ち駒反撃 G*5h
    warning = analyzer.evaluate_blunder(
        pos, "7g7f", before, after_drop_counter, SupportFrequency.NORMAL
    )
    assert warning is not None
    assert warning.opp_best_usi == "G*5h"
    assert warning.opp_to_square == Square(5, 8)
    assert warning.arrow is not None
    assert warning.arrow.from_square is None
    assert warning.arrow.to_square == Square(5, 8)
    assert warning.arrow.drop_piece is PieceType.GOLD
    assert warning.arrow.role is OverlayRole.DANGER
    assert warning.arrow.dashed is True
    assert warning.highlight is not None
    assert warning.highlight.square == Square(5, 8)

    # 着手前の最善手 5i6i そのものを指した場合（新規被詰みなし）は探索揺らぎで誤警告しない
    after_best_jitter = _make_analysis((CandidateMove(1, "G*5h", "", 500, None, ("G*5h",), 8),))
    assert (
        analyzer.evaluate_blunder(pos, "5i6i", before, after_best_jitter, SupportFrequency.HIGH)
        is None
    )


def test_classify_and_staged_hint_work_symmetrically_for_gote() -> None:
    """後手番でも攻め/守り分類と段階ヒントマスクが正しく動作すること."""
    # 後手番: 後手飛車 8六→8七成（攻め・敵陣成り＋王手） vs 後手玉 5一→4二（守り・玉移動）
    board = Board.from_pieces(
        {
            Square(5, 1): Piece(Turn.GOTE, PieceType.KING),
            Square(8, 6): Piece(Turn.GOTE, PieceType.ROOK),
            Square(8, 7): Piece(Turn.SENTE, PieceType.PAWN),
            Square(8, 9): Piece(Turn.SENTE, PieceType.KING),
        }
    )
    pos = Position(
        board=board,
        sente_captured=CapturedPieces.empty(),
        gote_captured=CapturedPieces.empty(),
        turn=Turn.GOTE,
        move_number=40,
    )
    analysis = _make_analysis(
        (
            CandidateMove(1, "8f8g+", "", 260, None, ("8f8g+", "8i7i"), 8),
            CandidateMove(2, "5a4b", "", 180, None, ("5a4b",), 8),
        )
    )
    analyzer = CoachingAnalyzer()
    classified = analyzer.classify_candidates(pos, analysis)
    by_move = {c.move_usi: c for c in classified}
    assert by_move["8f8g+"].category is CandidateCategory.OFFENSE
    assert by_move["5a4b"].category is CandidateCategory.DEFENSE

    hint_piece = analyzer.build_staged_hint(pos, analysis, HintStage.PIECE, classified=classified)
    assert {h.square for h in hint_piece.highlights} == {Square(8, 6), Square(5, 1)}
    serialized = json.dumps(hint_piece.to_dict(), ensure_ascii=False)
    for leaked in ("8f8g+", "5a4b", "8g", "4b", "8七", "4二"):
        assert leaked not in serialized


def test_build_staged_hint_piece_stage_guards_empty_piece_hints() -> None:
    """`from_square=None` かつ `drop_piece=None` の候補でも `PIECE` 要約が破綻しないこと."""
    pos = create_initial_position()
    analysis = _make_analysis((CandidateMove(1, "7g7f", "", 20, None, ("7g7f",), 6),))
    malformed = (
        HintCandidate(
            rank=1,
            move_usi="7g7f",
            move_ja="▲7六歩(7七)",
            category=CandidateCategory.OFFENSE,
            score_cp=20,
            mate_plies=None,
            from_square=None,
            to_square=Square(7, 6),
            drop_piece=None,
            area_hint_ja="左サイド（7〜9筋あたり）",
        ),
    )
    analyzer = CoachingAnalyzer()
    hint = analyzer.build_staged_hint(pos, analysis, HintStage.PIECE, classified=malformed)
    assert hint.piece_hints_ja == ()
    assert hint.summary_ja != "が有力です。"
    assert len(hint.summary_ja) > 0


def test_evaluate_blunder_excludes_unverified_opp_move_and_sanitizes_pv() -> None:
    """非合法な相手最善手は出力から除外し、`pv` も合法適用できた先頭のみに揃えること."""
    pos = create_initial_position()
    before = _make_analysis((CandidateMove(1, "7g7f", "", 100, None, ("7g7f",), 8),))
    analyzer = CoachingAnalyzer()

    # 1) opp_best.move_usi が非合法な場合: 未検証の opp_best_usi / pv を一切残さない
    after_illegal = _make_analysis(
        (CandidateMove(1, "1a9i", "△不正", 600, None, ("1a9i", "7g7f"), 8),)
    )
    warn_illegal = analyzer.evaluate_blunder(
        pos, "2g2f", before, after_illegal, SupportFrequency.NORMAL
    )
    assert warn_illegal is not None
    assert warn_illegal.opp_best_usi is None
    assert warn_illegal.opp_best_ja is None
    assert warn_illegal.opp_to_square is None
    assert warn_illegal.arrow is None
    assert warn_illegal.highlight is None
    assert warn_illegal.pv == ()
    assert warn_illegal.pv_ja == ()

    # 2) opp_best.move_usi は合法だが PV 2 手目が非合法: 合法先頭 1 手のみ残し len(pv) == len(pv_ja)
    after_partial_pv = _make_analysis(
        (CandidateMove(1, "3c3d", "", 600, None, ("3c3d", "1a9i", "7g7f"), 8),)
    )
    warn_partial = analyzer.evaluate_blunder(
        pos, "2g2f", before, after_partial_pv, SupportFrequency.NORMAL
    )
    assert warn_partial is not None
    assert warn_partial.opp_best_usi == "3c3d"
    assert warn_partial.pv == ("3c3d",)
    assert len(warn_partial.pv) == len(warn_partial.pv_ja) == 1


def test_evaluate_blunder_missed_winning_mate_avoids_internal_score_constant() -> None:
    """人間の勝ち詰み逃し時に内部換算値（29997 等）が `summary_ja` へ露出しないこと."""
    pos = create_initial_position()
    before_win_mate = _make_analysis((CandidateMove(1, "7g7f", "", None, 3, ("7g7f",), 8),))
    after_even = _make_analysis((CandidateMove(1, "3c3d", "", 0, None, ("3c3d",), 8),))

    analyzer = CoachingAnalyzer()
    warning = analyzer.evaluate_blunder(
        pos, "2g2f", before_win_mate, after_even, SupportFrequency.LOW
    )
    assert warning is not None
    assert warning.is_mated is False
    assert "詰みを逃す" in warning.summary_ja
    assert "29997" not in warning.summary_ja
    assert "30000" not in warning.summary_ja


def test_select_review_highlights_tiebreak_is_order_independent() -> None:
    """完全同点の重複ハイライトでも入力順によらず決定論的に同一件が選ばれること."""
    analyzer = CoachingAnalyzer()
    first = CoachingHighlightPoint(
        move_index=20,
        kind=HighlightKind.GREAT_MOVE,
        summary_ja="要約B",
        move_usi="7g7f",
        score_swing_cp=300,
        importance=500,
    )
    second = CoachingHighlightPoint(
        move_index=20,
        kind=HighlightKind.GREAT_MOVE,
        summary_ja="要約A",
        move_usi="2g2f",
        score_swing_cp=300,
        importance=500,
    )
    res_ab = analyzer.select_review_highlights([first, second])
    res_ba = analyzer.select_review_highlights([second, first])
    assert res_ab == res_ba
    assert len(res_ab) == 1
    assert res_ab[0].move_usi == "2g2f"
