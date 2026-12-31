# 対局体験・対話 UI 詳細設計書

- **対応する原典（Canon）**: [対局体験・対話 UI 原典](../../原典/機能要件/03_対局体験・対話UI.md) / [プロジェクト憲法](../../原典/共通/00_プロジェクト憲法.md) / [音声・演出 原典](../../原典/機能要件/05_音声・演出.md) / [コーチングモード 原典](../../原典/機能要件/06_コーチングモード.md)

## 1. 概要

本設計書は、PySide6 デスクトップ UI 層（`src/shogi_mcp/gui/`）およびアプリケーション起動エントリポイント（`src/shogi_mcp/main.py`）のコンポーネント依存構造、Qt メインスレッドと MCP バックグラウンドスレッド間の非ブロッキングイベント転送、`QPainter` ベースの盤面・駒・駒台描画および画面状態同期の現行実装（As-Is）を定義する。

---

## 2. コンポーネント依存フローチャート

```mermaid
flowchart TD
    Main["main.py<br/>起動・DI・終了管理"] --> AppSvc["GameApplicationService<br/>(application 層)"]
    Main --> McpRunner["EmbeddedMcpServer<br/>(mcp_server 層)"]
    Main --> Theme["theme.py<br/>THEME_TOKENS / token_color / QSS"]
    Main --> MainWin["ShogiMainWindow<br/>(gui 層)"]
    Main --> McpBridge["McpConnectionSignalBridge<br/>(QueuedConnection)"]

    McpBridge --> MainWin
    MainWin --> Bridge["GameSignalBridge<br/>(QueuedConnection)"]
    MainWin --> HomeView["HomeView<br/>(3ステップ・ウィザード：モード→相手/コーチ→手番・強さ・確認)"]
    MainWin --> HistoryView["HistoryView<br/>(対局履歴一覧・フィルタ・検索・確認付き削除)"]
    MainWin --> ReviewSetupDlg["ReviewSetupDialog<br/>(振り返り開始前アドバイザー・視点確定モーダル)"]
    MainWin --> ReviewView["ReviewView<br/>(棋譜振り返り・比較矢印・質問応答)"]
    ReviewSetupDlg --> PersonaAssets
    ReviewSetupDlg --> Theme
    ReviewSetupDlg --> Domain
    ReviewView --> ReviewWidgets["review_widgets.py<br/>(見直しチップツールバー・再生バー)"]
    ReviewView --> ReviewAdvice["review_advice_panel.py<br/>(診断・解析メモ・吹き出し・質問UI)"]
    ReviewView --> SummaryDlg["ReviewSummaryDialog<br/>(最大3局面まとめカルテ)"]
    HistoryView --> Theme
    ReviewView --> Board
    ReviewView --> Captured
    ReviewView --> Theme
    ReviewWidgets --> Theme
    ReviewAdvice --> Theme
    SummaryDlg --> Theme
    MainWin --> CoachCtrl["CoachingUiController<br/>(コーチング状態同期・非ブロッキング操作調停)"]
    MainWin --> CoachWidgets["coaching_widgets.py<br/>(BOTバー・バナー・プレビュー復帰バー・アクションバー・頻度UI)"]
    CoachCtrl --> CoachWidgets
    CoachCtrl --> Board
    CoachCtrl --> Chat
    CoachCtrl --> AppSvc
    HomeView --> CoachWidgets
    MainWin --> StrengthSel["StrengthSelectorWidget<br/>(梅・竹・松 選択UI)"]
    MainWin --> McpBadge["McpStatusBadge<br/>(3段階接続ステータスバッジ)"]
    MainWin --> McpDialog["McpConnectionDialog<br/>(2段カード付き接続設定モーダル)"]
    MainWin --> Board["ShogiBoardWidget<br/>(QPainter レスポンシブ盤面)"]
    MainWin --> Captured["CapturedPiecesWidget<br/>(木目調駒台・HandPieceButton)"]
    MainWin --> Chat["ChatPanel<br/>(吹き出しチャット・丸形アイコン・未接続案内バー)"]
    MainWin --> CutIn["CheckCutInOverlay<br/>(王手カットイン・和紙巻物型)"]
    MainWin --> Overlay["GameOverOverlay<br/>(終局リザルト・コーチング3局面振り返りオーバーレイ)"]
    MainWin --> AudioMgr["AudioManager<br/>(BGM/SE/Voice 3ch 音声再生基盤)"]
    MainWin --> VoiceCtrl["VoiceController<br/>(QThreadPool 非同期 TTS 調停)"]
    MainWin --> AudioDlg["AudioSettingsDialog<br/>(音声・演出設定モーダル)"]
    AudioDlg --> Theme
    AudioMgr --> AudioAssets["assets/audio<br/>(BGM 7曲 .ogg / SE 9音 .wav)"]
    VoiceCtrl --> AudioMgr
    VoiceCtrl --> TtsBackend["audio/tts_backend.py<br/>(KokoroOnnxTtsBackend / TtsBackend)"]
    TtsBackend --> ShogiReading["audio/shogi_reading.py<br/>(将棋用語読み補正)"]
    PersonaSel --> TtsBackend
    MainWin --> NewGameDlg["NewGameDialog"]
    MainWin --> ProfileDlg["PersonaProfileDialog<br/>(閲覧専用プロフィールモーダル)"]
    HomeView --> McpBadge
    HomeView --> PersonaSel["PersonaSelectorWidget<br/>(5択キャラ選択・カスタム編集)"]
    HomeView --> StrengthSel
    KifDlg["KifIoDialog / KifDropZone<br/>(.kif 読込・書出共通モーダル)"] --> Domain
    KifDlg --> Theme
    NewGameDlg --> PersonaSel
    NewGameDlg --> StrengthSel
    PersonaSel --> CustomDlg["CustomPersonaDialog<br/>(カスタムキャラ編集モーダル)"]
    PersonaSel --> CropDlg["AvatarCropDialog<br/>(PySide6丸形トリミング)"]
    PersonaSel --> PersonaAssets["PersonaAssetLoader<br/>(立ち絵・丸形アイコンキャッシュ)"]
    CustomDlg --> CropDlg
    CustomDlg --> PersonaAssets
    CustomDlg --> TtsBackend
    ProfileDlg --> PersonaAssets
    Chat --> PersonaAssets
    CutIn --> PersonaAssets
    CutIn --> Theme
    CropDlg --> PersonaAssets
    PersonaAssets --> Theme
    CropDlg --> Theme
    Board --> PromoDlg["PromotionDialog"]
    Board --> PieceRender["piece_renderer.py<br/>五角形黄楊風駒描画"]
    Captured --> PieceRender
    Board --> Theme
    Captured --> Theme
    PieceRender --> Theme
    Overlay --> PersonaAssets
    Overlay --> Theme
    Chat --> Theme

    Bridge --> AppSvc
    MainWin --> AppSvc
    HomeView --> Domain["domain 層<br/>(Move/Square/Turn)"]
    Board --> Domain
    Captured --> Domain
    PieceRender --> Domain
    Chat --> Domain
    Overlay --> Domain
    Overlay --> AppSvc
```

- **レイヤー境界保証**: `gui` 配下の全モジュールは `mcp_server` を一切インポートせず、内蔵 MCP サーバの稼働・AI エージェント接続状態（`running`, `agent_connected`, `connected_client_name`, `active_session_count`, `last_activity_at` 等）は `main.py` が構築する不変値オブジェクト `McpConnectionInfo` と、購読コールバックを注入する `McpConnectionSignalBridge` を経由して `ShogiMainWindow.update_mcp_connection_info()`（後方互換エイリアス `update_mcp_info()`）へ反映し、`HomeView`・対局ヘッダー `McpStatusBadge`・`ChatPanel` の未接続案内バー・`McpConnectionDialog` を一括同期更新する。
- **カラー定義の一元化**: `QPainter` を用いる `board_widget.py`・`piece_renderer.py`・`captured_widget.py`・`check_cutin_overlay.py`・`game_over_overlay.py`・`persona_assets.py`・`avatar_crop_dialog.py` を含め、`theme.py` 以外の GUI モジュールに Hex カラーコードを直書きせず、すべて QSS 動的プロパティまたは `token_color()` 経由で `THEME_TOKENS` を参照する。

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
    User->>Win: 盤面クリック (square_at) -> 合法先クリック（必要時 PromotionDialog）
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

