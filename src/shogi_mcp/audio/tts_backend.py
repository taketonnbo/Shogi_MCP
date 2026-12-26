"""内蔵オフライン TTS バックエンド（kokoro-v1.0.int8.onnx 直接推論）(CN-AUD-003 / 006).

ライセンス方針（CN-APP-004 / CN-AUD-INV-003 準拠）:
- `kokoro-onnx` パッケージは全バージョンが GPL-3.0-or-later の `phonemizer` および
  GPL-3.0 の `espeak-ng` を同梱する `espeakng-loader` に推移依存するため使用しない。
- 代わりに MIT / Apache-2.0 / BSD-3-Clause のみで構成される
  `onnxruntime` + `numpy` + `pyopenjtalk-plus` を用い、遅延ロードかつ
  完全オフライン・CPU 推論で `kokoro-v1.0.int8.onnx` + `voices-v1.0.bin` を実行する。
- 日本語音素マッピング（`_HEPBURN_IPA`）および語彙テーブル（`KOKORO_DEFAULT_VOCAB`）は
  Apache-2.0 (`hexgrad/misaki`) / MIT (`thewh1teagle/kokoro-onnx` config.json) 互換の定義に基づく。
"""

from __future__ import annotations

import contextlib
import importlib
import importlib.util
import io
import json
import logging
import math
import os
import re
import sys
import threading
import wave
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from shogi_mcp.application.persona import (
    DEFAULT_VOICE_ID,
    DEFAULT_VOICE_SPEED,
    VOICE_ID_JF_ALPHA,
    VOICE_ID_JF_GONGITSUNE,
    VOICE_ID_JF_NEZUMI,
    VOICE_ID_JF_TEBUKURO,
    VOICE_ID_JM_KUMO,
    clamp_voice_speed,
    normalize_voice_id,
)
from shogi_mcp.audio.shogi_reading import normalize_for_tts

logger = logging.getLogger(__name__)

KOKORO_MODEL_FILENAME = "kokoro-v1.0.int8.onnx"
KOKORO_VOICES_FILENAME = "voices-v1.0.bin"
KOKORO_SAMPLE_RATE = 24000
MAX_PHONEME_LENGTH = 510

# ボイス出力ラウドネス正規化・ソフトリミッティング定数 (CN-AUD-003)
# Kokoro 実モデル全 5 日本語ボイスの生出力は全体 RMS 約 -20.6〜-21.6 dBFS
# （jm_kumo は生最大ピーク +0.85 dBFS でクリップ発生）。
# BGM 7 曲は -16.00 LUFS 統一済み・SE 9 音はアクティブ RMS 約 -14.8〜-19.9 dBFS のため、
# 全体 RMS を -15.0 dBFS 目標へ正規化しつつ -1.0 dBFS 上限の tanh ソフトリミッタで保護する。
VOICE_TARGET_RMS = 0.1778  # -15.0 dBFS (10 ** (-15.0 / 20.0))
VOICE_PEAK_CEILING = 0.89125  # -1.0 dBFS (10 ** (-1.0 / 20.0))
VOICE_SOFT_LIMITER_KNEE = 0.65  # -3.7 dBFS（未満は完全線形透過）
VOICE_SILENCE_RMS_FLOOR = 1e-4  # -80.0 dBFS（無音・極小ノイズ過剰増幅防止フロア）
VOICE_MAX_GAIN = 4.0  # +12.0 dB（過剰増幅防止ゲイン上限）


@dataclass(frozen=True)
class VoiceOption:
    """UI 表示用の日本語ボイス選択肢."""

    voice_id: str
    label: str


JAPANESE_VOICE_OPTIONS: tuple[VoiceOption, ...] = (
    VoiceOption(VOICE_ID_JF_ALPHA, "女性A（落ち着いた声・かなで）"),
    VoiceOption(VOICE_ID_JF_GONGITSUNE, "女性B（凛とした声）"),
    VoiceOption(VOICE_ID_JF_NEZUMI, "女性C（軽やかな声）"),
    VoiceOption(VOICE_ID_JF_TEBUKURO, "女性D（優しい声・アリス）"),
    VoiceOption(VOICE_ID_JM_KUMO, "男性（落ち着いた声・セバスチャン）"),
)


@dataclass(frozen=True)
class TtsModelPaths:
    """Kokoro ONNX モデルおよびボイス定義ファイルの解決結果."""

    model_path: Path
    voices_path: Path
    source: str

    @property
    def exists(self) -> bool:
        """モデル本体・ボイスファイルの双方が実在すれば True を返す."""
        return self.model_path.is_file() and self.voices_path.is_file()


