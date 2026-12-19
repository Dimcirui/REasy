"""Verify the Wilds lighting compute passes independently of the material and tonemapper."""
from __future__ import annotations

import json
import math
import tempfile
import unittest

from stock import Stock
from file_handlers.efx.codec import write_effect


class ParticleLightingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.s = cls.stock.session

    def test_probe_limit(self):
        self.stock.load(self.stock.named("11_em0046_00_561"))
        with tempfile.TemporaryDirectory() as folder:
            for limit in (-1, 33, True, 2.5):
                with self.assertRaisesRegex(ValueError, "lighting_samples"):
                    self.s.render("x", [0], folder, lighting_samples=limit)

    def test_compute(self):
        for stem, lamp, index, family in (("11_em0046_00_561", 3, 11, "cpu"),
                                         ("11_em0046_00_132", 3, 7, "gpu"),
                                         ("11_gm651_000_03", 1, 11, "gpu"),
                                         ("11_em0100_51_010", 1, 5, "gpu_ribbon"),
                                         ("11_em0002_50_110", 13, 17, "gpu_mesh")):
            with self.subTest(stem=stem), tempfile.TemporaryDirectory() as folder:
                raw = self.stock.load(self.stock.named(stem))
                result = self.s.compare("x", index, [4, 7], [dict(scene=dict(light_scale=0.))],
                                        scene=dict(stable_slots=True, lights=True, ground=None), out=folder,
                                        render=dict(width=480, height=270, yaw=5, pitch=-20,
                                                    only=[lamp, index], lighting_samples=2))
                json.dumps(result, allow_nan=False)
                self.assertFalse(result["base"]["not_drawn"])
                current = result["base"]["samples"][-1]
                repeat = result["repeat"]["samples"][-1]
                off = result["variants"][0]["samples"][-1]
                self.assertEqual(current["particle_lighting"], repeat["particle_lighting"])
                self.assertEqual(repeat["pixels"]["changed"], 0)
                draw, = current["particle_lighting"]
                self.assertEqual((draw["family"], draw["emitter"]), (family, index))
                self.assertEqual(len(draw["records"]), min(2, draw["count"]))
                key = "diffuse_start" if family == "gpu_ribbon" else "diffuse"
                colour = draw["records"][0][key]
                self.assertTrue(all(math.isfinite(c) for c in colour))
                self.assertGreater(max(colour), 1.)
                self.assertIn("particle_lighting[0].records[0]." + key, off["changes"])
                if family in ("gpu", "gpu_ribbon"):
                    self.assertGreater(off["pixels"]["outside_repeat"], 50)
                if family == "gpu_ribbon":
                    self.assertIn("diffuse_end", draw["records"][0])
                self.assertEqual(write_effect(self.s.documents["x"].document.effect), raw)


if __name__ == "__main__":
    unittest.main()
