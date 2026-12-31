---
name: create-pr-from-issue
description: Issue の内容を読み取り、実装・統合検証（.cldd/tools/verify_loop.py）・適切な粒度での分割コミット・セルフレビュー・規約に従った PR 作成までを一貫して行うスキル。
---

# PR 作成スキル (create-pr-from-issue)

このスキルは、ユーザーから「Issue の内容を読み、PR を作成する」という指示を受けた際に使用します。

前提となる正本ルールおよび設定:
- [cldd_issue_pr_rules.md](../../rules/cldd_issue_pr_rules.md)・[cldd_rules.md](../../rules/cldd_rules.md)・[cldd_branch_rules.md](../../rules/cldd_branch_rules.md)・[cldd_git_rules.md](../../rules/cldd_git_rules.md)・[cldd_loop_rules.md](../../rules/cldd_loop_rules.md)
- `cldd.yml`（`project.default_branch`, `spec.*`, `git.*`, `gates.*`）
- `.agents/rules/project_rules.md`（プロジェクト固有のビルド・テスト・コーディング規約）

---

## ワークフロー手順

### 1. Issue と原典・異本の把握

- 指定された Issue の番号または URL から、要望・受け入れ条件・`4. 更新対象の仕様書 (Target Specs)`（関連原典・`CN-*-*` 含む）を正確に読み取ります。
- `cldd.yml` でベースブランチ（`project.default_branch`）および仕様書パスを確認し、関連コード・確定済み原典（`spec.canon_dir`）・異本仕様書（`spec.root`）を調査して実装計画を策定します。

### 2. 作業用ブランチ・専用ワークツリーの作成

- 対象ベースブランチ `<BaseBranch>` は、通常 Issue の場合は最新の `project.default_branch`（`<default_branch>`）、**Epic 配下の子 Issue の場合は当該 Epic の統合ブランチ（`epic/<Epic番号>-<説明>`）** とします。
- [cldd_branch_rules.md](../../rules/cldd_branch_rules.md) および [cldd_loop_rules.md](../../rules/cldd_loop_rules.md) Section 4 に従い、`.cldd/tools/worktree_manager.py` で専用ワークツリー（`<worktree_dir>/issue-<Issue番号>`）と作業用ブランチ（`<Type>/<Issue番号>-<簡潔な説明>`）を作成します。

### 3. 実装・異本同期・統合検証

1. 策定した計画と `.agents/rules/project_rules.md` に沿ってプロダクションコードとテストを実装します。
   - **原典追加・改定 Issue への着手・PR 作成時の厳守事項**: 原典の追加・改定を求める Issue に対して「着手して PR を作成する」指示を受けた場合であっても、**具体文案に対する人間の明示的承認がない限り、確定済み原典（`spec.canon_dir`）を直接編集してはなりません**。未承認段階では必ず [distill-canon](../distill-canon/SKILL.md) に従い **`spec.canon_draft_dir` へ差分 RFC のみを作成して** 下記 `verify_loop.py --full` を通過させ、人間査読用の RFC PR を作成してください。
2. **異本仕様書の確認と同期（必須ゲート）**:
   - `python .cldd/tools/check_spec_sync.py --base "<BaseBranch>"` を実行し、変更コードに紐づく異本仕様書（Primary / Related）を確認します。
   - [cldd_rules.md](../../rules/cldd_rules.md) に従い、仕様・I/F・UI・永続化・アーキテクチャ境界に変更が生じる場合は該当する **異本仕様書（As-Is）** の本文・表・図を直接更新します（末尾への変更履歴メモ追記のみは禁止。**確定済み原典 `spec.canon_dir` は直接編集禁止**であり、原典改定が必要な場合は [distill-canon](../distill-canon/SKILL.md) によるドラフト／RFC 提案とする）。
   - 完全に新しい独立機能カテゴリ・画面を新設した場合のみ、`spec.spec_map`・`<spec.root>/index.md` を更新し、`python .cldd/tools/check_spec_sync.py --validate` でリンク切れ 0 件を検証します。
