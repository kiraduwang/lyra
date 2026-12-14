"""Offline unit tests for the studio stem_cleaner engine."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf

from stem_cleaner import clean_stem_audio, clean_stem_dir, infer_stem_role


class TestStemCleaner(unittest.TestCase):
    def test_infer_stem_role(self) -> None:
        self.assertEqual(infer_stem_role("Guitar.wav"), "guitar")
        self.assertEqual(infer_stem_role("Vocals.wav"), "vocals")
        self.assertEqual(infer_stem_role("Bass.wav"), "bass")
        self.assertEqual(infer_stem_role("Drums.wav"), "drums")
        self.assertEqual(infer_stem_role("Piano.wav"), "piano")
        self.assertEqual(infer_stem_role("Other.wav"), "other")

    def test_bleed_floor_suppression_and_guitar_clean(self) -> None:
        sr = 44100
        t = np.arange(sr * 2, dtype=np.float32) / sr
        # First second: loud real guitar (330 Hz + 660 Hz); second second: very quiet -55 dBFS demucs bleed
        loud = 0.25 * np.sin(2.0 * np.pi * 330.0 * t[:sr])
        bleed = 0.0015 * np.sin(2.0 * np.pi * 110.0 * t[sr:])
        sig = np.concatenate((loud, bleed))
        stereo = np.column_stack((sig, sig)).astype(np.float32)

        cleaned = clean_stem_audio(stereo, sr=sr, role="guitar")
        self.assertEqual(cleaned.dtype, np.float32)
        self.assertEqual(cleaned.shape, stereo.shape)
        self.assertTrue(np.isfinite(cleaned).all())
        self.assertLessEqual(float(np.max(np.abs(cleaned))), 0.96 + 1e-6)

        rms_loud = float(np.sqrt(np.mean(cleaned[:sr] ** 2)))
        rms_bleed_after = float(np.sqrt(np.mean(cleaned[sr + sr // 2 :] ** 2)))
        rms_bleed_before = float(np.sqrt(np.mean(stereo[sr + sr // 2 :] ** 2)))
        self.assertGreater(rms_loud, 0.10)
        self.assertLess(rms_bleed_after, rms_bleed_before * 0.45)

    def test_bass_strict_mono_below_140hz_and_clean_dir(self) -> None:
        sr = 44100
        t = np.arange(sr * 2, dtype=np.float32) / sr
        sub_l = 0.35 * np.sin(2.0 * np.pi * 65.0 * t)
        sub_r = -0.35 * np.sin(2.0 * np.pi * 65.0 * t)  # Out-of-phase sub that needs mono collapse!
        bass_stereo = np.column_stack((sub_l, sub_r)).astype(np.float32)

        cleaned_bass = clean_stem_audio(bass_stereo, sr=sr, role="bass")
        # Opposite-phase sub should largely cancel cleanly into pure mono side=0
        side_energy = float(np.mean(np.square(cleaned_bass[sr // 4 :, 0] - cleaned_bass[sr // 4 :, 1])))
        self.assertLess(side_energy, 1e-4)

        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            sf.write(d / "Guitar.wav", np.column_stack((0.2 * np.sin(2.0 * np.pi * 330.0 * t),) * 2), sr)
            # Silent Piano stem below -70 dBFS should be skipped cleanly
            sf.write(d / "Piano.wav", np.zeros((sr, 2), dtype=np.float32), sr)
            out = clean_stem_dir(d)
            self.assertEqual([p.name for p in out], ["Guitar.wav"])
            self.assertTrue((d / "cleaned" / "Guitar.wav").is_file())
            self.assertFalse((d / "cleaned" / "Piano.wav").is_file())


if __name__ == "__main__":
    unittest.main()
