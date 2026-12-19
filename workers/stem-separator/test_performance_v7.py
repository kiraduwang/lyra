"""Offline deterministic DSP & architecture test suite for Lyra V7.

Runnable via EITHER `pytest test_performance_v7.py` OR `python3 -m unittest test_performance_v7.py`.
Zero GPU, zero network, zero API spend ($0, 0 CU).
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import reference_dna as rdna
import session_graph as sg
import stem_compiler as sc


def _make_synthetic_groove(sr: int = 48000, dur_sec: float = 3.0) -> np.ndarray:
    t = np.arange(int(sr * dur_sec)) / float(sr)
    sig = np.zeros_like(t)
    for k in range(6):
        i0 = int((0.25 + k * 0.5) * sr)
        n = int(0.15 * sr)
        if i0 + n > len(sig):
            break
        tt = np.arange(n) / float(sr)
        sig[i0 : i0 + n] += (
            0.7 * np.exp(-tt / 0.045) * np.sin(2 * np.pi * 90.0 * tt)
            + 0.45 * np.exp(-tt / 0.006) * np.sin(2 * np.pi * 3200.0 * tt)
        )
    return np.column_stack([sig, sig])


class TestLyraV7Offline(unittest.TestCase):
    def test_01_meter_bar_duration(self):
        self.assertAlmostEqual(sg.bar_duration_sec(120.0, "3/4"), 1.500, places=6)
        self.assertAlmostEqual(sg.bar_duration_sec(120.0, "6/8"), 1.500, places=6)
        self.assertAlmostEqual(sg.bar_duration_sec(120.0, "4/4"), 2.000, places=6)

    def test_02_session_graph_roundtrip_and_approval_gate(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "session_graph.json"
            g = sg.SessionGraph(
                song_id="misa_funebre_v7",
                genre_lane="gothic-corrido",
                nominal_bpm=120.0,
                timesignature="3/4",
                stage="hook_forge",
                hook_approved_by_human=False,
                timing_owner="performance_transfer",
                bar_anchors_sec=[0.106, 1.606, 3.106, 4.606],
                stems=[
                    sg.StemEntry(
                        stem_id="lead_brass",
                        path="stems/lead.wav",
                        sha256="abc123",
                        instrument_class="lead_acoustic",
                    )
                ],
            )
            g.save_atomic(p)
            loaded = sg.SessionGraph.load(p)
            self.assertEqual(loaded.beats_per_bar, 3.0)
            self.assertFalse(loaded.allow_midi_humanize())
            self.assertTrue(loaded.allow_audio_timing_transfer())
            self.assertTrue(loaded.stems[0].protected_raw)

            loaded.stage = "record_finisher"
            with self.assertRaises(PermissionError):
                loaded.validate()

    def test_03_gcc_phat_noop_known_offset_and_unrelated_abstention(self):
        sr = 48000
        x = _make_synthetic_groove(sr, 3.0)
        # No-op
        lag0, psr0 = sc.gcc_phat_shared_lag_ms(x, x, sr)
        self.assertIsNotNone(lag0)
        self.assertAlmostEqual(lag0, 0.0, places=3)
        self.assertGreater(psr0, 15.0)

        # Known +11.500 ms shift (552 samples)
        shifted = np.roll(x, 552, axis=0)
        lag1, psr1 = sc.gcc_phat_shared_lag_ms(shifted, x, sr)
        self.assertIsNotNone(lag1)
        self.assertAlmostEqual(lag1, 11.5, delta=0.1)
        self.assertGreater(psr1, 15.0)

        # Unrelated noise must abstain (PSR < 8.0)
        rng = np.random.default_rng(42)
        noise = rng.standard_normal(x.shape) * 0.1
        lag_unrel, psr_unrel = sc.gcc_phat_shared_lag_ms(noise, x, sr)
        self.assertIsNone(lag_unrel)
        self.assertLess(psr_unrel, 8.0)

    def test_04_odf_gain_and_polarity_invariance(self):
        sr = 48000
        x = _make_synthetic_groove(sr, 3.0)
        f0 = rdna.scale_invariant_band_flux(x, sr, 2000.0, 8000.0)
        f_neg = rdna.scale_invariant_band_flux(-x, sr, 2000.0, 8000.0)
        f_up3 = rdna.scale_invariant_band_flux(x * (10.0 ** (3.0 / 20.0)), sr, 2000.0, 8000.0)
        f_dn3 = rdna.scale_invariant_band_flux(x * (10.0 ** (-3.0 / 20.0)), sr, 2000.0, 8000.0)

        self.assertAlmostEqual(float(np.max(np.abs(f0 - f_neg))), 0.0, places=8)
        self.assertAlmostEqual(float(np.max(np.abs(f0 - f_up3))), 0.0, places=8)
        self.assertAlmostEqual(float(np.max(np.abs(f0 - f_dn3))), 0.0, places=8)

    def test_05_condition_c_null_and_bleed_gate(self):
        sr = 48000
        t = np.arange(sr * 2) / float(sr)
        bass = np.column_stack([np.sin(2 * np.pi * 80 * t), np.sin(2 * np.pi * 80 * t)]) * 0.3
        gtr = np.column_stack([np.sin(2 * np.pi * 2400 * t), np.sin(2 * np.pi * 2400 * t)]) * 0.2
        mix = bass + gtr

        # Clean orthogonal stems pass
        ok = sc.audit_condition_c_separation(mix, {"bass": bass, "gtr": gtr})
        self.assertTrue(ok.passed)
        self.assertEqual(ok.action, "proceed_stem_timing")

        # Heavy bleed fails and triggers intact-bed fallback
        bleedy = sc.audit_condition_c_separation(mix, {"bass": bass + 0.5 * gtr, "gtr": 0.5 * gtr})
        self.assertFalse(bleedy.passed)
        self.assertEqual(bleedy.action, "abort_fallback_intact_overdub")

    def test_06_differential_shift_bounds_and_gap_abstention(self):
        src = np.array([0.0, 250.0, 500.0, 625.0])  # 625 ms extra ornament
        ref = np.array([10.0, 240.0, 515.0])
        matches = sc.match_events_with_gaps(src, ref, max_gap_ms=45.0)
        self.assertEqual(matches[3], (3, None))

        shifts = sc.compute_differential_shifts_ms(
            np.array([40.0, -30.0, 10.0]),
            np.array([0.0, 0.0, 0.0]),
            np.array([0.9, 0.9, 0.2]),  # 0.2 below min_confidence=0.35 -> 0.0
            alpha=0.6,
            max_move_ms=18.0,
        )
        self.assertAlmostEqual(shifts[0], 18.0, places=6)
        self.assertAlmostEqual(shifts[1], -16.2, places=6)
        self.assertAlmostEqual(shifts[2], 0.0, places=6)

    def test_07_hpss_reconstructs_energy_without_nan(self):
        sr = 48000
        x = _make_synthetic_groove(sr, 2.0)
        h, p = sc.hpss_split(x, sr)
        self.assertEqual(h.shape, x.shape)
        self.assertTrue(np.isfinite(h).all() and np.isfinite(p).all())
        err_db = 20.0 * np.log10((np.linalg.norm((h + p) - x) + 1e-12) / (np.linalg.norm(x) + 1e-12))
        self.assertLess(err_db, -15.0)

    def test_08_score_engine_timing_owner_suppresses_jitter(self):
        import types
        if "soundfile" not in sys.modules:
            try:
                import soundfile  # noqa: F401
            except ImportError:
                sys.modules["soundfile"] = types.SimpleNamespace()
        import score_engine as se

        notes = [
            {"step": 0.5, "duration_steps": 1.0, "pitch": 60, "velocity": 95},
            {"step": 1.5, "duration_steps": 1.0, "pitch": 64, "velocity": 95},
        ]
        # With timing_owner="performance_transfer", jitter must be 0 -> exact 120-tick spacing
        rpp_locked = se._midi_item_rpp(
            notes, bars=1, total_secs=1.5, preset="sfz_piano", bpm=120.0,
            timing_owner="performance_transfer", beats_per_bar=3.0,
        )
        rpp_human = se._midi_item_rpp(
            notes, bars=1, total_secs=1.5, preset="sfz_piano", bpm=120.0,
            timing_owner="midi_humanize", beats_per_bar=3.0,
        )
        self.assertIn("E 120 b0 40 7f\n        E 0 90 3c 5f", rpp_locked)
        self.assertNotEqual(rpp_locked, rpp_human)


    def test_09_colab_gpu_tier_routing_l4_vs_a100(self):
        import colab_gpu_tier as gt

        cpu = gt.select_gpu_tier("CPU", 0.0)
        self.assertEqual(cpu.tier, "cpu_local")
        self.assertEqual(cpu.est_cu_per_hour, 0.0)
        self.assertFalse(cpu.allow_lora_train)

        l4 = gt.select_gpu_tier("NVIDIA L4", 22.5)
        self.assertEqual(l4.tier, "colab_l4")
        self.assertEqual(l4.dtype, "bfloat16")
        self.assertFalse(l4.ace_xl_offload)
        self.assertEqual(l4.scout_batch_size, 8)
        self.assertFalse(l4.allow_yue_vocal_ideation)

        a40 = gt.select_gpu_tier("NVIDIA A100-SXM4-40GB", 40.0)
        self.assertEqual(a40.tier, "colab_a100_40")
        self.assertTrue(a40.allow_lora_train)
        self.assertFalse(a40.allow_yue_vocal_ideation)

        a80 = gt.select_gpu_tier("NVIDIA A100-SXM4-80GB", 80.0)
        self.assertEqual(a80.tier, "colab_a100_80")
        self.assertTrue(a80.allow_yue_vocal_ideation)

    def test_10_colab_cu_budget_guard(self):
        import colab_gpu_tier as gt

        l4 = gt.select_gpu_tier("NVIDIA L4", 22.5)
        ok, used = gt.check_cu_budget(30.0, l4, max_cu=1.0)
        self.assertTrue(ok)
        self.assertAlmostEqual(used, 0.85, places=2)

        a80 = gt.select_gpu_tier("NVIDIA A100-SXM4-80GB", 80.0)
        ok2, used2 = gt.check_cu_budget(30.0, a80, max_cu=5.0)
        self.assertFalse(ok2)
        self.assertAlmostEqual(used2, 6.5, places=2)

    def test_11_reference_deconstructor_ir(self):
        import tempfile, wave
        from reference_deconstructor import deconstruct_reference, build_astra_recomposition_packet
        sr = 48000
        dur = 4.5
        t = np.arange(int(sr * dur)) / sr
        # Synthesize 120 BPM 3/4 C minor pulse (bar = 1.5s) with C2 bass + C4/Eb4/G4 triad
        env = np.exp(-((t % 0.5) * 10.0))
        sig = (
            0.4 * np.sin(2 * np.pi * 65.41 * t)
            + 0.25 * np.sin(2 * np.pi * 261.63 * t)
            + 0.2 * np.sin(2 * np.pi * 311.13 * t)
            + 0.2 * np.sin(2 * np.pi * 392.00 * t)
        ) * env
        pcm = np.clip(sig * 32767.0, -32768, 32767).astype(np.int16)
        stereo = np.stack([pcm, pcm], axis=1)
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
            wav_name = tf.name
        try:
            with wave.open(wav_name, "wb") as wf:
                wf.setnchannels(2)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                wf.writeframes(stereo.tobytes())
            ir = deconstruct_reference(wav_name, hint_bpm=120.0, hint_meter="3/4")
            self.assertEqual(ir["grid"]["active_meter"], "3/4")
            self.assertEqual(len(ir["bar_map"]), 3)
            self.assertEqual(ir["chord_progression"][0], "Cm")
            pkt = build_astra_recomposition_packet(ir, "Compose fresh 3/4 track")
            self.assertEqual(pkt["render_routing"]["lm_backbone"], "acestep-5Hz-lm-4B")
            self.assertEqual(pkt["render_routing"]["cover_and_final_dit"], "acestep-v15-xl-sft")
            self.assertEqual(pkt["render_routing"]["stem_lego_and_lora_dit"], "acestep-v15-xl-base")
        finally:
            Path(wav_name).unlink(missing_ok=True)

    def test_12_opera_belico_fusion_astra_and_colab_nb(self):
        import ast, json
        from opera_belico_fusion import build_opera_belico_plan
        import astra_director

        self.assertIn("PERFORMANCE", astra_director.LAYERS)
        self.assertIn("adjust_choir_fusion_carve", astra_director.LAYERS["PERFORMANCE"])

        fake_ir = {
            "source_file": "Dopamina - 6 bar groove reference.wav",
            "key_estimate": {"key": "E Minor", "confidence": 0.8},
            "grid": {"active_bpm": 119.7, "active_meter": "3/4"},
            "chord_progression": ["Em", "Em", "Em", "G", "Em", "Em"],
            "production_dna": {"crest_db": 10.91},
            "performance_profile": {"bass_vs_pick_lag_ms": -46.0},
        }
        plan = build_opera_belico_plan(fake_ir)
        # Verify choir is fused across Verse, Chorus, and Climax (not just Intro/Outro)
        sections = {s["section"]: s["fusion_mode"] for s in plan["arrangement"]}
        self.assertIn("antiphonal_call_response", sections.values())
        self.assertIn("full_harmonic_fusion", sections.values())
        self.assertIn("full_climax_fusion", sections.values())
        self.assertEqual(plan["lanes"]["headroom_recovery_db"], -6.0)
        self.assertEqual(plan["render_jobs"]["ace_step_xl_lego_choir"]["dit_checkpoint"], "ACE-Music/acestep-v15-xl-base")

        nb_path = Path(__file__).resolve().parents[2] / "notebooks" / "lyra_v7_colab_gpu.ipynb"
        nb = json.loads(nb_path.read_text(encoding="utf-8"))
        code_cells = [c for c in nb["cells"] if c["cell_type"] == "code"]
        self.assertGreaterEqual(len(code_cells), 5)
        for cell in code_cells:
            clean_src = "\n".join(
                ln for ln in "".join(cell["source"]).splitlines()
                if not ln.lstrip().startswith(("!", "%"))
            )
            ast.parse(clean_src)

    def test_13_genre_agnostic_fusion_engine(self):
        from genre_fusion_engine import FUSION_PRESETS, FusionPreset, build_fusion_plan, list_presets, register_preset

        self.assertIn("opera_belico", list_presets())
        self.assertIn("reggaeton_belico", list_presets())

        # Register a brand-new genre fusion at runtime without changing pipeline code
        try:
            register_preset(
                FusionPreset(
                    preset_id="corrido_phonk",
                    display_name="Corrido Phonk (Dark Cowbell + 808 x Requinto)",
                    target_meter="4/4",
                    target_bpm_range=[125, 135],
                    lanes=[{"role": "phonk_808", "band_hz": "30-75", "stereo": "mono", "depth": "front", "notes": "Distorted 808"}],
                    section_blueprint=[{"section": "Drop", "bars": [1, 8], "fusion_mode": "full_fusion"}],
                    ace_lego_caption="dark Memphis phonk cowbell and gritty percussion",
                    ace_lego_lyrics="[Instrumental]",
                    lyria_turn1_template="Keep {bpm} BPM {meter} {key} guitar and add phonk cowbell",
                    lyria_turn2_isolate_prompt="Isolate cowbell and percussion only",
                    reaper_mix_rules={"sub_mono_crossover_hz": 140},
                    lokr_dataset_hint="8-12 dark phonk + acoustic guitar stems",
                )
            )
            fake_ir = {"source_file": "test.wav", "key_estimate": {"key": "E Minor"}, "grid": {"active_bpm": 130.0, "active_meter": "4/4"}, "production_dna": {"crest_db": 14.0}, "performance_profile": {"bass_vs_pick_lag_ms": -12.0}}
            p_opera = build_fusion_plan(fake_ir, preset_id="opera_belico")
            p_reg = build_fusion_plan(fake_ir, preset_id="reggaeton_belico")
            p_phonk = build_fusion_plan(fake_ir, preset_id="corrido_phonk")
            self.assertEqual(p_opera["preset_id"], "opera_belico")
            self.assertEqual(p_reg["preset_id"], "reggaeton_belico")
            self.assertEqual(p_phonk["preset_id"], "corrido_phonk")
            self.assertIn("lokr_corrido_phonk", p_phonk["render_jobs"]["a100_lokr_style_adapter"]["checkpoint_dir"])
        finally:
            FUSION_PRESETS.pop("corrido_phonk", None)

    def test_14_performance_library_and_held_out_validation(self):
        import performance_library as pl

        with tempfile.TemporaryDirectory() as td:
            lib = pl.PerformanceLibrary(Path(td) / "performance_metrics.jsonl")
            p1 = pl.JointPerformancePattern(
                pattern_id="corrido_34_p1",
                meter="3/4",
                tempo_bpm=120.0,
                phrase_function="groove_loop",
                roles=["bass", "rhythm_guitar"],
                articulation_tags=["tololoche_slap", "choked_rasgueo"],
                inter_role_lag_ms={"bass_vs_rhythm_guitar": -10.0},
                role_slots={
                    "bass": [pl.RoleEventSlot(0.0, -4.0, 1.2, 10.0, -2.5, "tololoche_slap", 0.9)],
                    "rhythm_guitar": [pl.RoleEventSlot(0.333, 6.0, 0.8, 6.0, -10.5, "choked_rasgueo", 0.9)],
                },
                confidence=0.9,
                provenance={"song_id": "song_a", "player_id": "player_1", "method": "band_odf", "no_ref_samples": True},
            )
            p2 = pl.JointPerformancePattern(
                pattern_id="corrido_34_p2",
                meter="3/4",
                tempo_bpm=122.0,
                phrase_function="groove_loop",
                roles=["bass", "rhythm_guitar"],
                articulation_tags=["tololoche_slap", "choked_rasgueo"],
                inter_role_lag_ms={"bass_vs_rhythm_guitar": -12.0},
                role_slots={
                    "bass": [pl.RoleEventSlot(0.0, -5.0, 1.0, 9.0, -2.8, "tololoche_slap", 0.85)],
                    "rhythm_guitar": [pl.RoleEventSlot(0.333, 7.0, 0.6, 6.5, -9.8, "choked_rasgueo", 0.85)],
                },
                confidence=0.85,
                provenance={"song_id": "song_b", "player_id": "player_2", "method": "band_odf", "no_ref_samples": True},
            )
            lib.append(p1)
            lib.append(p2)

            # Reject targeting taste_ledger.jsonl
            with self.assertRaises(ValueError):
                pl.PerformanceLibrary(Path(td) / "taste_ledger.jsonl")

            # Circular bar-boundary wrap: phase 0.99 matched to slot 0.01 moves forward (+), not backward (-)
            p_wrap = pl.JointPerformancePattern(
                pattern_id="wrap_test",
                meter="3/4",
                tempo_bpm=120.0,
                phrase_function="pickup",
                roles=["bass"],
                articulation_tags=["tololoche_slap"],
                inter_role_lag_ms={},
                role_slots={"bass": [pl.RoleEventSlot(0.01, 0.0, 0.0, 10.0, -2.0, "tololoche_slap", 1.0)]},
                confidence=1.0,
                provenance={"song_id": "s_wrap", "player_id": "p_wrap", "method": "test", "no_ref_samples": True},
            )
            w_res = pl.transfer_phrase_behavior_melody_free([0.99 * 1500.0], 1500.0, p_wrap, "bass", strength=0.5, max_shift_ms=25.0)
            self.assertTrue(w_res[0]["matched"])
            self.assertGreater(w_res[0]["shift_ms"], 0.0)

            val = pl.validate_held_out_retrieval(lib)
            self.assertTrue(val["passed"])
            self.assertEqual(val["hit_rate"], 1.0)
            self.assertAlmostEqual(val["mean_inter_role_lag_err_ms"], 2.0, places=3)

            # Melody-free transfer preserves unmatched events at 0.0 ms shift
            xfers = pl.transfer_phrase_behavior_melody_free(
                [0.0, 500.0, 1125.0], 1500.0, p1, "rhythm_guitar", strength=0.6, max_shift_ms=12.0
            )
            self.assertEqual(xfers[0]["matched"], False)
            self.assertEqual(xfers[0]["shift_ms"], 0.0)
            self.assertEqual(xfers[1]["matched"], True)
            self.assertLessEqual(abs(xfers[1]["shift_ms"]), 12.0)

    def test_15_astra_performance_deltas_and_taste_ledger_nowinner(self):
        import astra_director
        import taste_ledger
        import soundfile as sf

        with tempfile.TemporaryDirectory() as td:
            wav_p = Path(td) / "clip.wav"
            sf.write(wav_p, _make_synthetic_groove(48000, 3.0).astype(np.float32), 48000, subtype="PCM_24")
            prefix = astra_director.build_cached_prefix("rules", [{"bar": 0}], wav_p)
            pkt = astra_director.build_listening_packet(
                prefix, wav_p, {"bars": 2}, ["bass_mud"], "song-key-v7",
                performance_deltas={"bass_80_200_delta_db": 7.46, "air_delta_db": -8.27},
            )
            payload = json.loads(pkt["input"][0]["content"][-1]["text"])
            self.assertIn("performance_deltas", payload)
            self.assertEqual(payload["performance_deltas"]["bass_80_200_delta_db"], 7.46)

            # Verify taste_ledger.harvest_golden_bars supports 3/4 beats_per_bar=3.0
            out_bar = taste_ledger.harvest_golden_bars(wav_p, 0, 1, 120.0, Path(td) / "vault", beats_per_bar=3.0)
            info = sf.info(out_bar)
            self.assertEqual(info.frames, 72000)  # 1.5 s @ 48 kHz

    def test_16_ab_ladder_loudness_polarity_mono_repeatability(self):
        import soundfile as sf
        scripts_dir = Path(__file__).resolve().parents[2] / "scripts"
        if str(scripts_dir) not in sys.path:
            sys.path.insert(0, str(scripts_dir))
        import lyra_ab_ladder as abl

        sr = 48000
        x = _make_synthetic_groove(sr, 3.0)
        # Polarity invariance of integrated_lufs
        self.assertAlmostEqual(abl.integrated_lufs(x, sr), abl.integrated_lufs(-x, sr), places=6)
        # Loudness matching within ±0.2 LU
        y, lufs, tp = abl.match_loudness_lufs(x, sr, target_lufs=-18.0)
        self.assertLessEqual(abs(lufs - (-18.0)), 0.2)
        self.assertLessEqual(tp, -0.95)
        # Mono compatibility (L+R sum does not collapse)
        mono_rms = float(np.sqrt(np.mean((0.5 * (y[:, 0] + y[:, 1])) ** 2)))
        stereo_rms = float(np.sqrt(np.mean(y ** 2)))
        self.assertGreater(mono_rms / max(stereo_rms, 1e-9), 0.7)

        # End-to-end deterministic repeatability on synthetic pair
        with tempfile.TemporaryDirectory() as td:
            orig_p = Path(td) / "orig.wav"
            ref_p = Path(td) / "ref.wav"
            sf.write(orig_p, x.astype(np.float32), sr, subtype="PCM_24")
            sf.write(ref_p, (x * 1.1).astype(np.float32), sr, subtype="PCM_24")
            m1 = abl.run_ab_ladder(orig_p, ref_p, Path(td) / "out1", seed=99)
            m2 = abl.run_ab_ladder(orig_p, ref_p, Path(td) / "out2", seed=99)
            self.assertEqual(m1["conditions"]["T_tone_width_only"]["lufs"], m2["conditions"]["T_tone_width_only"]["lufs"])
            for cname, cdata in m1["conditions"].items():
                self.assertLessEqual(cdata["lufs_err_vs_target"], 0.2, msg=f"{cname} LUFS error too large")

    def test_17_codex_audit_p0_p1_fixes(self):
        import soundfile as sf
        scripts_dir = Path(__file__).resolve().parents[2] / "scripts"
        if str(scripts_dir) not in sys.path:
            sys.path.insert(0, str(scripts_dir))
        import lyra_ab_ladder as abl
        import lyra_hybrid_daw as lhd

        # 1. _build_default_mix_plan no longer raises NameError on undefined `theory`
        plan = lhd._build_default_mix_plan(120.0, 18.0, beats_per_bar=3.0)
        self.assertEqual(plan["bars"], 12)

        # 2. NaN stem fails Condition C (never fails open)
        sr = 48000
        x = _make_synthetic_groove(sr, 2.0)
        bad_stem = x.copy()
        bad_stem[100, 0] = np.nan
        res_nan = sc.audit_condition_c_separation(x, {"bass": bad_stem, "upper": np.zeros_like(x)})
        self.assertFalse(res_nan.passed)

        # 3. Silent audio returns None lag (not NaN or -50 ms)
        silent = np.zeros((sr * 2, 2), dtype=np.float64)
        perf_silent = rdna.extract_performance_profile(silent, sr)
        self.assertIsNone(perf_silent["bass_vs_pick_lag_ms"])
        self.assertIsNone(perf_silent["bass_vs_pick_corr"])

        # 4. Reference WAV rejected as overdub (cleanroom sha256 guard)
        with tempfile.TemporaryDirectory() as td:
            orig_p = Path(td) / "orig.wav"
            ref_p = Path(td) / "ref.wav"
            ref_copy_p = Path(td) / "ref_copy.wav"
            sf.write(orig_p, x.astype(np.float32), sr, subtype="PCM_24")
            sf.write(ref_p, (x * 0.9).astype(np.float32), sr, subtype="PCM_24")
            ref_copy_p.write_bytes(ref_p.read_bytes())
            with self.assertRaises(ValueError):
                abl.run_ab_ladder(orig_p, ref_p, Path(td) / "out_bad", overdub_wav=ref_copy_p)

        # 5. Stereo split cannot authorize Condition E role warp
        stems, _, audit, is_real = abl.condition_C_separate_and_audit(x, sr, stems_dir=None)
        self.assertFalse(is_real)
        _, e_meta = abl.condition_E_role_timing(stems, x, sr, audit, is_real_stems=is_real)
        self.assertFalse(e_meta["applied"])
        self.assertEqual(e_meta["reason"], "stereo_split_analysis_only_abstained")

        # 6. Real stems with 3rd stem preserve 3rd stem verbatim in Condition E
        t = np.arange(sr * 2) / float(sr)
        s_bass = np.column_stack([np.sin(2 * np.pi * 80 * t), np.sin(2 * np.pi * 80 * t)]) * 0.2
        s_upper = np.column_stack([np.sin(2 * np.pi * 3000 * t), np.sin(2 * np.pi * 3000 * t)]) * 0.2
        s_lead = np.column_stack([np.sin(2 * np.pi * 880 * t), np.sin(2 * np.pi * 880 * t)]) * 0.15
        real_stems = {"bass": s_bass, "guitar": s_upper, "lead_acoustic": s_lead}
        audit3 = sc.audit_condition_c_separation(s_bass + s_upper + s_lead, real_stems)
        self.assertTrue(audit3.passed)
        out_e, meta_e = abl.condition_E_role_timing(real_stems, s_bass + s_upper, sr, audit3, is_real_stems=True)
        self.assertTrue(meta_e["applied"])
        self.assertIn("lead_acoustic", meta_e["preserved_stems"])
        self.assertGreater(float(np.linalg.norm(out_e)), 0.0)

    def test_18_wsola_pitch_preservation_and_f_isolation(self):
        from unittest.mock import patch
        import soundfile as sf
        scripts_dir = Path(__file__).resolve().parents[2] / "scripts"
        if str(scripts_dir) not in sys.path:
            sys.path.insert(0, str(scripts_dir))
        import lyra_ab_ladder as abl

        sr = 48000
        dur = 2.0
        t = np.arange(int(sr * dur)) / float(sr)
        f0 = 440.0
        tone = 0.4 * np.sin(2 * np.pi * f0 * t) + 0.15 * np.sin(2 * np.pi * 2 * f0 * t)
        stereo = np.column_stack([tone, tone * 0.9])

        # Unity identity
        y_id = abl._wsola_stereo(stereo, sr, 1.0)
        self.assertTrue(np.array_equal(y_id, stereo))

        # ±2% tempo stretch: exact length, repeatability, and <2 cents pitch shift
        for tempo in (0.98, 1.02):
            dur_ratio = 1.0 / tempo
            y1 = abl._wsola_stereo(stereo, sr, dur_ratio)
            y2 = abl._wsola_stereo(stereo, sr, dur_ratio)
            self.assertEqual(len(y1), int(round(len(stereo) * dur_ratio)))
            self.assertTrue(np.array_equal(y1, y2))
            # Estimate fundamental via Hann-windowed parabolic-interpolated FFT peak
            mid = y1[len(y1) // 4 : 3 * len(y1) // 4, 0]
            spec = np.abs(np.fft.rfft(mid * np.hanning(len(mid)), n=1 << 18))
            freqs = np.fft.rfftfreq(1 << 18, 1.0 / sr)
            band = (freqs > 350.0) & (freqs < 550.0)
            f_est = float(freqs[band][int(np.argmax(spec[band]))])
            cents_err = abs(1200.0 * np.log2(f_est / f0))
            self.assertLess(cents_err, 2.0, msg=f"WSOLA pitch drift {cents_err:.2f} cents at tempo={tempo}")

        # F isolation: must NOT invoke condition_T_tone_width
        with patch.object(abl, "condition_T_tone_width", side_effect=AssertionError("F must not call T")):
            out_f, meta_f = abl.condition_F_articulation_or_overdub(stereo, stereo, sr)
            self.assertEqual(meta_f["mode"], "hpss_transient_articulation")
            self.assertEqual(out_f.shape, stereo.shape)

        # Missing explicit overdub must raise FileNotFoundError
        with self.assertRaises(FileNotFoundError):
            abl.condition_F_articulation_or_overdub(stereo, stereo, sr, overdub_path=Path("nonexistent_ov.wav"))

    def test_19_excerpt_publish_gate_and_selection_cli_reject_all(self):
        from unittest.mock import patch
        import soundfile as sf
        import hit_critic
        scripts_dir = Path(__file__).resolve().parents[2] / "scripts"
        if str(scripts_dir) not in sys.path:
            sys.path.insert(0, str(scripts_dir))
        import lyra_v6_tools as v6t

        # 1. enforce_publish_gate forwards excerpt_mode=True only when requested
        with patch.object(hit_critic, "run_audio_regression_gate", return_value={"passed": True, "failures": [], "metrics": {}}) as mock_gate:
            hit_critic.enforce_publish_gate(Path("dummy.wav"), target_lufs=-18.0, excerpt_mode=True)
            self.assertEqual(mock_gate.call_args.kwargs.get("excerpt_mode"), True)
            hit_critic.enforce_publish_gate(Path("dummy.wav"), target_lufs=-18.0)
            self.assertNotIn("excerpt_mode", mock_gate.call_args.kwargs)

        # 2. selection_cli --reject-all records all manifests as rejected and forbids --golden-bars
        import taste_ledger as tl
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            run_dir = root / "runs" / "r1"
            run_dir.mkdir(parents=True)
            wav_p = run_dir / "take.wav"
            sf.write(wav_p, _make_synthetic_groove(48000, 6.0).astype(np.float32), 48000, subtype="PCM_24")
            m1 = run_dir / "manifest.json"
            m1.write_text(json.dumps({"run_id": "r1", "kind": "lyra_run", "audio_path": str(wav_p), "verdict": "PASS"}), encoding="utf-8")

            with self.assertRaises(SystemExit):
                v6t.selection_cli([str(m1), "--genre-lane", "g", "--knob-arm", "k", "--reject-all", "--golden-bars", "0", "1", "--bpm", "120", "--rights-cleared"])

            orig_rec = tl.auto_record_selection
            with patch.object(v6t, "auto_record_selection", side_effect=lambda *a, **kw: orig_rec(*a, export_dir=root, **kw)):
                rc = v6t.selection_cli([str(m1), "--genre-lane", "g", "--knob-arm", "k", "--reject-all"])
            self.assertEqual(rc, 0)
            ledger = root / "taste_ledger.jsonl"
            rows = [json.loads(ln) for ln in ledger.read_text(encoding="utf-8").splitlines() if ln.strip()]
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["verdict"], "rejected")

    def test_20_score_engine_meter_parity_and_recompose_anchors(self):
        import score_engine as se

        # Terminal ticks for 8 bars at 4/4 (30720), 3/4 (23040), 6/8 (23040)
        for ts, expected_ticks in (("4/4", 30720), ("3/4", 23040), ("6/8", 23040)):
            num, den = sg.parse_timesignature(ts)
            bpb = num * (4.0 / den)
            item = se._midi_item_rpp([], 8, 8 * sg.bar_duration_sec(120.0, ts), bpm=120.0, beats_per_bar=bpb, timing_owner="raw_audio")
            self.assertIn(f"E {expected_ticks} b0 7b 00", item)

    def test_21_hybrid_daw_session_graph_and_finisher_gate(self):
        scripts_dir = Path(__file__).resolve().parents[2] / "scripts"
        if str(scripts_dir) not in sys.path:
            sys.path.insert(0, str(scripts_dir))
        import lyra_hybrid_daw as lhd

        # Unapproved record_finisher must raise PermissionError at CLI boundary before any render/GPU call
        with self.assertRaises(PermissionError):
            lhd.main(["--stage", "record_finisher", "--timesig", "3/4", "--bpm", "120"])

        # Invalid time signature must raise ValueError at CLI boundary
        with self.assertRaises(ValueError):
            lhd.main(["--timesig", "3/7", "--bpm", "120"])

    def test_22_round3a_deconstructor_fusion_and_gpu_tier_guards(self):
        import reference_deconstructor as rdec
        import genre_fusion_engine as gfe
        import opera_belico_fusion as obf
        import colab_gpu_tier as cgt

        sr = 48000
        # 1. Silent audio must NOT fabricate BPM/meter
        g_silent = rdec._infer_tempo_and_meter(np.zeros(sr * 3, dtype=np.float64), sr)
        self.assertIsNone(g_silent["estimated_bpm"])
        self.assertEqual(g_silent["status"], "insufficient_signal")

        # 2. Invalid hint_bpm / hint_meter / NaN audio must raise ValueError
        with self.assertRaises(ValueError):
            rdec._infer_tempo_and_meter(np.zeros(sr, dtype=np.float64), sr, hint_bpm=-120.0)
        with self.assertRaises(ValueError):
            rdec._infer_tempo_and_meter(np.zeros(sr, dtype=np.float64), sr, hint_meter="0/4")
        bad_mono = np.zeros(sr, dtype=np.float64)
        bad_mono[10] = np.nan
        with self.assertRaises(ValueError):
            rdec._infer_tempo_and_meter(bad_mono, sr)

        # 3. Fractional BPM preserved (119.7 != 120) and disallowed custom_overrides rejected
        ir_frac = {
            "source_file": "my_track.wav",
            "key_estimate": {"key": "E Minor"},
            "grid": {"active_bpm": 119.7, "active_meter": "3/4"},
            "chord_progression": ["Em"],
            "production_dna": {"crest_db": 11.0},
            "performance_profile": {"bass_vs_pick_lag_ms": -40.0},
        }
        plan_g = gfe.build_fusion_plan(ir_frac, preset_id="opera_belico")
        self.assertAlmostEqual(plan_g["render_jobs"]["ace_step_xl_lego_layer"]["bpm"], 119.7, places=3)
        with self.assertRaises(ValueError):
            gfe.build_fusion_plan(ir_frac, preset_id="opera_belico", custom_overrides={"schema_version": "hacked"})

        # 4. Opera Belico 1-chord input expands to exact 6-bar / 12-bar section chord counts & no Dopamina leak
        plan_o = obf.build_opera_belico_plan(ir_frac)
        self.assertEqual(len(plan_o["arrangement"][0]["chords"]), 6)
        self.assertEqual(len(plan_o["arrangement"][1]["chords"]), 12)
        self.assertAlmostEqual(plan_o["render_jobs"]["ace_step_xl_lego_choir"]["bpm"], 119.7, places=3)
        self.assertNotIn("dopamina", plan_o["render_jobs"]["ace_step_xl_lego_choir"]["src_audio"].lower())

        # 5. GPU tiering rejects NaN/negative VRAM and does not promote unknown GPU to A100
        with self.assertRaises(ValueError):
            cgt.select_gpu_tier("NVIDIA L4", float("nan"))
        with self.assertRaises(ValueError):
            cgt.select_gpu_tier("NVIDIA L4", -4.0)
        unk = cgt.select_gpu_tier("Unknown Workstation GPU", 48.0)
        self.assertNotEqual(unk.tier, "colab_a100_40")
        self.assertNotEqual(unk.tier, "colab_a100_80")

        # 6. End-to-end silent WAV deconstruction must not crash with TypeError
        import soundfile as sf
        with tempfile.TemporaryDirectory() as td:
            sil_p = Path(td) / "silent.wav"
            sf.write(sil_p, np.zeros((sr * 2, 2), dtype=np.float32), sr, subtype="PCM_24")
            ir_sil = rdec.deconstruct_reference(str(sil_p))
            self.assertEqual(ir_sil["grid"]["status"], "insufficient_signal")
            self.assertEqual(ir_sil["bar_map"], [])

        # 7. V7 notebook enforces CU budget call and uses x-goog-api-key header (no ?key= URL)
        nb_txt = (Path(__file__).resolve().parents[2] / "notebooks" / "lyra_v7_colab_gpu.ipynb").read_text(encoding="utf-8")
        self.assertIn("check_cu_budget(0.0", nb_txt)
        self.assertIn("x-goog-api-key", nb_txt)
        self.assertNotIn("?key={API_KEY}", nb_txt)

if __name__ == "__main__":
    unittest.main(verbosity=2)
