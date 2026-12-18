---
description: CLDD 採用プロジェクトにおけるブランチ運用の統一ルール（cldd.yml の project.default_branch を基準としたブランチ命名規則、派生元、Epic 統合ブランチ、マージフロー）
---

# ブランチ運用ルール (CLDD Branch Rules)

本ドキュメントは、CLDD 採用プロジェクトにおけるブランチ運用の統一ルールを定めます。
プロジェクトの開発用ベースブランチは `cldd.yml` の `project.default_branch`（以下 **`<default_branch>`**、例: `main` または `develop`）を正本として参照します。

---

## 1. 開発ワークフロー

開発規模に応じて、**単一 Issue 開発フロー** と **Epic 開発フロー（統合ブランチ経由）** を使い分けます。

### 1.1 単一 Issue 開発フロー（通常）

単発の機能追加・バグ修正・ドキュメント更新など、Epic に属さない Issue は `<default_branch>` から直接枝ブランチを派生し、`<default_branch>` へマージします。

```mermaid
graph LR
    A["1. Issueを作成"] --> B["2. default_branchから枝ブランチを作成"]
    B --> C["3. Issue番号付きでコミット"]
    C --> D["4. Pull Requestを作成 (base: default_branch)"]
    D --> E["5. default_branchにマージ"]
    E --> F["6. リリース運用に従い公開/タグ付け"]
```

### 1.2 Epic 開発フロー（複数子 Issue を束ねる場合）

複数の子 Issue を束ねる Epic Issue では、実装途上の未結合変更が `<default_branch>` に直接流入するのを防ぐため、**`<default_branch>` から先に Epic 統合用ブランチ（`epic/<Epic番号>-<簡潔な説明>`）を作成し、各子 Issue の枝ブランチを統合ブランチから派生・マージ**します。全子 Issue 完了後、統合ブランチから `<default_branch>` へ統合 PR を作成し、`cldd.yml` の `loop.autonomous_mode`（既定 `epic_manual_merge`：ユーザー判断による手動確認・承認）に従ってマージします。

```mermaid
graph LR
    BASE0["default_branch (最新)"] --> EPIC["Epic 統合ブランチ作成<br/>epic/&lt;Epic番号&gt;-&lt;説明&gt;"]
    EPIC --> SUB["各子 Issue の枝ブランチ<br/>(&lt;Type&gt;/&lt;子Issue番号&gt;-&lt;説明&gt;)"]
    SUB -->|"子 Issue PR (base: epic/...)"| EPIC
    EPIC -->|"全子 Issue 完了・origin/default_branch 同期・検証後<br/>統合 PR (base: default_branch)"| BASE1["default_branch へマージ<br/>(※既定はユーザー判断)"]
```

### Step 1: Issue を作成する

- **作業開始前に必ず Issue を作成する**
- Issue には目的（Why）・作業内容（What）・完了条件・更新対象仕様書を記載する
- Issue 番号はコミットメッセージとブランチ名で使用する

### Step 2: ベースブランチから枝ブランチを作成する

自律開発ループでは [cldd_loop_rules.md](cldd_loop_rules.md) Section 4 に従い、`.cldd/tools/worktree_manager.py` による専用ワークツリー作成を既定とします。

#### 単一 Issue の場合（`<default_branch>` から派生）

```bash
python .cldd/tools/worktree_manager.py create \
  --issue 12 \
  --branch "feat/12-user-authentication" \
  --base "<default_branch>"
```

#### Epic 配下の子 Issue の場合（Epic 統合ブランチから派生）

```bash
# Epic 着手時に 1 度だけ統合ブランチを作成・Push（親リポジトリ非干渉）
git fetch origin "<default_branch>"
git branch "epic/40-search-redesign" "origin/<default_branch>"
git push -u origin "epic/40-search-redesign"

# 各子 Issue の枝ブランチは最新の Epic 統合ブランチから専用ワークツリーで作成
python .cldd/tools/worktree_manager.py create \
  --issue 41 \
  --branch "feat/41-search-indexer" \
  --base "epic/40-search-redesign"
```

- 単一 Issue は必ず **最新の `<default_branch>`** から、Epic 子 Issue は必ず **最新の Epic 統合ブランチ（`epic/<Epic番号>-<説明>`）** から作成する。
- 枝ブランチの命名規則は Section 2 に従う。

### Step 3: Issue 番号を含めてコミットする

```bash
git add <ファイル>
git commit -m "feat: ✨ #12 ユーザー認証機能を追加する"
```

- `cldd.yml` の `git.require_issue_number` が `true`（既定）の場合、コミットメッセージには **必ず Issue 番号を含める**。
- コミットメッセージのフォーマットは [cldd_git_rules.md](cldd_git_rules.md) を参照。

### Step 4: Pull Request を作成する

- **単一 Issue PR / Epic 統合 PR**: マージ先は **必ず `<default_branch>`** に指定する。
- **Epic 子 Issue PR**: マージ先は **当該 Epic の統合ブランチ（`epic/<Epic番号>-<説明>`）** に指定する。
- GitHub CLI を使用する場合は、`gh pr create --base "<default_branch>"` または `gh pr create --base "epic/<Epic番号>-<説明>"` のように `--base` オプションで明示的に指定する。
- PR の説明に Issue への参照を含める（例: `Closes #12`）。

