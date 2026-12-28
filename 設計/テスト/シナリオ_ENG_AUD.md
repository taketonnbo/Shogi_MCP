# システムテストシナリオ: ENG / AUD

- **対応する原典（Canon）**:
  - [自作将棋エンジン](../原典/機能要件/04_自作将棋エンジン.md)（`CN-ENG-001`〜`007`、`CN-ENG-INV-001`〜`005`）
  - [音声・演出](../原典/機能要件/05_音声・演出.md)（`CN-AUD-001`〜`006`、`CN-AUD-INV-001`〜`004`）

---

## 1. 自作将棋エンジン（`ENG`）

### ST-ENG-001: 同梱 `shogi-mcp-engine.exe` 単体起動・標準 USI 応答
- **対象要件 ID**: `CN-ENG-001`, `CN-ENG-INV-003`
- **種別**: 正常 / **優先度**: P0 / **検証方法**: 自動参照（`engine/tests/usi_cli.rs`） + インストーラー検証
- **前提条件**: ビルド済みまたはインストーラー導入済みの `shogi-mcp-engine.exe`。
- **操作手順**:
  1. エンジン単体バイナリを起動し、標準入力から `usi` → `isready` → `usinewgame` → `position startpos moves 7g7f 3c3d` → `go movetime 300` → `quit` を順に送信する。
- **期待結果**:
  - `id name` / `id author` / 対応オプション・`usiok`・`readyok`・`info ...`・合法な `bestmove` を返し、exit 0 で正常終了する。
  - 外部ランタイム・GPL ライブラリ・ネットワーク接続・GPU を一切必要としない。
- **結果 / 証跡**: `未実施`

### ST-ENG-002: 梅・竹・松 3 段階の強さ／探索深さ／揺らぎ差異
- **対象要件 ID**: `CN-ENG-002`
- **種別**: 正常 / **優先度**: P1 / **検証方法**: 自動参照（`engine/tests/level_benchmark.rs`）
- **前提条件**: 自作 Rust エンジンテスト環境（`engine/`）。
- **操作手順**:
  1. `cargo test --test level_benchmark` を実行し、梅（`max_depth=2`, `max_nodes=800`, `noise_cp=240`, `use_book=false`）・竹（`max_depth=4`, `max_nodes=18000`, `noise_cp=30`, `use_book=true`）・松（`max_depth=12`, `max_nodes=300000`, `noise_cp=0`, `use_book=true`）の各プロファイルを検証する。
- **期待結果**:
  - 探索深さ・戦術精度・自己対局勝率が `梅 < 竹 < 松` の順で単調に向上する。
- **結果 / 証跡**: `未実施`

### ST-ENG-003: MultiPV 候補手・評価値・読み筋（PV）返却
- **対象要件 ID**: `CN-ENG-003`
- **種別**: 正常 / **優先度**: P0 / **検証方法**: 自動参照（`engine/tests/search_tests.rs`, `engine/tests/usi_cli.rs`）
- **前提条件**: 平手初期局面および合法手が 2 手しかない終盤局面。
- **操作手順**:
  1. 初期局面で `MultiPV = 3` を指定して探索する。
  2. 合法手 2 手の局面で `MultiPV = 5` を指定して探索する。
- **期待結果**:
  - 初期局面では重複のない上位 3 候補の USI 手・評価値・PV が順位付きで返却される。
  - 合法手数より多い `MultiPV` 要求でも、実在する合法手数分（2 件）のみが重複なく返却される。
- **結果 / 証跡**: `未実施`

### ST-ENG-004: 省リソース上限（時間・ノード・メモリ・スレッド）と `stop` 中断
- **対象要件 ID**: `CN-ENG-004`, `CN-APP-006`
- **種別**: 境界 / **優先度**: P0 / **検証方法**: 自動参照（`engine/tests/search_tests.rs`, `engine/tests/usi_cli.rs`）
- **前提条件**: 複雑中盤局面。
- **操作手順**:
  1. ノード上限・時間上限・置換表メモリ上限を指定して探索を実行する。
  2. `go infinite` を開始した直後に `stop` を送信する。
  3. 詰み局面（合法手 0 件）で `go` を送信する。
- **期待結果**:
  - 各上限内で探索が完了し、`stop` 後は即座に打ち切ってその時点の最善合法手を返却する。
  - 詰み局面では `bestmove resign` を返却しハングしない。
