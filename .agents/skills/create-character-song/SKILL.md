---
name: create-character-song
description: Suno（有料プラン）の Stem 分離音源（Lead Vocal / オケ）と Shogi_MCP 内蔵 Kokoro-82M TTS ボイス（jf_alpha / jf_tebukuro / jm_kumo）を組み合わせ、全編 1 本連続 WORLD ボコーダー＋スペクトル空間内 DTW ブレンド＋2 帯域ダイナミック・ディエッサー（v6 方式）＋1:1 RMS バランスミックスでキャラクターソング WAV を生成するスキル。
---

# キャラクターソング生成スキル (create-character-song)

Suno（有料プラン）で作成したボーカル曲（1 分程度の短尺〜3〜5 分のフル尺）の Stem 分離音源（仮歌＋オケ）に対して、**Shogi_MCP の 3 キャラクターの Kokoro-82M ボイス**を RVC 学習なしでブレンド歌唱化・ミックスする標準ワークフロー（**v6 方式**）を提供します。

---

## 1. ライセンス・依存分離ルール（必須遵守）

- **アプリ本体へ依存を追加しない**: `faster-whisper`・`pyworld`・`scipy` は `pyproject.toml` / `uv.lock` に一切追加せず、制作時のみ **`uv run --with ...`** で一時実行します。
- **配布時のライセンス区分を分離表記する**（参照: [05_音声・演出.md](../../../設計/原典/機能要件/05_音声・演出.md) `CN-AUD-INV-003`、[AUDIO_ASSETS_NOTICE.txt](../../../packaging/licenses/AUDIO_ASSETS_NOTICE.txt)）:
  - **Suno オケ／仮歌由来パート**: Suno 有料プラン（Pro 以上）契約中に公式ダウンロード枠で正規取得したものを使用すること（ソースコードの **MIT 適用外**）。
  - **Kokoro-82M 生成音声**: **Apache-2.0**（商用利用・改変・配布・派生制作可）。
  - **自作歌詞**: 作者本人帰属。
  - GitHub 等で公開・配布する場合は、リポジトリの MIT ライセンス対象外である旨を README 等に明記します。

---

## 2. キャラクター別プリセット正本（v6 実制作検証済み）

| キャラ ID | キャラクター名 | ボイス ID | F0 レンジ（歌唱 / Kokoro） | 既定 `kw` / `tilt` / `f0_sigma` | 既定 `sib_cut` / `harsh_cut` / `reverb` | 詳細設計書 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `kanade` | 如月 かなで | `jf_alpha` | `150–650 Hz` / `120–550 Hz` | `0.18` / `1.10` / `1.9` | `0.86` / `0.52` / `0.27` | [kanade.md](../../../設計/詳細設計/キャラクター/kanade.md) |
| `alice` | アリス・白鷺 | `jf_tebukuro` | `150–680 Hz` / `120–580 Hz` | `0.22` / `1.10` / `1.5` | `0.88` / `0.56` / `0.26` | [alice.md](../../../設計/詳細設計/キャラクター/alice.md) |
| `sebastian` | セバスチャン・桐生 | `jm_kumo` | `75–620 Hz` / `65–460 Hz` | `0.22` / `1.10` / `1.5` | `0.88` / `0.54` / `0.26` | [sebastian.md](../../../設計/詳細設計/キャラクター/sebastian.md) |

> **注意（セバスチャンの `f0_ceil`）**: 男性キャラであっても、J-POP のサビ・ブリッジ高音で `494〜529 Hz`（B4〜C5）付近へ到達することがあります。旧 `420 Hz` では `pw.harvest` の F0 脱落が発生して該当箇所が `d4c` 純ノイズ（`ap=1.0`）になったため、`620 Hz` を正本としています。

---

## 3. ワークフロー手順

### Step 1: 歌詞設計（フル尺 3〜5 分・譜割安定の黄金ルール）

1. **通常版とフリガナ版の 2 系統で管理する**:
   - **通常版**: 漢字・表記そのまま。**タイトルはファイル名のみ**とし、本文にセクション見出し `[Verse]` 等を入れない（そのまま `.lrc` ベースに流用可能）。
   - **フリガナ版（Suno プロンプト用）**: 難読漢字・将棋用語・カタカナ（`りぼん` / `ろんど` / `わるつ` 等）もひらがなへ開く。`漢字(ふりがな)` は括弧内まで歌われるため禁止。
2. **Suno の譜割を安定させる 4 原則**:
   - **偶数ブロック統一**: Verse / Pre-Chorus / Chorus / Bridge を **4・6・8 行** の偶数に揃える（5 行構成は 1 行余りやすく崩れる）。
   - **1 行の音数（モーラ）を均等化**: 概ね **13〜15 モーラ（7＋7〜8）** に揃え、極端に長い行（20 モーラ超）は分割する。
   - **1 番・2 番・ラスサビの対応行の音数を一致**させる。
   - **スペースは息継ぎの 1 か所のみ**: 単語ごとに細かいスペースを入れるとブツ切りで不自然なタメが入りやすい。
