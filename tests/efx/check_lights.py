"""Wilds point light previews, shader bindings and locked-camera comparisons with stock effects."""
from __future__ import annotations

from dataclasses import replace
import json
import math
import struct
import tempfile
from types import SimpleNamespace
import unittest

import numpy as np

from stock import Stock, VERSION
from file_handlers.efx.codec import write_effect
from file_handlers.efx.motion.point_lights import PointLight
from file_handlers.mesh.scene_effect_lights import pack, PointLights
from tools.efx_mcp.scene import inputs


class LightTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.session = cls.stock.session

    def load(self, name="11_hit_elem_dragon"):
        return self.stock.load(self.stock.named(name))

    def test_options(self):
        self.assertIsNone(inputs(VERSION, {})[0]["light_scale"])
        for scene in ({"lights": 1}, {"lights": True, "light_scale": -1}, {"light_scale": 1}):
            with self.assertRaises(ValueError):
                inputs(VERSION, scene)
        with self.assertRaises(ValueError):
            inputs(5965310, {"lights": True})

    def test_data(self):
        p = PointLight(3, 6, 0, (2., 4., -7.), (1., .5, .1), 10., .5, 0., .1, 4., 2., "Linear", .2, False)
        data = pack(p)
        self.assertEqual(len(data), 112)
        self.assertEqual(struct.unpack_from("<4f", data), (2., 4., -7., 4.))
        self.assertEqual(struct.unpack_from("<3f2e", data, 48), (10., 5., 1., 1., 0.))
        self.assertEqual(struct.unpack_from("<2I", data, 64), (0xFFFFFFFF, 0xFFFFFFFF))
        self.assertEqual(struct.unpack_from("<2f", data, 80), (1., 2.))
        q = replace(p, curve="Quadratic", start=6.)
        self.assertEqual(struct.unpack_from("<2e", pack(q), 60), (0., 1.))
        self.assertLess(struct.unpack_from("<f", pack(q), 84)[0], p.reach)
        # Multiple bitmask words, a zero-power slot, backward seek and a stopped source.
        dev = SimpleNamespace(texture=lambda form, size, flags, data: data, following=lambda key, cb: cb)
        source = SimpleNamespace(key="x", point_lights=[[p]*33, [replace(q, candela=0.), p], []])
        time = SimpleNamespace(now={"x": 0})
        lights = PointLights(dev, [SimpleNamespace(source=source)], time, self.fail)
        self.assertEqual(lights.entries["LightCullingVolumeSRV"][2], struct.pack("<I", 2) * 32)
        mask = lights.entries["LightCullingListSRV"][3]
        records = lights.entries["LightParameterSRV"][3]
        for i, count in ((0, 33), (1, 1), (2, 0), (0, 33), (-1, 0)):
            time.now["x"] = i
            self.assertEqual(mask(), ((1 << count) - 1).to_bytes(8, "little"))
            self.assertEqual(records(), (data * count).ljust(33 * 112, b"\0"))
            self.assertEqual(lights.constants()["PunctualLightCount"], (count,))

    def test_trace(self):
        self.load()
        self.assertEqual(self.session.behavior("x", 1)["enums"]["Unit"]["Candela"], 1)
        trace = self.session.trace("x", 1, [0, 2, 5], scene={"lights": True})
        self.assertIn("PtBehavior", trace["status"]["scripts_not_run"])
        self.assertIn("estimated", str(trace["status"]["approximations"]))
        for row, alpha in zip(trace["samples"], (255, 212, 85), strict=True):
            particle, = row["particles"]
            light, = particle["lights"]
            self.assertEqual(light["position"], particle["world"])
            self.assertEqual(light["color"], [1., 0., 0.])
            self.assertAlmostEqual(light["candela"], 10 * alpha / 255)
        self.session.set_behavior("x", 1, {"Unit": 0})
        out = self.session.trace("x", 1, [0], scene={"lights": True, "light_scale": 2})
        level = out["samples"][0]["particles"][0]["lights"][0]["candela"]
        self.assertAlmostEqual(level, 20 / (4 * math.pi))
        self.load("11_em0001_00_000")
        sample = self.session.trace("x", 5, [0, 5], scene={"lights": True})["samples"]
        a, b = [s["particles"][0]["lights"][0] for s in sample]
        self.assertEqual((a["candela"], b["curve"]), (0., "Linear"))
        self.assertAlmostEqual(b["candela"], 80 * 10 / 255.)

    def test_variation(self):
        self.load("11_em0160_00_012")
        out = self.session.compare("x", 1, [0, 3, 7, 12], [{"scene": {"lights": False}}],
                                   scene={"lights": True}, limit=3)
        json.dumps(out, allow_nan=False)
        self.assertTrue(all(not s["changes"] for s in out["repeat"]["samples"]))
        self.assertTrue(any(s["changes"] for s in out["variants"][0]["samples"]))
        self.assertFalse(any(k for s in out["variants"][0]["samples"] for k in s["changes"]
                             if not k.startswith("lights")))

    def test_projection_axes(self):
        self.load("11_em0009_00_projectionlight")
        for i, sign in ((1, 1.), (2, -1.)):
            trace = self.session.trace("x", i, [5], scene={"lights": True})
            light, = trace["samples"][0]["particles"][0]["lights"]
            self.assertEqual(light["cone"], [10., 30.])
            self.assertAlmostEqual(light["position"][0], 6. * sign)
            np.testing.assert_allclose(light["direction"], [-.965926 * sign, 0., -.258819], atol=1.e-6)

    def test_finish_child(self):
        self.load("11_em0166_00_193")
        r = self.session.simulate("x", frames=45, every=44, actions={12: "finish"}, only=[2],
                                  include_children=True, scene={"lights": True})
        child = next(c for c in r["emitters"][0]["children"] if c["index"] == 0)
        self.assertEqual(child["scope"], "$root#1.0")
        self.assertGreaterEqual(child["lights"]["first_frame"], 12)
        self.assertGreater(child["lights"]["peak_candela"], 10000)

    def test_spot(self):
        from tools.efx_mcp.compare import _rgb
        self.load("11_st104_blizzard_002")
        variants = [{"edits": [dict(op="set_behavior", values=v)]} for v in
                    ({"Intensity": 0.}, {"Cone": 45., "Spread": 20.})]
        variants.append({"edits": [dict(item="Transform3D", values={"localRotation": [math.pi / 2, 0., 0.]})]})
        with tempfile.TemporaryDirectory() as folder:
            r = self.session.compare("x", 1, [60], variants, out=folder, scene={"lights": True},
                                     render=dict(pitch=-68, yaw=5))
            def pixels(row):
                return _rgb(row["samples"][0]["image"]["path"])
            off, narrow, up = map(pixels, r["variants"])
            wide = pixels(r["base"])
            np.testing.assert_array_equal(off, up)
            self.assertGreater(np.count_nonzero(wide != off), 3 * np.count_nonzero(narrow != off))
            self.assertGreater(np.count_nonzero(narrow != off), 100)
            self.assertEqual(r["repeat"]["samples"][0]["pixels"]["changed"], 0)

    def test_deferred(self):
        from tools.efx_mcp.compare import _rgb
        raw = self.load()
        variant = dict(edits=[dict(op="set_behavior", values={"Intensity": 0.})])
        with tempfile.TemporaryDirectory() as folder:
            r = self.session.compare("x", 1, [1, 3, 6], [variant], out=folder,
                                     scene=dict(lights=True, ground=-1.), render=dict(yaw=5, pitch=-54))
            # Encoding +Y directly instead of view-space +Y gave the light a
            # false horizon: a sharp 30-level cutoff through the lit region.
            def profile(row):
                return _rgb(row["samples"][0]["image"]["path"])[:, 320, 0].astype(np.int16)
            change = profile(r["base"]) - profile(r["variants"][0])
            self.assertGreater(change.max(), 25)
            self.assertLess(np.abs(np.diff(change)).max(), 10)
        self.assertFalse(r["base"]["not_drawn"])
        for row in r["repeat"]["samples"]:
            self.assertEqual(row["pixels"]["changed"], 0)
        for row in r["variants"][0]["samples"]:
            self.assertGreater(row["pixels"]["outside_repeat"], 1000)
            self.assertEqual(row["changes"]["lights[0].candela"]["after"], 0.)
        self.assertEqual(write_effect(self.session.documents["x"].document.effect), raw)

    def test_forward(self):
        self.load("11_em0159_00_306")
        # No ground receiver. Editing #6 must change the rough-transparent
        # mesh on #20, with the trace still observing just #6.
        with tempfile.TemporaryDirectory() as folder:
            r = self.session.compare("x", 6, [11, 22], [{"scene": {"light_scale": 0.}}], out=folder,
                                     scene=dict(lights=True, ground=None),
                                     render=dict(yaw=5, pitch=-30, only=[6, 20]))
        self.assertFalse(r["base"]["not_drawn"])
        self.assertGreater(r["variants"][0]["samples"][1]["pixels"]["outside_repeat"], 20)


if __name__ == "__main__":
    unittest.main()
