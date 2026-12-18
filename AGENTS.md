# Shogi_MCP — AI Agent Guide

本ファイルは **Shogi_MCP** における AI エージェント向けの全体地図・最重要ガードレール・正本（SSoT）への入口です。
プロジェクト固有のビルド・テスト・コーディング規約は [.agents/rules/project_rules.md](.agents/rules/project_rules.md) および [cldd.yml](cldd.yml) を参照してください。

## 1. プロジェクト概要

- **プロジェクト名**: Shogi_MCP
- **ベースブランチ**: `develop`
- **仕様書ディレクトリ構成**: `設計`（言語: `ja`）
- **自律ループモード**: `full_auto`

## 2. 最重要ガードレール・標準コマンド

- **設定の正本**: 仕様書パス・ベースブランチ・カスタムゲートはすべて [cldd.yml](cldd.yml) に従う。
- **統合検証（PR 作成前・レビュー対応完了前に必須）**:
  ```bash
  python .cldd/tools/verify_loop.py --full --base "develop" --prefer-origin-base
  ```
- **作業ツリー運用**: `develop` での直接開発は禁止。`.cldd/tools/worktree_manager.py` で `.agent_worktrees/` 配下に専用ワークツリーを作成して作業する。
- **Verifier・原典保護**:
  - テスト改ざん・警告の安易な抑制・`cldd.yml` ゲートや `.cldd/tools/` の無断緩和を禁止する。
  - 確定済み原典（`設計/原典`）は **Read-Only** とし、AI エージェントによる直接編集を禁止する（改定提案は `設計/原典_draft` へ RFC として出力する）。

## 3. 参照マップ（Single Source of Truth）

- **CLDD 共通ルール**: `.agents/rules/cldd_*.md`
- **プロジェクト固有ルール**: [.agents/rules/project_rules.md](.agents/rules/project_rules.md)
- **利用可能スキル**: `.agents/skills/*/SKILL.md`
- **仕様書トップ**: [設計/index.md](設計/index.md)
- **確定済み原典（Read-Only）**: [設計/原典/index.md](設計/原典/index.md)
- **仕様書対応マップ**: [設計/spec_map.json](設計/spec_map.json)