def _default_user_tts_dir() -> Path:
    appdata = os.environ.get("APPDATA", "").strip()
    if appdata:
        return Path(appdata) / "Shogi_MCP" / "tts"
    return Path.home() / ".config" / "Shogi_MCP" / "tts"


def _bundled_tts_dir() -> Path:
    return Path(__file__).resolve().parents[1] / "assets" / "audio" / "tts"


def resolve_tts_model_paths(search_dirs: Sequence[Path] | None = None) -> TtsModelPaths:
    """TTS モデルファイルの配置先を優先順位に従って解決する.

    探索順:
    1. 明示指定された `search_dirs`
    2. PyInstaller 冷凍実行時の `sys._MEIPASS/shogi_mcp/assets/audio/tts`
    3. パッケージ同梱ディレクトリ `src/shogi_mcp/assets/audio/tts`
    4. ユーザーデータディレクトリ `%APPDATA%/Shogi_MCP/tts`
       （非 Windows は `~/.config/Shogi_MCP/tts`）
    """
    candidates: list[tuple[str, Path]] = []
    if search_dirs is not None:
        for idx, d in enumerate(search_dirs):
            candidates.append((f"custom[{idx}]", Path(d)))
    else:
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(
                ("meipass", Path(str(meipass)) / "shogi_mcp" / "assets" / "audio" / "tts")
            )
        candidates.append(("bundled", _bundled_tts_dir()))
        candidates.append(("appdata", _default_user_tts_dir()))

    for source, directory in candidates:
        model_path = directory / KOKORO_MODEL_FILENAME
        voices_path = directory / KOKORO_VOICES_FILENAME
        if model_path.is_file() and voices_path.is_file():
            return TtsModelPaths(
                model_path=model_path,
                voices_path=voices_path,
                source=source,
            )

    fallback_source, fallback_dir = candidates[0] if candidates else ("bundled", _bundled_tts_dir())
    return TtsModelPaths(
        model_path=fallback_dir / KOKORO_MODEL_FILENAME,
        voices_path=fallback_dir / KOKORO_VOICES_FILENAME,
        source=fallback_source,
    )


class TtsBackend(Protocol):
    """差し替え可能な内蔵 TTS バックエンドのプロトコル."""

    def is_available(self) -> bool:
        """モデルおよびランタイムが利用可能であれば True を返す."""
        ...

    def synthesize(self, text: str, voice_id: str, speed: float) -> bytes:
        """テキストを指定ボイス・話速で合成し、WAV バイト列を返す（失敗時は空 bytes）."""
        ...


# Kokoro v1.0 既定語彙テーブル（ONNX メタデータに vocab が無い場合のフォールバック）
KOKORO_DEFAULT_VOCAB: dict[str, int] = {
    ";": 1,
    ":": 2,
    ",": 3,
    ".": 4,
    "!": 5,
    "?": 6,
    "—": 9,
    "…": 10,
    '"': 11,
    "(": 12,
    ")": 13,
    "“": 14,
    "”": 15,
    " ": 16,
    "\u0303": 17,
    "ʣ": 18,
    "ʥ": 19,
    "ʦ": 20,
    "ʨ": 21,
    "ᵝ": 22,
    "\uab67": 23,
    "A": 24,
    "I": 25,
    "O": 31,
    "Q": 33,
    "S": 35,
    "T": 36,
    "W": 39,
    "Y": 41,
    "ᵊ": 42,
    "a": 43,
    "b": 44,
    "c": 45,
    "d": 46,
    "e": 47,
    "f": 48,
    "h": 50,
    "i": 51,
    "j": 52,
    "k": 53,
    "l": 54,
    "m": 55,
    "n": 56,
    "o": 57,
    "p": 58,
    "q": 59,
    "r": 60,
    "s": 61,
    "t": 62,
    "u": 63,
    "v": 64,
    "w": 65,
    "x": 66,
    "y": 67,
    "z": 68,
    "ɑ": 69,
    "ɐ": 70,
    "ɒ": 71,
    "æ": 72,
    "β": 75,
    "ɔ": 76,
    "ɕ": 77,
    "ç": 78,
    "ɖ": 80,
    "ð": 81,
    "ʤ": 82,
    "ə": 83,
    "ɚ": 85,
    "ɛ": 86,
    "ɜ": 87,
    "ɟ": 90,
    "ɡ": 92,
    "ɥ": 99,
    "ɨ": 101,
    "ɪ": 102,
    "ʝ": 103,
    "ɯ": 110,
    "ɰ": 111,
    "ŋ": 112,
    "ɳ": 113,
    "ɲ": 114,
    "ɴ": 115,
    "ø": 116,
    "ɸ": 118,
    "θ": 119,
    "œ": 120,
    "ɹ": 123,
    "ɾ": 125,
    "ɻ": 126,
    "ʁ": 128,
    "ɽ": 129,
    "ʂ": 130,
    "ʃ": 131,
    "ʈ": 132,
    "ʧ": 133,
    "ʊ": 135,
    "ʋ": 136,
    "ʌ": 138,
    "ɣ": 139,
    "ɤ": 140,
    "χ": 142,
    "ʎ": 143,
    "ʒ": 147,
    "ʔ": 148,
    "ˈ": 156,
    "ˌ": 157,
    "ː": 158,
    "ʰ": 162,
    "ʲ": 164,
    "↓": 169,
    "→": 171,
    "↗": 172,
    "↘": 173,
    "ᵻ": 177,
}

