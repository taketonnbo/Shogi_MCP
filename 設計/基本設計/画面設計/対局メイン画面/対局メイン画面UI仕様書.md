# 対局メイン画面 UI 仕様書

- **実装ファイル**: `src/shogi_mcp/gui/main_window.py`, `src/shogi_mcp/gui/home_view.py`, `src/shogi_mcp/gui/history_view.py`, `src/shogi_mcp/gui/review_setup_dialog.py`, `src/shogi_mcp/gui/review_view.py`, `src/shogi_mcp/gui/review_widgets.py`, `src/shogi_mcp/gui/review_advice_panel.py`, `src/shogi_mcp/gui/review_summary_dialog.py`, `src/shogi_mcp/gui/kif_io_dialog.py`, `src/shogi_mcp/gui/coaching_widgets.py`, `src/shogi_mcp/gui/coaching_controller.py`, `src/shogi_mcp/gui/strength_selector_widget.py`, `src/shogi_mcp/gui/persona_selector_widget.py`, `src/shogi_mcp/gui/custom_persona_dialog.py`, `src/shogi_mcp/gui/persona_profile_dialog.py`, `src/shogi_mcp/gui/avatar_crop_dialog.py`, `src/shogi_mcp/gui/persona_assets.py`, `src/shogi_mcp/gui/mcp_connection_dialog.py`, `src/shogi_mcp/gui/mcp_status_widget.py`, `src/shogi_mcp/gui/board_widget.py`, `src/shogi_mcp/gui/piece_renderer.py`, `src/shogi_mcp/gui/captured_widget.py`, `src/shogi_mcp/gui/chat_panel.py`, `src/shogi_mcp/gui/check_cutin_overlay.py`, `src/shogi_mcp/gui/game_over_overlay.py`, `src/shogi_mcp/gui/new_game_dialog.py`, `src/shogi_mcp/gui/promotion_dialog.py`, `src/shogi_mcp/gui/audio_manager.py`, `src/shogi_mcp/gui/audio_settings_dialog.py`, `src/shogi_mcp/gui/voice_controller.py`
- **対応する原典（Canon）**: [対局体験・対話 UI 原典](../../../原典/機能要件/03_対局体験・対話UI.md)（`CN-PLAY-001`〜`CN-PLAY-011`, `CN-PLAY-INV-001`〜`006`） / [音声・演出 原典](../../../原典/機能要件/05_音声・演出.md)（`CN-AUD-001`〜`CN-AUD-006`, `CN-AUD-INV-001`〜`CN-AUD-INV-004`） / [コーチングモード 原典](../../../原典/機能要件/06_コーチングモード.md)（`CN-COACH-001`, `CN-COACH-004`〜`CN-COACH-011`, `CN-COACH-INV-001`, `CN-COACH-INV-004`, `CN-COACH-INV-005`, `CN-COACH-INV-007`〜`009`）

## 1. 画面概要・画面遷移

Shogi_MCP のメインウィンドウ（`ShogiMainWindow`）は、中央ウィジェットに `QStackedWidget` を採用し、和モダンテーマのもとで **ホーム／スタート画面（`HomeView`：3 ステップ・ウィザード型）**・**対局画面（`game_view`）**・**対局履歴一覧画面（`HistoryView`）**・**棋譜振り返り・アドバイス画面（`ReviewView`）** の 4 画面構成を提供する。
アプリ起動時・対局画面の「← ホーム」押下時・終局オーバーレイの「ホームへ戻る」押下時は `HomeView` の Step 1 を表示し、MCP 接続設定および 2 段ステータス詳細確認はヘッダー右上の 3 段階ステータスバッジ（`McpStatusBadge`）または Step 1 バナーから開く **MCP 接続・エージェント状態モーダル（`McpConnectionDialog`）** へ集約する。

```mermaid
flowchart LR
    Home["ホーム / スタート画面<br/>(HomeView: 3ステップ・ウィザード / 初期表示)"] -->|"Step 3「対局を開始する」／「コーチング対局を開始する」 / Step 1「同じ設定ですぐ開始」 / 「進行中の対局に戻る」"| Game["対局画面<br/>(game_view)"]
    Home -->|"「📜 対局履歴」 / 「対局履歴一覧を見る →」"| History["対局履歴一覧画面<br/>(HistoryView)"]
    Home -->|"「📜 直前を振り返る」"| ReviewSetup["振り返り準備モーダル<br/>(ReviewSetupDialog)"]
    History -->|"「← ホーム」"| Home
    History -->|"「振り返る」"| ReviewSetup
    History -->|"「📥 .kif を読み込む…」"| KifModal["`.kif` 読込/書出モーダル<br/>(KifIoDialog)"]
    History -->|"「.kif」"| KifModal
    KifModal -->|"「追加してすぐ振り返る →」"| ReviewSetup
    Overlay -->|"「📜 この対局を振り返る」"| ReviewSetup
    Overlay -->|"「📤 .kif 書き出し」"| KifModal
    ReviewSetup -->|"確定（アドバイザー・視点固定）"| Review["棋譜振り返り画面<br/>(ReviewView)"]
    Review -->|"「← ホームへ戻る」"| Home
    Review -->|"「← 対局履歴へ戻る」"| History
    Review -->|"「← 終局画面へ戻る」"| Overlay
    Review -->|"「📋 まとめカルテ」"| SummaryModal["まとめカルテダイアログ<br/>(ReviewSummaryDialog)"]
    Review -->|"「📤 .kif」"| KifModal
    Home -->|"Step 2 カスタム「カスタムキャラクターを編集…」"| CustomModal["カスタムキャラクター編集モーダル<br/>(CustomPersonaDialog)"]
    CustomModal -->|"「立ち絵画像を選択…」 / 「アイコン位置を調整」"| CropModal["丸形アイコントリミングモーダル<br/>(AvatarCropDialog)"]
    CropModal -->|"決定 / キャンセル"| CustomModal
    CustomModal -->|"保存 / キャンセル"| Home
    Game -->|"「← ホーム」"| Home
    Game -->|"終局時自動表示"| Overlay["終局リザルトオーバーレイ<br/>(GameOverOverlay)"]
    Overlay -->|"「閉じる」 / 「← 対局画面に戻る」 / Escape"| Game
    Overlay -->|"「もう一度対局する」（通常）"| NewGame["新規対局ダイアログ<br/>(NewGameDialog)"]
    NewGame -->|"確定"| Game
    Overlay -->|"「ヒント控えめで再戦」 / 「次レベル BOT に挑戦」（コーチング）"| Game
    Overlay -->|"3局面カード選択（コーチング）"| Preview["振り返りプレビュー表示<br/>(PreviewReturnBar + 読み取り専用盤面)"]
    Preview -->|"「振り返りへ戻る」"| Overlay
    Preview -->|"「← ホーム」"| Home
    Overlay -->|"「ホームへ戻る」 / 「🏠 ホームに戻る」"| Home
    Home -->|"右上ステータスバッジ / バナーボタン"| McpModal["MCP 接続・エージェント状態モーダル<br/>(McpConnectionDialog)"]
    Home -->|"ヘッダー「音声設定」"| AudioModal["音声・演出設定モーダル<br/>(AudioSettingsDialog)"]
    Game -->|"右上ステータスバッジ / チャット未接続案内バー"| McpModal
    Game -->|"ヘッダー「音声設定」"| AudioModal
    Game -->|"チャット／駒台の丸形アイコン"| ProfileModal["閲覧専用プロフィールモーダル<br/>(PersonaProfileDialog)"]
    ProfileModal -->|"「閉じる」"| Game
    AudioModal -->|"「閉じる」"| Home
    AudioModal -->|"「閉じる」"| Game
    McpModal -->|"「閉じる」"| Home
    McpModal -->|"「閉じる」"| Game
```

