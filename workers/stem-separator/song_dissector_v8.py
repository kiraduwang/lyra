"""Lyra V8 — 6-Layer Deep Song Dissector (Pure NumPy/SciPy, 0 CU).

Reverse-engineers any stereo WAV reference into a cleanroom `SongBlueprintV8`
for Astra symbolic recomposition and hybrid real-instrument rendering:
  1. Structural Segmentation (Bar-level Chroma+MFCC Self-Similarity Matrix & Foote Novelty)
  2. 5-Band Role Activity Matrix (Arrangement Density & Instrument Entrance/Dropout Map)
  3. Micro-Groove & Subdivision Fingerprint (Bar-phase timing & accent contour)
  4. Harmonic Tension & Cadence Trajectory (Key-relative tension curve & harmonic rhythm)
  5. Spatial & Dynamic Headroom Map (<140 Hz mono correlation, >200 Hz M/S width, crest)
  6. Hook & Motif Recurrence Window (Highest off-diagonal SSM recurrence)

Cleanroom guarantee: Emits ONLY structural, harmonic, spectral, and timing
descriptors — NEVER raw audio samples or melodic pitch copies.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
from scipy import signal

import reference_deconstructor as rdec
import reference_dna as rdna
import session_graph as sg


ACTIVITY_BANDS: tuple[tuple[str, float, float], ...] = (
    ("sub_20_80", 20.0, 80.0),
    ("bass_80_200", 80.0, 200.0),
    ("body_200_1200", 200.0, 1200.0),
    ("lead_1200_4000", 1200.0, 4000.0),
    ("air_4000_12000", 4000.0, 12000.0),
)

# Relative tension of scale degrees (semitones above tonic): 0=tonic, 7=dominant, 6=tritone
_DEGREE_TENSION: dict[int, float] = {
    0: 0.10,  # I / i (home)
    1: 0.85,  # bII (Phrygian/Neapolitan tension)
    2: 0.45,  # ii (pre-dominant)
    3: 0.30,  # bIII (relative major)
    4: 0.35,  # III
    5: 0.50,  # IV / iv (subdominant)
    6: 0.95,  # bV / #IV (tritone peak)
    7: 0.80,  # V / v (dominant pull)
    8: 0.55,  # bVI (epic/deceptive)
    9: 0.40,  # VI
    10: 0.65, # bVII (backdoor dominant)
    11: 0.90, # vii (leading tone)
}

_NOTE_TO_PC: dict[str, int] = {
    "C": 0, "C#": 1, "Db": 1, "D": 2, "D#": 3, "Eb": 3, "E": 4, "F": 5,
    "F#": 6, "Gb": 6, "G": 7, "G#": 8, "Ab": 8, "A": 9, "A#": 10, "Bb": 10, "B": 11,
}


def _chord_root_pc(chord: str) -> int | None:
    if not chord:
        return None
    if len(chord) >= 2 and chord[:2] in _NOTE_TO_PC:
        return _NOTE_TO_PC[chord[:2]]
    return _NOTE_TO_PC.get(chord[0])


def _key_tonic_pc(key_name: str) -> int:
    if not key_name:
        return 0
    tok = key_name.strip().split()[0]
    return _NOTE_TO_PC.get(tok, 0)


def _safe_bandpass(x: np.ndarray, sr: int, lo_hz: float, hi_hz: float) -> np.ndarray:
    nyq = 0.5 * sr
    lo = max(10.0, lo_hz) / nyq
    hi = min(nyq * 0.98, hi_hz) / nyq
    if lo >= hi or len(x) < 32:
        return np.zeros_like(x)
    sos = signal.butter(4, [lo, hi], btype="bandpass", output="sos")
    return signal.sosfiltfilt(sos, x, axis=0)


def compute_bar_ssm(bar_features: np.ndarray) -> np.ndarray:
    """Cosine Self-Similarity Matrix (N_bars x N_bars) in [-1, 1]."""
    n = len(bar_features)
    if n == 0:
        return np.zeros((0, 0), dtype=np.float64)
    norms = np.linalg.norm(bar_features, axis=1, keepdims=True)
    safe = np.where(norms > 1e-12, bar_features / np.maximum(norms, 1e-12), 0.0)
    ssm = safe @ safe.T
    return np.clip(ssm, -1.0, 1.0)


def foote_novelty_curve(ssm: np.ndarray, kernel_radius: int = 2) -> np.ndarray:
    """Foote (2000) Gaussian-tapered checkerboard novelty score along SSM diagonal."""
    n = len(ssm)
    if n == 0:
        return np.zeros(0, dtype=np.float64)
    if n < 3:
        return np.zeros(n, dtype=np.float64)

    r = max(1, min(kernel_radius, n // 2))
    coords = np.arange(-r, r + 1, dtype=np.float64)
    # Checkerboard sign: +1 in same-half quadrants, -1 in cross-boundary quadrants
    g = np.exp(-0.5 * (coords / max(1.0, r * 0.6)) ** 2)
    gauss_2d = np.outer(g, g)
    sign_1d = np.where(coords < 0, -1.0, np.where(coords > 0, 1.0, 0.0))
    checker = np.outer(sign_1d, sign_1d) * gauss_2d
    k_norm = float(np.sum(np.abs(checker))) + 1e-12
    checker /= k_norm

    nov = np.zeros(n, dtype=np.float64)
    padded = np.pad(ssm, r, mode="edge")
    for i in range(n):
        patch = padded[i : i + 2 * r + 1, i : i + 2 * r + 1]
        nov[i] = float(np.sum(patch * checker))
    return np.maximum(0.0, nov)


def segment_structure(
    ssm: np.ndarray,
    bar_rms_db: list[float],
    *,
    min_section_bars: int = 4,
) -> list[dict[str, Any]]:
    """Segment bars into labeled structural sections with energy arc."""
    n = len(bar_rms_db)
    if n == 0:
        return []
    if n < min_section_bars * 2:
        mean_db = round(float(np.mean(bar_rms_db)), 2)
        return [{
            "label": "Main_Loop",
            "start_bar": 0,
            "end_bar": n,
            "bars": n,
            "mean_rms_dbfs": mean_db,
            "energy_rank": 1,
        }]

    nov_ssm = foote_novelty_curve(ssm, kernel_radius=min(3, max(1, n // 6)))
    # Combine structural SSM novelty with bar-to-bar dynamic (RMS dB) novelty
    rms_arr = np.asarray(bar_rms_db, dtype=np.float64)
    nov_rms = np.zeros(n, dtype=np.float64)
    if n >= 2:
        nov_rms[1:] = np.abs(np.diff(rms_arr)) / 12.0  # 6 dB jump -> 0.5 novelty
    nov = 0.65 * nov_ssm + 0.35 * nov_rms
    thr = float(np.mean(nov) + 0.55 * np.std(nov))
    peaks, _ = signal.find_peaks(nov, height=max(thr, 0.08), distance=min_section_bars)
    boundaries = [0] + [int(p) for p in peaks if min_section_bars <= int(p) <= n - min_section_bars] + [n]

    raw_secs: list[dict[str, Any]] = []
    for a, b in zip(boundaries[:-1], boundaries[1:]):
        seg_db = bar_rms_db[a:b]
        raw_secs.append({
            "start_bar": a,
            "end_bar": b,
            "bars": b - a,
            "mean_rms_dbfs": round(float(np.mean(seg_db)), 2),
        })

    # Rank sections by energy to assign musical labels (Intro / Verse / Chorus / Breakdown / Climax / Outro)
    order = sorted(range(len(raw_secs)), key=lambda i: raw_secs[i]["mean_rms_dbfs"])
    rank_map = {idx: r + 1 for r, idx in enumerate(order)}
    max_db = max(s["mean_rms_dbfs"] for s in raw_secs)
    min_db = min(s["mean_rms_dbfs"] for s in raw_secs)

    for idx, sec in enumerate(raw_secs):
        sec["energy_rank"] = rank_map[idx]
        db = sec["mean_rms_dbfs"]
        if idx == 0 and db < max_db - 1.5:
            sec["label"] = "Intro"
        elif idx == len(raw_secs) - 1 and db < max_db - 1.5:
            sec["label"] = "Outro"
        elif db >= max_db - 0.8 and idx >= len(raw_secs) // 2:
            sec["label"] = "Climax" if len(raw_secs) >= 4 else "Chorus"
        elif db >= max_db - 1.5:
            sec["label"] = "Chorus"
        elif db <= min_db + 1.0 and 0 < idx < len(raw_secs) - 1:
            sec["label"] = "Breakdown"
        else:
            sec["label"] = "Verse"
    return raw_secs


def detect_hook_window(ssm: np.ndarray, window_bars: int = 4) -> dict[str, Any]:
    """Locate the highest-recurrence motif/hook window via off-diagonal SSM energy."""
    n = len(ssm)
    if n == 0:
        return {"start_bar": 0, "end_bar": 0, "recurrence_score": 0.0}
    w = max(1, min(window_bars, n))
    if n <= w:
        return {"start_bar": 0, "end_bar": n, "recurrence_score": 1.0}

    best_start = 0
    best_score = -1.0
    for i in range(0, n - w + 1):
        scores: list[float] = []
        for j in range(0, n - w + 1):
            if abs(i - j) < w:
                continue
            diag = np.diag(ssm[i : i + w, j : j + w])
            scores.append(float(np.mean(diag)))
        sc_val = float(np.max(scores)) if scores else 0.0
        if sc_val > best_score:
            best_score = sc_val
            best_start = i
    return {
        "start_bar": best_start,
        "end_bar": best_start + w,
        "recurrence_score": round(max(0.0, best_score), 4),
    }


def extract_micro_groove_template(
    audio: np.ndarray,
    sr: int,
    bar_sec: float,
    subdivisions: int = 12,
) -> dict[str, Any]:
    """Estimate bar-phase subdivision timing residuals (ms) & accent contour (dB)."""
    if bar_sec <= 0 or len(audio) < int(sr * 0.25):
        return {"subdivisions": subdivisions, "slots": []}
    hop = 96  # 2 ms at 48 kHz
    hop_ms = hop * 1000.0 / sr
    odf = rdna.scale_invariant_band_flux(audio, sr, 200.0, 8000.0, hop=hop)
    if len(odf) < 16 or float(np.std(odf)) <= 1e-12:
        return {"subdivisions": subdivisions, "slots": []}

    bar_ms = bar_sec * 1000.0
    slot_ms = bar_ms / float(subdivisions)
    search_rad_frames = max(2, int(round((0.35 * slot_ms) / hop_ms)))
    n_bars = max(1, int(math.floor((len(audio) / float(sr)) / bar_sec)))

    slot_offsets: list[list[float]] = [[] for _ in range(subdivisions)]
    slot_strengths: list[list[float]] = [[] for _ in range(subdivisions)]
    med_odf = float(np.median(odf) + 1e-12)

    for b in range(n_bars):
        for s in range(subdivisions):
            t_ms = b * bar_ms + s * slot_ms
            c_idx = int(round(t_ms / hop_ms))
            lo = max(0, c_idx - search_rad_frames)
            hi = min(len(odf), c_idx + search_rad_frames + 1)
            if hi <= lo:
                continue
            seg = odf[lo:hi]
            pk_rel = int(np.argmax(seg))
            pk_val = float(seg[pk_rel])
            if pk_val >= 1.5 * med_odf:
                offset_ms = (lo + pk_rel - c_idx) * hop_ms
                slot_offsets[s].append(offset_ms)
                slot_strengths[s].append(20.0 * math.log10(max(pk_val / med_odf, 1e-3)))

    all_str = [v for sub in slot_strengths for v in sub]
    med_str = float(np.median(all_str)) if all_str else 0.0

    slots: list[dict[str, Any]] = []
    for s in range(subdivisions):
        offs = slot_offsets[s]
        strs = slot_strengths[s]
        conf = round(len(offs) / float(n_bars), 3)
        slots.append({
            "subdivision": s,
            "phase_in_bar": round(s / float(subdivisions), 4),
            "timing_residual_ms": round(float(np.median(offs)), 2) if offs else 0.0,
            "accent_db": round(float(np.median(strs) - med_str), 2) if strs else 0.0,
            "confidence": conf,
        })
    return {"subdivisions": subdivisions, "bars_analyzed": n_bars, "slots": slots}


def dissect_song(
    wav_path: Path | str,
    *,
    hint_bpm: float | None = None,
    hint_meter: str | None = None,
    subdivisions: int = 12,
    stem_wavs: dict[str, Path] | None = None,
    decoded_midi: dict | None = None,
) -> dict[str, Any]:
    """Run full 6-layer Song Dissector V8 on any stereo WAV (pure CPU, 0 CU)."""
    if decoded_midi:
        hint_bpm = hint_bpm or decoded_midi.get("bpm")
        hint_meter = hint_meter or decoded_midi.get("meter")
    path = Path(wav_path)
    stereo, sr = rdna.read_wav_stereo(path)
    if stereo.size == 0 or not np.all(np.isfinite(stereo)):
        raise ValueError("Input WAV must be non-empty finite stereo audio")

    ir = rdec.deconstruct_reference(str(path), hint_bpm=hint_bpm, hint_meter=hint_meter, run_basic_pitch=False)
    grid = ir["grid"]
    bar_sec = grid["bar_duration_sec"]
    bar_map = ir["bar_map"]
    mono = stereo.mean(axis=1)
    tonic_pc = _key_tonic_pc(ir["key_estimate"]["key"])

    # Pre-filter 5 activity bands once for O(N) bar slicing
    if not stem_wavs:
        band_signals = {name: _safe_bandpass(mono, sr, lo, hi) for name, lo, hi in ACTIVITY_BANDS}
        low_stereo = _safe_bandpass(stereo, sr, 20.0, 140.0)
    else:
        low_stereo = np.zeros_like(stereo)
        band_signals = {name: np.zeros_like(mono) for name, _, _ in ACTIVITY_BANDS}
        for stem in stem_wavs.values():
            samples, rate = rdna.read_wav_stereo(Path(stem))
            if not samples.size or not np.isfinite(samples).all():
                raise ValueError("Invalid isolated stem")
            if rate != sr:
                samples = signal.resample_poly(samples, sr, rate, axis=0)
            samples = samples[:len(mono)]
            low_stereo[:len(samples)] += _safe_bandpass(samples, sr, 20, 140)
            for name, lo, hi in ACTIVITY_BANDS:
                filtered = _safe_bandpass(samples, sr, lo, hi)
                band_signals[name][:len(samples)] += np.mean(filtered**2, axis=1)
        for power in band_signals.values():
            np.sqrt(power, out=power)
    hi_stereo = _safe_bandpass(stereo, sr, 200.0, min(14000.0, 0.48 * sr))

    bar_features: list[np.ndarray] = []
    bar_rms_db: list[float] = []
    role_activity: list[dict[str, float]] = []
    harmonic_tension: list[dict[str, Any]] = []
    spatial_map: list[dict[str, Any]] = []

    raw_band_rms: dict[str, list[float]] = {name: [] for name, _, _ in ACTIVITY_BANDS}

    for b in bar_map:
        i0 = int(round(b["start_s"] * sr))
        i1 = min(len(mono), int(round(b["end_s"] * sr)))
        if i1 - i0 < 64:
            continue
        seg_mono = mono[i0:i1]
        chroma = rdec._compute_chroma_vector(seg_mono, sr)
        b_rms_vals = []
        for name, _, _ in ACTIVITY_BANDS:
            floor = 0. if stem_wavs else 1e-15
            val = float(np.sqrt(np.mean(band_signals[name][i0:i1] ** 2) + floor))
            raw_band_rms[name].append(val)
            b_rms_vals.append(math.log1p(val * 100.0))
        bar_features.append(np.concatenate([chroma, np.array(b_rms_vals, dtype=np.float64)]))
        bar_rms_db.append(float(b["rms_dbfs"]))

        # Harmonic tension
        rpc = _chord_root_pc(b["chord"])
        deg = ((rpc - tonic_pc) % 12) if rpc is not None else 0
        harmonic_tension.append({
            "bar": b["bar"],
            "chord": b["chord"],
            "degree_semitones": deg,
            "tension": _DEGREE_TENSION.get(deg, 0.5),
        })

        # Spatial & headroom per bar
        ls = low_stereo[i0:i1]
        hs = hi_stereo[i0:i1]
        l_std = float(np.std(ls[:, 0]))
        r_std = float(np.std(ls[:, 1]))
        low_corr = float(np.corrcoef(ls[:, 0], ls[:, 1])[0, 1]) if (l_std > 1e-12 and r_std > 1e-12) else 1.0
        mid_h = 0.5 * (hs[:, 0] + hs[:, 1])
        side_h = 0.5 * (hs[:, 0] - hs[:, 1])
        sm_hi = float(np.sqrt(np.mean(side_h ** 2) + 1e-15) / np.sqrt(np.mean(mid_h ** 2) + 1e-15))
        seg_st = stereo[i0:i1]
        pk = float(np.max(np.abs(seg_st)) + 1e-12)
        rms = float(np.sqrt(np.mean(seg_st ** 2) + 1e-15))
        spatial_map.append({
            "bar": b["bar"],
            "low_mono_corr": round(low_corr, 4),
            "high_side_mid": round(sm_hi, 4),
            "crest_db": round(20.0 * math.log10(pk / rms), 2),
        })

    # Normalize 5-band role activity to [0, 1] per band across the track
    band_max = {name: max(vals) if vals else 1.0 for name, vals in raw_band_rms.items()}
    for idx in range(len(bar_rms_db)):
        role_activity.append({
            "bar": idx + 1,
            **{
                name: round(raw_band_rms[name][idx] / max(band_max[name], 1e-12), 3)
                for name, _, _ in ACTIVITY_BANDS
            },
        })

    feat_mat = np.vstack(bar_features) if bar_features else np.zeros((0, 17), dtype=np.float64)
    ssm = compute_bar_ssm(feat_mat)
    sections = segment_structure(ssm, bar_rms_db)
    hook = detect_hook_window(ssm, window_bars=min(4, max(1, len(bar_rms_db) // 2)))
    groove = extract_micro_groove_template(
        stereo, sr, bar_sec if (bar_sec and bar_sec > 0) else 1.5, subdivisions=subdivisions
    )

    # Harmonic rhythm: chord changes per bar
    chords = [h["chord"] for h in harmonic_tension]
    changes = sum(1 for a, b in zip(chords, chords[1:]) if a != b)
    harmonic_rhythm = round(changes / max(1, len(chords) - 1), 3) if len(chords) > 1 else 0.0

    # Macro-dynamic lift (Chorus/Climax vs lowest Verse/Breakdown)
    sec_dbs = [s["mean_rms_dbfs"] for s in sections]
    macro_lift_db = round(max(sec_dbs) - min(sec_dbs), 2) if len(sec_dbs) >= 2 else 0.0

    blueprint: dict[str, Any] = {
        "schema_version": "lyra_v8_song_blueprint_1.0",
        "dissection_source": "decoded_stems_and_midi" if stem_wavs else "mix_only",
        "source_file": path.name,
        "source_sha256": sg.sha256_file(path),
        "cleanroom_no_audio_samples": True,
        "sample_rate": sr,
        "duration_sec": ir["duration_sec"],
        "key_estimate": ir["key_estimate"],
        "grid": grid,
        "sections": sections,
        "macro_lift_db": macro_lift_db,
        "hook_window": hook,
        "role_activity_matrix": role_activity,
        "micro_groove": groove,
        "harmonic_tension_arc": harmonic_tension,
        "harmonic_rhythm": harmonic_rhythm,
        "spatial_headroom_map": spatial_map,
        "production_dna": ir["production_dna"],
        "performance_profile": ir["performance_profile"],
    }
    # Validate strict JSON compliance (no NaN/Inf)
    json.dumps(blueprint, allow_nan=False)
    return blueprint
