"""Wilds Stage command constants, emitter clips, expressions and nested tracks."""
from __future__ import annotations

import unittest

from check_catalog import stdio
from tools.efx_mcp.session import AgentError, Session


class ConstantTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = Session()

    def read(self, stem, index, frames, **options):
        self.s.open("pak://" + stem, "x", summary=True)
        return self.s.trace("x", index, frames, limit=1, **options)["samples"]

    def test_families(self):
        for stem, index, size, member in (("11_it01_902", 7, 352, "depthBias"),
                                           ("eff000130_0", 1, 272, "cbTexEVPow2"),
                                           ("11_em0157_00_100", 3, 144, "cbPrimMeshStochasticAlphaCoverage"),
                                           ("11_em0022_00_310", 23, 144, "cbPrimMeshStochasticAlphaCoverage")):
            with self.subTest(stem=stem):
                row, = self.read(stem, index, [5], constants=[member, "bogus"])
                self.assertEqual(row["constant_source"]["size"], size)
                self.assertEqual(row["constant_source"]["unmatched"], ["bogus"])
                self.assertEqual(row["constants"][member]["offset"], 0)
        row, = self.read("11_ms512001_0042_000_2d", 0, [5], constants=["*"])
        self.assertTrue(all(d["nested"] for d in row["draws"]))
        self.assertNotIn("constants", row)
        with self.assertRaises(AgentError):
            self.s.trace("x", 0, [0], constants=["*"], check_draws=False)

    def test_clip_with_delay(self):
        key = "cbEmissiveRate"
        before, first, middle, last = self.read("11_evc0019_50_084", 2, [4, 5, 30, 70], constants=[key])
        self.assertNotIn("constants", before)
        self.assertEqual(first["constants"][key], dict(offset=268, f32=[1.5], u32=[0x3fc00000]))
        self.assertAlmostEqual(middle["constants"][key]["f32"][0], 1.5 - 25 / 130, places=5)
        self.assertEqual(last["constants"][key]["f32"], [1.])

    def test_expression(self):
        key = "cbEmissiveRate"
        a, b = self.read("11_gm504_000_03_01", 1, [40, 120], constants=[key])
        self.assertAlmostEqual(a["constants"][key]["f32"][0], 1.7, places=5)
        self.assertAlmostEqual(b["constants"][key]["f32"][0], 1.2712, places=4)

    def test_compare(self):
        self.s.open("pak://11_evc2030_50_015", "x", summary=True)
        edit = dict(op="set_clip", item="TypePolygonClip", track="colorRate", action="replace",
                    keys=[dict(frame=0, value=0.), dict(frame=31, value=0.)])
        r = self.s.compare("x", 27, [1, 15, 32], [dict(edits=[edit])], constants=["*"])
        self.assertFalse(any(s["changes"] for s in r["repeat"]["samples"]))
        for sample in r["variants"][0]["samples"]:
            self.assertEqual(list(sample["changes"]), ["constants.cbEmissiveRate"])
            change = sample["changes"]["constants.cbEmissiveRate"]
            self.assertEqual(change["after"]["f32"], [0.])
            self.assertEqual(change["before"]["u32"], change["xor"])

    def test_protocol(self):
        _, trace, compare = stdio(
            ("efx_open", dict(path="pak://eff000130_0", name="x", summary=True)),
            ("efx_trace", dict(name="x", container=1, frames=[2], constants=["cbEffect2DFlags"])),
            ("efx_compare", dict(name="x", container=1, frames=[2], constants=["cbEffect2DFlags"],
                                 variants=[dict(edits=[])], repeat=False)))
        self.assertEqual(trace["samples"][0]["constants"], compare["base"]["samples"][0]["constants"])


if __name__ == "__main__":
    unittest.main()
