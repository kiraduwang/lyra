"""LYRAV6 headless production pipeline with Lyra's Soul, gated mastering and optional Colab generation."""
from __future__ import annotations

import argparse
import copy
import json
import math
import os
import re
import shutil
import subprocess as sp
import sys
import time
import tempfile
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
from timebase import TimeRange, measure_onset_deviation_ms
import lyras_soul  # noqa: E402
import theory_arranger  # noqa: E402
from astra_daw import find_models_dir, find_py_exe, measure_audio  # noqa: E402
from living_studio import build_council_brief, validate_council_log  # noqa: E402
from lyra_ace_brief import build_ace_brief  # noqa: E402
from score_engine import (  # noqa: E402
    SR,
    _polish_mix_stems,
    _render_natural_stem_tracks,
    _render_reaper_stems,
    _render_transitions,
    apply_impact_master_bus,
    find_reaper_exe,
    overdub_lead_on_intact_master,
)

STEM_NAMES = ("Vocals", "Guitar", "Bass", "Drums", "Piano", "Other")
EXPORTS = REPO / "exports"
HYBRID_PLAN_PATH = EXPORTS / "hybrid_plan.json"
MIX_PLAN_PATH = EXPORTS / "hybrid_mix_plan.json"
AUTO_LOG_PATH = EXPORTS / "autonomous_loop_log.json"
COUNCIL_LOG_PATH = EXPORTS / "studio_council_log.json"
DOSSIER_PATH = EXPORTS / "lyras_soul_dossier.json"
VERIFIER_REPORT_PATH = EXPORTS / "lyras_soul_verification.json"
SUMMARY_PATH = EXPORTS / "hybrid_summary.json"


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    return slug or "hybrid_song"


def _find_codex_exe() -> Path:
    env_codex = os.environ.get("LYRA_CODEX_EXE")
    if env_codex and Path(env_codex).is_file():
        return Path(env_codex)
    local_app = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
    candidate = local_app / "Programs" / "OpenAI" / "Codex" / "bin" / "codex.exe"
    if candidate.is_file():
        return candidate
    return Path("codex.exe")


def _run_astra_turn(prompt: str, log_path: Path, timeout_secs: int = 360) -> None:
    codex_exe = _find_codex_exe()
    cmd = [
        str(codex_exe),
        "exec",
        "-C",
        str(REPO),
        "--dangerously-bypass-approvals-and-sandbox",
        prompt,
    ]
    log_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        # stdin=DEVNULL: `codex exec` appends piped stdin to the prompt and blocks until EOF,
        # which hangs forever when launched from a background task with an open pipe.
        res = sp.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=str(REPO),
            timeout=timeout_secs,
            stdin=sp.DEVNULL,
        )
    except sp.TimeoutExpired as exc:
        partial = (exc.stdout or "") if isinstance(exc.stdout, str) else (exc.stdout or b"").decode("utf-8", "replace")
        partial_err = (exc.stderr or "") if isinstance(exc.stderr, str) else (exc.stderr or b"").decode("utf-8", "replace")
        log_path.write_text(f"[TIMEOUT after {timeout_secs}s]\n{partial}\n{partial_err}", encoding="utf-8")
        raise RuntimeError(f"Astra exec timed out after {timeout_secs}s; inspect {log_path}") from exc
    log_path.write_text((res.stdout or "") + "\n" + (res.stderr or ""), encoding="utf-8")
    if res.returncode != 0:
        raise RuntimeError(f"Astra exec failed ({res.returncode}); inspect {log_path}")


def _build_default_mix_plan(bpm: float, duration_secs: float, beats_per_bar: float = 4.0) -> dict[str, Any]:
    beats_per_bar = float(beats_per_bar)
    bar_secs = (beats_per_bar * 60.0) / max(40.0, bpm)
    bars = max(8, int(round(duration_secs / bar_secs)))
    intro_end = round(bars * 0.16, 2)
    drop_bar = round(bars * 0.42, 2)
    return {
        "bpm": bpm,
        "bars": bars,
        "tracks": {
            "Drums": {
                "gain_db": 0.4,
                "pan": 0.0,
                "fx": {"drive": 0.18, "comp_amount": 0.35, "eq_low_db": 1.6, "eq_high_db": 1.5, "reverb_mix": 0.0},
                "automation": [
                    {"param": "gain_db", "from_bar": 0.0, "to_bar": intro_end, "from_val": -2.0, "to_val": 0.0},
                    {"param": "gain_db", "from_bar": drop_bar, "to_bar": float(bars), "from_val": 0.5, "to_val": 1.2},
                ],
            },
            "Bass": {
                "gain_db": 0.6,
                "pan": 0.0,
                "fx": {"drive": 0.22, "comp_amount": 0.38, "eq_low_db": 1.4, "sidechain_db": 3.8, "width": 0.0, "reverb_mix": 0.0},
                "automation": [
                    {"param": "gain_db", "from_bar": 0.0, "to_bar": intro_end, "from_val": -1.8, "to_val": 0.0},
                ],
            },
            "Guitar": {
                "gain_db": 0.2,
                "pan": 0.08,
                "fx": {"highpass_hz": 120.0, "eq_mid_hz": 310.0, "eq_mid_db": -1.6, "eq_high_db": 1.2, "drive": 0.0, "width": 1.22, "reverb_mix": 0.0},
                "automation": [
                    {"param": "lowpass_hz", "from_bar": 0.0, "to_bar": intro_end, "from_val": 1800.0, "to_val": 16500.0},
                    {"param": "gain_db", "from_bar": 0.0, "to_bar": intro_end, "from_val": -2.4, "to_val": -0.2},
                    {"param": "gain_db", "from_bar": drop_bar, "to_bar": float(bars), "from_val": 0.6, "to_val": 1.5},
                ],
            },
            "Vocals": {
                "gain_db": 1.4,
                "pan": 0.0,
                "fx": {"highpass_hz": 100.0, "eq_high_db": 2.0, "comp_amount": 0.35, "delay_mix": 0.0, "delay_div": 0.5, "width": 1.0, "reverb_mix": 0.0},
                "automation": [
                    {"param": "gain_db", "from_bar": drop_bar, "to_bar": float(bars), "from_val": 0.5, "to_val": 1.6},
                ],
            },
            "Piano": {
                "gain_db": -0.6,
                "pan": -0.14,
                "fx": {"highpass_hz": 135.0, "eq_mid_hz": 320.0, "eq_mid_db": -1.8, "width": 1.15, "reverb_mix": 0.0},
                "automation": [],
            },
            "Other": {
                "gain_db": -0.4,
                "pan": 0.12,
                "fx": {"highpass_hz": 135.0, "eq_mid_hz": 320.0, "eq_mid_db": -1.8, "width": 1.18, "reverb_mix": 0.0},
                "automation": [
                    {"param": "gain_db", "from_bar": drop_bar, "to_bar": float(bars), "from_val": 0.2, "to_val": 1.1},
                ],
            },
        },
        "transitions": [
            {"kind": "reverse_swell", "at_bar": drop_bar, "bars_len": 1.0, "gain_db": -2.5},
            {"kind": "riser", "at_bar": drop_bar, "bars_len": 2.0, "gain_db": -5.5},
            {"kind": "impact", "at_bar": drop_bar, "gain_db": -2.5},
        ],
    }


def _parallel_drum_crush(arr: np.ndarray, bpm: float = 136.0, blend: float = 0.0) -> np.ndarray:
    """Blend a heavily compressed NY parallel drum crush layer underneath dry punchy drums."""
    if len(arr) < 64 or blend <= 0.001 or float(np.max(np.abs(arr))) <= 1e-6:
        return arr
    from score_engine import _apply_track_fx

    crushed = _apply_track_fx(
        arr,
        {"highpass_hz": 45.0, "drive": 0.45, "comp_amount": 0.90, "eq_low_db": 2.0, "eq_high_db": 2.0},
        bpm=bpm,
        is_low_role=True,
    )
    return arr + crushed * float(np.clip(blend, 0.0, 0.5))


def _apply_gain_and_pan(arr: np.ndarray, gain_db: float, pan: float) -> np.ndarray:
    gain = 10.0 ** (float(gain_db) / 20.0)
    pan_c = float(np.clip(pan, -0.75, 0.75))
    ang = (pan_c + 1.0) * (math.pi / 4.0)
    l_g = math.cos(ang) * math.sqrt(2.0) * gain
    r_g = math.sin(ang) * math.sqrt(2.0) * gain
    out = arr.astype(np.float64, copy=True)
    out[:, 0] *= l_g
    out[:, 1] *= r_g
    return out


def _load_hit_dna() -> dict[str, Any]:
    dna_p = EXPORTS / "references" / "hits" / "hit_dna_report.json"
    if dna_p.is_file():
        try:
            data = json.loads(dna_p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def _apply_reference_blueprint(
    theory: dict[str, Any], ref_arg: str | None
) -> dict[str, Any]:
    """Scale a reference_blueprint.json pacing arc to our song's bar count."""
    if not ref_arg:
        return theory
    cand = Path(ref_arg)
    if not cand.is_file():
        cand = EXPORTS / "stems" / ref_arg / "reference_blueprint.json"
    if not cand.is_file():
        print(f"  [Reference skipped] Blueprint not found for {ref_arg!r}", flush=True)
        return theory

    bp = json.loads(cand.read_text(encoding="utf-8"))
    src_bars = max(8, int(bp.get("total_bars", 64)))
    tgt_bars = max(8, int(theory.get("bars", 48)))
    scale = tgt_bars / float(src_bars)

    scaled_secs: list[dict[str, Any]] = []
    for sec in bp.get("sections", []):
        s_bar = round(float(sec.get("start_bar", 0)) * scale)
        e_bar = round(float(sec.get("end_bar", src_bars)) * scale)
        if e_bar > s_bar:
            scaled_secs.append({"name": str(sec.get("name", "Section")), "start_bar": s_bar, "end_bar": e_bar})
    if scaled_secs:
        scaled_secs[0]["start_bar"] = 0
        scaled_secs[-1]["end_bar"] = tgt_bars

    intro_end = next((s["end_bar"] for s in scaled_secs if "intro" in s["name"].lower()), max(2, round(tgt_bars * 0.12)))
    chorus_bar = next((s["start_bar"] for s in scaled_secs if "chorus" in s["name"].lower()), max(intro_end + 4, round(tgt_bars * 0.25)))
    climax_bar = next(
        (s["start_bar"] for s in scaled_secs if "climax" in s["name"].lower() and s["start_bar"] > chorus_bar),
        max(chorus_bar + 4, round(tgt_bars * 0.65)),
    )
    chorus_bar = max(intro_end + 2, min(tgt_bars - 6, chorus_bar))
    climax_bar = max(chorus_bar + 4, min(tgt_bars - 4, climax_bar))
    pre_drop_bar = max(1.0, float(chorus_bar) - 0.5)

    out = dict(theory)
    out["intro_end_bar"] = int(intro_end)
    out["pre_drop_bar"] = round(pre_drop_bar, 2)
    out["chorus_bar"] = int(chorus_bar)
    out["climax_bar"] = int(climax_bar)
    out["reference_slug"] = str(bp.get("slug", cand.stem))
    out["reference_sections"] = scaled_secs
    arc_txt = ", ".join(f"{s['name']}[{s['start_bar']}-{s['end_bar']}]" for s in scaled_secs)
    out["reference_summary"] = (
        f"ref={out['reference_slug']} ({bp.get('estimated_key')}, {bp.get('estimated_bpm')} BPM, "
        f"src_bars={src_bars} -> {tgt_bars} bars): {arc_txt}"
    )
    return out


def _parse_fuse_token(token: str) -> tuple[str, str, float | None, float | None]:
    """Parse 'slug:stem', 'slug:stem@+0.38', or 'slug:stem@+0.38@0.74'."""
    slug, rest = [s.strip() for s in token.split(":", 1)]
    parts = [p.strip() for p in rest.split("@")]
    stem = parts[0]
    explicit_shift = float(parts[1]) if len(parts) >= 2 and parts[1] else None
    explicit_start = float(parts[2]) if len(parts) >= 3 and parts[2] else None
    return slug, stem, explicit_shift, explicit_start


def _mix_wavs_to_file(wav_paths: list[Path], out_wav: Path, peak_ceil: float = 0.89) -> Path:
    """Sum one or more WAVs at 44.1 kHz stereo into `out_wav` without clipping."""
    arrays = [hit_critic._read_audio_44k(p) for p in wav_paths if Path(p).is_file()]
    if not arrays:
        raise RuntimeError(f"No readable WAV files to mix into {out_wav}")
    max_frames = max(len(a) for a in arrays)
    mix = np.zeros((max_frames, 2), dtype=np.float64)
    for arr in arrays:
        mix[: len(arr)] += arr
    peak = float(np.max(np.abs(mix)))
    if peak > peak_ceil and peak > 1e-9:
        mix *= peak_ceil / peak
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(out_wav), mix.astype(np.float32), SR, subtype="FLOAT")
    return out_wav


