# 対局体験・対話 UI 詳細設計書

- **対応する原典（Canon）**: [対局体験・対話 UI 原典](../../原典/機能要件/03_対局体験・対話UI.md) / [プロジェクト憲法](../../原典/共通/00_プロジェクト憲法.md)

## 1. 概要

本設計書は、PySide6 デスクトップ UI 層（`src/shogi_mcp/gui/`）およびアプリケーション起動エントリポイント（`src/shogi_mcp/main.py`）のコンポーネント依存構造、Qt メインスレッドと MCP バックグラウンドスレッド間の非ブロッキングイベント転送、および画面状態同期の現行実装（As-Is）を定義する。

---

## 2. コンポーネント依存フローチャート

```mermaid
flowchart TD
    Main["main.py<br/>起動・DI・終了管理"] --> AppSvc["GameApplicationService<br/>(application 層)"]
    Main --> McpRunner["EmbeddedMcpServer<br/>(mcp_server 層)"]
    Main --> Theme["theme.py<br/>THEME_TOKENS / QSS"]
    Main --> MainWin["ShogiMainWindow<br/>(gui 層)"]
    Main --> McpBridge["McpConnectionSignalBridge<br/>(QueuedConnection)"]

    McpBridge --> MainWin
    MainWin --> Bridge["GameSignalBridge<br/>(QueuedConnection)"]
    MainWin --> Board["ShogiBoardWidget"]
    MainWin --> Captured["CapturedPiecesWidget"]
    MainWin --> Chat["ChatPanel"]
    MainWin --> McpWidget["McpStatusWidget<br/>(McpConnectionInfo)"]
    MainWin --> NewGameDlg["NewGameDialog"]
    Board --> PromoDlg["PromotionDialog"]

    Bridge --> AppSvc
    MainWin --> AppSvc
    Board --> Domain["domain 層<br/>(Move/Square/Turn)"]
    Captured --> Domain
    Chat --> Domain
```

- **レイヤー境界保証**: `gui` 配下の全モジュールは `mcp_server` を一切インポートせず、内蔵 MCP サーバの稼働・AI エージェント接続状態（`running`, `agent_connected`, `connected_client_name`, `active_session_count`, `last_activity_at` 等）は `main.py` が構築する不変値オブジェクト `McpConnectionInfo` と、購読コールバックを注入する `McpConnectionSignalBridge` を経由して `ShogiMainWindow` / `McpStatusWidget` へ反映する。

---

## 3. 主要処理シーケンス（人間着手 → MCP 自動応答 → GUI 自動更新）

```mermaid
sequenceDiagram
    participant User as 利用者 (GUI)
    participant Win as ShogiMainWindow / Board
    participant Bridge as GameSignalBridge
    participant App as GameApplicationService
    participant Domain as domain (Game/Rules)
    participant MCP as EmbeddedMcpServer (別スレッド)

    Note over User,Bridge: Qt メインスレッド（イベントループ）
    Note over MCP: バックグラウンドスレッド（uvicorn / asyncio）

    MCP->>App: wait_for_agent_turn() 待機開始
    User->>Win: 自駒クリック -> 合法先クリック（必要時 PromotionDialog）
    Win->>App: apply_move(HUMAN, move)
    App->>Domain: validate_move / apply_move
    Domain-->>App: 次局面・合法手更新
    App->>App: revision++ / イベントキュー投入 / Condition.notify_all()
    App-->>Win: 最新 GameSnapshot 返却
    Win->>Win: ステータスを「エージェント応答待ち...」へ更新

    App-->>MCP: wait_for_agent_turn() 即時起床 (TURN_ARRIVED)
    MCP->>App: apply_move(AGENT, move, comment)
    App->>Domain: validate_move / apply_move
    Domain-->>App: 次局面・合法手更新
    App->>Bridge: _on_service_event(GameEvent)（ワーカースレッド）
    Note over Bridge,App: スレッド境界（Qt.ConnectionType.QueuedConnection）
    Bridge->>Win: snapshot_updated / chat_added（メインスレッド配信）
    Win->>Win: 盤面・持ち駒・手番・チャットを追加操作なしで自動更新
```

---

## 4. スレッド安全性・イベント配信および UI 状態同期設計

