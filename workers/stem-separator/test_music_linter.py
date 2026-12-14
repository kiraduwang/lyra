"""Offline unit tests for the reworked incremental music_linter."""
from __future__ import annotations

import copy
import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf

from music_linter import lint_score


def _write_chord_wav(path: Path, freqs_hz: list[float], dur_secs: float = 12.0, sr: int = 22050) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    t = np.linspace(0.0, dur_secs, int(dur_secs * sr), endpoint=False, dtype=np.float32)
    sig = np.zeros_like(t)
    for idx, f in enumerate(freqs_hz):
        amp = 0.22 / (1 + 0.35 * idx)
        sig += amp * np.sin(2.0 * np.pi * f * t)
    sf.write(str(path), sig, sr, subtype="FLOAT")


def _valid_pocket_score() -> dict:
    bass_notes = []
    drum_notes = []
    prog_roots = [40, 40, 36, 43, 40, 40, 45, 47]
    for bar in range(8):
        b0 = bar * 16
        root = prog_roots[bar]
        bass_notes.append({"step": b0 + 0, "pitch": root, "duration_steps": 3.5, "velocity": 102})
        bass_notes.append({"step": b0 + 6, "pitch": root + 7, "duration_steps": 2.5, "velocity": 94})
        bass_notes.append({"step": b0 + 10, "pitch": root + (10 if bar in (3, 7) else 0), "duration_steps": 5.0, "velocity": 98})
        for s, vel in ((0, 118), (2, 74), (4, 112), (6, 82), (8, 116), (10, 78), (12, 115), (14, 88), (15, 68)):
            pitch = 36 if s in (0, 10) else (38 if s in (4, 12) else 51)
            drum_notes.append({"step": b0 + s, "pitch": pitch, "duration_steps": 0.5, "velocity": vel})
    return {
        "title": "Test Pocket",
        "bpm": 140.0,
        "bars": 8,
        "key": "E minor",
        "sketch_mode": True,
        "midi_tracks": [
            {"name": "Sub Anchor", "preset": "sub_bass", "gain_db": -1.5, "pan": 0.0, "notes": bass_notes},
            {"name": "Drums", "preset": "sfz_drums_full", "gain_db": -1.0, "pan": 0.0, "notes": drum_notes},
        ],
        "stem_tracks": [],
    }


def _valid_hook_score() -> dict:
    sc = _valid_pocket_score()
    sc["title"] = "Test Hook Nucleus"
    lead_notes = []
    chord_notes = []
    for bar in range(8):
        b0 = bar * 16
        for off, pitch, vel in ((0, 64, 92), (3, 67, 108), (6, 71, 86), (10, 69, 102), (14, 67, 84)):
            lead_notes.append({"step": b0 + off, "pitch": pitch, "duration_steps": 2.0, "velocity": vel})
        for tri in (52, 55, 59):
            chord_notes.append({"step": b0 + (0 if bar % 2 == 0 else 2), "pitch": tri, "duration_steps": 10.0, "velocity": 80 if bar % 2 == 0 else 92})
    sc["midi_tracks"].extend(
        [
            {"name": "Rhodes Riff", "preset": "keys_rhodes", "gain_db": -3.5, "pan": -0.25, "notes": chord_notes},
            {"name": "Brass Lead", "preset": "sfz_trumpet", "gain_db": -2.0, "pan": 0.15, "notes": lead_notes},
        ]
    )
    sc["stem_tracks"] = [
        {
            "name": "Heavy Guitar",
            "source_wav": "exports/stems/blooming_villain/Guitar.wav",
            "gain_db": -3.0,
            "pan": 0.25,
            "placements": [
                {
                    "at_bar": 0.0,
                    "source_start_secs": 1.0,
                    "duration_secs": 6.8,
                    "pitch_semitones": 0.0,
                    "gain_db": 0.0,
                    "fade_in_secs": 0.12,
                    "fade_out_secs": 0.25,
                }
            ],
        }
    ]
    return sc


