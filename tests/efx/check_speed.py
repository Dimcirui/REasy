"""Wilds EM_SPEED and WIND_SPEED at real Spawn, Life and UV expression phases."""
from __future__ import annotations

import unittest

from stock import Stock, VERSION
from file_handlers.efx.playback.rules import playback_rules

MOTION = {"owner": {0: [0, 0, 0], 3: [0, 0, 0], 15: [1.2, 0, 0]}}


class SpeedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.session = cls.stock.session

    def sample(self, stem, index, frames, scene):
        self.stock.load(self.stock.named(stem))
        return self.session.trace("x", index, frames, scene=scene, expressions=["*"], limit=1)

    def test_phase(self):
        frames = [3, 4, 5, 14, 15, 16, 17]
        r = self.sample("11_em0046_00_003", 1, frames, MOTION)
        samples = r["samples"]
        self.assertEqual([q["expressions"]["SpawnExpression.spawn.spawnNum"][0] for q in samples],
                         [0, 0, 1, 1, 1, 1, 0])
        self.assertEqual([q["count"] for q in samples[:5]], [0, 0, 0, 0, 1])
        uv = self.sample("11_acc000_040", 1, frames, MOTION)
        for s, speed in zip(uv["samples"], [.65, 1.4, 1.4, 1.4, 1.4, .65, .65], strict=True):
            self.assertAlmostEqual(s["expressions"]["UVSequenceExpression.uVSequence.playSpeed"][0], speed)
        still = self.sample("11_em0046_00_003", 1, [15, 30], {"owner": {0: [12, 0, 0]}})
        self.assertEqual([q["count"] for q in still["samples"]], [0, 0])

    def test_gpu(self):
        r = self.sample("11_pl_slinger_037", 1, [3, 4, 5], MOTION | {"stable_slots": True})
        self.assertEqual(r["backend"], "gpu")
        self.assertNotIn(["scene", "SpawnExpression"], r["status"]["notes"])
        self.assertEqual([q["expressions"]["SpawnExpression.spawn.intervalFrame"][0] for q in r["samples"]], [8, 8, 0])
        self.assertEqual([q["expressions"]["LifeExpression.life.vanish"][0] for q in r["samples"]], [40, 20, 20])

    def test_wind(self):
        for wind, interval, vanish, count in (((0, 0, 0), 20, 1., 1), ((0, 6, 8), 10, .25, 2),
                                              ((-7.5, 0, 0), 15, .625, 1), (None, 20, 1., 1)):
            r = self.sample("11_pl_slinger_029_jimen", 7, [0, 10], {"wind": wind})
            self.assertEqual(["scene", "LifeExpression"] in r["status"]["notes"], wind is None)
            for row in r["samples"]:
                self.assertEqual(row["expressions"]["SpawnExpression.spawn.intervalFrame"], [interval])
                self.assertEqual(row["expressions"]["LifeExpression.life.vanish"], [vanish])
            self.assertEqual(r["samples"][-1]["count"], count)
        # Playback must leave the cached Wilds and DD2 rules alone.
        self.assertEqual(playback_rules(VERSION)["formula"]["variables"]["WIND_SPEED"], "scene")
        self.assertNotIn("wind_speed", playback_rules(VERSION)["formula"])
        lender = playback_rules(playback_rules(VERSION)["version"])["formula"]
        self.assertEqual(lender["variables"]["EM_SPEED"], "emitter_speed")
        self.assertEqual(lender["variables"]["WIND_SPEED"], "scene")
        self.assertIsNot(lender["variables"], playback_rules(VERSION)["formula"]["variables"])


if __name__ == "__main__":
    unittest.main()
