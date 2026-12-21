"""Lyra's Soul — Unified Producer-Video SOP & Ripped-Stem Lead-Sheet Engine.

Core Flow: Lyra's Soul -> Composes song with soul -> Edits with audio tokens.

Solves the "dead prompt / Potemkin integration" gap by:
  1. Loading the structured role-routed Lyra's Soul (`lyras_soul.json`) plus
     any local treatises (`composer_brain.md`, `composer_treatise.md`, `producer.md`)
     directly into Astra Call 1 and Call 2 prompts.
  2. Extracting a beat-synchronous bar-by-bar harmonic lead sheet (chord, active pitch
     classes, energy dB, and dominant frequency register) from the reference track and
     every ripped/fused audio stem so Astra has symbolic X-ray vision into the audio.
  3. Running an executable pre-render Composer Brain Verifier (`verify_astra_composition`)
     on Astra's `hybrid_mix_plan.json` to catch strong-beat chord clashes, out-of-range
     notes, flat robotic velocities, parallel-only voice leading, missing pre-drop
     subtraction, and vocal-gate violations BEFORE REAPER renders—producing a surgical
     bar-level repair prompt if any hard law fails.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

PITCH_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
_CHORD_TEMPLATES: list[tuple[str, tuple[int, ...]]] = [
    ("", (0, 4, 7)),          # Major triad
    ("m", (0, 3, 7)),         # Minor triad
    ("dim", (0, 3, 6)),       # Diminished
    ("sus4", (0, 5, 7)),      # Sus4
    ("5", (0, 7)),            # Power chord
]


def _safe_read_text(path: Path, max_chars: int = 3500) -> str:
    if not path.is_file():
        return ""
    txt = path.read_text(encoding="utf-8", errors="replace").strip()
    if len(txt) > max_chars:
        return txt[:max_chars].rstrip() + "\n...[truncated for token discipline]"
    return txt


def load_lyras_soul(repo_root: Path) -> dict[str, Any]:
    """Load unified Lyra's Soul + any local producer/composer treatises on disk."""
    worker_dir = repo_root / "workers" / "stem-separator"
    brain_json = worker_dir / "lyras_soul.json"
    if brain_json.is_file():
        brain = json.loads(brain_json.read_text(encoding="utf-8"))
    else:
        brain = {
            "version": "2.0.0-fallback",
            "role_routing": {},
            "producer_video_daw_sops": [],
            "verifier_thresholds": {
                "max_strong_beat_clash_ratio": 0.22,
                "min_contrary_motion_ratio": 0.30,
                "min_velocity_std": 4.0,
                "max_identical_consecutive_vel_ratio": 0.80,
                "require_pre_drop_contrast": True,
            },
        }

    loaded_sources: list[str] = []
    if brain_json.is_file():
        loaded_sources.append(str(brain_json.relative_to(repo_root)))

    extra_docs: dict[str, str] = {}
    doc_candidates = [
        ("producer_md", repo_root / "crates" / "lyra-composer" / "src" / "producer.md"),
        ("composer_brain_md", repo_root / "composer_brain.md"),
        ("composer_brain_docs", repo_root / "docs" / "composer_brain.md"),
        ("composer_treatise_md", repo_root / "composer_treatise.md"),
        ("composer_treatise_worker", worker_dir / "composer_treatise.md"),
        ("producer_videos_md", repo_root / "exports" / "references" / "producer_videos.md"),
    ]
    for label, p in doc_candidates:
        excerpt = _safe_read_text(p, max_chars=2200)
        if excerpt:
            extra_docs[label] = excerpt
            loaded_sources.append(str(p.relative_to(repo_root)))

    brain["loaded_sources"] = loaded_sources
    brain["local_treatise_excerpts"] = extra_docs
    return brain


