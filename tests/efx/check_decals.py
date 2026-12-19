"""Wilds custom decal projections. Uses the game PAKs, REasy Stage and its resident D3D device."""
from __future__ import annotations

import json
import tempfile
import unittest

import numpy as np

from stock import Stock
from file_handlers.efx.codec import write_effect
from file_handlers.efx.motion.decals import envelope, orientation
from tools.efx_mcp.scene import inputs


class DecalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.session = cls.stock.session

    def load(self, label="11_pl_slinger_029_jimen"):
        return self.stock.load(self.stock.named(label))

    def test_projection(self):
        self.load()
        trace = self.session.trace("x", 4, [1, 5, 11, 22], scene=dict(decals=True))
        json.dumps(trace, allow_nan=False)
        self.assertEqual(trace["status"]["scripts_not_run"], ["PtBehavior"])
        self.assertTrue(any("EffectDecal" in n for n in trace["status"]["approximations"]))
        decals = [s["particles"][0]["decals"][0] for s in trace["samples"]]
        self.assertTrue(all(d["material"].endswith("11_burn_004.mdf2") for d in decals))
        np.testing.assert_allclose([d["parameters"]["Opacity"][0] for d in decals], [0., .4, 1., 1.])
        np.testing.assert_allclose([d["parameters"]["AlphaMaskRange_Min"][0] for d in decals],
                                   [1., .66, .15, .15])
        matrix = np.asarray(decals[0]["world"]).reshape(4, 4)
        np.testing.assert_allclose(matrix[3], [0., 0., 0., 1.])
        np.testing.assert_allclose(np.linalg.norm(matrix[:3, :3], axis=1), [.7, .35, .7], rtol=1.e-5)
        other = self.session.trace("x", 4, [5])
        self.assertNotIn("decals", other["samples"][0]["particles"][0])

    def test_multiple(self):
        self.load("11_em0158_00_210")
        trace = self.session.trace("x", 1, [1, 3], scene=dict(decals=True))
        for frame in trace["samples"]:
            a, b = frame["particles"][0]["decals"]
            self.assertLess(a["item"], b["item"])

    def test_rect(self):
        self.load("11_em0002_00_111")
        def uv():
            sample, = self.session.trace("x", 4, [1], scene=dict(decals=True))["samples"]
            return sample["particles"][0]["decals"][0]["parameters"]["UVTransform"]
        self.assertEqual(uv(), [-1., -1., 1., 1.])
        self.session.set_behavior("x", 4, dict(EnableUVRect=False))
        self.assertEqual(uv(), [1., 1., 0., 0.])

    def test_overrides(self):
        self.load("11_cm_grassburn_fire")
        trace = self.session.trace("x", 4, [12], scene=dict(decals=True, point_clouds={"4": [[2, 0, 1]]}))
        decal = trace["samples"][0]["particles"][0]["decals"][0]
        self.assertAlmostEqual(decal["parameters"]["FlowScale_Texture"][0], 1.)
        self.assertAlmostEqual(decal["parameters"]["FlowSpeed"][0], .2)
        self.assertTrue(decal["textures"]["Flowmap"].endswith("11_gm020_000_MSK2.tex"))
        self.assertEqual(decal["priority"], 3)

    def test_envelopes(self):
        np.testing.assert_array_equal(orientation(3, 4), np.eye(3))
        with self.assertRaises(ValueError):
            orientation(0, 1)
        for mode, expected in enumerate(((.4, .5), (.5, 1), (.5, 1), (.2, 1), (.2, .5), (.5, .5), (.5, 1))):
            mask, opacity = envelope(mode, 3, .5, (.8, 1.), (.2, 1.), (.4, 1.))
            np.testing.assert_allclose([mask[0], opacity], expected)
        with self.assertRaises(ValueError):
            inputs(5965310, {"decals": True})
        with self.assertRaises(ValueError):
            inputs(5571972, {"decals": "yes"})

    def test_pixels(self):
        original = self.load()
        with tempfile.TemporaryDirectory() as out:
            edited = dict(edits=[dict(op="set_behavior", values={"EmissiveIntensity": 0.})])
            result = self.session.compare("x", 4, [1, 12], [edited], scene=dict(decals=True, stable_slots=True),
                                          render=dict(pitch=-54, yaw=5, width=640, height=360), out=out)
            for row in result["repeat"]["samples"]:
                self.assertEqual(row["pixels"]["changed"], 0)
            variant, = result["variants"]
            first, last = variant["samples"]
            self.assertFalse(variant["not_drawn"])
            self.assertEqual(first["pixels"]["changed"], 0)
            self.assertGreater(last["pixels"]["outside_repeat"], 100)
            self.assertEqual(last["image"]["draws"]["decal_draws"], 1)
            self.assertEqual(last["image"]["draws"]["draws"], 0)
            self.assertIn("decals[0].parameters.EmissiveIntensity", last["changes"])
        self.assertEqual(write_effect(self.session.documents["x"].document.effect), original)


if __name__ == "__main__":
    unittest.main()
