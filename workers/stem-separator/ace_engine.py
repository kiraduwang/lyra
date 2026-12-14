"""Native Audio Generation & Repaint Engine powered by ACE-Music-V1-Flash (audiocpp_cli).

Bridges local GGUF ACE-Music generation / repainting with automatic 44.1 kHz resampling
and studio 6-stem separation (`htdemucs_6s` + `stem_cleaner.py`) so Astra 6.3 can critique,
repaint, and mix every individual track inside Lyra's DAW v2 engine.
"""
from __future__ import annotations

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

REPO = Path(__file__).resolve().parents[2]
STEM_NAMES = ("Vocals", "Guitar", "Bass", "Drums", "Piano", "Other")


def find_audiocpp_cli() -> Path:
    env_p = os.environ.get("LYRA_AUDIOCPP_EXE")
    if env_p and Path(env_p).is_file():
        return Path(env_p).resolve()
    cand = REPO / "workers" / "audio-cpp" / "bin" / "audiocpp_cli.exe"
    if cand.is_file():
        return cand.resolve()
    raise FileNotFoundError(f"audiocpp_cli.exe not found at {cand}")


def find_ace_model() -> Path:
    env_m = os.environ.get("LYRA_ACE_MODEL")
    if env_m and Path(env_m).is_file():
        return Path(env_m).resolve()
    cand = REPO / "models" / "ace-music-v1-flash-q4_0.gguf"
    if cand.is_file():
        return cand.resolve()
    raise FileNotFoundError(f"ACE-Music GGUF model not found at {cand}")


def build_ace_command(
    *,
    caption: str,
    out_wav: Path,
    duration_secs: float = 45.0,
    lyrics: str | None = None,
    seed: int = 42,
    threads: int = 10,
    family: str = "ace_music",
    source_audio: Path | None = None,
    style_ref: Path | None = None,
    repaint_start: float | None = None,
    repaint_end: float | None = None,
    repaint_strength: float | None = None,
    use_request_duration_opt: bool = False,
    model_path: Path | None = None,
    cli_path: Path | None = None,
) -> list[str]:
    cli = (cli_path or find_audiocpp_cli()).resolve()
    model = (model_path or find_ace_model()).resolve()
    resolved_out = Path(out_wav).resolve()
    cmd = [
        str(cli),
        "--task",
        "gen",
        "--family",
        family,
        "--model",
        str(model),
        "--backend",
        "cpu",
        "--threads",
        str(max(1, int(threads))),
        "--text",
        caption,
        "--seed",
        str(int(seed)),
        "--out",
        str(resolved_out),
        "--out-format",
        "float32",
        "--metrics",
    ]
    if use_request_duration_opt:
        cmd.extend(["--request-option", f"duration_sec={float(duration_secs):.2f}"])
    else:
        cmd.extend(["--duration-seconds", f"{float(duration_secs):.2f}"])

    if lyrics and lyrics.strip():
        cmd.extend(["--lyrics", lyrics.strip()])
    if family != "ace_music":
        if source_audio is not None:
            cmd.extend(["--source-audio", str(Path(source_audio).resolve())])
        if style_ref is not None:
            cmd.extend(["--style-ref", str(Path(style_ref).resolve())])
        if repaint_start is not None and repaint_end is not None:
            cmd.extend(
                [
                    "--repaint-start",
                    f"{float(repaint_start):.2f}",
                    "--repaint-end",
                    f"{float(repaint_end):.2f}",
                ]
            )
            if repaint_strength is not None:
                cmd.extend(["--repaint-strength", f"{float(repaint_strength):.2f}"])
    return cmd