_LEGO_STEM_NAME_MAP: dict[str, str] = {
    "drums": "Drums",
    "bass": "Bass",
    "guitar": "Guitar",
    "keyboard": "Piano",
    "vocals": "Vocals",
    "backing_vocals": "Backing_Vocals",
    "percussion": "Percussion",
    "strings": "Strings",
    "brass": "Brass",
    "woodwinds": "Woodwinds",
    "synth": "Synth",
    "fx": "FX",
}


def _run_colab_lego_backend(
    *,
    skeleton_wav: Path,
    work_dir: Path,
    caption: str,
    bpm: float,
    key: str,
    base_seed: int,
    lego_tracks: list[str],
    ace_url: str | None,
) -> tuple[Path, dict[str, Path], dict[str, Any]]:
    """Generate audio-conditioned instrument stems via Colab L4 ACE-Step 1.5 `lego`."""
    lego_dir = work_dir / "lego_stems"
    lego_dir.mkdir(parents=True, exist_ok=True)
    stem_files: dict[str, Path] = {}
    track_results: dict[str, Any] = {}
    for idx, raw_tr in enumerate(lego_tracks):
        tr = raw_tr.strip().lower()
        if not tr:
            continue
        stem_label = _LEGO_STEM_NAME_MAP.get(tr, tr.title())
        out_p = lego_dir / f"{stem_label}.wav"
        tr_caption = f"{caption}, isolated {tr} stem locked tightly to the provided audio context"
        info = colab_ace_client.generate_lego_stem(
            src_skeleton_wav=skeleton_wav,
            lego_track=tr,
            caption=tr_caption,
            out_wav=out_p,
            bpm=bpm,
            keyscale=key,
            seed=base_seed + idx * 17,
            base_url=ace_url,
        )
        stem_files[stem_label] = out_p
        track_results[stem_label] = info
        print(f"  [Colab L4 Lego] Generated {stem_label} -> {out_p}", flush=True)

    raw_wav = work_dir / "raw_master.wav"
    _mix_wavs_to_file([skeleton_wav, *stem_files.values()], raw_wav)
    gen_info = {
        "backend": "colab-lego",
        "skeleton_wav": str(skeleton_wav),
        "wav": str(raw_wav),
        "lego_stems": track_results,
    }
    return raw_wav, stem_files, gen_info


def _detect_downbeat_snap_secs(wav_path: Path, fallback_bpm: float, target_bar: float) -> float:
    """Detect measured downbeat timestamps on `wav_path` and snap `target_bar` to the nearest downbeat."""
    bar_secs = 240.0 / max(40.0, fallback_bpm)
    nominal_sec = max(0.0, float(target_bar) * bar_secs)
    try:
        import librosa

        y, sr = sf.read(str(wav_path), dtype="float32", always_2d=True)
        mono = y.mean(axis=1)
        if sr != 22050 and len(mono) > 64:
            mono = librosa.resample(mono, orig_sr=sr, target_sr=22050)
            sr = 22050
        _, beat_frames = librosa.beat.beat_track(y=mono, sr=sr, start_bpm=fallback_bpm)
        beat_times = librosa.frames_to_time(beat_frames, sr=sr)
        if len(beat_times) >= 4:
            downbeats = beat_times[::4]
            nearest = float(downbeats[int(np.argmin(np.abs(downbeats - nominal_sec)))])
            if abs(nearest - nominal_sec) <= bar_secs * 1.25:
                return round(nearest, 4)
    except Exception:
        pass
    return round(nominal_sec, 4)


def _repaint_payload(args: argparse.Namespace) -> dict[str, Any]:
    """One-based inclusive bars in 4/4. The API uses an exclusive end time."""
    span = TimeRange.parse(args.repaint_bars, args.bpm)
    first, last = span.start_bar + 1, span.end_bar
    src = args.repaint_src
    info = sf.info(src)
    bar = 240.0 / args.bpm
    if info.format not in {"WAV", "WAVEX", "RF64"} or first > last or last * bar > info.duration + 1/info.samplerate:
        raise ValueError("Repaint interval must fit inside the source WAV")
    return colab_ace_client.build_task_payload(
        "repaint", caption=colab_ace_client.prepend_trigger(args.brief, args.lora_trigger), src_audio=src, bpm=args.bpm, seed=args.seed,
        duration=info.duration, model_name=args.ace_model,
        repainting_start=span.start_sec, repainting_end=min(span.section_end_sec, info.duration),
    )


def _template_project(template: Path, backing: Path, lead: Path, output: Path, *, lead_cents=0.0) -> str:
    """Clone a two-item, full-length WAV project. Preserve opaque FX chunks."""
    text = template.read_text(encoding="utf-8-sig")
    if not text.startswith("<REAPER_PROJECT ") or template.suffix.lower() != ".rpp":
        raise ValueError("Expected a saved REAPER project")
    inputs = {"backing_master.wav": backing, "lead.wav": lead}
    duration = sf.info(backing).duration
    if abs(sf.info(lead).duration - duration) > 0.001:
        raise ValueError("Lead must be aligned and padded to backing length")
    settings = {
        "RENDER_FILE": f'"{output.absolute()}"', "RENDER_PATTERN": '""',
        "RENDER_RANGE": f"0 0 {duration:.10f} 18 0", "RENDER_STEMS": "0",
        "RENDER_ADDTOPROJ": "0", "RENDER_FMT": "0 2 48000",
    }
    lines = text.splitlines()
    stack = []
    items = 0
    item_rate = None
    for i, line in enumerate(lines):
        s = line.strip()
        if s.startswith("<"):
            stack.append(s.split()[0])
            if stack[-1] == "<ITEM":
                items += 1
                item_rate = None
        elif s == ">":
            if not stack:
                raise ValueError("Unbalanced RPP")
            stack.pop()
        elif s:
            key = s.split()[0]
            indent = line[:len(line)-len(line.lstrip())]
            if len(stack) == 1 and key in settings:
                lines[i] = f"{indent}{key} {settings.pop(key)}"
            elif stack and stack[-1] == "<ITEM" and key in {"POSITION", "LENGTH", "SOFFS"}:
                lines[i] = f"{indent}{key} {duration if key == 'LENGTH' else 0}"
            elif stack and stack[-1] == "<ITEM" and key == "PLAYRATE":
                item_rate = i
            elif key == "FILE" and stack and stack[-1] == "<SOURCE":
                m = re.fullmatch(r'FILE\s+(?:"([^"]+)"|(\S+))(.*)', s)
                if not m:
                    raise ValueError("Unsupported template media line")
                name = re.split(r"[/\\]", m[1] or m[2])[-1].lower()
                if name not in inputs:
                    raise ValueError(f"Unexpected or duplicate template input: {name}")
                lines[i] = f'{indent}FILE "{inputs.pop(name).absolute()}"{m[3]}'
                if name == "lead.wav" and lead_cents:
                    if item_rate is None:
                        raise ValueError("Lead take needs a PLAYRATE row for tuning compensation")
                    rate = lines[item_rate].split()
                    rate[3] = f"{float(rate[3]) + lead_cents / 100:.6f}"
                    lines[item_rate] = " " * (len(lines[item_rate]) - len(lines[item_rate].lstrip())) + " ".join(rate)
    if inputs or items != 2 or stack:
        raise ValueError("Template requires exactly two items: Backing_Master.wav and Lead.wav")
    lines[1:1] = [f"  {k} {v}" for k, v in settings.items()]
    return "\n".join(lines) + "\n"


def check_null_and_pdc(dry, wet, sr):
    if wet.shape != dry.shape or not np.isfinite(wet).all() or not np.any(wet):
        raise ValueError("incomplete or silent FX output")
    residual = float(np.max(np.abs(wet-dry)))
    delay = abs(np.argmax(abs(wet).max(axis=1))-np.argmax(abs(dry).max(axis=1))) * 1000 / sr
    if residual <= 1e-5 or delay >= 1:
        raise ValueError(f"null wet output or uncompensated latency: {residual=} {delay=}")
    return dict(pdc_ms=float(delay), residual=residual)


def validate_template(template):
    text = template.read_text(encoding="utf-8-sig")
    flags = re.findall(r"(?m)^\s*BYPASS[ \t]+([^\n]+)", text)
    rates = re.findall(r"(?m)^\s*PLAYRATE\s+(\S+)", text)
    if len(flags) < 3 or any(f.split() != ["0","0","0"] for f in flags):
        raise ValueError("missing, offline or bypassed FX")
    if len(rates) not in (2, 3) or any(float(rate) != 1 for rate in rates):
        raise ValueError("template item rate must equal one")
    cache = Path(os.environ.get("LYRA_REAPER_PROFILE", Path(os.environ["APPDATA"]) / "REAPER")) / "reaper-vstplugins64.ini"
    indexed = cache.read_text(errors="replace").lower().replace("_", " ")
    for fx in ("TDR Nova", "TDR Kotelnikov", "ReaLimit"):
        if not any("<VST " in line and fx in line for line in text.splitlines()) or fx.lower() not in indexed:
            raise ValueError(f"{fx} unavailable. REAPER Preferences > Plug-ins > VST > Re-scan")
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp)
        dry = np.zeros((96000, 2))
        dry[24000] = 0.999
        sf.write(p/"dry.wav", dry, 48000, subtype="FLOAT")
        sf.write(p/"silent.wav", dry*0, 48000, subtype="FLOAT")
        _render_master_template(template, p/"dry.wav", p/"silent.wav", p/"wet.wav")
        wet, sr = sf.read(p/"wet.wav", always_2d=True)
        if sr != 48000:
            raise ValueError("invalid render sample rate")
        return check_null_and_pdc(dry, wet, sr)


def _render_master_template(template: Path, backing: Path, lead: Path, master: Path) -> None:
    with tempfile.TemporaryDirectory(dir=master.parent) as tmp:
        wav = Path(tmp) / "print.wav"
        project = Path(tmp) / "Lyra_Master.rpp"
        from score_engine import tuning_compensation_cents
        try:
            cents = tuning_compensation_cents(lead, backing)
        except ValueError as exc:
            print(f"Tuning advisory: {exc}")
            cents = 0.0
        project.write_text(_template_project(template, backing, lead, wav, lead_cents=cents), encoding="utf-8")
        profile = os.getenv("LYRA_REAPER_PROFILE")
        cfg = ["-cfgfile", str(Path(profile)/"reaper.ini")] if profile else []
        sp.run([str(find_reaper_exe()), "-newinst", "-nosplash", *cfg, "-renderproject", str(project)],
               check=True, timeout=90)
        info = sf.info(wav)
        if info.channels != 2 or info.duration < sf.info(backing).duration - 0.01:
            raise RuntimeError("Incomplete REAPER template print")
        wav.replace(master)


class RejectedMaster(RuntimeError):
    """A measured print failed the mandatory gate."""


def _gate(master: Path, target: float, theory: dict, bpm: float, climax=None) -> dict:
    bar = 240.0 / bpm
    grid = theory.get("downbeats_sec")
    onset = {}
    verified = bool(theory.get("beat_grid_verified"))
    if grid is not None and len(grid):
        audio, sr = sf.read(master, always_2d=True)
        onset = measure_onset_deviation_ms(audio, grid, sr=sr, nominal=not verified)
        verified = onset["beat_grid_verified"]
    else:
        verified = False
    report = hit_critic.enforce_publish_gate(
        master, target_lufs=target, beat_grid_verified=verified,
        intro_end_sec=theory["intro_end_bar"] * bar if "intro_end_bar" in theory else None,
        climax_start_sec=climax if climax is not None else theory["climax_bar"] * bar,
        onset_error_ms=theory.get("onset_error_ms", onset.get("p90_ms") if verified else None),
    )
    report["metrics"].update(onset)
    hit_critic.write_run_manifest(master.parent, str(time.time_ns()), report)
    if not report["passed"]:
        print(f"Rejected {master}: {report['failures']}", flush=True)
    return report


