# MCP 連携・自動応答対局 機能仕様書

- **対応する原典（Canon）**: [MCP 連携・自動応答対局 原典](../../原典/機能要件/02_MCP連携・自動応答対局.md) / [対局体験・対話 UI 原典](../../原典/機能要件/03_対局体験・対話UI.md) / [コーチングモード 原典](../../原典/機能要件/06_コーチングモード.md) / [プロジェクト憲法](../../原典/共通/00_プロジェクト憲法.md)

## 1. 機能概要

ローカル環境で稼働する MCP サーバを通じて、AI エージェントが現在の将棋局面・合法手一覧・対話履歴を正確に把握し、ルールを厳守しながら通常対局では人間の着手後に話しかけ不要で自動的に手番を引き継いで対局でき、コーチングモードでは対戦相手ではなく「人間の隣で一緒に内蔵将棋 BOT と戦う味方のコーチ（セコンド）専任」として構造化イベントを受信し実況・段階ヒント解説・大悪手保留助言・質問回答・終局総評を行える連携機能を提供する。
デスクトップアプリ内蔵の Streamable HTTP エンドポイントに加え、薄い `stdio` ブリッジ CLI を備えることで、Streamable HTTP 対応クライアント・`stdio` 専用クライアントの双方から同一の対局状態へ安全に接続できる。

---

## 2. 提供機能

### 2.1 ローカル閉域 MCP 接続（Streamable HTTP / stdio 両対応） `[CN-MCP-001]` `[CN-APP-002]` `[CN-APP-INV-002]`
- **通常時の動作**:
  - 内蔵 Streamable HTTP MCP サーバはデスクトップアプリ起動時に既定でローカルループバック（`http://127.0.0.1:8765/mcp`）へ自動起動し、アプリ終了時に安全停止する（Windows GUI のコンソール非接続起動時にも標準出力未接続に起因する例外を出さず確実に起動する）。停止時は待機中ツール呼び出しの解除に加え、バックグラウンドイベントループ上の残存タスク（SSE シャットダウン監視タスク等）を有限タイムアウト付きでキャンセル・回収してからループを閉じることで、未解放タスク警告を残さずリソースを解放する。
  - `stdio` ブリッジ CLI を介した MCP クライアントからのリクエストは内蔵 Streamable HTTP エンドポイントへ透過中継され、どちらの接続方式でも同一の対局状態・対話履歴へ接続・操作できる。
  - 内蔵 MCP サーバは「サーバ稼働状態」と「AI エージェント接続状態（接続中／未接続・クライアント名・アクティブセッション数・最終通信時刻）」をリアルタイムに分離追跡する。`POST /mcp` の `initialize` からクライアント名を取得（取得不能時は `"MCP クライアント"` へフォールバック）し、`Mcp-Session-Id` および処理中（in-flight）リクエスト（`wait_for_turn` 待機中やセッション ID を伴わないステートレス呼び出しを含む）に基づき接続中として記録する。`DELETE /mcp` による明示的終了または無通信タイムアウト経過時に未接続へ戻し、状態変化を購読先（GUI 等）へ通知する。
- **ネットワーク閉域制約・接続異常時**:
  - 利用者の明示的な外部公開設定なしに、ループバックアドレス（`127.0.0.1`・`localhost`・`::1`）以外のネットワークインターフェースへのバインドおよびブリッジ接続を拒否する（認証情報を含む URL や不正ポートも拒否）。
  - Windows 環境では排他ポートオプションにより同一ポートへの重複起動を防止する。
  - `stdio` ブリッジ起動時に接続先の内蔵サーバが未起動・到達不能である場合や稼働中に切断された場合は、ハングせず標準エラー出力へ明確な原因を出力して非ゼロ終了する。

