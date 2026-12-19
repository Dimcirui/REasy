"""Original ResetTrigger/CollectTrigger, applied to Wilds GPU particles in the offline preview."""
from __future__ import annotations

import unittest

import numpy as np

from check_wind import still_particle
from stock import Stock


class TriggerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.session = cls.stock.session

    def load(self, stem, index):
        self.stock.load(self.stock.named(stem))
        return self.session.documents["x"].document.effect.emitters[index]

    def drop(self, ground=0., threshold=8., limit=1, first=0):
        item = next(a for a in self.load("11_em1152_00_000", 11).items if a.type == "Trigger")
        rigid = next(a for a in self.load("11_hit_kan_000", 5).items if a.type == "PtVortexelPhysics")
        e = self.load("11_it01_902", 7)
        wind = still_particle(e)
        wind.update({"initialTransitionRate.s": 0., "transitionRate.s": 0., "transitionRate.r": 0.})
        next(a.fields for a in e.items if a.type == "Velocity3D").update(
            speed=(6., 0.), directionVectorX=(0., 0.), directionVectorY=(-1., 0.))
        rigid.fields.update({"shape": 0, "rotationX.r": 0., "initAngularVelocityX.s": 0.,
                             "initAngularVelocityY.s": 0., "size.z": .05})
        item.fields.update(triggerOnStart=first, speedThreshold=threshold, maxTriggerNum=limit)
        e.items[-1:-1] = [rigid, item]
        scene = {"owner": {"0": [0., .35, 0.]}, "ground": ground}
        trace = self.session.trace("x", 7, list(range(15)), scene=scene)
        self.assertTrue(trace["status"]["draw_checked"])
        self.assertEqual(trace["status"]["not_built"], [])
        return [(s["frame"], s["trigger"]) for s in trace["samples"] if s["trigger"]["count"]]

    def test_positions(self):
        (tick, event), = self.drop()
        self.assertEqual((tick, event["count"], event["stored"]), (4, 1, 1))
        self.assertAlmostEqual(event["positions"][0][1], .0405, delta=.002)
        self.assertEqual(self.drop(limit=0), [(4, dict(count=1, stored=0, positions=[]))])

    def test_threshold(self):
        self.assertEqual(self.drop(threshold=12.), [])
        self.assertEqual(self.drop(ground=None), [])
        (tick, event), = self.drop(ground=None, first=1)
        self.assertEqual(tick, 0)
        self.assertAlmostEqual(event["positions"][0][1], .35, places=4)

    def test_burst_and_reset(self):
        e = self.load("11_em1152_00_000", 11)
        next(a for a in e.items if a.type == "Trigger").fields.update(triggerOnStart=1, maxTriggerNum=2)
        trace = self.session.trace("x", 11, [0, 1, 2, 7, 63, 64], limit=16, scene={"stable_slots": True})
        first, second = trace["samples"][:2]
        self.assertEqual((first["trigger"]["count"], first["trigger"]["stored"]), (16, 2))
        pts = np.array([a["position"] for a in first["particles"]])
        for spot in first["trigger"]["positions"]:
            self.assertTrue(np.isclose(pts, spot).all(axis=1).any())
        self.assertEqual(second["trigger"], dict(count=0, stored=0, positions=[]))
        edit = {"item": "Trigger", "values": {"maxTriggerNum": 0}}
        result = self.session.compare("x", 11, [0], [dict(edits=[edit])], scene=dict(stable_slots=True))
        after, = result["variants"][0]["samples"]
        self.assertEqual(after["changes"]["trigger.stored"]["before"], 2)
        self.assertEqual(after["trigger"], dict(count=16, stored=0, positions=[]))


if __name__ == "__main__":
    unittest.main()
