"""Exercise Wilds MeshEmitter host selection through REasy's stock RSZ and mesh readers."""
from __future__ import annotations

import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from stock import Stock
from check_catalog import stdio
from file_handlers.efx.editor.library import Library
from file_handlers.efx.editor.stage import StagePanel
from file_handlers.efx.editor.state import EditorState


class SurfaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.session = cls.stock.session

    def candidates(self, name, index=None, **options):
        self.stock.load(self.stock.named(name))
        result = self.session.owner_meshes("x", index, **options)
        json.dumps(result, allow_nan=False)
        self.assertFalse(result["unmatched"])
        return result["candidates"]

    def test_own_and_shared(self):
        self.stock.load(self.stock.named("11_em_crystal"))
        result = self.session.owner_meshes("x")
        self.assertEqual(len(result["unmatched"]), 1)
        self.assertFalse(result["candidates"])
        with self.assertRaises(ValueError):
            self.session.owner_meshes("x", hosts="bad.mesh")
        mesh = "art/vfx/mesh/enemy/em0157/11_em0157_00.mesh"
        single, = self.candidates("11_em_crystal", hosts=[mesh])
        self.assertEqual(single["matches"], result["unmatched"])
        self.assertEqual(single["scene"], {"owner_mesh": mesh})
        self.assertGreater(single["selection"]["triangles"], 0)
        self.stock.load(self.stock.named("11_em5210_000"))
        own = self.session.owner_meshes("x", 5)
        self.assertTrue(own["assigned"][5].endswith(".mesh"))
        self.assertEqual(own["candidates"], [])

    def test_event_variations(self):
        candidates = self.candidates("11_evc2003_50_020")
        self.assertLess(len(candidates[0]["matches"]), 42)
        self.assertEqual(len(set().union(*(c["matches"] for c in candidates))), 42)
        c = next(c for c in candidates if c["scene"]["owner_mesh"].endswith("fish_02.mesh"))
        origin, = c["origins"]
        self.assertEqual(origin["all_of"], [{"GroupId": 20, "VariationId": 3}])
        self.assertTrue(origin["manager_scene"].endswith("11_evc2003_target.scn"))
        self.assertTrue(origin["scene"].endswith("evc2003_props.scn"))

    def test_event_target_guid(self):
        candidates = self.candidates("11_evc0026_50_301", 18)
        winner = candidates[0]
        self.assertTrue(winner["scene"]["owner_mesh"].endswith("ch90_160_5000.mesh"))
        self.assertEqual(winner["matches"], [18])
        self.assertTrue(winner["origins"][0]["manager"].startswith("EM0160_00"))
        self.assertTrue(winner["origins"][0]["object"].startswith("EM0160_50"))
        self.assertEqual(winner["selection"]["part_id"], 4)
        self.assertTrue(all(c["rejected"] for c in candidates[1:]))

    def test_stage_and_playback(self):
        candidates = self.candidates("11_em0071_00_000", 1)
        best = candidates[0]
        self.assertTrue(best["scene"]["owner_mesh"].endswith("11_em0071_00_100.mesh"))
        self.assertTrue(best["origins"][0]["provider"].endswith("epvr_em0071.pfb"))
        held = self.session._doc("x")
        state = EditorState(held.document, Library(self.session._host(held)))
        panel = StagePanel(state)
        panel.surface_links = held.owner_links
        with patch("file_handlers.efx.editor.stage.QInputDialog.getItem",
                   side_effect=lambda *args: (args[3][1], True)):
            panel._surface()
        self.assertEqual(panel.surface_path, best["scene"]["owner_mesh"])
        panel.motions = SimpleNamespace(preview=SimpleNamespace(rig=lambda: None, poser=None, sampler=None))
        mesh, names = panel.owner_mesh()
        pose = panel.cast(1)
        self.assertGreater(len(mesh.bones), 0)
        self.assertEqual(set(pose(0)), names)
        panel.motions = None
        panel.deleteLater()
        self.assertFalse(held.document.modified)
        result = self.session.simulate("x", frames=3, scene=best["scene"], check_draws=True)
        row = result["emitters"][1]
        self.assertTrue(row["status"]["draw_checked"])
        self.assertGreater(row["peak_count"], 0)

    def test_stdio(self):
        _, result = stdio(("efx_open", dict(path="pak://11_ch02_059_0102", name="a", summary=True)),
                          ("efx_owner_meshes", dict(name="a")))
        best = result["candidates"][0]
        self.assertEqual(best["origins"][0]["component"], "via.effect.MeshMaterialEmitter")
        self.assertTrue(best["scene"]["owner_mesh"].endswith("/11_ch02_059_0102.mesh"))
        self.assertFalse(result["unmatched"])

    def test_parts(self):
        from file_handlers.efx.editor.owner import PartKeys
        for bad in ([-1], [True], {"-5": []}, {1: [], "1": []}, {"00": None}, {"1": 5}):
            with self.assertRaises(ValueError):
                PartKeys(bad)
        self.stock.load(self.stock.named("11_em0071_00_000"))
        effect = self.session._doc("x").document.effect
        effect.emitters[:] = [effect.emitters[1]]
        it = self.session.item(effect.emitters[0], "MeshEmitter")
        keys = {"0": [], "3": [10], "6": [], "8": None}
        scene = dict(owner_mesh="art/vfx/mesh/enemy/em0071/11_em0071_00_100.mesh", stable_slots=True)

        def run(parts):
            return self.session.trace("x", 0, [0, 2, 5, 6, 8], scene=dict(scene, enabled_parts=parts))["samples"]

        self.assertEqual([f["count"] for f in run([])], [21, 42, 63, 63, 84])
        it.fields["syncEmissionWithPartsEnabled"] = 1
        rows = run(keys)
        self.assertEqual([f["count"] for f in rows], [0, 0, 21, 21, 42])
        self.assertEqual([f["surface"]["enabled"] for f in rows], [False, False, True, False, True])
        self.assertEqual(rows[0]["surface"]["part_id"], 10)
        self.assertEqual(rows[0]["surface"]["part"], 0)
        self.assertFalse(any(f["count"] for f in run([0])))


if __name__ == "__main__":
    unittest.main()
