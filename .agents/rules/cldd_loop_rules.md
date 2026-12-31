---
description: AI エージェントによる自律開発ループ（ループエンジニアリング）運用時の必須ガードレール（Verifier 保護・停止条件・ロールバック・コンテキスト分離・改善ループ・Epic 運用・Project 運用）
---

# ループエンジニアリング運用ルール (CLDD Loop Rules)

本ドキュメントは、AI エージェントが「実装 → 検証 → 修正 → PR 作成 → レビュー指摘対応 → 収束判定」を自律反復する **ループエンジニアリング（Agentic Loop）** を、任意の技術スタック・OS 環境で安全・高速・再現可能に運用するための必須ルールを定めます。

本ルールは CLDD 共通ルール（[cldd_rules.md](cldd_rules.md)、[cldd_branch_rules.md](cldd_branch_rules.md)、[cldd_git_rules.md](cldd_git_rules.md)、[cldd_issue_pr_rules.md](cldd_issue_pr_rules.md)）およびプロジェクト固有規約（`.agents/rules/project_rules.md`、`cldd.yml`）と整合して適用されます。

---

## 1. 統合検証ハーネス（Verifier）の運用基準

自律ループの各イテレーションにおける完了判定は、単一の汎用検証ハーネス **`.cldd/tools/verify_loop.py`** を用いて機械的に行います。各ゲートの定義・コマンド・タイムアウト・並列設定はリポジトリルートの `cldd.yml` を正本とします。

- **途中イテレーション（高速反復）**:
  - 実装・修正の途上では、`--fast` や `--filter "<条件>"`、`--only-gate "<ゲートID>"` を用いて対象領域を高速に反復検証して構いません。
  - 検証ログや構造化結果 JSON は `cldd.yml` の `git.log_dir`（既定: `.agent_logs/`）配下へ出力します（例: `--json-out .agent_logs/verify_iter.json`）。
- **最終完了ゲート（PR 作成前・レビュー指摘対応完了前）**:
  - **必ず `python .cldd/tools/verify_loop.py --full --base "<BaseBranch>" --prefer-origin-base` を実行**し、以下すべての必須ゲートが終了コード `0` で合格することを確認します：
    - **内蔵コアゲート (`gates.core`)**:
      1. `canon_guard`（`.cldd/tools/check_canon_guard.py --validate`：確定済み原典の無断改変検知・3 桁要件 ID 書式/重複・逆向きリンク禁止・階層規約検証）
      2. `spec_sync`（`.cldd/tools/check_spec_sync.py --strict --validate`：異本仕様書同期・`spec_map.json` 実在性・Markdown 相対リンク切れ 0 件）
      3. `commit_messages`（`.cldd/tools/check_commit_messages.py`：Semantic Commit Message 規約検証）
    - **プロジェクト固有カスタムゲート (`gates.custom`)**:
      - `cldd.yml` の `gates.custom` に定義された全必須ゲート（ビルド・Lint・型チェック・単体テスト・結合テスト・固有静的検証等）。
  - 最終ゲート（`--full`）でのコアゲート無効化、必須カスタムゲートのスキップ、`--filter` によるテスト絞り込み、および原典保護チェックの無効化は禁止します。
  - **原典改定 Issue であっても `verify_loop.py --full` の実行は省略不可**: 具体文案に対する人間の明示的承認がない段階では、`spec.canon_dir` を直接編集せず `spec.canon_draft_dir` への RFC 作成のみに限定し、`verify_loop.py --full` の厳格実行（JSON レポートの `canon_guard_evidence.strict_mode == true` / `passed == true`）を通過させます。**AI エージェントが自己判断で `check_canon_guard.py --allow-canon-edit` を単独実行して `verify_loop.py --full` を代替することは厳禁**です。

---

## 2. Verifier 保護（検証基準の改ざん禁止）

見かけ上の「全ゲート合格」を作り出すための検証基準の改ざんを**一切禁止**します。

- **テストの改ざん禁止**:
  - 失敗したテストケースの削除、スキップ指定の付与、アサーション条件の弱体化・コメントアウトを行ってはなりません。
  - テストを通す目的で、仕様に反する形へプロダクションコードや既存テストの期待値を書き換えてはなりません（プロジェクト固有のテスト基準は `.agents/rules/project_rules.md` 準拠）。
