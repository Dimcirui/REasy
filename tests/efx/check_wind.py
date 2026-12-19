"""Wilds wind packing and real compute readback. All synthetic edits are on in-memory copies."""
from __future__ import annotations

import struct
import unittest

from stock import Stock, VERSION
from file_handlers.efx.borrowed import has_cpu_wind
from file_handlers.efx.codec import write_effect
from file_handlers.efx.motion.gpu import record
from file_handlers.efx.motion.rules import gpu_rules
from file_handlers.efx.playback.rules import playback_rules


def still_particle(container):
    """Remove unrelated acceleration, location jitter and lifetime variance."""
    items = {a.type: a.fields for a in container.items}
    container.items[:] = [a for a in container.items if a.type not in
                          ("Transform3DModifier", "Noise", "EmitterShape3D", "Blink")]
    items["Velocity3D"].update(speed=(0.0, 0.0), speedCoef=(1.0, 0.0), gravityRate=(0.0, 0.0), velocityType=0,
                               directionVectorX=(1.0, 0.0), directionVectorY=(0.0, 0.0), directionVectorZ=(0.0, 0.0))
    items["Life"].update(keepFrame=(40, 40))
    items["Spawn"].update({"spawnNum.s": 1, "spawnNum.r": 1})
    return items["PtVortexelWind"]


class WindTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.session = cls.stock.session

    def test_version_specific(self):
        own, dd2 = gpu_rules(VERSION), gpu_rules(5965310)
        self.assertNotIn("PtVortexelWind", own["device"]["unbuilt"])
        self.assertIn("PtVortexelWind", dd2["device"]["unbuilt"])
        self.assertNotIn("PtVortexelWind", dd2["writers"])
        self.assertNotIn("terms", playback_rules(5965310)["chain"]["PtVortexelWind"])
        self.assertEqual(playback_rules(VERSION)["chain"]["PtVortexelWind"]["terms"], [[1]])
        self.assertEqual(own["layout"]["PtVortexelWind"], [23, 24, 8])

    def test_record(self):
        values = {"transitionRate.s": 0.25, "transitionRate.r": 0.5, "initialTransitionRate.s": 1,
                  "initialTransitionRate.r": 0, "transitionThreshold": 3, "maxSpeed": 6, "transitionWaitFrame": 5,
                  "transitionBlendFrame": 17, "isTransitionWaitFramePerParticle": 1, "isMergeGravity": 1, "@blend": 0.5}
        data = record(values, gpu_rules(VERSION)["writers"]["PtVortexelWind"])
        self.assertEqual(struct.unpack("<6e2HfI", data), (0.25, 0.5, 1, 0, 3, 6, 5, 17, 0.5, 3))

    def test_originals(self):
        for stem, index, peak in (("11_it00_000", 12, 150), ("11_it01_902", 7, 50),
                                  ("11_it08_000", 18, 55), ("11_it00_902", 3, 60)):
            source = self.stock.load(self.stock.named(stem))
            row = self.session.simulate("x", 12, only=[index], check_draws=True)["emitters"][0]
            self.assertEqual(row["peak_count"], peak, stem)
            self.assertTrue(row["status"]["draw_checked"])
            self.assertFalse(row["status"]["not_built"] or row["status"]["not_drawn"])
            self.assertIn("PtVortexelWind: uniform wind", row["status"]["approximations"])
            self.assertEqual(write_effect(self.session.documents["x"].document.effect), source)
        row = self.session.simulate("x", 2, only=[3], scene={"wind": None})["emitters"][0]
        self.assertIn("PtVortexelWind: no wind input", row["status"]["not_built"])

    @unittest.skipUnless(has_cpu_wind(), "rebuild fastparticles to run the Wilds CPU wind tests")
    def test_cpu_and_gpu(self):
        def run(stem, index):
            self.stock.load(self.stock.named(stem))
            entry = self.session.documents["x"].document.effect.emitters[index]
            wind = still_particle(entry)
            velocity = next(a.fields for a in entry.items if a.type == "Velocity3D")
            velocity.update(offset=(0., 0., 0.), size=(1., 1., 1.))

            def positions(target=(6, 0, 0), initial=0, speed=0., gravity=0., rate=1., merge=0, wait=0, span=0, per=0,
                          cap=10., threshold=0.):
                velocity.update(speed=(speed, 0.), gravityRate=(gravity, 0.))
                wind.update({"initialTransitionRate.s": float(initial), "initialTransitionRate.r": 0.,
                             "transitionRate.s": float(rate), "transitionRate.r": 0., "transitionWaitFrame": wait,
                             "transitionBlendFrame": span, "isTransitionWaitFramePerParticle": per,
                             "maxSpeed": cap, "transitionThreshold": threshold, "isMergeGravity": merge})
                row = self.session.simulate("x", frames=6, only=[index], every=1, scene={"wind": target})["emitters"][0]
                self.assertEqual(row["peak_count"], 1)
                return [sample["mean"] for sample in row["samples"]]

            return [positions(), positions(merge=1, gravity=1.), positions(gravity=1.),
                    positions(target=(3., 4., 0.), cap=2.), positions(initial=1, threshold=7.),
                    positions(target=(0., 0., 0.), initial=1, speed=3.), positions(rate=.5, wait=2, span=3, per=1),
                    positions(target=(0., 5., 0.), threshold=5.), positions(cap=4., threshold=5.),
                    positions(rate=.5, wait=2, span=3, per=0)]

        gpu = run("11_it01_902", 7)
        cpu = run("11_pl_slinger_029_jimen", 11)
        for i, (actual, target) in enumerate(zip(cpu, gpu)):
            for a, b in zip(actual, target):
                for x, y in zip(a, b):
                    self.assertAlmostEqual(x, y, delta=.0002, msg=str(i))
        self.assertEqual(cpu[1][-1][1], -.0136)
        self.assertEqual(cpu[2][-1][1], -.0409)
        self.assertEqual(cpu[3][-1][:2], [.1, .1333])
        self.assertEqual(cpu[4][-1][0], .5)
        self.assertEqual(cpu[6][-1][0], .0954)
        self.assertEqual(cpu[6], cpu[9])

    @unittest.skipUnless(has_cpu_wind(), "rebuild fastparticles to run the Wilds CPU wind tests")
    def test_expression(self):
        self.stock.load(self.stock.named("11_ch02_081_0001"))
        exp = next(a for a in self.session.documents["x"].document.effect.emitters[5].items
                   if a.type == "PtVortexelWindExpression")
        field = "ptVortexelWind.transitionRate"
        exp.extras["solvers"][field].update(variables=[], tokens=[{"type": 0, "value": .5}])
        exp.fields[field] = 4
        for stem, index in (("11_pl_slinger_029_jimen", 11), ("11_it01_902", 7)):
            self.stock.load(self.stock.named(stem))
            entry = self.session.documents["x"].document.effect.emitters[index]
            wind = still_particle(entry)
            wind.update({"initialTransitionRate.s": 0., "transitionRate.s": 0., "transitionRate.r": 0.,
                         "transitionWaitFrame": 0, "transitionBlendFrame": 0, "maxSpeed": 10.,
                         "transitionThreshold": 0.})
            entry.items.insert(next(i for i, a in enumerate(entry.items) if a.type == "PtVortexelWind") + 1, exp)
            row = self.session.simulate("x", frames=4, only=[index], every=1, scene={"wind": [6, 0, 0]})["emitters"][0]
            self.assertEqual([sample["mean"][0] for sample in row["samples"]], [0, .05, .125, .2125])

    def test_response(self):
        self.stock.load(self.stock.named("11_it01_902"))
        wind = still_particle(self.session.documents["x"].document.effect.emitters[7])

        def positions(initial=0, rate=1, wait=0, span=0, per=0, speed=6, cap=10, threshold=0):
            wind.update({"initialTransitionRate.s": float(initial), "transitionRate.s": float(rate),
                         "transitionWaitFrame": wait, "transitionBlendFrame": span,
                         "isTransitionWaitFramePerParticle": per, "maxSpeed": float(cap),
                         "transitionThreshold": float(threshold)})
            row = self.session.simulate("x", frames=6, only=[7], every=1,
                                        scene={"wind": [speed, 0, 0]}, check_draws=True)["emitters"][0]
            self.assertEqual(row["peak_count"], 1)
            return [a["mean"][0] for a in row["samples"]]

        self.assertEqual(positions(), [0, 0.1, 0.2, 0.3, 0.4, 0.5])
        self.assertEqual(positions(speed=-6), [0, -0.1, -0.2, -0.3, -0.4, -0.5])
        self.assertEqual(positions(cap=3), [0, 0.05, 0.1, 0.15, 0.2, 0.25])
        self.assertEqual(positions(threshold=7), [0] * 6)
        self.assertEqual(positions(initial=1, rate=0), positions())
        self.assertEqual(positions(wait=3), [0, 0, 0, 0.1, 0.2, 0.3])
        self.assertEqual(positions(wait=3, per=1), positions(wait=3))
        self.assertEqual(positions(span=4, per=1), positions(span=4))
        self.assertAlmostEqual(positions(span=4)[1], 0.1 / 16, delta=0.0001)
        self.assertEqual(positions(rate=0.5)[:4], [0, 0.05, 0.125, 0.2125])


if __name__ == "__main__":
    unittest.main()
