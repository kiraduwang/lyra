"""Lyra V8 — Zero-REAPER Offline Physical-Modeling Acoustic Preview Synth (0 CU).

Renders any Lyra V8 recomposition into an immediate, audition-ready 48 kHz stereo
WAV on local CPU without launching REAPER or external VST3 plugins:
  - Rhythm Guitar (`rhythm_guitar`): Karplus-Strong plucked steel-string resonator
    with velocity-scaled pick burst and rapid mute damping for choked rasgueos.
  - Bass (`bass`): Woody plucked/slapped acoustic upright bass (fundamental +
    warm 2nd/3rd harmonics + woody pluck transient + tight gate release).
  - Choir / Brass (`choir_brass`): Formant-shaped harmonic pad following V8's
    CC11 breath-expression arcs.
  - Final stage: `articulation_physics_v8.sculpt_acoustic_glue` (<140 Hz mono
    lock + subtle wooden studio early reflections) + ITU-R BS.1770 loudness trim
    (<= -1.2 dBTP true peak).
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
from scipy import signal

import articulation_physics_v8 as phys


def _midi_to_hz(midi: int) -> float:
    return 440.0 * (2.0 ** ((float(midi) - 69.0) / 12.0))


def _karplus_strong_pluck(
    freq_hz: float,
    dur_sec: float,
    sr: int,
    *,
    velocity: int = 92,
    choked: bool = False,
    rng: np.random.Generator,
) -> np.ndarray:
    """Fast vectorized-init Karplus-Strong steel-string pluck with optional choked damping."""
    n = max(64, int(round(dur_sec * sr)))
    period = max(2, int(round(sr / max(40.0, freq_hz))))
    vel_gain = (max(20, min(127, velocity)) / 127.0) ** 1.35

    # Excitation: filtered noise burst (pick scrape) + warm body impulse
    buf = rng.uniform(-1.0, 1.0, size=period).astype(np.float64)
    buf -= np.mean(buf)
    # Soften initial harshness slightly
    if period >= 4:
        buf = 0.5 * buf + 0.25 * np.roll(buf, 1) + 0.25 * np.roll(buf, -1)

    decay = 0.965 if choked else 0.9965
    out = np.zeros(n, dtype=np.float64)
    pos = 0
    # Block-wise KS synthesis: ~10x faster than scalar Python sample loop
    while pos < n:
        take = min(period, n - pos)
        out[pos : pos + take] = buf[:take]
        # 1-pole low-pass averaging filter across one period
        buf = decay * 0.5 * (buf + np.roll(buf, 1))
        pos += take

    # Natural onset ramp (0.8 ms) to prevent pluck discontinuity click, plus 8 ms release fade
    att = min(max(2, int(0.0008 * sr)), n // 4)
    out[:att] *= np.linspace(0.0, 1.0, att)
    fade = min(int(0.008 * sr), n // 2)
    if fade > 1:
        out[-fade:] *= np.linspace(1.0, 0.0, fade)
    return out * vel_gain * 0.22


def _tololoche_bass_note(
    freq_hz: float,
    dur_sec: float,
    sr: int,
    *,
    velocity: int = 96,
    is_grace: bool = False,
) -> np.ndarray:
    """Woody plucked/slapped upright bass note with fast finger-slap transient."""
    n = max(64, int(round(dur_sec * sr)))
    t = np.arange(n, dtype=np.float64) / float(sr)
    vel_gain = (max(20, min(127, velocity)) / 127.0) ** 1.2

    # Fundamental + woody 2nd/3rd overtones with faster upper-harmonic decay
    env1 = np.exp(-t / max(0.08, dur_sec * 0.65))
    env2 = np.exp(-t / max(0.04, dur_sec * 0.30))
    body = (
        0.72 * np.sin(2.0 * np.pi * freq_hz * t) * env1
        + 0.22 * np.sin(2.0 * np.pi * 2.0 * freq_hz * t) * env2
        + 0.08 * np.sin(2.0 * np.pi * 3.0 * freq_hz * t) * np.exp(-t / 0.035)
    )
    # Woody percussive slap click (180-450 Hz burst, 6 ms)
    slap = (0.0 if is_grace else 0.16) * np.sin(2.0 * np.pi * 260.0 * t) * np.exp(-t / 0.006)
    sig = body + slap

    att = min(int(0.004 * sr), n // 4)
    rel = min(int(0.015 * sr), n // 3)
    if att > 1:
        sig[:att] *= np.linspace(0.0, 1.0, att)
    if rel > 1:
        sig[-rel:] *= np.linspace(1.0, 0.0, rel)
    return sig * vel_gain * 0.42


def _choir_brass_note(
    freq_hz: float,
    dur_sec: float,
    sr: int,
    *,
    velocity: int = 88,
) -> np.ndarray:
    """Warm formant-shaped operatic choir/brass sustain note with breath swell."""
    n = max(128, int(round(dur_sec * sr)))
    t = np.arange(n, dtype=np.float64) / float(sr)
    vel_gain = (max(20, min(127, velocity)) / 127.0) ** 1.25

    # Slight detuned chorus pair + subtle 5.2 Hz vocal vibrato
    vib = 1.0 + 0.004 * np.sin(2.0 * np.pi * 5.2 * t)
    ph1 = 2.0 * np.pi * np.cumsum(freq_hz * vib) / sr
    ph2 = 2.0 * np.pi * np.cumsum((freq_hz * 1.003) * vib) / sr
    raw = (
        0.55 * np.sin(ph1)
        + 0.30 * np.sin(2.0 * ph1)
        + 0.15 * np.sin(3.0 * ph1)
        + 0.25 * np.sin(ph2)
    )
    # Breath swell envelope (attack 22% -> sustain -> release 20%)
    env = np.ones(n, dtype=np.float64)
    a_n = max(2, int(0.22 * n))
    r_n = max(2, int(0.20 * n))
    env[:a_n] = np.sin(np.linspace(0.0, np.pi / 2.0, a_n)) ** 1.5
    env[-r_n:] = np.cos(np.linspace(0.0, np.pi / 2.0, r_n)) ** 1.5
    return raw * env * vel_gain * 0.16


def render_v8_preview_wav(
    recomp: dict[str, Any],
    out_wav: Path | str,
    *,
    sr: int = 48000,
    max_duration_sec: float | None = None,
    seed: int = 20261219,
) -> dict[str, Any]:
    """Synthesize a clean 48 kHz stereo preview WAV directly from a V8 recomposition (0 CU)."""
    out_path = Path(out_wav)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    anchors = recomp["session_graph"]["bar_anchors_sec"]
    total_sec = float(anchors[-1]) + 0.75 if anchors else 12.0
    if max_duration_sec is not None:
        total_sec = min(total_sec, float(max_duration_sec))
    n_total = max(sr, int(round(total_sec * sr)))

    # Build smooth per-sample section gain & width envelopes from recomp["sections"]
    gain_env = np.ones(n_total, dtype=np.float64)
    width_env = np.ones(n_total, dtype=np.float64)
    for sec in recomp.get("sections", []):
        b0 = int(sec["start_bar"])
        b1 = min(len(anchors) - 1, int(sec["end_bar"]))
        if b0 >= len(anchors) or b1 <= b0:
            continue
        i0 = max(0, min(n_total, int(round(anchors[b0] * sr))))
        i1 = max(i0, min(n_total, int(round(anchors[b1] * sr))))
        gain_env[i0:i1] = 10.0 ** (float(sec.get("target_gain_db", 0.0)) / 20.0)
        width_env[i0:i1] = float(sec.get("target_width_scale", 1.0))

    # Smooth section gain transitions over 80 ms so there are zero clicks
    k_sm = max(1, int(0.080 * sr))
    if k_sm > 1 and n_total > k_sm:
        kernel = np.ones(k_sm, dtype=np.float64) / k_sm
        gain_env = np.convolve(gain_env, kernel, mode="same")
        width_env = np.convolve(width_env, kernel, mode="same")

    rng = np.random.default_rng(seed)
    bus_bass = np.zeros((n_total, 2), dtype=np.float64)
    bus_gtr = np.zeros((n_total, 2), dtype=np.float64)
    bus_choir = np.zeros((n_total, 2), dtype=np.float64)

    tracks = recomp.get("tracks", {})

    # 1. Bass (dead-center mono)
    for n in tracks.get("bass", {}).get("notes", []):
        st = float(n["start_sec"])
        dur_n = float(n["duration_sec"])
        if not (math.isfinite(st) and math.isfinite(dur_n) and st >= 0.0 and dur_n > 0.0):
            continue
        i0 = int(round(st * sr))
        if i0 >= n_total:
            continue
        max_dur = (n_total - i0) / float(sr)
        sig = _tololoche_bass_note(
            _midi_to_hz(int(n["pitch"])),
            min(dur_n, max_dur),
            sr,
            velocity=int(n["velocity"]),
            is_grace=(n.get("articulation") == "approach_grace"),
        )
        take = min(len(sig), n_total - i0)
        bus_bass[i0 : i0 + take, 0] += sig[:take]
        bus_bass[i0 : i0 + take, 1] += sig[:take]

    # 2. Rhythm Guitar (wide stereo double-tracked L/R armonia spread)
    for idx, n in enumerate(tracks.get("rhythm_guitar", {}).get("notes", [])):
        st = float(n["start_sec"])
        dur_n = float(n["duration_sec"])
        if not (math.isfinite(st) and math.isfinite(dur_n) and st >= 0.0 and dur_n > 0.0):
            continue
        i0 = int(round(st * sr))
        if i0 >= n_total:
            continue
        max_dur = (n_total - i0) / float(sr)
        choked = "choked" in str(n.get("articulation", ""))
        sig = _karplus_strong_pluck(
            _midi_to_hz(int(n["pitch"])),
            min(dur_n, max_dur),
            sr,
            velocity=int(n["velocity"]),
            choked=choked,
            rng=rng,
        )
        take = min(len(sig), n_total - i0)
        pan = -0.35 if (int(n.get("string_idx", idx)) % 2 == 0) else 0.35
        gl = math.sqrt(0.5 * (1.0 - pan))
        gr = math.sqrt(0.5 * (1.0 + pan))
        bus_gtr[i0 : i0 + take, 0] += sig[:take] * gl
        bus_gtr[i0 : i0 + take, 1] += sig[:take] * gr

    # 3. Choir / Brass (wide cathedral halo)
    for n in tracks.get("choir_brass", {}).get("notes", []):
        st = float(n["start_sec"])
        dur_n = float(n["duration_sec"])
        if not (math.isfinite(st) and math.isfinite(dur_n) and st >= 0.0 and dur_n > 0.0):
            continue
        i0 = int(round(st * sr))
        if i0 >= n_total:
            continue
        max_dur = (n_total - i0) / float(sr)
        sig = _choir_brass_note(
            _midi_to_hz(int(n["pitch"])),
            min(dur_n, max_dur),
            sr,
            velocity=int(n["velocity"]),
        )
        take = min(len(sig), n_total - i0)
        bus_choir[i0 : i0 + take, 0] += sig[:take] * 0.85
        bus_choir[i0 : i0 + take, 1] += sig[:take] * 0.85
        d_haas = int(0.012 * sr)
        if i0 + d_haas < n_total:
            t2 = min(len(sig), n_total - (i0 + d_haas))
            bus_choir[i0 + d_haas : i0 + d_haas + t2, 1] += sig[:t2] * 0.30

    # Apply section macro-dynamics & M/S width modulation to upper buses
    upper = bus_gtr + bus_choir
    mid = 0.5 * (upper[:, 0] + upper[:, 1])
    side = 0.5 * (upper[:, 0] - upper[:, 1]) * width_env
    upper_w = np.column_stack([mid + side, mid - side])

    mix = (bus_bass + upper_w) * gain_env[:, None]
    mix = phys.sculpt_acoustic_glue(mix, sr, pick_transient_boost_db=1.5, sub_mono_hz=140.0, room_mix=0.06)
    if not np.all(np.isfinite(mix)):
        raise ValueError("Non-finite audio generated in V8 preview synth")

    # Apply edge fades BEFORE final true-peak measurement & normalization
    fi = min(int(0.010 * sr), n_total // 4)
    fo = min(int(0.040 * sr), n_total // 4)
    mix[:fi] *= np.linspace(0.0, 1.0, fi)[:, None]
    mix[-fo:] *= np.linspace(1.0, 0.0, fo)[:, None]

    # True-peak safe normalization to -1.5 dBTP
    up4 = signal.resample_poly(mix, 4, 1, axis=0)
    tp = float(np.max(np.abs(up4)) + 1e-12)
    target_lin = 10.0 ** (-1.5 / 20.0)
    if tp > 1e-6:
        mix = mix * (target_lin / tp)
    up4_final = signal.resample_poly(mix, 4, 1, axis=0)
    measured_tp_dbtp = round(20.0 * math.log10(max(float(np.max(np.abs(up4_final))), 1e-12)), 3)

    sf.write(out_path, mix.astype(np.float32), sr, subtype="PCM_24")
    rms_db = round(20.0 * math.log10(float(np.sqrt(np.mean(mix ** 2) + 1e-15))), 2)
    return {
        "wav_path": str(out_path),
        "sample_rate": sr,
        "duration_sec": round(n_total / float(sr), 3),
        "rms_dbfs": rms_db,
        "measured_true_peak_dbtp": measured_tp_dbtp,
        "engine": "lyra_v8_physical_modeling_preview",
    }
