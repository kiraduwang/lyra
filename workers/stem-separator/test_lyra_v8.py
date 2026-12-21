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

    def test_decoded_reference_reuses_groove_before_verification(self):
        import lyra_v8_pipeline as pipe
        with tempfile.TemporaryDirectory() as td:
            source = Path(td)/"reference.wav"
            sf.write(source, _make_multisection_34_song(), 48000)
            decoded = dict(source_sha256=pipe.sg.sha256_file(source), separation_mode="mix_fallback",
                           bpm=120., meter="3/4")
            folder = Path(td)/"run"
            pipe.run_v8_pipeline(source, folder, decoded_midi=decoded, max_preview_sec=6.)
            result = json.loads((folder/"recomposition_v8.json").read_text())
            assert "timing_offset_ms" in result["tracks"]["bass"]["notes"][0]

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



def _fixture_wav(tmp_path, name="source.wav", sr=24000):
    path = tmp_path/name
    sf.write(path, _make_multisection_34_song(sr)[:3*sr], sr)
    return path


def test_decode_mix_and_type_one(tmp_path, monkeypatch):
    import struct
    import decode_engine_v8 as engine
    monkeypatch.delenv("LYRA_MODELS", raising=False)
    source = _fixture_wav(tmp_path)
    result = engine.decode_song_to_stems_and_midi(source, tmp_path)
    assert result == json.loads((tmp_path/"decoded_notes.json").read_text())
    assert result["separation_mode"] == "mix_fallback"
    assert sf.info(result["stems"]["Mix"]).samplerate == 48000
    assert result["notes"]["Mix"]
    assert result["sound_signature"]["master"]["prompt_tags"]
    assert set(result["sound_signature"]["stems"]) == {"Mix"}
    raw = Path(result["midi_path"]).read_bytes()
    assert struct.unpack(">4sIHHH", raw[:14]) == (b"MThd", 6, 1, 2, 480)
    assert raw.count(b"MTrk") == raw.count(b"\xff\x2f\0") == 2
    assert b"\xff\x51\x03" in raw and b"\x90" in raw and b"\x80" in raw


def test_decode_six_roles_and_drums(tmp_path, monkeypatch):
    import decode_engine_v8 as engine
    import split_worker
    monkeypatch.setenv("LYRA_MODELS", str(tmp_path))
    (tmp_path/"htdemucs_6s.yaml").write_text("models: ['5c90dfd2']")
    (tmp_path/"5c90dfd2-34c22ccb.th").touch()

    def separate(source, folder):
        assert sf.info(source).samplerate == 48000
        for name in engine.ROLES:
            (folder/(name+".wav")).write_bytes(source.read_bytes())
    monkeypatch.setattr(split_worker, "separate", separate)
    result = engine.decode_song_to_stems_and_midi(_fixture_wav(tmp_path), tmp_path)
    assert result["separation_mode"] == "htdemucs_6s"
    assert set(result["stems"]) == set(engine.ROLES)
    for note in result["notes"]["Guitar"]:
        if 40 <= note["pitch"] <= 88:
            assert (64, 59, 55, 50, 45, 40)[note["suggested_string"]-1] + note["fret"] == note["pitch"]
    assert all(result["notes"][role] for role in engine.ROLES)
    assert {n["pitch"] for n in result["notes"]["Drums"]} <= {36, 38, 42}
    assert b"\x99" in Path(result["midi_path"]).read_bytes()
    assert all(n["start_sec"] < n["end_sec"] and 1 <= n["velocity"] <= 127
               for notes in result["notes"].values() for n in notes)


def test_isolated_stem_dissection(tmp_path):
    source = _fixture_wav(tmp_path)
    audio, sr = sf.read(source)
    audio[:sr] = 0
    audio[:, 1] = -audio[:, 0]
    stem = tmp_path/"Bass.wav"
    sf.write(stem, audio, sr)
    mix = dis.dissect_song(source, hint_bpm=120, hint_meter="3/4")
    result = dis.dissect_song(source, stem_wavs={"Bass": stem}, decoded_midi={"bpm": 120, "meter": "3/4"})
    assert mix["dissection_source"] == "mix_only"
    assert result["dissection_source"] == "decoded_stems_and_midi"
    assert result["role_activity_matrix"] != mix["role_activity_matrix"]
    assert result["spatial_headroom_map"][0]["low_mono_corr"] < -.99


