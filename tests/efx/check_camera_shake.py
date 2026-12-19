"""Opt-in camera-local shake on real Wilds Stage frames."""
from __future__ import annotations

import json
import tempfile
from types import SimpleNamespace
import unittest

import numpy as np

from stock import Stock, VERSION
from file_handlers.efx.codec import write_effect
from file_handlers.efx.motion.camera_shake import Shake, shaken
from file_handlers.mesh.lit_preview import free_camera
from tools.efx_mcp.scene import inputs
from ui.scene.scene_view import SceneView


def edit(values):
    return dict(edits=[dict(op="set_behavior", values=values)])


class CameraTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.session = cls.stock.session

    def load(self, stem="11_pl_slinger_012"):
        return self.stock.load(self.stock.named(stem))

    def test_basis(self):
        for yaw, position in ((0, [2, 4, 7]), (90, [4, 4, 3])):
            camera = free_camera([1, 2, 4], 0, yaw, .05, 500, (640, 360))
            view = SceneView.through(camera, None, (20, 20, 20), 0, 0, frozenset(), frozenset())
            row = Shake(0, 3, 0, (0., 0., 0.), 1., 1., 2, (1., 2., 3., 0., 0., 90.), None, None)
            source = SimpleNamespace(key="k", shakes=[[row], []], shake_trace={})
            effects = [SimpleNamespace(source=source)]
            result = shaken(view, effects, {"k": 0})
            np.testing.assert_allclose(source.shake_trace[0]["position"], position, atol=1.e-6)
            # Positive local roll takes the right axis to the previous up axis.
            np.testing.assert_allclose(result.camera().view[0, :3], camera.view[1, :3], atol=1.e-6)
            np.testing.assert_allclose(result.camera().view @ np.array([*position, 1.]), 0., atol=1.e-6)
            self.assertIs(shaken(view, effects, {"k": 1}), view)
            self.assertEqual(result, shaken(view, effects, {"k": 0}))

    def test_trace(self):
        original = self.load()
        frames = [0, 1, 2, 3, 4, 6]
        for version, value in ((VERSION, "true"), (5965310, False)):
            with self.assertRaises(ValueError):
                inputs(version, dict(camera_shake=value))

        def rows(distance):
            scene = dict(camera_shake=True, camera=dict(position=[0, 0, distance]))
            q = self.session.trace("x", 1, frames, scene=scene)
            json.dumps(q, allow_nan=False)
            self.assertIn("PtBehavior", q["status"]["scripts_not_run"])
            return [f["particles"][0] for f in q["samples"]]

        off = self.session.trace("x", 1, frames)
        near, middle, far = rows(7), rows(10), rows(13)
        self.assertEqual(near, rows(7))
        for plain, close, half, hidden in zip(off["samples"], near, middle, far):
            self.assertEqual(plain["particles"][0], {k: v for k, v in half.items() if k != "camera_shake"})
            a, b, c = [p["camera_shake"][0] for p in (close, half, hidden)]
            self.assertEqual((a["fade"], b["fade"], c["fade"]), (1., .5, 0.))
            self.assertEqual(a["sampled_translation"], c["sampled_translation"])
            self.assertEqual(a["translation"][1] * .5, b["translation"][1])
            self.assertEqual(c["translation"], [0., 0., 0.])
        self.session.set_behavior("x", 1, {"Period.s": 4})
        curve = [row["camera_shake"][0]["sampled_translation"][1] for row in rows(7)]
        np.testing.assert_allclose(curve[:5], np.linspace(curve[0], curve[4], 5), atol=1.e-6)
        self.assertEqual(curve[0], near[0]["camera_shake"][0]["sampled_translation"][1])
        self.session.undo("x")
        self.assertEqual(write_effect(self.session.documents["x"].document.effect), original)
        info = self.session.simulate("x", 10, only=[1], scene=dict(camera_shake=True))["emitters"][0]["camera_shake"]
        self.assertEqual((info["first_frame"], info["last_frame"]), (0, 7))
        self.assertGreater(info["peak_translation"], .1)

    def compare(self, index, frames, only, variants, radial=False):
        with tempfile.TemporaryDirectory() as out:
            report = self.session.compare("x", index, frames, variants, out=out, limit=1,
                                          scene=dict(camera_shake=True, stable_slots=True, radial_blur=radial),
                                          render=dict(width=480, height=270, yaw=0, pitch=0, position=[0, 0, 7],
                                                      checkerboard=radial, only=only))
        for row in (report["base"], report["repeat"], *report["variants"]):
            self.assertFalse(row["not_drawn"])
            for f in row["samples"]:
                self.assertFalse(f["image"]["failures"] or f["image"]["missing_textures"])
        self.assertFalse(any(f["pixels"]["changed"] for f in report["repeat"]["samples"]))
        self.assertEqual(report["camera"]["position"], [0., 0., 7.])
        return report["base"]["samples"], [row["samples"] for row in report["variants"]]

    def test_stage(self):
        self.load()
        base, (off, zero, period) = self.compare(1, [0, 1, 6, 9], [1, 2, 3, 4], [
            dict(scene=dict(camera_shake=False)), edit({"TranslationYRange.s": 0., "TranslationYRange.r": 0.}),
            edit({"Period.s": 4})])
        for i in range(3):
            shifted = base[i]["image"]["camera_shake"]
            self.assertEqual(shifted["position"][1], shifted["translation"][1])
            self.assertGreater(off[i]["pixels"]["outside_repeat"], 500)
            self.assertEqual(off[i]["pixels"], zero[i]["pixels"])
        self.assertEqual(off[-1]["pixels"]["changed"], 0)
        self.assertEqual(period[0]["pixels"]["changed"], 0)
        self.assertIn("camera_shake[0].period", period[0]["changes"])
        self.assertGreater(period[1]["pixels"]["outside_repeat"], 500)

    def test_blur_follows_view(self):
        self.load("11_pl_slinger_024")
        base, (off,) = self.compare(2, [1, 5], [2, 3], [dict(scene=dict(camera_shake=False))], radial=True)
        for real, fixed in zip(base, off):
            self.assertNotEqual(real["image"]["radial_blur"]["screen"][1], 0)
            self.assertEqual(fixed["image"]["radial_blur"]["screen"][1], 0)
            self.assertIn("radial_pass.screen", fixed["changes"])
            self.assertGreater(fixed["pixels"]["outside_repeat"], 300)


if __name__ == "__main__":
    unittest.main()
