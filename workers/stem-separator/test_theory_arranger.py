"""Offline unit tests for Composer Brain Theory & Producer-Video Arranger."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf

from theory_arranger import (
    SR,
    analyze_audio_theory,
    apply_producer_video_arrangement,
    build_composer_brain_counterline,
    compute_harmonic_shift,
    filter_real_studio_midi_tracks,
    parse_key_root,
)


class TestTheoryArranger(unittest.TestCase):
    def test_detects_d_minor_chroma_and_energy_contour(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            wav = Path(td) / "d_minor_test.wav"
            secs = 16.0
            t = np.arange(round(secs * SR), dtype=np.float64) / SR
            # D3 (146.83 Hz), F3 (174.61 Hz), A3 (220.00 Hz), D4 (293.66 Hz)
            chord = (
                np.sin(2.0 * np.pi * 146.83 * t)
                + np.sin(2.0 * np.pi * 174.61 * t)
                + np.sin(2.0 * np.pi * 220.00 * t)
                + np.sin(2.0 * np.pi * 293.66 * t)
            ) * 0.15
            # Low intro -> rising chorus half
            env = np.where(t < 7.0, 0.4, 1.0)
            stereo = np.column_stack((chord * env, chord * env)).astype(np.float32)
            sf.write(wav, stereo, SR, subtype="FLOAT")

            info = analyze_audio_theory(wav, fallback_bpm=120.0)
            self.assertEqual(info["root_pc"], 2)  # D
            self.assertEqual(info["mode"], "minor")
            self.assertEqual(info["key"], "D minor")
            self.assertGreater(info["climax_bar"], info["chorus_bar"])

    def test_compute_harmonic_shift_and_compatibility(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            meta = Path(td) / "meta.json"
            meta.write_text(
                json.dumps({"estimated_key": "C# major", "estimated_bpm": 152.0, "tuning_cents": 5.0}),
                encoding="utf-8",
            )
            shift, bpm, ok = compute_harmonic_shift(meta, target_root_pc=2)  # C# -> D (+1 st)
            self.assertTrue(ok)
            self.assertEqual(bpm, 152.0)
            self.assertAlmostEqual(shift, 0.95, places=2)

            shift_far, _, ok_far = compute_harmonic_shift(meta, target_root_pc=7)  # C# -> G (+6 st)
            self.assertFalse(ok_far)
            self.assertLessEqual(abs(shift_far), 2.0)

    def test_composer_brain_counterline_and_producer_video_arrangement(self) -> None:
        root_pc, mode = parse_key_root("D minor")
        midi_tracks = build_composer_brain_counterline(
            root_pc=root_pc, mode=mode, bpm=136.0, bars=24, chorus_bar=10, climax_bar=16
        )
        self.assertEqual(len(midi_tracks), 3)
        names = {t["name"] for t in midi_tracks}
        self.assertEqual(names, {"Strings", "Cello_Spic", "Brass"})
        for trk in midi_tracks:
            self.assertIn(trk["preset"], ("sfz_strings", "sfz_cello_spic", "sfz_brass"))
            self.assertTrue(all(n["step"] >= 10 * 16 for n in trk["notes"]))
            self.assertTrue(all("duration_steps" in n and "velocity" in n for n in trk["notes"]))

        mixed = midi_tracks + [{"name": "Synth", "preset": "lead_pluck", "notes": [{"step": 0, "duration_steps": 4, "pitch": 60, "velocity": 90}]}]
        filtered = filter_real_studio_midi_tracks(mixed)
        self.assertEqual({t["name"] for t in filtered}, {"Strings", "Cello_Spic", "Brass"})

        plan = apply_producer_video_arrangement(
            {"bpm": 136.0, "bars": 24, "tracks": {}, "transitions": []},
            {"bars": 24, "intro_end_bar": 4, "pre_drop_bar": 9.5, "chorus_bar": 10, "climax_bar": 16},
        )
        self.assertGreaterEqual(len(plan["transitions"]), 4)
        self.assertTrue(
            any(a["param"] == "gain_db" and a["to_val"] <= -4.0 for a in plan["tracks"]["Guitar"]["automation"])
        )


if __name__ == "__main__":
    unittest.main()