- **結果 / 証跡**: `未実施`

### ST-ENG-005: 強さ設定の永続化と未保存／破損時の既定値「竹」起動
- **対象要件 ID**: `CN-ENG-005`
- **種別**: 異常 / **優先度**: P0 / **検証方法**: 自動参照（`tests/unit/test_engine_client_and_settings.py`） + 実機手動
- **前提条件**: `%APPDATA%\Shogi_MCP\engine_settings.json` について (a) 未存在、(b) 不正 JSON 破損、(c) 未知値（例: `"super"`）、(d) 正常値 `"matsu"`。
- **操作手順**:
  1. 各状態でアプリを起動し、表示・適用中の強さレベルを確認する。
  2. (d) から「梅」へ変更して再起動する。
- **期待結果**:
  - (a)(b)(c) では例外を出さず既定値「竹（中級）」で起動する。
  - (d) および変更後は次回起動時にも前回のレベルが復元される。
- **結果 / 証跡**: `未実施`

### ST-ENG-006: エンジン不正コマンド・不正 SFEN 入力時の安全保持
- **対象要件 ID**: `CN-ENG-006`
- **種別**: 異常 / **優先度**: P1 / **検証方法**: 自動参照（`engine/tests/usi_cli.rs`）
- **前提条件**: 有効局面を設定済みのエンジンプロセス。
- **操作手順**:
  1. 未知コマンド、範囲外オプション値、不正 SFEN、非合法手を含む `position` を送信する。
- **期待結果**:
  - クラッシュせず範囲外オプションは丸められ、不正局面はエラー通知を出して直前の有効局面を保持する。
- **結果 / 証跡**: `未実施`

### ST-ENG-007: エンジン起動不可・クラッシュ・タイムアウト時の安全フォールバック
- **対象要件 ID**: `CN-ENG-006`, `CN-COACH-INV-006`
- **種別**: 異常 / **優先度**: P0 / **検証方法**: 自動参照（`tests/unit/test_engine_client_and_settings.py`, `tests/integration/test_mcp_analyze_position.py`, `tests/unit/test_service_coaching.py`）
- **前提条件**: (a) バイナリ未存在パス、(b) 思考中にプロセス強制終了、(c) 極短タイムアウト。
- **操作手順**:
  1. 通常対局の `analyze_position` およびコーチングモードの BOT 思考・解析を実行する。
- **期待結果**:
  - アプリ本体がクラッシュせず、異常案内とフォールバック合法手一覧を返却し、通常対局進行・MCP 連携が継続できる。
- **結果 / 証跡**: `未実施`

### ST-ENG-008: 単一棋譜の非同期振り返り解析（常に「松」固定）と途中結果閲覧
- **対象要件 ID**: `CN-ENG-007`, `CN-COACH-INV-010`
- **種別**: 正常 / **優先度**: P0 / **検証方法**: 自動参照（`tests/unit/test_review.py`, `tests/gui/test_history_and_review.py`） + 実機手動
- **前提条件**: アプリの強さ設定を「梅（初級）」に設定。10 手以上の合法平手 `.kif` を読み込み済み。
- **操作手順**:
  1. 振り返り画面を開き、非同期解析を開始する。
  2. 解析進捗が 100% に達する前の段階で、既に完了した手数の局面・診断カードをクリックして閲覧し、盤面操作・タブ切替を行う。
  3. 適用された解析強さレベルを確認する。
- **期待結果**:
  - アプリ設定が「梅」であっても、振り返り解析は常に最上位「松（`matsu`）」固定で実行される。
  - UI をブロックせず、完了前でも算出済み局面の途中結果を閲覧できる。
- **結果 / 証跡**: `未実施`

### ST-ENG-009: 振り返り解析の中断・別棋譜切替・世代保護
- **対象要件 ID**: `CN-ENG-007`, `CN-ENG-INV-005`
- **種別**: 境界 / **優先度**: P0 / **検証方法**: 自動参照（`tests/unit/test_review.py`, `tests/gui/test_history_and_review.py`）
- **前提条件**: 長手順の棋譜 A と別棋譜 B を用意。
- **操作手順**:
  1. 棋譜 A の解析を開始し、完了前に中断する。
  2. 棋譜 A の解析開始直後（旧世代実行中）に棋譜 B の振り返り解析へ切り替える。
  3. 棋譜 B 完了後、表示される結果とキャッシュ内容を確認する。
