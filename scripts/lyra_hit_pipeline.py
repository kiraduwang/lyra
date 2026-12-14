"""Real-time Living Studio Council & Astra 6.3 hit pipeline for Lyra.

Modes:
  --mode live-hit (primary):
      Turn 0: Hit DNA check (reuses valid hit_dna_report.json unless --fresh-dna) +
              Living Studio Council Pocket brief -> compose Phase 1 Pocket (Drums + Bass ONLY) -> render p1_pocket.
      Turn 1: Pocket Chair audio audition of p1_pocket -> refine groove -> layer studio-cleaned Heavy Guitar +
              1 catchy Hook (Rule-of-3 Anti-Mud <= 4 pitched tracks) -> render p2_hook.
      Turn 2: All 4 Living Studio Chairs audition p2_hook + solo stems -> grade in studio_council_log.json
              (veto < 8/10 triggers automatic fix) -> polish FX -> lint -> publish A/B session.
  --mode nucleus:
      2-pass 8-bar Chorus Loop (hook stage) -> publish.
  --mode expand:
      Expand exports/nucleus_score.json into < 2:00 (48-56 bar) full arrangement -> publish.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess as sp
import sys
import time
import traceback
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO = SCRIPTS_DIR.parent
WORKERS_DIR = REPO / "workers" / "stem-separator"
for p in (str(SCRIPTS_DIR), str(WORKERS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from astra_daw import find_py_exe, render_score_dir  # noqa: E402
from living_studio import build_council_brief, validate_council_log  # noqa: E402
from music_linter import lint_score  # noqa: E402

SCORE_PATH = REPO / "exports" / "astra_score.json"
NUCLEUS_SCORE_PATH = REPO / "exports" / "nucleus_score.json"
LISTEN_LOG_PATH = REPO / "exports" / "astra_listen_log.json"
COUNCIL_LOG_PATH = REPO / "exports" / "studio_council_log.json"
HIT_DNA_PATH = REPO / "exports" / "references" / "hits" / "hit_dna_report.json"
SUMMARY_PATH = REPO / "exports" / "hit_pipeline_summary.json"
DNA_KEYS = ("charli_billie_guess", "mj_billie_jean", "wet_leg_mangetout", "blooming_villain")
QUOTA_MARKERS = (
    "usage limit",
    "out of codex",
    "insufficient_quota",
    "rate limit",
    "try again at",
)


def _find_codex_exe() -> Path:
    env_codex = os.environ.get("LYRA_CODEX_EXE")
    if env_codex and Path(env_codex).is_file():
        return Path(env_codex)
    local_app = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
    candidate = local_app / "Programs" / "OpenAI" / "Codex" / "bin" / "codex.exe"
    if candidate.is_file():
        return candidate
    return Path("codex.exe")


def _parse_mm_ss(ts: str) -> float | None:
    m = re.match(r"^\s*(\d+):(\d{2})(?:\.\d+)?\s*$", str(ts))
    if not m:
        return None
    return int(m.group(1)) * 60 + int(m.group(2))


def _load_json(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def validate_listen_log(required_keys: tuple[str, ...], require_rendered_review: bool = False) -> list[str]:
    errs: list[str] = []
    llog = _load_json(LISTEN_LOG_PATH)
    if llog is None:
        return ["Missing or invalid exports/astra_listen_log.json (direct audio listening proof required)."]

    for key in required_keys:
        entries = llog.get(key)
        if not isinstance(entries, list) or len(entries) < 2:
            errs.append(f"astra_listen_log.json['{key}'] must contain >= 2 timestamped audible observations.")
            continue
        for item in entries[:6]:
            t_str = item.get("timestamp") or item.get("mm_ss") or item.get("at") if isinstance(item, dict) else None
            if _parse_mm_ss(str(t_str or "")) is None:
                errs.append(f"Invalid mm:ss timestamp in astra_listen_log['{key}']: {t_str!r}")

    if require_rendered_review:
        rev = llog.get("rendered_master_review")
        if not isinstance(rev, dict) or len(rev.get("weak_spots", [])) < 2:
            errs.append(
                "astra_listen_log.json['rendered_master_review']['weak_spots'] must list >= 2 mm:ss findings "
                "from directly listening to the rendered preview WAVs."
            )
    return errs


def validate_candidate(
    stage: str,
    required_listen_keys: tuple[str, ...],
    required_chairs: tuple[str, ...] = (),
    require_hit_dna: bool = False,
    require_rendered_review: bool = False,
    require_stem: str | None = None,
    min_chair_score: int = 8,
) -> list[str]:
    errs = validate_listen_log(required_listen_keys, require_rendered_review=require_rendered_review)
    if require_hit_dna:
        dna = _load_json(HIT_DNA_PATH)
        if dna is None:
            errs.append("Missing or invalid exports/references/hits/hit_dna_report.json.")
        else:
            for k in DNA_KEYS:
                if k not in dna:
                    errs.append(f"hit_dna_report.json missing key '{k}'.")

    if required_chairs:
        fmt_errs, vetoed = validate_council_log(
            COUNCIL_LOG_PATH, required_chairs=required_chairs, min_score=min_chair_score
        )
        errs.extend(fmt_errs)
        errs.extend([f"COUNCIL VETO: {v}" for v in vetoed])

    score = _load_json(SCORE_PATH)
    if score is None:
        errs.append("Missing or invalid exports/astra_score.json.")
        return errs

    errs.extend(
        lint_score(
            score,
            repo_root=REPO,
            stage=stage,
            require_stem=require_stem,
            check_chroma=True,
        )
    )
    return errs


def run_astra(prompt: str) -> tuple[bool, bool, str]:
    env = os.environ.copy()
    for k in ("OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL"):
        env.pop(k, None)
    cmd = [
        str(_find_codex_exe()),
        "exec",
        "--skip-git-repo-check",
        "--sandbox",
        "workspace-write",
        "--model",
        "gpt-6.3-astra",
        "-c",
        'forced_login_method="chatgpt"',
        "-c",
        'web_search="disabled"',
        "-c",
        'model_reasoning_effort="medium"',
        "--color",
        "never",
        "-",
    ]
    res = sp.run(
        cmd,
        input=prompt,
        text=True,
        capture_output=True,
        cwd=str(REPO),
        env=env,
        timeout=900,
    )
    txt = (res.stdout or "") + "\n" + (res.stderr or "")
    low = txt.lower()
    hit_quota = any(q in low for q in QUOTA_MARKERS)
    return res.returncode == 0, hit_quota, txt


def _invoke_with_repair(
    prompt: str,
    stage: str,
    required_listen_keys: tuple[str, ...],
    required_chairs: tuple[str, ...] = (),
    require_hit_dna: bool = False,
    require_rendered_review: bool = False,
    require_stem: str | None = None,
    max_repairs: int = 2,
) -> tuple[bool, bool]:
    cur_prompt = prompt
    py_exe = find_py_exe()
    for attempt in range(max_repairs + 1):
        ok, hit_quota, out_txt = run_astra(cur_prompt)
        if hit_quota:
            return False, True
        if not ok:
            print(f"Astra exited non-zero on attempt {attempt + 1}:\n{out_txt[-1000:]}", flush=True)
        errs = validate_candidate(
            stage=stage,
            required_listen_keys=required_listen_keys,
            required_chairs=required_chairs,
            require_hit_dna=require_hit_dna,
            require_rendered_review=require_rendered_review,
            require_stem=require_stem,
        )
        if not errs:
            return True, False
        print(f"Gate/Council check failed (attempt {attempt + 1}/{max_repairs + 1}): {errs}", flush=True)
        stem_flag = f" --require-stem {require_stem}" if require_stem else ""
        cur_prompt = (
            "Your outputs FAILED Living Studio Council / linter gates. Fix EVERY item below directly:\n"
            + "\n".join(f"- {e}" for e in errs)
            + f'\n\nSelf-verify score with: "{py_exe}" workers/stem-separator/music_linter.py '
            + f"exports/astra_score.json --stage {stage}{stem_flag}\n"
            + "Reply FIXED_READY once exit code is 0 and all active Chairs reach >= 8/10."
        )
    return False, False


def _shared_daw_rules() -> str:
    return (
        "Read `crates/lyra-composer/src/producer.md` & `workers/stem-separator/music_linter.py`.\n"
        "LIVING STUDIO & MODERN DAW PRODUCTION RULES:\n"
        "- PALETTE: All real REAPER `sfizz.vst3` instruments (`sfz_drums_full`, `sfz_drums`, `sfz_bass`, `sfz_contrabass`, `sfz_tuba`, "
        "`sfz_strings`, `sfz_violin_spic`, `sfz_cello_spic`, `sfz_brass`, `sfz_trumpet`, `sfz_trombone`, `sfz_organ`, `sfz_piano`, `sfz_harp`) "
        "+ `Vital.vst3` (`sub_bass`, `keys_rhodes`, `lead_pluck`, `cathedral_pad`, `drum_*`) + studio-cleaned ripped instrument/vocal stems in "
        "`exports/stems/` (`blooming_villain/cleaned/`, `vino_tinto/cleaned/`, `louis_guiabern/cleaned/`). Zero arbitrary bans—any instrument or vocal "
        "meshes when in-key and well-mixed; `stem_cleaner.py` auto-cleans bleed on stems (`cleaned/*.wav`).\n"
        "- PER-TRACK STUDIO FX (`fx` dict on any midi_track or stem_track): Dial in `highpass_hz`, `lowpass_hz`, "
        "`eq_low_db`, `eq_mid_db`, `eq_mid_hz`, `eq_high_db`, `drive` (0..1 warm saturation), `comp_amount` (0..1 punch), "
        "`width` (0..1.6, keep bass width=0.0!), `sidechain_db` (0..8 kick pocket ducking on bass/pads), `delay_mix` (0..0.35), `delay_div`, `reverb_mix` (0..0.45).\n"
        "- MONO BASS & TURNAROUND: Zero polyphonic overlap (>0.35 steps) on bass tracks + real pitch turnaround.\n"
        "- HUMAN POCKET: Drums velocity stdev >= 5.0 & >= 15% off-beats; melodic tracks velocity stdev >= 4.0 & >= 20% off-beats.\n"
        "- VOCALS-OVER-FULL-BAND & TRUE FUSION LAW: Vocals/Choir ALWAYS go OVER the locked Beat + Bass + Heavy Guitar + Hook "
        "(up to 7 non-vocal backing tracks; vocals NEVER eat backing slots!). Every stem track needs >= 4.0s sustained phrases, "
        "every vocal bar needs >= 3 simultaneous instrumental tracks underneath, and multi-stem scores MUST overlap >= 4 bars "
        "simultaneously in the Choruses—ZERO Piano -> Guitar -> Choir turn-taking or 1-bar pop-ins! Carve 1-3.2 kHz EQ & pan wide instead.\n"
        "- BEAT-GRID WARPING (`target_bars`) & ZERO RUBATO COLLISIONS: Never paste two raw un-warped 19-second rubato recordings straight over each other! Lock stem phrases to the grid via `target_bars` (e.g. 2 or 4 bars at a time via Rubberband) or slice short 1-2 bar beat-warped motifs so every transient lands tight with the kit.\n"
        "- STUDIO TRANSITIONS & AUTOMATION (MANDATORY FOR CHORUSES/DROPS): Never drop Vocals/Choir in cold over 85 ms! Add top-level `transitions` array with `{\"kind\": \"reverse_swell\", \"at_bar\": 16, \"bars_len\": 1.5, \"source_wav\": \"...\", \"source_start_secs\": ...}`, `\"riser\"`, and `\"impact\"`, PLUS per-track `automation` (`{\"param\": \"gain_db\" | \"lowpass_hz\", \"from_bar\": ..., \"to_bar\": ..., \"from_val\": ..., \"to_val\": ...}`) so energy sweeps up smoothly into every drop!\n"
        "- SPEED DISCIPLINE: Do at most 1-2 self-preview renders per turn (never 8-9 renders in one turn) so the full session finishes in ~2-4 minutes without burning quota.\n"
        "- NOTE SCHEMA: MIDI notes use `{step, pitch, duration_steps, velocity}` (16 steps = 1 bar). Stem placements use "
        "`{at_bar, source_start_secs, duration_secs, target_bars, pitch_semitones, gain_db, fade_in_secs, fade_out_secs}` (`dur >= 1.5s`, max stem phrase `>= 4.0s`, `|shift| <= 2.0`, `fade >= 0.08/0.12`, >= 2 MIDI tracks active).\n"
    )


def _has_valid_existing_dna() -> bool:
    dna = _load_json(HIT_DNA_PATH)
    if dna is None or not all(k in dna for k in DNA_KEYS):
        return False
    return len(validate_listen_log(DNA_KEYS, require_rendered_review=False)) == 0


def run_live_hit(require_stem: str | None, fresh_dna: bool = False) -> int:
    prev_current = None
    cur_txt = REPO / "exports" / "current.txt"
    if cur_txt.is_file():
        prev_current = cur_txt.read_text(encoding="utf-8").strip() or None

    reuse_dna = (not fresh_dna) and _has_valid_existing_dna()
    if SCORE_PATH.exists():
        SCORE_PATH.unlink()
    if COUNCIL_LOG_PATH.exists():
        COUNCIL_LOG_PATH.unlink()
    if not reuse_dna:
        for p in (LISTEN_LOG_PATH, HIT_DNA_PATH):
            if p.exists():
                p.unlink()

    py_exe = find_py_exe()
    stem_target = require_stem or "blooming_villain"
    dna_existing = _load_json(HIT_DNA_PATH) if reuse_dna else None
    council_pocket = build_council_brief("pocket", hit_dna=dna_existing)

    # --- TURN 0: HIT DNA + POCKET ---
    if reuse_dna:
        print("=== Turn 0: Reusing Verified Hit DNA + Composing Phase 1 Pocket ===", flush=True)
        immersion_block = (
            "PHASE 0 SKIP (HIT DNA ALREADY VERIFIED): Read the completed Hit DNA insights in `exports/references/hits/hit_dna_report.json` "
            "and `exports/astra_listen_log.json`, and listen briefly to studio-cleaned heavy guitar `exports/stems/blooming_villain/cleaned/Guitar.wav` "
            "(if present, or `Guitar.wav`) + `meta.json` so your Phase 1 Pocket locks to its exact tempo/key!\n"
        )
    else:
        print("=== Turn 0: Astra Hit DNA Immersion + Phase 1 Pocket ===", flush=True)
        immersion_block = (
            "1. LISTEN directly with your audio tokens to ALL 4 reference recordings + `exports/references/hits/hits_metrics.json` & `exports/stems/blooming_villain/meta.json`:\n"
            "   - `exports/references/hits/charli_billie_guess.wav`\n"
            "   - `exports/references/hits/mj_billie_jean.wav`\n"
            "   - `exports/references/hits/wet_leg_mangetout.wav`\n"
            "   - `exports/stems/blooming_villain/cleaned/Guitar.wav` (plus `Other.wav`, `Bass.wav`, `Drums.wav`)\n"
            "2. Write `exports/references/hits/hit_dna_report.json` with keys `charli_billie_guess`, `mj_billie_jean`, `wet_leg_mangetout`, `blooming_villain`.\n"
            "3. Write `exports/astra_listen_log.json` logging >= 2 `mm:ss` observations for EACH of those 4 keys.\n"
        )

    prompt_t0 = (
        "YOU ARE ASTRA 6.3 + THE LIVING STUDIO COUNCIL INSIDE LYRA DAW.\n"
        + immersion_block
        + "\n"
        + council_pocket
        + "\n\nTASK: Compose ONLY the **8-bar Pocket Foundation (Drums + Bass ONLY, <= 3 tracks, `bars: 8`, `sketch_mode: true`)** "
        "in `exports/astra_score.json` tuned cleanly to stack `blooming_villain/Guitar.wav` next turn (within +/-2 st), plus record `pocket_chair` expectations in `exports/studio_council_log.json`.\n"
        + _shared_daw_rules()
        + f'\nVerify Stage Pocket with: `"{py_exe}" workers/stem-separator/music_linter.py exports/astra_score.json --stage pocket`\nReply POCKET_READY.'
    )
    ok0, q0 = _invoke_with_repair(
        prompt_t0,
        stage="pocket",
        required_listen_keys=DNA_KEYS,
        require_hit_dna=True,
        require_rendered_review=False,
        require_stem=None,
    )
    if q0:
        SUMMARY_PATH.write_text(json.dumps({"status": "paused_quota", "turn": 0}, indent=2), encoding="utf-8")
        return 2
    if not ok0:
        return 1

    print("=== Render 1: Rendering p1_pocket via REAPER + DAW FX ===", flush=True)
    sc_pocket = json.loads(SCORE_PATH.read_text(encoding="utf-8"))
    m_p1, rep_p1 = render_score_dir(
        sc_pocket, out_dir=REPO / "exports" / "live_preview" / "p1_pocket", stage="pocket", clean_out=True
    )
    print(f"p1_pocket rendered: {json.dumps(m_p1)}", flush=True)

    # --- TURN 1: POCKET CHAIR AUDIT -> LAYER HEAVY GUITAR + HOOK ---
    dna_loaded = _load_json(HIT_DNA_PATH)
    council_hook = build_council_brief("hook", hit_dna=dna_loaded)
    prompt_t1 = (
        "PHASE 2 — LIVE LIVING-COUNCIL AUDITION & LAYER BUILD (POCKET -> CLEANED HEAVY GUITAR RIFF + HOOK)\n\n"
        f"Your 8-bar Pocket rendered into `exports/live_preview/p1_pocket/Lyra Master.wav` (plus individual tracks in `exports/live_preview/p1_pocket/`).\n"
        f"Metrics: {json.dumps(m_p1)}\nForensics:\n{rep_p1}\n\n"
        + council_hook
        + "\n\nREQUIRED LIVE STEPS:\n"
        "1. LISTEN directly with your audio tokens to `exports/live_preview/p1_pocket/Lyra Master.wav` & individual Drum/Bass WAVs.\n"
        "2. Add `'p1_pocket'` to `exports/astra_listen_log.json` with >= 2 `mm:ss` observations, and update `exports/studio_council_log.json` with `pocket_chair`'s honest grade of `p1_pocket`.\n"
        "3. Refine Drums + Bass if needed, AND layer:\n"
        f"   - **Studio-Cleaned Heavy Guitar (`exports/stems/{stem_target}/Guitar.wav`)**: score_engine auto-loads `cleaned/Guitar.wav`! Stack it continuously inside your band (`duration_secs >= 1.5`, `|pitch_semitones| <= 2.0`, smooth fades >= 0.08/0.12s, custom `fx` like `highpass_hz: 115`, `eq_mid_db: -2.0 @ 320Hz`, `eq_high_db: 2.0`, `drive: 0.30`, `width: 1.25`, `reverb_mix: 0.07`). You may also pair `Other.wav` / `Vocals.wav` / `sfz_piano` / `keys_rhodes` if helpful.\n"
        "   - **ONE memorable, space-filled Catchy Hook / Lead** stacked cleanly (up to 7 non-vocal pitched tracks; multi-stems MUST sustain >= 4.0s & overlap >= 4 bars!).\n"
        "4. SPEED DISCIPLINE: Do at most 1-2 self-preview renders per turn (the pipeline renders `p2_hook` right after you finish Turn 1).\n"
        + _shared_daw_rules()
        + f'\nVerify Stage Hook with: `"{py_exe}" workers/stem-separator/music_linter.py exports/astra_score.json --stage hook --require-stem {stem_target}`\nReply HOOK_PREVIEW_READY.'
    )
    print("=== Turn 1: Pocket Chair Auditing p1_pocket & Layering Heavy Guitar + Hook ===", flush=True)
    ok1, q1 = _invoke_with_repair(
        prompt_t1,
        stage="hook",
        required_listen_keys=("p1_pocket",),
        required_chairs=("pocket_chair",),
        require_hit_dna=True,
        require_rendered_review=False,
        require_stem=stem_target,
    )
    if q1:
        SUMMARY_PATH.write_text(json.dumps({"status": "paused_quota", "turn": 1}, indent=2), encoding="utf-8")
        return 2
    if not ok1:
        return 1

    print("=== Render 2: Rendering p2_hook via REAPER + Studio Stem Cleaner + DAW FX ===", flush=True)
    sc_hook1 = json.loads(SCORE_PATH.read_text(encoding="utf-8"))
    m_h1, rep_h1 = render_score_dir(
        sc_hook1,
        out_dir=REPO / "exports" / "live_preview" / "p2_hook",
        stage="hook",
        require_stem=stem_target,
        clean_out=True,
    )
    print(f"p2_hook rendered: {json.dumps(m_h1)}", flush=True)

    # --- TURN 2: ALL 4 LIVING CHAIRS AUDIT -> FINAL POLISH ---
    all_chairs = ("pocket_chair", "architect_chair", "hook_chair", "mix_chair")
    prompt_t2 = (
        "PHASE 3 — FULL LIVING STUDIO COUNCIL AUDIT & VETO PASS (P2_HOOK -> PUBLISH)\n\n"
        f"Your stacked Heavy Guitar + Hook preview rendered into `exports/live_preview/p2_hook/Lyra Master.wav` (plus stem WAVs in `exports/live_preview/p2_hook/`).\n"
        f"Metrics: {json.dumps(m_h1)}\nForensics:\n{rep_h1}\n\n"
        + council_hook
        + "\n\nREQUIRED FINAL COUNCIL ACTIONS (ANTI-CHEAT & VETO < 8/10 ENFORCED):\n"
        "1. LISTEN directly with your audio tokens to `exports/live_preview/p2_hook/Lyra Master.wav` AND solo track WAVs.\n"
        "2. Add `'rendered_master_review'` to `exports/astra_listen_log.json` (`weak_spots`: >= 2 `mm:ss` timestamped flaws heard in `p2_hook`).\n"
        "3. Populate ALL 4 Living Chairs (`pocket_chair`, `architect_chair`, `hook_chair`, `mix_chair`) in `exports/studio_council_log.json` with honest `score` (1..10), `heard`, and `action` (including `hook_chair`'s Radical Subtraction mute/carve!).\n"
        "4. Fix EVERY flaw in `exports/astra_score.json` (groove, turnaround, heavy guitar punch & tonal mesh, hook rests, per-track `fx` EQ/drive/sidechain/width/delay/reverb) until EVERY Chair scores `>= 8/10` and `music_linter.py` passes cleanly!\n"
        "5. SPEED DISCIPLINE: Keep self-previews to at most 1-2 renders so we publish fast before burning quota.\n"
        + f'\nVerify Stage Hook with: `"{py_exe}" workers/stem-separator/music_linter.py exports/astra_score.json --stage hook --require-stem {stem_target}`\nReply FINAL_HIT_READY.'
    )
    print("=== Turn 2: All 4 Living Chairs Auditing p2_hook & Final Polish ===", flush=True)
    ok2, q2 = _invoke_with_repair(
        prompt_t2,
        stage="hook",
        required_listen_keys=("p1_pocket",),
        required_chairs=all_chairs,
        require_hit_dna=True,
        require_rendered_review=True,
        require_stem=stem_target,
    )
    if q2:
        SUMMARY_PATH.write_text(
            json.dumps({"status": "paused_quota", "turn": 2, "p2_hook": m_h1}, indent=2), encoding="utf-8"
        )
        return 2
    if not ok2:
        return 1

    print("=== Final Publish: Rendering & Setting exports/current.txt ===", flush=True)
    sc_final = json.loads(SCORE_PATH.read_text(encoding="utf-8"))
    sess_id = f"session-{time.time_ns()}"
    out_dir = REPO / "exports" / sess_id
    m_pub, _ = render_score_dir(
        sc_final,
        out_dir=out_dir,
        stage="hook",
        before_id=prev_current,
        require_stem=stem_target,
        clean_out=False,
    )
    (REPO / "exports" / "current.txt").write_text(sess_id, encoding="utf-8")
    NUCLEUS_SCORE_PATH.write_text(json.dumps(sc_final, indent=2), encoding="utf-8")
    council_snapshot = _load_json(COUNCIL_LOG_PATH) or {}
    summary = {
        "status": "completed",
        "mode": "live-hit",
        "winner": sess_id,
        "before": prev_current,
        "reused_dna": reuse_dna,
        "p1_pocket": m_p1,
        "p2_hook": m_h1,
        "published": m_pub,
        "council": council_snapshot,
    }
    SUMMARY_PATH.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"COMPLETED (live-hit). Winner: {sess_id} (A/B before: {prev_current})", flush=True)
    return 0


def run_full_hit(require_stem: str | None, brief: str = "") -> int:
    prev_current = None
    cur_txt = REPO / "exports" / "current.txt"
    if cur_txt.is_file():
        prev_current = cur_txt.read_text(encoding="utf-8").strip() or None

    for p in (SCORE_PATH, COUNCIL_LOG_PATH):
        if p.exists():
            p.unlink()

    py_exe = find_py_exe()
    stem_target = require_stem or "dies_irae"
    dna_loaded = _load_json(HIT_DNA_PATH)
    council_full = build_council_brief("full", hit_dna=dna_loaded)
    brief_text = brief.strip() or (
        f"Epic < 2:00 (48-56 bar) Boss Battle Hit Song anchored by studio-cleaned `{stem_target}` stems "
        "(choral chanting/vocals + rock/orchestral fusion), punching drums/bass pocket, Radical Subtraction "
        "Verse-2 tension drop, and an unforgettable Chorus 2 *tochka* climax."
    )

    # --- TURN 1: COMPOSE FULL < 2:00 BOSS HIT SONG ---
    prompt_t1 = (
        f"YOU ARE ASTRA 6.3 + THE LIVING STUDIO COUNCIL — FULL SONG CREATION (`STAGE=FULL`, < 2:00).\n"
        f"CREATIVE BRIEF: {brief_text}\n\n"
        f"1. LISTEN directly with your audio tokens to `exports/stems/{stem_target}/cleaned/Vocals.wav` "
        f"(plus check `exports/stems/{stem_target}/meta.json` for key/BPM/tuning_cents and top windows; also inspect "
        f"`exports/stems/{stem_target}/cleaned/` instrumental stems and optionally `exports/stems/blooming_villain/cleaned/Guitar.wav`). "
        "Note any tuning offset (e.g. `dies_irae` `-38 cents` -> compensate via subtle `pitch_semitones` within `+/- 2.0` if needed so it locks cleanly in-key!).\n"
        f"2. Update `exports/astra_listen_log.json` keeping existing entries and adding `{stem_target}` with >= 2 `mm:ss` observations.\n"
        "3. Compose a COMPLETE **48–56 bar (`bars` in `48..56`, `sketch_mode: false`, `bars * 240 / bpm < 120.0` seconds)** song in `exports/astra_score.json`:\n"
        "   - Section Arc (Synthesized Like `Short Fuse`!): Intro Pocket -> Verse 1 -> Chorus 1 (Full Band + Heavy Guitar >=6s + *Dies Irae* Vocals ALL PLAYING TOGETHER OVER THE BEAT!) -> "
        "Verse 2 (Radical Subtraction half-time drop) -> Chorus 2 (*Tochka* Climax: Drums Ride + Mono Bass + Piano/Strings + Heavy Guitar + *Dies Irae* Choir ALL FUSED TOGETHER >= 6s, `>= 4` overlapping Choir+Guitar bars) -> Tight Outro.\n"
        "   - Keep `<= 7` non-vocal pitched tracks per bar, vocals NEVER count against instrument slots, NEVER banish Heavy Guitar to 1-bar pop-ins, carve `1-3.2 kHz` pocket via stereo panning + `fx` EQ.\n"
        "   - SPEED DISCIPLINE: Do at most 1-2 self-preview renders so Turn 1 finishes fast.\n\n"
        + council_full
        + "\n\n"
        + _shared_daw_rules()
        + f'\nVerify Stage Full with: `"{py_exe}" workers/stem-separator/music_linter.py exports/astra_score.json --stage full --require-stem {stem_target}`\nReply FULL_DRAFT_READY.'
    )
    print(f"=== Turn 1 (full-hit): Astra Composing < 2:00 Boss Song ({stem_target}) ===", flush=True)
    ok1, q1 = _invoke_with_repair(
        prompt_t1,
        stage="full",
        required_listen_keys=(stem_target,),
        required_chairs=(),
        require_hit_dna=False,
        require_rendered_review=False,
        require_stem=stem_target,
    )
    if q1:
        SUMMARY_PATH.write_text(json.dumps({"status": "paused_quota", "mode": "full-hit", "turn": 1}, indent=2), encoding="utf-8")
        return 2
    if not ok1:
        return 1

    print("=== Render 1: Rendering p1_full via REAPER + Studio Stem Cleaner + DAW FX ===", flush=True)
    sc_full1 = json.loads(SCORE_PATH.read_text(encoding="utf-8"))
    m_f1, rep_f1 = render_score_dir(
        sc_full1,
        out_dir=REPO / "exports" / "live_preview" / "p1_full",
        stage="full",
        require_stem=stem_target,
        clean_out=True,
    )
    print(f"p1_full rendered: {json.dumps(m_f1)}", flush=True)

    # --- TURN 2: ALL 4 LIVING CHAIRS AUDIT -> FINAL POLISH ---
    all_chairs = ("pocket_chair", "architect_chair", "hook_chair", "mix_chair")
    prompt_t2 = (
        f"PHASE 2 — FULL LIVING STUDIO COUNCIL AUDIT & VETO PASS (`STAGE=FULL`, {stem_target})\n\n"
        f"Your full < 2:00 song rendered into `exports/live_preview/p1_full/Lyra Master.wav` (plus stem WAVs in `exports/live_preview/p1_full/`).\n"
        f"Metrics: {json.dumps(m_f1)}\nForensics:\n{rep_f1}\n\n"
        + council_full
        + "\n\nREQUIRED FINAL COUNCIL ACTIONS (ANTI-CHEAT & VETO < 8/10 ENFORCED):\n"
        "1. LISTEN directly with your audio tokens to `exports/live_preview/p1_full/Lyra Master.wav` AND solo track WAVs.\n"
        "2. Update `exports/astra_listen_log.json` setting `'rendered_master_review'` (`weak_spots`: >= 2 `mm:ss` findings across transitions, vocal tuning/mesh, pocket, or climax lift).\n"
        "3. Populate ALL 4 Living Chairs (`pocket_chair`, `architect_chair`, `hook_chair`, `mix_chair`) in `exports/studio_council_log.json` with honest `score` (1..10), `heard`, and `action` (including `hook_chair`'s Radical Subtraction move).\n"
        "4. Fix EVERY flaw in `exports/astra_score.json` (tuning/mesh, transitions, fills, climax contrast, per-track `fx`) until all 4 Chairs reach `>= 8/10` and `music_linter.py` passes cleanly!\n"
        "5. SPEED DISCIPLINE: Keep self-previews to at most 1-2 renders so we publish quickly.\n"
        + f'\nVerify Stage Full with: `"{py_exe}" workers/stem-separator/music_linter.py exports/astra_score.json --stage full --require-stem {stem_target}`\nReply FULL_FINAL_READY.'
    )
    print("=== Turn 2 (full-hit): All 4 Living Chairs Auditing p1_full & Final Polish ===", flush=True)
    ok2, q2 = _invoke_with_repair(
        prompt_t2,
        stage="full",
        required_listen_keys=(stem_target,),
        required_chairs=all_chairs,
        require_hit_dna=False,
        require_rendered_review=True,
        require_stem=stem_target,
    )
    if q2:
        SUMMARY_PATH.write_text(
            json.dumps({"status": "paused_quota", "mode": "full-hit", "turn": 2, "p1_full": m_f1}, indent=2),
            encoding="utf-8",
        )
        return 2
    if not ok2:
        return 1

    print("=== Final Publish: Rendering Full < 2:00 Song & Setting exports/current.txt ===", flush=True)
    sc_final = json.loads(SCORE_PATH.read_text(encoding="utf-8"))
    sess_id = f"session-{time.time_ns()}"
    out_dir = REPO / "exports" / sess_id
    m_pub, _ = render_score_dir(
        sc_final,
        out_dir=out_dir,
        stage="full",
        before_id=prev_current,
        require_stem=stem_target,
        clean_out=False,
    )
    (REPO / "exports" / "current.txt").write_text(sess_id, encoding="utf-8")
    council_snapshot = _load_json(COUNCIL_LOG_PATH) or {}
    summary = {
        "status": "completed",
        "mode": "full-hit",
        "winner": sess_id,
        "before": prev_current,
        "p1_full": m_f1,
        "published": m_pub,
        "council": council_snapshot,
    }
    SUMMARY_PATH.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"COMPLETED (full-hit). Winner: {sess_id} (A/B before: {prev_current})", flush=True)
    return 0


def run_legacy_mode(mode: str, require_stem: str | None) -> int:
    stage = "hook" if mode == "nucleus" else "full"
    cur_txt = REPO / "exports" / "current.txt"
    prev_current = cur_txt.read_text(encoding="utf-8").strip() if cur_txt.is_file() else None
    py_exe = find_py_exe()
    dna = _load_json(HIT_DNA_PATH)
    council_brief = build_council_brief(stage, hit_dna=dna)
    extra = (
        "Expand approved 8-bar nucleus in `exports/nucleus_score.json` into 48..56 bars (< 2:00, sketch_mode=false) "
        "with additive/subtractive drops, Verse-2 strip-back, and 2nd-cycle Meguro counter-layer."
        if stage == "full"
        else "Compose an 8-bar Chorus Hit Nucleus (`bars: 8`, `sketch_mode: true`)."
    )
    prompt = (
        f"STAGE={stage.upper()} — Compose `exports/astra_score.json`, audition logs in `exports/astra_listen_log.json`, and 4-Chair sign-off in `exports/studio_council_log.json`.\n"
        + extra
        + "\n\n"
        + council_brief
        + "\n\n"
        + _shared_daw_rules()
        + f'\nVerify with `"{py_exe}" workers/stem-separator/music_linter.py exports/astra_score.json --stage {stage}`.'
    )
    ok, q = _invoke_with_repair(
        prompt,
        stage=stage,
        required_listen_keys=(),
        required_chairs=("pocket_chair", "architect_chair", "hook_chair", "mix_chair"),
        require_stem=require_stem,
    )
    if q:
        return 2
    if not ok:
        return 1
    sc = json.loads(SCORE_PATH.read_text(encoding="utf-8"))
    sess_id = f"session-{time.time_ns()}"
    m_pub, _ = render_score_dir(
        sc, out_dir=REPO / "exports" / sess_id, stage=stage, before_id=prev_current, require_stem=require_stem
    )
    (REPO / "exports" / "current.txt").write_text(sess_id, encoding="utf-8")
    if stage == "hook":
        NUCLEUS_SCORE_PATH.write_text(json.dumps(sc, indent=2), encoding="utf-8")
    SUMMARY_PATH.write_text(
        json.dumps({"status": "completed", "mode": mode, "winner": sess_id, "published": m_pub}, indent=2),
        encoding="utf-8",
    )
    print(f"COMPLETED ({mode}). Winner: {sess_id}", flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Lyra + Astra 6.3 Living Studio Council Hit Pipeline.")
    parser.add_argument(
        "--mode",
        choices=("live-hit", "full-hit", "nucleus", "expand"),
        default="live-hit",
        help="live-hit (8-bar preview flow), full-hit (<2:00 full Living Council flow), nucleus, or expand.",
    )
    parser.add_argument(
        "--require-stem",
        default=None,
        help="Optional required stem slug (e.g. dies_irae or blooming_villain).",
    )
    parser.add_argument(
        "--brief",
        default="",
        help="Creative song brief passed to Astra 6.3 in full-hit mode.",
    )
    parser.add_argument(
        "--fresh-dna",
        action="store_true",
        help="Re-run Phase 0 Hit DNA reference listening even if hit_dna_report.json already exists.",
    )
    args = parser.parse_args(argv)
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    (REPO / "exports").mkdir(parents=True, exist_ok=True)
    try:
        if args.mode == "live-hit":
            return run_live_hit(require_stem=args.require_stem, fresh_dna=args.fresh_dna)
        if args.mode == "full-hit":
            return run_full_hit(require_stem=args.require_stem, brief=args.brief)
        return run_legacy_mode(mode=args.mode, require_stem=args.require_stem)
    except Exception:
        traceback.print_exc()
        sys.stdout.flush()
        sys.stderr.flush()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