## 4. スレッド安全性・イベント配信・カスタム描画および UI 状態同期設計

- **ハイブリッド終局感想／コーチング 3 局面振り返り・プレビュー往復・再戦フロー（`ShogiMainWindow` × `GameOverOverlay` × `PreviewReturnBar` × `VoiceController`）**:
  - `ShogiMainWindow._present_game_over_overlay()` で `self._overlay_shown_game_id` ガードを維持しつつ `self._is_ai_connected()` に応じて分岐する（接続済み: `set_review_waiting()` + `POST_GAME_COMMENT_TIMEOUT_MS=20_000` フォールバックタイマー起動／未接続・停止時: `get_post_game_fallback_comment(..., game_mode=snapshot.game_mode)`〔コーチング時は `get_coaching_post_game_fallback_comment()` でタッグ向けキャラ別定型総評〕を即座に `set_review_text()` + 対局画面表示中のみ `POST_GAME_VOICE_DELAY_MS=700` 遅延読み上げ）。コーチングモード時は `snapshot.coaching_state` の `coaching_stats`・`review_highlights` および `snapshot.strength_level` を `GameOverOverlay.show_result()` へ渡し、タッグ勝敗見出し・成長サマリ 3 点・最大 3 件の振り返りカード（0 件時は空カードを作らず控えめ案内文表示）・4 操作ボタンを表示する。
  - 3 局面カードクリック時は `highlight_preview_requested(move_index)` を受け、`ShogiMainWindow._on_highlight_preview_requested()` が終局スナップショットの `move_history` に対して `domain.reconstruct_position_at(move_history, move_index)` を読み取り専用実行し、`GameOverOverlay.hide_for_preview()`・`set_board_preview_position(preview_pos)`（盤面＋上下持ち駒同期・入力完全遮断・終局局面無改変: `CN-COACH-INV-007`）・`PreviewReturnBar.show_preview()` を行う。「振り返りへ戻る」押下時は `set_board_preview_position(None)` ののち `GameOverOverlay.reopen_from_preview()` でローディングや到着済み総評を保持したまま終局オーバーレイへ復帰する。
  - コーチング終局ボタン群は `rematch_low_support_requested`（同 BOT 強さ・`SupportFrequency.LOW` で `start_coaching_rematch()`）・`rematch_next_level_requested`（`next_bot_strength_level()` による梅→竹→松→松の次段階で `start_coaching_rematch()`）・`dismiss_requested`（プレビュー解除し対局画面確認）・`home_requested`（プレビュー・音声・タイマーを全解放して `show_home_view()`）へ配線される。`set_board_preview_position(None)` で必ず `PreviewReturnBar.clear_preview()` も同時に実行するため、新規対局開始・再戦・ホーム復帰・オーバーレイ閉じのいずれの経路でもプレビュー残留を防止する。
  - 終局後の AI 発言は `_handle_post_game_agent_message()` で同一メッセージ重複処理を防止し、待機中ならタイマー停止→本文差し替え→1 回読み上げ（`_on_agent_chat_received()` との二重読み上げ抑止）、タイムアウト後ならチャット履歴追記を優先し定型音声再生中・遅延待機中は割り込まない。
  - `VoiceController.has_pending_chunks` および `synthesis_started` / `synthesis_finished` / `synthesis_failed` / `AudioManager.voice_started` / `voice_finished` の組み合わせにより、文分割先行合成のチャンク間ギャップで「読み上げ」ボタン表示がチラつかないよう同期する。
  - `game_changed`・`show_home_view()`・`closeEvent()` ではプレビュー解除・フォールバックタイマー・遅延読み上げタイマー・`_voice_controller.cancel()`・`game_over_overlay.shutdown()` を確実に実行する。

### 4.1 `GameSignalBridge` および `McpConnectionSignalBridge` のライフサイクル・順序保証
- **対局イベント転送（`GameSignalBridge`）**:
  - `GameApplicationService.subscribe()` のリスナーは `_BridgeLifetime` の排他ロック配下で `_raw_event.emit(event)` を行い、`Qt.ConnectionType.QueuedConnection` により Qt メインスレッドの `_on_main_thread()` へ安全に転送する。
  - 単調増加する `snapshot.revision` を検証し、古い `revision` は破棄する。同一 `revision` 内で複数イベント（例: `MOVE_APPLIED` と `CHAT_ADDED` や `GAME_FINISHED`、`MOVE_UNDONE` と `COACHING_UPDATED`）が連続配信される場合は、`snapshot_updated` のみ初回 1 回に抑止しつつ `chat_added`・`game_finished`・`persona_changed`・`strength_level_changed`・`coaching_updated`・`blunder_detected`・`hint_updated`・`support_frequency_changed`・`move_undone` を取りこぼさず `QueuedConnection` でメインスレッドへ配信する。
- **MCP 接続状態転送（`McpConnectionSignalBridge`）**:
  - `main.py` から購読登録関数（`ConnectionInfoSubscriber`）を受け取り、MCP バックグラウンドスレッドからの `McpConnectionInfo` 更新を `_BridgeLifetime` 配下で `Qt.ConnectionType.QueuedConnection` 経由の `connection_info_updated` シグナルへ安全に転送する（`ShogiMainWindow.update_mcp_connection_info` へ接続）。
- **破棄安全**: 両ブリッジとも `dispose()` の明示呼び出し（冪等）に加え、`QObject.destroyed` シグナルへ `self` を強参照しない `_BridgeLifetime.dispose()` を接続し、親破棄時の購読リークと `RuntimeError` 競合を防止する。

### 4.2 画面遷移・MCP モーダル管理・対話非干渉と操作保護
- **画面遷移（`QStackedWidget`）・3 ステップ・ウィザード（`HomeView`）および進行中対局保護**:
  - `ShogiMainWindow` および `QApplication` は起動時に `gui/branding.py`（`resolve_branding_assets_dir()` で開発起動・PyInstaller `_MEIPASS` 双方を解決）経由で `load_app_icon()` を `setWindowIcon()` に適用し、ホーム画面・対局画面ヘッダー左上のアイコンおよび `HomeView` Step 1 のタイトル見出しへ `load_app_icon_pixmap()` / `load_brand_logo_pixmap()` を高 DPI 描画する（欠損時はテキストフォールバック）。
  - 各画面のボタン・見出し・タブ・システムログは `gui/icons.py`（`resolve_icons_assets_dir()`・`load_svg_icon()`・`load_svg_icon_pixmap()`・`apply_button_icon()`・`load_emblem_pixmap()`、ディレクトリ別キャッシュ）経由で単色 SVG アイコン（全 23 種）を `THEME_TOKENS` 色で動的描画し、`persona_assets.py` および `game_over_overlay.py` の「標準 AI」「カスタム」丸アバター・プレースホルダーは麻の葉和紙背景＋`emblem_default_ai.svg` / `emblem_custom.svg` で統一描画する。また UI 表示文字列は半角コロン `: `・全角括弧 `（）`・3 点リーダー `…`・`N手` 詰め・全角中点 `・`（`0手目・あなた: 先手`）に統一し、`McpStatusBadge` の状態ドットは `QIcon` 丸描画へ置き換えている。
  - `ShogiMainWindow` は中央に `QStackedWidget` を持ち、起動時は `HomeView`（ページ 0、Step 1）を表示する。`HomeView` は内部にプログレスステッパー（`panelRole="wizardStepper"`, `btnRole="wizardStep"`, `stepState="active"|"done"|"pending"`）と 3 ページの `QStackedWidget`（Step 1: モード選択・接続バナー・復帰ストリップ・即開始チップ / Step 2: `PersonaSelectorWidget(gallery=True)` / Step 3: 手番・強さ・コーチング時のみ頻度・最終サマリー帯・未接続安心案内）を備え、`current_step` / `go_to_step(step, reset_progress=...)` / `set_last_start_config(config, persona=...)` を公開する。到達済みステップ（`<= _max_visited_step`）はステッパーから戻り・再前進可能とし、未到達ステップは disabled とする。
  - 起動時は `service.get_coaching_settings()` の `last_human_turn` と `initial_snapshot.game_mode` を `HomeView`（`default_turn`, `default_game_mode`, `initial_last_start_config`）へ渡して起動直後のモード選択と即開始チップの参照元を一致させ、対局開始確定時（ホーム画面／即開始チップ／新規対局ダイアログ／コーチング再戦）は `service.start_new_game()` 経由で `coaching_settings.json` へ永続化しつつ `_sync_home_last_start_config()` で Step 1 即開始チップ表示を更新する（キャラクター表示は常に `home_view.persona_selector` を単一情報源とし、Step 2 で変更後に Step 1 へ戻った際も表示と実開始キャラを一致させる）。対局画面の「ホーム」（`arrow_left.svg` アイコン付き）および終局オーバーレイの「ホームへ戻る」では `show_home_view()` が `home_view.go_to_step(0, reset_progress=True)` を呼んで Step 1 を表示する。
  - `home_view.py` の純粋ヘルパー（`format_home_persona_short_name()` / `format_home_start_summary()` / `format_quick_start_chip_text()`）は `HomeStartConfig` の 4 フィールド互換を保ったまま通常対局・コーチングモード双方のサマリー文言を生成する（`instruction_prompt`・`プリセット`・推奨文言は非出力）。
  - ホーム画面の開始ボタンおよび Step 1 即開始チップからの開始要求はいずれも `ShogiMainWindow._on_home_start_game()` で `service.is_game_in_progress()` を確認し、1 手以上進行中かつ未終局の場合は破棄確認ダイアログを経由する（キャンセル時は進行中対局および前回設定を非破壊: `CN-APP-INV-003`）。