### Step 5: マージする

- **単一 Issue PR**: レビュー完了後、`<default_branch>` にマージし、枝ブランチを削除する。
- **Epic 子 Issue PR**: 独立レビュー完了後、Epic 統合ブランチへ直列マージし、子 Issue 枝ブランチおよびワークツリーを削除する。
- **Epic 統合 PR（`epic/<Epic番号>-<説明>` → `<default_branch>`）**: 全子 Issue 完了・`origin/<default_branch>` 追従同期・全検証合格後、既定ではユーザー判断による確認・承認を経て `<default_branch>` へマージし、統合ブランチを削除する。
- 開発用ブランチ（例: `develop`）とリリース用ブランチ（例: `main`）を分離するプロジェクトでは、リリース時に開発用ブランチからリリース用ブランチへマージ・タグ付けを行う（詳細は `.agents/rules/project_rules.md` 参照）。

---

## 2. ブランチ命名規則

```text
<Type>/<Issue番号>-<簡潔な説明>
```

### 許可される `<Type>` 一覧

許可される `<Type>` は `cldd.yml` の `git.branch_types` を正本とします。

- **通常 Issue / Epic 子 Issue（標準）**: `feat` / `fix` / `docs` / `refactor` / `test` / `chore`
  - ※ 既定設定（`git.branch_types`）では補助用途として `style` / `feature` も許容します。新規作成時は原則上記の標準 Type を使用してください。
- **Epic 統合ブランチ専用**: `epic`
- **未定義 Type の禁止**: `cldd.yml` の `git.branch_types` に未登録の Type（例: `perf/*` 等）は `.cldd/tools/worktree_manager.py` で規約違反エラーとなります。パフォーマンス改善や UI 改修などは、Section 3 の推奨マッピングに従って `fix/*` または `feat/*` 等を選定してください。

### 例

```text
epic/40-search-redesign
feat/12-user-authentication
fix/34-timeout-handling
docs/56-update-readme
refactor/78-service-layer-cleanup
test/90-add-unit-tests
chore/95-update-ci-workflow
```

---

## 3. ブランチの種類

| ブランチ | 用途 | 備考 |
| :--- | :--- | :--- |
| `<default_branch>`（例: `main` / `develop`） | 開発の統合ベースブランチ | 直接コミット禁止。単一 Issue 枝ブランチおよび Epic 統合ブランチの派生元・最終マージ先 |
| `epic/*` | Epic 統合用ブランチ | `<default_branch>` から作成（`epic/<Epic番号>-<簡潔な説明>`）。Epic 配下の全子 Issue の派生元・マージ先となり、全子 Issue 完了後に `<default_branch>` へ統合 PR で反映 |
| `feat/*` | 新機能の開発・機能改善・UI 改修用 | 単一 Issue は `<default_branch>`、Epic 子 Issue は `epic/*` から作成 |
| `fix/*` | バグ修正・問題解消を伴う最適化用 | 単一 Issue は `<default_branch>`、Epic 子 Issue は `epic/*` から作成 |
| `docs/*` | ドキュメント修正・仕様書同期用 | 単一 Issue は `<default_branch>`、Epic 子 Issue は `epic/*` から作成 |
| `refactor/*` | リファクタリング用 | 単一 Issue は `<default_branch>`、Epic 子 Issue は `epic/*` から作成 |
| `test/*` | テスト追加・拡充・安定化用 | 単一 Issue は `<default_branch>`、Epic 子 Issue は `epic/*` から作成 |
| `chore/*` | 設定変更・メンテナンス用 | 単一 Issue は `<default_branch>`、Epic 子 Issue は `epic/*` から作成 |

### Issue タイトル種別ごとの推奨ブランチ Type マッピング

| Issue タイトル種別 | 推奨ブランチ Type | 選定ガイド |
| :--- | :--- | :--- |
| `[機能追加]` / `[機能改善]` / `[UI改修]` | `feat/*` | 新機能追加、既存機能の拡張、UI レイアウト・操作性の改修 |
| `[バグ修正]` | `fix/*` | 不具合・クラッシュ・異常挙動の修正 |
| `[パフォーマンス改善]` | `fix/*` または `feat/*` | 遅延・メモリリーク等の不具合／劣化解消を伴う最適化は `fix/*`、新規キャッシュ・最適化機構の導入は `feat/*` を使用 |
| `[リファクタ]` / `[リファクタリング]` | `refactor/*` | 外部仕様を変えない内部構造整理・保守性向上 |
| `[ドキュメント]` / `[仕様書]` / `[検討・仕様策定]` | `docs/*` | README・設計書・仕様書・運用ドキュメントの更新 |
| `[テスト]` | `test/*` | 単体テスト・結合テストの追加・拡充・安定化 |
| `[雑務]` / `[保守]` / `[環境構築]` | `chore/*` | ビルド設定・CI・依存パッケージ・開発補助ツールのメンテナンス |
| `[Epic]` | `epic/*` | 複数子 Issue を束ねる Epic 統合ブランチ専用 |

> **注意**: 枝ブランチおよび Epic 統合ブランチは必ず `cldd.yml` の `project.default_branch`（Epic 子 Issue の場合は `epic/*`）から作成し、ベースブランチ上での直接作業は行わないこと。
