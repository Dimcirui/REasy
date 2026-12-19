"""Wilds DPGI overrides, from scene parsing to compute readback and pixels."""
from __future__ import annotations

import json
import struct
import tempfile
import unittest

from stock import Stock
from file_handlers.efx.codec import write_effect
from file_handlers.mesh.scene_indirect import Indirect
from tools.efx_mcp.scene import inputs

VOLUME = dict(min=[-1, -1, -1], max=[1, 1, 1],
              corners=[[10 * ((i >> axis) & 1) for axis in range(3)] for i in range(8)])
TRANS = ["DPGITransCB", "DPGITransGIDSRV"]


class IndirectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.s = cls.stock.session

    def test_fields(self):
        value = dict(diffuse=[5, 6, 7], specular=[0, 1, 2], volume=VOLUME, scale=.25)
        setup, description = inputs(5571972, dict(indirect=value))
        self.assertEqual(description["indirect"], value)
        data = setup["indirect"]
        self.assertEqual(Indirect.parse(data.describe()), data)
        self.assertEqual(struct.unpack_from("<4I3fI5f", data.volume_block(), 128),
                         (1, 1, 1, 1, 2, 2, 2, 1, 2, 2, 2, 2, .25))
        for bad in ({}, 1, dict(wrong=1), dict(specular=[0, -1, 1]), dict(volume=[65505] * 3),
                    dict(diffuse=[1, True, 0]), dict(volume=[0, 1]), dict(volume=[0, 0, float("nan")]),
                    dict(scale=1.), dict(volume=VOLUME | dict(max=[-2] * 3)),
                    dict(volume=VOLUME | dict(corners=[[0, 0, 0]])), dict(volume={}, scale=.5)):
            with self.assertRaisesRegex(ValueError, "indirect"):
                inputs(5571972, dict(indirect=bad))
        with self.assertRaisesRegex(ValueError, "Wilds"):
            inputs(0, dict(indirect=value))
        self.assertIsNone(inputs(5571972, dict(indirect=None))[0]["indirect"])

    def test_volume(self):
        for stem, index, key in (("11_em0046_00_561", 11, "diffuse"),
                                 ("11_em0046_00_132", 7, "diffuse"),
                                 ("11_em0100_51_010", 5, "diffuse_start")):
            with self.subTest(stem=stem), tempfile.TemporaryDirectory() as out:
                raw = self.stock.load(self.stock.named(stem))
                variants = [dict(scene=dict(indirect=dict(volume=[10., 0., 0.], scale=.5)))]
                if index == 11:
                    variants.append(dict(scene=dict(indirect=dict(volume=VOLUME))))
                r = self.s.compare("x", index, [7], variants, scene=dict(stable_slots=True, ground=None), out=out,
                                   render=dict(width=480, height=270, yaw=5, pitch=-20, lighting_samples=2))
                json.dumps(r, allow_nan=False)
                self.assertNotIn("prepared_indirect", r["base"])
                self.assertEqual(r["repeat"]["samples"][0]["pixels"]["changed"], 0)
                row = r["variants"][0]
                self.assertEqual(row["prepared_indirect"], TRANS)
                self.assertFalse(row["not_drawn"])
                initial, colour = [v["samples"][0]["particle_lighting"][0]["records"] for v in (r["base"], row)]
                self.assertEqual(len(initial), 2)
                for old, new in zip(initial, colour):
                    for channel, add in enumerate((5., 0., 0.)):
                        self.assertAlmostEqual(new[key][channel] - old[key][channel], add, places=4)
                if index == 11:
                    gradient = r["variants"][1]["samples"][0]["particle_lighting"][0]["records"]
                    for before, after in zip(initial, gradient):
                        for i, x in enumerate(before["position"]):
                            self.assertAlmostEqual(after[key][i] - before[key][i],
                                                   min(10., max(0., (x + 1.) * 5.)), delta=.05)
                else:
                    self.assertGreater(row["samples"][0]["pixels"]["outside_repeat"], 100)
                self.assertEqual(write_effect(self.s.documents["x"].document.effect), raw)

    def test_materials(self):
        for stem, index, at, suffix in (("11_em0046_00_200", 4, 9, "2"),
                                        ("11_em0159_00_306", 20, 37, "3"),
                                        ("11_em0157_00_100", 3, 15, None)):
            with self.subTest(stem=stem), tempfile.TemporaryDirectory() as out:
                self.stock.load(self.stock.named(stem))
                if suffix == "2":
                    self.s.set("x", "emitters", index, "TypeRibbonLengthMaterial",
                               {"material.enableDrawInGBuffer": 0})
                options = ("specular", "diffuse") if suffix else ("volume",)
                variants = [dict(scene={"indirect": {k: [20., 0., 0.]}}) for k in options]
                r = self.s.compare("x", index, [at], variants, scene=dict(stable_slots=True, ground=None),
                                   out=out, render=dict(width=480, height=270, yaw=20, pitch=-30))
                self.assertEqual(r["repeat"]["samples"][0]["pixels"]["changed"], 0)
                for variant in r["variants"]:
                    self.assertFalse(variant["not_drawn"])
                    self.assertEqual(variant["prepared_indirect"], TRANS if not suffix else
                                     ["DPGIForwardCB", "DPGIGIDSRV" + suffix, "DPGIGISSRV" + suffix])
                    self.assertGreater(variant["samples"][0]["pixels"]["outside_repeat"], 10)


if __name__ == "__main__":
    unittest.main()
