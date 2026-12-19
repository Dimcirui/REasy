"""GPU particle contacts, independent of ground and scene colliders, on local Wilds packs."""
from __future__ import annotations

import copy
import unittest

import check_vortexel as stock_case
from file_handlers.efx.motion.vortexel import RIGID, SHAPES
from file_handlers.efx.motion.vortexel_pairs import MAX_PARTICLES


SCENE = dict(ground=None, owner={"0": [0., .35, 0.]}, stable_slots=True)


class PairTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        stock_case.VortexelTests.setUpClass()
        cls.fixture = stock_case.VortexelTests()
        cls.stock, cls.session = cls.fixture.stock, cls.fixture.session
        cls.stock.load(cls.stock.named("11_it01_902"))
        original = cls.session.documents["x"].document.effect.emitters[7]
        cls.shape = next(item for item in original.items if item.type == "EmitterShape3D")

    def setUp(self):
        self.fixture.setUp()
        self.entry = self.fixture.entry
        shape = copy.deepcopy(self.shape)
        shape.fields.update({"rangeX.s": 0., "rangeY.s": 0., "rangeZ.s": 0., "rangeX.r": 0., "rangeY.r": .065,
                             "rangeZ.r": 0., "shapeType": 0, "localRotation.x": 0., "localRotation.y": 0.,
                             "localRotation.z": 0., "useExtension": 0, "boxScaleX.s": 1., "boxScaleX.r": 0.,
                             "boxScaleZ.s": 1., "boxScaleZ.r": 0.})
        self.entry.items.insert(4, shape)
        rigid = copy.deepcopy(self.fixture.examples[RIGID])
        rigid.fields.update({"shape": 0, "ignoreScale": 1, "size.x": .075, "size.y": .075, "size.z": .075,
                             "initAngularVelocityX.s": 0., "initAngularVelocityY.s": 0., "initAngularVelocityZ.s": 0.,
                             "interactParticle": 1, "collideBrickTree": 0})
        self.entry.items.insert(-1, rigid)
        self.fields = {item.type: item.fields for item in self.entry.items}
        self.fields["Velocity3D"]["speed"] = (0., 0.)
        self.count(2)

    def count(self, n):
        self.fields["Spawn"].update({"originalMaxParticles": n, "spawnNum.s": n, "spawnNum.r": n})
        self.fields["TypeGpuBillboard"]["particleNum"] = n

    def probe(self, frames=(0,), scene=SCENE, index=7):
        result = self.session.trace("x", index, list(frames), scene=scene, limit=2)
        self.assertFalse(result["status"]["not_built"])
        return result["samples"]

    def test_impulse_and_off(self):
        first, last = self.probe([0, 7])
        details = first["vortexel_pairs"]
        self.assertEqual([details[k] for k in ("active", "in_grid", "zero_radius", "directed", "entries",
                                               "involved", "max_neighbors")], [2, 2, 0, 2, 2, 2, 1])
        a, b = details["samples"]
        self.assertEqual([a["slot"], b["slot"]], [0, 1])
        self.assertAlmostEqual(a["radius"], .075, places=3)
        self.assertGreater(a["velocity"][1], .2)
        self.assertAlmostEqual(a["velocity"][1], -b["velocity"][1], places=4)
        self.assertGreater(last["particles"][0]["world"][1] - first["particles"][0]["world"][1], .02)
        self.fields[RIGID]["interactParticle"] = 0
        start, end = self.probe([0, 7])
        self.assertNotIn("vortexel_pairs", start)
        for p, q in zip(start["particles"], end["particles"], strict=True):
            self.assertEqual(p["world"], q["world"])

    def test_shape_commits(self):
        for shape in range(len(SHAPES)):
            with self.subTest(shape=shape):
                self.fields[RIGID]["shape"] = shape
                pairs = self.probe(scene=SCENE | dict(stable_slots=False))[0]["vortexel_pairs"]
                self.assertEqual(pairs["directed"], 2)
                self.assertEqual([s["compact_index"] for s in pairs["samples"]], [0, 1])

    def test_dense_repeat(self):
        self.count(250)
        result = self.session.compare("x", 7, [0, 1, 3, 7], [dict(edits=[dict(item=RIGID,
                                      values={"interactParticle": 0})])], scene=SCENE, limit=4)
        pairs = result["base"]["samples"][0]["vortexel_pairs"]
        self.assertEqual(pairs["entries"], 250 * 249)
        self.assertEqual(pairs["max_neighbors"], 249)
        for row in result["repeat"]["samples"]:
            self.assertEqual(row["changes"], {})
        off = result["variants"][0]["samples"]
        self.assertNotIn("vortexel_pairs", off[0])
        self.assertIn("vortexel_pairs", off[0]["changes"])
        self.assertIn("stats.max", off[-1]["changes"])

    def test_capacity_boundaries(self):
        for cap in [1, MAX_PARTICLES + 1, MAX_PARTICLES]:
            self.count(cap)
            row = self.probe()[0]
            self.assertEqual(row["count"], cap)
            if cap == MAX_PARTICLES:
                self.assertEqual(row["vortexel_pairs"]["directed"], cap * (cap - 1))
            else:
                self.assertNotIn("vortexel_pairs", row)

    def test_zero_thickness(self):
        self.stock.load(self.stock.named("11_gm452_000_02"))
        pairs = self.probe(index=1)[0]["vortexel_pairs"]
        self.assertEqual(pairs["active"], 25)
        self.assertEqual(pairs["zero_radius"], 25)
        self.assertEqual(pairs["in_grid"], 0)
        self.assertEqual(pairs["directed"], 0)
        track = self.session.documents["x"].document.effect.emitters[1]
        next(item.fields for item in track.items if item.type == RIGID)["size.y"] = .5
        self.assertEqual(self.probe(index=1)[0]["vortexel_pairs"]["in_grid"], 25)


if __name__ == "__main__":
    unittest.main()
