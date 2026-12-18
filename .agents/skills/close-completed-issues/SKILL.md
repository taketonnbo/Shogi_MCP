---
name: close-completed-issues
description: オープン中の GitHub Issue を全件棚卸しし、マージ済み PR・cldd.yml の project.default_branch の Git 履歴・実コードベースおよび仕様書と照合して対応済みの通常 Issue を安全にクローズするとともに、オープン中の Epic Issue についてはクローズせず本文の進捗記載を最新化するスキル。
---

# 完了済み Issue 監査・クローズ＆Epic 進捗更新スキル (close-completed-issues)

このスキルは、オープン中の GitHub Issue を網羅的に監査し、以下の 2 点を安全かつ確実に実施するための標準手順を定義します：
1. **すでに対応が完了しているにもかかわらずクローズされていない通常 Issue** を特定・クローズする。
2. **オープン中の Epic Issue（親 Issue）** についてはクローズせず、配下サブ Issue の完了・進行状況に合わせて **本文の進捗記載（テーブル・チェックリスト・現状サマリ・期待される動作）を最新状態へ更新する**。

開発用ベースブランチは `cldd.yml` の `project.default_branch`（以下 **`<default_branch>`**、例: `main` / `develop`）を正本として参照します。リポジトリの GitHub デフォルトブランチと開発用マージ先ブランチが異なる場合、PR 本文の `Closes #<Issue番号>` による自動クローズが発動しないことがあるため、本スキルで取りこぼし解消と Epic 記載最新化を一貫して行います。

---

## 安全ガード（厳守事項）

1. **Epic Issue は原則クローズせず、進捗記載の更新のみ行う**:
   - `cldd.yml` の `github.labels.epic`（既定 `epic`）ラベルが付与されている Issue、またはタイトルに `[Epic]`・`（親Issue）` を含む Issue は、ユーザーから明示的にクローズ指示がない限り **絶対にクローズしない**（配下サブ Issue がすべて完了していてもオープンを維持する）。
   - 代わりに、配下サブ Issue が完了（`CLOSED`）または進行中へ進んでいる場合は、Step 5 の手順に従って **本文の進捗記載のみを最新化** する。
2. **番号の単なる言及だけでクローズしない**:
   - PR 本文やコミット履歴に `#<Issue番号>` が含まれていても、関連 Issue としての参照や別作業での言及に過ぎない場合がある。必ず PR の内容・差分・Issue の受け入れ条件・実コードベースを確認して完了を裏付ける。
3. **未マージ・作業中のものはクローズしない**:
   - オープン PR のみ存在する場合、Epic 統合ブランチへのみマージ済みで `origin/<default_branch>` へ未反映の場合、またはローカル作業ブランチに未マージコミットがあるだけの状態は「完了済み」とみなさずオープンを維持する。通常 Issue のクローズ判定基準は **`origin/<default_branch>` への反映（および実コード・仕様書での完了確認）** とする。
4. **判断に迷うものは保留してユーザーへ確認する**:
   - 部分実装のみ完了しているもの、別機能へ統合・不要化された疑いがあるもの等は独断でクローズせず、根拠を添えて確認を仰ぐ。

---

## ワークフロー手順

### Step 1: リモート最新化と自動監査スクリプトの実行

1. まずリモート参照を最新化します（ローカルの作業ブランチは切り替え不要）。
   ```bash
   git fetch --prune
   ```
2. 同梱の読み取り専用監査スクリプト [audit_open_issues.py](./scripts/audit_open_issues.py) を実行します（`cldd.yml` の `project.default_branch` および `github.labels.epic` を自動読込します。別参照を指定する場合は `--base-ref` で上書き可能）。
   ```bash
   python .agents/skills/close-completed-issues/scripts/audit_open_issues.py
   ```
   - 機械処理が必要な場合は `--json` または `--json-out <一時ファイルパス>`（UTF-8 BOM なし出力）も利用できます。

---

### Step 2: 通常 Issue の詳細確認と実コードベース突合

Step 1 で抽出された **非 Epic のオープン Issue 全件** について、以下の観点で対応状況を裏付けます。

1. **PR / コミット一致候補の精査（`[MERGED_PR]` / `[GIT]` 付き）**:
   - 該当 PR の詳細（`gh pr view <PR番号> --json number,title,body,mergedAt,baseRefName`）と Issue 本文（`gh issue view <Issue番号>`）を照合する。
   - `Closes/Fixes/Resolves #<番号>` または PR タイトル・ブランチ名・差分が Issue の目的および受け入れ条件を満たしており、かつ `origin/<default_branch>` へ反映済みであることを確認する（Epic 統合ブランチへのマージのみで `origin/<default_branch>` 未反映の場合はオープン維持）。
2. **一致なしの通常 Issue の実コード突合（取りこぼし防止）**:
   - PR 番号や Issue 番号を記載せずに別 PR へ同梱・直接コミットされて完了しているケースを見落とさないよう、各通常 Issue 本文に記載された対象ファイル・シンボル・設定項目・仕様書パスを実コードベースと照合する。