- **検証ハーネス・設定の改ざん禁止**:
  - タスクのスコープ外で `.cldd/tools/verify_loop.py`、`.cldd/tools/check_*.py`、および `cldd.yml` のゲート定義（`gates.core` / `gates.custom` の `required`・`enabled`・`timeout_sec` 等）の判定基準を緩和・無効化してはなりません。
  - **ラチェット方式ベースラインの無断水増し禁止**: `gates.custom` の静的検証ゲートが既存違反を管理するベースラインファイル（ラチェット方式 JSON 等）を採用している場合、人間の明示的な合意なくベースラインの違反上限件数を増加（水増し）・新規エントリ追加・対象除外してはなりません（許可される更新は改善による件数縮小のみ。設計パターンは CLDD 本体リポジトリの `docs/cldd_yml_spec.md` Section 4.5 を参照）。
  - **AI エージェントによる `--allow-canon-edit` の自己判断使用・バイパス禁止**: `check_canon_guard.py --allow-canon-edit`（人間専用オプション）を自己判断で使用して `verify_loop.py --full` を代替・回避すること、および `cldd.yml` の `gates.core.canon_guard` を無効化（`enabled: false`）したり、`options` へ未許可オプション（`--validate` 以外の `--allow-canon-edit`, `--base`, `--config`, `--repo-root`, `--canon-dir`, `--files`, `--committed-only` 等）を設定して原典保護を回避することを一切禁止します。
- **静的解析・コンパイラ／リンタ警告の安易な抑制禁止**:
  - 根本原因を解消せず、リンタ無視コメントや警告抑制ディレクティブで警告を握りつぶしてはなりません（設計上やむを得ない場合は根拠を明記してレビュー対象とします）。

---

## 3. 停止条件・エスカレーション基準

自律ループが無限反復や誤った方向への暴走に陥るのを防ぐため、以下のいずれかに該当した時点で**直ちにループを安全停止**し、ユーザーへエスカレーションします（上限値は `cldd.yml` の `loop` セクションで調整可能）。

| 条件カテゴリ | 停止基準（`cldd.yml` 既定値） | エスカレーション時に報告すべき内容 |
| :--- | :--- | :--- |
| **同一失敗の連続** | 同一原因によるビルド／テスト／静的検証の失敗が連続上限（`loop.max_consecutive_same_failure`、既定 **3 回**）に達した | 失敗ゲート名、エラー抜粋、立てた原因仮説、試した対策の結果、次に考えられる選択肢 |
| **イテレーション上限** | 実装ループが最大回数（`loop.max_impl_iterations`、既定 **10 回**）、または PR レビュー指摘対応ループが最大往復数（`loop.max_review_rounds`、既定 **5 往復**）に達した | 現在の到達点、残存している未解決項目、継続／スコープ分割の提案 |
| **判断の必要性** | 要件の曖昧さ、既存仕様との衝突、破壊的変更の是非、レビュー方針のトレードオフ判断が必要になった | 論点、取り得る設計案の比較（メリット・デメリット）、推奨案 |
| **環境・外部要因** | ツール障害、権限不足、ネットワーク断、外部サービス・ハードウェア依存で自動検証が継続できない | 発生エラーと影響範囲、ユーザー側での確認・対応依頼事項 |

---

## 4. 安全装置（ロールバック可能性とハング防止）

- **作業用ブランチの必須作成と専用ワークツリーの既定化**:
  - ベースブランチは `cldd.yml` の `project.default_branch`（以下 `<default_branch>`）を正本とします。
  - ループ開始前に、単一 Issue の場合は最新の `<default_branch>` から、Epic 配下の子 Issue の場合は当該 Epic の統合ブランチ（`epic/<Epic番号>-<説明>`）から、[cldd_branch_rules.md](cldd_branch_rules.md) に従った作業用ブランチ（`<Type>/<Issue番号>-<簡潔な説明>`）を作成します。`<default_branch>` やリリースブランチ上で直接ループを回してはなりません。
  - **専用ワークツリーの既定（デフォルト）運用**: 複数セッションで異なる Epic や別 Issue を同時並行で進める運用でのブランチ切替・作業ツリー衝突を根本防止するため、**単一 Issue 実行・Epic 順次実行・Epic 最終統合検証（Phase 4）であっても、原則として親リポジトリ直下で `git checkout`・ファイル編集・`verify_loop.py` 実行を行わず、`git.worktree_dir`（既定: `.agent_worktrees/`）配下の専用ワークツリー（子 Issue は `issue-<Issue番号>`、Epic 最終統合検証は `epic-<Epic番号>`）を既定の作業場所**とします。
  - 親リポジトリ直下での直接作業は、**他セッションが稼働していないことが確実であり、かつユーザーが明示指定した場合の例外扱い**とします。