- **期待結果**:
  - 中断要求が安全に完了し、古い世代（棋譜 A）の解析結果が棋譜 B の表示へ誤適用されない。
- **結果 / 証跡**: `未実施`

### ST-ENG-010: Python ルールエンジンとの合法手 100% 一致（クロスチェック）
- **対象要件 ID**: `CN-ENG-INV-001`, `CN-RULE-INV-003`
- **種別**: 正常 / **優先度**: P0 / **検証方法**: 自動参照（`tests/integration/test_engine_movegen_crosscheck.py`, `engine/tests/perft.rs`）
- **前提条件**: `ENV-AUTO`。
- **操作手順**:
  1. `uv run pytest tests/integration/test_engine_movegen_crosscheck.py` を実行する。
  2. `cargo test --test perft` を実行する（初期局面 depth 1〜3、最大合法手 593 手局面、強制成り・両王手・連続王手千日手）。
  3. `UsiEngineClient` による二重検証が非合法手を除外することを確認する。
- **期待結果**:
  - Python と Rust の合法手集合が 100% 一致し、反則手出力が 0 件である。
- **結果 / 証跡**: `未実施`

### ST-ENG-011: エンジン解析・中断による UI / MCP 非ブロックと対局非破壊
- **対象要件 ID**: `CN-ENG-INV-002`, `CN-APP-003`
- **種別**: 非機能 / **優先度**: P0 / **検証方法**: 自動参照（`tests/integration/test_mcp_analyze_position.py`, `tests/gui/test_coaching_e2e.py`） + 実機手動
- **前提条件**: 通常対局／コーチングモード稼働中、MCP 接続済み。
- **操作手順**:
  1. `analyze_position`（松・大きめの `movetime_ms`）実行中に GUI のチャット送信・別ボタン操作・`get_game_state` を実行する。
- **期待結果**:
  - 解析は排他ロック外・別プロセスで動作し、UI・MCP・進行中対局が一切ブロック・破壊されない。
- **結果 / 証跡**: `未実施`

### ST-ENG-012: 子プロセス孤立残留ゼロ（新規開始・中断・終了・振り返り切替）
- **対象要件 ID**: `CN-ENG-INV-004`, `CN-ENG-INV-005`
- **種別**: 非機能 / **優先度**: P0 / **検証方法**: 自動参照（`tests/unit/test_engine_client_and_settings.py`, `tests/unit/test_review.py`） + 実機手動（`ENV-DEV-WIN`）
- **前提条件**: `ENV-DEV-WIN`。PowerShell の `Get-Process shogi-mcp-engine -ErrorAction SilentlyContinue` で事前 0 件を確認。
- **操作手順**:
  1. 解析実行 → 新規対局開始 → 振り返り解析開始 → 中断 → 別棋譜切替 → アプリ終了を連続実行する。
  2. アプリ終了直後に `Get-Process shogi-mcp-engine -ErrorAction SilentlyContinue` を実行する。
- **期待結果**:
  - 残存する `shogi-mcp-engine` プロセスが 0 件である。
- **結果 / 証跡**: `未実施`

### ST-ENG-013: エンジンの MIT ライセンス・外部クレートゼロ検証
- **対象要件 ID**: `CN-ENG-INV-003`, `CN-APP-004`
- **種別**: 非機能 / **優先度**: P0 / **検証方法**: 自動参照（`tests/unit/test_license_check.py`, `scripts/check_licenses.py`）
- **前提条件**: `engine/Cargo.toml` および `engine/Cargo.lock`。
- **操作手順**:
  1. `uv run python scripts/check_licenses.py` を実行する。
- **期待結果**:
  - `engine/Cargo.toml` が MIT 互換表記であり、GPL/AGPL/SSPL クレート依存が 0 件である。
- **結果 / 証跡**: `未実施`

### ST-ENG-014: 詰み探索・評価関数基本整合（先手後手対称性・1〜5 手詰）
- **対象要件 ID**: `CN-ENG-002`, `CN-ENG-003`
- **種別**: 正常 / **優先度**: P1 / **検証方法**: 自動参照（`engine/tests/eval_tests.rs`, `engine/tests/search_tests.rs`）
- **前提条件**: `ENV-AUTO`。
- **操作手順**:
  1. `cargo test --test eval_tests --test search_tests` を実行する。
