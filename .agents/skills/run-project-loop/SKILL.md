---
name: run-project-loop
description: 確定済み原典（要件定義）完了後からプロジェクト完了まで、マイルストーン／Epic 分解・Issue 自動起票・Epic 単位の自律実装＆独立レビュー・自動マージ＆整理・中間校合・反復・最終全量校合レポート出力までを原則フルオートで一気通貫推進する最上位オーケストレーションスキル（Project-level Autonomous Loop）。
---

# プロジェクト自律実行スキル (run-project-loop)

このスキルは、**確定済み原典（Canon：To-Be）の作成が完了した段階から、システム全体の構築・検証・校合・完了までを原則フルオートで一気通貫に推進する** ための最上位オーケストレーション手順（**Project Loop**）を定義します。

CLDD の自律開発基盤は、以下の **3 階層自律ループ** で責務を分離しています：
1. **Project Loop（最上位・本スキル `run-project-loop`）**: 原典全 3 桁要件 ID の追跡・ロードマップ策定・Epic/Issue 自動起票・Epic 完了後の自動マージ＆整理・中間／最終校合・プロジェクト完了判定
2. **Outer Loop（Epic 単位・[run-epic-loop](../run-epic-loop/SKILL.md)）**: 単一 Epic 配下の複数子 Issue の依存・並列制御・Epic 統合ブランチへの直列 Merge Queue・統合 PR 作成
3. **Inner Loop（Issue 単位・[run-dev-loop](../run-dev-loop/SKILL.md)）**: 専用ワークツリーでの実装・テスト・異本同期・`verify_loop.py --full`・PR 作成・独立レビュー収束

本スキルを実行する際は、必ず以下の前提ルール・設定・連携ツール／スキルを遵守してください：
- **必須ルール**: [cldd_loop_rules.md](../../rules/cldd_loop_rules.md)（特に Section 1・2・5・7・8）、[cldd_rules.md](../../rules/cldd_rules.md)（確定済み原典 Read-Only 権限分離・3 桁要件 ID・校合原則）
- **関連ルール**: [cldd_branch_rules.md](../../rules/cldd_branch_rules.md), [cldd_git_rules.md](../../rules/cldd_git_rules.md), [cldd_issue_pr_rules.md](../../rules/cldd_issue_pr_rules.md), `.agents/rules/project_rules.md`
- **設定の正本**: `cldd.yml`（`project.default_branch`, `spec.*`, `git.*`, `loop.*`, `gates.*`, `github.*`）
- **連携ツール**:
  - `.cldd/tools/project_tracker.py`（原典全要件 ID 抽出・GitHub 同期・校合結果反映・進捗永続化・完了判定）
  - `.cldd/tools/check_canon_guard.py`（原典保護・要件 ID 書式/重複・逆向きリンク・階層整合検証）
  - `.cldd/tools/epic_tracker.py`（Epic 配下の子 Issue 進捗・依存・並列スロット追跡）
  - `.cldd/tools/worktree_manager.py`（専用ワークツリー管理）
  - `.cldd/tools/sync_branch.py`（非破壊同期・コンフリクト検知）
  - `.cldd/tools/verify_loop.py`（全コア＋カスタムゲート一括検証）
- **連携スキル**: [run-epic-loop](../run-epic-loop/SKILL.md), [run-dev-loop](../run-dev-loop/SKILL.md), [generate-detailed-issue](../generate-detailed-issue/SKILL.md), [collate-specs](../collate-specs/SKILL.md), [sync-specs](../sync-specs/SKILL.md), [distill-canon](../distill-canon/SKILL.md), [review-pr](../review-pr/SKILL.md)（独立コンテキスト必須）, [address-pr-review](../address-pr-review/SKILL.md), [close-completed-issues](../close-completed-issues/SKILL.md), [cleanup-branches](../cleanup-branches/SKILL.md), [audit-loop-infra](../audit-loop-infra/SKILL.md)

---

## 全体フロー（3 階層自律ループ構成）