### 2.2 現在局面・対局状態および合法手一覧の取得 `[CN-MCP-002]` `[CN-MCP-003]` `[CN-COACH-003]` `[CN-COACH-INV-004]` `[CN-COACH-INV-005]`
- **対局状態の取得**:
  - エージェントが対局状態を問い合わせると、現在の対局モード（`game_mode`: `normal` / `coaching`、`game_mode_ja`）・サポート頻度（`support_frequency`: `low` / `normal` / `high`、`support_frequency_ja`）・人間が読みやすいテキスト盤面・標準 SFEN・双方の持ち駒（コード別枚数および日本語表記）・現在の手番・人間／エージェントの先後割当・経過手数・直前の指し手（USI）・対局ステータス（通常対局：`human_turn` / `agent_turn` / `finished`、コーチングモード：`human_turn` / `bot_turn` / `pending_blunder` / `finished`、かつ `is_agent_turn` は常に `false`）・終局結果（勝者・終局理由）・終局時対局サマリー（`match_summary`: 先後・勝敗区分・終局理由・総手数・直近手・王手回数・対局モード、コーチングモード時は `coaching_stats`・`review_highlights` を含む。未終局時は `null`）・直近の対話メッセージ一覧・設定中の AI キャラクター情報（`agent_persona`：標準時は `null`、通常対局時は `id` / `name` / `roleplay_instruction`、コーチングモード時は `role: "coach"` および味方のコーチ文脈を合成した `roleplay_instruction`）・現在の AI 強さレベル（`strength_level`: `ume` / `take` / `matsu`、`strength_level_ja`、`strength_level_info`）、および現在局面・対局モードに応じた次アクション案内（`next_action`）を返却する。
  - コーチングモード時のみ `coaching_context` を付与し、`bot_strength_level`・`bot_thinking`・`analyzing_move`・`can_undo`・`hint_stage`・アプリ側マスク済み `hint`（`strategy` では具体マス・駒・指し手・PV を一切含めず、`piece` では移動先・打ち駒種・具体手・PV を一切含めず、`arrow` でのみ全開示）・`proactive_strategy_hint`（`strategy` 段階のみ、矢印・具体手は一切含めない）・`pending_blunder`（評価値低下・相手最善応手・読み筋・被詰み有無等の検証済み事実データのみ、固定原因ラベルなし）・`chance_notice`・`last_bot_move`・`bot_error_message`・`coaching_stats`・`review_highlights` を返却する（通常対局時は `coaching_context` を付与しない）。
- **合法手一覧の取得**:
  - エージェントが合法手を問い合わせると、現在局面におけるすべての合法手を決定論的順序の USI 形式配列と件数で過不足なく返却する（終局後は 0 件）。

### 2.3 エージェントの着手・投了および非合法手・コーチ専任のガイド付き拒否 `[CN-MCP-004]` `[CN-MCP-007]` `[CN-MCP-INV-001]` `[CN-MCP-INV-002]` `[CN-MCP-INV-003]` `[CN-COACH-INV-003]` `[CN-COACH-INV-009]`
- **着手とコメント・表情併記（通常対局のみ）**:
  - 通常対局のエージェントの手番で USI 形式の指し手（および任意の対話コメント `comment`・任意の表情指定 `expression`〔省略可、許可値: `"normal"` / `"smug"` / `"surprised"` / `"frustrated"`〕）を送信すると、合法手であれば盤面へ反映し手番を人間へ移したうえで更新後の対局状態を返却する。`expression` が未指定・空文字・不正値の場合もエラーとせずアプリケーション層の案 C フォールバック判定（盤面・勝敗ルール → `normal`）へ安全に委譲する。
- **投了（通常対局のみ）**:
  - 通常対局中にエージェントが投了（任意の `comment`・`expression` 添付可）を送信すると、エージェントの負けとして即座に終局を確定し、更新後の対局状態を返却する。
