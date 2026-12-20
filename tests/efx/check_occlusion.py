"""Static occlusion taps compared with the Wilds vertex programs."""
from __future__ import annotations

import json
import tempfile
import unittest

import numpy as np

from check_triangle_depth import wall
from stock import Stock
from tools.efx_mcp.session import AgentError


class OcclusionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.s = cls.stock.session

    def test_options(self):
        self.stock.load(self.stock.named("11_em0100_51_103"))
        for bad in (None, 1, {"taps": 1}, {"invalid": True}, {"temporal_sample": 8}, {"temporal_sample": False}):
            with self.assertRaises(AgentError):
                self.s.trace("x", 5, [8], visibility=bad)
        for depth, expected in ((False, 25), (True, 12)):
            scene = dict(enemy_triangles=wall(3, 0), camera=dict(position=[0, 0, 7], size=[640, 360],
                                                                  pitch=0, yaw=0))
            q = self.s.trace("x", 5, [8], scene=scene, visibility=dict(triangle_depth=depth))
            v = q["samples"][0]["visibility"]["samples"][0]["occlusion"]
            self.assertEqual(v["visible"], expected)
            self.assertNotIn("taps", v)
            self.assertEqual(v["blocked"].get("enemy_triangles", 0), 25 - expected)

    def evaluate(self, stem, index, scene, variants, **options):
        self.stock.load(self.stock.named(stem))
        with tempfile.TemporaryDirectory() as out:
            r = self.s.compare("x", index, [8], variants, scene=dict(stable_slots=True, **scene),
                               visibility=dict(taps=True), limit=32, out=out,
                               render=dict(width=640, height=360, pitch=0, yaw=0, only=[index], vertex_samples=8,
                                           position=[0, 0, 7], background=[80, 80, 80], **options))
            json.dumps(r, allow_nan=False)
            self.assertEqual(r["repeat"]["samples"][0]["pixels"]["changed"], 0)
            self.assertFalse(r["repeat"]["samples"][0]["changes"])
            results = []
            for run in [r["base"], *r["variants"]]:
                self.assertFalse(run["not_drawn"])
                frame = run["samples"][0]
                probes = frame["visibility"]
                q, o = probes["samples"][0], frame["vertex_output"][0]
                taps = q["occlusion"]["taps"]
                self.assertEqual(len(taps), 25)
                self.assertEqual(sum(t["blocked"] is None for t in taps), q["occlusion"]["visible"])
                # Chosen poses leave slot zero visible and first.
                self.assertEqual(o["records"][0]["vertex"], 0)
                self.assertAlmostEqual(q["estimated_alpha"], o["records"][0]["values"]["Color0"][3], 6)
                self.assertEqual(o["positive_w"], probes["positive_alpha"] * (6 if index == 0 else 18))
                span = np.ptp([v["values"]["SV_Position0"][:2] for v in o["records"][:6]], axis=0)
                results.append((q, span))
            return results

    def test_sphere(self):
        edits = [dict(edits=[dict(item="FadeByOcclusion", values=fields)]) for fields in
                 [dict(minSize=1.), dict(minSize=0.), dict(offset=[.3, 0.]), dict(offset=[-.3, 0.])]]
        for stem, i, edge, counts in [("11_em0100_51_103", 5, 0., [12, 12, 12, 18, 5]),
                                      ("11_evc0043_50_021", 0, 2.126, [13, 13, 13, 22, 4])]:
            rows = self.evaluate(stem, i, dict(ground=None, triangles=wall(3, edge)), edits, triangle_depth=True)
            self.assertEqual([q["occlusion"]["visible"] for q, _ in rows], counts)
            for q, span in rows:
                np.testing.assert_allclose(span / rows[1][1], q["occlusion"]["scale"], rtol=1e-5)
            self.assertEqual(rows[2][0]["occlusion"]["scale"], counts[2] / 25 if i else 1.)

    def test_color_input(self):
        for stem in ("11_pl_guidecage_000", "11_gm150_002_00"):
            self.stock.load(self.stock.named(stem))
            r = self.s.compare("x", 3, [8], [dict(scene=dict(parameters=dict(Darkness=1.)))],
                               visibility=True, scene=dict(camera=dict(position=[0, 0, 7])))
            raw = r["base"]["samples"][0]["visibility"]
            self.assertEqual(raw["zero_color_slots"], [0])
            self.assertTrue(any(p["name"] == "Darkness" and p["kind"] == "range"
                                and p["slot"] == "blendType.colorAlpha" for p in raw["color_inputs"]))
            self.assertFalse(r["repeat"]["samples"][0]["changes"])
            self.assertEqual(r["variants"][0]["samples"][0]["visibility"]["positive_alpha"], 1)

    def test_edge(self):
        self.stock.load(self.stock.named("11_em0100_51_200"))
        scene = dict(ground=None, triangles=wall(3, 0), stable_slots=True)
        with tempfile.TemporaryDirectory() as out:
            r = self.s.compare("x", 3, [1], [dict(scene=dict(triangles=wall(-4)))], scene=scene, out=out,
                               visibility=True, render=dict(only=[3], position=[0, 0, 7], pitch=0, yaw=0,
                               triangle_depth=True, vertex_samples=1, width=640, height=360))
            q = r["base"]["samples"][0]
            v = q["visibility"]
            self.assertTrue(v["draw_camera"])
            self.assertEqual(v["size"], [640, 360])
            self.assertEqual([s["occlusion"]["visible"] for s in v["samples"]], [15, 6])
            np.testing.assert_allclose(sorted(s["estimated_alpha"] for s in v["samples"]),
                                       q["vertex_output"][0]["alpha_range"], atol=1e-6)
            self.assertFalse(r["repeat"]["samples"][0]["changes"])
        camera = dict(position=[0, 0, 7], pitch=0, yaw=0, size=[640, 360])
        for options, expected in (({}, [14, 5]), (dict(temporal_sample=7), [15, 6])):
            p = self.s.trace("x", 3, [1], scene=dict(scene, camera=camera),
                             visibility=dict(triangle_depth=True, **options))["samples"][0]["visibility"]
            self.assertEqual([s["occlusion"]["visible"] for s in p["samples"]], expected)

    def test_ground(self):
        base, lower = self.evaluate("11_em0100_51_103", 5, dict(ground=-.33),
                                    [dict(scene=dict(ground=-5.))], ground_depth=True)
        self.assertGreater(base[0]["occlusion"]["blocked"]["ground"], 0)
        self.assertEqual(lower[0]["occlusion"]["visible"], 25)


if __name__ == "__main__":
    unittest.main()