- **MCP 接続モーダル（`McpConnectionDialog`）のライフサイクルとリアルタイム同期**:
  - `ShogiMainWindow.open_mcp_connection_dialog()` は親ウィンドウ配下の単一 `McpConnectionDialog` インスタンスを遅延生成・再利用し、ネストイベントループをブロックしない `open()`（ウィンドウモーダル）で表示する。これにより、モーダル表示中も `update_mcp_connection_info()` から 2 つのステータスカード（MCP サーバ／AI エージェント）を即座にリアルタイム更新でき、親ウィンドウ破棄時の二重解放・メモリリークも防止する。
- **対局画面 2 カラムレイアウト・駒台幅整列・終局オーバーレイ管理**:
  - `game_view` は全幅スリムヘッダー配下に `board_column`（stretch `58`）と `ChatPanel`（stretch `42`）の 2 カラムを配置し、左カラム中央の `ShogiBoardWidget` へ stretch `1` を与えて最大化時も盤面を中央拡大する。スリムヘッダーの直前手表示（`move_info_label`）は `ShogiMainWindow._apply_snapshot()` にて `format_move_ja(snapshot.last_move, snapshot.position)` で日本語将棋表記へ整形する（0 手目は非表示）。`board_widget` のリサイズイベントを `eventFilter` で捕捉し、上下駒台レイアウトの左右マージンを盤面描画幅に合わせて更新する（`setFixedWidth` を使わずウィンドウ縮小を妨げない）。
  - `GameOverOverlay` は `game_view` の子ウィジェットとして生成し、`WA_DeleteOnClose` を使わず親ライフサイクルへ統合する。`show_result()` 内で `resolve_overlay_result_outcome(..., game_mode=game_mode)` により勝敗区分（`agent_win` / `human_win` / `draw`。コーチングモード時は味方タッグとしてタッグ勝利=`agent_win`・タッグ敗北=`human_win`）を判定し、`PersonaAssetLoader.load_result_portrait_pixmap()` で専用スチル（未配置・破損時は通常立ち絵→`_draw_overlay_fallback_portrait` の和風駒モチーフ）を描画する。`eventFilter` で `game_view` のリサイズに全面追従させ、可視状態での表示時および `show_game_view()` 復帰時に `setFocus(PopupFocusReason)` でキーボードフォーカスを取得して `Escape` クローズと背面入力遮断を担保する。`ShogiMainWindow._overlay_shown_game_id` によって同一 `game_id` での重複表示および「閉じる」後のチャット受信による意図しない再表示を抑止する（新規対局開始時に自動非表示・リセット）。
- **吹き出しチャット・丸形アイコン表情固定・最新表情連動・表示設定ポップアップ・複数行一体型コンポーザーおよび未接続案内バー（`ChatPanel` / `ChatBubbleCard` / `ChatAvatarSize` / `ChatFontSize` / `ChatInputEdit` / `_ChatDisplayPopover`）**:
  - 各 `ChatMessage` を左右寄せ行コンテナ内の `ChatBubbleCard` として描画し、AI 発言行の左横には現在の `ChatAvatarSize`（`SMALL`: 画像 36px・ボタン 40px / `MEDIUM`〔既定〕: 画像 52px・ボタン 56px / `LARGE`: 画像 72px・ボタン 76px）に応じたクリック可能丸形アイコンボタン（`btnRole="personaAvatar"`, `avatarSize="small" / "medium" / "large"`, `expression="<PersonaExpression>"`）を `(button, PersonaExpression)` ペア（`_agent_avatar_entries`）として上揃え配置する。これにより後続メッセージで最新表情が変化しても過去吹き出しの表情は固定保持され、`set_avatar_size()` や `set_persona()` による再描画時も各吹き出し固有の表情を維持する。チャット上部ヘッダー左上の丸形アイコン（26px 固定、`face_zoom=True, expression_ring=True, show_expression_badge=True`）は最新の AI 発言表情へ連動し、AI 吹き出しアイコン（36 / 52 / 72px、`face_zoom=True, expression_ring=False, show_expression_badge=True`）は各発言固有の表情と QSS `personaAvatar[expression="..."]` 枠色（`_repolish()` 適用）を保持する。通常対局時は `latest_expression_changed` シグナル経由で `ShogiMainWindow._on_agent_expression_changed()` が `_sync_agent_captured_avatar()` から相手駒台ミニ丸形アイコン（`CapturedPiecesWidget`、20px 固定、`face_zoom=True, expression_ring=False, show_expression_badge=False`、QSS `komadaiAvatar[expression="..."]` 枠色のみ＋`refresh_widget_style()`・非表示時の `accessibleName` クリア）を同期更新する（コーチングモード時は相手が BOT のため非表示。未発言時・履歴クリア時・新規対局切替時は `reset_latest_expression()` により `normal` へ戻す。`PersonaProfileDialog` は通常立ち絵固定）。
  - スクロール領域ビューポートのリサイズおよびアイコンサイズ変更に合わせてバブル最大幅（`min(max(120, viewport_w - (avatar_size.button_px + 36)), max(120, int(viewport_w * 0.84)))`）を動的追従更新し、`LARGE`（72px）や狭小幅でも横はみ出しを防ぐ。`ChatMessage.move_ja`（未設定時は `ChatMessage.move_usi` へフォールバック）が付与された指し手コメントには日本語将棋表記の指し手タグ（`badgeRole="moveTag"`）を表示し、追加時は `_pending_scroll_to_bottom` フラグ配下で `rangeChanged` および `QTimer.singleShot(0, self, self._scroll_to_bottom)` により破棄安全に最下部へ自動スクロールする（ユーザー手動スクロール時は追従解除、履歴クリア時は `hide()` 後に `deleteLater()` で残像防止）。
  - ヘッダー右上に「表示」ポップアップボタン（`btnRole="displaySettings"`, `open="true" / "false"`, パネル幅 `>= 350px` 時は `表示 アイコン:中/文字:中 ▾`・`350px` 未満の超狭幅時は `表示 ▾` へ自動縮退）を配置し、押下で `_ChatDisplayPopover`（`Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint`, `panelRole="chatDisplayPopover"`, アンカー再押下トグル抑止および画面領域クランプ付き）を開閉する。ポップアップ内に `ChatAvatarSize`（`panelRole="avatarSizeSegment"`, `btnRole="avatarSizeOption"`, `QSettings` キー `chat/avatar_size`）および `ChatFontSize`（`SMALL`=13px / `MEDIUM`=15px〔既定〕 / `LARGE`=17px / `XLARGE`=20px、メタ情報 `max(11, round(body_px * 0.78))`、`panelRole="fontSizeSegment"`, `btnRole="fontSizeOption"`, `QSettings` キー `chat/font_size`）を格納し、`set_avatar_size()` / `set_font_size()` で既存・新規ウィジェット即時更新・永続化・シグナル発火（`avatar_size_changed` / `font_size_changed`）を行う（未保存・不正値時はいずれも `MEDIUM` へフォールバック）。
  - 下部入力領域は `QFrame[panelRole="chatComposer"]` 内に `ChatInputEdit`（`QPlainTextEdit` 派生、`inputMethodEvent` で IME 変換未確定中を追跡し `Enter` 送信・`Shift+Enter` 改行・フォーカス通知を実装）・水平区切り線（`panelRole="chatComposerDivider"`）・ヒントラベル（`labelRole="composerHint"`）・`QPainter` 高 DPI 紙飛行機アイコン付き「送信」ピルボタン（`btnRole="chatSend"`, `token_color("text-on-accent")` / `token_color("text-disabled")` 使用）を一体配置し、フォーカス連動で `composer_frame` の `focused` プロパティを切り替えて枠線を強調する。