def _detect_bar_chord(chroma_12: np.ndarray) -> tuple[str, list[int], float]:
    """Match a normalized 12-bin chroma vector to the cleanest chord label & pitch classes."""
    total = float(np.sum(chroma_12))
    if total <= 1e-9:
        return ("N", [], 0.0)
    vec = chroma_12 / (float(np.linalg.norm(chroma_12)) + 1e-12)
    best_score = -1.0
    best_name = "N"
    best_pcs: list[int] = []
    for root in range(12):
        for suffix, intervals in _CHORD_TEMPLATES:
            tmpl = np.zeros(12, dtype=np.float64)
            for idx, iv in enumerate(intervals):
                tmpl[(root + iv) % 12] = 1.25 if idx == 0 else 1.0
            tmpl /= float(np.linalg.norm(tmpl)) + 1e-12
            score = float(np.dot(vec, tmpl))
            if suffix == "5":
                score -= 0.04
            if score > best_score:
                best_score = score
                best_name = f"{PITCH_NAMES[root]}{suffix}"
                best_pcs = sorted({(root + iv) % 12 for iv in intervals})
    return (best_name, best_pcs, round(max(0.0, best_score), 3))


def _dominant_register(mag: np.ndarray, freqs: np.ndarray) -> str:
    """Classify dominant spectral register so Astra avoids crowding active stems."""
    p = mag * mag
    sub = float(np.sum(p[(freqs >= 30.0) & (freqs < 140.0)]))
    low_mid = float(np.sum(p[(freqs >= 140.0) & (freqs < 450.0)]))
    mid = float(np.sum(p[(freqs >= 450.0) & (freqs < 1800.0)]))
    high = float(np.sum(p[(freqs >= 1800.0) & (freqs <= 8000.0)]))
    buckets = {"sub": sub, "low_mid": low_mid, "mid": mid, "high": high}
    best_k = max(buckets, key=lambda k: buckets[k])
    return best_k if buckets[best_k] > 1e-12 else "silent"


def extract_bar_harmonic_map(
    wav_path: Path,
    bpm: float,
    max_bars: int = 64,
    silence_db: float = -48.0,
) -> dict[str, Any]:
    """Compute beat-synchronous bar-by-bar chords, active pitch classes, energy, and register."""
    data, sr = sf.read(str(wav_path), dtype="float32", always_2d=True)
    mono = (
        0.5 * (data[:, 0].astype(np.float64) + data[:, 1].astype(np.float64))
        if data.shape[1] >= 2
        else data[:, 0].astype(np.float64)
    )
    bar_secs = 240.0 / max(40.0, float(bpm))
    total_bars = min(max_bars, max(1, int(math.ceil((len(mono) / float(max(1, sr))) / bar_secs))))

    win = 4096
    hop = 2048
    hann = np.hanning(win)
    freqs = np.fft.rfftfreq(win, 1.0 / max(1, sr))
    chroma_mask = (freqs >= 65.0) & (freqs <= 2600.0)
    chroma_freqs = freqs[chroma_mask]
    midi_vals = 69.0 + 12.0 * np.log2(np.maximum(chroma_freqs, 1.0) / 440.0)
    pcs = np.mod(np.round(midi_vals).astype(int), 12)

    bars_out: list[dict[str, Any]] = []
    for b in range(total_bars):
        s0 = round(b * bar_secs * sr)
        s1 = min(len(mono), round((b + 1) * bar_secs * sr))
        if s1 <= s0 + 64:
            bars_out.append({"bar": b, "active": False, "rms_db": -90.0, "chord": "N", "pcs": [], "register": "silent"})
            continue
        seg = mono[s0:s1]
        rms_db = round(20.0 * math.log10(float(np.sqrt(np.mean(seg * seg) + 1e-12))), 2)
        if rms_db < silence_db:
            bars_out.append({"bar": b, "active": False, "rms_db": rms_db, "chord": "N", "pcs": [], "register": "silent"})
            continue

        chroma = np.zeros(12, dtype=np.float64)
        spec_acc = np.zeros(len(freqs), dtype=np.float64)
        n_frames = 0
        if len(seg) < win:
            padded = np.zeros(win, dtype=np.float64)
            padded[: len(seg)] = seg
            mag = np.abs(np.fft.rfft(padded * hann))
            np.add.at(chroma, pcs, mag[chroma_mask] ** 2)
            spec_acc += mag
            n_frames = 1
        else:
            for pos in range(0, len(seg) - win + 1, hop):
                mag = np.abs(np.fft.rfft(seg[pos : pos + win] * hann))
                np.add.at(chroma, pcs, mag[chroma_mask] ** 2)
                spec_acc += mag
                n_frames += 1

        chord_label, chord_pcs, conf = _detect_bar_chord(chroma)
        reg = _dominant_register(spec_acc / max(1, n_frames), freqs)
        max_c = float(np.max(chroma)) if np.max(chroma) > 0 else 1.0
        strong_pcs = sorted(int(i) for i in range(12) if chroma[i] >= 0.25 * max_c)
        bars_out.append(
            {
                "bar": b,
                "active": True,
                "rms_db": rms_db,
                "chord": chord_label,
                "confidence": conf,
                "pcs": chord_pcs,
                "strong_pcs": strong_pcs,
                "register": reg,
            }
        )

    active_bars = [x["bar"] for x in bars_out if x["active"]]
    return {
        "source": wav_path.name,
        "bpm": round(float(bpm), 2),
        "total_bars": total_bars,
        "active_bar_count": len(active_bars),
        "first_active_bar": active_bars[0] if active_bars else None,
        "last_active_bar": active_bars[-1] if active_bars else None,
        "bars": bars_out,
    }


