"""Studio Stem-Cleanup & Restoration Engine for Lyra.

Non-destructively removes ghostly htdemucs_6s separation artifacts (bleed in rests,
boxy 250-350 Hz mud, high-end fizz, and off-center bass) while preserving natural
acoustic instrument character and vocals.
"""
from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy import signal

REPO = Path(__file__).resolve().parents[2]
STEM_NAMES = ("Vocals", "Guitar", "Bass", "Drums", "Piano", "Other")


def infer_stem_role(path_or_name: str) -> str:
    low = path_or_name.lower()
    for role in ("guitar", "vocals", "bass", "drums", "piano"):
        if role in low:
            return role
    if "vocal" in low:
        return "vocals"
    if "drum" in low:
        return "drums"
    return "other"


def _butter(x: np.ndarray, cutoff: float | list[float], kind: str, sr: int) -> np.ndarray:
    nyq = 0.48 * sr
    if isinstance(cutoff, list):
        lo = max(20.0, min(cutoff[0], nyq * 0.9))
        hi = max(lo + 20.0, min(cutoff[1], nyq))
        sos = signal.butter(2, [lo, hi], btype=kind, fs=sr, output="sos")
    else:
        c = max(20.0, min(cutoff, nyq))
        sos = signal.butter(2, c, btype=kind, fs=sr, output="sos")
    return signal.sosfilt(sos, x, axis=0)


def _envelope_smooth(mono_abs: np.ndarray, sr: int, attack_ms: float, release_ms: float) -> np.ndarray:
    n = len(mono_abs)
    if n == 0:
        return np.zeros(0, dtype=np.float64)
    win = max(1, round(attack_ms * 0.001 * sr))
    if win > 1:
        b_att = np.ones(win, dtype=np.float64) / float(win)
        att = signal.lfilter(b_att, [1.0], mono_abs)
    else:
        att = mono_abs
    alpha_rel = math.exp(-1.0 / max(1.0, release_ms * 0.001 * sr))
    return signal.lfilter([1.0 - alpha_rel], [1.0, -alpha_rel], np.maximum(mono_abs, att))


def _peaking_band(out: np.ndarray, sr: int, center_hz: float, gain_db: float) -> np.ndarray:
    if abs(gain_db) < 0.05:
        return out
    lo = center_hz * 0.68
    hi = center_hz * 1.48
    if hi >= 0.47 * sr:
        return out
    band = _butter(out, [lo, hi], "bandpass", sr)
    return out + band * (10.0 ** (gain_db / 20.0) - 1.0)


