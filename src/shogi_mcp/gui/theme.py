"""Shogi_MCP デザインシステム（和モダンセマンティックトークンおよび共通 QSS 正本）."""

from __future__ import annotations

from PySide6.QtGui import QColor

# 全 GUI コンポーネントが参照するセマンティックカラートークン正本
# （他ファイルへ Hex カラーコードを直書きしないこと: cldd_ui_spec_rules.md 準拠）
THEME_TOKENS: dict[str, str] = {
    # サーフェス層（和紙ベース）
    "surface-window": "#F7F4EE",
    "surface-panel": "#FFFFFF",
    "surface-elevated": "#FBF9F5",
    "surface-subtle": "#EFEAE0",
    "surface-disabled": "#E5E0D6",
    "surface-overlay": "#1A1E24",
    # 境界線
    "border-default": "#DDD5C7",
    "border-subtle": "#EAE4D8",
    "border-strong": "#8B5E2E",
    # テキスト層（濃藍ベース）
    "text-primary": "#262A30",
    "text-secondary": "#5E6269",
    "text-muted": "#7D8087",
    "text-disabled": "#9FA2A8",
    "text-on-accent": "#FFFFFF",
    # プライマリ・アクションボタン（深緑 / 生成り / 朱赤 / 琥珀）
    "accent-primary": "#2E7D5B",
    "accent-primary-hover": "#24664A",
    "accent-primary-pressed": "#1C503A",
    "accent-primary-soft": "#E6F2EC",
    "accent-primary-soft-hover": "#D5E9DF",
    "accent-secondary": "#F2EDE3",
    "accent-secondary-hover": "#E6DEC9",
    "accent-secondary-pressed": "#D6CBB3",
    "accent-danger": "#C0392B",
    "accent-danger-hover": "#9F2D22",
    "accent-danger-pressed": "#7E231A",
    "accent-warning": "#D97706",
    "accent-warning-soft": "#FEF3C7",
    # 本榧将棋盤・格子・星・ハイライト
    "board-frame": "#8B5E2E",
    "board-frame-accent": "#B8864B",
    "board-surface": "#E6C17A",
    "board-surface-light": "#EED091",
    "board-surface-dark": "#D7AD62",
    "board-grid-border": "#5A3D1C",
    "board-coord-text": "#4E3317",
    "board-cell-bg": "#E6C17A",
    "board-cell-hover": "#F3D99C",
    "board-cell-selected": "#F2A93B",
    "board-cell-selected-hover": "#E29522",
    "board-cell-legal": "#2E7D5B",
    "board-cell-legal-hover": "#24664A",
    "board-cell-last-move": "#F5C96B",
    "board-cell-last-move-hover": "#EDB94E",
    "board-cell-opponent-trail": "#DC2626",
    "board-cell-opponent-trail-border": "#B91C1C",
    # 五角形黄楊風駒トークン
    "piece-body-light": "#FDF3D4",
    "piece-body-dark": "#DFBE78",
    "piece-border": "#8C6330",
    "piece-shadow": "#4A3114",
    "piece-sente": "#262A30",
    "piece-gote": "#262A30",
    "piece-promoted": "#C0392B",
    # 木目調駒台・持ち駒ボタン・枚数バッジ（選択中 × ホバー分離）
    "komadai-bg": "#D4A76A",
    "komadai-bg-dark": "#B8864B",
    "komadai-border": "#8B5E2E",
    "komadai-title": "#3D2610",
    "komadai-muted": "#5A3D1C",
    "hand-btn-bg": "#EFE3C6",
    "hand-btn-hover": "#F8EED8",
    "hand-btn-selected": "#2E7D5B",
    "hand-btn-selected-hover": "#24664A",
    "hand-badge-bg": "#262A30",
    "hand-badge-text": "#FFFFFF",
    # ステータスバッジ（緑／琥珀／赤）および対局状態
    "status-connected-bg": "#E6F4ED",
    "status-connected-bg-hover": "#D3EBDF",
    "status-connected-border": "#A5D6BD",
    "status-connected-text": "#1F6346",
    "status-connected-dot": "#2E7D5B",
    "status-waiting-bg": "#FEF3C7",
    "status-waiting-bg-hover": "#FDE69A",
    "status-waiting-border": "#F2C97D",
    "status-waiting-text": "#9A5204",
    "status-waiting-dot": "#D97706",
    "status-error-bg": "#FDECEC",
    "status-error-bg-hover": "#FAD6D6",
    "status-error-border": "#EBADAD",
    "status-error-text": "#9E2A2B",
    "status-error-dot": "#C0392B",
    "status-human": "#2E7D5B",
    "status-agent-wait": "#B45309",
    "status-finished": "#4B4453",
    "status-mcp-ok": "#2E7D5B",
    "status-mcp-stopped": "#C0392B",
    # スリムヘッダー・吹き出しチャット・モーダル
    "header-bg": "#FBF9F5",
    "header-border": "#DDD5C7",
    "chat-human-bg": "#E6F2EC",
    "chat-human-border": "#B7DEC9",
    "chat-agent-bg": "#FFFFFF",
    "chat-agent-border": "#DDD5C7",
    "chat-system-undo-text": "#7D8087",
    "chat-system-blunder-text": "#9E2A2B",
    "chat-system-proxy-text": "#1F6346",
    "modal-bg": "#FBF9F5",
    "modal-border": "#CFC5B4",
    # キャラクター選択・丸形アバター・トリミング UI
    "persona-card-bg": "#FBF9F5",
    "persona-card-hover": "#EFEAE0",
    "persona-card-selected-bg": "#E6F2EC",
    "persona-card-selected-hover": "#D5E9DF",
    "persona-avatar-ring": "#CFC5B4",
    "persona-avatar-ring-hover": "#2E7D5B",
    "persona-placeholder-bg": "#EFEAE0",
    "persona-placeholder-fg": "#5E6269",
    "expression-normal-ring": "#CFC5B4",
    "expression-smug-ring": "#946200",
    "expression-smug-badge-bg": "#946200",
    "expression-surprised-ring": "#2E5B88",
    "expression-surprised-badge-bg": "#2E5B88",
    "expression-frustrated-ring": "#B83227",
    "expression-frustrated-badge-bg": "#B83227",
    "expression-badge-fg": "#FFFFFF",
    "crop-canvas-bg": "#262A30",
    "crop-guide-ring": "#FFFFFF",
    # 王手カットイン演出（案B: 和紙巻物・墨筆一閃型）
    "cutin-band-bg": "#181512",
    "cutin-band-washi": "#2B2520",
    "cutin-band-edge": "#0E0C0A",
    "cutin-gold": "#D4AF5A",
    "cutin-gold-bright": "#F0D68A",
    "cutin-text": "#F7F1E3",
    "cutin-text-sub": "#E6D5B8",
    "cutin-text-shadow": "#0B0907",
    "cutin-ink-splash": "#14110F",
    "cutin-vermilion": "#B83227",
    "cutin-vermilion-light": "#E05A47",
    # コーチングモード：盤面オーバーレイ（攻め＝青 / 守り＝緑 / 危険＝赤 / チャンス＝琥珀）
    "overlay-offense": "#2563EB",
    "overlay-offense-soft": "#DBEAFE",
    "overlay-offense-stroke": "#1D4ED8",
    "overlay-defense": "#16A34A",
    "overlay-defense-soft": "#DCFCE7",
    "overlay-defense-stroke": "#15803D",
    "overlay-danger": "#DC2626",
    "overlay-danger-soft": "#FEE2E2",
    "overlay-danger-stroke": "#991B1B",
    "overlay-chance": "#D97706",
    "overlay-chance-soft": "#FEF3C7",
    "overlay-chance-stroke": "#B45309",
    "overlay-outline": "#FFFFFF",
    "overlay-preview-border": "#2E7D5B",
    # コーチングモード：バナー・アクションバー・ヒント要約・クイック質問チップ
    "banner-blunder-bg": "#FDECEC",
    "banner-blunder-border": "#E08A8A",
    "banner-blunder-text": "#8B1E1E",
    "banner-chance-bg": "#FEF3C7",
    "banner-chance-border": "#E6B85C",
    "banner-chance-text": "#854D0E",
    "coaching-bar-bg": "#FBF9F5",
    "coaching-bar-border": "#DDD5C7",
    "coaching-hint-bg": "#EBF3FF",
    "coaching-hint-border": "#B6D0FA",
    "coaching-hint-text": "#1E40AF",
    "coaching-chip-bg": "#F2EDE3",
    "coaching-chip-hover": "#E6DEC9",
    "coaching-chip-pressed": "#D6CBB3",
    "coaching-chip-border": "#CFC5B4",
    "coaching-freq-chip-bg": "#E6F2EC",
    "coaching-freq-chip-border": "#A5D6BD",
    "coaching-freq-chip-text": "#1F6346",
    "status-blunder-hold": "#B91C1C",
    # 振り返り診断バッジ（好手／自然／やや疑問／見直し推奨）
    "review-badge-good-bg": "#E6F4ED",
    "review-badge-good-border": "#A5D6BD",
    "review-badge-good-text": "#1F6346",
    "review-badge-natural-bg": "#EFEAE0",
    "review-badge-natural-border": "#CFC5B4",
    "review-badge-natural-text": "#5E6269",
    "review-badge-dubious-bg": "#FEF3C7",
    "review-badge-dubious-border": "#E6B85C",
    "review-badge-dubious-text": "#854D0E",
    "review-badge-blunder-bg": "#FDECEC",
    "review-badge-blunder-border": "#E08A8A",
    "review-badge-blunder-text": "#8B1E1E",
    # 対局履歴行・件数バッジ・外部 .kif ソースタグ
    "history-row-bg": "#FFFFFF",
    "history-row-hover": "#FBF9F5",
    "history-row-selected-bg": "#E6F2EC",
    "history-row-selected-hover": "#D5E9DF",
    "history-row-border": "#DDD5C7",
    "history-count-badge-bg": "#2E7D5B",
    "history-count-badge-text": "#FFFFFF",
    "history-source-kif-bg": "#EBF3FF",
    "history-source-kif-border": "#B6D0FA",
    "history-source-kif-text": "#1E40AF",
    # 振り返り比較カード・矢印（実戦手＝赤点線 / おすすめ手＝青実線）
    "review-actual-bg": "#FEE2E2",
    "review-actual-border": "#DC2626",
    "review-actual-text": "#991B1B",
    "review-actual-arrow": "#DC2626",
    "review-best-bg": "#DBEAFE",
    "review-best-border": "#2563EB",
    "review-best-text": "#1E40AF",
    "review-best-arrow": "#2563EB",
    # .kif 読込ドロップゾーン
    "dropzone-bg": "#FBF9F5",
    "dropzone-border": "#CFC5B4",
    "dropzone-hover-bg": "#E6F2EC",
    "dropzone-hover-border": "#2E7D5B",
}

_REVIEW_BADGE_TOKEN_MAP: dict[str, tuple[str, str, str]] = {
    "good": ("review-badge-good-bg", "review-badge-good-border", "review-badge-good-text"),
    "natural": (
        "review-badge-natural-bg",
        "review-badge-natural-border",
        "review-badge-natural-text",
    ),
    "dubious": (
        "review-badge-dubious-bg",
        "review-badge-dubious-border",
        "review-badge-dubious-text",
    ),
    "blunder": (
        "review-badge-blunder-bg",
        "review-badge-blunder-border",
        "review-badge-blunder-text",
    ),
}

_OVERLAY_ROLE_TOKEN_MAP: dict[str, tuple[str, str, str]] = {
    "offense": ("overlay-offense", "overlay-offense-soft", "overlay-offense-stroke"),
    "defense": ("overlay-defense", "overlay-defense-soft", "overlay-defense-stroke"),
    "danger": ("overlay-danger", "overlay-danger-soft", "overlay-danger-stroke"),
    "chance": ("overlay-chance", "overlay-chance-soft", "overlay-chance-stroke"),
}


_EXPRESSION_RING_TOKEN_MAP: dict[str, str] = {
    "normal": "expression-normal-ring",
    "smug": "expression-smug-ring",
    "surprised": "expression-surprised-ring",
    "frustrated": "expression-frustrated-ring",
}

_EXPRESSION_BADGE_BG_TOKEN_MAP: dict[str, str] = {
    "smug": "expression-smug-badge-bg",
    "surprised": "expression-surprised-badge-bg",
    "frustrated": "expression-frustrated-badge-bg",
}


def _normalize_expression_key(expression: object) -> str | None:
    raw = getattr(expression, "value", expression)
    if isinstance(raw, str):
        return raw.strip().lower()
    return None


def expression_ring_token(expression: object) -> str:
    """表情種別に対応する丸形アイコンのリング枠色セマンティックトークン名を返す."""
    key = _normalize_expression_key(expression)
    if key is not None:
        return _EXPRESSION_RING_TOKEN_MAP.get(key, _EXPRESSION_RING_TOKEN_MAP["normal"])
    return _EXPRESSION_RING_TOKEN_MAP["normal"]


