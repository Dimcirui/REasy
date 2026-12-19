"""The static and skinned Wilds rough-transparent mesh passes on the real Stage device."""
from __future__ import annotations

import tempfile
import unittest

import numpy as np
from PySide6.QtGui import QImage

from stock import Stock


class SurfaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.session = cls.stock.session

    def images(self, stem, index, frames):
        self.stock.load(self.stock.named(stem))
        with tempfile.TemporaryDirectory() as out:
            r = self.session.render("x", frames, out, size=(480, 270), yaw=20, pitch=-55, checkerboard=True,
                                    only=[index], scene=dict(clusters=True, stable_slots=True, ground=None))
            for f in r["images"]:
                self.assertFalse(f["failures"] or f["not_drawn"] or f["missing_textures"])
                self.assertEqual(f["draws"]["clusters"], 1)
                self.assertGreater(f["pixels"]["pixels_off_border"], 3000)
                image = QImage(f["path"]).convertToFormat(QImage.Format.Format_RGBA8888)
                rgb = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.width(), 4)
                yield rgb[:, :, :3].astype(int)

    def test_static(self):
        image, = self.images("11_evc2003_50_000", 5, [30])
        r, g, b = image.transpose(2, 0, 1)
        # The opaque centre alone passes the non-empty test. Look for the
        # intermediate blue-grey of the blurred background around it too.
        self.assertGreater(((b > r + 8) & (r > 50) & (r < 165)).sum(), 3000)
        self.assertGreater(((r > g + 8) & (g > b + 12) & (g > 28)).sum(), 500)

    def test_skinning(self):
        start, moved = self.images("11_evc2003_50_006", 0, [0, 5])
        self.assertGreater(np.any(start != moved, axis=2).sum(), 20)
        for frame in (start, moved):
            r, g, b = frame.transpose(2, 0, 1)
            # On this material white squares show through with an amber tint.
            # Black fallback textures and zero thickness both lose the tint.
            self.assertGreater(((r > g + 8) & (g > b + 12) & (g > 28)).sum(), 1000)


if __name__ == "__main__":
    unittest.main()
