# MCP 連携・自動応答対局 詳細設計書

- **対応する原典（Canon）**: [MCP 連携・自動応答対局 原典](../../原典/機能要件/02_MCP連携・自動応答対局.md) / [プロジェクト憲法](../../原典/共通/00_プロジェクト憲法.md)

## 1. 概要

MCP Python SDK v2（`MCPServer`）を用いて、デスクトップアプリ内蔵の Streamable HTTP サーバ（`EmbeddedMcpServer`）と CLI の薄い `stdio` ⇔ Streamable HTTP 透過ブリッジ（`stdio_bridge`）を提供する `mcp_server` 層の技術設計を定義する。
GUI メインスレッドを一切ブロックしない専用バックグラウンドスレッド構成、排他ポート・ループバック閉域保護、および待機タスクの確実なキャンセル・終了回収を保証する。

---

## 2. コンポーネント構成と責務

### 2.1 コンポーネント依存フローチャート

```mermaid
flowchart LR
    Bridge["stdio_bridge (CLI 透過プロキシ)"] --> HttpRunner["EmbeddedMcpServer (uvicorn スレッド)"]
    HttpRunner --> Tracker["activity_tracker (ASGI 接続追跡 / _McpSessionTracker)"]
    Tracker --> McpSrv["create_shogi_mcp_server (MCPServer 8ツール)"]
    McpSrv --> Schemas["schemas (JSON シリアライザ)"]
    McpSrv --> AppSvc["GameApplicationService (Application)"]
    AppSvc --> Domain["domain (将棋ルールエンジン)"]
    AppSvc --> Engine["engine (UsiEngineClient / shogi-mcp-engine)"]
```

### 2.2 主要コンポーネント・インターフェースの責務

| コンポーネント名 | レイヤー | 責務（1〜2行） |
| :--- | :--- | :--- |
| `EmbeddedMcpServer` | MCP Server | ループバック検証・事前排他ソケットバインド・専用バックグラウンドスレッド上での Streamable HTTP 稼働・安全な終了回収に加え、`get_connection_state()` / `subscribe_connection_state()` で接続状態スナップショット取得・購読を提供する |
| `activity_tracker`（`McpClientActivity` / `_McpSessionTracker` / `_McpActivityTrackingMiddleware`） | MCP Server | Streamable HTTP ASGI アプリをラップし、`initialize` の `clientInfo.name`・`Mcp-Session-Id`・in-flight リクエスト・`DELETE /mcp`・無通信タイムアウトをスレッド安全に追跡し、状態変化をロック外直列ドレインで購読者へ通知する |
| `create_shogi_mcp_server` | MCP Server | `MCPServer` へ全 8 公開ツール（読み取り専用 `analyze_position` 含む）を登録し、ルール逸脱操作を排除しつつ `GameApplicationService` へ委譲する |
| `schemas` | MCP Server | 対局スナップショット（設定中キャラクター `agent_persona`・AI 強さレベル `strength_level` を含む）・合法手一覧・局面解析結果（`serialize_analysis_result`）・非合法手ガイド付き拒否・待機結果を構造化 JSON 辞書へ変換する |
| `stdio_bridge` | MCP Server | `stdio_server` と `streamable_http_client` の双方向 `SessionMessage` ストリームを `anyio` タスクグループで透過中継する |

---

## 3. 主要処理シーケンス・並行制御

### 3.1 人間の着手からエージェント自動応答までの処理シーケンス

```mermaid
sequenceDiagram
    actor McpClient
    participant Bridge as stdio_bridge
    participant Server as MCPServer
    participant App as GameApplicationService
    participant Domain as Game

    McpClient->>Bridge: wait_for_turn (JSON-RPC / stdio)
    Note over McpClient,Bridge: プロセス境界 (stdio パイプ)
    Bridge->>Server: Streamable HTTP 中継 (127.0.0.1)
    Note over Bridge,Server: プロセス境界 (ローカル HTTP/SSE)
    Note over Server,App: asyncio.to_thread で専用ワーカースレッド待機（イベントループ非ブロック）
    Server->>App: wait_for_agent_turn(cancel_event)
    App->>Domain: （別スレッド）人間着手 make_move → 合法手検証・適用
    App-->>Server: TurnWaitOutcome (turn_arrived + 最新スナップショット)
    Server-->>Bridge: 局面・合法手・直前人間発言 JSON
    Bridge-->>McpClient: wait_for_turn 応答
    McpClient->>Bridge: make_move(move_usi, comment, expression)
    Bridge->>Server: Streamable HTTP 中継
    Server->>App: apply_move(AGENT, move_usi, comment, expression=normalize_expression(...))
    App->>Domain: make_move 排他検証・適用（未指定/不正 expression は案 C フォールバック）
    App-->>Server: 更新後 GameSnapshot
    Server-->>Bridge: accepted=true + 更新後局面 JSON
    Bridge-->>McpClient: make_move 応答
```