- **マルチセッション非干渉原則と親リポジトリ非破壊更新**:
  - ワークツリー作成・ブランチ操作・再開前には、親リポジトリの `git status -sb`・`.git/MERGE_HEAD`・`git worktree list` を確認します。親リポジトリに他ブランチの未コミット作業・マージ途中状態・他セッションによる稼働が存在する場合、親リポジトリでの `git checkout` や編集を一切行わず、一時ワークツリーを活用します。意図しないブランチ切替や作業衝突を検知した場合は直ちに安全停止してユーザーへ確認します。
  - PR マージ後や最新化時の統合ブランチ更新においても、親リポジトリでの `git checkout` を強制せず、**`git fetch origin --prune` および必要に応じた `git branch -f "<統合ブランチ>" "origin/<統合ブランチ>"`（当該ブランチが親リポジトリや他ワークツリーでチェックアウト中でない場合）による非破壊更新**を基準とします。
- **チェックポイントコミットとロールバック**:
  - 意味のある単位（例: ドメイン・ロジック実装、UI/API 実装、テスト追加、仕様書同期）で検証が通った段階で小さくコミットし、失敗時に直前の安定状態へ安全に巻き戻せる状態を保ちます。
  - 既にリモートへプッシュ済みかつレビューコメントが紐づく PR では、履歴書き換え（`git push --force`）を行わず、追加コミットで修正を積みます。
- **ハング防止と一時ファイル管理**:
  - ビルド・テストの長時間ハングを防ぐため、`.cldd/tools/verify_loop.py` のゲート別タイムアウト保護（`timeout_sec` 超過時のプロセスツリー終了）および並列実行競合保護ファイルロック（通常の検証での `--no-lock` 指定禁止）を無効化してはなりません。
  - 実行終了後（正常・異常問わず）にプロジェクト固有の一時ビルド成果物（`.agents/rules/project_rules.md` 記載の隔離出力ディレクトリ等）が残留していないことを確認します。
  - ループ実行時のログや JSON レポートは `.gitignore` 登録済みの `git.log_dir`（既定: `.agent_logs/`）配下にのみ保存し、`git status` やコミットへ混入させてはなりません。
- **ブランチ最新化と自動コンフリクト解消基準**:
  - Push 済み・レビュー紐づき PR の履歴保全のため、`git rebase` や `git push --force` は使用せず、`.cldd/tools/sync_branch.py` による非破壊マージ（`git merge --no-edit origin/<BaseBranch>`）を標準とします。
  - 追従対象の `--base` は、通常 Issue では `<default_branch>`、Epic 子 Issue では当該 Epic の統合ブランチ（`epic/<Epic番号>-<説明>`）、Epic 統合ブランチの最終同期時は `<default_branch>` を指定します。
  - コンフリクト発生時（`.cldd/tools/sync_branch.py` 終了コード `2` / `status: "CONFLICT"`）の対応境界は以下の通りとします：
    - **自動解消を許可する範囲**: `import` / 依存宣言の独立追記、パッケージマニフェストや `spec_map.json` の独立エントリ追加、DI 登録・ルート登録の独立追記、テストケースの独立追記など、意図が明確かつ相互独立なマージ衝突。
    - **即時ロールバック（`python .cldd/tools/sync_branch.py --abort` / `git merge --abort`）しユーザーへエスカレーションすべき範囲**: 同一メソッド・同一業務ロジックの意味的衝突、アーキテクチャや仕様判断を伴う衝突、バイナリ・生成物の衝突、または自動解消後の `verify_loop.py --full` が **連続 2 回失敗** した場合。
  - コンフリクトを自動解消した後は、コミット・Push 前に **必ず `python .cldd/tools/verify_loop.py --full --base "<BaseBranch>" --prefer-origin-base` の全ゲート合格（終了コード `0`）** を再確認します。

