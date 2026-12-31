---
description: CLDD 採用プロジェクトにおける Issue および Pull Request (PR) 作成基準、5 セクション必須フォーマット、ラベル運用（cldd.yml 連携）、Epic サブ Issue 紐づけ、PR 作成前セルフレビュー観点、レビュー重要度基準、および gh CLI UTF-8 文字化け防止規約
---

# Issue および Pull Request (PR) 作成ルール (CLDD Issue & PR Rules)

本ドキュメントは、CLDD 採用プロジェクトにおける GitHub Issue と Pull Request の作成基準、ラベル運用、PR 作成前セルフレビュー観点、およびレビュー重要度基準の正本を定めます。
作業（機能追加、バグ修正、UI 改修、リファクタリング、設計策定など）を開始する際は、原則として事前に Issue を作成してください。

---

## 1. Issue の作成ルール

### 1.1 タイトルの付け方

タイトルは作業内容がひと目で分かる簡潔な表現とし、先頭に半角の角括弧 `[]` で種別プレフィックスを付与します（プロジェクト固有の英語／日本語方針がある場合は `.agents/rules/project_rules.md` に従う）。

| プレフィックス例 | 用途 |
| :--- | :--- |
| `[機能追加]` | 新しい機能の追加 |
| `[機能改善]` / `[機能変更]` | 既存機能の使い勝手・挙動改善・仕様変更 |
| `[バグ修正]` / `[不具合修正]` | 不具合・エラーの修正 |
| `[UI改修]` / `[UI変更]` | 画面レイアウトや見た目の改善 |
| `[パフォーマンス改善]` | 起動速度・応答時間・メモリ・CPU 負荷の改善 |
| `[リファクタ]` / `[リファクタリング]` | 振る舞いを変えないコード整理・構造改善 |
| `[検討・仕様策定]` | 仕様検討・ドキュメント整備が主目的のタスク |
| `[Epic]` | 複数のサブ Issue を束ねる親 Issue |

### 1.2 本文の必須構成（5 セクション）

Issue 本文には、意図・変更範囲・仕様書影響を後から正確に追跡できるよう、以下の 5 セクションを必ず記載します。

1. **`### 1. 概要 (Overview)`**
   - 背景（現状の課題）と目的（達成したいゴール）を簡潔に記載します。
2. **`### 2. 実装内容 (Implementation Details)`**
   - 具体的な変更アプローチをレイヤーやコンポーネントごとに箇条書きで記載します。
   - 変更・新規作成するファイルパスおよび関連するモジュール・関数・クラス・エンドポイント名を明記し、複数ステップはチェックボックス（`- [ ]`）で分割します。
3. **`### 3. 期待される動作 (Expected Behavior)`**
   - 実装後に満たすべき完了条件をチェックボックス（`- [ ]`）で記載します（バグ修正時は再現手順も併記）。
4. **`### 4. 更新対象の仕様書 (Target Specs)`【必須】**
   - [cldd_rules.md](cldd_rules.md) に従い、`python .cldd/tools/check_spec_sync.py --files <変更予定ファイル...>` で該当する異本（`spec.basic_design_dir`・`spec.detailed_design_dir` 配下）を確認し、更新対象パスをチェックボックス形式で記載します。
   - 関連する **原典（`spec.canon_dir`）および 3 桁要件 ID（`CN-*-*` / `CN-*-INV-*`）** がある場合は必ず明記します（確定済み原典は人間のみ編集可のため、原典改定が必要な場合は [distill-canon](../skills/distill-canon/SKILL.md) によるドラフト／RFC 提案または人間による確定を前提とします）。
   - 仕様変更を伴わない内部変更等で更新不要な場合は、省略せず **「なし（理由: ...）」** と明記します。
5. **`### 5. 関連Issue (Related Issues)`**
   - 親 Issue（Epic）や関連 Issue がある場合はリンクします（例: `- 親Issue: #1`）。

#### テンプレート例

