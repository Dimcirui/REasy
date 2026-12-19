"""Depth projection and collision stencil checks on the original Wilds compute shaders."""
from __future__ import annotations

import copy
import unittest
from check_wind import still_particle
from stock import Stock, VERSION

from file_handlers.efx.motion.rules import gpu_rules
from tools.efx_mcp.scene import inputs


class DepthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.session = cls.stock.session
        cls.operators = []
        for stem, index in (("11_guide_120", 1), ("11_hit_elem_elec", 19), ("11_em5010_001", 5)):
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

    def path(self, operator, surface, y=1.75, frames=26, **changes):
        self.e.items[:] = [a for a in self.e.items if a.type != "DepthOperator"]
        depth = copy.deepcopy(self.operators[operator])
        self.assertEqual(depth.fields["operator"], operator)
        depth.fields.update(frontDistance=.2, backDistance=.5, bounceRate=1., **changes)
        self.e.items.insert(-1, depth)
        scene = dict(collision_stencil=surface, owner={"0": [0, y, 0]},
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

    def test_validation_and_lender(self):
        self.assertEqual(gpu_rules(VERSION)["device"]["depth"]["surface"], 0)
        self.assertNotIn("surface", gpu_rules(5965310)["device"]["depth"])
        for v, value in ((VERSION, -1), (VERSION, 17), (VERSION, True), (VERSION, 1.5), (5965310, 0)):
            with self.assertRaisesRegex(ValueError, "collision_stencil"):
                inputs(v, dict(collision_stencil=value))


if __name__ == "__main__":
    unittest.main()
