---
name: run-dev-loop
description: Issue 着手から実装・統合検証（.cldd/tools/verify_loop.py）・修正反復・分割コミット・PR 作成・独立エージェントによる PR レビュー（review-pr）・指摘対応（address-pr-review）・再レビュー収束・振り返り改善ループまでを一気通貫で自律反復する標準開発ワークフロースキル（Inner Loop）。
---

# 自律開発ループ実行スキル (run-dev-loop)

このスキルは、**Issue 着手から PR 作成・独立エージェントによる PR レビュー・指摘対応・収束・改善ループまで** を、任意の技術スタック・OS 上で安全・高速・再現可能に一気通貫で自律反復するための標準ワークフロー（Inner Loop）を定義します。

本スキルを実行する際は、必ず以下の前提ルール・設定・連携ツール／スキルを遵守してください：
- **必須ルール**: [cldd_loop_rules.md](../../rules/cldd_loop_rules.md)（Verifier 保護・停止条件・ロールバック・コンテキスト分離・改善ループ）、[cldd_rules.md](../../rules/cldd_rules.md)（原典保護・異本 As-Is 同期・校合原則）
- **関連ルール**: [cldd_branch_rules.md](../../rules/cldd_branch_rules.md), [cldd_git_rules.md](../../rules/cldd_git_rules.md), [cldd_issue_pr_rules.md](../../rules/cldd_issue_pr_rules.md), `.agents/rules/project_rules.md`
- **設定の正本**: `cldd.yml`（`project.default_branch`, `spec.*`, `git.*`, `loop.*`, `gates.*`）
- **連携ツール**: `.cldd/tools/verify_loop.py`, `.cldd/tools/worktree_manager.py`, `.cldd/tools/sync_branch.py`, `.cldd/tools/check_canon_guard.py`, `.cldd/tools/check_spec_sync.py`, `.cldd/tools/check_commit_messages.py`
- **連携スキル**: [create-pr-from-issue](../create-pr-from-issue/SKILL.md), [review-pr](../review-pr/SKILL.md)（独立コンテキスト必須）, [address-pr-review](../address-pr-review/SKILL.md), [sync-specs](../sync-specs/SKILL.md), [collate-specs](../collate-specs/SKILL.md), [distill-canon](../distill-canon/SKILL.md), [generate-detailed-issue](../generate-detailed-issue/SKILL.md), [audit-loop-infra](../audit-loop-infra/SKILL.md)

---

## 全体フロー

```mermaid
flowchart TD
    P0["Phase 0: 準備・Done定義固定・専用ワークツリー作成"] --> P1["Phase 1: 実装・テスト追加・異本同期"]
    P1 --> P2["Phase 2: 統合検証 (verify_loop.py)"]
    P2 -->|FAIL & 停止条件未満| P3["Phase 3: 原因分析・修正反復"]
    P3 --> P2
    P2 -->|停止条件到達| ESC["安全停止・ユーザーへエスカレーション"]
    P2 -->|PASS (--full)| P4["Phase 4: 分割コミット・追従同期・PR作成・独立レビュー起動"]
    P4 --> EXT["独立エージェントによる PR レビュー (review-pr)"]
    EXT -->|指摘あり| P5["Phase 5: PRレビュー指摘対応ループ (address-pr-review + verify_loop.py --full)"]
    P5 -->|再レビュー依頼| EXT
    EXT -->|指摘 0 件のレビューコメント確認| P6["Phase 6: 振り返り・改善ループ"]
```

---

## ワークフロー手順

### Phase 0: 準備・完了条件（Done 定義）の固定