- **コーチングモード中・振り返りモード中の着手・投了安全拒否**:
  - コーチングモード中は AI エージェントが味方のコーチ専任であるため、`make_move` / `resign` が誤って呼ばれた場合も盤面・持ち駒・手番・手数・対局結果・対話履歴を一切変更せず、構造化エラー（`coaching_mode_move_not_allowed` / `coaching_mode_resign_not_allowed`）とコーチ向け `next_action` を返却して安全に拒否する。
  - 振り返りモード中も同様に、進行中対局（手番中・終局済みいずれの状態でも）および保存済み棋譜を保護するため、`make_move` / `resign` が呼ばれた場合は盤面・持ち駒・手番・手数・対局結果・対話履歴を一切変更せず、構造化エラー（`review_mode_move_not_allowed` / `review_mode_resign_not_allowed`）と振り返り案内向け `next_action` を返却して安全に拒否する（`get_game_state` では `is_review_mode: true` および `is_agent_turn: false` を返し、`agent_persona` は `role: "coach"` の味方コーチ文脈で合成する）。
- **非合法手・手番違反・終局後のガイド付き拒否**:
  - エージェントが非合法手・不正 USI・手番外の着手・終局後の着手を送信した場合、局面・手番・手数・対話履歴を一切変更せず、具体的な拒否理由・エラーコード・現在局面の合法手一覧・`next_action` を返却し、エージェントが合法手を選び直して再試行できるようにする。
- **ルール厳守と排他制御**:
  - 盤面や持ち駒の直接改ざん・手番スキップ・強制勝利宣言・進行中対局の無断リセットを行うツールは一切公開しない（公開ツールは `get_review_context` を含む全 9 ツール固定）。
  - 同時または連続して複数の着手リクエストが到達した場合でも排他制御により 1 件のみが検証・適用され、二重着手や状態不整合を起こさない。

### 2.4 話しかけ不要の自動手番引き継ぎ・コーチング構造化イベント配信・対話と安全解除 `[CN-MCP-005]` `[CN-MCP-006]` `[CN-MCP-008]` `[CN-MCP-010]` `[CN-MCP-INV-004]` `[CN-MCP-INV-006]` `[CN-MCP-INV-007]` `[CN-MCP-INV-008]` `[CN-MCP-INV-009]` `[CN-APP-003]` `[CN-APP-INV-001]` `[CN-PLAY-INV-006]` `[CN-COACH-003]` `[CN-COACH-009]` `[CN-COACH-011]` `[CN-COACH-INV-008]` `[CN-COACH-INV-009]`
- **人間の着手による自動引き継ぎ（通常対局）**:
  - 通常対局でエージェントが手番待機ツールを呼び出して待機している間に人間が合法手を着手すると、人間のチャット等での話しかけなしで即座に待機が完了し、最新局面・全合法手一覧・人間の直前対話メッセージが自動返却される。
- **エージェント先手時の自動初手開始（通常対局）**:
  - 通常対局でエージェント先手で対局が開始されている状態で手番待機を呼び出すと（または待機中にエージェント先手で新規対局が開始されると）、人間の話しかけなしで即座に手番到来（または新規開始通知）が返却され、エージェントが初手を着手できる。
- **コーチングモードの構造化イベント配信（`coaching_event`）**:
  - コーチングモードでは `turn_arrived` の代わりに、検証済み事実データを伴う `status: "coaching_event"`（`coaching_event_type`: `bot_move_commentary` / `blunder_warning` / `chance_notice` / `intent_question` / `proxy_move_done` / `move_undone` / `bot_error`）および `coaching_payload` を非ブロッキングに返却する（段階ヒントの切替は盤面とチップ表示で完結し、切替のたびに自動発話イベントを発火しない。開示済みヒント情報は `get_game_state` の `coaching_context.hint` でマスク付き提供される）。
  - エージェントは `make_move` / `resign` を呼ばず、イベント種別・開示段階マスク（`strategy` / `piece` 段階や先回り案内・チャンス通知でのネタバレ厳禁）・検証済み事実準拠（固定原因ラベル不使用）・キャラ没入（将棋エンジン／解析／評価値数値／松・竹・梅の読み等のメタ用語厳禁、必ずキャラクター自身の読みとして語る）を守って `send_chat_message` で 1〜2 文のテンポよい実況・警告解説・質問回答を送った直後に `wait_for_turn` へ復帰する。
