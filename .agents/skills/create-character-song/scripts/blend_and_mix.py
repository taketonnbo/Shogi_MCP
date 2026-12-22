"""全編 1 本連続 WORLD ボコーダー＋スペクトル空間ブレンド＋2 帯域ディエッサー（v6 方式）で
Suno 仮歌＋オケに Kokoro-82M ボイスの声質を滑らかに乗せてミックスするスクリプト.

v6 方式の主な特徴:
- フレーズ境界での波形分割・クロスフェード・異位相ハイブリッド混合を廃止し、
  全編 1 本の連続した WORLD 解析・再合成で「ぶちぶち途切れ」「位相破綻」を防止。
- Kokoro の声色ティルト＋DTW フォルマントは「有声フレームかつ 3.2 kHz 以下」の
  対数スペクトル空間内のみで滑らかに混合し、サ行・ハ行のノイズ混入を抑制。
- clean_and_fill_f0 の既定 max_gap を 3 (15ms) に抑え、短い無声子音の強制有声化を防止。
- 有声フレーム低〜中域 (< 2.5 kHz) の非周期性成分 (ap) を <= 0.25 へクランプ。
- 声色カーブ (eq_curve) の 3.2 kHz 以上の正のブーストを禁止し、
  強化 2 帯域ダイナミック・ディエッサー＋9.0 kHz LP＋リバーブ入力 2.3 kHz LP で刺さりを軽減。
- 音量追従ゲイン上限を 1.30 倍に抑え、O(N) 省メモリ平滑化 fast_smooth を使用。

実行例:
    uv run --with pyworld --with scipy --with numpy \
        python .agents/skills/create-character-song/scripts/blend_and_mix.py \
        --character kanade \
        --lead-wav "0 Lead Vocal.wav" \
        --inst-wav "1 Lead Vocal.wav" \
        --phrases-json "kokoro_phrases/phrases_with_wav.json" \
        --out-wav "output/kanade_v6_mix.wav"
"""

from __future__ import annotations

import argparse
import json
import math
import pathlib
import wave
from dataclasses import dataclass

import numpy as np
import pyworld as pw
import scipy.ndimage as ndi
import scipy.signal as sig

WORK_SR = 24000
OUTPUT_SR = 48000
FRAME_PERIOD_MS = 5.0


@dataclass(frozen=True)
class CharacterPreset:
    """実制作 3 曲で検証済みのキャラ別 F0 レンジ・ブレンド・ディエッサー既定値."""

    lead_f0_floor: float
    lead_f0_ceil: float
    kokoro_f0_floor: float
    kokoro_f0_ceil: float
    kokoro_weight: float
    tilt_strength: float
    f0_sigma: float
    sib_cut: float
    harsh_cut: float
    reverb_wet: float


