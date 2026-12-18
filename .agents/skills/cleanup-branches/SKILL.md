---
name: cleanup-branches
description: cldd.yml の project.default_branch・worktree・GitHub PR 状態と照合してマージ済みの不要なローカル／リモートブランチを安全に削除し、ローカルのベースブランチを最新化するスキル。ブランチの整理・マージ済みブランチの一括削除・不要ブランチの棚卸しを依頼された際に使用する。
---

# ブランチ整理・マージ済みブランチ削除スキル (cleanup-branches)

このスキルは、ローカルブランチおよびリモートブランチ（`origin`）を **`origin/<default_branch>`**（`cldd.yml` の `project.default_branch`）・worktree・GitHub PR 状態と照合し、**保護すべきブランチを一切傷つけずにマージ済み不要ブランチを安全に整理する** ための標準手順を定義します。

本スキルは [cldd_branch_rules.md](../../rules/cldd_branch_rules.md) および `cldd.yml`（`project.default_branch`）に基づき、マージ済み判定を常に **`origin/<default_branch>` を基準** に実施します。

---

## 安全ガード（厳守事項）

1. **保護ブランチは絶対に削除しない**:
   - `<default_branch>`・`main`・`develop`・`master`（および `origin/HEAD`）
   - 現在チェックアウト中のブランチ（メイン worktree および `.agent_worktrees/*` を含む **全 worktree** でチェックアウト中のブランチ）
   - GitHub 上の **Open PR** の `headRefName` および `baseRefName` に該当するブランチ（レビュー待ち PR や進行中 Epic 統合ブランチ `epic/*` 等）
2. **マージ済み判定は `git merge-base --is-ancestor <ref> origin/<default_branch>` で厳密検証する**:
   - `git branch -d` は現在の `HEAD` 基準で判定するため、削除直前に必ず `git merge-base --is-ancestor <ref> origin/<default_branch>` が終了コード `0` であることを確認する。
   - `gh pr list --state open` の取得に失敗した場合は、Open PR 保護が不完全になるため削除を実行せずユーザーへ報告して停止する。
3. **削除範囲・未マージブランチの扱いは事前にユーザー確認を取る**:
   - リモートブランチ（`origin/*`）の削除および未マージブランチ（CLOSED 未マージ PR・PR 未作成・Squash マージ疑い等）の削除は、ユーザーが初回依頼で明示指定していない限り、必ず現状サマリーを提示して確認を取ってから実行する。
4. **未コミット変更や作業ツリーを破壊しない**:
   - ブランチ切り替え（`git checkout`）は不要。ローカル `<default_branch>` の最新化も、他ブランチをチェックアウトしたまま `git fetch origin "<default_branch>:<default_branch>"`（fast-forward のみ）で安全に行う。

---

## ワークフロー手順

### Step 1: リモート同期と読み取り専用監査スクリプトの実行

1. まずリモート参照を最新化し、リモート上で既に削除済みの追跡参照を整理します（作業ブランチは切り替え不要）。
   ```bash
   git fetch --all --prune
   ```
2. 同梱の読み取り専用監査スクリプト [audit_branches.py](./scripts/audit_branches.py) を実行します（`cldd.yml` の `project.default_branch` を自動読込して基準参照を解決します。別参照を指定する場合は `--base` で上書き可能）。
   ```bash
   python .agents/skills/cleanup-branches/scripts/audit_branches.py
   ```
   - 機械処理が必要な場合は `--json` または `--json-out <一時ファイルパス>`（UTF-8 BOM なし出力）も利用できます。

監査スクリプトは以下の 4 区分と `<default_branch>` 同期状態を出力します。

| 区分 | 判定基準 | 扱い |
| :--- | :--- | :--- |
| **[A] 保護対象** | `<default_branch>` / `main` / `develop` / チェックアウト中（全 worktree 含む）/ Open PR の head・base | **削除禁止（必ず保持）** |
| **[B] マージ済み（ローカル）** | `origin/<default_branch>` の祖先かつ [A] 以外 | ローカル削除候補 |
| **[C] マージ済み（リモート）** | `origin/<default_branch>` の祖先かつ [A] 以外 | リモート削除候補 |
| **[D] 未マージ（要確認）** | `origin/<default_branch>` の祖先ではなく [A] 以外（CLOSED PR / PR なし / Squash マージ済み疑い等） | 既定では保持（ユーザー明示承認時のみ削除） |

