# 対局メイン画面 UI 仕様書

- **実装ファイル**: `src/shogi_mcp/gui/main_window.py`, `src/shogi_mcp/gui/home_view.py`, `src/shogi_mcp/gui/mcp_connection_dialog.py`, `src/shogi_mcp/gui/mcp_status_widget.py`, `src/shogi_mcp/gui/board_widget.py`, `src/shogi_mcp/gui/piece_renderer.py`, `src/shogi_mcp/gui/captured_widget.py`, `src/shogi_mcp/gui/chat_panel.py`, `src/shogi_mcp/gui/new_game_dialog.py`, `src/shogi_mcp/gui/promotion_dialog.py`
- **対応する原典（Canon）**: [対局体験・対話 UI 原典](../../../原典/機能要件/03_対局体験・対話UI.md)（`CN-PLAY-001`〜`CN-PLAY-007`, `CN-PLAY-INV-001`〜`003`）

## 1. 画面概要・画面遷移

Shogi_MCP のメインウィンドウ（`ShogiMainWindow`）は、中央ウィジェットに `QStackedWidget` を採用し、和モダンテーマのもとで **ホーム／スタート画面（`HomeView`）** と **対局画面（`game_view`）** を切り替える 2 画面構成を提供する。
アプリ起動時は `HomeView` を初期表示し、MCP 接続設定および 2 段ステータス詳細確認はヘッダー右上の 3 段階ステータスバッジ（`McpStatusBadge`）またはホーム画面バナーから開く **MCP 接続・エージェント状態モーダル（`McpConnectionDialog`）** へ集約する。

```mermaid
flowchart LR
    Home["ホーム / スタート画面<br/>(HomeView / 初期表示)"] -->|"「対局を開始する」 / 「進行中の対局に戻る」"| Game["対局画面<br/>(game_view)"]
    Game -->|"「← ホーム」"| Home
    Home -->|"右上ステータスバッジ / バナーボタン"| McpModal["MCP 接続・エージェント状態モーダル<br/>(McpConnectionDialog)"]
    Game -->|"右上ステータスバッジ"| McpModal
    McpModal -->|"「閉じる」"| Home
    McpModal -->|"「閉じる」"| Game
```

---

## 2. レイアウト構成（As-Is ASCII モックアップ）

### 2.1 ホーム / スタート画面（起動時初期表示）

```text
+---------------------------------------------------------------------------------+
| [☗] Shogi_MCP — AI 対話将棋                              [● AI 接続待ち / 接続済み] |
+---------------------------------------------------------------------------------+
|                                                                                 |
|                 +---------------------------------------------+                 |
|                 |                  Shogi_MCP                  |                 |
|                 |   AI エージェントと MCP 経由で対話しながら  |                 |
|                 |                 楽しむ本将棋                |                 |
|                 | +-----------------------------------------+ |                 |
|                 | | AI エージェントの接続を待っています     | |                 |
|                 | | MCP サーバ稼働中 (127.0.0.1:8765)       | |                 |
|                 | |                       [接続設定を開く]  | |                 |
|                 | +-----------------------------------------+ |                 |
|                 | あなたの担当手番を選択                      |                 |
|                 | +-------------------+ +-------------------+ |                 |
|                 | | ☗ 先手（あなた）  | | ☖ 後手（あなた）  | |                 |
|                 | | 初手を指します    | | AI が初手を指す   | |                 |
|                 | +-------------------+ +-------------------+ |                 |
|                 | [             対局を開始する              ] |                 |
|                 | [  進行中の対局に戻る（未終局時のみ表示） ] |                 |
|                 +---------------------------------------------+                 |
|                                                                                 |
+---------------------------------------------------------------------------------+
| ステータスバー（通知・エラー表示）                                              |
+---------------------------------------------------------------------------------+
```

### 2.2 対局画面（`game_view`）

```text
+---------------------------------------------------------------------------------+
| [← ホーム]                                               [● AI 接続待ち / 接続済み] |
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
|  | 歩| 歩| 歩| 歩| 歩| 歩| 歩| 歩| 歩| 三  五角形) |                             |
|  |   |   | ・|   |   | ・|   |   |   | 四 (星4点)  |                             |
|  |   |   |   |   |   |   |   |   |   | 五          |                             |
|  |   |   | ・|   |   | ・|   |   |   | 六          |                             |
|  | 歩| 歩| 歩| 歩| 歩| 歩| 歩| 歩| 歩| 七 (自分駒: |                             |
|  |   | 角|   |   |   |   |   | 飛|   | 八  五角形) |                             |
|  | 香| 桂| 銀| 金| 玉| 金| 銀| 桂| 香| 九 (成駒朱色)| [メッセージを入力...] [送信] |
|  +---+---+---+---+---+---+---+---+---+            |                             |
| [木目調駒台] あなた（先手）の持ち駒: [歩×2]        |                             |
+---------------------------------------------------+-----------------------------+
| ステータスバー（エラー・終局・新規対局通知）                                      |
+---------------------------------------------------------------------------------+
```