- **期待結果**:
  - 初期局面評価値 0、180 度反転反対称性、差分評価一致、1/3/5 手詰発見、合法 PV 返却がすべて PASS する。
- **結果 / 証跡**: `未実施`

---

## 2. 音声・演出（`AUD`）

### ST-AUD-001: 機能・状態ごとの BGM 自動切替・フェード遷移・ループ再生
- **対象要件 ID**: `CN-AUD-001`
- **種別**: 正常 / **優先度**: P1 / **検証方法**: 自動参照（`tests/gui/test_audio_manager.py`, `tests/gui/test_audio_ui_integration.py`） + 実機手動（`ENV-DEV-WIN`）
- **前提条件**: `ENV-DEV-WIN`。実オーディオ出力有効、BGM ミュート解除。
- **操作手順**:
  1. ホーム画面 → 通常対局 → 60 手以上または王手局面 → 終局（勝利／敗北・引分）→ 振り返り画面 → 履歴一覧 → ホーム画面へ順に遷移する。
- **期待結果**:
  - ホーム／履歴は `bgm_home.ogg`、通常対局は `bgm_match_normal.ogg`、コーチングは `bgm_match_coaching.ogg`、終盤／王手は `bgm_match_climax.ogg`、振り返りは `bgm_review.ogg` がループ再生され、切替時は滑らかにフェード遷移する。
  - 終局時は勝利 `bgm_result_win.ogg`／敗北・引分 `bgm_result_lose.ogg` がワンショット再生される。
- **結果 / 証跡**: `未実施`

### ST-AUD-002: 9 種イベント効果音（SE）の遅延なき再生
- **対象要件 ID**: `CN-AUD-002`
- **種別**: 正常 / **優先度**: P1 / **検証方法**: 自動参照（`tests/gui/test_audio_manager.py`, `tests/gui/test_audio_ui_integration.py`） + 実機手動（`ENV-DEV-WIN`）
- **前提条件**: `ENV-DEV-WIN`。SE ミュート解除。
- **操作手順**:
  1. 以下の 9 イベントを順に発生させる: 通常着手（`se_move_normal.wav`）、駒取り／打ち（`se_move_capture.wav`）、成り（`se_promote.wav`）、王手（`se_check.wav`）、対局開始（`se_game_start.wav`）、駒選択（`se_select.wav`）、不正操作（`se_invalid.wav`）、チャット着信（`se_chat_receive.wav`）、終局（`se_game_over.wav`）。
- **期待結果**:
  - 各イベントで対応 SE が明瞭・遅延なく再生される。
  - 終局手（詰み等）では `se_game_over.wav` が 1 回のみ再生され着手音と重複しない。
  - ボイス再生中は `se_chat_receive.wav` の重複が抑止される。
- **結果 / 証跡**: `未実施`

### ST-AUD-003: 内蔵 TTS 完全オフライン読み上げ・キャラ別声色／話速・BGM ダッキング
- **対象要件 ID**: `CN-AUD-003`, `CN-AUD-INV-002`
- **種別**: 正常 / **優先度**: P1 / **検証方法**: 自動参照（`tests/unit/test_tts_backend.py`, `tests/gui/test_voice_controller.py`） + 実機手動（`ENV-DEV-WIN`）
- **前提条件**: ネットワーク遮断（オフライン）、Kokoro モデル配置済み、TTS 有効、BGM 有効。
- **操作手順**:
  1. かなで（`jf_alpha` / `1.05`）・アリス（`jf_tebukuro` / `1.1`）・セバスチャン（`jm_kumo` / `1.05`）それぞれで AI 発言を受信する。
  2. 長文メッセージを受信し、再生中の BGM 音量変化と第 1 文からの先行再生体感を確認する。
- **期待結果**:
  - 外部クラウド通信・GPU なしで各キャラの声色・話速が反映された日本語ボイスが再生される。
  - 再生中は BGM が一時的にダッキングされ、終了後に元音量へ復帰する。
- **結果 / 証跡**: `未実施`

### ST-AUD-004: 将棋読み補正（指し手・用語・一般語誤変換回避）
- **対象要件 ID**: `CN-AUD-003`
- **種別**: 正常 / **優先度**: P1 / **検証方法**: 自動参照（`tests/unit/test_shogi_reading.py`） + 実機手動
- **前提条件**: TTS 有効または単体テスト環境。
- **操作手順**:
  1. `▲７六歩`、`△２二角成`、`７六歩打`、`香車`、`桂馬`、`銀`、`王手`、`詰み`、`投了`、`千日手`、`銀行に行く`、URL・Markdown・絵文字を含む文を変換／読み上げする。
