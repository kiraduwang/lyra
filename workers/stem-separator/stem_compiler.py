"""Null-gated separation auditor, GCC-PHAT shared-source aligner, and bounded differential microtiming.

Enforces Lyra V7 DSP safety rules:
1. GCC-PHAT (<= 1 ms alignment) runs ONLY when Peak-to-Sidelobe Ratio >= 8.0 (shared audio).
2. Unedited separation recombination (Condition C) must pass null residual <= -24 dB and
   cross-stem bleed <= -12 dB; otherwise abort separation and fall back to intact-bed + overdub.
3. Differential microtiming shifts are bounded, confidence-weighted, and gap-tolerant.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
from scipy import ndimage, signal


@dataclass
class SeparationAuditResult:
    passed: bool
    null_residual_db: float
    max_bleed_db: float
    action: str  # "proceed_stem_timing" | "abort_fallback_intact_overdub"
    reasons: list[str]


def gcc_phat_shared_lag_ms(
    ref: np.ndarray,
    tgt: np.ndarray,
    sr: int,
    *,
    max_lag_ms: float = 30.0,
    min_psr: float = 8.0,
) -> tuple[float | None, float]:
    """Estimate sub-ms lag ONLY for verifiably shared audio (PSR >= min_psr).

    Returns (lag_ms, psr). If psr < min_psr, returns (None, psr) to prevent
    phase-collapsing unrelated takes.
    """
    r = ref.mean(axis=1) if ref.ndim == 2 else np.asarray(ref, dtype=np.float64)
    t = tgt.mean(axis=1) if tgt.ndim == 2 else np.asarray(tgt, dtype=np.float64)
    n = 1 << int(np.ceil(np.log2(len(r) + len(t) - 1)))
    R = np.fft.rfft(r, n) * np.conj(np.fft.rfft(t, n))
    denom = np.maximum(np.abs(R), 1e-12)
    cc = np.fft.irfft(R / denom, n)
    m = int(round(max_lag_ms * sr / 1000.0))
    lags = np.arange(-m, m + 1)
    vals = np.array([cc[l % n] for l in lags], dtype=np.float64)
    pk_i = int(np.argmax(vals))
    pk = float(vals[pk_i])
    guard = max(3, int(round(0.001 * sr)))
    mask = np.abs(np.arange(len(vals)) - pk_i) > guard
    sidelobes = vals[mask]
    psr = (pk - float(np.mean(sidelobes))) / (float(np.std(sidelobes)) + 1e-12)
    if psr < min_psr:
        return None, psr
    return float(lags[pk_i] * 1000.0 / sr), psr


def audit_condition_c_separation(
    original: np.ndarray,
    stems: dict[str, np.ndarray],
    *,
    max_null_db: float = -24.0,
    max_bleed_db: float = -12.0,
) -> SeparationAuditResult:
    """Verify unedited stem recombination (Condition C) before allowing any stem warp."""
    if not stems:
        return SeparationAuditResult(False, 0.0, 0.0, "abort_fallback_intact_overdub", ["no_stems"])
    if not np.all(np.isfinite(original)):
        return SeparationAuditResult(False, 0.0, 0.0, "abort_fallback_intact_overdub", ["nonfinite_original"])
    for name, arr in stems.items():
        if not np.all(np.isfinite(arr)):
            return SeparationAuditResult(False, 0.0, 0.0, "abort_fallback_intact_overdub", [f"nonfinite_stem:{name}"])
    recombined = np.zeros_like(original, dtype=np.float64)
    for arr in stems.values():
        n = min(len(original), len(arr))
        recombined[:n] += arr[:n]
    orig_norm = float(np.linalg.norm(original) + 1e-12)
    err_norm = float(np.linalg.norm(recombined - original) + 1e-12)
    null_db = float(20.0 * np.log10(err_norm / orig_norm))

    # Pairwise cross-correlation proxy for bleed (0 dB = identical, -inf = orthogonal)
    names = list(stems.keys())
    max_bleed = -99.0
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            a = stems[names[i]].reshape(-1)
            b = stems[names[j]].reshape(-1)
            n = min(len(a), len(b))
            denom = float(np.linalg.norm(a[:n]) * np.linalg.norm(b[:n]) + 1e-12)
            corr = abs(float(np.dot(a[:n], b[:n])) / denom)
            bleed_db = float(20.0 * np.log10(max(corr, 1e-6)))
            if bleed_db > max_bleed:
                max_bleed = bleed_db

    reasons: list[str] = []
    if null_db > max_null_db:
        reasons.append(f"null_residual_db={null_db:.1f}>{max_null_db:.1f}")
    if max_bleed > max_bleed_db:
        reasons.append(f"bleed_db={max_bleed:.1f}>{max_bleed_db:.1f}")

    passed = not reasons
    return SeparationAuditResult(
        passed=passed,
        null_residual_db=round(null_db, 2),
        max_bleed_db=round(max_bleed, 2),
        action="proceed_stem_timing" if passed else "abort_fallback_intact_overdub",
        reasons=reasons,
    )


def match_events_with_gaps(
    src_times_ms: np.ndarray,
    ref_times_ms: np.ndarray,
    *,
    max_gap_ms: float = 45.0,
) -> list[tuple[int, int | None]]:
    """Greedy monotonic nearest-neighbor matcher with explicit gap abstention.

    Unmatched source events (e.g., extra ornaments or rests) map to None -> 0 ms shift.
    """
    matches: list[tuple[int, int | None]] = []
    used_ref: set[int] = set()
    for si, st in enumerate(src_times_ms):
        if len(ref_times_ms) == 0:
            matches.append((si, None))
            continue
        diffs = np.abs(ref_times_ms - st)
        ri = int(np.argmin(diffs))
        if diffs[ri] <= max_gap_ms and ri not in used_ref:
            used_ref.add(ri)
            matches.append((si, ri))
        else:
            matches.append((si, None))
    return matches


def compute_differential_shifts_ms(
    ref_residuals_ms: np.ndarray,
    src_residuals_ms: np.ndarray,
    confidences: np.ndarray,
    *,
    alpha: float = 0.6,
    max_move_ms: float = 18.0,
    min_confidence: float = 0.35,
) -> np.ndarray:
    """Bounded, confidence-weighted differential shift: clip(alpha * c * (ref - src))."""
    c = np.clip(np.asarray(confidences, dtype=np.float64), 0.0, 1.0)
    raw = alpha * c * (np.asarray(ref_residuals_ms, dtype=np.float64) - np.asarray(src_residuals_ms, dtype=np.float64))
    raw = np.where(c >= min_confidence, raw, 0.0)
    return np.clip(raw, -max_move_ms, max_move_ms)


def hpss_split(x: np.ndarray, sr: int, *, nperseg: int = 1024, kernel: int = 17) -> tuple[np.ndarray, np.ndarray]:
    """Median-filter Harmonic/Percussive Source Separation (FitzGerald 2010)."""
    stereo = x if x.ndim == 2 else np.column_stack([x, x])
    _, _, S = signal.stft(stereo.T, fs=sr, nperseg=nperseg, noverlap=nperseg * 3 // 4)
    mag = np.abs(S).mean(axis=0)
    h_med = ndimage.median_filter(mag, size=(1, kernel))
    p_med = ndimage.median_filter(mag, size=(kernel, 1))
    denom = h_med * h_med + p_med * p_med + 1e-16
    mask_h = (h_med * h_med) / denom
    mask_p = (p_med * p_med) / denom
    _, harm = signal.istft(S * mask_h[None, :, :], fs=sr, nperseg=nperseg, noverlap=nperseg * 3 // 4)
    _, perc = signal.istft(S * mask_p[None, :, :], fs=sr, nperseg=nperseg, noverlap=nperseg * 3 // 4)
    n = len(stereo)
    return harm.T[:n], perc.T[:n]


def summarize_fallback_policy() -> dict[str, Any]:
    return {
        "stems_bleed_or_null_fail": "Abort stem warp; preserve Backing_Master intact; run tone-only EQ/M-S match + dry acoustic overdub.",
        "unmatched_event": "Emit 0.0 ms shift (no-op); never force-snap ornaments or rests.",
        "stereo_only": "Allow global meter-verified HPSS tempo alignment + 6-band tone/M-S only; prohibit sub-bar stereo microtiming warps.",
    }