def test_audio_token_gate(tmp_path):
    from types import SimpleNamespace
    import pytest
    import soul_composer_v8 as soul
    clip = _fixture_wav(tmp_path)
    soul.require_audio_native_backend(soul.OfflineV8Backend(), None)
    for model in ("gpt-4.1", "claude-sonnet", "o3-mini", "gpt-audio"):
        backend = SimpleNamespace(is_ai_model=True, model_id=model, supports_native_audio_tokens=model != "gpt-audio")
        with pytest.raises(soul.AudioTokensRequiredError):
            soul.require_audio_native_backend(backend, [clip])
    backend.supports_native_audio_tokens = True
    for clips in ([], None, [tmp_path/"missing.wav"], [clip, tmp_path/"missing.wav"]):
        with pytest.raises(soul.AudioTokensRequiredError):
            soul.require_audio_native_backend(backend, clips)
    soul.require_audio_native_backend(backend, [clip])


def test_soul_adapters_and_ai_repair(tmp_path):
    import copy
    import pytest
    import soul_composer_v8 as soul
    source = _fixture_wav(tmp_path)
    bp = dis.dissect_song(source, hint_bpm=120, hint_meter="3/4")
    root = HERE.parents[1]
    stems = {"Reference": source}
    good = soul.compose_with_lyra_soul(root, bp, stem_wavs=stems)["recomposition"]
    plan = soul.recomposition_to_soul_mix_plan(good, stems)
    assert plan["tracks"]["Reference"]["gain_db"] == 0
    first = plan["midi_tracks"][0]["notes"][0]
    assert first["step"] == pytest.approx(good["tracks"]["bass"]["notes"][0]["start_sec"]*16/1.5)
    for key, value in (("pitch", 128), ("duration_steps", -1)):
        bad = copy.deepcopy(plan)
        bad["midi_tracks"][0]["notes"][0][key] = value
        with pytest.raises(ValueError):
            soul.soul_mix_plan_to_recomposition(bad, bp)
    with pytest.raises(ValueError):
        soul.soul_mix_plan_to_recomposition(dict(plan, timing_owner="raw_audio"), bp)

    class MockAudio:
        name = "mock_audio"
        is_ai_model = supports_native_audio_tokens = True
        model_id = "gpt-audio"

        def compose(self, *, previous, repair_prompt, **kwargs):
            candidate = copy.deepcopy(good)
            if previous is None:
                candidate["tracks"]["bass"]["notes"][0]["pitch"] = 115
            else:
                assert "playable_acoustic_range" in repair_prompt
            return candidate

    result = soul.compose_with_lyra_soul(root, bp, backend=MockAudio(), stem_wavs=stems, audio_clips=[source])
    assert result["repair_rounds"] == 1, result["soul_verification"]
    assert result["soul_verification"]["passed"] and result["v8_verification"]["passed"]
    assert result["soul_verification"]["metrics"]["strong_beat_checked"] > 0


def test_stable_audio_gate(tmp_path, monkeypatch):
    import pytest
    import stable_audio_3_client as client
    monkeypatch.setattr(client.requests, "request", lambda *a, **kw: pytest.fail("Unexpected request"))
    for fn in (client.run_stable_audio_api, client.run_stable_audio_colab):
        with pytest.raises(PermissionError):
            fn(tmp_path/"out.wav", {})
    with client.remote_audio_permission(allow_remote=False), client.remote_audio_permission(allow_remote=True):
        with pytest.raises(PermissionError):
            client.health_check()
    with client.remote_audio_permission(allow_remote=True):
        for addr in ("http://remote.invalid", "http://localhost.invalid", "http://127.0.0.1@remote.invalid"):
            monkeypatch.setenv("LYRA_STABLE_AUDIO_URL", addr)
            with pytest.raises(ValueError):
                client.health_check()
        monkeypatch.setenv("LYRA_STABLE_AUDIO_URL", "http://localhost:8000")
        assert client.get_stable_audio_url().startswith("http://localhost")
    with pytest.raises(ValueError):
        client.build_instrument_payload("bass", inpaint_start=2)


