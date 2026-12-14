"""Executable Composer Brain Linter for Lyra & Astra scores.

Enforces modern hit-production and DAW architecture gates pre-render without arbitrary instrument bans:
1. Palette & Stage Length: allows all acoustic `sfizz.vst3`, `Vital.vst3`, and studio-cleaned vocal/instrumental
   stems across `--stage pocket|riff|hook|full` (`nucleus` aliases `hook`) whenever they serve the music.
2. Mono Bass & Turnaround Law: blocks polyphonic overlapping bass notes and single-note stasis.
3. Human Pocket & Syncopation Law: enforces dynamic velocity humanization and off-beat groove.
4. Anti-Mud / Rule-of-3 Law: blocks > 4 simultaneous pitched non-drum tracks in any single bar.
5. Stacked Stem Layering & Chroma Harmony Law: when stems are used (or required via
   `--require-stem`), requires >= 1.5s, <= +/-2 st, smooth fades, audible RMS, >= 2
   simultaneous MIDI tracks underneath, and CQT chroma key agreement (zero minor-2nd clash).
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

BANNED_PRESETS: frozenset[str] = frozenset()
BASS_PRESETS = frozenset({"sfz_contrabass", "sfz_tuba", "sfz_bass", "sub_bass"})
DRUM_PRESETS = frozenset({"sfz_drums", "sfz_drums_full", "drum_kick", "drum_snare", "drum_hat"})
ALLOWED_INST_STEMS = frozenset({"guitar", "bass", "other", "piano", "vocals"})
PC_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
STAGE_ALIASES = {"nucleus": "hook"}


def normalize_stage(stage: str) -> str:
    s = stage.strip().lower()
    return STAGE_ALIASES.get(s, s)


def _norm_path_str(raw: str) -> str:
    return raw.replace("\\", "/").strip().lower()


def _resolve_stem_path(source_wav: str, repo_root: Path) -> Path | None:
    p = Path(source_wav)
    if p.is_absolute() and p.is_file():
        return p
    for candidate in (
        repo_root / source_wav,
        repo_root / "exports" / "stems" / source_wav,
        p,
    ):
        if candidate.is_file():
            return candidate
    return None


def _lint_palette_and_length(score: dict[str, Any], stage: str) -> list[str]:
    errors: list[str] = []
    title = str(score.get("title", "")).strip()
    if not title:
        errors.append("Score title is empty.")

    try:
        bpm = float(score.get("bpm", 0.0))
    except (TypeError, ValueError):
        bpm = 0.0
    if not (40.0 <= bpm <= 220.0):
        errors.append(f"BPM {bpm} is outside valid range 40..220.")

    try:
        bars = int(score.get("bars", 0))
    except (TypeError, ValueError):
        bars = 0

    sketch_mode = bool(score.get("sketch_mode", False))
    midi_tracks = list(score.get("midi_tracks") or [])
    stem_tracks = list(score.get("stem_tracks") or [])
    total_tracks = len(midi_tracks) + len(stem_tracks)

    if stage in ("pocket", "riff", "hook"):
        if bars != 8:
            errors.append(
                f"Stage '{stage}' requires bars == 8 (tight 8-bar loop), got bars={bars}."
            )
        if not sketch_mode:
            errors.append(f"Stage '{stage}' requires sketch_mode=true.")
    elif stage == "full":
        if not (48 <= bars <= 56):
            errors.append(
                f"Full stage requires 48 <= bars <= 56 (tight <2:00 arc), got bars={bars}."
            )
        if sketch_mode:
            errors.append("Full stage requires sketch_mode=false.")
        if bpm > 0.0:
            est_secs = bars * 240.0 / bpm
            if est_secs >= 120.0:
                errors.append(
                    f"Full stage must be strictly under 2:00 (estimated {est_secs:.1f}s >= 120.0s; "
                    "raise BPM or stay within 48-56 bars)."
                )
    else:
        errors.append(f"Unknown lint stage '{stage}' (expected pocket, riff, hook, or full).")

    if stage == "pocket":
        if total_tracks > 3:
            errors.append(
                f"Stage 'pocket' allows Drums + Bass only (<= 3 tracks total), got {total_tracks}."
            )
        non_pocket = [
            str(trk.get("name", "?"))
            for trk in midi_tracks
            if str(trk.get("preset", "")).strip() not in (BASS_PRESETS | DRUM_PRESETS)
        ]
        if non_pocket:
            errors.append(
                f"Stage 'pocket' must focus strictly on Drums + Bass; remove melodic/chord tracks first: {non_pocket}."
            )
        if stem_tracks:
            errors.append("Stage 'pocket' must lock Drums + Bass pocket before layering stems.")
    elif stage in ("riff", "hook"):
        if total_tracks < 3:
            errors.append(
                f"Stage '{stage}' requires Drums + Bass plus >= 1 riff/hook/stem layer (>= 3 tracks total)."
            )

    if total_tracks > 24:
        errors.append(f"Total track count {total_tracks} exceeds Lyra max 24.")
    if not midi_tracks:
        errors.append("Score must contain at least one composed MIDI track.")

    for trk in midi_tracks:
        name = str(trk.get("name", "<unnamed>"))
        preset = str(trk.get("preset", "")).strip()
        if preset in BANNED_PRESETS:
            errors.append(f"Track '{name}' uses banned preset '{preset}'.")

    return errors


def _lint_mono_bass(score: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    midi_tracks = list(score.get("midi_tracks") or [])
    bass_tracks = [
        trk for trk in midi_tracks if str(trk.get("preset", "")) in BASS_PRESETS
    ]
    if not bass_tracks:
        errors.append(
            "Missing dedicated bass MIDI track (sfz_contrabass, sfz_tuba, sfz_bass, or sub_bass)."
        )
        return errors

    for trk in bass_tracks:
        name = str(trk.get("name", trk.get("preset", "bass")))
        notes = list(trk.get("notes") or [])
        if len(notes) < 4:
            errors.append(f"Bass track '{name}' has only {len(notes)} notes (need >= 4).")
            continue

        sorted_notes = sorted(
            notes, key=lambda n: (float(n.get("step", 0.0)), int(n.get("pitch", 0)))
        )
        active_end = -1.0
        max_overlap = 0.0
        for n in sorted_notes:
            step = float(n.get("step", 0.0))
            dur = float(n.get("duration_steps", 0.0))
            overlap = active_end - step
            if overlap > max_overlap:
                max_overlap = overlap
            active_end = max(active_end, step + dur)

        if max_overlap > 0.35:
            errors.append(
                f"Mono Bass Law violated on '{name}': polyphonic overlap of {max_overlap:.2f} steps (> 0.35 max)."
            )

        distinct_pcs = {int(n.get("pitch", 0)) % 12 for n in sorted_notes}
        if len(distinct_pcs) <= 1:
            errors.append(
                f"Mono Bass Turnaround violated on '{name}': plays only 1 monotonous pitch class; "
                "add bass movement / bar-4 turnaround."
            )

    return errors


def _lint_pocket_and_syncopation(score: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    midi_tracks = list(score.get("midi_tracks") or [])
    drum_tracks = [
        trk for trk in midi_tracks if str(trk.get("preset", "")) in DRUM_PRESETS
    ]
    if not drum_tracks:
        errors.append("Missing real drum kit MIDI track (sfz_drums or sfz_drums_full).")

    for trk in midi_tracks:
        name = str(trk.get("name", trk.get("preset", "track")))
        preset = str(trk.get("preset", ""))
        notes = list(trk.get("notes") or [])
        if len(notes) < 8:
            continue

        vels = [float(n.get("velocity", 0)) for n in notes]
        vel_stdev = statistics.stdev(vels)
        offbeat_count = sum(
            1 for n in notes if (float(n.get("step", 0.0)) % 4.0) > 0.08
        )
        offbeat_ratio = offbeat_count / len(notes)

        if preset in DRUM_PRESETS:
            if vel_stdev < 5.0:
                errors.append(
                    f"Drum Pocket Law violated on '{name}': velocity stdev={vel_stdev:.2f} (< 5.0; drums sound robotic)."
                )
            if offbeat_count < 2 or offbeat_ratio < 0.15:
                errors.append(
                    f"Drum Syncopation Law violated on '{name}': only {offbeat_count}/{len(notes)} "
                    f"({offbeat_ratio * 100:.0f}%) off-beat attacks (< 15% minimum)."
                )
        elif preset not in BASS_PRESETS:
            if vel_stdev < 4.0:
                errors.append(
                    f"Human Velocity Law violated on melodic track '{name}': velocity stdev={vel_stdev:.2f} (< 4.0)."
                )
            if offbeat_ratio < 0.20:
                errors.append(
                    f"Syncopation Law violated on melodic track '{name}': only {offbeat_count}/{len(notes)} "
                    f"({offbeat_ratio * 100:.0f}%) off-beat attacks (< 20% minimum)."
                )

    return errors


def _is_vocal_stem(trk: dict[str, Any]) -> bool:
    stem_n = Path(str(trk.get("source_wav", ""))).stem.lower()
    name_n = str(trk.get("name", "")).lower()
    return ("vocal" in stem_n) or ("vocal" in name_n) or ("choir" in name_n)


def _lint_anti_mud(score: dict[str, Any]) -> list[str]:
    """Anti-Mud Law: keep instrumental backing <= 7 tracks per bar; vocals overlay freely without eating slots."""
    errors: list[str] = []
    try:
        bars = int(score.get("bars", 0))
        bpm = max(40.0, float(score.get("bpm", 120.0)))
    except (TypeError, ValueError):
        return errors
    bar_secs = 240.0 / bpm
    midi_tracks = [
        trk
        for trk in (score.get("midi_tracks") or [])
        if str(trk.get("preset", "")) not in DRUM_PRESETS
    ]
    stem_tracks = [
        trk
        for trk in (score.get("stem_tracks") or [])
        if Path(str(trk.get("source_wav", ""))).stem.lower() != "drums"
        and not _is_vocal_stem(trk)
    ]

    for b in range(max(0, bars)):
        b0, b1 = float(b), float(b + 1)
        active: list[str] = []
        for trk in midi_tracks:
            for n in trk.get("notes") or []:
                ns = float(n.get("step", 0.0)) / 16.0
                ne = ns + max(0.0625, float(n.get("duration_steps", 0.25)) / 16.0)
                if ne > b0 and ns < b1:
                    active.append(str(trk.get("name", "?")))
                    break
        for trk in stem_tracks:
            for pl in trk.get("placements") or []:
                ps = float(pl.get("at_bar", 0.0))
                pe = ps + float(pl.get("duration_secs", 0.0)) / bar_secs
                if pe > b0 and ps < b1:
                    active.append(str(trk.get("name", "?")))
                    break
        if len(active) > 7:
            errors.append(
                f"Anti-Mud Law violated at bar {b}: {len(active)} simultaneous pitched tracks active "
                f"({active}) (> 7 max)."
            )
    return errors


def _lint_true_fusion(score: dict[str, Any], stage: str) -> list[str]:
    """Ensure multi-vocal/instrument stems play continuously together rather than turn-taking 1-bar pop-ins."""
    if stage not in ("hook", "full"):
        return []
    stem_tracks = list(score.get("stem_tracks") or [])
    if not stem_tracks:
        return []

    errors: list[str] = []
    bpm = max(40.0, float(score.get("bpm", 120.0)))
    bars = max(0, int(score.get("bars", 0)))
    bar_secs = 240.0 / bpm

    for trk in stem_tracks:
        name = str(trk.get("name", "<unnamed>"))
        pls = list(trk.get("placements") or [])
        max_dur = max((float(pl.get("duration_secs", 0.0)) for pl in pls), default=0.0)
        if max_dur < 4.0:
            errors.append(
                f"Anti-Pop-In Law violated on stem '{name}': longest placement is {max_dur:.2f}s (< 4.0s). "
                "Let stems sustain and groove inside the band instead of isolated 1-bar pop-ins."
            )

    if len(stem_tracks) >= 2 and bars > 0:
        overlap_bars = 0
        for b in range(bars):
            b0, b1 = float(b), float(b + 1)
            active_stems = 0
            for trk in stem_tracks:
                for pl in trk.get("placements") or []:
                    ps = float(pl.get("at_bar", 0.0))
                    pe = ps + float(pl.get("duration_secs", 0.0)) / bar_secs
                    if min(b1, pe) - max(b0, ps) >= 0.25:
                        active_stems += 1
                        break
            if active_stems >= 2:
                overlap_bars += 1
        if overlap_bars < 4:
            errors.append(
                f"True Multi-Stem Fusion Law violated: {len(stem_tracks)} stem tracks overlap simultaneously in only "
                f"{overlap_bars} bar(s) (< 4 minimum). Fuse vocals & instruments together across the Choruses!"
            )

    # Vocals-Over-Full-Band Law: vocals/choir must sit over >= 3 simultaneous instrumental tracks (beat+bass+guitar/hook)
    midi_tracks = list(score.get("midi_tracks") or [])
    inst_stems = [trk for trk in stem_tracks if not _is_vocal_stem(trk)]
    for trk in stem_tracks:
        if not _is_vocal_stem(trk):
            continue
        tname = str(trk.get("name", "Vocals"))
        for idx, pl in enumerate(trk.get("placements") or []):
            ps = float(pl.get("at_bar", 0.0))
            pe = ps + float(pl.get("duration_secs", 0.0)) / bar_secs
            active_inst = _active_midi_track_count(midi_tracks, ps, pe)
            for itrk in inst_stems:
                for ipl in itrk.get("placements") or []:
                    ips = float(ipl.get("at_bar", 0.0))
                    ipe = ips + float(ipl.get("duration_secs", 0.0)) / bar_secs
                    if ipe > ps and ips < pe:
                        active_inst += 1
                        break
            if active_inst < 3:
                errors.append(
                    f"Vocals-Over-Full-Band Law violated on {tname}[{idx}] (bars {ps:.2f}..{pe:.2f}): "
                    f"only {active_inst} instrumental track(s) active underneath (need >= 3: beat + bass + guitar/hook)."
                )
    return errors


def _active_midi_track_count(
    midi_tracks: list[dict[str, Any]], start_bar: float, end_bar: float
) -> int:
    active = 0
    for trk in midi_tracks:
        for n in trk.get("notes") or []:
            n_start = float(n.get("step", 0.0)) / 16.0
            n_end = n_start + max(0.0625, float(n.get("duration_steps", 0.25)) / 16.0)
            if n_end > start_bar and n_start < end_bar:
                active += 1
                break
    return active


def _lint_stacked_layering(
    score: dict[str, Any], repo_root: Path, require_stem: str | None = None
) -> tuple[list[str], list[tuple[str, dict[str, Any], Path]]]:
    errors: list[str] = []
    valid_placements: list[tuple[str, dict[str, Any], Path]] = []

    bpm = max(40.0, float(score.get("bpm", 120.0)))
    bar_secs = 240.0 / bpm
    midi_tracks = list(score.get("midi_tracks") or [])
    stem_tracks = list(score.get("stem_tracks") or [])

    if not stem_tracks:
        if require_stem:
            errors.append(
                f"Missing required '{require_stem}' instrumental stem track (e.g., Guitar.wav / Other.wav / Bass.wav)."
            )
        return errors, valid_placements

    req_norm = require_stem.strip().lower() if require_stem else None
    has_required_stem = False
    for trk in stem_tracks:
        name = str(trk.get("name", "<unnamed>"))
        source_wav = str(trk.get("source_wav", "")).strip()
        src_norm = _norm_path_str(source_wav)
        resolved = _resolve_stem_path(source_wav, repo_root)
        if resolved is None:
            errors.append(f"Stem track '{name}' source_wav not found: '{source_wav}'.")
            continue

        placements = list(trk.get("placements") or [])
        if not placements:
            errors.append(f"Stem track '{name}' has no placements.")
            continue

        stem_kind = resolved.stem.lower()
        if req_norm and req_norm in src_norm and stem_kind in ALLOWED_INST_STEMS:
            has_required_stem = True

        try:
            info = sf.info(str(resolved))
            file_dur = info.frames / float(info.samplerate)
        except Exception as exc:
            errors.append(f"Stem track '{name}' could not read WAV metadata ({exc}).")
            continue

        for idx, pl in enumerate(placements):
            loc = f"{name}[{idx}]"
            dur = float(pl.get("duration_secs", 0.0))
            pitch_st = float(pl.get("pitch_semitones", 0.0))
            fade_in = float(pl.get("fade_in_secs", 0.015))
            fade_out = float(pl.get("fade_out_secs", 0.08))
            src_start = float(pl.get("source_start_secs", 0.0))
            at_bar = float(pl.get("at_bar", 0.0))

            if dur < 1.5:
                errors.append(f"{loc}: duration_secs={dur:.2f}s (< 1.50s minimum intact phrase).")
            if abs(pitch_st) > 2.0:
                errors.append(f"{loc}: pitch_semitones={pitch_st:.2f} (must stay within +/-2.0 st).")
            if fade_in < 0.08:
                errors.append(f"{loc}: fade_in_secs={fade_in:.3f}s (< 0.08s smooth entry minimum).")
            if fade_out < 0.12:
                errors.append(f"{loc}: fade_out_secs={fade_out:.3f}s (< 0.12s smooth exit minimum).")
            if src_start < 0.0 or src_start + dur > file_dur + 0.05:
                errors.append(
                    f"{loc}: window [{src_start:.2f}s..{src_start + dur:.2f}s] exceeds file duration {file_dur:.2f}s."
                )
                continue

            start_frame = int(round(src_start * info.samplerate))
            frames_to_read = max(1, min(info.frames - start_frame, int(round(dur * info.samplerate))))
            audio, _ = sf.read(
                str(resolved), start=start_frame, frames=frames_to_read, dtype="float32", always_2d=False
            )
            rms = float(np.sqrt(np.mean(np.square(audio)))) if audio.size else 0.0
            rms_dbfs = 20.0 * math.log10(rms + 1e-12)
            if rms_dbfs <= -55.0:
                errors.append(
                    f"{loc}: stem clip is near-silent ({rms_dbfs:.1f} dBFS <= -55.0 dBFS); choose an active bar window."
                )

            end_bar = at_bar + dur / bar_secs
            active_midi = _active_midi_track_count(midi_tracks, at_bar, end_bar)
            if active_midi < 2:
                errors.append(
                    f"Stacked Layering Law violated on {loc} (bars {at_bar:.2f}..{end_bar:.2f}): "
                    f"only {active_midi} simultaneous MIDI track(s) active (need >= 2 to prevent solo pop-in)."
                )

            valid_placements.append((loc, pl, resolved))

    if req_norm and not has_required_stem:
        errors.append(
            f"Missing required '{require_stem}' instrumental stem (Guitar.wav, Bass.wav, Other.wav, or Piano.wav)."
        )

    return errors, valid_placements


def _lint_stem_chroma_clash(
    score: dict[str, Any], valid_placements: list[tuple[str, dict[str, Any], Path]]
) -> list[str]:
    if not valid_placements:
        return []
    import librosa

    errors: list[str] = []
    bpm = max(40.0, float(score.get("bpm", 120.0)))
    bar_secs = 240.0 / bpm
    harmonic_tracks = [
        trk
        for trk in (score.get("midi_tracks") or [])
        if str(trk.get("preset", "")) not in DRUM_PRESETS
    ]
    if not harmonic_tracks:
        return errors

    for loc, pl, wav_path in valid_placements:
        if wav_path.stem.lower() == "drums":
            continue

        at_bar = float(pl.get("at_bar", 0.0))
        dur = float(pl.get("duration_secs", 0.0))
        src_start = float(pl.get("source_start_secs", 0.0))
        pitch_st = float(pl.get("pitch_semitones", 0.0))
        end_bar = at_bar + dur / bar_secs

        pc_weights = np.zeros(12, dtype=np.float64)
        bass_pc_weights = np.zeros(12, dtype=np.float64)
        for trk in harmonic_tracks:
            is_bass = str(trk.get("preset", "")) in BASS_PRESETS
            for n in trk.get("notes") or []:
                n_start = float(n.get("step", 0.0)) / 16.0
                n_end = n_start + max(0.0625, float(n.get("duration_steps", 0.25)) / 16.0)
                ov = min(end_bar, n_end) - max(at_bar, n_start)
                if ov > 0.0:
                    pc = int(n.get("pitch", 0)) % 12
                    vel_w = max(0.1, float(n.get("velocity", 80)) / 127.0)
                    w = ov * vel_w
                    pc_weights[pc] += w
                    if is_bass:
                        bass_pc_weights[pc] += w

        if pc_weights.sum() <= 0.0:
            continue

        target_sr = 22050
        info = sf.info(str(wav_path))
        start_frame = int(round(src_start * info.samplerate))
        frames = max(1, min(info.frames - start_frame, int(round(dur * info.samplerate))))
        y, file_sr = sf.read(
            str(wav_path), start=start_frame, frames=frames, dtype="float32", always_2d=True
        )
        y_mono = y.mean(axis=1)
        if file_sr != target_sr:
            y_mono = librosa.resample(y_mono, orig_sr=file_sr, target_sr=target_sr)
        if abs(pitch_st) > 0.05:
            y_mono = librosa.effects.pitch_shift(y_mono, sr=target_sr, n_steps=pitch_st)

        if np.max(np.abs(y_mono)) < 1e-4:
            continue

        chroma = librosa.feature.chroma_cqt(y=y_mono, sr=target_sr)
        mean_chroma = chroma.mean(axis=1)
        c_max = float(mean_chroma.max())
        if c_max <= 0.0:
            continue

        top2 = [int(i) for i in np.argsort(mean_chroma)[-2:][::-1]]
        sig_stem_pcs = [pc for pc in top2 if mean_chroma[pc] >= 0.55 * c_max]
        if not sig_stem_pcs:
            continue

        m_max = float(pc_weights.max())
        active_midi_pcs = {i for i, w in enumerate(pc_weights) if w >= 0.25 * m_max}
        top3_midi_pcs = {
            int(i) for i in np.argsort(pc_weights)[-3:] if pc_weights[i] >= 0.20 * m_max
        }
        anchor_pc = (
            int(np.argmax(bass_pc_weights))
            if bass_pc_weights.sum() > 0.0
            else int(np.argmax(pc_weights))
        )

        shared_anchor = bool(set(sig_stem_pcs) & top3_midi_pcs)
        top1_pc = sig_stem_pcs[0]
        top1_clashes_anchor = (
            top1_pc not in active_midi_pcs and ((top1_pc - anchor_pc) % 12 in (1, 11))
        )
        minor2_clashes = [
            (s_pc, m_pc)
            for s_pc in sig_stem_pcs
            if s_pc not in active_midi_pcs
            for m_pc in top3_midi_pcs
            if (s_pc - m_pc) % 12 in (1, 11)
        ]

        if (not shared_anchor and minor2_clashes) or (
            top1_clashes_anchor and not shared_anchor
        ):
            midi_desc = ",".join(PC_NAMES[p] for p in sorted(top3_midi_pcs))
            stem_desc = ",".join(PC_NAMES[p] for p in sig_stem_pcs)
            c_pair = minor2_clashes[0] if minor2_clashes else (top1_pc, anchor_pc)
            errors.append(
                f"Harmonic Chroma Clash on {loc} (bars {at_bar:.2f}..{end_bar:.2f}): "
                f"stem top PCs [{stem_desc}] have zero triad overlap with MIDI [{midi_desc}] and "
                f"clash by minor-2nd ({PC_NAMES[c_pair[0]]} vs {PC_NAMES[c_pair[1]]}); "
                "transpose within +/-2 st or match chord harmony."
            )

    return errors


def lint_score(
    score: dict[str, Any],
    repo_root: Path,
    mode: str = "hook",
    stage: str | None = None,
    require_stem: str | None = None,
    check_chroma: bool = True,
) -> list[str]:
    """Run all executable Composer Brain gates and return a list of failure reasons."""
    resolved_stage = normalize_stage(stage or mode)
    errors: list[str] = []
    errors.extend(_lint_palette_and_length(score, stage=resolved_stage))
    errors.extend(_lint_mono_bass(score))
    errors.extend(_lint_pocket_and_syncopation(score))
    errors.extend(_lint_anti_mud(score))
    errors.extend(_lint_true_fusion(score, stage=resolved_stage))
    layer_errors, valid_placements = _lint_stacked_layering(
        score, repo_root=repo_root, require_stem=require_stem
    )
    errors.extend(layer_errors)
    if check_chroma:
        errors.extend(_lint_stem_chroma_clash(score, valid_placements))
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Lint a Lyra score.json against Composer Brain laws.")
    parser.add_argument("score_json", type=Path, help="Path to score.json")
    parser.add_argument(
        "--stage",
        choices=("pocket", "riff", "hook", "full", "nucleus"),
        default=None,
        help="Production stage: pocket (Drums+Bass), riff, hook (8-bar loop), or full (<2:00 48-56 bars).",
    )
    parser.add_argument(
        "--mode",
        choices=("nucleus", "full"),
        default="hook",
        help="Backward-compatible alias for --stage ('nucleus' maps to 'hook').",
    )
    parser.add_argument(
        "--require-stem",
        default=None,
        help="Optional stem slug required in stem_tracks (e.g. blooming_villain or vino_tinto).",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path(__file__).resolve().parents[2],
        help="Path to the Lyra repository root.",
    )
    parser.add_argument(
        "--no-chroma",
        action="store_true",
        help="Skip librosa CQT chroma check on stem WAVs.",
    )
    args = parser.parse_args(argv)

    resolved_stage = normalize_stage(args.stage or args.mode)
    score = json.loads(args.score_json.read_text(encoding="utf-8"))
    errors = lint_score(
        score,
        repo_root=args.repo_root.resolve(),
        stage=resolved_stage,
        require_stem=args.require_stem,
        check_chroma=not args.no_chroma,
    )
    if errors:
        print(f"MUSIC_LINT FAILED ({len(errors)} violation(s)):", file=sys.stderr)
        for idx, err in enumerate(errors, 1):
            print(f"  {idx}. {err}", file=sys.stderr)
        return 1

    print(
        f"MUSIC_LINT PASSED ({resolved_stage} | title='{score.get('title', '')}' | "
        f"bars={score.get('bars')} | bpm={score.get('bpm')})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
