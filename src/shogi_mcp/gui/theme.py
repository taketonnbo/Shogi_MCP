"""Shogi_MCP デザインシステム（セマンティックトークンおよび共通 QSS 正本）."""

from __future__ import annotations

# 全 GUI コンポーネントが参照するセマンティックカラートークン正本
# （他ファイルへ Hex カラーコードを直書きしないこと: cldd_ui_spec_rules.md 準拠）
THEME_TOKENS: dict[str, str] = {
    # サーフェス層
    "surface-window": "#F5F1E8",
    "surface-panel": "#FFFFFF",
    "surface-subtle": "#ECE5D5",
    "surface-disabled": "#E2DDD2",
    # 境界線
    "border-default": "#CFC4B0",
    "border-strong": "#8A6D46",
    # テキスト層
    "text-primary": "#1F1A14",
    "text-secondary": "#5A5247",
    "text-disabled": "#9A9285",
    "text-on-accent": "#FFFFFF",
    # アクセント・操作ボタン（Default / Hover / Pressed / Selected）
    "accent-primary": "#2B5B84",
    "accent-primary-hover": "#214768",
    "accent-primary-pressed": "#17344E",
    "accent-secondary": "#EDE6D8",
    "accent-secondary-hover": "#DFD4BE",
    "accent-secondary-pressed": "#CFC0A3",
    "accent-danger": "#B33A3A",
    "accent-danger-hover": "#932B2B",
    "accent-danger-pressed": "#752020",
    # 将棋盤・駒トークン
    "board-frame": "#7C582B",
    "board-cell-bg": "#ECC882",
    "board-cell-hover": "#F5DB9F",
    "board-cell-selected": "#F2A93B",
    "board-cell-selected-hover": "#E29522",
    "board-cell-legal": "#A7D79F",
    "board-cell-legal-hover": "#8AC780",
    "board-cell-last-move": "#F9E28B",
    "board-cell-last-move-hover": "#F5D766",
    "board-grid-border": "#7A5628",
    "piece-sente": "#1F1A14",
    "piece-gote": "#1D3557",
    "piece-promoted": "#B22222",
    # 持ち駒選択（選択中 × ホバー分離）
    "hand-btn-bg": "#F7F2E7",
    "hand-btn-hover": "#EBE0CA",
    "hand-btn-selected": "#2B5B84",
    "hand-btn-selected-hover": "#214768",
    # ステータスバッジ・チャット
    "status-human": "#1E6F50",
    "status-agent-wait": "#B86414",
    "status-finished": "#5B468A",
    "status-mcp-ok": "#1E6F50",
    "status-mcp-stopped": "#6E685F",
    "chat-human-bg": "#E9F1F7",
    "chat-agent-bg": "#F4EFE2",
}