3. **世界観バランス**: 駒名（歩・銀・角・飛車・金）や専門用語を並べすぎず、普通に聴ける楽曲として比喩・情景へ昇華させる。

### Step 2: Suno（Custom Mode）で仮歌付き楽曲を生成・Remaster・Stem 分離

1. **Style of Music のポイント**:
   - 音割れ・濁りを防ぐため、**楽器指定は 4〜5 個に絞る**。
   - `clear solo lead vocal`, `clean studio mix`, `minimal harmonies`, `steady 4/4 beat, tight catchy phrasing` を基本とし、Exclude Styles に `heavy distortion, clipping, harsh treble, choir, heavy backing vocals, rap` を入れる。
   - 実制作で好相性だった路線目安（3 曲を同一作品の世界観で揃える場合）:
     - **アリス**: 渋谷系ポップ × 鋭く小生意気なお嬢様（`staccato piano`, `sharp clean guitar`, `120–122 BPM`）
     - **セバスチャン**: 優雅で温かいミディアム J-POP（`108–116 BPM`。`classic jazz ballad / 86 BPM / muted trumpet` は渋くなりすぎる）
     - **かなで**: 落ち着いていて可憐なアコースティック J-POP（`100–110 BPM`。暗すぎるマイナーバラード指定は避ける）
   - 実在アーティスト名は指定しない（権利リスク回避）。
2. **音割れ時の `Remaster` 設定**:
   - **`Style: Boost` は音圧を上げて割れを悪化させるため避ける**。
   - まず **`Variation: Subtle` + `Style: Natural`** で試し、不足なら `Normal + Natural` または `Clarity` を聴き比べる。
3. **Stem 分離・ダウンロード設定**:
   - **Get Stems → Split from mix → Lead Vocal → Extract** で分離。
   - ダウンロード形式は **`WAV`**（MP3 は分離ノイズが悪化）、テンポ設定は **`Follow tempo changes`**（タイムストレッチ劣化を回避し 2 stems のタイミングを厳密一致）を選ぶ。
   - 通常 `0 Lead Vocal.wav` がボーカル、`1 Lead Vocal.wav` がオケになるが、ファイル名が同一のため **低域（`< 150 Hz`）/ 中域エネルギー比で必ず判別** する。

### Step 3: 仮歌のタイムスタンプ解析（`transcribe_lead.py`）

Windows 環境での PyAV 互換エラーを回避するため、16kHz numpy 配列経由で `faster-whisper` を実行し、単語タイムスタンプと RMS 無音区切り区間を JSON 保存します。

> **メモリ注意**: フル尺（4〜5 分）で `faster-whisper small` を **3 本同時並列起動すると `ArrayMemoryError` が起きやすい** ため、**1 曲ずつ順次実行** してください。また Whisper が途中区間をスキップした場合は、該当秒数のみを切り出して `--prompt` にその区間のひらがな歌詞を渡すスライス再解析で補完できます。

```powershell
uv run --with faster-whisper --with scipy --with numpy `
  python .agents/skills/create-character-song/scripts/transcribe_lead.py `
  --lead-wav "<Lead Vocal.wav>" `
  --prompt-file "<work_dir>/prompt.txt" `
  --out-json "<work_dir>/lead_whisper.json"
```

### Step 4: フレーズ JSON 作成 & Kokoro 音声一括生成（`synthesize_kokoro_phrases.py`）

解析結果をもとに、**2〜3 秒程度の短い文節** へ分割した `phrases.json` を用意します（各行を `01a` / `01b` のように前後半へ分けると、後の `.lrc` 行タイムスタンプ生成にも流用できます）。

```json
[
  { "id": "01a", "start": 12.10, "end": 14.35, "text": "ゆきどけ、まえの", "speed": 0.72, "kind": "sing" },
  { "id": "01b", "start": 14.85, "end": 17.35, "text": "しずかな、へやで", "speed": 0.70, "kind": "sing" }
]
```

> **目安**: `ratio = target_dur / kokoro_dur` が **`0.75x〜1.10x`** 付近に収まるよう `speed` を調整します（バラード系 `0.68〜0.80`、軽快ポップス `0.80〜0.92` 目安）。

```powershell
uv run python .agents/skills/create-character-song/scripts/synthesize_kokoro_phrases.py `
  --character kanade `
  --phrases-json "<work_dir>/phrases.json" `
  --out-dir "<work_dir>/kokoro_phrases" `
  --spoken-outro-text "……悪くなかった。また、指そう。"
```

> **Tips（フラット音声確認）**: 生成済みの `phrase_*.wav` を無加工で時系列配置または `0.18 s` 間隔で連結すると、Kokoro 素音声（棒読み）の通し確認 WAV も作成できます。

