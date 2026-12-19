"""Permanent Lyra Score-First -> Real REAPER VST3 + Natural Intact Stem Phrases Engine.

Stage 1: Read a structured musical score (`score.json`: motif, chords, voicings, bass,
         groove transitions, sections).
Stage 2: Perform every composed MIDI track strictly through real installed REAPER VST3
         instruments (`Vital.vst3` with custom studio presets) + layer intact natural
         isolated stem phrases (>= 0.5s, <= +/- 2 semitones; zero grain-resampling slop).
Stage 3: Master cleanly via EBU R128 (-14 LUFS, <= -1 dBTP) and emit a native Lyra
         multi-stem session + editable `Lyra.rpp` project.
"""
from __future__ import annotations

import base64
import copy
import json
import math
import os
import shutil
import struct
import subprocess as sp
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
from scipy import signal

SR = 44100
VITAL_VST3_LINE = (
    '<VST "VST3i: Vital (Vital Audio)" Vital.vst3 0 "" '
    '1854596000{56535456697461766974616C00000000} ""'
)
SFIZZ_VST3_LINE = (
    '<VST "VST3i: sfizz (SFZTools)" sfizz.vst3 0 "" '
    '1110523426{E8FAB71815ED46E38B5983101E12993F} ""'
)
SFZ_PRESETS = {
    "sfz_piano": "SalamanderGrandPiano/Salamander Grand Piano V3.sfz",
    "sfz_strings": "VSCO-2-CE/ViolinEnsSusVib.sfz",
    "sfz_viola": "VSCO-2-CE/ViolaEnsSusVib.sfz",
    "sfz_cello": "VSCO-2-CE/CelloEnsSusVib.sfz",
    "sfz_cello_spic": "VSCO-2-CE/CelloEnsSpic.sfz",
    "sfz_violin_spic": "VSCO-2-CE/ViolinEnsSpic.sfz",
    "sfz_contrabass": "VSCO-2-CE/ContrabassSusVB.sfz",
    "sfz_brass": "VSCO-2-CE/FHornSus.sfz",
    "sfz_trombone": "VSCO-2-CE/TromboneSus.sfz",
    "sfz_trumpet": "VSCO-2-CE/TrumpetSusVib.sfz",
    "sfz_tuba": "VSCO-2-CE/TubaSus.sfz",
    "sfz_timpani": "VSCO-2-CE/Timpani.sfz",
    "sfz_harp": "VSCO-2-CE/Harp.sfz",
    "sfz_organ": "VSCO-2-CE/OrganLoud.sfz",
    "sfz_bass": "big-little-bass/Programs/01-big_little_pluck.sfz",
    "sfz_drums": "virtuosity_drums/Programs/01-basic-kit.sfz",
    "sfz_drums_full": "virtuosity_drums/Programs/02-full-kit.sfz",
}
INSTRUMENT_RANGES: dict[str, tuple[int, int]] = {
    "sfz_piano": (21, 108),
    "sfz_strings": (55, 96),
    "sfz_violin_spic": (55, 96),
    "sfz_viola": (48, 84),
    "sfz_cello": (36, 76),
    "sfz_cello_spic": (36, 76),
    "sfz_contrabass": (28, 60),
    "sfz_brass": (41, 77),
    "sfz_trombone": (40, 72),
    "sfz_trumpet": (52, 84),
    "sfz_tuba": (28, 58),
    "sfz_timpani": (36, 55),
    "sfz_harp": (24, 103),
    "sfz_organ": (36, 96),
    "sfz_bass": (28, 62),
}
_SWELL_PRESETS = {
    "sfz_strings",
    "sfz_viola",
    "sfz_cello",
    "sfz_brass",
    "sfz_trombone",
    "sfz_trumpet",
}
_DRUM_PRESETS = {"sfz_drums", "sfz_drums_full"}
_SFIZZ_STATE_SUFFIX = bytes.fromhex(
    "0000000040000000000000000020000001000000003c0000000000dc4300000000"
    "02000000010000000a000000030000000000ffffffff0300000007002693493f"
    "0a000000003f0b000000803f"
)
MIN_STEM_PHRASE_SECS = 0.5
MAX_STEM_PITCH_SHIFT_SEMITONES = 2.0


def find_reaper_exe() -> Path:
    env_path = os.environ.get("LYRA_REAPER_EXE")
    candidates = [
        Path(env_path) if env_path else None,
        Path(r"C:\Program Files\REAPER (x64)\reaper.exe"),
        Path(r"C:\Program Files\REAPER\reaper.exe"),
    ]
    for c in candidates:
        if c and c.is_file():
            return c
    which = shutil.which("reaper")
    if which:
        return Path(which)
    raise FileNotFoundError("REAPER executable not found; set LYRA_REAPER_EXE or install REAPER.")


def _wave_frame_b64(samples: np.ndarray) -> str:
    """Encode a 2048-sample float32 single-cycle waveform for Vital's Wave Source."""
    arr = np.asarray(samples, dtype="<f4")
    assert arr.shape == (2048,)
    peak = float(np.max(np.abs(arr)))
    if peak > 1e-9:
        arr = arr / peak
    return base64.b64encode(arr.tobytes()).decode("ascii")


def _make_wavetable(name: str, wave: np.ndarray) -> dict:
    return {
        "author": "Lyra Studio",
        "full_normalize": True,
        "groups": [
            {
                "components": [
                    {
                        "interpolation": 1,
                        "interpolation_style": 1,
                        "keyframes": [
                            {"position": 0, "wave_data": _wave_frame_b64(wave)}
                        ],
                        "type": "Wave Source",
                    }
                ]
            }
        ],
        "name": name,
        "remove_all_dc": True,
        "version": "1.6.4",
    }


def _waves() -> dict[str, np.ndarray]:
    t = np.linspace(0.0, 2.0 * np.pi, 2048, endpoint=False)
    sine = np.sin(t)
    # Warm Rhodes/EP: strong fundamental + gentle 2nd/3rd/4th bell tine harmonics
    rhodes = (
        1.00 * np.sin(t)
        + 0.28 * np.sin(2.0 * t + 0.15)
        + 0.14 * np.sin(3.0 * t)
        + 0.06 * np.sin(4.0 * t)
        + 0.03 * np.sin(6.0 * t)
    )
    # Warm nylon/bell pluck
    pluck = (
        1.00 * np.sin(t)
        + 0.52 * np.sin(2.0 * t)
        + 0.30 * np.sin(3.0 * t)
        + 0.18 * np.sin(4.0 * t)
        + 0.10 * np.sin(5.0 * t)
        + 0.05 * np.sin(7.0 * t)
    )
    # Warm analog triangle-saw hybrid for pads and bass overtones
    tri_saw = sum(
        ((-1.0) ** (k - 1)) * (1.0 / (k ** 1.35)) * np.sin(k * t) for k in range(1, 14)
    )
    return {
        "sine": sine,
        "rhodes": rhodes,
        "pluck": pluck,
        "tri_saw": tri_saw,
    }


def _load_vital_base() -> dict:
    base_path = Path(__file__).parent / "presets" / "vital_base.json"
    return json.loads(base_path.read_text(encoding="utf-8"))


