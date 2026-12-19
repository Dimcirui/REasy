"""Wilds motion and mesh-sequence scripts. Stock PAKs, no managed code or game process."""
from __future__ import annotations

import json
import tempfile
import unittest

import numpy as np

from stock import Stock
from file_handlers.efx.codec import write_effect

SCENE = dict(clusters=True, stable_slots=True, ground=None)


class MotionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.session = cls.stock.session

    def load(self, stem):
        return self.stock.load(self.stock.named(stem))

    def trace(self, i, frames):
        t = self.session.trace("x", i, frames, limit=16, scene=SCENE)
        json.dumps(t, allow_nan=False)
        self.assertIn("PtBehavior", t["status"]["scripts_not_run"])
        return t

    def test_channels(self):
        original = self.load("11_gm151_000_00")
        t = self.trace(1, [0, 10, 24])
        records = [s["particles"][0]["clusters"][0]["motion"] for s in t["samples"]]
        self.assertEqual([p["frame"] for p in records], [15, 25, 39])
        for row in records:
            self.assertEqual((row["matched"], row["channels"], row["bones"]), (30, 30, 30))
            self.assertEqual(len(row["first_skin_matrix"]), 12)
            lo, hi = np.array(row["bounds"])
            self.assertTrue((lo < hi).all())
        self.assertNotEqual(records[0]["bounds"], records[-1]["bounds"])
        self.session.set_behavior("x", 1, {"StartFrame.s": 97.5})
        t = self.trace(1, [0, 5])
        self.assertEqual([s["particles"][0]["clusters"][0]["motion"]["frame"] for s in t["samples"]],
                         [97.5, 99.])
        self.session.undo("x")
        self.assertEqual(write_effect(self.session.documents["x"].document.effect), original)

    def test_missing_inputs(self):
        self.load("11_em0166_00_004")
        t = self.trace(3, [0])
        self.assertTrue(any("missing Mesh or Material" in s for s in t["status"]["approximations"]))
        self.load("11_gm151_000_00")
        self.session.set_behavior("x", 1, {"Motion": "missing.mot"})
        t = self.trace(1, [0])
        self.assertTrue(any("missing or unreadable motion" in s for s in t["status"]["approximations"]))
        self.assertNotIn("clusters", t["samples"][0]["particles"][0])

    def test_alpha(self):
        self.load("11_egm0003_50_000")
        t = self.trace(0, [3])
        self.assertTrue(any("TypeMesh.color.a" in s for s in t["status"]["approximations"]))
        self.assertEqual(t["samples"][0]["particles"][0]["clusters"], [])
        self.session.set("x", "emitters", 0, "TypeMesh", {"color.a": 255})
        self.assertTrue(self.trace(0, [3])["samples"][0]["particles"][0]["clusters"])

    def test_loop_and_range(self):
        self.load("11_em5209_001")
        particles = [s["particles"] for s in self.trace(0, [0, 8, 31])["samples"]]
        self.assertEqual([len(p) for p in particles], [8, 8, 8])
        starts = []
        for slot in zip(*particles):
            rows = [p["clusters"][0]["motion"] for p in slot]
            start, speed = rows[0]["start"], rows[0]["speed"]
            starts.append(start)
            self.assertTrue(0 <= start <= 30 and 2 <= speed <= 2.5)
            for r, age in zip(rows, (0, 8, 31)):
                self.assertEqual((r["start"], r["speed"], r["loop"]), (start, speed, True))
                self.assertAlmostEqual(r["frame"], min(59, (start + speed * age) % 60))
        self.assertGreater(len(set(starts)), 1)

    def test_sequence(self):
        self.load("11_evc2003_50_000")

        def groups():
            t = self.trace(5, [0, 59, 60, 68])
            rows = [s["particles"][0]["clusters"][0] for s in t["samples"]]
            self.assertTrue(all(d["sequence_length"] == 60 and "motion" not in d for d in rows))
            return [d["group"] for d in rows]

        self.assertEqual(groups(), [0, 59, 59, 59])
        self.session.set_behavior("x", 5, {"Loop": True})
        self.assertEqual(groups(), [0, 59, 0, 8])

    def test_speed_on_stage(self):
        original = self.load("11_em5209_001")
        with tempfile.TemporaryDirectory() as out:
            r = self.session.compare("x", 0, [0, 8, 31],
                                     [dict(edits=[dict(op="set_behavior", values={"PlaySpeed.s": 0,
                                                                                  "PlaySpeed.r": 0})])],
                                     out=out, scene=SCENE, limit=4,
                                     render=dict(width=480, height=270, yaw=5, pitch=-20, only=[0]))
            self.assertFalse(any(s["pixels"]["changed"] for s in r["repeat"]["samples"]))
            a, b, c = r["variants"][0]["samples"]
            self.assertEqual(a["pixels"]["changed"], 0)
            for s in (b, c):
                self.assertGreater(s["pixels"]["outside_repeat"], 100)
                self.assertFalse(s["image"]["failures"])
                self.assertIn("clusters[0].motion.frame", s["changes"])
                self.assertNotIn("clusters[0].world", s["changes"])
        self.assertEqual(write_effect(self.session.documents["x"].document.effect), original)

    def test_root_motion(self):
        self.load("11_em0046_00_404")
        with tempfile.TemporaryDirectory() as out:
            r = self.session.render("x", [0, 9, 25], out, size=(480, 270), only=[1], scene=SCENE,
                                    yaw=5, pitch=-20)
            self.assertGreater(np.linalg.norm(r["camera"]["center"]), 200.)
            for image in r["images"]:
                self.assertGreater(image["pixels"]["pixels_off_border"], 0)
                self.assertFalse(image["failures"] or image["not_drawn"] or image["missing_textures"])

    def test_relative_origin(self):
        from tools.efx_mcp.scene import inputs
        from stock import VERSION
        for scene in (dict(cluster_origin="relative"), dict(clusters=True, cluster_origin="auto")):
            with self.assertRaises(ValueError):
                inputs(VERSION, scene)
        self.load("11_em0046_00_404")
        frames = [0, 9, 25]
        authored = self.trace(1, frames)
        relative = self.session.trace("x", 1, frames, scene=dict(SCENE, cluster_origin="relative"))
        offset = None
        for a, b in zip(authored["samples"], relative["samples"]):
            left, right = [s["particles"][0]["clusters"][0] for s in (a, b)]
            self.assertEqual(left["world"], right["world"])
            old, new = left["motion"], right["motion"]
            self.assertNotIn("root_offset", old)
            if offset is None:
                offset = new["root_offset"]
                self.assertGreater(np.linalg.norm(offset), 150.)
            self.assertEqual(offset, new["root_offset"])
            np.testing.assert_allclose(np.array(old["bounds"]) - offset, new["bounds"], atol=6e-5)
            a, b = [np.array(row["first_skin_matrix"]).reshape(3, 4) for row in (old, new)]
            np.testing.assert_array_equal(a[:, :3], b[:, :3])
            np.testing.assert_allclose(a[:, 3] - offset, b[:, 3], atol=6e-5)

        self.load("11_em0046_00_603")
        with tempfile.TemporaryDirectory() as out:
            r = self.session.render("x", [4, 17], out, size=(384, 216), yaw=20, pitch=-23, only=[15, 16],
                                    scene=dict(SCENE, ground=0, cluster_origin="relative",
                                               owner={"0": [0, 0, 0], "10": [.25, .5, .25]}))
            self.assertLess(r["camera"]["extent"], 100)
            for f in r["images"]:
                self.assertEqual(f["draws"]["clusters"], 120)
                self.assertGreater(f["pixels"]["pixels_off_border"], 20)


if __name__ == "__main__":
    unittest.main()
