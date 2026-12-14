"""Offline unit tests for Colab L4 ACE-Step 1.5 REST client (zero network/GPU required)."""
from __future__ import annotations

import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import colab_ace_client as cac


class TestColabAceClient(unittest.TestCase):
    def test_build_lego_payload_encodes_skeleton_and_instruction(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            skel = Path(td) / "skeleton.wav"
            skel.write_bytes(b"RIFFdemo_audio_bytes")
            payload = cac.build_task_payload(
                "lego",
                caption="tight acoustic rock drum kit, punchy snare on 2 and 4",
                bpm=152.0,
                keyscale="D minor",
                src_audio=skel,
                lego_track="drums",
            )
            self.assertEqual(payload["task_type"], "lego")
            self.assertEqual(payload["track_name"], "drums")
            self.assertIn("Generate the drums track", payload["instruction"])
            self.assertEqual(base64.b64decode(payload["src_audio_b64"]), b"RIFFdemo_audio_bytes")

    def test_build_repaint_and_cover_payloads_validate_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            skel = Path(td) / "mix.wav"
            skel.write_bytes(b"RIFFmix")
            cov = cac.build_task_payload("cover", caption="orchestral rock", src_audio=skel, audio_cover_strength=0.8)
            self.assertEqual(cov["audio_cover_strength"], 0.8)
            rep = cac.build_task_payload("repaint", caption="clean transition", src_audio=skel, repainting_start=10.0, repainting_end=18.0)
            self.assertEqual(rep["chunk_mask_mode"], "explicit")
            self.assertEqual(rep["repainting_start"], 10.0)

        with self.assertRaises(ValueError):
            cac.build_task_payload("lego", caption="drums", lego_track="drums", src_audio=None)
        with self.assertRaises(ValueError):
            cac.build_task_payload("lego", caption="bad", lego_track="kazoo_3000", src_audio=Path(__file__))

    def test_run_ace_task_writes_wav_from_json_b64(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_wav = Path(td) / "drums_lego.wav"
            fake_wav = b"RIFFfake_rendered_wav"
            fake_resp = json.dumps({"audio_b64": base64.b64encode(fake_wav).decode("ascii")}).encode("utf-8")
            with mock.patch.object(cac, "_http_json", return_value=(200, fake_resp, {"Content-Type": "application/json"})):
                res = cac.run_ace_task(
                    out_wav=out_wav,
                    payload={"task_type": "text2music", "caption": "test"},
                    base_url="http://127.0.0.1:8001",
                )
            self.assertTrue(out_wav.is_file())
            self.assertEqual(out_wav.read_bytes(), fake_wav)
            self.assertEqual(res["bytes"], len(fake_wav))

    def test_hybrid_daw_colab_lego_backend_wiring_offline(self) -> None:
        import sys
        import numpy as np
        import soundfile as sf

        scripts_dir = str(Path(__file__).resolve().parents[2] / "scripts")
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        import lyra_hybrid_daw as lhd

        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            sr = 44100
            tone = np.full((sr // 2, 2), 0.2, dtype=np.float32)
            skel = work / "ripped_skeleton.wav"
            sf.write(str(skel), tone, sr, subtype="FLOAT")

            def _fake_lego(src_skeleton_wav, lego_track, caption, out_wav, **kwargs):
                sf.write(str(out_wav), tone * 0.5, sr, subtype="FLOAT")
                return {"wav": str(out_wav), "task_type": "lego", "track": lego_track}

            with mock.patch.object(lhd.colab_ace_client, "generate_lego_stem", side_effect=_fake_lego) as m_lego:
                raw_wav, stem_files, info = lhd._run_colab_lego_backend(
                    skeleton_wav=skel,
                    work_dir=work,
                    caption="opera rock",
                    bpm=152.0,
                    key="D minor",
                    base_seed=42,
                    lego_tracks=["drums", "bass"],
                    ace_url="http://127.0.0.1:8001",
                )
            self.assertEqual(m_lego.call_count, 2)
            self.assertTrue(raw_wav.is_file())
            self.assertEqual(set(stem_files.keys()), {"Drums", "Bass"})
            self.assertEqual(info["backend"], "colab-lego")

    def test_security_bearer_token_and_https_enforcement(self) -> None:
        with self.assertRaises(ValueError):
            cac.get_ace_url("http://example.trycloudflare.com")
        self.assertEqual(cac.get_ace_url("https://demo.trycloudflare.com/"), "https://demo.trycloudflare.com")
        self.assertEqual(cac.get_ace_url("http://127.0.0.1:8001/"), "http://127.0.0.1:8001")

        with tempfile.TemporaryDirectory() as td:
            out_wav = Path(td) / "auth.wav"
            fake_wav = b"RIFFsecure"
            with mock.patch.object(
                cac, "_http_json", return_value=(200, fake_wav, {"Content-Type": "audio/wav"})
            ) as m_http:
                cac.run_ace_task(
                    out_wav=out_wav,
                    payload={"task_type": "text2music", "caption": "test"},
                    base_url="https://demo.trycloudflare.com",
                    api_token="test-secret-token",
                )
            sent_headers = m_http.call_args.kwargs.get("headers") or {}
            self.assertEqual(sent_headers.get("Authorization"), "Bearer test-secret-token")


if __name__ == "__main__":
    unittest.main()