def _curate_best_take_with_astra(
    take_wavs: list[Path],
    work_dir: Path,
    *,
    title: str,
    bpm: float,
    key: str,
    skip_astra: bool,
    reference_audio: Path | None = None,
    gate_reports=None,
) -> Path:
    """Let Astra 6.3 listen to all Colab L4 takes via audio tokens and pick the most musical take."""
    if not take_wavs:
        raise RuntimeError("No candidate takes to curate.")
    if len(take_wavs) == 1 or skip_astra:
        best = max(
            take_wavs,
            key=lambda p: float(np.sqrt(np.mean(hit_critic._read_audio_44k(p) ** 2) + 1e-12)),
        )
        return best

    from openai import OpenAI
    import astra_director as director

    if reference_audio is None:
        raise ValueError("Provide --reference-audio for Astra take comparison")
    client = OpenAI()
    bar_map = {"bpm": bpm, "key": key, "bars": round(sf.info(take_wavs[0]).duration * bpm / 240)}
    prefix = director.build_cached_prefix(
        "Rate hook, acoustic realism, groove, and formal arc from 0 to 100.", bar_map, reference_audio)
    scores = {}
    for candidate in take_wavs:
        report = gate_reports[candidate] if gate_reports is not None else hit_critic.enforce_publish_gate(candidate)
        if report["passed"]:
            packet = director.build_listening_packet(prefix, candidate, {}, report["musical_advisories"],
                                                     _slugify(title) + "-" + work_dir.name)
            scores[candidate] = director.listen(client, packet)["score"]
    if not scores:
        raise RejectedMaster("No take passed the director input gate")
    return max(scores, key=scores.get)


def _run_master_intact_pipeline(
    *,
    raw_master_wav: Path,
    work_dir: Path,
    bpm: float,
    theory: dict[str, Any],
    fuse_ripped: str | None,
    master_target_lufs: float = -9.5,
    reaper_master_template: Path | None = None,
) -> tuple[Path, dict[str, Path], dict[str, Any], dict[str, Any]]:
    """Master-Intact Path: NEVER runs htdemucs_6s on `raw_master_wav`; snaps & overdubs lead directly."""
    out_dir = work_dir / "master_intact"
    out_dir.mkdir(parents=True, exist_ok=True)

    master_arr = hit_critic._read_audio_44k(raw_master_wav)
    n_frames = len(master_arr)
    bar_secs = 240.0 / max(40.0, bpm)
    bars = max(8, int(round((n_frames / float(SR)) / bar_secs)))

    # Extract per-bar chords on raw_master_wav (non-fatal)
    try:
        bar_map = lyras_soul.extract_bar_harmonic_map(raw_master_wav, bpm=bpm)
        (out_dir / "raw_master_chords.json").write_text(json.dumps(bar_map, indent=2), encoding="utf-8")
    except Exception:
        pass

    chorus_bar = float(theory.get("chorus_bar", max(4, round(bars * 0.30))))
    climax_bar = float(theory.get("climax_bar", max(chorus_bar + 4, round(bars * 0.62))))
    chorus_sec = _detect_downbeat_snap_secs(raw_master_wav, bpm, chorus_bar)
    climax_sec = _detect_downbeat_snap_secs(raw_master_wav, bpm, climax_bar)
    snapped_chorus_bar = round(chorus_sec / bar_secs, 3)
    snapped_climax_bar = round(climax_sec / bar_secs, 3)

    combined = master_arr.astype(np.float32)
    aligned = np.zeros_like(combined) if reaper_master_template else None
    out_stems: dict[str, Path] = {}
    backing_p = out_dir / "Backing_Master.wav"
    sf.write(str(backing_p), master_arr.astype(np.float32), SR, subtype="FLOAT")
    out_stems["Backing_Master"] = backing_p

    if fuse_ripped:
        snapped_theory = dict(theory)
        snapped_theory["chorus_bar"] = max(0.0, float(snapped_chorus_bar))
        snapped_theory["climax_bar"] = max(0.0, float(snapped_climax_bar))
        lead_layers = _prepare_extra_layers(
            work_dir=out_dir,
            bpm=bpm,
            bars=bars,
            theory=snapped_theory,
            add_real_orchestra=False,
            fuse_ripped=fuse_ripped,
        )
        for l_name, (l_wav, _) in lead_layers.items():
            l_arr = hit_critic._read_audio_44k(l_wav)
            if reaper_master_template:
                count = min(len(l_arr), n_frames)
                aligned[:count] += l_arr[:count]
            else:
                combined = overdub_lead_on_intact_master(
                    combined, l_arr, sr=SR, target_rel_db=-0.5, duck_db=-1.8,
                    pocket_lo_hz=1200.0, pocket_hi_hz=2600.0, guitar_hpf_hz=140.0,
                    early_room_mix=0.07,
                )
            dst_l = out_dir / f"{l_name}.wav"
            sf.write(str(dst_l), l_arr[:n_frames].astype(np.float32), SR, subtype="FLOAT")
            out_stems[l_name] = dst_l
            print(
                f"  [Master-Intact Overdub] {l_name} snapped to downbeats "
                f"({chorus_sec:.2f}s / {climax_sec:.2f}s) via Mid-only dynamic pocket",
                flush=True,
            )

    mix_wav = out_dir / "mix.wav"
    master_wav = out_dir / "Lyra Master.wav"
    if reaper_master_template:
        if not np.any(aligned):
            raise ValueError("Master template requires a non-silent --fuse-ripped lead")
        lead = out_dir / "Lead.wav"
        sf.write(lead, aligned, SR, subtype="FLOAT")
        sf.write(mix_wav, combined + aligned, SR, subtype="FLOAT")
        _render_master_template(reaper_master_template, backing_p, lead, master_wav)
    else:
        sf.write(mix_wav, combined, SR, subtype="FLOAT")
        apply_impact_master_bus(mix_wav, master_wav, target_lufs=master_target_lufs)
    gate = _gate(master_wav, master_target_lufs, theory, bpm, climax_sec)
    m_j, m_lo, m_all, crest_db = measure_audio(master_wav)
    report = hit_critic.evaluate_hybrid_mix(
        master_wav, out_stems, bpm=bpm, loudnorm_info=m_j, target_lufs=master_target_lufs
    )
    report["audio_gate"] = gate
    audio_meta = {
        "audio_gate": gate,
        "lufs": round(float(m_j["input_i"]), 2),
        "tp_dbtp": round(float(m_j["input_tp"]), 2),
        "lra": float(m_j["input_lra"]),
        "crest_db": round(crest_db, 2),
        "cor_lo": round(gate["metrics"].get("cor_lo", m_lo), 4),
        "cor_all": round(m_all, 3),
    }
    return master_wav, out_stems, report, audio_meta


def _prepare_extra_layers(
    *,
    work_dir: Path,
    bpm: float,
    bars: int,
    theory: dict[str, Any],
    add_real_orchestra: bool,
    fuse_ripped: str | None,
) -> dict[str, tuple[Path, dict[str, Any]]]:
    """Render cached real REAPER `sfizz.vst3` Orchestra + key-compatible ripped stem layers once."""
    layers: dict[str, tuple[Path, dict[str, Any]]] = {}
    root_pc = int(theory.get("root_pc", 2))
    mode = str(theory.get("mode", "minor"))
    chorus_bar = float(theory.get("chorus_bar", max(4, round(bars * 0.42))))
    climax_bar = float(theory.get("climax_bar", max(chorus_bar + 2.0, round(bars * 0.68))))

    if add_real_orchestra:
        try:
            midi_tracks = theory_arranger.build_composer_brain_counterline(
                root_pc=root_pc,
                mode=mode,
                bpm=bpm,
                bars=bars,
                chorus_bar=int(round(chorus_bar)),
                climax_bar=int(round(climax_bar)),
            )
            vst_dir = work_dir / "vst3_cache"
            if vst_dir.exists():
                shutil.rmtree(vst_dir)
            rendered = _render_reaper_stems(midi_tracks, bpm=bpm, bars=bars, workdir=vst_dir)
            fx_by_name = {t["name"]: dict(t.get("fx") or {}) for t in midi_tracks}
            for t_name, wav_p in rendered:
                layers[t_name] = (wav_p, fx_by_name.get(t_name, {}))
            print(f"  [Real VST3 Orchestra] Rendered {[n for n, _ in rendered]} via sfizz.vst3", flush=True)
        except Exception as exc:
            print(f"  [Real VST3 Orchestra skipped] {exc}", flush=True)

    if fuse_ripped:
        ripped_dir = work_dir / "ripped_cache"
        if ripped_dir.exists():
            shutil.rmtree(ripped_dir)
        ripped_dir.mkdir(parents=True, exist_ok=True)
        for token in [x.strip() for x in fuse_ripped.split(",") if ":" in x]:
            slug, stem, explicit_shift, explicit_start = _parse_fuse_token(token)
            pack_dir = REPO / "exports" / "stems" / slug
            meta_p = pack_dir / "meta.json"
            clean_wav = pack_dir / "cleaned" / f"{stem}.wav"
            raw_stem = pack_dir / f"{stem}.wav"
            src_wav = clean_wav if clean_wav.is_file() else raw_stem
            if not src_wav.is_file():
                print(f"  [Ripped Fusion skipped] {slug}:{stem} not found", flush=True)
                continue
            meta = json.loads(meta_p.read_text(encoding="utf-8")) if meta_p.is_file() else {}
            if explicit_shift is not None:
                shift_st = round(float(explicit_shift), 3)
                src_bpm = float(meta.get("estimated_bpm", 152.0) or 152.0)
                ok = abs(shift_st) <= 2.0
            else:
                shift_st, src_bpm, ok = theory_arranger.compute_harmonic_shift(meta_p, target_root_pc=root_pc)
            if not ok:
                print(
                    f"  [Ripped Fusion skipped] {slug}:{stem} shift={shift_st:+.2f}st exceeds +/-2.0st rule",
                    flush=True,
                )
                continue
            src_start = explicit_start if explicit_start is not None else 0.0
            if explicit_start is None:
                wins = meta.get("top_windows_secs", {}).get(stem, [])
                if wins:
                    src_start = float(wins[0].get("start_sec", 0.0))

            is_vocal = stem.lower() in ("vocals", "choir")
            layer_name = f"{slug.split('_')[0][:6].title()}_{stem}"
            rel_wav = src_wav.relative_to(REPO).as_posix()
            src_bar_secs = 240.0 / max(60.0, src_bpm)

            placements: list[dict[str, Any]] = []
            if bars >= 24:
                c_span = max(4, min(8, climax_bar - chorus_bar))
                c_dur = max(2.0, min(16.0, c_span * src_bar_secs))
                placements.append(
                    {
                        "at_bar": chorus_bar,
                        "source_start_secs": src_start,
                        "duration_secs": c_dur,
                        "target_bars": c_span,
                        "pitch_semitones": shift_st,
                        "gain_db": -0.6,
                        "fade_in_secs": 0.25,
                        "fade_out_secs": 0.35,
                    }
                )
                k_span = max(4, min(12, bars - climax_bar - 2))
                k_dur = max(2.0, min(20.0, k_span * src_bar_secs))
                placements.append(
                    {
                        "at_bar": climax_bar,
                        "source_start_secs": src_start,
                        "duration_secs": k_dur,
                        "target_bars": k_span,
                        "pitch_semitones": shift_st,
                        "gain_db": 0.4,
                        "fade_in_secs": 0.25,
                        "fade_out_secs": 0.35,
                    }
                )
            else:
                span_bars = max(4, min(8, bars - chorus_bar))
                src_dur = max(2.0, min(14.0, span_bars * src_bar_secs))
                placements.append(
                    {
                        "at_bar": climax_bar if (bars - climax_bar) >= 4 else chorus_bar,
                        "source_start_secs": src_start,
                        "duration_secs": src_dur,
                        "target_bars": span_bars,
                        "pitch_semitones": shift_st,
                        "gain_db": 0.0,
                        "fade_in_secs": 0.25,
                        "fade_out_secs": 0.35,
                    }
                )

            spec = [
                {
                    "name": layer_name,
                    "source_wav": rel_wav,
                    "gain_db": -1.5 if is_vocal else -2.8,
                    "pan": 0.0 if is_vocal else (-0.22 if "vino" in slug else (0.22 if stem.lower() == "guitar" else -0.16)),
                    "placements": placements,
                }
            ]
            default_fx = (
                {
                    "highpass_hz": 150.0,
                    "eq_mid_hz": 355.0,
                    "eq_mid_db": -2.4,
                    "eq_high_db": 1.4,
                    "width": 1.12,
                    "reverb_mix": 0.08,
                }
                if is_vocal
                else {
                    "highpass_hz": 185.0,
                    "eq_mid_hz": 1850.0,
                    "eq_mid_db": -2.5,
                    "width": 1.24,
                    "reverb_mix": 0.10,
                }
            )
            try:
                out_paths, _ = _render_natural_stem_tracks(spec, bpm=bpm, bars=bars, workdir=ripped_dir)
                for n, p in out_paths:
                    layers[n] = (p, default_fx)
                bars_list = [pl["at_bar"] for pl in placements]
                print(
                    f"  [Ripped Fusion locked] {slug}:{stem} -> {layer_name} (shift={shift_st:+.2f}st, src={src_start:.2f}s @ bars {bars_list})",
                    flush=True,
                )
            except Exception as exc:
                print(f"  [Ripped Fusion error] {slug}:{stem}: {exc}", flush=True)

    return layers


