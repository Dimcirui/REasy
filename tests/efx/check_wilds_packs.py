"""The Wilds shader list contains both current and older VSDF versions."""
from __future__ import annotations

import tempfile
import unittest

from stock import Stock, VERSION
from file_handlers.efx.codec import write_effect
from file_handlers.efx.motion.draws import Packs
from file_handlers.efx.motion.rules import motion_rules
from tools.efx_mcp.metrics import timeline
from tools.efx_mcp.scene import inputs


class PackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.s = cls.stock.session

    def test_current_first(self):
        rule = motion_rules(VERSION)["draw"]
        path = "natives/stm/art/vfx/vsdf/billboard3dcutoutdlri.vsdf"
        for options, expected in (([".250206180", ".240906215"], ".250206180"),
                                  ([".240906215"], ".240906215"), ([], ".250206180")):
            asked = []
            def found(p):
                asked.append(p)
                return p.removeprefix(path) in options
            p = Packs(rule, lambda name: None, found)
            p.paths[42] = path + ".250206180"
            for _ in range(3):
                self.assertEqual(p.path(42), path + expected)
            self.assertEqual(len(asked), 1 if ".250206180" in options else 2)

    def test_stock(self):
        raw = self.stock.load(self.stock.named("11_em0078_00_706"))
        trace = self.s.trace("x", 39, [15])
        draw, = trace["samples"][0]["draws"]
        self.assertTrue(draw["pack"].endswith("billboard3ddlacfm.vsdf.240906215"))
        self.assertEqual(draw["program"], 3352400810)
        self.assertEqual(draw["atlas_program"], 2756414089)
        with tempfile.TemporaryDirectory() as out:
            r = self.s.render("x", [15, 34], out, only=[39], lighting_samples=1, fit="all", size=(480, 270))
            self.assertFalse(r["not_drawn"])
            for q in r["images"]:
                self.assertFalse(q.get("error"))
                self.assertEqual(q["particle_lighting"][0]["family"], "atlas")
                self.assertGreater(q["pixels"]["pixels_changed"], 30)
        self.assertEqual(write_effect(self.s.documents["x"].document.effect), raw)

    def test_charge(self):
        self.stock.load(self.stock.named("11_gm577_000_02"))
        held = self.s.documents["x"]

        def legacy(parameters):
            t = timeline(held.document, self.s._host(held), 30, 0, packs=True,
                         **inputs(VERSION, dict(parameters=parameters))[0])
            return {draw.pack.split("/")[-1] for frame in t.draws for draw in frame
                    if draw.pack.endswith(".240906215")}

        self.assertFalse(legacy(dict(ChargeCount=3.)))
        self.assertEqual(legacy(dict(Charge=1.)), {"polygonpd.vsdf.240906215", "polygontfpd.vsdf.240906215"})


if __name__ == "__main__":
    unittest.main()
