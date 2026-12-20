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
    VOICE_ID_JF_GONGITSUNE,
    VOICE_ID_JF_TEBUKURO,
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
    split_tts_sentences,
)
from shogi_mcp.audio.tts_backend import (
    VOICE_MAX_GAIN,
    VOICE_PEAK_CEILING,
    VOICE_SILENCE_RMS_FLOOR,
    VOICE_SOFT_LIMITER_KNEE,
    VOICE_TARGET_RMS,
    _float_pcm_to_wav_bytes,
)


def test_japanese_voice_options_match_five_voices() -> None:
    option_ids = tuple(opt.voice_id for opt in JAPANESE_VOICE_OPTIONS)
    assert option_ids == JAPANESE_VOICE_IDS
    assert len(option_ids) == 5
    assert all(opt.label.strip() for opt in JAPANESE_VOICE_OPTIONS)
    labels_by_id = {opt.voice_id: opt.label for opt in JAPANESE_VOICE_OPTIONS}
    assert "かなで" in labels_by_id[VOICE_ID_JF_ALPHA]
    assert "アリス" not in labels_by_id[VOICE_ID_JF_GONGITSUNE]
    assert "アリス" in labels_by_id[VOICE_ID_JF_TEBUKURO]
    assert "セバスチャン" in labels_by_id[VOICE_ID_JM_KUMO]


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


def _decode_wav_float(wav_bytes: bytes) -> np.ndarray:
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getsampwidth() == 2
        assert wf.getframerate() == KOKORO_SAMPLE_RATE
        raw = wf.readframes(wf.getnframes())
    return np.frombuffer(raw, dtype=np.int16).astype(np.float64) / 32767.0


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