```markdown
### 1. 概要 (Overview)
- **背景 (Background)**: 現状の課題を簡潔に記載します。
- **目的 (Objective)**: 本 Issue で達成したいゴールを記載します。

### 2. 実装内容 (Implementation Details)
- **コアロジック / サービス層** (`src/settings/service.*`)
  - [ ] 設定項目の追加と永続化処理
- **インターフェース / UI 層** (`src/ui/settings.*`)
  - [ ] 設定入力コントロール追加とバリデーション連携

### 3. 期待される動作 (Expected Behavior)
- [ ] 設定値を変更すると即座に反映され、再起動後も設定が保持されること。

### 4. 更新対象の仕様書 (Target Specs)
- 関連する原典: `<spec.canon_dir>/.../settings.md`（`CN-SET-001`）
- [ ] `<spec.basic_design_dir>/.../settings.md`

### 5. 関連Issue (Related Issues)
- 親Issue: #1
```

> **補足（バグ報告フォーム）**: GitHub Issue Forms を採用するリポジトリ（CLDD リポジトリ自身の `.github/ISSUE_TEMPLATE/bug_report.yml` を参考）では、上記 5 セクション構成・4 段階重要度基準（Section 2.4）・`spec.*` パス中立表記へ準拠したフォームを利用してください。

### 1.3 ラベル（タグ）運用ルール

Issue 作成時は、**`cldd.yml` の `github.labels` 定義** および **`gh label list` による実在確認** に基づき、適切なラベルを組み合わせて付与します。リポジトリに存在しないラベル名は指定しないでください。

- **種別ラベル（`cldd.yml` 既定）**:
  - `github.labels.enhancement`（既定: `enhancement`）: 機能追加・改善・UI 改修・リファクタリング
  - `github.labels.bug`（既定: `bug`）: バグ・不具合修正
  - `github.labels.documentation`（既定: `documentation`）: ドキュメント作成・更新のみが目的の場合
  - `github.labels.epic`（既定: `epic`）: 複数のサブ Issue を束ねる親 Issue
- **領域ラベル（`github.labels.areas`）**:
  - `cldd.yml` の `github.labels.areas` および `gh label list` に登録された領域ラベル（例: `area:core`, `area:api`, `area:ui`, `area:spec` 等）から該当するものを 1 つ以上付与する。
- **その他プロジェクト固有ラベル（フェーズ・優先度等）**:
  - `.agents/rules/project_rules.md` および `gh label list` に定義がある場合はそれに従う。

### 1.4 Epic Issue とサブ Issue の紐づけルール（GitHub Sub-issues）【必須】

複数の子 Issue を束ねる Epic Issue（`epic` ラベル／`[Epic]` プレフィックスを付与する親 Issue）を作成する際は、本文内のチェックリストや一覧表での記載だけにとどめず、**必ず GitHub の Sub-issues（サブ Issue）機能で親 Epic に子 Issue を紐づける**ことを必須ルールとします。

- **Epic Issue 新規作成時**: 配下となる子 Issue をすべて作成（または既存 Issue を特定）したうえで、親 Epic に対して GitHub Sub-issues として紐づけます。
- **既存 Epic への子 Issue 追加時**: 既存の Epic 配下に新しい子 Issue を起票した場合も、同様に親 Epic へ GitHub Sub-issues として紐づけます。
- **他親への既存紐づけ時の注意**: GitHub Sub-issues では 1 つの子 Issue が同時に属せる親 Issue は 1 つのみです。既存 Issue がすでに別の親 Epic に紐づいている場合は、無断で親を付け替えずユーザーへ確認してください。
- **CLI での具体的な紐づけ・確認手順**: [generate-detailed-issue](../skills/generate-detailed-issue/SKILL.md) Section 6 を参照してください。

---

## 2. Pull Request (PR) の作成ルール

作業が完了し、ベースブランチ（原則 `cldd.yml` の `project.default_branch`、Epic 子 Issue の場合は当該 Epic の統合ブランチ）へマージする際は Pull Request を作成します。