---

## 2. レイアウト構成（As-Is ASCII モックアップ）

### 2.1 ホーム / スタート画面（`HomeView`：3 ステップ・ウィザード型）

上部スリムヘッダー（アプリアイコン・タイトル・クイックミュート・「音声設定」・`McpStatusBadge`）と、中央カード内のプログレスステッパー（`① モード › ② 相手選択（コーチング時: ② コーチ選択） › ③ 手番・強さ・確認`）および `QStackedWidget` 3 ページで構成し、通常サイズ（1120×760）および狭小幅（960px）で縦スクロール不要で収まる。

```text
+---------------------------------------------------------------------------------+
| [ロゴ] Shogi_MCP — AI 対話将棋 [📜 対局履歴][0] [🔊] [音声設定] [● AI 接続待ち]  |
+---------------------------------------------------------------------------------+
|                                                                                 |
|           +---------------------------------------------------------+           |
|           |  ( ① モード ) › ( ② 相手 / コーチ選択 ) › ( ③ 手番・強さ・確認 )  |           |
|           +---------------------------------------------------------+           |
|           | [Step 1: モード選択]                                     |           |
|           |   Shogi_MCP / サブタイトル                               |           |
|           |   [MCP 接続バナー（接続済み時は1行コンパクト）][接続設定] |           |
|           |   [進行中の対局があります（未終局時のみ）][進行中の対局へ]|           |
|           |   +------------------------+  +------------------------+ |           |
|           |   | ⚔️ 通常対局             |  | 🎓 コーチングモード     | |           |
|           |   | あなた vs AI キャラ    |  | あなた＋コーチvs将棋BOT| |           |
|           |   +------------------------+  +------------------------+ |           |
|           |   [前回の設定: サマリー][📜 直前を振り返る][同じ設定ですぐ開始→] |   |
|           |   ------------------------------------------------------ |           |
|           |   [直前の対局 / 直近の棋譜][外部 .kif] サマリー [対局履歴一覧を見る→]|  |
|           +---------------------------------------------------------+           |
|           | [Step 2: 相手 / コーチ選択（左右 2 カラム・主役立ち絵）] |           |
|           |   +-----------------+  [アリス][セバスチャン][かなで][カ][標準] |   |
|           |   |                 |  +----------------------------------+ |   |
|           |   |   主役立ち絵    |  | キャラ名・肩書き [ボイス試し聴き] | |   |
|           |   |   (270 × 360)   |  | 紹介文（カスタム時は要約＋       | |   |
|           |   | 肩書き・キャラ名|  | [カスタムキャラクターを編集…]）  | |   |
|           |   +-----------------+  +----------------------------------+ |   |
|           |   [← モードに戻る]              [次へ：手番・強さを選ぶ→]|           |
|           +---------------------------------------------------------+           |
|           | [Step 3: 手番・強さ・確認]                               |           |
|           |   [ ☗ 先手（あなた） ]       [ ☖ 後手（あなた） ]        |           |
|           |   [ 梅（初級） ] [ 竹（中級） ] [ 松（上級） ]           |           |
|           |   [ 控えめ ] [ 標準 ] [ 手厚い ]（コーチング時のみ）     |           |
|           |   [対局内容の確認: 最終サマリー帯]                       |           |
|           |   [MCP 未接続時の安心案内（未接続時のみ）]               |           |
|           |   [← 戻る]                      [対局／コーチング開始]   |           |
|           +---------------------------------------------------------+           |
|                                                                                 |
+---------------------------------------------------------------------------------+
| ステータスバー（通知・エラー表示）                                              |
+---------------------------------------------------------------------------------+
```

> **前回設定復元・即開始チップ契約**: アプリ起動時は `coaching_settings.json` の前回担当手番（`last_human_turn`）と初期スナップショットの対局モード（既定: 通常対局）を既定選択へ反映し、Step 1 の「同じ設定ですぐ開始」チップおよび Step 3 の最終サマリー帯へ `format_home_start_summary()` / `format_quick_start_chip_text()` の出力を表示する。キャラクター表示は常に `persona_selector` を単一情報源とし、対局開始確定時に `set_last_start_config()` で最新設定へ更新する。

### 2.2 対局画面（`game_view`：スリムヘッダー + 2 カラム約 58%:42% + 終局オーバーレイ）