def expression_badge_bg_token(expression: object) -> str | None:
    """表情種別に対応するバッジ背景トークン名を返す（normal 等は非表示のため None）."""
    key = _normalize_expression_key(expression)
    if key is not None:
        return _EXPRESSION_BADGE_BG_TOKEN_MAP.get(key)
    return None


def overlay_role_tokens(role: str) -> tuple[str, str, str]:
    """盤面オーバーレイの意味ロールに対応する `(main, soft, stroke)` トークン名を返す."""
    return _OVERLAY_ROLE_TOKEN_MAP.get(
        role.strip().lower(),
        _OVERLAY_ROLE_TOKEN_MAP["offense"],
    )


def review_badge_tokens(kind: str) -> tuple[str, str, str]:
    """診断バッジ種別に対応する `(bg, border, text)` セマンティックトークン名を返す."""
    return _REVIEW_BADGE_TOKEN_MAP.get(
        kind.strip().lower(),
        _REVIEW_BADGE_TOKEN_MAP["natural"],
    )


def token_color(token_name: str, alpha: int | None = None) -> QColor:
    """セマンティックトークン名から `QColor` を生成する（任意の透過度指定対応）."""
    color = QColor(THEME_TOKENS[token_name])
    if alpha is not None:
        color.setAlpha(max(0, min(255, alpha)))
    return color


