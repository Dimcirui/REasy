"""Compare center estimates against stock CPU/GPU draw inputs and D3D12 output."""
from __future__ import annotations

import io
import json
import tempfile
import unittest

import numpy as np

from stock import Stock
from tools.efx_mcp.server import Server, TOOLS
from tools.efx_mcp.session import AgentError
from tools.efx_mcp.visibility import _angles, _cone, _depth, _scale


class CurveTests(unittest.TestCase):
    def test_depth_and_scale(self):
        self.assertEqual([_depth(x, (1, 2, 3, 4)) for x in (0., 1.5, 2., 3.25, 4.)], [0., .5, 1., .75, 0.])
        self.assertEqual([_depth(x, (1, 1, 3, 3)) for x in (0., 1., 3., 4.)], [0., 1., 1., 0.])
        self.assertEqual([_scale(x, (0, 2, 3, 0), (1, 2)) for x in (2., 2.5, 3.)], [2., 1., 3.])
        self.assertEqual([_scale(x, (1, 2, 3, .5), (1, 2)) for x in (1.5, 2.5, 4.)], [1.5, 1., 2.])

    def test_angles(self):
        self.assertEqual(_cone(None, 0., 0., .25), .25)
        self.assertEqual(_cone(0., 0., 0., .25), 1.)
        self.assertAlmostEqual(_cone(.75, 1., 0., .2, True), .4)
        c = dict(flags=2, pos=np.zeros(3), axis=[0, 0, 1], enable=1., cone=.9, spread=.5, rate=.3,
                 pt_cone=.9, pt_spread=.5, pt_rate=.1, pt_enable=1., start=3., end=1.)
        camera, point = np.array([0., 0., 8.]), np.array([0., 0., -1.])
        for i, expected in enumerate((.3, .1, .03, 1.)):
            self.assertAlmostEqual(_angles(camera, point, dict(c, blend=i))["angle_blend"], expected)
        self.assertAlmostEqual(_angles(camera, point, dict(c, blend=1, pt_enable=0.))["angle_blend"], 1.)
        self.assertAlmostEqual(_angles(camera / 4, point, dict(c, blend=0))["emitter_alpha"], .55)
        self.assertAlmostEqual(_angles(-camera, point, dict(c, flags=4, blend=0))["angle_score"], 1.)


class VisibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.s = cls.stock.session

    def test_options(self):
        self.stock.load(self.stock.named("11_hit_blow_000"))
        for bad in [dict(visibility=1), dict(visibility=True, check_draws=False),
                    dict(visibility=True, scene=dict(camera=False))]:
            with self.assertRaises(AgentError):
                self.s.trace("x", 7, [0], **bad)
        self.assertNotIn("visibility", self.s.trace("x", 7, [0])["samples"][0])
        for tool in ("efx_trace", "efx_compare"):
            flags, options = TOOLS[tool][2]["properties"]["visibility"]["oneOf"]
            self.assertEqual(flags["type"], "boolean")
            self.assertEqual(set(options["properties"]), {"triangle_depth", "ground_depth", "taps", "temporal_sample"})

    def test_stdio(self):
        self.stock.load(self.stock.named("11_hit_blow_000"))
        bridge = Server(io.StringIO())
        bridge.session = self.s
        result = bridge.call("efx_compare", dict(name="x", container=7, frames=[0, 8], limit=8, visibility=True,
                             scene=dict(camera=dict(position=[0, 0, 7], yaw=0, pitch=0)),
                             variants=[dict(edits=[dict(item="FadeByEmitterAngle", values=dict(alphaRate=1.))])]))
        decoded = json.loads(result["content"][0]["text"])
        for i in range(2):
            self.assertFalse(decoded["repeat"]["samples"][i]["changes"])
            before = decoded["base"]["samples"][i]["visibility"]
            after = decoded["variants"][0]["samples"][i]
            self.assertEqual(before["positive"], 5)
            self.assertEqual(sorted(p["instance"] for p in before["samples"]), list(range(8)))
            self.assertEqual(after["visibility"]["positive"], 8)
            self.assertTrue(any(k.startswith("visibility.") for k in after["changes"]))

    def test_scale(self):
        for stem, i, frame, visible, vertices in [("11_guide_005", 1, 2, 20, 6), ("11_guide_006", 1, 16, 6, 18)]:
            self.stock.load(self.stock.named(stem))
            edits = [dict(edits=[dict(item="ScaleByDepth", values=dict(nearAutoScale=0, nearStart=9., nearEnd=11.,
                         farAutoScale=0, farStart=100., farEnd=120., nearScale=s))]) for s in (1., 2.)]
            with tempfile.TemporaryDirectory() as out:
                result = self.s.compare("x", i, [frame], edits, scene=dict(stable_slots=True), limit=70, out=out,
                                        visibility=True, render=dict(position=[0, 0, 7], width=640, height=360,
                                                                     pitch=0, yaw=0, only=[i], vertex_samples=18))
            json.dumps(result, allow_nan=False)
            sizes = []
            for row in [result["base"], result["repeat"], *result["variants"]]:
                sample = row["samples"][0]
                v, output = sample["visibility"], sample["vertex_output"][0]
                self.assertEqual(v["positive_alpha"], visible)
                self.assertEqual(output["positive_alpha"], visible * vertices)
                self.assertAlmostEqual(max(p["estimated_alpha"] for p in v["samples"]), output["alpha_range"][1], 5)
                points = np.array([r["values"]["SV_Position0"] for r in output["records"][:vertices]])
                self.assertAlmostEqual(v["samples"][0]["w"], points[0, 3], 5)
                sizes.append(np.ptp(points[:, :2], axis=0))
            self.assertFalse(result["repeat"]["samples"][0]["changes"])
            np.testing.assert_allclose(sizes[3], sizes[2] * 2, rtol=1e-5)
            np.testing.assert_allclose(sizes[0], sizes[2] * result["base"]["samples"][0][
                "visibility"]["samples"][0]["scale"], rtol=1e-5)


if __name__ == "__main__":
    unittest.main()