- **チャット更新時の選択維持（`CN-PLAY-INV-003`）**: `ShogiBoardWidget.update_snapshot()` は `game_id`・`position`・`human_turn`・`is_finished`・`current_participant` が不変（チャット追加のみ）の場合、盤上・持ち駒の選択状態と合法手ハイライトを保持する。局面・対局が変化した場合のみ選択をクリアし `selection_cleared` を発火して持ち駒パネルと同期する。
- **キャラクター選択・カスタム画像ローダー・丸形トリミング・カスタム編集モーダルおよび閲覧専用プロフィールモーダル（`PersonaAssetLoader` / `AvatarCropDialog` / `CustomPersonaDialog` / `PersonaSelectorWidget` / `PersonaProfileDialog`）**:
  - `PersonaAssetLoader`（`persona_assets.py`）は Qt グローバル `QPixmapCache` 干渉を避ける `QImage` 経由読込（`_load_pixmap_from_file()`）を用いて、立ち絵・終局結果ポートレートおよび表情別アンチエイリアス丸形アイコン `QPixmap` を生成・キャッシュする。`load_avatar_pixmap(..., expression=None, face_zoom=True)` は `resolve_persona_expression_asset_path()` → `avatar_image_path` → `standing_image_path` → 和モダンフォールバック描画の順で安全に解決し、`face_zoom=True` かつ同梱プリセット 3 キャラクター（`PERSONA_ID_ALICE`: `(0.40, 0.49, 0.52)` / `PERSONA_ID_KANADE`: `(0.44, 0.49, 0.52)` / `PERSONA_ID_SEBASTIAN`: `(0.52, 0.44, 0.52)`）のアバター／表情画像読込時には `_PRESET_AVATAR_FACE_CROPS` と `compute_face_crop_source_rect()`（既存 `compute_crop_source_rect()` による画像境界クランプ設計を再利用）を用いて顔寄りズームクロップを適用する（立ち絵フォールバック時・カスタム／標準キャラ時は二重ズームを抑止）。キャッシュキーに `expression`・ファイル署名・適用クロップ区分・`expression_ring`・`show_expression_badge` を含めて表情間・クロップ間・装飾有無の誤共有を防止する。`theme.py` に表情別セマンティックトークン（`expression-*-ring`, `expression-*-badge-bg`, `expression-badge-fg`）・ヘルパー（`expression_ring_token()`, `expression_badge_bg_token()`）および `personaAvatar` / `komadaiAvatar` の `[expression=...]` QSS 属性セレクタ（`:hover` / `:pressed` / `:disabled` は後勝ち配置）を定義し、`persona_assets.py` の `_compute_badge_rect()` / `_draw_expression_badge()` によりフォント非依存の `QPainter` ベクター描画で極簡和風バッジ（`smug`: 4 方向キラ星 / `surprised`: `!` / `frustrated`: 怒りマーク / `normal`: 非表示）をアイコン右下へ合成する。`load_result_portrait_pixmap(persona, outcome, size)` は `resolve_persona_result_asset_path()` で勝敗別専用スチル（`{id}_result_{agent_win|human_win|draw}.png`）を優先読込し、未配置・破損時は `load_standing_pixmap()` へ安全にフォールバックする。
  - `AvatarCropDialog` / `AvatarCropCanvas`（`avatar_crop_dialog.py`）は外部画像ライブラリ非依存の純粋 PySide6 実装（`QImage` / `QPainter` / `QPainterPath` + `OddEvenFill`）とし、`compute_crop_source_rect()` によるクランプ計算で円内への画像外空白混入を構造的に防止する。確定時は 256×256 透過 PNG 向け `QImage` を返し、キャンセル時は既存設定を変更しない。
  - `PersonaSelectorWidget`（`persona_selector_widget.py`）は `HomeView`（ウィザード Step 2 用の `gallery=True` ギャラリーカード表示 `btnRole="personaGalleryCard"`、通常キャラ試し聴き・`CustomPersonaDialog` 起動）および `NewGameDialog`（`compact=True`・遅延ステージングモード `defer_store_writes=True` でキャンセル時ディスク非破壊）で共有され、5 択カード（短縮ラベル: アリス／セバスチャン／かなで／カスタム／標準）切替と詳細パネル（フルネーム: アリス・白鷺／セバスチャン・桐生／如月 かなで・肩書き・大正ロマン和洋折衷の立ち絵・紹介文）を提供する（内部プロンプトと「プリセット」文言は UI 非露出）。変更時は `ShogiMainWindow._on_persona_settings_changed()` が `PersonaSettingsStore.save()` および `GameApplicationService.set_persona()` へ即時反映し、`ShogiMainWindow._sync_persona_widgets()` と `GameSignalBridge.persona_changed` 経由でホーム画面・`ChatPanel`・相手駒台（タイトルおよびミニ丸形アイコン）・開いているプロフィールモーダルを同期する。
  - `CustomPersonaDialog`（`custom_persona_dialog.py`）は `gallery=True` 時の「カスタムキャラクターを編集…」ボタンから開くカスタム編集モーダルであり、立ち絵画像選択（PNG/JPG/WebP/BMP）直後の `AvatarCropDialog` 自動起動、名前・紹介文・日本語 5 ボイス選択・話速スライダー（`0.60x`〜`1.60x`）・「試し聴き」（`voice_preview_requested` シグナル）を分離提供する。画像変更は保存押下までメモリ上へステージングされ、キャンセル時は元の `PersonaSettings` およびディスク上の既存画像を一切破壊しない（`defer_store_writes=True` 時は呼び出し側確定時まで永続化を遅延し、再オープン時も `initial_staged_standing_source` / `initial_staged_avatar_image` 経由でステージング状態を引き継ぎ、`commit_staged_images()` で確定保存する。即時保存モードで画像書込・`store.save()` が途中失敗した場合は、退避した既存カスタム画像を復元しステージング状態を保持したままエラー表示する）。また、既定の `default_image_file_picker` / `default_crop_dialog_runner` を `custom_persona_dialog.py` で一元定義して `PersonaSelectorWidget` と共有する。
  - `PersonaProfileDialog`（`persona_profile_dialog.py`）は `ShogiMainWindow.open_persona_profile_dialog()` から親ウィンドウ配下の単一インスタンスを非ブロッキング（`open()` ウィンドウモーダル）で表示する閲覧専用モーダルであり、立ち絵・キャラクター名・肩書き・スクロール対応紹介文・「閉じる」ボタンのみを表示して対局進行・MCP 自動応答を一切妨害しない（`CN-PLAY-INV-002`, `CN-PLAY-INV-003`）。
