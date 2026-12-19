"""Scoped Wilds edits and observation of the child runs created by the real parent timeline."""
from __future__ import annotations

import json
import tempfile
import unittest

from stock import Stock, VERSION
from check_catalog import stdio
from file_handlers.efx.codec import write_effect
from file_handlers.efx.document import EfxDocument
from tools.efx_mcp.scene import inputs
from tools.efx_mcp.session import AgentError


HIT = "11_it12_103_hit"
SHAKE = dict(scope="$root#0.0", container=5)
ENABLE = dict(item="EmitMask", values={"maskBit": 1}, **SHAKE)
MESH = "11_em0070_11_006"


class ChildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.s = cls.stock.session

    def load(self, stem):
        return self.stock.load(self.stock.named(stem))

    def data(self):
        return write_effect(self.s.documents["x"].document.effect)

    def test_mask(self):
        before = self.load(HIT)
        q = self.s.compare("x", 1, [0, 2, 14], [dict(edits=[ENABLE])], children=SHAKE,
                           scene=dict(camera_shake=True, stable_slots=True))
        track, = q["base"]["child_tracks"]
        self.assertEqual(track["disabled"], "EmitMask")
        self.assertEqual(track["via"], [dict(scope="$root", item="PtLife", container=1)])
        variant, = q["variants"]
        self.assertNotIn("disabled", variant["child_tracks"][0])
        for old, same, changed in zip(q["base"]["samples"], q["repeat"]["samples"], variant["samples"], strict=True):
            self.assertFalse(old["children"][0]["running"])
            self.assertFalse(same["changes"])
            self.assertEqual(changed["changes"]["children[0].running"]["after"], 1)
            inst, = changed["children"][0]["instances"]
            self.assertEqual(inst["via"][0]["frame"], 0)
            self.assertTrue(inst["particles"][0]["camera_shake"][0]["strength"])
        self.assertEqual(self.data(), before)

    def test_collision_pool(self):
        self.load("11_gm565_000_06")
        env = dict(ground=-6., owner={"0": [0., 0., 0.], "18": [0., -5., 0.]}, camera_shake=True)
        selected = dict(scope="$root#3.0", container=1, item="PtBehavior")
        q = self.s.trace("x", 19, [0, 3, 5], children=selected, scene=env, limit=1)
        track, = q["child_tracks"]
        self.assertEqual(track["via"][0]["item"], "PtColliderAction")
        rows = [v["children"][0] for v in q["samples"]]
        self.assertEqual([r["running"] for r in rows], [0, 1, 2])
        held, = rows[-1]["instances"]
        self.assertEqual(held["via"][0]["frame"], 3)
        self.assertEqual(held["backend"], "cpu")
        self.assertTrue(held["particles"][0]["camera_shake"])
        other = self.s.trace("x", 19, [5], children=selected, scene=env | dict(ground=None))
        self.assertEqual(other["samples"][0]["children"][0]["running"], 0)

    def test_seed_isolation(self):
        self.load(HIT)
        def sibling(sample=0, **scene):
            selected = dict(scope=SHAKE["scope"], container=6)
            r = self.s.trace("x", 1, [0, 2], scene=dict(stable_slots=True, **scene),
                             sample=sample, children=selected, limit=1)
            return [(t["seeds"], t["children"][0]["instances"][0]) for t in r["samples"]]
        shared = sibling()
        self.assertEqual(shared, sibling(independent_seeds=False))
        frozen = sibling(independent_seeds=True)
        self.assertNotEqual(frozen[0][0], sibling(17, independent_seeds=True)[0][0])
        self.s.batch("x", 1, [ENABLE])
        self.assertNotEqual(shared[0][1]["seeds"], sibling()[0][1]["seeds"])
        self.assertEqual(frozen, sibling(independent_seeds=True))
        self.s.undo("x")
        self.assertEqual(shared, sibling())
        with self.assertRaises(ValueError):
            inputs(VERSION, {"independent_seeds": 1})

    def test_mask_render(self):
        before = self.load(HIT)
        scene = dict(stable_slots=True, independent_seeds=True, camera_shake=True)
        variants = [dict(edits=[ENABLE], scene=dict(camera_shake=enabled)) for enabled in (True, False)]
        with tempfile.TemporaryDirectory() as out:
            q = self.s.compare("x", 1, [0, 8], variants, scene=scene, children=SHAKE, out=out,
                               render=dict(position=[0, 0, 5], yaw=0, pitch=0, width=480, height=270,
                                           background=[80, 80, 80], only=[]))
        on, off = q["variants"]
        for i, repeat in enumerate(q["repeat"]["samples"]):
            self.assertEqual(repeat["pixels"]["changed"], 0)
            self.assertGreater(on["samples"][i]["pixels"]["changed"], 500)
            self.assertEqual(off["samples"][i]["pixels"]["changed"], 0)
            self.assertEqual(off["samples"][i]["children"][0]["running"], 1)
        self.assertEqual(before, self.data())

    def test_gpu_child(self):
        self.load(MESH)
        selector = dict(scope="$root#1.0", container=4, gpu_items=["Life", "Spawn"])
        q = self.s.trace("x", 2, [0, 5, 12], children=selector, scene=dict(stable_slots=True), limit=2)
        json.dumps(q, allow_nan=False)
        rows = [v["children"][0]["instances"][0] for v in q["samples"]]
        self.assertEqual([v["count"] for v in rows], [1, 14, 33])
        self.assertEqual(rows[-1]["backend"], "gpu")
        self.assertEqual(set(rows[-1]["gpu_items"]), {"Life", "Spawn"})
        self.assertEqual(len(rows[-1]["particles"]), 2)
        for p in rows[-1]["particles"]:
            self.assertIn("velocity", p["record"])
            self.assertIn("Life", p["gpu"])
            for value, at, offset in zip(p["world"], p["position"], p["offset"], strict=True):
                self.assertAlmostEqual(value, at + offset, places=5)

    def test_scoped_batch(self):
        before = self.load(MESH)
        scope = "$root#1.0"
        sel = dict(container=5, scope=scope)
        edits = [dict(op="set_material", item="TypeMesh", parameter="EmissiveIntensity", value=[44., 44.], **sel),
                 dict(op="set_clip", item="Transform3DClip", track=0, keys=[dict(frame=0, value=7.)], **sel),
                 dict(op="set_formula", item="Spawn", slot="spawn.emitterDelayFrame", text="1", **sel)]
        result = self.s.batch("x", 2, edits)
        self.assertEqual(result["undo_steps"], 1)
        after = self.data()
        self.assertNotEqual(before, after)
        self.assertEqual(after, write_effect(EfxDocument.read(after, VERSION).effect))
        self.assertEqual(self.s.get("x", "emitters", 5, "SpawnExpression", scope)["formulas"]["spawn.emitterDelayFrame"], "1")
        self.assertEqual(self.s.clip("x", 5, "Transform3DClip", scope=scope)["tracks"][0]["keys"][0]["value"], 7)
        rows = self.s.material("x", 5, "TypeMesh", scope=scope)["overrides"]
        self.assertEqual(next(r["value"] for r in rows if r["name"] == "EmissiveIntensity"), [44., 44.])
        samples = self.s.trace("x", 2, [0, 2], children=sel, materials=True)["samples"]
        a, b = [v["children"][0]["instances"][0] for v in samples]
        self.assertEqual(a["count"], 0)
        self.assertEqual(b["particles"][0]["material"][2]["lanes"][:4], [0., 44., 44., 44.])
        self.s.undo("x")
        self.assertEqual(before, self.data())
        self.s.redo("x")
        self.assertEqual(after, self.data())

    def test_schema_and_errors(self):
        before = self.load(HIT)
        with self.assertRaises(AgentError):
            self.s.batch("x", 1, [ENABLE, ENABLE | dict(scope="$root#9.0")])
        self.assertEqual(self.data(), before)
        for invalid in (True, dict(scope=5), dict(container=-1), dict(gpu_items="*"), dict(parent=2)):
            with self.assertRaises(AgentError):
                self.s.trace("x", 1, [0], children=invalid)
        empty = self.s.trace("x", 1, [0], children=dict(container=99))
        self.assertEqual(empty["child_tracks"], [])
        default = self.s.trace("x", 1, [0])
        self.assertNotIn("child_tracks", default)
        self.assertNotIn("children", default["samples"][0])

    def test_stdio(self):
        selected = dict(name="x", kind="emitters", item="EmitMask", **SHAKE)
        outline, sub, a, _, b, report = stdio(
            ("efx_open", dict(name="x", path="pak://" + HIT)),
            ("efx_outline", dict(name="x", scope=SHAKE["scope"])),
            ("efx_get", selected), ("efx_set", selected | dict(values=ENABLE["values"])),
            ("efx_get", selected),
            ("efx_trace", dict(name="x", container=1, frames=[0], children=SHAKE, scene=dict(camera_shake=True))))
        self.assertIn(SHAKE["scope"], outline["embedded"])
        self.assertIn("EmitMask", sub["emitters"][5]["items"])
        self.assertEqual([a["fields"]["maskBit"], b["fields"]["maskBit"]], [0, 1])
        self.assertEqual(report["samples"][0]["children"][0]["instances"][0]["count"], 1)


if __name__ == "__main__":
    unittest.main()
