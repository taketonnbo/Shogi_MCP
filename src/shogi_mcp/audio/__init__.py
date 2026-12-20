"""オフライン音声合成（内蔵 TTS）および将棋読み補正モジュール."""

from shogi_mcp.audio.shogi_reading import normalize_for_tts
from shogi_mcp.audio.tts_backend import (
    JAPANESE_VOICE_OPTIONS,
    KOKORO_DEFAULT_VOCAB,
    KOKORO_MODEL_FILENAME,
    KOKORO_SAMPLE_RATE,
    KOKORO_VOICES_FILENAME,
    MAX_PHONEME_LENGTH,
    KokoroOnnxTtsBackend,
    TtsBackend,
    TtsModelPaths,
    VoiceOption,
    hiragana_to_kokoro_ipa,
    japanese_to_kokoro_phonemes,
    resolve_tts_model_paths,
    split_tts_sentences,
)

__all__ = [
    "JAPANESE_VOICE_OPTIONS",
    "KOKORO_DEFAULT_VOCAB",
    "KOKORO_MODEL_FILENAME",
    "KOKORO_SAMPLE_RATE",
    "KOKORO_VOICES_FILENAME",
    "MAX_PHONEME_LENGTH",
    "KokoroOnnxTtsBackend",
    "TtsBackend",
    "TtsModelPaths",
    "VoiceOption",
    "hiragana_to_kokoro_ipa",
    "japanese_to_kokoro_phonemes",
    "normalize_for_tts",
    "resolve_tts_model_paths",
    "split_tts_sentences",
]
