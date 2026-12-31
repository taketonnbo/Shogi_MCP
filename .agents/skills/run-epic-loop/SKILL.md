---
name: run-epic-loop
description: Epic Issue 配下の複数子 Issue を依存関係・並列グループに従って順次・並列に完遂させる外側ループ（Outer Loop）スキル。.cldd/tools/epic_tracker.py で進捗を追跡し、Inner Loop（run-dev-loop）・独立コンテキストでの PR レビュー（review-pr）・指摘対応（address-pr-review）を統括する。
---

# Epic 自律実行スキル (run-epic-loop)

このスキルは、**複数の子 Issue を束ねる Epic Issue 全体** を、単一 Issue 用の自律開発ループ（Inner Loop: [run-dev-loop](../run-dev-loop/SKILL.md)）を土台として安全かつ再現可能に完遂させるための **外側ループ（Outer Loop）** 手順を定義します。

本スキルを実行する際は、必ず以下の前提ルール・設定・連携ツール／スキルを遵守してください：
- **必須ルール**: [cldd_loop_rules.md](../../rules/cldd_loop_rules.md)（特に Section 4・5・6・7）
- **関連ルール**: [cldd_rules.md](../../rules/cldd_rules.md), [cldd_branch_rules.md](../../rules/cldd_branch_rules.md), [cldd_git_rules.md](../../rules/cldd_git_rules.md), [cldd_issue_pr_rules.md](../../rules/cldd_issue_pr_rules.md), `.agents/rules/project_rules.md`
- **設定の正本**: `cldd.yml`（`project.default_branch`, `loop.max_parallel`, `loop.autonomous_mode`, `github.merge_strategy`, `git.worktree_dir`, `git.log_dir`）
- **連携ツール**:
  - `.cldd/tools/epic_tracker.py`（進捗・依存・並列スロット追跡）
  - `.cldd/tools/worktree_manager.py`（専用ワークツリー管理・最大並列数制御）
  - `.cldd/tools/sync_branch.py`（非破壊同期・コンフリクト検知）
  - `.cldd/tools/verify_loop.py`（全コア＋カスタムゲート一括検証）
  - `.cldd/tools/check_canon_guard.py`（原典保護・整合検証）
- **連携スキル**: [run-dev-loop](../run-dev-loop/SKILL.md), [review-pr](../review-pr/SKILL.md)（独立コンテキスト必須）, [address-pr-review](../address-pr-review/SKILL.md), [generate-detailed-issue](../generate-detailed-issue/SKILL.md), [audit-loop-infra](../audit-loop-infra/SKILL.md)

---

## 全体フロー（2 階層ループ＋Epic 統合ブランチ構成）

```mermaid
flowchart TD
    P0["Phase 0: マルチセッション競合確認・Epic 統合ブランチ作成 (epic/<番号>-<説明>)<br/>epic_tracker.py 初期化・実行計画確定"] --> P1["Phase 1: 次タスク選定・専用ワークツリー作成<br/>(派生元: Epic 統合ブランチ)"]
    P1 -->|pending / implementing| INNER["Inner Loop: run-dev-loop (専用 worktree: issue-<番号>)<br/>base: Epic 統合ブランチ"]
    INNER -->|PR作成完了 (in_review)| P2["Phase 2: 独立エージェントによる PR レビュー (review-pr)"]
    P2 -->|指摘あり (fixing_review)| FIX["run-dev-loop Phase 5: address-pr-review + verify_loop.py --full --base <統合ブランチ>"]
    FIX -->|再レビュー依頼| P2
    P2 -->|指摘解消・承認| P3["Phase 3: Epic 統合ブランチへ直列マージ (Merge Queue・非破壊更新)・epic_tracker.py 再評価"]
    INNER -->|停止条件到達 (blocked)| BLK["blocked 記録・影響範囲切り分け"]
    BLK -->|blocked 2件以上| HALT["Outer Loop 一時停止・ユーザーへエスカレーション"]
    BLK -->|独立タスク継続可| P1
    P3 -->|未完了子 Issue あり| P1
    P3 -->|全子 Issue merged| P4["Phase 4: 一時 worktree (epic-<番号>) で origin/<default_branch> 同期 + verify_loop.py --full<br/>統合 PR 作成 (base: <default_branch>) → autonomous_mode に従い最終確認"]
```

---

## ワークフロー手順

### Phase 0: マルチセッション競合確認・Epic 統合ブランチ作成・初期化・実行計画確定

