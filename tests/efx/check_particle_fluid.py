"""Wilds particle-to-fluid and grid-to-Stage tests with the local PAKs."""

import json
import tempfile
import unittest

from stock import Stock
import fastparticles
from file_handlers.efx.motion.particle_fluid import SOURCE, SIMULATOR
from tools.efx_mcp.session import AgentError

STABLE = {"stable_slots": True}


@unittest.skipUnless(getattr(fastparticles, "PARTICLE_GRID", False), "rebuild fastparticles for the snapped plane")
class ParticleFluidTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.session = cls.stock.session

    def load(self, stem="11_em0162_00_055"):
        return self.stock.load(self.stock.named(stem))

    def trace(self, slot, frames, scene=None, **kw):
        data = self.session.trace("x", slot, frames, fluid=True, scene=STABLE | (scene or {}), **kw)
        json.dumps(data, allow_nan=False)
        return [s["fluid"] for s in data["samples"]]

    def test_sources(self):
        original = self.load()
        report = self.session.compare("x", 1, [5, 24], [
            {"edits": [{"container": 2, "item": SOURCE, "values": {"densityScale": 0.}}]},
            {"edits": [{"item": SIMULATOR, "values": {"sourceDensityScale": 0.}}]}], fluid=True, scene=STABLE)
        self.assertEqual(original, self.session.documents["x"].document.write())
        for tick, control in enumerate(report["repeat"]["samples"]):
            self.assertFalse(control["changes"])
            f = control["fluid"]
            self.assertEqual(f["sources"], [2])
            self.assertEqual(f["density"]["size"], [512, 512])
            self.assertEqual(f["velocity"]["size"], [256, 256])
            for key in ("source_density", "source_velocity", "source_pressure", "velocity", "density"):
                self.assertGreater(f[key]["nonzero"], 0)
                self.assertEqual(f[key]["invalid"], 0)
            a, b = (v["samples"][tick] for v in report["variants"])
            self.assertIn("fluid.source_density.nonzero", a["changes"])
            self.assertNotIn("fluid.source_density.nonzero", b["changes"])
            for row in (a, b):
                self.assertEqual(row["fluid"]["density"]["nonzero"], 0)
                self.assertEqual(row["fluid"]["velocity"], f["velocity"])

    def test_pixels(self):
        self.load()
        with tempfile.TemporaryDirectory() as target:
            r = self.session.compare("x", 1, [12, 32], [
                {"edits": [{"container": 2, "item": SOURCE, "values": {"densityScale": 0.}}]}],
                out=target, scene=STABLE, fluid=True)
            for a, b in zip(r["repeat"]["samples"], r["variants"][0]["samples"]):
                self.assertEqual(a["pixels"]["changed"], 0)
                self.assertEqual(a["draws"], 1)
                self.assertGreater(b["pixels"]["changed"], 0)
                self.assertEqual(b["image"]["pixels"]["pixels_changed"], 0)

    def test_pause(self):
        self.load()
        initial, held, held2, stepped, again, resumed = self.trace(
            1, [5, 6, 8, 9, 10, 11], actions={6: "pause", 9: "step", 11: "resume"})
        self.assertEqual(initial, held)
        self.assertEqual(held, held2)
        self.assertEqual(stepped["tick"], initial["tick"] + 1)
        self.assertEqual(stepped, again)
        self.assertEqual(resumed["tick"], stepped["tick"] + 1)

    def test_upsample_and_moving_grid(self):
        self.load("11_it12_198")
        start, moved = self.trace(1, [2, 24], {"owner": {"0": [0, 0, 0], "20": [.5, 0, 0]}})
        self.assertEqual(start["sources"], [2, 5])
        self.assertGreater(moved["center"][0], .4)
        self.assertEqual(moved["source_density"]["size"], [128, 128])
        self.assertEqual(moved["source_velocity"]["size"], [64, 64])
        self.assertGreater(moved["density"]["nonzero"], 0)
        self.assertFalse(moved["density"]["invalid"])

    def test_obstacle(self):
        self.load("11_em0162_00_069")
        a, = self.trace(5, [15])
        b, = self.trace(5, [15], {"ground": None})
        self.assertGreater(a["obstacle"]["nonzero"], 0)
        self.assertEqual(b["obstacle"]["nonzero"], 0)
        self.assertGreater(a["density"]["nonzero"], 0)

    def test_guards(self):
        self.load()
        for options in ({"check_draws": False}, {"scene": {"camera": False}}):
            with self.assertRaises(AgentError):
                self.trace(1, [4], **options)
        with self.assertRaises(AgentError):
            self.trace(2, [4])
        self.session.set("x", "emitters", 1, SIMULATOR, {"gridResolution.x": 0})
        status = self.session.trace("x", 1, [4])["status"]
        self.assertIn("8x8 grid", " ".join(status["not_built"]))

    def test_global_target(self):
        self.load("11_em0158_00_060")
        source = "pak://11_em0158_00_711"
        self.session.open(source, "sender", summary=True, replace=True)
        off, = self.trace(1, [15])
        a, = self.trace(1, [15], {"fluid_sources": [source]})
        self.session.set("sender", "emitters", 5, SOURCE, {"densityScale": 0.})
        b, = self.trace(1, [15], {"fluid_sources": ["doc://sender"]})
        self.assertEqual(off["density"]["nonzero"], 0)
        self.assertGreater(a["density"]["nonzero"], 0)
        self.assertEqual(b["density"]["nonzero"], 0)
        self.assertEqual(b["sources"], ["doc://sender#5"])
        self.assertEqual(a["source_velocity"], b["source_velocity"])
        self.assertTrue(self.session.documents["sender"].document.modified)
        self.assertFalse(self.session.documents["x"].document.modified)
        with self.assertRaisesRegex(ValueError, "userDataPath"):
            self.trace(1, [5], {"fluid_sources": ["pak://11_pl_si_000"]})
        with self.assertRaisesRegex(ValueError, "owner mesh"):
            self.trace(1, [5], {"fluid_sources": ["pak://11_em0158_00_710"]})

    def test_invisible_target(self):
        self.load("11_pl_pfluid_000")
        self.session.open("pak://11_pl_si_000", "water", summary=True, replace=True)
        scene = STABLE | {"fluid_sources": ["doc://water"], "camera": {"position": [0, 5, 12], "pitch": -20}}
        a, = self.trace(1, [15], scene)
        self.assertEqual(a["density"]["nonzero"], 0)
        self.session.set_parameter("water", "ESI_SPEED", {"value": 6.})
        result = self.session.trace("x", 1, [15], scene=scene, fluid=True)
        self.assertFalse(result["samples"][0]["draws"])
        self.assertGreater(result["samples"][0]["fluid"]["density"]["nonzero"], 0)
        self.assertFalse(result["status"]["scene_missing"])


if __name__ == "__main__":
    unittest.main()
