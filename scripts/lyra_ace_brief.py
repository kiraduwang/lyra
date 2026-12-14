"""Radio-Grade ACE-Music & ACE-Step Director Bridge for Lyra.

Builds a cohesive studio production brief (`exports/ace_brief.json`) combining Max Martin
syllable symmetry, The Weeknd dark synth groove, Taylor Swift anthemic chorus lift, Persona 5
rock guitar energy, Mozart Requiem *Dies Irae* harmonic drama, and verified Hit DNA.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
DNA_PATH = REPO / "exports" / "references" / "hits" / "hit_dna_report.json"
DEFAULT_OUT = REPO / "exports" / "ace_brief.json"


def build_ace_brief(
    concept: str,
    bpm: float = 136.0,
    key: str = "D minor",
    duration_secs: float = 45.0,
    vocal_style: str = "commanding anthemic pop lead vocals doubled with epic liturgical Dies Irae choir",
) -> dict[str, Any]:
    dna = {}
    if DNA_PATH.is_file():
        try:
            dna = json.loads(DNA_PATH.read_text(encoding="utf-8"))
        except Exception:
            dna = {}

    guess_cue = dna.get("charli_billie_guess", {}).get("mix", "close dry vocals over deep sub punch")
    mj_cue = dna.get("mj_billie_jean", {}).get("pocket", "crisp 2-and-4 snare pocket with mono bass syncopation")
    villain_cue = dna.get("blooming_villain", {}).get("groove", "aggressive tight picked riff alternating clipped starts & sustained pulls")

    caption = (
        f"Radio-ready modern dark pop rock and orchestral anthem, {int(round(bpm))} BPM, {key}, "
        f"crystal clear Max Martin hook, pulsing analog synthwave arps inspired by The Weeknd, "
        f"heavy distorted Persona electric guitar riff, tight punchy kick and cracking dry snare, "
        f"mono sub-bass pocket, soaring {vocal_style} singing directly OVER the full band, "
        f"Mozart Requiem dramatic orchestral strings and brass swells, "
        f"massive explosive wide chorus lift ({mj_cue}; {guess_cue}), glossy radio master polish."
    )

    # Pure crisp singable syllable-locked lyrics + section tags ONLY (no spoken parenthetical stage notes).
    lyrics_scaffold = "\n".join(
        [
            "[Intro]",
            "Dies irae, dies illa!",
            "",
            "[Verse 1]",
            "Neon shadows on the marble floor",
            "Heartbeat knocking like a closing door",
            "Gold on the altar, fire in my veins",
            "Break every chain tonight, call out my name!",
            "",
            "[Pre-Chorus]",
            "Feel the thunder rising higher now",
            "Every silence turning into sound",
            "Three, two, one — let the heavens fall!",
            "",
            "[Chorus]",
            "Dies irae! Crown of iron and light!",
            "We own the night, we set the sky alight!",
            "Strike the chord, let the tempest roar!",
            "Dies irae! Forevermore!",
            "",
            "[Verse 2]",
            "Silver lightning in a midnight haze",
            "Guitars are screaming through the golden blaze",
            "No turning back when the empires shake",
            "Watch every shadow bow and awake!",
            "",
            "[Chorus]",
            "Dies irae! Crown of iron and light!",
            "We own the night, we set the sky alight!",
            "Strike the chord, let the tempest roar!",
            "Dies irae! Forevermore!",
            "",
            "[Outro]",
            "Dies irae, dies illa!",
            "Forevermore!",
        ]
    )

    return {
        "concept": concept,
        "bpm": bpm,
        "key": key,
        "duration_secs": duration_secs,
        "caption": caption,
        "lyrics": lyrics_scaffold,
        "colab_workflow": {
            "notebook": "colab/lyra_vocal_studio.ipynb",
            "model_config": "acestep-v15-turbo",
            "guitar_dna_hint": villain_cue,
            "import_command": r'powershell -ExecutionPolicy Bypass -File scripts\import-vocal-take.ps1 -WavPath "$env:USERPROFILE\Downloads\lyra_vocal_take.wav" -Name ace_vocal_take',
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate a radio-grade ACE-Music/ACE-Step director brief.")
    parser.add_argument(
        "--concept",
        default="Radio-grade dark pop rock & orchestral Mozart Dies Irae anthem",
        help="High-level creative song direction.",
    )
    parser.add_argument("--bpm", type=float, default=136.0)
    parser.add_argument("--key", default="D minor")
    parser.add_argument("--duration", type=float, default=45.0)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)

    brief = build_ace_brief(
        concept=args.concept,
        bpm=args.bpm,
        key=args.key,
        duration_secs=args.duration,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(brief, indent=2), encoding="utf-8")
    print(f"Saved ACE-Music radio director brief -> {args.out}")
    print("\n--- STYLE PROMPT ---")
    print(brief["caption"])
    print("\n--- SINGABLE LYRICS / STRUCTURE ---")
    print(brief["lyrics"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