### 4.1 `GameSignalBridge` および `McpConnectionSignalBridge` のライフサイクル・順序保証
- **対局イベント転送（`GameSignalBridge`）**:
  - `GameApplicationService.subscribe()` のリスナーは `_BridgeLifetime` の排他ロック配下で `_raw_event.emit(event)` を行い、`Qt.ConnectionType.QueuedConnection` により Qt メインスレッドの `_on_main_thread()` へ安全に転送する。
  - 単調増加する `snapshot.revision` を検証し、古い `revision` は破棄する。同一 `revision` 内で複数イベント（例: `MOVE_APPLIED` と `CHAT_ADDED` や `GAME_FINISHED`）が連続配信される場合は、`snapshot_updated` のみ初回 1 回に抑止しつつ `chat_added`・`game_finished` を取りこぼさず配信する。
- **MCP 接続状態転送（`McpConnectionSignalBridge`）**:
  - `main.py` から購読登録関数（`ConnectionInfoSubscriber`）を受け取り、MCP バックグラウンドスレッドからの `McpConnectionInfo` 更新を `_BridgeLifetime` 配下で `Qt.ConnectionType.QueuedConnection` 経由の `connection_info_updated` シグナルへ安全に転送する（`ShogiMainWindow.update_mcp_info` へ接続）。
- **破棄安全**: 両ブリッジとも `dispose()` の明示呼び出し（冪等）に加え、`QObject.destroyed` シグナルへ `self` を強参照しない `_BridgeLifetime.dispose()` を接続し、親破棄時の購読リークと `RuntimeError` 競合を防止する。

### 4.2 対話非干渉と操作保護
- **チャット更新時の選択維持（`CN-PLAY-INV-003`）**: `ShogiBoardWidget.update_snapshot()` は `game_id`・`position`・`human_turn`・`is_finished`・`current_participant` が不変（チャット追加のみ）の場合、盤上・持ち駒の選択状態と合法手ハイライトを保持する。局面・対局が変化した場合のみ選択をクリアし `selection_cleared` を発火して持ち駒パネルと同期する。
- **ネストイベントループ保護**:
  - `PromotionDialog` 復帰後に呼び出し前の `game_id`・`position` 一致および `_can_human_act()` を再検証し、待機中の対局切替を跨いだ誤適用を防ぐ。
  - 新規対局ボタン押下時は事前確認に加え、`NewGameDialog` 復帰後に `is_game_in_progress()` が真へ変化していた場合も再度確認を挟み、進行中対局の無断破棄を防止する（`CN-APP-INV-003`）。

---

## 5. 起動・終了ライフサイクル（`src/shogi_mcp/main.py`）

| フェーズ | 処理内容 | 異常時・保護動作 |
| :--- | :--- | :--- |
| 引数解析・ホスト検証 | `--host` / `--port` / `--path` / `--allow-external` / `--version` を解析し `validate_bind_host()` を実行 | `--allow-external` なしの外部ホスト指定は設定エラー（終了コード 2）で起動拒否（`CN-APP-INV-002`） |
| 依存組立・MCP 自動起動 | `GameApplicationService` と `EmbeddedMcpServer` を生成して `start()` を実行し、`build_mcp_connection_info()` で `McpConnectionInfo` を生成 | `OSError`（ポート競合等）はアプリを落とさず `running=False` と理由を画面パネルへ表示 |
| GUI 起動・状態購読配線 | `QApplication` へ `build_app_stylesheet()` を適用し `ShogiMainWindow` を表示。起動成功時は `create_mcp_connection_bridge()` で接続状態購読を `ShogiMainWindow.update_mcp_info` へ配線し直後に最新スナップショットを再同期 | すべてのウィジェットが `theme.py` のセマンティックトークンを適用。購読登録直前の接続取りこぼしを防止 |
| 安全終了 | `closeEvent` および `finally` から冪等な `shutdown_once()` を実行（`mcp_bridge.dispose()` / `bridge.dispose()` → `service.shutdown()` → `mcp_server.stop()`） | 接続状態購読の確実な解除・待機中 `wait_for_turn` への `SERVER_SHUTDOWN` 即時通知・バックグラウンドスレッドの残留なし停止（`CN-APP-003`） |
