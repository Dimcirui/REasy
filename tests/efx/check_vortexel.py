"""Real Wilds Vortexel programs on one controlled GPU particle. Uses the local PAKs, no game process."""

from __future__ import annotations

import copy
import struct
import unittest

from check_wind import still_particle
from stock import Stock, VERSION
from file_handlers.efx.codec import write_effect
from file_handlers.efx.motion.gpu import record
from file_handlers.efx.motion.rules import gpu_rules
from file_handlers.efx.motion.vortexel import RIGID, SIMPLE, SNAP, SHAPES, programs, snap_values, volume
from file_handlers.efx.playback.rules import playback_rules


class VortexelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.session = cls.stock.session
        cls.examples = {}
        for name, stem, index in ((SIMPLE, "11_em0156_00_006", 4), (RIGID, "11_hit_kan_000", 5),
                                  (SNAP, "11_em0082_00_053", 6)):
            cls.stock.load(cls.stock.named(stem))
            cls.examples[name] = next(it for it in cls.session.documents["x"].document.effect.emitters[index].items
                                      if it.type == name)

    def setUp(self):
        self.stock.load(self.stock.named("11_it01_902"))
        self.entry = self.session.documents["x"].document.effect.emitters[7]
        wind = still_particle(self.entry)
        wind.update({"initialTransitionRate.s": 0., "transitionRate.s": 0., "transitionRate.r": 0.})
        velocity = next(a.fields for a in self.entry.items if a.type == "Velocity3D")
        velocity.update(speed=(6., 0.), directionVectorX=(0., 0.), directionVectorY=(-1., 0.))

    def probe(self, name, ground=0., **changes):
        item = copy.deepcopy(self.examples[name])
        item.fields.update(changes)
        self.entry.items.insert(-1, item)
        try:
            scene = {"owner": {"0": [0., 0.35, 0.]}, "ground": ground}
            row = self.session.simulate("x", frames=8, only=[7], every=1, scene=scene, check_draws=True)["emitters"][0]
        finally:
            self.entry.items.remove(item)
        status = row["status"]
        self.assertFalse(status["not_built"] or status["not_drawn"], status)
        self.assertTrue(status["draw_checked"])
        self.assertTrue(any(name in s for s in status["approximations"]))
        return [sample.get("mean", [None, None])[1] for sample in row["samples"]]

    def test_version_and_packing(self):
        wilds, dd2 = gpu_rules(VERSION), gpu_rules(5965310)
        for name, length in ((SIMPLE, 16), (RIGID, 52), (SNAP, 20)):
            self.assertIn(name, dd2["device"]["unbuilt"])
            self.assertNotIn(name, wilds["device"]["unbuilt"])
            self.assertEqual(wilds["writers"][name]["size"], length)
        self.assertEqual(playback_rules(VERSION)["chain"][RIGID]["terms"], [[9], [3, "reverseRandom"]])
        fields = self.examples[SIMPLE].fields | {"radius": 0.25, "hitToFreeze": 1, "verticalBounceRate.s": 1.}
        self.assertEqual(struct.unpack("<4efI", record(fields, wilds["writers"][SIMPLE])),
                         (0.5, 0, 1, 0, 0.25, 8 | 64 | 15 << 7))
        fields = self.examples[SNAP].fields
        data = record(fields | snap_values(fields, None), wilds["writers"][SNAP])
        self.assertEqual(struct.unpack_from("<I2e", data), (1 | 32 | 128 | 256, 3, -1.5))
        self.assertEqual(struct.unpack_from("<2e", data, 12), (0., -1.))
        self.assertEqual(len(volume()[1]), 3 * 512)
        variant = {RIGID: {"shape": 1}, SNAP: fields | {"hitToOrientNormal": 1}}
        self.assertEqual(programs(SNAP, variant), ("EmitVortexelSnapOrientNormalBox", None))

    def test_simple(self):
        def run(**kw):
            return self.probe(SIMPLE, **({"verticalBounceRate.s": 1., "radius": .05} | kw))
        free = run(ground=None)
        self.assertEqual(free, [0.35, 0.25, 0.15, 0.05, -0.05, -0.15, -0.25, -0.35])
        self.assertEqual(run(collideBrickTree=0), free)
        self.assertAlmostEqual(run()[-1], .35, delta=.002)
        self.assertAlmostEqual(run(ground=-.15)[-1], .10, delta=.002)
        self.assertAlmostEqual(run(hitToFreeze=1)[-1], .05, delta=.002)
        self.assertEqual(run(hitToKill=1)[5:], [None] * 3)
        self.assertAlmostEqual(run(enableCCD=1, hitToOrientNormal=1)[-1], .35, delta=.002)

    def test_rigid(self):
        for i, shape in enumerate(SHAPES):
            with self.subTest(shape=shape):
                config = {"shape": i, "rotationX.r": 0., "initAngularVelocityX.s": 0.,
                          "initAngularVelocityY.s": 0., "size.z": .05}
                path = self.probe(RIGID, **config)
                self.assertLess(min(path), .1)
                self.assertGreater(path[-1], .1)
                self.assertAlmostEqual(self.probe(RIGID, ground=None, **config)[-1], -.35, delta=.002)

    def test_snap(self):
        self.assertAlmostEqual(self.probe(SNAP)[0], .10, delta=.001)
        self.assertAlmostEqual(self.probe(SNAP, ground=.12)[0], .22, delta=.001)
        self.assertAlmostEqual(self.probe(SNAP, snapTiming=1)[-1], .10, delta=.001)
        self.assertEqual(self.probe(SNAP, ground=None), [None] * 8)
        self.assertEqual(self.probe(SNAP, ground=None, failedTo=0, finishAngle=0)[0], .35)
        self.assertEqual(self.probe(SNAP, axis=1, finishAngle=0)[0], None)

    def test_stock(self):
        for name, stem, index in ((SIMPLE, "11_em0156_00_006", 4), (RIGID, "11_hit_kan_000", 5),
                                  (SNAP, "11_em0082_00_053", 6)):
            source = self.stock.load(self.stock.named(stem))
            row = self.session.simulate("x", frames=20, only=[index], check_draws=True)["emitters"][0]
            self.assertTrue(row["status"]["draw_checked"], name)
            self.assertFalse(row["status"]["not_built"] or row["status"]["not_drawn"], name)
            self.assertEqual(write_effect(self.session.documents["x"].document.effect), source)


if __name__ == "__main__":
    unittest.main()