def generate_ace_track(
    *,
    caption: str,
    out_wav: Path,
    duration_secs: float = 45.0,
    lyrics: str | None = None,
    seed: int = 42,
    threads: int = 10,
    family: str = "ace_music",
    source_audio: Path | None = None,
    style_ref: Path | None = None,
    repaint_start: float | None = None,
    repaint_end: float | None = None,
    repaint_strength: float | None = None,
    timeout_secs: int = 1200,
) -> dict[str, Any]:
    """Run ACE-Music-V1-Flash via audiocpp_cli and verify clean non-silent stereo output."""
    resolved_out = Path(out_wav).resolve()
    resolved_out.parent.mkdir(parents=True, exist_ok=True)
    if resolved_out.exists():
        resolved_out.unlink()

    t0 = time.time()
    cmd = build_ace_command(
        caption=caption,
        out_wav=resolved_out,
        duration_secs=duration_secs,
        lyrics=lyrics,
        seed=seed,
        threads=threads,
        family=family,
        source_audio=source_audio,
        style_ref=style_ref,
        repaint_start=repaint_start,
        repaint_end=repaint_end,
        repaint_strength=repaint_strength,
        use_request_duration_opt=False,
    )
    res = sp.run(
        cmd,
        capture_output=True,
        text=True,
        cwd=str(find_audiocpp_cli().parent),
        timeout=timeout_secs,
    )
    if res.returncode != 0 or not resolved_out.is_file() or resolved_out.stat().st_size <= 1024:
        err_txt = (res.stdout or "") + "\n" + (res.stderr or "")
        raise RuntimeError(f"audiocpp_cli failed generating '{resolved_out}':\n{err_txt[-1500:]}")

    data, sr = sf.read(str(resolved_out), dtype="float32", always_2d=True)
    if not np.isfinite(data).all() or data.size == 0:
        raise RuntimeError(f"ACE-Music output invalid/non-finite: {resolved_out}")
    rms = float(np.sqrt(np.mean(np.square(data))) + 1e-12)
    rms_db = round(20.0 * math.log10(rms), 2)
    if rms_db <= -60.0:
        raise RuntimeError(f"ACE-Music rendered near-silent audio ({rms_db} dBFS): {resolved_out}")

    return {
        "wav": str(resolved_out),
        "sample_rate": sr,
        "channels": int(data.shape[1]),
        "duration_secs": round(len(data) / float(sr), 2),
        "rms_db": rms_db,
        "elapsed_secs": round(time.time() - t0, 2),
        "seed": int(seed),
    }


