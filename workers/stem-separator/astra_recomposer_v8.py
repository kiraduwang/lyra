"""Lyra V8 — Astra Symbolic Recomposer & Hybrid Real-Instrument Arranger (0 CU).

Takes any dissected `SongBlueprintV8` (from `song_dissector_v8.py`) + creative
brief and recomposes an original, playable, physically articulated multi-track
arrangement + validated `SessionGraph` + hybrid render plan:
  - Real instrument physics (via `articulation_physics_v8.py`) — zero robotic MIDI slop
  - Enforced macro-dynamic arc (Intro / Verse / Breakdown carve -> Chorus / Climax lift)
  - Cleanroom guarantee: uses ONLY structural/harmonic/groove abstractions, NEVER
    reference audio samples or copied melodies.
"""
from __future__ import annotations

import json
import math
from dataclasses import asdict
from typing import Any

import numpy as np

import articulation_physics_v8 as phys
import session_graph as sg


# Diatonic minor & major chord voicings anchored on E (MIDI pitches around E2..E4)
_MINOR_VOICINGS: dict[str, tuple[int, list[int]]] = {
    "i":    (40, [52, 55, 59, 64]),  # Em (E2 bass, E3-G3-B3-E4 guitar)
    "bVI":  (36, [48, 52, 55, 60]),  # C
    "bVII": (38, [50, 54, 57, 62]),  # D
    "iv":   (45, [57, 60, 64, 69]),  # Am
    "V7":   (47, [59, 63, 66, 69]),  # B7
    "bIII": (43, [55, 59, 62, 67]),  # G
}

_MAJOR_VOICINGS: dict[str, tuple[int, list[int]]] = {
    "I":    (40, [52, 56, 59, 64]),  # E major (E2 bass, E3-G#3-B3-E4)
    "IV":   (45, [57, 61, 64, 69]),  # A major
    "V7":   (47, [59, 63, 66, 69]),  # B7
    "vi":   (37, [49, 52, 56, 61]),  # C# minor
    "ii":   (42, [54, 57, 61, 66]),  # F# minor
    "iii":  (44, [56, 59, 63, 68]),  # G# minor
}

_SECTION_DYNAMIC_PROFILE: dict[str, dict[str, Any]] = {
    "Intro":     {"gain_db": -3.5, "density": 0.45, "width_scale": 0.75, "choir_active": True,  "bass_active": False, "choked_ratio": 0.3},
    "Verse":     {"gain_db": -1.5, "density": 0.72, "width_scale": 0.90, "choir_active": True,  "bass_active": True,  "choked_ratio": 0.6},
    "Breakdown": {"gain_db": -4.5, "density": 0.35, "width_scale": 0.65, "choir_active": True,  "bass_active": False, "choked_ratio": 0.2},
    "Chorus":    {"gain_db":  1.5, "density": 0.95, "width_scale": 1.15, "choir_active": True,  "bass_active": True,  "choked_ratio": 0.75},
    "Climax":    {"gain_db":  2.5, "density": 1.00, "width_scale": 1.25, "choir_active": True,  "bass_active": True,  "choked_ratio": 0.8},
    "Outro":     {"gain_db": -3.0, "density": 0.40, "width_scale": 0.80, "choir_active": True,  "bass_active": True,  "choked_ratio": 0.2},
    "Main_Loop": {"gain_db":  0.0, "density": 0.85, "width_scale": 1.00, "choir_active": True,  "bass_active": True,  "choked_ratio": 0.65},
}

_NOTE_OFFSETS: dict[str, int] = {
    "E": 0, "F": 1, "F#": 2, "Gb": 2, "G": 3, "G#": 4, "Ab": 4, "A": 5,
    "A#": 6, "Bb": 6, "B": 7, "C": -4, "C#": -3, "Db": -3, "D": -2, "D#": -1, "Eb": -1,
}


def _parse_key(target_key: str) -> tuple[int, str]:
    """Parse validated `(transpose_from_e, mode)` for all 24 major/minor keys."""
    parts = (target_key or "").strip().split()
    if not parts or parts[0] not in _NOTE_OFFSETS:
        raise ValueError(f"Unsupported or malformed key: {target_key!r}")
    tonic_offset = _NOTE_OFFSETS[parts[0]]
    mode_tok = parts[1].lower() if len(parts) >= 2 else "minor"
    if mode_tok in ("minor", "min", "m"):
        return tonic_offset, "minor"
    if mode_tok in ("major", "maj"):
        return tonic_offset, "major"
    raise ValueError(f"Unsupported key mode: {target_key!r}")


