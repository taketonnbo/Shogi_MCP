# システムテストシナリオ: MCP 連携・自動応答対局（`MCP`）

- **対応する原典（Canon）**:
  - [MCP 連携・自動応答対局](../原典/機能要件/02_MCP連携・自動応答対局.md)（`CN-MCP-001`〜`010`、`CN-MCP-INV-001`〜`009`）
  - [コーチングモード](../原典/機能要件/06_コーチングモード.md)（関連不変制約 `CN-COACH-INV-003`, `CN-COACH-INV-004`, `CN-COACH-INV-009`, `CN-COACH-INV-010`）

> 対象 MCP 公開ツール全 9 件（`src/shogi_mcp/mcp_server/server.py`）:
> `get_game_state` / `get_legal_moves` / `analyze_position` / `make_move` / `resign` / `wait_for_turn` / `send_chat_message` / `get_chat_messages` / `get_review_context`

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

### ST-MCP-002: `stdio` ブリッジ接続先未起動・切断時の非ゼロ安全終了
- **対象要件 ID**: `CN-MCP-001`, `CN-APP-INV-001`
- **種別**: 異常 / **優先度**: P1 / **検証方法**: 自動参照（`tests/integration/test_mcp_stdio_bridge.py`）
- **前提条件**: 指定ポートに内蔵 MCP サーバが起動していない。
- **操作手順**:
  1. 未起動ポートに向けて `stdio` ブリッジを起動しツール呼出を試みる。
  2. 稼働中の接続先サーバを途中で停止して次のツール呼出を行う。
- **期待結果**:
  - いずれも無限ハングせず、標準エラー出力へ明確な原因を出力して非ゼロ終了する。
- **結果 / 証跡**: `未実施`

### ST-MCP-003: `get_game_state` の必須返却項目（通常対局）
- **対象要件 ID**: `CN-MCP-002`
- **種別**: 正常 / **優先度**: P0 / **検証方法**: 自動参照（`tests/integration/test_mcp_http_server.py`）
- **前提条件**: 通常対局で 2 手進行済み、対話メッセージ 2 件あり、強さ「竹」。
- **操作手順**:
  1. `get_game_state(chat_limit=20)` を呼び出す。
- **期待結果**:
  - `game_mode`（`normal`）、テキスト盤面、SFEN、双方持ち駒、手番、手数、直前手、対局ステータス（`human_turn` / `agent_turn` / `finished`）、終局結果、強さレベル（`take`）、直近対話メッセージ、`agent_persona`、`next_action` が返却される。
  - 通常対局時は `coaching_context` が付与されない。
- **結果 / 証跡**: `未実施`

### ST-MCP-004: `get_game_state` の構造化コーチング情報返却とマスク整合
- **対象要件 ID**: `CN-MCP-002`, `CN-COACH-003`, `CN-COACH-INV-004`
- **種別**: 正常 / **優先度**: P0 / **検証方法**: 自動参照（`tests/integration/test_mcp_coaching.py`）
- **前提条件**: コーチングモード対局中。段階ヒントが「方針」または「動かす駒」の状態。
- **操作手順**:
  1. `get_game_state` を呼び出す。
  2. ヒントを「具体的な指し手（矢印）」段階へ進めて再度 `get_game_state` を呼び出す。
- **期待結果**:
  - `game_mode: "coaching"`、`is_agent_turn: false`、`coaching_context` が返却される。
  - 「方針」「動かす駒」段階では具体マス・具体指し手・PV が `hint` から構造的にマスクされている。「矢印」段階でのみ全開示される。
- **結果 / 証跡**: `未実施`

### ST-MCP-005: `get_legal_moves` の過不足ゼロ・終局後 0 件返却
- **対象要件 ID**: `CN-MCP-003`, `CN-RULE-INV-003`
- **種別**: 正常 / **優先度**: P0 / **検証方法**: 自動参照（`tests/integration/test_mcp_http_server.py`）
- **前提条件**: 平手初期局面、中盤局面、および終局後局面。
- **操作手順**:
  1. 平手初期局面で `get_legal_moves` を呼び出す。
  2. 終局確定後に `get_legal_moves` を呼び出す。
- **期待結果**:
  - 平手初期局面では USI 昇順の合法手 30 手が過不足なく返却される。
  - 終局後局面では 0 件の空配列が返却される。