1. `cldd.yml` と `.agents/rules/project_rules.md` を確認し、対象 Issue の内容を `gh issue view <Issue番号>` で読み込む。関連コード・**該当機能の原典（`spec.canon_dir` 配下の要件・不変条件）**・異本設計書（`spec.root`）を調査する。
2. 以下の **Done 定義** を作業開始時に明確化する：
   - 対象ベースブランチ `<BaseBranch>`: 通常 Issue は `cldd.yml` の `project.default_branch`（`<default_branch>`）、Epic 配下の子 Issue は当該 Epic の統合ブランチ（`epic/<Epic番号>-<説明>`）
   - 受け入れ条件（Issue の期待される動作チェックリスト）
   - 変更対象モジュールとテスト対象範囲
   - 更新が必要な仕様書（`python .cldd/tools/check_spec_sync.py --files ...` で事前確認）
   - 停止条件（[cldd_loop_rules.md](../../rules/cldd_loop_rules.md) Section 3・`cldd.yml` の `loop` 設定準拠）
3. 最新の `<BaseBranch>` から [cldd_branch_rules.md](../../rules/cldd_branch_rules.md) の許可 `<Type>` に従って作業環境を準備する（運用原則の正本: [cldd_loop_rules.md](../../rules/cldd_loop_rules.md) Section 4）：
   - **専用ワークツリーモード（既定）**: 親リポジトリの状態確認後、`.cldd/tools/worktree_manager.py` で `<worktree_dir>/issue-<Issue番号>` を作成し、以降の全作業・検証ログ出力（`.agent_logs/verify_issue_<Issue番号>.json`）をそのワークツリー内で完結させる（親リポジトリ直下・他ワークツリー・親の Epic 状態ファイルへ干渉しない）。
     ```bash
     git status -sb
     git worktree list
     python .cldd/tools/worktree_manager.py create \
       --issue <Issue番号> \
       --branch "<Type>/<Issue番号>-<説明>" \
       --base "<BaseBranch>" \
       --json
     ```
   - **親リポジトリ直下モード（例外：他セッション非稼働かつユーザー明示指定時のみ）**:
     ```bash
     git checkout "<BaseBranch>"
     git pull origin "<BaseBranch>"
     git checkout -b "<Type>/<Issue番号>-<説明>"
     ```

### Phase 1: 実装・テスト追加・異本同期

1. 計画および `.agents/rules/project_rules.md` に沿ってプロダクションコードを実装する。
2. プロジェクトのテスト方針に沿って単体テスト／結合テストを追加・更新する。
   - **既存テストファイルの追記優先ガード（上書き禁止）**: 既存テストファイルがある場合は全体上書きを行わず、既存テストケースを保全したまま追記・更新し、`git diff` で誤欠落がないことを確認する。
3. 仕様・I/F・UI・永続化・アーキテクチャ境界に変更が生じる場合は、[cldd_rules.md](../../rules/cldd_rules.md) に従い該当する **異本仕様書（As-Is）** の本文・表・図を実コードに合わせて直接同期する（必要に応じて [sync-specs](../sync-specs/SKILL.md) を参照）。
   - **確定済み原典（`spec.canon_dir`）の保護**: 実装ループ中に確定済み原典を直接変更してはならない（`check_canon_guard.py` ブロック対象）。原典追加・改定 Issue であっても具体文案に対する人間の明示的承認がない段階では [distill-canon](../distill-canon/SKILL.md) で `spec.canon_draft_dir` へドラフト／RFC のみを出力して `verify_loop.py --full` を通し、**AI エージェントが自己判断で `check_canon_guard.py --allow-canon-edit` を使用して `verify_loop.py --full` を代替してはならない**。
   - 必要に応じて、実装・異本同期完了後に [collate-specs](../collate-specs/SKILL.md) で原典との要件漏れ・不変条件違反がないか確認する。

### Phase 2: 統合検証（`.cldd/tools/verify_loop.py`）

1. **途中イテレーション（高速ループ）**:
   - 実装途中の動作確認では、`--fast` や `--filter`・`--only-gate` を併用して高速にフィードバックを得る。
   ```bash
   python .cldd/tools/verify_loop.py --fast --base "<BaseBranch>" --filter "<対象フィルタ>" --json-out ".agent_logs/verify_iter.json"
   ```
