"""Read, edit, undo and round-trip typed Wilds PtBehavior properties over MCP."""
from __future__ import annotations

import unittest

from stock import Stock
from check_catalog import stdio
from file_handlers.efx.codec import write_effect
from tools.efx_mcp.session import AgentError
from utils.hash_util import murmur3_hash_utf16le


class BehaviorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.session = cls.stock.session

    def load(self, stem="11_cm_grassburn_fire"):
        data = self.stock.load(self.stock.named(stem))
        self.doc = self.session.documents["x"].document
        return data

    def test_decal(self):
        data = self.load()
        fields = self.session.behavior("x", 4)
        self.assertEqual(fields["enums"]["AlphaMaskRangeAnimType"]["Normal"], 5)
        self.assertEqual(fields["types"]["Extent.y"], "Float3")
        self.assertEqual(fields["types"]["DecalPrefab"], "Prefab")
        path = "OtherMaterialParamater.OtherMaterialParamList.OtherMaterialParamList[22]."
        self.assertEqual(fields["values"][path + "VariableName"], "FlowScale_Texture")
        result = self.session.set_behavior("x", 4, {"ScaleXYZ.s": 1.5, "Extent.y": .25,
                                                    "BaseColorMod": [255, 0, 64, 128], path + "ValueF": 0.5,
                                                    path + "VariableName": "FlowScale_Gradient"})
        self.assertEqual(result["undo_steps"], 1)
        values = self.session.behavior("x", 4)["values"]
        self.assertEqual(values["BaseColorMod"], 0x804000ff)
        self.assertEqual(values["ScaleXYZ.s"], 1.5)
        self.assertEqual(values["ScaleXYZ.r"], fields["values"]["ScaleXYZ.r"])
        self.assertEqual(values[path + "VariableNameHash"], murmur3_hash_utf16le("FlowScale_Gradient") & 0xffffffff)
        self.assertEqual(values[path + "ValueF"], .5)
        self.assertTrue(self.session.validate("x")["valid"])
        self.session.undo("x")
        self.assertEqual(write_effect(self.doc.effect), data)

    def test_invalid(self):
        data = self.load()
        for values in [{"Missing": 2}, {"Priority": 1 << 40}, {"EnableUVRect": 2}, {"ScaleXYZ.s": 1.e40},
                       {"DecalPrefab": "ab\0c"}, {"BaseColorMod": [1, 2, 3, 256]}, {}]:
            with self.assertRaises(AgentError):
                self.session.batch("x", 4, [dict(op="set_behavior", values={"Extent.x": 3}),
                                            dict(op="set_behavior", values=values)])
        self.assertEqual(self.doc.undo_stack.index(), 0)
        self.assertEqual(write_effect(self.doc.effect), data)
        with self.assertRaises(AgentError):
            self.session.behavior("x", 4, scope="$root#3.5")
        with self.assertRaises(AgentError):
            self.session.behavior("x", 4, item="TypeNoDraw")

    def test_embedded(self):
        data = self.load("11_guide_001")
        nested = next(s for s in self.session.behavior("x")["scripts"] if s["title"] == "LIGHT")
        self.assertEqual((nested["scope"], nested["container"]), ("$root#0.0", 6))
        self.session.set_behavior("x", 6, {"Intensity": 65}, scope=nested["scope"])
        self.assertEqual(self.session.behavior("x", 6, scope=nested["scope"])["values"]["Intensity"], 65.)
        self.assertTrue(self.session.validate("x")["valid"])
        self.session.undo("x")
        self.assertEqual(write_effect(self.doc.effect), data)

    def test_pak_query(self):
        report = self.session.find_examples(contains="11_cm_grassburn_fire.",
                      where={"PtBehavior.DecalPrefab": {"contains": "11_burn_004"},
                             "PtBehavior.Extent.z": {"gt": .5}},
                      select=["PtBehavior.className", "PtBehavior.ScaleXYZ.s"])
        first = report["examples"][0]
        self.assertEqual(first["container"], 4)
        self.assertTrue(first["values"]["PtBehavior.className"].endswith("EffectDecal_V2"))
        self.assertAlmostEqual(first["values"]["PtBehavior.ScaleXYZ.s"], 1.45)

    def test_protocol(self):
        _, scripts, result, after = stdio(
            ("efx_open", dict(name="x", path="pak://11_cm_grassburn_fire", summary=True)),
            ("efx_behavior", dict(name="x")),
            ("efx_set_behavior", dict(name="x", container=4, values={"EmissiveIntensity": 7.})),
            ("efx_behavior", dict(name="x", container=4)))
        self.assertIn(4, [e["container"] for e in scripts["scripts"]])
        self.assertEqual(result["undo_steps"], 1)
        self.assertEqual(after["values"]["EmissiveIntensity"], 7.)


if __name__ == "__main__":
    unittest.main()