- **期待結果**:
  - 指し手・将棋用語は自然な日本語読み（例: `ななろくふ`、`にーにーかくなり`）へ補正され、URL・装飾記号は除去される。
  - `銀行` 等の一般語は誤変換されない。
- **結果 / 証跡**: `未実施`

### ST-AUD-005: 連続発話・中断時の古い音声チャンク破棄
- **対象要件 ID**: `CN-AUD-003`, `CN-AUD-INV-001`
- **種別**: 境界 / **優先度**: P1 / **検証方法**: 自動参照（`tests/gui/test_voice_controller.py`）
- **前提条件**: 長文 TTS 再生中。
- **操作手順**:
  1. 1 通目の再生中に新しい AI 発言を受信する。
  2. 再生中に終局・新規対局開始・ホーム復帰・アプリ終了を行う。
- **期待結果**:
  - 世代番号管理により 1 通目の未再生チャンクは破棄され最新発言が優先される。
  - 画面遷移・終了時には速やかに停止され音残りしない。
- **結果 / 証跡**: `未実施`

### ST-AUD-006: 個別音量／ミュート／TTS／カットイン設定の即時反映・永続化
- **対象要件 ID**: `CN-AUD-004`
- **種別**: 正常 / **優先度**: P1 / **検証方法**: 自動参照（`tests/unit/test_audio_settings.py`, `tests/gui/test_audio_ui_integration.py`） + 実機手動
- **前提条件**: `ENV-DEV-WIN`。
- **操作手順**:
  1. 「音声・演出設定」モーダルで BGM / SE / ボイス個別音量スライダー・各ミュート・TTS ON/OFF・王手カットイン ON/OFF を変更し、ヘッダーのクイックミュートも操作する。
  2. アプリを再起動し、`audio_settings.json` の復元結果を確認する。
- **期待結果**:
  - 再生中・次回発生時へ即座に反映される。
  - 再起動後も変更値が保持される。クイックミュート解除時は元の個別ミュート状態が保持される。
- **結果 / 証跡**: `未実施`

### ST-AUD-007: 音声設定未保存・破損時の安全な既定値起動
- **対象要件 ID**: `CN-AUD-004`
- **種別**: 異常 / **優先度**: P1 / **検証方法**: 自動参照（`tests/unit/test_audio_settings.py`）
- **前提条件**: `%APPDATA%\Shogi_MCP\audio_settings.json` を (a) 削除、(b) 不正 JSON 破損、(c) 範囲外数値（例: `bgm_volume: 9.5`, `-2.0`）。
- **操作手順**:
  1. 各状態で設定を読み込みアプリを起動する。
- **期待結果**:
  - 例外で停止せず既定値（BGM `0.7` / SE `0.8` / Voice `0.9`、ミュート `false`、TTS `true`、カットイン `true`）または正規化クランプ値で起動する。
- **結果 / 証跡**: `未実施`

### ST-AUD-008: ミュート・機能 OFF 時の完全無音／無演出保証
- **対象要件 ID**: `CN-AUD-INV-004`
- **種別**: 異常 / **優先度**: P0 / **検証方法**: 自動参照（`tests/gui/test_audio_manager.py`, `tests/gui/test_audio_ui_integration.py`, `tests/gui/test_check_cutin_overlay.py`） + 実機手動
- **前提条件**: BGM ミュート ON、SE ミュート ON、TTS OFF（またはボイスミュート ON）、王手カットイン OFF。
- **操作手順**:
  1. 画面遷移・着手・王手・AI チャット受信・終局を順に発生させる。
- **期待結果**:
  - ミュート／OFF の対象音声およびカットイン演出が一切出力・表示されない。
- **結果 / 証跡**: `未実施`

### ST-AUD-009: 王手カットイン演出の効果音同期表示・自動消去
- **対象要件 ID**: `CN-AUD-005`
- **種別**: 正常 / **優先度**: P1 / **検証方法**: 自動参照（`tests/gui/test_check_cutin_overlay.py`） + 実機手動（`ENV-DEV-WIN`）
- **前提条件**: `ENV-DEV-WIN`。王手カットイン ON、SE ON。
- **操作手順**:
  1. 対局中に人間側の王手、および AI キャラクター／BOT 側の王手をそれぞれ発生させる。
  2. 連続王手を発生させる。
  3. 詰み（終局手）を発生させる。