- **AI 強さレベル選択ウィジェット・対局中非破壊切替（`StrengthSelectorWidget`）**:
  - `StrengthSelectorWidget`（`strength_selector_widget.py`）は `compact=False`（ホーム画面用 3 枚カード `btnRole="strengthCard"`）と `compact=True`（対局ヘッダーおよび新規対局ダイアログ用 3 段セグメント `panelRole="strengthSegment"` + `btnRole="strengthSeg"`）の 2 表示モードを提供する。
  - `ShogiMainWindow._on_strength_level_selected()` は `EngineSettingsStore.save()` と `GameApplicationService.set_strength_level()` へ即時反映しつつ盤面・持ち駒・手番・対話履歴を一切変更しない（`CN-PLAY-008`, `CN-PLAY-INV-004`）。`GameSignalBridge.strength_level_changed` および `_apply_snapshot()` によりホーム画面と対局ヘッダーを双方向同期する。
- **ネストイベントループ保護**:
  - `PromotionDialog` 復帰後に呼び出し前の `game_id`・`position` 一致および `_can_human_act()` を再検証し、待機中の対局切替を跨いだ誤適用を防ぐ。
  - 新規対局ボタン押下時は事前確認に加え、`NewGameDialog` 復帰後に `is_game_in_progress()` が真へ変化していた場合も再度確認を挟み、進行中対局の無断破棄を防止する（`CN-APP-INV-003`）。

### 4.3 レスポンシブ将棋盤・五角形駒および木目調駒台のカスタム描画設計
- **アスペクト比維持と双方向座標変換・コーチングオーバーレイ＆プレビュー（`ShogiBoardWidget`）**:
  - `_compute_layout()` がウィジェットの現在幅・高さから、本将棋標準の縦長マス比率（高さ/幅 = `1.09`）と座標余白・木枠幅を含む外接矩形（`board_rect`）および 9×9 グリッド矩形（`grid_rect`）を算出し、常にウィジェット中央へ均等配置する。
  - `square_rect()`・`square_center()`・`square_at()`・`arrow_endpoints()` により、先手視点・後手反転視点（`is_flipped`）の双方で描画座標・矢印座標・マウスクリック座標を厳密に一致させる。
  - `paintEvent()` では「影・外枠・本榧盤面（木目調線） → 段筋座標 → 直前手・選択・ホバーハイライト → コーチングマス強調枠 → 9×9 格子線と 4 箇所の星 → 五角形駒 → 合法手ドット／捕獲リングガイド → コーチング候補手矢印／赤点線矢印 →（プレビュー時）プレビュー外枠」の順序でアンチエイリアス描画する。赤矢印（`OverlayRole.DANGER`）は行き先と点線矢印のみを描画し、固定の原因ラベル文字列は一切描画しない（`CN-COACH-INV-005`）。
  - `set_preview_position(position | None)` によるプレビュー表示中は `_display_position()` がプレビュー局面を描画しつつ `_can_human_act()` を常に `False` へ固定して盤面クリック・持ち駒入力を完全に遮断する（`CN-COACH-INV-007`）。
  - 相手手（コーチング BOT および通常対局 AI 相手）の直前手は `compute_move_trail_squares()` / `opponent_trail_squares()` で全経路マス（移動元・通過マス・移動先。桂馬は 2 マス、打ち駒は打ち先 1 マス）を算出し、`board-cell-opponent-trail` / `board-cell-opponent-trail-border` トークンで 3 段階の薄い赤背景＋赤枠を描画する（人間着手時はアンバー直前手へ復帰、プレビュー中は非表示）。
  - `ChatPanel` は `ChatMessage.is_system`（`system_kind="undo"` / `"blunder_undo"` / `"proxy_move"`）受信時に吹き出しカードではなく案 C の背景なし 1 行区切りログ `ChatSystemLogRow`（`chatSystemUndo` / `chatSystemBlunder` / `chatSystemProxy`、文字サイズプリセット追従・TTS 対象外）を中央配置で描画する。
- **コーチング UI コントローラと専用ウィジェット群（`coaching_controller.py` / `coaching_widgets.py`）**:
  - `CoachingUiController` が `GameApplicationService` と `BotOpponentBar` / `BlunderBannerWidget` / `ChanceBannerWidget` / `CoachingActionBar` / `ChatPanel` / `ShogiBoardWidget` の状態同期を担い、エンジン解析を伴う段階ヒント（`cycle_hint`）と 1手おまかせ（`execute_proxy_move`）をバックグラウンドスレッドで実行して完了結果を世代番号付き `Qt.ConnectionType.QueuedConnection` シグナル（`_worker_done(generation, error_message, is_shogi_error)`）でメインスレッドへ戻す。`reset_for_new_game()` および `shutdown()` で `_action_generation` を更新し `_busy = False` へリセットすることで、新規対局切替や終了後の古いワーカー完了による誤操作 SE・古いエラー表示・操作ロックを完全に防止する（`CN-APP-INV-001`, `CN-COACH-INV-006`）。
  - `ChanceBannerWidget` の「×」クローズ時は `dismissed` シグナルを発火し、`CoachingUiController` が `(game_id, move_count, chance_notice)` キーを保持して同一手番内の後続スナップショット更新（ヒント切替・チャット送信・頻度切替等）での意図しない再表示を抑止する（新対局または通知クリア時にリセット）。
  - `ShogiMainWindow` は `set_board_preview_position()`（盤面と上下持ち駒 `agent_captured_widget` / `human_captured_widget` をプレビュー局面へ同期し入力を完全ガード、解除時に現在局面へ復元）および `start_coaching_rematch()` を公開し、終局振り返りプレビューや条件指定再戦から再利用できる構成とする。
- **五角形黄楊風駒の共通描画（`piece_renderer.py`）**:
  - `draw_shogi_piece()` が駒種ごとのサイズ序列（玉・飛・角〜歩）を反映した五角形ポリゴン（`build_piece_polygon()`）、左上固定光源の微細な落ち影、上下グラデーション、縁取り、明朝系太字漢字を描画する。
  - 相手側の駒は記号接頭辞を付与せず `painter.rotate(180.0)` で 180 度回転描画し、成駒は `piece-promoted`（朱色）で識別性を高める。
- **木目調駒台とミニ駒ボタン（`CapturedPiecesWidget` / `HandPieceButton`）**:
  - `CapturedPiecesWidget` は `panelRole="komadai"` の木目調背景を持ち、持ち駒ごとに `HandPieceButton`（`QPushButton` 派生、`WA_Hover` 有効）を `HAND_PIECE_ORDER` 順で配置する。
  - `HandPieceButton.paintEvent()` は 5 状態（`Default` / `Hover` / `Selected` / `Pressed` / `Disabled`：`Disabled` 時は `surface-disabled`・`border-default` 背景枠および控えめな透過）＋キーボードフォーカスリング（`accent-primary`）を描画し、`draw_shogi_piece()` によるミニ五角形駒と 2 枚以上時の右下ピル型枚数バッジ（例: `×2`）を描画する。

---

## 5. 起動・終了ライフサイクル（`src/shogi_mcp/main.py`）