3. **ローカル作業中ブランチとの区別**:
   - `git status -sb` や `origin/<default_branch>..HEAD` 差分を確認し、未マージ作業中の Issue を完了済みと誤認しないようにする。

---

### Step 3: 判定区分の確定

| 区分 | 判定基準 | アクション |
| :--- | :--- | :--- |
| **A. クローズ対象（完了確定）** | `origin/<default_branch>` に反映済みで、実コード／仕様書上も Issue の受け入れ条件を満たす通常 Issue | Step 4 で根拠コメント付きクローズ |
| **B. 未対応（オープン維持）** | 未着手・作業中・統合ブランチ未統合・未マージの通常 Issue | クローズしない |
| **C. 要確認（保留）** | 部分対応・仕様変更による不要化疑いなど判断が必要な通常 Issue | クローズせずユーザーへ確認 |
| **D. Epic Issue（クローズ対象外・進捗更新対象）** | `epic` ラベル付き、または `[Epic]` / `（親Issue）` の親 Issue | 明示指示がない限りクローズしない。進捗が進んでいる場合は Step 5 で本文記載を更新 |

---

### Step 4: 完了済み通常 Issue のクローズ実行（UTF-8 文字化け防止必須）

区分 **A（クローズ対象）** が 1 件以上ある場合のみ、[cldd_issue_pr_rules.md](../../rules/cldd_issue_pr_rules.md) Section 3 に従い UTF-8 で根拠コメントを添えてクローズします（区分 A が 0 件なら Step 5 へ進む）。

```bash
# UTF-8 一時ファイルでコメント投稿後にクローズし、一時ファイルを削除する例
gh issue comment <Issue番号> --body-file "<UTF-8コメント一時ファイル>"
gh issue close <Issue番号> --reason completed
```

---

### Step 5: オープン中 Epic Issue の進捗記載・チェックリスト更新（クローズ禁止）

Step 1 の監査結果および Step 4 で新たにクローズした子 Issue を踏まえ、すべてのオープン中 **Epic Issue（区分 D）** の本文を精査して記載を最新化します（**Epic 自体は絶対にクローズしない**）。

1. **更新対象の抽出観点**:
   - **残タスクチェックリストの未チェック残留（`uncheckedClosedChildren`）**: 既に `CLOSED` となっている子 Issue が `- [ ] #<番号>` のまま残っている場合 → `- [x] #<番号>` へ更新。
   - **子 Issue 一覧テーブルのステータス陳腐化（`staleTableClosedChildren`）**: テーブル内で未着手・進行中表記のまま残っているが該当子 Issue が `CLOSED` 済みの場合 → 既存表のスタイルに合わせて完了表記へ更新（依存列の前提 Issue 番号は誤更新しないこと）。
   - **進行中子 Issue の進捗反映（`inProgressChildren`）**: オープン中の子 Issue に統合ブランチマージ済み PR や OPEN PR が紐づいている場合、テーブル状態列へ反映する（チェックリストの `[ ]` は `origin/<default_branch>` 反映・クローズまで `[x]` にしない）。
   - **現状サマリ・期待される動作・更新対象仕様書の整合**: 紐づく子 Issue がすべて完了し実ファイルも完了している項目のみ `[x]` へ更新。
2. **安全な更新手順（UTF-8・既存構成保全）**:
   - 現在の本文を `gh issue view <Epic番号> --json body` で取得し、**該当行のみ部分置換**して既存の見出し・背景・未完了タスクを保全する。
   - UTF-8 JSON を標準入力で渡す `gh api --method PATCH repos/:owner/:repo/issues/<Epic番号> --input -`（またはリポジトリ外 UTF-8 一時ファイル＋`gh issue edit <Epic番号> --body-file`、使用後即削除）を使用する。

---

### Step 6: 更新後検証と完了報告

1. **クローズおよび Epic 更新結果の検証**:
   - クローズした通常 Issue: `gh issue view <Issue番号> --json number,state,closedAt,comments` で `CLOSED` と文字化けなしを確認。
   - Epic 更新の整合性再確認: `python .agents/skills/close-completed-issues/scripts/audit_open_issues.py` を再実行し、全 Epic が `OPEN` 維持かつ `unchecked but closed` / `table stale (closed)` が 0 件であることを確認。
   - `git status -sb` で一時ファイルが残留していないことを確認。
2. **ユーザーへの完了報告**:
   - 監査したオープン Issue 総数（Epic / 通常内訳）、クローズした通常 Issue 一覧（根拠付き）、進捗更新した Epic 一覧、オープン維持・要確認（保留）の内訳を簡潔に報告する。

---

## 完了チェックリスト

- [ ] `git fetch --prune` で最新の `origin/<default_branch>` を基準に監査した
- [ ] 全オープン Issue（Epic / 通常）を漏れなく取得し、Epic Issue を誤ってクローズしていない
- [ ] PR の言及だけでなく、`origin/<default_branch>` へのマージ状態および実コードベース／仕様書と照合して完了を裏付けた
- [ ] クローズ実行および Epic 本文更新を UTF-8 で安全に行い、文字化けなし・全 Epic オープン維持を確認した
- [ ] リポジトリ内に一時ファイルを残さず、監査・更新内訳をユーザーへ報告した
