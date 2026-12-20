"""内蔵 TTS バックエンド（モデル解決・フォールバック・音素変換・モック推論）の単体テスト (#104)."""

from __future__ import annotations

import io
import json
import sys
import wave
from pathlib import Path
from typing import Any
from unittest.mock import patch

import numpy as np
import pytest

from shogi_mcp.application.persona import (
    JAPANESE_VOICE_IDS,
    VOICE_ID_JF_ALPHA,
    VOICE_ID_JM_KUMO,
)
from shogi_mcp.audio import (
    JAPANESE_VOICE_OPTIONS,
    KOKORO_MODEL_FILENAME,
    KOKORO_SAMPLE_RATE,
    KOKORO_VOICES_FILENAME,
    KokoroOnnxTtsBackend,
    TtsModelPaths,
    hiragana_to_kokoro_ipa,
    japanese_to_kokoro_phonemes,
    resolve_tts_model_paths,
)


def test_japanese_voice_options_match_five_voices() -> None:
    option_ids = tuple(opt.voice_id for opt in JAPANESE_VOICE_OPTIONS)
    assert option_ids == JAPANESE_VOICE_IDS
    assert len(option_ids) == 5
    assert all(opt.label.strip() for opt in JAPANESE_VOICE_OPTIONS)


def test_resolve_tts_model_paths_priority(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. 明示 search_dirs の優先順
    first_dir = tmp_path / "first"
    second_dir = tmp_path / "second"
    first_dir.mkdir()
    second_dir.mkdir()
    (first_dir / KOKORO_MODEL_FILENAME).write_bytes(b"only-model")
    (second_dir / KOKORO_MODEL_FILENAME).write_bytes(b"model")
    (second_dir / KOKORO_VOICES_FILENAME).write_bytes(b"voices")

    resolved = resolve_tts_model_paths([first_dir, second_dir])
    assert resolved.exists is True
    assert resolved.source == "custom[1]"
    assert resolved.model_path == second_dir / KOKORO_MODEL_FILENAME
    assert resolved.voices_path == second_dir / KOKORO_VOICES_FILENAME

    # 2. 全候補欠損時も例外を出さず exists=False を返す
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    missing = resolve_tts_model_paths([empty_dir])
    assert missing.exists is False
    assert missing.source == "custom[0]"

    # 3. _MEIPASS 優先解決
    fake_meipass = tmp_path / "meipass"
    frozen_tts = fake_meipass / "shogi_mcp" / "assets" / "audio" / "tts"
    frozen_tts.mkdir(parents=True)
    (frozen_tts / KOKORO_MODEL_FILENAME).write_bytes(b"m")
    (frozen_tts / KOKORO_VOICES_FILENAME).write_bytes(b"v")
    monkeypatch.setattr(sys, "_MEIPASS", str(fake_meipass), raising=False)
    meipass_resolved = resolve_tts_model_paths()
    assert meipass_resolved.exists is True
    assert meipass_resolved.source == "meipass"


def test_missing_model_falls_back_safely_without_raising(tmp_path: Path) -> None:
    paths = TtsModelPaths(
        model_path=tmp_path / KOKORO_MODEL_FILENAME,
        voices_path=tmp_path / KOKORO_VOICES_FILENAME,
        source="test",
    )
    backend = KokoroOnnxTtsBackend(model_paths=paths)
    assert backend.is_available() is False
    assert backend.synthesize("こんにちは", VOICE_ID_JF_ALPHA, 1.0) == b""


def test_hiragana_to_kokoro_ipa_and_openjtalk_integration() -> None:
    ipa = hiragana_to_kokoro_ipa("ななろくふ。")
    assert ipa
    assert "." in ipa

    import pyopenjtalk

    phonemes = japanese_to_kokoro_phonemes("ななろくふ、おうてですわ！", pyopenjtalk)
    assert phonemes
    assert "," in phonemes
    assert "!" in phonemes

    # pyopenjtalk が pron="、" に潰す記号類も surface 優先で正しく変換されること
    assert japanese_to_kokoro_phonemes("あ。い。", pyopenjtalk) == "a. i."
    assert japanese_to_kokoro_phonemes("「あ」", pyopenjtalk) == "“a”"
    assert japanese_to_kokoro_phonemes("『あ』", pyopenjtalk) == "“a”"
    assert japanese_to_kokoro_phonemes("あ…い", pyopenjtalk) == "a … i"
    assert japanese_to_kokoro_phonemes("あ〜い", pyopenjtalk) == "a — i"
    assert japanese_to_kokoro_phonemes("あ：い", pyopenjtalk) == "a: i"
    assert japanese_to_kokoro_phonemes("あ；い", pyopenjtalk) == "a; i"
    assert japanese_to_kokoro_phonemes("あ（い）", pyopenjtalk) == "a (i)"
    assert japanese_to_kokoro_phonemes("あ・い", pyopenjtalk) == "a i"
    assert japanese_to_kokoro_phonemes("あ？い！", pyopenjtalk) == "a? i!"
    assert japanese_to_kokoro_phonemes("あ、い", pyopenjtalk) == "a, i"


class _FakeInputMeta:
    def __init__(self, name: str, type_str: str) -> None:
        self.name = name
        self.type = type_str


class _FakeModelMeta:
    def __init__(self, vocab: dict[str, int] | None = None) -> None:
        self.custom_metadata_map: dict[str, str] = {}
        if vocab is not None:
            self.custom_metadata_map["vocab"] = json.dumps(vocab)


class _FakeOrtSession:
    def __init__(self, model_path: str, providers: list[str]) -> None:
        self.model_path = model_path
        self.providers = providers
        self.calls: list[dict[str, Any]] = []

    def get_modelmeta(self) -> _FakeModelMeta:
        return _FakeModelMeta()

    def get_inputs(self) -> list[_FakeInputMeta]:
        return [
            _FakeInputMeta("input_ids", "tensor(int64)"),
            _FakeInputMeta("style", "tensor(float)"),
            _FakeInputMeta("speed", "tensor(float)"),
        ]

    def run(self, _output_names: Any, inputs: dict[str, Any]) -> list[np.ndarray]:
        self.calls.append(inputs)
        # 240 サンプル（10ms）のサイン波を返す
        t = np.linspace(0.0, 0.01, 240, endpoint=False, dtype=np.float32)
        wave_arr = (0.25 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
        return [wave_arr]


class _FakeVoices:
    def __init__(self, *, shape: tuple[int, ...] = (128, 1, 4)) -> None:
        self.files = [VOICE_ID_JF_ALPHA, VOICE_ID_JM_KUMO]
        self.closed = False
        self.access_counts: dict[str, int] = {}
        self._shape = shape

    def __getitem__(self, key: str) -> np.ndarray:
        self.access_counts[key] = self.access_counts.get(key, 0) + 1
        val = 1.0 if key == VOICE_ID_JF_ALPHA else 2.0
        return np.full(self._shape, val, dtype=np.float32)

    def close(self) -> None:
        self.closed = True


class _FakeOpenJTalk:
    @staticmethod
    def run_frontend(text: str) -> list[dict[str, str]]:
        return [{"string": text, "pron": "ナナロクフ"}]


def test_kokoro_backend_mocked_lazy_load_and_wav_generation(tmp_path: Path) -> None:
    model_file = tmp_path / KOKORO_MODEL_FILENAME
    voices_file = tmp_path / KOKORO_VOICES_FILENAME
    model_file.write_bytes(b"onnx-stub")
    voices_file.write_bytes(b"npz-stub")
    paths = TtsModelPaths(model_file, voices_file, source="test")

    created_sessions: list[_FakeOrtSession] = []
    fake_voices = _FakeVoices()

    class _FakeOrtModule:
        @staticmethod
        def InferenceSession(path: str, providers: list[str]) -> _FakeOrtSession:
            sess = _FakeOrtSession(path, providers)
            created_sessions.append(sess)
            return sess

    def _fake_import(name: str) -> Any:
        if name == "onnxruntime":
            return _FakeOrtModule
        if name == "numpy":
            return np
        if name == "pyopenjtalk":
            return _FakeOpenJTalk
        raise ImportError(name)

    backend = KokoroOnnxTtsBackend(model_paths=paths)
    # 初期化時点では遅延ロードされセッション未生成
    assert created_sessions == []
    assert backend.is_available() is True

    with (
        patch("shogi_mcp.audio.tts_backend.importlib.import_module", side_effect=_fake_import),
        patch("numpy.load", return_value=fake_voices),
    ):
        wav_bytes = backend.synthesize("▲７六歩", VOICE_ID_JM_KUMO, 1.1)

    assert len(created_sessions) == 1
    assert created_sessions[0].providers == ["CPUExecutionProvider"]
    assert len(created_sessions[0].calls) == 1
    call = created_sessions[0].calls[0]
    assert call["input_ids"].dtype == np.int64
    assert float(call["style"].ravel()[0]) == pytest.approx(2.0)
    assert float(call["speed"][0]) == pytest.approx(1.1)

    # 返却バイト列が妥当な 24kHz 16bit mono WAV であること
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getsampwidth() == 2
        assert wf.getframerate() == KOKORO_SAMPLE_RATE
        assert wf.getnframes() == 240

    # 記号・URL のみなら空 bytes（推論を走らせない）
    assert backend.synthesize("https://example.com 🔥", VOICE_ID_JF_ALPHA, 1.0) == b""
    assert len(created_sessions[0].calls) == 1

    # 未知ボイス ID は既定値（jf_alpha）へ安全フォールバック
    wav_fallback = backend.synthesize("テスト", "unknown_voice", 9.9)
    assert wav_fallback
    assert float(created_sessions[0].calls[-1]["style"].ravel()[0]) == pytest.approx(1.0)
    assert float(created_sessions[0].calls[-1]["speed"][0]) == pytest.approx(1.6)

    # 同一話者への連続推論でも .npz キャッシュにより __getitem__ は 1 回のみ
    assert backend.synthesize("もう一度", VOICE_ID_JM_KUMO, 1.0)
    assert fake_voices.access_counts[VOICE_ID_JM_KUMO] == 1
    assert fake_voices.access_counts[VOICE_ID_JF_ALPHA] == 1

    backend.close()
    assert fake_voices.closed is True
    assert backend._voice_cache == {}


def test_kokoro_backend_reshapes_1d_style_vector_to_2d(tmp_path: Path) -> None:
    model_file = tmp_path / KOKORO_MODEL_FILENAME
    voices_file = tmp_path / KOKORO_VOICES_FILENAME
    model_file.write_bytes(b"onnx-stub")
    voices_file.write_bytes(b"npz-stub")
    paths = TtsModelPaths(model_file, voices_file, source="test")

    created_sessions: list[_FakeOrtSession] = []
    fake_voices = _FakeVoices(shape=(128, 4))

    class _FakeOrtModule:
        @staticmethod
        def InferenceSession(path: str, providers: list[str]) -> _FakeOrtSession:
            sess = _FakeOrtSession(path, providers)
            created_sessions.append(sess)
            return sess

    def _fake_import(name: str) -> Any:
        if name == "onnxruntime":
            return _FakeOrtModule
        if name == "numpy":
            return np
        if name == "pyopenjtalk":
            return _FakeOpenJTalk
        raise ImportError(name)

    backend = KokoroOnnxTtsBackend(model_paths=paths)
    with (
        patch("shogi_mcp.audio.tts_backend.importlib.import_module", side_effect=_fake_import),
        patch("numpy.load", return_value=fake_voices),
    ):
        assert backend.synthesize("▲７六歩", VOICE_ID_JF_ALPHA, 1.0)

    assert created_sessions[0].calls[0]["style"].shape == (1, 4)
    backend.close()


def test_kokoro_backend_load_failure_disables_gracefully(tmp_path: Path) -> None:
    model_file = tmp_path / KOKORO_MODEL_FILENAME
    voices_file = tmp_path / KOKORO_VOICES_FILENAME
    model_file.write_bytes(b"corrupt")
    voices_file.write_bytes(b"corrupt")
    backend = KokoroOnnxTtsBackend(model_paths=TtsModelPaths(model_file, voices_file, "test"))

    with patch(
        "shogi_mcp.audio.tts_backend.importlib.import_module",
        side_effect=RuntimeError("load boom"),
    ):
        assert backend.synthesize("こんにちは", VOICE_ID_JF_ALPHA, 1.0) == b""

    assert backend.is_available() is False
