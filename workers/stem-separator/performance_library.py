"""Lyra V7 Performance Pattern Library (melody-free phrase & pocket storage).

Strictly separated from `taste_ledger.jsonl` (human preference/selection history):
this module stores objective, measured joint performance patterns and approved
outcomes in `performance_metrics.jsonl`, indexed by:
  - role (e.g., bass, rhythm_guitar, lead_acoustic, brass_ensemble)
  - meter (e.g., 3/4, 6/8, 4/4)
  - tempo_bpm (tempo-normalized bar-phase indexing)
  - articulation (e.g., tololoche_slap, choked_rasgueo, open_strum, legato_brass)
  - phrase_function (e.g., groove_loop, pickup, turnaround, chorus_lift, cadence)
  - confidence ([0, 1])
  - provenance (source_song_id, player_id, extraction_method, verified_cleanroom)

Melody-free transfer guarantee:
Patterns store ONLY dimensionless bar-phase coordinates `phase_in_bar in [0, 1)`,
signed timing residuals (ms), relative accent deltas (dB), attack rise times (ms),
and 80 ms decay contrast (dB) — NEVER pitch sequences, MIDI note numbers, or
reference audio samples.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any


@dataclass
class RoleEventSlot:
    """Single melody-free performance event in bar-phase coordinates."""
    phase_in_bar: float          # [0.0, 1.0) normalized to bar duration
    timing_residual_ms: float    # signed offset vs shared pulse (+ = late, - = early)
    accent_db: float             # relative level vs role median (dB)
    attack_rise_ms: float        # 10%->90% envelope rise time (ms)
    decay_80ms_db: float         # energy drop 80 ms post-onset (dB, more negative = shorter/choked)
    articulation: str = "neutral"
    confidence: float = 1.0

    def validate(self) -> None:
        if not (0.0 <= self.phase_in_bar < 1.0):
            raise ValueError(f"phase_in_bar must be in [0, 1), got {self.phase_in_bar}")
        if not (0.0 <= self.confidence <= 1.0):
            raise ValueError(f"confidence must be in [0, 1], got {self.confidence}")
        for name, val in (
            ("timing_residual_ms", self.timing_residual_ms),
            ("accent_db", self.accent_db),
            ("attack_rise_ms", self.attack_rise_ms),
            ("decay_80ms_db", self.decay_80ms_db),
        ):
            if not math.isfinite(val):
                raise ValueError(f"{name} must be finite")


@dataclass
class JointPerformancePattern:
    """Joint multi-role phrase behavior (zero pitch/melody/audio-sample leakage)."""
    pattern_id: str
    meter: str                          # "3/4", "6/8", "4/4"
    tempo_bpm: float
    phrase_function: str                # "groove_loop", "pickup", "turnaround", "cadence"
    roles: list[str]                    # e.g. ["bass", "rhythm_guitar"]
    articulation_tags: list[str]        # e.g. ["tololoche_slap", "choked_rasgueo"]
    inter_role_lag_ms: dict[str, float] # e.g. {"bass_vs_rhythm_guitar": -10.5}
    role_slots: dict[str, list[RoleEventSlot]]
    confidence: float
    provenance: dict[str, Any]          # {"song_id", "player_id", "method", "no_ref_samples": True}

    def validate(self) -> None:
        if not self.pattern_id or not self.meter or self.tempo_bpm <= 0:
            raise ValueError("pattern_id, meter, and positive tempo_bpm are required")
        if not (0.0 <= self.confidence <= 1.0):
            raise ValueError("confidence must be in [0, 1]")
        if not self.provenance.get("song_id") or not self.provenance.get("player_id"):
            raise ValueError("provenance must include song_id and player_id for held-out validation")
        if self.provenance.get("no_ref_samples") is not True:
            raise ValueError("provenance.no_ref_samples must be True (cleanroom rule)")
        for role, slots in self.role_slots.items():
            if role not in self.roles:
                raise ValueError(f"role_slots key {role!r} missing from roles list")
            for s in slots:
                s.validate()

    def to_dict(self) -> dict[str, Any]:
        self.validate()
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "JointPerformancePattern":
        slots = {
            role: [RoleEventSlot(**s) for s in slist]
            for role, slist in data.get("role_slots", {}).items()
        }
        obj = cls(
            pattern_id=data["pattern_id"],
            meter=data["meter"],
            tempo_bpm=float(data["tempo_bpm"]),
            phrase_function=data["phrase_function"],
            roles=list(data["roles"]),
            articulation_tags=list(data["articulation_tags"]),
            inter_role_lag_ms={k: float(v) for k, v in data.get("inter_role_lag_ms", {}).items()},
            role_slots=slots,
            confidence=float(data["confidence"]),
            provenance=dict(data["provenance"]),
        )
        obj.validate()
        return obj


class PerformanceLibrary:
    """Append-only JSONL store for objective performance patterns (`performance_metrics.jsonl`)."""

    def __init__(self, path: Path | str):
        p = Path(path)
        if p.name.lower() == "taste_ledger.jsonl":
            raise ValueError("PerformanceLibrary must stay strictly separate from taste_ledger.jsonl")
        self.path = p

    def append(self, pattern: JointPerformancePattern) -> None:
        pattern.validate()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(pattern.to_dict(), sort_keys=True, allow_nan=False) + "\n")

    def load_all(self) -> list[JointPerformancePattern]:
        if not self.path.exists():
            return []
        out: list[JointPerformancePattern] = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                out.append(JointPerformancePattern.from_dict(json.loads(line)))
        return out

    def query(
        self,
        *,
        meter: str,
        tempo_bpm: float,
        roles: list[str],
        phrase_function: str | None = None,
        articulation: str | None = None,
        min_confidence: float = 0.5,
        exclude_song_id: str | None = None,
        exclude_player_id: str | None = None,
        top_k: int = 5,
    ) -> list[tuple[float, JointPerformancePattern]]:
        """Retrieve ranked patterns by meter, tempo proximity, role overlap, and articulation.

        Supports strict held-out filtering via `exclude_song_id` and `exclude_player_id`.
        """
        req_roles = set(roles)
        scored: list[tuple[float, JointPerformancePattern]] = []
        for pat in self.load_all():
            if pat.meter != meter:
                continue
            if pat.confidence < min_confidence:
                continue
            if exclude_song_id and pat.provenance.get("song_id") == exclude_song_id:
                continue
            if exclude_player_id and pat.provenance.get("player_id") == exclude_player_id:
                continue
            if phrase_function and pat.phrase_function != phrase_function:
                continue

            pat_roles = set(pat.roles)
            role_iou = len(req_roles & pat_roles) / max(1, len(req_roles | pat_roles))
            if role_iou <= 0.0:
                continue

            tempo_ratio = abs(pat.tempo_bpm - tempo_bpm) / max(tempo_bpm, 1.0)
            tempo_score = math.exp(-4.0 * tempo_ratio)
            art_bonus = 0.15 if (articulation and articulation in pat.articulation_tags) else 0.0
            score = (0.45 * role_iou) + (0.30 * tempo_score) + (0.25 * pat.confidence) + art_bonus
            scored.append((round(score, 4), pat))

        scored.sort(key=lambda x: x[0], reverse=True)
        return scored[:top_k]


def transfer_phrase_behavior_melody_free(
    target_events_ms: list[float],
    target_bar_dur_ms: float,
    pattern: JointPerformancePattern,
    role: str,
    *,
    strength: float = 0.6,
    max_shift_ms: float = 12.0,
    phase_tolerance: float = 0.06,
) -> list[dict[str, Any]]:
    """Compute melody-free timing & accent targets for a role without touching pitch/harmony.

    Each target onset is mapped to bar-phase `[0, 1)`, matched to the nearest
    pattern slot within `phase_tolerance`, and given a bounded differential shift:
        delta_ms = clip(strength * conf * (desired_residual_ms - existing_residual_ms), ±max_shift_ms)
    Unmatched events (ornaments/rests) receive 0.0 ms shift.
    """
    if target_bar_dur_ms <= 0:
        raise ValueError("target_bar_dur_ms must be > 0")
    slots = pattern.role_slots.get(role, [])
    tempo_scale = pattern.tempo_bpm / (60000.0 * 3.0 / target_bar_dur_ms) if pattern.meter in ("3/4", "6/8") else 1.0
    # Clamp tempo scaling to avoid extreme distortion on mismatched tempos
    tempo_scale = max(0.75, min(1.33, tempo_scale))

    transfers: list[dict[str, Any]] = []
    for idx, t_ms in enumerate(target_events_ms):
        phase = (t_ms % target_bar_dur_ms) / target_bar_dur_ms
        best_slot = None
        best_dist = phase_tolerance + 1.0
        for s in slots:
            # Circular bar-phase distance
            d = min(abs(phase - s.phase_in_bar), 1.0 - abs(phase - s.phase_in_bar))
            if d <= phase_tolerance and d < best_dist:
                best_dist = d
                best_slot = s
        if best_slot is None:
            transfers.append({
                "event_idx": idx,
                "time_ms": round(t_ms, 3),
                "matched": False,
                "shift_ms": 0.0,
                "target_accent_db": 0.0,
                "target_decay_80ms_db": None,
            })
        else:
            delta_phase = ((phase - best_slot.phase_in_bar + 0.5) % 1.0) - 0.5
            existing_res_ms = delta_phase * target_bar_dur_ms
            desired_res_ms = best_slot.timing_residual_ms * tempo_scale
            raw_shift = strength * best_slot.confidence * (desired_res_ms - existing_res_ms)
            clamped = max(-max_shift_ms, min(max_shift_ms, raw_shift))
            transfers.append({
                "event_idx": idx,
                "time_ms": round(t_ms, 3),
                "matched": True,
                "shift_ms": round(clamped, 3),
                "target_accent_db": round(best_slot.accent_db * strength, 3),
                "target_decay_80ms_db": round(best_slot.decay_80ms_db, 2),
                "articulation": best_slot.articulation,
            })
    return transfers


def validate_held_out_retrieval(library: PerformanceLibrary) -> dict[str, Any]:
    """Leave-one-song-out & leave-one-player-out validation of pattern retrieval.

    Measures whether the library can retrieve a same-meter, same-role pattern from
    a DIFFERENT song and DIFFERENT player, and reports residual error against the held-out pattern.
    """
    all_pats = library.load_all()
    if len(all_pats) < 2:
        return {"evaluated": 0, "hit_rate": 0.0, "mean_inter_role_lag_err_ms": None, "passed": False}

    hits = 0
    lag_errors: list[float] = []
    for pat in all_pats:
        res = library.query(
            meter=pat.meter,
            tempo_bpm=pat.tempo_bpm,
            roles=pat.roles,
            phrase_function=pat.phrase_function,
            exclude_song_id=pat.provenance["song_id"],
            exclude_player_id=pat.provenance["player_id"],
            top_k=1,
        )
        if res:
            hits += 1
            _, match = res[0]
            for k, v in pat.inter_role_lag_ms.items():
                if k in match.inter_role_lag_ms:
                    lag_errors.append(abs(v - match.inter_role_lag_ms[k]))

    hit_rate = hits / len(all_pats)
    mean_err = round(sum(lag_errors) / len(lag_errors), 3) if lag_errors else None
    return {
        "evaluated": len(all_pats),
        "hits": hits,
        "hit_rate": round(hit_rate, 4),
        "mean_inter_role_lag_err_ms": mean_err,
        "passed": hit_rate > 0.0,
    }