0. **マルチセッション競合確認ガード（Phase 0 着手時・セッション再開前に必須）**:
   - ワークツリー作成やブランチ操作の前に、親リポジトリの作業ツリー状態・マージ途中状態（`.git/MERGE_HEAD`）・既存ワークツリー一覧を確認します：
     ```bash
     git status -sb
     git worktree list
     ```
   - 親リポジトリに他ブランチの未コミット変更・`.git/MERGE_HEAD`・他セッションによる稼働を検知した場合は、**親リポジトリ上で `git checkout`・ファイル編集・`verify_loop.py` 実行を一切行わず**、直ちに安全停止して確認するか、親リポジトリ非干渉の **ワークツリー限定モード** で実行します。
1. **Epic 統合ブランチの作成・リモート Push**（未作成の場合）：
   - `cldd.yml` の `project.default_branch`（以下 `<default_branch>`）を確認し、親リポジトリのチェックアウト中ブランチへ干渉しないよう `git checkout` を使わずに最新の `origin/<default_branch>` から `epic/<Epic番号>-<簡潔な説明>` を作成してリモートへ Push します：
     ```bash
     git fetch origin "<default_branch>"
     git branch "epic/<Epic番号>-<説明>" "origin/<default_branch>"
     git push -u origin "epic/<Epic番号>-<説明>"
     ```
2. `.cldd/tools/epic_tracker.py` を `--integration-branch` 付きで実行し、全子 Issue・依存関係・並列グループ・統合ブランチ／統合 PR 状態・稼働中ワークツリー・並列スロット残数を取得・可視化します：
   ```bash
   python .cldd/tools/epic_tracker.py --epic <Epic番号> --integration-branch "epic/<Epic番号>-<説明>"
   ```
   - 状態スナップショット（`.agent_logs/epic_<Epic番号>_state.json`）は親オーケストレーター単独で管理します（[cldd_loop_rules.md](../../rules/cldd_loop_rules.md) Section 7.1）。
3. ユーザーと **運用モード** を確定します（未指定時は `cldd.yml` 既定値を採用）：
   - **最大並列数**: `cldd.yml` の `loop.max_parallel`（既定 `3`）
   - **レビュー運用モード**: 半自動（別セッション待機）または 自動（独立サブエージェントで [review-pr](../review-pr/SKILL.md)）
   - **子 Issue PR → 統合ブランチのマージ方針**: 手動マージ または 条件付き自動マージ（独立レビュー完了・未解決指摘 0 件・最新統合ブランチ同期後 `verify_loop.py --full` 合格済みの PR を直列マージ）
   - **統合ブランチ → `<default_branch>` の最終マージ方針**: `cldd.yml` の `loop.autonomous_mode` に従う（既定 `epic_manual_merge`：自動マージ禁止・必ずユーザー判断待ち）
4. **事前コンフリクト回避チェック（事前スコープ分離）**:
   - 同一順序グループに複数の `pending` 子 Issue が存在する場合、並列着手前に各子 Issue の変更対象ファイルを確認します。
   - パッケージ定義・設定ファイル・共通エントリポイント・`spec.spec_map` などの **ホットスポットファイル** に複数子 Issue の大規模変更が重複する見込みが高い場合は、無理に並列化せず直列実行へ切り替えるか変更責務を明確に分離します。
5. 依存関係の循環・不明な外部依存・残留ワークツリー・Base ブランチ不一致警告が出ている場合は、着手前に確認・整理します。

### Phase 1: 次タスク選定・並列ディスパッチ

1. 次に実行すべきアクションを機械的に取得します：
   ```bash
   python .cldd/tools/epic_tracker.py --epic <Epic番号> --next --json
   ```
2. `epic_tracker.py` の優先順位と並列スロット残数に従ってディスパッチします：
   - 親オーケストレーターが専用ワークツリーを作成します：
     ```bash
     python .cldd/tools/worktree_manager.py create \
       --issue <子Issue番号> \
       --branch "<Type>/<子Issue番号>-<説明>" \
       --base "<統合ブランチ>" \
       --json
     ```
   - 各ワーカーには自担当ワークツリー（`<worktree_dir>/issue-<子Issue番号>`）内完結・PR `--base "<統合ブランチ>"`・自ワークツリー配下 `.agent_logs/verify_issue_<子Issue番号>.json` 出力を厳命し、親リポジトリ・他ワークツリー・親の Epic 状態ファイルへの干渉を禁止します。