```mermaid
flowchart TD
    P0["Phase 0: 原典整合検証 (check_canon_guard.py --validate)<br/>原典インベントリ (project_tracker.py --scan-canon)<br/>ロードマップ策定 (グリーンフィールド時は M0 配置)"] --> P1["Phase 1: 次 Epic ＆ サブ Issue 自動起票<br/>(generate-detailed-issue・対象原典 ID・Sub-issues 紐づけ)"]
    P1 --> P2["Phase 2: Epic 自律実装・独立レビュー・統合マージ<br/>(Outer Loop: run-epic-loop → Inner Loop: run-dev-loop)"]
    P2 -->|安全停止条件に該当| HALT["安全停止: project_loop_state.json 保存<br/>ユーザーへエスカレーション"]
    P2 --> P3["Phase 3: Epic 統合検証・ベースブランチ統合 PR<br/>full_auto 時は CI 全合格後に自動マージ＆Issue/ブランチ整理<br/>(epic_manual_merge 時はユーザー承認待ち)"]
    P3 -->|epic_manual_merge| WAIT["ユーザー承認・手動マージ待ち"]
    WAIT -->|マージ確認後| P4
    P3 -->|full_auto マージ完了| P4["Phase 4: 中間校合 (独立コンテキストで collate-specs)<br/>project_tracker.py --record-collation 更新"]
    P4 -->|Missing / Diverged 検出| FIX["修復 Issue 自動起票・再反復"]
    FIX --> P1
    P4 -->|Extra 検出・原典改定要| RFC["仕様逸脱是正 or distill-canon RFC 出力 → 安全停止"]
    RFC --> HALT
    P4 -->|未カバー要件あり| P1
    P4 -->|全要件 verified ＆ オープン必須 Issue 0件| P5["Phase 5: プロジェクト完了判定<br/>最新ベースで verify_loop.py --full ＆ CI 全合格<br/>最終全量校合レポート出力"]
```

---

## 原則フルオートにおける安全停止・エスカレーション基準（必須ガードレール）

本スキルは原則フルオートで Phase 0 〜 Phase 5 を連続実行し、通常の開発・レビュー・統合・校合サイクルではユーザー確認待ちで停止しません。
ただし、以下の **4 つの安全停止条件** のいずれかに該当した時点でのみ **直ちにループを安全停止** し、`<git.log_dir>/project_loop_state.json` へ最新状態を保存（該当要件があれば `--mark-blocked` で理由を記録）したうえで、論点・影響範囲・推奨選択肢を添えてユーザーへエスカレーションします。

| # | 停止カテゴリ | 具体的な該当条件 | 停止時の必須アクション |
| :-: | :--- | :--- | :--- |
| **1** | **原典（Canon）の改定・解釈確定が必要** | 原典内の矛盾・解釈の曖昧さ・仕様追加や、校合で正当な `Extra`（未定義挙動）の原典逆輸入が必要になった | **確定済み原典（`spec.canon_dir`）は絶対に直接編集しない（Read-Only 厳守）**。[distill-canon](../distill-canon/SKILL.md) で `spec.canon_draft_dir` へ改定 RFC を出力し、`--mark-blocked` を記録してユーザー承認・確定を仰ぐ |
| **2** | **破壊的・不可逆・外部課金／認証情報・重大ライセンスリスク判断が必要** | 本番環境デプロイ、既存データの不可逆削除・マイグレーション、外部 API キー／シークレット設定、課金リソース作成、重大なライセンス違反リスクを伴う依存導入が必要になった | 操作を実行せず直前で停止し、リスク・代替案・必要な権限／設定手順を提示して承認を求める |
| **3** | **回復不能な失敗・上限到達** | 同一原因の連続失敗（`loop.max_consecutive_same_failure` 回）、Epic 内の回復不能 `blocked` 蓄積（2 件以上）、CI／ネットワーク／外部ツール障害による継続不能、または安全上限サイクル到達 | 失敗ログ・`project_loop_state.json`・直前の安定コミットを保全し、原因仮説と復旧案を報告する |
| **4** | **Verifier 保護違反の検知** | テスト改ざん、アサーション弱体化、`cldd.yml` ゲートや `.cldd/tools/` の無断緩和、確定済み原典の無断改変を検知した | 即時停止し、違反箇所とロールバック状況を報告する（[cldd_loop_rules.md](../../rules/cldd_loop_rules.md) Section 2 厳守） |

---

## ワークフロー手順

### Phase 0: 事前検証・原典インベントリ・全体ロードマップ策定