# ひらがな → Kokoro IPA 音素テーブル（hexgrad/misaki cutlet.py 準拠, MIT/Apache-2.0）
_HEPBURN_IPA: dict[str, str] = {
    "ぁ": "a",
    "あ": "a",
    "ぃ": "i",
    "い": "i",
    "ぅ": "ɯ",
    "う": "ɯ",
    "ぇ": "e",
    "え": "e",
    "ぉ": "o",
    "お": "o",
    "か": "ka",
    "が": "ɡa",
    "き": "kʲi",
    "ぎ": "ɡʲi",
    "く": "kɯ",
    "ぐ": "ɡɯ",
    "け": "ke",
    "げ": "ɡe",
    "こ": "ko",
    "ご": "ɡo",
    "さ": "sa",
    "ざ": "ʣa",
    "し": "ɕi",
    "じ": "ʥi",
    "す": "sɨ",
    "ず": "zɨ",
    "せ": "se",
    "ぜ": "ʣe",
    "そ": "so",
    "ぞ": "ʣo",
    "た": "ta",
    "だ": "da",
    "ち": "ʨi",
    "ぢ": "ʥi",
    "つ": "ʦɨ",
    "づ": "zɨ",
    "て": "te",
    "で": "de",
    "と": "to",
    "ど": "do",
    "な": "na",
    "に": "ɲi",
    "ぬ": "nɯ",
    "ね": "ne",
    "の": "no",
    "は": "ha",
    "ば": "ba",
    "ぱ": "pa",
    "ひ": "çi",
    "び": "bʲi",
    "ぴ": "pʲi",
    "ふ": "ɸɯ",
    "ぶ": "bɯ",
    "ぷ": "pɯ",
    "へ": "he",
    "べ": "be",
    "ぺ": "pe",
    "ほ": "ho",
    "ぼ": "bo",
    "ぽ": "po",
    "ま": "ma",
    "み": "mʲi",
    "む": "mɯ",
    "め": "me",
    "も": "mo",
    "ゃ": "ja",
    "や": "ja",
    "ゅ": "jɯ",
    "ゆ": "jɯ",
    "ょ": "jo",
    "よ": "jo",
    "ら": "ɾa",
    "り": "ɾʲi",
    "る": "ɾɯ",
    "れ": "ɾe",
    "ろ": "ɾo",
    "ゎ": "βa",
    "わ": "βa",
    "ゐ": "i",
    "ゑ": "e",
    "を": "o",
    "ゔ": "vɯ",
    "ゕ": "ka",
    "ゖ": "ke",
    # 拗音・外来音（2 文字）
    "いぇ": "je",
    "うぃ": "βi",
    "うぇ": "βe",
    "うぉ": "βo",
    "きぇ": "kʲe",
    "きゃ": "kʲa",
    "きゅ": "kʲɨ",
    "きょ": "kʲo",
    "ぎゃ": "ɡʲa",
    "ぎゅ": "ɡʲɨ",
    "ぎょ": "ɡʲo",
    "くぁ": "kᵝa",
    "くぃ": "kᵝi",
    "くぇ": "kᵝe",
    "くぉ": "kᵝo",
    "ぐぁ": "ɡᵝa",
    "ぐぃ": "ɡᵝi",
    "ぐぇ": "ɡᵝe",
    "ぐぉ": "ɡᵝo",
    "しぇ": "ɕe",
    "しゃ": "ɕa",
    "しゅ": "ɕɨ",
    "しょ": "ɕo",
    "じぇ": "ʥe",
    "じゃ": "ʥa",
    "じゅ": "ʥɨ",
    "じょ": "ʥo",
    "ちぇ": "ʨe",
    "ちゃ": "ʨa",
    "ちゅ": "ʨɨ",
    "ちょ": "ʨo",
    "ぢゃ": "ʥa",
    "ぢゅ": "ʥɨ",
    "ぢょ": "ʥo",
    "つぁ": "ʦa",
    "つぃ": "ʦʲi",
    "つぇ": "ʦe",
    "つぉ": "ʦo",
    "てぃ": "tʲi",
    "てゅ": "tʲɨ",
    "でぃ": "dʲi",
    "でゅ": "dʲɨ",
    "とぅ": "tɯ",
    "どぅ": "dɯ",
    "にぇ": "ɲe",
    "にゃ": "ɲa",
    "にゅ": "ɲɨ",
    "にょ": "ɲo",
    "ひぇ": "çe",
    "ひゃ": "ça",
    "ひゅ": "çɨ",
    "ひょ": "ço",
    "びゃ": "bʲa",
    "びゅ": "bʲɨ",
    "びょ": "bʲo",
    "ぴゃ": "pʲa",
    "ぴゅ": "pʲɨ",
    "ぴょ": "pʲo",
    "ふぁ": "ɸa",
    "ふぃ": "ɸʲi",
    "ふぇ": "ɸe",
    "ふぉ": "ɸo",
    "ふゅ": "ɸʲɨ",
    "ふょ": "ɸʲo",
    "みゃ": "mʲa",
    "みゅ": "mʲɨ",
    "みょ": "mʲo",
    "りゃ": "ɾʲa",
    "りゅ": "ɾʲɨ",
    "りょ": "ɾʲo",
    "ゔぁ": "va",
    "ゔぃ": "vʲi",
    "ゔぇ": "ve",
    "ゔぉ": "vo",
    "ゔゅ": "bʲɨ",
    "ゔょ": "bʲo",
    # 句読点・記号
    "。": ".",
    "、": ",",
    "，": ",",
    "？": "?",
    "！": "!",
    "「": "“",
    "」": "”",
    "『": "“",
    "』": "”",
    "：": ":",
    "；": ";",
    "（": "(",
    "）": ")",
    "《": "(",
    "》": ")",
    "〜": "—",
    "～": "—",
    "—": "—",
    "…": "…",
    "・": " ",
}

