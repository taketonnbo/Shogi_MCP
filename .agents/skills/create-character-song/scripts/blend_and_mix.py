"""WORLD ボコーダー＋スペクトル包絡 DTW＋声色ティルト＋ブレンド（v3_blend_smooth 方式）で
Suno 仮歌＋オケに Kokoro-82M ボイスの質感を自然に乗せてミックスするスクリプト.

実行例:
    uv run --with pyworld --with scipy --with numpy \
        python .agents/skills/create-character-song/scripts/blend_and_mix.py \
        --character kanade \
        --lead-wav "0 Lead Vocal.wav" \
        --inst-wav "1 Lead Vocal.wav" \
        --phrases-json "kokoro_phrases/phrases_with_wav.json" \
        --out-wav "output/kanade_blend_smooth_mix.wav"
"""

from __future__ import annotations

import argparse
import json
import math
import pathlib
import wave

import numpy as np
import pyworld as pw
import scipy.ndimage as ndi
import scipy.signal as sig

WORK_SR = 24000
OUTPUT_SR = 48000
FRAME_PERIOD_MS = 5.0

# キャラ別 F0 レンジ既定値（歌唱 Lead / Kokoro TTS）
CHARACTER_F0_PRESETS: dict[str, tuple[float, float, float, float]] = {
    "kanade": (150.0, 650.0, 120.0, 550.0),
    "alice": (150.0, 680.0, 120.0, 580.0),
    "sebastian": (75.0, 420.0, 65.0, 340.0),
}


def read_wav_float(path: pathlib.Path) -> tuple[np.ndarray, int]:
    """16/24/32-bit PCM WAV を (frames, channels) の float64 配列へ読み込む."""
    with wave.open(str(path), "rb") as w:
        ch = w.getnchannels()
        sw = w.getsampwidth()
        sr = w.getframerate()
        nf = w.getnframes()
        raw = w.readframes(nf)
    if sw == 2:
        data = np.frombuffer(raw, dtype=np.int16).astype(np.float64) / 32768.0
    elif sw == 3:
        b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
        val = (
            b[:, 0].astype(np.int32)
            | (b[:, 1].astype(np.int32) << 8)
            | (b[:, 2].astype(np.int32) << 16)
        )
        val = np.where(val >= 0x800000, val - 0x1000000, val)
        data = val.astype(np.float64) / 8388608.0
    elif sw == 4:
        data = np.frombuffer(raw, dtype=np.int32).astype(np.float64) / 2147483648.0
    else:
        raise ValueError(f"Unsupported WAV sample width: {sw} bytes")
    return (data.reshape(-1, ch) if ch > 1 else data[:, None]), sr


