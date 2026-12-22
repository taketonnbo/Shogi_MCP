---
name: create-character-song
description: Suno（有料プラン）の Stem 分離音源（Lead Vocal / オケ）と Shogi_MCP 内蔵 Kokoro-82M TTS ボイス（jf_alpha / jf_tebukuro / jm_kumo）を組み合わせ、WORLD ボコーダー＋スペクトル包絡 DTW＋全編平均声色ティルト＋ブレンド（v3_blend_smooth 方式）＋1:1 RMS バランスミックスでキャラクターソング WAV を生成するスキル。
---

# キャラクターソング生成スキル (create-character-song)

Suno（有料プラン）で作成した短いボーカル曲の Stem 分離音源（仮歌＋オケ）に対して、**Shogi_MCP の 3 キャラクターの Kokoro-82M ボイス**を RVC 学習なしでブレンド歌唱化・ミックスする標準ワークフロー（`v3_blend_smooth` 方式）を提供します。

---

## 1. ライセンス・依存分離ルール（必須遵守）

- **アプリ本体へ依存を追加しない**: `faster-whisper`・`pyworld`・`scipy` は `pyproject.toml` / `uv.lock` に一切追加せず、制作時のみ **`uv run --with ...`** で一時実行します。
- **配布時のライセンス区分を分離表記する**（参照: [05_音声・演出.md](../../../設計/原典/機能要件/05_音声・演出.md) `CN-AUD-INV-003`、[AUDIO_ASSETS_NOTICE.txt](../../../packaging/licenses/AUDIO_ASSETS_NOTICE.txt)）:
  - **Suno オケ／仮歌由来パート**: Suno 有料プラン（Pro 以上）契約中に公式ダウンロード枠で正規取得したものを使用すること（ソースコードの **MIT 適用外**）。
  - **Kokoro-82M 生成音声**: **Apache-2.0**（商用利用・改変・配布・派生制作可）。
  - **自作歌詞**: 作者本人帰属。
  - GitHub 等で公開・配布する場合は、リポジトリの MIT ライセンス対象外である旨を README 等に明記します。

---

## 2. キャラクター別ボイス・F0 プリセット正本

| キャラ ID | キャラクター名 | ボイス ID | F0 レンジ（歌唱 / Kokoro） | 詳細設計書 |
| :--- | :--- | :--- | :--- | :--- |
| `kanade` | 如月 かなで | `jf_alpha` | `150–650 Hz` / `120–550 Hz` | [kanade.md](../../../設計/詳細設計/キャラクター/kanade.md) |
| `alice` | アリス・白鷺 | `jf_tebukuro` | `150–680 Hz` / `120–580 Hz` | [alice.md](../../../設計/詳細設計/キャラクター/alice.md) |
| `sebastian` | セバスチャン・桐生 | `jm_kumo` | `75–420 Hz` / `65–340 Hz` | [sebastian.md](../../../設計/詳細設計/キャラクター/sebastian.md) |

---

## 3. ワークフロー手順

### Step 1: Suno（Custom Mode）で短い仮歌付き楽曲を生成・Stem 分離

1. **歌詞は本文をひらがなに開く**（難読漢字・将棋用語の誤読防止。`漢字(ふりがな)` は括弧内まで歌われるため禁止）。文節は全角スペースで区切ると安定します。
2. **Styles of Music の推奨キーワード**:
   - `clear solo vocal`, `simple melody`, `minimal vibrato`, `moderate comfortable vocal range`, `clean dry vocal forward in mix`, `no belting`, `no choir`
   - テンポは落ち着き〜中速（`80〜110 BPM` 程度）がケロケロ感を抑えやすく好相性です。
3. **実在アーティスト名は指定しない**（権利リスク回避）。
4. 採用テイクが決まったら、Suno 画面右上の **Get Stems → Split from mix → Lead Vocal → Extract** で分離し、`Unlock & continue` で正規ダウンロード・ZIP 解凍します。
   - 通常 `0 Lead Vocal.wav` がボーカル（低域ほぼ 0・中域中心）、`1 Lead Vocal.wav` がオケ（伴奏）になりますが、サイズやファイル名が同じ場合は低域エネルギー等で中身を確認してください。

### Step 2: 仮歌のタイムスタンプ解析（`transcribe_lead.py`）

Windows 環境での PyAV 互換エラーを回避するため、16kHz numpy 配列経由で `faster-whisper` を実行し、単語タイムスタンプと RMS 無音区切り区間を JSON 保存します。

