"""Wilds ribbon segments must keep their original corners when the lighting atlas is active."""
from __future__ import annotations

import json
import tempfile
import unittest

import numpy as np

from stock import Stock, VERSION
from file_handlers.efx.codec import write_effect
from file_handlers.efx.motion.draws import ordered
from file_handlers.efx.motion.rules import motion_rules
from tools.efx_mcp.metrics import timeline
from tools.efx_mcp.scene import inputs

SCENE = dict(stable_slots=True, ground=None, owner={"0": [0, 0, 0], "10": [.2, 1., .3]})
JOINTS = {"Head": {"0": [0, 1, 0]}, "Jaw": {"0": [0, 0, 0], "20": [.3, .5, 0]},
          "R_Jaw": {"0": [0, 1, 0], "20": [.75, 1, 0]}}
FOREARM = {"L_ForearmTwist_HJ_02": {"0": [0, 0, 0], "40": [.2, 0, .1], "60": [.3, .35, 0],
                                  "80": [.2, .05, .2], "100": [.45, .2, 0]}}


def triangles(draw):
    vertices = np.frombuffer(draw.instances, "<u4").reshape(-1, draw.stride // 4)
    data = draw.indices
    if draw.sorting:
        data = ordered(draw, "indices", motion_rules(VERSION)["draw"], np.eye(4)[:3])
    indices = np.frombuffer(data, "<u2")
    windows = np.lib.stride_tricks.sliding_window_view(indices, 3)
    # Exclude strip cuts, atlas IDs and the lighting grid coordinate.
    columns = [i for i in range(vertices.shape[1]) if i not in (6, 10)]
    return vertices[windows[(windows != 65535).all(axis=1)]][:, :, columns]


class RibbonAtlasTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.s = cls.stock.session

    def test_geometry(self):
        for stem, idx, per, frames in (("11_hit_arrow_000", 5, 4, 10), ("11_em0022_00_200", 3, 5, 10),
                                       ("11_em0009_00_952", 7, 4, 10), ("11_em0008_00_008", 5, 4, 12),
                                       ("11_evc0002_50_904", 2, 4, 10), ("11_evc0003_50_952", 8, 4, 23),
                                       ("11_em0150_50_012", 8, 4, 23)):
            with self.subTest(stem=stem):
                raw = self.stock.load(self.stock.named(stem))
                held = self.s.documents["x"]
                scene = SCENE | (dict(joints=JOINTS) if frames == 23 else {})
                def capture(atlas):
                    setup, _ = inputs(VERSION, scene | dict(particle_atlas=atlas))
                    t = timeline(held.document, self.s._host(held), frames, 0, packs=True, **setup)
                    self.assertEqual(any(s.startswith("quadPolygonRibbon:") for s in t.tracks[idx].approximations),
                                     stem == "11_em0150_50_012")
                    return [(at, dr) for at, frame in enumerate(t.draws)
                            for dr in frame if dr.top_index == idx and not dr.nested]
                lit, plain = capture(True), capture(False)
                self.assertTrue(lit)
                edges = 0
                for (tick, a), (at, b) in zip(lit, plain, strict=True):
                    self.assertEqual(tick, at)
                    self.assertTrue(a.atlas_program)
                    self.assertEqual(a.pack.split("/")[-1].split(".")[0].endswith("qd"), per == 5)
                    self.assertFalse(b.atlas_program)
                    self.assertFalse(a.lights)
                    v = np.frombuffer(a.instances, "<u4").reshape(-1, 12)
                    info = np.frombuffer(a.atlas_records, "<u4").reshape(-1, 12)
                    self.assertEqual(len(a.indices) // 2, len(info) * (5 if per == 4 else 10))
                    np.testing.assert_array_equal(v[:, 6] & 65535, np.arange(len(info)).repeat(per))
                    np.testing.assert_array_equal(triangles(a), triangles(b))
                    self.assertFalse(info[0, 3] & 256 or info[-1, 3] & 512)
                    np.testing.assert_array_equal(info[:-1, 3] & 512, (info[1:, 3] & 256) << 1)
                    self.assertTrue(np.all(info[:, 7] == 1 << 16))
                    edges += np.count_nonzero(info[:, 3] & 256)
                if stem == "11_em0009_00_952":
                    self.assertGreater(edges, 10)
                self.assertEqual(write_effect(held.document.effect), raw)

    def test_width_divisions(self):
        self.stock.load(self.stock.named("11_evc0004_50_062"))
        held = self.s.documents["x"]
        doc = held.document
        trail = doc.effect.emitters[29]
        doc.effect.emitters[:] = [trail]
        self.s.item(trail, "TypePolygonTrail").fields["numVerticalDivision"] = 2
        self.s.item(trail, "Spawn").fields.update(maxParticles=2, **{
            "emitterDelayFrame.s": 0, "emitterDelayFrame.r": 0, "spawnNum.s": 2, "spawnNum.r": 2})

        def capture(active):
            scene = SCENE | dict(particle_atlas=active, joints={"L_ForearmTwist_HJ_02": SCENE["owner"]})
            return timeline(doc, self.s._host(held), 9, 0, packs=True, **inputs(VERSION, scene)[0]).draws[-1][0]

        lit, plain = capture(True), capture(False)
        self.assertEqual(lit.stride, 36)
        self.assertTrue(lit.sorting)
        self.assertTrue(lit.atlas_program)
        self.assertFalse(plain.atlas_program)
        np.testing.assert_array_equal(triangles(lit), triangles(plain))
        info = np.frombuffer(lit.atlas_records, "<u4").reshape(2, 3, 12, 12)
        vertices = np.frombuffer(lit.instances, "<u4").reshape(-1, 4, 9)
        np.testing.assert_array_equal(vertices[:, :, 6], np.arange(72).repeat(4).reshape(-1, 4))
        np.testing.assert_allclose(info.reshape(-1, 12)[:, :3].view("<f4"),
                                   vertices[:, :, 1:4].view("<f4").mean(axis=1), atol=1.e-6)
        self.assertTrue(np.all(info[..., 7] == (1 << 16) + 12))
        for column in range(3):
            for row in range(12):
                expected = (row > 0) | (row < 11) << 1 | (column > 0) << 2 | (column < 2) << 3
                self.assertTrue(np.all(info[:, column, row, 3] >> 8 == expected))

    def test_trail(self):
        raw = self.stock.load(self.stock.named("11_evc0004_50_062"))
        with tempfile.TemporaryDirectory() as out:
            r = self.s.compare("x", 29, [58, 72, 84], [dict(scene=dict(indirect=dict(volume=[10., 0., 0.])))],
                               scene=dict(ground=None, stable_slots=True, joints=FOREARM), out=out,
                               render=dict(only=[29, 31], lighting_samples=3, width=480, height=270, yaw=5, pitch=-20))
        for q in r["repeat"]["samples"]:
            self.assertEqual(q["pixels"]["changed"], 0)
        red, = r["variants"]
        self.assertFalse(red["not_drawn"])
        for q in red["samples"]:
            self.assertGreater(q["pixels"]["outside_repeat"], 50)
        results = {d["emitter"]: d for d in red["samples"][-1]["particle_lighting"]}
        for index, count in ((29, 12), (31, 18)):
            self.assertEqual(results[index]["count"], count)
            first = results[index]["records"][0]
            self.assertFalse(first["left"] or first["right"] or first["previous"])
            self.assertTrue(first["following"])
            self.assertGreater(first["center"][0], 10.)
        self.assertEqual(write_effect(self.s.documents["x"].document.effect), raw)

    def test_chain(self):
        self.stock.load(self.stock.named("11_em0009_00_952"))
        with tempfile.TemporaryDirectory() as out:
            r = self.s.compare("x", 7, [4, 7], [dict(scene=dict(indirect=dict(volume=[10., 0., 0.]))),
                                                dict(scene=dict(particle_atlas=False))],
                               scene=SCENE, out=out, render=dict(lighting_samples=32, width=480, height=270,
                                                               yaw=5, pitch=-20))
            json.dumps(r, allow_nan=False)
        red, off = r["variants"]
        for row in [r["base"], r["repeat"], red, off]:
            self.assertFalse(row["not_drawn"])
        for q in r["repeat"]["samples"]:
            self.assertEqual(q["pixels"]["changed"], 0)
        for sample in red["samples"]:
            self.assertGreater(sample["pixels"]["outside_repeat"], 50)
            draw, = sample["particle_lighting"]
            self.assertEqual(draw["family"], "atlas")
            self.assertEqual(sum(draw["levels"]), draw["count"] - draw["unallocated"])
            records = draw["records"]
            self.assertFalse(records[0]["previous"])
            self.assertTrue(records[0]["following"] and records[1]["previous"])
            self.assertGreater(records[0]["center"][0], 10)
            self.assertGreater(records[0]["nonzero"], 0)
        self.assertFalse(off["samples"][-1]["particle_lighting"])


if __name__ == "__main__":
    unittest.main()
