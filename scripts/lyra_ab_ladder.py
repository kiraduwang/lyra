"""Lyra V7 Offline Blind Audition & Stopping-Rule Harness (0 CU, Local CPU).

Renders loudness-matched (±0.2 LU, ITU-R BS.1770-4/5) randomized WAVs for:
  - A: Original baseline (e.g., A-original.wav)
  - B: Legacy stereo transfer (optional, e.g., B-transfer.wav)
  - T: Tone & Stereo-Width Control (6-band zero-phase EQ + M/S width > 200 Hz)
  - C: Separated & Recombined Unedited Control (audited by Condition C null/bleed gate)
  - D: C (or intact bed) + Shared Tempo/Pulse Curve only
  - E: D + Bounded Differential Role-Relative Microtiming (only if C passed)
  - F: E (or T) + Articulation/Transient Control or compatible dry acoustic overdub

Zero reference audio samples are ever mixed into any rendered output.
Outputs randomized blind WAVs, `blind_key.json`, `ladder_metrics.json`, and `blind_scoring_sheet.md`.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import sys
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
from scipy import signal

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKER_DIR = REPO_ROOT / "workers" / "stem-separator"
if str(WORKER_DIR) not in sys.path:
    sys.path.insert(0, str(WORKER_DIR))

import reference_dna as rdna
import stem_compiler as sc


# ---------------------------------------------------------------------------
# ITU-R BS.1770-4/5 Integrated Loudness (LUFS) & 4x Oversampled True Peak
# ---------------------------------------------------------------------------

def _k_weighting_sos(sr: int) -> np.ndarray:
    """ITU-R BS.1770 K-weighting filter (Stage 1 high-shelf + Stage 2 RLB high-pass)."""
    # Exact 48 kHz coefficients from ITU-R BS.1770-4; bilinear-adapted if sr != 48000.
    if sr == 48000:
        b1 = np.array([1.53512485958697, -2.69169618940638, 1.19839281085285])
        a1 = np.array([1.0, -1.69065929318241, 0.73248077421585])
        b2 = np.array([1.0, -2.0, 1.0])
        a2 = np.array([1.0, -1.99004745483398, 0.99007225036621])
    else:
        # High-shelf (+4 dB @ 1681.97 Hz, Q=0.7071752369554196)
        db = 3.999843853973347
        f0 = 1681.974450955533
        q = 0.7071752369554196
        k = math.tan(math.pi * f0 / sr)
        vh = 10.0 ** (db / 20.0)
        vb = vh ** 0.4996667741545416
        a0 = 1.0 + k / q + k * k
        b1 = np.array([(vh + vb * k / q + k * k) / a0, 2.0 * (k * k - vh) / a0, (vh - vb * k / q + k * k) / a0])
        a1 = np.array([1.0, 2.0 * (k * k - 1.0) / a0, (1.0 - k / q + k * k) / a0])
        # RLB high-pass (38.135 Hz, Q=0.500327)
        f0_hp = 38.13547087602444
        q_hp = 0.5003270373238773
        k_hp = math.tan(math.pi * f0_hp / sr)
        a0_hp = 1.0 + k_hp / q_hp + k_hp * k_hp
        b2 = np.array([1.0 / a0_hp, -2.0 / a0_hp, 1.0 / a0_hp])
        a2 = np.array([1.0, 2.0 * (k_hp * k_hp - 1.0) / a0_hp, (1.0 - k_hp / q_hp + k_hp * k_hp) / a0_hp])
    return np.vstack([signal.tf2sos(b1, a1), signal.tf2sos(b2, a2)])


def integrated_lufs(audio: np.ndarray, sr: int) -> float:
    """Compute ITU-R BS.1770 gated integrated loudness in LUFS."""
    x = np.asarray(audio, dtype=np.float64)
    if x.ndim == 1:
        x = x[:, None]
    sos = _k_weighting_sos(sr)
    y = signal.sosfilt(sos, x, axis=0)
    block_len = max(1, int(round(0.400 * sr)))
    hop = max(1, int(round(0.100 * sr)))
    if len(y) < block_len:
        z = float(np.sum(np.mean(y ** 2, axis=0)))
        return float(-0.691 + 10.0 * math.log10(max(z, 1e-12)))

    n_blocks = 1 + (len(y) - block_len) // hop
    block_powers = np.empty(n_blocks, dtype=np.float64)
    for i in range(n_blocks):
        seg = y[i * hop : i * hop + block_len]
        block_powers[i] = float(np.sum(np.mean(seg ** 2, axis=0)))

    block_lufs = -0.691 + 10.0 * np.log10(np.maximum(block_powers, 1e-12))
    abs_mask = block_lufs > -70.0
    if not np.any(abs_mask):
        return -70.0
    mean_abs = float(np.mean(block_powers[abs_mask]))
    rel_thresh = -0.691 + 10.0 * math.log10(max(mean_abs, 1e-12)) - 10.0
    rel_mask = abs_mask & (block_lufs > rel_thresh)
    if not np.any(rel_mask):
        return float(-0.691 + 10.0 * math.log10(max(mean_abs, 1e-12)))
    return float(-0.691 + 10.0 * math.log10(max(float(np.mean(block_powers[rel_mask])), 1e-12)))


def true_peak_dbtp(audio: np.ndarray, oversample: int = 4) -> float:
    """Estimate 4x oversampled true peak in dBTP."""
    x = np.asarray(audio, dtype=np.float64)
    if x.ndim == 1:
        x = x[:, None]
    up = signal.resample_poly(x, oversample, 1, axis=0)
    pk = float(np.max(np.abs(up)))
    return float(20.0 * math.log10(max(pk, 1e-12)))


def match_loudness_lufs(
    audio: np.ndarray,
    sr: int,
    target_lufs: float = -18.0,
    max_true_peak_dbtp: float = -1.0,
) -> tuple[np.ndarray, float, float]:
    """Scale audio to target_lufs within ±0.2 LU while guaranteeing true peak <= max_true_peak_dbtp."""
    y = np.asarray(audio, dtype=np.float64).copy()
    ceiling = 10.0 ** ((max_true_peak_dbtp - 0.15) / 20.0)
    for _ in range(4):
        cur_lufs = integrated_lufs(y, sr)
        gain_db = target_lufs - cur_lufs
        y = y * (10.0 ** (gain_db / 20.0))
        tp = true_peak_dbtp(y)
        if tp > max_true_peak_dbtp:
            # Smooth cubic/tanh peak ceiling preserving RMS while keeping 4x oversampled TP <= max_true_peak_dbtp
            y = ceiling * np.tanh(y / ceiling)
            # Final hard true-peak trim if inter-sample peak still exceeds limit
            tp2 = true_peak_dbtp(y)
            if tp2 > max_true_peak_dbtp:
                y *= 10.0 ** ((max_true_peak_dbtp - 0.05 - tp2) / 20.0)
        if abs(integrated_lufs(y, sr) - target_lufs) <= 0.08 and true_peak_dbtp(y) <= max_true_peak_dbtp:
            break
    return y, integrated_lufs(y, sr), true_peak_dbtp(y)


# ---------------------------------------------------------------------------
# DSP Conditions: T, C, D, E, F
# ---------------------------------------------------------------------------

def _ensure_stereo(x: np.ndarray) -> np.ndarray:
    arr = np.asarray(x, dtype=np.float64)
    if arr.ndim == 1:
        return np.column_stack([arr, arr])
    if arr.shape[1] == 1:
        return np.column_stack([arr[:, 0], arr[:, 0]])
    return arr[:, :2].copy()


def _zero_phase_band(x: np.ndarray, sr: int, lo_hz: float, hi_hz: float, order: int = 4) -> np.ndarray:
    nyq = 0.5 * sr
    lo = max(10.0, lo_hz) / nyq
    hi = min(nyq * 0.98, hi_hz) / nyq
    sos = signal.butter(order, [lo, hi], btype="bandpass", output="sos")
    return signal.sosfiltfilt(sos, x, axis=0)


def condition_T_tone_width(
    src: np.ndarray,
    ref: np.ndarray,
    sr: int,
    *,
    max_band_delta_db: float = 6.0,
    width_blend: float = 0.65,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Condition T: Zero-phase 6-band EQ match + M/S stereo width strictly > 200 Hz."""
    src_st = _ensure_stereo(src)
    ref_st = _ensure_stereo(ref)
    src_dna = rdna.extract_production_dna(src_st, sr)
    ref_dna = rdna.extract_production_dna(ref_st, sr)

    # Zero-phase parallel 6-band filterbank reconstruction using Linkwitz-Riley-like splits
    edges = [80.0, 200.0, 600.0, 2000.0, 6000.0]
    nyq = 0.5 * sr
    # Split recursively with complementary zero-phase butterworth sosfiltfilt
    def _split(sig: np.ndarray, fc: float) -> tuple[np.ndarray, np.ndarray]:
        sos_lp = signal.butter(4, fc / nyq, btype="lowpass", output="sos")
        lo = signal.sosfiltfilt(sos_lp, sig, axis=0)
        hi = sig - lo
        return lo, hi

    rem = src_st
    band_sigs: list[np.ndarray] = []
    for fc in edges:
        lo, rem = _split(rem, fc)
        band_sigs.append(lo)
    band_sigs.append(rem)

    band_names = ["sub_20_80", "bass_80_200", "lomid_200_600", "mid_600_2k", "himid_2k_6k", "air_6k_16k"]
    applied_eq_db: dict[str, float] = {}
    out = np.zeros_like(src_st)
    for name, bsig in zip(band_names, band_sigs):
        s_rel = src_dna["bands"][name]["rel_to_full_db"]
        r_rel = ref_dna["bands"][name]["rel_to_full_db"]
        delta_db = float(np.clip(0.70 * (r_rel - s_rel), -max_band_delta_db, max_band_delta_db))
        applied_eq_db[name] = round(delta_db, 2)
        gain = 10.0 ** (delta_db / 20.0)
        b_adj = bsig * gain
        # Keep sub & bass mono-tight (<200 Hz), widen only >=200 Hz toward reference S/M
        if name in ("sub_20_80", "bass_80_200"):
            mid = 0.5 * (b_adj[:, 0] + b_adj[:, 1])
            side = 0.5 * (b_adj[:, 0] - b_adj[:, 1]) * (0.65 if name == "sub_20_80" else 0.85)
            b_adj = np.column_stack([mid + side, mid - side])
        else:
            s_sm = max(src_dna["bands"][name]["side_mid"], 0.05)
            r_sm = max(ref_dna["bands"][name]["side_mid"], 0.05)
            ratio = float(np.clip(1.0 + width_blend * ((r_sm / s_sm) - 1.0), 0.75, 1.85))
            mid = 0.5 * (b_adj[:, 0] + b_adj[:, 1])
            side = 0.5 * (b_adj[:, 0] - b_adj[:, 1]) * ratio
            b_adj = np.column_stack([mid + side, mid - side])
        out += b_adj

    return out, {"applied_eq_db": applied_eq_db}


