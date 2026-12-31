---
name: review-pr
description: GitHub Pull Request のコードレビュー（独立コンテキスト）および PR 作成前のセルフレビュー（内部レビュー）を実施し、CLDD 共通規約・プロジェクト固有規約（project_rules.md）・コミット粒度・設計書・テスト品質に基づいて検証し、必要に応じて GitHub PR へインラインレビューコメントを投稿するスキル。
---

# PR レビュー・セルフレビュースキル (review-pr)

このスキルは、**GitHub Pull Request のコードレビュー** および **PR 作成前のセルフレビュー（内部レビュー）** を体系的かつ高精度に実施するための標準手順を定義します。

> **コンテキスト分離の原則（[cldd_loop_rules.md](../../rules/cldd_loop_rules.md) Section 5）**:
> 公式 PR レビューは、実装を担当したエージェントとは **独立したコンテキスト（新規サブエージェントまたは別セッション）** で実施します。レビュー担当の責務は調査・検証・指摘までとし、実装修正は実装担当が行います。

---

## 適用モード

1. **GitHub PR レビューモード**: PR 番号・PR URL が指定された場合。差分・コミット履歴（粒度）・関連 Issue・実コードの呼び出し経路を精査し、検証結果と修正完了条件を報告する。投稿を依頼された場合は Step 5 に従う。
2. **PR 作成前セルフレビュー（内部レビュー）モード**: ローカル作業ブランチの PR 作成前チェックを依頼された場合。対象ベースブランチ `<BaseBranch>`（通常 Issue は `cldd.yml` の `project.default_branch`、Epic 子 Issue は当該 Epic の統合ブランチ `epic/<Epic番号>-<説明>`）を基準に `git log <BaseBranch>..HEAD --stat`・`git diff <BaseBranch>...HEAD` を対象として検証する。GitHub 投稿は行わない。

---

## ワークフロー手順

### Step 1: コンテキスト・差分・コミット履歴の収集

#### GitHub PR レビューモードの場合

```bash
gh pr view <PR番号> --json title,body,baseRefName,headRefName,headRefOid,files,commits,comments,reviews
gh pr diff <PR番号>
gh issue view <関連Issue番号> --json title,body,comments
```

> **必須確認（コミット粒度の把握）**: `commits` の件数と `files` の変更行数・レイヤー数を確認し、`git log "origin/<baseRefName>..origin/<headRefName>" --stat` 等で **`baseRefName` 基準のコミットごとの変更ファイル・行数の偏り** を把握します。

#### PR 作成前セルフレビューモードの場合

```bash
git status -sb
git log "<BaseBranch>..HEAD" --stat
git diff "<BaseBranch>...HEAD"
```

#### 参照すべきプロジェクト基準・設計書

- **設定の正本**: `cldd.yml`（`project.default_branch`, `spec.*`, `git.*`, `gates.*`）
- **プロジェクト固有ルール（必須）**: `.agents/rules/project_rules.md`（ビルド・テスト・アーキテクチャ・コーディング規約・パフォーマンス・ライセンス・固有ガードレール）
- **CLDD 共通ルール**: [cldd_rules.md](../../rules/cldd_rules.md), [cldd_loop_rules.md](../../rules/cldd_loop_rules.md), [cldd_branch_rules.md](../../rules/cldd_branch_rules.md), [cldd_git_rules.md](../../rules/cldd_git_rules.md), [cldd_issue_pr_rules.md](../../rules/cldd_issue_pr_rules.md), [cldd_ui_spec_rules.md](../../rules/cldd_ui_spec_rules.md)（UI 変更時）
- **関連原典・異本設計書**: `<spec.canon_dir>/index.md`（および対象領域原典）、`spec.spec_map` に紐づく異本仕様書

---

### Step 2: 周辺コードと実実行経路の深掘りトレース

初回レビューでは、変更された状態や判定を共有する入口と、その結果を利用する箇所を先に洗い出します。関連 Issue と既存仕様から、操作前の状態・操作・期待する結果を整理し、差分が影響する組み合わせをまとめて検証します。

**diff 内のコードだけを見て終わらせないこと。** 以下の「外側の結合点」を必ず実ファイルで確認します：
1. **データ供給元・呼び出し元**: 新規・変更されたフィールドやプロパティが実際のデータ読み込み・API 応答・状態初期化経路で確実にセットされているか。
2. **イベント購読・副作用・計算量**: 通知・フック・コールバックの発火元と購読先を両方追い、二重呼び出し・購読解除漏れ・$O(N^2)$ の連鎖発火がないか。
3. **DI / 設定解決・ライフサイクル**: シングルトン共有、リソース解放（ファイルハンドル・ソケット・タイマー・購読）、並行アクセス時のスレッド／非同期安全性の整合性。
4. **永続化・マイグレーション・互換性**: 新規設定キー・DB スキーマ・保存ファイルの既存データ後方互換、排他／原子的書き込み、異常時フォールバック。
5. **UI / テーマ・状態表現（UI 変更時）**: 定義済みデザイントークン参照、複数テーマ視認性、選択×ホバー状態分離、破壊的操作の確認文言と実挙動の一致。