1. **設定・前提およびレジューム確認**:
   - リポジトリルートの `cldd.yml`（`project.default_branch`, `spec.*`, `git.log_dir`, `loop.*`, `gates.*`, `github.*`）と `.agents/rules/project_rules.md` を読み込みます。
   - 親リポジトリの作業ツリー競合確認（`git status -sb`・`git worktree list`）を実施します。
   - `<git.log_dir>/project_loop_state.json` が既に存在する場合は **途中再開（レジューム）** として扱い、`python .cldd/tools/project_tracker.py --sync-github --next` で現在の進捗・`blocked`・未完了 Epic を確認してから該当フェーズへ直接復帰します。
2. **確定済み原典の整合検証（必須ゲート）**:
   ```bash
   python .cldd/tools/check_canon_guard.py --validate
   ```
   - 要件 ID 書式違反・重複 ID・逆向きリンク（原典 → 異本）・フォルダ階層違反が 1 件でも存在する場合は **安全停止基準 1** に従い、確定済み原典を直接修正せずエラー一覧をユーザーへ報告して修正・確定を依頼します。
3. **原典インベントリとライブ同期**:
   ```bash
   python .cldd/tools/project_tracker.py --scan-canon --sync-github --status
   ```
   - 確定済み原典から全 3 桁要件 ID（`CN-<AREA>-NNN` / `CN-<AREA>-INV-NNN`）を抽出し、`<git.log_dir>/project_loop_state.json` へ初期スナップショットを永続化します。
   - 要件 ID が 0 件の場合は安全停止し、原典の作成・確定をユーザーへ依頼します。
4. **全体ロードマップ（マイルストーン／Epic 計画）の策定**:
   - 抽出した全要件 ID・共通原典（憲法・ドメインルール）・技術スタック方針・領域間の依存関係を整理し、全要件を漏れなくカバーするマイルストーン／Epic 群へ分解します：
     - **M0（グリーンフィールド時・必須先頭配置）**: コードベースが空またはビルド／テスト基盤が未構築の場合、プロジェクト初期スキャフォールディング・ディレクトリ構成・テスト基盤・リンタ構築・**`cldd.yml` の `gates.custom`（ビルド・Lint・テストゲート）有効化** を行う M0 Epic を先頭に配置します。
     - **M1（基盤・コア／ドメイン層）**: 共通モデル・永続化・認証／設定等の土台となる領域群
     - **M2（主要機能群）**: 領域コード `<AREA>` ごとに独立性・非競合性を考慮した機能 Epic 群
     - **M3（横断統合・仕上げ・非機能強化）**: 複数領域を跨ぐ連携・エラー処理・ドキュメント／異本整合の総仕上げ

---

### Phase 1: 次 Epic および配下サブ Issue の自動起票

1. 次に着手すべき対象を機械確認します：
   ```bash
   python .cldd/tools/project_tracker.py --next --json
   ```
2. 対象マイルストーン（または Phase 4 で検出された修復対象群）について、[generate-detailed-issue](../generate-detailed-issue/SKILL.md) の規約（5 セクション必須構成・適切なラベル・UTF-8 一時ファイル＋`--body-file` による文字化け防止）に従って以下を自動起票します：
   - **Epic Issue**: マイルストーン全体の目的、**対象原典要件 ID 一覧（`CN-<AREA>-NNN` 等）**、子 Issue 一覧表（順序・依存・並列グループ・対象ファイル境界）、完了基準を明記する。
   - **配下サブ Issue 群**:
     - 各サブ Issue の本文に **担当する原典要件 ID** を明記する（`project_tracker.py --sync-github` が自動トレースできるようにするため）。
     - 同一順序グループ内の並列サブ Issue は変更対象ファイルが競合しないよう責務を分離する（ホットスポットファイルは直列化）。
     - 起票した全サブ Issue を GitHub Sub-issues API で親 Epic Issue へ紐づけ、親 Epic 本文の子 Issue 一覧・チェックリストへ反映する。
3. 起票完了後、トラッカーを同期して全対象要件が `planned` になったことを確認します：
   ```bash
   python .cldd/tools/project_tracker.py --sync-github --status
   ```

---

### Phase 2: Epic 単位の自律実装・独立レビュー・統合マージ