def condition_C_separate_and_audit(
    src: np.ndarray,
    sr: int,
    stems_dir: Path | None = None,
    *,
    reference_sha256: str | None = None,
) -> tuple[dict[str, np.ndarray], np.ndarray, sc.SeparationAuditResult, bool]:
    """Condition C: Minimum 2-role split.

    Returns (stems, recombined, audit, is_real_stems).
    Stereo frequency splits are strictly `is_real_stems=False` (analysis-only) and
    NEVER authorize independent role-relative timing warps in Condition E.
    """
    import session_graph as sg

    src_st = _ensure_stereo(src)
    if stems_dir is not None and stems_dir.exists():
        loaded: dict[str, np.ndarray] = {}
        for wav in sorted(stems_dir.glob("*.wav")):
            if wav.stem.lower() in ("instrumental", "mix", "master"):
                continue
            if reference_sha256 and sg.sha256_file(wav) == reference_sha256:
                raise ValueError(f"Cleanroom violation: stem {wav.name} matches reference WAV sha256")
            arr, s_sr = sf.read(wav, dtype="float64", always_2d=True)
            if s_sr == sr:
                n = min(len(src_st), len(arr))
                pad = np.zeros_like(src_st)
                pad[:n] = _ensure_stereo(arr[:n])
                loaded[wav.stem.lower()] = pad
        if len(loaded) >= 2:
            audit = sc.audit_condition_c_separation(src_st, loaded)
            recombined = sum(loaded.values())
            return loaded, recombined, audit, True

    # Deterministic zero-phase complementary 2-band split (analysis-only pseudo-stems)
    sos_lp = signal.butter(4, 200.0 / (0.5 * sr), btype="lowpass", output="sos")
    bass = signal.sosfiltfilt(sos_lp, src_st, axis=0)
    upper = src_st - bass
    stems = {"bass": bass, "upper": upper}
    audit = sc.audit_condition_c_separation(src_st, stems)
    recombined = bass + upper
    return stems, recombined, audit, False