再レビューでは前回確認したコミットから最新 HEAD までの差分を調べ、各指摘の完了条件と修正で影響を受ける共有経路を再確認します。

---

### Step 3: 自動検証コマンドの実行

レビュー対象ブランチがローカル（専用ワークツリー等）で確認可能な場合、親リポジトリ直下へ干渉せず（`git checkout` 禁止）以下を実行して事実確認を行います：

```bash
# 推奨: 汎用 Verifier による全ゲート一括検証（cldd.yml のコアゲート + カスタムゲート）
# ※ canon_guard_evidence.strict_mode == true / passed == true であることを確認（--allow-canon-edit は使用禁止）
python .cldd/tools/verify_loop.py --full --base "<baseRefName>" --prefer-origin-base

# --- 個別コアゲート検証（必要時のみ単独実行。verify_loop.py --full の代替にはしない） ---
python .cldd/tools/check_spec_sync.py --base "origin/<baseRefName>" --strict
python .cldd/tools/check_spec_sync.py --validate
python .cldd/tools/check_commit_messages.py --base "origin/<baseRefName>"
python .cldd/tools/check_canon_guard.py --base "origin/<baseRefName>" --validate
```

> **注意**: 未コミット変更がある状態では `git checkout` を行わないこと。親リポジトリで作業中セッションがある場合は、必ず対象ワークツリーまたは `gh pr diff` のみを参照してください。

---

### Step 4: 多角的チェックと重要度分類

以下の 6 カテゴリで漏れなく検証し、検出した指摘を重要度別に分類します：

1. **Git・ブランチ・PR 規約・コミット粒度（必須チェック）**:
   - **Base ブランチ・命名規則**: 通常 PR は Base `<default_branch>`・Head `<Type>/<Issue番号>-<説明>`、Epic 子 Issue PR は Base `epic/<Epic番号>-<説明>`（Epic 子 Issue に「Base が `<default_branch>` でない」と誤指摘しないこと）、Epic 統合 PR は Base `<default_branch>`・Head `epic/<Epic番号>-<説明>`。
   - **コミットメッセージ規約**: `check_commit_messages.py` エラー 0 件。
   - **コミット粒度**: `git log --stat` で複数レイヤー／複数責務の 1 コミット集約、500 行超の巨大単一コミット、変更種別混在がないか確認（違反は **🟡 Medium 以上** で分割案を提示）。
   - **PR メタデータ**: タイトル `[種別]`、本文必須項目（`Closes #N`、概要、対応内容、検証結果、仕様書同期結果）、不要ファイル・秘密情報混入なし。
2. **アーキテクチャ・境界設計・リソース管理**:
   - `.agents/rules/project_rules.md` に定められたレイヤー境界・依存方向・DI・エラーハンドリング・リソース解放の遵守。
3. **ロジック・安全性・エッジケース**:
   - Null/型安全、並行競合・デッドロック・キャンセル伝播、境界値（空・1 件・上限・不正入力）、パス走査／インジェクション等のセキュリティ基本防御。
4. **パフォーマンス・スケーラビリティ**:
   - $O(N^2)$ ループ・不要な全件再構築・N+1 クエリ・メモリリーク・ブロッキング I/O・キャッシュ整合性の確認（プロジェクト固有基準は `.agents/rules/project_rules.md` および非機能詳細設計を参照）。
5. **UI / デザインシステム（UI 変更時）**:
   - [cldd_ui_spec_rules.md](../../rules/cldd_ui_spec_rules.md)（トークン参照・ハードコード色禁止・複数テーマ視認性・状態表現分離・実データ結合・破壊操作確認文言の三点突合）。
