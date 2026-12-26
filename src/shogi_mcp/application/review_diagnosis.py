"""振り返り診断分類・要点抽出・検証済み事実ベースの定型解説・質問応答.

`CN-COACH-INV-005` / `CN-COACH-INV-008` に従い、機械的に断定できない固定の原因ラベル
（「焦り」「油断」等）は一切付与せず、検証済み事実データのみを提示する。
"""

from __future__ import annotations

from collections.abc import Sequence

from shogi_mcp.application.coaching import DEFAULT_MAX_REVIEW_HIGHLIGHTS
from shogi_mcp.application.review_models import (
    DEFAULT_REVIEW_THRESHOLDS,
    MoveReviewItem,
    MoveReviewVerdict,
    ReviewQuestionKind,
    ReviewThresholds,
)

_MAX_NEXT_GAME_FOCUS_ITEMS: int = 3


def classify_move_verdict(
    *,
    score_drop_cp: int,
    is_mated_after: bool,
    missed_winning_mate: bool,
    matched_recommended: bool,
    second_best_gap_cp: int | None = None,
    has_winning_mate: bool = False,
    thresholds: ReviewThresholds = DEFAULT_REVIEW_THRESHOLDS,
) -> MoveReviewVerdict:
    """評価値差・詰み状況・推奨手一致・2 位候補リードから決定論的に 4 段階診断を返す.

    - 新規被詰み（`is_mated_after`）は無条件で `BLUNDER`。
    - 勝ちの詰み筋発見／継続（`has_winning_mate` かつ被詰みなし）は `GOOD`。
    - 推奨手一致（`matched_recommended`）時は、2 位候補との差が
      `thresholds.good_min_lead_cp` 以上の鋭い／唯一最善手のみ `GOOD` とし、
      それ以外の平凡な最善手・序盤定跡手は `NORMAL`（自然）とする。
    - 非最善手も、`QUESTION` / `BLUNDER` しきい値を超えない限り `NORMAL`（自然）とする。
    """
    if is_mated_after:
        return MoveReviewVerdict.BLUNDER
    if has_winning_mate:
        return MoveReviewVerdict.GOOD
    if matched_recommended:
        if second_best_gap_cp is not None and second_best_gap_cp >= thresholds.good_min_lead_cp:
            return MoveReviewVerdict.GOOD
        return MoveReviewVerdict.NORMAL
    if thresholds.blunder_on_mate and missed_winning_mate:
        return MoveReviewVerdict.BLUNDER
    drop = max(0, score_drop_cp)
    if drop > thresholds.question_max_loss_cp:
        return MoveReviewVerdict.BLUNDER
    if drop > thresholds.normal_max_loss_cp:
        return MoveReviewVerdict.QUESTION
    return MoveReviewVerdict.NORMAL


def select_focus_points(
    items: Sequence[MoveReviewItem],
    *,
    max_items: int = DEFAULT_MAX_REVIEW_HIGHLIGHTS,
) -> tuple[MoveReviewItem, ...]:
    """「見直したい最大 3 局面」を決定論的に抽出し手数昇順で返す."""
    if max_items <= 0 or not items:
        return ()
    candidates = [
        item
        for item in items
        if item.analysis_available
        and item.verdict in (MoveReviewVerdict.BLUNDER, MoveReviewVerdict.QUESTION)
    ]
    if not candidates:
        return ()

    def _sort_key(item: MoveReviewItem) -> tuple[int, int, int, int, int, str]:
        return (
            0 if item.verdict is MoveReviewVerdict.BLUNDER else 1,
            0 if item.is_mated_after else 1,
            0 if item.missed_winning_mate else 1,
            -item.score_drop_cp,
            item.move_index,
            item.played_move_usi,
        )

    chosen = sorted(candidates, key=_sort_key)[:max_items]
    chosen.sort(key=lambda item: (item.move_index, item.played_move_usi))
    return tuple(chosen)


def select_good_moves(
    items: Sequence[MoveReviewItem],
    *,
    max_items: int = DEFAULT_MAX_REVIEW_HIGHLIGHTS,
) -> tuple[MoveReviewItem, ...]:
    """好手ピックアップ（最大 3 手）を決定論的に抽出し手数昇順で返す."""
    if max_items <= 0 or not items:
        return ()
    candidates = [
        item for item in items if item.analysis_available and item.verdict is MoveReviewVerdict.GOOD
    ]
    if not candidates:
        return ()

    def _sort_key(item: MoveReviewItem) -> tuple[int, int, int, int, str]:
        matched_best = (
            item.recommended_move_usi is not None
            and item.played_move_usi == item.recommended_move_usi
        )
        score_after = item.score_after_cp if item.score_after_cp is not None else -100000
        return (
            0 if matched_best else 1,
            item.score_drop_cp,
            -score_after,
            item.move_index,
            item.played_move_usi,
        )

    chosen = sorted(candidates, key=_sort_key)[:max_items]
    chosen.sort(key=lambda item: (item.move_index, item.played_move_usi))
    return tuple(chosen)


