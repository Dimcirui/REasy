"""Explicit Wilds PtCollisionInfluence experiments on stock shell cases."""
from __future__ import annotations

import json
import tempfile
import unittest

from stock import Stock, VERSION
from file_handlers.efx.codec import write_effect
from file_handlers.efx.motion.influence import GROUPS, HASHES, ITEM, binding, choices, material
from tools.efx_mcp.scene import inputs


SCENE = dict(stable_slots=True, owner={"0": [0, 1, 0]})


class InfluenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.session = cls.stock.session

    def load(self, name="11_it08_199"):
        return self.stock.load(self.stock.named(name))

    def trace(self, name, slots=(30, 31, 32, 40), index=3, **kw):
        scene = dict(SCENE, collision_material=name, **kw)
        data = self.session.trace("x", index, list(slots), fields=["rotation", "gravity", "velocity"], scene=scene)
        json.dumps(data, allow_nan=False)
        return data["status"], data["samples"]

    def test_table(self):
        self.assertEqual(20, len(set(HASHES.values())))
        self.assertEqual(1320037105, material("Water"))
        for version, value in ((VERSION, "water"), (VERSION, True), (VERSION, "#12345xyz"), (5965310, "Sand")):
            with self.assertRaisesRegex(ValueError, "collision_material"):
                inputs(version, dict(collision_material=value))
        for stem in ("11_it08_199", "11_it09_199", "11_it12_004", "11_it12_196", "11_it12_199", "11_it13_196"):
            self.load(stem)
            effect = self.session.documents["x"].document.effect
            items = [it for e in effect.emitters for it in e.items if it.type == ITEM]
            self.assertEqual(2 if stem in ("11_it12_004", "11_it13_196") else 1, len(items))
            for item in items:
                fields = item.fields | item.extras
                self.assertEqual(list(GROUPS), choices(fields))
                self.assertIsNone(binding(fields, "#01234567"))
                self.assertIsNone(binding(fields | {"layerHash": 1}, "Water"))
                self.assertEqual(0.5, binding(fields, f"#{HASHES['Water']:08x}")["velocity"])

    def test_response(self):
        raw = self.load()
        missing, off = self.trace(None)
        self.assertIn(ITEM, missing["scene_missing"])
        self.assertEqual(list(GROUPS), off[0]["collision_influence"]["groups"])
        self.assertIsNone(off[0]["collision_influence"]["selected"])
        status, water = self.trace("Water")
        self.assertNotIn(ITEM, status["scene_missing"])
        self.assertTrue(any(ITEM in note for note in status["approximations"]))
        for material_name, options in (("#01234567", {}), ("Water", {"ground": None})):
            self.assertIn(ITEM, self.trace(material_name, [30], **options)[0]["scene_missing"])
        soil, sand = (self.trace(name)[1] for name in ("Soil", "Sand"))
        for a, b in zip(off, soil):
            self.assertEqual(a["particles"][0]["record"], b["particles"][0]["record"])
            self.assertEqual(a["particles"][0]["world"], b["particles"][0]["world"])
        first, next_tick, after, last = (s["particles"][0] for s in water)
        self.assertTrue(first["collision_influence"]["pending"])
        applied = next_tick["collision_influence"]
        self.assertEqual(1, applied["hits"])
        self.assertAlmostEqual(0, applied["point"][1])
        self.assertEqual(applied, last["collision_influence"])
        self.assertEqual(first["record"]["velocity"][0] * .5, next_tick["record"]["velocity"][0])
        self.assertAlmostEqual(first["record"]["gravity"] * .4, next_tick["record"]["gravity"])
        self.assertEqual(next_tick["world"], soil[1]["particles"][0]["world"])
        self.assertLess(after["world"][0], soil[2]["particles"][0]["world"][0])
        self.assertLess(sand[2]["particles"][0]["world"][0], after["world"][0])
        self.assertEqual(sand[1]["particles"][0]["record"]["rotation"],
                         sand[3]["particles"][0]["record"]["rotation"])
        self.assertEqual(raw, write_effect(self.session.documents["x"].document.effect))

    def test_sphere_and_solid(self):
        self.load("11_it12_004")
        _, rows = self.trace("Ivy", [10, 29, 30, 31], 11)
        before, wait, cast, hit = (s["particles"][0]["collision_influence"] for s in rows)
        self.assertAlmostEqual(.05, before["radius"])
        self.assertFalse(wait["pending"])
        self.assertTrue(cast["pending"])
        self.assertEqual(1, hit["hits"])
        self.load()
        triangle = [[-6, 0, -6], [0, 0, 6], [6, 0, -6]]
        status, rows = self.trace("Mud", [31], ground=None, triangles=[triangle])
        self.assertNotIn(ITEM, status["scene_missing"])
        self.assertEqual(1, rows[0]["particles"][0]["collision_influence"]["hits"])

    def test_compare(self):
        self.load()
        with tempfile.TemporaryDirectory() as out:
            report = self.session.compare(
                "x", 3, [30, 32, 34], [dict(scene=dict(collision_material="Sand"))], out=out,
                scene=SCENE | dict(collision_material="Water"), limit=1,
                render=dict(width=576, height=324, yaw=0, pitch=0, position=[1.925, -.133, 1.22],
                            exposure=2., background=[120, 130, 140], only=[3]))
        for row in (report["base"], report["repeat"], *report["variants"]):
            self.assertFalse(row["not_drawn"])
            for sample in row["samples"]:
                self.assertFalse(sample["image"]["failures"] or sample["image"]["missing_textures"])
        self.assertFalse(any(s["pixels"]["changed"] for s in report["repeat"]["samples"]))
        before, after, final = report["variants"][0]["samples"]
        self.assertFalse(before["pixels"]["changed"])
        self.assertGreater(after["pixels"]["changed"], 0)
        self.assertGreater(final["pixels"]["changed"], 0)


if __name__ == "__main__":
    unittest.main()