def build_app_stylesheet() -> str:
    """セマンティックトークンからアプリケーション共通 QSS を生成する."""
    t = THEME_TOKENS
    return f"""
    QMainWindow, QDialog {{
        background-color: {t["surface-window"]};
        color: {t["text-primary"]};
        font-family: "Yu Gothic UI", "Meiryo", "Segoe UI", sans-serif;
        font-size: 13px;
    }}

    QFrame[panelRole="card"] {{
        background-color: {t["surface-panel"]};
        border: 1px solid {t["border-default"]};
        border-radius: 6px;
    }}

    QFrame[panelRole="boardFrame"] {{
        background-color: {t["board-frame"]};
        border: 2px solid {t["border-strong"]};
        border-radius: 6px;
    }}

    QFrame[panelRole="resultBanner"] {{
        background-color: {t["status-finished"]};
        border: 1px solid {t["border-strong"]};
        border-radius: 6px;
    }}

    QFrame[chatRole="human"] {{
        background-color: {t["chat-human-bg"]};
        border: 1px solid {t["border-default"]};
        border-radius: 6px;
    }}

    QFrame[chatRole="agent"] {{
        background-color: {t["chat-agent-bg"]};
        border: 1px solid {t["border-default"]};
        border-radius: 6px;
    }}

    QLabel[labelRole="bannerText"] {{
        color: {t["text-on-accent"]};
        font-weight: bold;
        font-size: 14px;
    }}

    QLabel[labelRole="coord"] {{
        color: {t["text-on-accent"]};
        font-weight: bold;
        font-size: 12px;
    }}

    QLabel[labelRole="sectionTitle"] {{
        color: {t["text-primary"]};
        font-weight: bold;
        font-size: 14px;
    }}

    QLabel[labelRole="muted"] {{
        color: {t["text-secondary"]};
        font-size: 12px;
    }}

    QLabel[statusRole="human_turn"] {{
        background-color: {t["status-human"]};
        color: {t["text-on-accent"]};
        font-weight: bold;
        padding: 4px 10px;
        border-radius: 4px;
    }}

    QLabel[statusRole="agent_wait"] {{
        background-color: {t["status-agent-wait"]};
        color: {t["text-on-accent"]};
        font-weight: bold;
        padding: 4px 10px;
        border-radius: 4px;
    }}

    QLabel[statusRole="finished"] {{
        background-color: {t["status-finished"]};
        color: {t["text-on-accent"]};
        font-weight: bold;
        padding: 4px 10px;
        border-radius: 4px;
    }}

    QLabel[mcpRole="running"] {{
        color: {t["status-mcp-ok"]};
        font-weight: bold;
    }}

    QLabel[mcpRole="stopped"] {{
        color: {t["status-mcp-stopped"]};
        font-weight: bold;
    }}

    QPushButton[btnRole="primary"] {{
        background-color: {t["accent-primary"]};
        color: {t["text-on-accent"]};
        border: none;
        border-radius: 4px;
        padding: 6px 14px;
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
        border-radius: 4px;
        padding: 6px 12px;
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

    QPushButton[btnRole="danger"] {{
        background-color: {t["accent-danger"]};
        color: {t["text-on-accent"]};
        border: none;
        border-radius: 4px;
        padding: 6px 12px;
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

    QPushButton[btnRole="handPiece"] {{
        background-color: {t["hand-btn-bg"]};
        color: {t["text-primary"]};
        border: 1px solid {t["border-default"]};
        border-radius: 4px;
        padding: 4px 8px;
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
        border: 1px solid {t["accent-primary-pressed"]};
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
    }}

    QPushButton[btnRole="boardCell"] {{
        background-color: {t["board-cell-bg"]};
        color: {t["piece-sente"]};
        border: 1px solid {t["board-grid-border"]};
        font-size: 20px;
        font-weight: bold;
        padding: 0px;
    }}
    QPushButton[btnRole="boardCell"]:hover {{
        background-color: {t["board-cell-hover"]};
    }}
    QPushButton[btnRole="boardCell"]:pressed {{
        background-color: {t["board-cell-selected"]};
    }}
    QPushButton[btnRole="boardCell"]:disabled {{
        background-color: {t["surface-disabled"]};
        color: {t["text-disabled"]};
    }}
    QPushButton[btnRole="boardCell"][cellState="selected"] {{
        background-color: {t["board-cell-selected"]};
    }}
    QPushButton[btnRole="boardCell"][cellState="selected"]:hover {{
        background-color: {t["board-cell-selected-hover"]};
    }}
    QPushButton[btnRole="boardCell"][cellState="legal"] {{
        background-color: {t["board-cell-legal"]};
    }}
    QPushButton[btnRole="boardCell"][cellState="legal"]:hover {{
        background-color: {t["board-cell-legal-hover"]};
    }}
    QPushButton[btnRole="boardCell"][cellState="last_move"] {{
        background-color: {t["board-cell-last-move"]};
    }}
    QPushButton[btnRole="boardCell"][cellState="last_move"]:hover {{
        background-color: {t["board-cell-last-move-hover"]};
    }}
    QPushButton[btnRole="boardCell"][pieceOwner="gote"] {{
        color: {t["piece-gote"]};
    }}
    QPushButton[btnRole="boardCell"][promoted="true"] {{
        color: {t["piece-promoted"]};
    }}

    QLineEdit, QPlainTextEdit, QTextBrowser {{
        background-color: {t["surface-panel"]};
        color: {t["text-primary"]};
        border: 1px solid {t["border-default"]};
        border-radius: 4px;
        padding: 4px 6px;
    }}
    """