```text
+---------------------------------------------------------------------------------+
| [← ホーム] [ロゴ] Shogi_MCP     [🔊] [音声設定] [●AI 接続済み] [新規対局] [投了] |
| [あなたの手番(先手)] 2手目 · あなた=先手 · 直前手 △3四歩(3三)    [強さ 梅|竹|松]  |
+---------------------------------------------+-----------------------------------+
|  [終局バナー: 終局時のみ上部表示]            | [●] キャラクター名 [表示 アイコン:中/文字:中▾] |
|  [📌 振り返りプレビュー中… [振り返りへ戻る]] | [あなたのコーチ] [標準：要所で解説…]|
|  [ちょっと待った！ / チャンス到来バナー]     | +-------------------------------+ |
|  [相手：竹 BOT（エンジン単体）][BOT 思考中]  | +-------------------------------+ |
|  +---------------------------------------+  | | 未接続案内バー(未接続時のみ)  | |
|  | [木目調駒台] [●] キャラ(後手): なし   |  | |                    [接続設定] | |
|  +---------------------------------------+  | +-------------------------------+ |
|  |     9   8   7   6   5   4   3   2   1 |  | +-------------------------------+ |
|  |   +---+---+---+---+---+---+---+---+---+  | [●] +---------------------+       |
|  |   | 香| 桂| 銀| 金| 王| 金| 銀| 桂| 香|一| |     | キャラ [△3四歩(3三)] 12:00|       |
|  |   |   | 飛|   |   |   |   |   | 角|   |二| |     | 3四歩と角道を開ける |       |
|  |   | 歩| 歩| 歩| 歩| 歩| 歩| 歩| 歩| 歩|三| |     +---------------------+       |
|  |   |   |   | ・|   |   | ・|   |   |   |四|       +-------------------------+ |
|  |   |   |   |   |   |   |   |   |   |   |五|       | あなた             12:01| |
|  |   |   |   | ・|   |   | ・|   |   |   |六|       | いい勝負にしましょう！   | |
|  |   | 歩| 歩| 歩| 歩| 歩| 歩| 歩| 歩| 歩|七|       +-------------------------+ |
|  |   |   | 角|   |   |   |   |   | 飛|   |八| +-------------------------------+ |
|  |   | 香| 桂| 銀| 金| 玉| 金| 銀| 桂| 香|九| | [相手の狙いは？][次に何を目指す？]|
|  |   +---+---+---+---+---+---+---+---+---+  | +-------------------------------+ |
|  +---------------------------------------+  | | AI / コーチへ入力...          | |
|  | [木目調駒台] あなた（先手）: [歩×2]    |  | | (3行相当・複数行入力)         | |
|  +---------------------------------------+  | |-------------------------------| |
|  |[💡ヒント○○○][↩待った][？狙い][✨おまかせ]| | | Shift+Enterで改行  [✈ 送信]  | |
|  |             [頻度 控えめ|標準|手厚い]  |  | +-------------------------------+ |
+---------------------------------------------+-----------------------------------+
  ※ コーチング専用要素（BOT 情報バー・ちょっと待った／チャンスバナー・盤面下アクションバー・
     コーチ頻度チップ・クイック質問チップ）は通常対局時はすべて非表示とする
| ステータスバー（エラー・終局・新規対局通知）                                      |
+---------------------------------------------------------------------------------+
  ※ 終局時は `game_view` 全面に半透明バックドロップ＋立ち絵横並び 2 カラムリザルトカードを重ねる
     - 通常対局: 左(墨色×金箔立ち絵・肩書き・キャラ名)／右(終局バッジ・勝敗見出し・終局理由・総手数・
       感想エリア〔応答待ちローディング or 感想本文＋読み上げボタン、「MCP 感想」バッジなし〕・
       [もう一度対局する] / [📜 この対局を振り返る] [📤 .kif 書き出し] / [閉じる] [ホームへ戻る])
     - コーチングモード: 左(同上)／右(コーチング終局バッジ・タッグ勝敗見出し＆サブ見出し・
       成長サマリ 3 点〔ヒント／ちょっと待った／1手おまかせ〕・コーチ総評エリア〔ハイブリッド応答＋読み上げ〕・
       「この対局で大事だった 3 局面」リスト〔クリックでプレビュー表示〕・
       [ヒント控えめで再戦] [次は「竹/松 BOT」に挑戦 →] / [📜 この対局を振り返る] [📤 .kif 書き出し] /
       [← 対局画面に戻る] [🏠 ホームに戻る])
```

---

## 3. 主要 UI コンポーネント・コントロール一覧