| フェーズ | 処理内容 | 異常時・保護動作 |
| :--- | :--- | :--- |
| 引数解析・ホスト検証 | `--host` / `--port` / `--path` / `--allow-external` / `--version` を解析し `validate_bind_host()` を実行 | `--allow-external` なしの外部ホスト指定は設定エラー（終了コード 2）で起動拒否（`CN-APP-INV-002`） |
| 依存組立・MCP 自動起動 | `PersonaSettingsStore` から保存済みキャラクター、`EngineSettingsStore` から保存済み強さレベル、`CoachingSettingsStore` から保存済みコーチング設定、`AudioSettingsStore` から保存済み音声・演出設定を読み込み、`GameApplicationService(..., coaching_settings_store=coaching_store)` と `EmbeddedMcpServer` を生成して `start()` を実行し、`build_mcp_connection_info()` で `McpConnectionInfo` を生成 | `OSError`（ポート競合等）はアプリを落とさず `running=False` と理由を画面パネルへ表示。各種設定の破損・欠落時は既定値へ復帰 |
| GUI 起動・状態購読配線 | `QApplication` へ `build_app_stylesheet()` を適用し `AudioManager` を生成のうえ `ShogiMainWindow`（初期表示: ホーム画面、`persona_store` / `engine_store` / `audio_manager` / `audio_settings_store` 注入）を表示。初回 `showEvent` および直後タイマーの `ensure_visible_on_screen()` により異種 DPI マルチモニター環境でもタイトルバーを含む外枠を利用可能領域内へ中央配置・クランプする。起動成功時は `create_mcp_connection_bridge()` で接続状態購読を `ShogiMainWindow.update_mcp_connection_info` へ配線し直後に最新スナップショットを再同期 | すべてのウィジェットが `theme.py` の和モダンセマンティックトークンを適用。画面外・タイトルバー見切れおよび購読登録直前の接続取りこぼしを防止 |
| 安全終了 | `closeEvent` および `finally` から冪等な `shutdown_once()` を実行（モーダルクローズ → `mcp_bridge.dispose()` / `bridge.dispose()` → `check_cutin_overlay.shutdown()` → `voice_controller.shutdown()` → `audio_manager.shutdown()` → `service.shutdown()`〔内蔵エンジン子プロセス回収含む〕 → `mcp_server.stop()`） | 接続状態購読の確実な解除・TTS 合成停止・音声再生停止およびメモリバッファ解放・待機中 `wait_for_turn` への `SERVER_SHUTDOWN` 即時通知・エンジン子プロセスおよびバックグラウンドスレッドの残留なし停止（`CN-APP-003`, `CN-ENG-INV-004`, `CN-AUD-INV-004`） |

---

## 6. 音声再生基盤・シーン連動・王手カットイン演出・音声設定 UI（`audio_manager.py` / `audio_settings_dialog.py` / `check_cutin_overlay.py` / `main_window.py`）

- `AudioManager(QObject)` は `PySide6.QtMultimedia`（`QMediaPlayer` + `QAudioOutput` + `QSoundEffect`）を用いて BGM・効果音（SE）・キャラボイス（Voice）の 3 チャンネルを統合管理する（`CN-AUD-001`〜`006`）。
- **BGM チャンネル**: 同梱 7 曲（`bgm_home.ogg` / `bgm_match_normal.ogg` / `bgm_match_coaching.ogg` / `bgm_match_climax.ogg` / `bgm_result_win.ogg` / `bgm_result_lose.ogg` / `bgm_review.ogg`、-16 LUFS 正規化済み）のループ／ワンショット再生・`QTimer` フェード遷移・Voice 再生中のダッキング（既定 `duck_ratio=0.30`）を提供する。`QAudioOutput` / `QSoundEffect` の `setVolume()` は線形スケール（`0.0〜1.0`）を前提に、既定音量 BGM=`0.7`（`-3.1 dB`）・SE=`0.8`（`-1.9 dB`）・Voice=`0.9`（`-0.9 dB`）・ダッキング比率 `0.30`（`-10.5 dB`）でバランス調整している。
- **BGM シーン連動（`ShogiMainWindow._resolve_scene_bgm()`）**: 棋譜振り返り画面は `review`（Warm Wooden Room、ループ）、ホーム画面および対局履歴一覧画面は `home`（ループ）、対局画面の序盤は通常対局なら `match_normal`（Refined Festive Salon、ループ）・コーチングモードなら `match_coaching`（Shogi Matchtime、ループ）、60 手以上（`CLIMAX_MOVE_THRESHOLD`）または王手中は `match_climax`（ループ）、終局時は人間勝利なら `result_win`・敗北／引き分けなら `result_lose`（ワンショット）へフェード切替する。振り返り画面からの復帰時は戻り先に応じて `home` または終局状態に応じた BGM へフェード遷移する。
- **SE チャンネル・イベント連動**: 同梱 9 音（`se_*.wav`）を `QSoundEffect` でプリロードし低遅延再生する。`ShogiBoardWidget` は `piece_selected` / `invalid_action` シグナルを発火し、`ShogiMainWindow` が選択（`select`）・不正操作（`invalid`）・通常手（`move_normal`）・駒取り／持ち駒打ち（`move_capture`）・成り確定（`promote`）・王手（`check`）・対局開始（`game_start`）・終局（`game_over`、対局画面表示中のみ 1 対局 1 回のみ再生し、ホーム滞在中の終局は `show_game_view()` 復帰時に再生）・AI チャット受信（`chat_receive`、対局画面表示中のみかつ Voice 再生中はスキップ）へ連動させる。王手検出時は `SE_CHECK` 再生と 0ms 同期して `_on_check_detected(snapshot)` が `CheckCutInOverlay.show_check(...)` を呼び出し、`check_detected` シグナルを発行する。
- **王手カットインオーバーレイ（`CheckCutInOverlay`）**: `game_view` の子ウィジェット（`GameOverOverlay` より背面）として配置し、`WA_TransparentForMouseEvents=True` / `WA_NoSystemBackground=True` / `NoFocus` を設定して操作を一切遮断しない（`CN-APP-003` / `CN-AUD-INV-001`）。`QVariantAnimation`（既定 1150ms）で登場（0.00〜0.18 秒: 帯縦展開・立ち絵スライドイン・文字ズームイン、`OutCubic`）→ タメ（0.18〜0.85 秒: 立ち絵・文字の逆方向微動ドリフト＋金箔シマー）→ 退場（0.85〜1.15 秒: フェードアウト後 `hide()`・`finished` シグナル発行）を描画する。連続王手時は `_stop_animation_silent()` で `finished` を誤発行せず即座にリスタートする。`PersonaAssetLoader.load_standing_pixmap()` を再利用（事前可読性判定は `QImageReader.canRead()` でフルデコード重複を回避）し、立ち絵未設定・破損ファイル時は和風円形枠＋駒モチーフ（`☗`/`☖`）へ安全にフォールバックする。終局時・ホーム復帰時・対局切替時・`cutin_enabled=False` 変更時は `dismiss()`、ウィンドウ終了時は `shutdown()`（イベントフィルタ解除・以降の `show_check()` 無視）を呼び出して安全に停止する（`CN-AUD-INV-004`）。
- **音声・演出設定ダイアログ & DI**: `AudioSettingsDialog` は親ウィンドウ配下の単一インスタンスを非ブロッキング（`open()`）で表示し、変更を `settings_changed` シグナル経由で `AudioManager.apply_settings()` および両画面のクイックミュートボタン（`_pre_mute_flags` による個別ミュート状態復元対応）へ即時反映する。ファイル永続化（`AudioSettingsStore.save()`）は音量スライダー操作中のみ 150ms デバウンスし、スライダー解放・既定値リセット・ダイアログ終了・チェックボックス／クイックミュート変更・ウィンドウ終了時に `flush_pending_audio_save()` で確実に即時保存する。`ShogiMainWindow` の `audio_manager` / `audio_settings_store` 引数は省略可能 DI として提供し、既存テスト互換性を維持する。
- **Voice チャンネル**: WAV バイト列を `QByteArray` + `QBuffer` メモリバッファへ格納し、`QMediaPlayer.setSourceDevice(buf, QUrl("voice.wav"))` で一時ファイル I/O なしに低遅延再生・割り込み停止する。リソース解放時は Windows Qt 6 FFmpeg バックエンドでの `setSourceDevice(None)` ハングを回避するため `setSource(QUrl())` でソースをデタッチしたうえで `QBuffer.close()`・`deleteLater()` を行い、ダッキングを解除する。
- **サイレントフォールバック**: 音声デバイス不在・ヘッドレス環境（CI / `pytest-qt`）・アセット欠損時も例外を投げず安全にスキップし、対局進行・UI 操作をブロックしない（`CN-AUD-006`, `CN-AUD-INV-001`, `CN-AUD-INV-004`）。

---

