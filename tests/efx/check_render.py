"""Pixel checks in an off-screen REasy Stage. Requires the local renderer and Wilds PAKs."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from stock import Stock
from file_handlers.efx.codec import write_effect


class RenderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.session = cls.stock.session
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)

    def tearDown(self):
        self.session.close("x")
        self.session.app().processEvents()

    def render(self, index, frames, **options):
        result = self.session.render("x", frames, self.temp.name, size=(640, 360), only=[index], **options)
        json.dumps(result, allow_nan=False)
        self.assertEqual([t["index"] for t in result["tracks"]], [index])
        self.assertEqual(result["not_drawn"], [])
        for image in result["images"]:
            self.assertNotIn("error", image)
            self.assertEqual(image["size"], [640, 360])
            self.assertEqual(image["failures"], [])
            self.assertTrue(Path(image["path"]).is_file())
        return result

    def test_camera_and_depth(self):
        source = self.stock.load(self.stock.named("11_it00_902"))
        result = self.render(3, [3, 9], fit="all")
        self.assertEqual([f["particles"] for f in result["images"]], [20, 50])
        for image in result["images"]:
            self.assertGreater(image["pixels"]["pixels_off_border"], 0)
            self.assertEqual(image["draws"]["gpu_draws"], 1)
        self.assertEqual(write_effect(self.session.documents["x"].document.effect), source)

    def test_near_fade_and_reuse(self):
        self.stock.load(self.stock.named("11_it01_902"))
        near = self.render(7, [2], position=[0, 0, 1.5], pitch=0, yaw=0, scene={"wind": [3, 0, 0]})
        self.assertEqual(near["images"][0]["particles"], 50)
        self.assertEqual(near["images"][0]["pixels"]["pixels_off_border"], 0)
        far = self.render(7, [2], fit="all")
        self.assertGreater(far["camera"]["position"][2], 5.5)
        self.assertGreater(far["images"][0]["pixels"]["pixels_off_border"], 0)
        self.assertEqual(tuple(far["scene"]["wind"]), (0, 0, 0))

    def test_capture_window(self):
        self.stock.load(self.stock.named("11_gm100_001_00"))
        args = dict(scene=dict(clusters=True, stable_slots=True), yaw=5, pitch=-20, fit="all")
        blank = self.render(2, [0], **args)
        self.assertGreater(blank["frames_played"], 1)
        self.assertEqual(blank["images"][0]["pixels"]["pixels_off_border"], 0)
        lit = self.render(2, [5], **args)
        self.assertEqual(lit["frames_played"], 6)
        self.assertGreater(lit["images"][0]["pixels"]["pixels_off_border"], 0)
        empty = self.render(2, [0], **args)
        self.assertEqual(empty["images"][0]["pixels"]["pixels_off_border"], 0)

    def test_gpu_texture_blend(self):
        from file_handlers.efx.motion.rules import gpu_rules
        from tools.efx_mcp.compare import image_delta
        self.assertEqual(gpu_rules(5965310)["device"]["structures"], 384)
        self.assertEqual(gpu_rules(5571972)["device"]["structures"], 400)
        self.stock.load(self.stock.named("11_evc0013_50_086"))
        result = self.render(2, [5, 12, 24], fit="all", scene={"stable_slots": True})
        # One stationary smoke billboard. Without the tail of ParticleStructures
        # the sampled UVs stay frozen, even though the particle ages normally.
        a, b, c = result["images"]
        self.assertEqual([a["particles"], b["particles"], c["particles"]], [1, 1, 1])
        self.assertGreater(image_delta(a, b, None, 0)["changed"], 100)
        self.assertGreater(image_delta(b, c, None, 0)["changed"], 100)

    def test_solo_cpu(self):
        self.stock.load(self.stock.named("11_pl_slinger_055_jimen"))
        result = self.render(12, [0, 5], fit="all")
        self.assertEqual([f["particles"] for f in result["images"]], [1, 3])
        for image in result["images"]:
            self.assertGreater(image["pixels"]["pixels_off_border"], 20)
            self.assertEqual(image["draws"], {"draws": 1, "gpu_draws": 0, "mesh_draws": 0})

    def test_wilds_ribbon_layers(self):
        for stem, index, layer in (("11_gm265_000_01", 1, "early"), ("11_npc_ryunyu_000", 1, "under")):
            self.stock.load(self.stock.named(stem))
            sample, = self.session.trace("x", index, [9])["samples"]
            self.assertEqual(sample["draws"][0]["layer"], layer)
            result = self.render(index, [9], fit="all", yaw=20, pitch=-30)
            self.assertGreater(result["images"][0]["pixels"]["pixels_off_border"], 20)
            self.assertTrue(result["tracks"][0]["status"]["approximations"])
            self.session.close("x")
            self.session.app().processEvents()

    def test_unbuilt_solo(self):
        self.stock.load(self.stock.named("11_it01_902"))
        result = self.session.render("x", [3], self.temp.name, size=(640, 360), only=[7], scene={"wind": None})
        self.assertIn("no draw commands", result["images"][0]["error"])
        self.assertIn("PtVortexelWind: no wind input", result["not_drawn"])
        self.assertNotIn("path", result["images"][0])

    def test_flow_map(self):
        from PySide6.QtGui import QImage

        def capture(texture, zero):
            self.stock.load(self.stock.named("11_it10_002"))
            emitter = self.session.documents["x"].document.effect.emitters[3]
            flow = next(it for it in emitter.items if it.type == "FlowMap")
            flow.extras["texture"] = f"Art/VFX/Texture/Common/FlowMap/11_flowmap_{texture}.tex"
            if zero:
                flow.fields["strength.s"] = flow.fields["strength.r"] = 0.0
            result = self.render(3, [5, 17], yaw=20, pitch=-60, fit="all")
            images = []
            for image in result["images"]:
                self.assertGreater(image["pixels"]["pixels_changed"], 0)
                images.append(QImage(image["path"]).copy())
            self.session.close("x")
            self.session.app().processEvents()
            return images

        # Isolate the texture binding from the flow strength and phase in the particle columns.
        for zero in (False, True):
            for a, b in zip(capture("002_MSK2", zero), capture("003_MSK4", zero)):
                self.assertEqual(a == b, zero)

    def test_ground_depth(self):
        source = self.stock.load(self.stock.named("11_it10_002"))
        with self.assertRaisesRegex(ValueError, "ground height"):
            self.render(1, [9], ground_depth=True, scene={"ground": None})
        for enabled, height, visible in [(False, 0, False), (True, 0, True),
                                         (True, -20, False), (True, 0, True), (False, 0, False)]:
            result = self.render(1, [9], fit="all", yaw=20, pitch=-30,
                                 ground_depth=enabled, scene={"ground": height})
            image = result["images"][0]
            self.assertEqual(result["scene"]["ground_depth"], enabled)
            self.assertEqual(image["particles"], 1)
            self.assertEqual(image["pixels"]["pixels_changed"] > 0, visible)
        self.assertEqual(write_effect(self.session.documents["x"].document.effect), source)

    def test_flow_disables_cutout(self):
        from file_handlers.efx.motion.rules import motion_rules
        from tools.efx_mcp.metrics import timeline
        from tools.efx_mcp.scene import inputs

        self.stock.load(self.stock.named("11_hit_elem_stun"))
        held = self.session.documents["x"]
        made = timeline(held.document, self.session._host(held), 4, 0, packs=True, **inputs(5571972)[0])
        motion = next(run.emitter.motion for run in made.effect_run.runs if run.track.index == 1)
        self.assertTrue(motion.constant.uvs.header.attributes & 1)
        self.assertFalse(motion.cutting)
        draw = next(draw for draw in made.draws[3] if draw.track == 1)
        self.assertEqual(draw.vertices, 4)
        self.assertFalse(draw.cutouts)
        self.assertEqual(next(row[3][0] for row in motion.columns if row[0] == "uv"), 1)
        dd2 = motion_rules(5965310)["vertex"]["columns"]["UVSequence"]
        self.assertIn("uv_cutout", str(dd2["forms"]))
        result = self.render(1, [3, 16], fit="all", yaw=20, pitch=-30)
        for image in result["images"]:
            self.assertGreater(image["pixels"]["pixels_changed"], 0)

    def test_ground_projection(self):
        import numpy as np
        from file_handlers.mesh.lit_preview import free_camera
        from file_handlers.mesh.scene_effect_ground import pixel_plane

        for pitch, pos in [(-30, [2, 5, 6]), (30, [2, -1, 6])]:
            camera = free_camera(pos, pitch, 15, 0.1, 100, (960, 540))
            coeffs = pixel_plane(camera, 2.0, camera.size)
            for point in [(0, 2, 0, 1), (1, 2, 1, 1), (2, 2, -2, 1)]:
                clip = np.array(point) @ camera.view_matrix().T @ camera.projection()
                x, y, z, _ = clip / clip[3]
                self.assertAlmostEqual(np.dot(coeffs, ((x + 1) * 480, (1 - y) * 270, 1)), z, places=6)
        edge = free_camera([0, 2, 5], 0, 0, 0.1, 100, (960, 540))
        self.assertEqual(pixel_plane(edge, 2.0, edge.size), (0, 0, 0))


if __name__ == "__main__":
    unittest.main()