def _original_progression_for_section(label: str, bars: int, mode: str = "minor") -> list[str]:
    """Compose an original Roman-numeral chord cycle respecting hit tension arcs (never copying ref melody)."""
    if mode == "major":
        templates = {
            "Intro":     ["I", "I", "vi", "V7"],
            "Verse":     ["I", "vi", "IV", "V7", "ii", "V7"],
            "Breakdown": ["vi", "IV", "I", "V7"],
            "Chorus":    ["I", "V7", "vi", "IV", "ii", "V7"],
            "Climax":    ["I", "IV", "vi", "V7", "I", "IV", "ii", "V7"],
            "Outro":     ["I", "IV", "V7", "I"],
            "Main_Loop": ["I", "V7", "vi", "IV", "ii", "V7"],
        }
    else:
        templates = {
            "Intro":     ["i", "i", "bVI", "V7"],
            "Verse":     ["i", "i", "bIII", "bVII", "bVI", "V7"],
            "Breakdown": ["i", "bVI", "iv", "V7"],
            "Chorus":    ["i", "bVI", "bIII", "bVII", "iv", "V7"],
            "Climax":    ["i", "bVI", "bVII", "V7", "i", "bVI", "iv", "V7"],
            "Outro":     ["i", "bVI", "V7", "i"],
            "Main_Loop": ["i", "i", "bIII", "bVII", "bVI", "V7"],
        }
    cycle = templates.get(label, templates["Verse"])
    return [cycle[i % len(cycle)] for i in range(max(1, bars))]


def _meter_event_offsets(meter: str, bar_qbeats: float, density: float) -> tuple[list[float], list[float]]:
    """Return `(bass_offsets, strum_offsets)` in quarter-note beats strictly inside `[0, bar_qbeats)`."""
    if meter == "6/8":
        # Compound duple: dotted-quarter accents at 0.0 and 1.5 quarter-beats
        bass = [0.0, 1.5]
        strums = [0.5, 1.0, 2.0, 2.5] if density >= 0.7 else [0.5, 2.0]
    elif meter == "3/4":
        bass = [0.0, 2.0]
        strums = [1.0, 2.0, 2.5] if density >= 0.7 else [1.0, 2.0]
    elif meter == "2/4":
        bass = [0.0, 1.0]
        strums = [0.5, 1.0, 1.5] if density >= 0.7 else [0.5, 1.5]
    elif meter == "4/4":
        bass = [0.0, 2.0]  # beat 1 root, beat 3 fifth
        strums = [1.0, 2.0, 3.0, 3.5] if density >= 0.7 else [1.0, 3.0]
    else:
        # Odd/compound meters (e.g. 5/8 = 2.5 qbeats, 7/8 = 3.5 qbeats)
        half = round(bar_qbeats * 0.5, 4)
        bass = [0.0, half] if bar_qbeats >= 1.5 else [0.0]
        step = max(0.5, bar_qbeats / 4.0)
        strums = [round(k * step, 4) for k in range(1, int(math.floor(bar_qbeats / step))) if k * step < bar_qbeats - 0.05]
        if not strums:
            strums = [round(bar_qbeats * 0.5, 4)]
    return bass, strums