---

## 3. 主要 UI コンポーネント・コントロール一覧

| 要素 | コンポーネント | 適用トークン / QSS プロパティ（正本: `theme.py`） | 備考 |
| :--- | :--- | :--- | :--- |
| ウィンドウ背景・画面スタック | `ShogiMainWindow` + `QStackedWidget` | `surface-window`, `text-primary` | 初期サイズ 1120×760、起動時は `HomeView` 表示 |
| スリムヘッダー（ホーム／対局） | `QFrame` + `QPushButton` + `QLabel` | `panelRole="slimHeader"`, `labelRole="appIcon" / "sectionTitle"`, `btnRole="ghost"`（`header-bg`, `header-border`） | ホーム画面はアイコン＋タイトル＋バッジ、対局画面は左上「← ホーム」＋右上バッジ |
| 3 段階 AI 接続ステータスバッジ | `McpStatusBadge` (`QPushButton`) | `badgeRole="connected" / "waiting" / "error"`（`status-connected-*`, `status-waiting-*`, `status-error-*`） | クリックで `McpConnectionDialog` を開く。緑「● AI 接続済み (<name>)」／琥珀「● AI 接続待ち」／赤「● MCP 停止中」 |
| ホーム中央カード・接続バナー | `HomeView` (`QFrame` + `QLabel` + `QPushButton`) | `panelRole="homeCard"`, `labelRole="heroTitle" / "heroSubtitle"`, `statusCardRole="connected" / "waiting" / "error"`, `statusTextRole`, `statusSubtextRole`, `btnRole="secondary"` | 3 状態の接続状態案内と「接続設定を開く」導線をリアルタイム同期 |
| 手番選択カード・開始／復帰ボタン | `HomeView` (`QPushButton`) | `btnRole="turnCard"`（`selected="true" / "false"`）, `btnRole="primary"`（「対局を開始する」）, `btnRole="secondary"`（「進行中の対局に戻る」） | 選択中 × ホバー分離。「進行中の対局に戻る」は未終局の進行中対局があるときのみ表示 |
| 対局ステータスバッジ・終局バナー | `QLabel` / `QFrame` | `statusRole="human_turn" / "agent_wait" / "finished"`, `panelRole="resultBanner"`, `labelRole="bannerText"` | 手番・応答待ち・終局を即時表示。終局バナーは未終局時非表示 |
| 新規対局 / 投了ボタン | `QPushButton` | `btnRole="secondary"`, `btnRole="danger"`（`accent-secondary*`, `accent-danger*`） | 投了は未終局のみ有効 |
| レスポンシブ将棋盤・五角形駒 | `ShogiBoardWidget` + `piece_renderer` | `panelRole="boardFrame"`, `board-frame*`, `board-surface*`, `board-grid-border`, `board-coord-text`, `board-cell-*`, `piece-*`, `accent-warning` | `QPainter` によるアスペクト比維持・中央拡大描画、4 箇所の星、段筋座標反転追従、五角形黄楊風駒、直前手ハイライト・合法手ドット／捕獲リング |
| 木目調駒台・持ち駒 | `CapturedPiecesWidget` (`HandPieceButton`) | `panelRole="komadai"`, `labelRole="komadaiTitle" / "komadaiMuted"`, `btnRole="handPiece"`, `selected="true" / "false"`, `komadai-*`, `hand-btn-*`, `hand-badge-*`, `piece-*` | ミニ五角形駒アイコン＋2 枚以上の枚数バッジ（`×2` 等）。相手側は常時非操作、自分側は自手番のみ有効 |
| 対話チャットパネル | `ChatPanel` | `panelRole="card"`, `chatRole="human" / "agent"`（`chat-human-*`, `chat-agent-*`）, `btnRole="primary"` | 右カラム全体へ配置。Enter キーまたは「送信」ボタンで送信 |

---

## 4. モーダルダイアログ構成

- **MCP 接続・エージェント状態モーダル（`McpConnectionDialog`, `dialogRole="modal"`）**:
  - 上部に **2 つの独立ステータスカード**（`statusCardRole="connected" / "waiting" / "error"`, `labelRole="cardCaption"`, `statusTextRole`, `statusSubtextRole`）を横並び配置：
    - 左カード「MCP サーバ」: 稼働中 (`host:port`) / 停止中（エラー内容）
    - 右カード「AI エージェント」: 接続済み（クライアント名・セッション数・最終通信時刻） / 未接続（待機中）
  - 中部カード（`panelRole="card"`）: Streamable HTTP 接続先 URL および `stdio` ブリッジ起動コマンドの読み取り専用 `QLineEdit`＋`btnRole="secondary"`「コピー」ボタン＋コピー完了フィードバックラベル。
  - 下部カード（`panelRole="card"`, `labelRole="guideStep"`）: 3 ステップの接続クイックガイド。フッターに `btnRole="primary"`「閉じる」ボタン。表示中もリアルタイム同期更新される。
