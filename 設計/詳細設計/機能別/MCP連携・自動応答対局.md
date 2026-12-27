# MCP 連携・自動応答対局 詳細設計書

- **対応する原典（Canon）**: [MCP 連携・自動応答対局 原典](../../原典/機能要件/02_MCP連携・自動応答対局.md) / [コーチングモード 原典](../../原典/機能要件/06_コーチングモード.md) / [プロジェクト憲法](../../原典/共通/00_プロジェクト憲法.md)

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
    Tracker --> McpSrv["create_shogi_mcp_server (MCPServer 9ツール)"]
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
| `create_shogi_mcp_server` | MCP Server | `MCPServer` へ全 9 公開ツール（読み取り専用 `analyze_position`・`get_review_context` 含む）を登録し、通常対局・コーチングモード・振り返りモードの行動指針（`_SERVER_INSTRUCTIONS`）とコーチ／振り返り専任時の `make_move` / `resign` 安全拒否を備えつつ `GameApplicationService` へ委譲する |
| `schemas` | MCP Server | 対局スナップショット（`game_mode`・`support_frequency`・コーチング時限定の `coaching_context`・モード別 `agent_persona`・`strength_level`）・合法手一覧・局面解析結果（`serialize_analysis_result`）・着手／投了拒否（`serialize_move_rejection` / `serialize_resign_rejection`）・待機結果（`coaching_event` および段階ヒントの防御的マスク `_sanitize_hint_dict` を含む）を構造化 JSON 辞書へ変換する |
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
- **コーチングモード専任プロトコル・構造化イベント・防御的マスク**:
  - `schemas.py` は `snapshot.is_coaching_mode` に基づき、`serialize_game_state` へ `coaching_context`（`bot_strength_level`, `bot_thinking`, `analyzing_move`, `can_undo`, マスク済み `hint`, `proactive_strategy_hint`, `pending_blunder`, `chance_notice`, `last_bot_move`, `bot_error_message`, `coaching_stats`, `review_highlights`）をコーチングモード時のみ付与し、`is_agent_turn` を常に `False`（`status`: `human_turn` / `bot_turn` / `pending_blunder` / `finished`）とする。通常対局時は `coaching_context` を付与せず既存契約を 100% 維持する（`CN-COACH-INV-001`）。
  - `serialize_wait_outcome` は `TurnWaitStatus.COACHING_EVENT` 時に `coaching_event_type`（`bot_move_commentary` / `blunder_warning` / `chance_notice` / `intent_question` / `proxy_move_done` / `move_undone` / `bot_error`。段階ヒント切替では自動発火しない）および `_sanitize_coaching_payload()` で再検証した `coaching_payload` を返却する。`_sanitize_hint_dict()` により `strategy`（`piece_hints_ja`/`highlights`/`arrows`/`candidates` 除外）および `piece`（`arrows`/`candidates` 除外）段階のネタバレ防止マスクをシリアライズ層でも二重防御する（`CN-COACH-INV-004`）。また `pending_blunder` / `blunder` には固定の原因ラベルを一切付与しない（`CN-COACH-INV-005`）。
  - キャラクター設定時は `_build_coach_roleplay_prefix()` と `_COACH_IMMERSION_DIRECTIVE` に加え、味方コーチ専用の表情指定ガイド `_COACHING_EXPRESSION_DIRECTIVE`（タッグ勝利=`smug`・タッグ敗北=`frustrated`・警告／王手／大駒取り=`surprised`・ピンチ／劣勢=`frustrated`）を `next_action`（`_with_persona_directive()`）へ付与し、`agent_persona`（`role: "coach"` 付与）を「対戦相手」ではなく「人間の隣で一緒に将棋 BOT と戦う味方のコーチ（セコンド）」文脈へ自動合成する。また、将棋エンジン・解析・評価値数値・松/竹/梅の読みといったメタ用語を一切口に出さずキャラ自身の読みとして語る指針を徹底し、終局時はタッグ勝敗区分（勝利／引き分け／惜敗）と `coaching_stats`・`review_highlights` を活かした 1 通総評フローを案内する（`CN-COACH-003`, `CN-COACH-009`）。
  - コーチングモード中に `make_move` / `resign` が呼ばれた場合は、`GameApplicationService` の `CoachingActionNotAllowedError`（`coaching_mode_move_not_allowed` / `coaching_mode_resign_not_allowed`）を捕捉し、盤面・手番・対局結果を一切変更せず `serialize_move_rejection` / `serialize_resign_rejection`（コーチ向け `next_action` 付き）で安全拒否する（`CN-COACH-INV-003`, `CN-MCP-INV-001`, `CN-MCP-INV-002`）。