class TestMusicLinter(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)
        _write_chord_wav(
            self.repo / "exports" / "stems" / "vino_tinto" / "Vocals.wav",
            [164.81, 196.00, 246.94, 329.63],
        )
        _write_chord_wav(
            self.repo / "exports" / "stems" / "blooming_villain" / "Guitar.wav",
            [164.81, 196.00, 246.94, 329.63],
        )
        _write_chord_wav(
            self.repo / "exports" / "stems" / "blooming_villain" / "Other.wav",
            [174.61, 207.65, 261.63],
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_pocket_and_hook_pass_with_modern_presets(self) -> None:
        self.assertEqual(lint_score(_valid_pocket_score(), self.repo, stage="pocket", check_chroma=False), [])
        # Hook score has 4 pitched tracks (Bass, Rhodes, Trumpet, Guitar) -> within Rule-of-3 <= 4 limit!
        self.assertEqual(lint_score(_valid_hook_score(), self.repo, stage="hook", check_chroma=True), [])

    def test_pocket_rejects_melodic_and_stem_tracks(self) -> None:
        errors = lint_score(_valid_hook_score(), self.repo, stage="pocket", check_chroma=False)
        self.assertTrue(any("Stage 'pocket'" in e for e in errors), errors)

    def test_anti_mud_allows_stacked_chorus_and_blocks_eight(self) -> None:
        sc = _valid_hook_score()
        # 5 pitched tracks in a stacked chorus passes cleanly under <= 7 cap
        sc["midi_tracks"].append(copy.deepcopy(sc["midi_tracks"][2]))
        sc["midi_tracks"][-1]["name"] = "Chorus Strings"
        sc["midi_tracks"][-1]["preset"] = "sfz_strings"
        self.assertEqual(lint_score(sc, self.repo, stage="hook", check_chroma=False), [])

        # Adding 3 more -> 8 simultaneous pitched tracks triggers Anti-Mud (> 7 max)
        for idx in range(3):
            extra = copy.deepcopy(sc["midi_tracks"][2])
            extra["name"] = f"Extra Layer {idx}"
            extra["preset"] = "sfz_brass"
            sc["midi_tracks"].append(extra)
        errors = lint_score(sc, self.repo, stage="hook", check_chroma=False)
        self.assertTrue(any("Anti-Mud Law" in e for e in errors), errors)

    def test_true_fusion_blocks_separated_stems_and_popins(self) -> None:
        sc = _valid_hook_score()
        # Add Choir alongside Guitar: non-overlapping short pop-in fails both Anti-Pop-In and Fusion!
        choir_trk = {
            "name": "Choir",
            "source_wav": "exports/stems/vino_tinto/Vocals.wav",
            "gain_db": -1.0,
            "pan": 0.0,
            "placements": [
                {
                    "at_bar": 6.5,
                    "source_start_secs": 1.0,
                    "duration_secs": 1.6,
                    "pitch_semitones": 0.0,
                    "gain_db": 0.0,
                    "fade_in_secs": 0.12,
                    "fade_out_secs": 0.25,
                }
            ],
        }
        sc["stem_tracks"].append(choir_trk)
        # Guitar currently spans bars 0..~3.97 -> zero overlap with bar 6.5 and Choir is 1.6s (< 4.0s)
        errors = lint_score(sc, self.repo, stage="hook", check_chroma=False)
        joined = "\n".join(errors)
        self.assertIn("Anti-Pop-In Law", joined)
        self.assertIn("True Multi-Stem Fusion Law", joined)

        # Now stack Choir >= 4.0s starting at bar 0 alongside Guitar + 7 instrumental pitched tracks ->
        # Choir overlay does NOT eat instrumental slots and passes!
        choir_trk["placements"][0]["at_bar"] = 0.0
        choir_trk["placements"][0]["duration_secs"] = 6.8
        for idx in range(3):
            extra = copy.deepcopy(sc["midi_tracks"][2])
            extra["name"] = f"Extra Inst {idx}"
            extra["preset"] = "sfz_strings"
            sc["midi_tracks"].append(extra)
        self.assertEqual(lint_score(sc, self.repo, stage="hook", check_chroma=True), [])

        # Dropping Guitar + all melodic tracks under Choir leaving only Drums+Bass (<3 inst tracks) fails Vocals-Over-Full-Band!
        sc["midi_tracks"] = sc["midi_tracks"][:2]
        sc["stem_tracks"] = [choir_trk]
        errors_sparse = lint_score(sc, self.repo, stage="hook", check_chroma=False)
        self.assertTrue(any("Vocals-Over-Full-Band Law" in e for e in errors_sparse), errors_sparse)

    def test_all_presets_and_vocals_allowed_with_require_stem(self) -> None:
        sc = _valid_hook_score()
        sc["midi_tracks"][2]["preset"] = "sfz_piano"
        sc["midi_tracks"][3]["preset"] = "lead_pluck"
        sc["midi_tracks"][1]["preset"] = "drum_kick"
        sc["stem_tracks"][0]["source_wav"] = "exports/stems/vino_tinto/Vocals.wav"
        # Passes without vino_tinto ban, and fails only when --require-stem requires blooming_villain
        self.assertEqual(lint_score(sc, self.repo, stage="hook", check_chroma=True), [])
        errors_req = lint_score(sc, self.repo, stage="hook", require_stem="blooming_villain", check_chroma=False)
        self.assertEqual(len(errors_req), 1)
        self.assertIn("blooming_villain", errors_req[0])

    def test_mono_bass_and_robotic_drums_rejected(self) -> None:
        sc = _valid_pocket_score()
        sc["midi_tracks"][0]["notes"] = [
            {"step": 0, "pitch": 40, "duration_steps": 8.0, "velocity": 100},
            {"step": 4, "pitch": 40, "duration_steps": 8.0, "velocity": 100},
            {"step": 16, "pitch": 40, "duration_steps": 4.0, "velocity": 100},
            {"step": 32, "pitch": 40, "duration_steps": 4.0, "velocity": 100},
        ]
        sc["midi_tracks"][1]["notes"] = [
            {"step": b * 16 + s, "pitch": 36, "duration_steps": 0.5, "velocity": 100}
            for b in range(4)
            for s in (0, 4, 8, 12)
        ]
        errors = lint_score(sc, self.repo, stage="pocket", check_chroma=False)
        joined = "\n".join(errors)
        self.assertIn("Mono Bass Law", joined)
        self.assertIn("Drum Pocket Law", joined)
        self.assertIn("Drum Syncopation Law", joined)

    def test_solo_popin_and_full_mode_limits(self) -> None:
        sc = _valid_hook_score()
        sc["stem_tracks"][0]["placements"][0]["at_bar"] = 10.0
        sc["stem_tracks"][0]["placements"][0]["fade_in_secs"] = 0.01
        errors = lint_score(sc, self.repo, stage="hook", check_chroma=False)
        self.assertTrue(any("Stacked Layering Law" in e for e in errors), errors)

        full = _valid_hook_score()
        full["sketch_mode"] = False
        full["bars"] = 52
        full["bpm"] = 100.0
        errors_full = lint_score(full, self.repo, stage="full", check_chroma=False)
        self.assertTrue(any("under 2:00" in e for e in errors_full), errors_full)

    def test_chroma_minor2nd_clash_rejected(self) -> None:
        sc = _valid_hook_score()
        sc["stem_tracks"][0]["source_wav"] = "exports/stems/blooming_villain/Other.wav"
        errors = lint_score(sc, self.repo, stage="hook", check_chroma=True)
        self.assertTrue(any("Harmonic Chroma Clash" in e for e in errors), errors)


if __name__ == "__main__":
    unittest.main()
