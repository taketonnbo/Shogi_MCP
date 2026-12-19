# 対局メイン画面 UI 仕様書

- **実装ファイル**: `src/shogi_mcp/gui/main_window.py`, `src/shogi_mcp/gui/board_widget.py`, `src/shogi_mcp/gui/piece_renderer.py`, `src/shogi_mcp/gui/captured_widget.py`, `src/shogi_mcp/gui/chat_panel.py`, `src/shogi_mcp/gui/mcp_status_widget.py`, `src/shogi_mcp/gui/new_game_dialog.py`, `src/shogi_mcp/gui/promotion_dialog.py`
- **対応する原典（Canon）**: [対局体験・対話 UI 原典](../../../原典/機能要件/03_対局体験・対話UI.md)（`CN-PLAY-001`〜`CN-PLAY-007`, `CN-PLAY-INV-001`〜`003`）

## 1. 画面概要

Shogi_MCP のメインウィンドウ（`ShogiMainWindow`）として、和モダンテーマのもとで左カラムに対局ステータス・終局結果バナー・木目調駒台（双方の持ち駒）・`QPainter` ベースのレスポンシブ 9×9 将棋盤、右カラムに対話チャットパネルおよび MCP 接続状態パネルを配置した 2 カラム構成を提供する。

---

## 2. レイアウト構成（As-Is ASCII モックアップ）

```text
+---------------------------------------------------------------------------------+
| Shogi_MCP — AI 対話将棋                                                         |
+---------------------------------------------------+-----------------------------+
| [あなたの手番(先手)] 0手目 / あなた=先手 [新規対局][投了] | 対話チャット                 |
+---------------------------------------------------+  +-----------------------+  |
| [終局バナー: 終局時のみ表示（勝者・終局理由）]      |  | AI エージェント 12:00  |  |
+---------------------------------------------------+  | 3四歩と角道を開けます |  |
| [木目調駒台] AI エージェント（後手）の持ち駒: なし  |  +-----------------------+  |
+---------------------------------------------------+  +-----------------------+  |
|    9   8   7   6   5   4   3   2   1              |  | あなた         12:01  |  |
|  +---+---+---+---+---+---+---+---+---+            |  | いい勝負にしましょう  |  |
|  | 香| 桂| 銀| 金| 王| 金| 銀| 桂| 香| 一 (相手駒: |  +-----------------------+  |
|  |   | 飛|   |   |   |   |   | 角|   | 二  180°回転|                             |
|  | 歩| 歩| 歩| 歩| 歩| 歩| 歩| 歩| 歩| 三  五角形) | [メッセージを入力...] [送信] |
|  |   |   | ・|   |   | ・|   |   |   | 四 (星4点)  +-----------------------------+
|  |   |   |   |   |   |   |   |   |   | 五          | MCP 接続状態 稼働中 (127.0.0.1:8765)|
|  |   |   | ・|   |   | ・|   |   |   | 六          | Streamable HTTP 接続先 URL  |
|  | 歩| 歩| 歩| 歩| 歩| 歩| 歩| 歩| 歩| 七 (自分駒: | [http://127.0.0.1:8765/mcp][コピー]|
|  |   | 角|   |   |   |   |   | 飛|   | 八  五角形) | stdio ブリッジ起動コマンド   |
|  | 香| 桂| 銀| 金| 玉| 金| 銀| 桂| 香| 九 (成駒朱色)| [shogi-mcp-bridge ...][コピー]|
|  +---+---+---+---+---+---+---+---+---+            | コピー結果フィードバック     |
| [木目調駒台] あなた（先手）の持ち駒: [歩×2]        |                             |
+---------------------------------------------------+-----------------------------+
| ステータスバー（エラー・終局・新規対局通知）                                      |
+---------------------------------------------------------------------------------+
```

---

## 3. 主要 UI コンポーネント・コントロール一覧