---

## 5. コンテキスト分離の原則（独立エージェントによる PR レビュー実施）

実装を担当したエージェント自身がそのまま公式の PR レビューを行うと、実装時の前提・思い込みを引きずる **確証バイアス** により見落としが発生します。これを防ぐため、以下のコンテキスト分離を徹底します。

1. **実装エージェントの責務**:
   - Issue 調査、実装、テスト、`verify_loop.py --full` による機械検証、分割コミット、PR 作成（単一 Issue は Base: `<default_branch>`、Epic 子 Issue は Base: 当該 Epic 統合ブランチ `epic/<Epic番号>-<説明>`）までを実施します。
   - PR 作成後は、**実装時の会話履歴・前提を引き継がない独立したエージェント（新規独立サブエージェント、または別セッション）**へ PR 番号・URL・変更概要を渡して公式 PR レビュー（[review-pr](../skills/review-pr/SKILL.md)）を実行し、**実装 → 独立レビュー → 指摘対応 → 再レビュー → 収束**まで一気通貫でループを回します。
2. **公式 PR レビューは必ず独立エージェントで実施**:
   - [review-pr](../skills/review-pr/SKILL.md) スキルを用いた GitHub PR への公式レビューコメント投稿は、**実装エージェントとは独立したコンテキスト（独立サブエージェントまたは別セッション）**で行います。
   - **2 回目以降の再レビューで指摘が 0 件の場合でも、必ずレビューコメント（前回指摘の解消確認・新規指摘なし・LGTM / マージ可能判定）を PR へ投稿**します。
3. **レビュー指摘対応の責務**:
   - 独立エージェント（または人間のレビュアー）から投稿された指摘に対し、実装エージェント側で [address-pr-review](../skills/address-pr-review/SKILL.md) スキルに従い、妥当性判定 → 修正 → `verify_loop.py --full` 再検証 → コミット＆Push → 各コメント返信を実施します。
   - 修正後は再度独立エージェントへ再レビューを依頼し、指摘 0 件のレビューコメントが得られた時点で収束（マージ可能）とします。

---

## 6. 改善ループ（メタ改善）

自律開発ループの完了時または中断時には、単発の実装で終わらせず、開発基盤そのものを継続的に改善するための振り返りを行い、抽出した確認事項をプロジェクトの **基盤改善用 Epic（または改善バックログ Issue）** へ集約・トリアージします。

1. **振り返り観点の抽出（スリム化・重複統合観点を含む）**:
   - どのゲートで何回詰まったか（ビルド／型／Lint 警告、テスト不安定、仕様書同期漏れ、コミットメッセージ規約違反、原典保護等）
   - 手戻りやレビュー指摘の根本原因は何だったか
   - 既存ルール・スキル・検証スクリプトで事前に検知できたはずの盲点はなかったか
   - **既存ルールのスリム化・重複統合観点**: ルールを「足す」だけでなく、「重複している既存 Issue・ルールの統合」「自動テストや検証ツールで機械検知できるようになった古いルールの削除・スリム化」も振り返り確認事項に含めます。
2. **確認事項の集約方針（ハイブリッド運用）**:
   - 振り返りで抽出した有効な再発防止・基盤改善候補を会話ログに流さず、性質に応じて以下 2 段階で整理・提示します：
     - **実害・自動検証の明確な穴がある項目（推奨度：高）**（例: テストフレーク、検証ハーネス／ツールの誤検知・抜け漏れ、マルチセッション競合などの事故防止）：[generate-detailed-issue](../skills/generate-detailed-issue/SKILL.md) に従い改善用 Issue（基盤改善用 Epic が存在する場合はそのサブ Issue）の起票候補とし、状態を **`要確認`** として明示します。
     - **ルール・スキルへの軽い追記提案や要判断事項（推奨度：中〜低）**：いきなり Issue を乱立させず、基盤改善用 Epic 本文の「要確認候補（トリアージ待ち）」または完了報告サマリへ 1 行サマリとして集約し、ユーザー承認後に Issue 化します。
   - **無断直接改変の禁止**: 本ループのスコープ外で `.agents/rules/*.md`・`.agents/skills/*/SKILL.md`・`.cldd/tools/*`・`cldd.yml` をユーザーの合意なく無断で直接改変してはなりません。
