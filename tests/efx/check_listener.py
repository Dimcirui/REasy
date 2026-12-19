"""Wilds SpawnListener with the actual sender's GPU structures and isolated Stage replay."""
from __future__ import annotations

import copy
import json
import tempfile
import unittest

import numpy as np

from check_wind import still_particle
from stock import Stock, VERSION
from file_handlers.efx.motion.rules import gpu_rules

SCENE = {"stable_slots": True, "owner": {"0": [2., .35, 4.]}}


class ListenerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.session = cls.stock.session

    def load(self, stem, index):
        self.stock.load(self.stock.named(stem))
        return self.session.documents["x"].document.effect.emitters[index]

    def pair(self, action, delay=0, mark=True, before=False, ground=0.):
        listener = next(a for a in self.load("11_em0082_00_005", 4).items if a.type == "Listener")
        physics = next(a for a in self.load("11_em0156_00_006", 4).items if a.type == "PtVortexelPhysicsSimple")
        parent = self.load("11_it01_902", 7)
        wind = still_particle(parent)
        wind.update({"initialTransitionRate.s": 0., "transitionRate.s": 0., "transitionRate.r": 0.})
        doc = self.session.documents["x"].document.effect
        child = copy.deepcopy(parent)
        child.name = "receiver"
        target, index = (len(doc.emitters), 7) if before else (7, len(doc.emitters))
        doc.emitters.append(parent if before else child)
        doc.emitters[index] = child
        listener.fields.update(actionType=action, emitterIndex=target)
        child.items.insert(-1, listener)
        if action == 1:
            physics.fields.update({"markHitParticle": int(mark), "verticalBounceRate.s": 1., "radius": .05})
            parent.items.insert(-1, physics)
        for e, n in ((parent, 1), (child, 5 if delay else 1)):
            next(a for a in e.items if a.type == "TypeGpuBillboard").fields["particleNum"] = n
            at = delay if e is child else 0
            next(a for a in e.items if a.type == "Spawn").fields.update({
                "originalMaxParticles": n, "spawnNum.s": 1, "spawnNum.r": 1,
                "emitterDelayFrame.s": at, "emitterDelayFrame.r": at})
        next(a for a in parent.items if a.type == "Life").fields.update(keepFrame=(8, 8), vanishFrame=(0, 0))
        next(a for a in parent.items if a.type == "Velocity3D").fields.update(
            speed=(6., 0.), directionVectorX=(0., 0.), directionVectorY=(-1., 0.))
        result = self.session.trace("x", index, list(range(14)), scene=SCENE | dict(ground=ground))
        json.dumps(result, allow_nan=False)
        self.assertTrue(result["status"]["draw_checked"])
        self.assertFalse(result["status"]["not_built"])
        return [(s["frame"], s["particles"][0]["world"]) for s in result["samples"] if s["listener"]["requested"]]

    def test_birth(self):
        for before in (False, True):
            (tick, xyz), = self.pair(2, before=before)
            self.assertEqual(tick, 0)
            np.testing.assert_allclose(xyz, [2., .35, 4.], atol=.0001)
        (tick, xyz), = self.pair(2, delay=2)
        self.assertEqual(tick, 3)
        self.assertAlmostEqual(xyz[1], .05, places=4)

    def test_death_and_inactive_source(self):
        (tick, xyz), = self.pair(3)
        self.assertEqual(tick, 9)
        np.testing.assert_allclose(xyz, [2., -.45, 4.], atol=.0001)
        self.load("11_evc0010_50_013", 5)
        blocked = self.session.trace("x", 5, [0])
        self.assertEqual(blocked["backend"], "inactive")
        self.assertIn("requires a GPU source", blocked["status"]["not_built"][0])

    def test_collision(self):
        for mark in (False, True):
            (tick, xyz), = self.pair(1, mark=mark)
            self.assertEqual(tick, 4)
            np.testing.assert_allclose(xyz, [2., .05, 4.], atol=.002)
            src = self.session.trace("x", 7, [3, 4, 5], scene=SCENE)["samples"]
            state = [r["particles"][0]["state"] for r in src]
            self.assertEqual([bool(s & (1 << 17)) for s in state], [False, True, False])
            self.assertEqual([bool(s & (1 << 27)) for s in state], [False, mark, mark])
        self.assertEqual(self.pair(1, ground=None), [])

    def test_requests_and_vanish(self):
        e = self.load("11_gm253_000_01", 3)
        result = self.session.trace("x", 3, [0], limit=2, scene={"stable_slots": True})
        row, = result["samples"]
        self.assertEqual(row["count"], 0)
        self.assertEqual(row["listener"]["requested"], 256)
        self.assertEqual(row["listener"]["active_sources"], 256)
        self.assertEqual(len(row["listener"]["sources"]), 2)
        e.items[:] = [a for a in e.items if a.type != "VanishArea3D"]
        self.assertEqual(self.session.trace("x", 3, [0], scene={"stable_slots": True})["samples"][0]["count"], 256)

    def test_replay(self):
        self.assertNotIn("Listener", gpu_rules(VERSION)["device"]["unbuilt"])
        self.assertIn("Listener", gpu_rules(5965310)["device"]["unbuilt"])
        self.load("11_em0082_00_005", 4)
        with tempfile.TemporaryDirectory() as target:
            result = self.session.render("x", [49, 55, 64, 71], target, only=[4], fit="all",
                                         yaw=20, pitch=-30, scene={"stable_slots": True})
            self.assertFalse(result["not_drawn"])
            self.assertEqual(result["images"][0]["pixels"]["pixels_changed"], 0)
            for image in result["images"][1:]:
                self.assertGreater(image["pixels"]["pixels_changed"], 0)
                self.assertEqual(image["failures"], [])


if __name__ == "__main__":
    unittest.main()