def _compact_chord_timeline(bars: list[dict[str, Any]], max_items: int = 48) -> str:
    """Format bar-by-bar chords into compact run-length spans, e.g. 'b0-3:Dm(mid), b4-7:Gm(high)'."""
    if not bars:
        return "none"
    spans: list[tuple[int, int, str, str]] = []
    for item in bars[:max_items]:
        b = int(item["bar"])
        chord = str(item.get("chord", "N")) if item.get("active") else "-"
        reg = str(item.get("register", "silent"))
        if spans and spans[-1][2] == chord and spans[-1][3] == reg and spans[-1][1] == b - 1:
            spans[-1] = (spans[-1][0], b, chord, reg)
        else:
            spans.append((b, b, chord, reg))
    parts = []
    for s, e, chord, reg in spans:
        tag = f"b{s}" if s == e else f"b{s}-{e}"
        parts.append(f"{tag}:{chord}" if chord == "-" else f"{tag}:{chord}({reg})")
    return ", ".join(parts)


def build_soul_dossier(
    repo_root: Path,
    theory: dict[str, Any],
    stem_wavs: dict[str, Path],
    bpm: float,
    vocal_rule: str = "",
    ripped_vocals_only: bool = False,
    taste_ledger_path: Path | None = None,
) -> dict[str, Any]:
    """Assemble the complete runtime dossier (Lyra's Soul + Producer SOPs + Bar Lead Sheets)."""
    import taste_ledger

    ledger = taste_ledger_path or Path(repo_root) / "exports" / "taste_ledger.jsonl"
    brain = load_lyras_soul(repo_root)
    max_bars = max(8, int(theory.get("bars", 48)))
    stem_maps: dict[str, dict[str, Any]] = {}
    for name, wav_p in stem_wavs.items():
        if Path(wav_p).is_file():
            try:
                stem_maps[name] = extract_bar_harmonic_map(Path(wav_p), bpm=bpm, max_bars=max_bars)
            except Exception as exc:
                stem_maps[name] = {"source": Path(wav_p).name, "error": str(exc), "bars": []}

    return {
        "brain_version": brain.get("version", "2.0.0"),
        "loaded_sources": brain.get("loaded_sources", []),
        "role_routing": brain.get("role_routing", {}),
        "producer_video_daw_sops": brain.get("producer_video_daw_sops", []),
        "verifier_thresholds": brain.get("verifier_thresholds", {}),
        "local_treatise_excerpts": brain.get("local_treatise_excerpts", {}),
        "song_grid": {
            "key": theory.get("key", "D minor"),
            "bpm": round(float(bpm), 2),
            "bars": max_bars,
            "intro_end_bar": int(theory.get("intro_end_bar", 2)),
            "pre_drop_bar": float(theory.get("pre_drop_bar", 6.5)),
            "chorus_bar": int(theory.get("chorus_bar", 7)),
            "climax_bar": int(theory.get("climax_bar", 14)),
            "reference_summary": theory.get("reference_summary", ""),
        },
        "vocal_rule": vocal_rule,
        "ripped_vocals_only": bool(ripped_vocals_only),
        "stem_harmonic_maps": stem_maps,
        "taste_memory": taste_ledger.summarize_taste_profile(ledger),
    }