- **結果 / 証跡**: `未実施`

### ST-MCP-006: `make_move` 正常着手（コメント・表情併記）
- **対象要件 ID**: `CN-MCP-004`, `CN-PLAY-012`
- **種別**: 正常 / **優先度**: P0 / **検証方法**: 自動参照（`tests/integration/test_mcp_http_server.py`）
- **前提条件**: 通常対局でエージェントの手番。
- **操作手順**:
  1. 合法手 USI（例: `3c3d`）＋ `comment` ＋ `expression: "smug"` を付けて `make_move` を呼び出す。
  2. 別の合法手に不正な `expression: "unknown_mood"` を指定して呼び出す。
- **期待結果**:
  - 盤面へ反映され手番が人間へ移り、更新後の局面・対局状態が返却される。
  - コメント・確定済み表情が GUI チャットへ反映される。
  - 不正表情値でもエラーにならず安全な既定表情へフォールバックする。
- **結果 / 証跡**: `未実施`

### ST-MCP-007: `resign` 正常投了（通常対局）
- **対象要件 ID**: `CN-MCP-004`, `CN-RULE-008`
- **種別**: 正常 / **優先度**: P0 / **検証方法**: 自動参照（`tests/integration/test_mcp_http_server.py`）
- **前提条件**: 通常対局進行中。
- **操作手順**:
  1. `resign(comment="参りました")` を呼び出す。
- **期待結果**:
  - エージェントの負け・理由「投了」で即座に終局確定し、更新後の対局状態と終局サマリーが返却される。
- **結果 / 証跡**: `未実施`

### ST-MCP-008: コーチングモード中の `make_move` / `resign` 拒否
- **対象要件 ID**: `CN-MCP-004`, `CN-COACH-INV-003`
- **種別**: 異常 / **優先度**: P0 / **検証方法**: 自動参照（`tests/integration/test_mcp_coaching.py`）
- **前提条件**: コーチングモード進行中。
- **操作手順**:
  1. `make_move` で合法 USI を送信する。
  2. `resign` を送信する。
- **期待結果**:
  - それぞれ `coaching_mode_move_not_allowed` / `coaching_mode_resign_not_allowed` で拒否され、盤面・持ち駒・手番・手数・対局結果・対話履歴が一切変化しない。
- **結果 / 証跡**: `未実施`

### ST-MCP-009: 振り返りモード中の `make_move` / `resign` 拒否
- **対象要件 ID**: `CN-MCP-004`, `CN-COACH-INV-009`
- **種別**: 異常 / **優先度**: P0 / **検証方法**: 自動参照（`tests/integration/test_review_mcp.py`）
- **前提条件**: 振り返りモード滞在中（裏側対局が未終局・エージェント手番の場合と終局済みの場合の双方）。
- **操作手順**:
  1. `make_move` および `resign` を送信する。
- **期待結果**:
  - それぞれ `review_mode_move_not_allowed` / `review_mode_resign_not_allowed` で拒否され、保存済み棋譜および裏側対局状態が一切変化しない。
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

### ST-MCP-012: 非合法手送信時のガイド付き拒否と再試行
- **対象要件 ID**: `CN-MCP-007`, `CN-MCP-INV-001`
- **種別**: 異常 / **優先度**: P0 / **検証方法**: 自動参照（`tests/integration/test_mcp_http_server.py`）
- **前提条件**: 通常対局でエージェントの手番。
- **操作手順**:
  1. 非合法手（例: 二歩・不正 USI `9z9a`・動き違反）を `make_move` で送信する。
  2. 返却された合法手情報から正しい合法手を選び直して再度 `make_move` を送信する。
- **期待結果**:
  - 1 回目は局面を変更せず、具体的な拒否理由・エラーコード・現在局面の合法手一覧を返却する。
  - 2 回目の合法手が正常適用され手番が人間へ移る。
- **結果 / 証跡**: `未実施`

### ST-MCP-013: 非手番着手およびルール破壊操作の完全禁止
- **対象要件 ID**: `CN-MCP-INV-001`, `CN-MCP-INV-002`
- **種別**: 異常 / **優先度**: P0 / **検証方法**: 自動参照（`tests/integration/test_mcp_http_server.py`）
- **前提条件**: 通常対局で人間の手番。
- **操作手順**:
  1. エージェントが `make_move` で指し手（人間にとって合法な手を含む）を送信する。
  2. 盤面直接改ざん・手番スキップ・強制勝利宣言ツールが存在しないことを確認する。