### 2.1 Base ブランチ・ブランチ命名・タイトル規約

- **Base ブランチ（原則）**: `cldd.yml` の `project.default_branch`（`<default_branch>`）を指定します。
- **例外規定（Epic 配下の子 Issue PR）**: Epic Issue 配下の子 Issue に限り、マージ先（Base ブランチ）は **`<default_branch>` ではなく当該 Epic の統合ブランチ（`epic/<Epic番号>-<簡潔な説明>`）** を指定します。全子 Issue の統合ブランチへのマージ完了後、改めて統合ブランチから `<default_branch>` へ最終統合 PR を作成します。
- **PR タイトル命名規則**: `[機能追加]` / `[バグ修正]` / `[UI改修]` / `[リファクタ]` などの半角 `[]` プレフィックスを使用します（プロジェクト固有の方針がある場合は `.agents/rules/project_rules.md` 準拠）。

### 2.2 Pull Request 本文の必須項目

1. **関連 Issue の紐付け（`check_pr_closes.py` 機械検証対象）**:
   - 本文の先頭に **1 行 1 件** で `Closes #<Issue番号>` を記載します（`Resolves` / `Fixes` の代替キーワードは避け、`Closes` へ統一してください）。
   - コードブロック・HTML コメント・インデントコード内の `Closes #<Issue番号>` は無効扱いとなります。
   - Issue をクローズしない例外 PR（緊急復旧・運用調整等）に限り、`No-Issue: <具体的な理由>` を記載して明示免除できます（空欄や `<理由>` 等のプレースホルダーは不可）。
   - PR 作成前に `python .cldd/tools/check_pr_closes.py --file <UTF-8一時ファイル>` で事前検証できます（GitHub Actions 連携時は `--env PR_BODY` を使用）。
   - ※ Epic 子 Issue PR を統合ブランチへマージする際、GitHub の自動クローズはデフォルトブランチ向けマージ時にのみ発火する点に留意しつつ、追跡性のため `Closes #<子Issue番号>` を明記します。Epic 統合 PR（`epic/<Epic番号>-*` → `<default_branch>`）でも `check_pr_closes.py` の対象となるため、全子 Issue/PR サマリと併せて `Closes #<Epic番号>` または `No-Issue: <理由>` を記載してください。
2. **概要 (Overview)**: この PR で何を行ったかの全体像。
3. **対応内容 (Changes Made)**: 実際に変更・追加した内容の箇条書き。
4. **確認事項 (Checklist)／検証結果**:
   - 統合検証ハーネス（`python .cldd/tools/verify_loop.py --full --base "<BaseBranch>" --prefer-origin-base`）の全コアゲート・全必須カスタムゲートの実行結果。
   - **仕様書同期結果**: 更新した異本ファイル一覧、または更新不要の理由（確定済み原典 `spec.canon_dir` への無断変更がないことも含む）。
   - **プロジェクト固有確認項目**: `.agents/rules/project_rules.md` で定められた確認項目（ライセンス・セキュリティ・マイグレーション等、該当する場合）。
   - **スコープ差分**: 後続 Issue 化する事項がある場合は明記。

### 2.3 PR 作成前セルフレビュー基準（統合検証・主要チェック観点）

PR 作成前に必ず以下を検証します（詳細なチェック手順・外部結合点トレースは [review-pr](../skills/review-pr/SKILL.md) を正本として参照してください）：

1. **統合検証ハーネス（全ゲート PASS 必須）**:
   ```bash
   python .cldd/tools/verify_loop.py --full --base "<BaseBranch>" --prefer-origin-base
   git log "origin/<BaseBranch>..HEAD" --stat
   ```
   - コアゲート（`canon_guard`, `spec_sync`, `commit_messages`）および `cldd.yml` の `gates.custom`（必須ゲートすべて）が終了コード `0` で合格していること（原典改定 Issue であっても未承認段階は `spec.canon_draft_dir` の RFC のみに限定し、`check_canon_guard.py --allow-canon-edit` の自己判断使用で `verify_loop.py --full` を代替しないこと）。
