# 原典：ドメインルール / Canon: Domain Rules

<!-- cldd.yml の spec.language（ja / en）に合わせて見出し言語を統一してください -->

## 1. 目的 / Purpose
システムが扱うコア概念（ユビキタス言語）の定義と関係性を固定し、設計・実装の解釈ズレを防ぐ。

## 2. 概念定義（Domain Concepts）

| 概念名 / Concept | 英語名 / Identifier | 役割（利用者視点の定義） / Role | 永続化 / Persisted |
| :--- | :--- | :--- | :---: |
| <概念A> | `<ConceptA>` | <利用者視点での意味・責務を 1 行で記載> | あり / Yes |
| <概念B> | `<ConceptB>` | <利用者視点での意味・責務を 1 行で記載> | なし（セッション内） / No |

## 3. 概念間の関係・不変ルール（Invariants）
- **[CN-DOM-INV-001]** `<ConceptA>` と `<ConceptB>` の間で常に成り立つべき関係・整合性制約を 1〜2 行で記載すること。
- **[CN-DOM-INV-002]** <ある概念の変更が別の概念の整合性を意図せず破壊しないこと等>
