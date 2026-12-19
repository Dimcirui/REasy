"""Preview parameters, formula readers, CPU, GPU, child and MCP checks on stock Wilds files."""
from __future__ import annotations

import json
import unittest

from stock import Stock, VERSION
from check_catalog import stdio
from file_handlers.efx.codec import write_effect
from file_handlers.efx.editor.scene_parameters import ParameterDialog
from file_handlers.efx.playback.parameters import curves, describe
from file_handlers.efx.schema import name_hash
from tools.efx_mcp.metrics import timeline
from tools.efx_mcp.scene import inputs


class ParameterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.session = cls.stock.session

    def load(self, name):
        raw = self.stock.load(self.stock.named(name))
        return self.session.documents["x"].document.effect, raw

    def test_input(self):
        effect, _ = self.load("11_guide_002")
        for bad in ({"color_N": [1, 2, 3]}, {"color_N": [0, 0, 0, 256]}, {"IsBlue": 0},
                    {"Route_posX": True}, {"Route_posX": float("nan")}, {"Route_posX": {}},
                    {"Route_posX": {"0": 1, 0: 2}}, {"IsBlue": {"-1": True}}, {"other": 1}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                curves(effect, bad)
        with self.assertRaises(ValueError):
            inputs(5965310, {"parameters": {}})
        with self.assertRaises(ValueError):
            inputs(VERSION, {"parameters": []})
        other, _ = self.load("11_em_fallivy_01")
        with self.assertRaisesRegex(ValueError, "joint name"):
            curves(other, {"L_01": 0})

    def test_partial_rig(self):
        self.load("11_em0160_00_000")
        a, b = (self.session.simulate("x", frames=6, only=[7], scene=s)["emitters"][0]
                for s in ({}, {"joints": {"L_BladeU3": {0: [0, 0, 0]}}}))
        self.assertIn("L_WingL0", a["status"]["missing_joints"])
        self.assertIn("L_BladeU3", b["status"]["joint_names"])
        self.assertEqual(b["status"]["missing_joints"], ["L_WingL0"])

    def test_joint(self):
        effect, raw = self.load("11_em_ivytrap_00")
        self.assertEqual(sum(len(p["readers"]) for p in describe(effect)["parameters"]), 12)
        scene = {"parameters": {"Chest": {3: "A", 11: "B", 17: "absent"}},
                 "joints": {"A": {0: [-1, 2, 0], 7: [-3, 2, 0]}, "B": {0: [3, 4, 0]}}}
        rows = self.session.trace("x", 1, [0, 7, 11, 17], scene=scene, ribbons=True)["samples"]
        self.assertEqual([r["terminal_joint"]["name"] for r in rows], [None, "A", "B", "absent"])
        self.assertEqual([r["terminal_joint"]["bound"] for r in rows], [False, True, True, False])
        first = rows[0]["particles"][0]["ribbon"]["terminal"]
        for row, delta in zip(rows[1:], ((-3, 2, 0), (3, 4, 0), (0, 0, 0)), strict=True):
            ribbon = row["particles"][0]["ribbon"]
            for a, b, shift in zip(first, ribbon["terminal"], delta, strict=True):
                self.assertAlmostEqual(a + shift, b, places=5)
        self.assertEqual(write_effect(effect), raw)

    def test_dialog(self):
        effect, raw = self.load("11_guide_002")
        dialog = ParameterDialog(None, effect, {"IsBlue": True})
        self.assertEqual(dialog.edits["IsBlue"].text(), "true")
        dialog.reset()
        dialog.edits["color_N"].setText("0")
        dialog.accept()
        self.assertTrue(dialog.warning.text())
        dialog.edits["color_N"].clear()
        dialog.edits["IsBlue"].setText('{"3": true}')
        dialog.accept()
        self.assertEqual(dialog.selected, {"IsBlue": {"3": True}})
        self.assertEqual(write_effect(effect), raw)
        dialog.deleteLater()
        rows = describe(effect)
        self.assertTrue(any(y["scope"] == "$root#0.0" for x in rows["parameters"] for y in x["readers"]))

    def test_threshold(self):
        effect, raw = self.load("11_gm577_000_02")
        res = self.session.simulate("x", frames=18, every=12, only=[28],
                                    scene={"parameters": {"Charge": {"0": 0, "8": 1}}})
        self.assertEqual(res["emitters"][0]["first_frame"], 8)
        self.assertEqual(write_effect(effect), raw)
        self.assertIsNone(self.session.simulate("x", frames=18, only=[28])["emitters"][0]["first_frame"])

    def test_color_switch(self):
        effect, raw = self.load("11_guide_002")
        values = {"IsBlue": {"7": True}, "color_N": {1: [55, 33, 44, 255], 7: [255, 233, 144, 255]},
                  "colorR_N": [0, 90, 123, 255]}
        rows = self.session.trace("x", 2, [0, 1, 4, 7, 9], scene={"parameters": values}, fields=["*"])["samples"]
        self.assertEqual([r["parameters"]["IsBlue"] for r in rows], [False, False, False, True, True])
        self.assertEqual(rows[0]["parameters"]["color_N"], [85, 216, 44, 255])
        self.assertEqual(rows[2]["parameters"]["color_N"], [155, 133, 94, 255])
        self.assertEqual([r["particles"][0]["record"]["color"][:3] for r in rows[1:]],
                         [[55, 33, 44], [155, 133, 94], [0, 89, 123], [0, 89, 123]])
        self.assertEqual(write_effect(effect), raw)

    def test_gpu(self):
        effect, raw = self.load("11_guide_005")
        values = {"color_N": {1: [249, 0, 0, 255], 5: [0, 0, 249, 255]}, "IsBlue": {6: True}}
        rows = self.session.trace("x", 1, [1, 3, 5, 6], scene={"parameters": values, "stable_slots": True},
                                  gpu_items=["TypeGpuBillboard"])["samples"]
        packed = [r["gpu_items"]["TypeGpuBillboard"]["u32"][0] for r in rows]
        self.assertEqual([list(q.to_bytes(4, "little"))[:3] for q in packed],
                         [[249, 0, 0], [125, 0, 125], [0, 0, 249], [48, 48, 255]])
        self.assertEqual(write_effect(effect), raw)

    def test_pause(self):
        self.load("11_it07_101")
        result = self.session.compare("x", 1, [2, 4, 6, 8, 10],
                                      [{"scene": {"parameters": {"ChargeRate": 0}}}], repeat=False,
                                      actions={3: "pause", 6: "resume"},
                                      scene={"lights": True, "parameters": {"ChargeRate": {0: 0, 10: 1}}})
        json.dumps(result, allow_nan=False)
        self.assertEqual([s["parameters"]["ChargeRate"] for s in result["base"]["samples"]], [.2, .2, .6, .8, 1.])
        changes = result["variants"][0]["samples"][3]["changes"]
        self.assertIn("parameters.ChargeRate", changes)
        self.assertIn("record.color", changes)

    def test_inferred(self):
        effect, raw = self.load("11_guide_005")
        info = self.session.parameters("x")
        self.assertEqual([r["inferred_name"] for r in info["undeclared"]], ["Route_posX", "Route_posY", "Route_posZ"])
        # Type 2 reads attractPosition. Type 0 selects the attractOffset formulas.
        r = self.session.compare("x", 2, [45, 48], [
            {"edits": [{"item": "Attractor", "values": {"attractPosType": 0}}]},
            {"edits": [{"item": "Attractor", "values": {"attractPosType": 0}}],
             "scene": {"parameters": {"Route_posX": {47: 0, 55: 4}}}}],
            scene={"stable_slots": True}, repeat=False)
        a, b = [v["samples"] for v in r["variants"]]
        self.assertEqual(a[0]["stats"], b[0]["stats"])
        self.assertNotEqual(a[1]["stats"]["mean"], b[1]["stats"]["mean"])
        self.assertEqual(write_effect(effect), raw)

    def test_child(self):
        effect, raw = self.load("11_em1023_00_010")
        doc = self.session.documents["x"]
        snapshots = []

        def observe(now, play):
            children = next(r.track for r in play.runs if r.track.index == 2).launch.plays[0][1]
            p = children[0].parameters
            key = name_hash("Length")
            snapshots.append((p.values[key], p.motion.parameters[key][0], p.held[key]["value"]))

        timeline(doc.document, self.session._host(doc), 6, 0, observe=observe, parameters={"Length": {2: 20, 4: 10}})
        self.assertEqual(snapshots, [(n,) * 3 for n in (5, 5, 20, 15, 10, 10)])
        self.assertEqual(write_effect(effect), raw)

    def test_stdio(self):
        _, listing, result = stdio(
            ("efx_open", dict(path="pak://11_it07_101", name="x", summary=True)),
            ("efx_parameters", dict(name="x")),
            ("efx_trace", dict(name="x", container=1, frames=[5, 8, 10],
                               scene={"lights": True, "parameters": {"ChargeRate": {"0": 0, "10": 1}}})))
        self.assertEqual(listing["parameters"][0]["name"], "ChargeRate")
        self.assertIn("noDraw.alpha", [ref["slot"] for ref in listing["parameters"][0]["readers"]])
        for row, alpha in zip(result["samples"], (31, 130, 255), strict=True):
            self.assertAlmostEqual(row["particles"][0]["lights"][0]["candela"], 10 * alpha / 255)


if __name__ == "__main__":
    unittest.main()