def clean_stem_audio(audio: np.ndarray, sr: int, role: str) -> np.ndarray:
    """Apply role-specific studio restoration + strict low-bass mono + soft bleed gate."""
    if audio.size == 0:
        return audio.astype(np.float32, copy=True)

    was_1d = audio.ndim == 1
    out = np.atleast_2d(audio.T).T.astype(np.float64) if was_1d else audio.astype(np.float64, copy=True)
    if out.shape[1] == 1:
        out = np.column_stack((out[:, 0], out[:, 0]))
    out = np.nan_to_num(out, nan=0.0, posinf=0.0, neginf=0.0)
    if float(np.max(np.abs(out))) <= 1e-7:
        return (out[:, 0] if was_1d else out).astype(np.float32)

    # 1. Role-specific studio tonal restoration (preserving real instrument body)
    norm_role = infer_stem_role(role)
    drive = 0.0
    if norm_role == "guitar":
        out = _butter(out, 85.0, "highpass", sr)
        out = _peaking_band(out, sr, 310.0, -2.0)
        out = _peaking_band(out, sr, 2800.0, 1.8)
        out = _butter(out, 13500.0, "lowpass", sr)
        drive = 0.14
    elif norm_role == "vocals":
        out = _butter(out, 95.0, "highpass", sr)
        out = _peaking_band(out, sr, 260.0, -2.0)
        out = _peaking_band(out, sr, 6500.0, -1.5)
        out = _butter(out, 15000.0, "lowpass", sr)
    elif norm_role == "bass":
        out = _butter(out, 30.0, "highpass", sr)
        out = _butter(out, 5200.0, "lowpass", sr)
        # Zero-phase strict mono anchor below 140 Hz for airtight phase cohesion
        mid = 0.5 * (out[:, 0] + out[:, 1])
        side = 0.5 * (out[:, 0] - out[:, 1])
        sos_hi = signal.butter(4, min(140.0, 0.45 * sr), btype="highpass", fs=sr, output="sos")
        if len(side) > 24:
            side = signal.sosfiltfilt(sos_hi, side)
        else:
            side = np.zeros_like(side)
        out = np.column_stack((mid + side, mid - side))
        drive = 0.18
    elif norm_role in ("piano", "other"):
        out = _butter(out, 100.0, "highpass", sr)
        out = _peaking_band(out, sr, 300.0, -1.5)
        out = _butter(out, 14500.0, "lowpass", sr)
    elif norm_role == "drums":
        out = _butter(out, 28.0, "highpass", sr)
        drive = 0.12

    if drive > 0.01:
        gain = 1.0 + 2.8 * drive
        out = np.tanh(out * gain) / gain

    # 2. Soft-knee downward expander / bleed gate AFTER EQ+drive below -42 dBFS (-14 dB floor)
    mono_abs = np.mean(np.abs(out), axis=1)
    env = _envelope_smooth(mono_abs, sr=sr, attack_ms=15.0, release_ms=120.0)
    thresh = 10.0 ** (-42.0 / 20.0)
    min_gain = 10.0 ** (-14.0 / 20.0)
    ratio = np.clip(env / max(thresh, 1e-9), 0.0, 1.0)
    gate_curve = min_gain + (1.0 - min_gain) * (ratio ** 1.5)
    out = out * gate_curve[:, None]

    out = np.nan_to_num(out, nan=0.0, posinf=0.0, neginf=0.0)
    peak = float(np.max(np.abs(out)))
    if peak > 0.96:
        out *= 0.96 / peak

    if was_1d:
        return out[:, 0].astype(np.float32)
    return out.astype(np.float32)


def clean_stem_dir(stem_dir: Path) -> list[Path]:
    """Clean all non-empty separated stems in stem_dir into <stem_dir>/cleaned/<Stem>.wav."""
    cleaned_dir = stem_dir / "cleaned"
    written: list[Path] = []
    for name in STEM_NAMES:
        src = stem_dir / f"{name}.wav"
        if not src.is_file():
            continue
        data, sr = sf.read(src, dtype="float32", always_2d=True)
        rms = float(np.sqrt(np.mean(np.square(data))) + 1e-12)
        if 20.0 * math.log10(rms) < -70.0:
            continue
        cleaned = clean_stem_audio(data, sr=sr, role=name.lower())
        cleaned_dir.mkdir(parents=True, exist_ok=True)
        dst = cleaned_dir / f"{name}.wav"
        sf.write(dst, cleaned, sr, subtype="FLOAT")
        written.append(dst)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Studio-clean separated audio stems non-destructively.")
    parser.add_argument("--all", action="store_true", help="Clean all stem packs under exports/stems/.")
    parser.add_argument("--slug", default=None, help="Clean a specific slug directory under exports/stems/.")
    parser.add_argument(
        "--stems-root",
        type=Path,
        default=REPO / "exports" / "stems",
        help="Root directory of separated stem packs.",
    )
    args = parser.parse_args(argv)

    root = args.stems_root.resolve()
    targets: list[Path] = []
    if args.slug:
        targets = [root / args.slug]
    elif args.all:
        targets = [p for p in sorted(root.iterdir()) if p.is_dir()]
    else:
        parser.error("Specify --all or --slug <slug>.")

    total = 0
    for d in targets:
        if not d.is_dir():
            continue
        out = clean_stem_dir(d)
        if out:
            print(f"[{d.name}] cleaned {len(out)} stem(s): {', '.join(p.name for p in out)}")
            total += len(out)
    print(f"Done. Cleaned {total} stem file(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
