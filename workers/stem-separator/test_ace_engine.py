"""Offline unit tests for ACE-Music-V1-Flash native engine wrapper."""
from __future__ import annotations

import unittest
from pathlib import Path

from ace_engine import build_ace_command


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


if __name__ == "__main__":
    unittest.main()
