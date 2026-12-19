"""Named properties, material overrides and their drivers from MCP to the playback clock."""
from __future__ import annotations

import unittest

import numpy as np

from check_catalog import stdio
from tools.efx_mcp.session import AgentError, Session

KEYS = [dict(frame=0, value=0), dict(frame=12, value=6)]
RIBBON = "TypeRibbonLengthMaterial"


class AuthorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = Session()

    def open(self, stem):
        self.s.open("pak://" + stem, "x", summary=True, replace=True)
        self.doc = self.s._doc("x").document
        return self.doc.write()

    def test_named(self):
        before = self.open("11_it10_002")
        args = ("x", 3, "Transform3D", "localPosition.x")
        self.s.set_clip(*args, action="add", keys=KEYS)
        self.assertEqual(self.s.clip("x", 3, "Transform3DClip")["fields"]["loop"], 2)
        f = self.s.trace("x", 3, [6, 9, 12, 18])["samples"]
        np.testing.assert_allclose([r["transform"][12] for r in f], [1, 2.5, 4, 6])
        self.s.set_clip(*args, keys=[dict(frame=6, value=1.5), dict(frame=12, value=0)])
        track = self.s.clip("x", 3, "Transform3D", frames=[3, 6, 9])["tracks"][0]
        self.assertEqual([v["value"] for v in track["samples"]], [0.75, 1.5, 0.75])
        self.s.set_clip(*args, action="delete", frames=[6])
        self.assertEqual(len(self.s.clip("x", 3, "Transform3D")["tracks"][0]["keys"]), 2)
        self.s.set_clip(*args, action="remove")
        self.assertEqual(self.doc.write(), before)

    def test_hermite(self):
        self.open("11_it10_002")
        args = ("x", 3, "Transform3D", "localPosition.y")
        self.s.set_clip(*args, action="add", keys=[
            dict(frame=0, value=0, mode="Hermite", startX=12, startY=0, endX=-12, endY=0), KEYS[1]])
        self.s.set_clip(*args, keys=[dict(frame=6, value=3)])
        edited = self.doc.write()
        track = self.s.clip("x", 3, "Transform3D", track=0)["tracks"][0]
        self.assertEqual(track["keys"][1]["mode"], "Hermite")
        self.assertTrue(self.s.validate("x")["roundtrip"])
        for keys in ([KEYS[0], KEYS[0]], [dict(frame=5, value=float("inf"))], list(reversed(KEYS))):
            with self.assertRaises(AgentError):
                self.s.set_clip(*args, action="replace", keys=keys)
            self.assertEqual(self.doc.write(), edited)

    def test_unpaired(self):
        before = self.open("11_em0157_00_100")
        args = ("x", 3, "TypeMesh")
        self.s.set_material(*args, "Opacity", action="curve", part="base", keys=KEYS)
        drivers = self.s.material(*args)["drivers"]
        self.assertEqual([(d["name"], d["track"]) for d in drivers if "track" in d],
                         [("WaveScale", 0), ("Displacement", 1), ("Opacity", 2), ("WaveControl", None)])
        track = self.s.clip(*args, track=2, frames=[6])["tracks"][0]
        self.assertEqual(track["samples"][0]["value"], 3)
        self.s.undo("x")
        self.assertEqual(self.doc.write(), before)
        self.s.set_material(*args, "WaveControl", action="curve", part="X", keys=KEYS)
        self.assertFalse(self.s.validate("x")["issues"])
        self.assertEqual(self.s.material(*args, "WaveControl")["drivers"][0]["track"], 2)
        self.s.undo("x")
        self.assertEqual(self.doc.write(), before)
        self.s.set_material(*args, "FlowMap", value="Art/VFX/Texture/Common/FlowMap/11_flowmap_002_MSK2.tex")
        self.assertIn("002_MSK2", self.s.material(*args, 2)["overrides"][0]["path"])

    def test_drivers(self):
        before = self.open("11_em0046_00_200")
        args = ("x", 4, RIBBON)
        edits = [dict(op="set_material", item=RIBBON, parameter="EmissiveParam", **options)
                 for options in (dict(action="curve", part="X", keys=KEYS),
                                 dict(action="formula", part="Y", operator="Assign", text="TIMER * 0.5"))]
        self.assertEqual(self.s.batch("x", 4, edits)["undo_steps"], 1)
        self.assertEqual(len(self.s.material(*args, 0)["drivers"]), 2)
        r = self.s.trace("x", 4, [4, 8, 12], materials=True)
        values = [f["particles"][0]["material"][0]["lanes"][:2] for f in r["samples"]]
        np.testing.assert_allclose(values, [[0.5, 1], [2.5, 3], [4.5, 5]])
        self.s.set_material(*args, "EmissiveParam", action="remove")
        self.assertFalse(self.s.material(*args)["drivers"])
        self.s.undo("x", 2)
        self.assertEqual(self.doc.write(), before)
        self.s.set_material(*args, "DepthBias", action="add", storage="Range", value=[0.1, 0.5])
        self.assertEqual(self.s.material(*args, "DepthBias")["overrides"][0]["kind"], "Range")
        self.s.set_material(*args, "DepthBias", action="remove")
        self.assertEqual(self.doc.write(), before)

    def test_protocol(self):
        args = dict(name="x", container=4, item=RIBBON)
        _, before, _, after, _, clip = stdio(
            ("efx_open", dict(path="pak://11_em0046_00_200", name="x", summary=True)),
            ("efx_material", args),
            ("efx_set_material", dict(**args, parameter="EmissiveParam", action="curve", part="X", keys=KEYS)),
            ("efx_material", args),
            ("efx_set_clip", dict(**args, track=0, keys=[dict(frame=6, value=1)])),
            ("efx_clip", dict(**args, frames=[6])))
        self.assertFalse(before["drivers"])
        self.assertEqual(after["drivers"][0]["track"], 0)
        self.assertEqual(clip["tracks"][0]["samples"][0]["value"], 1)


if __name__ == "__main__":
    unittest.main()
