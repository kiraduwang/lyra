"""Lyra Score-First -> Colab L4 Live Re-Performance Orchestrator (Architecture C2).

Stage 1 (Astra Call 1 + Lyra's Soul):
    Astra composes the ENTIRE 38-bar (~60s) orchestral-rock `score.json` from scratch
    (`sfz_drums_full`, `sfz_bass`, `sfz_piano`, `sfz_cello_spic`, `sfz_strings`,
    `sfz_brass`, `sfz_timpani` + beat-locked `blooming_villain/cleaned/Guitar.wav`),
    obeying `Lyra's Soul` and `louis_guiabern`'s exact emotional arc (Fanfare -> Rising
    Modulations -> Catharsis -> 4-Bar Breath/Breakdown -> Tochka Climax -> Clean Cadence).
    Verified offline by `lyras_soul.verify_soul_composition()` before REAPER renders.

Stage 2 (Local REAPER Render -> Colab L4 ACE-Step 1.5 Base Live Re-Performance, 0 Astra tokens):
    Renders Astra's complete composed skeleton (`composed_skeleton.wav` — zero silence,
    exact D minor / 152 BPM harmony & evolving modulations), sends it to Colab L4
    `ACE-Step 1.5 Base` (`cover`, `audio_cover_strength=0.68`, strictly instrumental) to
    re-perform Astra's exact score with real live symphony + rock studio acoustics, then
    splits 6 clean stems via `htdemucs_6s` + `stem_cleaner`.

Stage 3 (Astra Call 2 Audio-Token Final Mix -> EBU R128 Master -> Publish):
    Astra listens via audio tokens to her composed skeleton AND the Colab L4 live
    re-performance + stems, grades the 4 Living Studio Council chairs, writes
    `exports/hybrid_mix_plan.json` (blending L4 live stems + razor-sharp dry
    `Bloomi_Guitar` + optional accent `sfizz.vst3` layers), renders through
    `_declick_and_tame_peaks` + `<140 Hz` mono lock + 2-pass EBU R128, and publishes
    a native Lyra multitrack session (`exports/session-<ns>/`, `Lyra.rpp`, `current.txt`).
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO = SCRIPTS_DIR.parent
WORKERS_DIR = REPO / "workers" / "stem-separator"
for _p in (str(SCRIPTS_DIR), str(WORKERS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import ace_engine  # noqa: E402
import colab_ace_client  # noqa: E402
import hit_critic  # noqa: E402
import lyra_hybrid_daw as lhd  # noqa: E402
import lyras_soul  # noqa: E402
import theory_arranger  # noqa: E402
from astra_daw import find_models_dir  # noqa: E402
from living_studio import build_council_brief, validate_council_log  # noqa: E402
from score_engine import (  # noqa: E402
    INSTRUMENT_RANGES,
    SR,
    _polish_mix_stems,
    _render_natural_stem_tracks,
    _render_reaper_stems,
)

EXPORTS = REPO / "exports"
SCORE_JSON_PATH = EXPORTS / "score_first_composition.json"
MIX_PLAN_PATH = EXPORTS / "hybrid_mix_plan.json"
COUNCIL_LOG_PATH = EXPORTS / "studio_council_log.json"
DOSSIER_PATH = EXPORTS / "lyras_soul_dossier.json"
VERIFIER_REPORT_PATH = EXPORTS / "lyras_soul_verification.json"
SUMMARY_PATH = EXPORTS / "score_first_summary.json"


def _render_composed_skeleton(
    score: dict[str, Any], work_dir: Path
) -> tuple[Path, dict[str, Path], dict[str, tuple[Path, dict[str, Any]]]]:
    """Render Astra's from-scratch score.json via REAPER sfizz.vst3 + natural ripped stems."""
    bpm = float(score.get("bpm", 152.0))
    bars = int(score.get("bars", 38))
    bar_secs = 240.0 / max(40.0, bpm)
    target_frames = round(bars * bar_secs * SR)

    skel_dir = work_dir / "composed_render"
    if skel_dir.exists():
        shutil.rmtree(skel_dir)
    skel_dir.mkdir(parents=True, exist_ok=True)

    midi_tracks = theory_arranger.filter_real_studio_midi_tracks(list(score.get("midi_tracks") or []))
    if not midi_tracks:
        raise RuntimeError("score_first_composition.json has no valid real sfizz.vst3 midi_tracks.")

    rendered_midi = _render_reaper_stems(midi_tracks, bpm=bpm, bars=bars, workdir=skel_dir)
    midi_fx_map = {t["name"]: dict(t.get("fx") or {}) for t in midi_tracks}
    midi_meta_map = {t["name"]: t for t in midi_tracks}

    stem_tracks = list(score.get("stem_tracks") or [])
    rendered_stems: list[tuple[str, Path]] = []
    if stem_tracks:
        rendered_stems, _ = _render_natural_stem_tracks(stem_tracks, bpm=bpm, bars=bars, workdir=skel_dir)
    stem_fx_map = {t["name"]: dict(t.get("fx") or {}) for t in stem_tracks}

    raw_stems: list[tuple[str, np.ndarray]] = []
    track_meta: dict[str, dict[str, Any]] = {}
    all_paths: dict[str, Path] = {}
    ripped_layers: dict[str, tuple[Path, dict[str, Any]]] = {}

    for t_name, wav_p in rendered_midi:
        arr = hit_critic._read_audio_44k(wav_p)
        buf = np.zeros((target_frames, 2), dtype=np.float64)
        cn = min(len(arr), target_frames)
        buf[:cn] = arr[:cn]
        t_cfg = midi_meta_map.get(t_name, {})
        buf = lhd._apply_gain_and_pan(buf, float(t_cfg.get("gain_db", 0.0)), float(t_cfg.get("pan", 0.0)))
        raw_stems.append((t_name, buf.astype(np.float32)))
        track_meta[t_name] = {
            "preset": str(t_cfg.get("preset", "")),
            "is_stem": False,
            "fx": midi_fx_map.get(t_name, {}),
            "automation": list(t_cfg.get("automation") or []),
        }
        all_paths[t_name] = wav_p

    for s_name, wav_p in rendered_stems:
        arr = hit_critic._read_audio_44k(wav_p)
        buf = np.zeros((target_frames, 2), dtype=np.float64)
        cn = min(len(arr), target_frames)
        buf[:cn] = arr[:cn]
        raw_stems.append((s_name, buf.astype(np.float32)))
        fx = stem_fx_map.get(s_name, {"highpass_hz": 180.0, "eq_mid_hz": 1850.0, "eq_mid_db": -1.5, "width": 1.2})
        track_meta[s_name] = {"preset": "", "is_stem": True, "fx": fx, "automation": []}
        all_paths[s_name] = wav_p
        ripped_layers[s_name] = (wav_p, fx)

    polished = _polish_mix_stems(raw_stems, bpm=bpm, track_meta=track_meta)
    mix = np.zeros((target_frames, 2), dtype=np.float64)
    for _, p_arr in polished:
        mix[: len(p_arr)] += p_arr.astype(np.float64)
    pk = float(np.max(np.abs(mix)))
    if pk > 0.89 and pk > 1e-9:
        mix *= 0.89 / pk

    skel_wav = work_dir / "composed_skeleton.wav"
    sf.write(str(skel_wav), mix.astype(np.float32), SR, subtype="FLOAT")
    return skel_wav, all_paths, ripped_layers


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Lyra Score-First -> Colab L4 Live Re-Performance (Architecture C2).")
    parser.add_argument("--title", default="IRON SOVEREIGN")
    parser.add_argument("--bpm", type=float, default=152.0)
    parser.add_argument("--key", default="D minor")
    parser.add_argument("--bars", type=int, default=56)
    parser.add_argument("--seed", type=int, default=152056)
    parser.add_argument("--cover-strength", type=float, default=0.78)
    parser.add_argument(
        "--reperf-mode",
        choices=("cover", "hybrid-bc"),
        default="cover",
        help="Colab L4 live realization: 'cover' or 'hybrid-bc' (Mode B cover guitar/room + Mode C chained lego Drums/Bass/Strings/Brass).",
    )
    parser.add_argument("--ace-url", default=None)
    parser.add_argument("--reference", default="louis_guiabern")
    parser.add_argument("--skip-astra-call1", action="store_true", help="Reuse existing exports/score_first_composition.json.")
    parser.add_argument("--skip-astra-call2", action="store_true", help="Skip Call 2 audio-token mix.")
    args = parser.parse_args(argv)
    if args.reperf_mode == "hybrid-bc":
        parser.error("Chained generation exceeds the one-job budget")

    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    if "LYRA_MODELS" not in os.environ:
        os.environ["LYRA_MODELS"] = find_models_dir()

    # Verify Colab L4 is reachable BEFORE spending any Astra tokens!
    hc = colab_ace_client.health_check(base_url=args.ace_url)
    if not hc.get("ok"):
        raise RuntimeError(f"Colab L4 ACE-Step 1.5 bridge unreachable before Astra Call 1: {hc}")
    print(f"  [Colab L4 Ready] {hc}", flush=True)

    slug = lhd._slugify(args.title)
    work_dir = EXPORTS / "score_first_work" / slug
    work_dir.mkdir(parents=True, exist_ok=True)
    hit_dna = lhd._load_hit_dna()
    bar_secs = 240.0 / max(40.0, args.bpm)
    dur_secs = round(args.bars * bar_secs, 2)

    pre_theory = lhd._apply_reference_blueprint(
        {"key": args.key, "bars": args.bars, "intro_end_bar": 4, "chorus_bar": 12, "climax_bar": 34},
        args.reference,
    )
    dossier1 = lyras_soul.build_soul_dossier(
        repo_root=REPO,
        theory=pre_theory,
        stem_wavs={},
        bpm=args.bpm,
        vocal_rule="STRICTLY INSTRUMENTAL: zero vocals, zero singing, zero choir. Pure symphonic-rock boss battle fusing Blooming Villain electric guitar and You Face Louis Guiabern orchestral energy.",
        ripped_vocals_only=True,
    )
    soul_block1 = lyras_soul.format_call1_soul_prompt(dossier1)

    # ================= STAGE 1: ASTRA CALL 1 — COMPOSE FULL SCORE FROM SCRATCH =================
    print("=== Stage 1: Astra Call 1 — Compose Full Score From Scratch (Lyra's Soul) ===", flush=True)
    if not args.skip_astra_call1:
        call1_prompt = (
            f"{soul_block1}\n\n"
            f"Compose a FULL-LENGTH, EVOLVING {args.bars}-bar (~{dur_secs:.0f}s) orchestral-rock boss-battle HIT SONG (NOT a sketch!) FROM SCRATCH "
            f"titled '{args.title}' in {args.key} at {args.bpm:.0f} BPM.\n"
            "ONLY TWO MUSICAL SOURCES: Persona 5 'Blooming Villain' electric guitar (`exports/stems/blooming_villain/cleaned/Guitar.wav`, "
            "pitch_semitones=+0.95 to lock C#->D minor, 152 BPM = 0% stretch; riff at source_start_secs=25.55 and screaming solo at 80.0) "
            "AND the exact emotional architecture of Metaphor: ReFantazio 'You Face Louis Guiabern' scaled to a full 7-section song:\n"
            "- Bars 0-4 (Instant Royal Fanfare, ZERO silence): Beat-1 tutti brass + timpani + drums + bass hit on D minor.\n"
            "- Bars 4-12 (Verse 1 — Driving Rising Ostinato): Relentless `sfz_drums_full` + `sfz_bass` + `sfz_cello_spic` 8th-note battle ostinato + "
            "Bloomi_Guitar riff underneath evolving 4-bar chord modulations (Dm->Bb->Gm->A7 -> Dm->F->C->A7/C#) with soaring `sfz_strings` & `sfz_brass`.\n"
            "- Bars 12-20 (Chorus 1 — First Catharsis): Full rock-orchestra + Bloomi_Guitar + high octave strings + counter-melodic brass.\n"
            "- Bars 20-28 (Verse 2 — Harmonic Escalation & Modulation): Modulate upward (Gm->A->Bb->C->Dm->Eb->A7) with new counter-melody, snare syncopation, and rising orchestral tension.\n"
            "- Bars 28-34 (6-Bar Louis Breath / Marching Percussion Breakdown — Radical Subtraction): Drop guitars & high strings; menacing marching "
            "`sfz_timpani` + `sfz_drums_full` toms + low cello/bass pedal rebuilding to an explosive pre-drop swell.\n"
            "- Bars 34-50 (TOCHKA Final Climax — Maximum Emotional Payoff): Full 3-voice `sfz_brass` fanfare, soaring high `sfz_strings`, "
            "double-time `sfz_drums_full` + `sfz_timpani`, tight mono `sfz_bass`, AND Bloomi_Guitar screaming solo (source_start_secs=80.0).\n"
            "- Bars 50-56 (Grand Finale Outro): Heroic final D minor cadence resolution with clean natural ring-out.\n\n"
            "Write ONLY `exports/score_first_composition.json` with keys:\n"
            "  title, key, bpm, bars, caption (instrumental live-orchestra + Persona rock description for Colab L4 re-performance), "
            "  midi_tracks (using ONLY real `sfizz.vst3` presets: sfz_drums_full, sfz_bass, sfz_timpani, sfz_cello_spic, sfz_strings, sfz_brass, sfz_piano; "
            "  notes as {step, duration_steps, pitch, velocity} with humanized velocities & strong contrary motion), "
            "  stem_tracks (1 track 'Bloomi_Guitar' using source_wav='exports/stems/blooming_villain/cleaned/Guitar.wav', pitch_semitones=0.95, "
            "  placements with at_bar, source_start_secs, duration_secs, target_bars, fade_in_secs=0.12, fade_out_secs=0.25).\n"
            "STRICT: ZERO vocals, ZERO silent bars, ZERO extra file reads. Stop immediately after writing `exports/score_first_composition.json`."
        )
        lhd._run_astra_turn(call1_prompt, EXPORTS / "logs" / "score_first_astra_call1.log", timeout_secs=600)

    score = json.loads(SCORE_JSON_PATH.read_text(encoding="utf-8"))
    title = str(score.get("title") or args.title)
    bpm = float(score.get("bpm") or args.bpm)
    bars = int(score.get("bars") or args.bars)
    key = str(score.get("key") or args.key)
    reperf_caption = str(
        score.get("caption")
        or (
            f"Live studio symphonic rock boss-battle masterpiece, {int(round(bpm))} BPM, {key}, "
            "thunderous live symphony orchestra strings, soaring heroic French horns and brass fanfares, "
            "booming concert timpani and crisp punchy acoustic rock drum kit, aggressive distorted Persona 5 electric guitar riffs, "
            "tight centered mono bass, dramatic harmonic modulations, strictly instrumental, zero vocals, massive live concert hall polish"
        )
    )
    if "instrumental" not in reperf_caption.lower():
        reperf_caption += ", strictly instrumental, zero vocals, no singing, no choir"

    # Pre-render Lyra's Soul check (0 Astra tokens)
    v_pre = lyras_soul.verify_soul_composition(
        {"bpm": bpm, "bars": bars, "midi_tracks": score.get("midi_tracks", []), "tracks": {}},
        dossier1,
        instrument_ranges=INSTRUMENT_RANGES,
    )
    if lyras_soul.require_verified_midi(v_pre).get("hard_failure"):
        raise RuntimeError(v_pre["hard_failure"])
    VERIFIER_REPORT_PATH.write_text(json.dumps(v_pre, indent=2), encoding="utf-8")
    print(
        f"  [Lyra's Soul Pre-Render Check] passed={v_pre['passed']} | violations={v_pre['violation_count']} | metrics={v_pre['metrics']}",
        flush=True,
    )

    # ================= STAGE 2: REAPER SKELETON -> COLAB L4 LIVE RE-PERFORMANCE =================
    print("=== Stage 2: Rendering Astra's Composed Skeleton via REAPER sfizz.vst3 ===", flush=True)
    skel_wav, skel_stems, ripped_layers = _render_composed_skeleton(score, work_dir)
    skel_info = sf.info(str(skel_wav))
    print(f"  [Composed Skeleton Ready] {skel_wav} ({skel_info.duration:.2f}s, tracks={list(skel_stems.keys())})", flush=True)

    print(
        f"=== Stage 2b: Colab L4 Live Re-Performance (mode={args.reperf_mode}, cover_strength={args.cover_strength}) ===",
        flush=True,
    )
    t_gpu0 = time.time()
    raw_reperf = work_dir / "raw_master.wav"
    cov_payload = colab_ace_client.build_task_payload(
        "cover",
        caption=reperf_caption,
        lyrics="[Instrumental]",
        bpm=bpm,
        keyscale=key,
        duration=round(skel_info.duration, 2),
        seed=args.seed,
        src_audio=skel_wav,
        audio_cover_strength=args.cover_strength,
    )
    gen_info = colab_ace_client.run_ace_task_async(
        out_wav=raw_reperf,
        payload=cov_payload,
        base_url=args.ace_url,
        timeout_secs=420,
    )
    print(f"  [Mode B Cover Done] {raw_reperf} in {round(time.time() - t_gpu0, 2)}s", flush=True)

    # Split Mode B cover into clean stems (used for cohesive studio Guitar/Piano/Other room blend)
    stems_dir = work_dir / "stems"
    split_info = ace_engine.split_and_clean_ace_master(raw_reperf, stems_dir)
    stem_files = {k: Path(v) for k, v in split_info["stems"].items()}

    if args.reperf_mode == "hybrid-bc":
        # Mode C Chained Iterative Lego on top of Astra's composed skeleton for massive isolated Drums, Bass, Strings, Brass!
        lego_dir = work_dir / "lego_chained"
        lego_dir.mkdir(parents=True, exist_ok=True)
        running_ctx = skel_wav
        lego_stems: dict[str, Path] = {}
        lego_times: dict[str, float] = {}
        for idx, (tr, name, desc) in enumerate(
            [
                ("drums", "Drums", "massive punchy live studio acoustic rock drum kit with cracking snare on 2 and 4 and booming concert timpani"),
                ("bass", "Bass", "tight centered mono rock bass guitar and deep sub-bass locked to the kick in D minor"),
                ("strings", "Strings", "soaring cinematic live symphony orchestra violins and driving spiccato cellos following the exact chord modulations in D minor"),
                ("brass", "Brass", "heroic live symphonic French horns, trombones, and brass fanfares punctuating the climaxes in D minor"),
            ],
            start=1,
        ):
            tl0 = time.time()
            out_p = lego_dir / f"{name}.wav"
            p_lego = colab_ace_client.build_task_payload(
                "lego",
                caption=f"{desc}, {int(round(bpm))} BPM, {key}, strictly instrumental, zero vocals",
                lyrics="[Instrumental]",
                bpm=bpm,
                keyscale=key,
                duration=round(skel_info.duration, 2),
                seed=args.seed + idx * 13,
                src_audio=running_ctx,
                lego_track=tr,
            )
            colab_ace_client.run_ace_task_async(
                out_wav=out_p, payload=p_lego, base_url=args.ace_url, timeout_secs=420
            )
            lego_times[name] = round(time.time() - tl0, 2)
            lego_stems[name] = out_p
            next_ctx = lego_dir / f"ctx_{idx}_{tr}.wav"
            lhd._mix_wavs_to_file([skel_wav, *lego_stems.values()], next_ctx)
            running_ctx = next_ctx
            print(f"  [Mode C Chained Lego {idx}/4] {name} done in {lego_times[name]}s", flush=True)

        # Replace thin Demucs Drums/Bass with massive Mode C Lego Drums/Bass, and add pure Lego Strings & Brass!
        stem_files["Drums"] = lego_stems["Drums"]
        stem_files["Bass"] = lego_stems["Bass"]
        stem_files["Strings"] = lego_stems["Strings"]
        stem_files["Brass"] = lego_stems["Brass"]
        gen_info["lego_times"] = lego_times
        # Update raw_master reference to the fused Mode B + Mode C pre-mix
        fused_ref = work_dir / "fused_bc_reference.wav"
        lhd._mix_wavs_to_file(
            [stem_files["Drums"], stem_files["Bass"], stem_files["Strings"], stem_files["Brass"], stem_files["Guitar"], stem_files["Other"]],
            fused_ref,
        )
        raw_reperf = fused_ref

    gen_info["elapsed_secs"] = round(time.time() - t_gpu0, 2)
    gen_info["backend"] = f"score-first-{args.reperf_mode}"
    gen_info["skeleton_wav"] = str(skel_wav)
    print(f"  [Colab L4 Stage 2b Total] {gen_info['elapsed_secs']}s", flush=True)

    theory = theory_arranger.analyze_audio_theory(raw_reperf, fallback_bpm=bpm)
    theory = lhd._apply_reference_blueprint(theory, args.reference)
    detected_key = str(theory.get("key") or key)
    print(
        f"  [Live Re-Perf Theory] detected_key={detected_key} (conf={theory['key_confidence']}) | "
        f"bpm={theory['detected_bpm']} | bars={theory['bars']}",
        flush=True,
    )

    # Pre-mix baseline (0 Astra tokens) combining L4 live stems (Vocals muted) + dry Bloomi_Guitar
    base_mix_plan = lhd._build_default_mix_plan(bpm, skel_info.duration)
    base_mix_plan["bars"] = int(theory["bars"])
    base_mix_plan["tracks"]["Vocals"] = {"gain_db": -60.0, "pan": 0.0, "fx": {}, "automation": []}
    for t in base_mix_plan["tracks"].values():
        t["automation"] = []
    base_mix_plan["tracks"]["Guitar"] = {
        "gain_db": -3.0,
        "pan": 0.14,
        "fx": {"highpass_hz": 160.0, "eq_mid_hz": 1850.0, "eq_mid_db": -2.0, "width": 1.18, "reverb_mix": 0.04},
        "automation": [],
    }
    base_mix_plan["tracks"]["Bloomi_Guitar"] = {
        "gain_db": -5.5,
        "pan": -0.18,
        "fx": {"highpass_hz": 180.0, "eq_mid_hz": 1850.0, "eq_mid_db": -2.2, "width": 1.18, "reverb_mix": 0.06},
        "automation": [],
    }
    base_mix_plan["tracks"]["Strings"] = {
        "gain_db": 0.5,
        "pan": -0.16,
        "fx": {"highpass_hz": 140.0, "width": 1.24, "reverb_mix": 0.10},
        "automation": [],
    }
    base_mix_plan["tracks"]["Brass"] = {
        "gain_db": 0.5,
        "pan": 0.16,
        "fx": {"highpass_hz": 130.0, "width": 1.18, "reverb_mix": 0.08},
        "automation": [],
    }
    base_dir = work_dir / "loop_1"
    best_master, best_stems, best_report, best_meta = lhd._render_mix_iteration(
        stem_files,
        base_mix_plan,
        base_dir,
        bpm=bpm,
        extra_layers=ripped_layers,
        mute_ace_vocals=True,
        use_transitions=False,
    )
    best_meta["audio_gate"] = lhd._gate(best_master, -14, theory, bpm)
    if not best_meta["audio_gate"]["passed"]:
        raise lhd.RejectedMaster(best_meta["audio_gate"]["failures"])
    best_dir = base_dir
    best_mix_plan = base_mix_plan
    MIX_PLAN_PATH.write_text(json.dumps(best_mix_plan, indent=2), encoding="utf-8")
    print(
        f"  [Baseline Live Re-Perf Mix] hit_score={best_report['hit_score']:.2f} | "
        f"LUFS={best_meta['lufs']} TP={best_meta['tp_dbtp']} cor_lo={best_meta['cor_lo']}",
        flush=True,
    )

    # Build bar-by-bar Soul dossier for Call 2
    dossier_stems = {k: p for k, (p, _) in ripped_layers.items() if Path(p).is_file()}
    for k_name in ("Guitar", "Bass", "Piano", "Other"):
        if k_name in stem_files and Path(stem_files[k_name]).is_file():
            dossier_stems[f"L4_{k_name}"] = Path(stem_files[k_name])
    dossier2 = lyras_soul.build_soul_dossier(
        repo_root=REPO,
        theory=theory,
        stem_wavs=dossier_stems,
        bpm=bpm,
        vocal_rule="STRICTLY INSTRUMENTAL: keep ACE Vocals muted (-60 dB).",
        ripped_vocals_only=True,
    )
    DOSSIER_PATH.write_text(json.dumps(dossier2, indent=2), encoding="utf-8")

    # ================= STAGE 3: ASTRA CALL 2 — AUDIO-TOKEN FINAL STUDIO MIX =================
    if not args.skip_astra_call2:
        print("=== Stage 3: Astra Call 2 — Audio-Token Listening & Final Studio Mix ===", flush=True)
        council_brief = build_council_brief("full", hit_dna=hit_dna, min_score=8)
        soul_block2 = lyras_soul.format_call2_soul_prompt(dossier2)
        call2_prompt = (
            f"Use your audio-token capabilities to directly listen to:\n"
            f"1) Your composed REAPER skeleton: {skel_wav}\n"
            f"2) The Colab L4 Live Re-Performance master: {raw_reperf}\n"
            f"3) The current mastered mix: {best_master}\n"
            f"4) The cleaned L4 stems in {stems_dir} (Drums, Bass, Guitar, Piano, Other) and dry Bloomi_Guitar.\n"
            f"Grid: key={detected_key} (composed {key}), bpm={bpm:.1f}, bars={theory['bars']}.\n"
            "STRICT: Keep Vocals muted (-60 dB). Do NOT mute the live L4 Drums/Bass/Guitar/Other unless a specific stem is broken — "
            "sculpt them into a massive, wide, dynamic You Face Louis Guiabern + Blooming Villain concert-hall rock-symphony master!\n"
            f"{soul_block2}\n\n"
            f"{council_brief}\n\n"
            "IN THIS SINGLE DECISIVE TURN:\n"
            "1. Listen to the audio and write `exports/studio_council_log.json` (honest grades for all 4 chairs).\n"
            "2. Refine `exports/hybrid_mix_plan.json` (track gain_db, pan, fx, smooth automation across Drums, Bass, Guitar, Piano, Other, "
            "and Bloomi_Guitar — plus optional accent `midi_tracks` ONLY if the live L4 stems need extra Timpani/Brass/Strings punctuation).\n"
            "Stop immediately after writing both JSON files."
        )
        lhd._run_astra_turn(call2_prompt, EXPORTS / "logs" / "score_first_astra_call2.log", timeout_secs=600)

        if COUNCIL_LOG_PATH.is_file():
            fmt_errs, vetoed = validate_council_log(
                COUNCIL_LOG_PATH,
                required_chairs=("pocket_chair", "architect_chair", "hook_chair", "mix_chair"),
                min_score=8,
            )
            if fmt_errs or vetoed:
                print(f"[Council notes] errs={fmt_errs} vetoed={vetoed}", flush=True)

        if MIX_PLAN_PATH.is_file():
            astra_plan = json.loads(MIX_PLAN_PATH.read_text(encoding="utf-8"))
            astra_layers = dict(ripped_layers)
            raw_midi = astra_plan.get("midi_tracks")
            if isinstance(raw_midi, list) and raw_midi:
                real_midi = theory_arranger.filter_real_studio_midi_tracks(raw_midi)
                if real_midi:
                    v_post = lyras_soul.verify_soul_composition(
                        astra_plan, dossier2, instrument_ranges=INSTRUMENT_RANGES
                    )
                    if lyras_soul.require_verified_midi(v_post).get("hard_failure"):
                        raise RuntimeError(v_post["hard_failure"])
                    VERIFIER_REPORT_PATH.write_text(json.dumps(v_post, indent=2), encoding="utf-8")
                    print(
                        f"  [Lyra's Soul Call 2 Verifier] passed={v_post['passed']} | violations={v_post['violation_count']}",
                        flush=True,
                    )
                    try:
                        astra_vst = work_dir / "vst3_astra"
                        if astra_vst.exists():
                            shutil.rmtree(astra_vst)
                        rendered = _render_reaper_stems(
                            real_midi, bpm=bpm, bars=int(theory["bars"]), workdir=astra_vst
                        )
                        fx_map = {t["name"]: dict(t.get("fx") or {}) for t in real_midi}
                        for t_name, wav_p in rendered:
                            astra_layers[t_name] = (wav_p, fx_map.get(t_name, {}))
                        print(f"  [Astra Accent MIDI] Rendered {[n for n, _ in rendered]} via sfizz.vst3", flush=True)
                    except Exception as exc:
                        print(f"  [Astra MIDI render fallback] {exc}", flush=True)

            a_dir = work_dir / "loop_astra"
            a_master, a_stems, a_rep, a_meta = lhd._render_mix_iteration(
                stem_files,
                astra_plan,
                a_dir,
                bpm=bpm,
                extra_layers=astra_layers,
                mute_ace_vocals=True,
                use_transitions=bool(astra_plan.get("transitions")),
            )
            print(
                f"  [Astra Call 2 Final Mix] hit_score={a_rep['hit_score']:.2f} | "
                f"LUFS={a_meta['lufs']} TP={a_meta['tp_dbtp']} cor_lo={a_meta['cor_lo']} | issues={a_rep['issues']}",
                flush=True,
            )
            a_meta["audio_gate"] = lhd._gate(a_master, -14, theory, bpm)
            best_dir, best_stems, best_report, best_meta, best_mix_plan = (
                a_dir,
                a_stems,
                a_rep,
                a_meta,
                astra_plan,
            )
            ripped_layers = astra_layers

    # ================= STAGE 4: PUBLISH NATIVE LYRA MULTITRACK SESSION =================
    print("=== Stage 4: Publishing Lyra Multitrack Session ===", flush=True)
    pub_dir = lhd._publish_session(
        title=title,
        bpm=bpm,
        key=detected_key,
        plan={"title": title, "bpm": bpm, "key": key, "caption": reperf_caption},
        mix_plan=best_mix_plan,
        best_dir=best_dir,
        best_report=best_report,
        audio_meta=best_meta,
        best_stems=best_stems,
        theory=theory,
        registered_pack=None,
    )
    summary = {
        "session_id": pub_dir.name,
        "session_dir": str(pub_dir),
        "title": title,
        "bpm": bpm,
        "key": detected_key,
        "composed_key": key,
        "architecture": "score-first-colab-l4-reperformance",
        "hit_score": best_report["hit_score"],
        "meter": best_meta,
        "extra_layers": list(ripped_layers.keys()),
        "gen_info": gen_info,
    }
    SUMMARY_PATH.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"PUBLISHED_SCORE_FIRST_SESSION={pub_dir}", flush=True)
    print(json.dumps(summary, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