### Phase 2: 独立コンテキストレビュー連携・指摘対応

1. `in_review` 状態になった子 Issue PR（Base: `<統合ブランチ>`）について、[cldd_loop_rules.md](../../rules/cldd_loop_rules.md) Section 5・7.3 に従い、実装とは独立した別セッションまたは新規独立サブエージェントで [review-pr](../review-pr/SKILL.md) を実施します。
   - 独立レビュー用サブエージェントには、**「親リポジトリでの `git checkout`・ファイル変更禁止、対象ワークツリーまたは `gh pr diff` のみ参照」**を必ず明示指示します。
2. `fixing_review` となった子 Issue PR は、実装側コンテキストで [run-dev-loop](../run-dev-loop/SKILL.md) の Phase 5（[address-pr-review](../address-pr-review/SKILL.md) + `verify_loop.py --full --base "<統合ブランチ>" --prefer-origin-base`）を実行し、再度独立コンテキストへ再レビューを依頼します。

### Phase 3: ローカル Merge Queue（統合ブランチへの直列マージ）・追従同期・次サイクル遷移

1. 承認済み（`ready_to_merge`、かつ `base_branch` が `<統合ブランチ>` と一致）の子 Issue PR は、[cldd_loop_rules.md](../../rules/cldd_loop_rules.md) Section 7.4 に従い **必ず 1 件ずつ直列** で処理します：
   - **マージ前追従同期・再検証**: 対象ワークツリーで `python .cldd/tools/sync_branch.py --base "<統合ブランチ>" --json` を実行し、`MERGED` の場合は `python .cldd/tools/verify_loop.py --full --base "<統合ブランチ>" --prefer-origin-base` 全ゲート合格後に通常 Push します（`CONFLICT` 時は同ルール Section 4 準拠）。
   - **統合ブランチへのマージとワークツリー後始末（`--delete-branch` 禁止・安全順序の厳守）**:
     ワークツリーが残ったまま `gh pr merge --delete-branch` を実行するとローカルブランチ削除が失敗するため、以下の 4 ステップを順守します（マージ方式は `cldd.yml` の `github.merge_strategy` に従う）：
     1. 親リポジトリルートへ戻る。
     2. `gh pr merge <PR番号> --<merge_strategy>`（`--delete-branch` なし）を実行する（追従 Push 直後の GitHub 同期反映待ちに備え、一時失敗時は数秒待機して最大 3 回リトライ）。
     3. `python .cldd/tools/worktree_manager.py remove --issue <子Issue番号> --force --json` でワークツリーを削除する。
     4. ローカル／リモート作業ブランチ削除・`git fetch origin --prune` を行い、`<統合ブランチ>` が他ワークツリーでチェックアウト中でない場合のみ `git branch -f "<統合ブランチ>" "origin/<統合ブランチ>"` で非破壊最新化する。
   - **残存並列 PR への順次追従同期**: `python .cldd/tools/epic_tracker.py --epic <Epic番号> --next` を再実行し、残存 PR を次のキュー順番で直列処理する。
   - 孤立ディレクトリが残っている場合は `python .cldd/tools/worktree_manager.py prune --json` で整理する。
2. 子 Issue が `blocked` となった場合：
   ```bash
   python .cldd/tools/epic_tracker.py --epic <Epic番号> --mark-blocked <子Issue番号> --reason "<停止理由>"
   ```
   - 依存する後続 Issue のみを保留とし、連続または累計 **2 件以上 `blocked`** となった場合は [cldd_loop_rules.md](../../rules/cldd_loop_rules.md) Section 7.5 に従い Outer Loop 全体を一時停止してユーザーへエスカレーションします。

### Phase 4: Epic 統合検証（一時ワークツリー）・`<default_branch>` 向け統合 PR 作成・最終確認

