---
name: audit-loop-infra
description: CLDD 自律開発ループ基盤（AGENTS.md・cldd.yml・.agents/rules/・.agents/skills/・.cldd/tools/・spec_map.json）および基盤改善バックログの定期棚卸しを実施し、陳腐化・旧表記・自動検知化済みによる不要ルール・重複記載・肥大化を体系的に監査してトリアージレポートとスリム化提案を出力する専用スキル。
---

# ループ基盤・ルール・スキル定期棚卸しスキル (audit-loop-infra)

このスキルは、プロジェクトの CLDD 自律開発ループ基盤（`AGENTS.md`・`cldd.yml`・`.agents/rules/`・`.agents/skills/`・`.cldd/tools/`・`spec.spec_map`）および基盤改善バックログを横断的に監査し、陳腐化・冗長化・重複・肥大化・未トリアージ候補を可視化してスリム化・整理案を提示するための標準手順を定義します。

毎ループでの全量スキャンによるコンテキスト消費過多を避けるため、**毎ループでは「触った範囲の気づきメモのみ」とし、定期的（ユーザー指示または開発ラウンドの節目）に本スキルで横断棚卸しを行うハイブリッド運用** を採用します（[cldd_loop_rules.md](../../rules/cldd_loop_rules.md) Section 6 準拠）。

---

## 安全ガード（厳守事項）

1. **既定は読み取り専用の監査・レポート出力（無断改変の禁止）**:
   - 本スキルは既定で **読み取り専用の監査・トリアージレポート作成** のみを行います。
   - ユーザーの明示的な承認なしに、`AGENTS.md`・`cldd.yml`・`.agents/`・`.cldd/`・`spec_map.json` のファイル編集・削除、および GitHub Issue の書き換え・起票／クローズを **直接実行してはなりません**。
   - ユーザーへレポートを提示し、対応方針の承認を得た場合のみ Step 4 の実行フローへ進みます。
2. **作業ツリーのクリーン維持**:
   - 分析ログを保存する必要がある場合は `.gitignore` 登録済みの `git.log_dir`（既定 `.agent_logs/`）配下のみを使用し、一時ファイルをリポジトリ内へ残さないこと。
3. **Core 管理ファイルとプロジェクト固有ファイルの分離尊重**:
   - `.cldd/manifest.json` に記録された Core 管理ファイル（`.cldd/tools/**`, `.agents/skills/**`, `.agents/rules/cldd_*.md`）の改善案は、導入先での局所改変ではなく CLDD 上流へのフィードバック（または `--update` 同期）候補として区別して報告する。

---

## 棚卸し対象スコープ

以下の 5 領域を標準の監査対象とします。

| スコープ | 対象パス / リソース | 主な確認内容 |
| :--- | :--- | :--- |
| **設定・入口文書** | `AGENTS.md`, `cldd.yml`, `.agents/rules/*.md`（`project_rules.md` 含む） | 旧表記、設定不整合、自動検知化済み手動ルール、重複記載、肥大化 |
| **スキル定義** | `.agents/skills/*/SKILL.md` | コマンド引数・ゲート構成の整合、重複手順、相対リンク切れ、トークン効率 |
| **検証・運用ツール** | `.cldd/tools/*.py`, `.cldd/manifest.json` | 実 CLI 引数・`cldd.yml` ゲート定義との一致、Core バージョン同期状態 |
| **仕様書マップ・原典整合** | `spec.spec_map`, `spec.canon_dir` | 仕様書パス実在性、相対リンク切れ 0 件、原典 ID・階層整合 |
| **改善バックログ** | 基盤改善用 Epic / 関連 Issue（運用している場合） | 分散した要確認候補の集約、対応済み／重複／見送り候補の仕分け |

---

## ワークフロー手順

### Step 1: 対象一覧と基礎メトリクスの収集（読み取り専用）

```bash
# 1. ルール・スキル・入口文書の行数／サイズ一覧（OS 非依存 Python ワンライナー）
python -c "
from pathlib import Path
targets = []
for p in [Path('AGENTS.md'), Path('cldd.yml')]:
    if p.is_file(): targets.append(p)
targets += sorted(Path('.agents/rules').glob('*.md'))
targets += sorted(Path('.agents/skills').glob('*/SKILL.md'))
targets += sorted(Path('.cldd/tools').glob('*.py'))
rows = [(p.as_posix(), len(p.read_text(encoding='utf-8').splitlines()), p.stat().st_size) for p in targets]
for path, lines, size in sorted(rows, key=lambda r: r[1], reverse=True):
    print(f'{lines:5d} lines  {size:7d} bytes  {path}')
"

# 2. spec_map.json 実在チェック・Markdown 相対リンク切れ検証・原典整合検証
python .cldd/tools/check_spec_sync.py --validate
python .cldd/tools/check_canon_guard.py --validate
```

