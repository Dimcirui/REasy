"""Wilds CPU ribbon motion, joint traces and material formulas. Requires PAKs and fastparticles."""
from __future__ import annotations

import unittest

import numpy as np

from stock import Stock
from file_handlers.efx.codec import write_effect


class RibbonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.session = cls.stock.session

    def load(self, name, index):
        data = self.stock.load(self.stock.named(name))
        doc = self.session.documents["x"].document
        return data, doc.effect.emitters[index]

    def moved(self, local, rotated, repeat, stretch):
        _, emitter = self.load("11_evc0033_50_012", 0)
        self.session.documents["x"].document.effect.emitters[:] = [emitter]
        emitter.items[:] = [it for it in emitter.items
                            if it.type not in ("Layout", "Noise", "AngularVelocity3D", "EmitterShape3D")
                            and (repeat or it.type != "RepeatArea")]

        def change(name, **fields):
            self.session.item(emitter, name).fields.update(fields)

        change("Spawn", maxParticles=1, **{"spawnNum.s": 1, "spawnNum.r": 1, "loopNum.s": 1, "loopNum.r": 1})
        change("TypeRibbonFollow", shapeDivision=4, splineDivision=1, stretchType=stretch,
               stretchDistance=(0.8, 0.0), calculateInLocalCoordinate=local)
        change("Velocity3D", directionVectorX=(1.0, 0.0), directionVectorY=(0.0, 0.0),
               directionVectorZ=(0.0, 0.0), speed=(9.0, 0.0), gravityRate=(0.0, 0.0))
        if repeat:
            change("RepeatArea", **{"size.x": 0.8, "size.y": 1.0, "size.z": 1.0})
        if rotated:
            change("Transform3D", localRotation=(0.0, 0.0, 1.2), localScale=(2.0, 2.0, 2.0),
                   localPosition=(5.0, 7.0, 1.0))
        trace = self.session.trace("x", 0, list(range(26)), ribbons=True, limit=1)
        for sample in trace["samples"]:
            strip = sample["particles"][0]["ribbon"]
            yield np.array([joint[0] for joint in strip["joints"][:strip["active"]]])

    def test_repeat_moves_retained_points(self):
        for local, rotated, stretch in [(0, 0, 0), (0, 1, 0), (1, 1, 0), (0, 1, 1), (1, 1, 1)]:
            with self.subTest(local=local, rotated=rotated, stretch=stretch):
                # Both runs use the same in-memory document key. Complete one before reloading it.
                plain = list(self.moved(local, rotated, False, stretch))
                loop = list(self.moved(local, rotated, True, stretch))
                offsets = []
                for a, b in zip(plain, loop, strict=True):
                    self.assertEqual(a.shape, b.shape)
                    if len(a) > 1:
                        np.testing.assert_allclose(a - a[0], b - b[0], atol=3e-6)
                        offsets.append(a[0] - b[0])
                self.assertGreater(len(offsets), 20)
                self.assertGreaterEqual(np.count_nonzero(np.linalg.norm(np.diff(offsets, axis=0), axis=1) > 1), 2)

    def test_group_color(self):
        data, _ = self.load("11_it02_001", 1)
        edits = [dict(op="set_parameter", parameter="Color", values={"color.r": 0, "color.g": 255, "color.b": 10})]
        scene = {"owner": {0: [-1.5, 0, 0], 12: [1.5, 0, 0]}}
        report = self.session.compare("x", 1, [6], [dict(edits=edits)], ribbons=True, scene=scene)
        changed = report["variants"][0]["samples"][0]["changes"]
        self.assertEqual(set(changed), {"parameters.Color", "ribbon.joints"})
        self.assertEqual(changed["parameters.Color"], dict(before=[255, 0, 43, 255], after=[0, 255, 10, 255],
                                                          max_delta=255))
        delta = changed["ribbon.joints"]
        self.assertEqual((delta["slot"], delta["index"], delta["changed_points"]), (0, 0, 26))
        self.assertEqual(delta["before"][3] & 0xffffff, 0x2b00ff)
        self.assertEqual(delta["after"][3] & 0xffffff, 0x0aff00)
        self.assertEqual(delta["before"][3] >> 24, delta["after"][3] >> 24)
        self.assertEqual(write_effect(self.session.documents["x"].document.effect), data)

    def test_particle_master(self):
        data, _ = self.load("11_em0008_00_021", 6)
        driver, = self.session.material("x", 6, "TypeRibbonParticleMaterial")["drivers"]
        self.assertEqual(driver["name"], "EmissiveIntensityParam")
        self.assertEqual(driver["holder"], "TypeRibbonParticleMaterialExpression")
        result = self.session.trace("x", 6, [5, 15, 20, 37], materials=True, ribbons=True, limit=1)
        lanes = [s["particles"][0]["material"][4]["lanes"][1] for s in result["samples"]]
        np.testing.assert_allclose(lanes, [45, 45, 43.906666, 22.5], atol=1e-5)
        self.assertEqual(write_effect(self.session.documents["x"].document.effect), data)

    def test_single_segment_stretch(self):
        data, emitter = self.load("11_evc2018_50_001", 0)
        fields = self.session.item(emitter, "TypeRibbonFollow").fields
        trace = self.session.trace("x", 0, [5, 12], ribbons=True, limit=1)
        self.assertTrue(trace["status"]["draw_checked"])
        self.assertTrue(any("one stretched segment" in s for s in trace["status"]["approximations"]))
        ribbon = trace["samples"][-1]["particles"][0]["ribbon"]
        self.assertEqual(ribbon["active"], 2)
        a, b = (np.array(j[0]) for j in ribbon["joints"])
        self.assertAlmostEqual(np.linalg.norm(a - b), ribbon["reach"], places=6)
        self.assertEqual(fields["shapeDivision"], 1)
        self.assertEqual(write_effect(self.session.documents["x"].document.effect), data)
        fields["shapeDivision"] = 2
        explicit = self.session.trace("x", 0, [5, 12], ribbons=True, limit=1)
        self.assertEqual(trace["samples"], explicit["samples"])
        self.assertFalse(any("one stretched segment" in s for s in explicit["status"]["approximations"]))
        fields["shapeDivision"] = 0
        invalid = self.session.trace("x", 0, [2], limit=1)
        self.assertIn("TypeRibbonFollow: shapeDivision 0", invalid["status"]["not_built"])


if __name__ == "__main__":
    unittest.main()