| 要素 | コンポーネント | 適用トークン / QSS プロパティ（正本: `theme.py`） | 備考 |
| :--- | :--- | :--- | :--- |
| ウィンドウ背景・画面スタック | `ShogiMainWindow` + `QStackedWidget` | `surface-window`, `text-primary` | 初期サイズ 1120×760、起動時は `HomeView` 表示 |
| スリムヘッダー（ホーム／対局） | `QFrame` + `QPushButton` + `QLabel` | `panelRole="slimHeader"`, `labelRole="appIcon" / "headerTitle" / "moveCount"`, `statusRole="human_turn" / "agent_wait" / "finished"`, `btnRole="ghost" / "secondary" / "danger" / "audioMute" / "historyHeader"`（`muted="true" / "false"`、`header-bg`, `header-border`, `status-error-*`）, `badgeRole="historyCount"`（`empty="true" / "false"`, `history-count-badge-*`） | ホーム画面は統一アプリアイコン画像（`load_app_icon_pixmap()`・新案 A 駒×吹き出し）＋タイトル＋`対局履歴`（SVG アイコン・件数バッジ付き）＋クイックミュート（SVG アイコン）＋「音声設定」＋バッジ。Step 1 中央見出し `hero_title_label` は高 DPI ブランドロゴ画像（`load_brand_logo_pixmap()`）を表示。対局画面は省スペース 2 段スリムヘッダー（上段: 左 `ホーム`〔SVG アイコン〕・統一アプリアイコン画像・アプリ名／右 クイックミュート・`音声設定`・`McpStatusBadge`・`新規対局`・`投了`、下段: 左 手番ピル＋経過手数・担当手番・日本語将棋表記の直前手〔0手目は非表示〕／右 `StrengthSelectorWidget(compact=True)`）で実 QSS 適用下の狭小画面（960px）でも全要素を見切れなく表示 |
| AI 強さレベル選択（ホーム＆対局ヘッダー） | `StrengthSelectorWidget` (`QFrame` + `QPushButton` + `QLabel`) | `panelRole="strengthSegment"`, `labelRole="strengthPrefix"`, `btnRole="strengthCard" / "strengthSeg"`（`selected="true" / "false"`、`accent-primary*`, `surface-elevated`, `surface-subtle`） | ホーム画面は特徴説明付き 3 枚カード（梅・竹・松）、対局ヘッダーは `強さ: [ 梅 | 竹 | 松 ]` の常時視認コンパクトセグメント。対局中でも 1 クリック非破壊切替・双方向同期・永続化 |
| 3 段階 AI 接続ステータスバッジ | `McpStatusBadge` (`QPushButton`) | `badgeRole="connected" / "waiting" / "error"`（`status-connected-*`, `status-waiting-*`, `status-error-*`） | クリックで `McpConnectionDialog` を開く。状態色丸ドットアイコン付きで「AI 接続済み（<name>）」／「AI 接続待ち」／「MCP 停止中」を表示（文字 `●` を廃止） |
| ホーム中央カード・ステッパー・接続バナー・即開始／直前サマリー統合カード・サマリー帯・安心案内 | `HomeView` (`QFrame` + `QStackedWidget` + `QLabel` + `QPushButton`) | `panelRole="homeCard" / "wizardStepper" / "activeGameStrip" / "quickStartChip" / "quickStartDivider" / "wizardSummaryBar" / "offlineNotice"`, `btnRole="wizardStep"`（`stepState="active" / "done" / "pending"`）, `labelRole="wizardStepConnector"`（`done="true" / "false"`）, `labelRole="heroTitle" / "heroSubtitle" / "activeGameStripText" / "quickStartCaption" / "quickStartSummary" / "latestMatchSummary" / "wizardSummaryTitle" / "wizardSummaryDetail" / "offlineNoticeText"`, `badgeRole="sourceKif"`, `statusCardRole="connected" / "waiting" / "error"`, `btnRole="quickStartChip" / "secondary" / "textLink"` | 接続済み時はバナーを 1 行コンパクト化し、未接続・停止時は詳細＋設定導線を表示。`quick_start_frame` 内に既存の「同じ設定ですぐ開始」（SVG 矢印）に加えて「直前を振り返る」（SVG アイコン）・直前対局／外部 `.kif` サマリー・`対局履歴一覧を見る`（SVG 矢印）を統合（4 状態切替対応）。到達済みステップはステッパーからクリック戻り可能、未到達ステップは disabled 表示。Step 3 のオフライン安心案内は未接続時のみモード別文言で表示 |
| モード2択大型カード・手番選択・頻度・開始／復帰ボタン | `HomeView`, `SupportFrequencySelectorWidget` (`QPushButton`, `QScrollArea`) | `scrollRole="homeScroll"`, `btnRole="modeCardLarge" / "turnCard" / "freqCard"`（`selected="true" / "false"`）, `labelRole="modeCardTitle" / "modeCardSubtitle"`（`selected="true" / "false"`）, `btnRole="primary"`, `btnRole="secondary"` | 通常対局とコーチングモードは優劣・推奨バッジなしの対等大型 2 択カードで、クリック時にモード確定して Step 2 へ自動遷移する。コーチング選択時のみ Step 3 にサポート頻度 3 枚カード（控えめ／標準／手厚い）を表示。未終局の進行中対局があるときのみ Step 1 上部に復帰ストリップと「進行中の対局に戻る」を表示 |
| キャラクター選択セクション | `PersonaSelectorWidget` (`QPushButton`, `QStackedWidget`, `QLineEdit`, `QPlainTextEdit`, `QComboBox`, `QSlider`) | `btnRole="personaCard" / "personaGalleryCard"`（`selected="true" / "false"`）, `btnRole="ghost"`（「ボイス試し聴き」／「試し聴き」）, `panelRole="personaDetail"`, `labelRole="personaName" / "personaSubtitle" / "personaProfile" / "personaGalleryName" / "personaGalleryTagline" / "cardCaption"`, `persona-card-*`, `persona-avatar-ring`, `persona-placeholder-*` | 5 択カード（短縮名: アリス／セバスチャン／かなで／カスタム／標準、選択時は枠線 2px 化に伴うパディング補正で外形サイズ維持）＋詳細パネル（フルネーム: アリス・白鷺／セバスチャン・桐生／如月 かなで・肩書き・大正ロマン和洋折衷の立ち絵・紹介文）。内部プロンプトや「プリセット」文言は非表示。既定モード（`gallery=False`）のカスタム時は埋め込み編集 UI を表示し、ギャラリーモード（`gallery=True`）時は大きめの丸形アイコン・一言肩書き付き 5 択カード＋通常キャラ「ボイス試し聴き」＋カスタム要約カード（「カスタムキャラクターを編集…」ボタンから `CustomPersonaDialog` を起動）を表示 |
| レスポンシブ 2 カラム対局本体 | `board_column` + `ChatPanel` (`QHBoxLayout`, 比率 58:42) | `panelRole="resultBanner"`, `labelRole="bannerText"` | 左約 58%（終局バナー・上下駒台・stretch=1 の盤面）、右約 42%（フルハイト対話チャット）。最大化時も比率・盤面拡大・駒台幅整列を維持 |
| レスポンシブ将棋盤・五角形駒・相手軌跡・コーチングオーバーレイ | `ShogiBoardWidget` + `piece_renderer` | `panelRole="boardFrame"`, `board-frame*`, `board-surface*`, `board-grid-border`, `board-coord-text`, `board-cell-*`, `board-cell-opponent-trail*`, `piece-*`, `accent-warning`, `overlay-offense*`, `overlay-defense*`, `overlay-danger*`, `overlay-chance*`, `overlay-outline`, `overlay-preview-border` | `QPainter` によるアスペクト比維持・中央拡大描画、4 箇所の星、段筋座標反転追従、五角形黄楊風駒、人間直前手アンバー・相手手（BOT／通常対局 AI 双方）の全経路薄い赤背景軌跡（案 1）・合法手ガイドに加え、コーチング用マス強調枠・攻め(青)/守り(緑)候補矢印・赤点線矢印（行き先のみ・固定原因ラベル非描画）・振り返り用読み取り専用プレビュー（入力完全遮断）を描画 |
| コーチング相手 BOT バー・警告／好機バナー・プレビュー復帰バー・盤面下アクションバー | `BotOpponentBar`, `BlunderBannerWidget`, `ChanceBannerWidget`, `PreviewReturnBar`, `CoachingActionBar`, `SupportFrequencySelectorWidget` | `panelRole="botStatusBar" / "blunderBanner" / "chanceBanner" / "previewReturnBar" / "coachingActionBar" / "coachingHintSummary" / "freqSegment"`, `labelRole="botStatusTitle" / "botThinkingBadge" / "blunderTitle" / "blunderDetail" / "chanceTitle" / "chanceDetail" / "previewReturnTitle" / "previewReturnDetail" / "coachingHintText"`, `btnRole="coachingAction" / "freqSeg" / "primary" / "secondary"`, `statusRole="blunder_hold"`, `coaching-*`, `banner-blunder-*`, `banner-chance-*`, `accent-primary-soft`, `status-connected-*` | コーチングモード時のみ表示。上部相手 BOT 情報＋思考中インジケータ、終局 3 局面プレビュー中のみ表示される「振り返りプレビュー中（読み取り専用）」（`pin.svg` アイコン）復帰バー（「振り返りへ戻る」ボタン）、非ブロッキングな「ちょっと待った！」（`warning.svg`・`やり直す`〔`undo.svg`〕/`そのまま指す`・固定原因ラベルなし）および「チャンス到来！」（`sparkle.svg`）バナー、盤面下アクションバー（段階ヒント `ヒント ○○○`→`方針 ●○○`→`駒 ●●○`→`矢印 ●●●`〔`hint.svg` 付き・Lv 表記なし〕・`待った`〔`undo.svg`〕・`？ 相手の狙いは`・`1手おまかせ`〔`sparkle.svg`〕・頻度セグメント・マスク済みヒント要約）を提供 |
| 木目調駒台・持ち駒 | `CapturedPiecesWidget` (`HandPieceButton`) | `panelRole="komadai"`, `labelRole="komadaiTitle" / "komadaiMuted"`, `btnRole="handPiece" / "komadaiAvatar"`, `selected="true" / "false"`, `komadai-*`, `hand-btn-*`, `hand-badge-*`, `piece-*`, `persona-avatar-ring-hover`, `expression-*` | 盤面幅に合わせて左右マージンで中央整列。ミニ五角形駒アイコン＋2 枚以上の枚数バッジ（`×2` 等）。通常対局時の相手側には選択中キャラクター名と最新 AI 表情へ同期するクリック可能なミニ丸形アイコン（`20px` 固定、未発言・新規対局時は `normal`、`komadai-border` 基準の顔寄りズーム＋感情リング枠色のみ・バッジなし）を表示（コーチングモード時は相手 BOT 表示のため非表示・`accessibleName` クリア）。自分側は自手番のみ操作有効 |
| 吹き出し対話チャットパネル・1行システムログ・丸形アイコン・表情連動・表示設定ポップアップ・一体型コンポーザー・コーチ頻度チップ＆クイック質問チップ | `ChatPanel` (`ChatBubbleCard`, `ChatSystemLogRow`, `ChatAvatarSize`, `ChatFontSize`, `ChatInputEdit`, `_ChatDisplayPopover`) | `panelRole="chatPanel" / "chatGuideBar" / "chatDisplayPopover" / "avatarSizeSegment" / "fontSizeSegment" / "chatComposer" / "chatComposerDivider" / "chatSystemLog"`, `focused="true" / "false"`, `open="true" / "false"`, `avatarSize="small" / "medium" / "large"`, `scrollRole="chatList"`, `bubbleRole="human" / "agent"`（`chat-human-*`, `chat-agent-*`）, `labelRole="bubbleSenderHuman" / "bubbleSenderAgent" / "bubbleTime" / "bubbleBody" / "chatSystemUndo" / "chatSystemBlunder" / "chatSystemProxy" / "composerHint" / "coachRoleCaption" / "popoverSectionTitle" / "popoverValueHint"`（`chat-system-*`）, `badgeRole="moveTag" / "coachFreqChip"`, `btnRole="personaHeaderChip" / "personaAvatar" / "displaySettings" / "avatarSizeOption" / "fontSizeOption" / "guideAction" / "chatSend" / "quickChip"`, `selected="true" / "false"`, `QPlainTextEdit[inputRole="chatInput"]` | 右カラム全体へ配置（棋譜タブなし）。ヘッダー左上に最新 AI 表情へ連動するクリック可能丸形アイコン（26px 固定、未発言・新規対局時は `normal`、顔寄りズーム＋感情リング枠色＋極簡和風バッジ適用）＋キャラ名チップ（長名時は省略表示）、右上に「表示」ポップアップボタン（`表示 アイコン:中/文字:中 ▾`、「アイコン」表記を使用）を配置し、押下で開く軽量ポップアップカード内に「アイコンサイズ（小 36px / 中 52px〔既定〕 / 大 72px）」と「文字サイズ（小 13px / 中 15px〔既定〕 / 大 17px / 特大 20px）」を格納（いずれも `QSettings` で永続化）。AI 発言吹き出しの左横に現在アイコンサイズ（ボタン 40 / 56 / 76px）のクリック可能丸形アイコンを各発言固有の表情（`message.expression`、顔寄りズーム＋感情リング枠色＋極簡和風バッジ適用）で固定表示・上揃え配置（後続発言・サイズ変更・キャラ切替時も各過去吹き出しの表情・枠色・バッジを保持）。コーチングモード時は上部に「あなたのコーチ」＋サポート頻度概要チップ（`coachFreqChip`）、入力欄直上にクイック質問チップを表示。通常「待った」・「ちょっと待った！」やり直し・「1手おまかせ」は案 C の背景なし 1 行区切りログ（`ChatSystemLogRow`）で表示し、表情履歴へ影響しない |
| 王手カットインオーバーレイ | `CheckCutInOverlay` (`QWidget` / `QPainter`) | `cutin-band-bg`, `cutin-band-washi`, `cutin-band-edge`, `cutin-gold`, `cutin-gold-bright`, `cutin-text`, `cutin-text-sub`, `cutin-text-shadow`, `cutin-ink-splash`, `cutin-vermilion`, `cutin-vermilion-light` | `game_view` の子ウィジェット（`WA_TransparentForMouseEvents=True`・`NoFocus`）として全面リサイズ追従。案 B「和紙巻物・墨筆一閃型」で墨色和紙水平帯＋上下金箔細枠＋立ち絵上半身〜目元トリミング（欠損時は和風円形枠＋駒モチーフ）＋毛筆風「王手」＋墨飛沫＋朱印落款（AI「将」／人間「王」）を約 1.15 秒アニメーション表示 |
| 終局リザルトオーバーレイ | `GameOverOverlay` (`QWidget` + `QFrame` + `QStackedWidget` + `QScrollArea`) | `surface-overlay`（`QPainter` 半透明暗幕）, `panelRole="overlayCardRich" / "overlayPortrait" / "overlayMeta" / "overlayStatsCard" / "overlayCommentCard"`, `scrollRole="overlayCommentScroll"`, `badgeRole="gameOver"`, `labelRole="overlayTitle" / "overlaySubtitle" / "overlayTagSubtitle" / "overlayStatCaption" / "overlayStatValue" / "overlaySectionHeading" / "overlayPortraitSubtitle" / "overlayPortraitName" / "overlayCommentText" / "overlayWaitingText" / "overlayWaitingHint" / "overlayLoadingDot"`（`active="true" / "false"`）, `btnRole="primary" / "secondary" / "overlayVoice" / "reviewHighlightCard"`（`playing="true" / "false"`） | `game_view` の子ウィジェットとして全面リサイズ追従。立ち絵横並び 2 カラム構成（左: 墨色×金箔パネル＋`PersonaAssetLoader.load_result_portrait_pixmap` による勝敗区分別〔`agent_win` / `human_win` / `draw`〕スチル差し替え表示〔未配置・破損時は確定済み通常立ち絵→エンブレム SVG／和風駒モチーフへ安全フォールバック〕＋肩書き＋名前）。右は通常対局時（終局バッジ・勝敗見出し・終局理由・総手数・感想エリア・3 操作ボタン）、コーチングモード時（タッグ勝敗見出し＆サブ見出し・成長サマリ 3 点・コーチ総評エリア・「この対局で大事だった 3 局面」リスト〔最大 3 件、0 件時は控えめ案内文〕・4 操作ボタン）。両モードとも「この対局を振り返る」「.kif 書き出し」（SVG アイコン付き）を追加し、「MCP 感想」バッジなし・ローディング中も全ボタン常時有効 |
| 対局履歴一覧画面 | `HistoryView` (`QWidget` + `HistoryRowWidget`) | `panelRole="slimHeader" / "reviewToolbar" / "filterSegmentGroup" / "historyRow" / "card"`, `btnRole="filterSegment"`, `inputRole="search"`, `badgeRole="historyCount" / "latestMatch" / "sourceKif" / "historyResultWin" / "historyResultLoss" / "historyResultNeutral"`, `scrollRole="historyList"` | ヘッダー（`ホーム`〔SVG 矢印〕・件数バッジ・`.kif を読み込む`〔SVG アイコン〕）、勝敗／種別セグメント切替フィルタ＋検索＋絞り込み中のみ表示の `クリア`〔SVG アイコン〕、一覧行（直前バッジ・外部 `.kif` タグ・`振り返る`・`.kif`・確認付き `削除`）、0 件／一致なし空状態カード |
| 棋譜振り返り画面・準備モーダル・まとめカルテ | `ReviewView`, `ReviewSetupDialog`, `ReviewSummaryDialog` | `panelRole="reviewToolbar" / "reviewPlaybackBar" / "reviewCompareActual" / "reviewCompareBest" / "reviewAnalysisNote" / "reviewNoteDivider" / "reviewSpeechBubble" / "reviewAdvisorPopover" / "reviewCommentaryCard" / "reviewSummaryCard" / "reviewSummaryFocus"`, `btnRole="reviewChip" / "reviewFilterTab" / "reviewScrollNav" / "reviewAdvisorOption" / "reviewQuestionChip" / "playbackControl" / "reviewToggle"`, `labelRole="reviewExprTag"`, `tabRole="reviewRight"`, `listRole="reviewMoveList"`, `progressRole="reviewAnalysis"`, `inputRole="reviewQuestion"`, `scrollRole="reviewChipsScroll" / "reviewSummaryScroll"`, `QLabel[reviewBadge="good" / "natural" / "dubious" / "blunder"]` | 振り返り開始前モーダル（案 B: `ReviewSetupDialog` でアドバイザーと先手/後手視点を確定しセッション中固定）・読み取り専用盤面・比較矢印（実戦手赤点線／おすすめ手青実線）・反転連動持ち駒・再生バー・解析進捗バー・種別ミニフィルタ＋横スクロール全件見直しチップ（`?`/`??`/`!`、12 件上限なし）・`アドバイス`（`hint.svg` タブアイコン、上段「解析メモ」〔`settings_note.svg`〕枠に定型解説・読み筋・オフライン質問応答を集約、下段はキャラアバタークリックで説明ダイアログ表示＋診断連動表情タグ＋会話専用吹き出し＋読み上げボタンなし・返信時 1 回自動読み上げ・文字サイズ `ChatFontSize` 連動）／`棋譜` タブ（`clipboard.svg`）・定型／自由質問（`get_review_context` 連携）・まとめカルテ（最大 3 局面・好手・次の対局方針・該当手ジャンプ・コピー） |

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
- **新規対局ダイアログ（`NewGameDialog`, `dialogRole="modal"`）**:
  - 対局画面の「新規対局」ボタン押下時に表示。人間の担当手番を選択するラジオボタン（先手／後手）、コンパクト構成のキャラクター選択ウィジェット（`PersonaSelectorWidget(compact=True)`）、AI の強さコンパクトセレクタ（`StrengthSelectorWidget(compact=True)`）、`btnRole="primary"`「対局開始」、`btnRole="secondary"`「キャンセル」を配置。
