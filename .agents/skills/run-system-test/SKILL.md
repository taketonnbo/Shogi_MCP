---
name: run-system-test
description: Windows-MCP を用いて Shogi_MCP の実画面システムテストを安全かつ再現可能に一貫実行するスキル。事前チェック・DisplayInventory 固定・%APPDATA%\Shogi_MCP および QSettings の排他ロック付き退避・フィクスチャ生成・App 起動・対象ウィンドウ限定操作・原寸 PNG エビデンス保存・observations/notes 構造化記録・Teardown/Restore 完全復元・report.md 自動生成・ユーザー確認付き 4 分類トリアージ／Issue 起票連携までを標準化する。
---

# Windows-MCP システムテスト実行スキル (run-system-test)

本スキルは、Windows 実環境上で `windows-mcp` と AI エージェントを用いて **Shogi_MCP** の実画面システムテストを **準備 → 退避・起動 → 安全操作・エビデンス保存 → 気づき/備考記録 → プロセス回収・環境復元 → レポート自動生成 → トリアージ・起票連携** まで一貫実行するための標準手順を定義します。

本スキルを実行する際は、以下の正本ドキュメントおよび連携ツールを必ず遵守してください：
- **システムテスト仕様**: [設計/テスト/index.md](../../../設計/テスト/index.md)（全 8 領域・81 シナリオ、環境区分、`results.json` 規約、手動／CI 切り出し方針。単体・結合テストのみの 77 件はトレーサビリティマトリクス側へ集約済み）、[トレーサビリティマトリクス](../../../設計/テスト/トレーサビリティマトリクス.md)
- **連携ツール**: [scripts/system_test_env.ps1](../../../scripts/system_test_env.ps1)、[scripts/generate_system_test_report.py](../../../scripts/generate_system_test_report.py)
- **連携スキル**: [generate-detailed-issue](../generate-detailed-issue/SKILL.md)、[distill-canon](../distill-canon/SKILL.md)
- **関連ルール**: [cldd_rules.md](../../rules/cldd_rules.md)（原典保護）、[cldd_issue_pr_rules.md](../../rules/cldd_issue_pr_rules.md)（Issue 5 セクション・重要度 4 段階・`gh` UTF-8 規約）、[project_rules.md](../../rules/project_rules.md)

---

## 全体フロー

```mermaid
flowchart TD
    P0["Phase 0: 事前チェック・DisplayInventory 固定・退避・起動"] --> P1["Phase 1: 対象ウィンドウ限定操作・シナリオ実行・原寸 PNG 保存"]
    P1 --> P2["Phase 2: observations / notes 構造化記録"]
    P2 --> P3["Phase 3: Teardown 復元・孤立プロセス回収・report.md 自動生成"]
    P1 -.->|異常中断・エラー時| REC["緊急リカバリ: Teardown / Restore で完全復元"]
    REC --> P3
    P3 --> P4["Phase 4: ユーザー確認付き 4 分類トリアージ・Issue 起票連携"]
```

---

## 最重要ガードレール（絶対違反禁止）

1. **操作対象の厳格限定**:
   - `windows-mcp`（`Click` / `Type` / `Shortcut` / `Scroll` / `Move` 等）の操作対象は **`Shogi_MCP` メインウィンドウ（`ShogiMainWindow`）およびその子ダイアログのみ** に厳格限定する。
     - 対象子ダイアログ: `AudioSettingsDialog` / `AvatarCropDialog` / `CustomPersonaDialog` / `KifIoDialog` / `McpConnectionDialog` / `NewGameDialog` / `PersonaProfileDialog` / `PromotionDialog` / `ReviewSetupDialog` / `ReviewSummaryDialog`
   - 他アプリケーション、タスクバー、OS システム設定、ブラウザ、エクスプローラー上のユーザー個人フォルダ等への操作は一切禁止する。