def test_stable_audio_mocked_dispatch(tmp_path, monkeypatch):
    import base64
    import secrets
    import pytest
    import stable_audio_3_client as client
    import lyra_v8_pipeline as pipe
    from unittest.mock import Mock
    guide = _fixture_wav(tmp_path)
    rendered = _fixture_wav(tmp_path, "render.wav", 48000)
    token = secrets.token_hex()
    monkeypatch.setenv("LYRA_STABLE_AUDIO_URL", "https://example.invalid")
    for key in ("LYRA_STABLE_AUDIO_TOKEN", "STABILITY_API_KEY"):
        monkeypatch.setenv(key, token)
    response = Mock(status_code=200, content=rendered.read_bytes())
    response.json.return_value = {"ok": True, "model": "stable-audio-3-medium"}
    request = Mock(return_value=response)
    monkeypatch.setattr(client.requests, "request", request)
    assert pipe.main(["--check-stable-audio-health"]) == 0
    for mode in ("colab_medium", "api_large"):
        folder = tmp_path/mode
        args = ["--stable-audio", "--stable-audio-mode", mode, "--guide-stem", str(guide),
                "--prompt", "acoustic bass", "--init-noise-level", ".45", "--seconds-total", "12", "--out-dir", str(folder)]
        assert pipe.main(args) == 0
        kwargs = request.call_args.kwargs
        assert not kwargs["allow_redirects"]
        assert kwargs["headers"]["Authorization"] == "Bearer "+token
        if mode == "colab_medium":
            assert kwargs["json"]["seconds_total"] == 12 and kwargs["json"]["init_noise_level"] == .45
            assert base64.b64decode(kwargs["json"]["init_audio"]) == guide.read_bytes()
        else:
            assert kwargs["files"]["audio"][1] == guide.read_bytes()
            assert kwargs["data"]["output_format"] == "wav"
        manifest = (folder/"run_manifest_v8.json").read_text()
        assert token not in manifest and json.loads(manifest)["verification"]["audio_metrics"]
        assert (folder/"session_graph.json").is_file()
        with pytest.raises(FileExistsError):
            pipe.main(args)
    assert request.call_count == 3
    response.content = guide.read_bytes()
    assert pipe.main(["--stable-audio", "--stable-audio-mode", "colab_medium", "--reference", str(guide),
                      "--out-dir", str(tmp_path/"duplicate"), "--prompt", "guitar"]) == 1


def test_native_provider_audio_attachments(tmp_path, monkeypatch):
    import base64
    import secrets
    from unittest.mock import Mock
    import soul_composer_v8 as soul

    clip = _fixture_wav(tmp_path)
    bp = dis.dissect_song(clip, hint_bpm=120, hint_meter="3/4")
    dossier = soul.lyras_soul.build_soul_dossier(HERE.parents[1], {}, {"Reference": clip}, 120.)
    params = dict(blueprint=bp, dossier=dossier, audio_clips=[clip], user_prompt="strings",
                  previous=None, repair_prompt="")
    expected = base64.b64encode(clip.read_bytes()).decode()
    sdk = Mock()
    monkeypatch.setitem(sys.modules, "openai", sdk)
    send = sdk.OpenAI.return_value.responses.create
    send.return_value.output_text = '{"midi_tracks":[]}'
    assert soul.AstraAudioBackend().compose(**params) == {"midi_tracks": []}
    packet = send.call_args.kwargs
    assert packet["model"] == "gpt-6.3-astra"
    assert packet["input"][0]["content"][0]["audio_url"].split(",")[1] == expected
    post = Mock()
    post.return_value.json.return_value = {"candidates": [{"content": {"parts": [{"text": "{}"}]}}]}
    monkeypatch.setattr(soul.requests, "post", post)
    key = secrets.token_hex()
    monkeypatch.setenv("GEMINI_API_KEY", key)
    soul.GeminiAudioBackend().compose(**params)
    assert key not in post.call_args.args[0]
    assert post.call_args.kwargs["headers"]["x-goog-api-key"] == key
    assert post.call_args.kwargs["json"]["contents"][0]["parts"][1]["inlineData"]["data"] == expected


def test_basic_pitch_opt_in_and_decode_cli(tmp_path, monkeypatch, capsys):
    from unittest.mock import Mock
    import decode_engine_v8 as engine
    import lyra_v8_pipeline as pipe
    source = _fixture_wav(tmp_path)
    inference = Mock()
    inference.predict.return_value = (None, None, [(0., .5, 40, .7, None)])
    monkeypatch.setitem(sys.modules, "basic_pitch.inference", inference)
    result = engine.decode_song_to_stems_and_midi(source, tmp_path, run_separation=False, use_basic_pitch=True)
    assert result["notes"]["Mix"][0]["note_name"] == "E2"
    monkeypatch.delenv("LYRA_MODELS", raising=False)
    assert pipe.main(["--decode", str(source), "--out-dir", str(tmp_path/"cli")]) == 0
    assert json.loads(capsys.readouterr().out)["separation_mode"] == "mix_fallback"
    inference.predict.assert_called_once()


def test_colab_notebook_syntax():
    notebook = json.loads((HERE.parents[1]/"colab/lyra_v9_stable_audio_3_colab.ipynb").read_text(encoding="utf8"))
    for cell in notebook["cells"]:
        if cell["cell_type"] == "code":
            assert not cell["outputs"]
            compile("".join(cell["source"]), "colab", "exec")