3. **足切り基準（ノイズ除去）**:
   - 既存の静的解析・リンタ・自動テストが既に即検知できる個別事象や、特定 1 画面・1 機能にしか当てはまらない局所知見は原則スキップします。
4. **起票済み・対応済み項目のスキップ（重複防止ガード）**:
   - 既存のオープン／クローズ済み Issue（`gh issue list --state all`）および現行の `.agents/`・`.cldd/tools/`・`cldd.yml` と照合し、重複・対応済み・見送り済み案はスキップします。
5. **「要確認」ステータス分離と 1 行サマリ必須項目**:
   - 振り返り由来の改善候補は **`要確認`** として扱い、ユーザーの確認・承認を経て着手対象に昇格するまで自律ループが自動で着手してはなりません。
   - 提案時は必ず **推奨度（高／中／低）** と **見送り時の影響（1 行）** を併記します。
6. **Epic 配下の子 Issue 実行時との棲み分け**:
   - [run-epic-loop](../skills/run-epic-loop/SKILL.md) 配下の子 Issue として実行される場合は、各子 Issue の振り返り知見を親オーケストレーターへ引き継ぎ、Phase 4 の Epic 横断振り返りで一括集約する運用を標準とします。
7. **陳腐化・冗長化チェックのハイブリッド運用**:
   - **毎ループ（軽量）**: 今回触った範囲で気づいた明確な陳腐化・重複メモのみを記録する（毎ループでの全量スキャンは行わない）。
   - **定期棚卸し（全量横断）**: ユーザー指示または開発ラウンドの節目に、専用スキル [audit-loop-infra](../skills/audit-loop-infra/SKILL.md) を用いて `AGENTS.md`・`cldd.yml`・`.agents/`・`.cldd/tools/`・`spec_map.json` を全量横断監査する。

---

## 7. Epic 運用ルール（Outer Loop ガードレール）

複数の子 Issue を束ねる Epic Issue を自律推進する外側ループ（Outer Loop: [run-epic-loop](../skills/run-epic-loop/SKILL.md) / `.cldd/tools/epic_tracker.py`）では、単一 Issue 用のルール（Section 1〜6）に加えて以下のガードレールを厳守します。

### 7.0 Epic 統合ブランチ運用の原則と最終マージ制御

- **統合ブランチの先行作成・Push**:
  - Epic 着手時（Phase 0）に、まず最新の `origin/<default_branch>` から **Epic 統合用ブランチ**（`epic/<Epic番号>-<簡潔な説明>`）を作成してリモート（`origin`）へ Push します。
  - Epic 実装途上の子 Issue 変更を直接 `<default_branch>` へ流入させてはなりません。
- **子 Issue の全操作ベースを統合ブランチへ統一**:
  - Epic 配下の全子 Issue について、作業用ブランチの派生元、PR の Base ブランチ（`gh pr create --base <統合ブランチ>`）、`.cldd/tools/sync_branch.py --base "<統合ブランチ>"` の追従先、`.cldd/tools/verify_loop.py --base "<統合ブランチ>" --prefer-origin-base` の比較ベース、および Section 7.4「ローカル Merge Queue（直列マージ）」のマージ先を **すべて Epic 統合ブランチ** へ統一します。
- **最終 `<default_branch>` マージの制御（`loop.autonomous_mode` 準拠）**:
  - 全子 Issue が Epic 統合ブランチへマージ完了した後、統合ブランチへ最新 `origin/<default_branch>` を非破壊同期し、`python .cldd/tools/verify_loop.py --full --base "<default_branch>" --prefer-origin-base` の全ゲート合格を確認したうえで、**`<統合ブランチ> -> <default_branch>` の統合 PR を作成**します。
  - `cldd.yml` の `loop.autonomous_mode` が既定の **`"epic_manual_merge"`** である場合、**Epic 統合ブランチ → `<default_branch>` への最終マージは自動実行を一切禁止**し、必ずユーザーによる確認・承認・手動マージを待ちます。
  - `"full_auto"` が明示設定されている場合でも、統合 PR の CI / 全必須ゲート合格と独立レビュー完了を確認したうえで最上位オーケストレーター（[run-project-loop](../skills/run-project-loop/SKILL.md) / Section 8）の制御下でのみ自動マージします。