def _shift_stem_events_sustain_safe(
    stem: np.ndarray,
    sr: int,
    event_samples: list[int],
    shift_ms_list: list[float],
    xfade_ms: float = 20.0,
) -> np.ndarray:
    """Apply bounded per-event shifts with cosine crossfades at low-energy midpoints."""
    n = len(stem)
    out = stem.copy()
    xf = max(16, int(round(xfade_ms * sr / 1000.0)))
    if not event_samples:
        return out

    # Pair each event with its rounded sample shift
    prev_shift = 0
    last_write = 0
    pairs = sorted(zip(event_samples, shift_ms_list), key=lambda p: p[0])
    for idx, (ev_s, sh_ms) in enumerate(pairs):
        sh = int(round(sh_ms * sr / 1000.0))
        if sh == prev_shift:
            continue
        # Place crossfade well before the target attack (or midpoint from previous)
        prev_ev = pairs[idx - 1][0] if idx > 0 else 0
        mid = max(last_write + xf, min(ev_s - xf, (prev_ev + ev_s) // 2))
        if mid + xf >= n or mid - prev_shift < 0 or mid - sh < 0 or mid + xf - prev_shift > n or mid + xf - sh > n:
            continue
        # Copy segment up to mid with prev_shift
        src_start = max(0, last_write - prev_shift)
        seg_len = mid - last_write
        if seg_len > 0 and src_start + seg_len <= n:
            out[last_write:mid] = stem[src_start : src_start + seg_len]
        # Cosine crossfade
        w = (0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, xf))))[:, None]
        out[mid : mid + xf] = (1.0 - w) * stem[mid - prev_shift : mid + xf - prev_shift] + w * stem[mid - sh : mid + xf - sh]
        last_write = mid + xf
        prev_shift = sh

    # Tail
    if last_write < n:
        src_start = max(0, last_write - prev_shift)
        rem = min(n - last_write, n - src_start)
        if rem > 0:
            out[last_write : last_write + rem] = stem[src_start : src_start + rem]
    return out


