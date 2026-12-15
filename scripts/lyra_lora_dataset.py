#!/usr/bin/env python3
"""ACE-Step 1.5 Personal Style LoRA Dataset Builder & Validator (Lyra v5).

Validates rights-cleared reference/winning audio files, normalizes them to
48 kHz 24-bit stereo WAV, measures real BPM and musical key via Lyra's
`theory_arranger.py` (with a deterministic DSP fallback), and writes official
ACE-Step 1.5 sidecar files:
  - `{stem}.wav`
  - `{stem}.json`       (caption with prepend-only trigger, bpm, keyscale, timesignature, language)
  - `{stem}.lyrics.txt` (copied from source if present, else "[Instrumental]\n")
  - `annotations.csv`   (Key-BPM-Finder compatible batch sheet)
  - `dataset_manifest.json` (immutable summary with SHA-256 hashes & rejections)
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import soundfile as sf
from scipy import signal

SUPPORTED_EXTS = {".wav", ".flac", ".ogg", ".aiff", ".aif"}
PITCH_CLASSES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
MAJOR_PROFILE = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
MINOR_PROFILE = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def ensure_stereo_48k(audio: np.ndarray, sr: int, target_sr: int = 48000) -> Tuple[np.ndarray, int]:
    x = np.asarray(audio, dtype=np.float64)
    if x.ndim == 1:
        x = np.column_stack((x, x))
    elif x.shape[1] == 1:
        x = np.column_stack((x[:, 0], x[:, 0]))
    elif x.shape[1] > 2:
        x = x[:, :2]
    if sr != target_sr:
        g = math.gcd(sr, target_sr)
        x = signal.resample_poly(x, target_sr // g, sr // g, axis=0)
    return x, target_sr


def validate_audio_metrics(
    audio: np.ndarray,
    sr: int,
    min_dur: float = 12.0,
    max_dur: float = 180.0,
    min_rms_dbfs: float = -35.0,
    max_peak_dbfs: float = -0.3,
) -> Tuple[bool, List[str], Dict[str, float]]:
    dur = len(audio) / float(sr)
    rms = float(np.sqrt(np.mean(audio ** 2) + 1e-18))
    peak = float(np.max(np.abs(audio)) + 1e-18)
    rms_db = 20.0 * math.log10(rms)
    peak_db = 20.0 * math.log10(peak)
    reasons: List[str] = []
    if dur < min_dur:
        reasons.append(f"duration_too_short:{dur:.2f}s<{min_dur:.1f}s")
    if dur > max_dur:
        reasons.append(f"duration_too_long:{dur:.2f}s>{max_dur:.1f}s")
    if rms_db <= min_rms_dbfs:
        reasons.append(f"too_silent:{rms_db:.2f}dBFS<={min_rms_dbfs:.1f}dBFS")
    if peak_db > max_peak_dbfs:
        reasons.append(f"clipping_risk:{peak_db:.2f}dBFS>{max_peak_dbfs:.1f}dBFS")
    metrics = {
        "duration_sec": round(dur, 3),
        "rms_dbfs": round(rms_db, 2),
        "peak_dbfs": round(peak_db, 2),
    }
    return (len(reasons) == 0), reasons, metrics


def _fallback_estimate_bpm_key(audio: np.ndarray, sr: int) -> Tuple[int, str]:
    """Deterministic lightweight BPM + Krumhansl key estimator when theory_arranger is absent."""
    mono = 0.5 * (audio[:, 0] + audio[:, 1])
    # --- BPM via onset envelope autocorrelation (70-185 BPM) ---
    hop = max(1, sr // 100)  # 10 ms frames
    n_frames = len(mono) // hop
    if n_frames > 200:
        frames = mono[: n_frames * hop].reshape(n_frames, hop)
        env = np.sqrt(np.mean(frames ** 2, axis=1) + 1e-12)
        onset = np.maximum(0.0, np.diff(env, prepend=env[0]))
        onset -= np.mean(onset)
        ac = np.correlate(onset, onset, mode="full")[len(onset) - 1 :]
        min_lag = max(1, int(round(60.0 / 185.0 * 100.0)))
        max_lag = min(len(ac) - 1, int(round(60.0 / 70.0 * 100.0)))
        if max_lag > min_lag and float(np.max(ac[min_lag:max_lag])) > 1e-12:
            best_lag = min_lag + int(np.argmax(ac[min_lag:max_lag]))
            bpm = int(round(60.0 * 100.0 / best_lag))
        else:
            bpm = 120
    else:
        bpm = 120

    # --- Key via FFT pitch-class energy + Krumhansl-Schmuckler correlation ---
    win_len = min(len(mono), sr * 8)
    seg = mono[:win_len] * np.hanning(win_len)
    spec = np.abs(np.fft.rfft(seg)) ** 2
    freqs = np.fft.rfftfreq(win_len, d=1.0 / sr)
    chroma = np.zeros(12, dtype=np.float64)
    mask = (freqs >= 65.0) & (freqs <= 2000.0)
    if np.any(mask):
        midi = 69.0 + 12.0 * np.log2(freqs[mask] / 440.0)
        pcs = np.round(midi).astype(int) % 12
        np.add.at(chroma, pcs, spec[mask])
    if float(np.sum(chroma)) > 1e-12:
        chroma /= float(np.sum(chroma))
        best_score = -1e9
        best_key = "D minor"
        for i, name in enumerate(PITCH_CLASSES):
            maj_corr = float(np.corrcoef(chroma, np.roll(MAJOR_PROFILE, i))[0, 1])
            min_corr = float(np.corrcoef(chroma, np.roll(MINOR_PROFILE, i))[0, 1])
            if maj_corr > best_score:
                best_score, best_key = maj_corr, f"{name} major"
            if min_corr > best_score:
                best_score, best_key = min_corr, f"{name} minor"
    else:
        best_key = "D minor"
    return bpm, best_key


def measure_bpm_and_key(wav_path: Path, audio: np.ndarray, sr: int) -> Tuple[int, str, str]:
    """Use Lyra's workers/stem-separator/theory_arranger.py when available; fallback otherwise."""
    worker_dir = Path(__file__).resolve().parent.parent / "workers" / "stem-separator"
    if worker_dir.is_dir() and str(worker_dir) not in sys.path:
        sys.path.insert(0, str(worker_dir))
    try:
        import theory_arranger  # type: ignore

        for fn_name in ("analyze_audio_theory", "estimate_bpm_and_key", "analyze_track"):
            fn = getattr(theory_arranger, fn_name, None)
            if callable(fn):
                res = fn(str(wav_path))
                if isinstance(res, dict) and res.get("bpm") and (res.get("key") or res.get("keyscale")):
                    bpm = int(round(float(res["bpm"])))
                    key = str(res.get("keyscale") or res.get("key"))
                    return bpm, key, f"theory_arranger.{fn_name}"
    except Exception:
        pass
    bpm, key = _fallback_estimate_bpm_key(audio, sr)
    return bpm, key, "dsp_fallback"


