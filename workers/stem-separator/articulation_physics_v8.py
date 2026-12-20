"""Lyra V8 — Acoustic Articulation & Physical Performance Engine (0 CU).

Eliminates robotic MIDI quantization and uncorrelated white-noise jitter by
modeling real ensemble & instrument physics BEFORE synthesis:
  1. Correlated Ensemble Pulse Curve (shared smooth phrase rubato + role pocket offset)
  2. Guitar Strum-Spread & Pick-Direction Physics (6/12-string stagger, choked rasgueo gates)
  3. Bass Slap/Pluck & Approach-Note Physics (pre-beat grace notes, pocket release damping)
  4. Brass/Choir Breath-Phrasing Physics (CC11 expression arcs & inhale gaps)
  5. Audio-Level Acoustic Glue & Transient Sculptor (HPSS attack shaping + <140 Hz mono lock)
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
from scipy import signal

import stem_compiler as sc


# Canonical role pocket offsets (ms relative to shared ensemble pulse)
ROLE_POCKET_MS: dict[str, float] = {
    "bass": -8.0,            # Tololoche / bass slightly ahead of strums for forward bounce
    "drums": 0.0,            # Pocket anchor
    "rhythm_guitar": 5.0,    # Armonia sits slightly laid-back against bass
    "lead_acoustic": 2.0,    # Requinto / solo phrasing breathes slightly behind anchor
    "brass_ensemble": 6.0,   # Brass swells peak slightly after percussive attack
    "vocal_lead": 4.0,       # Vocal phrasing breathes over rhythm bed
    "choir": 10.0,           # Cathedral/operatic choir bloom
}


@dataclass(frozen=True)
class ArticulatedNote:
    pitch: int
    start_sec: float
    duration_sec: float
    velocity: int
    string_idx: int = 0
    articulation: str = "normal"


def generate_ensemble_pulse_curve(
    num_beats: int,
    bpm: float,
    *,
    rubato_ms: float = 6.0,
    drift_ms: float = 4.0,
    seed: int = 42,
) -> np.ndarray:
    """Generate a smooth, correlated ensemble beat-time curve (seconds).

    Real musicians do NOT jitter independently with white noise; they share a
    smooth phrase-level rubato wave + low-pass correlated drift.
    """
    if num_beats <= 0 or not math.isfinite(bpm) or bpm <= 0:
        raise ValueError("num_beats and bpm must be positive finite values")
    rng = np.random.default_rng(seed)
    beat_sec = 60.0 / float(bpm)
    nominal = np.arange(num_beats, dtype=np.float64) * beat_sec
    if num_beats < 4:
        return nominal

    # Smooth 4-bar / 8-bar phrase rubato (sinusoidal breathing)
    phase = np.linspace(0.0, 2.0 * math.pi * max(1.0, num_beats / 12.0), num_beats)
    rubato = (rubato_ms / 1000.0) * np.sin(phase)

    # Correlated 1/f-like drift via 2nd-order low-pass filtered noise (padlen=9 -> require >=12)
    white = rng.standard_normal(num_beats)
    if num_beats >= 12:
        b, a = signal.butter(2, 0.18, btype="lowpass")
        smooth = signal.filtfilt(b, a, white)
    else:
        smooth = np.convolve(white, np.array([0.25, 0.5, 0.25]), mode="same")
    std_s = float(np.std(smooth))
    if std_s > 1e-12:
        smooth = smooth / std_s * (drift_ms / 1000.0)

    offsets = rubato + smooth
    offsets -= offsets[0]  # anchor beat 0 at exact 0.0 s
    curve = nominal + offsets
    # Enforce strict monotonicity (minimum 40% beat spacing)
    for i in range(1, len(curve)):
        if curve[i] <= curve[i - 1] + 0.4 * beat_sec:
            curve[i] = curve[i - 1] + 0.4 * beat_sec
    return curve


def apply_role_pocket_timing(
    event_beats: np.ndarray,
    ensemble_curve_sec: np.ndarray,
    role: str,
    *,
    micro_jitter_ms: float = 1.5,
    seed: int = 7,
) -> np.ndarray:
    """Map beat positions onto the shared ensemble curve + role pocket offset + tiny human micro-variance."""
    if len(event_beats) == 0:
        return np.zeros(0, dtype=np.float64)
    idx_grid = np.arange(len(ensemble_curve_sec), dtype=np.float64)
    base_sec = np.interp(event_beats, idx_grid, ensemble_curve_sec)
    pocket_sec = ROLE_POCKET_MS.get(role, 0.0) / 1000.0
    rng = np.random.default_rng(seed)
    jitter = np.clip(rng.normal(0.0, micro_jitter_ms / 1000.0, size=len(event_beats)), -0.004, 0.004)
    return np.maximum(0.0, base_sec + pocket_sec + jitter)


def articulate_guitar_strum(
    chord_pitches: list[int],
    onset_sec: float,
    beat_sec: float,
    *,
    direction: str = "down",
    choked: bool = False,
    base_velocity: int = 92,
    spread_ms: float = 11.0,
) -> list[ArticulatedNote]:
    """Model physical 6/12-string guitar strum stagger, pick direction, and choked rasgueo gate."""
    if not chord_pitches:
        return []
    ordered = sorted(chord_pitches) if direction == "down" else sorted(chord_pitches, reverse=True)
    n_str = len(ordered)
    step_sec = (spread_ms / 1000.0) / max(1, n_str - 1) if n_str > 1 else 0.0
    # Upstrokes are slightly faster and brighter/lighter than downstrokes
    if direction == "up":
        step_sec *= 0.72
        base_velocity = max(40, int(round(base_velocity * 0.88)))

    # Choked rasgueo / palm-mute gate vs open ring
    dur = min(0.060, 0.14 * beat_sec) if choked else max(0.18, 0.82 * beat_sec)
    art_tag = "choked_rasgueo" if choked else f"open_{direction}stroke"

    out: list[ArticulatedNote] = []
    for i, pitch in enumerate(ordered):
        # Slight velocity taper across the strum sweep
        vel_taper = int(round(base_velocity * (1.0 - 0.04 * i)))
        vel = max(25, min(127, vel_taper))
        out.append(
            ArticulatedNote(
                pitch=int(pitch),
                start_sec=round(onset_sec + i * step_sec, 5),
                duration_sec=round(dur, 5),
                velocity=vel,
                string_idx=i,
                articulation=art_tag,
            )
        )
    return out


def articulate_bass_line(
    root_pitches: list[int],
    onset_secs: list[float],
    beat_sec: float,
    *,
    style: str = "tololoche_slap",
    add_approach_notes: bool = True,
) -> list[ArticulatedNote]:
    """Model realistic plucked/slapped acoustic bass note lengths and pre-beat approach grace notes."""
    if len(root_pitches) != len(onset_secs):
        raise ValueError("root_pitches and onset_secs must have equal length")
    gate = 0.48 if style == "tololoche_slap" else 0.86
    out: list[ArticulatedNote] = []

    for i, (pitch, t0) in enumerate(zip(root_pitches, onset_secs)):
        # Add short chromatic approach note before harmonic root changes
        if add_approach_notes and i > 0 and pitch != root_pitches[i - 1] and t0 > 0.08:
            approach_pitch = pitch - 1 if pitch > root_pitches[i - 1] else pitch + 1
            out.append(
                ArticulatedNote(
                    pitch=int(approach_pitch),
                    start_sec=round(max(0.0, t0 - 0.055), 5),
                    duration_sec=0.048,
                    velocity=74,
                    articulation="approach_grace",
                )
            )
        next_gap = (onset_secs[i + 1] - t0) if i + 1 < len(onset_secs) else beat_sec
        dur = max(0.06, min(beat_sec * gate, next_gap * 0.92))
        vel = 104 if (i % 3 == 0) else 88
        out.append(
            ArticulatedNote(
                pitch=int(pitch),
                start_sec=round(t0, 5),
                duration_sec=round(dur, 5),
                velocity=vel,
                articulation=style,
            )
        )
    out.sort(key=lambda n: n.start_sec)
    return out


def articulate_breath_phrase(
    notes: list[dict[str, Any]],
    *,
    breath_gap_sec: float = 0.065,
) -> tuple[list[dict[str, Any]], list[tuple[float, int]]]:
    """Add human breath gaps and CC11 expression swells to brass/choir/vocal MIDI phrases."""
    if not notes:
        return [], []
    out_notes: list[dict[str, Any]] = []
    cc11: list[tuple[float, int]] = []
    ordered = sorted(notes, key=lambda n: float(n["start_sec"]))

    for i, n in enumerate(ordered):
        s = float(n["start_sec"])
        d = float(n["duration_sec"])
        # Leave natural inhale space before next phrase if notes abut tightly
        if i + 1 < len(ordered):
            nxt = float(ordered[i + 1]["start_sec"])
            if s + d > nxt - breath_gap_sec and d > breath_gap_sec * 2.0:
                d = max(0.08, nxt - s - breath_gap_sec)
        new_n = dict(n, duration_sec=round(d, 5))
        out_notes.append(new_n)
        # 4-point breath expression arc (CC11)
        for frac, val in ((0.0, 74), (0.35, 108), (0.72, 118), (0.95, 84)):
            cc11.append((round(s + d * frac, 5), val))
    return out_notes, cc11


def sculpt_acoustic_glue(
    audio: np.ndarray,
    sr: int,
    *,
    pick_transient_boost_db: float = 2.0,
    sub_mono_hz: float = 140.0,
    room_mix: float = 0.06,
) -> np.ndarray:
    """Zero-phase acoustic glue: HPSS transient polish + <140 Hz mono phase lock + early wooden room."""
    x = np.asarray(audio, dtype=np.float64)
    if x.ndim == 1:
        x = np.column_stack([x, x])
    if len(x) < 128 or not np.all(np.isfinite(x)):
        raise ValueError("Expected finite stereo audio (>= 128 samples)")

    nyq = 0.5 * sr
    # 1. Sub-bass mono lock (<140 Hz)
    sos_sub = signal.butter(4, min(sub_mono_hz / nyq, 0.45), btype="lowpass", output="sos")
    sub = signal.sosfiltfilt(sos_sub, x, axis=0)
    upper = x - sub
    sub_mono = sub.mean(axis=1, keepdims=True)
    sub_locked = np.hstack([sub_mono, sub_mono])

    # 2. Gentle HPSS percussive transient polish above 1.8 kHz
    sos_hi = signal.butter(4, min(1800.0 / nyq, 0.85), btype="highpass", output="sos")
    hi = signal.sosfiltfilt(sos_hi, upper, axis=0)
    _, p_hi = sc.hpss_split(hi, sr)
    upper_polished = upper + p_hi * (10.0 ** (pick_transient_boost_db / 20.0) - 1.0)

    out = sub_locked + upper_polished

    # 3. Short wooden studio early-reflection glue (18 ms + 31 ms taps, high-passed > 250 Hz)
    if room_mix > 0.0:
        d1 = int(round(0.018 * sr))
        d2 = int(round(0.031 * sr))
        wet = np.zeros_like(upper_polished)
        if d1 < len(wet):
            wet[d1:, 0] += upper_polished[:-d1, 1] * 0.55
            wet[d1:, 1] += upper_polished[:-d1, 0] * 0.55
        if d2 < len(wet):
            wet[d2:, 0] += upper_polished[:-d2, 0] * 0.35
            wet[d2:, 1] += upper_polished[:-d2, 1] * 0.35
        out = out + wet * float(np.clip(room_mix, 0.0, 0.25))
    return out


def apply_groove_transfer_and_rattle(notes, *, micro_groove_ms=None, rattle_amount=0.15):
    """Copy note dicts, replacing previous offsets using bar slots or a repeating ms list."""
    from session_graph import VALID_TIMING_OWNERS
    notes = [dict(n) for n in notes]
    owners = {n["timing_owner"] for n in notes if "timing_owner" in n}
    owner = next(iter(owners), "performance_transfer")
    if len(owners) > 1 or owner not in VALID_TIMING_OWNERS:
        raise ValueError("Invalid or conflicting timing_owner")
    slots = micro_groove_ms if micro_groove_ms is not None else []
    if isinstance(slots, dict):
        slots = [s["timing_residual_ms"] for s in slots["slots"]]
    if not 0 <= rattle_amount <= 1 or not all(math.isfinite(v) for v in slots):
        raise ValueError("Invalid groove or rattle amount")
    for i, n in enumerate(notes):
        n["timing_owner"] = owner
        phase = n.get("phase_in_bar")
        slot = n.get("subdivision", round(phase * len(slots)) if phase is not None else i)
        down = n.get("is_downbeat", n.get("downbeat", phase == 0 or n.get("subdivision") == 0
                                         or n.get("beat_in_bar") == 0 or n.get("start_sec") == 0))
        if len(slots) and owner == "performance_transfer":
            base = n["start_sec"] - n.get("timing_offset_ms", 0.) / 1000
            start = max(0., base + slots[slot % len(slots)] / 1000)
            if "end_sec" in n:
                n["end_sec"] += start - n["start_sec"]
            n["start_sec"] = start
            n["timing_offset_ms"] = round((start - base) * 1000, 6)
        role = n.get("role", n.get("instrument", "")).lower()
        if down and n["velocity"] >= 105 and role in ("bass", "guitar", "rhythm_guitar", "lead_acoustic"):
            n["slap_rattle"] = rattle_amount
    return notes


def transfer_decoded_groove(recomp, template):
    """Use measured bar phases to share one residual across coincident instruments."""
    graph = recomp["session_graph"]
    anchors = np.asarray(graph["bar_anchors_sec"])
    if graph["timing_owner"] != "performance_transfer" or len(anchors) < 2:
        return
    count = len(template["slots"])
    if not count:
        return
    indices = np.arange(len(anchors))
    for role, track in recomp["tracks"].items():
        for note in track["notes"]:
            start = note["start_sec"] - note.get("timing_offset_ms", 0.) / 1000
            phase = np.interp(start, anchors, indices) % 1
            note.update(role=role, subdivision=round(phase * count) % count,
                        timing_owner=graph["timing_owner"])
        track["notes"] = apply_groove_transfer_and_rattle(track["notes"], micro_groove_ms=template)