1. 起票した Epic Issue に対して [run-epic-loop](../run-epic-loop/SKILL.md)（Outer Loop）を実行します：
   - Phase 0: 親リポジトリ非干渉で Epic 統合ブランチ（`epic/<Epic番号>-<説明>`）を作成・Push し、`epic_tracker.py` を初期化。
   - Phase 1〜3: 全サブ Issue を最大 `loop.max_parallel` 並列で専用ワークツリー（`<worktree_dir>/issue-<子Issue番号>`）へディスパッチし、[run-dev-loop](../run-dev-loop/SKILL.md)（実装・テスト・異本同期・`verify_loop.py --full`・分割コミット・PR 作成）→ **独立コンテキストによる [review-pr](../review-pr/SKILL.md)** → [address-pr-review](../address-pr-review/SKILL.md) → 再レビュー収束 → Epic 統合ブランチへ 1 件ずつ直列マージ（ローカル Merge Queue）を完遂させる。
2. 進行中に安全停止基準（`blocked` 2 件以上蓄積、原典改定判断、破壊的判断、Verifier 保護違反等）に該当した場合は、直ちに該当要件へ記録して安全停止します：
   ```bash
   python .cldd/tools/project_tracker.py --mark-blocked <REQ_ID> --reason "<停止理由>"
   ```

---

### Phase 3: Epic 統合検証・ベースブランチへの自動マージ＆整理

1. 全サブ Issue が Epic 統合ブランチへマージ完了した後、[run-epic-loop](../run-epic-loop/SKILL.md) の Phase 4 に従い、一時統合ワークツリー（`<worktree_dir>/epic-<Epic番号>`）上で以下を実施します：
   - 最新の `origin/<default_branch>` を `.cldd/tools/sync_branch.py --base "<default_branch>" --json` で非破壊同期する。
   - `python .cldd/tools/verify_loop.py --full --base "<default_branch>" --prefer-origin-base --json-out ".agent_logs/verify_epic_final.json"` で全コア＋カスタムゲートの合格（終了コード `0`）を確認する。
   - 統合ブランチを Push し、一時ワークツリーを削除したうえで、`<default_branch>` 向けの統合 PR を作成する。
   - 統合 PR に対しても独立コンテキストでの確認および GitHub CI 全チェックの合格を待機・確認する。
2. **`cldd.yml` の `loop.autonomous_mode` に従ったマージ制御**:
   - **`autonomous_mode == "full_auto"` の場合（本スキルにおけるフルオート標準）**:
     1. 統合 PR について **① 全子 Issue 統合マージ済み、② 独立レビュー収束済み（未解決スレッド 0 件・CHANGES_REQUESTED なし）、③ `verify_loop.py --full` 合格、④ GitHub CI 全必須チェック合格、⑤ マージコンフリクトなし** をすべて機械確認する。
     2. `github.merge_strategy`（`merge` / `squash` / `rebase`）に従って統合 PR を `<default_branch>` へ自動マージする（`gh pr merge <PR番号> --<merge_strategy>`、ワークツリー残留事故を防ぐため `--delete-branch` は使わず後続ステップで整理）。
     3. [close-completed-issues](../close-completed-issues/SKILL.md) を実行して完了済みサブ Issue・Epic Issue のクローズ／進捗更新を行う。
     4. [cleanup-branches](../cleanup-branches/SKILL.md) を実行してマージ済み作業ブランチ・Epic 統合ブランチを削除し、ローカルの `<default_branch>` を非破壊最新化する。
   - **`autonomous_mode == "epic_manual_merge"` の場合**:
     - 自動マージは禁止とし、統合 PR URL・検証結果・完了サマリを提示してユーザーの確認・手動マージを待ちます。ユーザーがマージを完了した後に Phase 4 へ進みます。

---

### Phase 4: 中間校合（`collate-specs`）＆次サイクル反復判定

Epic の `<default_branch>` マージ直後に、実コード・異本（As-Is）が確定済み原典（To-Be）を満たしているかを独立コンテキストで検証します。

1. **対象領域の校合実行**:
   - 今回の Epic が対象とした領域 `<AREA>` について、[collate-specs](../collate-specs/SKILL.md) の 3 フェーズ（Phase 1: [sync-specs](../sync-specs/SKILL.md) による As-Is 同期 → Phase 2: **実装履歴を引き継がない独立コンテキスト** による全 3 桁要件 ID 突合・4 分類判定 → Phase 3: 原因層切り分け）を実行します。
   - ※ Phase 1 で異本（As-Is）の同期更新が発生した場合は、小さな同期 PR（または次サイクル冒頭）として `<default_branch>` に反映したうえで Phase 2 の結果を確定します。
