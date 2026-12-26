"""振り返り解析サブモジュールの後方互換ファサード（再エクスポート専用）.

実装は責務別に以下のモジュールへ分割されている:
- `review_models`: Enum・値オブジェクト・厳格 JSON 変換・手順ハッシュ
- `review_diagnosis`: 診断分類・要点抽出・定型解説・質問応答
- `review_analyzer`: `ReviewAnalyzer`（非同期・キャンセル・世代管理）
- `review_cache`: `validate_review_record_id`・`ReviewCacheStore`
"""

from shogi_mcp.application.review_analyzer import ReviewAnalyzer
from shogi_mcp.application.review_cache import ReviewCacheStore, validate_review_record_id
from shogi_mcp.application.review_diagnosis import (
    build_next_game_focus,
    build_review_question_response,
    classify_move_verdict,
    select_focus_points,
    select_good_moves,
)
from shogi_mcp.application.review_models import (
    DEFAULT_REVIEW_ENGINE_ID,
    DEFAULT_REVIEW_GOOD_MAX_LOSS_CP,
    DEFAULT_REVIEW_GOOD_MIN_LEAD_CP,
    DEFAULT_REVIEW_NORMAL_MAX_LOSS_CP,
    DEFAULT_REVIEW_QUESTION_MAX_LOSS_CP,
    REVIEW_CACHE_DIRNAME,
    REVIEW_CACHE_SCHEMA_VERSION,
    REVIEW_DEFAULT_MOVETIME_MS,
    REVIEW_DEFAULT_MULTI_PV,
    REVIEW_DEFAULT_TIMEOUT_SEC,
    REVIEW_ENGINE_STRENGTH_LEVEL,
    REVIEW_HISTORY_DIRNAME,
    GameReviewResult,
    MoveReviewItem,
    MoveReviewVerdict,
    ReviewCandidateSummary,
    ReviewProgress,
    ReviewQuestionKind,
    ReviewThresholds,
    compute_moves_sha256,
)

__all__ = [
    "DEFAULT_REVIEW_ENGINE_ID",
    "DEFAULT_REVIEW_GOOD_MAX_LOSS_CP",
    "DEFAULT_REVIEW_GOOD_MIN_LEAD_CP",
    "DEFAULT_REVIEW_NORMAL_MAX_LOSS_CP",
    "DEFAULT_REVIEW_QUESTION_MAX_LOSS_CP",
    "REVIEW_CACHE_DIRNAME",
    "REVIEW_CACHE_SCHEMA_VERSION",
    "REVIEW_DEFAULT_MOVETIME_MS",
    "REVIEW_DEFAULT_MULTI_PV",
    "REVIEW_DEFAULT_TIMEOUT_SEC",
    "REVIEW_ENGINE_STRENGTH_LEVEL",
    "REVIEW_HISTORY_DIRNAME",
    "GameReviewResult",
    "MoveReviewItem",
    "MoveReviewVerdict",
    "ReviewAnalyzer",
    "ReviewCacheStore",
    "ReviewCandidateSummary",
    "ReviewProgress",
    "ReviewQuestionKind",
    "ReviewThresholds",
    "build_next_game_focus",
    "build_review_question_response",
    "classify_move_verdict",
    "compute_moves_sha256",
    "select_focus_points",
    "select_good_moves",
    "validate_review_record_id",
]