- **丸形アイコントリミングダイアログ（`AvatarCropDialog`, `dialogRole="modal"`）**:
  - カスタムキャラクターの「立ち絵画像を選択…」直後または「アイコン位置を調整」押下時に表示。左カラムに `AvatarCropCanvas`（`crop-canvas-bg`, `surface-overlay` 半透明マスク, `crop-guide-ring` 円枠）と拡大率スライダー（`1.00x〜3.00x`）・「リセット」ボタン、右カラムに `panelRole="personaPreviewBox"`（ホーム 64px / チャット 36px のリアルタイム仕上がり丸形プレビュー）、フッターに「キャンセル」「この位置で決定」を配置。
- **カスタムキャラクター編集ダイアログ（`CustomPersonaDialog`, `dialogRole="modal"`）**:
  - `PersonaSelectorWidget(gallery=True)` でカスタム選択時の「カスタムキャラクターを編集…」ボタン押下時に表示。`panelRole="customPersonaSection"` 内に、左カラム（立ち絵・丸形アイコンプレビュー、「立ち絵画像を選択…」→ `AvatarCropDialog` 自動起動、「アイコン位置を調整」、対応形式案内 `labelRole="customPersonaHint"`）と右カラム（キャラクター名、紹介文、日本語 5 ボイス選択コンボ、「試し聴き」ボタン〔`voice_preview_requested` シグナル〕、話速スライダー `0.60x〜1.60x`、エラー表示 `statusSubtextRole="error"`）、フッターに「キャンセル」「保存」を配置。
  - キャンセル時は元の `PersonaSettings` およびディスク上の既存画像を一切破壊せず、保存時のみ反映・永続化する（`defer_store_writes=True` 時はメモリ上にステージングして呼び出し側確定時に保存）。UI 上に「プリセット」文言・LLM 向け内部プロンプトを表示しない。
