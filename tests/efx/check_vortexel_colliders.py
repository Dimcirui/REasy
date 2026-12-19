"""Vortexel dynamic primitive packing, moving sources and Wilds GPU replay."""
from __future__ import annotations

import copy
import json
import math
import tempfile
import unittest

import numpy as np

import check_vortexel as stock_case
from stock import VERSION
from file_handlers.efx.motion.vortexel import RIGID, SIMPLE, SNAP
from file_handlers.efx.motion.vortexel_colliders import LIMIT, Field, packet, speeds, static_bodies
from tools.efx_mcp.scene import inputs


BOX = dict(shape="box", center=[0, -.5, 0], size=[2, 1, 2])
BALL = dict(shape="sphere", center=[0, -.5, 0], radius=.5)
CAPSULE = dict(shape="capsule", center=[0, -1, 0], radius=.5, length=1.)
SCENE = dict(owner={"0": [0., .35, 0.]}, ground=None, stable_slots=True)


class ColliderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        stock_case.VortexelTests.setUpClass()
        cls.fixture = stock_case.VortexelTests()
        cls.session = cls.fixture.session

    def setUp(self):
        self.fixture.setUp()

    def item(self, name, **changes):
        item = copy.deepcopy(self.fixture.examples[name])
        item.fields.update(collideBrickTree=0, collisionGroupMask=1)
        if name == SIMPLE:
            item.fields.update({"verticalBounceRate.s": 1., "radius": .05})
        if name == RIGID:
            item.fields.update({"shape": 0, "rotationX.r": 0., "initAngularVelocityX.s": 0.,
                                "initAngularVelocityY.s": 0., "size.z": .05})
        item.fields.update(changes)
        return item

    def trace(self, name, fixed=(), scene=None, **changes):
        item = self.item(name, **changes)
        self.fixture.entry.items.insert(-1, item)
        try:
            q = self.session.trace("x", 7, list(range(8)), limit=1,
                                   scene=SCENE | dict(colliders=list(fixed)) | (scene or {}))
            json.dumps(q, allow_nan=False)
            self.assertFalse(q["status"]["not_built"] or q["status"]["not_drawn"])
            return q["samples"]
        finally:
            self.fixture.entry.items.remove(item)

    @staticmethod
    def path(rows):
        return [round(p["particles"][0]["world"][1], 4) if p["count"] else None for p in rows]

    def test_pack(self):
        rows = static_bodies([BOX, BALL, CAPSULE])
        self.assertEqual(static_bodies([b.config() for b in rows]), rows)
        packed = packet(rows)
        self.assertEqual((96, 36), (len(packed.bodies), len(packed.params)))
        self.assertEqual(bytes([2, 3, 4]), packed.bodies[::32])
        field = Field(rows)
        field.pending = (rows[0],) * LIMIT
        field.begin()
        self.assertEqual((LIMIT, 3), (field.packet.count, field.dropped))
        field.reset()
        field.begin()
        self.assertEqual(3, field.packet.count)
        before = np.eye(3)
        after = np.array([[0., 1., 0.], [-1., 0., 0.], [0., 0., 1.]])
        speed, spin = speeds((np.zeros(3), before), np.array([0., .1, 0.]), after, .5)
        self.assertEqual(speed, (0., 3., 0.))
        self.assertAlmostEqual(spin[2], 15 * math.pi, places=4)
        for bad in ([BOX | dict(group=4)], [BALL | dict(radius=0)], [CAPSULE | dict(rotation=[0] * 4)],
                    [BOX | dict(size=[1, 1])], [BOX | dict(center=[1, 2, float("nan")])], [BALL] * (LIMIT + 1)):
            with self.assertRaisesRegex(ValueError, "colliders"):
                inputs(VERSION, dict(colliders=bad))
        for scene in (dict(colliders=[]), dict(dynamic_colliders=False), dict(collider_sources=[])):
            with self.assertRaises(ValueError):
                inputs(5965310, scene)

    def test_gpu(self):
        for name in (SIMPLE, RIGID, SNAP):
            with self.subTest(name=name):
                free = self.path(self.trace(name))
                on = self.path(self.trace(name, [BOX]))
                self.assertNotEqual(on, free)
                self.assertEqual(free, self.path(self.trace(name, [BOX | dict(group=3)])))
                self.assertEqual(free, self.path(self.trace(name, [BOX], dict(dynamic_colliders=False))))
                for body in (BALL, CAPSULE):
                    self.assertEqual(on, self.path(self.trace(name, [body])))
                self.assertEqual(on, self.path(self.trace(name, [BOX | dict(group=2), BALL | dict(group=3)],
                                                        collisionGroupMask=8)))
        self.assertAlmostEqual(self.path(self.trace(SIMPLE, [BOX]))[7], .2691, places=3)
        narrow = BOX | dict(size=[1., .2, 1.])
        self.assertEqual(self.path(self.trace(SIMPLE)), self.path(self.trace(SIMPLE, [narrow])))
        turned = narrow | dict(rotation=[0, 0, 1, 1])
        self.assertAlmostEqual(self.path(self.trace(SIMPLE, [turned]))[7], .2691, delta=.004)
        self.assertNotEqual(self.path(self.trace(SIMPLE, [CAPSULE | dict(rotation=[0, 0, 1, 1])])),
                            self.path(self.trace(SIMPLE, [CAPSULE])))

    def test_linked(self):
        stock = self.fixture.stock
        stock.load(stock.named("11_em0001_00_collision"), "body")
        effect = self.session.documents["body"].document.effect
        for e in effect.emitters[1:]:
            next(it.fields for it in e.items if it.type == "VortexelCollider").update(collisionGroup=1)
        e = effect.emitters[2]
        fields = next(it.fields for it in e.items if it.type == "VortexelCollider")
        fields.update({"size.y": 1., "collisionGroup": 0})
        next(it.fields for it in e.items if it.type == "Transform3D")["localPosition"] = (0., -.85, 0.)
        linked = dict(collider_sources=["doc://body"])
        moving = linked | dict(joints={"R_Foot2": {"0": [0, 0, 0], "5": [0, .12, 0]}})
        fixed = self.trace(SIMPLE, scene=linked)
        self.assertFalse(fixed[0]["vortexel_colliders"]["sources"])
        bodies = fixed[1]["vortexel_colliders"]["sources"]
        self.assertEqual(len(bodies), 7)
        self.assertEqual(bodies[0]["collapsed_axis"], "z")
        self.assertEqual(bodies[1]["missing_joints"], ["R_Foot2"])
        self.assertEqual(self.path(self.trace(SIMPLE, [BOX])), self.path(fixed))
        lifted = self.trace(SIMPLE, scene=moving)
        actual = lifted[2]["vortexel_colliders"]["sources"][1]
        self.assertEqual(actual["source"], "doc://body")
        self.assertNotIn("missing_joints", actual)
        self.assertAlmostEqual(actual["velocity"][1], 1.44, places=4)
        self.assertGreater(self.path(lifted)[-1], self.path(fixed)[-1])
        fields["velocityBias"] = 0.
        still = self.trace(SIMPLE, scene=moving)
        self.assertEqual(still[2]["vortexel_colliders"]["sources"][1]["velocity"], [0., 0., 0.])
        self.assertLess(self.path(still)[-1], self.path(lifted)[-1])

    def test_replay(self):
        self.fixture.entry.items.insert(-1, self.item(SIMPLE))
        next(it.fields for it in self.fixture.entry.items if it.type == "FadeByDepth").update(nearStart=.1, nearEnd=.5)
        with tempfile.TemporaryDirectory() as out:
            report = self.session.compare(
                "x", 7, [1, 3, 4, 6], [dict(scene=dict(dynamic_colliders=False)), dict(scene=dict(colliders=[BALL]))],
                out=out, scene=SCENE | dict(colliders=[BOX]), limit=1,
                render=dict(width=480, height=270, yaw=0, pitch=0, position=[0, 0, 1.8],
                            background=[105, 105, 105], only=[7]))
        off, ball = report["variants"]
        for variant in (report["repeat"], ball):
            self.assertFalse(any(r["pixels"]["changed"] for r in variant["samples"]))
        self.assertTrue(all(r["pixels"]["changed"] > 0 for r in off["samples"][2:]))
        self.assertFalse(any(r["pixels"]["changed"] for r in off["samples"][:2]))
        self.assertIn("vortexel_colliders", report["base"]["samples"][0])


if __name__ == "__main__":
    unittest.main()
