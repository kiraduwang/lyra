"""Canonical atomic Session Graph for Lyra V7 (ACE-Step + Local DSP + REAPER).

Enforces:
- Meter-parameterized musical truth (3/4, 6/8, 4/4 via beats_per_bar + bar_anchors_sec)
- Single Timing Authority (timing_owner) so MIDI jitter, beat-snapping, and track delays never stack
- Human approval gate (hook_approved_by_human) before Record Finisher
- Lead acoustic protection (lead_acoustic stems never MIDI-resynthesized)
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field, asdict
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

VALID_STAGES = ("hook_forge", "record_finisher")
VALID_TIMING_OWNERS = ("raw_audio", "performance_transfer", "midi_humanize")
VALID_INSTRUMENT_CLASSES = (
    "lead_acoustic",
    "rhythm_guitar",
    "bass",
    "vocal_lead",
    "drums",
    "brass_ensemble",
    "pad_strings",
    "backing_master",
)


def parse_timesignature(timesig: str) -> tuple[int, int]:
    """Parse '3/4', '6/8', '4/4' into (numerator, denominator)."""
    parts = timesig.strip().split("/")
    if len(parts) != 2:
        raise ValueError(f"Invalid time signature: {timesig!r}")
    num, den = int(parts[0]), int(parts[1])
    if num <= 0 or den not in (2, 4, 8, 16):
        raise ValueError(f"Unsupported time signature: {timesig!r}")
    return num, den


def bar_duration_sec(bpm: float, timesignature: str = "4/4") -> float:
    """Exact bar duration in seconds for any simple or compound meter.

    Convention: bpm is quarter-note BPM (matching ACE-Step / REAPER).
    3/4 @ 120 BPM -> 1.500 s; 4/4 @ 120 BPM -> 2.000 s; 6/8 @ 120 quarter-BPM -> 1.500 s.
    """
    if bpm <= 0:
        raise ValueError("BPM must be positive")
    num, den = parse_timesignature(timesignature)
    quarter_beats_per_bar = num * (4.0 / den)
    return quarter_beats_per_bar * (60.0 / float(bpm))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class StemEntry:
    stem_id: str
    path: str
    sha256: str
    instrument_class: str
    sample_rate: int = 48000
    protected_raw: bool = False
    sample_offset_samples: int = 0
    muted: bool = False
    parent_hashes: list[str] = field(default_factory=list)

    def validate(self) -> None:
        if self.instrument_class not in VALID_INSTRUMENT_CLASSES:
            raise ValueError(f"Unknown instrument_class: {self.instrument_class!r}")
        if self.instrument_class == "lead_acoustic":
            self.protected_raw = True


@dataclass
class SessionGraph:
    song_id: str
    genre_lane: str
    nominal_bpm: float
    timesignature: str = "4/4"
    keyscale: str = "D minor"
    sample_rate: int = 48000
    stage: str = "hook_forge"
    hook_approved_by_human: bool = False
    timing_owner: str = "raw_audio"
    tuning_offset_cents: float = 0.0
    bar_anchors_sec: list[float] = field(default_factory=list)
    reference_dna_path: str | None = None
    performance_branch: str = "none"
    stems: list[StemEntry] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def beats_per_bar(self) -> float:
        num, den = parse_timesignature(self.timesignature)
        return num * (4.0 / den)

    def validate(self) -> None:
        if self.stage not in VALID_STAGES:
            raise ValueError(f"Invalid stage: {self.stage!r}")
        if self.timing_owner not in VALID_TIMING_OWNERS:
            raise ValueError(f"Invalid timing_owner: {self.timing_owner!r}")
        parse_timesignature(self.timesignature)
        if self.nominal_bpm <= 0:
            raise ValueError("nominal_bpm must be > 0")
        if self.stage == "record_finisher" and not self.hook_approved_by_human:
            raise PermissionError("Record Finisher is locked until hook_approved_by_human=True")
        if self.bar_anchors_sec and any(
            b <= a for a, b in zip(self.bar_anchors_sec, self.bar_anchors_sec[1:])
        ):
            raise ValueError("bar_anchors_sec must be strictly increasing")
        for stem in self.stems:
            stem.validate()

    def allow_midi_humanize(self) -> bool:
        return self.timing_owner == "midi_humanize"

    def allow_audio_timing_transfer(self) -> bool:
        return self.timing_owner == "performance_transfer"

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        d = asdict(self)
        d["beats_per_bar"] = self.beats_per_bar
        return d

    def save_atomic(self, path: Path) -> Path:
        self.validate()
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self.to_dict(), indent=2, allow_nan=False)
        with NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as tmp:
            tmp.write(payload)
            tmp_name = tmp.name
        os.replace(tmp_name, path)
        return path

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SessionGraph":
        raw = dict(data)
        raw.pop("beats_per_bar", None)
        stems = [StemEntry(**s) if isinstance(s, dict) else s for s in raw.pop("stems", [])]
        obj = cls(**raw, stems=stems)
        obj.validate()
        return obj

    @classmethod
    def load(cls, path: Path) -> "SessionGraph":
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls.from_dict(raw)