### Step 5: 全編 1 本連続 WORLD ブレンド & 1:1 RMS バランスミックス（`blend_and_mix.py`）

既定値で **v6 方式** が適用されます（全編 1 本の連続 WORLD 解析・再合成 → 有声部かつ `3.2 kHz` 以下の対数スペクトル空間のみで Kokoro 声色ティルト＋DTW フォルマントを混合 → `max_gap=3` / `ap <= 0.25` 保護 → `eq_curve` 高域ブースト禁止 → 2 帯域動的ディエッサー → `9.0 kHz` LP → リバーブ入力 `2.3 kHz` LP → ボーカル/オケ RMS `1:1` 自動バランス）。

> **メモリ注意**: フル尺 48 kHz 処理は **順次実行** を推奨します（内部では O(N) 移動平均 `fast_smooth` で省メモリ化済み）。

```powershell
uv run --with pyworld --with scipy --with numpy `
  python .agents/skills/create-character-song/scripts/blend_and_mix.py `
  --character kanade `
  --lead-wav "<Lead Vocal.wav>" `
  --inst-wav "<Inst.wav>" `
  --phrases-json "<work_dir>/kokoro_phrases/phrases_with_wav.json" `
  --out-wav "<out_dir>/半歩手前の想い.wav"
```

### Step 6（任意）: 通常版 `.lrc` ファイル生成

`phrases.json` の各行先頭フレーズ（`01a`, `02a`, ...）の `start` 秒数と、通常版（漢字表記・タグ無し）の歌詞行を 1 対 1 で対応付けて `[mm:ss.xx]` 形式で書き出せば、Suno に標準 `.lrc` 出力機能がなくても即座に同期歌詞ファイルを作れます。WAV と同名（例: `半歩手前の想い.wav` / `半歩手前の想い.lrc`）にするとプレイヤーで自動対応します。

---

## 4. トラブルシューティング & 品質調整ガイド

| 症状・要望 | 原因 / 調整オプション | 目安 |
| :--- | :--- | :--- |
| **特定箇所だけノイズまみれ** | `f0_ceil` 天井張り付きによる F0 脱落 → `d4c` が `ap=1.0` 化。`--f0-ceil` を上げる | 男性高音は `620 Hz` 推奨（実例: `420 → 620 Hz` で脱落 `0`） |
| **サ行・ハ行が刺さる** | `--sib-cut`（`4.3–9.8 kHz`） / `--harsh-cut`（`2.5–4.6 kHz`）を上げる | 既定 `0.86–0.88` / `0.52–0.56`（最大 `0.95` / `0.65`） |
| **ぶちぶち途切れるノイズ** | フレーズ分割・異位相ハイブリッド混合が原因。必ず全編 1 本連続 WORLD（v6 既定）を使う | `max_gap=3`（15 ms）・`ap-cap=0.25` 維持 |
| **ケロケロ感を抑えたい** | `--f0-sigma` を上げる、または `--kokoro-weight` を下げる（`--emit-tilt-only` で比較可） | `f0_sigma`: `1.5 → 1.9〜2.2`、`kw`: `0.22 → 0.12〜0.18` |
| **キャラの声質をもっと強めたい** | `--kokoro-weight` または `--tilt-strength` を上げる | `kw`: `0.22 → 0.30〜0.38`、`tilt`: `1.10 → 1.25` |
| **元仮歌との差がほぼない** | ゼロボコーダー（EQ のみ）に振り切りすぎた状態。v6 連続 WORLD で `kw >= 0.18` を維持 | さらなる無ノイズ高再現が必要なら Seed-VC / RVC 等の専用 SVC を検討 |
| **ボーカル音量を微調整したい** | `--target-balance-db`（既定 `0.0` = `1:1`） | 下げる `-2.0` / 上げる `+1.5` |
| **リバーブの深さを変えたい** | `--reverb-wet`（既定 `0.26–0.27`） | `0.18〜0.35` |
| **アウトロだけ生セリフにしたい** | `--spoken-outro-wav` + `--spoken-outro-start` | 歌を滑らかにミュートして生セリフへ置換（`kind: "outro"` を指定） |
| **`MemoryError` が発生する** | `faster-whisper small` やフル尺 48 kHz 処理の並列実行 | **1 曲ずつ順次実行** する |

---

## 5. 出力確認チェックリスト

- [ ] クリッピング（`clipped=0`）・無音・異常ピーク（`<= 0.92`）がないこと
- [ ] ボーカルとオケの RMS 差が意図した `--target-balance-db` 付近に収まっていること
- [ ] 歌唱パートで `f0_ceil` 天井張り付き・F0 脱落（特に男性高音）が起きていないこと
- [ ] リポジトリの `pyproject.toml` / `uv.lock` / `src/` に制作時一時依存を混入させていないこと
- [ ] 配布時は Suno 有料プラン正規取得オケ（MIT 適用外）と Kokoro-82M 音声（Apache-2.0）の区分を明記すること
