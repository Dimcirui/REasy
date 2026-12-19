"""Wilds scene colour, reduced scene sampling, and diagnostic background. Needs PAKs and D3D12."""
from __future__ import annotations

import tempfile
import unittest

from stock import Stock


class PostTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.session = Stock().session

    def tearDown(self):
        if "x" in self.session.documents:
            self.session.close("x")
            self.session.app().processEvents()

    def test_scaled_empty(self):
        import numpy as np
        from PySide6.QtGui import QImage
        from file_handlers.mesh.scene_effect_ground import TILE
        from tools.efx_mcp.render import _framed, pixels

        image = QImage(406, 239, QImage.Format.Format_RGBA8888)
        a = np.frombuffer(image.bits(), np.uint8).reshape(image.height(), image.width(), 4)
        y, x = np.ogrid[:image.height(), :image.width()]
        pair = np.array([[20, 20, 20, 255], [183, 195, 212, 255]], np.uint8)
        a[:] = pair[((x // TILE) ^ (y // TILE)) & 1]
        for size in ((201, 120), (406, 239), (354, 218)):
            ref = pixels(_framed(image, size), True, image)
            self.assertEqual(ref["pixels_changed"], 0)
            self.assertEqual(ref["border_rgb"], pair[:, :3].tolist())
        a[100:160, 70:100, 0] = 255
        test = pixels(_framed(image, (201, 120)), True, image)
        self.assertGreater(test["pixels_off_border"], 300)
        self.assertLess(test["pixels_changed"], 600)

    def compare(self, stem, index, frames, item, values):
        self.session.open("pak://" + stem, "x", summary=True)
        draw, = self.session.trace("x", index, [frames[-1]])["samples"][0]["draws"]
        self.assertEqual(draw["sub"], 13)
        with tempfile.TemporaryDirectory() as target:
            result = self.session.compare("x", index, frames, [dict(edits=[dict(item=item, values=values)])],
                                          out=target, scene=dict(stable_slots=True),
                                          render=dict(pitch=-30, yaw=20, checkerboard=True))
            for sample in result["repeat"]["samples"]:
                self.assertEqual(sample["pixels"]["changed"], 0)
            samples = result["variants"][0]["samples"]
            self.assertGreater(samples[-1]["pixels"]["outside_repeat"], 0)
            for sample in samples:
                self.assertEqual(sample["image"]["failures"], [])
            return draw, samples

    def test_distortion(self):
        draw, _ = self.compare("11_em0162_00_021", 1, [4, 10], "Distortion", dict(influence=0.))
        self.assertEqual(draw["program"], "BillboardDistortionShader")
        self.assertNotIn("downsample", draw)

    def test_reduced_gpu(self):
        draw, samples = self.compare("11_evc0013_50_016", 2, [4, 9], "LuminanceBleed",
                                     dict(colorScaler=20., slide=1., bleed=300.))
        self.assertTrue(draw["downsample"])
        self.assertEqual(draw["program"], "RibbonLengthLuminanceBleedShader")
        self.assertEqual(draw["instances"], 15)
        self.assertEqual(samples[0]["image"]["pixels"]["pixels_changed"], 0)
        self.assertEqual(samples[0]["pixels"]["changed"], 0)

    def test_reduced_cpu(self):
        draw, _ = self.compare("11_evc0013_50_016", 3, [4, 9], "LuminanceBleed",
                               dict(colorScaler=20., slide=1., bleed=300.))
        self.assertTrue(draw["downsample"])
        self.assertIn("/ribbonlb.vsdf.", draw["pack"])


if __name__ == "__main__":
    unittest.main()
