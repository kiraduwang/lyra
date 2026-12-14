"""Real-time interactive DAW bridge for Astra 6.3 & Lyra.

Subcommands:
  render <score.json> --stage pocket|riff|hook|full [--tag p1_pocket] [--require-stem slug]
      Lints via music_linter, renders REAPER VST3 + intact stems + per-track FX into
      exports/live_preview/<tag>/Lyra Master.wav, and prints JSON audio forensics.
  publish <score.json> --stage hook|full [--before session_id] [--require-stem slug]
      Promotes a verified score into a permanent exports/session-<ns>/ session with
      meter.json, optional A/B "before" link, exports/current.txt, and exports/nucleus_score.json.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess as sp
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
from scipy import signal

REPO = Path(__file__).resolve().parents[1]
WORKERS_DIR = REPO / "workers" / "stem-separator"
if str(WORKERS_DIR) not in sys.path:
    sys.path.insert(0, str(WORKERS_DIR))

from music_linter import lint_score, normalize_stage  # noqa: E402

STUDIO_PY = WORKERS_DIR / "studio.py"


def find_py_exe() -> Path:
    env_py = os.environ.get("LYRA_PYTHON")
    if env_py and Path(env_py).is_file():
        return Path(env_py)
    candidate = (
        Path.home()
        / "Downloads"
        / "ASTRASTUDIO"
        / "runtime"
        / "splitter-venv"
        / "Scripts"
        / "python.exe"
    )
    if candidate.is_file():
        return candidate
    return Path(sys.executable)


def find_models_dir() -> str:
    env_m = os.environ.get("LYRA_MODELS")
    if env_m:
        return env_m
    return str(Path.home() / "Downloads" / "ASTRASTUDIO" / "runtime" / "models")


def measure_audio(wav_path: Path) -> tuple[dict[str, Any], float, float, float]:
    res = sp.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-i",
            str(wav_path),
            "-af",
            "loudnorm=I=-14:LRA=11:TP=-1:print_format=json",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    info = json.loads(res.stderr[res.stderr.rindex("{") : res.stderr.rindex("}") + 1])
    x, sr = sf.read(wav_path, dtype="float32", always_2d=True)
    mono = x.mean(axis=1)
    rms = float(np.sqrt(np.mean(mono**2) + 1e-12))
    peak = float(np.max(np.abs(x)) + 1e-12)
    crest_db = 20.0 * math.log10(peak / rms)
    sos = signal.butter(2, 120.0, btype="lowpass", fs=sr, output="sos")
    lo = signal.sosfilt(sos, x, axis=0)
    cor_lo = float(np.corrcoef(lo[:, 0], lo[:, 1])[0, 1]) if np.std(lo) > 1e-9 else 1.0
    cor_all = float(np.corrcoef(x[:, 0], x[:, 1])[0, 1]) if np.std(x) > 1e-9 else 1.0
    return info, cor_lo, cor_all, crest_db


def render_score_dir(
    score: dict[str, Any],
    out_dir: Path,
    stage: str,
    before_id: str | None = None,
    require_stem: str | None = None,
    clean_out: bool = False,
) -> tuple[dict[str, Any], str]:
    resolved_stage = normalize_stage(stage)
    errors = lint_score(
        score,
        repo_root=REPO,
        stage=resolved_stage,
        require_stem=require_stem,
        check_chroma=True,
    )
    if errors:
        raise ValueError("MUSIC_LINT FAILED:\n" + "\n".join(f"- {e}" for e in errors))

    if clean_out and out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.parent.mkdir(parents=True, exist_ok=True)

    job: dict[str, Any] = {
        "op": "score",
        "out": str(out_dir),
        "score": score,
        "master": False,
    }
    if before_id:
        job["before"] = before_id

    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONUTF8"] = "1"
    env["LYRA_MODELS"] = find_models_dir()

    sp.run(
        [str(find_py_exe()), str(STUDIO_PY)],
        input=json.dumps(job),
        text=True,
        check=True,
        cwd=str(REPO),
        env=env,
        timeout=420,
    )

    info = json.loads((out_dir / "session.json").read_text(encoding="utf-8"))
    stem_paths = [Path(p) for p in info["paths"]]
    bpm = float(info["bpm"])
    bars = int(score["bars"])
    bar_secs = 240.0 / bpm
    sr = 44100

    mix_wav = out_dir / "mix.wav"
    inputs: list[str] = []
    graph = ""
    for i, p in enumerate(stem_paths):
        inputs += ["-protocol_whitelist", "file", "-f", "wav", "-i", str(p)]
        graph += f"[{i}:a]aformat=sample_fmts=dbl:channel_layouts=stereo[s{i}];"
    graph += (
        "".join(f"[s{i}]" for i in range(len(stem_paths)))
        + f"amix=inputs={len(stem_paths)}:normalize=0:duration=longest"
    )
    sp.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            *inputs,
            "-filter_complex",
            graph,
            "-c:a",
            "pcm_f32le",
            str(mix_wav),
        ],
        check=True,
    )

    mix_j, _, _, _ = measure_audio(mix_wav)
    params = "".join(
        f":measured_{k}={mix_j['input_' + k]}" for k in ("i", "tp", "lra", "thresh")
    )
    master_wav = out_dir / "Lyra Master.wav"
    lufs, tp, m_j, m_lo, m_all, crest_db = 0.0, 0.0, mix_j, 0.0, 0.0, 0.0
    for i_target in (-13.6, -13.4, -13.8, -14.0, -13.2):
        chain = (
            f"loudnorm=I={i_target}:LRA=11:TP=-1.2{params}:offset={mix_j['target_offset']}:linear=true,"
            "alimiter=limit=-1.1dB:level=false,"
            "aresample=48000:filter_size=64:osf=s32:output_sample_bits=24:dither_method=triangular"
        )
        sp.run(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-i",
                str(mix_wav),
                "-af",
                chain,
                "-c:a",
                "pcm_s24le",
                str(master_wav),
            ],
            check=True,
        )
        m_j, m_lo, m_all, crest_db = measure_audio(master_wav)
        lufs = float(m_j["input_i"])
        tp = float(m_j["input_tp"])
        if abs(lufs - (-14.0)) <= 0.5 and tp <= -1.0:
            break

    (out_dir / "meter.json").write_text(
        json.dumps({"lufs": lufs, "peak": tp}), encoding="utf-8"
    )

    mix_arr, _ = sf.read(mix_wav, dtype="float32", always_2d=True)
    stems_map = {
        n: sf.read(out_dir / f"{n}.wav", dtype="float32", always_2d=True)[0]
        for n in info["names"]
    }
    lines = [
        f"STAGE={resolved_stage} | {score.get('title')} | {score.get('key')} | "
        f"{bpm} BPM | {bars} bars ({info['duration']:.1f}s)",
        f"Master: {lufs:.2f} LUFS | {tp:.2f} dBTP | Crest {crest_db:.2f} dB | "
        f"LRA {m_j['input_lra']} | phase<120Hz={m_lo:.3f} | full_phase={m_all:.3f}",
        "Bar | SecName         | Mix dB | Delta | Active",
    ]
    bar_dbs: list[float] = []
    jumps: list[tuple[int, str, float]] = []
    silent_bars: list[int] = []
    prev: float | None = None
    for b in range(bars):
        s0, s1 = round(b * bar_secs * sr), round((b + 1) * bar_secs * sr)
        if s1 > len(mix_arr):
            break
        sec = next(
            (
                x["name"]
                for x in score.get("sections", [])
                if x["start_bar"] <= b < x["end_bar"]
            ),
            "Loop",
        )
        mr = 20.0 * math.log10(
            float(np.sqrt(np.mean(mix_arr[s0:s1] ** 2))) + 1e-12
        )
        bar_dbs.append(mr)
        dl = 0.0 if prev is None else mr - prev
        prev = mr
        if abs(dl) >= 5.5:
            jumps.append((b, sec, dl))
        if mr < -58.0:
            silent_bars.append(b)
        act = [
            f"{k[:8]}({20.0 * math.log10(float(np.sqrt(np.mean(v[s0:s1] ** 2))) + 1e-12):.0f})"
            for k, v in stems_map.items()
            if 20.0 * math.log10(float(np.sqrt(np.mean(v[s0:s1] ** 2))) + 1e-12) > -50.0
        ]
        flag = " <--- JUMP" if abs(dl) >= 5.5 else ""
        lines.append(
            f"{b:3d} | {sec[:15]:15s} | {mr:6.1f} | {dl:+5.1f} | {', '.join(act)}{flag}"
        )

    peak_bar = int(np.argmax(bar_dbs)) if bar_dbs else 0
    intro_mean = (
        float(np.mean(bar_dbs[: min(8, len(bar_dbs))])) if bar_dbs else -60.0
    )
    climax_db = max(bar_dbs) if bar_dbs else -60.0
    arc_lift = climax_db - intro_mean
    arc_ok = True if resolved_stage != "full" else (arc_lift >= 4.0 and peak_bar >= bars // 2)

    rel_dir = out_dir.relative_to(REPO).as_posix()
    metrics = {
        "stage": resolved_stage,
        "session_id": out_dir.name,
        "title": score.get("title"),
        "key": score.get("key"),
        "bpm": bpm,
        "bars": bars,
        "duration_secs": round(float(info["duration"]), 2),
        "lufs": round(lufs, 2),
        "tp_dbtp": round(tp, 2),
        "crest_factor_db": round(crest_db, 2),
        "lra": float(m_j["input_lra"]),
        "phase_lt_120hz": round(m_lo, 3),
        "full_phase": round(m_all, 3),
        "jumps_count": len(jumps),
        "jumps": jumps,
        "silent_bars": silent_bars,
        "peak_bar": peak_bar,
        "climax_lift_over_intro_db": round(arc_lift, 2),
        "master_wav": f"{rel_dir}/Lyra Master.wav",
        "stem_wavs": [f"{rel_dir}/{n}.wav" for n in info["names"]],
        "ok_gates": (
            abs(lufs - (-14.0)) <= 0.5
            and tp <= -1.0
            and m_lo >= 0.70
            and m_all >= 0.30
            and len(silent_bars) == 0
            and arc_ok
        ),
    }
    report = "\n".join(lines)
    (out_dir / "forensics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    (out_dir / "forensics.txt").write_text(report, encoding="utf-8")
    return metrics, report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Interactive DAW bridge for Astra & Lyra.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_ren = sub.add_parser("render", help="Render live preview WAV + stems + forensics.")
    p_ren.add_argument("score_json", type=Path)
    p_ren.add_argument("--stage", required=True, choices=("pocket", "riff", "hook", "full", "nucleus"))
    p_ren.add_argument("--tag", default="preview")
    p_ren.add_argument("--require-stem", default=None)

    p_pub = sub.add_parser("publish", help="Publish final session and set exports/current.txt.")
    p_pub.add_argument("score_json", type=Path)
    p_pub.add_argument("--stage", default="hook", choices=("hook", "full", "nucleus"))
    p_pub.add_argument("--before", default=None)
    p_pub.add_argument("--require-stem", default=None)

    args = parser.parse_args(argv)
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    score = json.loads(args.score_json.read_text(encoding="utf-8"))

    if args.cmd == "render":
        out_dir = REPO / "exports" / "live_preview" / args.tag
        metrics, report = render_score_dir(
            score,
            out_dir=out_dir,
            stage=args.stage,
            require_stem=args.require_stem,
            clean_out=True,
        )
        print(report)
        print(json.dumps(metrics, indent=2))
        return 0

    sess_id = f"session-{time.time_ns()}"
    out_dir = REPO / "exports" / sess_id
    metrics, report = render_score_dir(
        score,
        out_dir=out_dir,
        stage=args.stage,
        before_id=args.before,
        require_stem=args.require_stem,
        clean_out=False,
    )
    (REPO / "exports" / "current.txt").write_text(sess_id, encoding="utf-8")
    if normalize_stage(args.stage) == "hook":
        (REPO / "exports" / "nucleus_score.json").write_text(
            json.dumps(score, indent=2), encoding="utf-8"
        )
    print(report)
    print(json.dumps(metrics, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