2. **最終完了ゲート（コミット・PR 作成前に必須）**:
   - 実装・仕様書更新の完了後、[cldd_loop_rules.md](../../rules/cldd_loop_rules.md) Section 1 に従い `--full` モードで **全コアゲート＋全必須カスタムゲート** を実行し、終了コード `0` を確認する（最新ベース取得を伴う場合は `--fetch-base` を併用）。
   ```bash
   python .cldd/tools/verify_loop.py --full --base "<BaseBranch>" --prefer-origin-base --json-out ".agent_logs/verify_issue_<Issue番号>.json"
   ```

### Phase 3: 原因分析・修正反復

- Phase 2 が失敗（終了コード非 `0`）した場合、標準出力および `.agent_logs/verify_*.json` から失敗ゲート・エラー原因を特定し、**失敗したゲートのみを的確に修正**して Phase 2 を再実行する。
- Verifier 保護（テスト改ざん・`cldd.yml` ゲート緩和禁止）および停止条件・エスカレーション基準は [cldd_loop_rules.md](../../rules/cldd_loop_rules.md) Section 2〜3 を厳守する。

### Phase 4: 分割コミット・最新化同期・PR 作成・独立エージェントレビュー起動

1. [create-pr-from-issue](../create-pr-from-issue/SKILL.md) および [cldd_git_rules.md](../../rules/cldd_git_rules.md) に従い、レイヤー・責務・変更種別ごとにファイルを指定して分割コミットする（`git add .` による巨大単一コミットは禁止）。
   - コミット後・Push 前に `python .cldd/tools/check_commit_messages.py --base "<BaseBranch>" --prefer-origin-base` で規約エラー 0 件を確認し、`git log "origin/<BaseBranch>..HEAD" --stat` で粒度の偏りがないか確認する。
2. **PR 作成前の `origin/<BaseBranch>` 最新化と自動コンフリクト解消プロトコル**:
   - 未コミット変更がない状態で `python .cldd/tools/sync_branch.py --base "<BaseBranch>" --json` を実行し、結果に応じて対応する（正本: [cldd_loop_rules.md](../../rules/cldd_loop_rules.md) Section 4）：
     - `UP_TO_DATE`（終了コード `0`）: そのまま Push・PR 作成へ進む。
     - `MERGED`（終了コード `0`）: `python .cldd/tools/verify_loop.py --full --base "<BaseBranch>" --prefer-origin-base --json-out ".agent_logs/verify_final_<Issue番号>.json"` で全ゲート合格を再確認してから Push する。
     - `CONFLICT`（終了コード `2`）: 自動解消許可範囲であれば解消・ステージングし、**マージコミット確定前（`MERGE_HEAD` 保持状態）に** `verify_loop.py --full` 合格を確認して `git commit --no-edit` で確定する。ロジック衝突または再検証連続 2 回失敗時は直ちに `python .cldd/tools/sync_branch.py --base "<BaseBranch>" --abort --json` でロールバックしユーザーへエスカレーションする。
3. リモートへプッシュし、`gh pr create --base "<BaseBranch>" --title "[種別] ..." --body-file <UTF-8一時ファイル>` で PR を作成する（[cldd_issue_pr_rules.md](../../rules/cldd_issue_pr_rules.md) Section 2.2・3 準拠、使用後に一時ファイル削除）。
4. **独立エージェントによる公式 PR レビュー実行（コンテキスト分離）**:
   - [cldd_loop_rules.md](../../rules/cldd_loop_rules.md) Section 5 に従い、実装エージェント自身は公式 PR レビューを投稿せず、実装履歴を引き継がない新規の独立サブエージェントまたは別セッションで [review-pr](../review-pr/SKILL.md) を実行する。
   - 独立サブエージェントへは PR 番号・関連 Issue 番号・Base ブランチ・重点確認観点のみを渡し、**「親リポジトリでの `git checkout`・ファイル変更禁止、対象ワークツリー（`.agent_worktrees/issue-<Issue番号>`）または `gh pr diff` のみ参照」**を必ず指示する。
   - PR マージ完了後（または作業中断時）は、親リポジトリルートへ戻ったうえで `python .cldd/tools/worktree_manager.py remove --issue <Issue番号> --force --json` により専用ワークツリーを速やかにクリーンアップする。