def build_vital_preset(kind: str, overrides: dict | None = None) -> bytes:
    """Create a warm, studio-crafted `.vital` preset JSON payload."""
    data = copy.deepcopy(_load_vital_base())
    s = data["settings"]
    w = _waves()
    mods = s["modulations"]

    # Clean studio baseline (never harsh init sawtooth!)
    s["volume"] = 5200.0
    s["polyphony"] = 12.0
    s["osc_1_on"] = 1.0
    s["osc_1_level"] = 0.72
    s["osc_1_unison_voices"] = 1.0
    s["osc_1_unison_detune"] = 0.0
    s["osc_1_destination"] = 0.0  # -> Filter 1
    s["osc_2_on"] = 0.0
    s["osc_2_destination"] = 0.0
    s["osc_3_on"] = 0.0
    s["sample_on"] = 0.0
    s["filter_1_on"] = 1.0
    s["filter_1_model"] = 0.0  # Analog
    s["filter_1_style"] = 1.0  # 24dB LP
    s["filter_1_blend"] = 0.0  # Lowpass
    s["filter_1_resonance"] = 0.12
    s["filter_1_keytrack"] = 0.35
    s["reverb_on"] = 0.0
    s["chorus_on"] = 0.0
    s["delay_on"] = 0.0
    s["distortion_on"] = 0.0
    s["compressor_on"] = 0.0

    if kind == "keys_rhodes":
        data["preset_name"] = "Lyra Dark Rhodes"
        s["wavetables"][0] = _make_wavetable("Warm Rhodes", w["rhodes"])
        s["wavetables"][1] = _make_wavetable("Pure Sine", w["sine"])
        s["osc_1_level"] = 0.70
        s["osc_1_unison_voices"] = 2.0
        s["osc_1_unison_detune"] = 0.35
        s["osc_1_stereo_spread"] = 0.35
        s["osc_2_on"] = 1.0
        s["osc_2_transpose"] = 12.0
        s["osc_2_level"] = 0.16
        s["env_1_attack"] = 0.008
        s["env_1_decay"] = 1.65
        s["env_1_sustain"] = 0.28
        s["env_1_release"] = 0.55
        s["env_2_attack"] = 0.004
        s["env_2_decay"] = 0.42
        s["env_2_sustain"] = 0.12
        s["env_2_release"] = 0.35
        s["filter_1_cutoff"] = 58.0
        s["filter_1_resonance"] = 0.10
        mods[0] = {"source": "env_2", "destination": "filter_1_cutoff"}
        s["modulation_1_amount"] = 0.34
        mods[1] = {"source": "velocity", "destination": "filter_1_cutoff"}
        s["modulation_2_amount"] = 0.28
        s["chorus_on"] = 1.0
        s["chorus_dry_wet"] = 0.22
        s["chorus_voices"] = 4.0
        s["reverb_on"] = 1.0
        s["reverb_dry_wet"] = 0.22
        s["reverb_decay_time"] = 1.8
        s["reverb_size"] = 0.55
        s["reverb_pre_low_cutoff"] = 48.0
        s["reverb_high_shelf_cutoff"] = 84.0
        s["reverb_high_shelf_gain"] = -4.0

    elif kind == "lead_pluck":
        data["preset_name"] = "Lyra Nylon Bell Pluck"
        s["wavetables"][0] = _make_wavetable("Warm Pluck", w["pluck"])
        s["wavetables"][1] = _make_wavetable("Rhodes Tine", w["rhodes"])
        s["osc_1_level"] = 0.74
        s["osc_1_unison_voices"] = 3.0
        s["osc_1_unison_detune"] = 0.45
        s["osc_1_stereo_spread"] = 0.40
        s["osc_2_on"] = 1.0
        s["osc_2_transpose"] = 12.0
        s["osc_2_level"] = 0.22
        s["env_1_attack"] = 0.004
        s["env_1_decay"] = 0.62
        s["env_1_sustain"] = 0.10
        s["env_1_release"] = 0.42
        s["env_2_attack"] = 0.002
        s["env_2_decay"] = 0.22
        s["env_2_sustain"] = 0.0
        s["env_2_release"] = 0.20
        s["filter_1_cutoff"] = 60.0
        s["filter_1_resonance"] = 0.16
        mods[0] = {"source": "env_2", "destination": "filter_1_cutoff"}
        s["modulation_1_amount"] = 0.46
        mods[1] = {"source": "velocity", "destination": "filter_1_cutoff"}
        s["modulation_2_amount"] = 0.24
        s["delay_on"] = 1.0
        s["delay_dry_wet"] = 0.18
        s["delay_feedback"] = 0.34
        s["delay_style"] = 2.0  # Ping-pong
        s["delay_filter_cutoff"] = 72.0
        s["reverb_on"] = 1.0
        s["reverb_dry_wet"] = 0.26
        s["reverb_decay_time"] = 2.0

    elif kind == "sub_bass":
        data["preset_name"] = "Lyra Warm Sub Bass"
        s["polyphony"] = 1.0
        s["wavetables"][0] = _make_wavetable("Pure Sub Sine", w["sine"])
        s["wavetables"][1] = _make_wavetable("Warm TriSaw", w["tri_saw"])
        s["osc_1_level"] = 0.85
        s["osc_1_random_phase"] = 0.0
        s["osc_2_on"] = 1.0
        s["osc_2_level"] = 0.38
        s["osc_2_random_phase"] = 0.0
        s["env_1_attack"] = 0.006
        s["env_1_decay"] = 0.45
        s["env_1_sustain"] = 0.72
        s["env_1_release"] = 0.12
        s["env_2_attack"] = 0.004
        s["env_2_decay"] = 0.18
        s["env_2_sustain"] = 0.15
        s["env_2_release"] = 0.10
        s["filter_1_cutoff"] = 44.0
        s["filter_1_resonance"] = 0.08
        s["filter_1_drive"] = 2.5
        s["filter_1_keytrack"] = 0.5
        mods[0] = {"source": "env_2", "destination": "filter_1_cutoff"}
        s["modulation_1_amount"] = 0.25
        s["distortion_on"] = 1.0
        s["distortion_type"] = 0.0  # Soft clip
        s["distortion_drive"] = 4.5
        s["distortion_mix"] = 0.32

    elif kind == "cathedral_pad":
        data["preset_name"] = "Lyra Cathedral Strings Pad"
        s["wavetables"][0] = _make_wavetable("Warm TriSaw", w["tri_saw"])
        s["wavetables"][1] = _make_wavetable("Pure Sine", w["sine"])
        s["osc_1_level"] = 0.55
        s["osc_1_unison_voices"] = 5.0
        s["osc_1_unison_detune"] = 1.15
        s["osc_1_stereo_spread"] = 0.75
        s["osc_2_on"] = 1.0
        s["osc_2_transpose"] = -12.0
        s["osc_2_level"] = 0.32
        s["env_1_attack"] = 0.42
        s["env_1_decay"] = 1.2
        s["env_1_sustain"] = 0.80
        s["env_1_release"] = 1.1
        s["filter_1_cutoff"] = 54.0
        s["filter_1_resonance"] = 0.08
        s["chorus_on"] = 1.0
        s["chorus_dry_wet"] = 0.32
        s["reverb_on"] = 1.0
        s["reverb_dry_wet"] = 0.38
        s["reverb_decay_time"] = 3.2
        s["reverb_size"] = 0.75

    elif kind == "drum_kick":
        data["preset_name"] = "Lyra Punch 808 Kick"
        s["volume"] = 8200.0
        s["polyphony"] = 1.0
        s["wavetables"][0] = _make_wavetable("Pure Kick Sine", w["sine"])
        s["osc_1_level"] = 1.0
        s["osc_1_random_phase"] = 0.0
        s["osc_1_phase"] = 0.0
        s["env_1_attack"] = 0.001
        s["env_1_decay"] = 0.36
        s["env_1_decay_power"] = -1.5
        s["env_1_sustain"] = 0.0
        s["env_1_release"] = 0.08
        s["env_2_attack"] = 0.0005
        s["env_2_decay"] = 0.055
        s["env_2_decay_power"] = -4.5
        s["env_2_sustain"] = 0.0
        s["env_2_release"] = 0.03
        s["filter_1_cutoff"] = 82.0
        s["filter_1_resonance"] = 0.06
        mods[0] = {"source": "env_2", "destination": "osc_1_transpose"}
        s["modulation_1_amount"] = 0.65
        s["distortion_on"] = 1.0
        s["distortion_type"] = 0.0
        s["distortion_drive"] = 7.5
        s["distortion_mix"] = 0.45

    elif kind == "drum_snare":
        data["preset_name"] = "Lyra Studio Snare"
        s["volume"] = 8200.0
        s["polyphony"] = 4.0
        s["wavetables"][0] = _make_wavetable("Snare Body Sine", w["sine"])
        s["osc_1_level"] = 0.72
        s["osc_1_random_phase"] = 0.0
        s["sample_on"] = 1.0
        s["sample_level"] = 1.0
        s["sample_destination"] = 0.0  # -> Filter 1
        s["env_1_attack"] = 0.001
        s["env_1_decay"] = 0.22
        s["env_1_decay_power"] = -2.2
        s["env_1_sustain"] = 0.0
        s["env_1_release"] = 0.08
        s["env_2_attack"] = 0.001
        s["env_2_decay"] = 0.045
        s["env_2_sustain"] = 0.0
        s["filter_1_cutoff"] = 118.0
        s["filter_1_resonance"] = 0.08
        mods[0] = {"source": "env_2", "destination": "osc_1_transpose"}
        s["modulation_1_amount"] = 0.30
        s["reverb_on"] = 1.0
        s["reverb_dry_wet"] = 0.18
        s["reverb_decay_time"] = 0.95
        s["reverb_pre_low_cutoff"] = 56.0

    elif kind == "drum_hat":
        data["preset_name"] = "Lyra Crisp Hat"
        s["volume"] = 7600.0
        s["polyphony"] = 4.0
        s["osc_1_on"] = 0.0
        s["sample_on"] = 1.0
        s["sample_level"] = 1.0
        s["sample_destination"] = 0.0
        s["env_1_attack"] = 0.001
        s["env_1_decay"] = 0.085
        s["env_1_decay_power"] = -2.5
        s["env_1_sustain"] = 0.0
        s["env_1_release"] = 0.03
        s["filter_1_style"] = 0.0  # 12dB
        s["filter_1_blend"] = 2.0  # Highpass
        s["filter_1_cutoff"] = 104.0
        s["filter_1_resonance"] = 0.10

    else:
        raise ValueError(f"Unsupported Vital preset kind: {kind}")

    if overrides:
        for k, v in overrides.items():
            s[k] = v

    return json.dumps(data, separators=(",", ":")).encode("utf-8")


def encode_vital_vst3_block(vital_json: bytes) -> str:
    """Exact REAPER 7.86 + JUCE VST3 Vital binary chunk framing."""
    payload_len = len(vital_json) + 32
    ccnk_size = 152 + payload_len
    component_len = 16 + 8 + ccnk_size
    blob_len = 4 + 4 + component_len + 8

    h0 = (
        bytes(
            [
                0xA0, 0xE3, 0x8A, 0x6E, 0xEE, 0x5E, 0xED, 0xFE,
                0x00, 0x00, 0x00, 0x00, 0x02, 0x00, 0x00, 0x00,
                0x01, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
                0x02, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
            ]
        )
        + struct.pack("<I", blob_len)
        + bytes([0x01, 0x00, 0x00, 0x00, 0xFF, 0xFF, 0x00, 0x00])
    )

    blob = (
        struct.pack("<II", component_len, 1)
        + b"VstW"
        + bytes([0, 0, 0, 8, 0, 0, 0, 1, 0, 0, 0, 0])
        + b"CcnK"
        + struct.pack(">I", ccnk_size)
        + b"FBCh"
        + struct.pack(">I", 2)
        + b"Vita"
        + bytes([0x00, 0x01, 0x06, 0x04])
        + bytes(132)
        + struct.pack(">I", payload_len)
        + vital_json
        + bytes(17)
        + b"JUCEPrivateData"
        + bytes(8)
    )
    assert len(blob) == blob_len

    b64_h0 = base64.b64encode(h0).decode("ascii")
    b64_blob = base64.b64encode(blob).decode("ascii")
    wrapped = "\n".join(
        "        " + b64_blob[i : i + 256] for i in range(0, len(b64_blob), 256)
    )
    return (
        f"      {VITAL_VST3_LINE}\n"
        f"        {b64_h0}\n"
        f"{wrapped}\n"
        f"        AAAAAAAA\n"
        f"      >"
    )


def validate_and_clamp_midi_tracks(midi_tracks: list[dict]) -> list[dict]:
    """Validate MIDI tracks have notes and clamp acoustic sfizz pitches by octave into playable ranges."""
    validated = copy.deepcopy(midi_tracks)
    for trk in validated:
        notes = trk.get("notes") or []
        if not notes:
            raise ValueError(f"MIDI track '{trk.get('name', '?')}' has zero valid notes")
        preset = trk.get("preset")
        bounds = INSTRUMENT_RANGES.get(preset)
        if bounds is None:
            continue
        lo, hi = bounds
        for n in notes:
            pitch = int(n["pitch"])
            while pitch < lo:
                pitch += 12
            while pitch > hi:
                pitch -= 12
            n["pitch"] = max(lo, min(hi, pitch))
    return validated


def _micro_ticks(idx: int, pitch: int, max_ms: float, ticks_per_ms: float) -> int:
    """Deterministic subtle micro-timing offset within [-max_ms, +max_ms]."""
    h = ((idx + 1) * 2654435761 ^ (pitch + 17) * 2246822519) & 0xFFFFFFFF
    signed = (h / 0xFFFFFFFF) * 2.0 - 1.0
    return round(signed * max_ms * ticks_per_ms)


