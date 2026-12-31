"""対局画面上へ重ねて表示する終局リザルトオーバーレイ (CN-PLAY-006, CN-COACH-009)."""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QEvent, QObject, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QFont,
    QHideEvent,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from shogi_mcp.application import (
    DEFAULT_STRENGTH_LEVEL,
    PERSONA_ID_CUSTOM,
    RESULT_OUTCOME_AGENT_WIN,
    RESULT_OUTCOME_DRAW,
    RESULT_OUTCOME_HUMAN_WIN,
    AgentPersona,
    CoachingHighlightPoint,
    CoachingStats,
    StrengthLevel,
    get_default_persona,
)
from shogi_mcp.domain import DEFAULT_GAME_MODE, GameMode, GameResult, Turn
from shogi_mcp.gui.icons import apply_button_icon, load_emblem_pixmap
from shogi_mcp.gui.persona_assets import PersonaAssetLoader
from shogi_mcp.gui.theme import token_color

_PORTRAIT_PANEL_WIDTH = 220
_PORTRAIT_IMAGE_SIZE = QSize(188, 250)
_LOADING_TICK_MS = 350
_CARD_MIN_WIDTH = 560
_CARD_MAX_WIDTH = 820
_MAX_REVIEW_HIGHLIGHTS = 3
_HIGHLIGHT_SUMMARY_MAX_CHARS = 38


def resolve_overlay_result_outcome(
    result: GameResult,
    *,
    human_turn: Turn,
    game_mode: GameMode = DEFAULT_GAME_MODE,
) -> str:
    """終局結果・人間担当手番・対局モードから勝敗区分（agent_win / human_win / draw）を判定する.

    コーチングモード時は人間とキャラクターの味方タッグとして扱い、
    タッグ勝利を `agent_win`（キャラクターの勝利スチル）、タッグ敗北を `human_win` として返す。
    """
    if result.winner is None:
        return RESULT_OUTCOME_DRAW
    human_won = result.winner is human_turn
    if game_mode is GameMode.COACHING:
        return RESULT_OUTCOME_AGENT_WIN if human_won else RESULT_OUTCOME_HUMAN_WIN
    return RESULT_OUTCOME_HUMAN_WIN if human_won else RESULT_OUTCOME_AGENT_WIN


def format_overlay_headline_ja(
    result: GameResult,
    *,
    human_turn: Turn,
    agent_name: str | None = None,
) -> str:
    """通常対局の終局リザルトオーバーレイ用勝敗見出し文字列を整形する."""
    if result.winner is None:
        return f"引き分け（{result.reason.display_ja}）"
    winner_side = result.winner.display_ja
    if result.winner is human_turn:
        return f"あなたの勝ち！（{winner_side}勝利）"
    label = agent_name.strip() if agent_name and agent_name.strip() else "AI エージェント"
    return f"{label}の勝ち（{winner_side}勝利）"


def next_bot_strength_level(current: StrengthLevel) -> StrengthLevel:
    """次レベル BOT 挑戦時の移行先 `StrengthLevel` を返す（梅→竹、竹→松、松→松）."""
    if current is StrengthLevel.UME:
        return StrengthLevel.TAKE
    return StrengthLevel.MATSU


def format_next_level_button_text(current: StrengthLevel) -> str:
    """コーチング終局オーバーレイの次レベル BOT 挑戦ボタン文言を返す."""
    if current is StrengthLevel.MATSU:
        return f"もう一度「{StrengthLevel.MATSU.short_ja} BOT（上級）」に挑戦"
    nxt = next_bot_strength_level(current)
    tier = "中級" if nxt is StrengthLevel.TAKE else "上級"
    return f"次は「{nxt.short_ja} BOT（{tier}）」に挑戦"


def format_next_level_button_tooltip(current: StrengthLevel) -> str:
    """次レベル BOT 挑戦ボタンのツールチップ説明文を返す."""
    if current is StrengthLevel.MATSU:
        return f"最上位の「{StrengthLevel.MATSU.short_ja} BOT（上級）」ともう一度対局する"
    nxt = next_bot_strength_level(current)
    tier = "中級" if nxt is StrengthLevel.TAKE else "上級"
    return f"1 段階強い「{nxt.short_ja} BOT（{tier}）」とコーチング対局を開始する"


def format_coaching_overlay_headlines_ja(
    result: GameResult,
    *,
    human_turn: Turn,
    move_count: int,
    coach_name: str | None = None,
    bot_strength_level: StrengthLevel = DEFAULT_STRENGTH_LEVEL,
) -> tuple[str, str]:
    """コーチング終局用の `(主見出し, タッグサブ見出し)` を整形する (CN-COACH-009)."""
    coach_label = coach_name.strip() if coach_name and coach_name.strip() else "コーチ"
    bot_short = bot_strength_level.short_ja
    reason_ja = result.reason.display_ja
    if result.winner is None:
        headline = f"引き分け（{bot_short} BOT と熱戦）"
        subtitle = f"あなた ＋ {coach_label} のタッグ戦（{move_count}手で{reason_ja}）"
        return (headline, subtitle)
    if result.winner is human_turn:
        headline = f"勝利！ {bot_short} BOT を撃破しました"
        subtitle = f"あなた ＋ {coach_label} のタッグ勝利（{move_count}手で{reason_ja}）"
        return (headline, subtitle)
    headline = f"敗北… {bot_short} BOT に惜敗しました"
    subtitle = f"あなた ＋ {coach_label} のタッグ戦（{move_count}手で{reason_ja}）"
    return (headline, subtitle)