### 3.2 実行境界・排他制御・ライフサイクル

- **非ブロッキング待機・チャット即時通知とキャンセル伝播**:
  - `wait_for_turn` は `asyncio.to_thread` で `GameApplicationService.wait_for_agent_turn` を実行し、MCP サーバの `asyncio` イベントループおよび GUI メインスレッドをブロックしない。
  - `GameApplicationService.send_chat` が `Participant.HUMAN` のメッセージを追加した際は `Condition.notify_all()` で待機スレッドを即座に起床させ、`SERVER_SHUTDOWN` / `CANCELLED` / `GAME_RESTARTED` / `GAME_FINISHED` / `TURN_ARRIVED` より低い優先度で `TurnWaitStatus.CHAT_RECEIVED` と未読人間メッセージ一覧を返却する（エージェント既読インデックス `_agent_seen_chat_index` により既読メッセージの再通知・エージェント自身の発言による誤起床・再待機間の連続送信取りこぼしを防止する）。
  - `_SERVER_INSTRUCTIONS`・各公開ツール（`get_game_state` / `make_move` / `resign` / `send_chat_message` / `wait_for_turn`）の `description`・`GameApplicationService.wait_for_agent_turn` の `reason` および `schemas.py` の `next_action` 案内フィールドに、初回接続時の人間手番待ち・着手／チャット送信後・`turn_arrived`・`chat_received`・`game_restarted`（人間先手／エージェント先手）・`timeout` 各ケースで MCP クライアント側へ応答終了せず `wait_for_turn` 待機ループを維持する行動指針を明記する（`game_finished` および終局済み `game_restarted` 到達時は `match_summary` を参考に 1〜2 文の感想を `send_chat_message` で必ず 1 通送信してから終了、`server_shutdown` / `cancelled` は即時終了する）。あわせて、`agent_persona` が有効な場合は `_SERVER_INSTRUCTIONS`・全対話関連ツール `description`・`wait_for_turn`／`send_chat_message` 応答トップレベルの `agent_persona`・および `next_action` 先頭のロールプレイ厳守指示＋表情指定ガイド（`_with_persona_directive()` + `_EXPRESSION_DIRECTIVE`）により、通常の AI 口調へ戻らず指定キャラクターになりきりつつ場面・キャラに応じた `expression` を使い分ける指針（将棋ルール厳守・合法手選択・待機継続プロトコルを最優先）を毎応答へ明示する。`make_move` / `resign` / `send_chat_message` は任意の `expression` 引数（空文字・不正値は `normalize_expression()` で `None` 化し案 C フォールバックへ委譲するため後方互換かつ着手受理を阻害しない）を受け付け、`serialize_chat_message()` は確定済み `expression`（`str | None`）を含めて返却する。
  - クライアント切断やタスクキャンセル時は `except BaseException` で `cancel_event.set()` を発火し、待機スレッドを最大 0.1 秒以内に終了させる。
- **読み取り専用局面解析（`analyze_position`）の非ブロッキング実行とキャンセル安全**:
  - `analyze_position` は入力パラメータ検証（`multi_pv`: `1..5`, `movetime_ms`: `50..30000`）と終局／合法手有無チェックののち、`asyncio.to_thread(service.analyze_current_position, ...)` でロック外読み取り専用解析を実行し、イベントループ・GUI・手番制御をブロックしない（`CN-MCP-009`, `CN-MCP-INV-005`, `CN-ENG-INV-002`）。
  - キャンセル・クライアント切断時は `except BaseException` で `service.cancel_engine_analysis()` を呼び出してエンジン思考へ `stop` を送出する。
  - `_SERVER_INSTRUCTIONS` および `get_game_state` / `wait_for_turn` / `analyze_position` の説明・`next_action` に、強さ設定に応じた候補手活用指針と `available == false` 時の `fallback_legal_moves` 継続指針を明記する（`CN-MCP-INV-004`, `CN-ENG-006`）。
- **ネットワーク閉域と Windows 排他ポート**:
  - `validate_bind_host` および `validate_bridge_url` はホスト名を小文字正規化したうえで、明示許可なしではループバック（`127.0.0.1`, `localhost`, `::1`）以外を拒否する（小文字正規化により MCP SDK の DNS Rebinding 保護を有効維持する）。
  - Windows 環境では `SO_EXCLUSIVEADDRUSE` を設定して同一ポートへの重複バインドを確実に拒否する。
- **アクティブ接続中の安全シャットダウン**:
  - `EmbeddedMcpServer.stop()` は `service.shutdown()` で待機中ツール呼び出しを即解除したうえで `uvicorn.Server.should_exit = True` と有限の `timeout_graceful_shutdown`（1 秒）で終了を待ち、長寿命 SSE ストリームが残存する場合は `force_exit = True` フォールバックによりスレッドおよびソケットを確実に回収する。