if __name__ == "__main__":
    unittest.main(verbosity=2)


def test_levels_and_fingering():
    import decode_engine_v8 as engine
    x = np.zeros((48000, 2))
    x[24000:, 1] = .5
    levels = engine._levels(x)
    assert levels["leading_silence_sec"] == .5 and len(x) == 48000
    assert round(levels["peak_dbfs"], 2) == -6.02
    assert round(levels["integrated_rms_dbfs"], 2) == -12.04
    assert engine._guitar_position(40) == dict(suggested_string=6, fret=0)
    assert engine._guitar_position(65) == dict(suggested_string=1, fret=1)
    assert not engine._guitar_position(39)


def test_groove_owner_and_rattle():
    from articulation_physics_v8 import apply_groove_transfer_and_rattle as transfer
    n = dict(role="Bass", start_sec=1., end_sec=2., subdivision=0, velocity=105)
    groove = {"slots": [{"timing_residual_ms": 10}, {"timing_residual_ms": -5}]}
    a = transfer([n, dict(n, subdivision=1)], micro_groove_ms=groove)
    assert a[0]["start_sec"] == 1.01 and a[0]["end_sec"] == 2.01 and a[0]["slap_rattle"] == .15
    assert a[1]["start_sec"] == .995 and "slap_rattle" not in a[1]
    assert transfer(a, micro_groove_ms=groove) == a
    assert transfer([dict(n, timing_owner="raw_audio")], micro_groove_ms=[12])[0]["start_sec"] == 1.


def test_optional_hook_ledger(tmp_path, monkeypatch):
    import lyra_v8_pipeline as pipe
    monkeypatch.setattr(pipe, "REPO_ROOT", tmp_path)
    ledger = tmp_path/"exports/taste_ledger.jsonl"
    args = ["--record-approval", str(tmp_path)]
    assert pipe.main(args) == 0 and not ledger.exists()
    (tmp_path/"run_manifest_v8.json").write_text(json.dumps(dict(title="Demo", verification={"overall_score": 88},
                                                                sound_signature={"prompt_tags": ["warm"]})))
    for approved in (False, True, True):
        (tmp_path/"session_graph.json").write_text(json.dumps(dict(hook_approved_by_human=approved,
                                                                  keyscale="Dm", timesignature="3/4")))
        assert pipe.main(args) == 0
        assert ledger.exists() == approved
    row = json.loads(ledger.read_text())
    assert (row["title"], row["score"], row["key"], row["meter"]) == ("Demo", 88, "Dm", "3/4")
    assert not row["rights_cleared"] and row["sound_signature"]["prompt_tags"] == ["warm"]


def test_bar_phase_transfer_and_score_metadata():
    import lyra_v8_pipeline as pipe
    n = dict(pitch=45, start_sec=2., duration_sec=.3, velocity=105)
    score = dict(session_graph=dict(nominal_bpm=120., timesignature="4/4", timing_owner="performance_transfer",
                                    bar_anchors_sec=[0., 2., 4.], keyscale="C Major"),
                 sections=[], title="Demo", tracks={"bass": {"notes": [n]}, "rhythm_guitar": {"notes": [dict(n)]}})
    phys.transfer_decoded_groove(score, {"slots": [{"timing_residual_ms": 12}, {"timing_residual_ms": -3}]})
    for track in score["tracks"].values():
        assert track["notes"][0]["start_sec"] == 2.012
    job = pipe.studio.export_to_score_engine_job(score)
    assert job["score"]["midi_tracks"][0]["notes"][0]["slap_rattle"] == .15


def test_lyria_blueprint_cli_offline(tmp_path, capsys, monkeypatch):
    import socket
    import lyra_v8_pipeline as pipe

    def reject_network(*args, **kwargs):
        raise AssertionError("Blueprint generation must stay offline")

    monkeypatch.setattr(socket.socket, "connect", reject_network)
    reference = tmp_path / "reference track.wav"
    sf.write(reference, _make_multisection_34_song(), 48000)
    out_dir = tmp_path / "blueprint output"
    prompt = "Piano and brushed drums"
    assert pipe.main(["--lyria-blueprint", "--reference", str(reference),
                      "--out-dir", str(out_dir), "--prompt", prompt]) == 0
    result = json.loads(capsys.readouterr().out)
    path = out_dir / "lyria4_blueprint.txt"
    assert Path(result["blueprint_path"]) == path
    text = path.read_text(encoding="utf-8")
    assert text == result["blueprint"] + "\n"
    assert prompt in text and "Instrumental only" in text and "Structure:" in text