def recompose_from_blueprint(
    blueprint: dict[str, Any],
    *,
    title: str = "Lyra V8 Original",
    genre_lane: str = "opera-belico",
    target_key: str | None = None,
    target_bpm: float | None = None,
    target_meter: str | None = None,
    total_bars: int | None = None,
    seed: int = 20261219,
) -> dict[str, Any]:
    """Recompose a full, physically articulated, cleanroom original song from a dissected V8 blueprint."""
    if not blueprint.get("cleanroom_no_audio_samples"):
        raise ValueError("Blueprint must certify cleanroom_no_audio_samples=True")

    grid = blueprint.get("grid", {})
    bpm = float(target_bpm if target_bpm is not None else (grid.get("active_bpm") or 120.0))
    meter = str(target_meter if target_meter is not None else (grid.get("active_meter") or "3/4"))
    key_name = str(target_key or blueprint.get("key_estimate", {}).get("key") or "E Minor")
    if not math.isfinite(bpm) or bpm <= 0:
        raise ValueError(f"Invalid target_bpm: {bpm!r}")

    num, den = sg.parse_timesignature(meter)
    bar_qbeats = num * (4.0 / den)
    beat_sec = 60.0 / bpm
    transpose, mode = _parse_key(key_name)
    voicing_map = _MAJOR_VOICINGS if mode == "major" else _MINOR_VOICINGS

    # Build a full contrasting arrangement if the reference was a short excerpt (<16 bars)
    ref_sections = blueprint.get("sections") or []
    ref_total_bars = sum(int(s["bars"]) for s in ref_sections)
    if total_bars is None and ref_total_bars < 16:
        sections = [
            {"label": "Intro",     "start_bar": 0,  "end_bar": 4,  "bars": 4},
            {"label": "Verse",     "start_bar": 4,  "end_bar": 12, "bars": 8},
            {"label": "Chorus",    "start_bar": 12, "end_bar": 20, "bars": 8},
            {"label": "Breakdown", "start_bar": 20, "end_bar": 24, "bars": 4},
            {"label": "Climax",    "start_bar": 24, "end_bar": 32, "bars": 8},
            {"label": "Outro",     "start_bar": 32, "end_bar": 36, "bars": 4},
        ]
    else:
        sections = [
            {"label": s["label"], "start_bar": int(s["start_bar"]), "end_bar": int(s["end_bar"]), "bars": int(s["bars"])}
            for s in ref_sections
        ] or [{"label": "Main_Loop", "start_bar": 0, "end_bar": total_bars or 16, "bars": total_bars or 16}]

    song_bars = max(int(s["end_bar"]) for s in sections)
    total_qbeats = int(math.ceil(song_bars * bar_qbeats)) + 2

    # 1. Shared correlated ensemble pulse curve (quarter-beat grid, supports fractional meters like 5/8, 7/8)
    ensemble_curve = phys.generate_ensemble_pulse_curve(total_qbeats, bpm, rubato_ms=5.5, drift_ms=3.5, seed=seed)
    idx_grid = np.arange(len(ensemble_curve), dtype=np.float64)
    bar_anchors_sec = [
        round(float(np.interp(b * bar_qbeats, idx_grid, ensemble_curve)), 5)
        for b in range(song_bars + 1)
    ]

    # 2. Generate physically articulated instrument tracks
    bass_roots: list[int] = []
    bass_beats: list[float] = []
    guitar_notes: list[dict[str, Any]] = []
    choir_raw: list[dict[str, Any]] = []
    section_plan: list[dict[str, Any]] = []

    for s_idx, sec in enumerate(sections):
        lbl = sec["label"]
        prof = _SECTION_DYNAMIC_PROFILE.get(lbl, _SECTION_DYNAMIC_PROFILE["Verse"])
        prog = _original_progression_for_section(lbl, sec["bars"], mode=mode)
        section_plan.append({
            **sec,
            "chords": prog,
            "target_gain_db": prof["gain_db"],
            "target_density": prof["density"],
            "target_width_scale": prof["width_scale"],
        })

        bass_offs, strum_offs = _meter_event_offsets(meter, bar_qbeats, prof["density"])
        for local_b, roman in enumerate(prog):
            bar_idx = sec["start_bar"] + local_b
            root_base, gtr_base = voicing_map[roman]
            root_p = root_base + transpose
            gtr_p = [p + transpose for p in gtr_base]
            bar_beat0 = float(bar_idx * bar_qbeats)

            # Bass: meter-specific root + fifth movement strictly inside bar
            if prof["bass_active"]:
                for bi, boff in enumerate(bass_offs):
                    bass_beats.append(bar_beat0 + boff)
                    bass_roots.append(root_p if bi == 0 else root_p + 7)

            # Rhythm guitar: physically staggered downstroke & choked rasgueo upstrokes strictly inside bar
            strum_beats = [bar_beat0 + soff for soff in strum_offs]
            gtr_times = phys.apply_role_pocket_timing(
                np.array(strum_beats, dtype=np.float64), ensemble_curve, "rhythm_guitar", seed=seed + bar_idx
            )
            for k, t_on in enumerate(gtr_times):
                is_up = (k % 2 == 1)
                is_choked = is_up and (prof["choked_ratio"] >= 0.5)
                vel = int(round(78 + 26 * prof["density"]))
                notes = phys.articulate_guitar_strum(
                    gtr_p, float(t_on), beat_sec,
                    direction="up" if is_up else "down",
                    choked=is_choked,
                    base_velocity=vel,
                )
                guitar_notes.extend(asdict(n) for n in notes)

            # Choir / Brass ensemble: sustained harmonic pad with breath phrasing
            if prof["choir_active"] and (lbl != "Verse" or local_b % 2 == 1):
                c_time = float(phys.apply_role_pocket_timing(
                    np.array([bar_beat0], dtype=np.float64), ensemble_curve, "choir", seed=seed + 100 + bar_idx
                )[0])
                dur_bar = max(0.3, float(bar_anchors_sec[bar_idx + 1] - bar_anchors_sec[bar_idx]) - 0.08)
                choir_pitch = gtr_p[-1] + (12 if lbl == "Climax" else 0)
                choir_raw.append({
                    "pitch": int(choir_pitch),
                    "start_sec": round(c_time, 5),
                    "duration_sec": round(dur_bar, 5),
                    "velocity": int(round(72 + 32 * prof["density"])),
                    "articulation": "operatic_sustain" if lbl in ("Chorus", "Climax") else "baritone_chant",
                })

    bass_times = phys.apply_role_pocket_timing(
        np.array(bass_beats, dtype=np.float64), ensemble_curve, "bass", seed=seed + 1
    )
    bass_notes = [
        asdict(n) for n in phys.articulate_bass_line(bass_roots, bass_times.tolist(), beat_sec, style="tololoche_slap")
    ]
    choir_notes, choir_cc11 = phys.articulate_breath_phrase(choir_raw, breath_gap_sec=0.075)

    # 3. Canonical V7/V8 SessionGraph (locked at hook_forge until human approves Record Finisher)
    song_slug = "".join(c if c.isalnum() or c in "_-" else "_" for c in title).strip("_") or "lyra_v8_song"
    graph = sg.SessionGraph(
        song_id=song_slug,
        genre_lane=genre_lane,
        nominal_bpm=round(bpm, 3),
        timesignature=meter,
        keyscale=key_name,
        stage="hook_forge",
        hook_approved_by_human=False,
        timing_owner="performance_transfer",
        bar_anchors_sec=bar_anchors_sec,
        performance_branch="rearticulate",
    )
    graph.validate()

    # 4. Hybrid Real-Instrument Execution Plan (dry skeleton -> ACE-Step cover/lego -> REAPER)
    result = {
        "schema_version": "lyra_v8_recomposition_1.0",
        "title": title,
        "cleanroom_no_audio_samples": True,
        "reference_blueprint_sha256": blueprint.get("source_sha256"),
        "session_graph": graph.to_dict(),
        "sections": section_plan,
        "ensemble_pulse_summary": {
            "total_bars": song_bars,
            "bpm": round(bpm, 3),
            "meter": meter,
            "role_pocket_ms": {
                "bass": phys.ROLE_POCKET_MS["bass"],
                "rhythm_guitar": phys.ROLE_POCKET_MS["rhythm_guitar"],
                "choir": phys.ROLE_POCKET_MS["choir"],
            },
        },
        "tracks": {
            "bass": {"renderer": "sfz_dry_tololoche_or_contrabass", "note_count": len(bass_notes), "notes": bass_notes},
            "rhythm_guitar": {"renderer": "sfz_dry_12str_armonia", "note_count": len(guitar_notes), "notes": guitar_notes},
            "choir_brass": {
                "renderer": "ace_step_xl_lego_plus_sfz_guide",
                "note_count": len(choir_notes),
                "notes": choir_notes,
                "cc11_expression": choir_cc11,
            },
        },
        "hybrid_render_pipeline": [
            {"stage": 1, "engine": "local_sfz_reaper", "cost_cu": 0.0, "purpose": "Render dry physically articulated bass + guitar skeleton locked to bar_anchors_sec"},
            {"stage": 2, "engine": "colab_l4_ace_step_xl_cover_lego", "requires_approval": True, "purpose": "Condition organic choir/brass & room cohesion on dry human-articulated skeleton"},
            {"stage": 3, "engine": "local_reaper_record_finisher", "requires_hook_approval": True, "purpose": "Mix dry acoustic transients + neural glue, <140 Hz mono lock, -1.2 dBTP master"},
        ],
    }
    json.dumps(result, allow_nan=False)
    return result