def _taste_lines(dossier):
    profile = dossier.get("taste_memory") or {}
    if not (profile.get("approved_count", 0) or profile.get("rejected_count", 0)):
        return []
    lines = ["[ACTIVE TASTE MEMORY & ANTI-SLOP GUARDRAILS]"]
    for label, field in (("Preferred traits", "preferred_tags"), ("Preferred keys", "preferred_keys")):
        if profile.get(field):
            lines.append(f"{label}: " + ", ".join(profile[field]))
    lines.extend("Mandatory: " + rule for rule in profile.get("avoid_rules", []))
    return lines


def format_call1_soul_prompt(dossier: dict[str, Any]) -> str:
    """Compact, role-routed Lyra's Soul + Producer SOP block injected into Astra Call 1."""
    lines = [
        f"=== LYRA'S SOUL v{dossier['brain_version']} (LOADED FROM: {', '.join(dossier.get('loaded_sources') or ['built-in'])}) ==="
    ]
    for role_name in ("macro_form_and_pacing", "harmony_and_modulation", "sample_flip_and_pocket"):
        role = dossier.get("role_routing", {}).get(role_name)
        if not role:
            continue
        owners = ", ".join(role.get("owners", []))
        lines.append(f"[{role_name.upper()} | Owners: {owners}]")
        for law in role.get("laws", []):
            lines.append(f"  - {law}")
    sops = dossier.get("producer_video_daw_sops", [])
    if sops:
        lines.append("[PRODUCER-VIDEO DAW SOPs (MANDATORY)]")
        for sop in sops:
            lines.append(f"  - {sop['id']} ({sop['source_tradition']}): {sop['procedure']}")
    if dossier.get("ripped_vocals_only"):
        lines.append("[HARD CODE GATE] --ripped-vocals-only IS ACTIVE: ACE caption MUST be strictly instrumental; lyrics MUST be empty string.")
    return "\n".join(lines + _taste_lines(dossier))