- **振り返りモード連携・安全拒否・応答分離**:
  - `GameApplicationService` は `enter_review_mode()` / `exit_review_mode()` / `is_review_mode_active()` で振り返りコンテキストを進行中対局状態（盤面・持ち駒・手番・履歴・結果・通常チャット履歴）から完全分離して管理する（`start_new_game()` 時は振り返り状態・質問キュー・アクティブ質問 FIFO を安全に解除する）。
  - `ask_review_question()` は `ReviewQuestion.from_review_item()`（`MoveReviewItem.to_mcp_fact_payload()` 経由、`question_text` 非空必須）で検証済み事実データを構築し、FIFO キューへ積んで `wait_for_agent_turn` を `TurnWaitStatus.REVIEW_QUESTION` で起床させる（配信済み質問は `_active_review_questions` FIFO キューへ保持し、連続質問・再待機時の誤紐付けを防止。振り返りモード外では `review_mode_required` で安全拒否）。
  - `wait_for_agent_turn` は `_shutdown` / `cancel_event` の直後で `_review_mode_active` を評価し、質問到着を最優先配信しつつ質問空時は `game_finished` / `turn_arrived` / `coaching_event` / `chat_received` への誤起床を抑制する。`apply_move(AGENT)` / `resign(AGENT)` は終局判定や手番判定より先に `_review_mode_active` を検査し、`review_mode_move_not_allowed` / `review_mode_resign_not_allowed` の `CoachingActionNotAllowedError` で盤面・履歴・結果不変のまま拒否する。
  - `send_agent_mcp_message()` はロック下で `_review_mode_active` を判定し、振り返りモード中は通常 `_chat_messages` へ書き込まず `ReviewResponse` を生成して `GameEventKind.REVIEW_RESPONSE_RECEIVED` を配信する（通常／コーチングモード時は既存 `send_chat` 経路で `CHAT_ADDED` を配信）。
  - `schemas.py` の `serialize_review_question()` は `REVIEW_FACT_ALLOWED_KEYS` ホワイトリストで防御的再フィルタを行い固定原因ラベル混入を構造的に排除する（`CN-COACH-INV-008`, `CN-PLAY-INV-006`）。振り返りモード時の `agent_persona` は `role: "coach"` の振り返り案内役文脈で合成し、`next_action` へキャラ口調厳守・メタ用語厳禁・固定原因ラベル非捏造・着手／投了禁止・`send_chat_message`→`wait_for_turn` 復帰を埋め込む。
- **読み取り専用局面解析（`analyze_position`）の非ブロッキング実行とキャンセル安全**:
  - `analyze_position` は入力パラメータ検証（`multi_pv`: `1..5`, `movetime_ms`: `50..30000`）と終局／合法手有無チェックののち、`asyncio.to_thread(service.analyze_current_position, ...)` でロック外読み取り専用解析を実行し、イベントループ・GUI・手番制御をブロックしない（`CN-MCP-009`, `CN-MCP-INV-005`, `CN-ENG-INV-002`）。コーチングモードでは対戦相手 BOT の強さにかかわらず常に最高精度の松（`matsu`）固定で解析し、`serialize_analysis_result` はコーチ向け `guidance`（キャラ自身の読みとしてメタ表現禁止・`make_move` / `resign` 禁止・未開示段階ヒントのネタバレ禁止）を返却する。
  - キャンセル・クライアント切断時は `except BaseException` で `service.cancel_engine_analysis()` を呼び出してエンジン思考へ `stop` を送出する。
  - `_SERVER_INSTRUCTIONS` および `get_game_state` / `wait_for_turn` / `analyze_position` の説明・`next_action` に、強さ設定に応じた候補手活用指針と `available == false` 時の `fallback_legal_moves` 継続指針を明記する（`CN-MCP-INV-004`, `CN-ENG-006`）。
- **ネットワーク閉域と Windows 排他ポート**:
  - `validate_bind_host` および `validate_bridge_url` はホスト名を小文字正規化したうえで、明示許可なしではループバック（`127.0.0.1`, `localhost`, `::1`）以外を拒否する（小文字正規化により MCP SDK の DNS Rebinding 保護を有効維持する）。
  - Windows 環境では `SO_EXCLUSIVEADDRUSE` を設定して同一ポートへの重複バインドを確実に拒否する。
