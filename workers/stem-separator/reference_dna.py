"""Separated Production DNA & Performance Profile extractor for Lyra V7 (0 CU local CPU).

Key V7 guarantees:
- Production DNA (6-band EQ, crest, RMS/Peak, band-wise M/S stereo width) is stored
  strictly separately from Performance Profile (meter/periodicity, scale-invariant
  band-split ODFs, attack rise time, 80 ms sustain/decay ratio, onset density, bass-vs-guitar lag).
- Gain-invariant log-magnitude spectral flux: +-3 dB gain changes yield 0.0 difference.
- Pure-SciPy/RIFF WAV reader fallback so offline tests work even without soundfile.
"""
from __future__ import annotations

import json
import struct
from pathlib import Path
from typing import Any

import numpy as np
from scipy import signal

SIX_BANDS: tuple[tuple[str, float, float], ...] = (
    ("sub_20_80", 20.0, 80.0),
    ("bass_80_200", 80.0, 200.0),
    ("lomid_200_600", 200.0, 600.0),
    ("mid_600_2k", 600.0, 2000.0),
    ("himid_2k_6k", 2000.0, 6000.0),
    ("air_6k_16k", 6000.0, 16000.0),
)

ROLE_BANDS: dict[str, tuple[float, float]] = {
    "bass": (40.0, 180.0),
    "mid_body": (300.0, 1500.0),
    "pick_strum": (2000.0, 8000.0),
}


def read_wav_stereo(path: Path) -> tuple[np.ndarray, int]:
    """Read any audio file (WAV, MP3, FLAC, OPUS, M4A, OGG, AIFF...) into float64 stereo (N, 2)."""
    path = Path(path)
    try:
        import soundfile as sf  # type: ignore

        data, sr = sf.read(str(path), always_2d=True, dtype="float64")
        if data.shape[1] == 1:
            data = np.column_stack([data[:, 0], data[:, 0]])
        return data[:, :2], int(sr)
    except Exception:
        pass

    # Fallback: decode any non-WAV/compressed format via local ffmpeg to 48 kHz float32 stereo
    import shutil
    import subprocess

    ff = shutil.which("ffmpeg")
    if ff:
        res = subprocess.run(
            [ff, "-v", "error", "-i", str(path), "-f", "f32le", "-acodec", "pcm_f32le", "-ac", "2", "-ar", "48000", "pipe:1"],
            capture_output=True,
            check=False,
            timeout=60,
        )
        if res.returncode == 0 and len(res.stdout) >= 8:
            arr = np.frombuffer(res.stdout, dtype="<f4").reshape(-1, 2).astype(np.float64)
            return arr, 48000

    raw = path.read_bytes()
    pos = 12
    sr = ch = bits = fmt_tag = None
    pcm = None
    while pos + 8 <= len(raw):
        cid = raw[pos : pos + 4]
        csz = struct.unpack_from("<I", raw, pos + 4)[0]
        pos += 8
        if cid == b"fmt ":
            fmt_tag, ch, sr, _, _, bits = struct.unpack_from("<HHIIHH", raw, pos)
        elif cid == b"data":
            pcm = raw[pos : pos + csz]
        pos += csz + (csz & 1)
    if pcm is None or sr is None or ch is None or bits is None:
        raise ValueError(f"Unreadable WAV: {path}")
    if bits == 24:
        b = np.frombuffer(pcm, dtype=np.uint8).reshape(-1, 3)
        x = (
            b[:, 0].astype(np.int32)
            | (b[:, 1].astype(np.int32) << 8)
            | (b[:, 2].astype(np.int32) << 16)
        )
        x = np.where(x & 0x800000, x - 0x1000000, x)
        arr = x.astype(np.float64) / 8388608.0
    elif bits == 16:
        arr = np.frombuffer(pcm, dtype=np.int16).astype(np.float64) / 32768.0
    elif bits == 32 and fmt_tag == 3:
        arr = np.frombuffer(pcm, dtype=np.float32).astype(np.float64)
    elif bits == 64 and fmt_tag == 3:
        arr = np.frombuffer(pcm, dtype=np.float64)
    else:
        raise ValueError(f"Unsupported WAV format: tag={fmt_tag}, bits={bits}")
    arr = arr.reshape(-1, ch)
    if arr.shape[1] == 1:
        arr = np.column_stack([arr[:, 0], arr[:, 0]])
    return arr[:, :2], int(sr)


