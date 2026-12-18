---
name: address-pr-review
description: PR のレビュー指摘コメントを取得し、コードベースと照合して妥当性を判定したうえで修正・統合検証（.cldd/tools/verify_loop.py）・粒度を守ったコミット＆プッシュ・各コメントへの返信までを一貫して行うスキル。
---

# PR レビュー対応スキル (address-pr-review)

このスキルは、PR のレビュー指摘に対して妥当性を判定し、修正・検証・分割コミット＆プッシュ・各コメント返信までを一貫して安全に実施するための手順を定義します。
指摘を鵜呑みにせず、必ずコードベース・仕様書・CLDD 共通ルール・`.agents/rules/project_rules.md` と照合して妥当性を判定してください。

---

## ワークフロー手順

### 1. PR 情報とレビュー指摘の網羅的取得

- 指定された PR 番号について、以下の 4 種類をすべて取得し、未返信・未解決の指摘を漏れなくリストアップします。
  1. PR メタ情報・本文・ブランチ名: `gh pr view <PR番号> --json number,title,headRefName,baseRefName,state,body,url`
  2. レビュー総評一覧: `gh api "repos/:owner/:repo/pulls/<PR番号>/reviews" --paginate`
  3. インラインレビューコメント一覧: `gh api "repos/:owner/:repo/pulls/<PR番号>/comments" --paginate`
  4. PR 通常コメント一覧: `gh api "repos/:owner/:repo/issues/<PR番号>/comments" --paginate`
- 作業ブランチが PR の `headRefName` と一致していること、および作業ツリー状態（`git status -sb`）を確認します。
- `cldd.yml`、`.agents/rules/project_rules.md`、および [cldd_git_rules.md](../../rules/cldd_git_rules.md)・[cldd_issue_pr_rules.md](../../rules/cldd_issue_pr_rules.md)・[cldd_loop_rules.md](../../rules/cldd_loop_rules.md)・[cldd_rules.md](../../rules/cldd_rules.md) を確認します。

### 2. 各指摘の妥当性判定（トリアージ）

すべての指摘コメントについて該当コードおよび呼び出し元を実際に読み込み、以下の 3 区分で妥当性を判定します。

| 判定 | 基準 | アクション |
| :--- | :--- | :--- |
| **妥当（対応する）** | バグ、パフォーマンス問題、設計・ルール違反、UX 問題、テスト不足など、コード上の裏付けがあり修正すべきもの | コード修正・テスト追加・仕様書／PR 本文修正を実施 |
| **一部妥当 / 代替案あり** | 問題認識は正しいが、提案手法が既存アーキテクチャや設計方針と衝突する場合 | より安全な代替アプローチで根本原因を解消し、理由を返信に記載 |
| **妥当でない / スコープ外** | 前提誤認、既存仕様として意図的、または元 Issue のスコープを超える機能追加要求の場合 | 無理に実装せず、コード・仕様書に基づく根拠（必要なら後続 Issue 化方針）を丁寧に返信 |

> **注意（履歴書き換えの禁止）**:
> リモートへ既にプッシュ済みかつレビューコメントが紐づいている PR では、強制プッシュ（`--force`）による過去コミット書き換えを行いません。既存コミットを保全しつつ、**今回の修正コミットを対応単位ごとに細かく分割して通常の `git push`** を行い、その旨を丁寧に返信してください。

### 3. 修正実装とテスト・異本仕様書の更新

- 妥当と判定した指摘をすべて実装します。
- 修正内容を裏付ける回帰テストを追加・更新します（既存テストファイルがある場合は追記を優先し、誤削除・上書きしないこと）。
- **異本仕様書の追従更新（必須チェック）**: レビュー指摘対応によって仕様・I/F・UI・永続化・アーキテクチャ制約に変更が生じた場合は、[cldd_rules.md](../../rules/cldd_rules.md) に従い該当する異本仕様書（As-Is）の本文・表・図を直接更新します（別コミット `docs: 📝 #<Issue番号> ...` として分割。末尾への変更履歴メモ追記のみは禁止。確定済み原典 `spec.canon_dir` は直接編集禁止）。

### 4. 統合検証ハーネスによる全ゲート検証

- [cldd_loop_rules.md](../../rules/cldd_loop_rules.md) Section 1 に従い、`.cldd/tools/verify_loop.py --full` で全コアゲートおよび `cldd.yml` の全必須カスタムゲートを一括検証します。
  - `--base` には PR の `baseRefName`（通常 PR は `<default_branch>`、Epic 子 Issue PR は当該 Epic の統合ブランチ `epic/<Epic番号>-<説明>`）を指定します。
  ```bash
  python .cldd/tools/verify_loop.py --full --base "<baseRefName>" --prefer-origin-base --json-out ".agent_logs/verify_review.json"
  ```
