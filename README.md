# Shogi_MCP

MCP（Model Context Protocol）サーバを通じて AI エージェントと自然に対話しながら本将棋を遊べる Windows 向けスタンドアロンデスクトップアプリケーションです。

## 主な特徴

- **完全スタンドアロンデスクトップ動作**: Web ブラウザや外部クラウドサービスに依存せず、Windows 上で PySide6 デスクトップアプリとして動作します。
- **厳格な本将棋ルール強制**: 平手初期局面・全駒の移動と成り・持ち駒打ち・二歩／行き所のない駒／打ち歩詰め／王手放置禁止・詰み／投了／千日手／連続王手の千日手判定をアプリ側ドメインエンジンで強制します。
- **話しかけ不要の自動応答対局**: 人間が盤面をクリック着手した直後（または後手選択で新規対局を開始した直後）に、MCP の `wait_for_turn` 待機中エージェントへ自動通知され、エージェントの指し手が追加操作なしで盤面とチャットへ即時反映されます。
- **対話チャット＆ローカル閉域 MCP 連携**: 対局中いつでも対話メッセージをやり取りでき、内蔵 Streamable HTTP MCP サーバ（既定 `http://127.0.0.1:8765/mcp`）と `stdio` ブリッジ CLI（`shogi-mcp-bridge`）の両方式に対応します。

---

## インストール・起動・アンインストール（Windows 利用者向け）

Python や開発ツールを手動インストールする必要はありません。

1. リリースまたは CI アーティファクトから `Shogi_MCP-Setup-<version>.exe` をダウンロードして実行します。
2. ウィザードに従ってインストールします（既定では一般ユーザー権限で導入可能）。
3. スタートメニューの **Shogi_MCP** からアプリを起動します。起動時に内蔵 MCP サーバ（既定 `http://127.0.0.1:8765/mcp`）が自動起動し、画面右下に接続先 URL と `stdio` ブリッジコマンドが表示されます。
4. アンインストールは Windows の「設定 → アプリ → インストールされているアプリ」またはスタートメニューの **Uninstall Shogi_MCP** から実行できます。

---

## MCP クライアント接続設定

### 1. Streamable HTTP 対応クライアント

アプリ画面右下の接続先 URL（既定 `http://127.0.0.1:8765/mcp`）を設定します。

```json
{
  "mcpServers": {
    "shogi-mcp": {
      "url": "http://127.0.0.1:8765/mcp"
    }
  }
}
```

### 2. `stdio` 接続クライアント（Claude Desktop 等）

インストールフォルダ配下の `shogi-mcp-bridge.exe` を指定します（開発環境では `uv run shogi-mcp-bridge`）。

```json
{
  "mcpServers": {
    "shogi-mcp": {
      "command": "C:\\Users\\<UserName>\\AppData\\Local\\Programs\\Shogi_MCP\\shogi-mcp-bridge.exe",
      "args": ["--url", "http://127.0.0.1:8765/mcp"]
    }
  }
}
```

### 提供する MCP ツール一覧

| ツール名 | 用途 |
| :--- | :--- |
| `get_game_state` | 現在局面（人間可読盤面・SFEN）・双方持ち駒・手番・経過手数・終局結果・直近対話履歴を取得 |
| `get_legal_moves` | 現在局面の全合法手（USI 形式）一覧と件数を取得 |
| `make_move` | エージェントの手番で USI 形式の指し手（および任意コメント）を適用。非合法手はガイド付き拒否 |
| `resign` | エージェントが投了して終局を確定 |
| `wait_for_turn` | 人間の着手またはエージェント先手開始を非ブロッキング待機し、手番到来時に局面・合法手・直前発言を自動返却 |
| `send_chat_message` | 対話チャットへメッセージを送信（局面・手番には非干渉） |
| `get_chat_messages` | 対話履歴を時系列順で取得 |

---

## 開発環境セットアップ・テスト・ビルド（開発者向け）

- **要件**: Python 3.13+、`uv`、Windows（インストーラー生成時は Inno Setup 6）

```powershell
# 依存同期
uv sync --frozen

# デスクトップアプリ起動（既定 127.0.0.1:8765/mcp）
uv run shogi-mcp

# 統合品質ゲート（lint / format / mypy / pytest / license-check / CLDD 検証）
python .cldd/tools/verify_loop.py --full --base "develop" --prefer-origin-base

# Windows 配布バンドルおよびインストーラービルド
uv run python scripts/build_installer.py
```

---

## ライセンス

- Shogi_MCP 本体は **MIT License**（[LICENSE](LICENSE)）の下で提供されます。
- GUI フレームワークには **PySide6 / Qt 6（LGPL-3.0）** を動的リンク構成（PyInstaller `--onedir`）で使用しており、`PySide6.QtWebEngine*` / `PySide6.QtPdf*` は配布バンドルから除外しています。
- 配布パッケージには `LICENSE`、`THIRD_PARTY_LICENSES.txt`、および `licenses/qt-lgpl-3.0/`（GNU LGPL v3.0 / GPL v3.0 原文）を含む全ランタイム依存のライセンス表記を自動同梱します。
