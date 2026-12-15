"""Extract structural & energy pacing (`reference_blueprint.json`) from any reference song or stem folder.

Never copies melodies or audio — extracts human bar pacing, energy contour,
breakdown/drop bars, active stem density, and peak culmination (`tochka`) bar
so Astra composes 100% original music with genuine human momentum.
"""
from __future__ import annotations

import json
import re
import subprocess as sp
import sys
from pathlib import Path

import librosa
import numpy as np
import soundfile as sf
from scipy import signal

ANALYSIS_SR = 22050
AUDIO_EXTS = {".wav", ".opus", ".flac", ".mp3", ".ogg", ".m4a", ".aiff", ".aif"}
_MAJ_PROF = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
_MIN_PROF = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
_PITCH_NAMES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
_STEM_NAMES = ("Vocals", "Guitar", "Bass", "Drums", "Piano", "Other")


def compute_reference_dna_profile(path):
    x, sr = sf.read(path, always_2d=True)
    if sr <= 14000 or len(x) < 64 or not np.isfinite(x).all():
        raise ValueError("invalid reference")
    def power(z):
        return float(10*np.log10(max(1e-15, np.mean(z*z))))
    level = power(x)
    tilt = []
    for freq, mode in [(140,"lowpass"), ((140,500),"bandpass"), ((1000,4000),"bandpass"), (7000,"highpass")]:
        filt = signal.butter(4, freq, mode, fs=sr, output="sos")
        tilt.append(power(signal.sosfiltfilt(filt, x, axis=0))-level)
    return dict(tilt_db=tilt, crest_db=float(20*np.log10(max(1e-12, abs(x).max()))-level),
                quarters_db=[power(z)-level for z in np.array_split(x, 4)])


def _clean_slug(name: str) -> str:
    low = name.lower()
    for needle, label in [
        ("dies irae", "dies_irae"),
        ("dopamina", "dopamina"),
        ("ganga", "ganga"),
        ("vento", "il_vento_doro"),
        ("louis", "louis_guiabern"),
        ("prc", "prc"),
        ("putielegante", "putielegante"),
        ("vino tinto", "vino_tinto"),
    ]:
        if needle in low:
            return label
    s = re.sub(r"[^a-z0-9]+", "_", low).strip("_")
    return s[:40] or "reference"


def _decode_mono(path: Path, sr: int = ANALYSIS_SR) -> np.ndarray:
    if path.suffix.lower() == ".wav":
        audio, file_sr = sf.read(path, dtype="float32", always_2d=True)
        mono = audio.mean(axis=1)
        if file_sr != sr:
            mono = librosa.resample(mono, orig_sr=file_sr, target_sr=sr)
        return mono.astype(np.float32)

    p = sp.run(
        [
            "ffmpeg", "-v", "error", "-i", str(path.resolve(strict=True)),
            "-vn", "-ac", "1", "-ar", str(sr), "-f", "f32le", "pipe:1",
        ],
        capture_output=True,
        check=True,
        timeout=120,
        creationflags=0x08000000,
    )
    return np.frombuffer(p.stdout, dtype="<f4").copy()


def _detect_key(mono: np.ndarray, sr: int, tuning: float) -> str:
    chroma = librosa.feature.chroma_cqt(y=mono, sr=sr, tuning=tuning)
    v = chroma.mean(axis=1)
    best_score, best_key = -1e9, "C major"
    for shift in range(12):
        maj_c = float(np.corrcoef(v, np.roll(_MAJ_PROF, shift))[0, 1])
        min_c = float(np.corrcoef(v, np.roll(_MIN_PROF, shift))[0, 1])
        if maj_c > best_score:
            best_score, best_key = maj_c, f"{_PITCH_NAMES[shift]} major"
        if min_c > best_score:
            best_score, best_key = min_c, f"{_PITCH_NAMES[shift]} minor"
    return best_key


def _rms_db(chunk: np.ndarray) -> float:
    if len(chunk) == 0:
        return -90.0
    rms = float(np.sqrt(np.mean(chunk.astype(np.float64) ** 2) + 1e-12))
    return round(20.0 * np.log10(rms), 1)


