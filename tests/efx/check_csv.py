"""Wilds assignment and destination lookups, using the actual PAK tables and GPU kernels."""
from __future__ import annotations

import struct
import unittest

import numpy as np

from check_wind import still_particle
from stock import Stock, VERSION
from file_handlers.efcsv import read_efcsv
from file_handlers.efx.motion.gpu import record
from file_handlers.efx.motion.rules import gpu_rules


class TableTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.session = cls.stock.session

    def load(self, stem, index):
        self.stock.load(self.stock.named(stem))
        return self.session.documents["x"].document.effect.emitters[index]

    def test_assignment(self):
        e = self.load("11_evc0105_50_040", 5)
        item = next(a for a in e.items if a.type == "AssignCSV")
        table = self.session._host(self.session.documents["x"]).resolve_resource(item.extras["positionList"])
        rows = np.array(read_efcsv(table[1]).rows)
        self.assertEqual(rows.shape, (3919, 3))
        trace = self.session.trace("x", 5, [0], limit=1024, scene=dict(stable_slots=True))
        self.assertEqual(trace["status"]["not_built"], [])
        sample, = trace["samples"]
        translation = np.array(sample["transform"]).reshape(4, 4)[-1, :3]
        points = np.array([p["world"] for p in sample["particles"]])
        self.assertEqual(len(points), 6)
        error = np.abs(points[None, :, :] - translation - rows[:, None, :]).max(axis=2).min(axis=0)
        self.assertLess(float(error.max()), .00005)

    def test_easing(self):
        item = next(a for a in self.load("11_em5010_004", 3).items if a.type == "DestinationCSV")
        e = self.load("11_it01_902", 7)
        wind = still_particle(e)
        wind.update({"initialTransitionRate.s": 0., "transitionRate.s": 0., "transitionRate.r": 0.})
        e.items.insert(-1, item)
        item.fields.update({"interpolateFrame.s": 4, "interpolateFrame.r": 0, "interpolateDelayFrame.s": 2,
                            "useTableRange": 1, "tableRange.s": 1, "tableRange.r": 0})
        t = np.clip((np.arange(8) - 2) / 4, 0, 1)
        for i, expected in enumerate((t, t*t, t*(2-t), t*t*(3-2*t))):
            item.fields["interpolateType"] = i
            sample = self.session.trace("x", 7, list(range(8)))["samples"]
            pts = np.array([row["particles"][0]["world"] for row in sample])
            np.testing.assert_allclose(pts, expected[:, None] * [.25, -.5, 0.], atol=1e-6)

    def test_record(self):
        item = next(a for a in self.load("11_em5010_004", 3).items if a.type == "DestinationCSV")
        writer = gpu_rules(VERSION)["writers"][item.type]
        slots = gpu_rules(VERSION)["device"]["unified"]["tables"][item.type]
        values = item.fields | dict(randomizeIndexOrder=1, useTableRange=1, resetRotation=1, resetScale=1)
        for i, name in enumerate(slots):
            values["@" + name] = i * 144
            values["@" + name + ".rows"] = 5 + i
        data = struct.unpack("<15I", record(values, writer))
        self.assertEqual(data[:7], (62, 0, 0, 5, 20, 0, 0))
        self.assertEqual(data[7:], (0, 5, 144, 6, 288, 7, 432, 8))
        self.assertNotIn(item.type, gpu_rules(5965310)["writers"])

    def test_stock_holograms(self):
        for stem, index, count in (("11_em0070_11_052", 2, 523), ("11_em5010_004", 3, 6), ("11_em5011_002", 3, 27)):
            self.load(stem, index)
            trace = self.session.trace("x", index, [0, 20], scene=dict(stable_slots=True))
            self.assertEqual(trace["status"]["not_built"], [])
            self.assertTrue(trace["status"]["draw_checked"])
            self.assertEqual(trace["samples"][-1]["count"], count)
            low, high = [row["particles"][0]["world"] for row in trace["samples"]]
            self.assertGreater(low[1] - high[1], 1.)


if __name__ == "__main__":
    unittest.main()