def _bandpass(x: np.ndarray, sr: int, lo: float, hi: float, order: int = 4) -> np.ndarray:
    nyq = 0.5 * sr
    hi_c = min(hi, nyq * 0.95)
    sos = signal.butter(order, [lo, hi_c], btype="bandpass", fs=sr, output="sos")
    return signal.sosfiltfilt(sos, x, axis=0)


def scale_invariant_band_flux(
    x: np.ndarray,
    sr: int,
    lo_hz: float,
    hi_hz: float,
    *,
    nperseg: int = 960,
    hop: int = 96,
) -> np.ndarray:
    """RMS-normalized log-magnitude spectral flux (exact gain & polarity invariance)."""
    mono = x.mean(axis=1) if x.ndim == 2 else np.asarray(x, dtype=np.float64)
    rms = float(np.sqrt(np.mean(mono * mono)) + 1e-12)
    y = _bandpass(mono / rms, sr, lo_hz, hi_hz)
    _, _, S = signal.stft(y, sr, nperseg=nperseg, noverlap=nperseg - hop)
    log_mag = np.log(np.abs(S) + 1e-6)
    return np.maximum(0.0, np.diff(log_mag, axis=1)).sum(axis=0)


def extract_production_dna(x: np.ndarray, sr: int) -> dict[str, Any]:
    """6-band spectral tilt, crest factor, RMS/Peak, and band-wise M/S stereo width."""
    mid = 0.5 * (x[:, 0] + x[:, 1])
    side = 0.5 * (x[:, 0] - x[:, 1])
    rms = float(np.sqrt(np.mean(mid * mid)) + 1e-12)
    pk = float(np.max(np.abs(x)) + 1e-12)
    rms_db = 20.0 * np.log10(rms)
    pk_db = 20.0 * np.log10(pk)
    corr = float(np.corrcoef(x[:, 0], x[:, 1])[0, 1]) if np.std(x[:, 0]) > 1e-10 and np.std(x[:, 1]) > 1e-10 else 1.0
    sm_overall = float(np.sqrt(np.mean(side * side)) / rms)

    bands_out: dict[str, dict[str, float]] = {}
    for name, lo, hi in SIX_BANDS:
        yb = _bandpass(x, sr, lo, hi)
        mb = 0.5 * (yb[:, 0] + yb[:, 1])
        sb = 0.5 * (yb[:, 0] - yb[:, 1])
        b_rms = float(np.sqrt(np.mean(mb * mb)) + 1e-12)
        b_pk = float(np.max(np.abs(mb)) + 1e-12)
        b_db = 20.0 * np.log10(b_rms)
        bands_out[name] = {
            "rms_dbfs": round(b_db, 2),
            "rel_to_full_db": round(b_db - rms_db, 2),
            "crest_db": round(20.0 * np.log10(b_pk / b_rms), 2),
            "side_mid": round(float(np.sqrt(np.mean(sb * sb)) / b_rms), 3),
        }

    return {
        "sample_rate": sr,
        "duration_sec": round(len(x) / float(sr), 3),
        "rms_dbfs": round(rms_db, 2),
        "peak_dbfs": round(pk_db, 2),
        "crest_db": round(pk_db - rms_db, 2),
        "lr_corr": round(corr, 4),
        "side_mid": round(sm_overall, 4),
        "bands": bands_out,
    }


