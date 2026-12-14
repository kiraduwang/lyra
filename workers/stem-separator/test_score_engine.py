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

    def test_declicker_removes_needle_spikes_without_crushing_stem(self):
        sr = score_engine.SR
        t = np.arange(sr * 2, dtype=np.float32) / sr
        clean = np.column_stack((0.18 * np.sin(2.0 * np.pi * 440.0 * t),) * 2).astype(np.float32)
        spiked = clean.copy()
        spiked[sr : sr + 2, :] = 10.0

        out = dict(score_engine._polish_mix_stems([("Vocals", spiked)], bpm=152.0))["Vocals"]
        self.assertLessEqual(float(np.max(np.abs(out))), 0.96)
        body_rms = float(np.sqrt(np.mean(out[sr // 4 : sr // 2] ** 2)))
        clean_rms = float(np.sqrt(np.mean(clean[sr // 4 : sr // 2] ** 2)))
        self.assertGreater(body_rms, clean_rms * 0.75)

    def test_preserve_stereo_gaps_around_active_overdub(self):
        rng = np.random.default_rng(16)
        master = rng.normal(0, .14, (48000, 2)).astype(np.float32)
        lead = np.zeros_like(master)
        lead[8000:18000] = master[8000:18000]
        lead[29000:35000] = master[29000:35000]
        out = score_engine.overdub_lead_on_intact_master(master, lead, sr=48000)
        tail_frames = round(48000 * .160)
        protected = np.ones(len(lead), dtype=bool)
        for start, end in ((8000, 18000), (29000, 35000)):
            protected[start:end + tail_frames] = False
            self.assertGreater(np.max(np.abs(out[start:end] - master[start:end])), .01)
            self.assertGreater(np.max(np.abs(out[end:end + 2400] - master[end:end + 2400])), .001)
        np.testing.assert_array_equal(out[protected], master[protected])

    def test_overdub_lead_on_intact_master_silent_window_and_low_phase(self):
        sr = score_engine.SR
        t = np.arange(sr * 3, dtype=np.float64) / sr
        # Stereo master with wide >140Hz side content and mono <140Hz bass
        sub = 0.20 * np.sin(2.0 * np.pi * 65.0 * t)
        mid_hi_l = 0.16 * np.sin(2.0 * np.pi * 1600.0 * t)
        mid_hi_r = 0.16 * np.sin(2.0 * np.pi * 1600.0 * t + 0.7)
        master = np.column_stack((sub + mid_hi_l, sub + mid_hi_r)).astype(np.float32)

        # Lead is completely silent in [0..1.5s], active in [1.5..3.0s]
        lead = np.zeros_like(master)
        lead_sig = (0.04 * np.sin(2.0 * np.pi * 1800.0 * t[int(1.5 * sr) :])).astype(np.float32)
        lead[int(1.5 * sr) :, 0] = lead_sig
        lead[int(1.5 * sr) :, 1] = lead_sig

        out = score_engine.overdub_lead_on_intact_master(master, lead, sr=sr, target_rel_db=-0.5)
        # (a1) Silent window [0.2s..1.2s] must leave master virtually bit-identical
        diff = float(np.max(np.abs(out[int(0.2 * sr) : int(1.2 * sr)] - master[int(0.2 * sr) : int(1.2 * sr)])))
        self.assertLess(diff, 1e-4)

        # (a2) <140 Hz mono phase correlation >= 0.98
        from scipy import signal as sp_sig

        sos = sp_sig.butter(2, 140.0, btype="lowpass", fs=sr, output="sos")
        lo = sp_sig.sosfilt(sos, out, axis=0)
        cor_lo = float(np.corrcoef(lo[:, 0], lo[:, 1])[0, 1])
        self.assertGreaterEqual(cor_lo, 0.98)

    def test_overdub_lead_active_rms_stages_within_1db_of_target(self):
        sr = score_engine.SR
        t = np.arange(sr * 2, dtype=np.float64) / sr
        master = np.column_stack((0.18 * np.sin(2.0 * np.pi * 300.0 * t),) * 2).astype(np.float32)
        # Quiet raw lead (-19 dB below master, above -38 dBFS active gate) at 900 Hz (outside duck band)
        quiet_lead = np.column_stack((0.03 * np.sin(2.0 * np.pi * 900.0 * t),) * 2).astype(np.float32)

        out = score_engine.overdub_lead_on_intact_master(
            master, quiet_lead, sr=sr, target_rel_db=-0.5, duck_db=0.0, early_room_mix=0.0
        )
        added_lead = out - master
        m_rms = float(np.sqrt(np.mean(master[sr // 4 : (3 * sr) // 4] ** 2)))
        l_rms = float(np.sqrt(np.mean(added_lead[sr // 4 : (3 * sr) // 4] ** 2)))
        rel_db = 20.0 * np.log10((l_rms + 1e-12) / (m_rms + 1e-12))
        self.assertAlmostEqual(rel_db, -0.5, delta=1.0)

    def test_master_intact_never_invokes_htdemucs_on_raw_master(self):
        import tempfile
        import soundfile as sf
        from unittest import mock

        scripts_dir = str(Path(__file__).resolve().parents[2] / "scripts")
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        import lyra_hybrid_daw as lhd

        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            sr = score_engine.SR
            t = np.arange(sr * 2, dtype=np.float32) / sr
            raw = np.column_stack((0.2 * np.sin(2.0 * np.pi * 220.0 * t),) * 2).astype(np.float32)
            raw_p = work / "raw_master.wav"
            sf.write(str(raw_p), raw, sr, subtype="FLOAT")

            with mock.patch.object(lhd.ace_engine, "split_and_clean_ace_master") as m_split:
                m_wav, stems, rep, meta = lhd._run_master_intact_pipeline(
                    raw_master_wav=raw_p,
                    work_dir=work,
                    bpm=152.0,
                    theory={"bars": 8, "chorus_bar": 2, "climax_bar": 6},
                    fuse_ripped=None,
                    master_target_lufs=-9.5,
                )
            m_split.assert_not_called()
            self.assertTrue(m_wav.is_file())
            self.assertIn("Backing_Master", stems)
            self.assertLessEqual(meta["tp_dbtp"], -1.0)


if __name__ == "__main__":
    unittest.main()
