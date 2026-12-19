"""Offline deterministic test suite for Lyra V8 (Dissector, Articulation Physics, Recomposer, Hit Verifier).

Zero GPU, zero network, zero API spend (0 CU).
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import articulation_physics_v8 as phys
import astra_recomposer_v8 as rec
import hit_verifier_v8 as hv
import song_dissector_v8 as dis


def _make_multisection_34_song(sr: int = 48000) -> np.ndarray:
    """Synthesize a 16-bar (24.0 s @ 120 BPM 3/4) stereo track with quiet Intro/Breakdown and loud Chorus."""
    bar_sec = 1.5
    total_bars = 16
    n = int(sr * bar_sec * total_bars)
    t = np.arange(n) / float(sr)
    l_ch = np.zeros(n, dtype=np.float64)
    r_ch = np.zeros(n, dtype=np.float64)

    for b in range(total_bars):
        i0 = int(b * bar_sec * sr)
        i1 = int((b + 1) * bar_sec * sr)
        tb = t[i0:i1] - t[i0]
        # Section dynamics: bars 0..3 Intro (quiet), 4..7 Chorus (loud+wide), 8..11 Breakdown (quiet), 12..15 Climax (loud+wide)
        loud = (4 <= b < 8) or (12 <= b < 16)
        amp = 0.42 if loud else 0.14
        env = np.exp(-((tb % 0.5) * 8.0))
        bass = amp * np.sin(2 * np.pi * 82.41 * tb) * env
        body = (amp * 0.6) * np.sin(2 * np.pi * (329.63 if loud else 246.94) * tb) * env
        pick = (amp * 0.45 if loud else amp * 0.15) * np.sin(2 * np.pi * 3200.0 * tb) * np.exp(-((tb % 0.25) * 35.0))
        l_ch[i0:i1] = bass + body + pick * (1.1 if loud else 1.0)
        r_ch[i0:i1] = bass + body * (0.85 if loud else 1.0) - pick * (0.75 if loud else -1.0)
    return np.column_stack([l_ch, r_ch])


class TestLyraV8Offline(unittest.TestCase):
    def test_01_song_dissector_6_layers_and_ssm_segmentation(self):
        sr = 48000
        audio = _make_multisection_34_song(sr)
        with tempfile.TemporaryDirectory() as td:
            wav_p = Path(td) / "ref_16bar.wav"
            sf.write(wav_p, audio.astype(np.float32), sr, subtype="PCM_24")
            bp = dis.dissect_song(wav_p, hint_bpm=120.0, hint_meter="3/4")
            self.assertEqual(bp["schema_version"], "lyra_v8_song_blueprint_1.0")
            self.assertTrue(bp["cleanroom_no_audio_samples"])
            self.assertGreaterEqual(len(bp["sections"]), 2)
            self.assertGreater(bp["macro_lift_db"], 3.0)
            self.assertEqual(len(bp["role_activity_matrix"]), 16)
            self.assertEqual(len(bp["harmonic_tension_arc"]), 16)
            self.assertEqual(len(bp["spatial_headroom_map"]), 16)
            self.assertGreater(bp["hook_window"]["recurrence_score"], 0.5)
            # Strict JSON serialization (no NaN/Inf)
            json.dumps(bp, allow_nan=False)

    def test_02_song_dissector_rejects_nan_and_handles_silence(self):
        sr = 48000
        with tempfile.TemporaryDirectory() as td:
            sil_p = Path(td) / "silent.wav"
            sf.write(sil_p, np.zeros((sr * 2, 2), dtype=np.float32), sr, subtype="PCM_24")
            bp_sil = dis.dissect_song(sil_p)
            self.assertEqual(bp_sil["grid"]["status"], "insufficient_signal")
            self.assertEqual(bp_sil["sections"], [])

            nan_p = Path(td) / "nan.wav"
            bad = np.zeros((sr, 2), dtype=np.float32)
            bad[50, 0] = np.nan
            sf.write(nan_p, bad, sr, subtype="FLOAT")
            with self.assertRaises(ValueError):
                dis.dissect_song(nan_p)

    def test_03_articulation_physics_correlated_pulse_and_guitar_strum(self):
        curve = phys.generate_ensemble_pulse_curve(36, 120.0, rubato_ms=6.0, drift_ms=4.0, seed=11)
        self.assertEqual(len(curve), 36)
        self.assertAlmostEqual(curve[0], 0.0, places=6)
        self.assertTrue(np.all(np.diff(curve) > 0.2))

        # Downstroke low->high stagger vs upstroke high->low stagger & choked gate
        down = phys.articulate_guitar_strum([52, 55, 59, 64], 1.0, 0.5, direction="down", choked=False)
        up_choked = phys.articulate_guitar_strum([52, 55, 59, 64], 1.5, 0.5, direction="up", choked=True)
        self.assertEqual([n.pitch for n in down], [52, 55, 59, 64])
        self.assertEqual([n.pitch for n in up_choked], [64, 59, 55, 52])
        self.assertGreater(down[-1].start_sec, down[0].start_sec)
        self.assertLessEqual(up_choked[0].duration_sec, 0.060)
        self.assertGreater(down[0].duration_sec, 0.20)

        # Bass approach grace note on root change
        bass = phys.articulate_bass_line([40, 40, 43], [0.0, 0.5, 1.0], 0.5, style="tololoche_slap")
        self.assertTrue(any(n.articulation == "approach_grace" for n in bass))

        # Breath phrase CC11 arcs
        c_notes, cc11 = phys.articulate_breath_phrase([
            {"pitch": 64, "start_sec": 0.0, "duration_sec": 1.5, "velocity": 90},
            {"pitch": 67, "start_sec": 1.5, "duration_sec": 1.5, "velocity": 96},
        ])
        self.assertLess(c_notes[0]["duration_sec"], 1.5)
        self.assertGreaterEqual(len(cc11), 8)

        # Acoustic glue locks <140 Hz mono without NaN
        sr = 48000
        t = np.arange(sr) / float(sr)
        wide_sub = np.column_stack([np.sin(2 * np.pi * 60 * t) * 0.3, -np.sin(2 * np.pi * 60 * t) * 0.1])
        glued = phys.sculpt_acoustic_glue(wide_sub, sr, room_mix=0.05)
        self.assertTrue(np.all(np.isfinite(glued)))
        self.assertEqual(glued.shape, wide_sub.shape)

    def test_04_astra_recomposer_end_to_end_and_cleanroom_guard(self):
        sr = 48000
        audio = _make_multisection_34_song(sr)
        with tempfile.TemporaryDirectory() as td:
            wav_p = Path(td) / "ref.wav"
            sf.write(wav_p, audio.astype(np.float32), sr, subtype="PCM_24")
            bp = dis.dissect_song(wav_p, hint_bpm=120.0, hint_meter="3/4")
            recomp = rec.recompose_from_blueprint(bp, title="Corona V8", target_key="D Minor")
            self.assertTrue(recomp["cleanroom_no_audio_samples"])
            self.assertEqual(recomp["session_graph"]["stage"], "hook_forge")
            self.assertFalse(recomp["session_graph"]["hook_approved_by_human"])
            self.assertEqual(recomp["session_graph"]["timing_owner"], "performance_transfer")
            self.assertGreater(recomp["tracks"]["bass"]["note_count"], 10)
            self.assertGreater(recomp["tracks"]["rhythm_guitar"]["note_count"], 40)
            self.assertGreater(recomp["tracks"]["choir_brass"]["note_count"], 4)

            # Reject blueprint missing cleanroom certification
            bad_bp = dict(bp, cleanroom_no_audio_samples=False)
            with self.assertRaises(ValueError):
                rec.recompose_from_blueprint(bad_bp)

    def test_05_hit_verifier_6_axis_pass_and_repair_routing(self):
        sr = 48000
        audio = _make_multisection_34_song(sr)
        with tempfile.TemporaryDirectory() as td:
            wav_p = Path(td) / "ref.wav"
            sf.write(wav_p, audio.astype(np.float32), sr, subtype="PCM_24")
            bp = dis.dissect_song(wav_p, hint_bpm=120.0, hint_meter="3/4")
            recomp = rec.recompose_from_blueprint(bp, title="Verified Hit V8")
            ver = hv.verify_recomposition_v8(recomp)
            self.assertTrue(ver["passed"], msg=str(ver))
            self.assertGreaterEqual(ver["overall_score"], 90.0)
            self.assertEqual(ver["hard_failures"], [])

            # Catch flat dynamics + robotic 0 ms pocket + cleanroom violation
            bad_recomp = json.loads(json.dumps(recomp))
            for s in bad_recomp["sections"]:
                s["target_gain_db"] = 0.0
                s["target_density"] = 0.8
            bad_recomp["ensemble_pulse_summary"]["role_pocket_ms"] = {"bass": 0.0, "rhythm_guitar": 0.0}
            ver_bad = hv.verify_recomposition_v8(bad_recomp, rendered_wav=wav_p, reference_sha256=bp["source_sha256"])
            self.assertFalse(ver_bad["passed"])
            self.assertIn("cleanroom_violation_rendered_equals_reference", ver_bad["hard_failures"])
            layers = {r["fault_layer"] for r in ver_bad["repair_actions"]}
            self.assertIn("COMPOSITION", layers)
            self.assertIn("PERFORMANCE", layers)

    def test_06_p0_fail_closed_verifier_empty_silent_and_antiphase(self):
        sr = 48000
        audio = _make_multisection_34_song(sr)
        with tempfile.TemporaryDirectory() as td:
            wav_p = Path(td) / "ref.wav"
            sf.write(wav_p, audio.astype(np.float32), sr, subtype="PCM_24")
            bp = dis.dissect_song(wav_p, hint_bpm=120.0, hint_meter="3/4")
            recomp = rec.recompose_from_blueprint(bp, title="FailClosed V8")

            # 1. Empty tracks MUST fail closed even with perfect metadata
            empty = json.loads(json.dumps(recomp))
            empty["tracks"] = {}
            v_empty = hv.verify_recomposition_v8(empty)
            self.assertFalse(v_empty["passed"])
            self.assertIn("missing_required_musical_content", v_empty["hard_failures"])

            # 2. Silent render MUST fail closed
            sil_p = Path(td) / "silent.wav"
            sf.write(sil_p, np.zeros((sr * 2, 2), dtype=np.float32), sr, subtype="PCM_24")
            v_sil = hv.verify_recomposition_v8(recomp, rendered_wav=sil_p)
            self.assertFalse(v_sil["passed"])
            self.assertIn("silent_render", v_sil["hard_failures"])

            # 3. Antiphase 110 Hz render MUST fail <140 Hz mono correlation gate
            t = np.arange(sr * 2) / float(sr)
            s110 = 0.25 * np.sin(2 * np.pi * 110.0 * t)
            anti_p = Path(td) / "anti110.wav"
            sf.write(anti_p, np.column_stack([s110, -s110]).astype(np.float32), sr, subtype="PCM_24")
            v_anti = hv.verify_recomposition_v8(recomp, rendered_wav=anti_p)
            self.assertFalse(v_anti["passed"])
            self.assertTrue(any(f.startswith("low_140hz_corr_low") for f in v_anti["hard_failures"]))

    def test_07_p0_major_minor_keys_odd_meters_and_short_pulse(self):
        # 1. Short pulse lengths 8 & 9 must never crash filtfilt
        for nb in (4, 8, 9, 12):
            c = phys.generate_ensemble_pulse_curve(nb, 120.0)
            self.assertEqual(len(c), nb)
            self.assertTrue(np.all(np.diff(c) > 0))

        # 2. Major vs Minor pitch-class accuracy
        fake_bp = {"cleanroom_no_audio_samples": True, "source_sha256": "abc", "grid": {"active_bpm": 120.0, "active_meter": "4/4"}, "sections": []}
        r_cmaj = rec.recompose_from_blueprint(fake_bp, target_key="C Major")
        r_cmin = rec.recompose_from_blueprint(fake_bp, target_key="C Minor")
        maj_pcs = {n["pitch"] % 12 for n in r_cmaj["tracks"]["rhythm_guitar"]["notes"][:4]}
        min_pcs = {n["pitch"] % 12 for n in r_cmin["tracks"]["rhythm_guitar"]["notes"][:4]}
        self.assertEqual(maj_pcs, {0, 4, 7})
        self.assertEqual(min_pcs, {0, 3, 7})
        with self.assertRaises(ValueError):
            rec.recompose_from_blueprint(fake_bp, target_key="H Lydian")

        # 3. Odd/compound meters (2/4, 3/4, 4/4, 5/8, 6/8, 7/8) & distinct 3/4 vs 6/8 accents
        for m in ("2/4", "3/4", "4/4", "5/8", "6/8", "7/8"):
            rm = rec.recompose_from_blueprint(fake_bp, target_meter=m, target_bpm=120.0)
            anchors = rm["session_graph"]["bar_anchors_sec"]
            self.assertEqual(len(anchors), 37)
            self.assertTrue(all(b > a for a, b in zip(anchors, anchors[1:])))
        self.assertNotEqual(rec._meter_event_offsets("3/4", 3.0, 0.9), rec._meter_event_offsets("6/8", 3.0, 0.9))

    def test_08_v8_studio_score_engine_bridge_and_closed_loop_repair(self):
        scripts_dir = Path(__file__).resolve().parents[2] / "scripts"
        if str(scripts_dir) not in sys.path:
            sys.path.insert(0, str(scripts_dir))
        import lyra_v8_studio as v8s

        fake_bp = {"cleanroom_no_audio_samples": True, "source_sha256": "abc", "grid": {"active_bpm": 120.0, "active_meter": "3/4"}, "sections": []}
        recomp = rec.recompose_from_blueprint(fake_bp, title="Studio Bridge V8")

        # Damage dynamics, density & pocket, then verify closed-loop self-repair restores PASS
        damaged = json.loads(json.dumps(recomp))
        for s in damaged["sections"]:
            s["target_gain_db"] = 0.0
            s["target_density"] = 0.8
        damaged["ensemble_pulse_summary"]["role_pocket_ms"] = {"bass": 0.0, "rhythm_guitar": 0.0}
        repaired, ver_after, hist = v8s.run_closed_loop_repair(damaged, max_rounds=2)
        self.assertTrue(ver_after["passed"], msg=str(ver_after))
        self.assertGreater(ver_after["overall_score"], hist[0]["score"])

        # Export to score_engine job preserves raw_audio timing_owner (no stacked MIDI jitter)
        job = v8s.export_to_score_engine_job(repaired)
        self.assertEqual(job["timing_owner"], "raw_audio")
        self.assertEqual(job["score"]["timesignature"], "3/4")
        self.assertEqual(len(job["score"]["midi_tracks"]), 3)
        self.assertGreater(len(job["score"]["midi_tracks"][0]["notes"]), 0)

    def test_09_acoustic_preview_synth_v8_zero_reaper(self):
        import acoustic_preview_synth_v8 as synth

        fake_bp = {"cleanroom_no_audio_samples": True, "source_sha256": "abc", "grid": {"active_bpm": 120.0, "active_meter": "3/4"}, "sections": []}
        recomp = rec.recompose_from_blueprint(fake_bp, title="Preview Synth V8")
        with tempfile.TemporaryDirectory() as td:
            out_wav = Path(td) / "preview.wav"
            info = synth.render_v8_preview_wav(recomp, out_wav, max_duration_sec=6.0)
            self.assertTrue(out_wav.is_file())
            self.assertEqual(info["sample_rate"], 48000)
            ver = hv.verify_recomposition_v8(recomp, rendered_wav=out_wav)
            self.assertTrue(ver["passed"], msg=str(ver))
            self.assertTrue(ver["audio_passed"])
            self.assertLessEqual(ver["audio_metrics"]["true_peak_dbtp"], -1.0)
            self.assertGreaterEqual(ver["audio_metrics"]["low_140hz_corr"], 0.90)

    def test_10_unified_v8_pipeline_end_to_end(self):
        import lyra_v8_pipeline as pipe

        sr = 48000
        audio = _make_multisection_34_song(sr)
        with tempfile.TemporaryDirectory() as td:
            ref_p = Path(td) / "ref.wav"
            out_d = Path(td) / "run_out"
            sf.write(ref_p, audio.astype(np.float32), sr, subtype="PCM_24")
            manifest = pipe.run_v8_pipeline(
                ref_p, out_d, title="Unified V8 Hit", preset_id="opera_belico",
                target_bpm=120.0, target_meter="3/4", max_preview_sec=6.0,
            )
            self.assertEqual(manifest["cost_cu"], 0.0)
            self.assertFalse(manifest["hook_approved_by_human"])
            self.assertTrue(manifest["verification"]["passed"], msg=str(manifest["verification"]))
            self.assertTrue(manifest["verification"]["audio_passed"])
            for rel in manifest["artifacts"].values():
                self.assertTrue((out_d / rel).is_file(), msg=f"Missing artifact {rel}")

    def test_11_colab_ace_dispatch_and_cleanroom_mocked(self):
        from unittest.mock import patch
        import colab_ace_client as cac
        import lyra_v8_pipeline as pipe

        sr = 48000
        t = np.arange(sr, dtype=np.float32) / sr
        ref_sig = np.stack([0.2 * np.sin(2 * np.pi * 220 * t), 0.2 * np.sin(2 * np.pi * 221 * t)], axis=-1)
        gen_sig = np.stack([0.25 * np.sin(2 * np.pi * 330 * t), 0.25 * np.sin(2 * np.pi * 332 * t)], axis=-1)

        def fake_run_ace_task(out_wav, payload, **kwargs):
            self.assertEqual(payload["task_type"], "cover")
            self.assertEqual(payload["audio_cover_strength"], 0.65)
            self.assertEqual(payload["timesignature"], "3/4")
            out = Path(out_wav)
            out.parent.mkdir(parents=True, exist_ok=True)
            sf.write(out, gen_sig, sr, subtype="PCM_24")
            return {"wav": str(out), "status": 200, "task_type": "cover"}

        with tempfile.TemporaryDirectory() as td:
            ref_p = Path(td) / "ref.wav"
            out_d = Path(td) / "colab_run"
            sf.write(ref_p, ref_sig, sr, subtype="PCM_24")
            with patch.object(cac, "run_ace_task", side_effect=fake_run_ace_task):
                manifest = pipe.run_colab_ace_pipeline(
                    out_d,
                    task_type="Cover",
                    prompt="requinto acoustic ballad",
                    reference_audio=ref_p,
                    title="Colab Mock Hit",
                    strength=0.65,
                    target_meter="3/4",
                    target_key="E Minor",
                )
            self.assertTrue(manifest["verification"]["passed"], msg=str(manifest["verification"]))
            self.assertTrue((out_d / "preview_v8.wav").is_file())
            self.assertTrue((out_d / "session_graph.json").is_file())
            self.assertTrue((out_d / "run_manifest_v8.json").is_file())

    def test_12_reaper_render_hook_gate_and_mocked_render(self):
        from unittest.mock import patch
        import lyra_v8_pipeline as pipe
        import score_engine as se

        sr = 48000
        audio = _make_multisection_34_song(sr)
        with tempfile.TemporaryDirectory() as td:
            ref_p = Path(td) / "ref.wav"
            out_d = Path(td) / "reaper_run"
            sf.write(ref_p, audio.astype(np.float32), sr, subtype="PCM_24")
            pipe.run_v8_pipeline(ref_p, out_d, title="Reaper Gate V8", target_bpm=120.0, target_meter="3/4", max_preview_sec=4.0)

            # Unapproved hook must be blocked
            with self.assertRaises(PermissionError):
                pipe.render_v8_run_in_reaper(out_d)

            # Approve hook atomically and verify mocked REAPER stem render succeeds
            sg_path = out_d / "session_graph.json"
            sg_data = json.loads(sg_path.read_text(encoding="utf-8"))
            sg_data["hook_approved_by_human"] = True
            sg_path.write_text(json.dumps(sg_data, indent=2), encoding="utf-8")

            def fake_render(job, reaper_out):
                rpp = Path(reaper_out) / "Lyra.rpp"
                stem = Path(reaper_out) / "bass.wav"
                rpp.write_text("<REAPER_PROJECT 0.1\n>\n", encoding="utf-8")
                stem.write_bytes(b"RIFF")
                return [stem]

            with patch.object(se, "render_score_session", side_effect=fake_render):
                res = pipe.render_v8_run_in_reaper(out_d)
            self.assertTrue(res["ok"])
            self.assertTrue(Path(res["rpp_path"]).is_file())
            self.assertEqual(len(res["stems"]), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