def test_lyria_4_blueprint_and_instrumental_only_bed(tmp_path):
    import lyria_4_client as l4

    sr = 48000
    t = np.arange(sr * 4, dtype=np.float32) / sr
    vox = np.stack([0.8 * np.sin(2 * np.pi * 880 * t), 0.8 * np.sin(2 * np.pi * 880 * t)], axis=-1)
    bass = np.stack([0.2 * np.sin(2 * np.pi * 55 * t), 0.2 * np.sin(2 * np.pi * 55 * t)], axis=-1)
    stems = tmp_path / "stems"
    stems.mkdir()
    sf.write(stems / "Vocals.wav", vox, sr, subtype="PCM_24")
    sf.write(stems / "Bass.wav", bass, sr, subtype="PCM_24")

    bed = l4.build_instrumental_only_bed(tmp_path, tmp_path / "bed.wav")
    out, out_sr = sf.read(bed, dtype="float32", always_2d=True)
    assert out_sr == sr
    # Must match Bass only (Vocals.wav strictly excluded!)
    assert float(np.max(np.abs(out - bass))) < 1e-3

    bp = l4.build_lyria_blueprint(
        {"bpm": 144.0, "key": "B Minor", "meter": "4/4", "bar_chords": ["Bm", "A#m", "G#m", "G"],
         "sound_signature": {"master": {"crest_db": 10.0, "side_mid": 0.40, "prompt_tags": ["deep bass"]}}},
        user_prompt="dark underground club banger",
    )
    assert "144.0 BPM" in bp and "B Minor" in bp and "Bm -> A#m -> G#m -> G" in bp
    assert "Instrumental only" in bp


def test_lyria_4_permission_gate_and_mocked_pipeline(tmp_path, monkeypatch):
    import base64, io
    from unittest.mock import MagicMock, patch
    import pytest
    import lyria_4_client as l4
    import lyra_v8_pipeline as pipe

    sr = 48000
    t = np.arange(sr * 4, dtype=np.float32) / sr
    gen = np.stack([0.25 * np.sin(2 * np.pi * 110 * t), 0.25 * np.sin(2 * np.pi * 111 * t)], axis=-1)
    buf = io.BytesIO()
    sf.write(buf, gen, sr, format="WAV", subtype="PCM_24")
    wav_b64 = base64.b64encode(buf.getvalue()).decode("ascii")

    body = l4.build_lyria_request_body("Hard dark club instrumental", previous_interaction_id="int_parent_1")
    assert body["model"] == "lyria-4"
    assert body["response_format"] == {"type": "audio", "mime_type": "audio/wav"}
    assert body["previous_interaction_id"] == "int_parent_1"
    assert "system_instruction" not in body and "thinking_config" not in body

    # Fail-closed without permission
    with pytest.raises(PermissionError):
        l4.run_lyria_4_interaction(tmp_path / "blocked.wav", body, api_key="test-key")

    # Reject forbidden fields even with permission
    with l4.remote_lyria_permission(allow_remote=True):
        with pytest.raises(ValueError):
            l4.run_lyria_4_interaction(tmp_path / "bad.wav", {**body, "system_instruction": "nope"}, api_key="test-key")

    # Mocked HTTP 200 through full pipeline
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-mock")
    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.json.return_value = {"id": "int_child_2", "output_audio": {"data": wav_b64, "mime_type": "audio/wav"}}
    with patch("lyria_4_client.requests.post", return_value=fake_resp) as mock_post:
        res = pipe.run_lyria_4_pipeline(
            tmp_path / "lyria_run",
            prompt="Hard dark club instrumental",
            title="Club Test L4",
            previous_interaction_id="int_parent_1",
            allow_remote=True,
        )
    mock_post.assert_called_once()
    assert mock_post.call_args.kwargs["allow_redirects"] is False
    assert mock_post.call_args.kwargs["timeout"] == 300
    assert res["lyria_interaction_id"] == "int_child_2"
    assert res["verification"]["passed"] is True
    assert (tmp_path / "lyria_run/preview_v8.wav").is_file()


def _master_fixture(sr):
    t = np.arange(sr) / sr
    bass = .08 * np.sin(2*np.pi*65*t)
    center = .025 * np.sin(2*np.pi*90*t) + .04 * np.sin(2*np.pi*680*t)
    side = .015 * np.sin(2*np.pi*6100*t)
    return np.column_stack((center+bass+side, center-bass-side))


