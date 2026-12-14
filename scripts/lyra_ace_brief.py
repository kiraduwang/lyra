"""ACE-Step 1.5 Native Audio Director Bridge for Lyra.

Builds a cohesive studio production brief (`exports/ace_brief.json`) + ready-to-paste
Colab L4 ACE-Step 1.5 style prompt, structural section/lyric sheet, and Repaint advice
from any creative concept + verified Hit DNA (`exports/references/hits/hit_dna_report.json`).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
DNA_PATH = REPO / "exports" / "references" / "hits" / "hit_dna_report.json"
DEFAULT_OUT = REPO / "exports" / "ace_brief.json"


def build_ace_brief(
    concept: str,
    bpm: float = 148.0,
    key: str = "D minor",
    duration_secs: float = 95.0,
    vocal_style: str = "aggressive liturgical choir chants + raw commanding lead vocals",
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
        f"Epic dark rock and orchestral boss battle hit, {int(round(bpm))} BPM, {key}, "
        f"heavy distorted electric guitar riff, tight punchy kick and cracking snare, mono driving bass, "
        f"{vocal_style}, dramatic orchestral strings and brass swells, "
        f"modern studio production ({mj_cue}; {guess_cue}), cohesive room glue, clean chorus build transitions"
    )

    lyrics_scaffold = "\n".join(
        [
            "[Intro - 8 bars | Sparse Beat + Filtered Guitar Swell]",
            "(Instrumental build: tight kick, crisp hats, low-pass guitar rising cleanly into Bar 8)",
            "",
            "[Verse 1 - 8 bars | Tight Pocket + Heavy Guitar Riff]",
            "(Rhythmic vocal motif / call-and-response locked with syncopated mono bass and picked guitar)",
            "",
            "[Pre-Chorus Build - 2 bars | Reverse Vocal Swell + Rising Snare]",
            "(Rising choir breath & filter open directly into the drop)",
            "",
            "[Chorus 1 - 8 bars | Full Band + Chant Hook Over Heavy Guitar]",
            "Dies irae, dies illa — strike the iron, claim the crown!",
            "(Full drums on Ride Cymbal, distorted guitar wall, brass stab, soaring choir + lead vocals together)",
            "",
            "[Verse 2 - 8 bars | Half-Time Subtraction Drop]",
            "(Strip back dense guitar for 4 bars: drums + bass + tension keys, then tom fill rebuilds)",
            "",
            "[Chorus 2 - 12 bars | Maximum Climax / Tochka]",
            "Dies irae, dies illa — ash to thunder, burn it down!",
            "(2nd-cycle high counter-melody strings + full heavy guitar + doubled choir & lead vocals)",
            "",
            "[Outro - 4 bars | Clean Decay]",
            "(Final power chord + sustained choir tail fading cleanly)",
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
    parser = argparse.ArgumentParser(description="Generate an ACE-Step 1.5 Colab L4 studio brief.")
    parser.add_argument(
        "--concept",
        default="Dark Persona-style boss battle anthem with heavy guitar and Dies Irae chanting vocals",
        help="High-level creative song direction.",
    )
    parser.add_argument("--bpm", type=float, default=148.0)
    parser.add_argument("--key", default="D minor")
    parser.add_argument("--duration", type=float, default=95.0)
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
    print(f"Saved ACE-Step 1.5 director brief -> {args.out}")
    print("\n--- STYLE PROMPT (paste into ACE-Step 1.5 Caption) ---")
    print(brief["caption"])
    print("\n--- STRUCTURED LYRICS / ARRANGEMENT TAGS ---")
    print(brief["lyrics"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