```powershell
uv run --with faster-whisper --with scipy --with numpy `
  python .agents/skills/create-character-song/scripts/transcribe_lead.py `
  --lead-wav "<Lead Vocal.wav>" `
  --prompt "<ひらがな歌詞（スペース区切り）>" `
  --out-json "<work_dir>/lead_whisper.json"
```

### Step 3: フレーズ JSON 作成 & Kokoro 音声一括生成（`synthesize_kokoro_phrases.py`）

解析結果をもとに、**2〜3 秒程度の短い文節** へ分割した `phrases.json` を用意します（長い 5 秒行をそのまま入れるとストレッチ倍率が大きくなりケロケロ感が増えるため、必ず細分化します）。

```json
[
  { "id": "01a", "start": 12.10, "end": 14.35, "text": "ゆきどけ、まえの", "speed": 0.72, "kind": "sing" },
  { "id": "01b", "start": 14.85, "end": 17.35, "text": "しずかな、へやで", "speed": 0.70, "kind": "sing" }
]
```

> **目安**: `synthesize_kokoro_phrases.py` が各フレーズの `ratio = target_dur / kokoro_dur` を表示します。**`0.75x〜1.10x`** 付近に収まるよう `speed`（`0.65〜0.90`）を調整すると、もっとも自然でケロケロの少ない仕上がりになります。

```powershell
uv run python .agents/skills/create-character-song/scripts/synthesize_kokoro_phrases.py `
  --character kanade `
  --phrases-json "<work_dir>/phrases.json" `
  --out-dir "<work_dir>/kokoro_phrases" `
  --spoken-outro-text "……悪くなかった。また、指そう。"
```

### Step 4: 声質ブレンド & 1:1 RMS バランスミックス（`blend_and_mix.py`）

既定値で、**かなでで高評価を得た `v3_blend_smooth` 方式**（全編平均 Kokoro 声色ティルト `0.90` + Kokoro スペクトル `0.25` + F0 穴埋め/平滑化 + 温かみ EQ/コンプ + ステレオリバーブ + ボーカル/オケ RMS `1:1` 自動バランス）が適用されます。

```powershell
uv run --with pyworld --with scipy --with numpy `
  python .agents/skills/create-character-song/scripts/blend_and_mix.py `
  --character kanade `
  --lead-wav "<Lead Vocal.wav>" `
  --inst-wav "<Inst.wav>" `
  --phrases-json "<work_dir>/kokoro_phrases/phrases_with_wav.json" `
  --out-wav "<out_dir>/kanade_blend_smooth_mix.wav" `
  --emit-tilt-only "<out_dir>/kanade_tilt_only_clean_mix.wav" `
  --spoken-outro-wav "<work_dir>/kokoro_phrases/outro_spoken.wav" `
  --spoken-outro-start 60.0
```

---

## 4. 品質調整ガイド（よくある調整）

| 症状・要望 | 調整するオプション | 目安 |
| :--- | :--- | :--- |
| キャラの声質をもう少し強めたい | `--kokoro-weight` を上げる | `0.25` → `0.35〜0.45` |
| ケロケロ感をさらに抑えたい | `--kokoro-weight` を下げる / `phrases.json` をさらに細分化 | `0.25` → `0.15`（または `--emit-tilt-only` 比較） |
| ボーカルをもう少し下げたい／上げたい | `--target-balance-db` | 既定 `0.0`（1:1）。下げるなら `-2.0`、上げるなら `+1.5` |
| リバーブの深さを変えたい | `--reverb-wet` | 既定 `0.30`（`0.20〜0.38`） |
| アウトロだけ生セリフにしたい | `--spoken-outro-wav` + `--spoken-outro-start` | 歌パート終了時刻を指定（`kind: "outro"` の行は自動で生セリフへ置換） |
| 声色カーブの強さを変えたい | `--tilt-strength` | 既定 `0.90`（`0.6〜1.1`） |

---

## 5. 出力確認チェックリスト

- [ ] クリッピング（`clipped=0`）・無音・異常ピーク（`<= 0.92`）がないこと
- [ ] ボーカルとオケの RMS 差が意図した `--target-balance-db` 付近に収まっていること
- [ ] リポジトリの `pyproject.toml` / `uv.lock` / `src/` に制作時一時依存を混入させていないこと
- [ ] 配布時は Suno 有料プラン正規取得オケ（MIT 適用外）と Kokoro-82M 音声（Apache-2.0）の区分を明記すること