3. **統合検証ハーネス（全ゲート PASS 必須）**:
   - [cldd_loop_rules.md](../../rules/cldd_loop_rules.md) Section 1 に従い、`--full` モードで全コアゲート（`canon_guard`, `spec_sync`, `commit_messages`）および `cldd.yml` の全必須カスタムゲートが終了コード `0` で合格することを確認します（JSON レポートの `canon_guard_evidence.strict_mode == true` / `passed == true` であること）。
   - **検証の省略・バイパス厳禁**: 原典改定 Issue であっても `verify_loop.py --full` の実行を省略してはなりません。また、**AI エージェントが自己判断で `check_canon_guard.py --allow-canon-edit` を単独実行して検証通過とみなし `verify_loop.py --full` を代替することは厳禁**です。
   ```bash
   python .cldd/tools/verify_loop.py --full --base "<BaseBranch>" --prefer-origin-base --json-out ".agent_logs/verify_issue_<Issue番号>.json"
   ```

### 4. コミット（粒度分割の厳守）

- [cldd_git_rules.md](../../rules/cldd_git_rules.md) のコミットメッセージフォーマット（`<Type>: <Emoji> #<Issue番号> <Subject>`）およびコミット粒度規約を厳守します。
- **`git add .` による巨大な単一コミットは禁止**。レイヤー・責務・変更種別ごとに `git add <対象ファイル>` でステージングし、変更ストーリーを追える粒度で複数コミットに分割します。
  - 分割例:
    1. `feat: ✨ #<Issue番号> コアロジックおよびデータモデルを実装する`
    2. `feat: ✨ #<Issue番号> API / UI エントリポイントへ連携する`
    3. `test: ✅ #<Issue番号> 単体テストおよび結合テストを追加する`
    4. `docs: 📝 #<Issue番号> 関連する異本仕様書を最新化する`
- コミット完了後・Push 前に以下を実行し、コミットメッセージ規約違反 0 件と粒度適正を確認します：
  ```bash
  python .cldd/tools/check_commit_messages.py --base "<BaseBranch>" --prefer-origin-base
  git log "origin/<BaseBranch>..HEAD" --stat
  ```

### 5. PR 作成前セルフレビュー（内部レビュー）

- [cldd_issue_pr_rules.md](../../rules/cldd_issue_pr_rules.md) Section 2.3 および [review-pr](../review-pr/SKILL.md)（セルフレビューモード）に基づき、統合検証結果・不要ファイル非混入・アーキテクチャ境界・テスト品質・異本同期・原典整合を確認します。
- 問題が見つかった場合は PR 作成前に修正し、適切な粒度でコミットして `verify_loop.py --full` を再実行します。

### 6. PR（Pull Request）の作成

- 作業ブランチをリモートへ Push します（`git push -u origin <ブランチ名>`）。
- GitHub CLI（`gh pr create --base "<BaseBranch>" ...`）で PR を作成します（通常 Issue は `--base "<default_branch>"`、Epic 子 Issue は `--base "epic/<Epic番号>-<説明>"`）。
- **PR タイトル**: 半角角括弧 `[]` の種別プレフィックスを先頭に付与します（例: `[機能追加] 検索フィルタ機能を追加する (#43)`）。
- **PR 本文**: [cldd_issue_pr_rules.md](../../rules/cldd_issue_pr_rules.md) Section 2.2・Section 3 に従い、先頭に `Closes #<Issue番号>`（1 行 1 件。Issue をクローズしない例外 PR は `No-Issue: <理由>`）、概要、対応内容、統合検証結果、仕様書同期結果、プロジェクト固有確認事項、スコープ差分を UTF-8 一時ファイルへ書き出し、`python .cldd/tools/check_pr_closes.py --file <UTF-8一時ファイル>` で PASS を確認したうえで `--body-file` 経由で作成し、一時ファイルを確実に削除します。

---

## 注意事項

- PR のターゲット（Base）ブランチは、通常 Issue では `cldd.yml` の `project.default_branch`、**Epic 配下の子 Issue では当該 Epic の統合ブランチ（`epic/<Epic番号>-<説明>`）** となります。誤ったベースブランチに作成された場合は `gh pr edit <PR番号> --base "<BaseBranch>"` で修正してください。