def format_call2_soul_prompt(dossier: dict[str, Any]) -> str:
    """Full role-routed Lyra's Soul + Producer SOPs + Per-Bar Ripped-Stem Lead Sheet for Astra Call 2."""
    lines = [
        f"=== ACTIVE LYRA'S SOUL v{dossier['brain_version']} (SOURCES: {', '.join(dossier.get('loaded_sources') or ['built-in'])}) ==="
    ]
    for role_name, role in (dossier.get("role_routing") or {}).items():
        owners = ", ".join(role.get("owners", []))
        lines.append(f"[{role_name.upper()} | Owners: {owners}]")
        for law in role.get("laws", []):
            lines.append(f"  - {law}")

    sops = dossier.get("producer_video_daw_sops", [])
    if sops:
        lines.append("\n=== PRODUCER-VIDEO DAW SOPs ===")
        for sop in sops:
            lines.append(f"  - {sop['id']}: {sop['procedure']}")

    excerpts = dossier.get("local_treatise_excerpts") or {}
    if excerpts:
        lines.append("\n=== LOCAL REPO TREATISE EXCERPTS ===")
        for name, txt in excerpts.items():
            lines.append(f"--- {name} ---")
            lines.append(txt[:1200])

    maps = dossier.get("stem_harmonic_maps") or {}
    if maps:
        lines.append("\n=== BAR-BY-BAR HARMONIC LEAD SHEET OF ACTIVE STEMS (OBEY THESE CHORDS & REGISTERS) ===")
        for stem_name, smap in maps.items():
            if smap.get("bars"):
                timeline = _compact_chord_timeline(smap["bars"])
                lines.append(f"  * {stem_name} (active bars={smap.get('active_bar_count', 0)}): {timeline}")

    thr = dossier.get("verifier_thresholds") or {}
    lines.append(
        "\n=== AUTOMATED PRE-RENDER VERIFIER CONTRACT (YOUR JSON WILL BE CHECKED BEFORE RENDERING) ===\n"
        f"  1. Strong-beat harmonic clash vs active ripped stems <= {float(thr.get('max_strong_beat_clash_ratio', 0.22)):.0%}.\n"
        f"  2. Contrary/oblique motion between highest melodic track and bass/cello >= {float(thr.get('min_contrary_motion_ratio', 0.30)):.0%}.\n"
        f"  3. Acoustic velocity humanization: std >= {float(thr.get('min_velocity_std', 4.0)):.1f} and identical consecutive velocities <= {float(thr.get('max_identical_consecutive_vel_ratio', 0.80)):.0%}.\n"
        "  4. All MIDI pitches inside playable acoustic ranges; pre-drop contrast present before chorus_bar.\n"
        "  5. Zero unmuted ACE Vocals when --ripped-vocals-only is enabled."
    )
    return "\n".join(lines + _taste_lines(dossier))


def _measure_contrary_motion(upper_notes: list[dict[str, Any]], lower_notes: list[dict[str, Any]]) -> tuple[float, int]:
    """Compute fraction of aligned note transitions moving in contrary/oblique motion."""
    if len(upper_notes) < 2 or len(lower_notes) < 2:
        return (1.0, 0)
    up = sorted(upper_notes, key=lambda n: float(n["step"]))
    lo = sorted(lower_notes, key=lambda n: float(n["step"]))

    up_by_beat: dict[int, int] = {}
    for n in up:
        up_by_beat[int(round(float(n["step"]) / 4.0))] = int(n["pitch"])
    lo_by_beat: dict[int, int] = {}
    for n in lo:
        lo_by_beat[int(round(float(n["step"]) / 4.0))] = int(n["pitch"])

    shared = sorted(set(up_by_beat.keys()) & set(lo_by_beat.keys()))
    if len(shared) < 2:
        return (1.0, 0)
    contrary_or_oblique = 0
    total_moves = 0
    for i in range(1, len(shared)):
        du = up_by_beat[shared[i]] - up_by_beat[shared[i - 1]]
        dl = lo_by_beat[shared[i]] - lo_by_beat[shared[i - 1]]
        if du == 0 and dl == 0:
            continue
        total_moves += 1
        if du * dl <= 0:
            contrary_or_oblique += 1
    if total_moves == 0:
        return (1.0, 0)
    return (contrary_or_oblique / float(total_moves), total_moves)


