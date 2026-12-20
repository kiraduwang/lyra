"""Local stereo decode, stem transcription and portable type-1 MIDI export."""
import json
import os
import struct
from itertools import groupby
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy import signal

import reference_dna
import reference_deconstructor
import session_graph

SR = 48000
ROLES = ("Vocals", "Guitar", "Bass", "Drums", "Piano", "Other")


def _load(path):
    x, rate = reference_dna.read_wav_stereo(Path(path))
    if not x.size or not np.isfinite(x).all():
        raise ValueError("Empty or non-finite audio")
    return x if rate == SR else signal.resample_poly(x, SR, rate, axis=0)


def _separate(wav, folder):
    root = os.getenv("LYRA_MODELS")
    if root:
        import split_worker
        try:
            config = Path(root) / "htdemucs_6s.yaml"
            weights = Path(root) / "5c90dfd2-34c22ccb.th"
            # Accept CRLF and LF variants of the verified single-model config.
            if config.read_text().strip() == "models: ['5c90dfd2']" and weights.is_file():
                folder.mkdir(exist_ok=True)
                split_worker.separate(wav, folder)  # verifies full weights SHA-256 before loading
                paths = {name: folder / (name + ".wav") for name in ROLES}
                if all(p.is_file() and sf.info(p).frames for p in paths.values()):
                    return paths
        except Exception:
            # Optional separator dependencies, invalid weights or incomplete output.
            return None


def sound_signature(x, sr=SR):
    def band(lo, hi):
        sos = signal.butter(4, [lo, hi], fs=sr, btype="band", output="sos")
        return signal.sosfilt(sos, x, axis=0)

    low = band(20, 140)
    corr = np.corrcoef(low.T)[0, 1] if low.std(axis=0).min() > 1e-10 else 1.
    energy = np.array([np.mean(low**2), np.mean(band(140, 4000)**2),
                       np.mean(band(4000, min(20000, sr*.48))**2)])
    energy /= max(energy.sum(), 1e-20)
    mid, side = x.mean(axis=1), (x[:, 0] - x[:, 1]) / 2
    width = np.linalg.norm(side) / max(np.linalg.norm(mid), 1e-12)
    crest = 20 * np.log10((np.abs(x).max()+1e-12) / (np.sqrt(np.mean(x*x))+1e-12))
    return dict(spectral_tilt=dict(zip(("low", "mid", "high"), energy.tolist())),
                crest_db=round(float(crest), 3), low_mono_corr=round(float(corr), 4),
                side_mid=round(float(width), 4),
                prompt_tags=["wide stereo" if width > .3 else "focused center",
                             "deep bass" if energy[0] > .3 else "balanced bass",
                             "bright highs" if energy[2] > .15 else "warm tone",
                             "dynamic transients" if crest > 12 else "tight dynamics"])


def _levels(x):
    envelope = np.max(np.abs(x), axis=1)
    active = envelope > .001  # -60 dBFS, either channel
    first = int(active.argmax()) if active.any() else len(x)
    return dict(leading_silence_sec=first / SR,
                peak_dbfs=float(20 * np.log10(max(envelope.max(), 1e-12))),
                integrated_rms_dbfs=float(10 * np.log10(max(np.mean(x*x, dtype=np.float64), 1e-24))))


def _guitar_position(pitch):
    # Conventional string numbers, prefer the lowest available fret.
    for string, tuning in enumerate((64, 59, 55, 50, 45, 40), 1):
        if 0 <= pitch - tuning <= 24:
            return dict(suggested_string=string, fret=pitch - tuning)
    return {}


def _note(pitch, start, end, strength):
    pitch = int(pitch)
    name = "C C# D D# E F F# G G# A A# B".split()[pitch % 12]
    return dict(pitch=pitch, note_name=f"{name}{pitch//12-1}", start_sec=float(start),
                end_sec=float(end), velocity=int(np.clip(round(127*strength), 1, 127)))


