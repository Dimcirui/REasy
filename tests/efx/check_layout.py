"""Wilds GPU saved particles in stock effects. Requires PAKs and the preview device."""
from __future__ import annotations

import struct
import unittest

import numpy as np

from stock import Stock, VERSION
from check_wind import still_particle
from file_handlers.efx.codec import write_effect
from file_handlers.efx.motion.gpu import record, recover_layout, saved_layout
from file_handlers.efx.motion.rules import gpu_rules
from tools.efx_mcp.metrics import timeline
from tools.efx_mcp.scene import inputs


class LayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.session = cls.stock.session

    def load(self, name, index):
        data = self.stock.load(self.stock.named(name))
        doc = self.session.documents["x"].document
        return data, doc.effect.emitters[index]

    def replay(self, index, **options):
        held = self.session.documents["x"]
        t = timeline(held.document, self.session._host(held), 6, 0, packs=True, **inputs(VERSION, options)[0])
        return t.isolated(frozenset({index}))

    def test_table(self):
        _, source = self.load("11_evc0026_50_401", 3)
        item = next(i for i in source.items if i.type == "Layout")
        fields = item.fields | item.extras
        table = bytearray(32)
        made = saved_layout(fields, table)
        data = record(fields | made, gpu_rules(VERSION)["writers"]["Layout"])
        flags, count, base, width, *offsets = struct.unpack("<13I", data)
        self.assertEqual((flags, count, base, width), (63, 31, 32, 2))
        self.assertEqual(offsets, [n * count for n in (0, 12, 16, 28, 44, 56, 68, 72, 76)])
        for i in (0, 2, 10, 30):
            point = fields["ribbonControlPoints"][i * width + 1]
            self.assertEqual(struct.unpack_from("<3f", table, base + offsets[8] + 12 * (width * i + 1)),
                             tuple(point[k] for k in "xyz"))
        self.assertIn("expected 31", saved_layout(fields | {"scales": []}, bytearray()))
        self.assertNotIn("Layout", gpu_rules(5965310)["writers"])

    def test_stock(self):
        for stem, index, count in (("11_evc0002_50_006", 13, 19), ("11_evc0002_50_606", 11, 69),
                                   ("11_evc0003_50_003", 0, 108), ("11_evc0026_50_401", 3, 31),
                                   ("11_evc0017_50_002", 8, 5)):
            with self.subTest(stem=stem):
                data, emitter = self.load(stem, index)
                t = self.replay(index)
                self.assertFalse(t.tracks[0].unbuilt)
                self.assertTrue(t.tracks[0].draw_checked)
                _, final, points = t.shots[0][0]
                self.assertEqual(points.shape, (count, 3))
                self.assertTrue(np.isfinite(points).all())
                if stem == "11_evc0002_50_006":
                    item = next(i for i in emitter.items if i.type == "Layout")
                    positions = np.array([[p[k] for k in "xyz"] + [1] for p in item.extras["positions"]])
                    np.testing.assert_allclose(points, (positions @ final)[:, :3], atol=0.00001)
                self.assertEqual(write_effect(self.session.documents["x"].document.effect), data)

    def test_raw_life_words(self):
        _, emitter = self.load("11_evc0014_50_100", 29)
        item = next(i for i in emitter.items if i.type == "Layout")
        first = next(i for i, row in enumerate(item.extras["lifes"]) if row["life"] < 0)
        table = bytearray()
        made = saved_layout(item.fields | item.extras, table)
        self.assertEqual(struct.unpack_from("<i", table, made["@offsets"][4] + 12 * first)[0],
                         item.extras["lifes"][first]["life"])
        track = self.replay(29).tracks[0]
        self.assertFalse(track.unbuilt)
        self.assertIn("Layout: unknown saved life states skipped", track.approximations)
        self.assertIsNone(recover_layout(item.fields | item.extras)[1])

    def test_unsafe_rows(self):
        data, emitter = self.load("11_evc0103_50_029", 24)
        item = self.session.item(emitter, "Layout")
        fields = item.fields | item.extras
        self.assertEqual(saved_layout(fields, bytearray()), "Layout: non-finite scales")
        view, note = recover_layout(fields)
        self.assertIn("kept 7/33", note)
        for key, rows in item.extras.items():
            if isinstance(rows, list):
                self.assertEqual(view[key], rows[1:8])
        self.assertIsInstance(saved_layout(view, bytearray()), dict)
        result = self.session.simulate("x", frames=141, only=[24], every=10, check_draws=True)["emitters"][0]
        self.assertIn(note, result["status"]["approximations"])
        self.assertTrue(result["status"]["draw_checked"])
        self.assertEqual(result["first_frame"], 130)
        self.assertEqual(result["samples"][13]["count"], 7)
        self.assertGreater(result["samples"][14]["count"], 7)
        self.assertEqual(write_effect(self.session.documents["x"].document.effect), data)

    def test_recover_ribbon_stride(self):
        _, sample = self.load("11_evc0026_50_401", 3)
        item = self.session.item(sample, "Layout")
        fields = item.fields | item.extras
        fields["lifes"] = [dict(life=5, lifeMax=12, lifeState=0) for _ in range(31)]
        fields["lifes"][1]["lifeState"] = 99
        fields["ribbonControlPoints"][9]["z"] = float("inf")
        view, note = recover_layout(fields)
        self.assertIn("skipped [1, 4]", note)
        points = fields["ribbonControlPoints"]
        self.assertEqual(view["ribbonControlPoints"], points[:2] + points[4:8] + points[10:])
        self.assertEqual(len(view["ribbonControlPointCounts"]), 29)
        self.assertIsInstance(saved_layout(view, bytearray()), dict)
        fields["lifes"][1]["lifeState"] = 0
        self.assertIsNone(recover_layout(fields)[1])
        self.assertEqual(saved_layout(fields, bytearray()), "Layout: non-finite ribbonControlPoints")

    def test_saved_motion(self):
        _, sample = self.load("11_evc0017_50_002", 8)
        item = next(i for i in sample.items if i.type == "Layout")
        _, emitter = self.load("11_it01_902", 7)
        wind = still_particle(emitter)
        wind.update({"initialTransitionRate.s": 0.0, "transitionRate.s": 0.0, "transitionRate.r": 0.0})
        emitter.items.insert(-1, item)
        item.fields["particleLength"] = 1
        for key, value in item.extras.items():
            if isinstance(value, list):
                item.extras[key] = value[:1]
        item.extras.update(positions=[dict(x=0.3, y=0.4, z=-0.2)], particleTimes=[{"value": 0.5}],
                           velocities=[dict(x=0.1, y=-0.05, z=0.05)], gravities=[{"value": 0.0}],
                           lifes=[dict(life=5, lifeMax=8, lifeState=1)])

        def frames():
            return self.session.simulate("x", frames=20, only=[7], every=1)["emitters"][0]

        moving = frames()
        self.assertEqual(moving["samples"][0]["mean"], [0.3, 0.4, -0.2])
        self.assertEqual(moving["samples"][4]["mean"], [0.7, 0.2, 0.0])
        self.assertEqual(moving["last_frame"], 15)  # five remaining keep frames followed by ten vanish frames
        item.fields["saveVelocity"] = 0
        self.assertEqual(frames()["samples"][4]["mean"], [0.3, 0.4, -0.2])
        item.fields["saveLife"] = 0
        self.assertEqual(frames()["last_frame"], 19)

    def test_one_point_ribbon_isolated(self):
        _, emitter = self.load("11_evc2018_50_001", 0)
        self.session.item(emitter, "TypeRibbonFollow").fields["stretchType"] = 0
        rows = self.session.simulate("x", 6, check_draws=True)["emitters"]
        self.assertIn("TypeRibbonFollow: shapeDivision 1", rows[0]["status"]["not_built"])
        self.assertTrue(any(row["peak_count"] for row in rows[1:]))


if __name__ == "__main__":
    unittest.main()
