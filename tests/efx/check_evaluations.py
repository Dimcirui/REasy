"""Recorded expression results, typed instance values, gated formulas and GPU packing."""
from __future__ import annotations

import json
import unittest

from stock import Stock
from check_catalog import stdio
from tools.efx_mcp.session import AgentError


class EvaluationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.session = cls.stock.session

    def load(self, name):
        return self.stock.load(self.stock.named(name))

    def test_unchanged(self):
        self.load("11_it07_101")
        frames = [0, 3, 8, 10]
        scene = {"lights": True, "parameters": {"ChargeRate": {0: 0, 10: 1}}}
        a = self.session.trace("x", 1, frames, scene=scene, fields=["*"])
        b = self.session.trace("x", 1, frames, scene=scene, expressions=["noDraw.alpha", "other"],
                               instances=["TypeNoDraw.color", "missing"], fields=["*"])
        layout = b.pop("evaluation_layout")
        self.assertEqual(layout["unmatched_instances"], ["missing"])
        self.assertEqual(layout["unmatched_expressions"], ["other"])
        key = "TypeNoDrawExpression.noDraw.alpha"
        item = layout["expressions"][key]
        self.assertEqual(item["text"], "ChargeRate * ChargeRate * ChargeRate")
        self.assertEqual((item["first_frame"], item["last_frame"], item["evaluations"]), (0, 10, 11))
        for s, alpha in zip(b["samples"], [0, 6, 130, 255], strict=True):
            self.assertAlmostEqual(s.pop("expressions")[key][0][3], (s["frame"] / 10) ** 3, places=6)
            self.assertEqual(s.pop("instances"), {"TypeNoDraw": {"color": [[255, 64, 26, alpha]]}})
        self.assertEqual(a, b)

    def test_guard(self):
        self.load("11_guide_005")
        r = self.session.compare("x", 2, [44, 45, 48],
                                 [{"edits": [{"item": "Attractor", "values": {"attractPosType": 0}}]}],
                                 scene={"parameters": {"Route_posX": 3}, "stable_slots": True},
                                 expressions=["AttractorExpression"], instances=["Attractor"], repeat=False)
        a, b = r["base"], r["variants"][0]
        key = "AttractorExpression.attractor.attractOffsetX"
        self.assertEqual(a["evaluation_layout"]["expressions"][key]["evaluations"], 0)
        self.assertNotIn(key, a["samples"][-1]["expressions"])
        self.assertEqual(b["samples"][-1]["expressions"][key], [3])
        self.assertEqual(b["samples"][-1]["instances"]["Attractor"]["offset"], [3, 0, 0])
        self.assertIn("expressions." + key, b["samples"][-1]["changes"])
        self.assertIn("instances.Attractor.offset", b["samples"][-1]["changes"])
        self.assertIn("world", b["samples"][-1]["changes"])

    def test_range(self):
        self.load("11_ch03_085_0001")
        r = self.session.compare("x", 4, [3], [{"scene": {"parameters": {"SColor_A": [255, 0, 0, 255]}}}],
                                 expressions=["*"], instances=["TypeRibbonChain.range"], repeat=False)
        json.dumps(r, allow_nan=False)
        delta = r["variants"][0]["samples"][0]["changes"]
        self.assertIn("expressions.TypeRibbonChainExpression.blendType.colorRange", delta)
        self.assertEqual(delta["instances.TypeRibbonChain.range"]["after"], [[255, 0, 0, 255]])
        self.assertNotIn("record.color", delta)

    def test_gpu(self):
        self.load("11_guide_005")
        r = self.session.trace("x", 1, [1, 3, 5], gpu_items=["TypeGpuBillboard"], instances=["TypeGpuBillboard.color"],
                               expressions=["TypeGpuBillboardExpression.blendType.color"],
                               scene={"parameters": {"IsBlue": {3: True}}, "stable_slots": True})
        for row in r["samples"]:
            held = row["instances"]["TypeGpuBillboard"]["color"][0]
            self.assertEqual(int.from_bytes(held, "little"), row["gpu_items"]["TypeGpuBillboard"]["u32"][0])
            self.assertEqual(len(row["expressions"]), 1)

    def test_validation(self):
        self.load("11_it01_902")
        for opts in (dict(expressions=True), dict(instances="*"), dict(expressions=[""])):
            with self.assertRaises(AgentError):
                self.session.trace("x", 7, [1], **opts)

    def test_stdio(self):
        _, result = stdio(
            ("efx_open", dict(path="pak://11_gm577_000_02", name="x", summary=True)),
            ("efx_trace", dict(name="x", container=28, frames=[3, 8], expressions=["SpawnExpression"],
                               instances=["*"], scene={"parameters": {"Charge": {"0": 0, "8": 1}}})))
        samples = result["samples"]
        self.assertEqual([s["expressions"]["SpawnExpression.spawn.spawnNum"] for s in samples], [[0], [1]])
        self.assertEqual([s["count"] for s in samples], [0, 1])


if __name__ == "__main__":
    unittest.main()