CHARACTER_PRESETS: dict[str, CharacterPreset] = {
    "kanade": CharacterPreset(
        lead_f0_floor=150.0,
        lead_f0_ceil=650.0,
        kokoro_f0_floor=120.0,
        kokoro_f0_ceil=550.0,
        kokoro_weight=0.18,
        tilt_strength=1.10,
        f0_sigma=1.9,
        sib_cut=0.86,
        harsh_cut=0.52,
        reverb_wet=0.27,
    ),
    "alice": CharacterPreset(
        lead_f0_floor=150.0,
        lead_f0_ceil=680.0,
        kokoro_f0_floor=120.0,
        kokoro_f0_ceil=580.0,
        kokoro_weight=0.22,
        tilt_strength=1.10,
        f0_sigma=1.5,
        sib_cut=0.88,
        harsh_cut=0.56,
        reverb_wet=0.26,
    ),
    # サビ・ブリッジ高音（494〜529 Hz 付近）の F0 脱落防止のため 620 Hz まで確保
    "sebastian": CharacterPreset(
        lead_f0_floor=75.0,
        lead_f0_ceil=620.0,
        kokoro_f0_floor=65.0,
        kokoro_f0_ceil=460.0,
        kokoro_weight=0.22,
        tilt_strength=1.10,
        f0_sigma=1.5,
        sib_cut=0.88,
        harsh_cut=0.54,
        reverb_wet=0.26,
    ),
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


def fast_smooth(x: np.ndarray, win: int) -> np.ndarray:
    """O(N) の省メモリ移動平均を 2 回通してガウス風に平滑化する."""
    w = max(1, int(win))
    if w <= 1 or len(x) <= w:
        return x
    out = x.astype(np.float64, copy=False)
    for _ in range(2):
        cs = np.empty(len(out) + 1, dtype=np.float64)
        cs[0] = 0.0
        np.cumsum(out, out=cs[1:])
        half = w // 2
        left = np.clip(np.arange(len(out)) - half, 0, len(out))
        right = np.clip(left + w, 0, len(out))
        out = (cs[right] - cs[left]) / np.maximum(1, right - left)
    return out


def rms_envelope(x: np.ndarray, sr: int, win_ms: float = 25.0) -> np.ndarray:
    return np.sqrt(fast_smooth(x * x, max(1, int(sr * win_ms / 1000.0))) + 1e-12)


def log_band_features(sp: np.ndarray, sr: int, n_bands: int = 16) -> np.ndarray:
    n_frames, n_bins = sp.shape
    freqs = np.linspace(0, sr / 2.0, n_bins)
    edges = np.geomspace(180.0, min(5500.0, sr / 2.0 - 100.0), n_bands + 1)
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
    cost_m = dist + 0.50 * np.abs(ii - jj)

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
    win = min(15, n if n % 2 == 1 else n - 1)
    if win >= 5:
        j_map = sig.savgol_filter(j_map, window_length=win, polyorder=2)
    return np.clip(np.maximum.accumulate(j_map), 0.0, float(m - 1))


def interp_2d_rows(mat: np.ndarray, idx_float: np.ndarray) -> np.ndarray:
    m = mat.shape[0]
    lo = np.floor(idx_float).astype(np.int64)
    hi = np.minimum(lo + 1, m - 1)
    frac = (idx_float - lo)[:, None]
    return mat[lo] * (1.0 - frac) + mat[hi] * frac


def clean_and_fill_f0(
    f0: np.ndarray, max_gap: int = 3, med_win: int = 7, gauss_sigma: float = 1.6
) -> np.ndarray:
    """孤立有声除去・極短無声ギャップ補完・対数領域平滑化（無声子音を壊さない）."""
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
            log_s = ndi.gaussian_filter1d(log_s, sigma=gauss_sigma)
            out[i:j] = np.exp(log_s)
        i = j
    return out


def apply_freq_tilt_filt(
    audio: np.ndarray, eq_log_curve: np.ndarray, eq_sr: int, sr: int, strength: float
) -> np.ndarray:
    """WORLD 再合成を使わないゼロ位相 FFT フィルタで声色だけを Kokoro に寄せる."""
    n = len(audio)
    n_fft = 1 << (n - 1).bit_length()
    spec = np.fft.rfft(audio, n=n_fft)
    freqs_fft = np.linspace(0.0, sr / 2.0, len(spec))
    freqs_eq = np.linspace(0.0, eq_sr / 2.0, len(eq_log_curve))
    gain_log = np.interp(freqs_fft, freqs_eq, eq_log_curve, right=0.0) * (strength * 0.5)
    taper = np.ones_like(freqs_fft)
    taper[freqs_fft < 110.0] = np.clip(freqs_fft[freqs_fft < 110.0] / 110.0, 0.0, 1.0)
    taper[freqs_fft > 8000.0] = np.clip(
        (10500.0 - freqs_fft[freqs_fft > 8000.0]) / 2500.0, 0.0, 1.0
    )
    return np.fft.irfft(spec * np.exp(gain_log * taper), n=n_fft)[:n]


def dynamic_deesser(
    mono: np.ndarray,
    sr: int,
    f_lo: float,
    f_hi: float,
    abs_thresh: float,
    ratio_thresh: float,
    max_cut: float,
    smooth_ms: float = 10.0,
) -> np.ndarray:
    """絶対レベル＋全体比の双方からサ行・ハ行スパイクを滑らかに丸める動的ディエッサー."""
    sos = sig.butter(3, [f_lo, f_hi], btype="band", fs=sr, output="sos")
    band = sig.sosfiltfilt(sos, mono)
    env_b = rms_envelope(band, sr, win_ms=14.0)
    env_a = rms_envelope(mono, sr, win_ms=28.0) + 1e-6
    over_abs = np.clip((env_b - abs_thresh) / max(0.004, abs_thresh * 1.1), 0.0, 1.0)
    over_rel = np.clip((env_b / env_a - ratio_thresh) / max(0.10, ratio_thresh * 0.9), 0.0, 1.0)
    drive = np.maximum(
        over_abs,
        over_rel * np.clip((env_b - abs_thresh * 0.45) / max(0.003, abs_thresh), 0.0, 1.0),
    )
    red = fast_smooth(np.clip(drive, 0.0, 1.0) * max_cut, max(1, int(sr * smooth_ms / 1000.0)))
    return mono - band * np.clip(red, 0.0, max_cut)


def gentle_noise_gate(
    mono: np.ndarray, sr: int, floor_db: float = -46.0, depth: float = 0.65
) -> np.ndarray:
    """フレーズ外の極小分離ノイズだけをごく穏やかに下げる."""
    env = rms_envelope(mono, sr, win_ms=45.0)
    thr = 10.0 ** (floor_db / 20.0)
    g = np.clip(env / (thr + 1e-12), 0.0, 1.0)
    g = (1.0 - depth) + depth * (g**1.5)
    return mono * fast_smooth(g, max(1, int(sr * 0.030)))


def process_vocal_clean_eq(
    mono: np.ndarray, sr: int, *, sib_cut: float = 0.88, harsh_cut: float = 0.56
) -> np.ndarray:
    """HPF・極小ゲート・2 帯域動的ディエッサー・9kHz LP・穏やかコンプ."""
    sos_hp = sig.butter(2, 115.0, btype="high", fs=sr, output="sos")
    y = sig.sosfiltfilt(sos_hp, mono)
    y = gentle_noise_gate(y, sr, floor_db=-46.0, depth=0.65)
    y = dynamic_deesser(
        y, sr, 4300.0, 9800.0, abs_thresh=0.011, ratio_thresh=0.14, max_cut=sib_cut, smooth_ms=10.0
    )
    y = dynamic_deesser(
        y,
        sr,
        2500.0,
        4600.0,
        abs_thresh=0.013,
        ratio_thresh=0.18,
        max_cut=harsh_cut,
        smooth_ms=12.0,
    )
    sos_harsh = sig.butter(2, [2600.0, 4600.0], btype="band", fs=sr, output="sos")
    y = y - sig.sosfiltfilt(sos_harsh, y) * 0.22
    sos_sib = sig.butter(2, [5000.0, 9200.0], btype="band", fs=sr, output="sos")
    y = y - sig.sosfiltfilt(sos_sib, y) * 0.24
    sos_lp = sig.butter(3, 9000.0, btype="low", fs=sr, output="sos")
    y = sig.sosfiltfilt(sos_lp, y)
    env = rms_envelope(y, sr, win_ms=65.0)
    thr, ratio = 0.080, 1.9
    gain = np.where(env > thr, (thr + (env - thr) / ratio) / (env + 1e-8), 1.0)
    return y * np.clip(gain, 0.50, 1.0)


def add_warm_reverb(mono: np.ndarray, sr: int, wet: float = 0.26) -> np.ndarray:
    """高域を 2.3 kHz でロールオフしたサ行が尾を引かない温かなステレオリバーブ."""
    delays_l = [0.0297, 0.0371, 0.0437, 0.0531]
    delays_r = [0.0313, 0.0411, 0.0473, 0.0577]
    decays = [0.46, 0.40, 0.34, 0.28]

    def comb_bank(sig_in: np.ndarray, delays: list[float]) -> np.ndarray:
        out = np.zeros_like(sig_in)
        for d, g in zip(delays, decays, strict=True):
            ds = max(1, int(d * sr))
            buf = np.zeros_like(sig_in)
            for k in range(1, 11):
                sh = ds * k
                if sh >= len(sig_in):
                    break
                buf[sh:] += sig_in[:-sh] * (g**k)
            out += buf
        return out / len(delays)

    sos_lp = sig.butter(2, 2300.0, btype="low", fs=sr, output="sos")
    rev_in = sig.sosfiltfilt(sos_lp, mono)
    rev_l = comb_bank(rev_in, delays_l)
    rev_r = comb_bank(rev_in, delays_r)
    pre = int(0.022 * sr)
    rev_l = np.concatenate([np.zeros(pre), rev_l[:-pre]])
    rev_r = np.concatenate([np.zeros(pre), rev_r[:-pre]])
    dry = mono * (1.0 - wet * 0.18)
    return np.column_stack([dry + rev_l * wet, dry + rev_r * wet])


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "v6 連続 WORLD 方式で Kokoro 声質ブレンド歌唱とオケを 1:1 バランスでミックスする。"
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
        choices=sorted(CHARACTER_PRESETS.keys()),
        default="kanade",
        help="キャラ別プリセット (既定: kanade)",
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
        "--kokoro-weight", type=float, default=None, help="Kokoro スペクトル比率 (省略時キャラ既定)"
    )
    parser.add_argument(
        "--tilt-strength", type=float, default=None, help="声色ティルト強度 (省略時キャラ既定)"
    )
    parser.add_argument(
        "--f0-sigma", type=float, default=None, help="F0 対数平滑化 sigma (省略時キャラ既定)"
    )
    parser.add_argument(
        "--max-f0-gap", type=int, default=3, help="無声ギャップ補完上限フレーム (1フレーム=5ms)"
    )
    parser.add_argument(
        "--ap-cap",
        type=float,
        default=0.25,
        help="有声部低〜中域 (<2.5kHz) の ap 上限 (既定: 0.25)",
    )
    parser.add_argument(
        "--sib-cut", type=float, default=None, help="サ行ディエッサー最大減衰比 (省略時キャラ既定)"
    )
    parser.add_argument(
        "--harsh-cut", type=float, default=None, help="ハ行/硬さ抑制最大減衰比 (省略時キャラ既定)"
    )
    parser.add_argument(
        "--reverb-wet", type=float, default=None, help="リバーブ Wet 量 (省略時キャラ既定)"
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
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    eps = 1e-10
    preset = CHARACTER_PRESETS[args.character]
    lead_f0_range = (
        args.f0_floor if args.f0_floor is not None else preset.lead_f0_floor,
        args.f0_ceil if args.f0_ceil is not None else preset.lead_f0_ceil,
    )
    kokoro_f0_range = (
        args.kokoro_f0_floor if args.kokoro_f0_floor is not None else preset.kokoro_f0_floor,
        args.kokoro_f0_ceil if args.kokoro_f0_ceil is not None else preset.kokoro_f0_ceil,
    )
    kokoro_weight = (
        float(np.clip(args.kokoro_weight, 0.0, 1.0))
        if args.kokoro_weight is not None
        else preset.kokoro_weight
    )
    tilt_strength = args.tilt_strength if args.tilt_strength is not None else preset.tilt_strength
    f0_sigma = args.f0_sigma if args.f0_sigma is not None else preset.f0_sigma
    sib_cut = args.sib_cut if args.sib_cut is not None else preset.sib_cut
    harsh_cut = args.harsh_cut if args.harsh_cut is not None else preset.harsh_cut
    reverb_wet = args.reverb_wet if args.reverb_wet is not None else preset.reverb_wet

    lead_raw, sr_l = read_wav_float(args.lead_wav)
    inst_raw, sr_i = read_wav_float(args.inst_wav)
    lead_mono_48 = ensure_stereo(resample_array(lead_raw, sr_l, OUTPUT_SR)).mean(axis=1)
    inst_stereo_48 = ensure_stereo(resample_array(inst_raw, sr_i, OUTPUT_SR))
    n_out = min(len(lead_mono_48), len(inst_stereo_48))
    lead_mono_48 = lead_mono_48[:n_out]
    inst_stereo_48 = inst_stereo_48[:n_out]
    lead_mono_24 = np.ascontiguousarray(
        resample_array(lead_mono_48, OUTPUT_SR, WORK_SR), dtype=np.float64
    )

    phrases = json.loads(args.phrases_json.read_text(encoding="utf-8"))
    use_spoken_outro = args.spoken_outro_wav is not None
    sing_phrases = [p for p in phrases if p.get("kind", "sing") == "sing"]
    active_phrases = (
        [p for p in phrases if not (use_spoken_outro and p.get("kind") == "outro")]
    ) or phrases
    measure_start = float(min(p["start"] for p in (sing_phrases or phrases)))
    measure_end = float(max(p["end"] for p in (sing_phrases or phrases)))
    ms_idx = max(0, int(measure_start * OUTPUT_SR))
    me_idx = min(n_out, int(measure_end * OUTPUT_SR))

    print(
        f"[{args.character}] 1/4 Continuous WORLD analysis "
        f"(lead={lead_f0_range}, kokoro={kokoro_f0_range}, max_gap={args.max_f0_gap})..."
    )
    f0_all, t_all = pw.harvest(
        lead_mono_24,
        WORK_SR,
        f0_floor=lead_f0_range[0],
        f0_ceil=lead_f0_range[1],
        frame_period=FRAME_PERIOD_MS,
    )
    f0_all = clean_and_fill_f0(f0_all, max_gap=args.max_f0_gap, med_win=7, gauss_sigma=f0_sigma)
    sp_all = pw.cheaptrick(lead_mono_24, f0_all, t_all, WORK_SR)
    ap_all = pw.d4c(lead_mono_24, f0_all, t_all, WORK_SR)
    n_frames, n_bins = sp_all.shape

    freqs = np.linspace(0.0, WORK_SR / 2.0, n_bins)
    ap_smooth = ndi.gaussian_filter(ap_all, sigma=(1.2, 0.8))
    v_mask = f0_all > 0
    low_mid = freqs < 2500.0
    if np.any(v_mask):
        ap_smooth[np.ix_(v_mask, low_mid)] = np.minimum(
            ap_smooth[np.ix_(v_mask, low_mid)], args.ap_cap
        )

    print(
        f"[{args.character}] 2/4 Analyzing {len(active_phrases)} Kokoro phrases & timbre curve..."
    )
    l_specs: list[np.ndarray] = []
    k_specs: list[np.ndarray] = []
    kokoro_cache: list[tuple[int, int, np.ndarray]] = []
    frame_sec = FRAME_PERIOD_MS / 1000.0
    for p in active_phrases:
        fs = max(0, int(round(float(p["start"]) / frame_sec)))
        fe = min(n_frames, int(round(float(p["end"]) / frame_sec)))
        if fe - fs < 6:
            continue
        seg_sp_l = sp_all[fs:fe]
        v_l = f0_all[fs:fe] > 0
        if np.any(v_l):
            l_specs.append(np.log(seg_sp_l[v_l] + eps))

        seg_k = trim_silence(read_wav_float(pathlib.Path(str(p["kokoro_wav"])))[0][:, 0], WORK_SR)
        f0_k, t_k = pw.harvest(
            seg_k,
            WORK_SR,
            f0_floor=kokoro_f0_range[0],
            f0_ceil=kokoro_f0_range[1],
            frame_period=FRAME_PERIOD_MS,
        )
        f0_k = clean_and_fill_f0(f0_k, max_gap=3, med_win=5, gauss_sigma=1.2)
        sp_k = pw.cheaptrick(seg_k, f0_k, t_k, WORK_SR)
        v_k = f0_k > 0
        if np.any(v_k):
            k_specs.append(np.log(sp_k[v_k] + eps))
        kokoro_cache.append((fs, fe, sp_k))

    mean_l = np.mean(np.vstack(l_specs), axis=0)
    mean_k = np.mean(np.vstack(k_specs), axis=0)
    mean_l -= np.mean(mean_l)
    mean_k -= np.mean(mean_k)
    eq_curve = np.clip(ndi.gaussian_filter1d(mean_k - mean_l, sigma=10.0), -1.6, 1.6)
    pos_cap = np.full_like(freqs, 1.6)
    m_cap = (freqs >= 2200.0) & (freqs <= 3200.0)
    pos_cap[m_cap] = np.interp(freqs[m_cap], [2200.0, 3200.0], [1.4, 0.0])
    pos_cap[freqs > 3200.0] = 0.0
    eq_curve = ndi.gaussian_filter1d(np.minimum(eq_curve, pos_cap), sigma=6.0)

    print(
        f"[{args.character}] 3/4 Blending in continuous log-spectrum space "
        f"(kw={kokoro_weight:.2f}, tilt={tilt_strength:.2f})..."
    )
    voiced_soft = ndi.gaussian_filter1d((f0_all > 0).astype(np.float64), sigma=3.0)
    f_band_w = np.ones_like(freqs)
    m_hi = (freqs >= 2400.0) & (freqs <= 3800.0)
    f_band_w[m_hi] = np.interp(freqs[m_hi], [2400.0, 3800.0], [1.0, 0.0])
    f_band_w[freqs > 3800.0] = 0.0

    log_sp_l = ndi.gaussian_filter(np.log(sp_all + eps), sigma=(0.8, 0.7))
    log_sp_out = log_sp_l + eq_curve[None, :] * (voiced_soft * tilt_strength)[:, None]

    for fs, fe, sp_k in kokoro_cache:
        j_map = dtw_align_map(
            log_band_features(sp_all[fs:fe], WORK_SR), log_band_features(sp_k, WORK_SR)
        )
        sp_k_warp = interp_2d_rows(sp_k, j_map)
        l_seg = log_sp_l[fs:fe]
        k_seg = ndi.gaussian_filter(np.log(sp_k_warp + eps), sigma=(2.2, 1.6))
        e_diff = np.mean(l_seg[:, freqs <= 3000.0], axis=1, keepdims=True) - np.mean(
            k_seg[:, freqs <= 3000.0], axis=1, keepdims=True
        )
        k_seg_eq = k_seg + np.clip(e_diff, -2.5, 2.5)
        seg_len = fe - fs
        tw = np.ones(seg_len, dtype=np.float64)
        nf = min(10, seg_len // 3)
        if nf > 1:
            tw[:nf] = np.linspace(0.0, 1.0, nf)
            tw[-nf:] = np.linspace(1.0, 0.0, nf)
        w2d = (kokoro_weight * tw * voiced_soft[fs:fe])[:, None] * f_band_w[None, :]
        log_sp_out[fs:fe] = (1.0 - w2d) * log_sp_out[fs:fe] + w2d * k_seg_eq

    print(f"[{args.character}] 4/4 Single continuous WORLD synthesize + clean de-esser mix...")
    voc_24 = pw.synthesize(
        np.ascontiguousarray(f0_all, dtype=np.float64),
        np.ascontiguousarray(np.exp(log_sp_out), dtype=np.float64),
        np.ascontiguousarray(ap_smooth, dtype=np.float64),
        WORK_SR,
        frame_period=FRAME_PERIOD_MS,
    )
    if len(voc_24) > len(lead_mono_24):
        voc_24 = voc_24[: len(lead_mono_24)]
    elif len(voc_24) < len(lead_mono_24):
        voc_24 = np.pad(voc_24, (0, len(lead_mono_24) - len(voc_24)))

    env_l = rms_envelope(lead_mono_24, WORK_SR, win_ms=50.0)
    env_y = rms_envelope(voc_24, WORK_SR, win_ms=50.0)
    g_env = np.clip(np.where(env_y > 1e-4, env_l / (env_y + 1e-4), 1.0), 0.50, 1.30)
    voc_24 *= fast_smooth(g_env, int(WORK_SR * 0.06))

    voc_48 = resample_array(voc_24, WORK_SR, OUTPUT_SR)[:n_out]
    if use_spoken_outro and args.spoken_outro_wav is not None:
        o_data, o_sr = read_wav_float(args.spoken_outro_wav)
        o_mono = trim_silence(
            resample_array(o_data.mean(axis=1), o_sr, OUTPUT_SR), OUTPUT_SR, pad_ms=40.0
        )
        start_sec = (
            args.spoken_outro_start if args.spoken_outro_start is not None else measure_end + 1.0
        )
        o_start = max(0, int(start_sec * OUTPUT_SR))
        o_end = min(len(voc_48), o_start + len(o_mono))
        if o_end > o_start:
            ref_rms = float(np.sqrt(np.mean(lead_mono_48[ms_idx:me_idx] ** 2)))
            o_rms = float(np.sqrt(np.mean(o_mono**2))) + 1e-8
            o_mono = o_mono * (ref_rms * 0.95 / o_rms)
            # アウトロ区間は元の歌唱を滑らかにミュートして生セリフへ置換
            fade = min(int(0.08 * OUTPUT_SR), (o_end - o_start) // 3)
            mute = np.ones(len(voc_48), dtype=np.float64)
            mute[o_start:o_end] = 0.0
            if fade > 1:
                mute[max(0, o_start - fade) : o_start] = np.linspace(
                    1.0, 0.0, o_start - max(0, o_start - fade)
                )
                mute[o_end : min(len(voc_48), o_end + fade)] = np.linspace(
                    0.0, 1.0, min(len(voc_48), o_end + fade) - o_end
                )
            voc_48 = voc_48 * mute
            voc_48[o_start:o_end] += o_mono[: o_end - o_start]
            print(f"Placed spoken outro at {start_sec:.2f}s ({len(o_mono) / OUTPUT_SR:.2f}s)")

    # オケも耳障りな高域を軽く整理 (-1.5dB 相当)
    sos_inst_h = sig.butter(2, [4400.0, 9000.0], btype="band", fs=OUTPUT_SR, output="sos")
    inst_clean = inst_stereo_48 - sig.sosfiltfilt(sos_inst_h, inst_stereo_48, axis=0) * 0.14
    inst_rms_cur = float(np.sqrt(np.mean(inst_clean[ms_idx:me_idx] ** 2))) + 1e-8
    inst_target_rms = 10.0 ** (args.inst_target_dbfs / 20.0)
    inst_scaled = inst_clean * (inst_target_rms / inst_rms_cur)
    voc_target_rms = inst_target_rms * (10.0 ** (args.target_balance_db / 20.0))

    def save_balanced_mix(raw_voc_48: np.ndarray, out_path: pathlib.Path, wet: float) -> None:
        voc_eq = process_vocal_clean_eq(raw_voc_48, OUTPUT_SR, sib_cut=sib_cut, harsh_cut=harsh_cut)
        voc_st = add_warm_reverb(voc_eq, OUTPUT_SR, wet=wet)
        cur_rms = float(np.sqrt(np.mean(voc_st[ms_idx:me_idx] ** 2))) + 1e-8
        voc_st *= voc_target_rms / cur_rms
        mix = inst_scaled + voc_st
        peak = float(np.max(np.abs(mix)))
        if peak > 0.92:
            mix *= 0.92 / peak
        write_wav_int16(out_path, mix, OUTPUT_SR)
        v_db = 20.0 * math.log10(float(np.sqrt(np.mean(voc_st[ms_idx:me_idx] ** 2))) + 1e-8)
        i_db = 20.0 * math.log10(float(np.sqrt(np.mean(inst_scaled[ms_idx:me_idx] ** 2))) + 1e-8)
        print(
            f"Saved {out_path} | voc={v_db:.1f}dBFS, inst={i_db:.1f}dBFS, "
            f"peak={float(np.max(np.abs(mix))):.3f}"
        )

    save_balanced_mix(voc_48, args.out_wav, wet=reverb_wet)

    if args.emit_tilt_only is not None:
        voc_tilt_48 = apply_freq_tilt_filt(lead_mono_48, eq_curve, WORK_SR, OUTPUT_SR, strength=1.0)
        save_balanced_mix(voc_tilt_48, args.emit_tilt_only, wet=max(0.0, reverb_wet - 0.02))


if __name__ == "__main__":
    main()
