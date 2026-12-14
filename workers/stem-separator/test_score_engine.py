"""Offline unit tests for score_engine studio expression, range linting, and mix bus polish."""
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import score_engine  # noqa: E402


class TestScoreEngine(unittest.TestCase):
    def test_validate_and_clamp_midi_tracks(self):
        tracks = [
            {
                "name": "Strings",
                "preset": "sfz_strings",
                "notes": [
                    {"step": 0.0, "pitch": 38, "duration_steps": 4.0, "velocity": 90},
                    {"step": 4.0, "pitch": 108, "duration_steps": 4.0, "velocity": 90},
                ],
            },
            {
                "name": "Tuba",
                "preset": "sfz_tuba",
                "notes": [{"step": 0.0, "pitch": 74, "duration_steps": 4.0, "velocity": 95}],
            },
            {
                "name": "Drums",
                "preset": "sfz_drums_full",
                "notes": [
                    {"step": 0.0, "pitch": 36, "duration_steps": 1.0, "velocity": 115},
                    {"step": 2.0, "pitch": 42, "duration_steps": 1.0, "velocity": 80},
                ],
            },
        ]
        out = score_engine.validate_and_clamp_midi_tracks(tracks)
        # sfz_strings bounds (55, 96): 38 -> 62 (+24), 108 -> 96 (-12)
        self.assertEqual([n["pitch"] for n in out[0]["notes"]], [62, 96])
        # sfz_tuba bounds (28, 58): 74 -> 50 (-24)
        self.assertEqual(out[1]["notes"][0]["pitch"], 50)
        # drums untouched
        self.assertEqual([n["pitch"] for n in out[2]["notes"]], [36, 42])

        with self.assertRaises(ValueError):
            score_engine.validate_and_clamp_midi_tracks(
                [{"name": "Empty", "preset": "sfz_piano", "notes": []}]
            )

    def test_midi_expression_and_humanization(self):
        piano_rpp = score_engine._midi_item_rpp(
            [
                {"step": 0.0, "pitch": 60, "duration_steps": 4.0, "velocity": 85},
                {"step": 2.0, "pitch": 67, "duration_steps": 4.0, "velocity": 80},
                {"step": 16.0, "pitch": 62, "duration_steps": 8.0, "velocity": 90},
            ],
            bars=2,
            total_secs=4.0,
            preset="sfz_piano",
            bpm=138.0,
        )
        self.assertIn("b0 40 7f", piano_rpp)
        self.assertIn("b0 40 00", piano_rpp)

        strings_rpp = score_engine._midi_item_rpp(
            [{"step": 0.0, "pitch": 69, "duration_steps": 8.0, "velocity": 88}],
            bars=2,
            total_secs=4.0,
            preset="sfz_strings",
            bpm=138.0,
        )
        self.assertIn("b0 0b", strings_rpp)

        drum_notes = [
            {"step": 0.0, "pitch": 36, "duration_steps": 1.0, "velocity": 120},
            {"step": 2.0, "pitch": 42, "duration_steps": 1.0, "velocity": 75},
        ]
        drums_a = score_engine._midi_item_rpp(
            drum_notes, bars=1, total_secs=2.0, preset="sfz_drums_full", bpm=120.0
        )
        drums_b = score_engine._midi_item_rpp(
            drum_notes, bars=1, total_secs=2.0, preset="sfz_drums_full", bpm=120.0
        )
        self.assertEqual(drums_a, drums_b)
        # Kick at step 0 stays at delta 0
        self.assertIn("E 0 90 24 78", drums_a)

    def test_polish_mix_stems(self):
        sr = score_engine.SR
        t = np.arange(sr * 2, dtype=np.float32) / sr
        rumble = (0.3 * np.sin(2.0 * np.pi * 50.0 * t) + 0.2 * np.sin(2.0 * np.pi * 880.0 * t))
        strings = np.column_stack((rumble, rumble)).astype(np.float32)
        bass = np.column_stack((0.4 * np.sin(2.0 * np.pi * 65.0 * t),) * 2).astype(np.float32)
        kick_pulse = np.where((t % 0.5) < 0.04, 0.8 * np.sin(2.0 * np.pi * 55.0 * t), 0.0)
        drums = np.column_stack((kick_pulse, kick_pulse)).astype(np.float32)
        vocal = np.column_stack((0.35 * np.sin(2.0 * np.pi * 600.0 * t),) * 2).astype(np.float32)

        out = score_engine._polish_mix_stems(
            [("Strings", strings), ("Bass", bass), ("Drums", drums), ("Vocals", vocal)],
            bpm=120.0,
        )
        self.assertEqual(len(out), 4)
        by_name = dict(out)
        for name, arr in out:
            self.assertEqual(arr.dtype, np.float32, name)
            self.assertEqual(arr.shape, (sr * 2, 2), name)
            self.assertTrue(np.isfinite(arr).all(), name)
            self.assertLessEqual(float(np.max(np.abs(arr))), 0.98 + 1e-6, name)

        # Verify 120 Hz highpass removes 50 Hz rumble in Strings relative to bass
        str_50hz = float(
            np.mean(
                np.abs(score_engine._butter(by_name["Strings"], 80.0, "lowpass")[sr // 4 :])
            )
        )
        raw_50hz = float(
            np.mean(np.abs(score_engine._butter(strings, 80.0, "lowpass")[sr // 4 :]))
        )
        self.assertLess(str_50hz, raw_50hz * 0.25)

        # Verify kick-to-bass sidechain creates slight attenuation on beat
        self.assertLess(float(np.max(np.abs(by_name["Bass"]))), float(np.max(np.abs(bass))) + 1e-5)

    def test_apply_track_fx_and_preset_sidechain(self):
        sr = score_engine.SR
        t = np.arange(sr * 2, dtype=np.float32) / sr
        raw = np.column_stack((0.35 * np.sin(2.0 * np.pi * 440.0 * t),) * 2).astype(np.float64)
        fx_out = score_engine._apply_track_fx(
            raw,
            {
                "highpass_hz": 120.0,
                "eq_low_db": 2.0,
                "eq_mid_db": -3.0,
                "eq_mid_hz": 440.0,
                "eq_high_db": 2.0,
                "drive": 0.4,
                "comp_amount": 0.5,
                "width": 1.2,
                "delay_mix": 0.2,
                "delay_div": 0.5,
            },
            bpm=130.0,
            is_low_role=False,
        )
        self.assertEqual(fx_out.shape, raw.shape)
        self.assertTrue(np.isfinite(fx_out).all())
        # Delay + width + EQ should noticeably alter L vs R and spectral balance
        self.assertGreater(float(np.max(np.abs(fx_out[:, 0] - fx_out[:, 1]))), 0.005)

        # Verify preset-based role detection triggers drum->bass sidechain even without name tokens!
        kick_pulse = np.where((t % 0.5) < 0.04, 0.85 * np.sin(2.0 * np.pi * 55.0 * t), 0.0)
        ride_and_iron = np.column_stack((kick_pulse, kick_pulse)).astype(np.float32)
        low_anchor = np.column_stack((0.45 * np.sin(2.0 * np.pi * 65.0 * t),) * 2).astype(np.float32)
        meta = {
            "Ride and iron": {"preset": "sfz_drums_full", "is_stem": False, "fx": {}},
            "Anchor": {"preset": "sfz_bass", "is_stem": False, "fx": {"drive": 0.0, "comp_amount": 0.0, "sidechain_db": 6.0}},
        }
        polished = score_engine._polish_mix_stems(
            [("Ride and iron", ride_and_iron), ("Anchor", low_anchor)],
            bpm=120.0,
            track_meta=meta,
        )
        anchor_out = dict(polished)["Anchor"]
        # Kick at t=0.5s should duck bass cleanly compared to settled off-beat right before kick
        rms_on_kick = float(np.sqrt(np.mean(anchor_out[round(0.515 * sr) : round(0.540 * sr)] ** 2)))
        rms_off_beat = float(np.sqrt(np.mean(anchor_out[round(0.420 * sr) : round(0.470 * sr)] ** 2)))
        self.assertLess(rms_on_kick, rms_off_beat * 0.80)

    def test_automation_and_transitions(self):
        import tempfile
        import soundfile as sf

        sr = score_engine.SR
        t = np.arange(sr * 4, dtype=np.float32) / sr
        sig = np.column_stack((0.35 * np.sin(2.0 * np.pi * 440.0 * t) + 0.25 * np.sin(2.0 * np.pi * 6000.0 * t),) * 2).astype(np.float64)
        # 2 bars at 120 BPM = 4.0s
        swept = score_engine._apply_automation(
            sig,
            [
                {"param": "gain_db", "from_bar": 0.0, "to_bar": 1.0, "from_val": -18.0, "to_val": 0.0},
                {"param": "lowpass_hz", "from_bar": 1.0, "to_bar": 2.0, "from_val": 350.0, "to_val": 12000.0},
            ],
            bpm=120.0,
        )
        self.assertEqual(swept.shape, sig.shape)
        self.assertTrue(np.isfinite(swept).all())
        # Bar 0 opening should be much quieter than settled bar 1 opening
        self.assertLess(float(np.sqrt(np.mean(swept[: sr // 4] ** 2))), float(np.sqrt(np.mean(swept[round(1.6 * sr) : round(1.9 * sr)] ** 2))) * 0.4)

        with tempfile.TemporaryDirectory() as tmp:
            td = Path(tmp)
            vox_p = td / "Vocals.wav"
            sf.write(vox_p, np.column_stack((0.3 * np.sin(2.0 * np.pi * 440.0 * t[: sr * 2]),) * 2), sr)
            res = score_engine._render_transitions(
                [
                    {"kind": "reverse_swell", "at_bar": 2.0, "bars_len": 1.0, "source_wav": str(vox_p)},
                    {"kind": "riser", "at_bar": 2.0, "bars_len": 1.0},
                    {"kind": "impact", "at_bar": 2.0},
                ],
                stem_tracks=[],
                bpm=120.0,
                bars=4,
                workdir=td,
            )
            self.assertIsNotNone(res)
            name, wav_out = res
            self.assertEqual(name, "Transitions")
            arr, _ = sf.read(wav_out, dtype="float32", always_2d=True)
            self.assertTrue(np.isfinite(arr).all())
            self.assertGreater(float(np.max(np.abs(arr))), 0.05)


if __name__ == "__main__":
    unittest.main()
