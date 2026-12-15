"""Offline unit tests for Psychoacoustic Hit-DNA Critic & Self-Healing Mix Optimizer."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf

from hit_critic import SR, evaluate_hybrid_mix, propose_mix_upgrades


def _sine_stereo(freq: float, secs: float, amp: float = 0.2, lr_diff: bool = False) -> np.ndarray:
    t = np.arange(round(secs * SR), dtype=np.float64) / SR
    l = np.sin(2.0 * np.pi * freq * t) * amp
    r = np.sin(2.0 * np.pi * freq * t + (1.2 if lr_diff else 0.0)) * amp
    return np.column_stack((l, r)).astype(np.float32)


class TestHitCritic(unittest.TestCase):
    def test_detects_flat_arc_buried_vocals_and_stereo_bass_and_proposes_fixes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            secs = 8.0
            bass = _sine_stereo(65.0, secs, amp=0.25, lr_diff=True)
            drums = _sine_stereo(90.0, secs, amp=0.25)
            guitar = _sine_stereo(310.0, secs, amp=0.35)
            vox = _sine_stereo(1800.0, secs, amp=0.05)  # buried under loud 310 Hz guitar
            master = np.clip(bass + drums + guitar + vox, -0.95, 0.95).astype(np.float32)

            stems = {}
            for name, arr in (("Bass", bass), ("Drums", drums), ("Guitar", guitar), ("Vocals", vox)):
                p = d / f"{name}.wav"
                sf.write(p, arr, SR, subtype="FLOAT")
                stems[name] = p
            m_path = d / "Master.wav"
            sf.write(m_path, master, SR, subtype="FLOAT")

            rep = evaluate_hybrid_mix(
                m_path,
                stems,
                bpm=148.0,
                loudnorm_info={"input_i": -14.0, "input_tp": -1.2},
            )
            self.assertLess(rep["hit_score"], 85.0)
            issue_str = " ".join(rep["issues"])
            self.assertIn("vocals_buried", issue_str)
            self.assertIn("bass_stereo_phase_low", issue_str)
            self.assertIn("flat_energy_arc", issue_str)

            plan = {"bpm": 148.0, "bars": 24, "tracks": {}, "transitions": []}
            nxt, fixes = propose_mix_upgrades(rep, plan, iteration=1)
            self.assertTrue(len(fixes) >= 3)
            self.assertGreater(nxt["tracks"]["Vocals"]["gain_db"], 0.0)
            self.assertEqual(nxt["tracks"]["Bass"]["fx"]["width"], 0.0)
            self.assertTrue(len(nxt["transitions"]) >= 2)
            self.assertTrue(len(nxt["tracks"]["Guitar"]["automation"]) >= 3)

    def test_autonomous_upgrade_improves_score_through_score_engine(self) -> None:
        from score_engine import _polish_mix_stems

        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            secs = 8.0
            bpm = 120.0
            t = np.arange(round(secs * SR), dtype=np.float64) / SR
            bass = _sine_stereo(65.0, secs, amp=0.22, lr_diff=True)
            drums = _sine_stereo(90.0, secs, amp=0.20)
            guitar = _sine_stereo(310.0, secs, amp=0.36) + _sine_stereo(7500.0, secs, amp=0.05)
            vox = _sine_stereo(1800.0, secs, amp=0.055) + _sine_stereo(7000.0, secs, amp=0.03)
            raw_list = [("Bass", bass), ("Drums", drums), ("Guitar", guitar), ("Vocals", vox)]

            plan: dict = {"bpm": bpm, "bars": 4, "tracks": {}, "transitions": []}
            scores: list[float] = []
            for it in range(1, 3):
                track_meta = {
                    n: {
                        "preset": "",
                        "is_stem": True,
                        "fx": plan["tracks"].get(n, {}).get("fx", {}),
                        "automation": plan["tracks"].get(n, {}).get("automation", []),
                    }
                    for n, _ in raw_list
                }
                scaled = []
                for n, arr in raw_list:
                    g_db = float(plan["tracks"].get(n, {}).get("gain_db", 0.0))
                    scaled.append((n, arr * (10.0 ** (g_db / 20.0))))
                polished = _polish_mix_stems(scaled, bpm=bpm, track_meta=track_meta)
                mix = np.zeros_like(bass)
                stems = {}
                for n, arr in polished:
                    p = d / f"{n}_{it}.wav"
                    sf.write(p, arr, SR, subtype="FLOAT")
                    stems[n] = p
                    mix += arr.astype(np.float64)
                mx = float(np.max(np.abs(mix)))
                if mx > 0.85:
                    mix *= 0.85 / mx
                m_path = d / f"Master_{it}.wav"
                sf.write(m_path, mix.astype(np.float32), SR, subtype="FLOAT")
                rep = evaluate_hybrid_mix(
                    m_path, stems, bpm=bpm, loudnorm_info={"input_i": -14.0, "input_tp": -1.2}
                )
                scores.append(rep["hit_score"])
                plan, _ = propose_mix_upgrades(rep, plan, iteration=it)

            self.assertGreater(scores[-1], scores[0])

    def test_selects_active_choir_or_dies_vocals_when_main_vocals_muted(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            secs = 8.0
            bass = _sine_stereo(65.0, secs, amp=0.20)
            drums = _sine_stereo(90.0, secs, amp=0.22)
            guitar = _sine_stereo(310.0, secs, amp=0.18)
            muted_vox = _sine_stereo(1400.0, secs, amp=0.0001)
            dies_vox = _sine_stereo(1800.0, secs, amp=0.22)
            master = np.clip(bass + drums + guitar + dies_vox, -0.95, 0.95).astype(np.float32)

            stems = {}
            for name, arr in (
                ("Bass", bass),
                ("Drums", drums),
                ("Guitar", guitar),
                ("Vocals", muted_vox),
                ("Dies_Vocals", dies_vox),
            ):
                p = d / f"{name}.wav"
                sf.write(p, arr, SR, subtype="FLOAT")
                stems[name] = p
            m_path = d / "Master.wav"
            sf.write(m_path, master, SR, subtype="FLOAT")

            rep = evaluate_hybrid_mix(
                m_path,
                stems,
                bpm=152.0,
                loudnorm_info={"input_i": -14.0, "input_tp": -1.2},
            )
            issue_str = " ".join(rep["issues"])
            self.assertNotIn("vocals_missing", issue_str)
            self.assertGreater(rep["metrics"]["vocal_active_ratio"], 0.9)
            self.assertGreater(rep["metrics"]["backing_overlap_ratio"], 0.9)



    def test_propose_mix_upgrades_preserves_muted_tracks_and_custom_automation(self) -> None:
        rep = {
            "issues": ["flat_energy_arc: climax lift over intro is only +0.20 dB", "vocals_buried: -8.0 dB"],
            "metrics": {"climax_lift_db": 0.2},
        }
        plan = {
            "bpm": 152.0,
            "bars": 48,
            "tracks": {
                "Vocals": {
                    "gain_db": -60.0,
                    "fx": {},
                    "automation": [{"param": "gain_db", "from_bar": 0, "to_bar": 48, "from_val": -90, "to_val": -90}],
                },
                "Drums": {
                    "gain_db": -2.0,
                    "fx": {},
                    "automation": [
                        {"param": "gain_db", "from_bar": 0, "to_bar": 8, "from_val": -6, "to_val": 0},
                        {"param": "gain_db", "from_bar": 8, "to_bar": 16, "from_val": 0, "to_val": 1},
                        {"param": "gain_db", "from_bar": 16, "to_bar": 32, "from_val": 1, "to_val": 0},
                        {"param": "gain_db", "from_bar": 32, "to_bar": 48, "from_val": 0, "to_val": -2},
                    ],
                },
            },
            "transitions": [{"kind": "reverse_swell", "at_bar": 7, "source_wav": "custom.wav"}],
        }
        nxt, _ = propose_mix_upgrades(rep, plan, iteration=1)
        self.assertEqual(nxt["tracks"]["Vocals"]["gain_db"], -60.0)
        self.assertEqual(nxt["tracks"]["Vocals"]["automation"][0]["from_val"], -90)
        self.assertEqual(len(nxt["tracks"]["Drums"]["automation"]), 4)
        self.assertEqual(nxt["transitions"][0]["source_wav"], "custom.wav")

    def test_abrupt_jump_reports_timestamp_and_bar(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            secs = 6.0
            n = round(secs * SR)
            arr = _sine_stereo(220.0, secs, amp=0.05)
            jump_idx = round(2.0 * SR)
            arr[jump_idx:] *= 6.0  # >15 dB jump at 2.0s
            m_path = d / "Master.wav"
            sf.write(m_path, arr, SR, subtype="FLOAT")
            rep = evaluate_hybrid_mix(
                m_path, {"Bass": m_path}, bpm=120.0, loudnorm_info={"input_i": -14.0, "input_tp": -1.2}
            )
            self.assertGreater(rep["metrics"]["max_abrupt_jump_db"], 10.0)
            self.assertAlmostEqual(rep["metrics"]["max_abrupt_jump_sec"], 2.0, delta=0.35)
            self.assertAlmostEqual(rep["metrics"]["max_abrupt_jump_bar"], 1.0, delta=0.2)
            self.assertTrue(any("at " in issue and "bar " in issue for issue in rep["issues"]))

    def test_automation_does_not_stack_overlapping_gain_segments(self) -> None:
        from score_engine import _apply_automation

        buf = np.ones((round(4.0 * SR), 2), dtype=np.float64) * 0.5
        autos = [
            {"param": "gain_db", "from_bar": 0.0, "to_bar": 2.0, "from_val": -6.0, "to_val": -6.0},
            {"param": "gain_db", "from_bar": 0.0, "to_bar": 2.0, "from_val": -6.0, "to_val": -6.0},
        ]
        out = _apply_automation(buf, autos, bpm=120.0)
        mid_amp = float(np.mean(np.abs(out[round(1.0 * SR) : round(1.5 * SR)])))
        expected = 0.5 * (10.0 ** (-6.0 / 20.0))
        self.assertAlmostEqual(mid_amp, expected, places=3)


class TestPipelineV4(unittest.TestCase):
    def setUp(self):
        import sys
        from unittest import mock
        self.mock = mock
        self.repo = Path(__file__).resolve().parents[2]
        scripts = str(self.repo / "scripts")
        if scripts not in sys.path:
            sys.path.insert(0, scripts)
        import lyra_hybrid_daw
        self.daw = lyra_hybrid_daw
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = self.root / "source.wav"
        self.out = self.root / "print.wav"

    def test_gate_and_sub_repair(self):
        from hit_critic import run_audio_regression_gate
        from score_engine import apply_impact_master_bus
        x = _sine_stereo(87, 6, 0.22, True) + _sine_stereo(430, 6, 0.14)
        x[:3*SR] *= 0.4
        x[3*SR:] += _sine_stereo(2600, 3, 0.14, True)
        sf.write(self.src, x, SR, subtype="FLOAT")
        before = run_audio_regression_gate(self.src)
        self.assertIn("cor_lo", before["failures"])
        apply_impact_master_bus(self.src, self.out)
        after = run_audio_regression_gate(self.out, onset_error_ms=19.99)
        self.assertGreaterEqual(after["metrics"]["cor_lo"], 0.98)
        self.assertTrue(after["passed"], after)
        bad = run_audio_regression_gate(self.out, -14, onset_error_ms=20)
        self.assertFalse(bad["passed"])
        self.assertEqual(set(bad["failures"]), {"lufs", "onset_error_ms"})

    def test_flat_hot_and_unmeasurable(self):
        from hit_critic import run_audio_regression_gate
        sf.write(self.src, _sine_stereo(80, 4, 1.1), SR, subtype="FLOAT")
        failed = run_audio_regression_gate(self.src)
        self.assertTrue({"true_peak", "side_mid", "lift_db"} <= set(failed["failures"]))
        self.assertFalse(run_audio_regression_gate(self.src, intro_end_sec=9)["passed"])
        self.assertFalse(run_audio_regression_gate(self.out)["passed"])

    def test_failed_take_never_reaches_listening(self):
        from types import SimpleNamespace
        d = self.daw
        args = SimpleNamespace(reference=None, fuse_ripped=None, master_target_lufs=-9.5,
                               reaper_master_template=None, skip_astra=False)
        failed = (self.out, {}, {"audio_gate": {"passed": False}}, {})
        with self.mock.patch.object(d.theory_arranger, "analyze_audio_theory", return_value={}), \
             self.mock.patch.object(d, "_run_master_intact_pipeline", return_value=failed), \
             self.mock.patch.object(d, "_curate_best_take_with_astra") as listen, \
             self.mock.patch.object(d, "_publish_session") as publish:
            with self.assertRaises(d.RejectedMaster):
                d._finish_intact([self.src, self.src], args, {}, self.root, "test", 120, "D")
            listen.assert_not_called()
            publish.assert_not_called()

    def test_template_substitution(self):
        template = self.root / "Lyra_Master.rpp"
        lead = self.root / "aligned lead.wav"
        for wav in (self.src, lead):
            sf.write(wav, _sine_stereo(80, 2), SR)
        saved = '<REAPER_PROJECT 0.1 "7" 0\n  RENDER_FILE "old.wav"\n  <VST "Test"\n    QUJD\n  >\n'
        for name in ("Backing_Master.wav", "Lead.wav"):
            saved += f'  <TRACK\n    <ITEM\n      LENGTH 8\n      <SOURCE WAVE\n        FILE "old/{name}" 1\n      >\n    >\n  >\n'
        saved += ">\n"
        template.write_text(saved, encoding="utf-8")
        clone = self.daw._template_project(template, self.src, lead, self.out)
        for path in (self.src, lead, self.out):
            self.assertIn(f'"{path}"', clone)
        self.assertIn("    QUJD", clone)
        self.assertNotIn("old", clone)
        self.assertEqual(clone.count("LENGTH 2.0"), 2)
        self.assertEqual(template.read_text(encoding="utf-8"), saved)
        def render(cmd, **kwargs):
            self.assertIn("-renderproject", cmd)
            project = Path(cmd[-1])
            self.assertIn(str(lead), project.read_text(encoding="utf-8"))
            (project.parent / "print.wav").write_bytes(self.src.read_bytes())

        with self.mock.patch.object(self.daw, "find_reaper_exe", return_value="reaper.exe"), \
             self.mock.patch.object(self.daw.sp, "run", side_effect=render):
            self.daw._render_master_template(template, self.src, lead, self.out)
        self.assertEqual(self.out.read_bytes(), self.src.read_bytes())
        template.write_text(saved.replace("Lead.wav", "other.wav"), encoding="utf-8")
        with self.assertRaises(ValueError):
            self.daw._template_project(template, self.src, lead, self.out)

    def test_peak_limiter_transients(self):
        from hit_critic import run_audio_regression_gate
        from score_engine import apply_impact_master_bus
        x = _sine_stereo(85, 4, 0.15)
        x += _sine_stereo(900, 4, 0.09)
        x[::4096, :] += 2.5
        sf.write(self.src, x, SR, subtype="FLOAT")
        apply_impact_master_bus(self.src, self.out)
        report = run_audio_regression_gate(self.out)
        self.assertLessEqual(report["metrics"]["tp_dbtp"], -1.0)
        self.assertLessEqual(abs(report["metrics"]["lufs"] + 9.5), 0.5)

    def test_standalone_repaint(self):
        d = self.daw
        sf.write(self.src, np.zeros((16000 * 16, 2)), 16000)
        argv = ["--repaint-src", str(self.src), "--bpm", "120", "--repaint-bars"]
        with self.mock.patch.object(d, "EXPORTS", self.root), \
             self.mock.patch.object(d.colab_ace_client, "run_ace_task_async") as submit, \
             self.mock.patch.object(d.hit_critic, "verify_repaint_acceptance", return_value={"passed": True}) as check, \
             self.mock.patch.object(d, "record_run") as record, \
             self.mock.patch.object(d, "_run_astra_turn") as listen:
            def fake_submit(out_wav, **kwargs):
                out_wav.write_bytes(self.src.read_bytes())
            submit.side_effect = fake_submit
            self.assertEqual(d.main(argv + ["5-8"]), 0)
            payload = submit.call_args.kwargs["payload"]
            self.assertEqual(payload["task_type"], "repaint")
            self.assertEqual(payload["repainting_start"], 8)
            self.assertEqual(payload["repainting_end"], 16)
            self.assertEqual(payload["src_audio_name"], self.src.name)
            for bad in ("0-4", "3-2", "5-9", "four"):
                with self.assertRaises(SystemExit):
                    d.main(argv + [bad])
            submit.assert_called_once()
            check.assert_called_once()
            record.assert_called_once()
            listen.assert_not_called()

    def test_cell3_vram_and_guards(self):
        import ast
        import json
        path = self.repo / "notebooks/lyra_ace_step_15_colab_l4.ipynb"
        source = "".join(json.loads(path.read_text(encoding="utf-8"))["cells"][3]["source"])
        ast.parse(source)
        self.assertEqual(source.count("body.get('model') or body.get('model_name')"), 2)
        self.assertEqual(source.count("raise HTTPException(409,"), 2)
        block = source[source.index("vram_bytes ="):source.index("ace_log =")]
        for gb, expected in ((24, "true"), (40, "false"), (80, "false")):
            torch = self.mock.Mock()
            torch.cuda.get_device_properties.return_value.total_memory = gb * 1024**3
            env = {}
            exec(block, {"torch": torch, "ace_env": env, "ACE_MODEL": "acestep-v15-xl-sft"})
            torch.cuda.get_device_properties.assert_called_once_with(0)
            for flag in ("ACESTEP_OFFLOAD_TO_CPU", "ACESTEP_LM_OFFLOAD_TO_CPU"):
                self.assertEqual(env[flag], expected)


if __name__ == "__main__":
    unittest.main()
