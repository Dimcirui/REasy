"""Wilds PrimitiveSolidMaterialExpensive and the transparent PrimitiveMaterial control."""
from __future__ import annotations

import tempfile
import unittest

from stock import VERSION
from file_handlers.efx.motion.rules import motion_rules
from tools.efx_mcp.session import Session
from utils.hash_util import murmur3_hash_ascii


class SolidTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = Session()

    def test_programs(self):
        self.assertNotIn(22, motion_rules(5965310)["words"]["material"]["set_up"])
        self.assertIn(22, motion_rules(VERSION)["words"]["material"]["set_up"])
        for stem, index, program in (("11_em0046_00_200", 4, "RibbonGBuffer"),
                                     ("11_em0082_00_030", 16, "Billboard3DGBuffer"),
                                     ("11_evc1006_50_000_013", 44, "RibbonGBuffer"),
                                     ("11_em0159_00_307", 6, "RibbonGBufferInstancing"),
                                     ("11_em0159_00_307", 7, "Billboard3DGBufferInstancing"),
                                     ("11_egm0008_50_004", 4, "Billboard3D")):
            with self.subTest(stem=stem):
                self.s.open("pak://" + stem, "x", summary=True)
                trace = self.s.trace("x", index, list(range(12)), limit=1)
                self.assertFalse(trace["status"]["not_drawn"])
                draw = next(d for f in trace["samples"] for d in f["draws"])
                self.assertEqual(draw["program"], murmur3_hash_ascii(program))
                self.assertEqual(draw.get("layer"), "gbuffer" if "GBuffer" in program else None)

    def test_visible(self):
        self.s.open("pak://11_em0046_00_200", "x", summary=True)
        item = "TypeRibbonLengthMaterial"
        variants = [dict(edits=[dict(item=item, values={"material.enableDrawInGBuffer": 0})]),
                    dict(edits=[dict(op="set_material", item=item, parameter="EmissiveParam", value=[1, 0, 0, 1])])]
        with tempfile.TemporaryDirectory() as out:
            comparison = self.s.compare("x", 4, [9], variants, repeat=False, out=out, render=dict(yaw=20, pitch=-30))
            a, (forward, red) = comparison["base"], comparison["variants"]
            for entry in (a, forward, red):
                self.assertFalse(entry["not_drawn"])
                frame = entry["samples"][0]["image"]
                self.assertFalse(frame["failures"])
                self.assertGreater(frame["pixels"]["pixels_off_border"], 100)
            self.assertIn("DPGI", str(forward["status"]["approximations"]))
            self.assertTrue(forward["samples"][0]["draw_metadata_changed"])
            self.assertIn("material[0].lanes", red["samples"][0]["changes"])
            original = a["samples"][0]["image"]["pixels"]["mean_rgb"]
            edited = red["samples"][0]["image"]["pixels"]["mean_rgb"]
            self.assertLess(original[0], original[2])
            self.assertGreater(edited[0], edited[2])

    def test_ribbon_fit(self):
        self.s.open("pak://11_evc1006_50_000_013", "x", summary=True)
        with tempfile.TemporaryDirectory() as out:
            r = self.s.render("x", [5, 9, 16], out, only=[44], yaw=20, pitch=-30, fit="all", size=(640, 360))
        self.assertGreater(r["camera"]["extent"], 5)
        for image in r["images"]:
            self.assertEqual(image["particles"], 1)
            self.assertGreater(image["pixels"]["pixels_off_border"], 0)
            x, y, right, bottom = image["pixels"]["bounds"]
            self.assertTrue(0 < x < right < 639 and 0 < y < bottom < 359)


if __name__ == "__main__":
    unittest.main()
