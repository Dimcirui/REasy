"""Depth projection and collision stencil checks on the original Wilds compute shaders."""
from __future__ import annotations

import copy
import unittest

import numpy as np

from check_wind import still_particle
from stock import Stock, VERSION

from file_handlers.efx.motion.hqss import TRIANGLES
from file_handlers.efx.motion.rules import gpu_rules
from tools.efx_mcp.scene import inputs

RAMP = [[-4, -.6, -4], [0, .4, 4], [4, 1.4, -4]]


class DepthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.session = cls.stock.session
        cls.operators = []
        for stem, index in (("11_guide_120", 1), ("11_hit_elem_elec", 19), ("11_em5010_001", 5),
                            ("11_pl_debuf_freeze", 10)):
            cls.stock.load(cls.stock.named(stem))
            e = cls.session.documents["x"].document.effect.emitters[index]
            cls.operators.append(next(i for i in e.items if i.type == "DepthOperator"))

    def setUp(self):
        self.stock.load(self.stock.named("11_it01_902"))
        self.e = self.session.documents["x"].document.effect.emitters[7]
        wind = still_particle(self.e)
        wind.update({"initialTransitionRate.s": 0., "transitionRate.s": 0., "transitionRate.r": 0.})
        next(it.fields for it in self.e.items if it.type == "Velocity3D").update(
            speed=(6., 0.), directionVectorX=(0., 0.), directionVectorY=(-1., 0.))

    def path(self, operator, surface, y=1.75, frames=26, ground=0., **changes):
        self.e.items[:] = [a for a in self.e.items if a.type != "DepthOperator"]
        depth = copy.deepcopy(self.operators[min(operator, 3)])
        if operator == 4:
            depth.fields["operator"] = 4
        self.assertEqual(depth.fields["operator"], operator)
        depth.fields.update(frontDistance=.2, backDistance=.5, bounceRate=1., **changes)
        self.e.items.insert(-1, depth)
        scene = dict(collision_stencil=surface, owner={"0": [0, y, 0]}, ground=ground,
                     camera=dict(position=[0, 8, 8], pitch=-45))
        r = self.session.simulate("x", only=[7], frames=frames, every=1, scene=scene, check_draws=True)
        track, = r["emitters"]
        self.assertTrue(track["status"]["draw_checked"])
        self.assertEqual(track["status"]["not_built"], [])
        self.assertTrue(any(f"stencil {surface}" in a for a in track["status"]["approximations"]))
        return [v.get("mean", [None, None])[1] for v in track["samples"]]

    def test_emission(self):
        for surface in (0, 1, 4, 8, 15, 16):
            y, = self.path(0, surface, y=.35, frames=1, ignoreStencilValue15=1, ignoreSkinnedMesh=1)
            if surface in (0, 8):
                self.assertAlmostEqual(y, .35, places=4)
            else:
                self.assertIsNone(y)
        y, = self.path(0, 16, y=.35, frames=1, ignoreSkinnedMesh=0)
        self.assertAlmostEqual(y, .35, places=4)

    def test_bounce(self):
        # DepthCollision skips ordinary checks for the first .15 s without a Listener.
        young = self.path(1, 0, .35, frames=9)
        self.assertAlmostEqual(young[-1], -.45, places=4)
        bounce = self.path(1, 0, ignoreStencilValue1=1)
        self.assertAlmostEqual(bounce[-1], .55, delta=.015)
        self.assertAlmostEqual(self.path(1, 1, ignoreStencilValue1=1)[-1], -.75, places=4)
        self.assertEqual(bounce, self.path(1, 0, ignoreStencilValue1=1))

    def test_stick(self):
        self.assertAlmostEqual(self.path(2, 0, ignoreStencilValue1=1)[-1], .05, delta=.015)
        self.assertAlmostEqual(self.path(2, 1, ignoreStencilValue1=1)[-1], -.75, places=4)

    def test_hqss(self):
        for height in (-.25, 0., .2, .45):
            self.assertAlmostEqual(self.path(3, 0, ground=height)[-1], height, places=4)
        self.assertEqual(self.path(3, 0, ground=None), self.path(3, 1, ignoreStencilValue1=1))
        self.assertAlmostEqual(self.path(3, 1, ignoreStencilValue1=1)[-1], -.75, places=4)
        self.assertAlmostEqual(self.path(4, 0, ground=.25, distance=10., frames=1)[0], .25, places=4)
        self.assertIsNone(self.path(4, 1, distance=10., frames=1, ignoreStencilValue1=1)[0])

    def test_hqss_triangle(self):
        depth = copy.deepcopy(self.operators[3])
        depth.fields.update(frontDistance=.2)
        self.e.items.insert(-1, depth)
        # Cross the 16-bit vertex limit, then address the second triangle
        # of the next block (an unaligned six-byte index triple).
        other = [[10, 0, -1], [10, 0, 1], [12, 0, -1]]
        scene = dict(ground=None, triangles=[other] * (TRIANGLES + 1) + [RAMP],
                     camera=dict(position=[0, 8, 8], pitch=-45), owner={0: [.75, 1.75, 0]})
        trace = self.session.trace("x", 7, [0, 11, 12, 25], scene=scene, limit=1)
        self.assertEqual(trace["samples"][0]["hqss"]["count"], 0)
        hit, follow, held = [frame["hqss"]["samples"][0] for frame in trace["samples"][1:]]
        self.assertEqual(hit["triangle"], TRIANGLES + 1)
        self.assertEqual(hit["query"], "position")
        self.assertEqual(follow["query"], "weights")
        self.assertEqual(hit["weights"], follow["input"])
        self.assertEqual(follow, held)
        x, y, z = hit["position"]
        self.assertAlmostEqual(y, .25 * x + .4, places=6)
        np.testing.assert_allclose(np.array(hit["weights"]) @ RAMP, (x, y, z), atol=1.e-6)
        np.testing.assert_allclose(hit["normal"], np.array([-1, 4, 0]) / np.sqrt(17), atol=.0004)

    def test_hqss_stock_replay(self):
        self.stock.load(self.stock.named("11_pl_debuf_freeze"))
        scene = dict(ground=None, triangles=[RAMP], camera=dict(position=[0, 8, 8], pitch=-45),
                     owner={0: [0, .4, 0]})
        trace = self.session.trace("x", 10, [0, 63, 64, 65], scene=scene, limit=2)
        self.assertFalse(trace["status"]["not_built"])
        self.assertTrue(trace["status"]["draw_checked"])
        self.assertEqual(trace["samples"][0]["hqss"]["count"], 0)
        for sample in trace["samples"][1:]:
            self.assertEqual(sample["count"], 50)
            self.assertGreater(sample["hqss"]["count"], 2)
            self.assertEqual(len(sample["hqss"]["samples"]), 2)

    def test_validation_and_lender(self):
        self.assertEqual(gpu_rules(VERSION)["device"]["depth"]["surface"], 0)
        self.assertNotIn("surface", gpu_rules(5965310)["device"]["depth"])
        self.assertIsNone(gpu_rules(5965310)["device"]["depth"]["programs"][3])
        for data in ([], [RAMP[:2]], [[[0, 0, 0]] * 3], [[*RAMP[:2], [0, float("inf"), 0]]]):
            with self.assertRaisesRegex(ValueError, "triangles"):
                inputs(VERSION, dict(triangles=data))
        for v, value in ((VERSION, -1), (VERSION, 17), (VERSION, True), (VERSION, 1.5), (5965310, 0)):
            with self.assertRaisesRegex(ValueError, "collision_stencil"):
                inputs(v, dict(collision_stencil=value))


if __name__ == "__main__":
    unittest.main()