### Phase 5: PR レビュー指摘対応・マージ前追従同期ループ

独立エージェント（または人間のレビュアー）から PR にレビューコメントが投稿された後、以下のループを収束するまで反復する（上限: `cldd.yml` の `loop.max_review_rounds`、既定 5 往復）：
1. [address-pr-review](../address-pr-review/SKILL.md) の手順に従い、全レビューコメントを取得・妥当性判定・修正・テスト／仕様書更新を実施する。
2. **`python .cldd/tools/verify_loop.py --full --base "<BaseBranch>" --prefer-origin-base --json-out ".agent_logs/verify_review.json"` を実行**し、全ゲート合格（終了コード `0`）を確認する。
3. 対応単位ごとに分割コミットし、`check_commit_messages.py` 合格を確認したうえで通常プッシュ（`--force` 禁止）し、全コメントへ返信する。
4. `git status -sb` と `git log "origin/<ブランチ名>..HEAD" --oneline` が空であることを確認したうえで、**再度独立エージェントへ再レビューを依頼**する（指摘 0 件時も LGTM レビューコメントを投稿させ、収束確認とする）。
5. **マージ前の追従同期**: 他並列 PR の先行マージにより `BEHIND` / `CONFLICTING` となった場合は、`.cldd/tools/sync_branch.py --base "<BaseBranch>" --json` で非破壊取り込みし、`MERGED` 時は `verify_loop.py --full` 再合格後に通常 Push する。

### Phase 6: 振り返り・改善ループ（メタ改善）

PR の全指摘が解消・完了（または安全停止）したタイミングで、[cldd_loop_rules.md](../../rules/cldd_loop_rules.md) Section 6 に従って振り返りを実施する：
1. イテレーション回数・詰まったゲート・手戻り要因・今回触った範囲で気づいた明確な陳腐化／重複メモを整理する（全量横断棚卸しは節目で [audit-loop-infra](../audit-loop-infra/SKILL.md) を使用）。
2. **`run-epic-loop` 配下の子 Issue 実行時**はここで個別起票せず、振り返り知見を親オーケストレーターへ引き継ぐ。
3. 単独 Issue 実行時は足切り基準・重複確認を通過した有効候補のみ、**推奨度（高／中／低）** と **見送り時の影響（1 行）** を添えて基盤改善用バックログ（または完了報告）へ `要確認` として提示する（`.agents/`・`.cldd/tools/`・`cldd.yml` の無断直接改変は禁止）。

---

## 完了チェックリスト

- [ ] Phase 0 で `cldd.yml` のベースブランチ・Done 定義を確定し、既定の専用ワークツリー上で親リポジトリ直下に干渉せず作業した
- [ ] Verifier 保護（テスト改ざん・基準緩和なし）と停止条件を順守した
- [ ] 最終ゲートとして `python .cldd/tools/verify_loop.py --full --base "<BaseBranch>" --prefer-origin-base` が終了コード `0` で通過した
- [ ] 意味のある単位で分割コミットし、対象ベースブランチ向けに PR を作成した
- [ ] 公式 PR レビューは独立エージェント（サブエージェント / 別セッション）で実施し、コンテキスト分離を守った
- [ ] レビュー指摘対応後、全コメント返信・再レビューでの指摘 0 件コメント確認・リモート同期・作業ツリークリーンを確認した
- [ ] Phase 6 で振り返り候補の足切り・重複確認を行い、最終報告した
