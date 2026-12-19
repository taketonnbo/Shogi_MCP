# Shogi_MCP

MCP（Model Context Protocol）サーバを通じて AI エージェントと自然に対話しながら本将棋を遊べる Windows 向けスタンドアロンデスクトップアプリケーションです。

- **最新リリース（インストーラー配布）**: [GitHub Releases](https://github.com/taketonnbo/Shogi_MCP/releases/latest)
- **開発・アーキテクチャドキュメント**: [GitHub Wiki](https://github.com/taketonnbo/Shogi_MCP/wiki)

## 主な特徴

- **完全スタンドアロンデスクトップ動作**: Web ブラウザや外部クラウドサービスに依存せず、Windows 上で PySide6 デスクトップアプリとして動作します。
- **厳格な本将棋ルール強制**: 平手初期局面・全駒の移動と成り・持ち駒打ち・二歩／行き所のない駒／打ち歩詰め／王手放置禁止・詰み／投了／千日手／連続王手の千日手判定をアプリ側ドメインエンジンで強制します。
- **話しかけ不要の自動応答対局**: 人間が盤面をクリック着手した直後（または後手選択で新規対局を開始した直後）に、MCP の `wait_for_turn` 待機中エージェントへ自動通知され、エージェントの指し手が追加操作なしで盤面とチャットへ即時反映されます。
- **対話チャット＆ローカル閉域 MCP 連携**: 対局中いつでも対話メッセージをやり取りでき、内蔵 Streamable HTTP MCP サーバ（既定 `http://127.0.0.1:8765/mcp`）と `stdio` ブリッジ CLI（`shogi-mcp-bridge.exe`）の両方式に対応します。

---

## アプリのインストール手順（Windows 利用者向け）

Python や開発ツールを手動インストールする必要はありません（Windows 10 / 11 64bit 対応）。

### 方法 1: Windows インストーラーで導入する（推奨）

1. **[GitHub Releases（最新版）](https://github.com/taketonnbo/Shogi_MCP/releases/latest)** を開きます。
2. **Assets** 一覧から **`Shogi_MCP-Setup-<version>.exe`**（例: `Shogi_MCP-Setup-0.1.0.exe`）をダウンロードします。
3. ダウンロードした `.exe` ファイルをダブルクリックして実行します。
   - **Windows Defender SmartScreen（「Windows によって PC が保護されました」）が表示された場合**: 未署名のオープンソース配布物のため初回のみ警告が表示されることがあります。**「詳細情報」** をクリックし、発行内容を確認のうえ **「実行」** を選択してください。
4. インストーラーのウィザードに従って進めます。
   - **インストールモード**: 既定では管理者権限不要（現在のユーザー向け: `%LOCALAPPDATA%\Programs\Shogi_MCP`）で導入できます。ダイアログから全ユーザー向けへの切り替えも可能です。
   - **使用許諾契約**: MIT ライセンスを確認して同意します。
   - **追加タスク**: 必要に応じて「デスクトップ上にアイコンを作成する」にチェックを入れます。
   - **インストール完了後**: `THIRD_PARTY_LICENSES.txt`（MIT および PySide6 / Qt 6 の LGPL-3.0 動的リンク案内）が表示されます。「Shogi_MCP を起動する」にチェックを入れたまま「完了」を押すとそのままアプリが起動します。

#### インストールされる主要ファイル

| ファイル / フォルダ | 役割 |
| :--- | :--- |
| `Shogi_MCP.exe` | デスクトップ将棋アプリ本体（起動時に内蔵 MCP サーバを自動起動） |
| `shogi-mcp-bridge.exe` | `stdio` 専用 MCP クライアント向けブリッジ実行ファイル |
| `_internal/` | 同梱 Python ランタイムおよび PySide6 / Qt 6 共有ライブラリ群（LGPL-3.0 動的リンク） |
| `LICENSE` / `THIRD_PARTY_LICENSES.txt` / `licenses/` | MIT 本体ライセンス、LGPL-3.0 / GPL-3.0 原文および全ランタイム依存のライセンス表記 |

### 方法 2: ポータブル ZIP 版を利用する（インストール不要）

1. [GitHub Releases](https://github.com/taketonnbo/Shogi_MCP/releases/latest) から **`Shogi_MCP-<version>-win-x64.zip`** をダウンロードします。
2. 任意のフォルダへすべて展開（解凍）します。
3. 展開先フォルダ内の **`Shogi_MCP.exe`** をダブルクリックして起動します。

### （任意）ダウンロードファイルの SHA-256 整合性検証

PowerShell でダウンロードしたファイルのハッシュ値を確認し、リリース添付の `SHA256SUMS.txt` と一致することを確認できます。

```powershell
Get-FileHash .\Shogi_MCP-Setup-0.1.0.exe -Algorithm SHA256
```

### 起動と初回確認

1. スタートメニューの **Shogi_MCP**（またはデスクトップショートカット）からアプリを起動します。
2. 起動と同時に内蔵 MCP サーバ（既定: `http://127.0.0.1:8765/mcp`）が自動起動し、画面右下の **「MCP 接続状態」** に `稼働中 (127.0.0.1:8765)` と接続先 URL・`stdio` ブリッジコマンドが表示されます。
   - ポート番号を変更して起動したい場合は、コマンドラインから `Shogi_MCP.exe --port 8766` のように指定できます（既定ではローカルループバック `127.0.0.1` のみに待ち受け、外部公開しません）。

### アップデートおよびアンインストール

- **アップデート**: 新しいバージョンの `Shogi_MCP-Setup-<version>.exe` を実行してそのまま上書きインストールできます。
- **アンインストール**: Windows の **「設定 → アプリ → インストールされているアプリ」** から **Shogi_MCP** を選んでアンインストールするか、スタートメニューの **Shogi_MCP をアンインストールする**（英語環境では **Uninstall Shogi_MCP**）を実行してください。

---

## MCP クライアント接続設定

アプリ起動後、画面右下の **「コピー」** ボタンから接続先 URL や `stdio` コマンドをそのままクリップボードへコピーして利用できます。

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

アーキテクチャ詳細・CLDD 開発フロー・リリース手順の詳細は [GitHub Wiki](https://github.com/taketonnbo/Shogi_MCP/wiki) を参照してください。

- **要件**: Python 3.13+、`uv`、Windows（インストーラー生成時は Inno Setup 6）
- **自作将棋エンジン（`engine/`）開発要件**: Rust stable ツールチェーン（`rustup` / `rustc` / `cargo` / `clippy` / `rustfmt`、ターゲット `x86_64-pc-windows-msvc`）および MSVC ビルドツール（Visual Studio / Build Tools の「C++ によるデスクトップ開発」ワークロード＋Windows SDK）

```powershell
# 依存同期（Python アプリ本体）
uv sync --frozen

# Rust ツールチェーン導入・確認（初回のみ / 未導入時）
# 1. Visual Studio Installer で「C++ によるデスクトップ開発（MSVC + Windows SDK）」を導入
# 2. rustup 導入（例: winget install Rustlang.Rustup または https://rustup.rs/）
rustup default stable-x86_64-pc-windows-msvc
rustup component add clippy rustfmt
rustc --version; cargo --version; cargo clippy --version; cargo fmt --version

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
