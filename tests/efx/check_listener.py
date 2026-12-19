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

    def test_death(self):
        (tick, xyz), = self.pair(3)
        self.assertEqual(tick, 9)
        np.testing.assert_allclose(xyz, [2., -.45, 4.], atol=.0001)

    def test_cpu_layout_contacts(self):
        self.load("11_evc0014_50_001", 1)
        plane = [[[-25, 2, -25], [-25, 2, 25], [25, 4, -25]], [[25, 4, 25], [25, 4, -25], [-25, 2, 25]]]
        for tick, options in [(7, {}), (2, dict(ground=2)), (1, dict(ground=None, triangles=plane))]:
            result = self.session.trace("x", 1, [tick - 1, tick], scene=options)
            before, splash = result["samples"]
            self.assertTrue(result["status"]["draw_checked"])
            self.assertFalse(result["status"]["not_built"])
            self.assertIn("CPU hits estimated", str(result["status"]["approximations"]))
            self.assertEqual(before["count"], 0)
            self.assertEqual(splash["listener"]["requested"], 1)
            hit, = splash["cpu_events"]["contacts"]
            self.assertEqual(hit["slot"], splash["listener"]["sources"][0]["slot"])
            point, = splash["particles"]
            np.testing.assert_allclose(point["world"], hit["position"], atol=1e-5)
            x, y, z = point["world"]
            self.assertAlmostEqual(y, 3 + .04 * x if "triangles" in options else options.get("ground", 0), places=5)
        off = self.session.trace("x", 1, list(range(100)), scene=dict(ground=None))
        self.assertFalse(any(s["listener"]["requested"] or s["count"] for s in off["samples"]))

    def test_cpu_birth_and_death(self):
        receiver = self.load("11_evc0014_50_001", 1)
        listener = self.session.item(receiver, "Listener")
        for action, frame, previous in ((2, 0, 0), (3, 68, 67)):
            listener.fields["actionType"] = action
            source, = self.session.trace("x", 0, [previous], limit=30)["samples"]
            events, = self.session.trace("x", 1, [frame], limit=30)["samples"]
            if action == 2:
                self.assertEqual(events["cpu_events"]["births"], source["count"])
            self.assertGreater(events["listener"]["requested"], 0)
            by_slot = {p["slot"]: p["world"] for p in source["particles"]}
            for child in events["particles"]:
                np.testing.assert_allclose(child["world"], by_slot[child["slot"]], atol=1e-5)

    def test_cpu_ribbon_replay(self):
        self.load("11_evc0010_50_013", 5)
        rows = self.session.trace("x", 5, [49, 50, 51])["samples"]
        self.assertEqual([s["cpu_events"]["hits"] for s in rows], [0, 1, 0])
        # This emitter loops once a source has hit the ground.
        self.assertEqual([s["listener"]["requested"] for s in rows], [0, 1, 1])
        with tempfile.TemporaryDirectory() as target:
            before, after = self.session.render("x", [48, 80], target, only=[5], fit="all", yaw=25,
                                                pitch=-20, scene={"stable_slots": True})["images"]
            self.assertFalse(before["pixels"]["pixels_changed"])
            self.assertGreater(after["pixels"]["pixels_changed"], 0)
            self.assertFalse(after["failures"])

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