2. **`%APPDATA%\Shogi_MCP\` および `QSettings` 退避なしの実画面テスト禁止**:
   - 必ず `scripts/system_test_env.ps1 -Action Setup` で `%APPDATA%\Shogi_MCP\`（`engine_settings.json` / `coaching_settings.json` / `audio_settings.json` / `persona_settings.json` / `history/` / カスタム画像等）および `QSettings("Shogi_MCP", "Shogi_MCP")`（`HKCU:\Software\Shogi_MCP\Shogi_MCP`）を退避してから起動する。
   - 正常終了・途中エラー・異常中断を問わず、必ず `-Action Teardown`（ロック破損・異常中断時は `-Action Restore`）で SHA-256 一致による完全復元・ロック解放を完了する。
3. **並列デスクトップ衝突の防止（単一デスクトップ直列実行）**:
   - 複数の AI エージェント（Helium / Neon 等）による同時操作は、マウス・フォーカス・内蔵 MCP ポート `127.0.0.1:8765`・`%APPDATA%\Shogi_MCP\`・`QSettings` の競合を引き起こす。
   - **必ず `active_env.lock.json` の排他ロック下で単一デスクトップ直列実行** し、ロック存在時は二重 `Setup` を絶対に行わない。
4. **ユーザー既存ファイル非破壊**:
   - `.kif` 読込・検証シナリオでは自動生成フィクスチャ（`.agent_logs/system_tests/fixtures/`）のみを使用し、ユーザーの既存棋譜・画像フォルダを一切参照・変更しない。
5. **確定済み原典の読み取り専用保護**:
   - `設計/原典/` 配下は参照のみとし、本スキル実行中に一切編集しない。
6. **実行ログ・エビデンスの Git 非コミット**:
   - 実行結果・原寸 PNG・ログ・フィクスチャはすべて `.gitignore` 対象の `.agent_logs/system_tests/` 配下へ保存し、Git へコミットしない。
7. **無差別自動起票の禁止**:
   - `FAIL` や気づき項目は独断で一括起票せず、必ずユーザー確認のうえ 4 分類（`file_bug` / `ux_improvement` / `spec_check` / `note_only`）へトリアージする。

---

## Windows MCP 実行不可・手動／CI 切り出し項目

以下は `windows-mcp` での安定検証が困難、または OS 環境変更により MCP セッション自体を切断する危険があるため、**自動実画面テスト対象から除外し、手動確認または CI / Windows Sandbox へ切り出す**。レポート出力時は `manual_items[]` として明示し、勝手に `PASS` 扱いしてはならない。

| カテゴリ | 対象例 / シナリオ ID | 切り出し理由 | 委譲先 |
| :--- | :--- | :--- | :--- |
| **音声聴感** | BGM フェード、9 種 SE、TTS 読み上げ／ダッキング（`ST-AUD-001`〜`004`, `008` 等） | スクリーンショット・UI ツリーから音量バランス・途切れ・音質を判定不能 | `ENV-DEV-WIN` 人間試聴 |
| **王手カットイン同期** | 約 1.15 秒の演出と SE 同期・クリック透過体感（`ST-AUD-009`） | 短時間アニメーションと SE 発音タイミング・透過体感がキャプチャ間隔に非適合 | `ENV-DEV-WIN` 人間目視・試聴 |
| **日本語 IME 変換確定** | 変換中 `Enter` と送信確定 `Enter` の区別（`ST-PLAY-006`） | `Type` ツールは IME 未確定文字列の変換候補操作を正確に再現できない | `ENV-DEV-WIN` 人間キーボード操作 |
| **ドラッグ＆ドロップ** | `.kif` ファイル等のウィンドウ D&D（`ST-PLAY-014`） | 外部エクスプローラーからの D&D は操作対象限定ルールに抵触し、イベント再現も不安定 | `ENV-DEV-WIN` 人間マウス操作 |
| **PC 全体ネットワーク遮断** | オフライン時のエンジン・音声・MCP 挙動 | PC 全体の通信切断は `windows-mcp` / エージェントのセッション自体を切断する危険がある | `ENV-DEV-WIN` 人間手動（またはプロセス単位遮断） |
| **高 DPI 変更** | Windows 表示スケール `125%` / `150%` 変更確認 | OS 表示設定変更は全ウィンドウ・座標系を変化させ操作対象限定ルールに抵触する | `ENV-DEV-WIN` 人間設定切替 |
| **クリーン Windows 導入 6 項目** | `ST-APP-001`, `ST-APP-002`, `ST-APP-003`, `ST-APP-004`, `ST-ENG-001`, `ST-E2E-012`（`要配布実機`） | Python / Rust 未導入のクリーン環境・インストーラー導入／削除・ライセンス同梱の検証が必要 | CI `installer.yml` / Windows Sandbox |

---

## ワークフロー手順

### Phase 0: 事前チェック・環境退避・起動

1. **実行対象シナリオの確定**:
   - [設計/テスト/index.md](../../../設計/テスト/index.md) および対象領域のシナリオファイルを確認し、今回実行するシナリオ ID 一覧・関連原典 ID（`CN-*`）を確定する。
   - 上記「Windows MCP 実行不可・手動／CI 切り出し項目」に該当するシナリオは実行対象から分離し、`results.json` の `manual_items[]` へ記録する。
2. **`windows-mcp` 接続確認とディスプレイ構成の固定**:
   - `windows-mcp` の `DisplayInventory` を実行し、接続確認および各ディスプレイの `index`、デバイス名、解像度、DPI スケールを取得する。
   - 対象ディスプレイの 0 始まりインデックス（例: `display=[0]`）を固定し、`results.json` の `environment.display` 用に `name` / `resolution` / `dpi_scale` を控える。
3. **既存退避ロック・プロセス・ポート `8765` の確認**:
   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\system_test_env.ps1 -Action Status -Json
   ```
   - `locked: true` または `lock_corrupted: true` の場合、二重退避・競合衝突を防ぐため **絶対に `Setup` を実行せず**、先に `-Action Restore -Json`（または実行元が終了済みなら `-Action Teardown -Json`）で安全復旧する。
   - `running_process_pids` が空でない、または `port_in_use: true`（既定ポート `8765` 使用中）の場合、他セッション稼働または孤立プロセスの可能性があるため、ユーザー確認または安全なプロセス回収後に次へ進む。