### 7.1 進捗追跡・セッション跨ぎ再開と状態ファイルの単一書き込み原則

- Epic 配下の各子 Issue の状態（`pending`, `waiting_deps`, `implementing`, `in_review`, `fixing_review`, `merged`, `blocked`）、統合ブランチおよび統合 PR の状態、PR マージ可否（`CLEAN` / `BEHIND` / `CONFLICTING`）、稼働中ワークツリー、および並列スロット残数は、`python .cldd/tools/epic_tracker.py --epic <Epic番号> --integration-branch "<統合ブランチ>"` を用いて機械的に同期・判定します。
- **状態ファイルの単一書き込み原則**: `.agent_logs/epic_<Epic番号>_state.json` の読み書きは **Outer Loop（親オーケストレーター）の単独責務** とします。並列稼働する各ワーカーは親の Epic 状態ファイルを直接編集・上書きしてはならず、自ワークツリー配下の検証ログ（例: `.agent_logs/verify_issue_<子Issue番号>.json`）のみを出力します。
- トラッカー自体は読み取り専用（GitHub Issue/PR への書き込みを行わない）として運用し、`blocked` の記録・解除もローカル状態スナップショット上で行います。

### 7.2 最大並列数上限とブランチ・ワークツリー衛生管理

- **最大並列数上限**: 同時並列実行数は `cldd.yml` の `loop.max_parallel`（既定 `3`）を上限とします。上限を超える新規ワークツリー作成および並列ディスパッチを行ってはなりません。
- **ワークツリー標準配置と一元管理**:
  - 単一 Issue 実行・Epic 順次実行・Epic 並列実行・Phase 4 最終統合検証を含むすべての自律開発ループにおいて、`git.worktree_dir`（既定 `.agent_worktrees/`）配下を既定の作業場所とし、`.cldd/tools/worktree_manager.py`（`create`・`list`・`remove`・`prune`）を用いて一元管理します。
  - 子 Issue 作業は `<worktree_dir>/issue-<Issue番号>`、Epic Phase 4 最終統合検証は `<worktree_dir>/epic-<Epic番号>` を標準配置先とします。
  - 同一の作業ディレクトリ上で複数ブランチの編集・ビルド・テストを混在させてはなりません。
  - ワークツリー内での `verify_loop.py --base "<統合ブランチ>"` 実行時は、`--prefer-origin-base` により `origin/<統合ブランチ>` を比較ベースとして優先し、親ローカルブランチの古さによる比較ズレを防ぎます。
  - 子 Issue の PR マージ完了後・中断時、および Epic Phase 4 最終統合検証の完了時には、`python .cldd/tools/worktree_manager.py remove --issue <子Issue番号> --force`（または `--epic <Epic番号> --force`）で対象ワークツリーを速やかに削除します。

### 7.3 Epic 進行時のコンテキスト分離徹底

- Epic のオーケストレーション中であっても、Section 5（コンテキスト分離の原則）を一切緩和してはなりません。
- Outer Loop のオーケストレーターおよび子 Issue の実装セッションは、担当した PR に対して直接 [review-pr](../skills/review-pr/SKILL.md) を実行・コメント投稿してはなりません。

### 7.4 マージ直列化（ローカル Merge Queue）