- **期待結果**:
  - 手番違反として拒否され、局面・手番・手数が変化しない。
  - 公開ツール一覧にルール迂回ツールが一切存在しない。
- **結果 / 証跡**: `未実施`

### ST-MCP-014: 同時・連続着手リクエストの排他制御
- **対象要件 ID**: `CN-MCP-INV-003`
- **種別**: 境界 / **優先度**: P0 / **検証方法**: 自動参照（`tests/integration/test_mcp_http_server.py`, `tests/unit/test_application_service.py`）
- **前提条件**: 通常対局でエージェントの手番。
- **操作手順**:
  1. 複数スレッド／非同期タスクから異なる合法手で `make_move` を同時に送信する。
- **期待結果**:
  - 排他制御により厳密に 1 件のみが成功し、残りは手番違反または非合法手として拒否される。
  - 二重着手・手数飛び・40 枚保存則破綻が一切起きない。
- **結果 / 証跡**: `未実施`

### ST-MCP-015: チャット送受信ツール（`send_chat_message` / `get_chat_messages`）
- **対象要件 ID**: `CN-MCP-008`, `CN-DOM-INV-005`
- **種別**: 正常 / **優先度**: P0 / **検証方法**: 自動参照（`tests/integration/test_mcp_http_server.py`）
- **前提条件**: 対局中。
- **操作手順**:
  1. `send_chat_message` で有効本文を送信し、空文字・空白のみも試す。
  2. GUI 側から人間メッセージを送信したうえで `get_chat_messages(limit=20)` を呼び出す。
- **期待結果**:
  - 有効本文のみ配信され、空文字等は `invalid_message` で拒否される。
  - 送信者・本文・時刻・確定済み表情が正確に取得でき、盤面は不変である。
- **結果 / 証跡**: `未実施`

### ST-MCP-016: 人間手番中・コーチング中の人間チャット即時通知（`chat_received`）
- **対象要件 ID**: `CN-MCP-008`, `CN-MCP-INV-009`
- **種別**: 正常 / **優先度**: P0 / **検証方法**: 自動参照（`tests/integration/test_mcp_http_server.py`, `tests/integration/test_mcp_coaching.py`）
- **前提条件**: 通常対局の人間手番中、およびコーチングモード対局中。
- **操作手順**:
  1. エージェントが `wait_for_turn` で待機する。
  2. 人間が「よろしくお願いします」とチャット送信する。
  3. エージェントが `send_chat_message` で返答後、再度 `wait_for_turn` を呼び出す。
- **期待結果**:
  - (2) で盤面・手番を変更せず即座に `status: "chat_received"` と未読人間メッセージ一覧が返却される。
  - (3) で既読メッセージやエージェント自身の発言によって再起床・無限ループしない。
- **結果 / 証跡**: `未実施`

### ST-MCP-017: 返答中の連続メッセージ取りこぼし防止・誤起床防止
- **対象要件 ID**: `CN-MCP-INV-009`
- **種別**: 境界 / **優先度**: P0 / **検証方法**: 自動参照（`tests/integration/test_mcp_http_server.py`, `tests/integration/test_mcp_coaching.py`）
- **前提条件**: コーチングモード対局中。
- **操作手順**:
  1. 1 通目の人間チャット受信後、エージェントが `send_chat_message` を返す直前に人間が 2 通目・3 通目を連続送信する。
  2. エージェントが次の `wait_for_turn` を呼び出す。
  3. システムログ（「待った」等の区切りログ）発生時、および専用イベント通知済みの「相手の狙い質問」送信時の起床有無を確認する。
- **期待結果**:
  - 2 通目・3 通目が次回待機時に取りこぼしなく未読一覧へ含まれる。
  - システムログおよび専用イベント通知済み質問によって `chat_received` が二重発火しない。
- **結果 / 証跡**: `未実施`