def _segment_sections(
    mono: np.ndarray, bpm: float, total_bars: int, bar_dbs: list[dict]
) -> list[dict]:
    if total_bars <= 8:
        return [{"name": "Main", "start_bar": 0, "end_bar": max(4, total_bars), "mean_db": bar_dbs[0]["rms_db"] if bar_dbs else -20.0}]

    bar_secs = 240.0 / bpm
    hop = 512
    mfcc = librosa.feature.mfcc(y=mono, sr=ANALYSIS_SR, n_mfcc=13, hop_length=hop)
    chroma = librosa.feature.chroma_cqt(y=mono, sr=ANALYSIS_SR, hop_length=hop)
    feat = np.vstack([librosa.util.normalize(mfcc), librosa.util.normalize(chroma)])

    # Pool features on 4-bar boundaries to catch true phrase/section shifts
    block_bars = list(range(0, total_bars, 4))
    block_vecs = []
    for b in block_bars:
        f0 = int(round(b * bar_secs * ANALYSIS_SR / hop))
        f1 = max(f0 + 1, int(round(min(total_bars, b + 4) * bar_secs * ANALYSIS_SR / hop)))
        block_vecs.append(feat[:, f0:min(f1, feat.shape[1])].mean(axis=1))
    M = np.stack(block_vecs, axis=0)
    novelty = np.zeros(len(M), dtype=np.float64)
    for i in range(1, len(M)):
        novelty[i] = float(np.linalg.norm(M[i] - M[i - 1]))
    for i, entry in enumerate(bar_dbs):
        if i > 0:
            novelty[i] += abs(entry["rms_db"] - bar_dbs[i - 1]["rms_db"]) * 0.12

    peaks, _ = signal.find_peaks(novelty, distance=2, prominence=max(0.08, float(np.std(novelty)) * 0.6))
    bounds = sorted(set([0] + [block_bars[i] for i in peaks if 4 <= block_bars[i] <= total_bars - 4] + [total_bars]))
    if len(bounds) < 4 and total_bars >= 32:
        step = max(8, ((total_bars // 5) // 4) * 4)
        bounds = list(range(0, total_bars, step))
        if total_bars - bounds[-1] < 4:
            bounds[-1] = total_bars
        else:
            bounds.append(total_bars)

    db_map = {d["bar"]: d["rms_db"] for d in bar_dbs}
    raw_secs = []
    for idx, (a, b) in enumerate(zip(bounds[:-1], bounds[1:])):
        vals = [db_map[k] for k in range(a, b, 4) if k in db_map]
        mean_db = round(float(np.mean(vals)), 1) if vals else -24.0
        raw_secs.append({"start_bar": int(a), "end_bar": int(b), "mean_db": mean_db})

    max_db = max(s["mean_db"] for s in raw_secs)
    tochka_idx = max(range(len(raw_secs)), key=lambda i: raw_secs[i]["mean_db"])
    for idx, s in enumerate(raw_secs):
        if idx == 0:
            s["name"] = "Intro"
        elif idx == len(raw_secs) - 1 and s["mean_db"] < max_db - 1.5:
            s["name"] = "Outro"
        elif idx == tochka_idx:
            s["name"] = "Final Climax" if idx >= len(raw_secs) - 2 else "Chorus"
        elif s["mean_db"] >= max_db - 1.5:
            s["name"] = "Chorus" if idx < tochka_idx else "Final Climax"
        elif idx > 1 and s["mean_db"] < raw_secs[idx - 1]["mean_db"] - 2.0:
            s["name"] = "Breakdown"
        elif idx + 1 < len(raw_secs) and raw_secs[idx + 1]["mean_db"] >= s["mean_db"] + 2.0:
            s["name"] = "Build"
        else:
            s["name"] = "Theme"
    return raw_secs


def analyze_reference(target: str | Path, out_json: str | Path | None = None) -> dict:
    src = Path(target).resolve(strict=True)
    stem_dir = src if src.is_dir() else src.parent

    if src.is_dir():
        slug = src.name
        audio_cand = next(
            (src / n for n in ("Instrumental.wav", "source.wav", "Other.wav", "Vocals.wav") if (src / n).is_file()),
            None,
        )
        if audio_cand is None:
            audio_cand = next((p for p in src.iterdir() if p.is_file() and p.suffix.lower() in AUDIO_EXTS), None)
        if audio_cand is None:
            raise FileNotFoundError(f"No audio files inside stem folder: {src}")
        mono = _decode_mono(audio_cand)
    else:
        slug = _clean_slug(src.stem)
        mono = _decode_mono(src)

    duration_secs = round(len(mono) / ANALYSIS_SR, 2)
    tempo, _ = librosa.beat.beat_track(y=mono, sr=ANALYSIS_SR)
    bpm = round(float(np.atleast_1d(tempo)[0]), 2)
    if bpm < 70.0:
        bpm = round(bpm * 2.0, 2)
    tuning_st = float(librosa.estimate_tuning(y=mono, sr=ANALYSIS_SR))
    est_key = _detect_key(mono, ANALYSIS_SR, tuning_st)

    bar_secs = 240.0 / bpm
    total_bars = max(4, int(round(duration_secs / bar_secs)))

    energy_4bar = []
    for b in range(0, total_bars, 4):
        s0 = int(round(b * bar_secs * ANALYSIS_SR))
        s1 = int(round(min(duration_secs, (b + 4) * bar_secs) * ANALYSIS_SR))
        energy_4bar.append({"bar": b, "rms_db": _rms_db(mono[s0:s1])})

    drop_bars = []
    for i in range(1, len(energy_4bar)):
        prev_db = energy_4bar[i - 1]["rms_db"]
        cur_db = energy_4bar[i]["rms_db"]
        nxt_db = energy_4bar[i + 1]["rms_db"] if i + 1 < len(energy_4bar) else cur_db
        if prev_db - cur_db >= 3.0 or nxt_db - cur_db >= 3.0:
            drop_bars.append(energy_4bar[i]["bar"])

    tochka_candidates = [e for e in energy_4bar if e["bar"] >= (8 if total_bars > 16 else 0)]
    tochka_bar = max(tochka_candidates or energy_4bar, key=lambda e: e["rms_db"])["bar"]
    sections = _segment_sections(mono, bpm, total_bars, energy_4bar)

    stem_density = []
    stem_files = {name: stem_dir / f"{name}.wav" for name in _STEM_NAMES if (stem_dir / f"{name}.wav").is_file()}
    if stem_files:
        loaded = {}
        for name, p in stem_files.items():
            a, f_sr = sf.read(p, dtype="float32", always_2d=True)
            loaded[name] = (a.mean(axis=1), f_sr)
        for b in range(0, total_bars, 4):
            active = []
            for name, (arr, f_sr) in loaded.items():
                i0 = int(round(b * bar_secs * f_sr))
                i1 = int(round(min(len(arr), (b + 4) * bar_secs * f_sr)))
                if _rms_db(arr[i0:i1]) > -38.0:
                    active.append(name)
            stem_density.append({"bar": b, "active_stems": active, "count": len(active)})

    blueprint = {
        "slug": slug,
        "duration_secs": duration_secs,
        "estimated_bpm": bpm,
        "total_bars": total_bars,
        "estimated_key": est_key,
        "tuning_cents": round(tuning_st * 100.0, 1),
        "tochka_bar": int(tochka_bar),
        "drop_bars": drop_bars,
        "sections": sections,
        "energy_curve_4bar_db": energy_4bar,
        "active_stem_density": stem_density,
    }

    if out_json is not None:
        out_path = Path(out_json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(blueprint, indent=2), encoding="utf-8")
    elif src.is_dir():
        (src / "reference_blueprint.json").write_text(json.dumps(blueprint, indent=2), encoding="utf-8")

    return blueprint


if __name__ == "__main__":
    target_arg = sys.argv[1]
    out_arg = sys.argv[2] if len(sys.argv) > 2 else None
    bp = analyze_reference(target_arg, out_arg)
    print(json.dumps({k: bp[k] for k in ("slug", "estimated_key", "estimated_bpm", "total_bars", "tochka_bar", "drop_bars", "sections")}, indent=2))