- **Windows GUI 非コンソール環境（`console=False`）対応**:
  - `uvicorn.Config` に `log_config=None` および `use_colors=False` を明示指定し、`sys.stdout` / `sys.stderr` が `None` となる Windows GUI サブシステム起動時にも `uvicorn` 既定 `ColourizedFormatter` の `sys.stdout.isatty()` 呼び出しによる起動クラッシュを防止する。
- **AI エージェント接続状態・セッション追跡ライフサイクル**:
  - `_McpActivityTrackingMiddleware` は `POST /mcp` のリクエストボディを上限（64 KiB）内で非破壊バッファリング＋リプレイ透過しつつ JSON-RPC `initialize` から `params.clientInfo.name` を抽出する（未指定・空白時は `DEFAULT_CLIENT_NAME = "MCP クライアント"` へフォールバック）。
  - レスポンス開始ヘッダ（`2xx` の `Mcp-Session-Id`）およびリクエストヘッダの `Mcp-Session-Id` に基づき `_McpSessionTracker` がアクティブセッション・最終通信時刻（UTC `last_activity_at`）・`in_flight_count` を `RLock` 下で管理し、状態差分がある場合のみ FIFO キュー経由でロック外直列配信する。
  - `wait_for_turn` 待機中や SSE ストリーム維持中は `in_flight_count > 0` として無通信タイムアウト回収から保護する。また、`Mcp-Session-Id` を伴わないステートレス JSON-RPC `POST` 呼び出しのみ処理中を接続中（`agent_connected=True`）として扱い、未知・失効済みの `Mcp-Session-Id` 付き `POST`（`404` 応答）による一時的な誤接続通知を防止する。
  - `DELETE /mcp` 受信時・`404` 応答によるセッション失効検知時・またはバックグラウンド定期クリーンアップタスクによる無通信タイムアウト（既定 `1800` 秒、MCP SDK の `session_idle_timeout` と一致）超過時にセッションを除去して接続状態を更新する。

---

## 4. 外部 I/F 契約（公開 MCP ツール一覧）

| ツール名 | 主な入力 | 返却概要 |
| :--- | :--- | :--- |
| `get_game_state` | `chat_limit: int = 20` | 盤面テキスト・SFEN・持ち駒・手番・手数・直前手・ステータス・終局結果・終局時対局サマリー（`match_summary`: 未終局時 `null`）・直近対話・設定中キャラクター（`agent_persona`: 標準時 `null`、設定時 `{id, name, roleplay_instruction}`）・AI 強さレベル（`strength_level` / `strength_level_ja` / `strength_level_info`）・次アクション案内（`next_action`） |
| `get_legal_moves` | なし | 現在局面の全合法手 USI 配列と件数 |
| `analyze_position` | `multi_pv: int = 3`, `movetime_ms: int \| None = None` | 読み取り専用で内蔵将棋エンジン解析を実行し、`available`・`strength_level`・上位合法候補手配列（`rank`, `move_usi`, `move_ja`, `score_cp`, `mate_plies`, `pv`, `depth`）・`best_move`・`depth`・`nodes`・`elapsed_ms`・`guidance` を返却。利用不可／異常時は `available=false`＋`error_code`＋`error_message`＋`fallback_legal_moves`（盤面非変更） |
| `make_move` | `move_usi: str`, `comment: str = ""`, `expression: str \| None = None` | 合法時は `accepted=true`＋`next_action`＋更新後状態、非合法／手番違反／終局時は `accepted=false`＋`error_code`＋`reason`＋`legal_moves`（`expression` は省略・`null` 可・不正値時は案 C フォールバック） |
| `resign` | `comment: str = ""`, `expression: str \| None = None` | エージェント投了による終局確定と更新後状態（`expression` は省略・`null` 可・不正値時は案 C フォールバック）。終局済み時は `accepted=false`＋`error_code: "game_already_finished"` |
| `wait_for_turn` | `timeout_sec: float = 120.0`, `expected_game_id: int \| None = None` | `status`（`turn_arrived` / `chat_received` / `game_finished` / `game_restarted` / `server_shutdown` / `cancelled` / `timeout` / `invalid_parameter`）・`reason`・`match_summary`（未終局時 `null`）・`agent_persona`（トップレベル露出）・`next_action`（キャラ設定時はロールプレイ厳守指示＋表情指定ガイド付き、終局時は感想 1 通送信→終了案内）・最新状態・`legal_moves`・`recent_human_messages` |
| `send_chat_message` | `message: str`, `expression: str \| None = None` | 局面非干渉で対話メッセージを追加し送信結果（`accepted=true`＋`message`〔`expression` 含む〕＋`agent_persona`＋`next_action`）を返却（`expression` は省略・`null` 可・不正値時は案 C フォールバック）。空白のみは `accepted=false`＋`error_code: "invalid_message"` |
| `get_chat_messages` | `limit: int = 20` | 時系列順の対話履歴と件数 |