### ST-MCP-018: 段階ヒント切替時の待機イベント非発火
- **対象要件 ID**: `CN-MCP-008`
- **種別**: 境界 / **優先度**: P1 / **検証方法**: 自動参照（`tests/integration/test_mcp_coaching.py`）
- **前提条件**: コーチングモード人間手番。エージェントが `wait_for_turn(timeout_sec=1)` 等で待機中。
- **操作手順**:
  1. ヒント段階を `未表示 → 方針 → 動かす駒 → 具体的な指し手 → 未表示` へ切り替える。
  2. `wait_for_turn` の応答と `get_game_state` の `coaching_context.hint` を確認する。
- **期待結果**:
  - ヒント段階切替のみでは `wait_for_turn` が起床しない（タイムアウト満了まで待機）。
  - 開示状態は `get_game_state` 側でのみ段階マスク付きで参照できる。
- **結果 / 証跡**: `未実施`

### ST-MCP-019: 終局・新規対局開始・終了・タイムアウト時の待機安全解除
- **対象要件 ID**: `CN-MCP-008`, `CN-MCP-INV-004`
- **種別**: 境界 / **優先度**: P0 / **検証方法**: 自動参照（`tests/integration/test_mcp_http_server.py`）
- **前提条件**: エージェントが `wait_for_turn` で待機中。
- **操作手順**:
  1. それぞれ (a) 終局（人間投了）、(b) 新規対局開始、(c) アプリ／サーバ停止、(d) 短いタイムアウト、(e) パラメータ範囲外（例: 負のタイムアウト）、(f) 明示キャンセルを発生させる。
- **期待結果**:
  - いずれもハングせず有限時間内に解除され、(a) `game_finished`、(b) `game_restarted`、(c) 停止ステータス、(d) `timeout`、(e) `invalid_parameter`、(f) キャンセル理由と `next_action` が返却される。
- **結果 / 証跡**: `未実施`

### ST-MCP-020: コーチング構造化イベント配信（全種別）
- **対象要件 ID**: `CN-MCP-008`, `CN-COACH-003`
- **種別**: 正常 / **優先度**: P1 / **検証方法**: 自動参照（`tests/integration/test_mcp_coaching.py`）
- **前提条件**: コーチングモード対局中。
- **操作手順**:
  1. BOT 着手・大悪手保留・好機検知・相手の狙い質問・1 手おまかせ・待った・BOT エラーをそれぞれ発生させ、`wait_for_turn` で受信する。
- **期待結果**:
  - `status: "coaching_event"` と対応する `coaching_event_type`（`bot_move_commentary` / `blunder_warning` / `chance_notice` / `intent_question` / `proxy_move_done` / `move_undone` / `bot_error`）および `coaching_payload` が返却される。
- **結果 / 証跡**: `未実施`

### ST-MCP-021: `analyze_position` の通常対局強さ適用と読み取り専用性
- **対象要件 ID**: `CN-MCP-009`, `CN-MCP-INV-005`
- **種別**: 正常 / **優先度**: P0 / **検証方法**: 自動参照（`tests/integration/test_mcp_analyze_position.py`）
- **前提条件**: 通常対局進行中。アプリ側の強さ設定を「梅」→「竹」→「松」と変更可能。
- **操作手順**:
  1. 呼び出し前の SFEN・手番・手数・対局履歴・対話履歴を記録する。
  2. 各強さ設定で `analyze_position(multi_pv=3)` を呼び出す。
  3. 上下限境界（正常境界: `multi_pv=1, 5`・`movetime_ms=50, 30000`、異常境界: `multi_pv=0, 6`・`movetime_ms=49, 30001`）および終局後にも呼び出す。
- **期待結果**:
  - 正常時はアプリ設定と同一の適用強さレベル・上位複数の合法候補手・評価値・PV が返却される。
  - 呼び出し前後で局面・履歴・対話が一切変化しない。
  - 範囲外・終局時は `available: false` と明確な `error_code`（`invalid_parameter` / `game_finished`）を返す。
- **結果 / 証跡**: `未実施`

### ST-MCP-022: `analyze_position` のコーチング時「松」固定適用
- **対象要件 ID**: `CN-MCP-009`, `CN-COACH-INV-010`
- **種別**: 正常 / **優先度**: P0 / **検証方法**: 自動参照（`tests/integration/test_mcp_analyze_position.py`, `tests/integration/test_mcp_coaching.py`）
- **前提条件**: コーチングモードで対戦相手 BOT 強さを「梅（初級）」に設定。
- **操作手順**:
  1. `analyze_position(multi_pv=3)` を呼び出す。