_SUTEGANA = frozenset("ぁぃぅぇぉゃゅょゎ")
_PUNCT_SURFACE_KEYS = frozenset("。、，？！「」『』：；（）《》〜～—…・")
_CHUNK_SPLIT_RE = re.compile(r"(?<=[.!?])|(?<=,)")
_SENTENCE_ITEM_RE = re.compile(r"[^。！？!?\n]+(?:[。！？!?]+[」』”\")）]*)?")
_NON_SPEECH_CHARS_RE = re.compile(r"[\s。、，．.,！？!?「」『』“”\"'()（）《》：；;:—～〜…・]+")
_WARMUP_DUMMY_TEXT = "あ。"


def split_tts_sentences(text: str) -> list[str]:
    """読み補正済みテキストを句点・感嘆符・疑問符等の文境界で分割する.

    - 連続する終止符（例: `！？`）や閉じ括弧（例: `」`）は直前の文へ保持する。
    - 空白や記号のみの断片は除外し、読み上げ可能な文のみを元の順序で返す。
    """
    stripped = text.strip()
    if not stripped:
        return []
    raw_parts = _SENTENCE_ITEM_RE.findall(stripped)
    sentences: list[str] = []
    for part in raw_parts:
        candidate = part.strip()
        if not candidate:
            continue
        if not _NON_SPEECH_CHARS_RE.sub("", candidate):
            continue
        sentences.append(candidate)
    if not sentences:
        return [stripped] if _NON_SPEECH_CHARS_RE.sub("", stripped) else []
    return sentences