- `[B]`・`[C]`・`[D]` がいずれも 0 件で、ローカル `<default_branch>` も最新であれば、その旨を報告して終了します。

---

### Step 2: ユーザーへ現状サマリーを提示し削除方針を確認

ユーザーが初回メッセージで「ローカルのみ／リモートも含める」「未マージの扱い」を明示していない場合は、以下を簡潔に提示して確認します。

- 保持するブランチ（[A] の一覧と理由：Open PR 番号、worktree パス等）
- マージ済み削除候補の件数（ローカル [B] 件数・リモート [C] 件数）とローカル `<default_branch>` の遅れ件数
- 未マージ要確認ブランチ（[D]）の一覧（最終コミット日・関連 PR 状態）

---

### Step 3: ローカル `<default_branch>` の最新化とマージ済みローカルブランチ削除

1. **ローカル `<default_branch>` の最新化（`behind > 0` の場合）**:
   - 現在 `<default_branch>` 以外のブランチにいる場合（かつ他 worktree で `<default_branch>` を使用していない場合）：
     ```bash
     git fetch origin "<default_branch>:<default_branch>"
     ```
   - 現在 `<default_branch>` をチェックアウト中の場合：
     ```bash
     git pull --ff-only origin "<default_branch>"
     ```
   - ※ローカル `<default_branch>` が `ahead > 0` で fast-forward できない場合は無理に書き換えず、ユーザーへ報告する。
2. **マージ済みローカルブランチ（[B]）の安全削除**:
   - 保護リスト（[A] および残置指定の [D]）を明示的に除外したうえで、1 件ずつ `git merge-base --is-ancestor "<branch>" "origin/<default_branch>"` が成功（終了コード `0`）することを確認してから `git branch -d "<branch>"`（他ブランチ滞在中により `-d` が拒否された場合のみ、祖先確認通過を条件に `git branch -D "<branch>"`）を実行します。

---

### Step 4: マージ済みリモートブランチ削除（承認時）

リモート削除が承認された場合、保護リスト除外および `git merge-base --is-ancestor "origin/<branch>" "origin/<default_branch>"` の再検証を通過したブランチのみを削除します。

```bash
git push origin --delete <verified_branch_1> <verified_branch_2>
git fetch --all --prune
```

---

### Step 5: 未マージ要確認ブランチ削除（明示承認時のみ）

ユーザーが特定の未マージブランチ（[D]）の削除を明示的に指示した場合のみ、保護対象（[A]）に含まれていないことを再確認のうえ削除します。

```bash
git branch -D "<branch>"
# リモート削除（承認時かつ存在する場合）
git push origin --delete "<branch>"
git fetch --all --prune
```

---

### Step 6: 事後検証と完了報告

1. **事後検証**:
   ```bash
   python .agents/skills/cleanup-branches/scripts/audit_branches.py
   git branch -vv
   git branch -r
   ```
   - 削除対象に指定したマージ済みブランチが 0 件であること、保護対象がすべて維持されていること、ローカル `<default_branch>` が同期済み（`behind=0`）であることを確認します。
2. **ユーザーへの完了報告**:
   - ローカル `<default_branch>` 更新結果、削除したローカル／リモート件数、整理後の残存ブランチ一覧、削除したブランチ一覧を簡潔に報告します。

---

## 完了チェックリスト

- [ ] `git fetch --all --prune` と `audit_branches.py` で最新の `origin/<default_branch>`・worktree・Open PR 状態を監査した
- [ ] `<default_branch>`・`main`・`develop`・チェックアウト中（全 worktree 含む）・Open PR の head/base ブランチを保護対象から外していない
- [ ] リモート削除および未マージブランチの扱いについてユーザー方針を確認した
- [ ] すべてのマージ済み削除対象に対して `git merge-base --is-ancestor <ref> origin/<default_branch>` を検証してから削除した
- [ ] 整理後に `audit_branches.py` / `git branch -vv` / `git branch -r` で残存ブランチと `<default_branch>` 同期状態を検証し報告した
