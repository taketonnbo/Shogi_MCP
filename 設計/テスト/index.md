# Shogi_MCP システムテスト仕様書インデックス

本ディレクトリは、**Shogi_MCP** の確定済み原典（[原典（Canon）](../原典/index.md)）全 8 領域・計 112 項目（通常要件 64 件・不変条件 48 件）のうち、Windows 実機 E2E・手動操作・インストーラー配布物で確認すべき **システムテストシナリオ全 81 件の正本** です。
単体・結合・GUI の自動テスト（`ENV-AUTO`: `tests/`・`engine/tests/`・`scripts/check_licenses.py`）のみで完結する観点（旧 77 件）はシナリオファイルから分離し、[トレーサビリティマトリクス](トレーサビリティマトリクス.md) の `ENV-AUTO` 担保先へ集約しています。

## 1. ドキュメント構成

| ドキュメント | 対象領域 | シナリオ ID 帯 | 主な内容 |
| :--- | :--- | :--- | :--- |
| [トレーサビリティマトリクス](トレーサビリティマトリクス.md) | 全 8 領域（112 項目） | 全件 | 原典要件 ID ↔ シナリオ ID ↔ 既存自動テスト ↔ 手動／実機確認要否の完全対応表 |
| [シナリオ: APP / DOM / RULE](シナリオ_APP_DOM_RULE.md) | `APP` / `DOM` / `RULE` | `ST-APP-*` / `ST-DOM-*` / `ST-RULE-*` | 憲法・非機能・配布・ライセンス・障害隔離・ドメイン不変ルール・将棋ルール・終局判定 |
| [シナリオ: MCP](シナリオ_MCP.md) | `MCP` | `ST-MCP-*` | Streamable HTTP / `stdio` ブリッジ・全 9 ツール・自動手番引き継ぎ・排他・チャット通知・振り返り分離 |
| [シナリオ: PLAY](シナリオ_PLAY.md) | `PLAY` | `ST-PLAY-*` | 盤面操作・チャット・新規対局／終局・強さ・履歴・`.kif`・キャラクター・振り返りセッション固定 |
| [シナリオ: ENG / AUD](シナリオ_ENG_AUD.md) | `ENG` / `AUD` | `ST-ENG-*` / `ST-AUD-*` | 自作 Rust エンジン・USI・梅竹松・MultiPV・非同期解析・BGM・9 種 SE・TTS・王手カットイン |
| [シナリオ: COACH](シナリオ_COACH.md) | `COACH` | `ST-COACH-*` | 対等モード選択・BOT・コーチ MCP・段階ヒントマスク・大悪手保留・頻度 4 観点・待った・1手おまかせ・3 局面振り返り |
| [シナリオ: 横断・複合・回帰](シナリオ_横断・複合・回帰.md) | 横断・回帰 | `ST-E2E-*` | モード間連続遷移・MCP 切断再接続・連続新規対局／強制終了・複合障害隔離・通常対局非回帰・リリーススモーク |

### 関連実行スキル・補助ツール