- **期待結果**:
  - 王手時に `se_check.wav` と同期して和紙巻物・墨筆カットインが約 1.15 秒一時表示され自動消去される（人間王手と相手王手で落款・文言を出し分け）。
  - 連続王手時は進行中アニメーションがリスタートする。
  - 詰み終局時は `GameOverOverlay` を優先しカットインを抑止する。
- **結果 / 証跡**: `未実施`

### ST-AUD-010: 王手カットイン表示中の盤面・ボタン操作非遮断
- **対象要件 ID**: `CN-AUD-INV-001`
- **種別**: 境界 / **優先度**: P0 / **検証方法**: 自動参照（`tests/gui/test_check_cutin_overlay.py`） + 実機手動
- **前提条件**: 王手カットイン表示中。
- **操作手順**:
  1. カットインオーバーレイに重なる盤面マス・チャット欄・「投了」ボタン等をクリックする。
- **期待結果**:
  - クリック完全透過・フォーカス非取得であり、背面操作が遮断されずそのまま受け付けられる。
- **結果 / 証跡**: `未実施`

### ST-AUD-011: 音声デバイス不在・ヘッドレス環境でのサイレント継続
- **対象要件 ID**: `CN-AUD-006`, `CN-AUD-INV-001`
- **種別**: 異常 / **優先度**: P0 / **検証方法**: 自動参照（`tests/gui/test_audio_manager.py`, `tests/gui/test_audio_ui_integration.py`） + 実機手動
- **前提条件**: 音声出力デバイスを無効化／未接続にした Windows 環境（または `QT_QPA_PLATFORM=offscreen`）。
- **操作手順**:
  1. アプリを起動し、対局開始・着手・王手・チャット送受信・終局を実施する。
- **期待結果**:
  - クラッシュやポップアップエラーを出さず、音声のみ安全にスキップして全対局・MCP・チャット機能が継続する。
- **結果 / 証跡**: `未実施`

### ST-AUD-012: TTS モデル未配置・破損／アセット欠損時のサイレント継続
- **対象要件 ID**: `CN-AUD-006`
- **種別**: 異常 / **優先度**: P1 / **検証方法**: 自動参照（`tests/unit/test_tts_backend.py`, `tests/gui/test_audio_manager.py`, `tests/gui/test_check_cutin_overlay.py`）
- **前提条件**: (a) Kokoro モデル未配置または破損バイナリ、(b) 一部 BGM/SE ファイルまたはキャラ立ち絵欠損。
- **操作手順**:
  1. 各状態でアプリ起動・音声再生・王手・AI 発言・チャット送信を実行する。
- **期待結果**:
  - 例外で停止せず対象出力のみ安全にスキップ（カットイン立ち絵は和風円形駒モチーフへフォールバック）し、対局継続可能。
- **結果 / 証跡**: `未実施`

### ST-AUD-013: 音声・TTS の完全オフライン・非 GPL 構成と終了時解放
- **対象要件 ID**: `CN-AUD-INV-002`, `CN-AUD-INV-003`, `CN-AUD-INV-004`
- **種別**: 非機能 / **優先度**: P0 / **検証方法**: 自動参照（`scripts/check_licenses.py`, `scripts/collect_licenses.py`, `tests/gui/test_voice_controller.py`, `tests/gui/test_audio_manager.py`） + 実機手動
- **前提条件**: ネットワーク遮断状態。BGM・ボイス再生中に終了。
- **操作手順**:
  1. ライセンス検査で `kokoro-onnx` / `misaki` / `phonemizer` / `espeakng-loader` 等 GPL-3.0 系依存が未導入であることを確認する。
  2. BGM・ボイス再生中にアプリウィンドウを閉じる。
- **期待結果**:
  - 外部ネットワーク通信ゼロ、GPL 依存ゼロ、`AUDIO_ASSETS_NOTICE.txt`（BGM 7 曲 `NOT covered` 明記）同梱済み。
  - 再生・合成スレッド・リソースが安全停止・解放されハングや異常終了が起きない。
- **結果 / 証跡**: `未実施`