def test_master_match_pcm_and_bass(tmp_path):
    from scipy import signal
    import reference_master_v9 as master

    src, dst = tmp_path/"source.wav", tmp_path/"master.wav"
    sf.write(src, _master_fixture(44100), 44100, subtype="FLOAT")
    result = master.match_master_to_reference(src, dst, target_dna={
        "spectral_tilt": {"low": .999999, "mid": .000001, "high": 0}})
    assert result["before"]["low_mono_corr"] < 0
    gains = result["applied_band_gains_db"]
    assert min(gains.values()) == -4 and max(gains.values()) == 4
    assert sf.info(dst).subtype == "PCM_24"
    y, sr = sf.read(dst)
    assert sr == 48000 and y.shape == (48000, 2) and np.isfinite(y).all()
    peak = 20*np.log10(np.abs(signal.resample_poly(y, 4, 1, axis=0)).max())
    assert peak <= -1 and result["passed_true_peak"]
    assert abs(peak - result["after"]["true_peak_dbtp"]) < 1e-6
    assert abs(10*np.log10(np.mean(y*y)) + 10) < .5
    low = signal.sosfiltfilt(signal.butter(6, 130, fs=sr, output="sos"), y, axis=0)
    assert np.corrcoef(low.T)[0, 1] >= .99
    assert result["after"]["low_mono_corr"] >= .99
    assert np.std(y[:, 0] - y[:, 1]) > .001
    json.dumps(result, allow_nan=False)


def test_master_levels_and_inter_sample_peak(tmp_path):
    from scipy import signal
    import reference_master_v9 as master

    src = tmp_path/"preview.wav"
    data = _master_fixture(48000)
    data[23999:24001] = .98
    sf.write(src, data, 48000)
    for requested, expected in [(-40, -16), (0, -8)]:
        dst = tmp_path/f"{requested}.wav"
        report = master.match_master_to_reference(src, dst, target_rms_dbfs=requested, ceiling_dbtp=-2)
        y, _ = sf.read(dst)
        assert 20*np.log10(np.abs(signal.resample_poly(y, 4, 1, axis=0)).max()) <= -2
        assert abs(report["after"]["rms_dbfs"] - expected) < 2.5
        assert not any(report["applied_band_gains_db"].values())


def test_master_rejects_invalid_samples(tmp_path):
    import pytest
    import reference_master_v9 as master

    src, dst = tmp_path/"invalid.wav", tmp_path/"out.wav"
    for samples in (np.empty((0, 2)), np.full((40, 2), np.nan), np.full((40, 2), np.inf)):
        sf.write(src, samples, 48000, subtype="FLOAT")
        with pytest.raises(ValueError, match="Empty or non-finite"):
            master.match_master_to_reference(src, dst)
        assert not dst.exists()


def test_master_match_cli(tmp_path, capsys):
    import lyra_v8_pipeline as pipe

    preview = tmp_path/"preview_v8.wav"
    sf.write(preview, _master_fixture(48000), 48000)
    original = preview.read_bytes()
    path = tmp_path/"run_manifest_v8.json"
    path.write_text(json.dumps(dict(title="Demo", artifacts=dict(preview_wav=preview.name))))
    notes = tmp_path/"decoded_notes.json"
    notes.write_text(json.dumps({"sound_signature": {"master": {
        "spectral_tilt": {"low": .3, "mid": .4, "high": .3}}}}))
    assert pipe.main(["--master-match", str(tmp_path), "--decoded-notes", str(notes),
                      "--target-rms", "-14"]) == 0
    summary = json.loads(capsys.readouterr().out)
    manifest = json.loads(path.read_text())
    assert manifest["title"] == "Demo" and preview.read_bytes() == original
    assert manifest["artifacts"] == dict(preview_wav=preview.name, mastered_wav="mastered_v9.wav")
    assert (tmp_path/"mastered_v9.wav").is_file()
    assert summary["ok"] and manifest["master_metrics"]["after"] == summary["after"]
    assert summary["applied_band_gains_db"]["high"] > 0
    assert abs(summary["after"]["rms_dbfs"] + 14) < .5


def test_export_instrumental_bed_cli(tmp_path, capsys):
    import lyra_v8_pipeline as pipe

    stems = tmp_path/"stems"
    stems.mkdir()
    data = _master_fixture(48000)
    sf.write(stems/"Vocals.wav", data * 4, 48000, subtype="FLOAT")
    sf.write(stems/"Bass.wav", data, 48000, subtype="FLOAT")
    sf.write(stems/"Piano.wav", data * .5, 48000, subtype="FLOAT")
    for name in ("instrumental_bed.wav", "custom.wav"):
        out = tmp_path/name
        extra = [] if name == "instrumental_bed.wav" else ["--out-file", str(out)]
        assert pipe.main(["--export-instrumental-bed", str(tmp_path), *extra]) == 0
        assert json.loads(capsys.readouterr().out) == dict(ok=True, wav_path=str(out), duration_sec=1.)
        np.testing.assert_allclose(sf.read(out)[0], data * 1.5, atol=2e-7)