- **レビュー対応中に `origin/<baseRefName>` が進んだ場合（`BEHIND` / `CONFLICTING` 対応）**:
  - 履歴書き換え（`rebase` / `--force`）は禁止のため、未コミット変更をコミットした後に `python .cldd/tools/sync_branch.py --base "<baseRefName>" --json` で非破壊追従マージを実行します。
  - `CONFLICT`（終了コード `2`）発生時は [cldd_loop_rules.md](../../rules/cldd_loop_rules.md) Section 4 の基準に従い、自動解消可能な独立衝突のみ解消して `verify_loop.py --full` を再実行し、ロジック衝突や再検証連続 2 回失敗時は `python .cldd/tools/sync_branch.py --base "<baseRefName>" --abort --json` でロールバックしてユーザーへ報告します。
- 全必須ゲートが終了コード `0` で合格するまで修正を繰り返します。

### 5. コミット分割とプッシュ

- `git status -sb` で不要・一時ファイルが含まれていないことを確認します。
- 変更内容が複数の関心事にまたがる場合は、1 コミットにまとめず **意味のある論理単位（ロジック修正 / UI・API 修正 / テスト拡充 / 仕様書更新 等）ごとにステージングしてコミットを分割** します（[cldd_git_rules.md](../../rules/cldd_git_rules.md) 準拠）。
- **Push 前のコミットメッセージ規約検証（必須）**:
  ```bash
  python .cldd/tools/check_commit_messages.py --base "<baseRefName>" --prefer-origin-base
  ```
- 規約検証合格後、必ずリモートへ通常プッシュします（`git push origin "<ブランチ名>"`）。ローカルコミットのみで終了してはなりません。

### 6. PR 本文の更新および全レビューコメントへの返信

- PR 本文の修正指摘がある場合は、`gh pr edit <PR番号> --body-file <UTF-8一時ファイル>` で更新し、一時ファイルを削除します（[cldd_issue_pr_rules.md](../../rules/cldd_issue_pr_rules.md) Section 3）。
- **文字化け防止**: 日本語を含む返信は UTF-8 JSON を `--input`（または標準入力 `--input -`）経由で送信します。
- **各インラインコメントへの個別返信**:
  - エンドポイント: `POST repos/:owner/:repo/pulls/<PR番号>/comments/<comment_id>/replies`
  - 各返信には以下を簡潔に明記します：
    1. 妥当性判定の結果（対応したか、見送ったか）
    2. 具体的な修正内容（または見送り・代替案の根拠）
    3. 該当するコミットハッシュ（例: `` `1f93b36` ``）
- **PR 全体への総括コメント投稿**:
  - エンドポイント: `POST repos/:owner/:repo/issues/<PR番号>/comments`
  - レビュー総評・全体指摘への回答、コミット一覧、および `verify_loop.py --full` 検証結果をまとめて投稿します。

### 7. プッシュ完了および作業ツリークリーン状態の最終検証（必須ゲート）

完了報告を行う**直前**に、必ず以下を実行して 2 条件を両方満たすことを確認します：

```bash
git status -sb
git log "origin/<ブランチ名>..HEAD" --oneline
```

1. **未コミット差分の完全ゼロ化**: 未ステージ変更・ステージ済み未コミット変更・未追跡ファイルが 0 件であること。
2. **リモートプッシュ完了の確認**: `git log "origin/<ブランチ名>..HEAD" --oneline` の出力が空であり、ローカル `HEAD` と `origin/<ブランチ名>` が完全一致していること。

---

## 完了チェックリスト

- [ ] PR のレビュー総評・全インラインコメント・通常コメントを漏れなく確認した
- [ ] 全指摘についてコードベースの裏付けをもとに妥当性を判定した
- [ ] `python .cldd/tools/verify_loop.py --full --base "<baseRefName>" --prefer-origin-base` が終了コード `0` で通過した
- [ ] Push 前に `python .cldd/tools/check_commit_messages.py --base "<baseRefName>" --prefer-origin-base` で規約エラー 0 件を確認した
- [ ] 変更内容を意味のある単位ごとにコミット分割し、リモートへ通常プッシュした
- [ ] PR 本文（該当時）を更新し、全インライン指摘への個別返信と総括コメントを投稿した
- [ ] 最終ステップで `git status -sb` および `git log "origin/<ブランチ名>..HEAD" --oneline` を実行し、クリーン状態とリモート完全同期を確認した