def _wsola_stereo(audio: np.ndarray, sr: int, duration_ratio: float) -> np.ndarray:
    """Deterministic stereo WSOLA time-stretch (pure NumPy/SciPy, preserves pitch & stereo phase)."""
    x = _ensure_stereo(audio)
    n_in = len(x)
    if n_in == 0 or abs(duration_ratio - 1.0) < 1e-6:
        return x.copy()
    win_len = max(64, int(round(0.040 * sr)))
    if win_len % 2 == 1:
        win_len += 1
    hs = win_len // 2
    search = max(8, int(round(0.010 * sr)))
    if n_in < win_len + 2 * search:
        return x.copy()

    n_out = max(1, int(round(n_in * duration_ratio)))
    # Complementary raised-cosine window (periodic Hann: 50% OLA sums to exact 1.0)
    win = (0.5 * (1.0 - np.cos(2.0 * np.pi * np.arange(win_len, dtype=np.float64) / win_len)))[:, None]
    out = np.zeros((n_out + win_len, 2), dtype=np.float64)
    # Seed first frame verbatim
    out[:win_len] += x[:win_len] * win
    prev_src = 0
    out_pos = hs
    while out_pos < n_out:
        exp_src = int(round(out_pos / duration_ratio))
        nat_src = prev_src + hs
        lo = max(0, exp_src - search)
        hi = min(n_in - win_len, exp_src + search)
        if hi < lo:
            best_src = max(0, min(n_in - win_len, exp_src))
        elif nat_src + hs > n_in:
            best_src = max(0, min(n_in - win_len, exp_src))
        else:
            ref_ov = x[nat_src : nat_src + hs]
            ref_e = float(np.sum(ref_ov * ref_ov))
            if ref_e <= 1e-12:
                best_src = max(0, min(n_in - win_len, exp_src))
            else:
                # Vectorized stereo normalized cross-correlation over [lo, hi]
                cand_slice = x[lo : hi + hs]
                c_l = signal.correlate(cand_slice[:, 0], ref_ov[:, 0], mode="valid")
                c_r = signal.correlate(cand_slice[:, 1], ref_ov[:, 1], mode="valid")
                dot = c_l + c_r
                sq = cand_slice[:, 0] ** 2 + cand_slice[:, 1] ** 2
                csum = np.concatenate([[0.0], np.cumsum(sq)])
                cand_e = csum[hs:] - csum[:-hs]
                ncc = np.where(cand_e > 1e-12, dot / np.sqrt(cand_e * ref_e), -2.0)
                max_ncc = float(np.max(ncc))
                # Deterministic tie-break: nearest expected position, then earliest
                ties = np.where(ncc >= max_ncc - 1e-12)[0]
                best_rel = min(int(k) for k in ties) if len(ties) == 1 else min(
                    (int(k) for k in ties), key=lambda k: (abs((lo + k) - exp_src), lo + k)
                )
                best_src = lo + best_rel

        out[out_pos : out_pos + win_len] += x[best_src : best_src + win_len] * win
        prev_src = best_src
        out_pos += hs

    # Fix boundary half-window at start/end so unity gain holds at sample 0
    res = out[:n_out]
    if n_in >= hs:
        fade_in = win[:hs]
        res[:hs] = x[:hs] * (1.0 - fade_in) + out[:hs]
    return res