def test_float_pcm_normalizes_quiet_wave_to_target_rms() -> None:
    t = np.linspace(0.0, 0.1, 2400, endpoint=False, dtype=np.float32)
    quiet = (0.07 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
    raw_rms = float(np.sqrt(np.mean(quiet.astype(np.float64) ** 2)))
    assert raw_rms < VOICE_TARGET_RMS

    wav_bytes = _float_pcm_to_wav_bytes(quiet)
    out = _decode_wav_float(wav_bytes)
    out_rms = float(np.sqrt(np.mean(out * out)))
    assert out_rms == pytest.approx(VOICE_TARGET_RMS, abs=0.005)
    assert float(np.max(np.abs(out))) <= VOICE_PEAK_CEILING + 1e-4


def test_float_pcm_soft_limits_loud_spikes_below_ceiling() -> None:
    t = np.linspace(0.0, 0.1, 2400, endpoint=False, dtype=np.float32)
    # 通常ボイス RMS に突発的な大スパイク（> 1.0）を混入させた波形（jm_kumo 型）
    spiky = (0.14 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
    spiky[100] = 2.0
    spiky[200] = -2.5

    wav_spiky = _float_pcm_to_wav_bytes(spiky)
    out_spiky = _decode_wav_float(wav_spiky)
    peak_spiky = float(np.max(np.abs(out_spiky)))
    assert peak_spiky <= VOICE_PEAK_CEILING + 1e-4
    assert peak_spiky > 0.80

    # 全体が大音量のサイン波でもクリッピングせず上限以下に収まること
    loud = (1.5 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
    wav_loud = _float_pcm_to_wav_bytes(loud)
    out_loud = _decode_wav_float(wav_loud)
    assert float(np.max(np.abs(out_loud))) <= VOICE_PEAK_CEILING + 1e-4
    out_loud_rms = float(np.sqrt(np.mean(out_loud * out_loud)))
    assert out_loud_rms == pytest.approx(VOICE_TARGET_RMS, abs=0.005)


def test_float_pcm_does_not_amplify_silence_or_tiny_noise() -> None:
    silence = np.zeros(2400, dtype=np.float32)
    out_silence = _decode_wav_float(_float_pcm_to_wav_bytes(silence))
    assert float(np.max(np.abs(out_silence))) == 0.0

    tiny_amp = float(VOICE_SILENCE_RMS_FLOOR * 0.5)
    t = np.linspace(0.0, 0.1, 2400, endpoint=False, dtype=np.float32)
    tiny_noise = (tiny_amp * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
    out_tiny = _decode_wav_float(_float_pcm_to_wav_bytes(tiny_noise))
    assert float(np.max(np.abs(out_tiny))) <= tiny_amp + (1.0 / 32767.0)


def test_float_pcm_caps_gain_and_sanitizes_invalid_samples() -> None:
    assert _float_pcm_to_wav_bytes(np.array([], dtype=np.float32)) == b""

    t = np.linspace(0.0, 0.1, 2400, endpoint=False, dtype=np.float32)
    very_quiet = (0.01 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
    raw_rms = float(np.sqrt(np.mean(very_quiet.astype(np.float64) ** 2)))
    out_quiet = _decode_wav_float(_float_pcm_to_wav_bytes(very_quiet))
    out_rms = float(np.sqrt(np.mean(out_quiet * out_quiet)))
    assert out_rms == pytest.approx(raw_rms * VOICE_MAX_GAIN, abs=0.002)

    corrupted = np.array([np.nan, np.inf, -np.inf, 0.2, -0.2], dtype=np.float32)
    out_corrupted = _decode_wav_float(_float_pcm_to_wav_bytes(corrupted))
    assert np.all(np.isfinite(out_corrupted))
    assert float(np.max(np.abs(out_corrupted))) <= VOICE_PEAK_CEILING + 1e-4


def test_float_pcm_linear_region_and_shape_boundaries() -> None:
    # 1. VOICE_SOFT_LIMITER_KNEE 未満の波形は非線形圧縮されず線形透過すること
    t = np.linspace(0.0, 0.1, 2400, endpoint=False, dtype=np.float32)
    linear_wave = (0.10 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
    raw_rms = float(np.sqrt(np.mean(linear_wave.astype(np.float64) ** 2)))
    expected_gain = min(VOICE_TARGET_RMS / raw_rms, VOICE_MAX_GAIN)
    expected = linear_wave.astype(np.float64) * expected_gain
    assert float(np.max(np.abs(expected))) < VOICE_SOFT_LIMITER_KNEE

    out_linear = _decode_wav_float(_float_pcm_to_wav_bytes(linear_wave))
    assert np.allclose(out_linear, expected, atol=1.5 / 32767.0)

    # 2. 2D 配列入力 (1, N) でも 1D 入力と同一の WAV を生成すること
    wav_1d = _float_pcm_to_wav_bytes(linear_wave)
    wav_2d = _float_pcm_to_wav_bytes(linear_wave.reshape(1, -1))
    assert wav_2d == wav_1d

    # 3. 1 サンプル波形でも例外なく目標レベル／上限内に収まること
    out_single_quiet = _decode_wav_float(
        _float_pcm_to_wav_bytes(np.array([0.05], dtype=np.float32))
    )
    assert out_single_quiet.shape == (1,)
    assert float(out_single_quiet[0]) == pytest.approx(VOICE_TARGET_RMS, abs=1.5 / 32767.0)

    out_single_loud = _decode_wav_float(_float_pcm_to_wav_bytes(np.array([2.0], dtype=np.float32)))
    assert out_single_loud.shape == (1,)
    assert abs(float(out_single_loud[0])) <= VOICE_PEAK_CEILING + 1e-4


def test_split_tts_sentences_handles_japanese_boundaries() -> None:
    assert split_tts_sentences("") == []
    assert split_tts_sentences("。！？") == []
    assert split_tts_sentences("こんにちは") == ["こんにちは"]
    assert split_tts_sentences("お見事です！次の一手を考えます。よろしくお願いしますね？") == [
        "お見事です！",
        "次の一手を考えます。",
        "よろしくお願いしますね？",
    ]
    # 連続終止符や閉じ括弧は直前の文に残す
    assert split_tts_sentences("本当に！？「勝ちました！」お疲れさまです。") == [
        "本当に！？",
        "「勝ちました！」",
        "お疲れさまです。",
    ]
    # 改行区切りにも対応し、記号のみの断片はスキップする
    assert split_tts_sentences("一行目です\n…\n二行目です。") == [
        "一行目です",
        "二行目です。",
    ]


def test_kokoro_backend_warmup_and_session_options(tmp_path: Path) -> None:
    model_file = tmp_path / KOKORO_MODEL_FILENAME
    voices_file = tmp_path / KOKORO_VOICES_FILENAME
    model_file.write_bytes(b"onnx-stub")
    voices_file.write_bytes(b"npz-stub")
    paths = TtsModelPaths(model_file, voices_file, source="test")

    created_sessions: list[tuple[_FakeOrtSession, Any]] = []
    fake_voices = _FakeVoices()

    class _FakeOptLevel:
        ORT_ENABLE_ALL = "ALL"

    class _FakeExecMode:
        ORT_SEQUENTIAL = "SEQ"

    class _FakeSessionOptions:
        def __init__(self) -> None:
            self.graph_optimization_level: Any = None
            self.execution_mode: Any = None
            self.inter_op_num_threads = -1
            self.intra_op_num_threads = -1
            self.configs: dict[str, str] = {}

        def add_session_config_entry(self, key: str, value: str) -> None:
            self.configs[key] = value

    class _FakeOrtWithOptions:
        SessionOptions = _FakeSessionOptions
        GraphOptimizationLevel = _FakeOptLevel
        ExecutionMode = _FakeExecMode

        @staticmethod
        def InferenceSession(
            path: str,
            sess_options: Any = None,
            providers: list[str] | None = None,
        ) -> _FakeOrtSession:
            sess = _FakeOrtSession(path, providers or [])
            created_sessions.append((sess, sess_options))
            return sess

    def _fake_import(name: str) -> Any:
        if name == "onnxruntime":
            return _FakeOrtWithOptions
        if name == "numpy":
            return np
        if name == "pyopenjtalk":
            return _FakeOpenJTalk
        raise ImportError(name)

    # モデル欠損時は安全に False を返す
    missing = KokoroOnnxTtsBackend(
        model_paths=TtsModelPaths(tmp_path / "missing.onnx", tmp_path / "missing.bin", "test")
    )
    assert missing.warmup() is False

    backend = KokoroOnnxTtsBackend(model_paths=paths)
    with (
        patch("shogi_mcp.audio.tts_backend.importlib.import_module", side_effect=_fake_import),
        patch("numpy.load", return_value=fake_voices),
    ):
        assert backend.warmup() is True
        # 二重呼び出しはセッション再生成・再推論を行わず即 True
        assert backend.warmup() is True

    assert len(created_sessions) == 1
    sess, opts = created_sessions[0]
    assert opts is not None
    assert opts.graph_optimization_level == "ALL"
    assert opts.execution_mode == "SEQ"
    assert opts.inter_op_num_threads == 1
    assert opts.intra_op_num_threads == 0
    assert opts.configs["session.intra_op.allow_spinning"] == "0"
    assert len(sess.calls) == 1

    backend.close()
    assert backend._warmed_up is False


def test_build_session_options_isolates_config_entry_error_and_warmup_close_guard(
    tmp_path: Path,
) -> None:
    from shogi_mcp.audio.tts_backend import _build_session_options

    class _RaisingOpts:
        def __init__(self) -> None:
            self.graph_optimization_level: Any = None
            self.execution_mode: Any = None
            self.inter_op_num_threads = -1
            self.intra_op_num_threads = -1

        def add_session_config_entry(self, _key: str, _value: str) -> None:
            raise RuntimeError("unsupported option")

    class _FakeOrtRaising:
        SessionOptions = _RaisingOpts

    opts = _build_session_options(_FakeOrtRaising)
    assert opts is not None
    assert opts.inter_op_num_threads == 1
    assert opts.intra_op_num_threads == 0

    # _ensure_loaded() 後にロック取得前に close() された想定でも例外を出さず False を返す
    model_file = tmp_path / KOKORO_MODEL_FILENAME
    voices_file = tmp_path / KOKORO_VOICES_FILENAME
    model_file.write_bytes(b"m")
    voices_file.write_bytes(b"v")
    backend = KokoroOnnxTtsBackend(model_paths=TtsModelPaths(model_file, voices_file, "test"))
    with (
        patch.object(backend, "is_available", return_value=True),
        patch.object(backend, "_ensure_loaded", return_value=True),
    ):
        assert backend.warmup() is False