6. **テスト品質・仕様書同期・CLDD 原典整合**:
   - テストが実装の核心経路と境界条件を実検証しているか（テスト改ざん・スキップ・アサーション弱体化がないか）。
   - 異本仕様書が As-Is で直接書き換えられているか（ゲート通過目的の形式的末尾追記は NG）。
   - **CLDD 原典保護・バイパス検知と簡易校合（必須）**:
     - **確定済み原典（`spec.canon_dir`）への直接変更検知**: PR の変更ファイル一覧（`files` / `gh pr diff`）に `spec.canon_dir` 配下のファイルが含まれている場合、**具体文案に対する人間の明示的承認がない限り、たとえ原典追加・改定 Issue 由来の PR であっても 🔴 Critical（マージブロッカー）** として指摘し、`spec.canon_draft_dir` への差分 RFC のみの PR へ差し戻す。
     - **Verifier バイパス・代替実行の検知**: PR 本文や検証報告において `verify_loop.py --full` が省略されている場合、AI エージェントが自己判断で `check_canon_guard.py --allow-canon-edit` を単独実行して検証通過とみなしている場合、または `cldd.yml` の `gates.core.canon_guard` を無効化・バイパスオプション追加している場合は **🔴 Critical（Verifier 保護違反）** としてブロックする。
     - **簡易校合**: 変更後の実装・異本が該当原典の要件（`CN-<AREA>-NNN`）・不変条件（`CN-<AREA>-INV-NNN`）・対象外要件に違反していないこと（違反疑いは 🟠 High 以上、網羅突合が必要な場合は [collate-specs](../collate-specs/SKILL.md) を推奨）。

#### 重要度基準（正本: [cldd_issue_pr_rules.md](../../rules/cldd_issue_pr_rules.md) Section 2.4）

- 🔴 **Critical**: マージブロッカー（クラッシュ、データ破損、重大性能破綻、状態破綻、セキュリティ脆弱性、確定済み原典の無断改変）
- 🟠 **High**: 重大な不具合・機能欠損（機能不全、デッドロック、コンプライアンス違反、原典要件・不変条件違反）
- 🟡 **Medium**: 品質・UX・保守性・規約改善（コミット粒度過大、異本未更新／形式的末尾追記、視認性／設計不備、テスト不足）
- 🟢 **Low**: 軽微・改善提案（テスト拡充、命名・文言・コメント微調整）

各指摘には必ず **根拠（ファイルパス・行番号またはコミット SHA・再現条件）** と **具体的な改善案** を記載します。

---

### Step 5: GitHub PR へのレビューコメント投稿（PR レビューモードのみ）

ユーザー（または親オーケストレーター）から PR へのコメント投稿が求められている場合、総評と該当行へのインライン指摘コメントを一括で投稿します。

#### 投稿時の注意事項

1. **レビューイベント種別**: 自身の PR に対しては GitHub API の仕様上 `APPROVE` / `REQUEST_CHANGES` を送信できないため、**`event: "COMMENT"`** を使用します（他者 PR で明示指示がある場合のみ `REQUEST_CHANGES` 等を選択）。
2. **2 回目以降の再レビュー（指摘 0 件時）の必須コメント投稿**: 再レビューで新たな指摘が 0 件であった場合も、**レビューコメントの投稿を省略してはなりません**。前回指摘の解消確認結果・検証済みコミット（`headRefOid`）・新規指摘なし（LGTM / マージ可能）を明記したレビュー総評コメント（`comments: []`）を必ず GitHub PR へ投稿し、監査可能な完了証跡を残します。
3. **行番号の制約**: 各インラインコメントの `path`・`line`（および複数行指定時の `start_line`）は、必ず PR diff 内の追加・変更行（`RIGHT` 側）に一致させてください。`start_line` を指定する場合は **`"start_side": "RIGHT"`** も必ず付与します。
4. **文字化け防止**: UTF-8（BOM なし）の JSON ファイルへ書き出してから `gh api --input` で送信し、送信後に一時ファイルを削除します（[cldd_issue_pr_rules.md](../../rules/cldd_issue_pr_rules.md) Section 3）。

#### 投稿コマンド手順

```json
{
  "commit_id": "<headRefOid>",
  "event": "COMMENT",
  "body": "## PR #<番号> コードレビュー総評\n...",
  "comments": [
    {
      "path": "src/example/service.py",
      "start_line": 10,
      "start_side": "RIGHT",
      "line": 20,
      "side": "RIGHT",
      "body": "🔴 **[Critical] 指摘タイトル**\n\n根拠と具体的な改善案..."
    }
  ]
}
```

```bash
gh api --method POST "repos/:owner/:repo/pulls/<PR番号>/reviews" \
  --input "<一時JSONファイルパス>" \
  --jq '{id: .id, state: .state, html_url: .html_url}'
```

---

### Step 6: 報告

1. 投稿したレビューの URL（PR レビューモード時）と、統合検証およびコミット粒度確認の実行結果を報告する。
2. 指摘事項を重要度別（Critical / High / Medium / Low）に簡潔に要約し、該当ファイル・行番号を添える。
3. 仕様書とのスコープ差分（後続 Issue 化候補）があればあわせて共有する。