## 7. 内蔵 TTS バックエンドおよび非同期ボイス再生（`src/shogi_mcp/audio/`・`src/shogi_mcp/gui/voice_controller.py`）

- **依存関係とライセンス（`CN-APP-004`, `CN-AUD-INV-003`）**:
  - `kokoro-onnx` は GPL-3.0-or-later の `phonemizer` および GPL-3.0 の `espeakng-loader` に依存するため不採用とし、MIT / Apache-2.0 / BSD-3-Clause 依存の `onnxruntime` + `numpy` + `pyopenjtalk-plus` で `kokoro-v1.0.int8.onnx` + `voices-v1.0.bin` を CPU 直接推論する。
  - 大容量モデルファイルは Git 追跡外とし、`resolve_tts_model_paths()` により `sys._MEIPASS/shogi_mcp/assets/audio/tts/` → `src/shogi_mcp/assets/audio/tts/` → `%APPDATA%/Shogi_MCP/tts/` の順で解決する。`packaging/shogi_mcp.spec` はローカル配置時のみ安全に同梱し、未配置時は警告出力のうえスキップする。
- **ONNX セッション最適化・ウォームアップ（`tts_backend.py`）**:
  - `_build_session_options()` により `ORT_ENABLE_ALL`・`ORT_SEQUENTIAL`・`inter_op_num_threads=1`・`intra_op_num_threads=0`（ORT 自動最適化）・`session.intra_op.allow_spinning="0"` を適用し、推論レイテンシ改善と他スレッド（GUI / MCP / 将棋エンジン）との CPU 共存を両立する。
  - `KokoroOnnxTtsBackend.warmup()` はモデル・ボイス・OpenJTalk の事前ロードと極短ダミー推論（`"あ。"`）をロック保護下で 1 回のみ実行し（二重実行抑止・欠損時安全スキップ、`close()` で `_warmed_up` リセット）、初回発話時の初期化ラグを解消する。
- **文境界分割（`tts_backend.py`）**:
  - `split_tts_sentences()` は `。` / `！` / `？` / `!` / `?`（連続終止符・閉じ括弧保持）および改行でテキストを分割し、空白・記号のみの断片を除外して元の順序で返却する。
- **出力ラウドネス正規化・ソフトリミッティング（`tts_backend.py`）**:
  - Kokoro 実モデル全 5 日本語ボイスの生出力は全体 RMS 約 `-20.6〜-21.6 dBFS`（`jm_kumo` は生最大ピーク `+0.85 dBFS` でクリップ）と BGM（`-16.00 LUFS`）・SE（アクティブ RMS 約 `-14.8〜-19.9 dBFS`）より約 5〜6 dB 小さいため、`_normalize_and_limit_pcm()` により各チャンクの全体 RMS 目標 `VOICE_TARGET_RMS=0.1778`（`-15.0 dBFS`）へ正規化したうえで、`VOICE_SOFT_LIMITER_KNEE=0.65`（`-3.7 dBFS`）超を C1 連続 `tanh` ソフトリミッタで `VOICE_PEAK_CEILING=0.89125`（`-1.0 dBFS`）上限へ滑らかに圧縮する（分割文間でも均一な音量バランスを維持）。
  - 無音・極小ノイズの過剰増幅防止として `VOICE_SILENCE_RMS_FLOOR=1e-4`（`-80.0 dBFS`）未満は増幅せず、最大ゲインを `VOICE_MAX_GAIN=4.0`（`+12.0 dB`）に制限する。
- **将棋読み前処理（`shogi_reading.py`）**:
  - 標準ライブラリのみで URL・Markdown 装飾・コードブロック・絵文字を除去し、指し手表記（`▲７六歩` → `ななろくふ`、`△２二角成` → `にーにーかくなり`、`７六歩打` → `ななろくふうち` 等）および将棋用語（`香車`・`桂馬`・`銀`・`王手`・`詰み`・`投了`・`千日手` 等）を正規化する。
- **非ブロッキング合成ワーカー・先行合成キュー（`VoiceController`）**:
  - `QThreadPool`（最大スレッド数 1 の直列ワーカ）で `_WarmupRunnable` および `_SynthesisBatchRunnable` を実行し、完了結果を `QueuedConnection` シグナル（`_warmup_completed` / `_chunk_completed`）でメインスレッドへ返却する（GUI 非ブロッキング、`CN-APP-003` / `CN-AUD-INV-001`）。
  - `ShogiMainWindow.__init__()` 末尾の `QTimer.singleShot(150, self, self._trigger_tts_warmup)` から `VoiceController.warmup()` を非ブロッキング起動し（TTS OFF・モデル欠損・終了後・二重実行時は安全にスキップ）、`warmup_finished` シグナルで完了通知する。
  - `_SynthesisBatchRunnable` は文分割されたチャンクを先頭から順次合成し、各チャンク前後で世代番号（`generation`）を検証する。第 1 文は完了直後に即座に再生開始し、第 2 文以降はメインスレッド専有の `_pending_chunks` キューへ先行蓄積して `AudioManager.voice_finished` シグナル（再入ガード `_advancing_chunk` 付き）で途切れなく順次再生する。
  - 連続発話時は世代番号を更新して古い未再生チャンクを破棄し最新メッセージを優先再生する。`cancel()` / `shutdown()` で即座にキュー破棄・進行中結果無効化・`AudioManager.stop_voice()` を呼び、エラー・ミュート・TTS OFF・モデル欠損時は安全にスキップする（音声デバイス不在で `play_voice_bytes()` が `False` でも合成成功時は `synthesis_finished` を発火）。
- **ペルソナ声色連携**:
  - `AgentPersona` / `CustomPersonaConfig` に `voice_id` / `voice_speed` を保持（既定: 如月 かなで=`jf_alpha`/`1.05`、アリス・白鷺=`jf_tebukuro`/`1.1`、セバスチャン・桐生=`jm_kumo`/`1.05`）し、`PersonaSettingsStore` で保存・復元・不正値フォールバックを行う。
  - `PersonaSelectorWidget` のカスタム編集パネルおよび `CustomPersonaDialog` は日本語 5 ボイス選択コンボ・話速スライダー（`0.60x`〜`1.60x`）・「試し聴き」ボタン（`voice_preview_requested(voice_id, speed)` シグナル）を提供し、`ShogiMainWindow`（`voice_controller` 省略可能 DI 引数付き）でホーム画面および `NewGameDialog` の同シグナルを `VoiceController.preview("対局よろしくお願いします。", ...)` へ接続する。
  - `ShogiMainWindow._on_agent_chat_received()` は対局画面表示中の `Participant.AGENT` メッセージ受信時に着信 SE とあわせて `VoiceController.speak(message.text, voice_id=persona.voice_id, speed=persona.voice_speed)` を 1 回のみ実行する（`_apply_snapshot` 差分と `_on_chat_added` の重複発火を抑止）。終局時（同一対局初回遷移のみ）・新規対局開始／対局切替時（`game_changed`）・ホーム復帰時・対局再開時・`NewGameDialog` クローズ時は `VoiceController.cancel()`、`closeEvent()` 時は例外保護付きで `AudioManager.shutdown()` より前に `VoiceController.shutdown()` を呼び出す。

---

## 8. ホーム画面案 A・終局オーバーレイ導線・`.kif` 共通モーダル（`home_view.py` / `game_over_overlay.py` / `kif_io_dialog.py`）`[CN-APP-007]` `[CN-PLAY-009]` `[CN-PLAY-010]` `[CN-PLAY-INV-005]` `[CN-PLAY-INV-006]`

- **`HomeView` 案 A（統合型）履歴・振り返り導線**:
  - `LatestMatchSummary`（表示サマリー・外部 `.kif` フラグ・任意 ID・任意ソースバッジ文言）と `format_history_count_badge()`（`100` 以上は `99+`）を提供し、スリムヘッダーの `history_button`（`open_history_requested`）＋ `history_count_label`、`quick_start_frame` 内の `review_latest_button`（`review_latest_requested`）・`latest_match_caption_label`・`latest_match_source_badge`・`latest_match_summary_label`・`open_history_link_button`（`open_history_requested`）を `set_history_state(history_count=..., latest_match=...)` で一括更新する（4 状態対応・既存 `quick_start_button` 非破壊）。