1. `epic_tracker.py --epic <Epic番号>` で全子 Issue が統合ブランチへ `merged` になり、次アクションが `create_integration_pr` となったことを確認します。
2. 親リポジトリ直下へ干渉せず（`git checkout` 禁止）、一時統合ワークツリー（`<worktree_dir>/epic-<Epic番号>`）で `origin/<default_branch>` を非破壊同期し、`<default_branch>` 比較の最終統合検証を実行して Push 後、一時ワークツリーを削除します：
   ```bash
   git fetch origin --prune
   # 統合ブランチが他ワークツリーでチェックアウト中でなければローカル参照を最新化
   python .cldd/tools/worktree_manager.py create \
     --epic <Epic番号> \
     --branch "<統合ブランチ>" \
     --use-existing-branch \
     --json
   # 一時ワークツリー内で同期・全ゲート検証・Push を実行
   python .cldd/tools/sync_branch.py --base "<default_branch>" --json
   python .cldd/tools/verify_loop.py --full --base "<default_branch>" --prefer-origin-base --json-out ".agent_logs/verify_epic_final.json"
   git push origin "<統合ブランチ>"
   # 終了後（成功・失敗問わず）親リポジトリへ戻り一時ワークツリーを削除
   python .cldd/tools/worktree_manager.py remove --epic <Epic番号> --force --json
   ```
   - `sync_branch.py` で `CONFLICT`（終了コード `2`）が発生した場合は [cldd_loop_rules.md](../../rules/cldd_loop_rules.md) Section 4 に従い対応し、ロジック衝突または再検証連続 2 回失敗時は `--abort` でロールバック・一時ワークツリー削除のうえユーザーへエスカレーションします。
   - **承認済み原典（`spec.canon_dir`）変更を含む Epic の原典保護確認**:
     人間承認済みの原典変更を含む Epic で `canon_guard` のみが原典差分を検知した場合でも、**AI エージェントは `--allow-canon-edit` を自己判断で使用してはなりません**。AI エージェントが機械検証する範囲は、①他全ゲート合格、②`validation_error_count == 0` かつ全原典差分が人間承認済みコミット／PR のみに由来することの確認、③承認済み確定コミット以降の無断改変 0 件検証（`check_canon_guard.py --base "<承認済みSHA>" --validate`、`--allow-canon-edit` なし）に限定し、統合 PR 本文へ証跡を明記します。ベースブランチ基準の `--allow-canon-edit` 検証が必要な場合は、人間（開発オーナー）のみが環境変数 `CLDD_HUMAN_CANON_APPROVAL=1` と `--approval-reason "<承認根拠>"` を明示指定して実行します。
3. 検証合格後、Epic 統合ブランチから **`<default_branch>` 向けの統合 PR** を作成します（本文は [cldd_issue_pr_rules.md](../../rules/cldd_issue_pr_rules.md) Section 3 に従い UTF-8 一時ファイル＋`--body-file` で作成し、使用後に削除）：
   ```bash
   gh pr create --base "<default_branch>" --head "<統合ブランチ>" --title "[Epic] <Epicタイトル> (#<Epic番号>)" --body-file "<UTF-8一時ファイル>"
   ```
4. **Epic 横断振り返りおよび最終マージ制御**:
   - 全子 Issue から引き継いだ振り返り知見を [cldd_loop_rules.md](../../rules/cldd_loop_rules.md) Section 6 に従い重複確認・足切りして報告（または基盤改善バックログへ集約）します。
   - `cldd.yml` の `loop.autonomous_mode` が既定の **`"epic_manual_merge"`** である場合、**エージェントが統合 PR を `<default_branch>` へ自動マージしてはなりません**。統合 PR URL・子 Issue/PR 完了サマリ・最終統合検証結果・Epic 本文チェックリスト更新案・振り返り結果を添えてユーザーへ最終確認・マージ判断を依頼します。

---

## 完了チェックリスト

- [ ] Phase 0 / 再開前に親リポジトリの競合確認ガードを実施し、非干渉で Epic 統合ブランチを作成・Push・`epic_tracker.py` 初期化した
- [ ] 全子 Issue を専用ワークツリー・統合ブランチ基準・直列 Merge Queue で運用し、完了後にワークツリーを削除した
- [ ] 全子 Issue の公式 PR レビュー（[review-pr](../review-pr/SKILL.md)）を独立コンテキストで実施し、親リポジトリへの直接操作禁止を徹底した
- [ ] `blocked` 切り分けおよび Epic 停止条件（[cldd_loop_rules.md](../../rules/cldd_loop_rules.md) Section 7.5）を順守した
- [ ] 全子 Issue 完了後、一時ワークツリーで `origin/<default_branch>` 同期・`verify_loop.py --full` 合格・Push・ワークツリー削除を経て統合 PR を作成した
- [ ] `cldd.yml` の `loop.autonomous_mode` に従い（既定 `epic_manual_merge` では自動マージ禁止）、統合 PR サマリ・検証結果・振り返り結果を添えて報告した
