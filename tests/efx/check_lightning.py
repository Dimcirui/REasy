"""Wilds branch placement, delayed activation and readback, with original PAK files."""
from __future__ import annotations

import json
import unittest

import numpy as np

from stock import Stock, VERSION
import fastparticles
from file_handlers.efx.playback.actions import Branch
from file_handlers.efx.playback.emitter import BOLT
from file_handlers.efx.playback.generator import Seeds
from file_handlers.efx.playback.life import Particle
from file_handlers.efx.playback.lightning import along, owner
from file_handlers.efx.playback.rules import playback_rules
from file_handlers.efx.playback.timeline import branching


class LightningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.session = cls.stock.session

    def load(self, stem, index):
        self.stock.load(self.stock.named(stem))
        return self.session.documents["x"].document.effect.emitters[index]

    def test_immediate(self):
        emitter = self.load("11_hit_elem_dragon", 9)
        row = self.session.simulate("x", 10, only=[9], include_children=True, check_draws=True)["emitters"][0]
        self.assertTrue(row["status"]["draw_checked"])
        self.assertTrue(any("PtLightningBranchAction" in note for note in row["status"]["approximations"]))
        child, = row["children"]
        self.assertEqual((child["first_frame"], child["peak_count"]), (0, 4))
        self.assertTrue(child["status"]["draw_checked"])
        self.session.item(emitter, "PtLightningBranchAction").fields["spawnActionNum.s"] = 0
        row = self.session.simulate("x", 10, only=[9], include_children=True)["emitters"][0]
        self.assertFalse(row["children"])

    def test_delayed(self):
        self.load("11_em0046_00_102", 5)
        trace = self.session.trace("x", 5, [0, 1, 2, 3], slots=[0], ribbons=True)
        json.dumps(trace, allow_nan=False)
        first, queued, fired, next_tick = [s["particles"][0] for s in trace["samples"]]
        self.assertEqual(first["ribbon"]["count"], 0)
        self.assertEqual(queued["ribbon"]["count"], 16)
        self.assertLess(queued["ribbon"]["alpha"], 0)
        self.assertFalse(queued["branches"]["fired"])
        ratio, = queued["branches"]["pending"]
        self.assertTrue(.3 <= ratio <= .5)
        hit, = fired["branches"]["fired"]
        self.assertEqual(hit["ratio"], ratio)
        self.assertGreaterEqual(hit["alpha"], .1)
        self.assertFalse(fired["branches"]["pending"])
        self.assertFalse(next_tick["branches"]["fired"])
        joints = fired["ribbon"]["joints"]
        expected = np.array([j[0] for j in joints])
        u = np.cumsum([0.] + [j[3] for j in joints[:-1]])
        np.testing.assert_allclose(hit["world"], [np.interp(ratio, u, lane) for lane in expected.T], atol=1e-5)
        row = self.session.simulate("x", 5, only=[5], include_children=True)["emitters"][0]
        self.assertEqual(row["children"][0]["first_frame"], 2)

    def test_bounds_and_dd2(self):
        emitter = self.load("11_evc1006_50_000_91", 9)
        items = {it.type: it.fields for it in emitter.items}
        wilds = playback_rules(VERSION)
        self.assertFalse(branching(items, wilds, True))
        self.assertTrue(branching(items, playback_rules(5965310), True))
        self.assertTrue(branching(items, wilds, False))
        items["TypeLightningExpensive"]["divNum.s"] = 0
        self.assertTrue(branching(items, wilds, True))
        joints = [((0., 1., 0.), (), (), 1., 9., 0xff000000), ((5., 1., 0.), (), (), 0., 13., 0)]
        self.assertEqual(along(joints, .25), ((1.25, 1., 0.), .75))
        self.assertEqual(along(joints, 0.), ((0., 1., 0.), 1.))

    def test_rotation(self):
        record = dict(transform=np.eye(4).ravel(), rotation=(0, 0, 1), rotationOffset=(0, 0, .5), rotationOrder=2)
        point = (3., -4., 5.)
        turned, ignored = (np.array(owner(record, point, flag)).reshape(4, 4) for flag in (False, True))
        np.testing.assert_array_equal(ignored[:3, :3], np.eye(3))
        np.testing.assert_array_equal(ignored[3, :3], point)
        np.testing.assert_array_equal(turned[3, :3], point)
        self.assertFalse(np.array_equal(ignored, turned))

    def test_reused_slot(self):
        emitter = self.load("11_em0046_00_102", 5)
        branch = Branch(self.session.item(emitter, "PtLightningBranchAction").fields,
                        playback_rules(VERSION)["branch"], False, 2, lambda: [], {})
        branch.seeds = Seeds(1)
        branch.queue(0, 1, 0, True)
        self.assertIn(0, branch.pending)
        branch.react([Particle(serial=2, alive=True)], {}, 1, False, None)
        self.assertFalse(branch.pending)
        self.assertFalse(branch.pool)
        branch.queue(0, 2, 1, True)
        branch.reset()
        self.assertFalse(branch.pending)
        particle = Particle(serial=3, alive=True)
        branch.react([particle], {id(particle): [BOLT]}, 2, False, None)
        self.assertEqual(len(branch.pool), 1)
        self.assertIsNone(branch.pool[0].owner)

    @unittest.skipUnless(getattr(fastparticles, "BOLT_FILTER", None), "rebuild fastparticles for the cast filter")
    def test_enemy_mask(self):
        emitter = self.load("11_gm202_000_01", 12)

        def play():
            return self.session.simulate("x", 5, only=[12], check_draws=True)["emitters"][0]["status"]

        status = play()
        self.assertFalse(status["not_built"])
        self.assertTrue(any("Attack_Enemy" in note for note in status["approximations"]))
        self.session.item(emitter, "TypeLightningExpensive").extras["maskName"] = "unknown"
        self.assertTrue(play()["not_built"])

    @unittest.skipUnless(getattr(fastparticles, "BOLT_IMPACT", None), "rebuild fastparticles for ray hits")
    def test_enemy_impact(self):
        emitter = self.load("11_gm202_000_01", 12)
        wall = [[[-10, -10, 2], [0, 10, 2], [10, -10, 2]]]
        targets = dict(enemy_triangles=wall)

        def play(scene):
            trace = self.session.trace("x", 12, list(range(24)), ribbons=True, scene=scene)
            return trace["status"], [h for t in trace["samples"] for h in t["bolt_impacts"]["fired"]]

        # Static world obstructions cannot stand in for Attack_Enemy.
        status, hits = play(dict(triangles=wall))
        self.assertIn("PtLightningColliderAction", status["scene_missing"])
        self.assertFalse(hits)
        status, hits = play(targets)
        self.assertFalse(status["scene_missing"])
        self.assertEqual([11, 13, 13, 23], [h["frame"] for h in hits])
        self.assertEqual(len({(h["serial"], h["slot"]) for h in hits}), len(hits))
        for h in hits:
            self.assertAlmostEqual(h["world"][2], 2., places=5)
            np.testing.assert_allclose(h["normal"], [0., 0., -1.])
        row = self.session.simulate("x", frames=24, scene=targets, only=[12], check_draws=True,
                                    include_children=True)["emitters"][0]
        strikes = [c for c in row["children"] if "PtLightningColliderAction" in c["path"]]
        self.assertEqual({(c["name"], c["first_frame"]) for c in strikes},
                         {("PT_GPUP", 11), ("PT_elec", 11)})
        self.assertTrue(any("PtLightningBranchAction" in c["path"] and c["first_frame"] == 7
                            for c in row["children"]))
        self.assertTrue(all(c["status"]["draw_checked"] for c in row["children"]))
        action = self.session.item(emitter, "PtLightningColliderAction")
        action.fields["invokeAlphaThreshold"] = 0.
        self.assertEqual(play(targets)[1][0]["frame"], 6)
        action.fields["invokeAlphaThreshold"] = 1.1
        self.assertFalse(play(targets)[1])
        with self.assertRaisesRegex(ValueError, "enemy_triangles"):
            play(dict(enemy_triangles=[[[0, 0, 0]] * 3]))

    @unittest.skipUnless(getattr(fastparticles, "BOLT_IMPACT", None), "rebuild fastparticles for ray hits")
    def test_floor_external(self):
        self.load("11_em0156_00_052", 1)
        scene = dict(ground=-1.25)
        trace = self.session.trace("x", 1, [1, 8, 9, 10], ribbons=True, scene=scene)
        first, before, fired, after = trace["samples"]
        self.assertFalse(before["bolt_impacts"]["count"])
        self.assertFalse(after["bolt_impacts"]["count"])
        self.assertEqual(fired["bolt_impacts"]["count"], 2)
        for h in fired["bolt_impacts"]["fired"]:
            self.assertAlmostEqual(h["world"][1], -1.25)
        # Jitter displaces the visible arc away from the real hit.
        tip = next(p["ribbon"]["end"] for p in first["particles"] if p["ribbon"]["hit"])
        self.assertNotAlmostEqual(tip[1], -1.25)
        row = self.session.simulate("x", frames=12, scene=scene, only=[1], check_draws=True,
                                    include_children=True)["emitters"][0]
        floor = next(c for c in row["children"] if c["name"] == "FLOOR_dirt")
        self.assertEqual(floor["first_frame"], 9)
        self.assertIn("11_em_stab_000", floor["source"])
        self.assertTrue(floor["status"]["draw_checked"])


if __name__ == "__main__":
    unittest.main()