4. **環境退避・フィクスチャ生成（`-SkipLaunch` で 2 ステップ起動）**:
   - `<RunId>` を `yyyyMMdd_HHmmss` 形式で決定し、`-SkipLaunch` を付けて `Setup` を実行する（`%APPDATA%\Shogi_MCP\`・`QSettings` の SHA-256 付き退避、クリーン設定準備、`.kif` フィクスチャ生成）。
   ```powershell
   $runId = Get-Date -Format "yyyyMMdd_HHmmss"
   powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\system_test_env.ps1 `
     -Action Setup -RunId $runId -GenerateFixtures -SkipLaunch -Json
   ```
   - 返却 JSON の `ok: true`、`run_dir`、`evidence_dir`、`test_log_dir`、`fixtures_dir`、`exe_path`（および `launched_pid: 0`）を確認する。
5. **`windows-mcp` の `App` ツールでアプリを起動**:
   - 返却された `exe_path`（既定: `.venv\Scripts\shogi-mcp.exe`）またはビルド済みバイナリを用いて、`App(mode="launch_executable")` で起動する：
   ```text
   App(mode="launch_executable", executable="<exe_path>", cwd="<repo_root>")
   ```
   - **理由**: `run_command` 経由で起動すると、コマンド終了時のジョブオブジェクト終了に巻き込まれてアプリが自動終了するため、`App(mode="launch_executable")` を使用する。
   - 起動後、内蔵 MCP サーバ（`http://127.0.0.1:8765/mcp`）の待ち受けおよび `ShogiMainWindow` の表示を `Snapshot` で確認する。

---

### Phase 1: 対象ウィンドウ限定操作・シナリオ実行・原寸 PNG 保存

1. **操作前のフォーカス確認（`Snapshot` 優先）**:
   - 操作前に必ず `windows-mcp` の `Snapshot(display=[<index>], use_ui_tree=True, use_vision=True)` を実行し、フォーカスウィンドウが **`Shogi_MCP` またはその許可済み子ダイアログであること** を確認する。
   - フォーカスが他アプリへ移っている場合は他アプリを操作せず、`Shogi_MCP` ウィンドウのみをアクティブ化する（見当たらない場合は `BLOCKED` として中断し Phase 3 へ移る）。
2. **シナリオ手順の実行と状態確認**:
   - 対象シナリオの操作手順に従って 1 ステップずつ操作し、都度 `Snapshot` で期待変化・フリーズ有無・レイアウト崩れ有無を確認する。
   - `.kif` 読込テストでは必ず `.agent_logs/system_tests/fixtures/` 配下の固定フィクスチャ（`valid_utf8_nobom.kif`, `valid_utf8_bom.kif`, `valid_shift_jis.kif`, `invalid_nifu.kif`, `invalid_handicap.kif`, `invalid_empty.kif`, `invalid_oversize.kif`）のみを使用する。