def _build_session_options(ort_module: Any) -> Any | None:
    """実測結果に基づき CPU 推論向けの `onnxruntime.SessionOptions` を構築する."""
    session_options_cls = getattr(ort_module, "SessionOptions", None)
    if session_options_cls is None:
        return None
    opts = session_options_cls()
    opt_level_enum = getattr(ort_module, "GraphOptimizationLevel", None)
    if opt_level_enum is not None and hasattr(opt_level_enum, "ORT_ENABLE_ALL"):
        opts.graph_optimization_level = opt_level_enum.ORT_ENABLE_ALL
    exec_mode_enum = getattr(ort_module, "ExecutionMode", None)
    if exec_mode_enum is not None and hasattr(exec_mode_enum, "ORT_SEQUENTIAL"):
        opts.execution_mode = exec_mode_enum.ORT_SEQUENTIAL
    opts.inter_op_num_threads = 1
    opts.intra_op_num_threads = 0  # ORT が物理コア数に応じて最適スレッド数を自動選択
    add_config = getattr(opts, "add_session_config_entry", None)
    if callable(add_config):
        # ビジーウェイト spinning を無効化し、レイテンシ改善と
        # GUI/MCP/エンジン共存時の CPU 占有抑制を両立する
        try:
            add_config("session.intra_op.allow_spinning", "0")
        except Exception as exc:
            logger.warning(
                "ONNX Runtime セッション設定の適用をスキップしました: %s",
                exc,
            )
    return opts


def _katakana_to_hiragana(text: str) -> str:
    """カタカナをひらがなへ変換し、OpenJTalk のアクセント記号等を除去する."""
    out: list[str] = []
    for ch in text:
        code = ord(ch)
        if 0x30A1 <= code <= 0x30F6:
            out.append(chr(code - 0x60))
        elif ch in ("’", "'", "`"):
            continue
        else:
            out.append(ch)
    return "".join(out)


def hiragana_to_kokoro_ipa(hiragana: str) -> str:
    """ひらがな／句読点文字列を Kokoro v1.0 互換 IPA 音素列へ変換する."""
    if not hiragana:
        return ""
    out: list[str] = []
    n = len(hiragana)
    i = 0
    while i < n:
        ch = hiragana[i]
        nxt = hiragana[i + 1] if i + 1 < n else ""

        if nxt and (ch + nxt) in _HEPBURN_IPA:
            out.append(_HEPBURN_IPA[ch + nxt])
            i += 2
            continue
        if ch == "ー":
            out.append("ː")
            i += 1
            continue
        if ch == "っ":
            out.append("ʔ")
            i += 1
            continue
        if ch == "ん":
            tnk = _HEPBURN_IPA.get(nxt, "")
            if tnk:
                if tnk[0] in "mpb":
                    out.append("m")
                elif tnk[0] in "kɡ":
                    out.append("ŋ")
                elif tnk.startswith(("ɲ", "ʨ", "ʥ")):
                    out.append("ɲ")
                elif tnk[0] in "ntdɾz":
                    out.append("n")
                else:
                    out.append("ɴ")
            else:
                out.append("ɴ")
            i += 1
            continue
        if nxt and nxt in _SUTEGANA and ch in _HEPBURN_IPA and nxt in _HEPBURN_IPA:
            base = _HEPBURN_IPA[ch]
            if base:
                out.append(base[:-1] + _HEPBURN_IPA[nxt])
                i += 2
                continue
        if ch in _HEPBURN_IPA:
            out.append(_HEPBURN_IPA[ch])
        elif ch.isspace():
            out.append(" ")
        elif ch in ".,!?;:()—…“”":
            out.append(ch)
        i += 1
    return re.sub(r"\s+", " ", "".join(out)).strip()


def japanese_to_kokoro_phonemes(text: str, openjtalk_module: Any) -> str:
    """`pyopenjtalk` フロントエンドで読み仮名を抽出し Kokoro IPA 音素列へ変換する."""
    tokens = openjtalk_module.run_frontend(text)
    chunks: list[str] = []
    for tok in tokens:
        if not isinstance(tok, dict):
            continue
        surface = str(tok.get("string") or "")
        pron = str(tok.get("pron") or "")
        # pyopenjtalk は 。「」〜…：；（）・ 等を pron="、" に潰すため記号は surface を優先する
        if surface and all(ch in _PUNCT_SURFACE_KEYS for ch in surface):
            mapped_punct = "".join(_HEPBURN_IPA.get(ch, "") for ch in surface).strip()
            if mapped_punct:
                chunks.append(mapped_punct)
            continue
        if pron:
            hira = _katakana_to_hiragana(pron)
            ipa = hiragana_to_kokoro_ipa(hira)
            if ipa:
                chunks.append(ipa)
        elif surface:
            mapped = hiragana_to_kokoro_ipa(_katakana_to_hiragana(surface))
            if mapped:
                chunks.append(mapped)
    joined = " ".join(chunks)
    joined = re.sub(r"\s+([.,!?;:)”])", r"\1", joined)
    joined = re.sub(r"([(“])\s+", r"\1", joined)
    return re.sub(r"\s+", " ", joined).strip()