def build_app_stylesheet() -> str:
    """和モダンセマンティックトークンからアプリケーション共通 QSS を生成する."""
    t = THEME_TOKENS
    return f"""
    QMainWindow, QDialog {{
        background-color: {t["surface-window"]};
        color: {t["text-primary"]};
        font-family: "Yu Gothic UI", "Meiryo", "Segoe UI", sans-serif;
        font-size: 13px;
    }}

    QDialog[dialogRole="modal"] {{
        background-color: {t["modal-bg"]};
        border: 1px solid {t["modal-border"]};
    }}

    /* カード・パネル系 */
    QFrame[panelRole="card"] {{
        background-color: {t["surface-panel"]};
        border: 1px solid {t["border-default"]};
        border-radius: 10px;
    }}

    QFrame[panelRole="homeCard"] {{
        background-color: {t["surface-panel"]};
        border: 1px solid {t["border-default"]};
        border-radius: 14px;
    }}

    QFrame[panelRole="homeHero"] {{
        background-color: {t["surface-elevated"]};
        border: 1px solid {t["border-subtle"]};
        border-radius: 14px;
    }}

    QFrame[panelRole="slimHeader"] {{
        background-color: {t["header-bg"]};
        border-bottom: 1px solid {t["header-border"]};
    }}

    QFrame[panelRole="modalCard"] {{
        background-color: {t["modal-bg"]};
        border: 1px solid {t["modal-border"]};
        border-radius: 12px;
    }}

    QFrame[panelRole="overlayCard"] {{
        background-color: {t["surface-elevated"]};
        border: 2px solid {t["board-frame-accent"]};
        border-radius: 14px;
    }}

    QFrame[panelRole="overlayCardRich"] {{
        background-color: {t["surface-elevated"]};
        border: 2px solid {t["board-frame-accent"]};
        border-radius: 14px;
    }}

    QFrame[panelRole="overlayPortrait"] {{
        background: qlineargradient(
            x1: 0, y1: 0, x2: 0, y2: 1,
            stop: 0 {t["cutin-band-bg"]},
            stop: 0.55 {t["cutin-band-washi"]},
            stop: 1 {t["cutin-band-bg"]}
        );
        border-top-left-radius: 12px;
        border-bottom-left-radius: 12px;
        border-right: 1px solid {t["cutin-gold"]};
    }}

    QFrame[panelRole="overlayMeta"] {{
        background-color: {t["surface-subtle"]};
        border: 1px solid {t["border-subtle"]};
        border-radius: 10px;
    }}

    QFrame[panelRole="overlayCommentCard"] {{
        background-color: {t["surface-panel"]};
        border: 1px solid {t["border-default"]};
        border-left: 3px solid {t["cutin-gold"]};
        border-radius: 10px;
    }}

    QScrollArea[scrollRole="overlayCommentScroll"],
    QScrollArea[scrollRole="overlayCommentScroll"] > QWidget > QWidget {{
        background-color: transparent;
        border: none;
    }}

    QFrame[panelRole="chatPanel"] {{
        background-color: {t["surface-elevated"]};
        border: 1px solid {t["border-default"]};
        border-radius: 10px;
    }}

    QFrame[panelRole="chatGuideBar"] {{
        background-color: {t["status-waiting-bg"]};
        border: 1px solid {t["status-waiting-border"]};
        border-radius: 8px;
    }}

    QFrame[panelRole="fontSizeSegment"],
    QFrame[panelRole="avatarSizeSegment"] {{
        background-color: {t["surface-subtle"]};
        border: 1px solid {t["border-default"]};
        border-radius: 8px;
    }}

    QFrame[panelRole="chatDisplayPopover"] {{
        background-color: {t["surface-panel"]};
        border: 1px solid {t["modal-border"]};
        border-radius: 12px;
    }}

    QLabel[labelRole="popoverSectionTitle"] {{
        color: {t["text-primary"]};
        font-size: 12px;
        font-weight: bold;
        background-color: transparent;
    }}

    QLabel[labelRole="popoverValueHint"] {{
        color: {t["text-secondary"]};
        font-size: 11px;
        background-color: transparent;
    }}

    QFrame[panelRole="strengthSegment"] {{
        background-color: {t["surface-subtle"]};
        border: 1px solid {t["border-default"]};
        border-radius: 8px;
    }}

    QLabel[labelRole="strengthPrefix"] {{
        color: {t["text-secondary"]};
        font-size: 11px;
        font-weight: bold;
        background-color: transparent;
        padding-right: 2px;
    }}

    QFrame[panelRole="chatComposer"] {{
        background-color: {t["surface-panel"]};
        border: 1px solid {t["border-default"]};
        border-radius: 16px;
    }}
    QFrame[panelRole="chatComposer"][focused="true"] {{
        border: 1px solid {t["accent-primary"]};
    }}

    QFrame[panelRole="chatComposerDivider"] {{
        background-color: {t["border-subtle"]};
        border: none;
        max-height: 1px;
    }}

    QScrollArea[scrollRole="chatList"], QScrollArea[scrollRole="chatList"] > QWidget > QWidget {{
        background-color: transparent;
        border: none;
    }}

    QScrollArea[scrollRole="homeScroll"],
    QScrollArea[scrollRole="homeScroll"] > QWidget > QWidget {{
        background-color: transparent;
        border: none;
    }}

    QFrame[panelRole="personaDetail"] {{
        background-color: {t["surface-elevated"]};
        border: 1px solid {t["border-default"]};
        border-radius: 10px;
    }}

    QFrame[panelRole="personaPreviewBox"] {{
        background-color: {t["surface-subtle"]};
        border: 1px solid {t["border-default"]};
        border-radius: 8px;
    }}

    QFrame[panelRole="personaProfileStanding"] {{
        background-color: {t["surface-elevated"]};
        border: 1px solid {t["border-default"]};
        border-radius: 12px;
    }}

    QScrollArea[scrollRole="personaProfileScroll"],
    QScrollArea[scrollRole="personaProfileScroll"] > QWidget > QWidget {{
        background-color: transparent;
        border: none;
    }}

    QFrame[panelRole="boardFrame"] {{
        background-color: transparent;
        border: none;
    }}

    QFrame[panelRole="komadai"] {{
        background-color: qlineargradient(
            x1: 0, y1: 0, x2: 0, y2: 1,
            stop: 0 {t["komadai-bg"]},
            stop: 1 {t["komadai-bg-dark"]}
        );
        border: 1px solid {t["komadai-border"]};
        border-radius: 8px;
    }}

    QFrame[panelRole="resultBanner"] {{
        background-color: {t["status-finished"]};
        border: 1px solid {t["border-strong"]};
        border-radius: 8px;
    }}

    /* チャットカード・吹き出し */
    QFrame[chatRole="human"], QFrame[bubbleRole="human"] {{
        background-color: {t["chat-human-bg"]};
        border: 1px solid {t["chat-human-border"]};
        border-radius: 12px;
        border-top-right-radius: 4px;
    }}

    QFrame[chatRole="agent"], QFrame[bubbleRole="agent"] {{
        background-color: {t["chat-agent-bg"]};
        border: 1px solid {t["chat-agent-border"]};
        border-radius: 12px;
        border-top-left-radius: 4px;
    }}

    QLabel[labelRole="bubbleSenderHuman"] {{
        color: {t["status-connected-text"]};
        font-weight: bold;
        background-color: transparent;
    }}

    QLabel[labelRole="bubbleSenderAgent"] {{
        color: {t["text-secondary"]};
        font-weight: bold;
        background-color: transparent;
    }}

    QLabel[labelRole="bubbleTime"] {{
        color: {t["text-secondary"]};
        background-color: transparent;
    }}

    QLabel[labelRole="bubbleBody"] {{
        color: {t["text-primary"]};
        background-color: transparent;
    }}

    QFrame[panelRole="chatSystemLog"] {{
        background-color: transparent;
        border: none;
    }}

    QLabel[labelRole="chatSystemUndo"] {{
        color: {t["chat-system-undo-text"]};
        background-color: transparent;
    }}

    QLabel[labelRole="chatSystemBlunder"] {{
        color: {t["chat-system-blunder-text"]};
        background-color: transparent;
    }}

    QLabel[labelRole="chatSystemProxy"] {{
        color: {t["chat-system-proxy-text"]};
        background-color: transparent;
    }}

    QLabel[badgeRole="moveTag"] {{
        background-color: {t["accent-primary-soft"]};
        color: {t["status-connected-text"]};
        border: 1px solid {t["status-connected-border"]};
        border-radius: 8px;
        padding: 1px 7px;
        font-weight: bold;
    }}

    QLabel[badgeRole="gameOver"] {{
        background-color: {t["status-finished"]};
        color: {t["text-on-accent"]};
        border-radius: 12px;
        padding: 4px 14px;
        font-weight: bold;
        font-size: 12px;
    }}

    /* ラベル系 */
    QLabel[labelRole="heroTitle"] {{
        color: {t["text-primary"]};
        font-weight: bold;
        font-size: 24px;
    }}

    QLabel[labelRole="heroSubtitle"] {{
        color: {t["text-secondary"]};
        font-size: 13px;
    }}

    QLabel[labelRole="bannerText"] {{
        color: {t["text-on-accent"]};
        font-weight: bold;
        font-size: 14px;
    }}

    QLabel[labelRole="coord"] {{
        color: {t["board-coord-text"]};
        font-weight: bold;
        font-size: 12px;
    }}

    QLabel[labelRole="sectionTitle"] {{
        color: {t["text-primary"]};
        font-weight: bold;
        font-size: 14px;
    }}

    QLabel[labelRole="komadaiTitle"] {{
        color: {t["komadai-title"]};
        font-weight: bold;
        font-size: 13px;
        background-color: transparent;
    }}

    QLabel[labelRole="komadaiMuted"] {{
        color: {t["komadai-muted"]};
        font-size: 12px;
        background-color: transparent;
    }}

    QLabel[labelRole="muted"] {{
        color: {t["text-secondary"]};
        font-size: 12px;
        background-color: transparent;
    }}

    QLabel[labelRole="composerHint"] {{
        color: {t["text-muted"]};
        font-size: 11px;
        background-color: transparent;
    }}

    QLabel[labelRole="appIcon"] {{
        background-color: {t["accent-primary-soft"]};
        color: {t["status-connected-text"]};
        border: 1px solid {t["status-connected-border"]};
        border-radius: 8px;
        font-weight: bold;
        font-size: 16px;
        padding: 2px 8px;
    }}

    QLabel[labelRole="cardCaption"] {{
        color: {t["text-secondary"]};
        font-weight: bold;
        font-size: 12px;
        background-color: transparent;
    }}

    QLabel[labelRole="guideStep"] {{
        color: {t["text-primary"]};
        font-size: 12px;
        background-color: transparent;
    }}

    QLabel[labelRole="headerTitle"] {{
        color: {t["text-primary"]};
        font-weight: bold;
        font-size: 14px;
        background-color: transparent;
    }}

    QLabel[labelRole="moveCount"] {{
        color: {t["text-secondary"]};
        font-weight: bold;
        font-size: 12px;
        background-color: transparent;
    }}

    QLabel[labelRole="overlayTitle"] {{
        color: {t["text-primary"]};
        font-weight: bold;
        font-size: 20px;
        background-color: transparent;
    }}

    QLabel[labelRole="overlaySubtitle"] {{
        color: {t["text-secondary"]};
        font-size: 13px;
        background-color: transparent;
    }}

    QLabel[labelRole="overlayPortraitSubtitle"] {{
        color: {t["cutin-gold-bright"]};
        font-size: 11px;
        font-weight: bold;
        background-color: transparent;
    }}

    QLabel[labelRole="overlayPortraitName"] {{
        color: {t["cutin-text"]};
        font-size: 16px;
        font-weight: bold;
        background-color: transparent;
    }}

    QLabel[labelRole="overlayCommentText"] {{
        color: {t["text-primary"]};
        font-size: 13px;
        background-color: transparent;
    }}

    QLabel[labelRole="reviewBubbleBody"] {{
        color: {t["text-primary"]};
        background-color: transparent;
    }}

    QLabel[labelRole="overlayWaitingText"] {{
        color: {t["text-primary"]};
        font-size: 13px;
        font-weight: bold;
        background-color: transparent;
    }}

    QLabel[labelRole="overlayWaitingHint"] {{
        color: {t["text-secondary"]};
        font-size: 11px;
        background-color: transparent;
    }}

    QLabel[labelRole="overlayLoadingDot"] {{
        color: {t["border-default"]};
        font-size: 12px;
        background-color: transparent;
    }}
    QLabel[labelRole="overlayLoadingDot"][active="true"] {{
        color: {t["cutin-gold"]};
    }}

    QPushButton[btnRole="overlayVoice"] {{
        background-color: {t["accent-secondary"]};
        color: {t["text-primary"]};
        border: 1px solid {t["border-default"]};
        border-radius: 12px;
        padding: 3px 10px;
        font-size: 11px;
        font-weight: bold;
    }}
    QPushButton[btnRole="overlayVoice"]:hover {{
        background-color: {t["accent-secondary-hover"]};
    }}
    QPushButton[btnRole="overlayVoice"]:pressed {{
        background-color: {t["accent-secondary-pressed"]};
    }}
    QPushButton[btnRole="overlayVoice"][playing="true"] {{
        background-color: {t["accent-primary-soft"]};
        color: {t["status-connected-text"]};
        border: 1px solid {t["status-connected-border"]};
    }}
    QPushButton[btnRole="overlayVoice"][playing="true"]:hover {{
        background-color: {t["accent-primary-soft-hover"]};
    }}
    QPushButton[btnRole="overlayVoice"][playing="true"]:pressed {{
        background-color: {t["status-connected-border"]};
        color: {t["status-connected-text"]};
        border: 1px solid {t["accent-primary"]};
    }}
    QPushButton[btnRole="overlayVoice"]:disabled {{
        background-color: {t["surface-disabled"]};
        color: {t["text-disabled"]};
        border-color: {t["border-default"]};
    }}

    /* 3 段階接続ステータスカード・ホームバナー（緑／琥珀／赤） */
    QFrame[statusCardRole="connected"] {{
        background-color: {t["status-connected-bg"]};
        border: 1px solid {t["status-connected-border"]};
        border-radius: 10px;
    }}

    QFrame[statusCardRole="waiting"] {{
        background-color: {t["status-waiting-bg"]};
        border: 1px solid {t["status-waiting-border"]};
        border-radius: 10px;
    }}

    QFrame[statusCardRole="error"] {{
        background-color: {t["status-error-bg"]};
        border: 1px solid {t["status-error-border"]};
        border-radius: 10px;
    }}

    QLabel[statusTextRole="connected"] {{
        color: {t["status-connected-text"]};
        font-weight: bold;
        font-size: 13px;
        background-color: transparent;
    }}

    QLabel[statusTextRole="waiting"] {{
        color: {t["status-waiting-text"]};
        font-weight: bold;
        font-size: 13px;
        background-color: transparent;
    }}

    QLabel[statusTextRole="error"] {{
        color: {t["status-error-text"]};
        font-weight: bold;
        font-size: 13px;
        background-color: transparent;
    }}

    QLabel[statusSubtextRole="connected"] {{
        color: {t["status-connected-text"]};
        font-size: 12px;
        background-color: transparent;
    }}

    QLabel[statusSubtextRole="waiting"] {{
        color: {t["status-waiting-text"]};
        font-size: 12px;
        background-color: transparent;
    }}

    QLabel[statusSubtextRole="error"] {{
        color: {t["status-error-text"]};
        font-size: 12px;
        background-color: transparent;
    }}

    /* 対局ステータスバッジ */
    QLabel[statusRole="human_turn"] {{
        background-color: {t["status-human"]};
        color: {t["text-on-accent"]};
        font-weight: bold;
        padding: 4px 12px;
        border-radius: 12px;
    }}

    QLabel[statusRole="agent_wait"] {{
        background-color: {t["status-agent-wait"]};
        color: {t["text-on-accent"]};
        font-weight: bold;
        padding: 4px 12px;
        border-radius: 12px;
    }}

    QLabel[statusRole="finished"] {{
        background-color: {t["status-finished"]};
        color: {t["text-on-accent"]};
        font-weight: bold;
        padding: 4px 12px;
        border-radius: 12px;
    }}

    QLabel[statusRole="blunder_hold"] {{
        background-color: {t["status-blunder-hold"]};
        color: {t["text-on-accent"]};
        font-weight: bold;
        padding: 4px 12px;
        border-radius: 12px;
    }}

    /* AI 接続状態・MCP ステータスバッジ（緑／琥珀／赤） */
    QLabel[badgeRole="connected"], QPushButton[badgeRole="connected"] {{
        background-color: {t["status-connected-bg"]};
        color: {t["status-connected-text"]};
        border: 1px solid {t["status-connected-border"]};
        border-radius: 12px;
        padding: 4px 12px;
        font-weight: bold;
        font-size: 12px;
    }}
    QPushButton[badgeRole="connected"]:hover {{
        background-color: {t["status-connected-bg-hover"]};
    }}
    QPushButton[badgeRole="connected"]:pressed {{
        background-color: {t["accent-primary-soft-hover"]};
    }}
    QPushButton[badgeRole="connected"]:disabled {{
        background-color: {t["surface-disabled"]};
        color: {t["text-disabled"]};
        border-color: {t["border-default"]};
    }}

    QLabel[badgeRole="waiting"], QPushButton[badgeRole="waiting"] {{
        background-color: {t["status-waiting-bg"]};
        color: {t["status-waiting-text"]};
        border: 1px solid {t["status-waiting-border"]};
        border-radius: 12px;
        padding: 4px 12px;
        font-weight: bold;
        font-size: 12px;
    }}
    QPushButton[badgeRole="waiting"]:hover {{
        background-color: {t["status-waiting-bg-hover"]};
    }}
    QPushButton[badgeRole="waiting"]:pressed {{
        background-color: {t["status-waiting-border"]};
    }}
    QPushButton[badgeRole="waiting"]:disabled {{
        background-color: {t["surface-disabled"]};
        color: {t["text-disabled"]};
        border-color: {t["border-default"]};
    }}

    QLabel[badgeRole="error"], QPushButton[badgeRole="error"] {{
        background-color: {t["status-error-bg"]};
        color: {t["status-error-text"]};
        border: 1px solid {t["status-error-border"]};
        border-radius: 12px;
        padding: 4px 12px;
        font-weight: bold;
        font-size: 12px;
    }}
    QPushButton[badgeRole="error"]:hover {{
        background-color: {t["status-error-bg-hover"]};
    }}
    QPushButton[badgeRole="error"]:pressed {{
        background-color: {t["status-error-border"]};
    }}
    QPushButton[badgeRole="error"]:disabled {{
        background-color: {t["surface-disabled"]};
        color: {t["text-disabled"]};
        border-color: {t["border-default"]};
    }}

    QLabel[mcpRole="running"] {{
        color: {t["status-mcp-ok"]};
        font-weight: bold;
    }}

    QLabel[mcpRole="stopped"] {{
        color: {t["status-mcp-stopped"]};
        font-weight: bold;
    }}

    /* 操作ボタン（Default / Hover / Pressed / Selected / Disabled 分離） */
    QPushButton[btnRole="primary"] {{
        background-color: {t["accent-primary"]};
        color: {t["text-on-accent"]};
        border: none;
        border-radius: 6px;
        padding: 7px 16px;
        font-weight: bold;
    }}
    QPushButton[btnRole="primary"]:hover {{
        background-color: {t["accent-primary-hover"]};
    }}
    QPushButton[btnRole="primary"]:pressed {{
        background-color: {t["accent-primary-pressed"]};
    }}
    QPushButton[btnRole="primary"]:disabled {{
        background-color: {t["surface-disabled"]};
        color: {t["text-disabled"]};
    }}

    QPushButton[btnRole="secondary"] {{
        background-color: {t["accent-secondary"]};
        color: {t["text-primary"]};
        border: 1px solid {t["border-default"]};
        border-radius: 6px;
        padding: 6px 14px;
    }}
    QPushButton[btnRole="secondary"]:hover {{
        background-color: {t["accent-secondary-hover"]};
    }}
    QPushButton[btnRole="secondary"]:pressed {{
        background-color: {t["accent-secondary-pressed"]};
    }}
    QPushButton[btnRole="secondary"]:disabled {{
        background-color: {t["surface-disabled"]};
        color: {t["text-disabled"]};
    }}

    QPushButton[btnRole="ghost"] {{
        background-color: transparent;
        color: {t["text-primary"]};
        border: 1px solid transparent;
        border-radius: 6px;
        padding: 5px 10px;
    }}
    QPushButton[btnRole="ghost"]:hover {{
        background-color: {t["surface-subtle"]};
        border-color: {t["border-subtle"]};
    }}
    QPushButton[btnRole="ghost"]:pressed {{
        background-color: {t["accent-secondary-hover"]};
    }}
    QPushButton[btnRole="ghost"]:disabled {{
        color: {t["text-disabled"]};
    }}

    QPushButton[btnRole="danger"] {{
        background-color: {t["accent-danger"]};
        color: {t["text-on-accent"]};
        border: none;
        border-radius: 6px;
        padding: 6px 14px;
        font-weight: bold;
    }}
    QPushButton[btnRole="danger"]:hover {{
        background-color: {t["accent-danger-hover"]};
    }}
    QPushButton[btnRole="danger"]:pressed {{
        background-color: {t["accent-danger-pressed"]};
    }}
    QPushButton[btnRole="danger"]:disabled {{
        background-color: {t["surface-disabled"]};
        color: {t["text-disabled"]};
    }}

    QPushButton[btnRole="guideAction"] {{
        background-color: {t["surface-panel"]};
        color: {t["status-waiting-text"]};
        border: 1px solid {t["status-waiting-border"]};
        border-radius: 6px;
        padding: 3px 10px;
        font-weight: bold;
        font-size: 12px;
    }}
    QPushButton[btnRole="guideAction"]:hover {{
        background-color: {t["status-waiting-bg-hover"]};
    }}
    QPushButton[btnRole="guideAction"]:pressed {{
        background-color: {t["status-waiting-border"]};
    }}
    QPushButton[btnRole="guideAction"]:disabled {{
        background-color: {t["surface-disabled"]};
        color: {t["text-disabled"]};
        border-color: {t["border-default"]};
    }}

    QPushButton[btnRole="displaySettings"] {{
        background-color: {t["surface-subtle"]};
        color: {t["text-primary"]};
        border: 1px solid {t["border-default"]};
        border-radius: 8px;
        padding: 4px 9px;
        font-size: 11px;
        font-weight: bold;
    }}
    QPushButton[btnRole="displaySettings"]:hover {{
        background-color: {t["accent-secondary-hover"]};
        border-color: {t["board-frame-accent"]};
    }}
    QPushButton[btnRole="displaySettings"]:pressed {{
        background-color: {t["accent-secondary-pressed"]};
    }}
    QPushButton[btnRole="displaySettings"][open="true"] {{
        background-color: {t["accent-primary-soft"]};
        color: {t["status-connected-text"]};
        border: 1px solid {t["accent-primary"]};
    }}
    QPushButton[btnRole="displaySettings"][open="true"]:hover {{
        background-color: {t["accent-primary-soft-hover"]};
        color: {t["status-connected-text"]};
        border: 1px solid {t["accent-primary-hover"]};
    }}
    QPushButton[btnRole="displaySettings"][open="true"]:pressed {{
        background-color: {t["status-connected-border"]};
        color: {t["status-connected-text"]};
        border: 1px solid {t["accent-primary-pressed"]};
    }}
    QPushButton[btnRole="displaySettings"]:disabled {{
        background-color: {t["surface-disabled"]};
        color: {t["text-disabled"]};
        border-color: {t["border-default"]};
    }}

    QPushButton[btnRole="fontSizeOption"],
    QPushButton[btnRole="avatarSizeOption"] {{
        background-color: transparent;
        color: {t["text-secondary"]};
        border: none;
        border-radius: 6px;
        padding: 3px 9px;
        font-size: 11px;
        font-weight: bold;
    }}
    QPushButton[btnRole="fontSizeOption"]:hover,
    QPushButton[btnRole="avatarSizeOption"]:hover {{
        background-color: {t["accent-secondary-hover"]};
        color: {t["text-primary"]};
    }}
    QPushButton[btnRole="fontSizeOption"]:pressed,
    QPushButton[btnRole="avatarSizeOption"]:pressed {{
        background-color: {t["accent-secondary-pressed"]};
        color: {t["text-primary"]};
    }}
    QPushButton[btnRole="fontSizeOption"][selected="true"],
    QPushButton[btnRole="avatarSizeOption"][selected="true"] {{
        background-color: {t["accent-primary"]};
        color: {t["text-on-accent"]};
    }}
    QPushButton[btnRole="fontSizeOption"][selected="true"]:hover,
    QPushButton[btnRole="avatarSizeOption"][selected="true"]:hover {{
        background-color: {t["accent-primary-hover"]};
        color: {t["text-on-accent"]};
    }}
    QPushButton[btnRole="fontSizeOption"][selected="true"]:pressed,
    QPushButton[btnRole="avatarSizeOption"][selected="true"]:pressed {{
        background-color: {t["accent-primary-pressed"]};
        color: {t["text-on-accent"]};
    }}
    QPushButton[btnRole="fontSizeOption"]:disabled,
    QPushButton[btnRole="avatarSizeOption"]:disabled {{
        background-color: {t["surface-disabled"]};
        color: {t["text-disabled"]};
    }}

    QPushButton[btnRole="chatSend"] {{
        background-color: {t["accent-primary"]};
        color: {t["text-on-accent"]};
        border: none;
        border-radius: 16px;
        padding: 6px 16px;
        font-weight: bold;
    }}
    QPushButton[btnRole="chatSend"]:hover {{
        background-color: {t["accent-primary-hover"]};
    }}
    QPushButton[btnRole="chatSend"]:pressed {{
        background-color: {t["accent-primary-pressed"]};
    }}
    QPushButton[btnRole="chatSend"]:disabled {{
        background-color: {t["surface-disabled"]};
        color: {t["text-disabled"]};
    }}

    /* ホーム画面・先手／後手選択カードボタン */
    QPushButton[btnRole="turnCard"] {{
        background-color: {t["surface-elevated"]};
        color: {t["text-primary"]};
        border: 1px solid {t["border-default"]};
        border-radius: 10px;
        padding: 12px 16px;
        font-weight: bold;
    }}
    QPushButton[btnRole="turnCard"]:hover {{
        background-color: {t["surface-subtle"]};
        border-color: {t["board-frame-accent"]};
    }}
    QPushButton[btnRole="turnCard"]:pressed {{
        background-color: {t["accent-secondary-pressed"]};
    }}
    QPushButton[btnRole="turnCard"][selected="true"] {{
        background-color: {t["accent-primary-soft"]};
        color: {t["status-connected-text"]};
        border: 2px solid {t["accent-primary"]};
    }}
    QPushButton[btnRole="turnCard"][selected="true"]:hover {{
        background-color: {t["accent-primary-soft-hover"]};
        color: {t["status-connected-text"]};
        border: 2px solid {t["accent-primary-hover"]};
    }}
    QPushButton[btnRole="turnCard"][selected="true"]:pressed {{
        background-color: {t["accent-primary-soft-hover"]};
        color: {t["accent-primary-pressed"]};
    }}
    QPushButton[btnRole="turnCard"]:disabled {{
        background-color: {t["surface-disabled"]};
        color: {t["text-disabled"]};
        border-color: {t["border-default"]};
    }}

    /* 強さレベル選択（梅・竹・松）ホーム画面カード＆対局ヘッダーコンパクトセグメント */
    QPushButton[btnRole="strengthCard"] {{
        background-color: {t["surface-elevated"]};
        color: {t["text-primary"]};
        border: 1px solid {t["border-default"]};
        border-radius: 10px;
        padding: 10px 10px;
        font-weight: bold;
        font-size: 12px;
    }}
    QPushButton[btnRole="strengthCard"]:hover {{
        background-color: {t["surface-subtle"]};
        border-color: {t["board-frame-accent"]};
    }}
    QPushButton[btnRole="strengthCard"]:pressed {{
        background-color: {t["accent-secondary-pressed"]};
    }}
    QPushButton[btnRole="strengthCard"][selected="true"] {{
        background-color: {t["accent-primary-soft"]};
        color: {t["status-connected-text"]};
        border: 2px solid {t["accent-primary"]};
    }}
    QPushButton[btnRole="strengthCard"][selected="true"]:hover {{
        background-color: {t["accent-primary-soft-hover"]};
        color: {t["status-connected-text"]};
        border: 2px solid {t["accent-primary-hover"]};
    }}
    QPushButton[btnRole="strengthCard"][selected="true"]:pressed {{
        background-color: {t["accent-primary-soft-hover"]};
        color: {t["accent-primary-pressed"]};
    }}
    QPushButton[btnRole="strengthCard"]:disabled {{
        background-color: {t["surface-disabled"]};
        color: {t["text-disabled"]};
        border-color: {t["border-default"]};
    }}

    QPushButton[btnRole="strengthSeg"] {{
        background-color: transparent;
        color: {t["text-secondary"]};
        border: none;
        border-radius: 5px;
        padding: 2px 6px;
        font-size: 11px;
        font-weight: bold;
    }}
    QPushButton[btnRole="strengthSeg"]:hover {{
        background-color: {t["accent-secondary-hover"]};
        color: {t["text-primary"]};
    }}
    QPushButton[btnRole="strengthSeg"]:pressed {{
        background-color: {t["accent-secondary-pressed"]};
        color: {t["text-primary"]};
    }}
    QPushButton[btnRole="strengthSeg"][selected="true"] {{
        background-color: {t["accent-primary"]};
        color: {t["text-on-accent"]};
    }}
    QPushButton[btnRole="strengthSeg"][selected="true"]:hover {{
        background-color: {t["accent-primary-hover"]};
        color: {t["text-on-accent"]};
    }}
    QPushButton[btnRole="strengthSeg"][selected="true"]:pressed {{
        background-color: {t["accent-primary-pressed"]};
        color: {t["text-on-accent"]};
    }}
    QPushButton[btnRole="strengthSeg"]:disabled {{
        background-color: {t["surface-disabled"]};
        color: {t["text-disabled"]};
    }}

    /* キャラクター選択カード（Default / Hover / Pressed / Selected / Disabled 分離） */
    QPushButton[btnRole="personaCard"] {{
        background-color: {t["persona-card-bg"]};
        color: {t["text-primary"]};
        border: 1px solid {t["border-default"]};
        border-radius: 10px;
        padding: 8px 6px;
        font-weight: bold;
        font-size: 12px;
    }}
    QPushButton[btnRole="personaCard"]:hover {{
        background-color: {t["persona-card-hover"]};
        border-color: {t["board-frame-accent"]};
    }}
    QPushButton[btnRole="personaCard"]:pressed {{
        background-color: {t["accent-secondary-pressed"]};
    }}
    QPushButton[btnRole="personaCard"][selected="true"] {{
        background-color: {t["persona-card-selected-bg"]};
        color: {t["status-connected-text"]};
        border: 2px solid {t["accent-primary"]};
        padding: 7px 5px;
    }}
    QPushButton[btnRole="personaCard"][selected="true"]:hover {{
        background-color: {t["persona-card-selected-hover"]};
        color: {t["status-connected-text"]};
        border: 2px solid {t["accent-primary-hover"]};
    }}
    QPushButton[btnRole="personaCard"][selected="true"]:pressed {{
        background-color: {t["persona-card-selected-hover"]};
        color: {t["accent-primary-pressed"]};
    }}
    QPushButton[btnRole="personaCard"]:disabled {{
        background-color: {t["surface-disabled"]};
        color: {t["text-disabled"]};
        border-color: {t["border-default"]};
    }}

    QLabel[labelRole="personaName"] {{
        color: {t["text-primary"]};
        font-weight: bold;
        font-size: 15px;
        background-color: transparent;
    }}

    QLabel[labelRole="personaSubtitle"] {{
        color: {t["status-connected-text"]};
        font-weight: bold;
        font-size: 12px;
        background-color: transparent;
    }}

    QLabel[labelRole="personaProfile"] {{
        color: {t["text-primary"]};
        font-size: 12px;
        background-color: transparent;
    }}

    QLabel[labelRole="personaProfileTitle"] {{
        color: {t["text-primary"]};
        font-weight: bold;
        font-size: 20px;
        background-color: transparent;
    }}

    QLabel[labelRole="personaProfileBody"] {{
        color: {t["text-primary"]};
        font-size: 13px;
        background-color: transparent;
    }}

    /* チャット・駒台用クリック可能丸形アバターボタン（Default / Hover / Pressed / Disabled） */
    QPushButton[btnRole="personaAvatar"] {{
        background-color: transparent;
        border: 2px solid {t["persona-avatar-ring"]};
        border-radius: 28px;
        padding: 0px;
    }}
    QPushButton[btnRole="personaAvatar"][avatarSize="small"] {{
        border-radius: 20px;
    }}
    QPushButton[btnRole="personaAvatar"][avatarSize="medium"] {{
        border-radius: 28px;
    }}
    QPushButton[btnRole="personaAvatar"][avatarSize="large"] {{
        border-radius: 38px;
    }}
    QPushButton[btnRole="personaAvatar"][expression="normal"] {{
        border-color: {t["expression-normal-ring"]};
    }}
    QPushButton[btnRole="personaAvatar"][expression="smug"] {{
        border-color: {t["expression-smug-ring"]};
    }}
    QPushButton[btnRole="personaAvatar"][expression="surprised"] {{
        border-color: {t["expression-surprised-ring"]};
    }}
    QPushButton[btnRole="personaAvatar"][expression="frustrated"] {{
        border-color: {t["expression-frustrated-ring"]};
    }}
    QPushButton[btnRole="personaAvatar"]:hover {{
        background-color: {t["accent-primary-soft"]};
        border: 2px solid {t["persona-avatar-ring-hover"]};
    }}
    QPushButton[btnRole="personaAvatar"]:pressed {{
        background-color: {t["accent-primary-soft-hover"]};
        border: 2px solid {t["accent-primary-pressed"]};
    }}
    QPushButton[btnRole="personaAvatar"]:disabled {{
        background-color: {t["surface-disabled"]};
        border-color: {t["border-default"]};
    }}

    QPushButton[btnRole="personaHeaderChip"] {{
        background-color: transparent;
        color: {t["text-primary"]};
        border: 1px solid transparent;
        border-radius: 15px;
        padding: 2px 8px 2px 3px;
        font-weight: bold;
        font-size: 13px;
        text-align: left;
    }}
    QPushButton[btnRole="personaHeaderChip"]:hover {{
        background-color: {t["accent-primary-soft"]};
        border: 1px solid {t["persona-avatar-ring-hover"]};
        color: {t["status-connected-text"]};
    }}
    QPushButton[btnRole="personaHeaderChip"]:pressed {{
        background-color: {t["accent-primary-soft-hover"]};
        border: 1px solid {t["accent-primary-pressed"]};
    }}
    QPushButton[btnRole="personaHeaderChip"]:disabled {{
        color: {t["text-disabled"]};
    }}

    QPushButton[btnRole="komadaiAvatar"] {{
        background-color: transparent;
        border: 1.5px solid {t["komadai-border"]};
        border-radius: 12px;
        padding: 0px;
    }}
    QPushButton[btnRole="komadaiAvatar"][expression="normal"] {{
        border-color: {t["komadai-border"]};
    }}
    QPushButton[btnRole="komadaiAvatar"][expression="smug"] {{
        border-color: {t["expression-smug-ring"]};
    }}
    QPushButton[btnRole="komadaiAvatar"][expression="surprised"] {{
        border-color: {t["expression-surprised-ring"]};
    }}
    QPushButton[btnRole="komadaiAvatar"][expression="frustrated"] {{
        border-color: {t["expression-frustrated-ring"]};
    }}
    QPushButton[btnRole="komadaiAvatar"]:hover {{
        background-color: {t["accent-primary-soft"]};
        border: 2px solid {t["persona-avatar-ring-hover"]};
    }}
    QPushButton[btnRole="komadaiAvatar"]:pressed {{
        background-color: {t["accent-primary-soft-hover"]};
        border: 2px solid {t["accent-primary-pressed"]};
    }}
    QPushButton[btnRole="komadaiAvatar"]:disabled {{
        background-color: {t["surface-disabled"]};
        border-color: {t["border-default"]};
    }}

    QSlider::groove:horizontal {{
        background: {t["border-default"]};
        height: 6px;
        border-radius: 3px;
    }}
    QSlider::sub-page:horizontal {{
        background: {t["accent-primary"]};
        height: 6px;
        border-radius: 3px;
    }}
    QSlider::handle:horizontal {{
        background: {t["surface-panel"]};
        border: 2px solid {t["accent-primary"]};
        width: 16px;
        height: 16px;
        margin: -6px 0;
        border-radius: 9px;
    }}
    QSlider::handle:horizontal:hover {{
        background: {t["accent-primary-soft"]};
        border-color: {t["accent-primary-hover"]};
    }}
    QSlider::groove:horizontal:disabled {{
        background: {t["surface-disabled"]};
    }}
    QSlider::sub-page:horizontal:disabled {{
        background: {t["text-disabled"]};
    }}
    QSlider::handle:horizontal:disabled {{
        background: {t["surface-disabled"]};
        border-color: {t["text-disabled"]};
    }}

    /* 音声・演出設定ダイアログおよびクイックミュート */
    QFrame[panelRole="audioSection"] {{
        background-color: {t["surface-elevated"]};
        border: 1px solid {t["border-default"]};
        border-radius: 10px;
    }}

    QLabel[labelRole="volumeValue"] {{
        color: {t["text-secondary"]};
        font-weight: bold;
        font-size: 12px;
        background-color: transparent;
    }}

    QPushButton[btnRole="audioMute"] {{
        background-color: {t["accent-secondary"]};
        color: {t["text-primary"]};
        border: 1px solid {t["border-default"]};
        border-radius: 6px;
        padding: 4px 10px;
        font-weight: bold;
        font-size: 12px;
    }}
    QPushButton[btnRole="audioMute"]:hover {{
        background-color: {t["accent-secondary-hover"]};
    }}
    QPushButton[btnRole="audioMute"]:pressed {{
        background-color: {t["accent-secondary-pressed"]};
    }}
    QPushButton[btnRole="audioMute"][muted="true"] {{
        background-color: {t["status-error-bg"]};
        color: {t["status-error-text"]};
        border: 1px solid {t["status-error-border"]};
    }}
    QPushButton[btnRole="audioMute"][muted="true"]:hover {{
        background-color: {t["status-error-bg-hover"]};
    }}
    QPushButton[btnRole="audioMute"][muted="true"]:pressed {{
        background-color: {t["status-error-border"]};
    }}
    QPushButton[btnRole="audioMute"]:disabled {{
        background-color: {t["surface-disabled"]};
        color: {t["text-disabled"]};
        border-color: {t["border-default"]};
    }}

    /* QCheckBox は Qt ネイティブのチェックマーク描画を活かし（外部アセット非依存）、
       :checked / :checked:disabled の視認性を維持しつつ文字色・余白を和モダンへ調整 */
    QCheckBox {{
        color: {t["text-primary"]};
        spacing: 6px;
        background-color: transparent;
    }}
    QCheckBox:disabled {{
        color: {t["text-disabled"]};
    }}

    /* 持ち駒ミニ五角形駒ボタン（選択中 × ホバー分離） */
    QPushButton[btnRole="handPiece"] {{
        background-color: {t["hand-btn-bg"]};
        color: {t["text-primary"]};
        border: 1px solid {t["komadai-border"]};
        border-radius: 6px;
        padding: 2px;
        font-weight: bold;
    }}
    QPushButton[btnRole="handPiece"]:hover {{
        background-color: {t["hand-btn-hover"]};
    }}
    QPushButton[btnRole="handPiece"]:pressed {{
        background-color: {t["accent-secondary-pressed"]};
    }}
    QPushButton[btnRole="handPiece"][selected="true"] {{
        background-color: {t["hand-btn-selected"]};
        color: {t["text-on-accent"]};
        border: 2px solid {t["accent-primary-pressed"]};
    }}
    QPushButton[btnRole="handPiece"][selected="true"]:hover {{
        background-color: {t["hand-btn-selected-hover"]};
        color: {t["text-on-accent"]};
    }}
    QPushButton[btnRole="handPiece"][selected="true"]:pressed {{
        background-color: {t["accent-primary-pressed"]};
        color: {t["text-on-accent"]};
    }}
    QPushButton[btnRole="handPiece"]:disabled {{
        background-color: {t["surface-disabled"]};
        color: {t["text-disabled"]};
        border-color: {t["border-default"]};
    }}

    /* 入力フィールド */
    QLineEdit, QPlainTextEdit, QTextBrowser {{
        background-color: {t["surface-panel"]};
        color: {t["text-primary"]};
        border: 1px solid {t["border-default"]};
        border-radius: 6px;
        padding: 6px 10px;
    }}
    QLineEdit:focus, QPlainTextEdit:focus {{
        border-color: {t["accent-primary"]};
    }}
    QPlainTextEdit[inputRole="chatInput"] {{
        background-color: transparent;
        color: {t["text-primary"]};
        border: none;
        border-radius: 0px;
        padding: 2px 4px;
    }}
    QPlainTextEdit[inputRole="chatInput"]:focus {{
        border: none;
    }}

    /* コーチングモード：HOME 対等2択モード選択カード（5状態分離＋選択中ホバー分離） */
    QPushButton[btnRole="modeCard"] {{
        background-color: {t["surface-elevated"]};
        color: {t["text-primary"]};
        border: 1px solid {t["border-default"]};
        border-radius: 10px;
        padding: 12px 16px;
        font-weight: bold;
        font-size: 13px;
    }}
    QPushButton[btnRole="modeCard"]:hover {{
        background-color: {t["surface-subtle"]};
        border-color: {t["board-frame-accent"]};
    }}
    QPushButton[btnRole="modeCard"]:pressed {{
        background-color: {t["accent-secondary-pressed"]};
    }}
    QPushButton[btnRole="modeCard"][selected="true"] {{
        background-color: {t["accent-primary-soft"]};
        color: {t["status-connected-text"]};
        border: 2px solid {t["accent-primary"]};
        padding: 11px 15px;
    }}
    QPushButton[btnRole="modeCard"][selected="true"]:hover {{
        background-color: {t["accent-primary-soft-hover"]};
        color: {t["status-connected-text"]};
        border: 2px solid {t["accent-primary-hover"]};
    }}
    QPushButton[btnRole="modeCard"][selected="true"]:pressed {{
        background-color: {t["accent-primary-soft-hover"]};
        color: {t["accent-primary-pressed"]};
    }}
    QPushButton[btnRole="modeCard"]:disabled {{
        background-color: {t["surface-disabled"]};
        color: {t["text-disabled"]};
        border-color: {t["border-default"]};
    }}

    /* コーチングモード：サポート頻度カード＆コンパクトセグメント（5状態＋選択中ホバー分離） */
    QPushButton[btnRole="freqCard"] {{
        background-color: {t["surface-elevated"]};
        color: {t["text-primary"]};
        border: 1px solid {t["border-default"]};
        border-radius: 10px;
        padding: 9px 10px;
        font-weight: bold;
        font-size: 12px;
    }}
    QPushButton[btnRole="freqCard"]:hover {{
        background-color: {t["surface-subtle"]};
        border-color: {t["board-frame-accent"]};
    }}
    QPushButton[btnRole="freqCard"]:pressed {{
        background-color: {t["accent-secondary-pressed"]};
    }}
    QPushButton[btnRole="freqCard"][selected="true"] {{
        background-color: {t["accent-primary-soft"]};
        color: {t["status-connected-text"]};
        border: 2px solid {t["accent-primary"]};
        padding: 8px 9px;
    }}
    QPushButton[btnRole="freqCard"][selected="true"]:hover {{
        background-color: {t["accent-primary-soft-hover"]};
        color: {t["status-connected-text"]};
        border: 2px solid {t["accent-primary-hover"]};
    }}
    QPushButton[btnRole="freqCard"][selected="true"]:pressed {{
        background-color: {t["accent-primary-soft-hover"]};
        color: {t["accent-primary-pressed"]};
    }}
    QPushButton[btnRole="freqCard"]:disabled {{
        background-color: {t["surface-disabled"]};
        color: {t["text-disabled"]};
        border-color: {t["border-default"]};
    }}

    QFrame[panelRole="freqSegment"] {{
        background-color: {t["surface-subtle"]};
        border: 1px solid {t["border-default"]};
        border-radius: 8px;
    }}

    QPushButton[btnRole="freqSeg"] {{
        background-color: transparent;
        color: {t["text-secondary"]};
        border: none;
        border-radius: 5px;
        padding: 3px 7px;
        font-size: 11px;
        font-weight: bold;
    }}
    QPushButton[btnRole="freqSeg"]:hover {{
        background-color: {t["accent-secondary-hover"]};
        color: {t["text-primary"]};
    }}
    QPushButton[btnRole="freqSeg"]:pressed {{
        background-color: {t["accent-secondary-pressed"]};
        color: {t["text-primary"]};
    }}
    QPushButton[btnRole="freqSeg"][selected="true"] {{
        background-color: {t["accent-primary"]};
        color: {t["text-on-accent"]};
    }}
    QPushButton[btnRole="freqSeg"][selected="true"]:hover {{
        background-color: {t["accent-primary-hover"]};
        color: {t["text-on-accent"]};
    }}
    QPushButton[btnRole="freqSeg"][selected="true"]:pressed {{
        background-color: {t["accent-primary-pressed"]};
        color: {t["text-on-accent"]};
    }}
    QPushButton[btnRole="freqSeg"]:disabled {{
        background-color: {t["surface-disabled"]};
        color: {t["text-disabled"]};
    }}

    /* コーチングモード：相手 BOT 情報バー・ちょっと待った／チャンスバナー */
    QFrame[panelRole="botStatusBar"] {{
        background-color: {t["coaching-bar-bg"]};
        border: 1px solid {t["coaching-bar-border"]};
        border-radius: 8px;
    }}

    QLabel[labelRole="botStatusTitle"] {{
        color: {t["text-primary"]};
        font-weight: bold;
        font-size: 12px;
        background-color: transparent;
    }}

    QLabel[labelRole="botThinkingBadge"] {{
        background-color: {t["status-waiting-bg"]};
        color: {t["status-waiting-text"]};
        border: 1px solid {t["status-waiting-border"]};
        border-radius: 10px;
        padding: 2px 9px;
        font-size: 11px;
        font-weight: bold;
    }}

    QFrame[panelRole="blunderBanner"] {{
        background-color: {t["banner-blunder-bg"]};
        border: 1px solid {t["banner-blunder-border"]};
        border-radius: 10px;
    }}

    QLabel[labelRole="blunderTitle"] {{
        color: {t["banner-blunder-text"]};
        font-weight: bold;
        font-size: 13px;
        background-color: transparent;
    }}

    QLabel[labelRole="blunderDetail"] {{
        color: {t["banner-blunder-text"]};
        font-size: 12px;
        background-color: transparent;
    }}

    QFrame[panelRole="chanceBanner"] {{
        background-color: {t["banner-chance-bg"]};
        border: 1px solid {t["banner-chance-border"]};
        border-radius: 10px;
    }}

    QLabel[labelRole="chanceTitle"] {{
        color: {t["banner-chance-text"]};
        font-weight: bold;
        font-size: 13px;
        background-color: transparent;
    }}

    QLabel[labelRole="chanceDetail"] {{
        color: {t["banner-chance-text"]};
        font-size: 12px;
        background-color: transparent;
    }}

    /* コーチングモード：盤面下アクションバー・ヒント要約・クイック質問チップ */
    QFrame[panelRole="coachingActionBar"] {{
        background-color: {t["coaching-bar-bg"]};
        border: 1px solid {t["coaching-bar-border"]};
        border-radius: 10px;
    }}

    QPushButton[btnRole="coachingAction"] {{
        background-color: {t["accent-secondary"]};
        color: {t["text-primary"]};
        border: 1px solid {t["border-default"]};
        border-radius: 6px;
        padding: 5px 10px;
        font-size: 12px;
        font-weight: bold;
    }}
    QPushButton[btnRole="coachingAction"]:hover {{
        background-color: {t["accent-secondary-hover"]};
        border-color: {t["board-frame-accent"]};
    }}
    QPushButton[btnRole="coachingAction"]:pressed {{
        background-color: {t["accent-secondary-pressed"]};
    }}
    QPushButton[btnRole="coachingAction"][selected="true"] {{
        background-color: {t["accent-primary-soft"]};
        color: {t["status-connected-text"]};
        border: 1px solid {t["accent-primary"]};
    }}
    QPushButton[btnRole="coachingAction"][selected="true"]:hover {{
        background-color: {t["accent-primary-soft-hover"]};
        color: {t["status-connected-text"]};
        border: 1px solid {t["accent-primary-hover"]};
    }}
    QPushButton[btnRole="coachingAction"][selected="true"]:pressed {{
        background-color: {t["accent-primary-soft-hover"]};
        color: {t["accent-primary-pressed"]};
    }}
    QPushButton[btnRole="coachingAction"]:disabled {{
        background-color: {t["surface-disabled"]};
        color: {t["text-disabled"]};
        border-color: {t["border-default"]};
    }}

    QFrame[panelRole="coachingHintSummary"] {{
        background-color: {t["coaching-hint-bg"]};
        border: 1px solid {t["coaching-hint-border"]};
        border-radius: 8px;
    }}

    QLabel[labelRole="coachingHintText"] {{
        color: {t["coaching-hint-text"]};
        font-size: 12px;
        font-weight: bold;
        background-color: transparent;
    }}

    QPushButton[btnRole="quickChip"] {{
        background-color: {t["coaching-chip-bg"]};
        color: {t["text-primary"]};
        border: 1px solid {t["coaching-chip-border"]};
        border-radius: 13px;
        padding: 4px 10px;
        font-size: 11px;
        font-weight: bold;
    }}
    QPushButton[btnRole="quickChip"]:hover {{
        background-color: {t["coaching-chip-hover"]};
        border-color: {t["board-frame-accent"]};
    }}
    QPushButton[btnRole="quickChip"]:pressed {{
        background-color: {t["coaching-chip-pressed"]};
    }}
    QPushButton[btnRole="quickChip"]:disabled {{
        background-color: {t["surface-disabled"]};
        color: {t["text-disabled"]};
        border-color: {t["border-default"]};
    }}

    QLabel[labelRole="coachRoleCaption"] {{
        color: {t["coaching-freq-chip-text"]};
        font-size: 11px;
        font-weight: bold;
        background-color: transparent;
    }}

    QLabel[badgeRole="coachFreqChip"] {{
        background-color: {t["coaching-freq-chip-bg"]};
        color: {t["coaching-freq-chip-text"]};
        border: 1px solid {t["coaching-freq-chip-border"]};
        border-radius: 10px;
        padding: 2px 8px;
        font-size: 11px;
        font-weight: bold;
    }}

    /* コーチングモード：終局 3 局面振り返りオーバーレイ＆プレビュー復帰バー */
    QLabel[labelRole="overlayTagSubtitle"] {{
        color: {t["status-connected-text"]};
        font-size: 12px;
        font-weight: bold;
        background-color: transparent;
    }}

    QFrame[panelRole="overlayStatsCard"] {{
        background-color: {t["surface-subtle"]};
        border: 1px solid {t["border-subtle"]};
        border-radius: 8px;
    }}

    QLabel[labelRole="overlayStatCaption"] {{
        color: {t["text-secondary"]};
        font-size: 11px;
        font-weight: bold;
        background-color: transparent;
    }}

    QLabel[labelRole="overlayStatValue"] {{
        color: {t["text-primary"]};
        font-size: 15px;
        font-weight: bold;
        background-color: transparent;
    }}

    QLabel[labelRole="overlaySectionHeading"] {{
        color: {t["text-primary"]};
        font-size: 12px;
        font-weight: bold;
        background-color: transparent;
    }}

    QPushButton[btnRole="reviewHighlightCard"] {{
        background-color: {t["surface-panel"]};
        color: {t["text-primary"]};
        border: 1px solid {t["border-default"]};
        border-left: 3px solid {t["accent-primary"]};
        border-radius: 8px;
        padding: 6px 10px;
        font-size: 12px;
        text-align: left;
    }}
    QPushButton[btnRole="reviewHighlightCard"]:hover {{
        background-color: {t["accent-primary-soft"]};
        color: {t["text-primary"]};
        border-color: {t["accent-primary"]};
    }}
    QPushButton[btnRole="reviewHighlightCard"]:pressed {{
        background-color: {t["accent-primary-soft-hover"]};
        color: {t["text-primary"]};
        border-color: {t["accent-primary-pressed"]};
    }}
    QPushButton[btnRole="reviewHighlightCard"]:disabled {{
        background-color: {t["surface-disabled"]};
        color: {t["text-disabled"]};
        border-color: {t["border-default"]};
    }}

    QFrame[panelRole="previewReturnBar"] {{
        background-color: {t["accent-primary-soft"]};
        border: 1px solid {t["status-connected-border"]};
        border-radius: 8px;
    }}

    QLabel[labelRole="previewReturnTitle"] {{
        color: {t["status-connected-text"]};
        font-size: 12px;
        font-weight: bold;
        background-color: transparent;
    }}

    QLabel[labelRole="previewReturnDetail"] {{
        color: {t["text-primary"]};
        font-size: 12px;
        background-color: transparent;
    }}

    /* ホーム画面 3 ステップ・ウィザード（案B）用スタイル */
    QFrame[panelRole="wizardStepper"] {{
        background-color: {t["surface-elevated"]};
        border: 1px solid {t["border-subtle"]};
        border-radius: 12px;
    }}

    QPushButton[btnRole="wizardStep"] {{
        background-color: {t["surface-subtle"]};
        color: {t["text-muted"]};
        border: 1px solid {t["border-subtle"]};
        border-radius: 16px;
        padding: 6px 14px;
        font-size: 12px;
        font-weight: bold;
    }}
    QPushButton[btnRole="wizardStep"][stepState="pending"] {{
        background-color: {t["surface-subtle"]};
        color: {t["text-muted"]};
        border: 1px solid {t["border-subtle"]};
    }}
    QPushButton[btnRole="wizardStep"][stepState="pending"]:hover {{
        background-color: {t["accent-secondary-hover"]};
        color: {t["text-primary"]};
        border-color: {t["border-default"]};
    }}
    QPushButton[btnRole="wizardStep"][stepState="pending"]:pressed {{
        background-color: {t["accent-secondary-pressed"]};
        color: {t["text-primary"]};
    }}
    QPushButton[btnRole="wizardStep"][stepState="pending"]:disabled {{
        background-color: {t["surface-disabled"]};
        color: {t["text-disabled"]};
        border-color: {t["border-default"]};
    }}
    QPushButton[btnRole="wizardStep"][stepState="active"] {{
        background-color: {t["accent-primary"]};
        color: {t["text-on-accent"]};
        border: 1px solid {t["accent-primary-pressed"]};
    }}
    QPushButton[btnRole="wizardStep"][stepState="active"]:hover {{
        background-color: {t["accent-primary-hover"]};
        color: {t["text-on-accent"]};
        border-color: {t["accent-primary-pressed"]};
    }}
    QPushButton[btnRole="wizardStep"][stepState="active"]:pressed {{
        background-color: {t["accent-primary-pressed"]};
        color: {t["text-on-accent"]};
    }}
    QPushButton[btnRole="wizardStep"][stepState="active"]:disabled {{
        background-color: {t["surface-disabled"]};
        color: {t["text-disabled"]};
        border-color: {t["border-default"]};
    }}
    QPushButton[btnRole="wizardStep"][stepState="done"] {{
        background-color: {t["accent-primary-soft"]};
        color: {t["status-connected-text"]};
        border: 1px solid {t["status-connected-border"]};
    }}
    QPushButton[btnRole="wizardStep"][stepState="done"]:hover {{
        background-color: {t["accent-primary-soft-hover"]};
        color: {t["status-connected-text"]};
        border-color: {t["accent-primary"]};
    }}
    QPushButton[btnRole="wizardStep"][stepState="done"]:pressed {{
        background-color: {t["status-connected-border"]};
        color: {t["accent-primary-pressed"]};
    }}
    QPushButton[btnRole="wizardStep"][stepState="done"]:disabled {{
        background-color: {t["surface-disabled"]};
        color: {t["text-disabled"]};
        border-color: {t["border-default"]};
    }}
    QPushButton[btnRole="wizardStep"]:disabled {{
        background-color: {t["surface-disabled"]};
        color: {t["text-disabled"]};
        border-color: {t["border-default"]};
    }}

    QLabel[labelRole="wizardStepConnector"] {{
        color: {t["border-default"]};
        font-size: 13px;
        font-weight: bold;
        background-color: transparent;
    }}
    QLabel[labelRole="wizardStepConnector"][done="true"] {{
        color: {t["accent-primary"]};
    }}

    QPushButton[btnRole="modeCardLarge"] {{
        background-color: {t["surface-elevated"]};
        color: {t["text-primary"]};
        border: 1px solid {t["border-default"]};
        border-radius: 14px;
        padding: 18px 20px;
        font-weight: bold;
        font-size: 15px;
    }}
    QPushButton[btnRole="modeCardLarge"]:hover {{
        background-color: {t["surface-subtle"]};
        border-color: {t["board-frame-accent"]};
    }}
    QPushButton[btnRole="modeCardLarge"]:pressed {{
        background-color: {t["accent-secondary-pressed"]};
    }}
    QPushButton[btnRole="modeCardLarge"][selected="true"] {{
        background-color: {t["accent-primary-soft"]};
        color: {t["status-connected-text"]};
        border: 2px solid {t["accent-primary"]};
        padding: 17px 19px;
    }}
    QPushButton[btnRole="modeCardLarge"][selected="true"]:hover {{
        background-color: {t["accent-primary-soft-hover"]};
        color: {t["status-connected-text"]};
        border: 2px solid {t["accent-primary-hover"]};
    }}
    QPushButton[btnRole="modeCardLarge"][selected="true"]:pressed {{
        background-color: {t["accent-primary-soft-hover"]};
        color: {t["accent-primary-pressed"]};
    }}
    QPushButton[btnRole="modeCardLarge"]:disabled {{
        background-color: {t["surface-disabled"]};
        color: {t["text-disabled"]};
        border-color: {t["border-default"]};
    }}

    QLabel[labelRole="modeCardTitle"] {{
        color: {t["text-primary"]};
        font-size: 16px;
        font-weight: bold;
        background-color: transparent;
    }}
    QLabel[labelRole="modeCardTitle"][selected="true"] {{
        color: {t["status-connected-text"]};
    }}

    QLabel[labelRole="modeCardSubtitle"] {{
        color: {t["text-secondary"]};
        font-size: 12px;
        background-color: transparent;
    }}
    QLabel[labelRole="modeCardSubtitle"][selected="true"] {{
        color: {t["status-connected-text"]};
    }}

    /* 案B Step 2: キャラクターギャラリーカード（5状態＋選択中ホバー分離） */
    QPushButton[btnRole="personaGalleryCard"] {{
        background-color: {t["persona-card-bg"]};
        color: {t["text-primary"]};
        border: 1px solid {t["border-default"]};
        border-radius: 12px;
        padding: 4px 4px;
    }}
    QPushButton[btnRole="personaGalleryCard"]:hover {{
        background-color: {t["persona-card-hover"]};
        border-color: {t["board-frame-accent"]};
    }}
    QPushButton[btnRole="personaGalleryCard"]:pressed {{
        background-color: {t["accent-secondary-pressed"]};
    }}
    QPushButton[btnRole="personaGalleryCard"][selected="true"] {{
        background-color: {t["persona-card-selected-bg"]};
        color: {t["status-connected-text"]};
        border: 2px solid {t["accent-primary"]};
        padding: 3px 3px;
    }}
    QPushButton[btnRole="personaGalleryCard"][selected="true"]:hover {{
        background-color: {t["persona-card-selected-hover"]};
        color: {t["status-connected-text"]};
        border: 2px solid {t["accent-primary-hover"]};
    }}
    QPushButton[btnRole="personaGalleryCard"][selected="true"]:pressed {{
        background-color: {t["persona-card-selected-hover"]};
        color: {t["accent-primary-pressed"]};
    }}
    QPushButton[btnRole="personaGalleryCard"]:disabled {{
        background-color: {t["surface-disabled"]};
        color: {t["text-disabled"]};
        border-color: {t["border-default"]};
    }}

    QLabel[labelRole="personaGalleryName"] {{
        color: {t["text-primary"]};
        font-size: 13px;
        font-weight: bold;
        background-color: transparent;
    }}
    QLabel[labelRole="personaGalleryName"][selected="true"] {{
        color: {t["status-connected-text"]};
    }}

    /* 主役立ち絵パネル（左カラム） */
    QFrame[panelRole="personaHeroPanel"] {{
        background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
            stop:0 {t["surface-elevated"]}, stop:1 {t["surface-subtle"]});
        border: 1px solid {t["border-subtle"]};
        border-radius: 14px;
    }}
    QLabel[labelRole="personaHeroStanding"] {{
        background-color: {t["surface-elevated"]};
        border: 2px solid {t["cutin-gold"]};
        border-radius: 12px;
    }}
    QLabel[labelRole="personaHeroName"] {{
        color: {t["text-primary"]};
        font-size: 17px;
        font-weight: bold;
        background-color: transparent;
    }}
    QLabel[labelRole="personaHeroSubtitle"] {{
        color: {t["status-connected-text"]};
        font-size: 12px;
        font-weight: bold;
        background-color: transparent;
    }}

    QLabel[labelRole="personaGalleryTagline"] {{
        color: {t["text-secondary"]};
        font-size: 10px;
        background-color: transparent;
    }}
    QLabel[labelRole="personaGalleryTagline"][selected="true"] {{
        color: {t["status-connected-text"]};
    }}

    /* 最終サマリー帯・前回設定即開始チップ・進行中復帰ストリップ・オフライン安心案内 */
    QFrame[panelRole="wizardSummaryBar"] {{
        background-color: {t["accent-primary-soft"]};
        border: 1px solid {t["status-connected-border"]};
        border-radius: 10px;
    }}

    QLabel[labelRole="wizardSummaryTitle"] {{
        color: {t["status-connected-text"]};
        font-size: 12px;
        font-weight: bold;
        background-color: transparent;
    }}

    QLabel[labelRole="wizardSummaryDetail"] {{
        color: {t["text-primary"]};
        font-size: 13px;
        font-weight: bold;
        background-color: transparent;
    }}

    QFrame[panelRole="quickStartChip"] {{
        background-color: {t["surface-elevated"]};
        border: 1px solid {t["border-default"]};
        border-radius: 10px;
    }}

    QPushButton[btnRole="quickStartChip"] {{
        background-color: {t["accent-primary-soft"]};
        color: {t["status-connected-text"]};
        border: 1px solid {t["status-connected-border"]};
        border-radius: 14px;
        padding: 5px 14px;
        font-size: 12px;
        font-weight: bold;
    }}
    QPushButton[btnRole="quickStartChip"]:hover {{
        background-color: {t["accent-primary-soft-hover"]};
        color: {t["status-connected-text"]};
        border-color: {t["accent-primary"]};
    }}
    QPushButton[btnRole="quickStartChip"]:pressed {{
        background-color: {t["status-connected-border"]};
        color: {t["accent-primary-pressed"]};
    }}
    QPushButton[btnRole="quickStartChip"]:disabled {{
        background-color: {t["surface-disabled"]};
        color: {t["text-disabled"]};
        border-color: {t["border-default"]};
    }}

    QLabel[labelRole="quickStartCaption"] {{
        color: {t["text-secondary"]};
        font-size: 11px;
        font-weight: bold;
        background-color: transparent;
    }}

    QLabel[labelRole="quickStartSummary"] {{
        color: {t["text-primary"]};
        font-size: 12px;
        background-color: transparent;
    }}

    QFrame[panelRole="activeGameStrip"] {{
        background-color: {t["status-waiting-bg"]};
        border: 1px solid {t["status-waiting-border"]};
        border-radius: 10px;
    }}

    QLabel[labelRole="activeGameStripText"] {{
        color: {t["status-waiting-text"]};
        font-size: 12px;
        font-weight: bold;
        background-color: transparent;
    }}

    QFrame[panelRole="offlineNotice"] {{
        background-color: {t["coaching-hint-bg"]};
        border: 1px solid {t["coaching-hint-border"]};
        border-radius: 8px;
    }}

    QLabel[labelRole="offlineNoticeText"] {{
        color: {t["coaching-hint-text"]};
        font-size: 12px;
        background-color: transparent;
    }}

    QFrame[panelRole="customPersonaSection"] {{
        background-color: {t["surface-elevated"]};
        border: 1px solid {t["border-default"]};
        border-radius: 10px;
    }}

    QLabel[labelRole="customPersonaHint"] {{
        color: {t["text-muted"]};
        font-size: 11px;
        background-color: transparent;
    }}

    /* 対局履歴ヘッダーボタン・件数バッジ・リンク・履歴行・直前サマリー */
    QPushButton[btnRole="historyHeader"] {{
        background-color: {t["accent-secondary"]};
        color: {t["text-primary"]};
        border: 1px solid {t["border-default"]};
        border-radius: 6px;
        padding: 4px 10px;
        font-size: 12px;
        font-weight: bold;
    }}
    QPushButton[btnRole="historyHeader"]:hover {{
        background-color: {t["accent-secondary-hover"]};
        border-color: {t["board-frame-accent"]};
    }}
    QPushButton[btnRole="historyHeader"]:pressed {{
        background-color: {t["accent-secondary-pressed"]};
    }}
    QPushButton[btnRole="historyHeader"]:disabled {{
        background-color: {t["surface-disabled"]};
        color: {t["text-disabled"]};
        border-color: {t["border-default"]};
    }}

    QLabel[badgeRole="historyCount"] {{
        background-color: {t["history-count-badge-bg"]};
        color: {t["history-count-badge-text"]};
        border-radius: 9px;
        padding: 1px 6px;
        font-size: 11px;
        font-weight: bold;
    }}
    QLabel[badgeRole="historyCount"][empty="true"] {{
        background-color: {t["surface-subtle"]};
        color: {t["text-muted"]};
        border: 1px solid {t["border-default"]};
    }}

    QPushButton[btnRole="textLink"] {{
        background-color: transparent;
        color: {t["status-connected-text"]};
        border: 1px solid transparent;
        border-radius: 6px;
        padding: 2px 6px;
        font-size: 12px;
        font-weight: bold;
    }}
    QPushButton[btnRole="textLink"]:hover {{
        background-color: {t["accent-primary-soft"]};
        color: {t["status-connected-text"]};
    }}
    QPushButton[btnRole="textLink"]:pressed {{
        background-color: {t["accent-primary-soft-hover"]};
        color: {t["accent-primary-pressed"]};
    }}
    QPushButton[btnRole="textLink"]:disabled {{
        color: {t["text-disabled"]};
    }}

    QFrame[panelRole="quickStartDivider"] {{
        background-color: {t["border-subtle"]};
        border: none;
        max-height: 1px;
    }}

    QLabel[labelRole="latestMatchSummary"] {{
        color: {t["text-secondary"]};
        font-size: 12px;
        background-color: transparent;
    }}

    QLabel[badgeRole="sourceKif"] {{
        background-color: {t["history-source-kif-bg"]};
        color: {t["history-source-kif-text"]};
        border: 1px solid {t["history-source-kif-border"]};
        border-radius: 8px;
        padding: 1px 7px;
        font-size: 11px;
        font-weight: bold;
    }}

    QFrame[panelRole="historyRow"] {{
        background-color: {t["history-row-bg"]};
        border: 1px solid {t["history-row-border"]};
        border-radius: 10px;
    }}
    QFrame[panelRole="historyRow"]:hover {{
        background-color: {t["history-row-hover"]};
        border-color: {t["board-frame-accent"]};
    }}
    QFrame[panelRole="historyRow"][selected="true"] {{
        background-color: {t["history-row-selected-bg"]};
        border: 2px solid {t["accent-primary"]};
    }}
    QFrame[panelRole="historyRow"][selected="true"]:hover {{
        background-color: {t["history-row-selected-hover"]};
        border-color: {t["accent-primary-hover"]};
    }}

    /* 振り返り診断バッジ（好手／自然／やや疑問／見直し推奨） */
    QLabel[reviewBadge="good"] {{
        background-color: {t["review-badge-good-bg"]};
        color: {t["review-badge-good-text"]};
        border: 1px solid {t["review-badge-good-border"]};
        border-radius: 9px;
        padding: 2px 8px;
        font-size: 11px;
        font-weight: bold;
    }}
    QLabel[reviewBadge="natural"] {{
        background-color: {t["review-badge-natural-bg"]};
        color: {t["review-badge-natural-text"]};
        border: 1px solid {t["review-badge-natural-border"]};
        border-radius: 9px;
        padding: 2px 8px;
        font-size: 11px;
        font-weight: bold;
    }}
    QLabel[reviewBadge="dubious"] {{
        background-color: {t["review-badge-dubious-bg"]};
        color: {t["review-badge-dubious-text"]};
        border: 1px solid {t["review-badge-dubious-border"]};
        border-radius: 9px;
        padding: 2px 8px;
        font-size: 11px;
        font-weight: bold;
    }}
    QLabel[reviewBadge="blunder"] {{
        background-color: {t["review-badge-blunder-bg"]};
        color: {t["review-badge-blunder-text"]};
        border: 1px solid {t["review-badge-blunder-border"]};
        border-radius: 9px;
        padding: 2px 8px;
        font-size: 11px;
        font-weight: bold;
    }}

    /* 実戦手（赤点線）／おすすめ手（青実線）比較カード */
    QFrame[panelRole="reviewCompareActual"] {{
        background-color: {t["review-actual-bg"]};
        border: 2px dashed {t["review-actual-border"]};
        border-radius: 10px;
    }}
    QLabel[labelRole="reviewCompareActualTitle"] {{
        color: {t["review-actual-text"]};
        font-size: 12px;
        font-weight: bold;
        background-color: transparent;
    }}

    QFrame[panelRole="reviewCompareBest"] {{
        background-color: {t["review-best-bg"]};
        border: 2px solid {t["review-best-border"]};
        border-radius: 10px;
    }}
    QLabel[labelRole="reviewCompareBestTitle"] {{
        color: {t["review-best-text"]};
        font-size: 12px;
        font-weight: bold;
        background-color: transparent;
    }}

    /* .kif 読込／書出モーダル */
    QFrame[panelRole="kifDropZone"] {{
        background-color: {t["dropzone-bg"]};
        border: 2px dashed {t["dropzone-border"]};
        border-radius: 12px;
    }}
    QFrame[panelRole="kifDropZone"][dragActive="true"] {{
        background-color: {t["dropzone-hover-bg"]};
        border: 2px dashed {t["dropzone-hover-border"]};
    }}

    QFrame[panelRole="kifPreviewCard"] {{
        background-color: {t["surface-panel"]};
        border: 1px solid {t["border-default"]};
        border-radius: 10px;
    }}

    QFrame[panelRole="kifErrorCard"] {{
        background-color: {t["status-error-bg"]};
        border: 1px solid {t["status-error-border"]};
        border-radius: 10px;
    }}

    QLabel[labelRole="kifErrorText"] {{
        color: {t["status-error-text"]};
        font-size: 12px;
        background-color: transparent;
    }}

    QLabel[badgeRole="kifEncoding"] {{
        background-color: {t["accent-primary-soft"]};
        color: {t["status-connected-text"]};
        border: 1px solid {t["status-connected-border"]};
        border-radius: 8px;
        padding: 2px 8px;
        font-size: 11px;
        font-weight: bold;
    }}

    QLabel[labelRole="kifSuccessText"] {{
        color: {t["status-connected-text"]};
        font-size: 12px;
        font-weight: bold;
        background-color: transparent;
    }}

    QRadioButton {{
        color: {t["text-primary"]};
        spacing: 6px;
        background-color: transparent;
    }}
    QRadioButton:disabled {{
        color: {t["text-disabled"]};
    }}

    /* 対局履歴一覧画面・振り返り画面・まとめカルテダイアログ */
    QScrollArea[scrollRole="historyList"],
    QScrollArea[scrollRole="historyList"] > QWidget > QWidget,
    QScrollArea[scrollRole="reviewSummaryScroll"],
    QScrollArea[scrollRole="reviewSummaryScroll"] > QWidget > QWidget {{
        background-color: transparent;
        border: none;
    }}

    QLineEdit[inputRole="search"] {{
        background-color: {t["surface-panel"]};
        color: {t["text-primary"]};
        border: 1px solid {t["border-default"]};
        border-radius: 8px;
        padding: 5px 10px;
        font-size: 12px;
    }}
    QLineEdit[inputRole="reviewQuestion"] {{
        background-color: {t["surface-panel"]};
        color: {t["text-primary"]};
        border: 1px solid {t["border-default"]};
        border-radius: 8px;
        padding: 5px 10px;
    }}
    QLineEdit[inputRole="search"]:focus,
    QLineEdit[inputRole="reviewQuestion"]:focus {{
        border-color: {t["accent-primary"]};
    }}

    QFrame[panelRole="filterSegmentGroup"] {{
        background-color: {t["surface-subtle"]};
        border: 1px solid {t["border-default"]};
        border-radius: 10px;
    }}
    QPushButton[btnRole="filterSegment"] {{
        background-color: transparent;
        color: {t["text-secondary"]};
        border: 1px solid transparent;
        border-radius: 8px;
        padding: 4px 10px;
        font-size: 12px;
        font-weight: bold;
        min-height: 20px;
    }}
    QPushButton[btnRole="filterSegment"]:hover {{
        background-color: {t["accent-secondary-hover"]};
        color: {t["text-primary"]};
    }}
    QPushButton[btnRole="filterSegment"][selected="true"] {{
        background-color: {t["accent-primary"]};
        color: {t["text-on-accent"]};
        border-color: {t["accent-primary-hover"]};
    }}
    QPushButton[btnRole="filterSegment"][selected="true"]:hover {{
        background-color: {t["accent-primary-hover"]};
        color: {t["text-on-accent"]};
    }}

    QLabel[badgeRole="latestMatch"] {{
        background-color: {t["accent-primary-soft"]};
        color: {t["status-connected-text"]};
        border: 1px solid {t["status-connected-border"]};
        border-radius: 8px;
        padding: 1px 7px;
        font-size: 11px;
        font-weight: bold;
    }}

    QLabel[badgeRole="historyResultWin"] {{
        background-color: {t["review-badge-good-bg"]};
        color: {t["review-badge-good-text"]};
        border: 1px solid {t["review-badge-good-border"]};
        border-radius: 8px;
        padding: 2px 8px;
        font-size: 11px;
        font-weight: bold;
    }}
    QLabel[badgeRole="historyResultLoss"] {{
        background-color: {t["review-badge-blunder-bg"]};
        color: {t["review-badge-blunder-text"]};
        border: 1px solid {t["review-badge-blunder-border"]};
        border-radius: 8px;
        padding: 2px 8px;
        font-size: 11px;
        font-weight: bold;
    }}
    QLabel[badgeRole="historyResultNeutral"] {{
        background-color: {t["review-badge-natural-bg"]};
        color: {t["review-badge-natural-text"]};
        border: 1px solid {t["review-badge-natural-border"]};
        border-radius: 8px;
        padding: 2px 8px;
        font-size: 11px;
        font-weight: bold;
    }}

    QFrame[panelRole="reviewToolbar"] {{
        background-color: {t["surface-elevated"]};
        border-bottom: 1px solid {t["border-default"]};
    }}

    QFrame[panelRole="reviewPlaybackBar"] {{
        background-color: {t["surface-panel"]};
        border: 1px solid {t["border-default"]};
        border-radius: 10px;
    }}

    QPushButton[btnRole="reviewChip"] {{
        background-color: {t["review-badge-natural-bg"]};
        color: {t["review-badge-natural-text"]};
        border: 1px solid {t["review-badge-natural-border"]};
        border-radius: 12px;
        padding: 3px 9px;
        font-size: 11px;
        font-weight: bold;
    }}
    QPushButton[btnRole="reviewChip"]:hover {{
        border-color: {t["board-frame-accent"]};
    }}
    QPushButton[btnRole="reviewChip"][verdict="blunder"] {{
        background-color: {t["review-badge-blunder-bg"]};
        color: {t["review-badge-blunder-text"]};
        border-color: {t["review-badge-blunder-border"]};
    }}
    QPushButton[btnRole="reviewChip"][verdict="question"] {{
        background-color: {t["review-badge-dubious-bg"]};
        color: {t["review-badge-dubious-text"]};
        border-color: {t["review-badge-dubious-border"]};
    }}
    QPushButton[btnRole="reviewChip"][verdict="good"] {{
        background-color: {t["review-badge-good-bg"]};
        color: {t["review-badge-good-text"]};
        border-color: {t["review-badge-good-border"]};
    }}
    QPushButton[btnRole="reviewChip"][selected="true"] {{
        border: 2px solid {t["accent-primary"]};
    }}

    QPushButton[btnRole="reviewFilterTab"] {{
        background-color: {t["surface-panel"]};
        color: {t["text-secondary"]};
        border: 1px solid {t["border-default"]};
        border-radius: 10px;
        padding: 2px 8px;
        font-size: 11px;
        font-weight: bold;
    }}
    QPushButton[btnRole="reviewFilterTab"]:hover {{
        background-color: {t["accent-secondary-hover"]};
        color: {t["text-primary"]};
    }}
    QPushButton[btnRole="reviewFilterTab"][selected="true"] {{
        background-color: {t["accent-primary"]};
        color: {t["text-on-accent"]};
        border-color: {t["accent-primary-hover"]};
    }}

    QPushButton[btnRole="reviewScrollNav"] {{
        background-color: {t["surface-panel"]};
        color: {t["text-secondary"]};
        border: 1px solid {t["border-default"]};
        border-radius: 6px;
        padding: 1px 6px;
        font-size: 12px;
        font-weight: bold;
        min-width: 22px;
    }}
    QPushButton[btnRole="reviewScrollNav"]:hover {{
        background-color: {t["accent-secondary-hover"]};
        color: {t["text-primary"]};
    }}

    QScrollArea[scrollRole="reviewChipsScroll"] {{
        background-color: transparent;
        border: none;
    }}
    QScrollArea[scrollRole="reviewChipsScroll"] QScrollBar:horizontal {{
        height: 5px;
        background: transparent;
        margin: 0px;
    }}
    QScrollArea[scrollRole="reviewChipsScroll"] QScrollBar::handle:horizontal {{
        background: {t["border-default"]};
        border-radius: 2px;
        min-width: 24px;
    }}
    QScrollArea[scrollRole="reviewChipsScroll"] QScrollBar::add-line:horizontal,
    QScrollArea[scrollRole="reviewChipsScroll"] QScrollBar::sub-line:horizontal {{
        width: 0px;
    }}

    QFrame[panelRole="reviewAnalysisNote"] {{
        background-color: {t["surface-elevated"]};
        border: 1px solid {t["border-default"]};
        border-radius: 10px;
    }}
    QFrame[panelRole="reviewNoteDivider"] {{
        background-color: {t["border-subtle"]};
        border: none;
        min-height: 1px;
        max-height: 1px;
    }}

    QFrame[panelRole="reviewSpeechBubble"] {{
        background-color: {t["surface-panel"]};
        border: 1px solid {t["border-default"]};
        border-top-left-radius: 4px;
        border-top-right-radius: 12px;
        border-bottom-left-radius: 12px;
        border-bottom-right-radius: 12px;
    }}
    QFrame[panelRole="reviewSpeechBubble"][bubbleState="offline"],
    QFrame[panelRole="reviewSpeechBubble"][bubbleState="idle"] {{
        background-color: {t["surface-elevated"]};
        border: 1px dashed {t["border-default"]};
    }}
    QFrame[panelRole="reviewSpeechBubble"][bubbleState="replied"] {{
        background-color: {t["surface-panel"]};
        border: 1px solid {t["accent-primary"]};
    }}
    QFrame[panelRole="reviewSpeechBubble"][bubbleState="offline"]
    QLabel[labelRole="reviewBubbleBody"],
    QFrame[panelRole="reviewSpeechBubble"][bubbleState="idle"]
    QLabel[labelRole="reviewBubbleBody"] {{
        color: {t["text-muted"]};
    }}

    QLabel[labelRole="reviewExprTag"] {{
        color: {t["expression-badge-fg"]};
        background-color: {t["text-muted"]};
        border-radius: 7px;
        padding: 1px 5px;
        font-size: 9px;
        font-weight: bold;
    }}
    QLabel[labelRole="reviewExprTag"][expression="smug"] {{
        background-color: {t["expression-smug-badge-bg"]};
    }}
    QLabel[labelRole="reviewExprTag"][expression="surprised"] {{
        background-color: {t["expression-surprised-badge-bg"]};
    }}
    QLabel[labelRole="reviewExprTag"][expression="frustrated"] {{
        background-color: {t["expression-frustrated-badge-bg"]};
    }}

    QPushButton[btnRole="reviewAdvisorPicker"] {{
        background-color: {t["surface-panel"]};
        color: {t["text-secondary"]};
        border: 1px solid {t["border-default"]};
        border-radius: 6px;
        padding: 2px 8px;
        font-size: 11px;
        font-weight: bold;
    }}
    QPushButton[btnRole="reviewAdvisorPicker"]:hover {{
        background-color: {t["surface-subtle"]};
        color: {t["text-primary"]};
        border-color: {t["board-frame-accent"]};
    }}
    QPushButton[btnRole="reviewAdvisorPicker"][active="true"] {{
        background-color: {t["coaching-chip-bg"]};
        color: {t["text-primary"]};
        border-color: {t["board-frame-accent"]};
    }}

    QFrame[panelRole="reviewAdvisorPopover"] {{
        background-color: {t["surface-panel"]};
        border: 1px solid {t["board-frame-accent"]};
        border-radius: 10px;
    }}

    QPushButton[btnRole="reviewAdvisorOption"] {{
        background-color: {t["surface-elevated"]};
        color: {t["text-primary"]};
        border: 1px solid {t["border-default"]};
        border-radius: 8px;
        padding: 6px 8px;
        text-align: left;
        font-size: 11px;
        font-weight: bold;
    }}
    QPushButton[btnRole="reviewAdvisorOption"]:hover {{
        background-color: {t["surface-subtle"]};
        border-color: {t["board-frame-accent"]};
    }}
    QPushButton[btnRole="reviewAdvisorOption"][selected="true"] {{
        background-color: {t["coaching-chip-bg"]};
        border-color: {t["board-frame-accent"]};
    }}
    QPushButton[btnRole="reviewAdvisorOption"]:disabled {{
        background-color: {t["surface-disabled"]};
        color: {t["text-disabled"]};
        border-color: {t["border-default"]};
    }}

    QPushButton[btnRole="reviewQuestionChip"] {{
        background-color: {t["coaching-chip-bg"]};
        color: {t["text-primary"]};
        border: 1px solid {t["coaching-chip-border"]};
        border-radius: 12px;
        padding: 4px 10px;
        font-size: 11px;
        font-weight: bold;
    }}
    QPushButton[btnRole="reviewQuestionChip"]:hover {{
        background-color: {t["coaching-chip-hover"]};
        border-color: {t["board-frame-accent"]};
    }}
    QPushButton[btnRole="reviewQuestionChip"]:pressed {{
        background-color: {t["coaching-chip-pressed"]};
    }}
    QPushButton[btnRole="reviewQuestionChip"]:disabled {{
        background-color: {t["surface-disabled"]};
        color: {t["text-disabled"]};
        border-color: {t["border-default"]};
    }}

    QPushButton[btnRole="playbackControl"] {{
        background-color: {t["accent-secondary"]};
        color: {t["text-primary"]};
        border: 1px solid {t["border-default"]};
        border-radius: 6px;
        padding: 3px 8px;
        font-size: 12px;
        font-weight: bold;
    }}
    QPushButton[btnRole="playbackControl"]:hover {{
        background-color: {t["accent-secondary-hover"]};
        border-color: {t["board-frame-accent"]};
    }}
    QPushButton[btnRole="playbackControl"]:pressed {{
        background-color: {t["accent-secondary-pressed"]};
    }}
    QPushButton[btnRole="playbackControl"]:disabled {{
        background-color: {t["surface-disabled"]};
        color: {t["text-disabled"]};
        border-color: {t["border-default"]};
    }}

    QPushButton[btnRole="reviewToggle"] {{
        background-color: {t["accent-secondary"]};
        color: {t["text-primary"]};
        border: 1px solid {t["border-default"]};
        border-radius: 6px;
        padding: 4px 9px;
        font-size: 12px;
        font-weight: bold;
    }}
    QPushButton[btnRole="reviewToggle"]:hover {{
        background-color: {t["accent-secondary-hover"]};
    }}
    QPushButton[btnRole="reviewToggle"][active="true"] {{
        background-color: {t["accent-primary-soft"]};
        color: {t["status-connected-text"]};
        border: 1px solid {t["accent-primary"]};
    }}
    QPushButton[btnRole="reviewToggle"][active="true"]:hover {{
        background-color: {t["accent-primary-soft-hover"]};
    }}

    QTabWidget[tabRole="reviewRight"]::pane {{
        background-color: {t["surface-panel"]};
        border: 1px solid {t["border-default"]};
        border-radius: 10px;
    }}
    QTabWidget[tabRole="reviewRight"] QTabBar::tab {{
        background-color: {t["surface-subtle"]};
        color: {t["text-secondary"]};
        border: 1px solid {t["border-default"]};
        border-bottom: none;
        border-top-left-radius: 8px;
        border-top-right-radius: 8px;
        padding: 6px 12px;
        margin-right: 4px;
        font-size: 12px;
        font-weight: bold;
    }}
    QTabWidget[tabRole="reviewRight"] QTabBar::tab:selected {{
        background-color: {t["surface-panel"]};
        color: {t["status-connected-text"]};
        border-color: {t["accent-primary"]};
    }}
    QTabWidget[tabRole="reviewRight"] QTabBar::tab:hover:!selected {{
        background-color: {t["accent-secondary-hover"]};
        color: {t["text-primary"]};
    }}

    QListWidget[listRole="reviewMoveList"] {{
        background-color: {t["surface-panel"]};
        color: {t["text-primary"]};
        border: none;
        border-radius: 8px;
        font-size: 12px;
        padding: 4px;
    }}
    QListWidget[listRole="reviewMoveList"]::item {{
        padding: 5px 8px;
        border-radius: 6px;
    }}
    QListWidget[listRole="reviewMoveList"]::item:selected {{
        background-color: {t["accent-primary-soft"]};
        color: {t["status-connected-text"]};
        font-weight: bold;
    }}
    QListWidget[listRole="reviewMoveList"]::item:hover:!selected {{
        background-color: {t["surface-subtle"]};
    }}

    QProgressBar[progressRole="reviewAnalysis"] {{
        background-color: {t["surface-subtle"]};
        border: 1px solid {t["border-default"]};
        border-radius: 5px;
        max-height: 10px;
        text-align: center;
    }}
    QProgressBar[progressRole="reviewAnalysis"]::chunk {{
        background-color: {t["accent-primary"]};
        border-radius: 4px;
    }}

    QFrame[panelRole="reviewCommentaryCard"] {{
        background-color: {t["surface-elevated"]};
        border: 1px solid {t["border-default"]};
        border-left: 3px solid {t["accent-primary"]};
        border-radius: 10px;
    }}

    QFrame[panelRole="reviewSummaryCard"] {{
        background-color: {t["surface-panel"]};
        border: 1px solid {t["border-default"]};
        border-radius: 10px;
    }}
    QFrame[panelRole="reviewSummaryFocus"] {{
        background-color: {t["accent-primary-soft"]};
        border: 1px solid {t["status-connected-border"]};
        border-radius: 10px;
    }}
    """