- **閲覧専用キャラクタープロフィールモーダル（`PersonaProfileDialog`, `dialogRole="modal"`）**:
  - チャット上部ヘッダーのキャラチップ・AI 吹き出し左横の丸形アイコン・相手駒台のミニ丸形アイコンをクリックした際に非ブロッキング（ウィンドウモーダル）で表示。
  - 和モダン 2 カラム構成：左カラムに `panelRole="personaProfileStanding"`（220×294 の立ち絵表示）、右カラムに `labelRole="personaProfileTitle"`（キャラクター名）・`labelRole="personaSubtitle"`（一言肩書き、空時は非表示）・`scrollRole="personaProfileScroll"`（スクロール対応のキャラクター紹介文）、フッターに `btnRole="primary"`「閉じる」ボタンのみを配置。
  - 「プリセット」文言・LLM 向け内部プロンプト・キャラクター切替や編集コントロールは一切配置しない。
- **音声・演出設定モーダル（`AudioSettingsDialog`, `dialogRole="modal"`）**:
  - ホーム画面・対局画面ヘッダーの「音声設定」ボタンから非ブロッキング（ウィンドウモーダル）で表示。
  - 上段カード（`panelRole="audioSection"`）に BGM・効果音 (SE)・キャラボイスの 3 チャンネル個別音量スライダー（0〜100%）・現在値ラベル（`labelRole="volumeValue"`）・ミュート `QCheckBox` を配置。下段カードに「キャラボイス読み上げを有効にする」「王手カットイン演出を有効にする」`QCheckBox` を配置（読み上げ OFF 時はボイス用スライダー・ミュートを無効化）。
  - フッターに `btnRole="secondary"`「既定値に戻す」および `btnRole="primary"`「閉じる」を配置し、全操作を即時反映＋ローカル永続化（`audio_settings.json`）する。
- **`.kif` 読込／書出共通モーダル（`KifIoDialog`, `dialogRole="modal"`）**:
  - **読込モード（`mode="import"`）**: `KifDropZone`（`panelRole="kifDropZone"`, `dragActive="true" / "false"`）によるドラッグ＆ドロップおよびファイル選択ボタン、`panelRole="kifPreviewCard"`（ファイル名・文字コードバッジ `badgeRole="kifEncoding"`・手合割／手数／終局・対局者・合法手検証合格ラベル `labelRole="kifSuccessText"`）、異常時の `panelRole="kifErrorCard"` / `labelRole="kifErrorText"`、アドバイス対象（先手／後手）ラジオ選択、「キャンセル」「履歴に追加のみ」「追加してすぐ振り返る →」を配置。
  - **書出モード（`mode="export"`）**: 文字コード（UTF-8 推奨 / Shift-JIS）ラジオ選択・振り返りコメント行（`*`）出力チェックボックス・内容抜粋プレビュー（読み取り専用 `QPlainTextEdit`）・エラーカード（`panelRole="kifErrorCard"`）・「キャンセル」「保存先を選んで書き出す…」を配置。
