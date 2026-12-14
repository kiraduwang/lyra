"""Offline unit tests for ACE-Music-V1-Flash native engine wrapper."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf

from ace_engine import build_ace_command, register_session_pack


class TestAceEngine(unittest.TestCase):
    def test_build_ace_music_resolves_paths_and_lyrics(self) -> None:
        cli = Path("/fake/audiocpp_cli.exe")
        mdl = Path("/fake/ace.gguf")
        out = Path("relative/out.wav")
        cmd = build_ace_command(
            caption="Heavy dark boss anthem, 148 BPM, D minor",
            out_wav=out,
            duration_secs=45.0,
            lyrics="[Chorus]\nDies irae",
            seed=99,
            threads=10,
            cli_path=cli,
            model_path=mdl,
        )
        self.assertEqual(cmd[0], str(cli.resolve()))
        self.assertEqual(cmd[cmd.index("--family") + 1], "ace_music")
        self.assertEqual(cmd[cmd.index("--threads") + 1], "10")
        self.assertEqual(cmd[cmd.index("--out") + 1], str(out.resolve()))
        self.assertEqual(cmd[cmd.index("--lyrics") + 1], "[Chorus]\nDies irae")
        self.assertEqual(cmd[cmd.index("--duration-seconds") + 1], "45.00")
        self.assertNotIn("--style-ref", cmd)

    def test_ace_step_includes_repaint_flags(self) -> None:
        cmd = build_ace_command(
            caption="Repaint hook",
            out_wav=Path("/fake/out.wav"),
            duration_secs=8.0,
            family="ace_step",
            source_audio=Path("/fake/src.wav"),
            style_ref=Path("/fake/ref.wav"),
            repaint_start=12.0,
            repaint_end=24.0,
            repaint_strength=0.65,
            use_request_duration_opt=True,
            cli_path=Path("/fake/cli.exe"),
            model_path=Path("/fake/m.gguf"),
        )
        self.assertIn("--request-option", cmd)
        self.assertEqual(cmd[cmd.index("--request-option") + 1], "duration_sec=8.00")
        self.assertIn("--repaint-start", cmd)
        self.assertIn("--repaint-end", cmd)
        self.assertIn("--repaint-strength", cmd)
        self.assertIn("--style-ref", cmd)

    def test_register_session_pack_writes_meta_and_upserts_catalog(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            stems_src = d / "src_stems"
            (stems_src / "cleaned").mkdir(parents=True)
            t = np.arange(44100 * 8, dtype=np.float32) / 44100.0
            tone = np.column_stack((np.sin(2.0 * np.pi * 220.0 * t), np.sin(2.0 * np.pi * 220.0 * t))) * 0.25
            for n in ("Vocals", "Guitar", "Bass", "Drums", "Piano", "Other"):
                sf.write(stems_src / f"{n}.wav", tone, 44100, subtype="FLOAT")
                sf.write(stems_src / "cleaned" / f"{n}.wav", tone, 44100, subtype="FLOAT")

            root_stems = d / "exports_stems"
            root_stems.mkdir()
            (root_stems / "catalog.json").write_text(json.dumps([{"slug": "existing_pack"}]), encoding="utf-8")

            pack_dir = register_session_pack(
                stems_src,
                pack_slug="rex_mundi_session",
                title="REX MUNDI",
                key="D minor",
                bpm=136.0,
                theory={"key": "D minor", "detected_bpm": 136.0},
                stems_root=root_stems,
            )
            self.assertTrue((pack_dir / "meta.json").is_file())
            self.assertTrue((pack_dir / "cleaned" / "Vocals.wav").is_file())
            cat = json.loads((root_stems / "catalog.json").read_text(encoding="utf-8"))
            slugs = [c["slug"] for c in cat]
            self.assertIn("existing_pack", slugs)
            self.assertIn("rex_mundi_session", slugs)


if __name__ == "__main__":
    unittest.main()
