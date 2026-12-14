"""Music-Theory, Producer-Video & Real-Instrument Fusion Arranger for Lyra Hybrid AI DAW.

Unifies:
  - Krumhansl-Schmuckler 12-pitch-class chroma key & mode detection
  - Onset-envelope BPM verification & real structural energy-contour zoning
  - Key/BPM-locked ripped instrument compatibility checks (meta.json tuning/shift clamping)
  - Composer Brain contrapuntal `sfizz.vst3` Orchestra (`sfz_strings` + `sfz_brass`) obeying
    Shoji Meguro's 2nd-Cycle Rule, Fux contrary motion, Pythagoras wide low intervals, and
    Rachmaninoff's single *tochka* culmination
  - Producer Video automated mixing cues (Prince/Max Martin Radical Subtraction before drops,
    Meguro lowpass Verse reveal, Quincy Jones 4-to-8 bar progressive lift, swells/risers/impacts)
"""
from __future__ import annotations

import copy
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

SR = 44100
REAL_STUDIO_SFZ_PRESETS: frozenset[str] = frozenset(
    {
        "sfz_strings",
        "sfz_viola",
        "sfz_cello",
        "sfz_cello_spic",
        "sfz_violin_spic",
        "sfz_contrabass",
        "sfz_brass",
        "sfz_trombone",
        "sfz_trumpet",
        "sfz_timpani",
        "sfz_piano",
        "sfz_organ",
        "sfz_harp",
        "sfz_bass",
        "sfz_drums_full",
        "sfz_drums",
    }
)
PITCH_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
_ENHARMONIC = {
    "DB": 1,
    "EB": 3,
    "GB": 6,
    "AB": 8,
    "BB": 10,
}

# Krumhansl-Schmuckler tonal hierarchy weights (major / natural minor)
_MAJOR_PROFILE = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88], dtype=np.float64)
_MINOR_PROFILE = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17], dtype=np.float64)


def parse_key_root(key_str: str | None) -> tuple[int, str]:
    """Parse strings like 'D minor', 'C# major', 'Bb minor' into (root_pc 0..11, mode)."""
    if not key_str:
        return (2, "minor")
    cleaned = key_str.strip().upper()
    mode = "minor" if ("MIN" in cleaned or cleaned.endswith("M") and "MAJ" not in cleaned) else "major"
    tok = cleaned.split()[0]
    tok = tok.replace("MAJOR", "").replace("MINOR", "").replace("MAJ", "").replace("MIN", "")
    if tok in _ENHARMONIC:
        return (_ENHARMONIC[tok], mode)
    for idx, name in enumerate(PITCH_NAMES):
        if tok == name:
            return (idx, mode)
    return (2, mode)


