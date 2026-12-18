---
name: generate-detailed-issue
description: GitHub Issue の新規作成および更新を行うスキル。コードベース・原典（Canon）・異本仕様書・既存 Issue の事前調査、5セクション必須構成、cldd.yml と gh label list に基づくラベル選定、Epic 作成時の GitHub Sub-issues 紐づけ、および UTF-8 文字化け防止手順を提供する。
---

# 詳細 Issue 作成・更新スキル (generate-detailed-issue)

GitHub Issue を新規作成または更新する際は、必ず事前にコードベース・原典（`spec.canon_dir`）・異本仕様書（`spec.root`）・既存 Issue を調査し、実装者が迷わず着手できる粒度と適切なラベル（タグ）を備えて作成してください。

本スキルは [cldd_issue_pr_rules.md](../../rules/cldd_issue_pr_rules.md)・[cldd_rules.md](../../rules/cldd_rules.md)・`cldd.yml`・`.agents/rules/project_rules.md` を正本とし、具体的な調査・ラベル選定・CLI 操作手順を定義します。

---

## ワークフロー手順

### 1. 事前調査（Investigate First）

本文を書く前に、以下の 5 点を必ず確認します。

1. **リポジトリの最新ラベル一覧と `cldd.yml` 確認**:
   - `cldd.yml` の `github.labels`・`spec` セクションを確認し、`gh label list` を実行して現在利用可能なラベル名と説明を確認します。
2. **関連する既存 Issue の確認**:
   - `gh issue list --state all --limit 40` 等で重複 Issue や親/関連 Issue（Epic や類似機能）がないかを確認し、リンク対象を特定します。
3. **コードベース調査**:
   - 変更対象となるレイヤー・モジュール・テストの実ファイルを読み込み、正確なファイルパスおよびシンボル名（クラス・関数・型・エンドポイント・設定キー等）を把握します。
4. **関連原典（Canon）および 3 桁要件 ID（`CN-*-*`）の確認（必須）**:
   - `<spec.canon_dir>/index.md` および該当する原典ファイルを読み込み、本 Issue が関係する原典ファイルパスと 3 桁要件 ID（`CN-<AREA>-NNN` / `CN-<AREA>-INV-NNN`）を特定します。
   - **権限分離の注意**: 確定済み原典（`spec.canon_dir`）は人間のみ編集・確定可能です。原典の追加・改定が必要な Issue の場合は、[distill-canon](../distill-canon/SKILL.md) による `spec.canon_draft_dir` へのドラフト／RFC 提案、または人間による確定を前提とする旨を明記します。
5. **関連異本仕様書（Variant）の確認（必須）**:
   - [cldd_rules.md](../../rules/cldd_rules.md) および `spec.spec_map` を確認します。
   - 変更予定のファイルパスが特定できたら `python .cldd/tools/check_spec_sync.py --files <変更予定ファイルパス...>` を実行し、該当する異本仕様書（Primary / Related）を漏れなく洗い出します。

---

### 2. タイトル命名規則

タイトルは内容が一目で分かる簡潔な表現とし、先頭に半角 `[]` の種別プレフィックスを付与します（正本: [cldd_issue_pr_rules.md](../../rules/cldd_issue_pr_rules.md) Section 1.1）。

- `[機能追加]` / `[機能改善]` / `[機能変更]`
- `[UI改修]` / `[UI変更]`
- `[バグ修正]` / `[不具合修正]`
- `[パフォーマンス改善]`
- `[リファクタ]` / `[リファクタリング]`
- `[検討・仕様策定]`
- `[Epic]`

---

### 3. ラベル（タグ）付与ルール

Issue 作成時（および更新時）は、`cldd.yml` の `github.labels` と `gh label list` で実在確認したラベルのみを `--label` で付与します。

- **種別ラベル**: `github.labels.enhancement`（既定 `enhancement`）、`github.labels.bug`（既定 `bug`）、`github.labels.documentation`（既定 `documentation`）、`github.labels.epic`（既定 `epic`）から該当するものを選択。
- **領域ラベル**: `github.labels.areas` および `gh label list` に登録された領域ラベル（例: `area:core`, `area:api`, `area:ui`, `area:spec` 等）から該当するものを 1 つ以上付与（未登録の場合は存在するラベル体系に従う）。
- **プロジェクト固有ラベル**: フェーズ・優先度ラベル等の運用がある場合は `.agents/rules/project_rules.md` および `gh label list` に従う。

> **注意**: リポジトリに存在しないラベル名は指定しないでください。新設が必要と思われる場合のみユーザーへ提案してください。

