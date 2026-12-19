"""Wilds radial tone mapping permutations on live particle data, including the GPU visibility readback."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from stock import Stock, VERSION
from file_handlers.efx.codec import write_effect
from tools.efx_mcp.scene import inputs

SCENE = dict(radial_blur=True, stable_slots=True)
SLINGER = "11_pl_slinger_024"


def edit(**values):
    return dict(edits=[dict(op="set_behavior", values=values)])


class RadialTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.session = cls.stock.session

    def load(self, stem=SLINGER):
        return self.stock.load(self.stock.named(stem))

    def test_life_camera_and_fade(self):
        original = self.load()
        for version, value in ((5965310, True), (VERSION, 1)):
            with self.assertRaises(ValueError):
                inputs(version, dict(radial_blur=value))
        plain = self.session.trace("x", 3, [0, 1, 5])
        traced = self.session.trace("x", 3, [0, 1, 5], scene=SCENE)
        json.dumps(traced, allow_nan=False)
        self.assertIn("PtBehavior", traced["status"]["scripts_not_run"])
        for new, old, alpha in zip(traced["samples"], plain["samples"], [0., .2, 1.]):
            row = new["particles"][0].pop("radial_blur")[0]
            self.assertEqual(row["power"], 8)
            self.assertEqual(row["screen"], [0., 0.])
            self.assertAlmostEqual(row["alpha"], alpha)
            self.assertEqual(new["particles"], old["particles"])

        def view(position):
            camera = dict(position=position)
            result = self.session.trace("x", 3, [5], scene=dict(SCENE, camera=camera))
            return result["samples"][0]["particles"][0]["radial_blur"][0]

        self.assertEqual(view([0, 0, -8])["inactive"], "behind camera")
        self.assertEqual(view([0, 0, 45])["inactive"], "distance")
        self.assertLess(view([1, 0, 10])["screen"][0], 0)
        self.assertGreater(view([0, 1, 10])["screen"][1], 0)
        self.assertEqual(view([0, 0, 30])["power"], 4)
        self.assertEqual(view([0, 0, 30])["alpha"], .5)
        s = self.session.simulate("x", 8, only=[3], scene=SCENE)["emitters"][0]["radial_blur"]
        self.assertEqual((s["first_frame"], s["peak_frame"], s["peak_alpha"]), (1, 5, 1))
        self.assertEqual(write_effect(self.session.documents["x"].document.effect), original)

    def compare(self, index, frames, variants, scene=SCENE, **options):
        with tempfile.TemporaryDirectory() as out:
            r = self.session.compare("x", index, frames, variants, scene=scene, limit=1, out=out,
                                     render=dict(width=480, height=270, yaw=0, pitch=0, only=[index],
                                                 position=[0, 0, 10], checkerboard=True) | options)
        self.assertFalse(any(f["pixels"]["changed"] for f in r["repeat"]["samples"]))
        for row in (r["base"], r["repeat"], *r["variants"]):
            self.assertFalse(row["not_drawn"])
            for sample in row["samples"]:
                image = sample["image"]
                self.assertFalse(image["failures"] or image["missing_textures"])
        return r["base"]["samples"], [row["samples"] for row in r["variants"]]

    def test_permutations(self):
        original = self.load()
        base, (off, sharp, no_op) = self.compare(3, [0, 1, 5], [edit(BlurPower=0.), edit(SharpMode=True),
                                                               edit(SharpRange=240.)])
        self.assertIsNone(base[0]["image"]["radial_blur"])
        self.assertEqual(off[0]["pixels"]["changed"], 0)
        self.assertFalse(any(f["pixels"]["changed"] for f in no_op))
        for i in (1, 2):
            normal = base[i]["image"]["radial_blur"]
            self.assertTrue(normal["program"].endswith("RadialBlur"))
            self.assertEqual(normal["screen"], [0., 0.])
            self.assertEqual(normal["compute_alpha"], 1.)
            self.assertGreater(off[i]["pixels"]["outside_repeat"], 10000)
            self.assertIn("radial_blur[0].power", off[i]["changes"])
            self.assertTrue(sharp[i]["image"]["radial_blur"]["program"].endswith("RadialBlurSharpMode"))
            self.assertGreater(sharp[i]["pixels"]["outside_repeat"], 10000)
        self.assertEqual(write_effect(self.session.documents["x"].document.effect), original)

    def test_scene_depth(self):
        self.load("11_em5001_10_000")
        base, (hidden, partial) = self.compare(6, [1, 6], [dict(scene={"ground": 1}), edit(OccludeSampleNum=16)],
                                               dict(SCENE, ground=-1), pitch=-20, position=[0, 3, 7], ground_depth=True)
        for on, off, some in zip(base, hidden, partial):
            self.assertEqual(on["image"]["radial_blur"]["compute_alpha"], 1.)
            self.assertEqual(off["image"]["radial_blur"]["compute_alpha"], 0.)
            self.assertEqual(off["changes"]["radial_pass.compute_alpha"]["max_delta"], 1.)
            self.assertEqual(off["image"]["pixels"]["pixels_off_border"], 0)
            self.assertGreater(off["pixels"]["outside_repeat"], 10000)
            self.assertAlmostEqual(some["image"]["radial_blur"]["compute_alpha"], 12 / 17, places=5)

    def test_seek(self):
        self.load("11_em5001_10_000")
        with tempfile.TemporaryDirectory() as out:
            def take(frames):
                result = self.session.render("x", frames, out, size=(480, 270), yaw=0, pitch=-20, only=[6],
                                             scene=dict(SCENE, ground=-1), position=[0, 3, 7],
                                             checkerboard=True, ground_depth=True)
                self.assertEqual([q["frame"] for q in result["images"]], frames)
                return {q["frame"]: Path(q["path"]).read_bytes() for q in result["images"]}

            forward = take([1, 4, 6, 9])
            reverse = take([9, 6, 4, 1])
            self.assertNotEqual(forward[1], forward[6])
            for i, png in forward.items():
                self.assertTrue(png == reverse[i], f"stale radial constants after seeking to frame {i}")

    def test_cone(self):
        self.load("11_em0046_00_561")
        base, (alternate,) = self.compare(2, [5], [edit(EnableFadeInvert=0)])
        self.assertGreater(base[0]["image"]["radial_blur"]["compute_alpha"], .99)
        self.assertLess(alternate[0]["image"]["radial_blur"]["compute_alpha"], .01)
        self.assertGreater(alternate[0]["pixels"]["outside_repeat"], 10000)


if __name__ == "__main__":
    unittest.main()
