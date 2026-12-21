"""Stage camera and marker inputs from emitter shape samples."""
from types import SimpleNamespace
import unittest

import numpy as np

from file_handlers.efx.motion.capture import locus
from file_handlers.efx.playback.emitter import preview_ranges


class LocusTests(unittest.TestCase):
    def test_preview_ranges_preserve_source_and_valid_components(self):
        shape = {"rangeX.s": float("nan"), "rangeX.r": 2.34575, "rangeZ.s": float("inf")}
        inputs = {"EmitterShape3D": shape}
        preview, note = preview_ranges(inputs)
        self.assertTrue(np.isnan(shape["rangeX.s"]))
        self.assertTrue(np.isinf(shape["rangeZ.s"]))
        self.assertEqual(preview["EmitterShape3D"], {"rangeX.s": 0., "rangeX.r": 2.34575, "rangeZ.s": 0.})
        self.assertIn("rangeX.s, rangeZ.s", note)
        self.assertIs(preview_ranges(preview)[0], preview)
        self.assertEqual(preview_ranges({}), ({}, None))

    def capture(self, rows):
        raw = None if rows is None else np.asarray(rows, np.float32).tobytes()
        engine = SimpleNamespace(locus=lambda *args: raw)
        return locus(SimpleNamespace(engine=engine, keys=["shape"], seeds=SimpleNamespace(seed=0, state=0),
                                     rules={"locus": {"step": "shape", "count": 4}}))

    def test_invalid_samples_do_not_change_finite_bounds(self):
        expected = [[1, 2, 3], [4, 5, 6]]
        samples = [expected[0], [0, np.inf, 9], [np.nan, 0, 0], expected[1]]
        np.testing.assert_array_equal(self.capture(samples), expected)
        np.testing.assert_array_equal(self.capture(expected), expected)

    def test_empty_shape_uses_local_origin(self):
        for rows in (None, [], [[np.nan] * 3], [[0, -np.inf, 1]]):
            points = self.capture(rows)
            self.assertEqual(points.dtype, np.float32)
            np.testing.assert_array_equal(points, [[0, 0, 0]])


if __name__ == "__main__":
    unittest.main()