- **振り返り質問の検証済み事実配信と応答分離（`review_question`）**:
  - 振り返りモード中（`enter_review_mode`〜`exit_review_mode`）に質問が送信されると、`wait_for_turn` は `status: "review_question"` および `review_mode: true`・ホワイトリスト準拠の検証済み事実ペイロード `review_question`（`request_id`・対象手数 `move_index`・`sfen`・質問文 `question_text`・任意 `question_kind` / `question_label_ja`・実戦手・推奨手・評価値差 `score_drop_cp`・詰み有無 `is_mated_after` / `mate_in_plies` / `missed_winning_mate`・短い読み筋 `actual_pv` / `recommended_pv`・他候補・`offline_response_ja`）を返却する（`MoveReviewItem.to_mcp_fact_payload()` 連携。断定できない固定原因ラベルは一切含めない）。
  - 振り返りモード中は、終局済みであっても進行中対局のエージェント手番であっても `review_question` を優先し、質問キュー空時は `game_finished` / `turn_arrived` / `coaching_event` / `chat_received` へフォールスルーしない（`exit_review_mode` で通常／コーチング待機判定へ即座に復帰する）。
  - 振り返りモード中（`enter_review_mode`〜`exit_review_mode`）に現在表示中の局面・診断・実戦手と推奨手の比較・評価値差・短い読み筋・振り返り用アドバイザー情報をエージェントが能動取得できるよう、読み取り専用の `get_review_context` を公開する（振り返りモード中は `review_mode: true`・検証済み事実データ `context`・振り返り用 `agent_persona` を返却し、非振り返り時は `review_mode: false`・`context: null` を返却する。盤面・持ち駒・手番・対局履歴・保存済み棋譜には一切干渉しない）。
  - 公開ツール 9 件固定契約（`get_review_context` 含む）を維持したまま、振り返りモード中に `send_chat_message` が呼ばれた場合は通常対局のチャット履歴へ誤混入させず、専用の振り返り応答（`ReviewResponse` / `GameEventKind.REVIEW_RESPONSE_RECEIVED`）として GUI 側へ分離配信する（応答には `review_mode: true` と `request_id` を付与）。`next_action` ではキャラ口調厳守・固定原因ラベル非捏造・メタ用語厳禁・`make_move` / `resign` 禁止・`send_chat_message` 送信後の `wait_for_turn` 復帰を明示する。
- **対話メッセージ送受信・人間手番中のチャット即時通知と非ブロッキング動作**:
  - エージェントは対局中いつでも対話メッセージを送信でき、人間の対話メッセージも取得できる（対話送受信は局面・持ち駒・手番・手数・結果を一切変更しない）。
  - 人間の手番中またはコーチングモード中に人間が対話メッセージを送信すると、待機が即座に `chat_received` ステータスおよび未読の人間メッセージ一覧とともに返却される。エージェントは `make_move` / `resign` を呼ばずに `send_chat_message` で返答したあと、再び手番待機ツールを呼び出して待機を継続できる（既読カーソル管理によりエージェント自身の返信や既読メッセージでの誤起床・無限ループを防止し、返答中に人間が連続送信した場合も取りこぼさない）。
  - 手番待機処理や MCP 通信の実行中でも、アプリ本体や他の対話・状態確認・投了操作はブロックされず応答し続ける。