- 子 Issue の実装・検証および独立エージェントによる PR レビューは最大 `loop.max_parallel` 並列で並行推進して構いませんが、**Epic 統合ブランチ（`epic/<Epic番号>-<説明>`）へのマージは必ず 1 件ずつ直列** で実施します。
- 各子 Issue PR のマージ直前には以下の順序を厳守し、複数 PR の同時マージによる論理コンフリクト（統合ブランチ破損）を防止します：
  1. 対象ワークツリー上で `python .cldd/tools/sync_branch.py --base "<統合ブランチ>" --json` を実行し、最新の `origin/<統合ブランチ>` を非破壊マージで取り込む（`CONFLICT` 時は Section 4 の自動解消基準または `--abort` エスカレーションに従う）。
  2. 取り込みが発生した（`MERGED`）場合、対象ワークツリー上で `python .cldd/tools/verify_loop.py --full --base "<統合ブランチ>" --prefer-origin-base` の全ゲート合格を確認し、マージコミットを通常 Push する。
  3. PR を **Epic 統合ブランチ** へマージ（方式は `cldd.yml` の `github.merge_strategy` 準拠）し、直ちに `.cldd/tools/worktree_manager.py remove --issue <子Issue番号> --force` でワークツリーを削除したうえで、親リポジトリの HEAD を強制切替せず `git fetch origin --prune` および必要に応じた `git branch -f "<統合ブランチ>" "origin/<統合ブランチ>"` により統合ブランチ参照を非破壊最新化する。
  4. 残存する他並列 PR に対して次のマージキュー順番で 1〜3 を順次繰り返す。

### 7.5 Epic レベルの停止条件・エスカレーション基準

Inner Loop 単体の停止条件（Section 3）に加え、以下のいずれかに該当した時点で、該当する停止範囲に従い **Outer Loop 全体の一時停止** または **依存後続 Issue の部分保留** を行い、ユーザーへエスカレーションします。

| 条件カテゴリ | Epic 停止基準 | 停止範囲 | エスカレーション時に報告すべき内容 |
| :--- | :--- | :--- | :--- |
| **連続・複数ブロック** | 連続して **2 つ以上の子 Issue**（または未解消の `blocked` が累計 2 件以上）が `blocked` となった | Outer Loop 全体を一時停止 | 各 `blocked` 子 Issue の番号・停止理由、依存する後続 Issue の影響範囲、再開・方針変更の選択肢 |
| **統合検証失敗** | 子 Issue マージ後の Epic 統合ブランチ検証、または最終統合 PR 作成前・更新時の `origin/<default_branch>` 同期および `verify_loop.py --full` が失敗した | Outer Loop 全体を一時停止 | 失敗ゲート名、エラー抜粋、直前にマージされた PR やベース差分との関連性、ロールバック／修正方針の提案 |
| **単一子 Issue のブロック** | 1 件の子 Issue が `blocked` となった | 依存する後続 Issue のみ保留（独立タスクは継続可否を判断） | 依存する後続 Issue の影響範囲、独立タスクの継続可否、該当 Issue の判断事項 |

---

## 8. Project 運用ルール（Project-level Autonomous Loop ガードレール）

確定済み原典（要件定義）の完了後からプロジェクト完了までを一気通貫で構築・検証・校合する最上位ループ（**Project Loop**: [run-project-loop](../skills/run-project-loop/SKILL.md) / `.cldd/tools/project_tracker.py`）では、Section 1〜7 に加えて以下のガードレールを厳守します。

### 8.1 3 階層自律ループの責務境界

| 階層 | スキル / トラッカー | 責務スコープ |
| :--- | :--- | :--- |
| **Project Loop（最上位）** | [run-project-loop](../skills/run-project-loop/SKILL.md) / `.cldd/tools/project_tracker.py` | 原典全 3 桁要件 ID の追跡、全体ロードマップ（グリーンフィールド時 M0 含む）策定、Epic/サブ Issue 自動起票、Epic 統合 PR のマージ制御＆後始末、中間／最終校合（[collate-specs](../skills/collate-specs/SKILL.md)）、プロジェクト完了判定 |
| **Outer Loop（Epic 単位）** | [run-epic-loop](../skills/run-epic-loop/SKILL.md) / `.cldd/tools/epic_tracker.py` | 単一 Epic 配下の複数子 Issue の依存・並列制御、Epic 統合ブランチへの直列 Merge Queue、統合検証と `<default_branch>` 向け統合 PR 作成 |
| **Inner Loop（Issue 単位）** | [run-dev-loop](../skills/run-dev-loop/SKILL.md) / `.cldd/tools/verify_loop.py` | 専用ワークツリー上での実装・テスト・異本同期・`verify_loop.py --full`・分割コミット・PR 作成・独立レビュー収束 |

- **状態ファイルの単一書き込み原則**: `<git.log_dir>/project_loop_state.json` の読み書きは Project Loop オーケストレーターの単独責務とし、下位ループ（Outer / Inner Loop ワーカー）から直接上書きしてはなりません。

