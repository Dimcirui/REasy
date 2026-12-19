"""Wilds GPU RepeatArea. Tests real readbacks, including the dedicated RibbonFollow program."""
from __future__ import annotations

import unittest

import numpy as np

from stock import Stock, VERSION
from check_wind import still_particle
from file_handlers.efx.motion.rules import gpu_rules
from tools.efx_mcp.metrics import timeline
from tools.efx_mcp.scene import inputs


class RepeatTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.session = cls.stock.session

    def load(self, stem, index):
        self.stock.load(self.stock.named(stem))
        return self.session.documents["x"].document.effect.emitters[index]

    def points(self, index, frames=12, scene=None):
        opened = self.session.documents["x"]
        args, _ = inputs(VERSION, scene)
        t = timeline(opened.document, self.session._host(opened), frames, 0, packs=True, **args)
        run = next(r for r in t.effect_run.runs if r.track.index == index)
        self.assertFalse(run.track.unbuilt)
        self.assertTrue(run.track.draw_checked)
        self.assertFalse(run.track.undrawn)
        self.assertIn("RepeatArea", run.emitter.item_buffer.current)
        return [p for shot in t.shots for track, _, p in shot if track is run.track]

    def test_wrap(self):
        sample = self.load("11_evc0017_50_048", 1)
        repeat = next(it for it in sample.items if it.type == "RepeatArea")
        c = self.load("11_it01_902", 7)
        wind = still_particle(c)
        wind.update({"initialTransitionRate.s": 0.0, "transitionRate.s": 1.0, "transitionRate.r": 0.0,
                     "transitionWaitFrame": 0, "transitionBlendFrame": 0, "maxSpeed": 100.0,
                     "transitionThreshold": 0.0})
        c.items.insert(-1, repeat)
        repeat.fields.update({"size.x": 0.25, "size.y": 0.35, "size.z": 0.5})

        def xs(**scene):
            return np.concatenate(self.points(7, 6, {"wind": [6, 0, 0], **scene}))[:, 0]

        expected = np.array([0, 0.1, 0.2, -0.2, -0.1, 0])
        np.testing.assert_allclose(xs(), expected, atol=1e-5)
        np.testing.assert_allclose(xs(owner={0: [2, 4, -1]}), expected + 2, atol=1e-5)
        quarter_turn = [[0, 1, 0, 0], [-1, 0, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]
        # Extents are stored as halfs. Rotating 90 degrees uses the Y extent on world X.
        np.testing.assert_allclose(xs(owner={0: quarter_turn}), [0, 0.1, 0.2, 0.3, -0.3, -0.2], atol=0.0003)
        repeat.fields["disableRepeatX"] = 1
        np.testing.assert_allclose(xs(), np.arange(6) * 0.1, atol=1e-5)

    def test_stock(self):
        self.assertIn("RepeatArea", gpu_rules(5965310)["device"]["unbuilt"])
        for stem, index in (("11_evc0017_50_048", 1), ("11_evc0031_50_020", 0), ("11_st551_camera_000", 0),
                            ("11_evc0026_50_401", 8), ("11_st554_camera_000", 0)):
            with self.subTest(stem=stem):
                self.load(stem, index)
                result = np.concatenate(self.points(index, 20))
                self.assertGreater(len(result), 0)
                self.assertTrue(np.isfinite(result).all())


if __name__ == "__main__":
    unittest.main()