- **成り選択ダイアログ（`PromotionDialog`）**:
  - 成り・不成の双方を選択可能な移動時のみ表示。`btnRole="primary"`「成る（成駒名）」、`btnRole="secondary"`「成らない（生駒名）」・「キャンセル」を配置。
- **新規対局ダイアログ（`NewGameDialog`）**:
  - 対局画面の「新規対局」ボタン押下時に表示。人間の担当手番を選択するラジオボタン（先手／後手）、`btnRole="primary"`「対局開始」、`btnRole="secondary"`「キャンセル」を配置。
- **確認ダイアログ（`QMessageBox.question`）**:
  - 対局途中での新規対局破棄確認（ホーム画面・対局画面共通）および投了確認に使用（既定フォーカスは `No`）。

---

## 5. 状態別 UI 振る舞い

### 5.1 対局状態別（対局画面）

| 画面状態 | ステータスバッジ | 盤面・自分持ち駒 | 投了ボタン | 終局バナー | 対話チャット |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 人間の手番 | `human_turn`（あなたの手番） | 選択・合法手ドット／リングガイド・着手可 | 有効 | 非表示 | 送受信可（選択維持） |
| エージェント応答待ち | `agent_wait`（エージェント応答待ち...） | 盤面クリック拒否・持ち駒ボタン無効化 | 有効 | 非表示 | 送受信可 |
| 終局 | `finished`（終局） | 盤面クリック拒否・持ち駒ボタン無効化 | 無効 | 表示（勝者・理由） | 送受信可 |

### 5.2 MCP / AI 接続状態別（ホーム・対局ヘッダー・モーダル共通）

| 接続状態 | バッジ (`badgeRole`) | ホーム画面バナー (`statusCardRole`) | モーダル左カード（MCP サーバ） | モーダル右カード（AI エージェント） |
| :--- | :--- | :--- | :--- | :--- |
| AI 接続済み | `connected` (`● AI 接続済み (<name>)`) | `connected`（接続済み・対局準備 OK ✓） | `connected`（稼働中 `host:port`） | `connected`（クライアント名・セッション数・最終通信時刻） |
| AI 接続待ち | `waiting` (`● AI 接続待ち`) | `waiting`（接続待ち案内＋「接続設定を開く」） | `connected`（稼働中 `host:port`） | `waiting`（未接続・待機中） |
| MCP 停止中 | `error` (`● MCP 停止中`) | `error`（停止メッセージ＋エラー確認導線） | `error`（停止中・エラー内容） | `error`（未接続・待機不可） |

---

## 6. インタラクション・画面固有トリガー

- **画面遷移（`HomeView` ⇄ `game_view`）**: ホーム画面で手番カードを選択し「対局を開始する」を押すと新規対局を開始して対局画面へ切り替わる（進行中対局がある場合は破棄確認ダイアログを挟む）。対局画面左上の「← ホーム」で進行中対局を保持したままホーム画面へ戻り、未終局時は「進行中の対局に戻る」から元の局面へ復帰できる。
- **MCP 接続モーダル起動・コピー**: ホーム画面・対局画面の右上 `McpStatusBadge` またはホームバナーのボタン押下で `McpConnectionDialog` を開き、URL・`stdio` コマンドの「コピー」押下でクリップボードへ格納しフィードバックを表示する（次回再オープン時にフィードバックをクリア）。
- **盤面マウス操作（`mousePressEvent` / `mouseMoveEvent`）**: クリック座標を `square_at()` で将棋座標へ変換する。自駒クリックで選択強調および合法移動先ドット／捕獲リングを表示、再クリックまたは盤外クリックで解除、合法手マスクリックで着手確定（必要時 `PromotionDialog`）。ホバー中は操作可能マス上でポインタカーソルへ変化し、選択中マス上でも専用ホバートークンで視認性を維持する。
- **持ち駒クリック（`HandPieceButton`）**: ミニ五角形駒ボタン選択で `piece_selected` 発火 → 盤面の合法打ち先をドットガイド表示。盤面クリックで打ち着手確定・`selection_cleared` により持ち駒選択解除。
- **チャット送信**: 空文字・空白のみの入力は送信抑止。送信成功時に入力欄をクリアし、最下部へ自動スクロール。