2. **校合結果の構造化 JSON 出力と `project_tracker.py` 反映**:
   - 独立コンテキストの校合結果を `<git.log_dir>/collation_<AREA>.json` へ保存します：
     ```json
     {
       "source": "collate-specs:<AREA>",
       "results": [
         {"id": "CN-<AREA>-001", "verdict": "Matched", "detail": "異本と原典が完全一致"},
         {"id": "CN-<AREA>-002", "verdict": "Diverged", "detail": "境界値時のエラー応答が原典と不一致"},
         {"id": "CN-<AREA>-003", "verdict": "Missing", "detail": "該当機能が未実装"}
       ],
       "extra": [
         {"id": "UNDOC-01", "area": "<AREA>", "title": "未定義の自動補完挙動", "detail": "原典粒度3試験YES"}
       ]
     }
     ```
   - トラッカーへ反映し、GitHub 状態とも同期します：
     ```bash
     python .cldd/tools/project_tracker.py \
       --record-collation ".agent_logs/collation_<AREA>.json" \
       --sync-github \
       --next
     ```
3. **結果に応じた次サイクル分岐**:
   - **`Missing` / `Diverged` が検出された場合**:
     - 検出された要件 ID ごとに原典（To-Be）・異本（As-Is）・差分根拠を明記した修復 Issue（または修復 Epic）を自動起票し、**Phase 1（または Phase 2）へ反復** します。
   - **`Extra`（未定義挙動）が検出された場合**:
     - 明確な仕様逸脱（または Out of Scope 混入）であれば是正用 Issue を自動起票して反復します。
     - 原典への逆輸入・原典改定が必要と判断される場合は、**確定済み原典を直接編集せず** [distill-canon](../distill-canon/SKILL.md) で `spec.canon_draft_dir` へ RFC ドラフトを出力し、**安全停止基準 1** に従いユーザー判断を仰ぎます。
     - **RFC 昇格（または却下）後の再開時チェック（[distill-canon](../distill-canon/SKILL.md) Step 6 準拠）**:
       1. 人間の明示承認を経て `spec.canon_dir` へ昇格（または却下）されたことを確認する（未承認段階で `check_canon_guard.py --allow-canon-edit` を自己判断使用しないこと）
       2. `spec.canon_draft_dir` 配下の対象一時ドラフト／RFC ファイルが削除されていることを確認する
       3. 新規確定要件 ID（`CN-<AREA>-NNN` / `CN-<AREA>-INV-NNN`）がある場合は対応する異本仕様書へアンカーを反映し、`python .cldd/tools/check_spec_sync.py --validate` および `python .cldd/tools/check_canon_guard.py --validate` を実行する
       4. 昇格元の RFC 検討用子 Issue が存在する場合は、クローズおよび親 Epic の進捗更新を確認してから `--clear-blocked <REQ_ID>`（Epic トラッカー側の子 Issue 解除は `epic_tracker.py --epic <Epic番号> --unblock <子Issue番号>`）／再校合へ進む
   - **未カバー要件（`unplanned` / `planned` / `in_progress` / `implemented`）が残存している場合**:
     - **Phase 1 へ戻り**、次のマイルストーン／Epic の起票と実行を継続します。
   - **全原典要件が `verified` に到達した場合**:
     - **Phase 5** へ進みます。

---

### Phase 5: プロジェクト完了判定＆最終全量校合レポート出力

1. **機械的な完了条件チェック**:
   ```bash
   python .cldd/tools/project_tracker.py --sync-github --status --json
   ```
   以下の **全条件** を満たしていることを確認します：
   - [ ] `summary.total > 0` かつ `summary.verified == summary.total`（原典の全 3 桁要件 ID が独立校合で `Matched` / `verified`）
   - [ ] `summary.collation_missing == 0` かつ `summary.collation_diverged == 0`
   - [ ] `summary.extra_findings_count == 0`（未解決の未定義挙動 0 件）
   - [ ] `summary.blocked == 0`
   - [ ] `summary.open_required_issues_count == 0`（オープンな必須 Issue 0 件）
   - [ ] `summary.project_completed == true`
   - [ ] `spec.canon_draft_dir` に未処理の昇格済み一時ドラフト／RFC が残留していないこと（却下待ち・保留ドラフトは残置可）