def build_caption(trigger: str, style_tags: str, keyscale: str, bpm: int) -> str:
    """Prepend-only trigger tag so base-model structural cues stay intact."""
    parts = [p.strip() for p in (trigger, style_tags, keyscale, f"{bpm} BPM") if p and p.strip()]
    return ", ".join(parts)


def slice_chunks(audio: np.ndarray, sr: int, chunk_secs: Optional[float]) -> List[Tuple[str, np.ndarray]]:
    if not chunk_secs or chunk_secs <= 0:
        return [("", audio)]
    chunk_n = int(round(chunk_secs * sr))
    if len(audio) <= chunk_n:
        return [("", audio)]
    out: List[Tuple[str, np.ndarray]] = []
    idx = 0
    part = 1
    while idx + int(12.0 * sr) <= len(audio):
        seg = audio[idx : min(len(audio), idx + chunk_n)]
        out.append((f"_p{part:02d}", seg))
        idx += chunk_n
        part += 1
    return out or [("", audio)]


def export_winners_from_ledger(ledger_path: Path, dest_dir: Path) -> List[Path]:
    """Copy rights-cleared winning WAVs recorded in taste_ledger.jsonl into dest_dir."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    copied: List[Path] = []
    if not ledger_path.is_file():
        return copied
    for line in ledger_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        row = json.loads(line)
        if row.get("verdict") != "winner" or row.get("rights_cleared") is not True:
            continue
        src = Path(row.get("audio_path", ""))
        if src.is_file() and src.suffix.lower() in SUPPORTED_EXTS:
            dst = dest_dir / (sha256_file(src) + src.suffix)
            shutil.copy2(src, dst)
            copied.append(dst)
    return copied


def build_lora_dataset(
    input_dir: Path,
    out_dir: Path,
    trigger: str = "ceranegra_fusion",
    style_tags: str = (
        "heavy dark corrido-symphonic JRPG rock, aggressive distorted electric guitar, "
        "menacing acoustic bass, orchestral strings and brass, punchy studio drums"
    ),
    timesignature: str = "4/4",
    language: str = "instrumental",
    min_dur: float = 12.0,
    max_dur: float = 180.0,
    chunk_secs: Optional[float] = None,
) -> Dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    files = sorted(p for p in input_dir.iterdir() if p.is_file() and p.suffix.lower() in SUPPORTED_EXTS)
    accepted: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    csv_rows: List[List[Any]] = []

    for src in files:
        try:
            raw, sr = sf.read(str(src), always_2d=True)
        except Exception as exc:
            skipped.append({"file": src.name, "reasons": [f"read_error:{exc}"]})
            continue

        stereo, sr48 = ensure_stereo_48k(raw, sr, target_sr=48000)
        for suffix, seg in slice_chunks(stereo, sr48, chunk_secs):
            ok, reasons, metrics = validate_audio_metrics(
                seg, sr48, min_dur=min_dur, max_dur=max_dur
            )
            stem = f"{src.stem}{suffix}"
            if not ok:
                skipped.append({"file": f"{src.name}{suffix}", "reasons": reasons, "metrics": metrics})
                continue

            out_wav = out_dir / f"{stem}.wav"
            sf.write(str(out_wav), seg, sr48, subtype="PCM_24")

            bpm, keyscale, analyzer = measure_bpm_and_key(out_wav, seg, sr48)
            caption = build_caption(trigger, style_tags, keyscale, bpm)

            sidecar = {
                "caption": caption,
                "bpm": bpm,
                "keyscale": keyscale,
                "timesignature": timesignature,
                "language": language,
            }
            (out_dir / f"{stem}.json").write_text(json.dumps(sidecar, indent=2) + "\n", encoding="utf-8")

            src_lyrics = src.with_suffix(".lyrics.txt")
            out_lyrics = out_dir / f"{stem}.lyrics.txt"
            if src_lyrics.is_file():
                shutil.copy2(src_lyrics, out_lyrics)
            else:
                out_lyrics.write_text("[Instrumental]\n", encoding="utf-8")

            entry = {
                "stem": stem,
                "wav": out_wav.name,
                "sha256": sha256_file(out_wav),
                "bpm": bpm,
                "keyscale": keyscale,
                "analyzer": analyzer,
                "caption": caption,
                **metrics,
            }
            accepted.append(entry)
            csv_rows.append([out_wav.name, "", stem, bpm, keyscale, "", caption])

    # Write Key-BPM-Finder compatible CSV for ACE-Step 1.5 scanner interoperability
    csv_path = out_dir / "annotations.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["File", "Artist", "Title", "BPM", "Key", "Camelot", "Caption"])
        w.writerows(csv_rows)

    manifest = {
        "schema": "lyra.ace_step_15.lora_dataset.v1",
        "trigger": trigger,
        "style_tags": style_tags,
        "accepted_count": len(accepted),
        "skipped_count": len(skipped),
        "total_duration_sec": round(sum(e["duration_sec"] for e in accepted), 2),
        "bpm_range": [min(e["bpm"] for e in accepted), max(e["bpm"] for e in accepted)] if accepted else [],
        "keys": sorted({e["keyscale"] for e in accepted}),
        "accepted": accepted,
        "skipped": skipped,
    }
    (out_dir / "dataset_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Build & validate an ACE-Step 1.5 LoRA dataset.")
    p.add_argument("--input-dir", type=Path, required=True, help="Folder of rights-cleared WAV/FLAC tracks.")
    p.add_argument("--out-dir", type=Path, default=Path("exports/lora_dataset/ready"), help="Output dataset folder.")
    p.add_argument("--trigger", default="ceranegra_fusion", help="Prepend-only LoRA activation trigger tag.")
    p.add_argument(
        "--style-tags",
        default=(
            "heavy dark corrido-symphonic JRPG rock, aggressive distorted electric guitar, "
            "menacing acoustic bass, orchestral strings and brass, punchy studio drums"
        ),
        help="Compact acoustic style tags.",
    )
    p.add_argument("--timesignature", default="4/4")
    p.add_argument("--language", default="instrumental")
    p.add_argument("--min-dur", type=float, default=12.0)
    p.add_argument("--max-dur", type=float, default=180.0)
    p.add_argument("--chunk-secs", type=float, default=None, help="Optional slice length (e.g. 35) for small track sets.")
    p.add_argument("--from-ledger", type=Path, default=None, help="Optional taste_ledger.jsonl to copy winners first.")
    return p.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    if args.from_ledger:
        if args.input_dir.exists() and any(args.input_dir.iterdir()):
            raise ValueError("Use a new empty input directory for ledger winners")
        copied = export_winners_from_ledger(args.from_ledger, args.input_dir)
        print(f"Copied {len(copied)} rights-cleared winners from ledger -> {args.input_dir}")
    manifest = build_lora_dataset(
        input_dir=args.input_dir,
        out_dir=args.out_dir,
        trigger=args.trigger,
        style_tags=args.style_tags,
        timesignature=args.timesignature,
        language=args.language,
        min_dur=args.min_dur,
        max_dur=args.max_dur,
        chunk_secs=args.chunk_secs,
    )
    print(json.dumps({k: v for k, v in manifest.items() if k not in ("accepted", "skipped")}, indent=2))
    return 0 if manifest["accepted_count"] > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