def test_master_and_bed_operations_exclusive(tmp_path):
    import pytest
    import lyra_v8_pipeline as pipe

    with pytest.raises(SystemExit) as exc:
        pipe.main(["--master-match", str(tmp_path), "--export-instrumental-bed", str(tmp_path)])
    assert exc.value.code == 2


def test_critic_gate_and_axis_veto(tmp_path):
    import pytest
    from unittest.mock import Mock
    import audio_critic_v9 as critic

    wav = tmp_path / "render.wav"
    sf.write(wav, np.zeros(64), 48000)
    backend = Mock(is_ai_model=True, supports_native_audio_tokens=True)
    for model in ("gpt-4.1", "claude-sonnet", "o3-mini"):
        backend.model_id = model
        with pytest.raises(critic.AudioTokensRequiredError):
            critic.critique_audio_render(wav, backend=backend)
    backend.model_id = "gpt-6.3-astra"
    empty = tmp_path / "empty.wav"
    empty.touch()
    for clip in (empty, tmp_path / "missing.wav"):
        for render, reference in ((clip, None), (wav, clip)):
            with pytest.raises(critic.AudioTokensRequiredError):
                critic.critique_audio_render(render, backend=backend, reference_wav=reference)
    backend.critique.assert_not_called()
    scores = dict(hook_catchiness=5.5, human_pocket=8., timbral_realism=8.5)
    backend.critique.return_value = dict(scores=scores, passed=True)
    result = critic.critique_audio_render(wav, backend=backend)
    assert not result["passed"] and result["verdict"] == "slop_rejected"
    assert result["weakest_axis"] == "hook_catchiness"
    assert result["overall_score"] == 7.33 and result["min_axis_score"] == 5.5
    backend.critique.return_value = json.dumps(dict(scores, hook_catchiness=7))
    result = critic.critique_audio_render(str(wav), backend=backend, reference_wav=str(wav), reference_dna={})
    backend.critique.assert_called_with(rendered_wav=wav, reference_wav=wav, reference_dna={})
    assert result["passed"] and result["verdict"] == "producer_approved"
    for bad in (None, True, "8", float("nan"), float("inf"), 0, 11):
        with pytest.raises(ValueError):
            critic.parse_critic_verdict(dict(scores, human_pocket=bad))


def test_critic_requests_offline(tmp_path, monkeypatch):
    import base64
    from unittest.mock import Mock
    import audio_critic_v9 as critic

    post = Mock()
    monkeypatch.setattr(critic.requests, "post", post)
    wav = tmp_path / "clip.wav"
    sf.write(wav, np.zeros(32), 48000)
    encoded = base64.b64encode(wav.read_bytes()).decode()
    answer = json.dumps(dict.fromkeys(critic.CRITIC_AXES, 8))
    for backend, variable in ((critic.GeminiAudioCriticBackend(), "GEMINI_API_KEY"),
                              (critic.AstraAudioCriticBackend(), "OPENAI_API_KEY")):
        monkeypatch.setenv(variable, "offline")
        post.return_value.json.return_value = {
            "choices": [{"message": {"content": answer}}],
            "candidates": [{"content": {"parts": [{"text": answer}]}}],
        }
        assert critic.critique_audio_render(wav, backend=backend, reference_wav=wav)["passed"]
        kwargs = post.call_args.kwargs
        assert kwargs["timeout"] == 90 and kwargs["allow_redirects"] is False
        body = kwargs["json"]
        if "contents" in body:
            assert [p["inlineData"]["data"] for p in body["contents"][0]["parts"][1:]] == [encoded] * 2
        else:
            assert [p["input_audio"] for p in body["messages"][0]["content"][1:]] == [
                {"format": "wav", "data": encoded}] * 2


def test_pro_vault_priority(tmp_path):
    import pro_vault_v9 as vault

    empty = vault.scan_pro_vault(tmp_path)
    assert not empty["exists"] and not empty["prefer_vault_over_raw_synth"]
    assert vault.resolve_role_asset(tmp_path, "drums") is None
    root = Path(empty["vault_dir"])
    (root / "bass").mkdir(parents=True)
    for name in ("bass/a.sfz", "bass/z.vital", "Kick_02.WAV", "notes.txt", "unknown.wav"):
        (root / name).touch()
    scan = vault.scan_pro_vault(tmp_path)
    assert scan["total_assets"] == 4 and scan["prefer_vault_over_raw_synth"]
    assert vault.resolve_role_asset(tmp_path, "Drums") == root / "Kick_02.WAV"
    assert vault.resolve_role_asset(tmp_path, "bass") == root / "bass/z.vital"
    assert vault.resolve_role_asset(tmp_path, "bass", preferred_exts=(".sfz",)) == root / "bass/a.sfz"


