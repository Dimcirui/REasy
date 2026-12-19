"""Wilds DrawSubscene links. Runs against local PAKs and the Stage's resident D3D device."""
from __future__ import annotations

import json
import tempfile
import unittest

from stock import Stock
from file_handlers.efx.errors import EfxFormatError
from file_handlers.efx.motion.linked import SUBSCENE, subscenes
from file_handlers.rtex import read_rtex
from tools.efx_mcp.compare import image_delta
from tools.efx_mcp.scene import inputs

SOURCE = "11_gm650_000_01_ss"
RECEIVER = "11_gm650_000_00"


class SubsceneTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.s = cls.stock.session

    def setUp(self):
        self.stock.load(self.stock.named(RECEIVER))

    def test_target(self):
        raw = self.s._host(self.s.documents["x"]).resolve_resource(SUBSCENE)
        target = read_rtex(raw[1])
        self.assertEqual((target.form, target.size), (26, (960, 540)))
        self.assertTrue(target.set("RenderTargetView"))

    def test_validation(self):
        for bad in ("x", [""], [3], ["a/b", "A\\B"]):
            with self.assertRaises(ValueError):
                inputs(5571972, dict(subscene_sources=bad))
        with self.assertRaises(ValueError):
            inputs(5965310, dict(subscene_sources=["x"]))
        for effect in (None, self.s.documents["x"].document.effect):
            with self.assertRaises(EfxFormatError):
                tuple(subscenes(["path"], lambda path: effect))

    def test_trace(self):
        self.stock.load(self.stock.named(SOURCE), "producer")
        scene = dict(subscene_sources=["doc://producer", "pak://11_it05_ss"], decals=True)
        report = self.s.trace("x", 1, [12, 90, 120], scene=scene)
        json.dumps(report, allow_nan=False)
        early, both, late = report["samples"]
        self.assertEqual([len(row["subscene_draws"]) for row in (early, both, late)], [3, 4, 1])
        self.assertEqual(late["subscene_draws"][0]["source"], "doc://producer")
        self.assertEqual(late["subscene_draws"][0]["track"], 1)
        self.assertTrue(any(d["track"] == 1 for d in early["subscene_draws"]))
        self.assertEqual(late["draws"], [])
        self.s.set("producer", "emitters", 1, "Spawn", {"emitterDelayFrame.s": 0, "emitterDelayFrame.r": 0})
        edited, = self.s.trace("x", 1, [12], scene=scene)["samples"]
        self.assertEqual(len(edited["subscene_draws"]), 4)
        self.assertEqual(edited["particles"], early["particles"])

    def test_seek(self):
        with tempfile.TemporaryDirectory() as out:
            options = dict(fit="all", only=[1], size=(640, 360), yaw=5, pitch=-54)
            scene = dict(decals=True, subscene_sources=["pak://" + SOURCE])
            linked = self.s.render("x", [180, 12], out + "/linked", scene=scene, **options)
            self.assertFalse(linked["not_drawn"])
            late, early = linked["images"]
            self.assertEqual(late["draws"]["subscene_draws"], 1)
            self.assertEqual(early["draws"]["subscene_draws"], 0)
            options["position"] = late["camera"]["position"]
            control = self.s.render("x", [12, 180], out + "/control", scene=dict(decals=True), **options)
            self.assertFalse(control["not_drawn"])
            before, after = control["images"]
            self.assertEqual(image_delta(early, before, None, 0)["changed"], 0)
            self.assertGreater(image_delta(late, after, None, 0)["changed"], 100)


if __name__ == "__main__":
    unittest.main()