2. **最終全量検証と原典保護・CI 確認**:
   - 最新の `<default_branch>` 状態（必要時は一時ワークツリー上）で以下を実行し、すべて終了コード `0` および GitHub CI 全チェック合格を確認します：
     ```bash
     python .cldd/tools/check_canon_guard.py --validate
     python .cldd/tools/verify_loop.py --full --base "<default_branch>" --prefer-origin-base --json-out ".agent_logs/verify_project_final.json"
     ```
   - 残留ワークツリーがないことを `python .cldd/tools/worktree_manager.py list --json` で確認します。
3. **最終全量校合レポートの出力**:
   - 以下の構成でプロジェクト完了レポートをユーザーへ提示します：
     1. **プロジェクト完了サマリ**: 総要件数・`verified` 達成率（100%）・実行サイクル数・完了した全マイルストーン／Epic／PR 一覧
     2. **全要件トレースマトリクス**: 全 `CN-<AREA>-NNN` / `CN-<AREA>-INV-NNN` の最終ステータス・関連 Issue/PR・最終校合根拠
     3. **検証証跡**: `check_canon_guard.py --validate`・`verify_loop.py --full`・GitHub CI 全チェック結果
     4. **残存観察事項・基盤改善候補（任意）**: [cldd_loop_rules.md](../../rules/cldd_loop_rules.md) Section 6 に従い足切り・重複確認した改善候補（`要確認` ステータス・推奨度・見送り時影響 1 行）および定期棚卸し（[audit-loop-infra](../audit-loop-infra/SKILL.md)）の案内

---

## セッション中断・再開（レジューム）手順

セッション上限・ツール障害・安全停止などで中断した場合も、状態は `<git.log_dir>/project_loop_state.json` に原子的に永続化されています。再開時は以下の手順で中断箇所から途切れなく復帰します：

1. `python .cldd/tools/project_tracker.py --sync-github --status` で現在の全要件ステータス・`blocked` 要件・未完了 Issue を確認する。
2. ユーザー判断で解消された `blocked` 要件があれば解除する（原典改定 RFC を経て昇格・却下した場合は、先に Phase 4 の「RFC 昇格（または却下）後の再開時チェック」＝[distill-canon](../distill-canon/SKILL.md) Step 6 を完了しておくこと）：
   ```bash
   python .cldd/tools/project_tracker.py --clear-blocked <REQ_ID>
   ```
3. `python .cldd/tools/project_tracker.py --next` の `primary_action` に従って該当フェーズ（`plan_next_epic` → Phase 1 / `continue_epic_loop` → Phase 2〜3 / `run_collation`・`create_fix_issues`・`resolve_extra_findings` → Phase 4 / `project_complete` → Phase 5）へ復帰する。

---

## 完了チェックリスト

- [ ] Phase 0 で `check_canon_guard.py --validate` 合格と `project_tracker.py --scan-canon` による全要件 ID 抽出を完了した
- [ ] グリーンフィールド時に M0 Epic でプロジェクト初期化・テスト基盤・`cldd.yml` `gates.custom` を先行整備した
- [ ] 全 Epic・サブ Issue を `generate-detailed-issue` 規約（対象原典 ID 明記・非競合並列グループ・Sub-issues 紐づけ）で起票し、`run-epic-loop` で自律実装・独立レビュー・統合マージを完遂した
- [ ] Phase 3 で `cldd.yml` の `loop.autonomous_mode` に従い（`full_auto` 時は CI 全合格確認後に自動マージ＋`close-completed-issues`＋`cleanup-branches`、`epic_manual_merge` 時はユーザー承認待ち）安全に統合した
- [ ] Phase 4 で独立コンテキストによる `collate-specs` と `project_tracker.py --record-collation` を実施し、`Missing` / `Diverged` をすべて修復した
- [ ] 全フェーズを通じて確定済み原典（`spec.canon_dir`）の Read-Only 保護・Verifier 保護・4 つの安全停止基準を厳守した
- [ ] Phase 5 で全原典要件 `verified`・未解決 `Extra` 0 件・オープン必須 Issue 0 件・最新 `<default_branch>` での `verify_loop.py --full` ＆ CI 全合格を確認し、最終全量校合レポートを出力した