- **アクティブ接続中の安全シャットダウン**:
  - `EmbeddedMcpServer.stop()` は `service.shutdown()` で待機中ツール呼び出しを即解除したうえで `uvicorn.Server.should_exit = True` と有限の `timeout_graceful_shutdown`（1 秒）で終了を待ち、長寿命 SSE ストリームが残存する場合は `force_exit = True` フォールバックによりスレッドおよびソケットを確実に回収する。また、バックグラウンドスレッドの `loop.close()` 前にイベントループ上の残存タスク（`sse_starlette` の `_shutdown_watcher()` 等）を有限タイムアウト（1 秒）付きでキャンセル・回収し、`shutdown_asyncgens()` を実行してからループを閉じることで、`Task was destroyed but it is pending!` の未解放タスク警告を抑止する。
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
| `get_game_state` | `chat_limit: int = 20` | `game_mode`・`support_frequency`・盤面テキスト・SFEN・持ち駒・手番・手数・直前手・ステータス（コーチング時は `human_turn`/`bot_turn`/`pending_blunder`/`finished`, `is_agent_turn=false`）・振り返り時は `is_review_mode=true` かつ `is_agent_turn=false`・終局結果・`match_summary`（未終局時 `null`）・直近対話・`agent_persona`（コーチング／振り返り時は `role="coach"`＋味方コーチ文脈合成）・`strength_level`・コーチング時限定の `coaching_context`（マスク済みヒント・悪手保留・好機・直前 BOT 手・統計・3 局面）・`next_action` |
| `get_legal_moves` | なし | 現在局面の全合法手 USI 配列と件数 |
| `analyze_position` | `multi_pv: int = 3`, `movetime_ms: int \| None = None` | 読み取り専用で内蔵将棋エンジン解析を実行し、`available`・`game_mode`・`strength_level`・上位合法候補手配列（`rank`, `move_usi`, `move_ja`, `score_cp`, `mate_plies`, `pv`, `depth`）・`best_move`・`depth`・`nodes`・`elapsed_ms`・モード別 `guidance`（コーチング時は質問事実確認用・ネタバレ禁止）を返却。利用不可／異常時は `available=false`＋`error_code`＋`error_message`＋`fallback_legal_moves`（盤面非変更） |
| `make_move` | `move_usi: str`, `comment: str = ""`, `expression: str \| None = None` | 通常対局の合法時は `accepted=true`＋`next_action`＋更新後状態。非合法／手番違反／終局時・コーチング／振り返りモード時は盤面不変で `accepted=false`＋`error_code`（コーチング時 `coaching_mode_move_not_allowed`、振り返り時 `review_mode_move_not_allowed`）＋`reason`＋`legal_moves`＋`next_action`（`expression` は省略・`null` 可・不正値時は案 C フォールバック） |
| `resign` | `comment: str = ""`, `expression: str \| None = None` | 通常対局のエージェント投了による終局確定と更新後状態（`expression` は省略・`null` 可・不正値時は案 C フォールバック）。終局済み時は `error_code: "game_already_finished"`、コーチングモード時は `coaching_mode_resign_not_allowed`、振り返りモード時は `review_mode_resign_not_allowed` で盤面不変のまま安全拒否 |
| `wait_for_turn` | `timeout_sec: float = 120.0`, `expected_game_id: int \| None = None` | `status`（`turn_arrived` / `coaching_event` / `review_question` / `chat_received` / `game_finished` / `game_restarted` / `server_shutdown` / `cancelled` / `timeout` / `invalid_parameter`）・`reason`・`game_mode`・`support_frequency`・`coaching_event_type` / マスク検証済み `coaching_payload`（`coaching_event` 時）・`review_mode` / ホワイトリスト検証済み `review_question`（`review_question` 時）・`match_summary`・`coaching_stats` / `review_highlights`（コーチング終局時）・`agent_persona`・モード別 `next_action`（キャラ設定時はロールプレイ厳守指示＋表情指定ガイド付き、終局時は感想／総評 1 通送信→終了案内）・最新状態・`legal_moves`・`recent_human_messages` |
| `send_chat_message` | `message: str`, `expression: str \| None = None` | 通常／コーチング時は局面非干渉で対話メッセージを追加し送信結果（`accepted=true`＋`game_mode`＋`message`〔`expression` 含む〕＋`agent_persona`＋モード別 `next_action`）を返却。振り返りモード中は通常チャット履歴へ混入させず `ReviewResponse` / `REVIEW_RESPONSE_RECEIVED` として GUI へ分離配信し、`review_mode=true`・`request_id` を含めて返却する（`expression` は省略・`null` 可・不正値時は案 C フォールバック）。空白のみは `accepted=false`＋`error_code: "invalid_message"` |
| `get_chat_messages` | `limit: int = 20` | 時系列順の対話履歴と件数 |
| `get_review_context` | なし | 振り返りモード状態および現在表示中の局面・診断・比較・読み筋の検証済み事実データ（読み取り専用） |
