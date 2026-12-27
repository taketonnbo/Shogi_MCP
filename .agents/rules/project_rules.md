---
description: Shogi_MCP 固有の開発規約（ビルド・テスト・コーディングスタイル・アーキテクチャ境界・固有制約）
---

# プロジェクト固有ルール (Shogi_MCP)

本ファイルは CLDD 共通ルール（`.agents/rules/cldd_*.md`）を補完する **プロジェクト固有ルール** です。
`init_project.py --update` を実行しても本ファイルは上書きされません。

## 1. 技術スタック・ディレクトリ構成

- **対象 OS**: Windows（スタンドアロンデスクトップアプリ、非 Web アプリ）
- **言語・パッケージ管理**: Python 3.13+ / `uv`（`pyproject.toml` + `uv.lock`）
- **GUI フレームワーク**: PySide6 (Qt 6 / LGPL-3.0)
- **MCP サーバ**: 公式 Python MCP SDK（`mcp` / FastMCP, MIT）
  - GUI 内蔵の **Streamable HTTP**（`http://127.0.0.1:<port>/mcp`）と、CLI 起動の **薄い `stdio` ブリッジ** の両対応
- **将棋ルールエンジン（アプリ本体）**: 純粋 Python 自前実装（外部 GPL ライブラリ非依存）
- **自作将棋探索エンジン（`engine/`・導入済み）**: Rust stable（`x86_64-pc-windows-msvc` / edition 2024 / MIT ライセンス / USI 準拠単体バイナリ `shogi-mcp-engine.exe`）
- **品質・テストツール**:
  - Python: `ruff`（Lint / Format）、`mypy`（型チェック）、`pytest`（`pytest-qt`, `pytest-asyncio`）
  - Rust（`engine/`）: `cargo fmt`（Format）、`cargo clippy`（Lint）、`cargo test`（単体／結合テスト）

### 想定ディレクトリ構成

```text
src/shogi_mcp/
  domain/        # 純粋 Python 将棋ルール・盤面・合法手・終局判定・SFEN/USI 変換
  application/   # 対局進行・対話履歴・スレッド安全な状態管理（ユースケース）
  engine/        # 自作 Rust 将棋エンジン連携（USI クライアント・強さレベルモデル）
  audio/         # オフライン音声合成（内蔵 TTS）および将棋読み補正
  assets/        # 音声（BGM / SE）・キャラクター画像等の静的アセット
  mcp_server/    # FastMCP (Streamable HTTP) サーバおよび stdio ブリッジ
  gui/           # PySide6 デスクトップ UI（将棋盤・持ち駒・対話パネル等）
engine/          # 自作 Rust 将棋探索エンジン（shogi-mcp-engine: Cargo.toml / src / tests / examples）
tests/
  unit/          # domain / application の単体テスト
  integration/   # MCP サーバ・stdio ブリッジの結合テスト
  gui/           # pytest-qt (QT_QPA_PLATFORM=offscreen) による UI テスト
```

## 2. ビルド・テスト・Lint コマンド

- 本プロジェクトのビルド／テスト／静的解析コマンドは [cldd.yml](../../cldd.yml) の `gates.custom` に登録・有効化済みです。
- **環境構築**: `uv sync`
- **Lint / Format**:
  - `uv run ruff check .`
  - `uv run ruff format --check .`
- **静的型チェック**:
  - `uv run mypy src tests scripts`
- **テスト（ヘッドレス実行）**:
  - 環境変数 `QT_QPA_PLATFORM=offscreen` を設定して `uv run pytest` を実行する（CI・自動検証ループでも GUI テストをウィンドウ表示なしで完走させるため）。
- **Rust エンジン（`engine/`）向け標準コマンド方針**（前提: `rustup` stable `x86_64-pc-windows-msvc` + MSVC ビルドツール導入済み）:
  - 環境確認: `rustc --version` / `cargo --version` / `cargo clippy --version` / `cargo fmt --version`
  - Format: `cargo fmt --check`（`engine/` 配下で実行）
  - Lint: `cargo clippy --all-targets -- -D warnings`（`engine/` 配下で実行）
  - テスト: `cargo test`（`engine/` 配下で実行）
  - リリースビルド: `cargo build --release`（`engine/` 配下で実行、成果物 `engine/target/` は Git 追跡対象外）

### 並列ワークツリー運用時の `.venv` 運用標準

並列ワークツリー（`.agent_worktrees/<worktree>`）で素のまま `uv run` を初回実行すると、ワークツリーごとに約 1.2 GB の `.venv` が重複生成される。`pyproject.toml` / `uv.lock` の変更有無と安全性要件に応じて、以下の 2 択を使い分ける。