def _render_mix_iteration(
    stem_files: dict[str, Path],
    mix_plan: dict[str, Any],
    iter_dir: Path,
    bpm: float,
    overdub_stem: str | None = None,
    extra_layers: dict[str, tuple[Path, dict[str, Any]]] | None = None,
    mute_ace_vocals: bool = False,
    use_transitions: bool = False,
    target_lufs: float = -14.0,
) -> tuple[Path, dict[str, Path], dict[str, Any], dict[str, Any]]:
    iter_dir.mkdir(parents=True, exist_ok=True)
    tracks_cfg: dict[str, dict[str, Any]] = mix_plan.get("tracks", {})

    loaded: dict[str, np.ndarray] = {}
    max_frames = 0
    stem_order = list(dict.fromkeys([*STEM_NAMES, *stem_files.keys()]))
    for name in stem_order:
        p = stem_files.get(name)
        if p and p.is_file():
            arr = hit_critic._read_audio_44k(p)
            loaded[name] = arr
            max_frames = max(max_frames, len(arr))
    if max_frames == 0:
        raise RuntimeError("No readable stems found for DAW v2 mix iteration.")

    duration_secs = max_frames / float(SR)
    bar_secs = 240.0 / max(40.0, bpm)
    bars = max(4, int(round(duration_secs / bar_secs)))
    mix_plan["bars"] = bars

    raw_stems: list[tuple[str, np.ndarray]] = []
    track_meta: dict[str, dict[str, Any]] = {}
    stem_specs_for_trans: list[dict[str, Any]] = []

    for name in stem_order:
        if mute_ace_vocals and name == "Vocals":
            continue
        arr = loaded.get(name)
        if arr is None:
            continue
        buf = np.zeros((max_frames, 2), dtype=np.float64)
        buf[: len(arr)] = arr
        cfg = tracks_cfg.get(name, {})
        if name == "Drums":
            buf = _parallel_drum_crush(buf, bpm=bpm, blend=float(cfg.get("parallel_crush", 0.0)))
        buf = _apply_gain_and_pan(buf, float(cfg.get("gain_db", 0.0)), float(cfg.get("pan", 0.0)))
        raw_stems.append((name, buf.astype(np.float32)))
        track_meta[name] = {
            "preset": f"sfz_{name.lower()}" if name in ("Bass", "Drums") else "",
            "is_stem": True,
            "fx": dict(cfg.get("fx") or {}),
            "automation": list(cfg.get("automation") or []),
        }
        stem_specs_for_trans.append({"name": name, "source_wav": str(stem_files[name])})

    if overdub_stem:
        chorus_start = round(bars * 0.42)
        over_spec = [
            {
                "name": "Overdub",
                "source_wav": overdub_stem,
                "gain_db": -2.5,
                "pan": 0.18,
                "placements": [
                    {
                        "at_bar": chorus_start,
                        "source_start_secs": 25.55,
                        "duration_secs": min(12.8, max(4.0, (bars - chorus_start) * bar_secs)),
                        "target_bars": max(4, bars - chorus_start),
                        "pitch_semitones": 0.0,
                        "gain_db": 0.0,
                    }
                ],
            }
        ]
        ov_paths, _ = _render_natural_stem_tracks(over_spec, bpm, bars, iter_dir)
        for ov_name, ov_wav in ov_paths:
            ov_arr = hit_critic._read_audio_44k(ov_wav)
            ov_buf = np.zeros((max_frames, 2), dtype=np.float32)
            cn = min(len(ov_arr), max_frames)
            ov_buf[:cn] = ov_arr[:cn].astype(np.float32)
            raw_stems.append((ov_name, ov_buf))
            track_meta[ov_name] = {
                "preset": "",
                "is_stem": True,
                "fx": {"highpass_hz": 140.0, "eq_mid_hz": 320.0, "eq_mid_db": -2.0, "width": 1.20, "reverb_mix": 0.09},
                "automation": [],
            }

    if extra_layers:
        for l_name, (l_wav, l_fx) in extra_layers.items():
            l_arr = hit_critic._read_audio_44k(l_wav)
            l_buf = np.zeros((max_frames, 2), dtype=np.float64)
            cn = min(len(l_arr), max_frames)
            l_buf[:cn] = l_arr[:cn]
            cfg = tracks_cfg.get(l_name, {})
            l_buf = _apply_gain_and_pan(l_buf, float(cfg.get("gain_db", 0.0)), float(cfg.get("pan", 0.0)))
            merged_fx = dict(l_fx)
            merged_fx.update(dict(cfg.get("fx") or {}))
            raw_stems.append((l_name, l_buf.astype(np.float32)))
            track_meta[l_name] = {
                "preset": "",
                "is_stem": True,
                "fx": merged_fx,
                "automation": list(cfg.get("automation") or []),
            }

    trans_res = (
        _render_transitions(
            list(mix_plan.get("transitions") or []),
            stem_specs_for_trans,
            bpm,
            bars,
            iter_dir,
        )
        if use_transitions
        else None
    )
    if trans_res is not None:
        t_name, t_wav = trans_res
        t_arr = hit_critic._read_audio_44k(t_wav)
        t_buf = np.zeros((max_frames, 2), dtype=np.float32)
        cn = min(len(t_arr), max_frames)
        t_buf[:cn] = t_arr[:cn].astype(np.float32)
        raw_stems.append((t_name, t_buf))
        track_meta[t_name] = {
            "preset": "",
            "is_stem": True,
            "fx": {"highpass_hz": 26.0, "eq_mid_hz": 320.0, "eq_mid_db": -1.0, "width": 1.15, "reverb_mix": 0.12},
            "automation": [],
        }

    polished = _polish_mix_stems(raw_stems, bpm=bpm, track_meta=track_meta)
    out_stems: dict[str, Path] = {}
    inputs: list[str] = []
    graph = ""
    for idx, (name, buf) in enumerate(polished):
        wav_p = iter_dir / f"{name}.wav"
        sf.write(wav_p, buf, SR, subtype="FLOAT")
        out_stems[name] = wav_p
        inputs += ["-protocol_whitelist", "file", "-f", "wav", "-i", str(wav_p)]
        graph += f"[{idx}:a]aformat=sample_fmts=dbl:channel_layouts=stereo[s{idx}];"

    graph += "".join(f"[s{i}]" for i in range(len(polished))) + f"amix=inputs={len(polished)}:normalize=0:duration=longest"
    mix_wav = iter_dir / "mix.wav"
    sp.run(
        ["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", graph, "-c:a", "pcm_f32le", str(mix_wav)],
        check=True,
    )

    # SSL-style radio master bus glue + strict <140 Hz mono collapse before 2-pass exact EBU R128 loudnorm
    glued_wav = iter_dir / "mix_glued.wav"
    glue_fc = (
        "[0:a]asplit=2[lo][hi];"
        "[lo]lowpass=f=140,pan=stereo|c0=0.5*c0+0.5*c1|c1=0.5*c0+0.5*c1[lom];"
        "[hi]highpass=f=140[his];"
        "[lom][his]amix=inputs=2:normalize=0,"
        "highpass=f=28,"
        "equalizer=f=290:t=q:w=1.2:g=-1.0,"
        "equalizer=f=10500:t=q:w=0.8:g=1.2,"
        "acompressor=threshold=-14dB:ratio=2.0:attack=20:release=90:makeup=1.18"
    )
    sp.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(mix_wav), "-filter_complex", glue_fc, "-c:a", "pcm_f32le", str(glued_wav)],
        check=True,
    )
    master_wav = iter_dir / "Lyra Master.wav"
    apply_impact_master_bus(glued_wav, master_wav, target_lufs=target_lufs)
    m_j, m_lo, m_all, crest_db = measure_audio(master_wav)
    lufs, tp = float(m_j["input_i"]), float(m_j["input_tp"])
    report = hit_critic.evaluate_hybrid_mix(
        master_wav, out_stems, bpm=bpm, loudnorm_info=m_j, target_lufs=target_lufs
    )
    audio_meta = {
        "lufs": round(lufs, 2),
        "tp_dbtp": round(tp, 2),
        "lra": float(m_j["input_lra"]),
        "crest_db": round(crest_db, 2),
        "cor_lo": round(m_lo, 3),
        "cor_all": round(m_all, 3),
    }
    return master_wav, out_stems, report, audio_meta


def _compute_spectrum(paths: list[Path], duration: float) -> list[list[list[int]]]:
    bins = np.geomspace(55, 7040, 22)
    spectrum: list[list[list[int]]] = []
    for path in paths:
        with sf.SoundFile(path) as audio:
            idx = np.searchsorted(np.fft.rfftfreq(4096, 1.0 / audio.samplerate), bins)
            rows: list[list[int]] = []
            for t in np.linspace(0.0, max(0.1, duration), 192, endpoint=False):
                audio.seek(min(max(0, len(audio) - 1), round(t * audio.samplerate)))
                x = audio.read(4096, always_2d=True, fill_value=0)
                if x.shape[1] == 1:
                    x = np.column_stack((x[:, 0], x[:, 0]))
                fft = np.abs(np.fft.rfft(x * np.hanning(4096)[:, None], axis=0)).max(axis=1) / 1024.0
                peak = np.maximum.reduceat(fft, idx)[:-1]
                rows.append(np.clip((20.0 * np.log10(peak + 1e-9) + 75.0) * 3.4, 0, 255).astype(int).tolist())
            spectrum.append(rows)
    return spectrum


def record_run(audio, report, plan):
    from taste_ledger import append_entry
    import uuid
    run_id = uuid.uuid4().hex
    chain = plan.get("master_chain") or "native"
    if chain not in ("native", "reaper"):
        raise ValueError("invalid master chain")
    audio = Path(audio)
    if not audio.is_file():
        raise FileNotFoundError(audio)
    folder = EXPORTS/"runs"/run_id
    folder.mkdir(parents=True)
    snapshot = folder/"candidate.wav"
    shutil.copyfile(audio, snapshot)
    manifest = hit_critic.write_run_manifest(EXPORTS, run_id, dict(report, master_chain=chain,
        seed=plan.get("seed"), knob_arm=plan.get("knob_arm"), audio_path=str(snapshot)))
    append_entry(EXPORTS/"taste_ledger.jsonl", run_id=run_id, manifest_path=manifest,
        verdict=report["verdict"], rights_cleared=False, audio_path=snapshot,
        lora_path=plan.get("lora_path"), seed=plan.get("seed"), master_chain=chain, metrics=report["metrics"])
    return manifest