- **待機状態の安全解除と自律待機継続ガイダンス**:
  - 手番待機中に対局の終局・新規対局開始・アプリ／サーバ終了・クライアントキャンセル・タイムアウトが発生した場合、待機はハングせず明確な終了ステータス・理由（`reason`）・次アクション案内（`next_action`）を添えて安全に解除される。
  - MCP サーバの `instructions`・公開ツール説明（`get_game_state` / `make_move` / `resign` / `send_chat_message` / `wait_for_turn` / `analyze_position`）・待機結果の `reason` および `next_action` により、初回接続時・着手やチャット送信後・`coaching_event` 受信後・新規対局開始（`game_restarted`）・タイムアウト（`timeout`）・チャット受信（`chat_received`）のいずれでも、終局または終了まで MCP クライアント側へ返答して待機ループを止めず `wait_for_turn` へ復帰する行動を明示的に案内する。
  - 終局時（`game_finished` および終局済み `game_restarted`）は、`match_summary`（コーチングモード時はタッグ勝敗区分およびトップレベル・`match_summary` 双方に含まれる `coaching_stats`・`review_highlights` 最大 3 局面）を参考に 1〜2 文程度の簡潔な振り返り・総評を既存 `send_chat_message` で必ず 1 通送信してから待機ループを終了するプロトコルを明記する（キャラ設定時は口調厳守、新規ツールは追加せず不変条件を維持）。
  - `agent_persona` が設定されている場合、通常対局では対戦相手として、コーチングモードでは「人間の隣で一緒に将棋 BOT と戦う味方のコーチ（セコンド）」として文脈合成したロールプレイ厳守指示および場面別・キャラ別の表情使い分けガイド（対局開始時全員 `normal`・通常進行の 6〜7 割は `normal`・人間の悪手に対しアリス=`smug`／セバスチャン=`frustrated`／かなで=`frustrated` 等）を MCP サーバの `instructions`・公開ツール説明・応答の `agent_persona`・各応答の `next_action` へ直接埋め込むことで、`instructions` を参照しない MCP クライアント環境でも確実に一貫した口調・立場・表情を保たせる（ただし、いかなる設定であっても将棋ルール厳守・コーチ専任規約・段階ヒントのネタバレ防止・`wait_for_turn` 待機継続プロトコルを最優先とする）。また、各対話メッセージ応答には確定済み表情フィールド `expression` を含める。

### 2.5 内蔵将棋エンジンによる読み取り専用局面解析とフォールバック `[CN-MCP-009]` `[CN-MCP-INV-004]` `[CN-MCP-INV-005]` `[CN-ENG-006]` `[CN-COACH-INV-004]` `[CN-COACH-INV-010]`
- **読み取り専用 MultiPV 局面解析（`analyze_position`）**:
  - エージェントが `analyze_position`（任意引数: `multi_pv`〔1〜5、既定 3〕、`movetime_ms`〔50〜30000 ms、省略時は強さレベル既定〕）を呼び出すと、通常対局時はアプリ側で選択中の強さレベル（梅・竹・松）、コーチングモード時は対戦相手 BOT の強さにかかわらず常に最高精度の松（`matsu`）固定を自動適用して内蔵 Rust 将棋エンジンで現在局面を読み取り専用解析し、上位複数の合法候補手（USI 形式・日本語将棋表記）・評価値（センチポーンまたは詰み手数）・読み筋（PV）・探索深さ・ノード数・経過ミリ秒および対局モードに応じた `guidance`（コーチング時はキャラ自身の読みとして自然に語るメタ表現厳禁ガイドを含む）を構造化返却する。
  - `analyze_position` は読み取り専用であり、盤面・持ち駒・手番・手数・対話履歴を一切変更しない（自動着手しない）。通常対局では候補手を参考に自ら選んで `make_move` で着手し、コーチングモードでは人間からの質問（「別の手だとどうなる？」等）に対する事実確認用として利用できる（`make_move` / `resign` は呼ばず、未開示の段階ヒントの答えを自発的にネタバレしない）。
- **パラメータ検証・終局時・エンジン異常時のフォールバック**:
  - パラメータ範囲外・終局済み・合法手なし時は局面を変更せず `available=false` と明確な `error_code` / `error_message` を返す。
  - 内蔵エンジンバイナリ未存在・タイムアウト・クラッシュ等の障害発生時も例外で対局を止めず `available=false` および `fallback_legal_moves` を返却し、通常対局では `get_legal_moves` や `fallback_legal_moves` から自力で合法手を選んで継続でき、コーチングモードでも対話を安全に継続できるようにする。