3. **原寸 PNG エビデンスの取得・保存**:
   - 各撮影ポイントで `Screenshot(display=[<index>], use_annotation=False)` を用いてクリーンな画面を撮影し、`.agent_logs/system_tests/<RunId>/evidence/` 配下へ原寸 PNG として保存する。
   - ファイル名規則: `ST-<AREA>-NNN_<2桁連番>_<簡潔な説明>.png`（例: `ST-PLAY-001_01_initial_board.png`）。
   - `results.json` には `<RunId>/` からの相対パス（`evidence/ST-PLAY-001_01_initial_board.png`）を記録する。
   - **高解像度目視確認の推奨**: 小さな駒文字・バッジ・ボタン状態・ダイアログ文言の誤認を防ぐため、保存した PNG を `read_file` で確認する際は `ImageOptions.MediaResolution: "high"` の使用を推奨する。
4. **合否判定**:
   - `PASS`: 全手順が期待通りに完了し、フリーズ・レイアウト崩れ・想定外の異常ログがない。
   - `FAIL`: 機能不具合、クラッシュ、表示崩れ、想定外の `ERROR` / `CRITICAL` / `Traceback` を確認（`failure_reason` に具体的原因を必須記載）。
   - `BLOCKED`: MCP 接続断、前提シナリオの致命的失敗、実行環境制約で完遂不能（`failure_reason` に理由を必須記載）。
   - `SKIP`: 手動／CI 切り出し等で明示的にスキップしたシナリオ。

---

### Phase 2: 気づき・備考（Observations / Notes）の構造化記録

合否が **`PASS` であっても**、操作中に観察した違和感・表示崩れ・仕様確認点・体感遅延・テスト基盤改善点を `results.json` へ構造化記録する。

1. **記録先**:
   - シナリオ固有: `scenarios[].observations[]`（構造化配列）および簡易メモ `scenarios[].notes`（文字列または文字列配列）。
   - 実行全体・横断: `run_observations[]`。
   - 同一内容の二重計上を防ぐため、`observations[]` へ詳細を記録した場合は `notes` を `null` にすることを推奨する。
2. **`observations[]` のスキーマ**:

| フィールド | 必須 | 許容値 / 内容 |
| :--- | :---: | :--- |
| `category` | 必須 | `bug_candidate` / `ui_ux` / `spec_question` / `performance` / `test_infra` / `other` |
| `severity` | 必須 | `critical` / `high` / `medium` / `low` / `info` |
| `summary` | 必須 | 気づきの 1 行要約 |
| `detail` | 任意 | 補足詳細・再現メモ |
| `suggested_action` | 任意 | `file_bug` / `ux_improvement` / `spec_check` / `note_only` |
| `evidence_file` | 任意 | 関連 PNG の相対パス（なければ `null`） |

3. **`notes` 展開規約**:
   - `scenarios[].notes` に非空テキストを残した場合、`generate_system_test_report.py` が `category: "other"`, `severity: "info"`, `suggested_action: "note_only"` として横断一覧へ自動展開し、`observation_count` に計上する（同一シナリオ内で重複する `notes` や `observations[].summary` と完全一致する内容は自動除外）。
4. **`manual_items[]` のスキーマ（手動／CI 切り出し残項目）**:

| フィールド | 必須 | 記載内容 |
| :--- | :---: | :--- |
| `scenario_id` / `target` | 必須 | 対象シナリオ ID または観点名（例: `ST-PLAY-006`） |
| `category` | 任意 | 分類コード（例: `IME` / `音声聴感` / `要配布実機`） |
| `reason` | 必須 | `windows-mcp` から切り出した理由 |
| `delegated_to` | 必須 | 委譲先（例: `ENV-DEV-WIN 手動確認` / `CI installer.yml`） |

---

### Phase 3: 終了・プロセス回収・環境復元・レポート自動生成

> [!CAUTION]
> 正常終了・途中エラー・異常中断のいずれの場合でも、**必ず `Teardown`（失敗時は `Restore`）を実行して `%APPDATA%\Shogi_MCP\` および `QSettings` を完全復元し、孤立プロセス（`shogi-mcp` / `shogi-mcp-engine` / `shogi-mcp-bridge`）0 件とロック解放を確認すること**。

1. **通常終了（安全停止・孤立プロセス回収・ログ回収・SHA-256 復元・ロック解除）**:
   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\system_test_env.ps1 -Action Teardown -Json
   ```
   - 返却 JSON の以下を確認する：
     - `ok: true`、`lock_released: true`
     - `cleanup_summary.remaining_process_pids` が空（孤立プロセス 0 件）
     - `restored_targets` の全項目（`%APPDATA%\Shogi_MCP` および退避対象 `QSettings`）が `verified: true`
     - `log_summary`（`error_count`, `warning_count`, `traceback_count`, `errors_summary_file`）
