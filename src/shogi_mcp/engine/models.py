"""自作将棋エンジン連携の値オブジェクト・強さレベル定義・抽象プロトコル."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from shogi_mcp.domain import Position


class StrengthLevel(StrEnum):
    """AI 対局相手の 3 段階の強さレベル (CN-ENG-002, CN-ENG-005, CN-PLAY-008)."""

    UME = "ume"
    TAKE = "take"
    MATSU = "matsu"

    @property
    def label_ja(self) -> str:
        """画面表示・MCP 応答用の日本語ラベルを返す."""
        return _STRENGTH_LABELS_JA[self]

    @property
    def short_ja(self) -> str:
        """コンパクト UI 用の短縮日本語ラベルを返す."""
        return _STRENGTH_SHORT_JA[self]

    @property
    def description_ja(self) -> str:
        """各強さレベルの特徴説明（日本語）を返す."""
        return _STRENGTH_DESC_JA[self]

    @classmethod
    def from_raw(cls, raw: object, *, default: StrengthLevel | None = None) -> StrengthLevel:
        """任意入力から `StrengthLevel` を復元する。不正値時は安全な既定値（竹）へフォールバック."""
        fallback = default if default is not None else DEFAULT_STRENGTH_LEVEL
        if isinstance(raw, cls):
            return raw
        if not isinstance(raw, str):
            return fallback
        normalized = raw.strip().lower()
        mapping = {
            "ume": cls.UME,
            "梅": cls.UME,
            "take": cls.TAKE,
            "竹": cls.TAKE,
            "matsu": cls.MATSU,
            "松": cls.MATSU,
        }
        return mapping.get(normalized, fallback)


DEFAULT_STRENGTH_LEVEL: StrengthLevel = StrengthLevel.TAKE
ALL_STRENGTH_LEVELS: tuple[StrengthLevel, ...] = (
    StrengthLevel.UME,
    StrengthLevel.TAKE,
    StrengthLevel.MATSU,
)

_STRENGTH_LABELS_JA: dict[StrengthLevel, str] = {
    StrengthLevel.UME: "梅（初級）",
    StrengthLevel.TAKE: "竹（中級）",
    StrengthLevel.MATSU: "松（上級）",
}

_STRENGTH_SHORT_JA: dict[StrengthLevel, str] = {
    StrengthLevel.UME: "梅",
    StrengthLevel.TAKE: "竹",
    StrengthLevel.MATSU: "松",
}

_STRENGTH_DESC_JA: dict[StrengthLevel, str] = {
    StrengthLevel.UME: "初心者が楽しく指せる軽探索と適度な揺らぎ",
    StrengthLevel.TAKE: "基本戦術と中盤構想を備えた標準バランス",
    StrengthLevel.MATSU: "深い読みと詰み探索で手応えのある上級探索",
}


@dataclass(frozen=True)
class CandidateMove:
    """MultiPV 解析で得られた 1 候補手の情報 (CN-ENG-003)."""

    rank: int
    move_usi: str
    move_ja: str
    score_cp: int | None
    mate_plies: int | None
    pv: tuple[str, ...]
    depth: int


@dataclass(frozen=True)
class EngineAnalysisResult:
    """内蔵将棋エンジンによる現在局面の解析結果 (CN-ENG-003, CN-ENG-006)."""

    available: bool
    strength_level: StrengthLevel
    candidates: tuple[CandidateMove, ...] = ()
    best_move: str | None = None
    depth: int = 0
    nodes: int = 0
    elapsed_ms: int = 0
    error_code: str | None = None
    error_message: str | None = None


class EngineAnalyzer(Protocol):
    """局面解析エンジンの抽象ポート（DI・テスト差し替え可能）."""

    def analyze(
        self,
        position: Position,
        *,
        strength_level: StrengthLevel,
        multi_pv: int = 3,
        movetime_ms: int | None = None,
        timeout_sec: float = 10.0,
    ) -> EngineAnalysisResult:
        """指定局面を読み取り専用で解析し、上位候補手・評価値・読み筋を返す."""
        ...

    def notify_new_game(self) -> None:
        """新規対局開始時に進行中解析を中断しエンジン内部状態をリセットする."""
        ...

    def cancel_current_analysis(self) -> None:
        """進行中の解析へ中断要求 (`stop`) を送る."""
        ...

    def close(self) -> None:
        """エンジン子プロセスを確実に終了・回収する (CN-ENG-INV-004)."""
        ...