| 要素 | コンポーネント | 適用トークン / QSS プロパティ（正本: `theme.py`） | 備考 |
| :--- | :--- | :--- | :--- |
| ウィンドウ背景 | `ShogiMainWindow` | `surface-window`, `text-primary` | 初期サイズ 1120×760 |
| ステータスバッジ | `QLabel` | `statusRole="human_turn" / "agent_wait" / "finished"`（`status-human`, `status-agent-wait`, `status-finished`, `text-on-accent`） | 手番・応答待ち・終局を即時表示 |
| 終局結果バナー | `QFrame` + `QLabel` | `panelRole="resultBanner"`, `labelRole="bannerText"`（`status-finished`, `text-on-accent`） | 未終局時は非表示 |
| 新規対局 / 投了ボタン | `QPushButton` | `btnRole="secondary"`, `btnRole="danger"`（`accent-secondary*`, `accent-danger*`） | 投了は未終局のみ有効 |
| レスポンシブ将棋盤・五角形駒 | `ShogiBoardWidget` + `piece_renderer` | `panelRole="boardFrame"`, `board-frame*`, `board-surface*`, `board-grid-border`, `board-coord-text`, `board-cell-*`, `piece-*`, `accent-warning` | `QPainter` によるアスペクト比維持・中央拡大描画、4 箇所の星、段筋座標反転追従、五角形黄楊風駒（相手駒 180 度回転・成駒朱色）、直前手ハイライト・合法手ドット／捕獲リング |
| 木目調駒台・持ち駒 | `CapturedPiecesWidget` (`HandPieceButton`) | `panelRole="komadai"`, `labelRole="komadaiTitle" / "komadaiMuted"`, `btnRole="handPiece"`, `selected="true" / "false"`, `komadai-*`, `hand-btn-*`, `hand-badge-*`, `piece-*` | ミニ五角形駒アイコン＋2 枚以上の枚数バッジ（`×2` 等）。相手側は常時非操作、自分側は自手番のみ有効 |
| 対話チャットパネル | `ChatPanel` | `panelRole="card"`, `chatRole="human" / "agent"`（`chat-human-*`, `chat-agent-*`）, `btnRole="primary"` | Enter キーまたは「送信」ボタンで送信 |
| MCP 接続状態パネル | `McpStatusWidget` | `panelRole="card"`, `mcpRole="running" / "stopped"`（`status-mcp-ok`, `status-mcp-stopped`）, `labelRole="muted"`, `btnRole="secondary"` | 稼働状態・AI エージェント接続状態（クライアント名・アクティブセッション数）をリアルタイム反映、Read-Only 入力欄＋クリップボードコピー |

---

## 4. モーダルダイアログ構成

- **成り選択ダイアログ（`PromotionDialog`）**:
  - 成り・不成の双方を選択可能な移動時のみ表示。`btnRole="primary"`「成る（成駒名）」、`btnRole="secondary"`「成らない（生駒名）」・「キャンセル」を配置。
- **新規対局ダイアログ（`NewGameDialog`）**:
  - 人間の担当手番を選択するラジオボタン（先手／後手）、`btnRole="primary"`「対局開始」、`btnRole="secondary"`「キャンセル」を配置。
- **確認ダイアログ（`QMessageBox.question`）**:
  - 対局途中での新規対局破棄確認および投了確認に使用（既定フォーカスは `No`）。

---

## 5. 状態別 UI 振る舞い

| 画面状態 | ステータスバッジ | 盤面・自分持ち駒 | 投了ボタン | 終局バナー | 対話チャット |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 人間の手番 | `human_turn`（あなたの手番） | 選択・合法手ドット／リングガイド・着手可 | 有効 | 非表示 | 送受信可（選択維持） |
| エージェント応答待ち | `agent_wait`（エージェント応答待ち...） | 盤面クリック拒否・持ち駒ボタン無効化 | 有効 | 非表示 | 送受信可 |
| 終局 | `finished`（終局） | 盤面クリック拒否・持ち駒ボタン無効化 | 無効 | 表示（勝者・理由） | 送受信可 |

---

## 6. インタラクション・画面固有トリガー

- **盤面マウス操作（`mousePressEvent` / `mouseMoveEvent`）**: クリック座標を `square_at()` で将棋座標へ変換する。自駒クリックで選択強調および合法移動先ドット／捕獲リングを表示、再クリックまたは盤外クリックで解除、合法手マスクリックで着手確定（必要時 `PromotionDialog`）。ホバー中は操作可能マス上でポインタカーソルへ変化し、選択中マス上でも専用ホバートークンで視認性を維持する。
- **持ち駒クリック（`HandPieceButton`）**: ミニ五角形駒ボタン選択で `piece_selected` 発火 → 盤面の合法打ち先をドットガイド表示。盤面クリックで打ち着手確定・`selection_cleared` により持ち駒選択解除。
- **チャット送信**: 空文字・空白のみの入力は送信抑止。送信成功時に入力欄をクリアし、最下部へ自動スクロール。
- **接続情報コピー**: 「コピー」押下でクリップボードへ格納し、パネル下部にコピー完了フィードバックを表示。
