"""Screen-space Wilds playback, default UI target and nested no-draw parents."""
from __future__ import annotations

import tempfile
import unittest

from stock import VERSION
from file_handlers.efx.motion.rules import motion_rules
from tools.efx_mcp.session import Session


class FlatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = Session()

    def open(self, key, **values):
        self.s.open("pak://" + key, "x", summary=True, replace=True)
        for name, value in values.items():
            self.s.set_parameter("x", name, {"value": value})

    def test_slots(self):
        self.assertNotIn("PtSort", motion_rules(5965310)["flat"]["apart"])
        self.assertIn("PtSort", motion_rules(VERSION)["flat"]["apart"])
        self.open("eff000130_0", PositionX=960., PositionY=540.)
        for sort in (0, 1, 2):
            self.s.set("x", "emitters", 1, "PtSort", {"sortType": sort})
            r = self.s.trace("x", 1, [10], limit=15)
            sample = r["samples"][0]
            self.assertEqual(sample["count"], 15)
            self.assertIn("DrawOverlay", str(r["status"]["approximations"]))
            points = [p["screen"] for p in sample["particles"]]
            self.assertEqual(sorted(p["order"] for p in points), list(range(15)))
            alpha = [p["rgba"][3] for p in sorted(points, key=lambda p: p["order"])]
            self.assertGreater(len(set(alpha)), 1)
            self.assertEqual(alpha == sorted(alpha), sort == 1)
            self.assertEqual(sample["draws"][0]["sorting"], "alpha" if sort == 1 else "slots")

    def test_overlay(self):
        self.open("eff000130_0", PositionX=960., PositionY=540.)
        self.s.set("x", "emitters", 1, "PtSort", {"sortType": 1})
        with tempfile.TemporaryDirectory() as out:
            r = self.s.render("x", [2, 10], out, only=[1], size=(640, 360), fit="none")
        self.assertFalse(r["not_drawn"])
        for image in r["images"]:
            x, y, right, bottom = image["pixels"]["bounds"]
            self.assertTrue(0 < x < 320 < right < 639 and 0 < y < 180 < bottom < 359)
        self.s.set("x", "emitters", 0, "DrawOverlay", {"cameraID": 1})
        self.assertIn("gui", self.s.trace("x", 1, [0])["status"]["not_drawn"])

    def test_delay(self):
        self.open("eff020213_0", PositionX=960., PositionY=540., ScaleX=1., ScaleY=1., ParticleNum=6., Size=2.)
        x = []
        for delay in (10, 0):
            self.s.set("x", "emitters", 1, "AngularVelocity2DDelayFrame", {"delayFrame": [delay, 0]})
            r = self.s.trace("x", 1, [0, 2, 9, 10, 11], limit=1)
            self.assertEqual([s["count"] for s in r["samples"]], [6] * 5)
            x.append([s["particles"][0]["screen"]["xy"][0] for s in r["samples"]])
        self.assertEqual(x[0][:-1], [x[0][0]] * 4)
        self.assertNotEqual(x[0][0], x[1][1])
        self.assertAlmostEqual(x[0][-1], x[1][1], places=4)

    def test_launch(self):
        self.open("11_ms512001_0042_000_2d")
        for i in (0, 1):
            r = self.s.trace("x", i, [3], fields=["sizeMultiplier"])
            sample = r["samples"][0]
            self.assertEqual(sample["count"], 1)
            self.assertEqual(len(sample["draws"]), 3)
            self.assertTrue(all(d["screen_space"] for d in sample["draws"]))
            self.assertIn("2D PtLife", str(r["status"]["approximations"]))
            self.assertNotIn("screen", sample["particles"][0])
            self.assertGreater(sample["particles"][0]["record"]["sizeMultiplier"][0], 0)
        with tempfile.TemporaryDirectory() as out:
            r = self.s.render("x", [3], out, only=[0], size=(640, 360), fit="none")
        self.assertFalse(r["not_drawn"])
        self.assertGreater(r["images"][0]["pixels"]["pixels_changed"], 10)


if __name__ == "__main__":
    unittest.main()