def _midi_item_rpp(
    notes: list[dict],
    bars: int,
    total_secs: float,
    preset: str | None = None,
    bpm: float = 120.0,
    timing_owner: str = "midi_humanize",
    beats_per_bar: float = 4.0,
) -> str:
    ticks_per_ms = (960.0 * max(40.0, float(bpm))) / 60000.0
    events: list[tuple[int, int, int, int]] = []
    piano_onsets: list[int] = []
    max_end_tick = 0
    cc11_ticks: dict[int, int] = {}

    for idx, n in enumerate(notes):
        step = float(n["step"])
        dur_steps = float(n["duration_steps"])
        pitch = int(n["pitch"])
        vel = max(1, min(127, int(n["velocity"])))
        base_start = max(0, round(step * 240.0))
        jitter = 0
        if timing_owner != "midi_humanize":
            pass
        elif preset == "sfz_piano":
            if (step % 4.0) > 0.01:
                jitter = _micro_ticks(idx, pitch, 6.0, ticks_per_ms)
        elif preset in _DRUM_PRESETS:
            is_anchor_hit = pitch in (35, 36, 38, 40) and (step % 4.0) < 0.01
            if not is_anchor_hit and (pitch >= 42 or vel < 85):
                jitter = _micro_ticks(idx, pitch, 5.0, ticks_per_ms)
        elif preset in SFZ_PRESETS:
            # Subtle orchestral bow/breath micro-timing humanization (stronger on off-beats)
            max_ms = 3.5 if (step % 4.0) < 0.01 else 7.5
            jitter = _micro_ticks(idx, pitch, max_ms, ticks_per_ms)

        start_tick = max(0, base_start + jitter)
        dur_ticks = max(20, round(dur_steps * 240.0))
        end_tick = max(start_tick + 20, start_tick + dur_ticks)
        max_end_tick = max(max_end_tick, end_tick)

        events.append((start_tick, 0x90, pitch, vel))
        events.append((end_tick, 0x80, pitch, 0))

        if preset == "sfz_piano":
            piano_onsets.append(start_tick)
        elif preset in _SWELL_PRESETS and dur_steps >= 4.0:
            span = end_tick - start_tick
            for frac, val in ((0.0, 78), (0.45, 108), (0.72, 118), (0.92, 92)):
                t_cc = start_tick + round(span * frac)
                prev_v = cc11_ticks.get(t_cc, 0)
                if val > prev_v:
                    cc11_ticks[t_cc] = val

    bar_ticks = max(960, round(float(beats_per_bar) * 960))
    if preset == "sfz_piano" and piano_onsets:
        groups: dict[tuple[int, int], int] = {}
        for t in piano_onsets:
            # Group by bar and quarter/half chord boundary (960 ticks)
            bucket = (t // bar_ticks, (t % bar_ticks) // 960)
            if bucket not in groups or t < groups[bucket]:
                groups[bucket] = t
        pedal_ticks = sorted(set(groups.values()))
        prev_press: int | None = None
        for pt in pedal_ticks:
            if prev_press is not None and pt - prev_press > 48:
                lift = max(prev_press + 1, pt - 24)
                events.append((lift, 0xB0, 0x40, 0x00))
            events.append((pt, 0xB0, 0x40, 0x7F))
            prev_press = pt
        if max_end_tick > 0:
            events.append((max_end_tick, 0xB0, 0x40, 0x00))

    for t_cc, val in cc11_ticks.items():
        events.append((t_cc, 0xB0, 0x0B, val))

    # Order Note-Off (0), Control Change (1), Note-On (2); pedal-up (0) before pedal-down (127)
    prio = {0x80: 0, 0xB0: 1, 0x90: 2}
    events.sort(key=lambda e: (e[0], prio.get(e[1], 3), e[2], e[3]))

    lines = [
        "    <ITEM",
        "      POSITION 0",
        f"      LENGTH {total_secs:.4f}",
        "      <SOURCE MIDI",
        "        HASDATA 1 960 QN",
    ]
    prev = 0
    for tick, status, d1, d2 in events:
        delta = max(0, tick - prev)
        prev = tick
        lines.append(f"        E {delta} {status:02x} {d1:02x} {d2:02x}")
    tail = max(0, bars * bar_ticks - prev)
    lines.append(f"        E {tail} b0 7b 00")
    lines.append("      >")
    lines.append("    >")
    return "\n".join(lines)


def resolve_sfz_path(preset: str, custom_sfz_path: str | None = None) -> Path:
    sfz_root = (Path(__file__).resolve().parents[2] / "samples" / "sfz").resolve(strict=True)
    rel = custom_sfz_path if custom_sfz_path else SFZ_PRESETS[preset]
    candidate = (sfz_root / rel).resolve(strict=True)
    if not candidate.is_relative_to(sfz_root) or candidate.suffix.lower() != ".sfz":
        raise ValueError(f"Invalid SFZ path outside samples/sfz: {rel}")
    return candidate


def encode_sfizz_vst3_block(sfz_path: Path) -> str:
    """Exact REAPER 7.86 + sfizz VST3 (SfizzVstState v5) binary chunk framing."""
    path_bytes = sfz_path.as_posix().encode("utf-8") + b"\x00"
    state = (
        struct.pack("<Q", 5)
        + struct.pack("<I", len(path_bytes))
        + path_bytes
        + _SFIZZ_STATE_SUFFIX
    )
    blob = struct.pack("<II", len(state), 1) + state + bytes(8)
    h0 = (
        bytes.fromhex(
            "223e3142ee5eedfe000000000200000001000000000000000200000000000000"
        )
        + struct.pack("<I", len(blob))
        + bytes.fromhex("01000000ffff0000")
    )
    b64_h0 = base64.b64encode(h0).decode("ascii")
    b64_blob = base64.b64encode(blob).decode("ascii")
    wrapped = "\n".join(
        "        " + b64_blob[i : i + 256] for i in range(0, len(b64_blob), 256)
    )
    return (
        f"      {SFIZZ_VST3_LINE}\n"
        f"        {b64_h0}\n"
        f"{wrapped}\n"
        f"        AAAAAAAA\n"
        f"      >"
    )


def _track_rpp_fx(
    trk: dict,
    bars: int,
    total_secs: float,
    selected: bool = False,
    bpm: float = 120.0,
    timing_owner: str = "midi_humanize",
    beats_per_bar: float = 4.0,
) -> str:
    preset = trk["preset"]
    if preset in SFZ_PRESETS or trk.get("sfz_path"):
        sfz_file = resolve_sfz_path(preset, trk.get("sfz_path"))
        vst_block = encode_sfizz_vst3_block(sfz_file)
    else:
        vital_json = build_vital_preset(preset, trk.get("preset_overrides"))
        vst_block = encode_vital_vst3_block(vital_json)
    gain_lin = 10.0 ** (float(trk.get("gain_db", 0.0)) / 20.0)
    pan = float(trk.get("pan", 0.0))
    name = "".join(c if c.isalnum() or c in " _-." else "_" for c in trk["name"])[:60]
    sel_line = "    SEL 1\n" if selected else ""
    return (
        "  <TRACK\n"
        f'    NAME "{name}"\n'
        f"{sel_line}"
        f"    VOLPAN {gain_lin:.5f} {pan:.4f} -1 -1 1\n"
        "    <FXCHAIN\n"
        "      SHOW 0\n"
        "      LASTSEL 0\n"
        "      DOCKED 0\n"
        "      BYPASS 0 0 0\n"
        f"{vst_block}\n"
        "    >\n"
        f"{_midi_item_rpp(trk['notes'], bars, total_secs, preset=preset, bpm=bpm, timing_owner=timing_owner, beats_per_bar=beats_per_bar)}\n"
        "  >"
    )


def _render_reaper_stems(
    midi_tracks: list[dict],
    bpm: float,
    bars: int,
    workdir: Path,
    *,
    timesignature: str = "4/4",
    timing_owner: str = "midi_humanize",
) -> list[tuple[str, Path]]:
    """Render composed sfizz.vst3 / Vital.vst3 MIDI tracks into crisp individual stereo stems via REAPER."""
    if not midi_tracks:
        return []
    import session_graph as sg

    midi_tracks = validate_and_clamp_midi_tracks(midi_tracks)
    reaper = find_reaper_exe()
    ts_num, ts_den = sg.parse_timesignature(timesignature)
    bpb = ts_num * (4.0 / ts_den)
    bar_secs = sg.bar_duration_sec(bpm, timesignature)
    total_secs = bars * bar_secs + 1.5
    stems_dir = workdir / "vst3_stems"
    stems_dir.mkdir(parents=True, exist_ok=True)

    # Group tracks that share an explicit `bus` label (e.g. Kick/Snare/Hats -> "Drums")
    groups: list[tuple[str, list[dict]]] = []
    by_bus: dict[str, list[dict]] = {}
    for trk in midi_tracks:
        bus_name = trk.get("bus") or trk["name"]
        if bus_name not in by_bus:
            by_bus[bus_name] = []
            groups.append((bus_name, by_bus[bus_name]))
        by_bus[bus_name].append(trk)

    out: list[tuple[str, Path]] = []
    for bus_name, grp in groups:
        clean = "".join(c if c.isalnum() or c in " _-." else "_" for c in bus_name)[:60]
        wav = stems_dir / f"{clean}.wav"
        rpp_lines = [
            '<REAPER_PROJECT 0.1 "7.86/win64" 0',
            f"  TEMPO {bpm:.4f} {ts_num} {ts_den}",
            f"  SAMPLERATE {SR} 1 0",
            f'  RENDER_FILE "{wav}"',
            '  RENDER_PATTERN ""',
            f"  RENDER_FMT 0 2 {SR}",
            f"  RENDER_RANGE 0 0 {total_secs:.4f} 18 1000",
            "  <RENDER_CFG",
            "    ZXZhdxgAAA==",
            "  >",
        ]
        for trk in grp:
            rpp_lines.append(_track_rpp_fx(trk, bars, total_secs, selected=False, bpm=bpm, timing_owner=timing_owner, beats_per_bar=bpb))
        rpp_lines.append(">\n")

        rpp_path = stems_dir / f"{clean}.rpp"
        rpp_path.write_text("\n".join(rpp_lines), encoding="utf-8")
        res = sp.run(
            [str(reaper), "-nosplash", "-renderproject", str(rpp_path)],
            check=False,
            timeout=120,
        )
        if not wav.is_file():
            raise RuntimeError(
                f"REAPER did not render expected VST3 stem '{bus_name}' (exit={res.returncode}): {wav}"
            )
        audio, sr = sf.read(wav, dtype="float32", always_2d=True)
        min_frames = round(total_secs * SR * 0.95)
        if sr != SR or audio.shape[1] != 2 or not np.isfinite(audio).all() or len(audio) < min_frames:
            raise RuntimeError(
                f"REAPER stem '{bus_name}' incomplete/corrupt (exit={res.returncode}, frames={len(audio)}/{min_frames}, sr={sr})"
            )
        peak = float(np.max(np.abs(audio)))
        if peak < 1e-4:
            raise RuntimeError(
                f"REAPER VST3 stem '{bus_name}' rendered silent (exit={res.returncode}, peak={peak})"
            )
        out.append((bus_name, wav))
    return out


def _butter(x: np.ndarray, cutoff: float, kind: str) -> np.ndarray:
    sos = signal.butter(2, cutoff, btype=kind, fs=SR, output="sos")
    return signal.sosfilt(sos, x, axis=0).astype("float32")


def _stretch_rubberband(x: np.ndarray, target_secs: float, shift_semitones: float) -> np.ndarray:
    """Clean formant-preserving pitch/time adjustment strictly within natural bounds."""
    if abs(shift_semitones) > MAX_STEM_PITCH_SHIFT_SEMITONES:
        raise ValueError(f"Stem pitch shift {shift_semitones}st exceeds natural limit +/-{MAX_STEM_PITCH_SHIFT_SEMITONES}st")
    cur_secs = len(x) / SR
    tempo = cur_secs / max(target_secs, 0.1)
    if abs(tempo - 1.0) < 0.003 and abs(shift_semitones) < 0.01:
        return x.copy()
    pitch = 2.0 ** (shift_semitones / 12.0)
    chain = (
        f"rubberband=tempo={tempo:.6f}:pitch={pitch:.6f}:"
        "channels=together:transients=mixed:window=standard:formant=preserved"
    )
    p = sp.run(
        [
            "ffmpeg", "-v", "error", "-f", "f32le", "-ar", str(SR), "-ac", "2",
            "-i", "pipe:0", "-af", chain, "-f", "f32le", "pipe:1",
        ],
        input=x.astype("<f4").tobytes(),
        capture_output=True,
        check=True,
        timeout=90,
        creationflags=0x08000000,
    )
    return np.frombuffer(p.stdout, dtype="<f4").reshape(-1, 2).copy()


def _render_natural_stem_tracks(
    stem_tracks: list[dict], bpm: float, bars: int, workdir: Path, *, timesignature: str = "4/4"
) -> tuple[list[tuple[str, Path]], list[dict]]:
    """Place intact natural isolated stem phrases (>= 0.5s, <= +/- 2st) with smooth fades."""
    import session_graph as sg

    bar_secs = sg.bar_duration_sec(bpm, timesignature)
    total_frames = round((bars * bar_secs + 1.5) * SR)
    out: list[tuple[str, Path]] = []
    cuts: list[dict] = []

    repo_root = Path(__file__).resolve().parents[2]
    for idx, trk in enumerate(stem_tracks):
        raw_src = Path(trk["source_wav"])
        if not raw_src.is_absolute():
            raw_src = repo_root / raw_src
        src_path = raw_src.resolve(strict=True)
        use_clean = bool(trk.get("clean_stem", True))
        cleaned_candidate = src_path.parent / "cleaned" / src_path.name
        read_path = cleaned_candidate if (use_clean and cleaned_candidate.is_file()) else src_path
        src_audio, sr = sf.read(read_path, dtype="float32", always_2d=True)
        assert sr == SR and src_audio.shape[1] == 2
        if use_clean and read_path == src_path:
            import sys
            worker_dir = str(Path(__file__).resolve().parent)
            if worker_dir not in sys.path:
                sys.path.insert(0, worker_dir)
            from stem_cleaner import clean_stem_audio, infer_stem_role

            src_audio = clean_stem_audio(src_audio, sr=SR, role=infer_stem_role(src_path.name))
        bus = np.zeros((total_frames, 2), dtype=np.float64)
        track_gain = 10.0 ** (float(trk.get("gain_db", 0.0)) / 20.0)
        pan = float(trk.get("pan", 0.0))
        pan_vec = np.sqrt([1.0 - pan, 1.0 + pan])

        for p in trk["placements"]:
            dur = float(p["duration_secs"])
            if dur < MIN_STEM_PHRASE_SECS:
                raise ValueError(
                    f"Stem phrase too short ({dur:.3f}s < {MIN_STEM_PHRASE_SECS}s): grain-chopping banned"
                )
            shift = float(p.get("pitch_semitones", 0.0))
            if abs(shift) > MAX_STEM_PITCH_SHIFT_SEMITONES:
                raise ValueError(f"Pitch shift {shift}st exceeds +/-{MAX_STEM_PITCH_SHIFT_SEMITONES}st")

            st_frame = round(float(p["source_start_secs"]) * SR)
            src_len = round(dur * SR)
            clip = src_audio[st_frame : st_frame + src_len].copy()
            if len(clip) < round(MIN_STEM_PHRASE_SECS * SR):
                raise ValueError(f"Source stem exhausted in {trk['name']}")
            if p.get("reverse", False):
                clip = clip[::-1].copy()

            if "target_bars" in p and p["target_bars"] is not None:
                target_dur = max(MIN_STEM_PHRASE_SECS, float(p["target_bars"]) * bar_secs)
            else:
                target_dur = float(p.get("target_secs", dur))
            clip = _stretch_rubberband(clip, target_dur, shift)

            hp_hz = float(p.get("highpass_hz", trk.get("highpass_hz", 110.0)))
            lp_hz = float(p.get("lowpass_hz", trk.get("lowpass_hz", 16500.0)))
            if hp_hz > 25.0:
                clip = _butter(clip, hp_hz, "highpass")
            if lp_hz < 19000.0:
                clip = _butter(clip, lp_hz, "lowpass")

            # Smooth raised-cosine fade-in / fade-out (never harsh clicks)
            fi = min(len(clip) // 2, max(64, round(float(p.get("fade_in_secs", 0.015)) * SR)))
            fo = min(len(clip) // 2, max(128, round(float(p.get("fade_out_secs", 0.08)) * SR)))
            clip[:fi] *= np.sin(np.linspace(0.0, np.pi * 0.5, fi))[:, None] ** 2
            clip[-fo:] *= np.sin(np.linspace(np.pi * 0.5, 0.0, fo))[:, None] ** 2

            # Normalize gently to target dB RMS if requested
            if "target_rms_db" in p:
                rms = float(np.sqrt(np.mean(clip * clip) + 1e-12))
                clip *= min(6.0, (10.0 ** (float(p["target_rms_db"]) / 20.0)) / rms)

            item_gain = 10.0 ** (float(p.get("gain_db", 0.0)) / 20.0) * track_gain
            pos = round(float(p["at_bar"]) * bar_secs * SR)
            n = min(len(clip), total_frames - pos)
            if n > 0:
                bus[pos : pos + n] += clip[:n] * item_gain * pan_vec
                cuts.append(
                    {
                        "name": trk["name"],
                        "track": idx,
                        "source": float(p["source_start_secs"]),
                        "start": pos / SR,
                        "end": (pos + n) / SR,
                        "shift": shift,
                    }
                )

        stem_wav = workdir / f"{trk['name']}.wav"
        sf.write(stem_wav, bus.astype("float32"), SR, subtype="FLOAT")
        out.append((trk["name"], stem_wav))

    return out, cuts


def _envelope_smooth(signal_1d: np.ndarray, attack_ms: float, release_ms: float) -> np.ndarray:
    """Fast vectorized attack/release follower via short moving maximum + 1-pole release filter."""
    n = len(signal_1d)
    if n == 0:
        return np.zeros(0, dtype=np.float64)
    win = max(1, round(attack_ms * 0.001 * SR))
    if win > 1:
        # Box-smoothed transient envelope then 1-pole decay
        b_att = np.ones(win, dtype=np.float64) / float(win)
        att = signal.lfilter(b_att, [1.0], np.abs(signal_1d))
    else:
        att = np.abs(signal_1d)
    alpha_rel = math.exp(-1.0 / max(1.0, release_ms * 0.001 * SR))
    env = signal.lfilter([1.0 - alpha_rel], [1.0, -alpha_rel], np.maximum(np.abs(signal_1d), att))
    return np.asarray(env, dtype=np.float64)


def _concert_hall_ir() -> np.ndarray:
    """Short deterministic stereo early-reflection / concert-hall glue IR (HP > 220 Hz, LP < 6.5 kHz)."""
    ir_len = round(0.55 * SR)
    t = np.arange(ir_len, dtype=np.float64) / SR
    rng = np.random.default_rng(42)
    noise = rng.standard_normal((ir_len, 2))
    decay = np.exp(-t / 0.13)[:, None]
    # Add sparse discrete early reflections in first 45 ms
    early = np.zeros((ir_len, 2), dtype=np.float64)
    for ms, amp_l, amp_r in ((7, 0.45, 0.25), (13, 0.22, 0.42), (21, 0.35, 0.18), (34, 0.16, 0.30), (43, 0.22, 0.20)):
        idx = round(ms * 0.001 * SR)
        if idx < ir_len:
            early[idx, 0] += amp_l
            early[idx, 1] += amp_r
    ir = early + noise * decay * 0.18
    ir = _butter(ir.astype(np.float32), 220.0, "highpass")
    ir = _butter(ir, 6500.0, "lowpass").astype(np.float64)
    energy = math.sqrt(float(np.mean(np.sum(ir * ir, axis=0))) + 1e-12)
    return (ir / max(energy, 1e-9)) * 0.35


def _default_fx_for_preset(preset: str, is_stem: bool = False) -> dict[str, float]:
    """Return sensible modern DAW studio FX defaults for a track preset."""
    if preset in ("sfz_drums", "sfz_drums_full", "drum_kick", "drum_snare", "drum_hat"):
        return {
            "drive": 0.28,
            "comp_amount": 0.45,
            "eq_low_db": 2.0,
            "eq_high_db": 2.0,
            "reverb_mix": 0.05,
        }
    if preset in ("sfz_bass", "sfz_contrabass", "sfz_tuba", "sub_bass"):
        return {
            "drive": 0.25,
            "comp_amount": 0.40,
            "sidechain_db": 3.5,
            "width": 0.0,
        }
    if is_stem:
        return {
            "highpass_hz": 120.0,
            "eq_mid_db": -1.5,
            "eq_mid_hz": 320.0,
            "drive": 0.0,
            "width": 1.15,
            "reverb_mix": 0.0,
        }
    return {
        "highpass_hz": 120.0,
        "eq_mid_db": -1.5,
        "eq_mid_hz": 320.0,
        "drive": 0.14,
        "width": 1.15,
        "reverb_mix": 0.08,
    }


def _render_transitions(
    transitions: list[dict[str, Any]],
    stem_tracks: list[dict[str, Any]],
    bpm: float,
    bars: int,
    workdir: Path,
    *,
    timesignature: str = "4/4",
) -> tuple[str, Path] | None:
    """Render studio transition cues: reverse_swell (vocal/guitar tail), riser, and sub impact."""
    if not transitions:
        return None
    import session_graph as sg

    bar_secs = sg.bar_duration_sec(bpm, timesignature)
    total_frames = round((bars * bar_secs + 1.5) * SR)
    bus = np.zeros((total_frames, 2), dtype=np.float64)
    repo_root = Path(__file__).resolve().parents[2]
    ir = _concert_hall_ir()
    rng = np.random.default_rng(77)

    default_vox_src = next(
        (
            str(t.get("source_wav", ""))
            for t in stem_tracks
            if "vocal" in str(t.get("source_wav", "")).lower() or "choir" in str(t.get("name", "")).lower()
        ),
        str(stem_tracks[0].get("source_wav", "")) if stem_tracks else "",
    )

    for tr in transitions:
        kind = str(tr.get("kind", "")).strip().lower()
        at_bar = float(tr.get("at_bar", 0.0))
        gain_db = float(tr.get("gain_db", -2.0))
        tr_gain = 10.0 ** (gain_db / 20.0)
        at_frame = round(at_bar * bar_secs * SR)

        if kind == "reverse_swell":
            src_str = str(tr.get("source_wav") or default_vox_src).strip()
            if not src_str:
                continue
            raw_src = Path(src_str)
            if not raw_src.is_absolute():
                raw_src = repo_root / raw_src
            if not raw_src.is_file():
                continue
            cleaned_c = raw_src.parent / "cleaned" / raw_src.name
            read_p = cleaned_c if cleaned_c.is_file() else raw_src
            src_start = float(tr.get("source_start_secs", 0.0))
            bars_len = max(0.5, float(tr.get("bars_len", 1.0)))
            swell_frames = max(round(0.5 * SR), round(bars_len * bar_secs * SR))
            snip_frames = min(round(1.5 * SR), swell_frames)
            info = sf.info(str(read_p))
            s_frame = min(max(0, round(src_start * info.samplerate)), max(0, info.frames - snip_frames))
            audio, sr_f = sf.read(
                str(read_p), start=s_frame, frames=min(snip_frames, info.frames - s_frame), dtype="float32", always_2d=True
            )
            if len(audio) < 64:
                continue
            if sr_f != SR:
                new_n = max(64, round(len(audio) * SR / sr_f))
                audio = signal.resample(audio, new_n, axis=0).astype("float32")
            rev = audio[::-1].astype(np.float64)
            pad_tail = np.zeros((max(0, swell_frames - len(rev)), 2), dtype=np.float64)
            padded = np.vstack((rev, pad_tail))[:swell_frames]
            wet_l = signal.fftconvolve(padded[:, 0], ir[:, 0], mode="full")[:swell_frames]
            wet_r = signal.fftconvolve(padded[:, 1], ir[:, 1], mode="full")[:swell_frames]
            washed = (padded * 0.35 + np.column_stack((wet_l, wet_r)) * 1.8)[::-1]
            t_env = np.linspace(0.0, 1.0, swell_frames)
            env = np.power(t_env, 2.2)
            tail_cut = min(swell_frames // 4, round(0.025 * SR))
            env[-tail_cut:] *= np.linspace(1.0, 0.0, tail_cut)
            washed *= env[:, None]
            pk = float(np.max(np.abs(washed)))
            if pk > 1e-6:
                washed *= 0.65 / pk
            start_pos = max(0, at_frame - swell_frames)
            n = min(swell_frames, total_frames - start_pos)
            if n > 0:
                bus[start_pos : start_pos + n] += washed[-n:] * tr_gain

        elif kind == "riser":
            bars_len = max(0.5, float(tr.get("bars_len", 2.0)))
            riser_frames = max(round(0.5 * SR), round(bars_len * bar_secs * SR))
            noise = rng.standard_normal((riser_frames, 2))
            t_arr = np.arange(riser_frames, dtype=np.float64) / SR
            f_inst = 120.0 * (8.0 ** (t_arr / max(t_arr[-1], 0.1)))
            phase = 2.0 * np.pi * np.cumsum(f_inst) / SR
            tone = np.column_stack((np.sin(phase), np.sin(phase + 0.4))) * 0.25
            raw_r = noise * 0.35 + tone
            # Smooth swept bandpass open via chunk overlap-add
            chunk_w = 2048
            hop = 1024
            hann = np.hanning(chunk_w)[:, None]
            swept = np.zeros_like(raw_r)
            for c0 in range(0, max(1, riser_frames - chunk_w + 1), hop):
                frac = (c0 + chunk_w * 0.5) / riser_frames
                hi_hz = min(14000.0, 350.0 * (32.0 ** frac))
                seg = signal.sosfilt(signal.butter(2, [220.0, hi_hz], btype="bandpass", fs=SR, output="sos"), raw_r[c0 : c0 + chunk_w], axis=0)
                swept[c0 : c0 + chunk_w] += seg * hann
            env = np.power(np.linspace(0.0, 1.0, riser_frames), 2.0)
            tail_cut = min(riser_frames // 4, round(0.02 * SR))
            env[-tail_cut:] *= np.linspace(1.0, 0.0, tail_cut)
            swept *= env[:, None]
            pk = float(np.max(np.abs(swept)))
            if pk > 1e-6:
                swept *= 0.55 / pk
            start_pos = max(0, at_frame - riser_frames)
            n = min(riser_frames, total_frames - start_pos)
            if n > 0:
                bus[start_pos : start_pos + n] += swept[-n:] * tr_gain

        elif kind == "impact":
            imp_frames = round(1.5 * SR)
            t_arr = np.arange(imp_frames, dtype=np.float64) / SR
            sub_f = 30.0 + 70.0 * np.exp(-t_arr / 0.18)
            sub_phase = 2.0 * np.pi * np.cumsum(sub_f) / SR
            sub_hit = np.sin(sub_phase) * np.exp(-t_arr / 0.45) * 0.85
            burst = rng.standard_normal((imp_frames, 2)) * np.exp(-t_arr / 0.09)[:, None] * 0.45
            burst = signal.sosfilt(signal.butter(2, [350.0, 7500.0], btype="bandpass", fs=SR, output="sos"), burst, axis=0)
            hit = np.column_stack((sub_hit, sub_hit)) + burst
            fi = min(len(hit), round(0.004 * SR))
            hit[:fi] *= np.linspace(0.0, 1.0, fi)[:, None]
            n = min(imp_frames, total_frames - at_frame)
            if at_frame >= 0 and n > 0:
                bus[at_frame : at_frame + n] += hit[:n] * tr_gain

    if float(np.max(np.abs(bus))) <= 1e-7:
        return None
    out_wav = workdir / "Transitions.wav"
    sf.write(out_wav, bus.astype("float32"), SR, subtype="FLOAT")
    return ("Transitions", out_wav)


def _apply_automation(
    buf: np.ndarray, automation: list[dict[str, Any]], bpm: float, *, timesignature: str = "4/4"
) -> np.ndarray:
    """Apply time-varying gain_db (non-stacking, click-smoothed) and lowpass_hz filter sweeps."""
    if not automation or len(buf) == 0:
        return buf
    import session_graph as sg

    out = buf.astype(np.float64, copy=True)
    bar_secs = sg.bar_duration_sec(max(40.0, bpm), timesignature)
    n_frames = len(out)

    gain_db_curve = np.zeros(n_frames, dtype=np.float64)
    has_gain = False

    for auto in automation:
        param = str(auto.get("param", "")).strip().lower()
        from_bar = float(auto.get("from_bar", 0.0))
        to_bar = max(from_bar + 0.05, float(auto.get("to_bar", from_bar + 1.0)))
        from_val = float(auto.get("from_val", 0.0))
        to_val = float(auto.get("to_val", 0.0))
        s0 = max(0, min(n_frames, round(from_bar * bar_secs * SR)))
        s1 = max(s0, min(n_frames, round(to_bar * bar_secs * SR)))
        if s1 <= s0:
            continue

        if param == "gain_db":
            gain_db_curve[s0:s1] = np.linspace(from_val, to_val, s1 - s0)
            has_gain = True
        elif param == "lowpass_hz":
            seg = out[s0:s1]
            seg_len = len(seg)
            if seg_len < 512:
                continue
            chunk_w = min(2048, seg_len - (seg_len % 2))
            hop = max(256, chunk_w // 2)
            hann = np.hanning(chunk_w)[:, None]
            swept = np.zeros_like(seg)
            norm_w = np.zeros((seg_len, 1), dtype=np.float64)
            pos = 0
            while pos + chunk_w <= seg_len:
                frac = (pos + 0.5 * chunk_w) / seg_len
                hz = float(np.clip(from_val * ((max(to_val, 40.0) / max(from_val, 40.0)) ** frac), 60.0, 19500.0))
                sos_lp = signal.butter(2, hz, btype="lowpass", fs=SR, output="sos")
                swept[pos : pos + chunk_w] += signal.sosfilt(sos_lp, seg[pos : pos + chunk_w], axis=0) * hann
                norm_w[pos : pos + chunk_w] += hann
                pos += hop
            mask = norm_w > 1e-4
            out[s0:s1] = np.where(mask, swept / np.maximum(norm_w, 1e-4), seg)

    if has_gain:
        smooth_n = max(1, round(0.015 * SR))
        if smooth_n > 1 and n_frames > smooth_n:
            kernel = np.ones(smooth_n, dtype=np.float64) / float(smooth_n)
            gain_db_curve = np.convolve(gain_db_curve, kernel, mode="same")
        out *= (10.0 ** (gain_db_curve / 20.0))[:, None]

    return np.nan_to_num(out, nan=0.0, posinf=0.0, neginf=0.0)


def _apply_track_fx(
    buf: np.ndarray, fx: dict[str, Any], bpm: float, is_low_role: bool = False
) -> np.ndarray:
    """Apply per-track modern DAW studio FX (HP/LP, 3-band EQ, drive, comp, width, synced delay)."""
    if len(buf) == 0 or float(np.max(np.abs(buf))) <= 1e-8 or not fx:
        return buf

    out = buf.astype(np.float64, copy=True)

    hp_hz = float(fx.get("highpass_hz", 0.0) or 0.0)
    if 20.0 < hp_hz < 18000.0:
        sos_hp = signal.butter(2, hp_hz, btype="highpass", fs=SR, output="sos")
        out = signal.sosfilt(sos_hp, out, axis=0)

    lp_hz = float(fx.get("lowpass_hz", 0.0) or 0.0)
    if 100.0 < lp_hz < 19500.0:
        sos_lp = signal.butter(2, lp_hz, btype="lowpass", fs=SR, output="sos")
        out = signal.sosfilt(sos_lp, out, axis=0)

    eq_low_db = float(np.clip(float(fx.get("eq_low_db", 0.0) or 0.0), -12.0, 12.0))
    if abs(eq_low_db) > 0.05:
        sos_l = signal.butter(2, 110.0, btype="lowpass", fs=SR, output="sos")
        band_l = signal.sosfilt(sos_l, out, axis=0)
        out = out + band_l * (10.0 ** (eq_low_db / 20.0) - 1.0)

    eq_mid_db = float(np.clip(float(fx.get("eq_mid_db", 0.0) or 0.0), -12.0, 12.0))
    if abs(eq_mid_db) > 0.05:
        mid_hz = float(np.clip(float(fx.get("eq_mid_hz", 350.0) or 350.0), 120.0, 6000.0))
        lo_m = max(60.0, mid_hz * 0.65)
        hi_m = min(14000.0, mid_hz * 1.55)
        sos_m = signal.butter(2, [lo_m, hi_m], btype="bandpass", fs=SR, output="sos")
        band_m = signal.sosfilt(sos_m, out, axis=0)
        out = out + band_m * (10.0 ** (eq_mid_db / 20.0) - 1.0)

    eq_high_db = float(np.clip(float(fx.get("eq_high_db", 0.0) or 0.0), -12.0, 12.0))
    if abs(eq_high_db) > 0.05:
        sos_h = signal.butter(2, 5500.0, btype="highpass", fs=SR, output="sos")
        band_h = signal.sosfilt(sos_h, out, axis=0)
        out = out + band_h * (10.0 ** (eq_high_db / 20.0) - 1.0)

    drive = float(np.clip(float(fx.get("drive", 0.0) or 0.0), 0.0, 1.0))
    if drive > 0.01:
        gain = 1.0 + 3.5 * drive
        norm = math.tanh(gain)
        out = np.tanh(out * gain) / max(norm, 1e-6)

    comp = float(np.clip(float(fx.get("comp_amount", 0.0) or 0.0), 0.0, 1.0))
    if comp > 0.01:
        mono_abs = 0.5 * (np.abs(out[:, 0]) + np.abs(out[:, 1]))
        env = _envelope_smooth(mono_abs, attack_ms=8.0, release_ms=95.0)
        thresh = 0.16 * (1.0 - 0.45 * comp)
        ratio = 1.0 + 3.5 * comp
        over = np.maximum(0.0, env - thresh)
        target_env = thresh + over / ratio
        safe_env = np.maximum(env, 1e-6)
        gain_curve = np.where(env > 1e-6, target_env / safe_env, 1.0)
        makeup = 1.0 + 0.35 * comp
        out = out * (gain_curve * makeup)[:, None]

    delay_mix = float(np.clip(float(fx.get("delay_mix", 0.0) or 0.0), 0.0, 0.35))
    if delay_mix > 0.005:
        div = float(np.clip(float(fx.get("delay_div", 0.5) or 0.5), 0.125, 2.0))
        d_samples = max(64, round((60.0 / max(40.0, bpm)) * div * SR))
        d_left = max(48, round(d_samples * 0.75))
        if d_samples < len(out):
            sos_d = signal.butter(2, [300.0, 5000.0], btype="bandpass", fs=SR, output="sos")
            d_src = signal.sosfilt(sos_d, out, axis=0)
            wet = np.zeros_like(out)
            wet[d_left:, 0] += d_src[:-d_left, 1] * 0.65
            wet[d_samples:, 1] += d_src[:-d_samples, 0] * 0.60
            d2 = d_samples * 2
            if d2 < len(out):
                wet[d2:, 0] += d_src[:-d2, 0] * 0.25
                wet[d2:, 1] += d_src[:-d2, 1] * 0.22
            out = out + wet * delay_mix

    if "width" in fx:
        width = float(np.clip(float(fx["width"]), 0.0, 1.6))
        mid = 0.5 * (out[:, 0] + out[:, 1])
        side = 0.5 * (out[:, 0] - out[:, 1]) * width
        if is_low_role:
            # Keep sub/low energy (< 140 Hz) strictly mono-phase-safe
            sos_lo = signal.butter(2, 140.0, btype="lowpass", fs=SR, output="sos")
            side_lo = signal.sosfilt(sos_lo, side)
            side = side - side_lo
        out = np.column_stack((mid + side, mid - side))

    return np.nan_to_num(out, nan=0.0, posinf=0.0, neginf=0.0)


def _declick_and_tame_peaks(buf: np.ndarray, is_drum: bool = False) -> np.ndarray:
    """Shave sub-5ms digital needle spikes & soft-limit peaks > -1 dBFS without crushing stem RMS."""
    if len(buf) < 16:
        return buf
    out = np.nan_to_num(buf.astype(np.float64, copy=True), nan=0.0, posinf=0.0, neginf=0.0)
    # 1. Local 50ms RMS envelope to detect unnatural needle clicks (e.g. 40-60 dB above local floor)
    win = max(64, round(0.050 * SR))
    ker = np.ones(win, dtype=np.float64) / float(win)
    sq_mono = 0.5 * (out[:, 0] ** 2 + out[:, 1] ** 2)
    local_rms = np.sqrt(np.convolve(sq_mono, ker, mode="same") + 1e-12)
    crest_mult = 8.0 if is_drum else 5.5
    # Cap local needle ceiling so a single stray sample on silence cannot jump to 0 dBFS
    needle_ceil = np.maximum(local_rms * crest_mult, 0.04 if not is_drum else 0.08)
    abs_out = np.abs(out)
    over = abs_out > needle_ceil[:, None]
    if np.any(over):
        ceil_2d = np.broadcast_to(needle_ceil[:, None], out.shape)
        excess = (abs_out[over] - ceil_2d[over]) / np.maximum(ceil_2d[over], 1e-6)
        tamed = ceil_2d[over] * (1.0 + 0.15 * np.tanh(excess / 0.15))
        out[over] = np.sign(out[over]) * tamed

    # 2. Transparent soft-knee ceiling at 0.95 (-0.45 dBFS) instead of whole-track peak scaling
    knee = 0.89
    headroom = 0.06
    abs_out = np.abs(out)
    hot = abs_out > knee
    if np.any(hot):
        out[hot] = np.sign(out[hot]) * (knee + headroom * np.tanh((abs_out[hot] - knee) / headroom))
    return out


def _as_stereo_f64(arr: np.ndarray) -> np.ndarray:
    x = np.asarray(arr, dtype=np.float64)
    if x.ndim == 1:
        x = np.column_stack((x, x))
    elif x.shape[1] == 1:
        x = np.column_stack((x[:, 0], x[:, 0]))
    elif x.shape[1] > 2:
        x = x[:, :2]
    return np.nan_to_num(x, nan=0.0, posinf=0.0, neginf=0.0)


def _envelope_ar(mono: np.ndarray, sr: int, attack_ms: float = 10.0, release_ms: float = 140.0) -> np.ndarray:
    """Smooth attack/release peak-RMS envelope; stays strictly 0.0 on zero input."""
    x = np.abs(mono)
    if len(x) == 0 or float(np.max(x)) <= 1e-12:
        return np.zeros_like(x, dtype=np.float64)
    a_att = math.exp(-1.0 / max(1.0, (attack_ms / 1000.0) * sr))
    a_rel = math.exp(-1.0 / max(1.0, (release_ms / 1000.0) * sr))
    env = np.empty_like(x, dtype=np.float64)
    cur = 0.0
    for i in range(len(x)):
        v = float(x[i])
        if v > cur:
            cur = a_att * cur + (1.0 - a_att) * v
        else:
            cur = a_rel * cur + (1.0 - a_rel) * v
        env[i] = cur
    return env


def overdub_lead_on_intact_master(
    master: np.ndarray,
    lead: np.ndarray,
    sr: int = SR,
    target_rel_db: float = -0.5,
    duck_db: float = -1.8,
    pocket_lo_hz: float = 1200.0,
    pocket_hi_hz: float = 2600.0,
    guitar_hpf_hz: float = 140.0,
    early_room_mix: float = 0.07,
    preserve_silence: bool = True,
) -> np.ndarray:
    """Overdub a dry lead stem (e.g. Blooming Villain Guitar) onto an intact stereo master.

    - Leaves `master` bit-for-bit untouched during silent `lead` windows when preserve_silence=True.
    - Stages `lead` active windows (> -38 dBFS) to `target_rel_db` relative to `master`.
    - Carves a zero-phase Mid-only dynamic pocket (`pocket_lo_hz..pocket_hi_hz`, `duck_db`)
      driven by `lead`'s 10ms/140ms envelope so stereo sides stay wide.
    - Adds subtle 45ms early-reflection room glue to `lead` only. Legacy mode enforces <140 Hz mono
      (`cor_lo >= 0.98`), and finishes with `_declick_and_tame_peaks()`.
    """
    m = _as_stereo_f64(master)
    n_frames = len(m)
    if n_frames == 0:
        return m.astype(np.float32)

    l_raw = _as_stereo_f64(lead)
    l_buf = np.zeros((n_frames, 2), dtype=np.float64)
    copy_n = min(len(l_raw), n_frames)
    if copy_n > 0:
        l_buf[:copy_n] = l_raw[:copy_n]

    present = np.any(l_buf != 0, axis=1)
    if preserve_silence and not present.any():
        return m.astype(np.float32)

    # 1. 2nd-order HPF (140 Hz) on lead ONLY
    if 20.0 < guitar_hpf_hz < (sr * 0.45) and n_frames >= 32 and float(np.max(np.abs(l_buf))) > 1e-9:
        sos_hp = signal.butter(2, guitar_hpf_hz, btype="highpass", fs=sr, output="sos")
        l_buf = signal.sosfiltfilt(sos_hp, l_buf, axis=0)

    # 2. Active-window RMS staging (> -38 dBFS) so lead sits at target_rel_db over master
    win = min(n_frames, max(64, round(0.050 * sr)))
    ker = np.ones(win, dtype=np.float64) / float(win)
    lead_sq = 0.5 * (l_buf[:, 0] ** 2 + l_buf[:, 1] ** 2)
    lead_win_rms = np.sqrt(np.convolve(lead_sq, ker, mode="same") + 1e-18)
    thresh_lin = 10.0 ** (-38.0 / 20.0)
    active_mask = lead_win_rms > thresh_lin

    has_active_lead = bool(np.any(active_mask))
    if has_active_lead:
        lead_act_rms = float(np.sqrt(np.mean(lead_sq[active_mask]) + 1e-18))
        master_sq = 0.5 * (m[:, 0] ** 2 + m[:, 1] ** 2)
        master_act_rms = float(np.sqrt(np.mean(master_sq[active_mask]) + 1e-18))
        if lead_act_rms > 1e-9 and master_act_rms > 1e-9:
            desired_rms = master_act_rms * (10.0 ** (float(target_rel_db) / 20.0))
            gain = float(np.clip(desired_rms / lead_act_rms, 0.1, 16.0))
            l_buf = l_buf * gain
    else:
        l_buf[:] = 0.0

    # 3. Zero-phase Mid-only dynamic pocket (1.2-2.6 kHz, duck_db, 10ms/140ms) driven by lead
    m_out = m.copy()
    if has_active_lead and n_frames >= 32 and duck_db < -0.05:
        lead_mono = 0.5 * (l_buf[:, 0] + l_buf[:, 1])
        lead_env = _envelope_ar(lead_mono, sr=sr, attack_ms=10.0, release_ms=140.0)
        # Gate strictly to 0.0 wherever lead is silent so master stays bit-for-bit untouched
        lead_env = np.where(lead_env > 1e-5, lead_env, 0.0)
        ref = max(float(np.percentile(lead_env[active_mask], 90)), 1e-5)
        depth = np.clip(lead_env / ref, 0.0, 1.0)

        mid = 0.5 * (m[:, 0] + m[:, 1])
        side = 0.5 * (m[:, 0] - m[:, 1])
        lo_c = max(40.0, min(pocket_lo_hz, sr * 0.40))
        hi_c = max(lo_c + 50.0, min(pocket_hi_hz, sr * 0.45))
        sos_bp = signal.butter(2, [lo_c, hi_c], btype="bandpass", fs=sr, output="sos")
        mid_pocket = signal.sosfiltfilt(sos_bp, mid)
        atten = (1.0 - 10.0 ** (float(duck_db) / 20.0)) * depth
        mid_ducked = mid - mid_pocket * atten
        m_out[:, 0] = mid_ducked + side
        m_out[:, 1] = mid_ducked - side

    # 4. Subtle 45ms early-reflection room glue on lead ONLY
    if has_active_lead and early_room_mix > 0.001 and n_frames >= 32:
        er_len = max(32, round(0.045 * sr))
        er_ir = np.zeros((er_len, 2), dtype=np.float64)
        for ms, amp_l, amp_r in ((11.0, 0.55, -0.35), (19.0, -0.40, 0.50), (29.0, 0.32, 0.28), (41.0, -0.22, 0.25)):
            idx = min(er_len - 1, max(1, round((ms / 1000.0) * sr)))
            er_ir[idx, 0] += amp_l
            er_ir[idx, 1] += amp_r
        er_norm = float(np.sqrt(np.mean(np.sum(er_ir ** 2, axis=0))) + 1e-9)
        er_ir /= er_norm
        wet_l = signal.fftconvolve(l_buf[:, 0], er_ir[:, 0], mode="full")[:n_frames]
        wet_r = signal.fftconvolve(l_buf[:, 1], er_ir[:, 1], mode="full")[:n_frames]
        l_buf = l_buf + np.column_stack((wet_l, wet_r)) * float(np.clip(early_room_mix, 0.0, 0.25))

    if preserve_silence:
        # Preserve dry stereo gaps bit-for-bit while letting the 45ms early-reflection room tail
        # and 140ms Mid-channel duck release breathe naturally without 3ms abrupt chopping.
        tail_frames = round(sr * 0.160)
        frames = np.arange(n_frames)
        last_active = np.maximum.accumulate(np.where(present, frames, -tail_frames - 1))
        tail_mask = frames - last_active <= tail_frames
        from scipy.ndimage import distance_transform_edt
        distance = distance_transform_edt(np.pad(tail_mask, 1))[1:-1]
        wet = np.minimum(1.0, distance / max(1, round(sr * 0.012)))
        return (m + wet[:, None] * (m_out - m + l_buf)).astype(np.float32)

    # 5. Sum master + lead, enforce <140 Hz mono (cor_lo >= 0.98), and run _declick_and_tame_peaks
    combined = m_out + l_buf
    if n_frames >= 32:
        mid_c = 0.5 * (combined[:, 0] + combined[:, 1])
        side_c = 0.5 * (combined[:, 0] - combined[:, 1])
        sos_lp = signal.butter(2, 140.0, btype="lowpass", fs=sr, output="sos")
        side_lo = signal.sosfiltfilt(sos_lp, side_c)
        if float(np.max(np.abs(side_lo))) > 1e-6:
            side_clean = side_c - side_lo
            combined[:, 0] = mid_c + side_clean
            combined[:, 1] = mid_c - side_clean

    # Only run peak tamer if peaks/spikes exceed safe bounds (keeps silent-lead master bit-clean)
    if has_active_lead or float(np.max(np.abs(combined))) > 0.89:
        combined = _declick_and_tame_peaks(combined, is_drum=False)
    return combined.astype(np.float32)


def _collapse_sub_side(x: np.ndarray, sr: int) -> np.ndarray:
    """Remove low Side after nonlinear processing, allowing for crossover leakage."""
    sos = signal.butter(4, 140, fs=sr, output="sos")
    mid = x.mean(axis=1)
    side = (x[:, 0] - x[:, 1]) * 0.5
    # A low Side/Mid RMS ratio bounds correlation even for quadrature bass.
    limit = 0.08 * np.std(signal.sosfiltfilt(sos, mid))
    low_side = signal.sosfiltfilt(sos, side)
    for _ in range(12):
        side -= low_side
        low_side = signal.sosfiltfilt(sos, side)
        if np.std(low_side) <= limit:
            break
    return np.column_stack((mid + side, mid - side))


def apply_impact_master_bus(
    in_wav: Path,
    out_wav: Path,
    target_lufs: float = -9.5,
    true_peak_dbtp: float = -1.0,
    side_air_db: float = 1.2,
) -> dict[str, Any]:
    """Master stereo WAV with optional Side-only >7 kHz air, soft-clipper (Impact), and EBU R128."""
    data, sr = sf.read(str(in_wav), dtype="float32", always_2d=True)
    x = _as_stereo_f64(data)
    n_frames = len(x)

    # 1. Subtle Side-only air shelf (> 7 kHz, +1.2 dB) + <140 Hz mono guarantee
    if n_frames >= 64:
        mid = 0.5 * (x[:, 0] + x[:, 1])
        side = 0.5 * (x[:, 0] - x[:, 1])
        sos_lp = signal.butter(2, 140.0, btype="lowpass", fs=sr, output="sos")
        side = side - signal.sosfiltfilt(sos_lp, side)
        if abs(side_air_db) > 0.05 and sr > 16000:
            sos_air = signal.butter(2, 7000.0, btype="highpass", fs=sr, output="sos")
            side_hi = signal.sosfiltfilt(sos_air, side)
            side = side + side_hi * (10.0 ** (float(side_air_db) / 20.0) - 1.0)
        x[:, 0] = mid + side
        x[:, 1] = mid - side

    # 2. Gentle transparent soft-clipper for Impact Master loudness (target_lufs > -12.0)
    if float(target_lufs) > -12.0:
        drive_lin = 1.25
        x = np.tanh(x * drive_lin) / math.tanh(drive_lin)

    x = _declick_and_tame_peaks(x, is_drum=False)
    if n_frames >= 64:
        x = _collapse_sub_side(x, sr)
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    ceiling = min(-1.0, float(true_peak_dbtp))
    lim_db = ceiling - 0.35

    def measure(path):
        result = sp.run(
            ["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-i", str(path),
             "-af", f"loudnorm=I={target_lufs:.1f}:LRA=11:TP={ceiling:.1f}:print_format=json",
             "-f", "null", "-"], capture_output=True, text=True, check=True,
        )
        info = json.loads(result.stderr[result.stderr.rindex("{"):result.stderr.rindex("}") + 1])
        if not all(math.isfinite(float(info[k])) for k in ("input_i", "input_tp")):
            raise ValueError("Cannot master an unmeasurable input")
        return info

    with tempfile.TemporaryDirectory(dir=out_wav.parent) as tmp:
        pre_wav = Path(tmp) / "pre.wav"
        candidate = Path(tmp) / "candidate.wav"
        sf.write(pre_wav, x, sr, subtype="FLOAT")
        info = measure(pre_wav)
        params = "".join(f":measured_{k}={info['input_' + k]}" for k in ("i", "tp", "lra", "thresh"))
        # Reprint from float source, never cascade limiters on a quantized master.
        gain = 0.0
        for attempt in range(4):
            chain = (
                f"loudnorm=I={target_lufs:.1f}:LRA=11:TP={ceiling:.1f}{params}:offset={info['target_offset']}:linear=true,"
                f"aresample=192000,volume={gain:.3f}dB,alimiter=limit={lim_db:.3f}dB:level=false:latency=true,"
                "aresample=48000:filter_size=64:osf=s32:output_sample_bits=24:dither_method=triangular"
            )
            sp.run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-i", str(pre_wav),
                    "-af", chain, "-c:a", "pcm_s24le", str(candidate)], check=True)
            measured = measure(candidate)
            delta = target_lufs - float(measured["input_i"])
            overshoot = float(measured["input_tp"]) - ceiling
            if (abs(delta) < 0.1 and overshoot <= 0) or attempt == 3:
                break
            gain += max(-2.0, min(2.0, delta))
            if overshoot > 0:
                lim_db -= overshoot + 0.1
        candidate.replace(out_wav)
    return {"target_lufs": target_lufs, "true_peak_limit": lim_db, "wav": str(out_wav)}


def _polish_mix_stems(
    stems: list[tuple[str, np.ndarray]],
    bpm: float,
    track_meta: dict[str, dict[str, Any]] | None = None,
    *,
    timesignature: str = "4/4",
) -> list[tuple[str, np.ndarray]]:
    """Post-REAPER studio mix bus polish: preset roles, per-track DAW FX, sidechain, unmasking, hall glue."""
    if not stems:
        return []
    n_frames = max(len(arr) for _, arr in stems)
    if n_frames == 0:
        return [(name, arr.astype(np.float32, copy=True)) for name, arr in stems]

    low_tokens = ("bass", "sub", "tuba", "contrabass", "kick", "drum", "timpani")
    drum_tokens = ("drum", "kick")
    bass_tokens = ("bass", "tuba", "sub", "contrabass")
    focal_tokens = ("vocal", "choir", "requinto", "lead")
    drum_presets = {"sfz_drums", "sfz_drums_full", "drum_kick", "drum_snare", "drum_hat"}
    bass_presets = {"sfz_bass", "sfz_contrabass", "sfz_tuba", "sub_bass"}
    low_presets = drum_presets | bass_presets | {"sfz_timpani"}

    meta_map = track_meta or {}
    roles: list[dict[str, Any]] = []
    work: list[tuple[str, np.ndarray]] = []
    for name, arr in stems:
        low_name = name.lower()
        t_meta = meta_map.get(name, {})
        preset = str(t_meta.get("preset", "")).strip()
        is_stem = bool(t_meta.get("is_stem", False))
        explicit_fx = dict(t_meta.get("fx") or {})

        buf = np.zeros((n_frames, 2), dtype=np.float64)
        copy_n = min(len(arr), n_frames)
        if copy_n > 0:
            buf[:copy_n] = np.nan_to_num(arr[:copy_n], nan=0.0, posinf=0.0, neginf=0.0)

        is_drum = (preset in drum_presets) or any(tok in low_name for tok in drum_tokens)
        is_bass = ((preset in bass_presets) or any(tok in low_name for tok in bass_tokens)) and not is_drum
        is_low = (preset in low_presets) or is_drum or is_bass or any(tok in low_name for tok in low_tokens)
        is_focal = any(tok in low_name for tok in focal_tokens)

        if track_meta is not None:
            merged_fx = _default_fx_for_preset(preset, is_stem=is_stem)
            merged_fx.update(explicit_fx)
            if is_low and "highpass_hz" not in explicit_fx:
                merged_fx.pop("highpass_hz", None)
        else:
            merged_fx = {"highpass_hz": 120.0} if not is_low else {}

        buf = _apply_track_fx(buf, merged_fx, bpm=bpm, is_low_role=is_low)
        auto_list = list(t_meta.get("automation") or [])
        if auto_list:
            buf = _apply_automation(buf, auto_list, bpm=bpm, timesignature=timesignature)
        roles.append(
            {"low": is_low, "drum": is_drum, "bass": is_bass, "focal": is_focal, "fx": merged_fx}
        )
        work.append((name, buf))

    # 2. Kick-to-Bass / pocket sidechain ducking (preset or name aware)
    drum_sum = np.zeros((n_frames, 2), dtype=np.float64)
    has_drums = False
    for i, (_, buf) in enumerate(work):
        if roles[i]["drum"]:
            drum_sum += buf
            has_drums = True
    if has_drums and np.max(np.abs(drum_sum)) > 1e-6:
        kick_band = _butter(drum_sum.astype(np.float32), 180.0, "lowpass").astype(np.float64)
        kick_mono = 0.5 * (kick_band[:, 0] + kick_band[:, 1])
        kick_env = _envelope_smooth(kick_mono, attack_ms=5.0, release_ms=65.0)
        ref_peak = max(float(np.percentile(kick_env, 98)) if n_frames > 64 else float(np.max(kick_env)), 0.08)
        sc_depth = np.clip((kick_env - 0.015) / ref_peak, 0.0, 1.0)
        for i, (name, buf) in enumerate(work):
            sc_db = float(
                roles[i]["fx"].get("sidechain_db", 3.5 if roles[i]["bass"] else 0.0) or 0.0
            )
            sc_db = float(np.clip(sc_db, 0.0, 8.0))
            if sc_db > 0.05:
                duck_min = 10.0 ** (-sc_db / 20.0)
                duck_curve = (1.0 - (1.0 - duck_min) * sc_depth)[:, None]
                work[i] = (name, buf * duck_curve)

    # 3. Focused vocal/lead presence pocket (1.0 - 3.2 kHz) so Choir/Vocals sit OVER Guitar (150-900 Hz crunch + 3.5k+ bite)
    focal_sum = np.zeros((n_frames, 2), dtype=np.float64)
    has_focal = False
    for i, (_, buf) in enumerate(work):
        if roles[i]["focal"]:
            focal_sum += buf
            has_focal = True
    if has_focal and np.max(np.abs(focal_sum)) > 1e-6:
        focal_mono = 0.5 * (focal_sum[:, 0] + focal_sum[:, 1])
        focal_env = _envelope_smooth(focal_mono, attack_ms=20.0, release_ms=80.0)
        vocal_ref = max(float(np.percentile(focal_env, 95)) if n_frames > 64 else float(np.max(focal_env)), 0.05)
        unmask_depth = np.clip((focal_env - 0.01) / vocal_ref, 0.0, 1.0)
        mid_min = 10.0 ** (-2.5 / 20.0)
        mid_atten = (1.0 - mid_min) * unmask_depth
        sos_mid = signal.butter(2, [1000.0, 3200.0], btype="bandpass", fs=SR, output="sos")
        for i, (name, buf) in enumerate(work):
            r = roles[i]
            if not r["low"] and not r["drum"] and not r["focal"] and np.max(np.abs(buf)) > 1e-7:
                mid_band = signal.sosfilt(sos_mid, buf.astype(np.float32), axis=0).astype(np.float64)
                work[i] = (name, buf - mid_band * mid_atten[:, None])

    # 4. Shared early-reflection concert-hall convolution + subtle acoustic room glue
    ir = _concert_hall_ir() if n_frames > 64 else None
    polished: list[tuple[str, np.ndarray]] = []
    for i, (name, buf) in enumerate(work):
        r = roles[i]
        # Apply hall convolution only when explicitly requested in fx["reverb_mix"] (avoid double-reverbing wet stems)
        wet_mix = float(np.clip(float(r["fx"].get("reverb_mix", 0.0) or 0.0), 0.0, 0.45))
        if ir is not None and np.max(np.abs(buf)) > 1e-7 and wet_mix > 0.005:
            wet_l = signal.fftconvolve(buf[:, 0], ir[:, 0], mode="full")[:n_frames]
            wet_r = signal.fftconvolve(buf[:, 1], ir[:, 1], mode="full")[:n_frames]
            buf = buf + np.column_stack((wet_l, wet_r)) * wet_mix

        buf = _declick_and_tame_peaks(buf, is_drum=r["drum"])
        polished.append((name, buf.astype(np.float32)))
    return polished


def render_score_session(job: dict, folder: Path) -> list[Path]:
    """Permanent Lyra `op == 'score'` entrypoint."""
    import session_graph as sg

    score = copy.deepcopy(job["score"])
    score["midi_tracks"] = validate_and_clamp_midi_tracks(score.get("midi_tracks", []))
    bpm = float(score["bpm"])
    bars = int(score["bars"])
    ts = str(score.get("timesignature", job.get("timesignature", "4/4")))
    owner = str(score.get("timing_owner", job.get("timing_owner", "midi_humanize")))
    ts_num, ts_den = sg.parse_timesignature(ts)
    bpb = ts_num * (4.0 / ts_den)
    bar_secs = sg.bar_duration_sec(bpm, ts)
    total_secs = bars * bar_secs + 1.5

    job["title"] = score["title"]
    job["bpm"] = bpm
    job["timesignature"] = ts
    job["timing_owner"] = owner
    job["regions"] = [
        {
            "name": sec["name"],
            "start": float(sec["start_bar"]) * bar_secs,
            "end": float(sec["end_bar"]) * bar_secs,
        }
        for sec in score.get("sections", [])
    ]

    # 1. Render all composed MIDI tracks via REAL REAPER sfizz.vst3 / Vital.vst3
    vst3_stems = _render_reaper_stems(
        score.get("midi_tracks", []), bpm, bars, folder, timesignature=ts, timing_owner=owner
    )

    # 2. Place intact natural isolated stem phrases
    natural_stems, cuts = _render_natural_stem_tracks(
        score.get("stem_tracks", []), bpm, bars, folder, timesignature=ts
    )

    # 2b. Render optional studio transition swells, risers, and impacts
    trans_stem = _render_transitions(
        score.get("transitions", []), score.get("stem_tracks", []), bpm, bars, folder, timesignature=ts
    )

    # Offset cut track indices so they align with the combined track list
    for c in cuts:
        c["track"] += len(vst3_stems)
    job["cuts"] = sorted(cuts, key=lambda c: c["start"])

    # 3. Pad/trim all stems identically and apply post-REAPER Studio Mix Bus Polish
    all_tracks = vst3_stems + natural_stems + ([trans_stem] if trans_stem else [])
    target_n = round(total_secs * SR)
    raw_stems: list[tuple[str, np.ndarray]] = []
    for name, src_wav in all_tracks:
        data, sr = sf.read(src_wav, dtype="float32", always_2d=True)
        assert sr == SR and data.shape[1] == 2
        buf = np.zeros((target_n, 2), dtype=np.float32)
        copy_n = min(len(data), target_n)
        buf[:copy_n] = data[:copy_n]
        raw_stems.append((name, buf))

    track_meta: dict[str, dict[str, Any]] = {}
    for trk in score.get("midi_tracks", []):
        track_meta[trk["name"]] = {
            "preset": trk.get("preset", ""),
            "is_stem": False,
            "fx": trk.get("fx") or {},
            "automation": trk.get("automation") or [],
        }
    for trk in score.get("stem_tracks", []):
        track_meta[trk["name"]] = {
            "preset": "",
            "is_stem": True,
            "fx": trk.get("fx") or {},
            "automation": trk.get("automation") or [],
        }
    if trans_stem:
        track_meta["Transitions"] = {
            "preset": "",
            "is_stem": True,
            "fx": {"highpass_hz": 26.0, "eq_mid_db": -1.0, "eq_mid_hz": 320.0, "width": 1.15, "reverb_mix": 0.12},
            "automation": [],
        }

    polished_stems = _polish_mix_stems(raw_stems, bpm, track_meta=track_meta, timesignature=ts)
    final_paths: list[Path] = []
    final_names: list[str] = []
    for name, buf in polished_stems:
        dst = folder / f"{name}.wav"
        sf.write(dst, buf, SR, subtype="FLOAT")
        final_paths.append(dst)
        final_names.append(name)

    # 4. Write the full editable REAPER project (`Lyra.rpp`) containing live sfizz.vst3 + stems
    rpp_lines = [
        '<REAPER_PROJECT 0.1 "7.86/win64" 0',
        f"  TEMPO {bpm:.4f} {ts_num} {ts_den}",
        "  SAMPLERATE 48000 1 0",
        '  RENDER_FILE "Reaper render"',
        f"  RENDER_RANGE 0 0 {total_secs:.4f} 18 1000",
        "  <RENDER_CFG",
        "    ZXZhdxgAAA==",
        "  >",
    ]
    for i, r in enumerate(job["regions"]):
        rpp_lines.append(f'  MARKER {i+1} {r["start"]:.4f} "{r["name"]}" 0 0 1 B')
    for trk in score.get("midi_tracks", []):
        rpp_lines.append(_track_rpp_fx(trk, bars, total_secs, selected=False, bpm=bpm, timing_owner=owner, beats_per_bar=bpb))
    for name, wav in natural_stems:
        rpp_lines.extend(
            [
                "  <TRACK",
                f'    NAME "{name}"',
                "    VOLPAN 1 0 -1 -1 1",
                "    <ITEM",
                "      POSITION 0",
                f"      LENGTH {total_secs:.4f}",
                "      <SOURCE WAVE",
                f'        FILE "{name}.wav"',
                "      >",
                "    >",
                "  >",
            ]
        )
    rpp_lines.append(">\n")
    (folder / "Lyra.rpp").write_text("\n".join(rpp_lines), encoding="utf-8")
    (folder / "score.json").write_text(json.dumps(score, indent=2), encoding="utf-8")
    job["names"] = final_names
    return final_paths


def measure_tuning_offset_cents(wav_path):
    """Estimate equal-temperament offset from strong, interpolated spectral peaks."""
    audio, sr = sf.read(wav_path, always_2d=True)
    size = min(sr * 2, len(audio))
    if size < sr // 2:
        return None
    votes, weights = [], []
    for start in range(0, len(audio) - size + 1, size // 2):
        frame = audio[start:start + size] * np.hanning(size)[:, None]
        spec = np.linalg.norm(np.fft.rfft(frame, axis=0), axis=1)
        peaks, _ = signal.find_peaks(spec, height=max(1e-8, spec.max() * .06))
        peaks = peaks[(peaks * sr / size >= 100) & (peaks * sr / size <= 1800)]
        peaks = peaks[np.argsort(spec[peaks])[-5:]]
        left, mid, right = np.log(np.maximum([spec[peaks - 1], spec[peaks], spec[peaks + 1]], 1e-12))
        bins = peaks + .5 * (left - right) / np.minimum(left - 2 * mid + right, -1e-12)
        cents = 1200 * np.log2(bins * sr / size / 440)
        votes.extend(np.exp(2j * np.pi * cents / 100))
        weights.extend(spec[peaks] / np.sqrt(bins))
    if not votes:
        return None
    center = np.average(votes, weights=weights)
    return float(np.angle(center) * 100 / (2 * np.pi)) if abs(center) >= .7 else None


def tuning_compensation_cents(source_wav, reference_wav):
    source = measure_tuning_offset_cents(source_wav)
    reference = measure_tuning_offset_cents(reference_wav)
    if source is None or reference is None:
        raise ValueError("Tuning cannot be verified for these clips")
    delta = (reference - source + 50) % 100 - 50
    return 0.0 if abs(delta) <= 3 else delta