def analyze_audio_theory(wav_path: Path, fallback_bpm: float = 136.0) -> dict[str, Any]:
    """Analyze stereo WAV for chroma key/mode, onset BPM pulse, and real energy sections."""
    data, sr = sf.read(str(wav_path), dtype="float32", always_2d=True)
    mono = 0.5 * (data[:, 0].astype(np.float64) + data[:, 1].astype(np.float64))
    dur_secs = len(mono) / float(max(1, sr))

    # 1. 12-bin chroma over 80..2400 Hz
    win = 8192
    hop = 4096
    hann = np.hanning(win)
    freqs = np.fft.rfftfreq(win, 1.0 / max(1, sr))
    band_mask = (freqs >= 80.0) & (freqs <= 2400.0)
    band_freqs = freqs[band_mask]
    midi_vals = 69.0 + 12.0 * np.log2(np.maximum(band_freqs, 1.0) / 440.0)
    pcs = np.mod(np.round(midi_vals).astype(int), 12)

    chroma = np.zeros(12, dtype=np.float64)
    n_frames = max(1, (len(mono) - win) // hop + 1)
    step = max(1, n_frames // 48)
    for i in range(0, max(1, len(mono) - win + 1), hop * step):
        seg = mono[i : i + win]
        if len(seg) < win:
            break
        mag = np.abs(np.fft.rfft(seg * hann))[band_mask]
        np.add.at(chroma, pcs, mag * mag)

    if np.sum(chroma) > 0:
        chroma_norm = (chroma - np.mean(chroma)) / (np.std(chroma) + 1e-9)
    else:
        chroma_norm = np.zeros(12, dtype=np.float64)

    best_corr = -999.0
    best_root = 2
    best_mode = "minor"
    for root in range(12):
        maj_rot = np.roll(_MAJOR_PROFILE, root)
        min_rot = np.roll(_MINOR_PROFILE, root)
        for mode_name, prof in (("major", maj_rot), ("minor", min_rot)):
            p_n = (prof - np.mean(prof)) / (np.std(prof) + 1e-9)
            corr = float(np.dot(chroma_norm, p_n) / 12.0)
            if corr > best_corr:
                best_corr = corr
                best_root = root
                best_mode = mode_name

    # 2. Onset-flux autocorrelation tempo estimate anchored cleanly near fallback_bpm
    hop_bpm = max(256, round(0.01 * sr))
    n_hops = max(8, len(mono) // hop_bpm)
    env = np.array(
        [math.sqrt(float(np.mean(mono[k * hop_bpm : (k + 1) * hop_bpm] ** 2)) + 1e-12) for k in range(n_hops)],
        dtype=np.float64,
    )
    onset = np.maximum(0.0, np.diff(env, prepend=env[0]))
    onset -= np.mean(onset)
    est_bpm = float(fallback_bpm)
    if np.std(onset) > 1e-8 and n_hops > 200:
        ac = np.correlate(onset, onset, mode="full")[n_hops - 1 :]
        min_lag = max(2, round((60.0 / (fallback_bpm * 1.25)) / (hop_bpm / float(sr))))
        max_lag = min(len(ac) - 1, round((60.0 / (fallback_bpm * 0.75)) / (hop_bpm / float(sr))))
        if max_lag > min_lag:
            lag = min_lag + int(np.argmax(ac[min_lag : max_lag + 1]))
            cand_bpm = 60.0 / (lag * (hop_bpm / float(sr)))
            if 60.0 <= cand_bpm <= 200.0:
                est_bpm = round(cand_bpm, 2)

    # 3. Structural energy zones (beats & bars from fallback/detected BPM)
    bar_secs = 240.0 / max(40.0, fallback_bpm)
    bars = max(8, int(round(dur_secs / bar_secs)))
    bar_rms = []
    for b in range(bars):
        s0 = round(b * bar_secs * sr)
        s1 = min(len(mono), round((b + 1) * bar_secs * sr))
        if s1 > s0:
            bar_rms.append(20.0 * math.log10(float(np.sqrt(np.mean(mono[s0:s1] ** 2) + 1e-12))))
        else:
            bar_rms.append(-60.0)

    intro_end_bar = max(2, min(bars // 3, round(bars * 0.16)))
    chorus_bar = max(intro_end_bar + 2, min(bars - 4, round(bars * 0.42)))
    if len(bar_rms) >= 8:
        # Look for peak rise window in middle half of song for authentic Chorus drop
        lo_b = max(2, round(bars * 0.25))
        hi_b = max(lo_b + 1, round(bars * 0.62))
        diffs = [bar_rms[b] - bar_rms[b - 1] for b in range(lo_b, hi_b)]
        if diffs:
            chorus_bar = lo_b + int(np.argmax(diffs))
    pre_drop_bar = max(1.0, float(chorus_bar) - 0.5)
    climax_bar = max(chorus_bar + 2, min(bars - 2, round(bars * 0.68)))

    return {
        "root_pc": best_root,
        "mode": best_mode,
        "key": f"{PITCH_NAMES[best_root]} {best_mode}",
        "key_confidence": round(max(0.0, best_corr), 3),
        "chroma": [round(float(x), 3) for x in (chroma / max(float(np.max(chroma)), 1e-9))],
        "detected_bpm": est_bpm,
        "bars": bars,
        "duration_secs": round(dur_secs, 2),
        "intro_end_bar": int(intro_end_bar),
        "pre_drop_bar": round(pre_drop_bar, 2),
        "chorus_bar": int(chorus_bar),
        "climax_bar": int(climax_bar),
    }


def compute_harmonic_shift(
    source_meta_path: Path, target_root_pc: int, max_shift_st: float = 2.0
) -> tuple[float, float, bool]:
    """Compute minimal pitch shift (semitones) & time factor to lock a ripped pack in key."""
    if not source_meta_path.is_file():
        return (0.0, 1.0, False)
    meta = json.loads(source_meta_path.read_text(encoding="utf-8"))
    src_root, _ = parse_key_root(meta.get("estimated_key"))
    tuning_cents = float(meta.get("tuning_cents", 0.0) or 0.0)
    raw_diff = (target_root_pc - src_root) % 12
    if raw_diff > 6:
        raw_diff -= 12
    shift_st = round(float(raw_diff) - (tuning_cents / 100.0), 3)
    compatible = abs(shift_st) <= max_shift_st
    clamped = float(np.clip(shift_st, -max_shift_st, max_shift_st))
    return (clamped, float(meta.get("estimated_bpm", 140.0) or 140.0), compatible)


def filter_real_studio_midi_tracks(midi_tracks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Enforce Real Acoustic Studio Instruments Only (sfizz.vst3); strip synths & empty tracks."""
    clean: list[dict[str, Any]] = []
    for idx, trk in enumerate(midi_tracks):
        if not isinstance(trk, dict):
            continue
        preset = str(trk.get("preset", "")).strip()
        notes = trk.get("notes") or []
        if preset not in REAL_STUDIO_SFZ_PRESETS or not notes:
            continue
        item = copy.deepcopy(trk)
        item.setdefault("name", f"Studio_{idx + 1}")
        item.setdefault("bus", item["name"])
        clean.append(item)
    return clean


def build_composer_brain_counterline(
    root_pc: int,
    mode: str,
    bpm: float,
    bars: int,
    chorus_bar: int,
    climax_bar: int,
) -> list[dict[str, Any]]:
    """Compose 3 independent Mozart/Rachmaninoff/Meguro acoustic `sfizz.vst3` voices."""
    # Natural minor: 0, 2, 3, 5, 7, 8, 10; Major: 0, 2, 4, 5, 7, 9, 11
    intervals = (0, 2, 3, 5, 7, 8, 10) if mode == "minor" else (0, 2, 4, 5, 7, 9, 11)

    def _scale_pitch(octave_base: int, degree: int) -> int:
        oct_off = degree // 7
        deg = degree % 7
        return octave_base + root_pc + intervals[deg] + 12 * oct_off

    string_notes: list[dict[str, Any]] = []
    cello_notes: list[dict[str, Any]] = []
    brass_notes: list[dict[str, Any]] = []
    # Shoji Meguro 2nd-Cycle progression motif (degrees): i -> VI -> III -> VII (bVI / bIII / bVII cadence)
    prog_roots = (0, 5, 2, 6)
    lead_degrees = (4, 3, 2, 4, 7, 6, 5, 4)

    for b in range(chorus_bar, bars):
        bar_step = float(b * 16)
        in_climax = b >= climax_bar
        vel_base = 88 if in_climax else 72
        deg_idx = (b - chorus_bar) % len(prog_roots)
        chord_deg = prog_roots[deg_idx]

        # 1. Mozart Violin Period + Fux contrary motion (soaring octave counterline in Climax)
        low_voice = _scale_pitch(60, chord_deg)
        mel_deg = lead_degrees[(b - chorus_bar) % len(lead_degrees)]
        hi_voice = _scale_pitch(72, mel_deg)
        string_notes.append(
            {
                "step": bar_step,
                "duration_steps": 14.5,
                "pitch": low_voice,
                "velocity": vel_base,
            }
        )
        if in_climax:
            string_notes.append(
                {
                    "step": bar_step + 4.0,
                    "duration_steps": 10.5,
                    "pitch": hi_voice,
                    "velocity": min(106, vel_base + 14),
                }
            )

        # 2. Mozart Dies Irae / Meguro driving 8th-note Spiccato Cello ostinato (humanized accents)
        ost_degs = (chord_deg, chord_deg + 4, chord_deg + 2, chord_deg + 4)
        for sub_i in range(8):
            o_deg = ost_degs[sub_i % len(ost_degs)]
            vel_ost = (98 if in_climax else 84) if (sub_i % 4 == 0) else (74 if sub_i % 2 == 0 else 68)
            cello_notes.append(
                {
                    "step": bar_step + sub_i * 2.0,
                    "duration_steps": 1.65,
                    "pitch": _scale_pitch(48, o_deg),
                    "velocity": vel_ost,
                }
            )

        # 3. Rachmaninoff/Mozart French Horn pedal swells at 2-bar climax boundaries
        if (b - chorus_bar) % 2 == 0 and b >= (climax_bar if bars - climax_bar >= 4 else chorus_bar):
            horn_p = _scale_pitch(48, chord_deg)
            brass_notes.append(
                {
                    "step": bar_step,
                    "duration_steps": 12.0,
                    "pitch": horn_p,
                    "velocity": 94 if in_climax else 78,
                }
            )

    tracks: list[dict[str, Any]] = []
    if string_notes:
        tracks.append(
            {
                "name": "Strings",
                "bus": "Strings",
                "preset": "sfz_strings",
                "gain_db": -3.5,
                "pan": -0.22,
                "notes": string_notes,
                "fx": {
                    "highpass_hz": 220.0,
                    "eq_mid_hz": 1800.0,
                    "eq_mid_db": -1.5,
                    "eq_high_db": 1.2,
                    "width": 1.28,
                    "reverb_mix": 0.20,
                },
            }
        )
    if cello_notes:
        tracks.append(
            {
                "name": "Cello_Spic",
                "bus": "Cello_Spic",
                "preset": "sfz_cello_spic",
                "gain_db": -3.2,
                "pan": 0.14,
                "notes": cello_notes,
                "fx": {
                    "highpass_hz": 130.0,
                    "eq_mid_hz": 1600.0,
                    "eq_mid_db": -1.2,
                    "drive": 0.12,
                    "width": 1.08,
                    "reverb_mix": 0.12,
                },
            }
        )
    if brass_notes:
        tracks.append(
            {
                "name": "Brass",
                "bus": "Brass",
                "preset": "sfz_brass",
                "gain_db": -4.5,
                "pan": 0.20,
                "notes": brass_notes,
                "fx": {
                    "highpass_hz": 160.0,
                    "eq_mid_hz": 1900.0,
                    "eq_mid_db": -1.8,
                    "width": 1.15,
                    "reverb_mix": 0.16,
                },
            }
        )
    return filter_real_studio_midi_tracks(tracks)


def apply_producer_video_arrangement(mix_plan: dict[str, Any], theory: dict[str, Any]) -> dict[str, Any]:
    """Apply Radical Subtraction, Meguro intro sweep, & synced swells/risers/impacts to mix_plan."""
    out = copy.deepcopy(mix_plan)
    tracks = out.setdefault("tracks", {})
    bars = int(theory.get("bars", out.get("bars", 20)))
    out["bars"] = bars
    intro_end = float(theory.get("intro_end_bar", max(2, round(bars * 0.16))))
    pre_drop = float(theory.get("pre_drop_bar", max(2.0, round(bars * 0.40))))
    chorus_bar = float(theory.get("chorus_bar", max(3.0, pre_drop + 0.5)))
    climax_bar = float(theory.get("climax_bar", max(chorus_bar + 2.0, round(bars * 0.68))))

    # Prince / Max Martin / Billie Eilish 'Guess' Radical Subtraction right before Chorus drop + clean Intro swell
    for inst in ("Bass", "Guitar", "Other", "Drums", "Vocals"):
        t = tracks.setdefault(inst, {"gain_db": 0.0, "pan": 0.0, "fx": {}, "automation": []})
        if inst in ("Drums", "Vocals"):
            autos = [
                {"param": "gain_db", "from_bar": 0.0, "to_bar": intro_end, "from_val": -3.8, "to_val": 0.0},
                {"param": "gain_db", "from_bar": chorus_bar, "to_bar": climax_bar, "from_val": 0.4, "to_val": 1.2},
                {"param": "gain_db", "from_bar": climax_bar, "to_bar": float(bars), "from_val": 1.2, "to_val": 1.8},
            ]
        else:
            autos = [
                {"param": "gain_db", "from_bar": 0.0, "to_bar": intro_end, "from_val": -4.2, "to_val": 0.0},
                {"param": "gain_db", "from_bar": pre_drop, "to_bar": chorus_bar, "from_val": -0.2, "to_val": -4.6},
                {"param": "gain_db", "from_bar": chorus_bar, "to_bar": climax_bar, "from_val": 0.8, "to_val": 1.5},
                {"param": "gain_db", "from_bar": climax_bar, "to_bar": float(bars), "from_val": 1.5, "to_val": 2.2},
            ]
        if inst == "Guitar":
            autos.insert(
                0,
                {"param": "lowpass_hz", "from_bar": 0.0, "to_bar": intro_end, "from_val": 1400.0, "to_val": 16500.0},
            )
        t["automation"] = autos

    out["transitions"] = [
        {"kind": "reverse_swell", "at_bar": chorus_bar, "bars_len": 1.0, "gain_db": -2.4},
        {"kind": "riser", "at_bar": chorus_bar, "bars_len": 2.0, "gain_db": -5.5},
        {"kind": "impact", "at_bar": chorus_bar, "gain_db": -2.2},
        {"kind": "reverse_swell", "at_bar": climax_bar, "bars_len": 1.0, "gain_db": -2.8},
        {"kind": "impact", "at_bar": climax_bar, "gain_db": -2.6},
    ]
    return out
