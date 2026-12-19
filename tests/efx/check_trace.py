"""Slot and command readback. Run with the same PAKs as REasy's Stage."""
from __future__ import annotations

import json
import unittest

import numpy as np

from check_catalog import stdio
from check_wind import still_particle
from tools.efx_mcp.session import Session


class TraceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.session = Session()

    def test_cpu(self):
        self.session.open("pak://11_it10_002", "x", summary=True)
        r = self.session.trace("x", 3, [0, 5, 100], slots=[0, 2], fields=["velocity", "flowStrength"])
        json.dumps(r, allow_nan=False)
        self.assertEqual(r["backend"], "cpu")
        a, b, c = r["samples"]
        self.assertEqual(a["count"], 0)
        self.assertEqual(b["count"], 3)
        self.assertEqual([p["slot"] for p in b["particles"]], [0, 2])
        p = b["particles"][0]
        self.assertEqual(set(p["record"]), {"velocity", "flowStrength"})
        self.assertIn("pattern", p["uv"])
        self.assertGreater(p["life"]["remaining"], 0)
        self.assertAlmostEqual(p["record"]["flowStrength"], 0.3)
        self.assertIn("FlowMapTex", dict(b["draws"][0]["textures"]))
        self.assertFalse(c.get("count"))
        sim = self.session.simulate("x", frames=6, only=[3])
        points = self.session.trace("x", 3, [5], check_draws=False)["samples"][0]
        self.assertNotIn("draws", points)
        np.testing.assert_allclose(np.mean([p["world"] for p in points["particles"]], 0),
                                   sim["emitters"][0]["samples"][-1]["mean"], atol=0.00006)

    def test_gpu_chunk(self):
        self.session.open("pak://11_it01_902", "x", summary=True)
        emitter = self.session.container("x", "emitters", 7)
        wind = still_particle(emitter)
        wind.update({"initialTransitionRate.s": 0.0, "transitionRate.s": 1.0, "transitionRate.r": 0.0,
                     "transitionWaitFrame": 0, "transitionBlendFrame": 0, "maxSpeed": 100.0,
                     "transitionThreshold": 0.0})
        self.session.item(emitter, "Life").fields["keepFrame"] = (128, 128)
        r = self.session.trace("x", 7, [0, 1, 62, 63, 64, 65], slots=[0, 2], scene={"wind": [6, 0, 0]})
        self.assertEqual(r["backend"], "gpu")
        for frame in r["samples"]:
            self.assertEqual(frame["count"], 1)
            self.assertEqual(frame["draws"][0]["family"], "gpu")
            live, dead = frame["particles"]
            self.assertTrue(live["alive"])
            self.assertFalse(dead["alive"])
            self.assertEqual(dead["slot"], 2)
            self.assertNotIn("world", dead)
            np.testing.assert_allclose(live["world"], [frame["frame"] / 10, 0, 0], atol=1e-5)

    def test_material(self):
        self.session.open("pak://11_em0157_00_100", "x", summary=True)
        r = self.session.trace("x", 3, [5, 6], materials=True)
        a, b = r["samples"]
        rows = a["particles"][0]["material"]
        self.assertGreater(len(rows), 0)
        self.assertEqual(len(rows[0]["lanes"]), 8)
        self.assertNotEqual(rows, b["particles"][0]["material"])
        self.assertIn("2 curves", str(r["status"]["approximations"]))
        self.assertAlmostEqual(a["particles"][0]["mesh_world"][0], 9.6, places=4)

    def test_mesh_world(self):
        self.session.open("pak://11_em0022_00_310", "x", summary=True)
        r = self.session.trace("x", 23, [0, 7, 63, 64, 65], limit=240, scene={"stable_slots": True})
        for frame in r["samples"]:
            self.assertGreater(frame["count"], 0)
            self.assertEqual(len(frame["particles"]), frame["count"])
            for particle in frame["particles"]:
                self.assertEqual(particle["mesh_world"][3::4], particle["world"])
        self.assertLess(r["samples"][-1]["count"], 240)

    def test_protocol(self):
        _, traced = stdio(("efx_open", dict(path="pak://11_it01_902", name="x", summary=True)),
                          ("efx_trace", dict(name="x", container=7, frames=[3, 100], limit=2)))
        self.assertEqual(traced["samples"][0]["count"], 50)
        self.assertEqual(len(traced["samples"][0]["particles"]), 2)
        self.assertTrue(traced["samples"][1]["ended"])


if __name__ == "__main__":
    unittest.main()
