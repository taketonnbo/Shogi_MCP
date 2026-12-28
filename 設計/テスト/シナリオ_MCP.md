# システムテストシナリオ: MCP 連携・自動応答対局（`MCP`）

- **対応する原典（Canon）**:
  - [MCP 連携・自動応答対局](../原典/機能要件/02_MCP連携・自動応答対局.md)（`CN-MCP-001`〜`010`、`CN-MCP-INV-001`〜`009`）
  - [コーチングモード](../原典/機能要件/06_コーチングモード.md)（関連不変制約 `CN-COACH-INV-003`, `CN-COACH-INV-004`, `CN-COACH-INV-009`, `CN-COACH-INV-010`）

> 対象 MCP 公開ツール全 9 件（`src/shogi_mcp/mcp_server/server.py`）:
> `get_game_state` / `get_legal_moves` / `analyze_position` / `make_move` / `resign` / `wait_for_turn` / `send_chat_message` / `get_chat_messages` / `get_review_context`
>
> **欠番方針**: `自動参照` のみの結合テストシナリオ 23 件（`ST-MCP-002`〜`009`、`012`〜`026`）は本ファイルから分離し、[トレーサビリティマトリクス](トレーサビリティマトリクス.md) の `ENV-AUTO` 担保先へ集約しました（既存 ID の欠番は振り直しません）。

---

### ST-MCP-001: Streamable HTTP と `stdio` ブリッジ双方からの同一対局状態接続
- **対象要件 ID**: `CN-MCP-001`, `CN-APP-002`
- **種別**: 正常 / **優先度**: P0 / **検証方法**: 自動参照（`tests/integration/test_mcp_http_server.py`, `tests/integration/test_mcp_stdio_bridge.py`） + 実機手動
- **前提条件**: デスクトップアプリが `http://127.0.0.1:8765/mcp` で起動中。
- **操作手順**:
  1. Streamable HTTP クライアントで `list_tools` および `get_game_state` を呼び出す。
  2. `stdio` ブリッジ（`shogi-mcp-bridge`）経由の別クライアントからも `list_tools` および `get_game_state` を呼び出す。
  3. GUI 側で 1 手着手し、双方のクライアントから再度 `get_game_state` を取得する。
- **期待結果**:
  - 公開ツール数がちょうど 9 件（上記 9 ツール）で一致する。
  - HTTP / `stdio` のどちらから参照しても同一の SFEN・手数・手番・直前手が返却される。
- **結果 / 証跡**: `未実施`

### ST-MCP-010: 人間着手による自動手番引き継ぎ（話しかけ不要）
- **対象要件 ID**: `CN-MCP-005`
- **種別**: 正常 / **優先度**: P0 / **検証方法**: 自動参照（`tests/integration/test_mcp_http_server.py`） + 実機手動
- **前提条件**: 通常対局・人間先手で開始済み。
- **操作手順**:
  1. MCP エージェントが `wait_for_turn` を呼び出して待機する。
  2. 人間がチャットを一切送らずに GUI で合法手（例: `7g7f`）を指す。
  3. エージェントが返却結果をもとに `make_move` を返す。
- **期待結果**:
  - 人間の話しかけなしで `wait_for_turn` が即座に `status: "turn_arrived"`・最新局面・全合法手一覧を返す。
  - エージェントの着手がそのまま盤面へ自動反映される。
- **結果 / 証跡**: `未実施`

### ST-MCP-011: エージェント先手時の自動初手開始
- **対象要件 ID**: `CN-MCP-006`
- **種別**: 正常 / **優先度**: P0 / **検証方法**: 自動参照（`tests/integration/test_mcp_http_server.py`） + 実機手動
- **前提条件**: (a) 既にエージェント先手で新規対局開始済み、(b) 待機中にエージェント先手で新規対局を開始。
- **操作手順**:
  1. エージェントが `wait_for_turn` を呼び出す。
- **期待結果**:
  - 人間の話しかけなしで即座に手番到来（(b) は `game_restarted` 通知）が返却され、エージェントが初手を着手できる。
- **結果 / 証跡**: `未実施`
