"""Offline tests for protected ranges and nondestructive phrase editing."""
import unittest
from pathlib import Path
import tempfile
import numpy as np
import soundfile as sf
import brain


class TestTake(unittest.TestCase):
    def test_automation_targets_only_requested_lane(self):
        lanes = {str(i): np.ones((44100, 2), dtype="float32") for i in range(6)}
        edit = dict(track=6, at=.1, seconds=.4, db=-6, source=None)
        brain.automate(lanes, [edit], 44100)
        self.assertAlmostEqual(lanes["5"][10000, 0], 10**(-6/20), places=6)
        np.testing.assert_array_equal(lanes["0"], 1)
        np.testing.assert_array_equal(lanes["5"][22050:], 1)
        for invalid in [dict(track=7), dict(track=0), dict(source=1), dict(db=float("nan"))]:
            with self.assertRaises(ValueError):
                brain.automate(lanes, [dict(edit, **invalid)], 44100)

    def test_shared_chroma_tracks_transposition(self):
        from recompose import compatibility
        maps = [dict(beats=[0, .5], chroma=[np.eye(12)[i].tolist()]) for i in range(3)]
        cuts = [dict(name=str(i), bank=i, start=0, end=.5, source=0,
                     stem="Other", shift=-i) for i in range(3)]
        rows = compatibility(cuts, maps, 120)
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(r[-1] == 1 for r in rows))

    def test_edit_original_and_preserve_range(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            src = root / "original.wav"
            samples = np.full((44100, 2), .125, np.float32)
            samples[:4410] = .375
            sf.write(src, samples, 44100, subtype="FLOAT")
            job = dict(paths=[src], names=["Test"], mix=[[0, False, False]],
                       parent="session-0", range=[.15, .9],
                       notes=[dict(decision="Keep", **{"from": .3, "to": .5})],
                       score=dict(edits=[
                           dict(track=1, at=0, seconds=1, source=None, db=-60),
                           dict(track=1, at=.6, seconds=.1, source=0, db=0),
                       ]))
            result = brain.render(job, root)
            data, _ = sf.read(result[0])
            np.testing.assert_array_equal(data[:6000], samples[:6000])
            np.testing.assert_array_equal(data[13230:22050], samples[13230:22050])
            np.testing.assert_array_equal(data[40000:], samples[40000:])
            self.assertEqual(data[10500, 0], 0)
            self.assertEqual(data[28000, 0], .375)
            np.testing.assert_array_equal(sf.read(src)[0], samples)


if __name__ == "__main__":
    unittest.main()