def write_wav_int16(path: pathlib.Path, audio: np.ndarray, sr: int) -> None:
    """float64 配列をクリップ保護付き 16-bit PCM WAV として保存する."""
    if audio.ndim == 1:
        audio = audio[:, None]
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = (np.clip(audio, -0.98, 0.98) * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(pcm.shape[1])
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


def resample_array(audio: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
    """1D または 2D (frames, ch) 配列をポリフェーズリサンプリングする."""
    if src_sr == dst_sr:
        return audio
    g = math.gcd(src_sr, dst_sr)
    return sig.resample_poly(audio, dst_sr // g, src_sr // g, axis=0)


def ensure_stereo(audio: np.ndarray) -> np.ndarray:
    if audio.ndim == 1:
        return np.column_stack([audio, audio])
    if audio.shape[1] == 1:
        return np.column_stack([audio[:, 0], audio[:, 0]])
    return audio[:, :2]


def trim_silence(
    x: np.ndarray, sr: int, thresh_ratio: float = 0.02, pad_ms: float = 25.0
) -> np.ndarray:
    hop = max(1, int(sr * 0.01))
    n = len(x) // hop
    if n < 2:
        return x
    rms = np.sqrt(np.mean(x[: n * hop].reshape(n, hop) ** 2, axis=1))
    thr = max(1e-4, float(rms.max()) * thresh_ratio)
    idx = np.where(rms > thr)[0]
    if len(idx) == 0:
        return x
    pad = int(sr * pad_ms / 1000.0)
    return x[max(0, int(idx[0]) * hop - pad) : min(len(x), int(idx[-1] + 1) * hop + pad)]


def log_band_features(sp: np.ndarray, sr: int, n_bands: int = 16) -> np.ndarray:
    n_frames, n_bins = sp.shape
    freqs = np.linspace(0, sr / 2.0, n_bins)
    edges = np.geomspace(180.0, min(6000.0, sr / 2.0 - 100.0), n_bands + 1)
    bands = np.zeros((n_frames, n_bands), dtype=np.float64)
    for b in range(n_bands):
        mask = (freqs >= edges[b]) & (freqs < edges[b + 1])
        if np.any(mask):
            bands[:, b] = np.log(np.mean(sp[:, mask], axis=1) + 1e-10)
    bc = bands - np.mean(bands, axis=1, keepdims=True)
    bn = (bc - np.mean(bc, axis=0, keepdims=True)) / (np.std(bc, axis=0, keepdims=True) + 1e-6)
    e = np.log(np.mean(sp, axis=1) + 1e-10)
    en = ((e - np.mean(e)) / (np.std(e) + 1e-6))[:, None] * 1.4
    de = np.gradient(en[:, 0])[:, None] * 0.8
    return np.hstack([bn, en, de])


def dtw_align_map(feat_lead: np.ndarray, feat_kokoro: np.ndarray) -> np.ndarray:
    """lead フレーム i に対応する滑らかな単調 kokoro フレーム写像 j(i) を求める."""
    n, m = feat_lead.shape[0], feat_kokoro.shape[0]
    diff = feat_lead[:, None, :] - feat_kokoro[None, :, :]
    dist = np.sqrt(np.mean(diff * diff, axis=2))
    ii = np.linspace(0, 1, n)[:, None]
    jj = np.linspace(0, 1, m)[None, :]
    cost_m = dist + 0.45 * np.abs(ii - jj)

    dp = np.full((n, m), np.inf, dtype=np.float64)
    ptr = np.zeros((n, m), dtype=np.int8)
    dp[0, 0] = cost_m[0, 0]
    for i in range(1, n):
        dp[i, 0] = dp[i - 1, 0] + cost_m[i, 0] + 0.08
        ptr[i, 0] = 1
    for j in range(1, m):
        dp[0, j] = dp[0, j - 1] + cost_m[0, j] + 0.08
        ptr[0, j] = 2

    for i in range(1, n):
        row_c, prev_dp, cur_dp, cur_ptr = cost_m[i], dp[i - 1], dp[i], ptr[i]
        for j in range(1, m):
            c_diag = prev_dp[j - 1]
            c_up = prev_dp[j] + 0.05
            c_left = cur_dp[j - 1] + 0.05
            if c_diag <= c_up and c_diag <= c_left:
                cur_dp[j] = c_diag + row_c[j]
                cur_ptr[j] = 0
            elif c_up <= c_left:
                cur_dp[j] = c_up + row_c[j]
                cur_ptr[j] = 1
            else:
                cur_dp[j] = c_left + row_c[j]
                cur_ptr[j] = 2

    i, j = n - 1, m - 1
    pi, pj = [i], [j]
    while i > 0 or j > 0:
        p = ptr[i, j]
        if p == 0:
            i -= 1
            j -= 1
        elif p == 1:
            i -= 1
        else:
            j -= 1
        pi.append(i)
        pj.append(j)
    pi_arr = np.array(pi[::-1], dtype=np.float64)
    pj_arr = np.array(pj[::-1], dtype=np.float64)
    j_map = np.zeros(n, dtype=np.float64)
    for k in range(n):
        mask = pi_arr == k
        j_map[k] = (
            float(np.mean(pj_arr[mask])) if np.any(mask) else (j_map[k - 1] if k > 0 else 0.0)
        )
    win = min(13, n if n % 2 == 1 else n - 1)
    if win >= 5:
        j_map = sig.savgol_filter(j_map, window_length=win, polyorder=2)
    return np.clip(np.maximum.accumulate(j_map), 0.0, float(m - 1))


def interp_2d_rows(mat: np.ndarray, idx_float: np.ndarray) -> np.ndarray:
    m = mat.shape[0]
    lo = np.floor(idx_float).astype(np.int64)
    hi = np.minimum(lo + 1, m - 1)
    frac = (idx_float - lo)[:, None]
    return mat[lo] * (1.0 - frac) + mat[hi] * frac


def clean_and_fill_f0(f0: np.ndarray, max_gap: int = 8, med_win: int = 7) -> np.ndarray:
    """孤立有声除去・短い無声穴埋め・対数領域スムージングでケロケロを軽減する."""
    out = f0.copy()
    v = out > 0
    if np.sum(v) < 5:
        return out
    cnt = 0
    for i in range(len(v)):
        if v[i]:
            cnt += 1
        else:
            if 0 < cnt <= 2:
                out[i - cnt : i] = 0.0
            cnt = 0
    if 0 < cnt <= 2:
        out[len(v) - cnt :] = 0.0

    v = out > 0
    idx = np.arange(len(out))
    i = 0
    while i < len(v):
        if v[i]:
            i += 1
            continue
        j = i
        while j < len(v) and not v[j]:
            j += 1
        if i > 0 and j < len(v) and (j - i) <= max_gap:
            out[i:j] = np.exp(np.interp(idx[i:j], [i - 1, j], [np.log(out[i - 1]), np.log(out[j])]))
        i = j

    v = out > 0
    i = 0
    while i < len(out):
        if not v[i]:
            i += 1
            continue
        j = i
        while j < len(out) and v[j]:
            j += 1
        if j - i >= med_win:
            log_s = np.log(out[i:j])
            log_s = sig.medfilt(log_s, kernel_size=med_win)
            log_s = ndi.gaussian_filter1d(log_s, sigma=1.2)
            out[i:j] = np.exp(log_s)
        i = j
    return out


def rms_envelope(x: np.ndarray, sr: int, win_ms: float = 35.0) -> np.ndarray:
    win = max(1, int(sr * win_ms / 1000.0))
    return np.sqrt(np.convolve(x * x, np.ones(win) / win, mode="same") + 1e-12)


def compute_global_kokoro_eq_curve(
    lead_mono_24: np.ndarray,
    phrases: list[dict[str, object]],
    sr: int,
    lead_f0_range: tuple[float, float],
    kokoro_f0_range: tuple[float, float],
) -> np.ndarray:
    """全フレーズの有声フレーム平均から、滑らかな「Lead → Kokoro 声色変換カーブ」を求める."""
    eps = 1e-10
    l_specs: list[np.ndarray] = []
    k_specs: list[np.ndarray] = []
    for p in phrases:
        s_idx = max(0, int((float(p["start"]) - 0.04) * sr))
        e_idx = min(len(lead_mono_24), int((float(p["end"]) + 0.04) * sr))
        seg_l = lead_mono_24[s_idx:e_idx]
        f0_l, t_l = pw.harvest(
            seg_l,
            sr,
            f0_floor=lead_f0_range[0],
            f0_ceil=lead_f0_range[1],
            frame_period=FRAME_PERIOD_MS,
        )
        sp_l = pw.cheaptrick(seg_l, f0_l, t_l, sr)
        v_l = f0_l > 0
        if np.any(v_l):
            l_specs.append(np.log(sp_l[v_l] + eps))

        seg_k = trim_silence(read_wav_float(pathlib.Path(str(p["kokoro_wav"])))[0][:, 0], sr)
        f0_k, t_k = pw.harvest(
            seg_k,
            sr,
            f0_floor=kokoro_f0_range[0],
            f0_ceil=kokoro_f0_range[1],
            frame_period=FRAME_PERIOD_MS,
        )
        sp_k = pw.cheaptrick(seg_k, f0_k, t_k, sr)
        v_k = f0_k > 0
        if np.any(v_k):
            k_specs.append(np.log(sp_k[v_k] + eps))

    mean_l = np.mean(np.vstack(l_specs), axis=0)
    mean_k = np.mean(np.vstack(k_specs), axis=0)
    mean_l -= np.mean(mean_l)
    mean_k -= np.mean(mean_k)
    return np.clip(ndi.gaussian_filter1d(mean_k - mean_l, sigma=10.0), -1.8, 1.8)


def apply_freq_tilt_filt(
    audio_24: np.ndarray, eq_log_curve: np.ndarray, sr: int, strength: float
) -> np.ndarray:
    """WORLD 再合成を使わないゼロ位相 FFT フィルタで声色だけを Kokoro に寄せる."""
    n = len(audio_24)
    n_fft = 1 << (n - 1).bit_length()
    spec = np.fft.rfft(audio_24, n=n_fft)
    freqs_fft = np.linspace(0, sr / 2.0, len(spec))
    freqs_eq = np.linspace(0, sr / 2.0, len(eq_log_curve))
    gain_log = np.interp(freqs_fft, freqs_eq, eq_log_curve) * (strength * 0.5)
    taper = np.ones_like(freqs_fft)
    taper[freqs_fft < 120.0] = np.clip(freqs_fft[freqs_fft < 120.0] / 120.0, 0.0, 1.0)
    taper[freqs_fft > 9500.0] = np.clip(
        (12000.0 - freqs_fft[freqs_fft > 9500.0]) / 2500.0, 0.0, 1.0
    )
    return np.fft.irfft(spec * np.exp(gain_log * taper), n=n_fft)[:n]


def synthesize_phrase_blend(
    lead_seg: np.ndarray,
    kokoro_seg: np.ndarray,
    sr: int,
    eq_log_curve: np.ndarray,
    lead_f0_range: tuple[float, float],
    kokoro_f0_range: tuple[float, float],
    *,
    kokoro_weight: float = 0.25,
    tilt_strength: float = 0.90,
) -> np.ndarray:
    """v3_blend_smooth 方式のフレーズ合成."""
    eps = 1e-10
    kokoro_trim = trim_silence(kokoro_seg, sr, thresh_ratio=0.02, pad_ms=25.0)
    f0_l, t_l = pw.harvest(
        lead_seg,
        sr,
        f0_floor=lead_f0_range[0],
        f0_ceil=lead_f0_range[1],
        frame_period=FRAME_PERIOD_MS,
    )
    f0_l = clean_and_fill_f0(f0_l, max_gap=8, med_win=7)
    sp_l = pw.cheaptrick(lead_seg, f0_l, t_l, sr)
    ap_l = pw.d4c(lead_seg, f0_l, t_l, sr)

    f0_k, t_k = pw.harvest(
        kokoro_trim,
        sr,
        f0_floor=kokoro_f0_range[0],
        f0_ceil=kokoro_f0_range[1],
        frame_period=FRAME_PERIOD_MS,
    )
    f0_k = clean_and_fill_f0(f0_k, max_gap=4, med_win=5)
    sp_k = pw.cheaptrick(kokoro_trim, f0_k, t_k, sr)

    j_map = dtw_align_map(log_band_features(sp_l, sr), log_band_features(sp_k, sr))
    sp_k_warp = interp_2d_rows(sp_k, j_map)

    log_sp_l = ndi.gaussian_filter(np.log(sp_l + eps), sigma=(0.7, 0.6))
    log_sp_k = ndi.gaussian_filter(np.log(sp_k_warp + eps), sigma=(1.8, 1.4))
    log_sp_tilt = log_sp_l + (eq_log_curve[None, :] * tilt_strength)
    energy_diff = np.mean(log_sp_l, axis=1, keepdims=True) - np.mean(
        log_sp_k, axis=1, keepdims=True
    )
    log_sp_k_eq = log_sp_k + np.clip(energy_diff, -3.5, 3.5)

    w = float(np.clip(kokoro_weight, 0.0, 1.0))
    sp_mix = np.exp((1.0 - w) * log_sp_tilt + w * log_sp_k_eq)

    y = pw.synthesize(
        np.ascontiguousarray(f0_l, dtype=np.float64),
        np.ascontiguousarray(sp_mix, dtype=np.float64),
        np.ascontiguousarray(ap_l, dtype=np.float64),
        sr,
        frame_period=FRAME_PERIOD_MS,
    )
    if len(y) > len(lead_seg):
        y = y[: len(lead_seg)]
    elif len(y) < len(lead_seg):
        y = np.pad(y, (0, len(lead_seg) - len(y)))

    env_l = rms_envelope(lead_seg, sr, win_ms=35.0)
    env_y = rms_envelope(y, sr, win_ms=35.0)
    gain = np.clip(np.where(env_y > 1e-4, env_l / (env_y + 1e-4), 0.0), 0.0, 2.8)
    win_g = int(sr * 0.035)
    gain = np.convolve(gain, np.ones(win_g) / win_g, mode="same")
    y *= gain

    fade = min(int(sr * 0.02), len(y) // 4)
    if fade > 1:
        y[:fade] *= np.linspace(0.0, 1.0, fade)
        y[-fade:] *= np.linspace(1.0, 0.0, fade)
    return y


def process_vocal_smooth_eq(mono: np.ndarray, sr: int) -> np.ndarray:
    sos_hp = sig.butter(2, 130.0, btype="high", fs=sr, output="sos")
    y = sig.sosfiltfilt(sos_hp, mono)
    sos_harsh = sig.butter(2, [2500.0, 4600.0], btype="band", fs=sr, output="sos")
    y = y - sig.sosfiltfilt(sos_harsh, y) * 0.28
    sos_lp = sig.butter(2, 8800.0, btype="low", fs=sr, output="sos")
    y = sig.sosfiltfilt(sos_lp, y)
    env = rms_envelope(y, sr, win_ms=50.0)
    thr, ratio = 0.085, 2.2
    gain = np.where(env > thr, (thr + (env - thr) / ratio) / (env + 1e-8), 1.0)
    return y * np.clip(gain, 0.42, 1.0)


def add_warm_reverb(mono: np.ndarray, sr: int, wet: float = 0.30) -> np.ndarray:
    delays_l = [0.0297, 0.0371, 0.0437, 0.0531]
    delays_r = [0.0313, 0.0411, 0.0473, 0.0577]
    decays = [0.48, 0.42, 0.36, 0.30]

    def comb_bank(sig_in: np.ndarray, delays: list[float]) -> np.ndarray:
        out = np.zeros_like(sig_in)
        for d, g in zip(delays, decays, strict=True):
            ds = max(1, int(d * sr))
            buf = np.zeros_like(sig_in)
            for k in range(1, 12):
                sh = ds * k
                if sh >= len(sig_in):
                    break
                buf[sh:] += sig_in[:-sh] * (g**k)
            out += buf
        return out / len(delays)

    sos_lp = sig.butter(2, 3200.0, btype="low", fs=sr, output="sos")
    rev_l = sig.sosfilt(sos_lp, comb_bank(mono, delays_l))
    rev_r = sig.sosfilt(sos_lp, comb_bank(mono, delays_r))
    pre = int(0.026 * sr)
    rev_l = np.concatenate([np.zeros(pre), rev_l[:-pre]])
    rev_r = np.concatenate([np.zeros(pre), rev_r[:-pre]])
    dry = mono * (1.0 - wet * 0.22)
    return np.column_stack([dry + rev_l * wet, dry + rev_r * wet])


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "v3_blend_smooth 方式で Kokoro 声質ブレンド歌唱とオケを 1:1 バランスでミックスする。"
        )
    )
    parser.add_argument("--lead-wav", type=pathlib.Path, required=True, help="Suno Lead Vocal WAV")
    parser.add_argument(
        "--inst-wav", type=pathlib.Path, required=True, help="Suno Instrumental WAV"
    )
    parser.add_argument(
        "--phrases-json", type=pathlib.Path, required=True, help="kokoro_wav 入りフレーズ JSON"
    )
    parser.add_argument(
        "--out-wav", type=pathlib.Path, required=True, help="メイン出力ミックス WAV"
    )
    parser.add_argument(
        "--character",
        choices=sorted(CHARACTER_F0_PRESETS.keys()),
        default="kanade",
        help="F0 レンジプリセット (既定: kanade)",
    )
    parser.add_argument("--f0-floor", type=float, default=None, help="Lead F0 下限上書き (Hz)")
    parser.add_argument("--f0-ceil", type=float, default=None, help="Lead F0 上限上書き (Hz)")
    parser.add_argument(
        "--kokoro-f0-floor", type=float, default=None, help="Kokoro F0 下限上書き (Hz)"
    )
    parser.add_argument(
        "--kokoro-f0-ceil", type=float, default=None, help="Kokoro F0 上限上書き (Hz)"
    )
    parser.add_argument(
        "--kokoro-weight", type=float, default=0.25, help="Kokoro スペクトル比率 (既定: 0.25)"
    )
    parser.add_argument(
        "--tilt-strength", type=float, default=0.90, help="声色ティルト強度 (既定: 0.90)"
    )
    parser.add_argument(
        "--reverb-wet", type=float, default=0.30, help="リバーブ Wet 量 (既定: 0.30)"
    )
    parser.add_argument(
        "--target-balance-db",
        type=float,
        default=0.0,
        help="オケ RMS に対するボーカル目標相対音量 dB (既定: 0.0 = 1:1)",
    )
    parser.add_argument(
        "--inst-target-dbfs", type=float, default=-22.3, help="オケ目標 RMS dBFS (既定: -22.3)"
    )
    parser.add_argument(
        "--emit-tilt-only", type=pathlib.Path, default=None, help="比較用ゼロボコーダー版出力先"
    )
    parser.add_argument(
        "--spoken-outro-wav", type=pathlib.Path, default=None, help="任意の生アウトロセリフ WAV"
    )
    parser.add_argument(
        "--spoken-outro-start", type=float, default=None, help="生アウトロ開始時刻 (秒)"
    )
    parser.add_argument(
        "--pad-sec", type=float, default=0.06, help="フレーズ切出し前後余白秒 (既定: 0.06)"
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    preset = CHARACTER_F0_PRESETS[args.character]
    lead_f0_range = (
        args.f0_floor if args.f0_floor is not None else preset[0],
        args.f0_ceil if args.f0_ceil is not None else preset[1],
    )
    kokoro_f0_range = (
        args.kokoro_f0_floor if args.kokoro_f0_floor is not None else preset[2],
        args.kokoro_f0_ceil if args.kokoro_f0_ceil is not None else preset[3],
    )

    lead_raw, sr_l = read_wav_float(args.lead_wav)
    inst_raw, sr_i = read_wav_float(args.inst_wav)
    lead_stereo_48 = ensure_stereo(resample_array(lead_raw, sr_l, OUTPUT_SR))
    inst_stereo_48 = ensure_stereo(resample_array(inst_raw, sr_i, OUTPUT_SR))
    n_out = min(len(lead_stereo_48), len(inst_stereo_48))
    lead_stereo_48 = lead_stereo_48[:n_out]
    inst_stereo_48 = inst_stereo_48[:n_out]

    lead_mono_48 = lead_stereo_48.mean(axis=1)
    lead_mono_24 = resample_array(lead_mono_48, OUTPUT_SR, WORK_SR)

    phrases = json.loads(args.phrases_json.read_text(encoding="utf-8"))
    sing_phrases = [p for p in phrases if p.get("kind", "sing") == "sing"]
    measure_start = float(min(p["start"] for p in (sing_phrases or phrases)))
    measure_end = float(max(p["end"] for p in (sing_phrases or phrases)))
    ms_idx = max(0, int(measure_start * OUTPUT_SR))
    me_idx = min(n_out, int(measure_end * OUTPUT_SR))

    print(
        f"Computing Kokoro timbre curve ({args.character}: "
        f"lead={lead_f0_range}, kokoro={kokoro_f0_range})..."
    )
    eq_curve = compute_global_kokoro_eq_curve(
        lead_mono_24, phrases, WORK_SR, lead_f0_range, kokoro_f0_range
    )

    use_spoken_outro = args.spoken_outro_wav is not None
    voc_24 = np.zeros_like(lead_mono_24)
    for p in phrases:
        if use_spoken_outro and p.get("kind") == "outro":
            continue
        s_idx = max(0, int((float(p["start"]) - args.pad_sec) * WORK_SR))
        e_idx = min(len(lead_mono_24), int((float(p["end"]) + args.pad_sec) * WORK_SR))
        lead_seg = lead_mono_24[s_idx:e_idx]
        k_data, k_sr = read_wav_float(pathlib.Path(str(p["kokoro_wav"])))
        k_mono = resample_array(k_data.mean(axis=1), k_sr, WORK_SR)
        print(f"Blending {p['id']}: {float(p['start']):.2f}-{float(p['end']):.2f}s | {p['text']}")
        voc_24[s_idx:e_idx] += synthesize_phrase_blend(
            lead_seg,
            k_mono,
            WORK_SR,
            eq_curve,
            lead_f0_range,
            kokoro_f0_range,
            kokoro_weight=args.kokoro_weight,
            tilt_strength=args.tilt_strength,
        )

    if use_spoken_outro and args.spoken_outro_wav is not None:
        o_data, o_sr = read_wav_float(args.spoken_outro_wav)
        o_mono = trim_silence(
            resample_array(o_data.mean(axis=1), o_sr, WORK_SR), WORK_SR, pad_ms=40.0
        )
        start_sec = (
            args.spoken_outro_start if args.spoken_outro_start is not None else measure_end + 1.0
        )
        o_start = max(0, int(start_sec * WORK_SR))
        o_end = min(len(voc_24), o_start + len(o_mono))
        ref_rms = float(
            np.sqrt(
                np.mean(
                    lead_mono_24[int(measure_start * WORK_SR) : int(measure_end * WORK_SR)] ** 2
                )
            )
        )
        o_rms = float(np.sqrt(np.mean(o_mono**2))) + 1e-8
        o_mono = o_mono * (ref_rms * 0.95 / o_rms)
        voc_24[o_start:o_end] += o_mono[: o_end - o_start]
        print(f"Placed spoken outro at {start_sec:.2f}s ({len(o_mono) / WORK_SR:.2f}s)")

    # オケ目標 RMS に自動スケーリング
    inst_rms_cur = float(np.sqrt(np.mean(inst_stereo_48[ms_idx:me_idx] ** 2))) + 1e-8
    inst_target_rms = 10.0 ** (args.inst_target_dbfs / 20.0)
    inst_scaled = inst_stereo_48 * (inst_target_rms / inst_rms_cur)
    voc_target_rms = inst_target_rms * (10.0 ** (args.target_balance_db / 20.0))

    def save_balanced_mix(raw_voc_24: np.ndarray, out_path: pathlib.Path, wet: float) -> None:
        voc_eq = process_vocal_smooth_eq(raw_voc_24, WORK_SR)
        voc_48 = resample_array(voc_eq, WORK_SR, OUTPUT_SR)[:n_out]
        voc_st = add_warm_reverb(voc_48, OUTPUT_SR, wet=wet)
        cur_rms = float(np.sqrt(np.mean(voc_st[ms_idx:me_idx] ** 2))) + 1e-8
        voc_st *= voc_target_rms / cur_rms
        mix = inst_scaled + voc_st
        peak = float(np.max(np.abs(mix)))
        if peak > 0.92:
            mix *= 0.92 / peak
        write_wav_int16(out_path, mix, OUTPUT_SR)
        v_db = 20.0 * math.log10(float(np.sqrt(np.mean(voc_st[ms_idx:me_idx] ** 2))) + 1e-8)
        i_db = 20.0 * math.log10(float(np.sqrt(np.mean(inst_scaled[ms_idx:me_idx] ** 2))) + 1e-8)
        peak_out = float(np.max(np.abs(mix)))
        print(f"Saved {out_path} | voc={v_db:.1f}dBFS, inst={i_db:.1f}dBFS, peak={peak_out:.3f}")

    save_balanced_mix(voc_24, args.out_wav, wet=args.reverb_wet)

    if args.emit_tilt_only is not None:
        voc_tilt_24 = apply_freq_tilt_filt(lead_mono_24, eq_curve, WORK_SR, strength=1.0)
        save_balanced_mix(voc_tilt_24, args.emit_tilt_only, wet=max(0.0, args.reverb_wet - 0.02))


if __name__ == "__main__":
    main()
