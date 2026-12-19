"""Cross-document Wilds script property experiments through the MCP session and its stdio entry point."""
from __future__ import annotations

import tempfile
import unittest

from stock import Stock, VERSION
from check_catalog import stdio
from file_handlers.efx.codec import write_effect
from file_handlers.efx.document import EfxDocument
from tools.efx_mcp.session import AgentError

DONOR = "11_em0166_00_130"
TARGETS = [("11_em0166_00_004", 3), ("11_em0166_00_017", 2)]
PAIR = ["Mesh", "Material"]


class PropertyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.session = cls.stock.session

    def load(self, stem, name="x"):
        return self.stock.load(self.stock.named(stem), name)

    def data(self, name="x"):
        return write_effect(self.session.documents[name].document.effect)

    def test_missing_resources(self):
        source = self.load(DONOR, "r")
        donor = self.session.behavior("r", 3)
        for stem, index in TARGETS:
            with self.subTest(stem=stem):
                original = self.load(stem)
                old = self.session.behavior("x", index)
                self.assertNotIn("Mesh", old["property_names"])
                op = self.session.copy_behavior("x", index, "r", 3, PAIR[::-1])
                self.assertEqual(op["undo_steps"], 1)
                after = self.session.behavior("x", index)
                self.assertEqual(after["property_names"], donor["property_names"])
                self.assertEqual(after["values"], {k: donor["values"][k] for k in PAIR} | old["values"])
                self.assertTrue(self.session.validate("x")["valid"])
                result = self.data()
                reread = EfxDocument.read(result, VERSION)
                self.assertEqual(write_effect(reread.effect), result)
                t = self.session.trace("x", index, [0, 9], scene=dict(clusters=True))
                a, b = [s["particles"][0]["clusters"][0]["motion"] for s in t["samples"]]
                self.assertEqual((a["matched"], a["channels"], a["frame"]), (17, 20, 90))
                self.assertNotEqual(a["frame"], b["frame"])
                with tempfile.TemporaryDirectory() as out:
                    r = self.session.render("x", [0, 8, 22], out, size=(480, 270), yaw=5, pitch=-20, only=[index],
                                            scene=dict(clusters=True, stable_slots=True, ground=None))
                    for image in r["images"]:
                        self.assertEqual(image["draws"]["clusters"], 1)
                        self.assertGreater(image["pixels"]["pixels_off_border"], 100)
                        self.assertFalse(image["failures"] or image["not_drawn"] or image["missing_textures"])
                self.session.undo("x")
                self.assertEqual(self.data(), original)
                self.session.redo("x")
                self.assertEqual(self.data(), result)
                self.assertEqual(self.data("r"), source)

    def test_nested(self):
        original = self.load("11_em0166_00_131")
        source = self.load("11_egm0003_50_000", "r")
        scope = "$root#0.0"
        self.session.batch("x", 0, [dict(op="copy_behavior", source="r", source_container=0,
                                         properties=["MeshSettingParam"], scope=scope),
                                    dict(op="set_behavior", values={"MeshSettingParam.SandBlend": .25}, scope=scope)])
        self.assertEqual(self.session.behavior("x", 0, scope=scope)["values"]["MeshSettingParam.SandBlend"], .25)
        self.assertEqual(self.data("r"), source)
        self.session.undo("x")
        self.assertEqual(self.data(), original)

    def test_same_document_scratch(self):
        original = self.load("11_gm151_000_00")
        recipe = [dict(op="set_behavior", container=2, values={"StartFrame.s": 33}),
                  dict(op="copy_behavior", source="x", source_container=2, properties=["StartFrame"])]
        r = self.session.compare("x", 1, [0], [dict(edits=recipe)], scene=dict(clusters=True))
        change = r["variants"][0]["samples"][0]["changes"]["clusters[0].motion.start"]
        self.assertEqual(change["after"], 33)
        self.assertEqual(self.data(), original)
        self.assertEqual(self.session.batch("x", 1, recipe)["undo_steps"], 1)
        self.assertEqual(self.session.behavior("x", 1)["values"]["StartFrame.s"], 33)
        self.session.undo("x")
        self.assertEqual(self.data(), original)

    def test_refuse(self):
        original = self.load(TARGETS[0][0])
        self.load(DONOR, "r")
        self.load("11_cm_grassburn_fire", "z")
        for name, index, props in (("r", 3, ["Mesh", "NoMatch"]), ("r", 3, []), ("r", 3, ["Mesh", "Mesh"]),
                                   ("r", 3, ["StartFrame.s"]), ("z", 4, ["DecalPrefab"]), ("missing", 3, PAIR)):
            with self.assertRaises(AgentError):
                self.session.batch("x", 3, [dict(op="set_behavior", values={"StartFrame.s": 7}),
                                            dict(op="copy_behavior", source=name, source_container=index,
                                                 properties=props)])
            self.assertEqual(self.session.documents["x"].document.undo_stack.index(), 0)
            self.assertEqual(self.data(), original)

    def test_stdio(self):
        _, _, donor, result, after = stdio(
            ("efx_open", dict(name="x", path="pak://" + TARGETS[0][0], summary=True)),
            ("efx_open", dict(name="r", path="pak://11_em0166_00_131", summary=True)),
            ("efx_behavior", dict(name="r", container=0, scope="$root#0.0")),
            ("efx_copy_behavior", dict(name="x", container=3, source="r", source_container=0,
                                       source_scope="$root#0.0", properties=PAIR)),
            ("efx_behavior", dict(name="x", container=3)))
        self.assertEqual(result["undo_steps"], 1)
        self.assertEqual(after["values"]["Mesh"], donor["values"]["Mesh"])
        self.assertNotEqual(after["values"]["Motion"], donor["values"]["Motion"])


if __name__ == "__main__":
    unittest.main()