def _split_phoneme_batches(phonemes: str, max_len: int = MAX_PHONEME_LENGTH) -> list[str]:
    """モデル上限長を超えないよう句読点境界で音素列を分割する."""
    if not phonemes:
        return []
    if len(phonemes) <= max_len:
        return [phonemes]

    parts = [p.strip() for p in _CHUNK_SPLIT_RE.split(phonemes) if p.strip()]
    batches: list[str] = []
    current = ""
    for part in parts:
        candidate = f"{current} {part}".strip() if current else part
        if len(candidate) <= max_len:
            current = candidate
            continue
        if current:
            batches.append(current)
            current = ""
        if len(part) <= max_len:
            current = part
        else:
            for offset in range(0, len(part), max_len):
                segment = part[offset : offset + max_len].strip()
                if segment:
                    batches.append(segment)
    if current:
        batches.append(current)
    return batches


def _normalize_and_limit_pcm(
    samples: Any,
    *,
    target_rms: float = VOICE_TARGET_RMS,
    peak_ceiling: float = VOICE_PEAK_CEILING,
    knee: float = VOICE_SOFT_LIMITER_KNEE,
    silence_floor: float = VOICE_SILENCE_RMS_FLOOR,
    max_gain: float = VOICE_MAX_GAIN,
) -> Any:
    """float 波形を目標 RMS へ正規化し、C1 連続 tanh ソフトリミッタで上限保護する."""
    import numpy as np

    arr = np.asarray(samples, dtype=np.float64).ravel()
    if arr.size == 0:
        return arr.astype(np.float32)

    arr = np.nan_to_num(arr, nan=0.0, posinf=1.0, neginf=-1.0)
    rms = float(np.sqrt(np.mean(arr * arr)))
    if rms >= silence_floor:
        gain = min(target_rms / rms, max_gain)
        arr = arr * gain

    safe_knee = max(0.0, min(knee, peak_ceiling))
    headroom = peak_ceiling - safe_knee
    mag = np.abs(arr)
    over = mag > safe_knee
    if np.any(over) and headroom > 0.0:
        excess = (mag[over] - safe_knee) / headroom
        arr = arr.copy()
        arr[over] = np.sign(arr[over]) * (safe_knee + headroom * np.tanh(excess))

    return np.clip(arr, -peak_ceiling, peak_ceiling).astype(np.float32)


def _float_pcm_to_wav_bytes(samples: Any, sample_rate: int = KOKORO_SAMPLE_RATE) -> bytes:
    """float32 波形配列を RMS 正規化・ソフトリミットし 16bit モノラル WAV バイト列へ変換する."""
    import numpy as np

    arr = _normalize_and_limit_pcm(samples)
    if arr.size == 0:
        return b""
    pcm16 = (arr * 32767.0).astype(np.int16)

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16.tobytes())
    return buf.getvalue()


def _extract_embedded_vocab(session: Any) -> dict[str, int]:
    """ONNX セッションのカスタムメタデータから埋め込み vocab を抽出する."""
    try:
        meta = session.get_modelmeta()
        raw_map = getattr(meta, "custom_metadata_map", None) or {}
        for key in ("vocab", "config"):
            raw = raw_map.get(key)
            if not raw:
                continue
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                candidate = parsed.get("vocab", parsed) if key == "config" else parsed
                if isinstance(candidate, dict):
                    return {str(k): int(v) for k, v in candidate.items()}
    except Exception:
        logger.debug("ONNX メタデータからの語彙抽出をスキップしました。", exc_info=True)
    return {}


