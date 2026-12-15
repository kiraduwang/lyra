"""4/4 musical intervals use half-open coordinates throughout."""
from dataclasses import dataclass
import math
import re
import numpy as np
from scipy.signal import find_peaks


@dataclass(frozen=True)
class TimeRange:
    start_bar: float
    end_bar: float
    bpm: float
    tail_sec: float = 0.0

    def __post_init__(self):
        if not all(map(math.isfinite, vars(self).values())) or not (
                0 <= self.start_bar < self.end_bar and self.bpm > 0 and self.tail_sec >= 0):
            raise ValueError("invalid interval")

    @classmethod
    def parse(cls, bars, bpm):
        m = re.fullmatch(r"([1-9]\d*)-([1-9]\d*)", bars)
        if not m:
            raise ValueError("expected inclusive bars such as 5-8")
        return cls(int(m[1])-1, int(m[2]), bpm)

    @property
    def start_sec(self):
        return self.start_bar * 240 / self.bpm

    @property
    def section_end_sec(self):
        return self.end_bar * 240 / self.bpm

    @property
    def eof_with_tail_sec(self):
        return self.section_end_sec + self.tail_sec


def measure_onset_deviation_ms(audio, downbeats_sec, pickup_grace_sec=0.15, *, sr=48000, nominal=False):
    """Measure the nearest attack per downbeat within the search window."""
    x = np.asarray(audio, dtype=float).reshape(len(audio), -1)
    grid = np.asarray(downbeats_sec, dtype=float)
    if not len(grid) or not np.isfinite(grid).all() or np.any(np.diff(grid) <= 0):
        raise ValueError("invalid grid")
    hop = max(1, round(sr / 1000))
    levels = np.maximum.reduceat(abs(x).max(axis=1), np.arange(0, len(x), hop))
    flux = np.maximum(0, np.diff(levels, prepend=0))
    peaks = find_peaks(np.r_[0, flux, 0], height=max(1e-7, flux.max()*.1), distance=30)[0]-1
    times = peaks * hop / sr
    times = times[times >= grid[0]]
    errors = [1000 * min(abs(times-t)) for t in grid if len(times) and min(abs(times-t)) <= pickup_grace_sec]
    return dict(median_ms=float(np.median(errors)) if errors else None,
                p90_ms=float(np.percentile(errors, 90)) if errors else None,
                matched=len(errors), beat_grid_verified=bool(errors) and not nominal)