### 8.2 `autonomous_mode: full_auto` 時の自動マージ必須条件

`cldd.yml` の `loop.autonomous_mode` が **`"full_auto"`** の場合、Project Loop は Epic 統合 PR（`epic/<Epic番号>-<説明> -> <default_branch>`）を以下の **5 条件すべてを機械確認したうえで** 自動マージできます（1 つでも未達の場合は自動マージ禁止）：

1. 当該 Epic 配下の全子 Issue が Epic 統合ブランチへマージ済みであること。
2. 統合 PR に対して独立コンテキストのレビューが完了し、未解決レビュースレッド 0 件かつ `CHANGES_REQUESTED` がないこと。
3. 最新 `origin/<default_branch>` を非破壊同期したうえで `python .cldd/tools/verify_loop.py --full --base "<default_branch>" --prefer-origin-base` が終了コード `0` で合格していること。
4. GitHub CI の全必須ステータスチェックが合格しており、マージコンフリクトが存在しないこと。
5. マージ直後に [close-completed-issues](../skills/close-completed-issues/SKILL.md) および [cleanup-branches](../skills/cleanup-branches/SKILL.md) で完了済み Issue・マージ済みブランチを自動整理し、続いて独立コンテキストによる中間校合（[collate-specs](../skills/collate-specs/SKILL.md)）へ進むこと。

※ `loop.autonomous_mode` が **`"epic_manual_merge"`**（既定）の場合は、上記条件を満たしても自動マージを行わず、必ずユーザー承認・手動マージを待ちます。

### 8.3 原則フルオートにおける安全停止・エスカレーション基準

Project Loop は通常サイクルでは確認待ちせず自律継続しますが、以下の **4 条件** のいずれかに該当した時点でのみ **直ちに安全停止** し、`<git.log_dir>/project_loop_state.json` を保存（必要時は `--mark-blocked` を記録）してユーザーへエスカレーションします：

| # | 安全停止カテゴリ | 停止トリガー | 必須対応 |
| :-: | :--- | :--- | :--- |
| **1** | **原典（Canon）の改定・解釈確定** | 原典の矛盾・曖昧さ・仕様追加や、校合 `Extra`（未定義挙動）の原典逆輸入判断が必要になった | 確定済み原典（`spec.canon_dir`）の Read-Only を厳守し、[distill-canon](../skills/distill-canon/SKILL.md) で `spec.canon_draft_dir` へ RFC ドラフトを出力して承認を仰ぐ |
| **2** | **破壊的・不可逆・外部課金／認証情報・重大ライセンスリスク** | 本番デプロイ、不可逆データ削除／移行、外部 API キー設定、課金リソース作成、重大なライセンス違反リスクを伴う判断が必要になった | 実行前に停止し、リスク・代替案・確認事項を提示する |
| **3** | **回復不能な失敗・上限到達** | 同一原因の連続失敗（`loop.max_consecutive_same_failure` 回）、Epic 内の回復不能 `blocked` 2 件以上蓄積、CI／環境障害による継続不能、または安全上限サイクル到達 | 状態ファイルと安定コミットを保全し、原因仮説と復旧選択肢を報告する |
| **4** | **Verifier 保護違反の検知** | テスト改ざん、`cldd.yml` ゲートや `.cldd/tools/` の無断緩和、確定済み原典の無断改変を検知した | 即時停止し、違反箇所とロールバック状況を報告する |

### 8.4 プロジェクト完了条件

Project Loop は以下のすべてを機械確認した時点でのみプロジェクト完了と判定し、最終全量校合レポートを出力します：

1. `.cldd/tools/project_tracker.py --sync-github --status --json` で原典要件が 1 件以上存在し、全要件が `verified`（`Missing` / `Diverged` 0 件）、未解決 `Extra` 0 件、`blocked` 0 件、オープンな必須 Issue 0 件（`summary.project_completed == true`）。
2. 最新の `<default_branch>` で `python .cldd/tools/check_canon_guard.py --validate` および `python .cldd/tools/verify_loop.py --full --base "<default_branch>" --prefer-origin-base` が終了コード `0` で合格し、GitHub CI 全チェックが合格していること。