2. **異常中断・ロック破損時の緊急リカバリ**:
   - `Teardown` が `LOCK_CORRUPTED` 等で失敗した場合は、直ちに以下を実行してバックアップマニフェストから復旧する（必要に応じ `-BackupDir "<パス>"` を明示）：
   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\system_test_env.ps1 -Action Restore -Json
   ```
   - 復旧後、`-Action Status -Json` で `locked: false` かつ `running_process_pids: []` を確認する。
3. **`results.json` の確定保存**:
   - `Teardown` 返却値の `log_summary` および `cleanup_summary` を反映し、`.agent_logs/system_tests/<RunId>/results.json` を UTF-8（BOM なし）で保存する。
   - **注意（現行アプリのファイルログ未出力）**: 現行の `src/shogi_mcp` にはファイルログ出力ハンドラ（`FileHandler` 等）が未実装のため、`App(mode="launch_executable")` で起動しただけでは `.log` ファイルが生成されず、`errors_summary.txt` の `error_count` / `traceback_count` が `0` になり得る。異常の有無は `Snapshot` / 原寸 PNG / アプリ内エラー表示・MCP 応答と併用して判定する。
   - **未完了時ガード**: `Teardown` / `Restore` は `restored_verified: false` または `orphan_count > 0` の場合、排他ロックを解放せず `ok: false`（終了コード `1`）を返すため、必ず原因解消後に再実行すること。
   - `error_count > 0` または `traceback_count > 0` の場合、該当シナリオの `error_count` と合否（想定外なら `FAIL`）を整合させる。
4. **`report.md` の自動生成**:
   ```powershell
   uv run python scripts/generate_system_test_report.py --run-dir ".agent_logs/system_tests/$runId"
   ```
   - `.agent_logs/system_tests/<RunId>/report.md` が生成され、実行サマリ・領域別カバレッジ・シナリオ一覧・気づき/備考横断一覧・異常ログ／孤立プロセス確認サマリ・手動切り出し残項目が出力されていることを確認する。

---

### Phase 4: ユーザー確認付き 4 分類トリアージ・Issue 起票連携

1. **レポート結果のユーザー報告**:
   - 生成された `.agent_logs/system_tests/<RunId>/report.md` のパスを提示し、以下を簡潔に報告する：
     - 合否サマリ（総数 / PASS / FAIL / BLOCKED / SKIP / 通過率 / 気づき件数）
     - `FAIL` / `BLOCKED` の詳細および異常ログ／孤立プロセス確認結果
     - 気づいた点・備考の一覧と 4 分類トリアージ案
     - 手動／CI 切り出し残項目（`manual_items[]`）
     - `%APPDATA%\Shogi_MCP\`・`QSettings` 復元（SHA-256 一致）およびロック解放完了の確認結果
2. **ユーザー確認後の 4 分類トリアージ・起票連携（無差別自動起票禁止）**:
   - 必ずユーザーへ起票対象・分類・優先度を確認してから実施する：
     - **`file_bug`**: [generate-detailed-issue](../generate-detailed-issue/SKILL.md) 準拠（5 セクション構成、シナリオ ID・原典 ID・4 段階重要度・再現手順・実行環境・エビデンス抜粋、`bug` ラベル、`gh` CLI は UTF-8 一時ファイル + `--body-file`）で不具合 Issue を起票する。
     - **`ux_improvement`**: `enhancement` ラベルで改善 Issue を起票する。
     - **`spec_check`**: 確定済み原典は直接編集せず、[distill-canon](../distill-canon/SKILL.md) による `設計/原典_draft/` への RFC 出力または `[検討・仕様策定]` Issue を作成する。
     - **`note_only`**: GitHub Issue は起票せず、`report.md` の記録をもって完了とする。
3. **修正後の回帰確認**:
   - 不具合修正 PR マージ後は、本スキルで該当シナリオを再実行し、`PASS`・異常ログ 0 件・孤立プロセス 0 件を確認する。