class KokoroOnnxTtsBackend:
    """`onnxruntime` + `pyopenjtalk-plus` による遅延ロード Kokoro TTS バックエンド.

    - モデルファイル欠損・依存インポート失敗・ロード失敗・推論失敗のいずれも
      例外を外部へ送出せず、安全に空バイト列 `b""` を返す (`CN-AUD-006`)。
    """

    def __init__(
        self,
        model_paths: TtsModelPaths | None = None,
        *,
        search_dirs: Sequence[Path] | None = None,
        sample_rate: int = KOKORO_SAMPLE_RATE,
    ) -> None:
        self._explicit_paths = model_paths
        self._search_dirs = tuple(search_dirs) if search_dirs is not None else None
        self._sample_rate = int(sample_rate)
        self._lock = threading.Lock()
        self._loaded = False
        self._load_failed = False
        self._warmed_up = False
        self._session: Any = None
        self._voices: Any = None
        self._voice_cache: dict[str, Any] = {}
        self._openjtalk: Any = None
        self._np: Any = None
        self._vocab: dict[str, int] = dict(KOKORO_DEFAULT_VOCAB)
        self._tokens_input_name = "input_ids"
        self._input_dtypes: dict[str, Any] = {}

    @property
    def model_paths(self) -> TtsModelPaths:
        if self._explicit_paths is not None:
            return self._explicit_paths
        return resolve_tts_model_paths(self._search_dirs)

    def _runtime_modules_present(self) -> bool:
        for mod_name in ("onnxruntime", "numpy", "pyopenjtalk"):
            try:
                if importlib.util.find_spec(mod_name) is None:
                    return False
            except (ImportError, ValueError):
                return False
        return True

    def is_available(self) -> bool:
        """モデル欠損・ロード失敗・依存未導入の場合は False を返す（例外非送出）."""
        with self._lock:
            if self._load_failed:
                return False
            if self._loaded:
                return True
        if not self.model_paths.exists:
            return False
        return self._runtime_modules_present()

    def _ensure_loaded(self) -> bool:
        """初回合成時にのみ ONNX セッション・ボイス・OpenJTalk を遅延ロードする."""
        with self._lock:
            if self._loaded:
                return True
            if self._load_failed:
                return False

            paths = self.model_paths
            if not paths.exists:
                logger.info(
                    "TTS モデルが見つからないため音声合成を無効化します: model=%s, voices=%s",
                    paths.model_path,
                    paths.voices_path,
                )
                return False

            try:
                ort = importlib.import_module("onnxruntime")
                np = importlib.import_module("numpy")
                pyopenjtalk = importlib.import_module("pyopenjtalk")

                session_options = _build_session_options(ort)
                if session_options is not None:
                    session = ort.InferenceSession(
                        str(paths.model_path),
                        sess_options=session_options,
                        providers=["CPUExecutionProvider"],
                    )
                else:
                    session = ort.InferenceSession(
                        str(paths.model_path),
                        providers=["CPUExecutionProvider"],
                    )
                voices = np.load(str(paths.voices_path))
                embedded = _extract_embedded_vocab(session)
                if embedded:
                    self._vocab = embedded

                dtypes: dict[str, Any] = {}
                for inp in session.get_inputs():
                    inp_type = str(getattr(inp, "type", ""))
                    if "int64" in inp_type:
                        dtypes[inp.name] = np.int64
                    elif "int32" in inp_type:
                        dtypes[inp.name] = np.int32
                    else:
                        dtypes[inp.name] = np.float32
                self._input_dtypes = dtypes
                self._tokens_input_name = "input_ids" if "input_ids" in dtypes else "tokens"

                self._session = session
                self._voices = voices
                self._openjtalk = pyopenjtalk
                self._np = np
                self._loaded = True
                logger.info("内蔵 TTS モデルをロードしました: %s", paths.model_path)
                return True
            except Exception as exc:
                logger.warning(
                    "内蔵 TTS の初期化に失敗したため音声合成をスキップします: %s",
                    exc,
                )
                self._load_failed = True
                self._close_voices_quietly()
                self._voice_cache.clear()
                self._session = None
                self._voices = None
                self._openjtalk = None
                self._np = None
                return False

    def _close_voices_quietly(self) -> None:
        close_fn = getattr(self._voices, "close", None)
        if callable(close_fn):
            with contextlib.suppress(Exception):
                close_fn()

    def _tokenize(self, phonemes: str) -> list[int]:
        return [self._vocab[ch] for ch in phonemes if ch in self._vocab]

    def _select_style_vector(self, voice_id: str, token_count: int) -> Any:
        voices = self._voices
        keys = set(voices.files) if hasattr(voices, "files") else set(voices.keys())
        resolved = voice_id if voice_id in keys else DEFAULT_VOICE_ID
        if resolved not in keys:
            if not keys:
                raise KeyError("ボイスファイルに利用可能な話者が存在しません。")
            resolved = sorted(keys)[0]
        # NpzFile の都度解凍を避けるため話者別スタイル配列をメモリキャッシュする
        style_bank = self._voice_cache.get(resolved)
        if style_bank is None:
            style_bank = voices[resolved]
            self._voice_cache[resolved] = style_bank
        idx = max(0, min(token_count - 1, len(style_bank) - 1))
        return style_bank[idx]

    def _infer_batch(self, tokens: list[int], voice_id: str, speed: float) -> Any:
        np = self._np
        style = self._select_style_vector(voice_id, len(tokens))
        token_dtype = self._input_dtypes.get(self._tokens_input_name, np.int64)
        style_dtype = self._input_dtypes.get("style", np.float32)
        style_arr = np.asarray(style, dtype=style_dtype)
        if style_arr.ndim == 1:
            style_arr = style_arr[None, :]
        speed_dtype = self._input_dtypes.get("speed", np.float32)
        speed_val: float | int = speed
        if speed_dtype in (np.int32, np.int64) and not math.isclose(speed, round(speed)):
            speed_val = max(1, round(speed))

        inputs = {
            self._tokens_input_name: np.array([[0, *tokens, 0]], dtype=token_dtype),
            "style": style_arr,
            "speed": np.array([speed_val], dtype=speed_dtype),
        }
        outputs = self._session.run(None, inputs)
        return np.asarray(outputs[0], dtype=np.float32).ravel()

    def synthesize(
        self,
        text: str,
        voice_id: str = DEFAULT_VOICE_ID,
        speed: float = DEFAULT_VOICE_SPEED,
    ) -> bytes:
        """テキストを読み補正→音素化→ONNX 推論→WAV バイト列へ変換する."""
        normalized = normalize_for_tts(text)
        if not normalized:
            return b""
        if not self._ensure_loaded():
            return b""

        safe_voice = normalize_voice_id(voice_id, default=DEFAULT_VOICE_ID)
        safe_speed = clamp_voice_speed(speed, default=DEFAULT_VOICE_SPEED)

        try:
            with self._lock:
                phonemes = japanese_to_kokoro_phonemes(normalized, self._openjtalk)
                batches = _split_phoneme_batches(phonemes, MAX_PHONEME_LENGTH)
                if not batches:
                    return b""

                wave_parts: list[Any] = []
                for batch in batches:
                    tokens = self._tokenize(batch)
                    if not tokens:
                        continue
                    audio = self._infer_batch(tokens, safe_voice, safe_speed)
                    if audio.size > 0:
                        wave_parts.append(audio)

                if not wave_parts:
                    return b""
                combined = (
                    wave_parts[0] if len(wave_parts) == 1 else self._np.concatenate(wave_parts)
                )
            return _float_pcm_to_wav_bytes(combined, sample_rate=self._sample_rate)
        except Exception as exc:
            logger.warning("内蔵 TTS 音声合成に失敗したためスキップします: %s", exc)
            return b""

    def warmup(self) -> bool:
        """モデル・ボイス・OpenJTalk を事前ロードし、極短ダミー推論で初回ラグを解消する.

        - モデル欠損・ロード失敗・例外発生時は例外を送出せず False を返す。
        - 二重実行（複数回・複数スレッド呼び出し）は抑止し、2 回目以降は即 True を返す。
        """
        if not self.is_available():
            return False
        if not self._ensure_loaded():
            return False

        with self._lock:
            if self._warmed_up:
                return True
            if not self._loaded or self._openjtalk is None:
                return False
            try:
                phonemes = japanese_to_kokoro_phonemes(_WARMUP_DUMMY_TEXT, self._openjtalk)
                batches = _split_phoneme_batches(phonemes, MAX_PHONEME_LENGTH)
                if batches:
                    tokens = self._tokenize(batches[0])
                    if tokens:
                        self._infer_batch(tokens, DEFAULT_VOICE_ID, DEFAULT_VOICE_SPEED)
                self._warmed_up = True
                logger.info("内蔵 TTS のウォームアップが完了しました。")
                return True
            except Exception as exc:
                logger.warning("内蔵 TTS のウォームアップに失敗したためスキップします: %s", exc)
                return False

    def close(self) -> None:
        """保持している ONNX セッション・ボイスリソースを安全に解放する."""
        with self._lock:
            self._close_voices_quietly()
            self._voice_cache.clear()
            self._session = None
            self._voices = None
            self._openjtalk = None
            self._np = None
            self._loaded = False
            self._warmed_up = False
