"""Owner mesh, bind pose skinning and joint paths with Wilds compute shaders."""
from __future__ import annotations

import unittest

import numpy as np

from stock import Stock, VERSION
from file_handlers.efx.editor.library import Library
from file_handlers.mesh.mesh_file import joint_name
from tools.efx_mcp.scene import inputs, owner_inputs

MONSTER = "art/model/character/ch90/{0}/0000/ch90_{0}_0000.mesh"
FOOD = "art/vfx/mesh/event/food/mesh_emitter/11_evc2003_fish_{}.mesh"


class OwnerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.session = cls.stock.session

    def solo(self, stem, index):
        self.stock.load(self.stock.named(stem))
        effect = self.session.documents["x"].document.effect
        emitter = effect.emitters[index]
        effect.emitters[:] = [emitter]
        return {item.type: item.fields for item in emitter.items}

    def result(self, **scene):
        return self.session.simulate("x", frames=4, every=1, check_draws=True, scene=scene)["emitters"][0]

    def built(self, path, **scene):
        r = self.result(owner_mesh=path, **scene)
        self.assertFalse(r["status"]["not_built"])
        self.assertFalse(r["status"]["not_drawn"])
        self.assertTrue(r["status"]["draw_checked"])
        self.assertGreater(r["peak_count"], 0)
        return r

    def test_streamed_cluster(self):
        fields = self.solo("11_em0071_00_000", 1)
        self.assertIn("no owner mesh", str(self.result()["status"]["not_built"]))
        fields["MeshEmitter"]["syncEmissionWithPartsEnabled"] = 1
        for height in (0, 4):
            r = self.built(MONSTER.format("071"), owner={0: [0, height, 0]})
            self.assertIn("parts assumed enabled", str(r["status"]["approximations"]))
            first = r["samples"][0]
            self.assertEqual(first["count"], 21)
            # Read directly from this cluster's original unskinned vertex stream.
            self.assertGreaterEqual(first["min"][1], 4.53 + height)
            self.assertLessEqual(first["max"][1], 5.93 + height)

    def test_cluster_selection(self):
        self.stock.load(self.stock.named("11_evc2003_50_019"))
        effect = self.session.documents["x"].document.effect
        emitter = next(e for e in effect.emitters if any(
            it.type == "MeshEmitter" and it.fields["clusterNo"] == 1 for it in e.items))
        effect.emitters[:] = [emitter]
        bad = self.result(owner_mesh=FOOD.format("00"))
        self.assertIn("no LOD", str(bad["status"]["not_built"]))
        self.built(FOOD.format("03"))

    def test_skin_follow_and_static_map(self):
        path = MONSTER.format("157")
        items = self.solo("11_em0157_00_004", 20)
        mesh = Library(self.session._host(self.session.documents["x"])).resource(path)
        joints = {}
        for i, matrix in enumerate(mesh.world_matrices):
            row = np.asarray(matrix).reshape(4, 4)
            moved = row.copy()
            moved[3, 1] += 3
            joints[joint_name(mesh, i)] = {0: row.tolist(), 1: moved.tolist()}

        def ys(**scene):
            return np.array([s["mean"][1] for s in self.built(path, **scene)["samples"]])

        emitter = self.session.documents["x"].document.effect.emitters[0]
        extras = self.session.item(emitter, "MeshEmitter").extras
        self.assertIn("ALBA", extras["staticColorMapPath"])
        for inherit in (0, 1):
            for follow in (0, 1):
                items["ParentOptions"].update({"particleUseLocal": inherit, "constFrame.s": 60})
                items["MeshEmitter"]["useMeshLocal"] = follow
                before = ys()
                expected = [0, 3, 3, 3] if follow and inherit else [0] * 4
                np.testing.assert_allclose(ys(joints=joints) - before, expected, atol=0.001)
        extras["staticColorMapPath"] = "art/missing.tex"
        self.assertIn("static colour map not found", str(self.result(owner_mesh=path)["status"]["not_built"]))

    def test_assigned_mesh_snap(self):
        items = self.solo("11_em5210_000", 5)
        self.assertEqual(items["MeshEmitter"]["localScale.x"], 1.5)
        horizontal = self.result()
        self.assertFalse(horizontal["status"]["not_built"])
        self.assertEqual(horizontal["peak_count"], 0)
        # Axis +Z points along the floor by default. Face it down from 1.5 m.
        owner = {0: [[1, 0, 0, 0], [0, 0, -1, 0], [0, 1, 0, 0], [0, 1.5, 0, 1]]}
        down = self.result(owner=owner)
        self.assertTrue(down["status"]["draw_checked"])
        self.assertEqual(down["samples"][0]["count"], 600)
        for key in ("min", "max"):
            self.assertAlmostEqual(down["samples"][0][key][1], .1, delta=.001)

    def test_assigned_formula(self):
        items = self.solo("11_em5210_000", 5)
        emitter = self.session.documents["x"].document.effect.emitters[0]
        emitter.items.remove(self.session.item(emitter, "PtVortexelSnap"))
        items["Transform3D"].update(localPosition=(0., 0., 0.), localRotation=(0., 0., 0.))
        expression = self.session.item(emitter, "MeshEmitterExpression")

        def solve(slot, value):
            slot = "meshEmitter." + slot
            expression.extras["solvers"][slot] = dict(variables=[], tokens=[{"type": 0, "value": value}])
            expression.fields[slot] = 4

        def positions():
            trace = self.session.trace("x", 0, [0], limit=32)
            self.assertFalse(trace["status"]["not_built"])
            self.assertEqual(len(trace["samples"][0]["particles"]), 32)
            return np.array([p["world"] for p in trace["samples"][0]["particles"]])

        original = positions()
        items["MeshEmitter"].update({"localScale.x": 1., "localScale.y": 1.})
        unit = positions()
        np.testing.assert_allclose(original, unit * [1.5, 1.5, 1], atol=2e-6)
        solve("localScaleX", 1.5)
        scaled = positions()
        np.testing.assert_allclose(scaled, unit * [1.5, 1, 1], atol=2e-6)
        solve("localRotationZ", 90.)
        np.testing.assert_allclose(positions(), scaled[:, [1, 0, 2]] * [-1, 1, 1], atol=2e-6)
        solve("meshPartNumber", 1.)
        self.assertIn("meshEmitter.meshPartNumber", str(self.result()["status"]["not_built"]))

    def test_paths(self):
        args, _ = inputs(VERSION, {"owner": {"0": [1, 2, 3]}, "joints": {"hand": {"0": [0, 2, 0],
                                                                                     "2": [0, 4, 0]}}})
        mesh, cast = owner_inputs(None, args["owner"], joints=args["joints"])
        self.assertIsNone(mesh)
        np.testing.assert_allclose(cast(1)["hand"][12:15], [1, 5, 3])
        for given in ({"owner_mesh": 1}, {"joints": {"hand": {}}}, {"joints": {0: {1: [0, 1, 0]}}}):
            with self.assertRaises(ValueError):
                inputs(VERSION, given)


if __name__ == "__main__":
    unittest.main()
