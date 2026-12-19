"""Lyra V7 Reference Deconstructor (Audio -> Musical IR for Astra & ACE-Step 1.5 XL).

Extracts a structured Musical Intermediate Representation (IR) from any 48 kHz
stereo/mono WAV offline (0 CU, pure NumPy/SciPy, with an optional Spotify Basic
Pitch hook when installed):
  1. Meter & Tempo Grid (beat period, BPM, 3/4 vs 4/4 confidence)
  2. Bar-by-Bar Chromagram & Chord Progression (key + major/minor triad fit)
  3. Bass-Line Root Contour (40-180 Hz per-beat fundamental pitch estimate)
  4. Arrangement Energy & Onset Density Arc (per-bar RMS + transient density)
  5. Production DNA & Performance Profile (via reference_dna.py)
  6. Astra Recomposition Packet + ACE-Step 1.5 XL Model Routing Hint
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from scipy import signal

from reference_dna import analyze_wav, read_wav_stereo

PITCH_CLASSES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]

# Krumhansl-Schmuckler key profiles (major / minor)
_MAJOR_PROFILE = np.array(
    [6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88],
    dtype=np.float64,
)
_MINOR_PROFILE = np.array(
    [6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17],
    dtype=np.float64,
)


def _build_chord_templates() -> List[Tuple[str, np.ndarray]]:
    templates: List[Tuple[str, np.ndarray]] = []
    for root in range(12):
        maj = np.zeros(12, dtype=np.float64)
        maj[[root, (root + 4) % 12, (root + 7) % 12]] = [1.0, 0.8, 0.9]
        maj /= np.linalg.norm(maj)
        templates.append((f"{PITCH_CLASSES[root]}", maj))

        min_ = np.zeros(12, dtype=np.float64)
        min_[[root, (root + 3) % 12, (root + 7) % 12]] = [1.0, 0.8, 0.9]
        min_ /= np.linalg.norm(min_)
        templates.append((f"{PITCH_CLASSES[root]}m", min_))
    return templates


_CHORD_TEMPLATES = _build_chord_templates()


def _hz_to_midi(freq_hz: float) -> float:
    return 69.0 + 12.0 * math.log2(max(freq_hz, 1e-6) / 440.0)


def _midi_to_note_name(midi_note: int) -> str:
    pc = PITCH_CLASSES[midi_note % 12]
    octave = (midi_note // 12) - 1
    return f"{pc}{octave}"


def _compute_chroma_vector(mono: np.ndarray, sr: int) -> np.ndarray:
    """Fold STFT magnitude (65 Hz - 2400 Hz) into a 12-bin L2-normalized chroma vector."""
    if len(mono) < 2048:
        mono = np.pad(mono, (0, 2048 - len(mono)))
    nperseg = min(16384, len(mono))
    freqs, _, Zxx = signal.stft(mono, fs=sr, nperseg=nperseg, noverlap=nperseg // 2)
    mag = np.mean(np.abs(Zxx), axis=1)
    chroma = np.zeros(12, dtype=np.float64)
    mask = (freqs >= 110.0) & (freqs <= 2400.0)
    for f, m in zip(freqs[mask], mag[mask]):
        midi_val = _hz_to_midi(float(f))
        pc = int(round(midi_val)) % 12
        chroma[pc] += float(m) ** 2
    norm = float(np.linalg.norm(chroma))
    if norm > 1e-12:
        chroma /= norm
    return chroma


def _estimate_key(global_chroma: np.ndarray) -> Dict[str, Any]:
    best_name = "C Major"
    best_corr = -2.0
    for shift in range(12):
        maj_p = np.roll(_MAJOR_PROFILE, shift)
        min_p = np.roll(_MINOR_PROFILE, shift)
        c_maj = float(np.corrcoef(global_chroma, maj_p)[0, 1]) if np.std(global_chroma) > 0 else 0.0
        c_min = float(np.corrcoef(global_chroma, min_p)[0, 1]) if np.std(global_chroma) > 0 else 0.0
        if c_maj > best_corr:
            best_corr = c_maj
            best_name = f"{PITCH_CLASSES[shift]} Major"
        if c_min > best_corr:
            best_corr = c_min
            best_name = f"{PITCH_CLASSES[shift]} Minor"
    return {"key": best_name, "confidence": round(best_corr, 3)}


def _match_chord(chroma: np.ndarray) -> Tuple[str, float]:
    if float(np.linalg.norm(chroma)) < 1e-9:
        return "N", 0.0
    best_label = "N"
    best_score = -1.0
    for label, tmpl in _CHORD_TEMPLATES:
        score = float(np.dot(chroma, tmpl))
        if score > best_score:
            best_score = score
            best_label = label
    return best_label, round(best_score, 3)


def _estimate_bass_note(segment: np.ndarray, sr: int) -> Optional[str]:
    """Estimate dominant bass fundamental in 40-180 Hz via windowed FFT peak."""
    if len(segment) < 1024:
        return None
    sos = signal.butter(4, [38.0, 190.0], btype="bandpass", fs=sr, output="sos")
    low = signal.sosfiltfilt(sos, segment)
    rms = float(np.sqrt(np.mean(low ** 2) + 1e-15))
    if rms < 1e-4:
        return None
    nfft = 1 << (max(4096, len(low)) - 1).bit_length()
    win = np.hanning(len(low))
    spec = np.abs(np.fft.rfft(low * win, n=nfft))
    freqs = np.fft.rfftfreq(nfft, d=1.0 / sr)
    band = (freqs >= 40.0) & (freqs <= 180.0)
    idx = int(np.argmax(spec[band]))
    peak_hz = float(freqs[band][idx])
    midi_note = int(round(_hz_to_midi(peak_hz)))
    return _midi_to_note_name(midi_note)


def _infer_tempo_and_meter(mono: np.ndarray, sr: int, hint_bpm: Optional[float] = None,
                           hint_meter: Optional[str] = None) -> Dict[str, Any]:
    """Estimate beat period via broadband onset-flux autocorrelation with strict validation."""
    import math
    import session_graph as sg

    if sr <= 0 or mono.ndim != 1 or len(mono) == 0 or not np.all(np.isfinite(mono)):
        raise ValueError("Expected non-empty finite mono audio with positive sample rate")
    if hint_bpm is not None:
        if not isinstance(hint_bpm, (int, float)) or not math.isfinite(hint_bpm) or not (30.0 <= float(hint_bpm) <= 300.0):
            raise ValueError(f"Invalid hint_bpm: {hint_bpm!r}")
    if hint_meter is not None:
        sg.parse_timesignature(hint_meter)

    rms = float(np.sqrt(np.mean(mono ** 2)))
    if rms < 1e-6 or len(mono) < 2048:
        active_bpm = float(hint_bpm) if hint_bpm is not None else None
        active_meter = hint_meter if hint_meter is not None else None
        bpb = None
        bar_sec = None
        if active_bpm is not None and active_meter is not None:
            num, den = sg.parse_timesignature(active_meter)
            bpb = num * (4.0 / den)
            bar_sec = round(sg.bar_duration_sec(active_bpm, active_meter), 4)
        return {
            "estimated_bpm": None,
            "beat_autocorr_r": 0.0,
            "r_3_beat": 0.0,
            "r_4_beat": 0.0,
            "inferred_meter": None,
            "active_bpm": active_bpm,
            "active_meter": active_meter,
            "beats_per_bar": bpb,
            "bar_duration_sec": bar_sec,
            "status": "insufficient_signal",
        }

    hop = 512
    nperseg = min(2048, len(mono))
    noverlap = max(0, nperseg - hop)
    _, _, Zxx = signal.stft(mono, fs=sr, nperseg=nperseg, noverlap=noverlap)
    mag = np.abs(Zxx)
    flux = np.sum(np.maximum(0.0, np.diff(mag, axis=1)), axis=0)
    flux = flux - np.mean(flux)
    frame_rate = sr / hop

    ac = signal.correlate(flux, flux, mode="full")[len(flux) - 1:]
    if ac[0] <= 1e-12:
        active_bpm = float(hint_bpm) if hint_bpm is not None else None
        active_meter = hint_meter if hint_meter is not None else None
        bpb = None
        bar_sec = None
        if active_bpm is not None and active_meter is not None:
            num, den = sg.parse_timesignature(active_meter)
            bpb = num * (4.0 / den)
            bar_sec = round(sg.bar_duration_sec(active_bpm, active_meter), 4)
        return {
            "estimated_bpm": None,
            "beat_autocorr_r": 0.0,
            "r_3_beat": 0.0,
            "r_4_beat": 0.0,
            "inferred_meter": None,
            "active_bpm": active_bpm,
            "active_meter": active_meter,
            "beats_per_bar": bpb,
            "bar_duration_sec": bar_sec,
            "status": "insufficient_flux",
        }
    ac = ac / ac[0]

    # Search beat lags strictly inside 65..175 BPM
    min_lag = max(1, int(math.ceil(frame_rate * 60.0 / 175.0)))
    max_lag = min(len(ac) - 1, int(math.floor(frame_rate * 60.0 / 65.0)))
    if max_lag < min_lag:
        est_bpm = None
        beat_r = 0.0
        r3 = r4 = 0.0
        inferred_meter = None
    else:
        best_lag = min_lag + int(np.argmax(ac[min_lag:max_lag + 1]))
        beat_sec = best_lag / frame_rate
        est_bpm = round(60.0 / beat_sec, 2)
        beat_r = round(float(ac[best_lag]), 3)
        lag_3 = int(round(best_lag * 3))
        lag_4 = int(round(best_lag * 4))
        r3 = float(ac[lag_3]) if lag_3 < len(ac) else 0.0
        r4 = float(ac[lag_4]) if lag_4 < len(ac) else 0.0
        inferred_meter = "3/4" if r3 > r4 else ("4/4" if r4 > r3 else "ambiguous")

    bpm = float(hint_bpm) if hint_bpm is not None else est_bpm
    meter = hint_meter if hint_meter is not None else (inferred_meter if inferred_meter in ("3/4", "4/4") else "4/4")
    num, den = sg.parse_timesignature(meter)
    beats_per_bar = num * (4.0 / den)
    bar_sec = sg.bar_duration_sec(bpm, meter) if bpm is not None else None

    return {
        "estimated_bpm": est_bpm,
        "beat_autocorr_r": beat_r,
        "r_3_beat": round(r3, 3),
        "r_4_beat": round(r4, 3),
        "inferred_meter": inferred_meter,
        "active_bpm": bpm,
        "active_meter": meter,
        "beats_per_bar": beats_per_bar,
        "bar_duration_sec": round(bar_sec, 4) if bar_sec is not None else None,
        "status": "ok" if bpm is not None else "insufficient_signal",
    }


def _try_basic_pitch_notes(wav_path: str) -> Dict[str, Any]:
    """Optional Spotify Basic Pitch AMT hook when installed on PC/Colab."""
    try:
        from basic_pitch.inference import predict  # type: ignore
    except ImportError:
        return {
            "available": False,
            "note_count": 0,
            "notes_preview": [],
            "hint": "Install `pip install basic-pitch` on PC/Colab to attach polyphonic MIDI + pitch-bend contours.",
        }
    _, _, note_events = predict(wav_path)
    preview = [
        {
            "start_s": round(float(ev[0]), 3),
            "end_s": round(float(ev[1]), 3),
            "midi": int(ev[2]),
            "note": _midi_to_note_name(int(ev[2])),
            "amp": round(float(ev[3]), 3),
        }
        for ev in note_events[:32]
    ]
    return {"available": True, "note_count": len(note_events), "notes_preview": preview}


def deconstruct_reference(
    wav_path: str,
    *,
    hint_bpm: Optional[float] = None,
    hint_meter: Optional[str] = None,
    run_basic_pitch: bool = False,
) -> Dict[str, Any]:
    """Deconstruct a reference WAV into a full Musical IR for Astra + ACE-Step 1.5 XL."""
    stereo, sr = read_wav_stereo(Path(wav_path))
    mono = np.mean(stereo, axis=1)
    duration_sec = round(len(mono) / sr, 3)

    grid = _infer_tempo_and_meter(mono, sr, hint_bpm=hint_bpm, hint_meter=hint_meter)
    global_chroma = _compute_chroma_vector(mono, sr)
    key_info = _estimate_key(global_chroma)

    bar_sec = grid["bar_duration_sec"]
    beats_per_bar = grid["beats_per_bar"]
    if bar_sec is None or beats_per_bar is None or bar_sec <= 0:
        num_bars = 0
        beat_slots = 0
    else:
        num_bars = max(1, int(round(duration_sec / bar_sec)))
        beat_slots = max(1, int(round(float(beats_per_bar))))

    bars: List[Dict[str, Any]] = []
    for b in range(num_bars):
        start_s = b * bar_sec
        end_s = min(duration_sec, (b + 1) * bar_sec)
        i0 = int(round(start_s * sr))
        i1 = min(len(mono), int(round(end_s * sr)))
        seg = mono[i0:i1]
        if len(seg) < 512:
            break
        bar_chroma = _compute_chroma_vector(seg, sr)
        chord, chord_conf = _match_chord(bar_chroma)
        rms_db = round(20.0 * math.log10(float(np.sqrt(np.mean(seg ** 2) + 1e-15))), 2)

        # Per-beat bass contour inside this bar
        beat_len = max(1, len(seg) // beat_slots)
        bass_beats: List[Optional[str]] = []
        for k in range(beat_slots):
            b_seg = seg[k * beat_len:(k + 1) * beat_len]
            bass_beats.append(_estimate_bass_note(b_seg, sr))

        bars.append({
            "bar": b + 1,
            "start_s": round(start_s, 3),
            "end_s": round(end_s, 3),
            "chord": chord,
            "chord_confidence": chord_conf,
            "rms_dbfs": rms_db,
            "bass_contour": bass_beats,
        })

    dna = analyze_wav(Path(wav_path), cycle_sec=grid["bar_duration_sec"] or 1.5)
    amt = _try_basic_pitch_notes(wav_path) if run_basic_pitch else {
        "available": False,
        "note_count": 0,
        "notes_preview": [],
        "hint": "Pass run_basic_pitch=True on PC/Colab with basic-pitch installed for polyphonic note+pitch-bend extraction.",
    }

    return {
        "schema_version": "lyra_v7_musical_ir_1.0",
        "source_file": Path(wav_path).name,
        "sample_rate": sr,
        "duration_sec": duration_sec,
        "key_estimate": key_info,
        "grid": grid,
        "bar_map": bars,
        "chord_progression": [b["chord"] for b in bars],
        "production_dna": dna["production_dna"],
        "performance_profile": dna["performance_profile"],
        "basic_pitch_amt": amt,
        "recommended_ace_stack": {
            "lm_backbone": "acestep-5Hz-lm-4B",
            "scout_dit": "acestep-v15-xl-turbo",
            "cover_and_final_dit": "acestep-v15-xl-sft",
            "stem_lego_and_lora_dit": "acestep-v15-xl-base",
            "optional_vae": "scragvae",
            "colab_tier_default": "colab_l4 (24 GB, bf16, no offload)",
        },
    }


def build_astra_recomposition_packet(ir: Dict[str, Any], user_goal: str) -> Dict[str, Any]:
    """Build a compact JSON prompt packet so Astra transforms IR instead of writing raw slop."""
    return {
        "role": "symbolic_ir_arranger",
        "user_goal": user_goal,
        "strict_rules": [
            "Preserve active_meter and harmonic rhythm from the extracted IR unless explicitly asked to change meter.",
            "Do NOT clone the reference lead melody verbatim; write an original melody/counter-melody over transformed chords.",
            "Output structured bar-by-bar chord/bass/arrangement transforms only; delegate acoustic realism to ACE-Step 1.5 XL or Lyria 4.",
        ],
        "reference_ir_summary": {
            "source_file": ir["source_file"],
            "key": ir["key_estimate"]["key"],
            "bpm": ir["grid"]["active_bpm"],
            "meter": ir["grid"]["active_meter"],
            "chord_progression": ir["chord_progression"],
            "bass_contours": [b["bass_contour"] for b in ir["bar_map"]],
            "bar_rms_dbfs": [b["rms_dbfs"] for b in ir["bar_map"]],
            "bass_vs_pick_lag_ms": ir["performance_profile"].get("bass_vs_pick_lag_ms"),
            "crest_db": ir["production_dna"].get("crest_db"),
            "side_mid": ir["production_dna"].get("side_mid"),
        },
        "render_routing": ir["recommended_ace_stack"],
    }


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("Usage: python3 reference_deconstructor.py <wav_path> [bpm] [meter]")
        raise SystemExit(1)
    path = sys.argv[1]
    bpm_arg = float(sys.argv[2]) if len(sys.argv) > 2 else None
    meter_arg = sys.argv[3] if len(sys.argv) > 3 else None
    result = deconstruct_reference(path, hint_bpm=bpm_arg, hint_meter=meter_arg)
    print(json.dumps(result, indent=2))
