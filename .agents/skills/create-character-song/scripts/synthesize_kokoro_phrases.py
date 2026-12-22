"""Shogi_MCP 内蔵 Kokoro-82M TTS バックエンドでフレーズ別 WAV 群を生成するヘルパー.

実行例:
    uv run python .agents/skills/create-character-song/scripts/synthesize_kokoro_phrases.py \
        --character kanade \
        --phrases-json phrases.json \
        --out-dir kokoro_phrases \
        --spoken-outro-text "……悪くなかった。また、指そう。"
"""

from __future__ import annotations

import argparse
import io
import json
import pathlib
import sys
import wave

CHARACTER_VOICE_MAP: dict[str, str] = {
    "kanade": "jf_alpha",
    "alice": "jf_tebukuro",
    "sebastian": "jm_kumo",
}


def find_repo_src(start: pathlib.Path) -> pathlib.Path:
    """スクリプト位置またはカレントから Shogi_MCP の src/ ディレクトリを探索する."""
    for base in (start.resolve(), pathlib.Path.cwd().resolve()):
        for candidate in (base, *base.parents):
            src_dir = candidate / "src"
            if (src_dir / "shogi_mcp" / "audio" / "tts_backend.py").is_file():
                return src_dir
    raise FileNotFoundError("Shogi_MCP の src/shogi_mcp/audio/tts_backend.py が見つかりません。")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Kokoro-82M でフレーズごとの WAV 音声とメタデータ JSON を生成する。"
    )
    parser.add_argument(
        "--character",
        choices=sorted(CHARACTER_VOICE_MAP.keys()),
        default=None,
        help="Shogi_MCP キャラクター ID (kanade / alice / sebastian)",
    )
    parser.add_argument("--voice-id", default=None, help="Kokoro ボイス ID を直接指定する場合")
    parser.add_argument(
        "--phrases-json", type=pathlib.Path, required=True, help="入力フレーズ JSON"
    )
    parser.add_argument(
        "--out-dir", type=pathlib.Path, required=True, help="生成 WAV 出力ディレクトリ"
    )
    parser.add_argument(
        "--out-json", type=pathlib.Path, default=None, help="更新後メタデータ JSON 出力先"
    )
    parser.add_argument(
        "--default-speed", type=float, default=0.72, help="speed 未指定時の既定話速 (既定: 0.72)"
    )
    parser.add_argument("--spoken-outro-text", default="", help="任意の生アウトロセリフ文字列")
    parser.add_argument(
        "--spoken-outro-speed", type=float, default=1.00, help="生アウトロ話速 (既定: 1.00)"
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.voice_id:
        voice_id = args.voice_id
    elif args.character:
        voice_id = CHARACTER_VOICE_MAP[args.character]
    else:
        raise ValueError("--character または --voice-id のいずれかを指定してください。")

    src_dir = find_repo_src(pathlib.Path(__file__))
    sys.path.insert(0, str(src_dir))
    from shogi_mcp.audio.tts_backend import KokoroOnnxTtsBackend, resolve_tts_model_paths

    model_paths = resolve_tts_model_paths()
    backend = KokoroOnnxTtsBackend(model_paths=model_paths)
    if not backend.is_available():
        raise RuntimeError(
            f"Kokoro TTS バックエンドが利用できません。モデル配置を確認してください: {model_paths}"
        )

    phrases = json.loads(args.phrases_json.read_text(encoding="utf-8"))
    if not isinstance(phrases, list) or not phrases:
        raise ValueError("phrases-json は 1 件以上の配列である必要があります。")

    args.out_dir.mkdir(parents=True, exist_ok=True)
    updated: list[dict[str, object]] = []
    for item in phrases:
        pid = str(item["id"])
        text = str(item["text"])
        start = float(item["start"])
        end = float(item["end"])
        speed = float(item.get("speed", args.default_speed))
        wav_bytes = backend.synthesize(text, voice_id, speed)
        if not wav_bytes:
            raise RuntimeError(f"TTS 合成に失敗しました: id={pid}, text={text!r}")

        out_wav = args.out_dir / f"phrase_{pid}.wav"
        out_wav.write_bytes(wav_bytes)
        with wave.open(io.BytesIO(wav_bytes), "rb") as w:
            sr = w.getframerate()
            nf = w.getnframes()
        dur = nf / sr
        target_dur = max(0.01, end - start)
        ratio = target_dur / max(0.01, dur)
        hint = "  [NOTE: 引き伸ばし大きめ -> 文節分割か低速化推奨]" if ratio > 1.25 else ""
        if ratio < 0.65:
            hint = "  [NOTE: 圧縮大きめ -> 話速を上げるか文節調整推奨]"
        print(
            f"{pid}: voice={voice_id} kokoro={dur:.2f}s / target={target_dur:.2f}s "
            f"(ratio={ratio:.2f}x) | {text}{hint}"
        )

        rec = dict(item)
        rec["voice_id"] = voice_id
        rec["speed"] = speed
        rec["kokoro_wav"] = str(out_wav)
        rec["kokoro_sr"] = sr
        rec["kokoro_dur"] = round(dur, 3)
        updated.append(rec)

    if args.spoken_outro_text.strip():
        outro_bytes = backend.synthesize(
            args.spoken_outro_text.strip(), voice_id, args.spoken_outro_speed
        )
        if not outro_bytes:
            raise RuntimeError("生アウトロセリフの TTS 合成に失敗しました。")
        outro_path = args.out_dir / "outro_spoken.wav"
        outro_path.write_bytes(outro_bytes)
        print(f"Generated spoken outro: {outro_path} ({len(outro_bytes)} bytes)")

    out_json = args.out_json or (args.out_dir / "phrases_with_wav.json")
    out_json.write_text(json.dumps(updated, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Saved metadata JSON to {out_json}")


if __name__ == "__main__":
    main()