def condition_D_shared_tempo(
    base_audio: np.ndarray,
    ref_audio: np.ndarray,
    sr: int,
    cycle_sec: float = 1.5,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Condition D: Pitch-preserving WSOLA shared-tempo curve only (bounded ±2%)."""
    src_perf = rdna.extract_performance_profile(base_audio, sr, cycle_sec=cycle_sec)
    ref_perf = rdna.extract_performance_profile(ref_audio, sr, cycle_sec=cycle_sec)
    target_ms = cycle_sec * 1000.0
    def _nearest_lag(lags: list[dict[str, float]]) -> float | None:
        if not lags:
            return None
        v = float(min(lags, key=lambda d: abs(d["lag_ms"] - target_ms))["lag_ms"])
        return v if math.isfinite(v) and v > 0 else None

    src_lag = _nearest_lag(src_perf["periodicity_top_lags"])
    ref_lag = _nearest_lag(ref_perf["periodicity_top_lags"])
    if src_lag is None or ref_lag is None:
        return base_audio.copy(), {
            "applied_tempo_ratio": 1.0,
            "duration_ratio": 1.0,
            "src_lag_ms": src_lag,
            "ref_lag_ms": ref_lag,
            "pitch_preserving_tsm_available": True,
            "tsm_backend": "wsola",
            "abstained": True,
        }

    ratio = ref_lag / src_lag
    tempo = float(np.clip(1.0 / ratio, 0.98, 1.02))
    duration_ratio = 1.0 / tempo
    out = _wsola_stereo(base_audio, sr, duration_ratio)
    return out, {
        "applied_tempo_ratio": round(tempo, 6),
        "duration_ratio": round(duration_ratio, 6),
        "measured_cycle_ratio": round(ratio, 5),
        "src_lag_ms": src_lag,
        "ref_lag_ms": ref_lag,
        "pitch_preserving_tsm_available": True,
        "tsm_backend": "wsola",
    }


def condition_E_role_timing(
    stems: dict[str, np.ndarray],
    ref_audio: np.ndarray,
    sr: int,
    audit: sc.SeparationAuditResult,
    *,
    is_real_stems: bool = False,
    strength: float = 0.55,
    max_shift_ms: float = 12.0,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Condition E: Bounded differential role-relative timing.

    Permitted ONLY on verified real stems passing Condition C (never stereo frequency splits),
    and preserves all untouched additional stems verbatim in the output sum.
    """
    if not is_real_stems:
        recombined = sum(stems.values())
        return recombined, {"applied": False, "reason": "stereo_split_analysis_only_abstained"}
    upper_key = "upper" if "upper" in stems else ("guitar" if "guitar" in stems else ("other" if "other" in stems else None))
    if not audit.passed or "bass" not in stems or upper_key is None:
        recombined = sum(stems.values())
        return recombined, {"applied": False, "reason": "condition_c_failed_or_missing_roles"}

    # Detect band-specific onsets in source stems and reference
    def _detect_onsets_ms(arr: np.ndarray, lo: float, hi: float) -> np.ndarray:
        odf = rdna.scale_invariant_band_flux(arr, sr, lo, hi, hop=96)
        med = float(np.median(odf) + 1e-9)
        peaks, _ = signal.find_peaks(odf, height=med * 2.2, distance=int(round(0.090 * sr / 96)))
        return peaks * (96.0 * 1000.0 / sr)

    src_bass_ms = _detect_onsets_ms(stems["bass"], 40.0, 180.0)
    ref_bass_ms = _detect_onsets_ms(ref_audio, 40.0, 180.0)
    src_pick_ms = _detect_onsets_ms(stems[upper_key], 2000.0, 8000.0)
    ref_pick_ms = _detect_onsets_ms(ref_audio, 2000.0, 8000.0)

    # Compute differential shifts for bass and upper independently
    bass_matches = sc.match_events_with_gaps(src_bass_ms, ref_bass_ms, max_gap_ms=45.0)
    pick_matches = sc.match_events_with_gaps(src_pick_ms, ref_pick_ms, max_gap_ms=45.0)

    def _compute_role_shifts(src_ms: np.ndarray, ref_ms: np.ndarray, matches: list[tuple[int, int | None]]) -> np.ndarray:
        if len(src_ms) == 0:
            return np.zeros(0, dtype=np.float64)
        ref_res = np.zeros(len(src_ms), dtype=np.float64)
        src_res = np.zeros(len(src_ms), dtype=np.float64)
        confs = np.zeros(len(src_ms), dtype=np.float64)
        for si, ri in matches:
            if ri is not None:
                ref_res[si] = ref_ms[ri]
                src_res[si] = src_ms[si]
                confs[si] = 0.8
        return sc.compute_differential_shifts_ms(
            ref_res, src_res, confs, alpha=strength, max_move_ms=max_shift_ms
        )

    bass_shifts = _compute_role_shifts(src_bass_ms, ref_bass_ms, bass_matches)
    pick_shifts = _compute_role_shifts(src_pick_ms, ref_pick_ms, pick_matches)

    bass_out = _shift_stem_events_sustain_safe(
        stems["bass"], sr, [int(round(t * sr / 1000.0)) for t in src_bass_ms], bass_shifts.tolist()
    )
    upper_out = _shift_stem_events_sustain_safe(
        stems[upper_key], sr, [int(round(t * sr / 1000.0)) for t in src_pick_ms], pick_shifts.tolist()
    )
    # Preserve all untouched additional stems verbatim
    out = bass_out + upper_out
    preserved = []
    for k, arr in stems.items():
        if k not in ("bass", upper_key):
            out = out + arr
            preserved.append(k)
    return out, {
        "applied": True,
        "upper_role": upper_key,
        "preserved_stems": preserved,
        "bass_events": len(src_bass_ms),
        "bass_matched": sum(1 for _, r in bass_matches if r is not None),
        "bass_mean_abs_shift_ms": round(float(np.mean(np.abs(bass_shifts))) if len(bass_shifts) else 0.0, 3),
        "upper_events": len(src_pick_ms),
        "upper_matched": sum(1 for _, r in pick_matches if r is not None),
        "upper_mean_abs_shift_ms": round(float(np.mean(np.abs(pick_shifts))) if len(pick_shifts) else 0.0, 3),
    }


def condition_F_articulation_or_overdub(
    base_audio: np.ndarray,
    ref_audio: np.ndarray,
    sr: int,
    overdub_path: Path | None = None,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Condition F: Isolated articulation/transient control or dry acoustic overdub (unconfounded from T)."""
    base = _ensure_stereo(base_audio)
    if overdub_path is not None:
        if not overdub_path.exists():
            raise FileNotFoundError(f"Requested overdub file not found: {overdub_path}")
        ov, ov_sr = sf.read(overdub_path, dtype="float64", always_2d=True)
        if ov_sr != sr:
            ov = signal.resample_poly(ov, sr, ov_sr, axis=0)
        ov_st = _ensure_stereo(ov)
        n = min(len(base), len(ov_st))
        out = base.copy()
        out[:n] += ov_st[:n] * (10.0 ** (-6.0 / 20.0))
        return out, {"mode": "dry_acoustic_overdub", "overdub": str(overdub_path), "baseline": "A_original"}

    # Isolated HPSS percussive transient excitation in upper pick band (>1.8 kHz, zero EQ/width mix)
    sos_hi = signal.butter(4, 1800.0 / (0.5 * sr), btype="highpass", output="sos")
    hi = signal.sosfiltfilt(sos_hi, base, axis=0)
    _, p_hi = sc.hpss_split(hi, sr)
    out = base + p_hi * (10.0 ** (3.5 / 20.0) - 1.0)
    return out, {
        "mode": "hpss_transient_articulation",
        "percussive_boost_db": 3.5,
        "baseline": "A_original",
    }


# ---------------------------------------------------------------------------
# Full Blind Ladder Runner
# ---------------------------------------------------------------------------

def run_ab_ladder(
    original_wav: Path,
    reference_wav: Path,
    out_dir: Path,
    *,
    legacy_b_wav: Path | None = None,
    stems_dir: Path | None = None,
    overdub_wav: Path | None = None,
    cycle_sec: float = 1.5,
    target_lufs: float = -18.0,
    seed: int = 20261219,
    regression_check: bool = False,
) -> dict[str, Any]:
    """Execute the full offline blind audition ladder (A, B, T, C, D, E, F)."""
    import session_graph as sg

    out_dir.mkdir(parents=True, exist_ok=True)
    ref_sha = sg.sha256_file(reference_wav)
    for label_chk, path_chk in (("original", original_wav), ("legacy_b", legacy_b_wav), ("overdub", overdub_wav)):
        if path_chk is not None and path_chk.exists() and sg.sha256_file(path_chk) == ref_sha:
            raise ValueError(f"Cleanroom violation: {label_chk} matches reference WAV sha256")

    orig, sr = sf.read(original_wav, dtype="float64", always_2d=True)
    ref, ref_sr = sf.read(reference_wav, dtype="float64", always_2d=True)
    if sr != ref_sr:
        ref = signal.resample_poly(ref, sr, ref_sr, axis=0)
    orig = _ensure_stereo(orig)
    ref = _ensure_stereo(ref)

    conditions: dict[str, tuple[np.ndarray, dict[str, Any]]] = {}
    conditions["A_original"] = (orig, {"description": "Untouched baseline"})

    if legacy_b_wav is not None and legacy_b_wav.exists():
        b_arr, b_sr = sf.read(legacy_b_wav, dtype="float64", always_2d=True)
        if b_sr != sr:
            b_arr = signal.resample_poly(b_arr, sr, b_sr, axis=0)
        conditions["B_legacy_transfer"] = (_ensure_stereo(b_arr), {"description": "Legacy stereo performance.py warp"})

    t_audio, t_meta = condition_T_tone_width(orig, ref, sr)
    conditions["T_tone_width_only"] = (t_audio, {"description": "Zero-phase 6-band EQ + M/S width >200 Hz", **t_meta})

    stems, c_audio, c_audit, is_real_stems = condition_C_separate_and_audit(
        orig, sr, stems_dir=stems_dir, reference_sha256=ref_sha
    )
    conditions["C_sep_recombined_unedited"] = (
        c_audio,
        {
            "description": "Unedited separation & recombination control",
            "is_real_stems": is_real_stems,
            "audit_passed": c_audit.passed,
            "null_residual_db": c_audit.null_residual_db,
            "max_bleed_db": c_audit.max_bleed_db,
            "action": c_audit.action,
        },
    )

    d_base = c_audio if c_audit.passed else orig
    d_audio, d_meta = condition_D_shared_tempo(d_base, ref, sr, cycle_sec=cycle_sec)
    conditions["D_shared_tempo_only"] = (d_audio, {"description": "Shared pulse/tempo curve only", **d_meta})

    e_audio, e_meta = condition_E_role_timing(stems, ref, sr, c_audit, is_real_stems=is_real_stems)
    conditions["E_role_relative_timing"] = (e_audio, {"description": "Bounded differential role-relative timing", **e_meta})

    f_audio, f_meta = condition_F_articulation_or_overdub(orig, ref, sr, overdub_path=overdub_wav)
    conditions["F_articulation_or_overdub"] = (f_audio, {"description": "Isolated articulation / dry acoustic overdub", **f_meta})

    # Reference profile for delta comparison
    ref_matched, ref_lufs, ref_tp = match_loudness_lufs(ref, sr, target_lufs=target_lufs)
    ref_dna = rdna.extract_production_dna(ref_matched, sr)
    ref_perf = rdna.extract_performance_profile(ref_matched, sr, cycle_sec=cycle_sec)

    # Randomize blind labels
    rng = random.Random(seed)
    cond_keys = list(conditions.keys())
    shuffled = cond_keys[:]
    rng.shuffle(shuffled)

    blind_key: dict[str, str] = {}
    metrics: dict[str, Any] = {
        "target_lufs": target_lufs,
        "sample_rate": sr,
        "seed": seed,
        "reference": {
            "path": str(reference_wav),
            "lufs": round(ref_lufs, 3),
            "true_peak_dbtp": round(ref_tp, 3),
            "side_mid": ref_dna["side_mid"],
            "bass_80_200_rel_db": ref_dna["bands"]["bass_80_200"]["rel_to_full_db"],
            "air_6k_16k_rel_db": ref_dna["bands"]["air_6k_16k"]["rel_to_full_db"],
        },
        "condition_c_audit": {
            "passed": c_audit.passed,
            "null_residual_db": c_audit.null_residual_db,
            "max_bleed_db": c_audit.max_bleed_db,
            "action": c_audit.action,
        },
        "conditions": {},
    }

    for idx, cname in enumerate(shuffled, start=1):
        label = f"Sample_{idx:02d}"
        wav_path = out_dir / f"{label}.wav"
        raw_audio, meta = conditions[cname]
        matched, _, _ = match_loudness_lufs(raw_audio, sr, target_lufs=target_lufs)
        sf.write(wav_path, matched.astype(np.float32), sr, subtype="PCM_24")
        # Read back exported PCM24 WAV to verify post-serialization loudness & true peak
        readback, rb_sr = sf.read(wav_path, dtype="float64", always_2d=True)
        lufs = integrated_lufs(readback, rb_sr)
        tp = true_peak_dbtp(readback)
        if abs(lufs - target_lufs) > 0.2 or tp > -0.95:
            wav_path.unlink(missing_ok=True)
            raise ValueError(f"{cname} failed post-PCM24 verification: lufs={lufs:.3f}, tp={tp:.3f}")

        reg_report = None
        if regression_check:
            from hit_critic import enforce_publish_gate
            reg_report = enforce_publish_gate(wav_path, target_lufs=target_lufs, excerpt_mode=True)
            if not reg_report["passed"]:
                wav_path.unlink(missing_ok=True)
                raise ValueError(f"{cname} failed excerpt regression gate: {reg_report['hard_failures']}")

        dna = rdna.extract_production_dna(readback, rb_sr)
        perf = rdna.extract_performance_profile(readback, rb_sr, cycle_sec=cycle_sec)
        blind_key[label] = cname
        cond_entry = {
            "blind_label": label,
            "wav_path": str(wav_path),
            "lufs": round(lufs, 3),
            "lufs_err_vs_target": round(abs(lufs - target_lufs), 3),
            "true_peak_dbtp": round(tp, 3),
            "crest_db": dna["crest_db"],
            "lr_corr": dna["lr_corr"],
            "side_mid": dna["side_mid"],
            "bass_80_200_rel_db": dna["bands"]["bass_80_200"]["rel_to_full_db"],
            "air_6k_16k_rel_db": dna["bands"]["air_6k_16k"]["rel_to_full_db"],
            "delta_bass_vs_ref_db": round(dna["bands"]["bass_80_200"]["rel_to_full_db"] - ref_dna["bands"]["bass_80_200"]["rel_to_full_db"], 2),
            "delta_air_vs_ref_db": round(dna["bands"]["air_6k_16k"]["rel_to_full_db"] - ref_dna["bands"]["air_6k_16k"]["rel_to_full_db"], 2),
            "delta_side_mid_vs_ref": round(dna["side_mid"] - ref_dna["side_mid"], 4),
            "bass_vs_pick_lag_ms": perf["bass_vs_pick_lag_ms"],
            "meta": meta,
        }
        if reg_report is not None:
            cond_entry["regression_gate"] = reg_report
        metrics["conditions"][cname] = cond_entry

    (out_dir / "blind_key.json").write_text(json.dumps(blind_key, indent=2, sort_keys=True), encoding="utf-8")
    (out_dir / "ladder_metrics.json").write_text(json.dumps(metrics, indent=2, sort_keys=True), encoding="utf-8")

    # Write human blind scoring sheet
    lines = [
        "# Lyra V7 Offline Blind Audition Sheet",
        "",
        f"- **Loudness target:** `{target_lufs:.1f} LUFS` (all samples matched within `±0.2 LU`, ITU-R BS.1770)",
        f"- **Condition C Audit:** `{'PASSED' if c_audit.passed else 'ABORTED -> intact_bed'}` (null `{c_audit.null_residual_db:.1f} dB`, bleed `{c_audit.max_bleed_db:.1f} dB`)",
        "- **Rule:** Score each `Sample_0X.wav` BEFORE opening `blind_key.json`. Rate 1 (poor) to 5 (best).",
        "",
        "| Blind Sample | Groove (1-5) | Naturalness (1-5) | Ref Resemblance (1-5) | Artifacts (5=clean) | Preserves Misa (1-5) | Notes |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :--- |",
    ]
    for idx in range(1, len(shuffled) + 1):
        lines.append(f"| `Sample_{idx:02d}.wav` | | | | | | |")
    lines += [
        "",
        "## Stopping Rules",
        "1. If **C** degrades naturalness or fails null/bleed, abandon stem warping and use intact-bed + dry overdub / upstream `cover`.",
        "2. If **T** (tone/width only) closes >30% of the perceived gap, lock 6-band EQ + M/S width >200 Hz into Record Finisher first.",
        "3. If **E** fails to beat **D** in blind listening despite lower lag metrics, prioritize articulation (`F` / dry overdub / dry-excitation LoRA).",
    ]
    (out_dir / "blind_scoring_sheet.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return metrics


def main() -> None:
    ap = argparse.ArgumentParser(description="Lyra V7 Offline Blind Audition Harness (0 CU)")
    ap.add_argument("--original", required=True, type=Path)
    ap.add_argument("--reference", required=True, type=Path)
    ap.add_argument("--out-dir", required=True, type=Path)
    ap.add_argument("--legacy-b", type=Path, default=None)
    ap.add_argument("--stems-dir", type=Path, default=None)
    ap.add_argument("--overdub", type=Path, default=None)
    ap.add_argument("--cycle-sec", type=float, default=1.5)
    ap.add_argument("--target-lufs", type=float, default=-18.0)
    ap.add_argument("--seed", type=int, default=20261219)
    ap.add_argument("--regression-check", action="store_true")
    args = ap.parse_args()

    res = run_ab_ladder(
        args.original,
        args.reference,
        args.out_dir,
        legacy_b_wav=args.legacy_b,
        stems_dir=args.stems_dir,
        overdub_wav=args.overdub,
        cycle_sec=args.cycle_sec,
        target_lufs=args.target_lufs,
        seed=args.seed,
        regression_check=args.regression_check,
    )
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
