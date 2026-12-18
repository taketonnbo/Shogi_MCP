---
description: CLDD 採用プロジェクトにおける Git 操作ルール（Semantic Commit 規約、分割コミット粒度、.gitignore 保護、コミット前チェック）
---

# Git 操作ルール (CLDD Git Rules)

本ドキュメントは、CLDD 採用プロジェクトにおける Git 操作の統一ルールを定めます。
許可される `commit_types`・`require_issue_number`・`max_subject_length` はリポジトリルートの `cldd.yml`（`git` セクション）を正本として参照します。

---

## 1. コミットメッセージ

### 1.1 フォーマット

Semantic Commit Message 形式を採用します。

```text
<Type>: <Emoji> #<Issue Number> <Subject>
```

- **Type** と **Subject** は **必須**
- **Issue Number** は `cldd.yml` の `git.require_issue_number: true`（既定）のとき **必須**（Issue がある場合は必ず紐付ける）
- **Emoji** は **任意**

#### 例

```text
feat: ✨ #12 ユーザー認証機能を追加する
fix: 🐛 #34 タイムアウト時のリトライ境界条件を修正する
docs: 📝 #45 README にセットアップ手順を追記する
refactor: ♻️ #56 検索サービス層の共通処理を整理する
```

### 1.2 Type 一覧

既定で許可される Type は `cldd.yml` の `git.commit_types` に定義された以下の 7 種です（未許可 Type は `.cldd/tools/check_commit_messages.py` でエラーとなります）。

| Type | 説明 | 用途の例 |
| :--- | :--- | :--- |
| `feat` | ユーザー向けの機能の追加や変更 | 新機能追加、API/UI 拡張 |
| `fix` | ユーザー向けの不具合の修正 | バグ修正、クラッシュ・劣化対応 |
| `docs` | ドキュメントの更新 | README 更新、仕様書同期、コメント追加 |
| `style` | フォーマットなどのスタイルに関する修正 | コード整形、空白・インデント調整 |
| `refactor` | リファクタリングを目的とした修正 | コード構造の改善（外部振る舞いの変更なし） |
| `test` | テストコードの追加や修正 | 単体テスト・結合テストの追加や改善 |
| `chore` | プロダクション挙動に影響しない保守・設定変更 | `.gitignore` 更新、CI 設定、依存関係・開発ツール更新 |

### 1.3 Subject（変更内容）のルール

- **現在形（または命令形）** で記述する（日本語なら「◯◯した」ではなく「◯◯する」、英語なら `"Add ..."` / `"Fix ..."` 等）
- 最大文字数は `cldd.yml` の `git.max_subject_length`（既定 `100` 文字）以内とし、簡潔かつ具体的に記述する
- 変更内容がひと目で分かるように書く

#### 良い例

```text
feat: ✨ #12 検索結果の並び替え機能を追加する
fix: 🐛 #34 空入力時のバリデーション例外を修正する
refactor: ♻️ #56 通知パイプラインの共通処理を抽出する
```

#### 悪い例

```text
fix: バグを修正する             ← 何のバグか分からない
feat: 機能追加                  ← 何の機能か分からない
refactor: リファクタリングする   ← 何を改善したか分からない
```

### 1.4 Description（詳細説明）

- 任意ですが、変更の意図（Why）や設計判断の補足を残したい場合は空行を挟んで記述します。
- 背景の正本は Issue や Pull Request に記載し、コミットメッセージには Issue 番号を紐付ける方針とします。

---

## 2. ブランチ運用

ブランチの命名規則・派生元・Epic 統合ブランチ・マージフローは [cldd_branch_rules.md](cldd_branch_rules.md) を参照してください。

---

## 3. コミットの粒度

- コミットの粒度は **対応内容（レイヤー・責務・変更種別）ごとに意味のある単位で分割する** ことを基本とします。
- **`git add .` による巨大な単一コミットは禁止** とします。複数レイヤー・複数責務・数百行超の変更を 1 コミットへ混ぜないでください。
  - ❌ 悪い例：「ログ出力を追加し、UI のバグを修正し、新機能とテストと仕様書をすべて 1 コミットにまとめた」
  - ✅ 良い例：「ロジック実装」「UI/API 連携」「テスト追加」「仕様書同期」のようにストーリーを追える単位で分割
- 1 行ごとに細かすぎるコミットにする必要はありませんが、**レビュアーがコミット一覧を見たときに変更の「ストーリー」や「意図」が明確に分かる** 粒度を意識してください。
- Push 済み・レビューコメントが紐づいている PR では、履歴書き換え（`git push --force`）を行わず、追加コミットを論理単位で積みます。

---

## 4. その他のルール

### 4.1 Merge / Revert コミット

- Merge Commit や Revert Commit は本フォーマットに従う必要はありません（Git のデフォルトメッセージをそのまま使用可）。

### 4.2 `.gitignore` 保護と不要ファイル混入防止

以下は必ず Git の追跡対象外とし、誤ってステージング・コミットしてはなりません：

- CLDD 作業用一時ディレクトリ（`cldd.yml` の `git.worktree_dir`・`git.log_dir`、既定 `.agent_worktrees/`・`.agent_logs/`）
- 各技術スタックのビルド成果物・依存キャッシュ・仮想環境・IDE 設定（例: `node_modules/`, `dist/`, `build/`, `.venv/`, `__pycache__/`, `target/` 等。詳細は `.agents/rules/project_rules.md` および `.gitignore` 参照）
- 秘密情報・認証情報・ローカル環境変数ファイル（`.env`, `*.key`, `*.pem`, クレデンシャルファイル等）
- 一時的な PR/Issue 本文ファイルや調査メモファイル

### 4.3 コミット前の確認事項

1. `git status` で意図しないファイル・未追跡ファイルが含まれていないか確認する。
2. `git diff --cached` でステージング済みの変更内容を確認する。
3. 統合検証（`python .cldd/tools/verify_loop.py --full --base "<BaseBranch>" --prefer-origin-base`）が通ることを確認する。
4. コミットメッセージがフォーマットに沿っているか `.cldd/tools/check_commit_messages.py` で機械確認する：
   - 単体メッセージ事前検証: `python .cldd/tools/check_commit_messages.py --message "<コミットメッセージ>"`
   - Push / PR 作成前のブランチ全体検証: `python .cldd/tools/check_commit_messages.py --base "<BaseBranch>" --prefer-origin-base`