def extract_performance_profile(
    x: np.ndarray,
    sr: int,
    *,
    cycle_sec: float = 1.5,
    hop_ms: float = 2.0,
) -> dict[str, Any]:
    """Role-band ODFs, periodicity peaks, attack rise time, 80 ms decay ratio, and bass-vs-pick lag."""
    hop = max(1, int(round(sr * hop_ms / 1000.0)))
    nperseg = hop * 10
    dur_sec = len(x) / float(sr)
    n_cycles = max(1.0, dur_sec / cycle_sec)

    # Broadband periodicity
    f_all = scale_invariant_band_flux(x, sr, 40.0, 12000.0, nperseg=nperseg, hop=hop)
    ac = signal.correlate(f_all - np.mean(f_all), f_all - np.mean(f_all))[len(f_all) - 1 :]
    ac = ac / (ac[0] + 1e-12)
    max_lag_frames = min(len(ac) - 1, int(round(2150.0 / hop_ms)))
    p_ac, _ = signal.find_peaks(ac[:max_lag_frames], distance=int(round(80.0 / hop_ms)), prominence=0.04)
    top_lags = sorted(p_ac[p_ac > int(round(120.0 / hop_ms))], key=lambda i: -ac[i])[:6]
    periodicity = [{"lag_ms": round(float(i * hop_ms), 1), "r": round(float(ac[i]), 3)} for i in top_lags]

    roles_out: dict[str, dict[str, Any]] = {}
    role_fluxes: dict[str, np.ndarray] = {}
    for role, (lo, hi) in ROLE_BANDS.items():
        f_r = scale_invariant_band_flux(x, sr, lo, hi, nperseg=nperseg, hop=hop)
        role_fluxes[role] = f_r
        thr = float(np.median(f_r) * 2.2)
        peaks, _ = signal.find_peaks(f_r, height=thr, distance=int(round(70.0 / hop_ms)))

        # 2 ms RMS envelope for rise time and 80 ms sustain/attack ratio
        y_b = _bandpass(x.mean(axis=1), sr, lo, hi)
        n_f = len(y_b) // hop
        env = np.sqrt(np.mean(y_b[: n_f * hop].reshape(n_f, hop) ** 2, axis=1) + 1e-12)

        rises_ms: list[float] = []
        decays_db: list[float] = []
        for idx in peaks:
            if idx < 25 or idx + 70 >= len(env):
                continue
            pk_i = idx - 5 + int(np.argmax(env[idx - 5 : idx + 15]))
            pk_v = env[pk_i]
            pre = env[max(0, pk_i - 30) : pk_i + 1]
            lo_idx = np.where(pre <= 0.25 * pk_v)[0]
            if len(lo_idx):
                rises_ms.append((len(pre) - 1 - int(lo_idx[-1])) * hop_ms)
            att_e = float(np.mean(env[pk_i : pk_i + 20] ** 2) + 1e-12)
            sus_e = float(np.mean(env[pk_i + 40 : pk_i + 70] ** 2) + 1e-12)
            decays_db.append(10.0 * np.log10(sus_e / att_e))

        roles_out[role] = {
            "band_hz": [lo, hi],
            "onset_count": int(len(peaks)),
            "onsets_per_cycle": round(len(peaks) / n_cycles, 2),
            "median_rise_ms": round(float(np.median(rises_ms)), 1) if rises_ms else None,
            "median_decay_80ms_db": round(float(np.median(decays_db)), 2) if decays_db else None,
        }

    # Cross-band bass vs pick/strum lag within +-50 ms (guard zero-variance/silent flux)
    flo, fhi = role_fluxes["bass"], role_fluxes["pick_strum"]
    max_l = int(round(50.0 / hop_ms))
    lags = np.arange(-max_l, max_l + 1)
    lag_ms_val: float | None = None
    corr_val: float | None = None
    if len(flo) > 2 * max_l + 2 and float(np.std(flo)) > 1e-12 and float(np.std(fhi)) > 1e-12:
        cc: list[float] = []
        for l in lags:
            a = np.roll(flo, l)[max_l:-max_l]
            b = fhi[max_l:-max_l]
            if float(np.std(a)) <= 1e-12 or float(np.std(b)) <= 1e-12:
                cc.append(float("nan"))
            else:
                cc.append(float(np.corrcoef(a, b)[0, 1]))
        valid = [(i, v) for i, v in enumerate(cc) if np.isfinite(v)]
        if valid:
            best_i, best_v = max(valid, key=lambda iv: iv[1])
            lag_ms_val = round(float(lags[best_i] * hop_ms), 1)
            corr_val = round(float(best_v), 3)
    return {
        "cycle_sec": cycle_sec,
        "periodicity_top_lags": periodicity,
        "bass_vs_pick_lag_ms": lag_ms_val,
        "bass_vs_pick_corr": corr_val,
        "roles": roles_out,
    }


def analyze_wav(path: Path, *, cycle_sec: float = 1.5) -> dict[str, Any]:
    x, sr = read_wav_stereo(path)
    return {
        "file": Path(path).name,
        "production_dna": extract_production_dna(x, sr),
        "performance_profile": extract_performance_profile(x, sr, cycle_sec=cycle_sec),
    }


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("Usage: python reference_dna.py <wav_path> [cycle_sec]")
        raise SystemExit(2)
    cyc = float(sys.argv[2]) if len(sys.argv) > 2 else 1.5
    print(json.dumps(analyze_wav(Path(sys.argv[1]), cycle_sec=cyc), indent=2))