- **`GameOverOverlay` 振り返り・`.kif` 書出導線**:
  - 通常対局・コーチングモード双方のアクションコンテナに `review_game_requested` / `export_kif_requested` シグナルへ接続されたボタン（`review_game_button` / `export_kif_button`、`coaching_review_game_button` / `coaching_export_kif_button`）を追加し、応答待ち中も常時クリック可能とする。
- **`KifIoDialog` / `KifDropZone`（`src/shogi_mcp/gui/kif_io_dialog.py`）**:
  - `domain.kif` の `parse_kif()` / `export_kif()` / `export_kif_bytes()` のみに依存し、`application` 層・`main_window.py` と疎結合な共通モーダルとして実装する。ファイル選択ダイアログは `open_file_picker` / `save_file_picker` の DI 引数で差し替え可能とする。
  - 読込モードは `load_from_bytes()` / `load_from_text()` / `load_from_path()` および `KifDropZone` の `file_dropped` シグナルを共通検証フローへ集約し、事前ガード（`is_file()` チェック・`MAX_KIF_FILE_BYTES=2 MiB` 上限・空入力／0 手かつ終局情報なしの空棋譜拒否）を通過し合法手検証に成功した場合のみ `import_add_only_button` / `import_and_review_button` を有効化して `import_confirmed(KifImportResult)` を発火する。
  - 書出モードは `build_export_preview_text()`（先頭ヘッダー置換は 1 回のみ）による抜粋プレビュー・`export_kif_bytes()` による事前エンコード検査、`build_export_bytes()`、`export_to_path()` を提供し、保存成功時に `export_confirmed(KifExportResult)` を発火する。

---

## 9. 対局履歴一覧・棋譜振り返り・まとめカルテおよび画面遷移統合（`history_view.py` / `review_view.py` / `review_widgets.py` / `review_advice_panel.py` / `review_summary_dialog.py` / `board_widget.py` / `bridge.py` / `main_window.py`）`[CN-APP-007]` `[CN-PLAY-009]` `[CN-PLAY-010]` `[CN-PLAY-011]` `[CN-PLAY-INV-006]` `[CN-ENG-007]` `[CN-ENG-INV-005]` `[CN-COACH-010]` `[CN-COACH-011]` `[CN-COACH-INV-008]` `[CN-COACH-INV-009]`

- **`GameSignalBridge.review_response_received`**: `GameEventKind.REVIEW_RESPONSE_RECEIVED` を `Qt.ConnectionType.QueuedConnection` で GUI メインスレッドへ安全転送する。
- **`ShogiBoardWidget` 比較矢印・反転上書き**: 読み取り専用プレビュー表示中に `set_review_arrows(actual_arrow, recommended_arrow, visible=...)` / `clear_review_arrows()` / `set_review_arrows_visible()`、`review_arrow_endpoints()` および `set_review_flipped(flipped | None)` を提供する。`_draw_review_arrows()` は実戦手（`review-actual-arrow` 赤点線）とおすすめ手（`review-best-arrow` 青実線）を `arrow.role` 非依存の共通始点方向（打ち手含む）で描画し、同一経路の場合は垂直オフセットを掛けてバッジ重複を避ける。通常対局・コーチングの既存オーバーレイは非破壊とする。
- **`HistoryView`（`src/shogi_mcp/gui/history_view.py`）**: `filter_history_entries()` 等の純粋ヘルパーにより勝敗・種別のセグメント切替ボタン（`set_outcome_filter()` / `set_source_filter()`、`QComboBox` 非使用）と検索で絞り込み（`✕ クリア` は絞り込み中のみ表示）、`set_entries(..., preserve_state=True)` と `save_scroll_position()` / `restore_scroll_position()`（`_saved_scroll_value` 優先・表示切替直後復元）で振り返り往復時のフィルタ・検索・スクロール位置を維持する。削除時は `confirm_callback` で確認する。
- **`ReviewView`（`src/shogi_mcp/gui/review_view.py`）・`review_widgets.py`・`review_advice_panel.py` ＆ `ReviewSummaryDialog`（`src/shogi_mcp/gui/review_summary_dialog.py`）**: `ReviewReturnTarget`（`HOME` / `HISTORY` / `GAME_OVER`）で戻り先ボタン表示・遷移先を切り替え、`ReviewCacheStore` 互換照合と `ReviewAnalyzer.start_analysis()` 非同期実行（進捗・完了コールバックを `QueuedConnection` シグナルでメインスレッド転送）を行う。内部 UI は `ReviewToolbarWidget`（見直しチップ・種別ミニフィルタ・横スクロール・解析進捗バー）および `ReviewPlaybackBar`（スライダー・再生操作・盤面反転）を `review_widgets.py` へ、右カラム「💡 アドバイス」タブ本体（診断ヘッダー・比較カード・システム「⚙ 解析メモ」枠・キャラアバター＆表情連動吹き出し・文字サイズ切替・質問チップ・自由質問欄・オフライン自由質問フォールバック整形 `format_offline_free_question_response()`）を `review_advice_panel.py` へ責務分割し、`ReviewView` 本体は状態管理・非同期解析ライフサイクル・MCP 質問調停・既存公開 API／ウィジェット参照の互換公開に専念する。見直したい手チップは上限撤廃のうえ種別ミニフィルタ（`すべて` / `??` / `?` / `!`）と横スクロール（`‹`/`›` ナビ＋アクティブ手自動追従）で全件アクセス可能とする。右パネル「💡 アドバイス」は上段のシステム「⚙ 解析メモ」枠（`reviewAnalysisNote`）に定型診断要点・オフライン質問応答・読み筋を集約し、下段は丸アバター（`PersonaAssetLoader.load_avatar_pixmap()` 再利用・クリックで `PersonaProfileDialog` 表示）＋診断連動表情（好手=`smug`、やや疑問=`surprised`、見直し推奨=`frustrated`、自然=`normal`）＋**会話専用の吹き出し**（`bubbleState`: `offline` / `idle` / `waiting` / `replied`、読み上げボタンなし・MCP 返信受理時に選択中アドバイザーの声で 1 回自動読み上げ）に明確分離して表示する。アドバイザーと視点（先手／後手）は振り返り開始前のミニ選択モーダル `ReviewSetupDialog`（案 B）で確定してセッション中は固定する（離脱時に固定解除）。また回答吹き出し・解析メモ・質問入力欄の文字サイズは `ChatFontSize`（`小`/`中`/`大`/`特大`）で `ChatPanel` と双方向同期する。手数切替時に `context_changed` シグナル経由で `service.set_review_context()` を更新して MCP `get_review_context` と連携する。比較矢印 ON 時は着手直前局面（`positions[current_index - 1]`）を表示し、OFF 時は着手後局面を表示する。`game_result` を保持して振り返り画面からの `.kif` 書出へ終局結果を引き継ぐ。MCP 接続時は `question_sender`（`service.ask_review_question()`）で検証済み事実ペイロードを送り、`receive_agent_response()` は待機中 `request_id` 完全一致の応答のみを通常チャット履歴と分離表示する（未接続・失敗・タイムアウト時はオフライン定型応答）。
- **`ShogiMainWindow` 統合・障害隔離・終了回収**: `QStackedWidget` に `history_view` / `review_view` を追加し、全導線（ホーム案 A・終局オーバーレイ感想保持往復・履歴一覧・`.kif` モーダル）を配線する。履歴未作成やストア未設定・読込失敗時でも起動・対局継続を妨げない（`CN-APP-007`）。振り返り滞在中は `service.enter_review_mode()`、離脱時は `service.exit_review_mode()` を保証し、`closeEvent()` では `review_view.shutdown()` で解析ワーカーおよび所有エンジン子プロセスを確実に回収する（`CN-ENG-INV-005`, `CN-COACH-INV-009`）。`main.py` は `FileMatchHistoryStore.reviews_dir` と一致する `ReviewCacheStore` を注入する。