- 改善バックログ（基盤改善用 Epic やオープン Issue）も対象にする場合は、[close-completed-issues](../close-completed-issues/SKILL.md) の読み取り専用スクリプト（`python .agents/skills/close-completed-issues/scripts/audit_open_issues.py`）または `gh issue list --state all` を併用します。

---

### Step 2: 5 つの監査観点による体系的チェック

1. **観点 A: 陳腐化・旧表記・矛盾**:
   - `cldd.yml` の設定値（`project.default_branch`, `spec.*`, `gates.custom`）と `AGENTS.md`・`.agents/rules/project_rules.md` の記述に食い違いがないか。
   - 存在しないファイルパス・廃止コマンド・引数不一致がないか。
   - `check_spec_sync.py --validate` で相対リンク切れ・欠落パスが 0 件か。
   - `check_canon_guard.py --validate` がエラー 0 件か。
2. **観点 B: 自動検知化済みによる不要ルール（スリム化候補）**:
   - `cldd.yml` の `gates.core`（`canon_guard`, `spec_sync`, `commit_messages`）および `gates.custom`（ビルド・Lint・型チェック・自動テスト等）で既に 100% 機械検知できる手動手順が長文で残っていないか。
   - ※機械検知できない設計意図・例外判断基準・安全ガードは削除対象外とし、リスク評価（低／中／高）を明記する。
3. **観点 C: 重複記載・Single Source of Truth 違反**:
   - 原則「規約・基準の正本は `.agents/rules/*.md`、実行手順の正本は `.agents/skills/*/SKILL.md`、プロジェクト固有設定の正本は `cldd.yml` と `.agents/rules/project_rules.md`」に照らし、コピー＆ペーストによる重複を検出する。
4. **観点 D: 肥大化・トークン効率**:
   - サイズ目安: `AGENTS.md`（150 行超 / 5 KB 超）、`.agents/rules/*.md`（200 行超）、`.agents/skills/*/SKILL.md`（300 行超）を要精査対象とする。
   - 局所的知見・過去の改修履歴・冗長サンプルの削減案を作成する。
5. **観点 E: 改善バックログ衛生管理**:
   - 基盤改善用 Epic や関連 Issue の要確認候補を「対応済み」「重複」「見送り候補」「有効な未トリアージ候補（推奨度：高／中／低＋見送り時の影響 1 行）」へ仕分ける。

---

### Step 3: トリアージレポートの作成と提示（読み取り専用フェーズ完了）

監査結果を以下の 6 セクション構成で整理し、ユーザーへ提示します。**承認なしにファイルや GitHub Issue を変更してはなりません。**

1. **サマリ表**: 観点 A〜E の検出件数・推奨度別件数・1 行要約、`check_spec_sync.py --validate` / `check_canon_guard.py --validate` 結果
2. **削除・スリム化推奨一覧（観点 B・D）**: 対象ファイル・該当行・根拠・リスク・推奨アクション
3. **統合・正本化推奨一覧（観点 C）**: 重複トピック・重複箇所・正本候補・整理案
4. **旧表記・矛盾・リンク切れ一覧（観点 A）**: 対象ファイル・該当行・問題・修正案・根拠
5. **改善バックログ整理案（観点 E）**: 対応済み／重複／見送り候補と、有効な未トリアージ候補（推奨度＋見送り時の影響 1 行）
6. **次のアクション確認（承認待ち）**: Issue/Epic 起票、指定範囲の整理、バックログ整理、レポート確認のみの選択肢を提示

---

### Step 4: ユーザー承認後の実行フロー（承認時のみ実施）

ユーザーから明示的な承認・範囲指定を受けた場合のみ実行します：
1. **改修用 Issue / Epic 起票**: [generate-detailed-issue](../generate-detailed-issue/SKILL.md) に従う。
2. **ローカル設定・固有ルール整理**: 作業用ブランチ（専用ワークツリー）上で変更し、`python .cldd/tools/verify_loop.py --full --base "<BaseBranch>" --prefer-origin-base` の全ゲート合格を確認する。
3. **バックログ整理**: [cldd_issue_pr_rules.md](../../rules/cldd_issue_pr_rules.md) Section 3 に従い UTF-8 安全手順で更新し、更新後に `gh issue view` で確認する。

---

## 完了チェックリスト

- [ ] 棚卸し対象 5 スコープ（設定・入口文書／スキル定義／ツール・マニフェスト／仕様書マップ・原典／改善バックログ）を漏れなく確認した
- [ ] 5 つの監査観点（A〜E）をすべて実施した
- [ ] `check_spec_sync.py --validate` および `check_canon_guard.py --validate` を実行した
- [ ] ユーザー承認前にファイルや GitHub Issue を一切改変していない（読み取り専用ガード順守）
- [ ] 6 セクション構成のトリアージレポート（サマリ表・削除/スリム化推奨・統合/正本化推奨・旧表記/リンク切れ・バックログ整理案・次のアクション確認）を提示し、承認待ちの選択肢を案内した