def format_review_highlight_label_ja(
    index: int,
    point: CoachingHighlightPoint,
    *,
    max_summary_chars: int = _HIGHLIGHT_SUMMARY_MAX_CHARS,
) -> tuple[str, str]:
    """3 局面振り返りカード用の `(省略済みボタン表記, ツールチップ全文)` を生成する."""
    summary = point.summary_ja.strip()
    move_tag = f"（{point.move_ja}）" if point.move_ja and point.move_ja not in summary else ""
    prefix = f"#{index} {point.move_index}手目{move_tag}【{point.kind.display_ja}】"
    full_text = f"{prefix} {summary}" if summary else prefix
    if len(summary) > max_summary_chars:
        short_summary = summary[: max(1, max_summary_chars - 1)].rstrip() + "…"
    else:
        short_summary = summary
    display_text = f"{prefix} {short_summary}" if short_summary else prefix
    return (display_text, full_text)


def _draw_overlay_fallback_portrait(persona: AgentPersona, size: QSize) -> QPixmap:
    """立ち絵未設定・破損時に墨色パネルへ馴染む和風駒モチーフを描画する."""
    dpr = 2.0
    w = max(80, size.width())
    h = max(100, size.height())
    out = QPixmap(int(round(w * dpr)), int(round(h * dpr)))
    out.setDevicePixelRatio(dpr)
    out.fill(Qt.GlobalColor.transparent)

    painter = QPainter(out)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

    diameter = min(w, h) * 0.62
    cx = w * 0.5
    cy = h * 0.5
    circle_rect = QRectF(cx - diameter * 0.5, cy - diameter * 0.5, diameter, diameter)

    painter.setBrush(token_color("cutin-band-bg", alpha=160))
    painter.setPen(QPen(token_color("cutin-gold"), 1.6))
    painter.drawEllipse(circle_rect)

    if persona.is_default or persona.persona_id == PERSONA_ID_CUSTOM:
        emblem_sz = max(36, int(round(diameter * 0.76)))
        emblem_pm = load_emblem_pixmap(
            "emblem_default_ai" if persona.is_default else "emblem_custom",
            primary_token="cutin-gold-bright",
            accent_token="cutin-gold",
            bg_token="cutin-band-bg",
            size_px=emblem_sz,
            dpr=dpr,
        )
        if not emblem_pm.isNull():
            painter.drawPixmap(
                int(round(cx - emblem_sz * 0.5)),
                int(round(cy - emblem_sz * 0.5)),
                emblem_pm,
            )
            painter.end()
            return out

    glyph = "☖" if persona.is_default else (persona.display_name.strip()[:1] or "☖")
    font = QFont("Yu Gothic UI")
    font.setBold(True)
    font.setPixelSize(max(24, int(round(diameter * 0.48))))
    painter.setFont(font)
    painter.setPen(token_color("cutin-gold-bright"))
    painter.drawText(circle_rect, Qt.AlignmentFlag.AlignCenter, glyph)
    painter.end()
    return out


