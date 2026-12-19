"""Wilds mesh clusters. Uses the stock PAKs and real Stage preview device, without running the game."""
from __future__ import annotations

import json
import tempfile
import unittest

import numpy as np

from stock import Stock, VERSION
from file_handlers.efx.codec import write_effect
from tools.efx_mcp.scene import inputs


class ClusterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.session = cls.stock.session

    def load(self, name="11_gm016_000_01"):
        return self.stock.load(self.stock.named(name))

    def test_groups(self):
        original = self.load()
        scene = dict(clusters=True, ground=None)
        a = self.session.trace("x", 2, [0, 7], limit=16, scene=scene)
        json.dumps(a, allow_nan=False)
        self.assertEqual(a["status"]["scripts_not_run"], ["PtBehavior"])
        self.assertTrue(any("EffectMeshClusterMaterial" in s for s in a["status"]["approximations"]))
        frames = [[p["clusters"][0] for p in s["particles"]] for s in a["samples"]]
        for frame in frames:
            self.assertEqual([d["group"] for d in frame], list(range(1, 14)))
            self.assertTrue(all(d["mesh"].endswith("11_gm016_000_00_00.mesh") for d in frame))
            self.assertTrue(all(d["materials"] and len(d["world"]) == 12 for d in frame))
        off = self.session.trace("x", 2, [0, 7], limit=16, scene=dict(ground=None))
        for new, old in zip(a["samples"], off["samples"]):
            stripped = [{k: v for k, v in p.items() if k != "clusters"} for p in new["particles"]]
            self.assertEqual(stripped, old["particles"])
        simulated = self.session.simulate("x", 8, only=[2], scene=scene)["emitters"][0]["clusters"]
        self.assertEqual(simulated["peak_count"], 13)
        self.assertEqual(simulated["groups"], list(range(1, 14)))
        self.assertEqual(write_effect(self.session.documents["x"].document.effect), original)

    def test_range(self):
        self.load()
        self.session.set_behavior("x", 2, {"Parts.s": 65535})
        trace = self.session.trace("x", 2, [0], scene=dict(clusters=True))
        self.assertTrue(any("invalid Parts" in s for s in trace["status"]["approximations"]))
        self.assertNotIn("clusters", trace["samples"][0]["particles"][0])
        for version, value in [(5965310, True), (VERSION, 1)]:
            with self.assertRaises(ValueError):
                inputs(version, dict(clusters=value))

    def test_random_choice_lasts_until_death(self):
        from tools.efx_mcp.metrics import timeline
        for name, index in (("11_evc0102_50_017", 0), ("11_npc_makamixing_000", 1)):
            self.load(name)
            doc = self.session.documents["x"]
            seen = {}

            def check(_now, play):
                for run in play.runs:
                    if run.track.index == index:
                        for source in run.emitter.cluster_sources:
                            for row in source.rows.values():
                                key = source, row.slot, row.serial
                                self.assertEqual(row.group, seen.setdefault(key, row.group))

            timeline(doc.document, self.session._host(doc), 65, 0, observe=check, clusters=True)
            self.assertGreater(len(set(seen.values())), 1)

    def test_collision_children(self):
        self.load("11_gm555_001_01")

        def counts(node):
            if "clusters" in node:
                yield node["clusters"]
            for child in node["children"]:
                yield from counts(child)
        out = self.session.simulate("x", 140, only=[10, 11], include_children=True, scene=dict(clusters=True,
                                                                                            ground=-15))
        info = [list(counts(root)) for root in out["emitters"]]
        self.assertTrue(all(info))
        self.assertEqual([min(t["first_frame"] for t in group) for group in info], [87, 125])

    def compare(self, frames, edit):
        with tempfile.TemporaryDirectory() as out:
            result = self.session.compare("x", 2, frames, [dict(edits=[edit])], limit=4, out=out,
                                          render=dict(width=480, height=270, yaw=5, pitch=-20, only=[2]),
                                          scene=dict(clusters=True, ground=None, stable_slots=True))
            for frame in result["repeat"]["samples"]:
                self.assertEqual(frame["pixels"]["changed"], 0)
            variant, = result["variants"]
            self.assertFalse(variant["not_drawn"])
            for frame in variant["samples"]:
                self.assertGreater(frame["pixels"]["outside_repeat"], 100)
                self.assertFalse(frame["image"]["failures"])
            return variant["samples"]

    def test_parts(self):
        original = self.load()
        for frame in self.compare([0, 7], dict(op="set_behavior", values={"Parts.s": 17})):
            self.assertEqual(frame["image"]["draws"]["clusters"], 13)
            self.assertIn("clusters[0].group", frame["changes"])
            self.assertNotIn("clusters[0].world", frame["changes"])
        self.assertEqual(write_effect(self.session.documents["x"].document.effect), original)

    def test_transparent_wave(self):
        original = self.load("11_gm100_001_00")
        trace = self.session.trace("x", 2, [1, 3, 5], scene=dict(clusters=True))
        draws = [s["particles"][0]["clusters"][0] for s in trace["samples"]]
        self.assertTrue(all(d["alpha_field"] == "ColorParam" for d in draws))
        np.testing.assert_allclose([d["alpha"] for d in draws], np.asarray([21, 63, 105]) / 255., rtol=.001)
        for frame in self.compare([1, 5], dict(item="TypeNoDraw", values={"color.a": 225})):
            self.assertEqual(frame["image"]["draws"]["clusters"], 1)
            self.assertIn("clusters[0].alpha", frame["changes"])
        self.assertEqual(write_effect(self.session.documents["x"].document.effect), original)

    def test_meshlets(self):
        self.load("11_gm508_000_00")
        with tempfile.TemporaryDirectory() as out:
            r = self.session.render("x", [3, 10], out, size=(384, 216), yaw=20, pitch=-23, only=[10],
                                    scene=dict(clusters=True, stable_slots=True, ground=0))
            for image in r["images"]:
                self.assertEqual(image["draws"]["clusters"], 1)
                self.assertGreater(image["pixels"]["pixels_off_border"], 0)
                self.assertFalse(image["failures"] or image["not_drawn"] or image["missing_textures"])


if __name__ == "__main__":
    unittest.main()
