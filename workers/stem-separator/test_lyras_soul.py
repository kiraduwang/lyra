"""Offline unit tests for Lyra's Soul (Composes song with soul -> Edits with audio tokens)."""
from __future__ import annotations

import json

import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf

import lyras_soul
from score_engine import INSTRUMENT_RANGES, SR


def _chord_audio(midi_pitches: list[int], secs: float, amp: float = 0.18) -> np.ndarray:
    t = np.arange(round(secs * SR), dtype=np.float64) / SR
    sig = np.zeros_like(t)
    for mp in midi_pitches:
        freq = 440.0 * (2.0 ** ((mp - 69.0) / 12.0))
        sig += np.sin(2.0 * np.pi * freq * t) * amp
    return np.column_stack((sig, sig)).astype(np.float32)


class TestLyrasSoul(unittest.TestCase):
    def test_loads_role_routed_composer_brain_and_local_treatises(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            wdir = root / "workers" / "stem-separator"
            wdir.mkdir(parents=True)
            src_json = Path(__file__).resolve().parent / "lyras_soul.json"
            (wdir / "lyras_soul.json").write_text(src_json.read_text(encoding="utf-8"), encoding="utf-8")
            (root / "composer_brain.md").write_text("# Custom Brain\nUse tight D minor brass answers.", encoding="utf-8")

            brain = lyras_soul.load_lyras_soul(root)
            self.assertIn("macro_form_and_pacing", brain["role_routing"])
            self.assertGreaterEqual(len(brain["producer_video_daw_sops"]), 5)
            self.assertIn("composer_brain.md", brain["loaded_sources"])
            self.assertIn("Custom Brain", brain["local_treatise_excerpts"]["composer_brain_md"])

    def test_bar_by_bar_harmonic_map_detects_chord_progression(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            wav_p = Path(td) / "Ripped_Guitar.wav"
            bpm = 120.0
            bar0_dm = _chord_audio([50, 53, 57, 62], 2.0)
            bar1_gm = _chord_audio([55, 58, 62, 67], 2.0)
            bar2_amaj = _chord_audio([45, 49, 52, 57], 2.0)
            bar3_silent = np.zeros((round(2.0 * SR), 2), dtype=np.float32)
            full = np.vstack((bar0_dm, bar1_gm, bar2_amaj, bar3_silent))
            sf.write(wav_p, full, SR, subtype="FLOAT")

            hmap = lyras_soul.extract_bar_harmonic_map(wav_p, bpm=bpm, max_bars=8)
            self.assertEqual(hmap["active_bar_count"], 3)
            self.assertEqual(hmap["bars"][0]["chord"], "Dm")
            self.assertEqual(hmap["bars"][1]["chord"], "Gm")
            self.assertEqual(hmap["bars"][2]["chord"], "A")
            self.assertFalse(hmap["bars"][3]["active"])

    def test_verifier_catches_clashes_robotic_velocity_parallel_motion_and_vocal_leak(self) -> None:
        dossier = {
            "brain_version": "2.0.0",
            "loaded_sources": ["lyras_soul.json"],
            "role_routing": {},
            "producer_video_daw_sops": [],
            "verifier_thresholds": {
                "max_strong_beat_clash_ratio": 0.20,
                "min_contrary_motion_ratio": 0.30,
                "min_velocity_std": 4.0,
                "max_identical_consecutive_vel_ratio": 0.80,
                "require_pre_drop_contrast": True,
            },
            "song_grid": {"key": "D minor", "bpm": 120.0, "bars": 4, "chorus_bar": 2},
            "ripped_vocals_only": True,
            "stem_harmonic_maps": {
                "Dies_Vocals": {
                    "bars": [
                        {"bar": b, "active": True, "chord": "Dm", "pcs": [2, 5, 9], "strong_pcs": [2, 5, 9], "register": "mid"}
                        for b in range(4)
                    ]
                }
            },
        }
        bad_plan = {
            "tracks": {"Vocals": {"gain_db": 0.0, "automation": []}},
            "midi_tracks": [
                {
                    "name": "Strings",
                    "preset": "sfz_strings",
                    "notes": [
                        {"step": float(i * 4), "duration_steps": 3.0, "pitch": 75 + (i % 4), "velocity": 90}
                        for i in range(8)
                    ],
                },
                {
                    "name": "Cello",
                    "preset": "sfz_cello_spic",
                    "notes": [
                        {"step": float(i * 4), "duration_steps": 3.0, "pitch": 51 + (i % 4), "velocity": 90}
                        for i in range(8)
                    ],
                },
            ],
        }
        rep = lyras_soul.verify_soul_composition(bad_plan, dossier, instrument_ranges=INSTRUMENT_RANGES)
        self.assertFalse(rep["passed"])
        laws = {v["law"] for v in rep["violations"]}
        self.assertIn("hard_vocal_gate", laws)
        self.assertIn("humanized_acoustic_dynamics", laws)
        self.assertIn("stem_harmonic_lock", laws)
        self.assertIn("bach_mozart_contrary_motion", laws)

        repair_prompt = lyras_soul.build_soul_repair_prompt(rep, dossier)
        self.assertIn("hard_vocal_gate", repair_prompt)
        self.assertIn("stem_harmonic_lock", repair_prompt)

    def test_verifier_passes_clean_composer_brain_arrangement(self) -> None:
        dossier = {
            "brain_version": "2.0.0",
            "loaded_sources": ["lyras_soul.json"],
            "role_routing": {},
            "producer_video_daw_sops": [],
            "verifier_thresholds": {
                "max_strong_beat_clash_ratio": 0.22,
                "min_contrary_motion_ratio": 0.30,
                "min_velocity_std": 4.0,
                "max_identical_consecutive_vel_ratio": 0.80,
                "require_pre_drop_contrast": True,
            },
            "song_grid": {"key": "D minor", "bpm": 120.0, "bars": 4, "chorus_bar": 2},
            "ripped_vocals_only": True,
            "stem_harmonic_maps": {
                "Bloomi_Guitar": {
                    "bars": [
                        {"bar": b, "active": True, "chord": "Dm", "pcs": [2, 5, 9], "strong_pcs": [2, 5, 9], "register": "mid"}
                        for b in range(4)
                    ]
                }
            },
        }
        good_plan = {
            "tracks": {
                "Vocals": {"gain_db": -60.0, "automation": []},
                "Guitar": {
                    "gain_db": 0.0,
                    "automation": [{"param": "gain_db", "from_bar": 1.5, "to_bar": 2.0, "from_val": 0.0, "to_val": -4.0}],
                },
            },
            "midi_tracks": [
                {
                    "name": "Cantus",
                    "preset": "sfz_violin_spic",
                    "notes": [
                        {"step": 0.0, "duration_steps": 3.0, "pitch": 74, "velocity": 76},
                        {"step": 4.0, "duration_steps": 3.0, "pitch": 77, "velocity": 88},
                        {"step": 8.0, "duration_steps": 3.0, "pitch": 81, "velocity": 96},
                        {"step": 12.0, "duration_steps": 3.0, "pitch": 77, "velocity": 82},
                        {"step": 16.0, "duration_steps": 3.0, "pitch": 74, "velocity": 72},
                        {"step": 20.0, "duration_steps": 3.0, "pitch": 77, "velocity": 91},
                        {"step": 24.0, "duration_steps": 3.0, "pitch": 81, "velocity": 102},
                        {"step": 28.0, "duration_steps": 3.0, "pitch": 86, "velocity": 108},
                    ],
                },
                {
                    "name": "Cello_Spic",
                    "preset": "sfz_cello_spic",
                    "notes": [
                        {"step": 0.0, "duration_steps": 3.0, "pitch": 57, "velocity": 86},
                        {"step": 4.0, "duration_steps": 3.0, "pitch": 53, "velocity": 78},
                        {"step": 8.0, "duration_steps": 3.0, "pitch": 50, "velocity": 92},
                        {"step": 12.0, "duration_steps": 3.0, "pitch": 53, "velocity": 74},
                        {"step": 16.0, "duration_steps": 3.0, "pitch": 57, "velocity": 88},
                        {"step": 20.0, "duration_steps": 3.0, "pitch": 53, "velocity": 80},
                        {"step": 24.0, "duration_steps": 3.0, "pitch": 50, "velocity": 95},
                        {"step": 28.0, "duration_steps": 3.0, "pitch": 45, "velocity": 101},
                    ],
                },
            ],
        }
        rep = lyras_soul.verify_soul_composition(good_plan, dossier, instrument_ranges=INSTRUMENT_RANGES)
        self.assertTrue(rep["passed"], f"Unexpected violations: {rep['violations']}")
        self.assertEqual(len(rep["warnings"]), 0)
        self.assertGreaterEqual(rep["metrics"]["contrary_motion_ratio"], 0.8)

    def test_call1_and_call2_prompts_inject_loaded_brain_and_bar_chords(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            wdir = root / "workers" / "stem-separator"
            wdir.mkdir(parents=True)
            src_json = Path(__file__).resolve().parent / "lyras_soul.json"
            (wdir / "lyras_soul.json").write_text(src_json.read_text(encoding="utf-8"), encoding="utf-8")
            wav_p = root / "Dies_Vocals.wav"
            sf.write(wav_p, _chord_audio([50, 53, 57], 4.0), SR, subtype="FLOAT")
            dossier = lyras_soul.build_soul_dossier(
                repo_root=root,
                theory={"key": "D minor", "bars": 4, "intro_end_bar": 1, "chorus_bar": 2, "climax_bar": 3},
                stem_wavs={"Dies_Vocals": wav_p},
                bpm=120.0,
                ripped_vocals_only=True,
            )
            p1 = lyras_soul.format_call1_soul_prompt(dossier)
            p2 = lyras_soul.format_call2_soul_prompt(dossier)
            self.assertIn("PRODUCER-VIDEO DAW SOPs", p1)
            self.assertIn("--ripped-vocals-only", p1)
            self.assertIn("Dies_Vocals", p2)
            self.assertIn("Dm", p2)
            self.assertIn("AUTOMATED PRE-RENDER VERIFIER CONTRACT", p2)



    def test_lyra_hybrid_daw_has_hard_vocal_gate_and_same_title_before_check(self) -> None:
        daw_path = Path(__file__).resolve().parents[2] / "scripts" / "lyra_hybrid_daw.py"
        if not daw_path.is_file():
            self.skipTest("scripts/lyra_hybrid_daw.py not present in isolated test root")
        src = daw_path.read_text(encoding="utf-8")
        self.assertIn("if mute_ace_vocals and name == \"Vocals\":", src)
        self.assertIn("lyras_soul.verify_soul_composition(", src)
        self.assertIn("if prev_title == title.strip().lower():", src)
        self.assertNotIn("hit_critic.propose_mix_upgrades(a_rep", src)



    def test_verifier_rejects_zero_harmonic_coverage_and_sustained_clashes(self) -> None:
        # 1. Zero stem maps with pitched MIDI must FAIL (never silently pass with 0 checks)
        empty_dossier = {
            "brain_version": "3.0.0",
            "verifier_thresholds": {"require_harmonic_coverage": True, "max_strong_beat_clash_ratio": 0.15},
            "song_grid": {"key": "D minor", "bpm": 120.0, "bars": 4, "chorus_bar": 2},
            "stem_harmonic_maps": {},
        }
        plan = {
            "tracks": {},
            "midi_tracks": [
                {
                    "name": "Strings",
                    "preset": "sfz_strings",
                    "notes": [{"step": 0.0, "duration_steps": 32.0, "pitch": 62, "velocity": 80}],
                }
            ],
        }
        rep_zero = lyras_soul.verify_soul_composition(plan, empty_dossier, instrument_ranges=INSTRUMENT_RANGES)
        self.assertFalse(rep_zero["passed"])
        self.assertIn("harmonic_coverage_required", {v["law"] for v in rep_zero["violations"]})

        # 2. Sustained note starting on bar 0 (Dm) held into bar 1 (F#m/C# clash) must be caught on bar 1 strong beats
        sustained_dossier = {
            "brain_version": "3.0.0",
            "verifier_thresholds": {"require_harmonic_coverage": True, "max_strong_beat_clash_ratio": 0.15},
            "song_grid": {"key": "D minor", "bpm": 120.0, "bars": 2, "chorus_bar": 1},
            "stem_harmonic_maps": {
                "Backing": {
                    "bars": [
                        {"bar": 0, "active": True, "chord": "Dm", "pcs": [2, 5, 9], "register": "mid"},
                        {"bar": 1, "active": True, "chord": "C#", "pcs": [1, 5, 8], "register": "mid"},
                    ]
                }
            },
        }
        rep_sus = lyras_soul.verify_soul_composition(plan, sustained_dossier, instrument_ranges=INSTRUMENT_RANGES)
        self.assertFalse(rep_sus["passed"])
        self.assertGreaterEqual(rep_sus["metrics"]["strong_beat_checked"], 8)
        self.assertGreaterEqual(rep_sus["metrics"]["strong_beat_clashes"], 4)

    def test_overdub_preserve_silence_keeps_room_tail_and_dry_gap_invariance(self) -> None:
        from score_engine import overdub_lead_on_intact_master

        t = np.arange(SR * 2, dtype=np.float64) / SR
        master = np.column_stack((np.sin(2 * np.pi * 440.0 * t) * 0.2, np.sin(2 * np.pi * 440.0 * t + 0.4) * 0.2)).astype(np.float32)
        lead = np.zeros_like(master)
        # Active lead only from 0.20s to 0.50s (leaves 0.50..0.66s for room tail, and 1.0..2.0s completely silent)
        s0, s1 = round(0.20 * SR), round(0.50 * SR)
        lead[s0:s1, 0] = np.sin(2 * np.pi * 1500.0 * t[s0:s1]) * 0.25
        lead[s0:s1, 1] = lead[s0:s1, 0]

        out = overdub_lead_on_intact_master(master, lead, sr=SR, early_room_mix=0.12, preserve_silence=True)
        # 1. Truly silent region (1.2s..1.9s) must remain bit-for-bit identical to master
        np.testing.assert_allclose(out[round(1.2 * SR) : round(1.9 * SR)], master[round(1.2 * SR) : round(1.9 * SR)], atol=1e-6)
        # 2. Early-reflection room tail right after lead ends (0.51s..0.54s) must NOT be chopped to zero
        diff_tail = np.max(np.abs(out[round(0.51 * SR) : round(0.54 * SR)] - master[round(0.51 * SR) : round(0.54 * SR)]))
        self.assertGreater(float(diff_tail), 1e-4)

    def test_colab_notebook_compiles_and_rejects_model_mismatch_in_both_routes(self) -> None:
        import ast

        repo = Path(__file__).resolve().parents[2]
        notebook = json.loads((repo / "notebooks/lyra_ace_step_15_colab_l4.ipynb").read_text(encoding="utf-8"))
        bridge = next("".join(cell["source"]) for cell in notebook["cells"] if "async def lyra_submit" in "".join(cell["source"]))
        compile(bridge, "Colab bridge", "exec")
        routes = {node.name: node for node in ast.parse(bridge).body if isinstance(node, ast.AsyncFunctionDef)}

        class ModelMismatch(Exception):
            pass

        for name in ("lyra_generate", "lyra_submit"):
            with self.subTest(route=name):
                guard = [
                    node for node in ast.walk(routes[name])
                    if isinstance(node, ast.If) and ast.unparse(node.test) == "req_model and req_model != ACE_MODEL"
                ]
                self.assertEqual(len(guard), 1)
                code = compile(ast.Module(body=guard, type_ignores=[]), name, "exec")
                scope = {"req_model": "acestep-v15-base", "ACE_MODEL": "acestep-v15-xl-sft", "HTTPException": ModelMismatch}
                with self.assertRaises(ModelMismatch) as exc:
                    exec(code, scope)
                self.assertEqual(exc.exception.args[0], 409)
                scope["req_model"] = scope["ACE_MODEL"]
                exec(code, scope)

    def test_lyra_hybrid_daw_preserves_fractional_downbeats_and_astra_curation(self) -> None:
        daw_path = Path(__file__).resolve().parents[2] / "scripts" / "lyra_hybrid_daw.py"
        if not daw_path.is_file():
            self.skipTest("scripts/lyra_hybrid_daw.py not present")
        src = daw_path.read_text(encoding="utf-8")
        self.assertIn("def _curate_best_take_with_astra(", src)
        self.assertIn('snapped_theory["chorus_bar"] = max(0.0, float(snapped_chorus_bar))', src)


if __name__ == "__main__":
    unittest.main()