class GameOverOverlay(QWidget):
    """終局時に対局画面へ半透明暗幕と立ち絵横並びリザルトカードを重ねるオーバーレイ.

    - `game_view` の子ウィジェットとして管理し、親リサイズ時に全面へ追従する。
    - 左カラム: 墨色×金箔トーンのキャラクター立ち絵・肩書き・名前。
    - 右カラム（通常対局）: 終局バッジ・勝敗見出し・終局理由・総手数・感想エリア・3 操作ボタン。
    - 右カラム（コーチングモード）: タッグ勝敗見出し・成長サマリ 3 点・コーチ総評・
      「この対局で大事だった 3 局面」リスト・4 操作ボタン
      （ホーム／対局画面／ヒント控えめ再戦／次レベル挑戦）。
    - 感想／総評エリアに発信元バッジ（「MCP 感想」等）は設けない。
    - 応答待ち中もすべての操作ボタンは常に操作可能とする。
    """

    rematch_requested = Signal()
    dismiss_requested = Signal()
    home_requested = Signal()
    review_game_requested = Signal()
    export_kif_requested = Signal()
    replay_voice_requested = Signal()
    highlight_preview_requested = Signal(int)
    rematch_low_support_requested = Signal()
    rematch_next_level_requested = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        asset_loader: PersonaAssetLoader | None = None,
    ) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._asset_loader = asset_loader if asset_loader is not None else PersonaAssetLoader()
        self._current_persona: AgentPersona = get_default_persona()
        self._current_result_outcome: str | None = None
        self._current_game_mode: GameMode = DEFAULT_GAME_MODE
        self._current_bot_strength: StrengthLevel = DEFAULT_STRENGTH_LEVEL
        self._current_highlights: tuple[CoachingHighlightPoint, ...] = ()
        self._current_review_text = ""
        self._is_review_waiting = False
        self._is_voice_playing = False
        self._loading_step = 0
        self.highlight_buttons: list[QPushButton] = []

        self._loading_timer = QTimer(self)
        self._loading_timer.setInterval(_LOADING_TICK_MS)
        self._loading_timer.timeout.connect(self._advance_loading_dots)

        self.setVisible(False)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 20, 20, 20)
        root.addStretch(1)

        center_row = QHBoxLayout()
        center_row.addStretch(1)

        self.card = QFrame(self)
        self.card.setProperty("panelRole", "overlayCardRich")
        self.card.setMinimumWidth(_CARD_MIN_WIDTH)
        self.card.setMaximumWidth(_CARD_MAX_WIDTH)

        card_split = QHBoxLayout(self.card)
        card_split.setContentsMargins(0, 0, 0, 0)
        card_split.setSpacing(0)

        # --- 左カラム: 墨色×金箔トーン立ち絵パネル ---
        self.portrait_panel = QFrame(self.card)
        self.portrait_panel.setProperty("panelRole", "overlayPortrait")
        self.portrait_panel.setFixedWidth(_PORTRAIT_PANEL_WIDTH)
        portrait_layout = QVBoxLayout(self.portrait_panel)
        portrait_layout.setContentsMargins(16, 20, 16, 18)
        portrait_layout.setSpacing(6)

        self.portrait_label = QLabel(self.portrait_panel)
        self.portrait_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.portrait_label.setFixedSize(_PORTRAIT_IMAGE_SIZE)
        portrait_layout.addWidget(self.portrait_label, 1, Qt.AlignmentFlag.AlignHCenter)

        self.persona_subtitle_label = QLabel("", self.portrait_panel)
        self.persona_subtitle_label.setProperty("labelRole", "overlayPortraitSubtitle")
        self.persona_subtitle_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.persona_subtitle_label.setWordWrap(True)
        portrait_layout.addWidget(self.persona_subtitle_label)

        self.persona_name_label = QLabel("", self.portrait_panel)
        self.persona_name_label.setProperty("labelRole", "overlayPortraitName")
        self.persona_name_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.persona_name_label.setWordWrap(True)
        portrait_layout.addWidget(self.persona_name_label)

        card_split.addWidget(self.portrait_panel)

        # --- 右カラム: 終局結果・成長サマリ・感想／総評・3 局面振り返り・操作ボタン ---
        right_panel = QWidget(self.card)
        right_layout = QVBoxLayout(right_panel)
        right_layout.setContentsMargins(22, 18, 22, 18)
        right_layout.setSpacing(10)

        badge_row = QHBoxLayout()
        self.badge_label = QLabel("終局", right_panel)
        self.badge_label.setProperty("badgeRole", "gameOver")
        badge_row.addWidget(self.badge_label)
        badge_row.addStretch(1)
        right_layout.addLayout(badge_row)

        self.headline_label = QLabel("", right_panel)
        self.headline_label.setProperty("labelRole", "overlayTitle")
        self.headline_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.headline_label.setWordWrap(True)
        right_layout.addWidget(self.headline_label)

        # コーチングモード専用：タッグ勝敗サブ見出し（通常モード時は非表示）
        self.coaching_tag_subtitle_label = QLabel("", right_panel)
        self.coaching_tag_subtitle_label.setProperty("labelRole", "overlayTagSubtitle")
        self.coaching_tag_subtitle_label.setWordWrap(True)
        self.coaching_tag_subtitle_label.setVisible(False)
        right_layout.addWidget(self.coaching_tag_subtitle_label)

        # 通常対局用メタカード（コーチングモード時はタッグサブ見出しへ集約して非表示）
        self.meta_card = QFrame(right_panel)
        self.meta_card.setProperty("panelRole", "overlayMeta")
        meta_layout = QVBoxLayout(self.meta_card)
        meta_layout.setContentsMargins(14, 8, 14, 8)
        meta_layout.setSpacing(4)

        self.reason_label = QLabel("", self.meta_card)
        self.reason_label.setProperty("labelRole", "overlaySubtitle")
        self.reason_label.setWordWrap(True)
        meta_layout.addWidget(self.reason_label)

        self.move_count_label = QLabel("", self.meta_card)
        self.move_count_label.setProperty("labelRole", "overlaySubtitle")
        meta_layout.addWidget(self.move_count_label)
        right_layout.addWidget(self.meta_card)

        # コーチングモード専用：成長サマリカード 3 点（ヒント / ちょっと待った / おまかせ1手）
        self.coaching_summary_section = QWidget(right_panel)
        summary_row = QHBoxLayout(self.coaching_summary_section)
        summary_row.setContentsMargins(0, 0, 0, 0)
        summary_row.setSpacing(8)
        self.hint_stat_card, self.hint_stat_value_label = self._create_stat_card(
            "ヒント使用", self.coaching_summary_section
        )
        self.blunder_stat_card, self.blunder_stat_value_label = self._create_stat_card(
            "ちょっと待った", self.coaching_summary_section
        )
        self.proxy_stat_card, self.proxy_stat_value_label = self._create_stat_card(
            "1手おまかせ", self.coaching_summary_section
        )
        summary_row.addWidget(self.hint_stat_card, 1)
        summary_row.addWidget(self.blunder_stat_card, 1)
        summary_row.addWidget(self.proxy_stat_card, 1)
        self.coaching_summary_section.setVisible(False)
        right_layout.addWidget(self.coaching_summary_section)

        # 感想／総評エリア（「MCP 感想」などの発信元バッジは配置しない）
        self.comment_card = QFrame(right_panel)
        self.comment_card.setProperty("panelRole", "overlayCommentCard")
        comment_card_layout = QVBoxLayout(self.comment_card)
        comment_card_layout.setContentsMargins(14, 10, 14, 10)
        comment_card_layout.setSpacing(6)

        self.comment_stack = QStackedWidget(self.comment_card)

        # ページ 0: 応答待ちローディング
        self.waiting_page = QWidget(self.comment_stack)
        waiting_layout = QVBoxLayout(self.waiting_page)
        waiting_layout.setContentsMargins(0, 4, 0, 4)
        waiting_layout.setSpacing(4)

        waiting_row = QHBoxLayout()
        waiting_row.setSpacing(6)
        self.waiting_label = QLabel("対局を振り返っています", self.waiting_page)
        self.waiting_label.setProperty("labelRole", "overlayWaitingText")
        waiting_row.addWidget(self.waiting_label)

        self.loading_dots: tuple[QLabel, QLabel, QLabel] = (
            self._create_loading_dot(self.waiting_page),
            self._create_loading_dot(self.waiting_page),
            self._create_loading_dot(self.waiting_page),
        )
        for dot in self.loading_dots:
            waiting_row.addWidget(dot)
        waiting_row.addStretch(1)
        waiting_layout.addLayout(waiting_row)

        self.waiting_hint_label = QLabel(
            "待たずに下のボタンから進めます",
            self.waiting_page,
        )
        self.waiting_hint_label.setProperty("labelRole", "overlayWaitingHint")
        waiting_layout.addWidget(self.waiting_hint_label)
        self.comment_stack.addWidget(self.waiting_page)

        # ページ 1: 感想／総評本文 + 読み上げボタン
        self.text_page = QWidget(self.comment_stack)
        text_layout = QVBoxLayout(self.text_page)
        text_layout.setContentsMargins(0, 0, 0, 0)
        text_layout.setSpacing(6)

        self.comment_scroll = QScrollArea(self.text_page)
        self.comment_scroll.setProperty("scrollRole", "overlayCommentScroll")
        self.comment_scroll.setWidgetResizable(True)
        self.comment_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.comment_scroll.setMaximumHeight(112)

        self.comment_label = QLabel("", self.comment_scroll)
        self.comment_label.setProperty("labelRole", "overlayCommentText")
        self.comment_label.setWordWrap(True)
        self.comment_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.comment_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.comment_scroll.setWidget(self.comment_label)
        text_layout.addWidget(self.comment_scroll, 1)

        voice_row = QHBoxLayout()
        voice_row.addStretch(1)
        self.voice_button = QPushButton("読み上げ", self.text_page)
        self.voice_button.setProperty("btnRole", "overlayVoice")
        self.voice_button.setProperty("playing", "false")
        self.voice_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.voice_button.setEnabled(False)
        self.voice_button.clicked.connect(self.replay_voice_requested.emit)
        voice_row.addWidget(self.voice_button)
        text_layout.addLayout(voice_row)
        self.comment_stack.addWidget(self.text_page)

        comment_card_layout.addWidget(self.comment_stack)
        right_layout.addWidget(self.comment_card, 1)

        # コーチングモード専用：「この対局で大事だった 3 局面」振り返りリスト
        self.coaching_highlights_section = QWidget(right_panel)
        highlights_root = QVBoxLayout(self.coaching_highlights_section)
        highlights_root.setContentsMargins(0, 0, 0, 0)
        highlights_root.setSpacing(5)

        self.highlights_heading_label = QLabel(
            "この対局で大事だった 3 局面",
            self.coaching_highlights_section,
        )
        self.highlights_heading_label.setProperty("labelRole", "overlaySectionHeading")
        highlights_root.addWidget(self.highlights_heading_label)

        self._highlights_list_layout = QVBoxLayout()
        self._highlights_list_layout.setContentsMargins(0, 0, 0, 0)
        self._highlights_list_layout.setSpacing(5)
        highlights_root.addLayout(self._highlights_list_layout)

        self.highlights_empty_label = QLabel(
            "大きな評価変動はなく、安定した一局でした。",
            self.coaching_highlights_section,
        )
        self.highlights_empty_label.setProperty("labelRole", "muted")
        self.highlights_empty_label.setWordWrap(True)
        self.highlights_empty_label.setVisible(False)
        highlights_root.addWidget(self.highlights_empty_label)

        self.coaching_highlights_section.setVisible(False)
        right_layout.addWidget(self.coaching_highlights_section)

        # 通常対局用操作ボタン群（応答待ち中を含め常にクリック可能）
        self.normal_actions_container = QWidget(right_panel)
        normal_actions_layout = QVBoxLayout(self.normal_actions_container)
        normal_actions_layout.setContentsMargins(0, 0, 0, 0)
        normal_actions_layout.setSpacing(10)

        self.rematch_button = QPushButton("もう一度対局する", self.normal_actions_container)
        self.rematch_button.setProperty("btnRole", "primary")
        self.rematch_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.rematch_button.setMinimumHeight(40)
        self.rematch_button.clicked.connect(self.rematch_requested.emit)
        normal_actions_layout.addWidget(self.rematch_button)

        normal_review_row = QHBoxLayout()
        normal_review_row.setSpacing(10)

        self.review_game_button = QPushButton(
            "この対局を振り返る",
            self.normal_actions_container,
        )
        apply_button_icon(
            self.review_game_button, "history", color_token="text-primary", size_px=15
        )
        self.review_game_button.setProperty("btnRole", "secondary")
        self.review_game_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.review_game_button.setMinimumHeight(36)
        self.review_game_button.setMinimumWidth(0)
        self.review_game_button.clicked.connect(self.review_game_requested.emit)
        normal_review_row.addWidget(self.review_game_button, 1)

        self.export_kif_button = QPushButton(
            ".kif 書き出し",
            self.normal_actions_container,
        )
        apply_button_icon(
            self.export_kif_button, "export_kif", color_token="text-primary", size_px=15
        )
        self.export_kif_button.setProperty("btnRole", "secondary")
        self.export_kif_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.export_kif_button.setMinimumHeight(36)
        self.export_kif_button.setMinimumWidth(0)
        self.export_kif_button.clicked.connect(self.export_kif_requested.emit)
        normal_review_row.addWidget(self.export_kif_button, 1)

        normal_actions_layout.addLayout(normal_review_row)

        sub_actions = QHBoxLayout()
        sub_actions.setSpacing(10)

        self.close_button = QPushButton("閉じる", self.normal_actions_container)
        self.close_button.setProperty("btnRole", "secondary")
        self.close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_button.setMinimumHeight(36)
        self.close_button.clicked.connect(self._on_close_clicked)
        sub_actions.addWidget(self.close_button, 1)

        self.home_button = QPushButton("ホームへ戻る", self.normal_actions_container)
        self.home_button.setProperty("btnRole", "secondary")
        self.home_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.home_button.setMinimumHeight(36)
        self.home_button.clicked.connect(self._on_home_clicked)
        sub_actions.addWidget(self.home_button, 1)

        normal_actions_layout.addLayout(sub_actions)
        right_layout.addWidget(self.normal_actions_container)

        # コーチングモード専用操作ボタン群（応答待ち中を含め常にクリック可能）
        self.coaching_actions_container = QWidget(right_panel)
        coaching_actions_layout = QVBoxLayout(self.coaching_actions_container)
        coaching_actions_layout.setContentsMargins(0, 2, 0, 0)
        coaching_actions_layout.setSpacing(8)

        rematch_row = QHBoxLayout()
        rematch_row.setSpacing(8)

        self.rematch_low_support_button = QPushButton(
            "ヒント控えめで再戦",
            self.coaching_actions_container,
        )
        self.rematch_low_support_button.setProperty("btnRole", "secondary")
        self.rematch_low_support_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.rematch_low_support_button.setMinimumHeight(38)
        self.rematch_low_support_button.setMinimumWidth(0)
        self.rematch_low_support_button.setToolTip(
            "同じ強さの BOT と、サポート頻度「控えめ」で再戦する"
        )
        self.rematch_low_support_button.clicked.connect(self._on_rematch_low_support_clicked)
        rematch_row.addWidget(self.rematch_low_support_button, 2)

        self.rematch_next_level_button = QPushButton(
            format_next_level_button_text(DEFAULT_STRENGTH_LEVEL),
            self.coaching_actions_container,
        )
        apply_button_icon(
            self.rematch_next_level_button,
            "arrow_right",
            color_token="text-on-accent",
            size_px=14,
        )
        self.rematch_next_level_button.setProperty("btnRole", "primary")
        self.rematch_next_level_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.rematch_next_level_button.setMinimumHeight(38)
        self.rematch_next_level_button.setMinimumWidth(0)
        self.rematch_next_level_button.setToolTip(
            format_next_level_button_tooltip(DEFAULT_STRENGTH_LEVEL)
        )
        self.rematch_next_level_button.clicked.connect(self._on_rematch_next_level_clicked)
        rematch_row.addWidget(self.rematch_next_level_button, 3)
        coaching_actions_layout.addLayout(rematch_row)

        coaching_review_row = QHBoxLayout()
        coaching_review_row.setSpacing(8)

        self.coaching_review_game_button = QPushButton(
            "この対局を振り返る",
            self.coaching_actions_container,
        )
        apply_button_icon(
            self.coaching_review_game_button, "history", color_token="text-primary", size_px=15
        )
        self.coaching_review_game_button.setProperty("btnRole", "secondary")
        self.coaching_review_game_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.coaching_review_game_button.setMinimumHeight(34)
        self.coaching_review_game_button.setMinimumWidth(0)
        self.coaching_review_game_button.clicked.connect(self.review_game_requested.emit)
        coaching_review_row.addWidget(self.coaching_review_game_button, 1)

        self.coaching_export_kif_button = QPushButton(
            ".kif 書き出し",
            self.coaching_actions_container,
        )
        apply_button_icon(
            self.coaching_export_kif_button, "export_kif", color_token="text-primary", size_px=15
        )
        self.coaching_export_kif_button.setProperty("btnRole", "secondary")
        self.coaching_export_kif_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.coaching_export_kif_button.setMinimumHeight(34)
        self.coaching_export_kif_button.setMinimumWidth(0)
        self.coaching_export_kif_button.clicked.connect(self.export_kif_requested.emit)
        coaching_review_row.addWidget(self.coaching_export_kif_button, 1)
        coaching_actions_layout.addLayout(coaching_review_row)

        nav_row = QHBoxLayout()
        nav_row.setSpacing(8)

        self.coaching_dismiss_button = QPushButton(
            "対局画面に戻る",
            self.coaching_actions_container,
        )
        apply_button_icon(
            self.coaching_dismiss_button, "arrow_left", color_token="text-primary", size_px=14
        )
        self.coaching_dismiss_button.setProperty("btnRole", "secondary")
        self.coaching_dismiss_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.coaching_dismiss_button.setMinimumHeight(34)
        self.coaching_dismiss_button.setMinimumWidth(0)
        self.coaching_dismiss_button.clicked.connect(self._on_close_clicked)
        nav_row.addWidget(self.coaching_dismiss_button, 1)

        self.coaching_home_button = QPushButton(
            "ホームに戻る",
            self.coaching_actions_container,
        )
        apply_button_icon(self.coaching_home_button, "home", color_token="text-primary", size_px=14)
        self.coaching_home_button.setProperty("btnRole", "secondary")
        self.coaching_home_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.coaching_home_button.setMinimumHeight(34)
        self.coaching_home_button.setMinimumWidth(0)
        self.coaching_home_button.clicked.connect(self._on_home_clicked)
        nav_row.addWidget(self.coaching_home_button, 1)
        coaching_actions_layout.addLayout(nav_row)

        self.coaching_actions_container.setVisible(False)
        right_layout.addWidget(self.coaching_actions_container)

        card_split.addWidget(right_panel, 1)

        center_row.addWidget(self.card)
        center_row.addStretch(1)
        root.addLayout(center_row)
        root.addStretch(1)

        self._apply_persona(self._current_persona)
        self._apply_loading_dots()
        self.comment_stack.setCurrentWidget(self.text_page)

        if parent is not None:
            parent.installEventFilter(self)
            self.sync_to_parent()

    @staticmethod
    def _create_loading_dot(parent: QWidget) -> QLabel:
        dot = QLabel("●", parent)
        dot.setProperty("labelRole", "overlayLoadingDot")
        dot.setProperty("active", "false")
        return dot

    @staticmethod
    def _create_stat_card(caption: str, parent: QWidget) -> tuple[QFrame, QLabel]:
        card = QFrame(parent)
        card.setProperty("panelRole", "overlayStatsCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(10, 6, 10, 6)
        layout.setSpacing(2)

        caption_lbl = QLabel(caption, card)
        caption_lbl.setProperty("labelRole", "overlayStatCaption")
        caption_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(caption_lbl)

        value_lbl = QLabel("0回", card)
        value_lbl.setProperty("labelRole", "overlayStatValue")
        value_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(value_lbl)
        return (card, value_lbl)

    @property
    def is_review_waiting(self) -> bool:
        """感想／総評応答待ちローディング表示中であれば True を返す."""
        return self._is_review_waiting

    @property
    def current_review_text(self) -> str:
        """現在表示中の感想／総評本文を返す."""
        return self._current_review_text

    @property
    def current_result_outcome(self) -> str | None:
        """直近表示した終局勝敗区分（agent_win / human_win / draw）を返す."""
        return self._current_result_outcome

    @property
    def is_voice_playing(self) -> bool:
        """読み上げボタンが再生中表示であれば True を返す."""
        return self._is_voice_playing

    @property
    def is_coaching_mode(self) -> bool:
        """現在コーチング終局 UI モードで表示構成中であれば True を返す."""
        return self._current_game_mode is GameMode.COACHING

    @property
    def current_highlights(self) -> tuple[CoachingHighlightPoint, ...]:
        """現在保持している 3 局面振り返りハイライト一覧を返す."""
        return self._current_highlights

    def _apply_persona(self, persona: AgentPersona, *, outcome: str | None = None) -> None:
        self._current_persona = persona
        self._current_result_outcome = outcome
        self.persona_name_label.setText(persona.display_name)
        subtitle = persona.subtitle.strip()
        self.persona_subtitle_label.setText(subtitle)
        self.persona_subtitle_label.setVisible(bool(subtitle))

        if outcome is not None:
            pixmap = self._asset_loader.load_result_portrait_pixmap(
                persona,
                outcome,
                _PORTRAIT_IMAGE_SIZE,
                fallback_on_missing=False,
            )
        else:
            pixmap = self._asset_loader.load_standing_pixmap(
                persona,
                _PORTRAIT_IMAGE_SIZE,
                fallback_on_missing=False,
            )
        if pixmap.isNull():
            pixmap = _draw_overlay_fallback_portrait(persona, _PORTRAIT_IMAGE_SIZE)
        self.portrait_label.setPixmap(pixmap)

    def _apply_loading_dots(self) -> None:
        for idx, dot in enumerate(self.loading_dots):
            active = idx == self._loading_step
            dot.setProperty("active", "true" if active else "false")
            dot.style().unpolish(dot)
            dot.style().polish(dot)

    def _advance_loading_dots(self) -> None:
        self._loading_step = (self._loading_step + 1) % len(self.loading_dots)
        self._apply_loading_dots()

    def _stop_loading_timer(self) -> None:
        if self._loading_timer.isActive():
            self._loading_timer.stop()

    def _clear_highlight_buttons(self) -> None:
        for btn in self.highlight_buttons:
            self._highlights_list_layout.removeWidget(btn)
            btn.setParent(None)
            btn.deleteLater()
        self.highlight_buttons.clear()

    def _populate_review_highlights(
        self,
        highlights: Sequence[CoachingHighlightPoint],
    ) -> None:
        self._clear_highlight_buttons()
        trimmed = tuple(highlights[:_MAX_REVIEW_HIGHLIGHTS])
        self._current_highlights = trimmed

        if not trimmed:
            self.highlights_empty_label.setVisible(True)
            return

        self.highlights_empty_label.setVisible(False)
        for idx, point in enumerate(trimmed, start=1):
            display_text, full_text = format_review_highlight_label_ja(idx, point)
            btn = QPushButton(display_text, self.coaching_highlights_section)
            btn.setProperty("btnRole", "reviewHighlightCard")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            btn.setMinimumWidth(0)
            btn.setToolTip(f"{full_text}\nクリックでこの局面を盤面プレビュー")
            btn.clicked.connect(
                lambda _checked=False, move_idx=point.move_index: self._on_highlight_clicked(
                    move_idx
                )
            )
            self._highlights_list_layout.addWidget(btn)
            self.highlight_buttons.append(btn)

    def set_review_waiting(self) -> None:
        """感想／総評応答待ちのローディング表示へ切り替える（操作ボタンは常に有効）."""
        self._is_review_waiting = True
        self._current_review_text = ""
        self._loading_step = 0
        self.comment_label.setText("")
        self.voice_button.setEnabled(False)
        self.set_voice_playing(False)
        self.comment_stack.setCurrentWidget(self.waiting_page)
        self._apply_loading_dots()
        if self.isVisible():
            self._loading_timer.start()

    def set_review_text(self, text: str) -> None:
        """ローディングを停止し、確定した感想／総評本文と読み上げボタンを表示する."""
        cleaned = text.strip()
        self._is_review_waiting = False
        self._stop_loading_timer()
        self._current_review_text = cleaned
        self.comment_label.setText(cleaned)
        self.voice_button.setEnabled(bool(cleaned))
        if not cleaned:
            self.set_voice_playing(False)
        self.comment_stack.setCurrentWidget(self.text_page)
        self.comment_scroll.verticalScrollBar().setValue(0)

    def set_voice_playing(self, playing: bool) -> None:
        """読み上げボタンの再生中／停止中表示を切り替える."""
        self._is_voice_playing = bool(playing)
        self.voice_button.setText("再生中" if self._is_voice_playing else "読み上げ")
        self.voice_button.setProperty("playing", "true" if self._is_voice_playing else "false")
        self.voice_button.style().unpolish(self.voice_button)
        self.voice_button.style().polish(self.voice_button)

    def sync_to_parent(self) -> None:
        """親コンテナ（`game_view`）の全面サイズへ自身のジオメトリを追従させる."""
        parent = self.parentWidget()
        if parent is not None:
            self.setGeometry(parent.rect())
            avail = max(480, parent.width() - 48)
            max_w = min(_CARD_MAX_WIDTH, avail)
            min_w = min(_CARD_MIN_WIDTH, max_w)
            self.card.setMinimumWidth(min_w)
            self.card.setMaximumWidth(max_w)
            avail_h = max(360, parent.height() - 32)
            self.card.setMaximumHeight(avail_h)

    def show_result(
        self,
        result: GameResult,
        *,
        human_turn: Turn,
        move_count: int,
        persona: AgentPersona | None = None,
        game_mode: GameMode = DEFAULT_GAME_MODE,
        bot_strength_level: StrengthLevel = DEFAULT_STRENGTH_LEVEL,
        coaching_stats: CoachingStats | None = None,
        review_highlights: Sequence[CoachingHighlightPoint] = (),
    ) -> None:
        """勝敗見出し・終局理由・総手数・勝敗別ポートレート・コーチング振り返りを設定して前面表示する."""
        resolved_persona = persona if persona is not None else get_default_persona()
        outcome = resolve_overlay_result_outcome(
            result,
            human_turn=human_turn,
            game_mode=game_mode,
        )
        self._apply_persona(resolved_persona, outcome=outcome)
        self._current_game_mode = game_mode
        self._current_bot_strength = bot_strength_level
        is_coaching = game_mode is GameMode.COACHING

        self.reason_label.setText(f"終局理由: {result.reason.display_ja}")
        self.move_count_label.setText(f"総手数: {move_count}手")

        if is_coaching:
            coach_name = None if resolved_persona.is_default else resolved_persona.display_name
            headline, tag_subtitle = format_coaching_overlay_headlines_ja(
                result,
                human_turn=human_turn,
                move_count=move_count,
                coach_name=coach_name,
                bot_strength_level=bot_strength_level,
            )
            stats = coaching_stats if coaching_stats is not None else CoachingStats()
            self.badge_label.setText("コーチング終局")
            self.headline_label.setText(headline)
            self.coaching_tag_subtitle_label.setText(tag_subtitle)
            self.waiting_label.setText("コーチが対局を振り返っています")
            self.comment_scroll.setMaximumHeight(88)
            self.hint_stat_value_label.setText(f"{stats.hint_count}回")
            self.blunder_stat_value_label.setText(f"{stats.blunder_warnings_count}回")
            self.proxy_stat_value_label.setText(f"{stats.proxy_move_count}回")
            self._populate_review_highlights(review_highlights)
            self.rematch_next_level_button.setText(
                format_next_level_button_text(bot_strength_level)
            )
            self.rematch_next_level_button.setToolTip(
                format_next_level_button_tooltip(bot_strength_level)
            )
        else:
            agent_name = None if resolved_persona.is_default else resolved_persona.display_name
            self.badge_label.setText("終局")
            self.headline_label.setText(
                format_overlay_headline_ja(result, human_turn=human_turn, agent_name=agent_name)
            )
            self.coaching_tag_subtitle_label.setText("")
            self.waiting_label.setText("対局を振り返っています")
            self.comment_scroll.setMaximumHeight(112)
            self._clear_highlight_buttons()
            self._current_highlights = ()

        self.meta_card.setVisible(not is_coaching)
        self.normal_actions_container.setVisible(not is_coaching)
        self.coaching_tag_subtitle_label.setVisible(is_coaching)
        self.coaching_summary_section.setVisible(is_coaching)
        self.coaching_highlights_section.setVisible(is_coaching)
        self.coaching_actions_container.setVisible(is_coaching)

        self.sync_to_parent()
        self.setVisible(True)
        self.raise_()
        if self._is_review_waiting:
            self._loading_timer.start()
        if self.isVisible():
            self.setFocus(Qt.FocusReason.PopupFocusReason)

    def hide_for_preview(self) -> None:
        """盤面プレビュー表示のため総評状態を保持したままオーバーレイを一時非表示にする."""
        self._stop_loading_timer()
        self.setVisible(False)

    def reopen_from_preview(self) -> None:
        """盤面プレビュー終了後に保持していた終局オーバーレイ状態へ即座に復帰する."""
        self.sync_to_parent()
        self.setVisible(True)
        self.raise_()
        if self._is_review_waiting:
            self._loading_timer.start()
        if self.isVisible():
            self.setFocus(Qt.FocusReason.PopupFocusReason)

    def dismiss(self) -> None:
        """ローディングアニメーションを停止し、オーバーレイを非表示にする."""
        self._stop_loading_timer()
        self.setVisible(False)

    def shutdown(self) -> None:
        """タイマー・再生状態表示を安全に停止してオーバーレイを非表示にする."""
        self._is_review_waiting = False
        self._stop_loading_timer()
        self.set_voice_playing(False)
        self.setVisible(False)

    def hideEvent(self, event: QHideEvent) -> None:
        """非表示遷移時はローディングタイマーを確実に停止する."""
        self._stop_loading_timer()
        super().hideEvent(event)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """親ウィジェットのリサイズ・表示イベントに追従して全面ジオメトリを更新する."""
        if watched is self.parentWidget() and event.type() in (
            QEvent.Type.Resize,
            QEvent.Type.Show,
        ):
            self.sync_to_parent()
            if self.isVisible():
                self.raise_()
        return super().eventFilter(watched, event)

    def paintEvent(self, event: QPaintEvent) -> None:
        """セマンティックトークン `surface-overlay` を用いて半透明バックドロップを描画する."""
        painter = QPainter(self)
        painter.fillRect(self.rect(), token_color("surface-overlay", alpha=145))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        """暗幕領域のクリックが背面ウィジェットへ貫通しないよう吸収する."""
        event.accept()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Escape キー押下でオーバーレイを閉じる."""
        if event.key() == Qt.Key.Key_Escape:
            self._on_close_clicked()
            event.accept()
            return
        super().keyPressEvent(event)

    def _on_close_clicked(self) -> None:
        self.dismiss()
        self.dismiss_requested.emit()

    def _on_home_clicked(self) -> None:
        self.dismiss()
        self.home_requested.emit()

    def _on_highlight_clicked(self, move_index: int) -> None:
        self.highlight_preview_requested.emit(move_index)

    def _on_rematch_low_support_clicked(self) -> None:
        self.dismiss()
        self.rematch_low_support_requested.emit()

    def _on_rematch_next_level_clicked(self) -> None:
        self.dismiss()
        self.rematch_next_level_requested.emit()