- **振り返り準備モーダル（`ReviewSetupDialog`）**:
  - ホーム画面「📜 直前を振り返る」・対局履歴一覧「振り返る」・`.kif` 読込モーダル「追加してすぐ振り返る →」・終局オーバーレイ「📜 この対局を振り返る」押下時にモーダル表示（タイトル「振り返りの準備」、対象対局名・手数サマリー表示）。
  - アドバイザー選択ボタン群（同梱 3 種・設定済みカスタム・標準：`btnRole="reviewAdvisorOption"`, 丸形アイコン＋短縮名＋一言肩書き）および視点（診断対象手番：先手視点／後手視点）セグメント群（`panelRole="filterSegmentGroup"`, `btnRole="filterSegment"`, `selected="true" / "false"`）を配置し、フッターに「キャンセル」および選択キャラ連動の開始ボタン（例: `「アリスと振り返る」`／標準時は `「振り返りを開始」`）を配置する。キャンセル時は振り返り画面へ遷移せず元画面を維持し、確定時はセッション中アドバイザーと視点を固定する。
- **確認ダイアログ（`QMessageBox.question`）**:
  - 対局途中での新規対局破棄確認（ホーム画面・対局画面共通）および投了確認に使用（既定フォーカスは `No`）。

---

## 5. 状態別 UI 振る舞い

### 5.1 対局状態別（対局画面）

| 画面状態 | ステータスバッジ | 盤面・自分持ち駒 | 投了ボタン | 終局オーバーレイ / バナー | 対話チャット |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 人間の手番 | `human_turn`（あなたの手番） | 選択・合法手ドット／リングガイド・着手可 | 有効 | 非表示 | 送受信可（選択維持） |
| エージェント応答待ち / BOT 思考中 | `agent_wait`（エージェント応答待ち... / {強さ} BOT 思考中...） | 盤面クリック拒否・持ち駒ボタン無効化 | 有効 | 非表示 | 送受信可 |
| 大悪手保留中（コーチング） | `blunder_hold`（ちょっと待った！確認待ち） | 盤面クリック拒否・赤点線矢印＆行き先強調表示・持ち駒無効化 | 有効 | 「⚠️ ちょっと待った！」バナー表示 | 送受信可 |
| 振り返りプレビュー表示中 | 現在対局状態を維持（終局時は `finished`） | 対象手数の盤面＋上下持ち駒を読み取り専用同期・盤面／持ち駒／アクションバー入力完全遮断（終局状態不変） | 終局済みは無効 | オーバーレイ一時非表示＋上部 `PreviewReturnBar`（「振り返りへ戻る」ボタン）表示 | 送受信可 |
| 終局 | `finished`（終局） | 盤面クリック拒否・持ち駒ボタン無効化 | 無効 | リザルトオーバーレイ初回表示＋バナー表示（「閉じる」後のチャット受信で再表示しない） | 送受信可 |

### 5.2 MCP / AI 接続状態別（ホーム・対局ヘッダー・チャット案内バー・モーダル共通）

| 接続状態 | バッジ (`badgeRole`) | ホーム画面バナー (`statusCardRole`) | チャット未接続案内バー | モーダル左カード（MCP サーバ） | モーダル右カード（AI エージェント） |
| :--- | :--- | :--- | :--- | :--- | :--- |
| AI 接続済み | `connected` (`● AI 接続済み (<name>)`) | `connected`（接続済み・対局準備 OK ✓） | 非表示（接続時自動消去） | `connected`（稼働中 `host:port`） | `connected`（クライアント名・セッション数・最終通信時刻） |
| AI 接続待ち | `waiting` (`● AI 接続待ち`) | `waiting`（接続待ち案内＋「接続設定を開く」） | 表示（案内文＋「接続設定」） | `connected`（稼働中 `host:port`） | `waiting`（未接続・待機中） |
| MCP 停止中 | `error` (`● MCP 停止中`) | `error`（停止メッセージ＋エラー確認導線） | 非表示（ヘッダー赤バッジで案内） | `error`（停止中・エラー内容） | `error`（未接続・待機不可） |

---

## 6. インタラクション・画面固有トリガー