def _publish_session(
    *,
    title: str,
    bpm: float,
    key: str,
    plan: dict[str, Any],
    mix_plan: dict[str, Any],
    best_dir: Path,
    best_report: dict[str, Any],
    audio_meta: dict[str, Any],
    best_stems: dict[str, Path],
    theory: dict[str, Any] | None = None,
    registered_pack: str | None = None,
) -> Path:
    prior = audio_meta.get("audio_gate")
    if not prior or prior.get("verdict") != "PASS":
        raise RejectedMaster("missing or failed gate")
    m = prior["metrics"]
    final = hit_critic.enforce_publish_gate(best_dir/"Lyra Master.wav", m["target_lufs"],
        m["intro_end_sec"], m["climax_start_sec"], m.get("onset_error_ms"),
        beat_grid_verified=prior["measurement_completeness"]["beat_grid_verified"],
        reference_audio=plan.get("reference_audio"), stem_wavs=best_stems)
    manifest = record_run(best_dir/"Lyra Master.wav", final, plan)
    if final["verdict"] != "PASS":
        raise RejectedMaster(final["failures"])
    print(f"PUBLISHED_MANIFEST={manifest}")
    sess_id = f"session-{time.time_ns()}"
    out_dir = EXPORTS / sess_id
    out_dir.mkdir(parents=True, exist_ok=True)

    current_txt = EXPORTS / "current.txt"
    before_id = None
    if current_txt.is_file():
        prev = current_txt.read_text(encoding="utf-8").strip()
        prev_sess = EXPORTS / prev / "session.json"
        if prev.startswith("session-") and prev_sess.is_file():
            try:
                prev_title = str(json.loads(prev_sess.read_text(encoding="utf-8")).get("title", "")).strip().lower()
                if prev_title == title.strip().lower():
                    before_id = prev
            except Exception:
                before_id = None

    priority = list((*STEM_NAMES, "Strings", "Cello_Spic", "Brass", "Overdub", "Transitions"))
    extra_keys = sorted(k for k in best_stems if k not in priority)
    ordered_names = [n for n in (*priority, *extra_keys) if n in best_stems]
    out_paths: list[Path] = []
    for n in ordered_names:
        dst = out_dir / f"{n}.wav"
        shutil.copy2(best_stems[n], dst)
        out_paths.append(dst)

    shutil.copy2(best_dir / "mix.wav", out_dir / "mix.wav")
    shutil.copy2(best_dir / "Lyra Master.wav", out_dir / "Lyra Master.wav")

    duration = max(sf.info(str(p)).duration for p in out_paths)
    bar_secs = 240.0 / max(40.0, bpm)
    bars = max(8, int(round(duration / bar_secs)))

    b_intro = int((theory or {}).get("intro_end_bar", max(2, round(bars * 0.16))))
    b_chorus = int((theory or {}).get("chorus_bar", max(b_intro + 2, round(bars * 0.42))))
    b_climax = int((theory or {}).get("climax_bar", max(b_chorus + 2, round(bars * 0.68))))
    sec_defs = [
        ("Intro Swell", 0, b_intro),
        ("Verse Groove", b_intro, b_chorus),
        ("Chorus Drop", b_chorus, b_climax),
        ("Climax Tochka", b_climax, bars),
    ]
    regions = [
        {"name": n, "start": round(min(duration, s * bar_secs), 4), "end": round(min(duration, e * bar_secs), 4)}
        for n, s, e in sec_defs
        if e > s
    ]

    rpp_lines = [
        '<REAPER_PROJECT 0.1 "7.86/win64" 0',
        f"  TEMPO {bpm:.4f} 4 4",
        "  SAMPLERATE 48000 1 0",
        '  RENDER_FILE "Reaper render"',
        f"  RENDER_RANGE 0 0 {duration:.4f} 18 1000",
    ]
    for idx, reg in enumerate(regions, start=1):
        rpp_lines.append(f'  MARKER {idx} {reg["start"]:.4f} "{reg["name"]}" 0 0 1 B')
    for n in ordered_names:
        rpp_lines.extend(
            [
                "  <TRACK",
                f'    NAME "{n}"',
                "    VOLPAN 1 0 -1 -1 1",
                "    <ITEM",
                "      POSITION 0",
                f"      LENGTH {duration:.4f}",
                "      <SOURCE WAVE",
                f'        FILE "{n}.wav"',
                "      >",
                "    >",
                "  >",
            ]
        )
    rpp_lines.append(">\n")
    (out_dir / "Lyra.rpp").write_text("\n".join(rpp_lines), encoding="utf-8")

    spectrum = _compute_spectrum(out_paths, duration)
    session_obj: dict[str, Any] = {
        "id": sess_id,
        "version": 2,
        "title": title,
        "bpm": bpm,
        "bars": bars,
        "duration": round(duration, 4),
        "paths": [str(p) for p in out_paths],
        "names": ordered_names,
        "master": str(out_dir / "Lyra Master.wav"),
        "regions": regions,
        "cuts": [],
        "spectrum": spectrum,
        "critic_score": best_report["hit_score"],
        "theory_analysis": theory or {},
        "registered_pack": registered_pack,
        "score": {
            "title": title,
            "key": key,
            "bpm": bpm,
            "bars": bars,
            "blueprint": plan.get("caption", ""),
            "summary": f"Hybrid AI DAW ({best_report['hit_score']}/100 Hit-DNA score)",
            "sections": [
                {"name": n, "start_bar": s, "end_bar": e} for n, s, e in sec_defs if e > s
            ],
            "hybrid_mix_plan": mix_plan,
        },
    }
    if before_id:
        session_obj["before"] = before_id

    (out_dir / "session.json").write_text(json.dumps(session_obj), encoding="utf-8")
    (out_dir / "meter.json").write_text(
        json.dumps(
            {
                "lufs": audio_meta["lufs"],
                "peak": audio_meta["tp_dbtp"],
                "tp_dbtp": audio_meta["tp_dbtp"],
                "lra": audio_meta["lra"],
                "crest_db": audio_meta["crest_db"],
                "cor_lo": audio_meta["cor_lo"],
                "cor_all": audio_meta["cor_all"],
                "hit_score": best_report["hit_score"],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (out_dir / "hit_critic_report.json").write_text(json.dumps(best_report, indent=2), encoding="utf-8")
    (out_dir / "forensics.json").write_text(
        json.dumps({"session_id": sess_id, **audio_meta, "hit_report": best_report}, indent=2),
        encoding="utf-8",
    )
    current_txt.write_text(sess_id, encoding="utf-8")
    return out_dir


def _finish_intact(takes, args, plan, work_dir, title, bpm, key):
    """Render every candidate before any audio-token request. Never audition rejected takes."""
    accepted = {}
    for index, raw in enumerate(takes, 1):
        theory = _apply_reference_blueprint(
            theory_arranger.analyze_audio_theory(raw, fallback_bpm=bpm), args.reference
        )
        result = _run_master_intact_pipeline(
            raw_master_wav=raw, work_dir=work_dir / f"take_{index}", bpm=bpm,
            theory=theory, fuse_ripped=args.fuse_ripped,
            master_target_lufs=args.master_target_lufs,
            reaper_master_template=args.reaper_master_template,
        )
        if Path(result[0]).is_file():
            manifest = record_run(result[0], result[2]["audio_gate"], plan)
            print(f"TAKE_MANIFEST_{index}={manifest}")
        if not result[2]["audio_gate"]["passed"]:
            continue
        # Distinct filenames make a filename-only listening decision unambiguous.
        preview = work_dir / f"approved_take_{index}.wav"
        shutil.copy2(result[0], preview)
        accepted[preview] = (raw, theory, result)
    if not accepted:
        raise RejectedMaster("No take passed the external audio gates")
    winner = _curate_best_take_with_astra(
        list(accepted), work_dir, title=title, bpm=bpm, key=key, skip_astra=args.skip_astra,
        reference_audio=args.reference_audio,
        gate_reports={wav: result[2]["audio_gate"] for wav, (_, _, result) in accepted.items()},
    )
    raw, theory, (master, stems, report, meta) = accepted[winner]
    detected_key = str(theory.get("key") or key)
    pub_dir = _publish_session(
        title=title, bpm=bpm, key=detected_key, plan=plan,
        mix_plan={"mode": "master_intact", "target_lufs": args.master_target_lufs},
        best_dir=master.parent, best_report=report, audio_meta=meta, best_stems=stems,
        theory=theory, registered_pack=None,
    )
    summary = {
        "session_id": pub_dir.name, "session_dir": str(pub_dir), "title": title,
        "bpm": bpm, "key": detected_key, "used_astra": not args.skip_astra,
        "master_intact": True, "hit_score": report["hit_score"], "meter": meta,
        "gen_info": {"backend": "reuse" if args.reuse_raw else args.ace_backend,
                     "model": args.ace_model, "wav": str(raw), "takes": list(map(str, takes))},
    }
    SUMMARY_PATH.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"PUBLISHED_HYBRID_SESSION={pub_dir}", flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LYRAV7 headless production pipeline")
    parser.add_argument("--version", action="version", version=hit_critic.PIPELINE_VERSION)
    parser.add_argument("--timesig", default="4/4", help="Time signature, e.g. 3/4, 6/8, 4/4")
    parser.add_argument("--timing-owner", choices=("raw_audio", "performance_transfer", "midi_humanize"), default="raw_audio", help="Single timing authority for V7")
    parser.add_argument("--stage", choices=("hook_forge", "record_finisher"), default="hook_forge", help="Pipeline stage; record_finisher requires --hook-approved-by-human")
    parser.add_argument("--hook-approved-by-human", action="store_true", help="Explicit human approval gate required to unlock record_finisher")
    parser.add_argument("--performance-branch", choices=("none", "tone_only", "stem_timing", "rearticulate"), default="none", help="Optional V7 performance branch before Record Finisher/PEP")
    parser.add_argument(
        "--brief",
        default="Radio-ready dark pop rock and Mozart Dies Irae orchestral anthem combining Taylor Swift anthemic chorus hooks, The Weeknd synth groove, and Persona heavy guitar riffs with soaring choir + lead vocals over the full band.",
    )
    parser.add_argument("--title", default="Cera Negra V3")
    parser.add_argument("--bpm", type=float, default=136.0)
    parser.add_argument("--key", default="D minor")
    parser.add_argument("--duration", type=float, default=45.0)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--threads", type=int, default=10)
    parser.add_argument("--auto-loops", type=int, choices=[1, 2], default=2)
    parser.add_argument("--target-score", type=float, default=90.0)
    parser.add_argument("--max-takes", type=int, default=2)
    parser.add_argument("--overdub-stem", default=None)
    parser.add_argument("--record-pack", default=None, help="Record & register stems into exports/stems/<slug> then exit.")
    parser.add_argument("--no-register-pack", action="store_true")
    parser.add_argument(
        "--auto-sfz-sketch",
        action="store_true",
        help="Opt-in: pre-layer algorithmic theory_arranger SFZ sketch before Astra Call 2 (default OFF; Astra Call 2 midi_tracks still render via REAPER).",
    )
    parser.add_argument(
        "--no-real-orchestra",
        action="store_true",
        help="Deprecated alias (algorithmic SFZ pre-layer is now OFF by default unless --auto-sfz-sketch is passed).",
    )
    parser.add_argument("--fuse-ripped", default=None, help="Comma-separated slug:stem[@shift_st[@start_sec]] packs.")
    parser.add_argument("--reference", default=None, help="Reference slug under exports/stems/<slug>/reference_blueprint.json or file path.")
    parser.add_argument("--vocal-rule", default="", help="Strict vocal constraint injected into Astra Call 1 & Call 2.")
    parser.add_argument(
        "--ripped-vocals-only",
        "--mute-ace-vocals",
        dest="ripped_vocals_only",
        action="store_true",
        help="Hard-ban ACE AI vocals: force instrumental-only Path A generation and omit ACE Vocals from the mix.",
    )
    parser.add_argument(
        "--with-transitions",
        action="store_true",
        help="Opt-in: render synthetic Python risers/impacts/swells (default OFF).",
    )
    parser.add_argument(
        "--max-repair-turns",
        type=int,
        default=1,
        help="Max targeted Astra repair turns when Lyra's Soul pre-render verifier fails (default 1).",
    )
    parser.add_argument(
        "--ace-backend",
        choices=("local-cpu", "colab-text2music", "colab-lego", "colab-cover"),
        default="local-cpu",
        help="Path A backend: local-cpu, colab-text2music (unconstrained XL-SFT/Turbo), colab-lego, or colab-cover (low-strength cover on Bloomi_Guitar).",
    )
    parser.add_argument(
        "--ace-url",
        default=None,
        help="Remote Colab L4 ACE-Step 1.5 API base URL (falls back to $env:LYRA_ACE_URL; never hardcoded).",
    )
    parser.add_argument(
        "--ace-model",
        default="acestep-v15-xl-sft",
        help="ACE-Step 1.5 model config for Colab text2music/cover (e.g. acestep-v15-xl-sft or acestep-v15-xl-turbo).",
    )
    parser.add_argument(
        "--num-takes",
        type=int,
        default=1,
        help="Number of Colab L4 takes to generate in colab-text2music / colab-cover mode (default 1).",
    )
    parser.add_argument(
        "--reference-audio",
        type=Path,
        default=None,
        help="Optional reference audio clip (e.g. orchestral scale ref) for Colab text2music.",
    )
    parser.add_argument(
        "--master-intact",
        dest="master_intact",
        action="store_true",
        default=None,
        help="Skip htdemucs_6s round-tripping on GPU master; overdub ripped lead directly via Mid-only dynamic pocket (default ON for colab-text2music/colab-cover).",
    )
    parser.add_argument(
        "--no-master-intact",
        dest="master_intact",
        action="store_false",
        help="Force legacy 6-stem Demucs split on GPU master.",
    )
    parser.add_argument(
        "--master-target-lufs",
        type=float,
        default=-9.5,
        help="Mastering target LUFS (-9.5 Impact Master default, or -14.0 Streaming).",
    )
    parser.add_argument(
        "--lego-tracks",
        default="drums,bass",
        help="Comma-separated ACE-Step 1.5 lego tracks to generate when --ace-backend colab-lego (default: drums,bass).",
    )
    parser.add_argument(
        "--cover-strength",
        type=float,
        default=0.28,
        help="Audio cover strength (0..1) when --ace-backend colab-cover (default: 0.28 for Bloomi_Guitar-conditioned cover).",
    )
    parser.add_argument("--ace-timeout", type=int, default=1800, help="Timeout seconds for ACE-Music generation.")
    parser.add_argument("--skip-astra", action="store_true")
    parser.add_argument("--reuse-raw", type=Path, default=None)
    parser.add_argument("--reaper-master-template", type=Path,
                        help="Master-intact RPP with Backing_Master.wav and Lead.wav items")
    parser.add_argument("--repaint-src", type=Path)
    parser.add_argument("--repaint-bars", help="Inclusive 4/4 bars starting at 1, e.g. 5-8")
    parser.add_argument("--master-chain", choices=["native", "reaper"])
    parser.add_argument("--lora-path")
    parser.add_argument("--lora-scale", type=float, default=0.75)
    parser.add_argument("--lora-trigger")
    parser.add_argument("--director-plan", type=Path, help="Approved local REAPER revision plan")
    parser.add_argument("--complete-stem", type=Path)
    parser.add_argument("--lego-context", type=Path)
    parser.add_argument("--lego-target")
    parser.add_argument("--lego-bars")
    parser.add_argument("--reuse-codes", type=Path)
    parser.add_argument("--scout-n", type=int, choices=[16], help="Write a Scout-16 Colab plan")
    parser.add_argument("--refine-top", type=int, choices=[3], default=3)
    parser.add_argument("--auto-arm", action="store_true")
    parser.add_argument("--genre-lane", default="gothic-corrido-symphonic")
    if argv is None:
        import sys
        argv = sys.argv[1:]
    if argv and argv[0] == "select":
        from lyra_v6_tools import selection_cli
        return selection_cli(argv[1:])
    args = parser.parse_args(argv)
    import session_graph as sg
    session = sg.SessionGraph(
        song_id=re.sub(r"[^a-zA-Z0-9_-]+", "_", str(args.title)).strip("_") or "lyra_session",
        genre_lane=str(args.genre_lane),
        nominal_bpm=float(args.bpm),
        timesignature=str(args.timesig),
        keyscale=str(args.key),
        stage=str(args.stage),
        hook_approved_by_human=bool(args.hook_approved_by_human),
        timing_owner=str(args.timing_owner),
        performance_branch=str(args.performance_branch),
    )
    session.validate()
    args.beats_per_bar = session.beats_per_bar
    if args.director_plan:
        from lyra_v6_tools import run_director_plan
        with colab_ace_client.remote_gpu_permission(allow_remote_gpu=False):
            run_director_plan(args.director_plan)
        return 0
    if args.auto_arm:
        import random
        from knob_bandit import choose_arm
        ledger = EXPORTS / "taste_ledger.jsonl"
        history = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()
                   if line.strip()] if ledger.exists() else []
        args.knob_arm = choose_arm(history, args.genre_lane, random.Random(args.seed))
        direction = {"balanced": "balanced section contrast",
                     "grip": "firm syncopated bass and rhythmic accents",
                     "arc": "understated intro and a single orchestral climax",
                     "space": "clear counterpoint and space between phrases"}
        args.brief = f"{args.brief}. {direction[args.knob_arm]}"
        print(f"KNOB_ARM={args.knob_arm}")
    audio_codes = args.reuse_codes.read_text(encoding="utf-8").strip() if args.reuse_codes else None
    if not args.master_chain:
        args.master_chain = "reaper" if args.reaper_master_template else "native"
    if (args.master_chain == "reaper") != bool(args.reaper_master_template):
        parser.error("REAPER chain requires exactly one template and excludes native mastering")

    def activate():
        if args.lora_path:
            colab_ace_client.load_lora(args.lora_path, args.lora_scale,
                base_url=colab_ace_client.get_ace_url(args.ace_url),
                api_token=colab_ace_client.get_ace_token())
    if not math.isfinite(args.master_target_lufs) or not -70 <= args.master_target_lufs <= -5:
        parser.error("LUFS target must be between -70 and -5")
    if args.scout_n:
        if args.complete_stem or args.lego_context or args.repaint_src or args.reuse_raw:
            parser.error("Scout requires a fresh text-to-music brief")
        path = EXPORTS / "runs" / str(time.time_ns()) / "scout.json"
        path.parent.mkdir(parents=True, exist_ok=False)
        payload = colab_ace_client.build_task_payload("text2music", args.brief, duration=args.duration,
            bpm=args.bpm, keyscale=args.key, seed=args.seed, model_name=args.ace_model,
            audio_codes=audio_codes, batch_size=8)
        plan = dict(title=args.title, genre_lane=args.genre_lane, knob_arm=getattr(args, "knob_arm", "balanced"),
                    scout_n=args.scout_n, refine_top=args.refine_top, payload=payload,
                    lora_path=args.lora_path, lora_scale=args.lora_scale)
        path.write_text(json.dumps(plan, indent=2), encoding="utf-8")
        print(f"SCOUT_PLAN={path}")
        return 0
    if args.complete_stem or args.lego_context or args.lego_target or args.lego_bars:
        if sum(bool(p) for p in (args.complete_stem, args.lego_context)) != 1 or args.repaint_src or args.reuse_raw:
            parser.error("Choose one standalone complete or lego task")
        if args.lego_context and not (args.lego_target and args.lego_bars):
            parser.error("Lego requires --lego-target and --lego-bars")
        src = args.complete_stem or args.lego_context
        span = TimeRange.parse(args.lego_bars, args.bpm) if args.lego_context else None
        if span and span.section_end_sec > sf.info(src).duration + .001:
            parser.error("Lego bars exceed the input")
        payload = colab_ace_client.build_task_payload("lego" if span else "complete", args.brief,
            src_audio=src, model_name=args.ace_model, seed=args.seed, bpm=args.bpm,
            duration=sf.info(src).duration, lego_track=args.lego_target, audio_codes=audio_codes,
            repainting_start=span.start_sec if span else 0,
            repainting_end=span.section_end_sec if span else -1)
        activate()
        dest = EXPORTS / "runs" / str(time.time_ns()) / "candidate.wav"
        colab_ace_client.run_ace_task_async(out_wav=dest, payload=payload, base_url=args.ace_url,
                                           timeout_secs=args.ace_timeout)
        report = hit_critic.enforce_publish_gate(dest, target_lufs=args.master_target_lufs)
        record_run(dest, report, vars(args))
        print(f"STEM_CANDIDATE={dest}")
        return 0
    if args.repaint_src is not None or args.repaint_bars is not None:
        if not args.repaint_src or not args.repaint_bars or args.reaper_master_template or args.reuse_raw:
            parser.error("Repaint requires both --repaint-src and --repaint-bars as a standalone task")
        try:
            payload = _repaint_payload(args)
        except (ValueError, RuntimeError, OSError) as exc:
            parser.error(str(exc))
        activate()
        dest = EXPORTS / "runs" / str(time.time_ns()) / "candidate.wav"
        dest.parent.mkdir(parents=True, exist_ok=True)
        colab_ace_client.run_ace_task_async(out_wav=dest, payload=payload, base_url=args.ace_url,
                                            timeout_secs=args.ace_timeout)
        report = hit_critic.verify_repaint_acceptance(
            args.repaint_src, dest, payload["repainting_start"], payload["repainting_end"],
            target_lufs=args.master_target_lufs, reference_audio=args.reference_audio)
        record_run(dest, report, vars(args))
        if not report["passed"]:
            raise RejectedMaster(report["hard_failures"])
        approved = EXPORTS / "repaint" / f"{args.repaint_src.stem}_{args.repaint_bars}_{time.time_ns()}.wav"
        approved.parent.mkdir(parents=True, exist_ok=True)
        dest.rename(approved)
        print(f"REPAINT_WAV={approved}")
        return 0
    if not args.reuse_raw and args.ace_backend.startswith("colab"):
        if args.num_takes != 1 or (args.ace_backend == "colab-lego" and "," in args.lego_tracks):
            parser.error("One GPU job per invocation")
    if args.reuse_raw and not args.reuse_raw.is_file():
        parser.error("Missing --reuse-raw WAV")
    if args.reaper_master_template:
        if not args.reaper_master_template.is_file() or not args.fuse_ripped or args.master_intact is False:
            parser.error("Provide an existing master template, --fuse-ripped and master-intact mode")
        if not args.reuse_raw and args.ace_backend not in ("colab-text2music", "colab-cover"):
            parser.error("Template requires --reuse-raw, colab-text2music or colab-cover")
        validate_template(args.reaper_master_template)
        args.master_intact = True

    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    if "LYRA_MODELS" not in os.environ:
        os.environ["LYRA_MODELS"] = find_models_dir()

    slug = _slugify(args.title)
    work_dir = EXPORTS / "hybrid_work" / slug
    work_dir.mkdir(parents=True, exist_ok=True)
    hit_dna = _load_hit_dna()

    # Pre-compute reference pacing for Call 1
    bar_secs_init = 240.0 / max(40.0, args.bpm)
    est_bars = max(8, int(round(args.duration / bar_secs_init)))
    pre_ref_theory = _apply_reference_blueprint(
        {"bars": est_bars, "intro_end_bar": max(2, round(est_bars * 0.14)), "chorus_bar": max(4, round(est_bars * 0.4)), "climax_bar": max(8, round(est_bars * 0.68))},
        args.reference,
    )
    ref_summary_line = f"Reference Pacing: {pre_ref_theory['reference_summary']}\n" if "reference_summary" in pre_ref_theory else ""
    vocal_rule_line = f"STRICT VOCAL RULE: {args.vocal_rule}\n" if args.vocal_rule else ""

    # Phase 1: Song Brief
    print("=== Phase 1: Hybrid Song Plan ===", flush=True)
    if args.skip_astra:
        brief_data = build_ace_brief(args.brief, bpm=args.bpm, key=args.key, duration_secs=args.duration)
        plan = {
            "title": args.title,
            "bpm": args.bpm,
            "key": args.key,
            "duration_secs": args.duration,
            "seed": args.seed,
            "caption": brief_data["caption"],
            "lyrics": brief_data["lyrics"],
        }
        HYBRID_PLAN_PATH.write_text(json.dumps(plan, indent=2), encoding="utf-8")
    else:
        call1_dossier = lyras_soul.build_soul_dossier(
            repo_root=REPO,
            theory=pre_ref_theory,
            stem_wavs={},
            bpm=args.bpm,
            vocal_rule=args.vocal_rule,
            ripped_vocals_only=args.ripped_vocals_only,
        )
        call1_brain_block = lyras_soul.format_call1_soul_prompt(call1_dossier)
        call1_prompt = (
            f"{call1_brain_block}\n\n"
            "Design a single cohesive production plan for Lyra obeying Lyra's Soul (Composes song with soul -> Edits with audio tokens) & Producer-Video SOPs above.\n"
            f"Brief: {args.brief}\n"
            f"Target Title: {args.title} | BPM: {args.bpm} | Key: {args.key} | Duration: {args.duration:.0f}s (under 2 min).\n"
            f"{ref_summary_line}"
            f"{vocal_rule_line}"
            f"Fused Ripped Stems Planned: {args.fuse_ripped or 'none'}.\n"
            "Write ONLY `exports/hybrid_plan.json` (keys: title, bpm, key, duration_secs, seed, caption, lyrics) and STOP immediately without reading extra files.\n"
            "STRICT CAPTION RULE: `caption` MUST be 30-40 words of dense acoustic/production tags (NO bar-by-bar prose essays!). "
            "Put ALL structural/energy cues (`[Intro - ...]`, `[Pre-Chorus - ...]`, `[Chorus - ...]`, `[Climax - ...]`) inside `lyrics`.\n"
            "If --ripped-vocals-only is active, keep `lyrics` strictly instrumental section tags (e.g. `[Intro - brass fanfare]\\n[Chorus - explosive full symphony]`) with zero sung words."
        )
        _run_astra_turn(call1_prompt, EXPORTS / "logs" / "hybrid_astra_call1.log", timeout_secs=360)
        plan = json.loads(HYBRID_PLAN_PATH.read_text(encoding="utf-8"))

    if args.ace_backend.startswith("colab") and not args.reuse_raw:
        activate()
        plan["caption"] = colab_ace_client.prepend_trigger(plan["caption"], args.lora_trigger)
    plan.update(master_chain=args.master_chain, lora_path=args.lora_path,
                knob_arm=getattr(args, "knob_arm", "balanced"),
                reference_audio=str(args.reference_audio) if args.reference_audio else None)
    bpm = float(plan.get("bpm", args.bpm))
    dur = float(plan.get("duration_secs", args.duration))
    title = str(plan.get("title", args.title))
    key = str(plan.get("key", args.key))
    base_seed = int(plan.get("seed", args.seed))

    # Resolve master-intact default (ON for colab-text2music and colab-cover unless explicitly disabled)
    use_master_intact = (
        bool(args.master_intact)
        if args.master_intact is not None
        else args.ace_backend in ("colab-text2music", "colab-cover")
    )

    if args.reuse_raw and use_master_intact:
        return _finish_intact([args.reuse_raw], args, plan, work_dir, title, bpm, key)

    # Phase 2 & 3: Path A Audio Generation + Stem Prep (Master-Intact Colab, Sample-First Lego, or Local CPU)
    prebuilt_extra_layers: dict[str, tuple[Path, dict[str, Any]]] | None = None
    stems_dir = work_dir / "stems"
    registered_pack: str | None = None

    if args.ace_backend == "colab-text2music" and not (args.reuse_raw and args.reuse_raw.is_file()):
        print(
            f"=== Phase 2 (Colab L4 text2music | model={args.ace_model} | takes={args.num_takes} | master_intact={use_master_intact}) ===",
            flush=True,
        )
        ace_caption = str(plan["caption"])
        ace_lyrics = str(plan.get("lyrics", "[Instrumental]"))
        if args.ripped_vocals_only and "instrumental" not in ace_caption.lower():
            ace_caption = f"{ace_caption}, strictly instrumental, zero vocals"
        take_wavs: list[Path] = []
        best_take: Path | None = None
        best_rms = -999.0
        for take_i in range(max(1, int(args.num_takes))):
            t_wav = work_dir / f"raw_take_{take_i + 1}.wav"
            payload = colab_ace_client.build_task_payload(
                "text2music",
                caption=ace_caption,
                lyrics=ace_lyrics or "[Instrumental]",
                bpm=bpm,
                keyscale=key,
                duration=dur,
                seed=base_seed + take_i * 19,
                reference_audio=args.reference_audio,
                model_name=args.ace_model,
                audio_codes=audio_codes,
            )
            colab_ace_client.run_ace_task_async(
                out_wav=t_wav, payload=payload, base_url=args.ace_url, timeout_secs=args.ace_timeout
            )
            arr_t = hit_critic._read_audio_44k(t_wav)
            r_db = 20.0 * math.log10(float(np.sqrt(np.mean(arr_t**2)) + 1e-12))
            take_wavs.append(t_wav)
            print(f"  [Colab L4 Take {take_i + 1}/{args.num_takes}] {t_wav.name} (rms={r_db:.1f} dB)", flush=True)
            if r_db > best_rms:
                best_rms = r_db
                best_take = t_wav
        if use_master_intact:
            return _finish_intact(take_wavs, args, plan, work_dir, title, bpm, key)
        raw_wav = work_dir / "raw_master.wav"
        shutil.copy2(best_take, raw_wav)
        gen_info = {
            "backend": "colab-text2music",
            "model": args.ace_model,
            "wav": str(raw_wav),
            "takes": [str(p) for p in take_wavs],
            "master_intact": use_master_intact,
        }
        theory = theory_arranger.analyze_audio_theory(raw_wav, fallback_bpm=bpm)
        theory = _apply_reference_blueprint(theory, args.reference)
        detected_key = str(theory.get("key") or key)
        split_info = ace_engine.split_and_clean_ace_master(raw_wav, stems_dir)
        stem_files = {k: Path(v) for k, v in split_info["stems"].items()}

    elif args.ace_backend in ("colab-lego", "colab-cover") and not (args.reuse_raw and args.reuse_raw.is_file()):
        print(f"=== Phase 2 (Setup B Sample-First): Building Ripped Skeleton + {args.ace_backend} ===", flush=True)
        root_pc_init, mode_init = theory_arranger.parse_key_root(key)
        skel_bpb = float(getattr(args, 'beats_per_bar', 4.0))
        skel_bars = max(8, int(round(dur / ((skel_bpb * 60.0) / max(40.0, bpm)))))
        skel_theory = _apply_reference_blueprint(
            {
                "root_pc": root_pc_init,
                "mode": mode_init,
                "key": key,
                "bars": skel_bars,
                "intro_end_bar": max(2, round(skel_bars * 0.14)),
                "chorus_bar": max(4, round(skel_bars * 0.40)),
                "climax_bar": max(8, round(skel_bars * 0.68)),
            },
            args.reference,
        )
        prebuilt_extra_layers = _prepare_extra_layers(
            work_dir=work_dir,
            bpm=bpm,
            bars=skel_bars,
            theory=skel_theory,
            add_real_orchestra=False,
            fuse_ripped=args.fuse_ripped,
        )
        if not prebuilt_extra_layers:
            raise RuntimeError(
                f"--ace-backend {args.ace_backend} requires --fuse-ripped to build ripped_skeleton.wav."
            )
        skeleton_wav = work_dir / "ripped_skeleton.wav"
        _mix_wavs_to_file([p for p, _ in prebuilt_extra_layers.values()], skeleton_wav)
        print(
            f"  [Sample-First Skeleton] Wrote {skeleton_wav} from {list(prebuilt_extra_layers.keys())}",
            flush=True,
        )

        ace_caption = str(plan["caption"])
        ace_lyrics = str(plan.get("lyrics", ""))
        if args.ripped_vocals_only:
            ace_lyrics = "[Instrumental]"
            if "instrumental" not in ace_caption.lower():
                ace_caption = (
                    f"{ace_caption}, strictly instrumental backing track, "
                    "zero vocals, no singing, no lead voice, no choir"
                )

        if args.ace_backend == "colab-lego":
            lego_list = [t.strip() for t in str(args.lego_tracks).split(",") if t.strip()]
            raw_wav, stem_files, gen_info = _run_colab_lego_backend(
                skeleton_wav=skeleton_wav,
                work_dir=work_dir,
                caption=ace_caption,
                bpm=bpm,
                key=key,
                base_seed=base_seed,
                lego_tracks=lego_list,
                ace_url=args.ace_url,
            )
            stems_dir = work_dir / "lego_stems"
        else:
            take_wavs = []
            best_take = None
            best_rms = -999.0
            for take_i in range(max(1, int(args.num_takes))):
                t_wav = work_dir / f"raw_cover_take_{take_i + 1}.wav"
                cover_payload = colab_ace_client.build_task_payload(
                    "cover",
                    caption=ace_caption,
                    lyrics=ace_lyrics or "[Instrumental]",
                    bpm=bpm,
                    keyscale=key,
                    duration=dur,
                    seed=base_seed + take_i * 19,
                    src_audio=skeleton_wav,
                    model_name=args.ace_model,
                    audio_cover_strength=args.cover_strength,
                )
                colab_ace_client.run_ace_task_async(
                    out_wav=t_wav,
                    payload=cover_payload,
                    base_url=args.ace_url,
                    timeout_secs=args.ace_timeout,
                )
                arr_t = hit_critic._read_audio_44k(t_wav)
                r_db = 20.0 * math.log10(float(np.sqrt(np.mean(arr_t**2)) + 1e-12))
                take_wavs.append(t_wav)
                if r_db > best_rms:
                    best_rms = r_db
                    best_take = t_wav
            if use_master_intact:
                return _finish_intact(take_wavs, args, plan, work_dir, title, bpm, key)
            raw_wav = work_dir / "raw_master.wav"
            shutil.copy2(best_take, raw_wav)
            gen_info = {
                "backend": "colab-cover",
                "model": args.ace_model,
                "wav": str(raw_wav),
                "takes": [str(p) for p in take_wavs],
                "skeleton_wav": str(skeleton_wav),
                "master_intact": use_master_intact,
            }
            print("=== Phase 3: htdemucs_6s + stem_cleaner + Theory Analysis ===", flush=True)
            split_info = ace_engine.split_and_clean_ace_master(raw_wav, stems_dir)
            stem_files = {k: Path(v) for k, v in split_info["stems"].items()}

        theory = theory_arranger.analyze_audio_theory(raw_wav, fallback_bpm=bpm)
        theory = _apply_reference_blueprint(theory, args.reference)
        detected_key = str(theory.get("key") or key)
        print(
            f"  [Theory] detected_key={detected_key} (conf={theory['key_confidence']}) | "
            f"bpm={theory['detected_bpm']} | chorus_bar={theory['chorus_bar']} | climax_bar={theory['climax_bar']}",
            flush=True,
        )
        if "reference_summary" in theory:
            print(f"  [Reference Blueprint] {theory['reference_summary']}", flush=True)
    else:
        print("=== Phase 2: ACE-Music-V1-Flash Native Audio ===", flush=True)
        if args.reuse_raw and args.reuse_raw.is_file():
            raw_wav = work_dir / "raw_master.wav"
            shutil.copy2(args.reuse_raw, raw_wav)
            gen_info = {"wav": str(raw_wav), "reused": True}
        else:
            best_raw: Path | None = None
            best_rank = -1.0
            gen_info = {}
            for take_i in range(max(1, args.max_takes)):
                take_wav = work_dir / f"raw_take_{take_i + 1}.wav"
                try:
                    ace_caption = str(plan["caption"])
                    ace_lyrics = str(plan.get("lyrics", ""))
                    if args.ripped_vocals_only:
                        ace_lyrics = ""
                        if "instrumental" not in ace_caption.lower():
                            ace_caption = (
                                f"{ace_caption}, strictly instrumental backing track, "
                                "zero vocals, no singing, no lead voice, no choir"
                            )
                    info = ace_engine.generate_ace_track(
                        caption=ace_caption,
                        out_wav=take_wav,
                        duration_secs=dur,
                        lyrics=ace_lyrics,
                        seed=base_seed + take_i * 17,
                        threads=args.threads,
                        timeout_secs=args.ace_timeout,
                    )
                    arr_chk, _ = sf.read(str(take_wav), dtype="float32", always_2d=True)
                    mono_chk = 0.5 * (arr_chk[:, 0] + arr_chk[:, 1])
                    mid_score = hit_critic._band_rms(mono_chk, 900.0, 3400.0) / max(
                        float(np.sqrt(np.mean(mono_chk**2) + 1e-12)), 1e-12
                    )
                    info["vocal_presence_ratio"] = round(mid_score, 3)
                    rank = (
                        float(info.get("rms_db", -99.0))
                        if args.ripped_vocals_only
                        else float(info.get("rms_db", -99.0)) + mid_score * 50.0
                    )
                    if rank > best_rank:
                        best_rank = rank
                        best_raw = take_wav
                        gen_info = info
                    if float(info.get("rms_db", -99.0)) > -28.0 and mid_score >= 0.14:
                        break
                except Exception as exc:
                    print(f"[Take {take_i + 1} warning] {exc}", flush=True)
                    if take_i + 1 >= max(1, args.max_takes) and best_raw is None:
                        raise
            assert best_raw is not None
            raw_wav = work_dir / "raw_master.wav"
            shutil.copy2(best_raw, raw_wav)

        # Phase 3: 6-Stem Split & Clean + Music Theory Analysis + Live-Room Registration
        print("=== Phase 3: htdemucs_6s + stem_cleaner + Theory Analysis ===", flush=True)
        split_info = ace_engine.split_and_clean_ace_master(raw_wav, stems_dir)
        stem_files = {k: Path(v) for k, v in split_info["stems"].items()}

        theory = theory_arranger.analyze_audio_theory(raw_wav, fallback_bpm=bpm)
        theory = _apply_reference_blueprint(theory, args.reference)
        detected_key = str(theory.get("key") or key)
        print(
            f"  [Theory] detected_key={detected_key} (conf={theory['key_confidence']}) | "
            f"bpm={theory['detected_bpm']} | chorus_bar={theory['chorus_bar']} | climax_bar={theory['climax_bar']}",
            flush=True,
        )
        if "reference_summary" in theory:
            print(f"  [Reference Blueprint] {theory['reference_summary']}", flush=True)

        pack_slug = args.record_pack or f"{slug}_session"
        if args.record_pack or not args.no_register_pack:
            pack_dir = ace_engine.register_session_pack(
                stems_dir,
                pack_slug=pack_slug,
                title=title,
                key=detected_key,
                bpm=bpm,
                theory=theory,
            )
            registered_pack = str(pack_dir)
            print(f"  [Live-Room Palette] Registered 6 cleaned stems -> {pack_dir} (+ catalog.json)", flush=True)

        if args.record_pack:
            print(f"RECORDED_PACK={pack_slug}", flush=True)
            return 0

    # Phase 4: Lyra's Soul + Producer Video + Autonomous DAW v2 Loop
    print("=== Phase 4: Lyra's Soul + Autonomous DAW v2 Loop ===", flush=True)
    if prebuilt_extra_layers is not None:
        extra_layers = dict(prebuilt_extra_layers)
        if args.auto_sfz_sketch and not args.no_real_orchestra:
            sfz_layers = _prepare_extra_layers(
                work_dir=work_dir,
                bpm=bpm,
                bars=int(theory["bars"]),
                theory=theory,
                add_real_orchestra=True,
                fuse_ripped=None,
            )
            extra_layers.update(sfz_layers)
    else:
        extra_layers = _prepare_extra_layers(
            work_dir=work_dir,
            bpm=bpm,
            bars=int(theory["bars"]),
            theory=theory,
            add_real_orchestra=bool(args.auto_sfz_sketch and not args.no_real_orchestra),
            fuse_ripped=args.fuse_ripped,
        )
    mix_plan = theory_arranger.apply_producer_video_arrangement(
        _build_default_mix_plan(bpm, dur, beats_per_bar=float(theory.get("beats_per_bar", 4.0))),
        theory,
    )
    loop_logs: list[dict[str, Any]] = []
    best_score = -1.0
    best_state: tuple[Path, dict[str, Path], dict[str, Any], dict[str, Any], dict[str, Any]] | None = None

    breaker = hit_critic.CircuitBreaker()
    for loop_i in range(1, max(1, args.auto_loops) + 1):
        iter_dir = work_dir / f"loop_{loop_i}"
        master_wav, out_stems, report, audio_meta = _render_mix_iteration(
            stem_files,
            mix_plan,
            iter_dir,
            bpm=bpm,
            overdub_stem=args.overdub_stem,
            extra_layers=extra_layers,
            mute_ace_vocals=args.ripped_vocals_only,
            target_lufs=args.master_target_lufs,
            use_transitions=args.with_transitions,
        )
        score_val = float(report["hit_score"])
        print(
            f"  [Auto Loop {loop_i}/{args.auto_loops}] hit_score={score_val:.2f} | "
            f"LUFS={audio_meta['lufs']} TP={audio_meta['tp_dbtp']} | issues={len(report['issues'])}",
            flush=True,
        )
        gate = _gate(master_wav, args.master_target_lufs, theory, bpm)
        for failure in gate["hard_failures"]:
            breaker.strike("audio", failure)
        report["audio_gate"] = gate
        audio_meta["audio_gate"] = gate
        if gate["passed"]:
            audio_meta["cor_lo"] = round(gate["metrics"]["cor_lo"], 4)
        if gate["passed"] and score_val > best_score:
            best_score = score_val
            best_state = (iter_dir, out_stems, report, audio_meta, copy.deepcopy(mix_plan))

        if gate["passed"] and score_val >= args.target_score:
            loop_logs.append({"loop": loop_i, "hit_score": score_val, "report": report, "fixes": ["Target score reached"]})
            break

        next_plan, fixes = hit_critic.propose_mix_upgrades(report, mix_plan, iteration=loop_i)
        loop_logs.append({"loop": loop_i, "hit_score": score_val, "report": report, "fixes": fixes})
        mix_plan = next_plan

    AUTO_LOG_PATH.write_text(json.dumps(loop_logs, indent=2), encoding="utf-8")
    if best_state is None:
        raise RejectedMaster("No mix passed the external audio gates")
    best_dir, best_stems, best_report, best_meta, best_mix_plan = best_state
    MIX_PLAN_PATH.write_text(json.dumps(best_mix_plan, indent=2), encoding="utf-8")

    # Build full Lyra's Soul + Producer-Video SOP + Per-Bar Ripped-Stem Lead Sheet Dossier
    dossier_stem_wavs: dict[str, Path] = {}
    for k_name, (p_wav, _) in extra_layers.items():
        if Path(p_wav).is_file():
            dossier_stem_wavs[k_name] = Path(p_wav)
    for k_name in ("Guitar", "Bass", "Piano", "Other"):
        if k_name in stem_files and Path(stem_files[k_name]).is_file():
            dossier_stem_wavs[f"ACE_{k_name}"] = Path(stem_files[k_name])
    production_dossier = lyras_soul.build_soul_dossier(
        repo_root=REPO,
        theory=theory,
        stem_wavs=dossier_stem_wavs,
        bpm=bpm,
        vocal_rule=args.vocal_rule,
        ripped_vocals_only=args.ripped_vocals_only,
    )
    DOSSIER_PATH.write_text(json.dumps(production_dossier, indent=2), encoding="utf-8")
    print(
        f"  [Lyra's Soul Dossier] Loaded {production_dossier['loaded_sources']} | "
        f"bar-mapped stems={list(production_dossier['stem_harmonic_maps'].keys())}",
        flush=True,
    )

    # Optional Astra Call 2 (Director Audio-Token Critique + Executable Composer Brain Composition)
    if not args.skip_astra:
        print("=== Phase 4b: Astra Multimodal Audio-Token Listening & Lyra's Soul: Composes With Soul & Edits With Audio Tokens (Call 2) ===", flush=True)
        council_brief = build_council_brief("full", hit_dna=hit_dna, min_score=8)
        fused_names = [k for k in extra_layers if k not in ("Strings", "Cello_Spic", "Brass")]
        ref_ctx = f"Reference Arc: {theory['reference_summary']}\n" if "reference_summary" in theory else ""
        vocal_ctx = (
            f"STRICT VOCAL ENFORCEMENT: {args.vocal_rule}\n"
            "Listen directly to `stems/cleaned/Vocals.wav`: if --ripped-vocals-only is active or ACE generated ANY non-compliant singing, "
            "set `tracks['Vocals']['gain_db'] = -60.0` in `exports/hybrid_mix_plan.json` so ONLY the approved ripped vocal/choir stem is heard.\n"
            if (args.vocal_rule or args.ripped_vocals_only)
            else ""
        )
        call2_brain_block = lyras_soul.format_call2_soul_prompt(production_dossier)
        call2_prompt = (
            "Use your audio-token capabilities to directly listen to "
            f"the current Hybrid DAW master ({best_dir / 'Lyra Master.wav'}), the 6 cleaned stems in {stems_dir}, "
            f"and the fused stems in {work_dir / 'ripped_cache'} ({fused_names}).\n"
            f"Song Grid: key={detected_key} (target {key}), bpm={bpm:.1f}, bars={theory['bars']}, "
            f"intro_end_bar={theory['intro_end_bar']}, chorus_bar={theory['chorus_bar']}, climax_bar={theory['climax_bar']}.\n"
            f"{ref_ctx}"
            f"{vocal_ctx}\n"
            f"{call2_brain_block}\n\n"
            f"{council_brief}\n\n"
            "IN THIS TURN:\n"
            "1. Listen to the audio and write `exports/studio_council_log.json` with all 4 chairs >= 8/10.\n"
            "2. Refine `exports/hybrid_mix_plan.json` (track gain_db, pan, fx, automation, transitions across ACE stems + "
            f"{fused_names}) AND compose original counterpoint in `midi_tracks` strictly locked to the bar-by-bar chord/register lead sheet above "
            "using ONLY real acoustic `sfizz.vst3` presets "
            "(sfz_strings, sfz_violin_spic, sfz_cello_spic, sfz_brass, sfz_timpani, sfz_piano, sfz_organ — NO synths), "
            "with humanized velocities and phrasing rests, shaped as {step, duration_steps, pitch, velocity}.\n"
            "Stop immediately after writing both JSON files."
        )
        _run_astra_turn(call2_prompt, EXPORTS / "logs" / "hybrid_astra_call2.log", timeout_secs=600)
        if COUNCIL_LOG_PATH.is_file():
            fmt_errs, vetoed = validate_council_log(
                COUNCIL_LOG_PATH,
                required_chairs=("pocket_chair", "architect_chair", "hook_chair", "mix_chair"),
                min_score=8,
            )
            if fmt_errs or vetoed:
                print(f"[Council notes] errs={fmt_errs} vetoed={vetoed}", flush=True)
        if MIX_PLAN_PATH.is_file():
            from score_engine import INSTRUMENT_RANGES

            astra_plan = json.loads(MIX_PLAN_PATH.read_text(encoding="utf-8"))
            v_rep = lyras_soul.verify_soul_composition(
                astra_plan, production_dossier, instrument_ranges=INSTRUMENT_RANGES
            )
            VERIFIER_REPORT_PATH.write_text(json.dumps(v_rep, indent=2), encoding="utf-8")
            print(
                f"  [Lyra's Soul Verifier] passed={v_rep['passed']} | "
                f"violations={v_rep['violation_count']} | metrics={v_rep['metrics']}",
                flush=True,
            )
            for repair_i in range(max(0, int(args.max_repair_turns))):
                if v_rep["passed"]:
                    break
                print(f"  [Lyra's Soul Repair Turn {repair_i + 1}] Fixing {v_rep['violation_count']} violations...", flush=True)
                repair_prompt = lyras_soul.build_soul_repair_prompt(v_rep, production_dossier)
                _run_astra_turn(
                    repair_prompt,
                    EXPORTS / "logs" / f"hybrid_astra_repair_{repair_i + 1}.log",
                    timeout_secs=420,
                )
                astra_plan = json.loads(MIX_PLAN_PATH.read_text(encoding="utf-8"))
                v_rep = lyras_soul.verify_soul_composition(
                    astra_plan, production_dossier, instrument_ranges=INSTRUMENT_RANGES
                )
                VERIFIER_REPORT_PATH.write_text(json.dumps(v_rep, indent=2), encoding="utf-8")
                print(
                    f"  [Lyra's Soul Re-Verify {repair_i + 1}] passed={v_rep['passed']} | "
                    f"violations={v_rep['violation_count']}",
                    flush=True,
                )
            if lyras_soul.require_verified_midi(v_rep).get("hard_failure"):
                raise RejectedMaster(v_rep["hard_failure"])
            astra_layers = dict(extra_layers)
            raw_midi = astra_plan.get("midi_tracks")
            if isinstance(raw_midi, list) and raw_midi:
                real_midi = theory_arranger.filter_real_studio_midi_tracks(raw_midi)
                if real_midi:
                    try:
                        astra_vst = work_dir / "vst3_astra"
                        if astra_vst.exists():
                            shutil.rmtree(astra_vst)
                        rendered = _render_reaper_stems(
                            real_midi, bpm=bpm, bars=int(theory["bars"]), workdir=astra_vst
                        )
                        for orch_k in ("Strings", "Cello_Spic", "Brass"):
                            astra_layers.pop(orch_k, None)
                        fx_map = {t["name"]: dict(t.get("fx") or {}) for t in real_midi}
                        for t_name, wav_p in rendered:
                            astra_layers[t_name] = (wav_p, fx_map.get(t_name, {}))
                        print(
                            f"  [Astra Audio-Token Mozart MIDI] Rendered {[n for n, _ in rendered]} via sfizz.vst3",
                            flush=True,
                        )
                    except Exception as exc:
                        print(f"  [Astra MIDI render fallback] {exc}", flush=True)
            a_dir = work_dir / "loop_astra"
            a_master, a_stems, a_rep, a_meta = _render_mix_iteration(
                stem_files,
                astra_plan,
                a_dir,
                bpm=bpm,
                overdub_stem=args.overdub_stem,
                extra_layers=astra_layers,
                mute_ace_vocals=args.ripped_vocals_only,
                target_lufs=args.master_target_lufs,
                use_transitions=args.with_transitions or bool(astra_plan.get("transitions")),
            )
            a_score = float(a_rep["hit_score"])
            print(f"  [Astra Call 2 Mix] hit_score={a_score:.2f} | issues={a_rep['issues']}", flush=True)
            # Always respect Astra's audio-token mix without blind heuristic overwrites
            gate = _gate(a_master, args.master_target_lufs, theory, bpm)
            a_rep["audio_gate"] = gate
            a_meta["audio_gate"] = gate
            if gate["passed"] and a_score >= 70.0:
                a_meta["cor_lo"] = round(gate["metrics"]["cor_lo"], 4)
                best_dir, best_stems, best_report, best_meta, best_mix_plan = (
                    a_dir,
                    a_stems,
                    a_rep,
                    a_meta,
                    astra_plan,
                )
                extra_layers = astra_layers

    # Phase 5: Publish Native Lyra Session
    print("=== Phase 5: Publishing Lyra Multitrack Session ===", flush=True)
    pub_dir = _publish_session(
        title=title,
        bpm=bpm,
        key=detected_key,
        plan=plan,
        mix_plan=best_mix_plan,
        best_dir=best_dir,
        best_report=best_report,
        audio_meta=best_meta,
        best_stems=best_stems,
        theory=theory,
        registered_pack=registered_pack,
    )
    summary = {
        "session_id": pub_dir.name,
        "session_dir": str(pub_dir),
        "title": title,
        "bpm": bpm,
        "key": detected_key,
        "used_astra": not args.skip_astra,
        "hit_score": best_report["hit_score"],
        "loop_scores": [x["hit_score"] for x in loop_logs],
        "meter": best_meta,
        "theory_analysis": theory,
        "registered_pack": registered_pack,
        "extra_layers": list(extra_layers.keys()),
        "gen_info": gen_info,
    }
    SUMMARY_PATH.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"PUBLISHED_HYBRID_SESSION={pub_dir}", flush=True)
    print(json.dumps(summary, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--revise-plan"]:
        from lyra_revision import run
        run(Path(sys.argv[2]))
    else:
        raise SystemExit(main())