def split_and_clean_ace_master(master_wav: Path, stems_dir: Path) -> dict[str, Any]:
    """Resample ACE master to 44.1 kHz stereo, split 6 stems via htdemucs_6s, and studio-clean."""
    stems_dir.mkdir(parents=True, exist_ok=True)
    src_44k = stems_dir / "_master_44100.wav"
    sp.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            str(master_wav),
            "-ar",
            "44100",
            "-ac",
            "2",
            "-c:a",
            "pcm_f32le",
            str(src_44k),
        ],
        check=True,
    )

    worker_dir = str(Path(__file__).resolve().parent)
    if worker_dir not in sys.path:
        sys.path.insert(0, worker_dir)
    if "LYRA_MODELS" not in os.environ:
        os.environ["LYRA_MODELS"] = str(
            Path.home() / "Downloads" / "ASTRASTUDIO" / "runtime" / "models"
        )
    from split_worker import lower_process_priority, separate  # noqa: E402

    lower_process_priority()
    for n in STEM_NAMES:
        for old in (stems_dir / f"{n}.wav", stems_dir / "cleaned" / f"{n}.wav"):
            if old.exists():
                old.unlink()
    separate(src_44k, stems_dir)

    stem_paths: dict[str, str] = {}
    stem_rms: dict[str, float] = {}
    for n in STEM_NAMES:
        c = stems_dir / "cleaned" / f"{n}.wav"
        raw = stems_dir / f"{n}.wav"
        target = c if c.is_file() else raw
        if target.is_file():
            arr, _ = sf.read(str(target), dtype="float32", always_2d=True)
            rms = float(np.sqrt(np.mean(np.square(arr))) + 1e-12)
            stem_rms[n] = round(20.0 * math.log10(rms), 2)
            stem_paths[n] = str(target)

    info = {
        "source_master": str(master_wav),
        "stems_dir": str(stems_dir),
        "stems": stem_paths,
        "stem_rms_db": stem_rms,
    }
    (stems_dir / "stems_info.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
    return info


def _top_windows(wav_path: Path, win_secs: float = 6.0, top_k: int = 3) -> tuple[float, float, list[dict[str, Any]]]:
    data, sr = sf.read(str(wav_path), dtype="float32", always_2d=True)
    dur = len(data) / float(max(1, sr))
    total_rms = round(20.0 * math.log10(float(np.sqrt(np.mean(data * data) + 1e-12))), 2)
    win_n = max(1024, round(win_secs * sr))
    hop = max(512, round(2.0 * sr))
    windows: list[dict[str, Any]] = []
    for s0 in range(0, max(1, len(data) - win_n + 1), hop):
        seg = data[s0 : s0 + win_n]
        rms_db = round(20.0 * math.log10(float(np.sqrt(np.mean(seg * seg) + 1e-12))), 2)
        windows.append({"start_sec": round(s0 / float(sr), 2), "duration_sec": win_secs, "rms_db": rms_db})
    windows.sort(key=lambda w: w["rms_db"], reverse=True)
    chosen: list[dict[str, Any]] = []
    for w in windows:
        if all(abs(w["start_sec"] - c["start_sec"]) >= win_secs * 0.75 for c in chosen):
            chosen.append(w)
        if len(chosen) >= top_k:
            break
    return dur, total_rms, chosen


def register_session_pack(
    stems_dir: Path,
    pack_slug: str,
    title: str,
    key: str,
    bpm: float,
    theory: dict[str, Any] | None = None,
    stems_root: Path | None = None,
) -> Path:
    """Copy raw + cleaned stems into exports/stems/<pack_slug>/ and upsert exports/stems/catalog.json."""
    root_stems = stems_root or (REPO / "exports" / "stems")
    pack_dir = root_stems / pack_slug
    cleaned_dst = pack_dir / "cleaned"
    cleaned_dst.mkdir(parents=True, exist_ok=True)

    stem_rms: dict[str, float] = {}
    top_windows: dict[str, list[dict[str, Any]]] = {}
    active_cats: list[str] = []
    duration_secs = 0.0

    for n in STEM_NAMES:
        raw_src = stems_dir / f"{n}.wav"
        cln_src = stems_dir / "cleaned" / f"{n}.wav"
        chosen_src = cln_src if cln_src.is_file() else raw_src
        if not chosen_src.is_file():
            continue
        if raw_src.is_file():
            shutil.copy2(raw_src, pack_dir / f"{n}.wav")
        else:
            shutil.copy2(chosen_src, pack_dir / f"{n}.wav")
        if cln_src.is_file():
            shutil.copy2(cln_src, cleaned_dst / f"{n}.wav")
        dur, rms_db, wins = _top_windows(chosen_src)
        duration_secs = max(duration_secs, dur)
        stem_rms[n] = rms_db
        top_windows[n] = wins
        if rms_db > -45.0:
            active_cats.append(n)

    meta = {
        "slug": pack_slug,
        "original_file": f"{title} (ACE-Music Live Session)",
        "source_engine": "ace_music_live_session",
        "duration_secs": round(duration_secs, 2),
        "estimated_key": str((theory or {}).get("key") or key),
        "estimated_bpm": round(float((theory or {}).get("detected_bpm") or bpm), 2),
        "tuning_cents": 0.0,
        "stem_rms_db": stem_rms,
        "active_categories": active_cats,
        "top_windows_secs": top_windows,
    }
    (pack_dir / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")

    catalog_path = root_stems / "catalog.json"
    entries: list[dict[str, Any]] = []
    if catalog_path.is_file():
        try:
            loaded = json.loads(catalog_path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                entries = [e for e in loaded if isinstance(e, dict) and e.get("slug") != pack_slug]
        except Exception:
            entries = []
    entries.append(meta)
    catalog_path.write_text(json.dumps(entries, indent=2), encoding="utf-8")
    return pack_dir

