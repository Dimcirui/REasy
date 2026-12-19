"""Wilds per-pixel particle lighting. Supply a known irradiance and read the filtered atlas."""
from __future__ import annotations

import json
import tempfile
import unittest

import numpy as np
from stock import Stock
from file_handlers.efx.codec import write_effect
from file_handlers.mesh.scene_effect_atlas import TILE, divisions, rectangle
from tools.efx_mcp.scene import inputs


def edit(**values):
    return dict(edits=[dict(item="ShaderSettings", values=values)])


def samples(row):
    return {s["emitter"]: s for s in row["samples"][-1]["particle_lighting"] if s["family"] == "atlas"}


class ParticleAtlasTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.s = cls.stock.session

    def test_tiles(self):
        self.assertIsNone(rectangle(0xffffffff, 8))
        for count in (1, 20, 48, 110, 65535):
            div = divisions(count)
            occupied = np.zeros((div * TILE,) * 2, np.uint8)
            for level in range(4):
                for i in range(div * div if level == 3 else 3 * div * div // 4):
                    x, y, w, h = rectangle(level << 30 | 0x3ff0000 | i, div)
                    self.assertEqual((w, h), (TILE >> level,) * 2)
                    self.assertLessEqual(max(x + w, y + h), div * TILE)
                    occupied[y:y + h, x:x + w] += 1
            self.assertTrue(np.all(occupied == 1))
        for v, scene in ((5571972, dict(particle_atlas=1)), (1, dict(particle_atlas=True))):
            with self.assertRaisesRegex(ValueError, "particle_atlas"):
                inputs(v, scene)

    def compare(self, stem, index, only, scene, variants):
        raw = self.stock.load(self.stock.named(stem))
        with tempfile.TemporaryDirectory() as folder:
            r = self.s.compare("x", index, [4, 7], variants, out=folder, scene=dict(ground=None, stable_slots=True,
                                                                                  **scene),
                               render=dict(width=480, height=270, yaw=5, pitch=-20, only=only, lighting_samples=4))
            json.dumps(r, allow_nan=False)
        for row in [r["base"], r["repeat"], *r["variants"]]:
            self.assertFalse(row["not_drawn"])
        for q in r["repeat"]["samples"]:
            self.assertEqual(q["pixels"]["changed"], 0)
        self.assertEqual(write_effect(self.s.documents["x"].document.effect), raw)
        return r

    def test_isolation(self):
        r = self.compare("11_hit_accurate_000", 4, [4, 11, 12], dict(indirect=dict(volume=[10., 0., 0.])),
                         [edit(lightingGrayscaleRatio=0.), edit(particleDirectLightingCoef=0.,
                                                                particleIndirectLightingCoef=0.),
                          edit(enableLighting=0), dict(scene=dict(particle_atlas=False))])
        a = samples(r["base"])
        self.assertEqual(set(a), {4, 11, 12})
        self.assertEqual(len({tuple(s["rect"]) for row in a.values() for s in row["records"]}), 12)
        colour, dark, no_light, disabled = map(samples, r["variants"])
        self.assertTrue(np.allclose(a[4]["records"][0]["center"], [3.08] * 3, atol=.02))
        self.assertTrue(np.allclose(colour[4]["records"][0]["center"], [10.95, .95, .95], atol=.02))
        self.assertLess(max(dark[4]["records"][0]["peak"]), .001)
        self.assertNotIn(4, no_light)
        self.assertFalse(disabled)
        for sibling in (11, 12):
            for variant in (colour, dark, no_light):
                self.assertEqual(a[sibling]["records"][0]["center"], variant[sibling]["records"][0]["center"])
        for v in r["variants"]:
            self.assertGreater(v["samples"][-1]["pixels"]["outside_repeat"], 100)

    def test_polygon_lamp(self):
        r = self.compare("11_em0100_51_621", 10, [10, 12], dict(lights=True),
                         [dict(scene=dict(lights=False)), edit(particleDirectLightingCoef=0.,
                                                              particleIndirectLightingCoef=1.)])
        rec = samples(r["base"])[10]["records"][0]
        self.assertGreater(rec["center"][2], rec["center"][0] * 2)
        self.assertLess(max(samples(r["variants"][0])[10]["records"][0]["center"]), 1.)
        self.assertLess(max(samples(r["variants"][1])[10]["records"][0]["center"]), .001)
        self.assertGreater(r["variants"][0]["samples"][-1]["pixels"]["outside_repeat"], 100)


if __name__ == "__main__":
    unittest.main()
