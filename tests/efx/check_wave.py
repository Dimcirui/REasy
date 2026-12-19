"""Exercise the static Wilds wave pre-transform, including the material rows used by the CS."""
from __future__ import annotations

import tempfile
import unittest

from stock import VERSION
from file_handlers.efx.motion.rules import motion_rules
from tools.efx_mcp.session import Session


class WaveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = Session()

    def test_programs(self):
        self.assertNotIn("files", motion_rules(5965310)["draw"]["mesh"]["normals"])
        self.assertIn("files", motion_rules(VERSION)["draw"]["mesh"]["normals"])
        for stem, indices in (("11_em0046_00_600", [2]), ("11_em0157_00_100", [3]),
                              ("11_em0157_00_102", [2, 3, 4, 15]), ("11_em0157_00_109", [13]),
                              ("11_evc0019_50_074", [24]), ("11_evc0019_50_093", [11])):
            self.s.open("pak://" + stem, "x", summary=True)
            for i in indices:
                with self.subTest(stem=stem, index=i):
                    trace = self.s.trace("x", i, [*range(12), 30], limit=1)
                    self.assertFalse(trace["status"]["not_drawn"])
                    draws = [d for f in trace["samples"] for d in f["draws"]]
                    self.assertTrue(draws)
                    self.assertEqual({d["program"] for d in draws}, {"ForwardPreTransformVfx"})
                    self.assertIn("DPGI", str(trace["status"]["approximations"]))

    def test_wave(self):
        self.s.open("pak://11_em0157_00_100", "x", summary=True)
        def material(name, value):
            return dict(op="set_material", item="TypeMesh", parameter=name, value=value)

        variants = [dict(edits=[dict(item="TypeMesh", values={"recalculateNormals": 0})]),
                    dict(edits=[material("DisplacementMap", "systems/rendering/NullBlack.tex")]),
                    dict(edits=[material("WaveControl", [0.5, 0., 0., 0.])])]
        with tempfile.TemporaryDirectory() as out:
            comparison = self.s.compare("x", 3, [5, 15, 32], variants, out=out, render=dict(
                pitch=-35, yaw=20, checkerboard=True, position=[4.0344, 8.2595, 11.8344]))
        for entry in [comparison["base"], comparison["repeat"], *comparison["variants"]]:
            self.assertFalse(entry["not_drawn"])
            for sample in entry["samples"]:
                self.assertFalse(sample["image"]["failures"])
        self.assertTrue(all(not s["pixels"]["changed"] for s in comparison["repeat"]["samples"]))
        static, black, control = comparison["variants"]
        self.assertTrue(static["samples"][-1]["draw_metadata_changed"])
        self.assertIn("material[19].lanes", control["samples"][-1]["changes"])
        for entry in (static, black, control):
            self.assertGreater(entry["samples"][-1]["pixels"]["outside_repeat"], 100)
        self.assertEqual(black["samples"][0]["pixels"]["changed"], 0)


if __name__ == "__main__":
    unittest.main()