- **選択肢 A（ディスク節約・依存ファイル非変更時のみ）: 親 `.venv` の読み取り専用共有**
  - PowerShell で以下の環境変数を設定したうえで `uv run` / `verify_loop.py` を実行する（`UV_NO_SYNC=1` は**必須**）。

    ```powershell
    $env:UV_PROJECT_ENVIRONMENT = "<repo-root>\.venv"
    $env:UV_NO_SYNC = "1"
    $env:PYTHONPATH = "<worktree>\src;<worktree>\scripts"
    $env:QT_QPA_PLATFORM = "offscreen"
    ```

  - 動作確認済み: `shogi_mcp` およびサブプロセス（`sys.executable` 経由）は `<worktree>\src\shogi_mcp\__init__.py` を読み込み、`.venv` を生成せずに `ruff` / `mypy` / `pytest` / `verify_loop.py --full` の全 11 ゲートが完走する。
  - **注意（破損リスク）**: `UV_PROJECT_ENVIRONMENT` を親 `.venv` に向けたまま `UV_NO_SYNC=1`（または `--no-sync`）を付け忘れて `uv run` を実行すると、Windows のファイルロックにより `shogi_mcp-*.dist-info` の上書き削除中に `os error 5`（アクセス拒否）が発生し、`METADATA`・`.pth` が欠落した破損状態になる。万一破損した場合は親リポジトリ側で `uv sync --frozen` を実行して復旧する（他プロセス停止後）。
  - **制約**: `importlib.metadata` を参照する処理（`scripts/check_licenses.py`、`tests/unit/test_packaging_and_licenses.py`、`tests/unit/test_license_check.py` 等）は親 `.venv` の `.dist-info` を読むため、`pyproject.toml` / `uv.lock` / パッケージメタデータ変更時は必ず選択肢 B を使用する。

- **選択肢 B（安全性・隔離優先 / `pyproject.toml`・`uv.lock` 変更時は必須）: ワークツリー専用 `.venv`**
  - ワークツリー内で `uv sync --frozen` を実行して専用 `.venv` を作成する（uv キャッシュ共有のため約 12 秒で完了、約 1.2 GB 消費）。
  - 破損リスクがないため、並列エージェント間で環境変数設定ミスを避けたい場合や依存関係を変更する Issue では本方式を選ぶ。
  - PR マージ後は `worktree_manager.py remove` でワークツリーごと回収する。

## 3. アーキテクチャ・コーディング規約

- **レイヤー境界と依存方向**:
  - `domain` は Python 標準ライブラリのみに依存し、`PySide6` や `mcp` 等の外部フレームワークに一切依存しない。
  - `application` は `domain` のみに依存し、対局状態・手番制御・チャット履歴の整合性を担保する。
  - `gui` と `mcp_server` は `application`（および `domain` の値オブジェクト）に依存し、相互に直接依存しない。
- **スレッド安全性（Qt × MCP 連携）**:
  - バックグラウンドスレッドで動作する MCP サーバ（asyncio / HTTP）から Qt ウィジェットを直接操作してはならない。
  - 盤面更新・対話メッセージ受信などは必ず Qt シグナル／スロット（QueuedConnection）またはスレッド安全なイベント通知経由で GUI メインスレッドへ反映する。
- **型注釈とエラーハンドリング**:
  - `domain`・`application`・MCP ツールの入出力には厳格な型注釈を付与し、`mypy` を通過させる。
  - 非合法手・手番違反・終局後の着手などはドメイン例外として明示的に表現し、MCP ツールではエージェントが次の行動を判断できる構造化エラーメッセージとして返却する。

## 4. プロジェクト固有の禁止事項・注意事項

- **ライセンス制約（MIT / GPL 回避）**:
  - 本プロジェクト自体のライセンスは **MIT License**（リポジトリルートの `LICENSE`）とする。
  - GPL ライセンスのライブラリ（例: `cshogi`、`PyQt6` 等）の導入を禁止する。
  - 依存パッケージは MIT / Apache-2.0 / BSD / PSF 系、または動的利用の LGPL-3.0（PySide6）のみを採用する。
  - 将来的に単体 `.exe` 等へバンドル配布を行う場合は、PySide6（LGPL-3.0）の動的リンク維持およびライセンス表記同梱要件を満たすこと。
- **ネットワーク境界**:
  - GUI 内蔵の MCP Streamable HTTP サーバは既定でループバックアドレス（`127.0.0.1`）のみにバインドし、外部ネットワークへ公開しない。
- **配布方針**:
  - 開発時は `uv run` での起動を標準とし、リリース配布物として Windows インストーラー（PyInstaller 等によるバンドル＋インストーラー生成）を提供する（`CN-APP-005` 準拠）。
  - 配布パッケージでは PySide6（LGPL-3.0）の動的リンク維持およびライセンス表記同梱要件を満たすこと。