def _transcribe(path, x, role, use_basic_pitch):
    import librosa

    if np.max(np.abs(x)) < 1e-7:
        return []
    if use_basic_pitch and role not in ("Bass", "Vocals", "Drums"):
        try:
            from basic_pitch.inference import predict
        except ImportError:
            pass
        else:
            return [_note(p, a, b, v) for a, b, p, v, *_ in predict(str(path))[2]]
    y = signal.resample_poly(x.mean(axis=1), 1, 2).astype(np.float32)
    sr, hop = SR//2, 256
    dt = hop/sr
    length = len(x)/SR
    notes = []
    if role in ("Bass", "Vocals"):
        lo, hi = (30, 350) if role == "Bass" else (65, 1200)
        f0, _, _ = librosa.pyin(y, sr=sr, fmin=lo, fmax=hi, frame_length=2048, hop_length=hop)
        pitches = np.where(np.isfinite(f0), np.rint(librosa.hz_to_midi(f0)), -1).astype(int)
        rms = librosa.feature.rms(y=y, hop_length=hop)[0]
        i = 0
        for p, group in groupby(pitches):
            j = i + len(list(group))
            if p >= 0 and j-i >= 4:
                notes.append(_note(p, i*dt, min(j*dt, length), rms[i:j].max()/max(rms.max(), 1e-8)))
            i = j
    elif role == "Drums":
        for p, lo, hi in [(36, 30, 150), (38, 180, 3500), (42, 5000, 11000)]:
            z = signal.sosfilt(signal.butter(3, [lo, hi], fs=sr, btype="band", output="sos"), y)
            envelope = np.sqrt(np.add.reduceat(z*z, np.arange(0, len(z), hop))/hop)
            rise = np.maximum(0, np.diff(envelope, prepend=0))
            peaks = signal.find_peaks(np.r_[0, rise, 0], height=max(1e-5, rise.max()*.15), distance=5)[0]-1
            for i in peaks:
                notes.append(_note(p, i*dt, min(length, i*dt+.08), rise[i]/rise.max()))
    else:
        spec = np.abs(librosa.cqt(y, sr=sr, hop_length=hop, fmin=librosa.midi_to_hz(24),
                                  n_bins=84, tuning=0))
        attacks = librosa.onset.onset_detect(y=y, sr=sr, hop_length=hop)
        bounds = np.unique(np.r_[0, attacks, spec.shape[1]])
        for i, j in zip(bounds, bounds[1:]):
            if i*dt >= length:
                continue
            level = spec[:, i:j].mean(axis=1)
            peaks = signal.find_peaks(np.r_[0, level, 0], height=max(level.max()*.28, spec.max()*.025))[0]-1
            for k in sorted(peaks, key=level.__getitem__, reverse=True)[:6]:
                notes.append(_note(24+k, i*dt, min(length, j*dt), level[k]/spec.max()))
    return sorted(notes, key=lambda n: n["start_sec"])


def _vlq(n):
    data = [n & 127]
    while n > 127:
        n >>= 7
        data.append(128 | (n & 127))
    return bytes(reversed(data))


def _write_midi(path, tracks, bpm):
    tempo = round(60_000_000/bpm)

    def chunk(name, events):
        label = name.encode()
        data = b"\0\xff\x03" + _vlq(len(label)) + label + events + b"\0\xff\x2f\0"
        return b"MTrk" + struct.pack(">I", len(data)) + data

    with path.open("wb") as f:
        f.write(struct.pack(">4sIHHH", b"MThd", 6, 1, len(tracks)+1, 480))
        f.write(chunk("Tempo", b"\0\xff\x51\x03" + tempo.to_bytes(3, "big")))
        for idx, (name, notes) in enumerate(tracks.items()):
            channel = 9 if name == "Drums" else idx
            events = []
            for n in notes:
                a = round(n["start_sec"]*480e6/tempo)
                b = max(a+1, round(n["end_sec"]*480e6/tempo))
                events.extend([(a, 144+channel, n["pitch"], n["velocity"]), (b, 128+channel, n["pitch"], 0)])
            last = 0
            data = bytearray()
            for tick, *message in sorted(events):
                data.extend(_vlq(tick-last))
                data.extend(message)
                last = tick
            f.write(chunk(name, bytes(data)))


def decode_song_to_stems_and_midi(audio_path, out_dir, *, run_separation=True, use_basic_pitch=False) -> dict:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    wav, midi = out/"Mix_48k.wav", out/"Reconstruction.mid"
    if Path(audio_path).resolve() in [p.resolve() for p in (wav, midi, out/"decoded_notes.json")]:
        raise ValueError("Choose a separate decode directory")
    x = _load(audio_path)
    sf.write(wav, x, SR, subtype="FLOAT")
    ir = reference_deconstructor.deconstruct_reference(str(wav), run_basic_pitch=False)
    paths = _separate(wav, out/"stems") if run_separation else None
    mode = "htdemucs_6s" if paths else "mix_fallback"
    paths = paths or {"Mix": wav}
    master = sound_signature(x)
    signatures, notes = {}, {}
    for role, path in paths.items():
        audio = x if role == "Mix" else _load(path)
        signatures[role] = master if role == "Mix" else sound_signature(audio)
        notes[role] = _transcribe(path, audio, role, use_basic_pitch)
    for note in notes.get("Guitar", []):
        note.update(_guitar_position(note["pitch"]))
    bpm = ir["grid"]["active_bpm"] or 120.
    _write_midi(midi, notes, bpm)
    manifest = dict(**_levels(x), sample_rate=SR, bpm=bpm, meter=ir["grid"]["active_meter"] or "4/4",
                    key=ir["key_estimate"]["key"], bar_chords=[b["chord"] for b in ir["bar_map"]],
                    source_sha256=session_graph.sha256_file(Path(audio_path)), separation_mode=mode,
                    stems={k: str(p.resolve()) for k, p in paths.items()}, notes=notes,
                    midi_path=str(midi.resolve()), sound_signature=dict(master=master, stems=signatures))
    (out/"decoded_notes.json").write_text(json.dumps(manifest, allow_nan=False, indent=2), encoding="utf8")
    return manifest