def build_next_game_focus(
    items: Sequence[MoveReviewItem],
    focus_points: Sequence[MoveReviewItem],
    *,
    error_count: int = 0,
) -> tuple[str, ...]:
    """検証済み事実のみから「次の対局で意識すること」（最大 3 件）を組み立てる."""
    tips: list[str] = []
    mated_items = [item for item in focus_points if item.is_mated_after]
    if mated_items:
        moves_label = "・".join(f"{item.move_index}手目" for item in mated_items[:2])
        tips.append(f"詰みが生じる変化を事前に確認する（対象: {moves_label}）。")

    missed_mate_items = [
        item for item in focus_points if item.missed_winning_mate and not item.is_mated_after
    ]
    if missed_mate_items and len(tips) < _MAX_NEXT_GAME_FOCUS_ITEMS:
        moves_label = "・".join(f"{item.move_index}手目" for item in missed_mate_items[:2])
        tips.append(f"勝ちの詰み筋があった変化を確認する（対象: {moves_label}）。")

    non_mate_blunders = [
        item
        for item in focus_points
        if item.verdict is MoveReviewVerdict.BLUNDER
        and not item.is_mated_after
        and not item.missed_winning_mate
    ]
    if non_mate_blunders and len(tips) < _MAX_NEXT_GAME_FOCUS_ITEMS:
        worst = max(non_mate_blunders, key=lambda item: (item.score_drop_cp, -item.move_index))
        if worst.score_drop_cp > 0:
            tips.append(
                f"{worst.move_index}手目（評価差 -{worst.score_drop_cp}点相当）のように"
                "大きく変動した局面の代案読み筋を確認する。"
            )
        else:
            tips.append(f"{worst.move_index}手目のように大きく変動した局面の代案読み筋を確認する。")

    question_items = [item for item in focus_points if item.verdict is MoveReviewVerdict.QUESTION]
    if question_items and len(tips) < _MAX_NEXT_GAME_FOCUS_ITEMS:
        tips.append("やや疑問と判定された局面で、推奨手と他の有力候補の読み筋を比較する。")

    if not tips and items and any(item.analysis_available for item in items):
        tips.append(
            "大きな評価低下は検出されませんでした。好手となった局面の読み筋を再現してみましょう。"
        )

    if error_count > 0 and len(tips) < _MAX_NEXT_GAME_FOCUS_ITEMS:
        tips.append(f"一部の局面（{error_count}件）は解析できなかったため、再解析で確認できます。")

    return tuple(tips[:_MAX_NEXT_GAME_FOCUS_ITEMS])