| 種別 | パス | 役割 |
| :--- | :--- | :--- |
| 実行スキル | [.agents/skills/run-system-test/SKILL.md](../../.agents/skills/run-system-test/SKILL.md) | `windows-mcp` による実画面システムテスト標準手順（Phase 0〜4） |
| 環境退避・復元ツール | [scripts/system_test_env.ps1](../../scripts/system_test_env.ps1) | 排他ロック・`%APPDATA%\Shogi_MCP\` / `QSettings` SHA-256 退避復元・ポート `8765`／プロセス確認・`.kif` フィクスチャ生成 |
| レポート生成ツール | [scripts/generate_system_test_report.py](../../scripts/generate_system_test_report.py) | `.agent_logs/system_tests/<RunId>/results.json` から `report.md` を自動生成 |

## 2. 共通シナリオテンプレート

各領域別ドキュメントの全シナリオは、作成者以外の担当者でも再現・合否判定できるよう以下の項目を統一形式で記載します。

| 項目 | 記載ルール |
| :--- | :--- |
| **シナリオ ID** | `ST-<AREA>-<NNN>`（横断・複合・回帰は `ST-E2E-<NNN>`、3 桁ゼロ埋め。`自動参照` のみ分離済みの旧 ID は振り直さず **欠番扱い**） |
| **対象要件 ID** | 対応する確定済み原典 ID（`CN-*-*` / `CN-*-INV-*`）。複数紐づけ可 |
| **種別** | `正常` / `異常` / `境界` / `非機能` / `回帰` |
| **優先度** | `P0`（リリース必須・致命的制約） / `P1`（主要機能・高優先） / `P2`（補助機能・低優先） |
| **検証方法** | `実機手動`（Windows デスクトップ GUI・実機操作） / `インストーラー検証`（クリーン環境導入・アンインストール） / 複合表記（例: `自動参照 + 実機手動`）。※`自動参照` のみの項目はシナリオ対象外とし、[トレーサビリティマトリクス](トレーサビリティマトリクス.md) の `ENV-AUTO` 欄で管理 |
| **前提条件** | 起動モード、設定ファイル状態、MCP 接続有無、テストデータ、対象環境 |
| **操作手順** | 番号付きで実行者が迷わず再現できる具体的操作・入力・コマンド |
| **期待結果** | ○ / × が一意に判定できる具体的観測結果（画面・MCP JSON・ファイル・プロセス状態等） |
| **結果 / 証跡** | 実施時に記入（初期値: `未実施`）。記入例: `PASS (2026-XX-XX, 証跡: log/スクショ名)` / `FAIL (#Issue番号)` / `BLOCKED (理由)` |

## 3. テスト環境・前提条件の分類

| 環境区分 | 用途 | 想定構成 |
| :--- | :--- | :--- |
| **ENV-AUTO** | 開発ワークツリー／CI 自動テスト | `QT_QPA_PLATFORM=offscreen` + `uv run pytest` + `cargo test` + `scripts/check_licenses.py` |
| **ENV-DEV-WIN** | 開発環境 Windows 実機手動確認 | Windows 10/11、`uv run shogi-mcp`（実オーディオデバイスあり／なし、MCP クライアント接続） |
| **ENV-CLEAN-WIN** | クリーン Windows 配布実機検証 | Python / Rust 未導入の Windows 10/11（または Windows Sandbox）、`Shogi_MCP-Setup-<version>.exe` 導入済み |

### 主なローカル保存パス（Windows 既定）

| データ種別 | ファイルパス | 破損時／未保存時既定値 |
| :--- | :--- | :--- |
| エンジン強さ設定 | `%APPDATA%\Shogi_MCP\engine_settings.json` | `take`（竹：中級） |
| コーチング・前回設定 | `%APPDATA%\Shogi_MCP\coaching_settings.json` | サポート頻度 `normal`（標準）、前回モード `normal`、前回手番 `sente` |
| 音声・演出設定 | `%APPDATA%\Shogi_MCP\audio_settings.json` | BGM `0.7` / SE `0.8` / Voice `0.9`、各ミュート `false`、TTS `true`、カットイン `true` |
| キャラクター設定 | `%APPDATA%\Shogi_MCP\persona_settings.json` | 安全な既定キャラクター（破損・画像欠落時フォールバック） |
| 対局履歴ストア | `%APPDATA%\Shogi_MCP\history\index.json` / `records/*.kif` / `reviews/*.json` | 空状態（起動・新規対局・進行中対局を阻害しない） |
| UI 表示設定（チャット等） | `QSettings`（アイコンサイズ／文字サイズ） | アイコン `中` / 文字 `中` |
| TTS モデル（未同梱時） | `%APPDATA%\Shogi_MCP\tts\`（配布物は `_internal\shogi_mcp\assets\audio\tts\`） | サイレント継続（クラッシュせずチャット継続） |

## 4. 合否判定・実施運用基準

1. **実施順序の推奨**:
   - Step 1: `ENV-AUTO` の自動テスト全件・ライセンス検査・Rust テストを実行し、[トレーサビリティマトリクス](トレーサビリティマトリクス.md) の単体・結合テスト担保項目および各シナリオの `自動参照` 部分の証跡を採取する。
   - Step 2: `ENV-DEV-WIN` のうち `windows-mcp` 対応項目を [run-system-test](../../.agents/skills/run-system-test/SKILL.md) スキルで直列実行し、`results.json` と原寸 PNG エビデンス・`report.md` を採取する。
   - Step 3: `windows-mcp` で実行不可・危険な観点（音声聴感、王手カットイン同期約 1.15 秒／透過体感 `ST-AUD-009`、日本語 IME 変換確定 `Enter` `ST-PLAY-006`、ドラッグ＆ドロップ `ST-PLAY-014`、PC 全体ネットワーク遮断、高 DPI 変更 125% / 150%）を `ENV-DEV-WIN` で人間が手動確認する。
   - Step 4: `ENV-CLEAN-WIN` でインストーラー検証シナリオ（クリーン Windows 導入 6 項目：`ST-APP-001`〜`004`, `ST-ENG-001`, `ST-E2E-012`）を CI `installer.yml` / Windows Sandbox で実施する。
2. **実行結果（`results.json`）と気づき記録規約**:
   - 実行ログ・原寸 PNG・`results.json`・`report.md`・`.kif` フィクスチャはすべて `.gitignore` 対象の `.agent_logs/system_tests/<RunId>/`（フィクスチャは `fixtures/`）に保存し、Git へコミットしない。
   - `scenarios[].observations[]`（`category` / `severity` / `summary` / `detail` / `suggested_action` / `evidence_file`）および簡易メモ `scenarios[].notes` は `generate_system_test_report.py` により重複なく横断集計され、`summary.observation_count` へ計上される。
   - 切り出し対象は `manual_items[]` へ記録し、`PASS` 扱いしない。
3. **合格基準**:
   - **P0**: 100% `PASS` であること（1 件でも `FAIL` があればリリース不可）。
   - **P1**: 100% `PASS` であること（やむを得ない既知制約は人間承認＋回避策文書化＋不具合 Issue 化）。
   - **P2**: 全件実施し、`FAIL` 項目は重要度判定のうえ修正または後続 Issue 化すること。
4. **不具合起票ルール**:
   - `FAIL` や気づき項目は独断で一括起票せず、ユーザー確認のうえ 4 分類（`file_bug` / `ux_improvement` / `spec_check` / `note_only`）へトリアージする。
   - `file_bug` はシナリオ ID・対象原典 ID・再現手順・期待結果／実際結果・証跡（ログ／スクリーンショット／対象コミット SHA）を添えて不具合 Issue を起票する。
   - 確定済み原典（`設計/原典/`）への矛盾や解釈変更が必要と判断された場合は、直接原典を編集せず `設計/原典_draft/` へ RFC を出力して人間の承認を仰ぐ。

## 5. シナリオ件数サマリ

> **運用基準・欠番方針**: 単体・結合・GUI 自動テスト（`自動参照`）のみの旧 **77 件** は、実機 E2E 進捗の正確な可視化とレポートノイズ低減のため各シナリオファイルから分離し、[トレーサビリティマトリクス](トレーサビリティマトリクス.md) の `ENV-AUTO` 担保先へ集約しました（全 **158 件 → 81 件**）。既存ドキュメント・実行ログ・Issue からの参照ズレを防ぐため、残存する `ST-<AREA>-<NNN>` / `ST-E2E-<NNN>` の ID は **振り直さず欠番扱い** とします。

| ファイル | 対象領域 | シナリオ数 | 分離済 (`自動参照` のみ) |
| :--- | :--- | :---: | :---: |
| [シナリオ_APP_DOM_RULE.md](シナリオ_APP_DOM_RULE.md) | `APP` (14) / `DOM` (1) / `RULE` (2) | 17 | 21 |
| [シナリオ_MCP.md](シナリオ_MCP.md) | `MCP` | 3 | 23 |
| [シナリオ_PLAY.md](シナリオ_PLAY.md) | `PLAY` | 20 | 9 |
| [シナリオ_ENG_AUD.md](シナリオ_ENG_AUD.md) | `ENG` (5) / `AUD` (10) | 15 | 12 |
| [シナリオ_COACH.md](シナリオ_COACH.md) | `COACH` | 15 | 11 |
| [シナリオ_横断・複合・回帰.md](シナリオ_横断・複合・回帰.md) | `E2E`（横断・複合・回帰） | 11 | 1 |
| **合計** | **全 8 領域 + 横断・回帰** | **81** | **77** |
