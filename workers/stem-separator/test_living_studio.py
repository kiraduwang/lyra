"""Offline unit tests for The Living Studio Council."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from living_studio import STUDIO_CHAIRS, build_council_brief, validate_council_log


class TestLivingStudio(unittest.TestCase):
    def test_build_council_brief_stages_and_dna(self) -> None:
        pocket_brief = build_council_brief("pocket", hit_dna={"mj_billie_jean": {"pocket": "tight 2 and 4"}})
        self.assertIn("Pocket Chair", pocket_brief)
        self.assertNotIn("Hook & Subtraction Chair", pocket_brief)
        self.assertIn("mj_billie_jean", pocket_brief)

        hook_brief = build_council_brief("hook")
        for chair in STUDIO_CHAIRS.values():
            self.assertIn(chair.title, hook_brief)

    def test_validate_council_log_and_veto(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "studio_council_log.json"
            p.write_text(
                json.dumps(
                    {
                        "pocket_chair": {
                            "score": 9,
                            "heard": "Kick and mono bass lock tightly on the one with zero sub smear.",
                            "action": "Kept 3.5 dB kick-to-bass sidechain.",
                        },
                        "architect_chair": {
                            "score": 8,
                            "heard": "Bar 4 turnaround pulls hard into the dominant chord.",
                            "action": "Preserved C# minor scalar riff.",
                        },
                        "hook_chair": {
                            "score": 6,
                            "heard": "Hook gets stepped on by guitar chords during bars 2-3.",
                            "action": "Need to carve bar 2-3 accompaniment for breathing room.",
                        },
                        "mix_chair": {
                            "score": 8,
                            "heard": "320 Hz pocket cleaned and heavy guitar sits wide.",
                            "action": "Kept -2 dB carve at 320 Hz and +1.8 dB presence.",
                        },
                    }
                ),
                encoding="utf-8",
            )
            fmt_errs, vetoed = validate_council_log(
                p, ("pocket_chair", "architect_chair", "hook_chair", "mix_chair"), min_score=8
            )
            self.assertEqual(fmt_errs, [])
            self.assertEqual(len(vetoed), 1)
            self.assertIn("hook_chair scored 6/10", vetoed[0])


if __name__ == "__main__":
    unittest.main()