- **画面遷移・3 ステップ・ウィザード操作・カスタム丸形トリミング（`HomeView` / `PersonaSelectorWidget` / `CustomPersonaDialog` / `AvatarCropDialog` ⇄ `game_view`）**: アプリ起動時・対局画面の「← ホーム」押下時・終局オーバーレイの「ホームへ戻る」押下時は `HomeView` の Step 1 を表示する。Step 1 で対等な大型 2 択モードカードを押すと Step 2（ギャラリー構成の相手／コーチ選択・ボイス試し聴き・`CustomPersonaDialog` 編集）へ自動遷移し、「次へ：手番・強さを選ぶ →」で Step 3（手番・強さ・コーチング時のみサポート頻度・最終サマリー帯・未接続時安心案内）へ進む。上部ステッパーまたは「← 戻る」で到達済みステップへ戻りつつ選択状態を保持できる。Step 1 の「同じ設定ですぐ開始」ボタンは前回設定のまま 1 クリックで開始要求を発火し、進行中対局がある場合は破棄確認ダイアログを経由する（キャンセル時は進行中対局および前回設定を非破壊）。未終局時は Step 1 の復帰ストリップ「進行中の対局に戻る」から元の局面へ復帰できる。
- **AI 強さレベル切替（`StrengthSelectorWidget`）**: ホーム画面の 3 枚カードまたは対局画面スリムヘッダーのコンパクト 3 段セグメント（梅・竹・松）を 1 クリックすると、盤面・持ち駒・手番・対話履歴を一切破壊せず現在設定のみ即時更新・永続化し、ホーム／対局ヘッダー／MCP 応答へ同期反映する（`CN-PLAY-008`, `CN-PLAY-INV-004`）。
- **終局リザルトオーバーレイ操作（`GameOverOverlay` / `PreviewReturnBar`）**: 終局遷移時に自動表示され、暗幕クリックの背面貫通を遮断する。AI 接続時は応答待ちローディング（20 秒タイムアウト付き）→感想／総評到着で本文差し替え・チャット記録・1 回読み上げ、AI 未接続／停止時またはタイムアウト時はモード別・キャラ別定型感想／タッグ総評へフォールバック＋終局 SE 後 700ms 遅延読み上げを行う。感想エリアの「読み上げ」ボタンで再生／停止を切り替えられる（文分割先行合成のチャンク間ギャップで表示をチラつかせない）。通常対局時は「もう一度対局する」で新規対局ダイアログを開き確定時に再戦開始・自動非表示（キャンセル時は維持）、「閉じる」または `Escape` で閉じて背面の終局盤面・チャットを確認可能（以後 AI 感想が届いても再表示しない）、「ホームへ戻る」でタイマー・音声を停止しオーバーレイを閉じてホーム画面へ遷移する。コーチングモード時は「この対局で大事だった 3 局面」カード押下でオーバーレイを一時非表示にして該当手数の盤面＋上下持ち駒を読み取り専用プレビュー表示し、上部の `PreviewReturnBar`「振り返りへ戻る」から総評状態を保持したまま終局オーバーレイへ即復帰できる。「ヒント控えめで再戦」で同 BOT 強さ・サポート頻度 `控えめ` にて即時再戦、「次は「竹/松 BOT」に挑戦 →」（松時は「もう一度「松 BOT（上級）」に挑戦 →」）で次段階 BOT へステップアップ再戦、「← 対局画面に戻る」でプレビュー解除のうえ対局画面確認、「🏠 ホームに戻る」でプレビュー・音声・タイマーをすべて安全解放してホーム画面へ復帰する。
- **MCP 接続モーダル起動・コピー**: ホーム画面・対局画面の右上 `McpStatusBadge`、ホームバナーのボタン、またはチャット未接続案内バーの「接続設定」ボタン押下で `McpConnectionDialog` を開き、URL・`stdio` コマンドの「コピー」押下でクリップボードへ格納しフィードバックを表示する（次回再オープン時にフィードバックをクリア）。
- **盤面マウス操作（`mousePressEvent` / `mouseMoveEvent`）**: クリック座標を `square_at()` で将棋座標へ変換する。自駒クリックで選択強調および合法移動先ドット／捕獲リングを表示、再クリックまたは盤外クリックで解除、合法手マスクリックで着手確定（必要時 `PromotionDialog`）。ホバー中は操作可能マス上でポインタカーソルへ変化し、選択中マス上でも専用ホバートークンで視認性を維持する。
- **持ち駒クリック（`HandPieceButton`）**: ミニ五角形駒ボタン選択で `piece_selected` 発火 → 盤面の合法打ち先をドットガイド表示。盤面クリックで打ち着手確定・`selection_cleared` により持ち駒選択解除。
- **チャット送信・表示設定ポップアップ（アイコンサイズ／文字サイズ切替）・プロフィール閲覧**: 複数行一体型コンポーザー上で `Enter`（修飾キーなし・IME 変換確定時を除く）または紙飛行機アイコン付き「送信」ピルボタン押下で送信し、`Shift+Enter` で改行を挿入する。空文字・空白・改行のみの入力は送信抑止。入力欄フォーカス中はコンポーザーカードの枠線を強調する。送信成功時に入力欄をクリアし、吹き出しカード追記後に最下部へ自動スクロールする。ヘッダー右上の「表示」ポップアップボタン押下で軽量ポップアップカードを開閉し、内部の「アイコンサイズ（小 36px / 中 52px / 大 72px）」および「文字サイズ（小 / 中 / 大 / 特大）」セグメント押下で既存・新規の AI 吹き出しアイコンサイズ・バブル最大幅・文字サイズ・入力欄高さを即時更新し、`QSettings` へ永続化する（ヘッダー左上 26px および相手駒台 20px のミニアイコンは省スペースのため固定）。チャットヘッダー・AI 吹き出し左横・相手駒台の丸形アイコン押下で閲覧専用 `PersonaProfileDialog` を開き、対局中いつでも盤面・手番・自動応答を妨害せずに立ち絵と紹介文を確認できる。
- **音声設定・クイックミュート・BGM/SE・ボイス読み上げ・王手カットイン連動**: ホーム／対局ヘッダーのクイックミュートボタン（`btnRole="audioMute"`）押下で BGM・SE・ボイスを一括消音／個別ミュート状態を保持した解除に切り替え、「音声設定」ボタンから `AudioSettingsDialog` を開いて各チャンネル音量・ミュート・読み上げ／カットイン ON/OFF を即時反映・永続化する。画面遷移・モード（ホーム／対局履歴一覧: `bgm_home.ogg` / 棋譜振り返り画面: `bgm_review.ogg` / 通常対局: `bgm_match_normal.ogg` / コーチングモード: `bgm_match_coaching.ogg`）・着手・駒取り・打ち・成り・王手・対局開始・終局・AI チャット受信に合わせて `AudioManager` の BGM/SE を自動再生し、アプリ起動描画後に `VoiceController.warmup()` を非ブロッキング実行したうえで、対局画面表示中の AI 発言受信時は文分割先行合成による `VoiceController` 非ブロッキング順次再生（重複抑止・試し聴き連動・`QBuffer` メモリ再生・終局／新規対局／ホーム復帰時キャンセル・終了時停止）を行う。未終局かつ対局画面表示中の王手発生時（`cutin_enabled=True`）は `se_check.wav` と同期して `CheckCutInOverlay`（クリック透過・連続王手割り込みリスタート・終局時抑止）を約 1.15 秒間表示する。
- **対局履歴一覧画面（`HistoryView`）**: 振り返り画面との往復時に勝敗・種別フィルタ、検索文字列、および縦スクロール位置を維持する。削除操作は確認ダイアログ経由でのみ実行し、0 件時とフィルタ一致 0 件時で空状態カードを出し分ける。
- **棋譜振り返り画面（`ReviewView`）とまとめカルテ（`ReviewSummaryDialog`）**: 左上戻り先ボタンは呼び出し元（`ReviewReturnTarget`）に応じて `← ホームへ戻る` / `← 対局履歴へ戻る` / `← 終局画面へ戻る` へ自動切替する。解析進捗バー表示中も算出済み局面の途中閲覧・中断・再解析が可能。再生バー操作に加え `←`/`→`/`Home`/`End` キー（自由質問入力欄フォーカス時は無効）で手数を移動でき、比較矢印 ON 時は着手直前局面、OFF 時は着手後局面を読み取り専用表示する。まとめカルテから該当手数へのジャンプおよびまとめテキストコピーが行える（内部 UI は `review_widgets.py`・`review_advice_panel.py` へ分割されており、画面挙動・レイアウト・遷移仕様は不変）。
- **コーチングモード操作トリガー（`CoachingActionBar` / `BlunderBannerWidget` / `ChatPanel`）**: 盤面下の `💡 ヒント` ボタン押下で `ヒント ○○○` → `方針 ●○○` → `駒 ●●○` → `矢印 ●●●` → `ヒント ○○○` を非ブロッキング循環し、段階に応じたヒント要約・盤面強調・攻め(青)/守り(緑)矢印を更新する。`↩ 待った` で人間の直前手番へ巻き戻し、`？ 相手の狙いは` およびクイック質問チップ「相手の狙いは？」で直前 BOT 手の事実データを添えてコーチへ質問を送り、その他チップでチャット送信を行う。`✨ 1手おまかせ` は推奨手を非ブロッキング代理着手して BOT 応手へ進める。大悪手保留時は非ブロッキングの「⚠️ ちょっと待った！」バナーから `↩ やり直す` または `そのまま指す` を選択でき、サポート頻度セグメントの切替は盤面・手番・チャットを破壊せず即時反映・永続化する。
