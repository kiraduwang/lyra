"""Offline unit tests for Lyra's Soul (Composes song with soul -> Edits with audio tokens)."""
from __future__ import annotations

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


if __name__ == "__main__":
    unittest.main()