---

### 4. Issue 本文の構成（5 セクション必須）

[cldd_issue_pr_rules.md](../../rules/cldd_issue_pr_rules.md) Section 1.2 に従い、以下の 5 セクション構成で記述します。

1. **`### 1. 概要 (Overview)`**: 背景（Background）と目的（Objective）を簡潔に記載。
2. **`### 2. 実装内容 (Implementation Details)`**: レイヤー・コンポーネントごとにグループ化し、**明示的なファイルパス**・具体的なコードシンボル・実装上の注意点・チェックボックス（`- [ ]`）を記載。
3. **`### 3. 期待される動作 (Expected Behavior)`**: 受け入れ条件をチェックボックス（`- [ ]`）で列挙（バグ修正時は再現手順・デグレ防止項目を併記）。
4. **`### 4. 更新対象の仕様書 (Target Specs)`【必須】**:
   - 関連原典（`spec.canon_dir`）と 3 桁要件 ID（`CN-*-*` / `CN-*-INV-*`）を明記。
   - `python .cldd/tools/check_spec_sync.py --files ...` の結果に基づき、更新対象異本仕様書をチェックボックス形式で明記。
   - 更新不要な場合は省略せず「なし（理由: ...）」と明記。
5. **`### 5. 関連Issue (Related Issues)`**: 親 Issue（Epic）・前提／後続依存 Issue・関連 Issue をリンク（該当なしは「なし」）。

---

### 5. GitHub CLI での作成・更新（UTF-8 文字化け防止必須）

[cldd_issue_pr_rules.md](../../rules/cldd_issue_pr_rules.md) Section 3 に従い、本文は UTF-8（BOM なし）の一時ファイル（リポジトリ外など `git status` を汚さない場所）へリテラル書き込みして `--body-file` 経由で実行し、実行後に一時ファイルを確実に削除します。

```bash
gh issue create \
  --title "[機能追加] タイトルをここに記載" \
  --body-file "<UTF-8の一時本文ファイルパス>" \
  --label "enhancement" --label "area:core"
```

---

### 6. Epic Issue へのサブ Issue 紐づけ（GitHub Sub-issues）【Epic 関連時必須】

[cldd_issue_pr_rules.md](../../rules/cldd_issue_pr_rules.md) Section 1.4 に従い、Epic Issue を新規作成した場合、または既存 Epic 配下に子 Issue を追加した場合は、本文記載に加えて **必ず GitHub Sub-issues API で親 Epic に子 Issue を紐づけます**。

- **`sub_issue_id` の注意点**: Issue 番号（`number`）ではなく、子 Issue の **REST API 内部データベース ID（`id`: 整数）** を指定します。
- **`-F` オプションの必須指定**: 文字列扱いとなる `-f` ではなく、整数として JSON 送信する **`-F`** を使用します。
- **別親への既存紐づけ時の注意**: 既存 Issue がすでに別の親 Issue に紐づいている場合は、無断で `replace_parent=true` による親付け替えを行わずユーザーへ確認します。

```bash
# OS 非依存 Python スクリプトによる Sub-issues 紐づけ例
python -c "
import subprocess, sys
epic_num = sys.argv[1]
for sub_num in sys.argv[2:]:
    sub_id = subprocess.check_output(['gh', 'api', f'repos/:owner/:repo/issues/{sub_num}', '--jq', '.id'], text=True).strip()
    subprocess.run(['gh', 'api', '--method', 'POST', f'repos/:owner/:repo/issues/{epic_num}/sub_issues', '-F', f'sub_issue_id={sub_id}', '--silent'], check=True)
" <Epic番号> <子Issue番号1> <子Issue番号2>
```

---

### 7. 作成・更新後の検証

コマンド実行直後に、必ず作成・更新した Issue を取得して目視確認します。

```bash
gh issue view <Issue番号>

# Epic Issue（または Epic 配下の子 Issue）の場合は GitHub Sub-issues 紐づけ状態も確認
gh api "repos/:owner/:repo/issues/<Epic番号>/sub_issues" --paginate --jq 'map({number, title, state})'
```

以下を確認してからユーザーへ報告してください：
- タイトルおよび本文の文字化けがないこと
- 5 セクション構成（特に `4. 更新対象の仕様書 (Target Specs)` と関連原典・`CN-*-*`）が漏れなく揃っていること
- 適切なラベルが付与されていること
- Epic 関連の場合、対象の子 Issue がすべて GitHub Sub-issues として親 Epic に紐づいていること
- リポジトリ内に一時ファイルが残っていないこと
