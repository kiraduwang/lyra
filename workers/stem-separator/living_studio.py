"""The Living Studio Council: unifies Composer Brain, Treatise, and DAW Audio Auditing.

Instead of passive prose, 4 Living Studio Chairs actively co-direct and critique every
rendered preview WAV (`Lyra Master.wav` + solo stems) using real audio-token auditioning.
Any chair scoring < 8/10 vetoes promotion until fixed in the score & FX.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class StudioChair:
    chair_id: str
    title: str
    masters: str
    mandate: str
    audition_question: str


STUDIO_CHAIRS: dict[str, StudioChair] = {
    "pocket_chair": StudioChair(
        chair_id="pocket_chair",
        title="Pocket Chair",
        masters="Quincy Jones + Michael Jackson + Dr. Dre + Kanye West",
        mandate="2-second head-nod gravity, snapping kick/snare contrast, Beat-1 weight, and mono bass locked with kick sidechain.",
        audition_question="Does the groove make you nod within 2 seconds without harmonic filler masking kick/bass punch?",
    ),
    "architect_chair": StudioChair(
        chair_id="architect_chair",
        title="Architect Chair",
        masters="Shoji Meguro + J.S. Bach + Ludwig van Beethoven",
        mandate="3-4 note motivic economy, contrary-motion bass with bar-4/8 turnaround pull, and seamless rock/orchestral fusion.",
        audition_question="Does the motif + heavy guitar/bass evolve with clear bar-4/8 turnaround pull instead of looping statically?",
    ),
    "hook_chair": StudioChair(
        chair_id="hook_chair",
        title="Hook & Subtraction Chair",
        masters="Max Martin + Finneas + Prince + Charlie Puth",
        mandate="Vocals ALWAYS soar OVER the locked Beat + Heavy Guitar + Hook (never drop guitar/beat when vocals enter; <=7 pitched backing tracks max), Mandatory Simultaneous Multi-Stem Fusion (>=4.0s phrases), and Radical Subtraction only for Verse-2 drops or stray clashes.",
        audition_question="Do the vocals/choir ride right OVER the full beat, heavy guitar, and hook without turn-taking, and what stray 1k-3kHz clutter or Verse-2 layer did you subtract?",
    ),
    "mix_chair": StudioChair(
        chair_id="mix_chair",
        title="Mix Sculptor Chair",
        masters="Bruce Swedien + Maurice Ravel + Hans Zimmer + BNYX",
        mandate="3D Frequency Box separation, studio-cleaned stems, beat-locked `target_bars`, smooth transitions (`reverse_swell` / `riser` / `impact` / `automation` filter sweeps), shared room glue, and per-track DAW FX punch.",
        audition_question="Do vocals/instruments build smoothly via reverse-reverb swells, filter sweeps, and risers instead of hard 85 ms block jumps, and does everything sit inside one shared acoustic room?",
    ),
}

STAGE_ACTIVE_CHAIRS: dict[str, tuple[str, ...]] = {
    "pocket": ("pocket_chair",),
    "riff": ("pocket_chair", "architect_chair"),
    "hook": ("pocket_chair", "architect_chair", "hook_chair", "mix_chair"),
    "full": ("pocket_chair", "architect_chair", "hook_chair", "mix_chair"),
}


def build_council_brief(
    stage: str, hit_dna: dict[str, Any] | None = None, min_score: int = 8
) -> str:
    """Synthesize live Council directives + Hit DNA cues for the given production stage."""
    chair_ids = STAGE_ACTIVE_CHAIRS.get(stage, STAGE_ACTIVE_CHAIRS["hook"])
    lines = [
        f"THE LIVING STUDIO COUNCIL — ACTIVE CHAIRS FOR STAGE='{stage.upper()}' (veto below {min_score}/10):",
    ]
    for cid in chair_ids:
        c = STUDIO_CHAIRS[cid]
        lines.append(
            f"- **{c.title} ({c.masters})**: {c.mandate} Audio check: {c.audition_question}"
        )

    if hit_dna:
        lines.append("\nHIT DNA LESSONS TO HONOR RIGHT NOW:")
        for key in ("charli_billie_guess", "mj_billie_jean", "wet_leg_mangetout", "blooming_villain"):
            entry = hit_dna.get(key)
            if isinstance(entry, dict):
                bits = [f"{k}={v}" for k, v in entry.items() if k in ("pocket", "hook", "space", "mix") and isinstance(v, str)]
                if bits:
                    lines.append(f"  * {key}: " + " | ".join(bits[:2]))

    req_json = ", ".join(f'"{cid}": {{"score": 1..10, "heard": "...", "action": "..."}}' for cid in chair_ids)
    lines.append(
        "\nCOUNCIL LOG CONTRACT (`exports/studio_council_log.json`): "
        f"After listening to the actual rendered WAVs, write/update a JSON object containing {{{req_json}}}. "
        f"Every active chair MUST honestly grade the audio (1..10). If any chair < {min_score}, fix the music/`fx` until all chairs reach >= {min_score}/10!"
    )
    return "\n".join(lines)


def validate_council_log(
    log_path: Path, required_chairs: tuple[str, ...], min_score: int = 8
) -> tuple[list[str], list[str]]:
    """Validate exports/studio_council_log.json and return (format_errors, vetoed_chairs)."""
    if not log_path.is_file():
        return (["Missing exports/studio_council_log.json (Living Studio Council sign-off required)."], [])
    try:
        data = json.loads(log_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return ([f"Invalid JSON in exports/studio_council_log.json: {exc}"], [])
    if not isinstance(data, dict):
        return (["exports/studio_council_log.json must be a JSON object."], [])

    format_errors: list[str] = []
    vetoed_chairs: list[str] = []
    for cid in required_chairs:
        entry = data.get(cid)
        if not isinstance(entry, dict):
            format_errors.append(f"studio_council_log.json missing active chair '{cid}'.")
            continue
        score = entry.get("score")
        if not isinstance(score, (int, float)) or not (1 <= float(score) <= 10):
            format_errors.append(f"Chair '{cid}' invalid score {score!r} (must be 1..10).")
            continue
        heard = str(entry.get("heard", "")).strip()
        action = str(entry.get("action", "")).strip()
        if len(heard) < 12:
            format_errors.append(f"Chair '{cid}' must describe concrete audio heard in 'heard' (>= 12 chars).")
        if len(action) < 8:
            format_errors.append(f"Chair '{cid}' must record specific refinement/subtraction in 'action' (>= 8 chars).")
        if float(score) < float(min_score):
            vetoed_chairs.append(f"{cid} scored {score}/10 (< {min_score}): {heard} -> {action}")

    return format_errors, vetoed_chairs