2. **Git・コミット粒度**: 複数レイヤー・複数責務を 1 コミットへ集約せず（目安 500 行超の巨大単一コミット禁止）、意味のある単位で分割コミットしていること。不要ファイル・ビルド成果物・一時ファイルが混入していないこと。
3. **アーキテクチャ・ライフサイクル・境界設計**: `.agents/rules/project_rules.md` のレイヤー境界・依存方向・リソース解放・エラーハンドリング方針への準拠。
4. **コーディング規約・静的解析・テスト品質**: 警告 0、Null/型安全、エッジケース・境界値の回帰テスト網羅。
5. **UI / デザインシステム（UI を持つプロジェクト）**: [cldd_ui_spec_rules.md](cldd_ui_spec_rules.md)（テーマ視認性、トークン参照、状態表現、実データ結合）。
6. **異本同期・原典整合（CLDD）**: [cldd_rules.md](cldd_rules.md)（異本 As-Is 直接書き換え・形式的末尾追記禁止・確定済み原典の無断改変禁止・該当原典の要件／不変条件との整合）。

### 2.4 レビュー指摘の重要度基準（4 段階）

| 重要度 | 位置づけ | 判定基準 | 対応方針 |
| :--- | :--- | :--- | :--- |
| 🔴 **Critical** | マージブロッカー | クラッシュ、データ破損、重大な性能破綻（$O(N^2)$ 等）、状態破綻、セキュリティ脆弱性、確定済み原典（`spec.canon_dir`）の無断改変 | **マージ前に必須修正** |
| 🟠 **High** | 重大な不具合・機能欠損 | 実運用で機能が動作しない、デッドロック／競合リスク、ライセンス・コンプライアンス違反リスク、誤操作による意図しない挙動、明確な原典要件・不変条件違反 | **原則マージ前に修正** |
| 🟡 **Medium** | 品質・保守性・UX 改善 | コミット粒度の過大、仕様変更に伴う異本仕様書の未更新または形式的末尾追記のみ、視認性・レイアウト崩れ、設計の軽微な不整合、テストカバレッジ不足 | 修正推奨（大きい場合は後続 Issue 化も可） |
| 🟢 **Low** | 軽微・提案 (Nitpick) | テスト拡充提案、命名・文言・コメントの微調整、PR 記述形式の統一 | 任意対応 / 次回反映 |

---

## 3. GitHub CLI (`gh`) で Markdown 本文を扱う際の規約（文字化け・制御文字展開防止）

クロスプラットフォーム環境（特に Windows を含む日本語・記号・コードスパンを含む本文）で `gh issue create` / `gh issue edit` / `gh pr create` / `gh pr edit` を実行する際は、以下を徹底してください（関連スキルでは本セクションを正本として参照します）。

1. **UTF-8 ファイル経由（`--body-file`）または UTF-8 JSON 標準入力（`--input`）の使用**:
   - 日本語・改行・バッククォートを含む Markdown 本文は、コマンド引数（`--body "..."`）へ直接渡さず、UTF-8（BOM なし）で一時ファイルへ書き出したうえで `--body-file` 経由、または UTF-8 JSON を `gh api --input` 経由で渡します。
2. **シェルの文字列展開・エスケープ崩れ防止**:
   - リテラル書き込みツール（`write_file` や Python の `Path.write_text(..., encoding="utf-8")`）またはシェルの展開なしヒアドキュメント（POSIX では `<<'EOF'`、PowerShell ではシングルクォートヒアストリング `@'...'@`）を使用し、ダブルクォートヒアストリング（`@"..."@`）による制御文字展開・バッククォート破損を避けます。
3. **一時ファイルの確実な削除**:
   - 作成した一時ファイルは `gh` コマンド実行後に必ず削除し、リポジトリや `git status` へ残留させないでください（可能ならリポジトリ外のシステム一時ディレクトリを使用する）。