- **期待結果**:
  - BOT が「梅」であっても、解析応答に適用された強さレベルは最上位の `matsu`（松）である。
  - 読み取り専用で局面が変化しない。
- **結果 / 証跡**: `未実施`

### ST-MCP-023: `get_review_context` の振り返り中／非振り返り／解析未完了時の安全応答
- **対象要件 ID**: `CN-MCP-010`, `CN-MCP-INV-006`, `CN-PLAY-014`
- **種別**: 正常 / **優先度**: P0 / **検証方法**: 自動参照（`tests/integration/test_review_mcp.py`）
- **前提条件**: (a) 通常対局中（非振り返り）、(b) 振り返りモードで解析未完了、(c) 振り返りモードで解析完了済み。
- **操作手順**:
  1. (a)(b)(c) それぞれで `get_review_context` を呼び出す。
  2. 呼び出し前後の対局状態・保存済み棋譜・対話履歴を比較する。
- **期待結果**:
  - (a) は `review_mode: false`, `context: null` を例外なく返す。
  - (b) は `review_mode: true` で解析未完了状態でも安全に応答する。
  - (c) は現在表示中の局面・診断・実戦手と推奨手の比較・評価値差・短い読み筋および振り返り用 `agent_persona` を返す。
  - いずれも読み取り専用で状態破壊を起こさない。
- **結果 / 証跡**: `未実施`

### ST-MCP-024: 振り返りモード中の応答経路分離
- **対象要件 ID**: `CN-MCP-INV-007`
- **種別**: 異常 / **優先度**: P0 / **検証方法**: 自動参照（`tests/integration/test_review_mcp.py`）
- **前提条件**: 振り返りモード滞在中（裏側対局のチャット履歴件数を記録）。
- **操作手順**:
  1. 振り返り画面から質問を送信し、エージェントが `wait_for_turn` で `review_question` を受信する。
  2. エージェントが `send_chat_message` で回答を送信する。
  3. 振り返り画面の吹き出しおよび裏側対局のチャット履歴件数を確認する。
- **期待結果**:
  - 回答は `review_mode: true`・`request_id` 付きの振り返り専用応答経路で振り返り画面へ配信される。
  - 裏側対局（通常／コーチング）の対話履歴へ混入しない。
- **結果 / 証跡**: `未実施`

### ST-MCP-025: 振り返りモード中の待機優先とフォールスルー抑制
- **対象要件 ID**: `CN-MCP-INV-008`
- **種別**: 異常 / **優先度**: P0 / **検証方法**: 自動参照（`tests/integration/test_review_mcp.py`）
- **前提条件**: 裏側対局が (a) 終局済み、または (b) エージェント手番の状態で、振り返りモードへ遷移。
- **操作手順**:
  1. 振り返り質問がない状態で `wait_for_turn(timeout_sec=0.5)` を呼び出す。
  2. 振り返り質問を送信して `wait_for_turn` を呼び出す。
  3. 待機中に (c) 新規対局開始、(d) アプリ終了／明示キャンセルを発生させる。
- **期待結果**:
  - (1) では裏側の `game_finished` / `turn_arrived` / `coaching_event` / `chat_received` へフォールスルーせず `timeout` で戻る。
  - (2) では `status: "review_question"` を最優先で返す。
  - (3) ではハングせず安全に待機解除（新規対局時は振り返り状態も安全解除）される。
- **結果 / 証跡**: `未実施`

### ST-MCP-026: エンジン異常時の `analyze_position` フォールバック
- **対象要件 ID**: `CN-MCP-009`, `CN-ENG-006`
- **種別**: 異常 / **優先度**: P1 / **検証方法**: 自動参照（`tests/integration/test_mcp_analyze_position.py`, `tests/unit/test_engine_client_and_settings.py`）
- **前提条件**: エンジン実行ファイルパスを存在しないパスへ差し替えた状態。
- **操作手順**:
  1. `analyze_position` を呼び出す。
  2. 返却された `fallback_legal_moves` を使って通常対局の `make_move` を実行する。
- **期待結果**:
  - 例外でサーバ停止せず `available: false` と `fallback_legal_moves` を返す。
  - 通常の合法手取得・着手による対局進行を継続できる。
- **結果 / 証跡**: `未実施`