def detect_stem_masking_collisions(stem_wavs, band_hz=(1000, 4000)):
    import soundfile as sf
    from itertools import combinations
    from scipy import signal
    levels = {}
    for name, wav in stem_wavs.items():
        x, sr = sf.read(wav, always_2d=True)
        y = signal.sosfiltfilt(signal.butter(4, band_hz, "bandpass", fs=sr, output="sos"), x.mean(axis=1))
        hop = sr//10
        frames = y[:len(y)//hop*hop].reshape(-1, hop)
        levels[name] = 10*np.log10(1e-15+np.mean(frames**2, axis=1))
    result = []
    for a, b in combinations(levels, 2):
        n = min(len(levels[a]), len(levels[b]))
        x, y = levels[a][:n], levels[b][:n]
        hits = np.flatnonzero((np.minimum(x,y)>-40) & (abs(x-y)<6))
        if len(hits):
            result.append(dict(masking=[a,b], seconds=len(hits)/10, first_sec=float(hits[0])/10,
                               advice="Try a Mid pocket or pass the lead between voices"))
    return result


def require_verified_midi(report):
    if not report.get("passed"):
        report["hard_failure"] = "soul_repair_exhausted_unverified_midi"
    return report


def verify_soul_composition(
    mix_plan: dict[str, Any],
    dossier: dict[str, Any],
    instrument_ranges: dict[str, tuple[int, int]] | None = None,
) -> dict[str, Any]:
    """Executable Lyra's Soul Verifier run BEFORE rendering (catches 0-coverage, sustained clashes, range, dynamics, contrary motion)."""
    thr = dossier.get("verifier_thresholds") or {}
    max_clash_ratio = float(thr.get("max_strong_beat_clash_ratio", 0.15))
    min_contrary = float(thr.get("min_contrary_motion_ratio", 0.35))
    min_vel_std = float(thr.get("min_velocity_std", 4.0))
    max_ident_vel = float(thr.get("max_identical_consecutive_vel_ratio", 0.80))
    require_cov = bool(thr.get("require_harmonic_coverage", True))

    violations: list[dict[str, Any]] = []
    warnings: list[str] = []

    tracks_cfg = mix_plan.get("tracks") or {}
    midi_tracks = [t for t in (mix_plan.get("midi_tracks") or []) if isinstance(t, dict) and (t.get("notes") or [])]
    stem_maps = dossier.get("stem_harmonic_maps") or {}
    grid = dossier.get("song_grid") or {}
    chorus_bar = int(grid.get("chorus_bar", 7))

    if dossier.get("ripped_vocals_only"):
        vox_cfg = tracks_cfg.get("Vocals")
        if isinstance(vox_cfg, dict) and float(vox_cfg.get("gain_db", 0.0)) > -40.0:
            violations.append(
                {
                    "law": "hard_vocal_gate",
                    "severity": "error",
                    "detail": f"tracks['Vocals']['gain_db'] is {vox_cfg.get('gain_db')} dB while --ripped-vocals-only is active (must be <= -60 dB or omitted).",
                }
            )

    bar_stem_chords: dict[int, list[tuple[str, str, set[int]]]] = {}
    harmonic_stem_names: list[str] = []
    for sname, smap in stem_maps.items():
        if any(tok in sname.lower() for tok in ("drum", "timpani", "transition")):
            continue
        has_any_bar = False
        for binfo in smap.get("bars") or []:
            if not binfo.get("active"):
                continue
            b = int(binfo["bar"])
            chord_pcs = set(binfo.get("pcs") or [])
            if not chord_pcs:
                chord_pcs = set(binfo.get("strong_pcs") or [])
            if chord_pcs:
                has_any_bar = True
                bar_stem_chords.setdefault(b, []).append((sname, str(binfo.get("chord", "?")), chord_pcs))
        if has_any_bar:
            harmonic_stem_names.append(sname)

    strong_beat_total = 0
    strong_beat_clashes = 0
    clash_examples: list[str] = []
    track_stats: dict[str, Any] = {}
    pitched_midi_count = 0

    for trk in midi_tracks:
        tname = str(trk.get("name", "Track"))
        preset = str(trk.get("preset", ""))
        notes = list(trk.get("notes") or [])
        vels = [int(n.get("velocity", 80)) for n in notes]
        vel_std = float(np.std(vels)) if len(vels) >= 2 else 0.0
        ident_ratio = (
            sum(1 for i in range(1, len(vels)) if vels[i] == vels[i - 1]) / float(max(1, len(vels) - 1))
            if len(vels) >= 2
            else 0.0
        )

        out_of_range = 0
        if instrument_ranges and preset in instrument_ranges:
            lo_p, hi_p = instrument_ranges[preset]
            for n in notes:
                p = int(n.get("pitch", 60))
                if p < lo_p or p > hi_p:
                    out_of_range += 1
        if out_of_range > 0:
            violations.append(
                {
                    "law": "playable_acoustic_range",
                    "severity": "error",
                    "track": tname,
                    "detail": f"{tname} ({preset}) has {out_of_range} notes outside playable range {instrument_ranges[preset]}.",
                }
            )

        if len(notes) >= 8 and (vel_std < min_vel_std or ident_ratio > max_ident_vel):
            violations.append(
                {
                    "law": "humanized_acoustic_dynamics",
                    "severity": "error",
                    "track": tname,
                    "detail": f"{tname} sounds robotic (vel_std={vel_std:.2f} < {min_vel_std}, identical_consecutive={ident_ratio:.0%} > {max_ident_vel:.0%}).",
                }
            )

        is_perc = any(tok in preset.lower() for tok in ("drum",))
        if not is_perc:
            pitched_midi_count += 1
            for n in notes:
                step = float(n.get("step", 0.0))
                dur_steps = max(0.25, float(n.get("duration_steps", 1.0)))
                end_step = step + dur_steps
                pc = int(n.get("pitch", 60)) % 12

                first_beat = int(math.ceil((step - 0.25) / 4.0))
                last_beat = int(math.floor((end_step - 0.01) / 4.0))
                for beat_i in range(first_beat, last_beat + 1):
                    beat_step = beat_i * 4.0
                    if beat_step < step - 0.25 or beat_step >= end_step:
                        continue
                    bar_idx = int(beat_step // 16.0)
                    stems_here = bar_stem_chords.get(bar_idx)
                    if not stems_here:
                        continue
                    strong_beat_total += 1
                    clashed_against: list[str] = []
                    for sname, chord_lbl, chord_pcs in stems_here:
                        if pc not in chord_pcs:
                            min_dist = min(min((pc - rpc) % 12, (rpc - pc) % 12) for rpc in chord_pcs)
                            if min_dist == 1:
                                clashed_against.append(f"{sname}:{chord_lbl}")
                    if clashed_against:
                        strong_beat_clashes += 1
                        if len(clash_examples) < 8:
                            clash_examples.append(
                                f"bar {bar_idx} beat {beat_i % 4} {tname} pitch={PITCH_NAMES[pc]}({n['pitch']}) vs {','.join(clashed_against)}"
                            )

        track_stats[tname] = {
            "preset": preset,
            "note_count": len(notes),
            "vel_std": round(vel_std, 2),
            "identical_vel_ratio": round(ident_ratio, 3),
            "out_of_range": out_of_range,
        }

    if require_cov and pitched_midi_count > 0:
        if not harmonic_stem_names:
            violations.append(
                {
                    "law": "harmonic_coverage_required",
                    "severity": "error",
                    "detail": "Zero active harmonic stem lead sheets in dossier; rebuild stem_harmonic_maps before rendering.",
                }
            )
        elif strong_beat_total == 0:
            violations.append(
                {
                    "law": "harmonic_coverage_required",
                    "severity": "error",
                    "detail": f"0 strong-beat harmonic checks executed against {harmonic_stem_names}; check bar indexing or note timing.",
                }
            )

    clash_ratio = (strong_beat_clashes / float(strong_beat_total)) if strong_beat_total > 0 else 0.0
    if strong_beat_total >= 4 and clash_ratio > max_clash_ratio:
        violations.append(
            {
                "law": "stem_harmonic_lock",
                "severity": "error",
                "detail": (
                    f"Strong-beat minor-2nd clash ratio is {clash_ratio:.1%} ({strong_beat_clashes}/{strong_beat_total} > {max_clash_ratio:.0%}). "
                    f"Examples: {'; '.join(clash_examples)}"
                ),
            }
        )

    contrary_ratio = 1.0
    contrary_moves = 0
    melodic_tracks = [t for t in midi_tracks if not any(tok in str(t.get("preset", "")).lower() for tok in ("drum", "timpani"))]
    if len(melodic_tracks) >= 2:
        ranked = sorted(
            melodic_tracks,
            key=lambda t: float(np.mean([int(n["pitch"]) for n in t["notes"]])),
        )
        contrary_ratio, contrary_moves = _measure_contrary_motion(ranked[-1]["notes"], ranked[0]["notes"])
        if contrary_moves >= 4 and contrary_ratio < min_contrary:
            violations.append(
                {
                    "law": "bach_mozart_contrary_motion",
                    "severity": "error",
                    "detail": (
                        f"Upper voice ({ranked[-1]['name']}) and lower voice ({ranked[0]['name']}) only use contrary/oblique "
                        f"motion on {contrary_ratio:.0%} of {contrary_moves} shared beats (target >= {min_contrary:.0%})."
                    ),
                }
            )

    if thr.get("require_pre_drop_contrast", True) and chorus_bar >= 2:
        has_pre_drop = False
        for tname, tcfg in tracks_cfg.items():
            if not isinstance(tcfg, dict) or float(tcfg.get("gain_db", 0.0)) <= -40.0:
                continue
            for auto in tcfg.get("automation") or []:
                if str(auto.get("param", "")).lower() != "gain_db":
                    continue
                tb = float(auto.get("to_bar", 0.0))
                fv = float(auto.get("from_val", 0.0))
                tv = float(auto.get("to_val", 0.0))
                if (chorus_bar - 2.0) <= tb <= (chorus_bar + 0.5) and (tv <= fv - 1.5 or tv <= -2.0):
                    has_pre_drop = True
                    break
            if has_pre_drop:
                break
        if not has_pre_drop:
            warnings.append(
                f"sop_02_pre_drop_subtraction: no gain dip found within 2 bars before chorus_bar={chorus_bar}."
            )

    passed = len(violations) == 0
    return {
        "passed": passed,
        "violation_count": len(violations),
        "violations": violations,
        "warnings": warnings,
        "metrics": {
            "checked_stems": harmonic_stem_names,
            "strong_beat_checked": strong_beat_total,
            "strong_beat_clashes": strong_beat_clashes,
            "strong_beat_clash_ratio": round(clash_ratio, 3),
            "contrary_motion_ratio": round(contrary_ratio, 3),
            "contrary_motion_moves": contrary_moves,
            "midi_track_count": len(midi_tracks),
        },
        "track_stats": track_stats,
    }


def build_soul_repair_prompt(verification_report: dict[str, Any], dossier: dict[str, Any]) -> str:
    """Build a surgical bar-level repair prompt for Astra when pre-render verification fails."""
    lines = [
        "YOUR PREVIOUS `exports/hybrid_mix_plan.json` FAILED THE LYRA'S SOUL EXECUTABLE VERIFIER.",
        "Fix ONLY the exact violations below in `exports/hybrid_mix_plan.json` and preserve everything else:",
    ]
    for idx, v in enumerate(verification_report.get("violations") or [], 1):
        lines.append(f"  {idx}. [{v.get('law')}] {v.get('detail')}")
    for w in verification_report.get("warnings") or []:
        lines.append(f"  - Advisory SOP: {w}")
    lines.append(
        "\nUse the bar-by-bar chord/register lead sheet already in `exports/lyras_soul_dossier.json`. "
        "Update `exports/hybrid_mix_plan.json` now and STOP immediately."
    )
    return "\n".join(lines)


# Backward-compatible aliases
load_composer_brain = load_lyras_soul
build_astra_production_dossier = build_soul_dossier
format_call1_brain_prompt = format_call1_soul_prompt
format_call2_brain_prompt = format_call2_soul_prompt
verify_astra_composition = verify_soul_composition
build_repair_prompt = build_soul_repair_prompt