def test_single_stem_followup(tmp_path, capsys):
    import lyra_v8_pipeline as pipe
    import lyria_4_client as l4

    stems = {"Vocals": {"spectral_tilt": {"mid": 1}}, "Drums": {"crest_db": 12},
             "Guitar": {"spectral_tilt": {"mid": .93, "high": .01}}}
    manifest = {"sound_signature": {"stems": stems, "master": {"low_mono_corr": .2}}}
    result = l4.suggest_single_stem_edit(manifest, user_goal="warmer")
    assert result["weakest_role"] == "Guitar" and "muddy" in result["diagnosis"]
    for term in ("ONLY the Guitar stem", "warmer", "tempo", "key", "groove", "all other stems unchanged"):
        assert term in result["edit_prompt"]
    (tmp_path / "decode_manifest.json").write_text(json.dumps(manifest))
    assert pipe.main(["--lyria-stem-edit", str(tmp_path), "--prompt", "warmer"]) == 0
    assert json.loads(capsys.readouterr().out) == result
    stems.clear()
    assert l4.suggest_single_stem_edit(manifest)["weakest_role"] == "Bass"
    stems.update(Drums={"crest_db": 25}, Bass={"low_mono_corr": .99})
    assert l4.suggest_single_stem_edit(manifest)["weakest_role"] == "Drums"


def test_active_taste_memory(tmp_path, monkeypatch, capsys):
    import pytest
    import lyra_v8_pipeline as pipe
    import lyras_soul as soul
    import lyria_4_client as l4
    import taste_ledger as taste

    monkeypatch.setattr(pipe, "REPO_ROOT", tmp_path)
    ledger = tmp_path / "exports/taste_ledger.jsonl"
    assert taste.summarize_taste_profile(ledger)["approved_count"] == 0
    with pytest.raises(ValueError):
        taste.record_hook_rejection(tmp_path, ledger, "unknown")
    ledger.parent.mkdir()
    ledger.write_text(json.dumps(dict(verdict="winner", key="Dm", sound_signature={"prompt_tags": ["silky"]}))
                      + "\n{broken")
    run = dict(title="Demo", verification={"overall_score": 88, "audio_metrics": {"sound_signature": {"crest_db": 13}}})
    (tmp_path / "run_manifest_v8.json").write_text(json.dumps(run))
    (tmp_path / "session_graph.json").write_text(json.dumps(dict(keyscale="Am", timesignature="3/4")))
    args = ["--record-rejection", str(tmp_path), "--reason", "robotic"]
    for expected in (True, False):
        assert pipe.main(args) == 0
        assert json.loads(capsys.readouterr().out) == dict(recorded=expected, reason="robotic")
    row = json.loads(ledger.read_text().splitlines()[-1])
    assert row["rights_cleared"] is False and row["key"] == "Am" and row["meter"] == "3/4"
    assert row["score"] == 88 and row["sound_signature"]["crest_db"] == 13
    assert taste.record_hook_rejection(tmp_path, ledger, "muddy_mix")
    assert taste.summarize_taste_profile(ledger, max_recent=1)["rejection_counts"] == {"muddy_mix": 1}
    profile = taste.summarize_taste_profile(ledger)
    assert profile["approved_count"] == 1 and profile["rejected_count"] == 2
    assert profile["preferred_keys"] == ["Dm"] and profile["preferred_tags"] == ["silky"]
    dossier = soul.build_soul_dossier(tmp_path, {}, {}, 120)
    assert dossier["taste_memory"] == profile
    for formatter in (soul.format_call1_soul_prompt, soul.format_call2_soul_prompt):
        prompt = formatter(dossier)
        assert "[ACTIVE TASTE MEMORY & ANTI-SLOP GUARDRAILS]" in prompt
        assert "silky" in prompt and all(rule in prompt for rule in profile["avoid_rules"])
    blueprint = l4.build_lyria_blueprint(taste_profile=profile)
    assert "Taste Guardrails: Prefer: silky" in blueprint and "robotic" in blueprint and "muddy low-mid" in blueprint
    assert pipe.main(["--lyria-blueprint", "--out-dir", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out)["blueprint"] == blueprint