def build_review_question_response(
    item: MoveReviewItem,
    question_kind: ReviewQuestionKind | str,
) -> str:
    """質問チップに対する検証済み事実ベースのオフライン定型応答を生成する.

    `CN-COACH-INV-008` 遵守: 断定・推測の原因ラベルや内部詰み換算値は一切含めない。
    """
    kind = ReviewQuestionKind.from_raw(question_kind)
    if not item.analysis_available:
        return "この局面はエンジン解析データを取得できなかったため、詳細を案内できません。"

    if kind is ReviewQuestionKind.ACTUAL_CONTINUATION:
        if item.actual_pv_ja:
            pv_text = " → ".join(item.actual_pv_ja)
            if item.is_mated_after:
                mate_note = (
                    f"（相手からの詰み筋あり・約{item.mate_in_plies}手）"
                    if item.mate_in_plies is not None and item.mate_in_plies > 0
                    else "（相手からの詰み筋あり）"
                )
                return f"{item.played_move_ja}の続きの読み筋は「{pv_text}」です{mate_note}。"
            score_note = (
                f"（着手後の評価値: {item.score_after_cp:+d}点相当）"
                if item.score_after_cp is not None
                else ""
            )
            return f"{item.played_move_ja}の続きの読み筋は「{pv_text}」です{score_note}。"
        if item.is_mated_after:
            return f"{item.played_move_ja}の後は相手からの詰み筋が確認されています。"
        return f"{item.played_move_ja}の続きの読み筋データは記録されていません。"

    if kind is ReviewQuestionKind.RECOMMENDED_AIM:
        if item.recommended_move_usi is None or item.recommended_move_ja is None:
            return "この局面の推奨手データは記録されていません。"
        pv_text = (
            f" 読み筋は「{' → '.join(item.recommended_pv_ja)}」です。"
            if item.recommended_pv_ja
            else ""
        )
        if item.recommended_move_usi == item.played_move_usi:
            return f"実戦手（{item.played_move_ja}）が最善候補と一致しています。{pv_text}"
        if item.is_mated_after:
            diff_note = "（相手からの詰み筋を避ける候補）"
        elif item.missed_winning_mate:
            diff_note = "（勝ちの詰み筋がある候補）"
        elif item.score_drop_cp > 0:
            diff_note = f"（評価値差: -{item.score_drop_cp}点相当）"
        else:
            diff_note = ""
        return f"代案の推奨手は「{item.recommended_move_ja}」です{diff_note}。{pv_text}"

    # OTHER_CANDIDATES
    if not item.other_candidates:
        return "この局面の他の有力候補データは記録されていません。"
    parts: list[str] = []
    for cand in item.other_candidates:
        if cand.mate_plies is not None and cand.mate_plies > 0:
            score_text = f"詰み（{cand.mate_plies}手）"
        elif cand.mate_plies is not None and cand.mate_plies < 0:
            score_text = f"被詰み（{abs(cand.mate_plies)}手）"
        elif cand.score_cp is not None:
            score_text = f"{cand.score_cp:+d}点相当"
        else:
            score_text = "評価値なし"
        if cand.pv_ja:
            pv_str = " → ".join(cand.pv_ja)
            parts.append(f"{cand.rank}位候補「{cand.move_ja}」（{score_text}、読み筋: {pv_str}）")
        else:
            parts.append(f"{cand.rank}位候補「{cand.move_ja}」（{score_text}）")
    return "他の有力候補は " + " / ".join(parts) + " です。"


def build_offline_commentary(
    *,
    move_index: int,
    played_move_ja: str,
    recommended_move_ja: str | None,
    matched_recommended: bool,
    verdict: MoveReviewVerdict,
    score_drop_cp: int,
    is_mated_after: bool,
    mate_in_plies: int | None,
    missed_winning_mate: bool,
    recommended_pv_ja: tuple[str, ...],
) -> tuple[str, str]:
    """検証済み事実のみに基づく `(summary_ja, offline_commentary_ja)` を返す."""
    if is_mated_after:
        mate_note = f"（{mate_in_plies}手詰み相当）" if mate_in_plies else ""
        summary = f"{move_index}手目 {played_move_ja}：詰み筋が生じる局面{mate_note}"
        rec_part = (
            f" 推奨手は「{recommended_move_ja}」です。"
            if recommended_move_ja and not matched_recommended
            else ""
        )
        return summary, f"{summary}。{rec_part}"

    if missed_winning_mate:
        summary = f"{move_index}手目 {played_move_ja}：勝ちの詰み筋を逃した局面"
        rec_part = (
            f" 推奨手は「{recommended_move_ja}」です。"
            if recommended_move_ja and not matched_recommended
            else ""
        )
        return summary, f"{summary}。{rec_part}"

    if matched_recommended:
        summary = f"{move_index}手目 {played_move_ja}：推奨手と一致（{verdict.display_ja}）"
        pv_part = f" 読み筋は「{' → '.join(recommended_pv_ja)}」です。" if recommended_pv_ja else ""
        return summary, f"{summary}。{pv_part}"

    if verdict is MoveReviewVerdict.GOOD:
        summary = f"{move_index}手目 {played_move_ja}：評価値差 -{score_drop_cp}点相当（好手）"
    else:
        summary = (
            f"{move_index}手目 {played_move_ja}："
            f"評価値差 -{score_drop_cp}点相当（{verdict.display_ja}）"
        )

    rec_part = (
        f" 推奨手は「{recommended_move_ja}」です。" if recommended_move_ja is not None else ""
    )
    pv_part = (
        f" 推奨手の読み筋は「{' → '.join(recommended_pv_ja)}」です。"
        if recommended_pv_ja and verdict in (MoveReviewVerdict.QUESTION, MoveReviewVerdict.BLUNDER)
        else ""
    )
    return summary, f"{summary}。{rec_part}{pv_part}"
