"""Validate depth-only collision faces against three different Wilds shader paths."""
from __future__ import annotations

import tempfile
import unittest

import numpy as np

from stock import Stock


def wall(z, right=8):
    # Opposite winding on purpose. Both halves must occlude.
    a, b, c, d = [-8, -8, z], [right, -8, z], [right, 8, z], [-8, 8, z]
    return [[a, b, c], [d, c, a]]


class TriangleDepthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.s = cls.stock.session

    def compare(self, stem, i, frames, radial=False):
        self.stock.load(self.stock.named(stem))
        with tempfile.TemporaryDirectory() as out:
            r = self.s.compare("x", i, frames, [dict(scene=dict(triangles=wall(3))),
                                                dict(scene=dict(enemy_triangles=wall(3, 0))),
                                                dict(scene=dict(triangles=wall(-4)))], out=out,
                               scene=dict(stable_slots=True, radial_blur=radial, ground=None),
                               render=dict(width=640, height=360, only=[i], yaw=0, pitch=0, position=[0, 0, 7],
                                           vertex_samples=8, triangle_depth=True, checkerboard=radial,
                                           background=[80, 80, 80]))
            for row in (r["base"], r["repeat"], *r["variants"]):
                self.assertFalse(row["not_drawn"])
                for q in row["samples"]:
                    self.assertFalse(q["image"]["failures"])
            for q in r["repeat"]["samples"]:
                self.assertEqual(q["pixels"]["changed"], 0)
                self.assertFalse(q["changes"])
            return [q["samples"] for q in [r["base"], *r["variants"]]]

    def test_occlusion(self):
        rows = self.compare("11_em0100_51_103", 5, [1, 8])
        for i, (base, full, half, behind) in enumerate(zip(*rows)):
            self.assertEqual(behind["pixels"]["changed"], 0)
            self.assertFalse(behind["changes"])
            self.assertEqual(full["image"]["pixels"]["pixels_off_border"], 0)
            a, b, c = (row["vertex_output"][0] for row in (base, full, half))
            self.assertEqual([r["positive_w"] for r in (a, b, c)], [18, 0, 18])
            fraction = (14 if not i else 12) / 25
            self.assertAlmostEqual(c["alpha_range"][1] / a["alpha_range"][1], fraction, 5)

            def span(draw):
                return np.ptp([r["values"]["SV_Position0"][:2] for r in draw["records"]], axis=0)

            np.testing.assert_allclose(span(c) / span(a), .2 + .8 * fraction, rtol=1e-5)

    def test_pixel_only(self):
        (base,), (full,), (half,), (behind,) = self.compare("11_hit_blow_000", 7, [8])
        self.assertEqual(behind["pixels"]["changed"], 0)
        for r in (full, half, behind):
            self.assertEqual(base["vertex_output"], r["vertex_output"])
        self.assertGreater(half["pixels"]["changed"], 0)
        self.assertLess(half["pixels"]["changed"], full["pixels"]["changed"])
        self.assertEqual(full["image"]["pixels"]["pixels_off_border"], 0)

    def test_compute(self):
        (base,), (full,), (half,), (behind,) = self.compare("11_em5001_10_000", 6, [1], radial=True)
        self.assertEqual([q["image"]["radial_blur"]["compute_alpha"] for q in (base, full, half, behind)],
                         [1., 0., 1., 1.])
        self.assertGreater(full["pixels"]["changed"], 10000)
        self.assertEqual(behind["pixels"]["changed"], 0)

    def test_option(self):
        self.stock.load(self.stock.named("11_hit_blow_000"))
        with tempfile.TemporaryDirectory() as out:
            with self.assertRaises(ValueError):
                self.s.render("x", [3], out, triangle_depth=1)
            for on in (False, True, False):
                r = self.s.render("x", [3], out, only=[7], size=(480, 270), scene=dict(triangles=wall(3)),
                                  position=[0, 0, 7], pitch=0, yaw=0, triangle_depth=on)
                self.assertEqual(r["scene"].get("depth_faces", 0), 2 if on else 0)
                self.assertEqual(r["images"][0]["pixels"]["pixels_off_border"] == 0, on)


if __name__ == "__main__":
    unittest.main()
