"""Suno 仮歌 WAV から単語タイムスタンプおよび無音区切り区間を抽出するヘルパー.

実行例:
    uv run --with faster-whisper --with scipy --with numpy \
        python .agents/skills/create-character-song/scripts/transcribe_lead.py \
        --lead-wav "0 Lead Vocal.wav" \
        --prompt "ゆきどけ まえの しずかな へやで" \
        --out-json "lead_whisper.json"
"""

from __future__ import annotations

import argparse
import json
import pathlib
import wave

import numpy as np
import scipy.signal as sig


def read_wav_mono(path: pathlib.Path) -> tuple[np.ndarray, int]:
    """16/24/32-bit PCM WAV をモノラル float32 配列へ読み込む."""
    with wave.open(str(path), "rb") as w:
        ch = w.getnchannels()
        sw = w.getsampwidth()
        sr = w.getframerate()
        nf = w.getnframes()
        raw = w.readframes(nf)
    if sw == 2:
        data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif sw == 3:
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        val = (
            b[:, 0].astype(np.int32)
            | (b[:, 1].astype(np.int32) << 8)
            | (b[:, 2].astype(np.int32) << 16)
        )
        val = np.where(val >= 0x800000, val - 0x1000000, val)
        data = val.astype(np.float32) / 8388608.0
    elif sw == 4:
        data = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    else:
        raise ValueError(f"Unsupported WAV sample width: {sw} bytes")
    if ch > 1:
        data = data.reshape(-1, ch).mean(axis=1)
    return data, sr


def resample_to_16k(mono: np.ndarray, sr: int) -> np.ndarray:
    """任意のサンプリングレートを 16kHz float32 へリサンプリングする."""
    if sr == 16000:
        return mono.astype(np.float32)
    from math import gcd

    g = gcd(16000, sr)
    return sig.resample_poly(mono, 16000 // g, sr // g).astype(np.float32)


def detect_rms_segments(
    mono: np.ndarray,
    sr: int,
    *,
    rms_threshold: float = 0.020,
    min_gap_sec: float = 0.20,
    min_dur_sec: float = 0.20,
) -> list[dict[str, float]]:
    """50ms 窓 RMS から有音フレーズ区間を検出する."""
    hop = max(1, sr // 20)
    n_frames = len(mono) // hop
    if n_frames == 0:
        return []
    rms = np.sqrt(np.mean(mono[: n_frames * hop].reshape(n_frames, hop) ** 2, axis=1))
    active = rms > rms_threshold
    min_gap_frames = max(1, round(min_gap_sec / 0.05))
    min_dur_frames = max(1, round(min_dur_sec / 0.05))

    segs: list[dict[str, float]] = []
    start: int | None = None
    gap = 0
    for i, flag in enumerate(active):
        if flag:
            if start is None:
                start = i
            gap = 0
        elif start is not None:
            gap += 1
            if gap >= min_gap_frames:
                end = i - gap + 1
                if end - start >= min_dur_frames:
                    segs.append(
                        {
                            "start": round(start * 0.05, 2),
                            "end": round(end * 0.05, 2),
                            "dur": round((end - start) * 0.05, 2),
                        }
                    )
                start = None
                gap = 0
    if start is not None:
        end = n_frames - gap
        if end - start >= min_dur_frames:
            segs.append(
                {
                    "start": round(start * 0.05, 2),
                    "end": round(end * 0.05, 2),
                    "dur": round((end - start) * 0.05, 2),
                }
            )
    return segs


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Suno Lead Vocal WAV から Whisper 単語タイムスタンプと RMS 区間を抽出する。"
    )
    parser.add_argument("--lead-wav", type=pathlib.Path, required=True, help="仮歌 WAV パス")
    parser.add_argument("--out-json", type=pathlib.Path, required=True, help="解析結果 JSON 出力先")
    parser.add_argument("--model", default="small", help="faster-whisper モデル名 (既定: small)")
    parser.add_argument("--language", default="ja", help="認識言語コード (既定: ja)")
    parser.add_argument("--prompt", default="", help="初期プロンプト（ひらがな歌詞など）")
    parser.add_argument(
        "--prompt-file", type=pathlib.Path, default=None, help="初期プロンプト UTF-8 ファイル"
    )
    parser.add_argument(
        "--rms-threshold", type=float, default=0.020, help="RMS 区切り閾値 (既定: 0.020)"
    )
    parser.add_argument(
        "--min-gap", type=float, default=0.20, help="区間結合の最小無音秒数 (既定: 0.20)"
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    from faster_whisper import WhisperModel

    prompt_text = args.prompt.strip()
    if args.prompt_file is not None:
        prompt_text = args.prompt_file.read_text(encoding="utf-8").strip()

    mono, sr = read_wav_mono(args.lead_wav)
    rms_segments = detect_rms_segments(
        mono,
        sr,
        rms_threshold=args.rms_threshold,
        min_gap_sec=args.min_gap,
    )
    print(f"Detected {len(rms_segments)} RMS segments:")
    for idx, seg in enumerate(rms_segments):
        print(f"  {idx:02d}: {seg['start']:6.2f}s - {seg['end']:6.2f}s (dur={seg['dur']:4.2f}s)")

    # PyAV 互換問題を避けるため 16kHz numpy 配列を直接渡す
    audio_16k = resample_to_16k(mono, sr)
    model = WhisperModel(args.model, device="cpu", compute_type="int8")
    segments, _ = model.transcribe(
        audio_16k,
        language=args.language,
        word_timestamps=True,
        vad_filter=False,
        initial_prompt=prompt_text or None,
    )

    whisper_segments: list[dict[str, object]] = []
    print("\nWhisper segments:")
    for seg in segments:
        words = [
            {"w": w.word, "s": round(w.start, 3), "e": round(w.end, 3)} for w in (seg.words or [])
        ]
        whisper_segments.append(
            {
                "start": round(seg.start, 3),
                "end": round(seg.end, 3),
                "text": seg.text,
                "words": words,
            }
        )
        print(f"  [{seg.start:6.2f} - {seg.end:6.2f}] {seg.text}")
        if words:
            joined = " | ".join(f"{w['w']}({w['s']:.2f}-{w['e']:.2f})" for w in words)
            print(f"    {joined}")

    payload = {
        "lead_wav": str(args.lead_wav),
        "sample_rate": sr,
        "duration_sec": round(len(mono) / sr, 3),
        "rms_segments": rms_segments,
        "whisper_segments": whisper_segments,
    }
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nSaved alignment JSON to {args.out_json}")


if __name__ == "__main__":
    main()
