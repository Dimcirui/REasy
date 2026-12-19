"""Exercise Wilds mesh instance dispatch, streamed LODs and trail deformation on local stock data."""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

import numpy as np

from stock import Stock, VERSION
from file_handlers.efx.borrowed import lifted
from file_handlers.efx.codec import write_effect
from file_handlers.efx.editor.library import Library
from file_handlers.efx.motion.gpu import meshed
from file_handlers.efx.motion.rules import gpu_rules
from file_handlers.efx.playback.rules import playback_rules
from tools.efx_mcp.metrics import timeline
from tools.efx_mcp.scene import inputs


class MeshTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.session = cls.stock.session
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)

    def tearDown(self):
        self.session.close("x")
        self.session.app().processEvents()

    def test_rules(self):
        for version, count in ((VERSION, 1), (5965310, 3)):
            rule = gpu_rules(version)
            mesh = rule["device"]["meshes"]["TypeGpuMesh"]
            self.assertEqual(len(mesh["instance"]), count)
            self.assertEqual("bounding" in mesh, count == 3)
            self.assertEqual(bool(rule["mesh"].get("streamed")), count == 1)

    def test_stream(self):
        raw = self.stock.load(self.stock.named("11_em0082_00_005"))
        opened = self.session.documents["x"]
        lib = Library(self.session._host(opened))
        fields = {it.type: it.fields | it.extras for it in lifted(opened.document.effect)[0].emitters[7].items}
        rule = gpu_rules(VERSION)["mesh"]
        trail = fields["TypeGpuMeshTrail"]
        mesh = lib.resource(trail[rule["mesh"]])
        payloads = mesh.mesh_buffer.buffer_payloads

        def prepare():
            return meshed("TypeGpuMeshTrail", trail, fields, rule, lib.resource, playback_rules(VERSION)["options"])

        result = prepare()
        self.assertEqual(result["@vertices"], bytes(payloads[1].vertex_bytes))
        self.assertNotEqual(result["@vertices"], bytes(payloads[0].vertex_bytes))
        # A missing companion must not be treated as a usable resident LOD.
        one = payloads.pop(1)
        try:
            self.assertIn("missing mesh stream 1", prepare())
        finally:
            payloads[1] = one
        self.assertEqual(write_effect(opened.document.effect), raw)

    def test_long_simulation(self):
        self.stock.load(self.stock.named("11_em0022_00_310"))
        opened = self.session.documents["x"]
        # The stock free-slot allocator races for each burst. Compare every
        # position over the chunk boundary with slot selection controlled.
        settings, _ = inputs(VERSION, {"stable_slots": True})
        first = None
        for packs in (False, True):
            t = timeline(opened.document, self.session._host(opened), 80, 0, packs=packs, **settings)
            t = t.isolated(frozenset({23}))
            self.assertEqual(t.tracks[0].unbuilt, [])
            self.assertFalse(t.tracks[0].undrawn)
            rows = [pts for shot in t.shots for _, _, pts in shot]
            self.assertEqual(max(map(len, rows)), 240)
            self.assertTrue(all(np.all(np.isfinite(p)) for p in rows))
            self.assertTrue(all(not r.emitter.device.waiting for r in t.effect_run.runs if r.emitter.device))
            if packs:
                self.assertEqual(len(t.mesh_draws[10]), 4)
                self.assertGreater(len(t.shots), 64)
                for a, b in zip(first, rows, strict=True):
                    np.testing.assert_array_equal(a, b)
            first = rows

    def visible(self, stem, index, frames, scene=None):
        self.stock.load(self.stock.named(stem))
        out = self.session.render("x", frames, self.temp.name, size=(640, 360), only=[index], fit="all", scene=scene)
        self.assertEqual(out["not_drawn"], [])
        for image in out["images"]:
            self.assertTrue(Path(image["path"]).is_file())
            self.assertEqual(image["failures"], [])
            self.assertGreater(image["draws"]["mesh_draws"], 0)
            self.assertGreater(image["pixels"]["pixels_off_border"], 20)
        return out

    def test_static_instances(self):
        self.visible("11_it00_902", 1, [3, 10, 19])
        self.visible("11_em0022_00_310", 23, [3, 10, 19])

    def test_forward(self):
        for stem, index, instanced in (("11_em0155_00_101", 31, False), ("11_evc2040_65_002", 0, True)):
            result = self.visible(stem, index, [10, 20, 33])
            program = next(p for p in result["prepared_programs"] if "ForwardStatic" in p["name"])
            prepass = next(p for p in result["prepared_programs"] if p["phase"] == "surface")
            self.assertEqual(prepass["name"], program["name"].replace("ForwardStatic", "PrePassStatic"))
            self.assertEqual("Instancing" in program["name"], instanced)
            self.assertEqual(program["blurred_solid_levels"], 5)
            self.assertNotIn("BlurredSolid", program["scene_color_copy"])
            self.assertIn("DPGIForwardCB", program["scene_defaults"])
            noise = next(t for t in result["prepared_textures"] if t["slot"] == "BlueNoise32")
            self.assertEqual((noise["width"], noise["height"]), (32, 32))

    def test_forward_background(self):
        from tools.efx_mcp.compare import _rgb
        self.stock.load(self.stock.named("11_em0159_00_306"))
        def measure(**kwargs):
            out = self.session.render("x", [37], self.temp.name, size=(640, 360), only=[20], **kwargs)
            self.assertFalse(out["not_drawn"])
            return out["images"][0]

        dark = measure()
        original = _rgb(dark["path"]).astype(np.int16)
        light = measure(background=[140, 153, 164], **dark["camera"])
        # Highlights can be closer in value to the brighter background. Check
        # that the surface changes with the background and still has detail.
        surface = np.max(np.abs(original - original[0, 0]), axis=2) > 4
        delta = _rgb(light["path"]) - original
        self.assertGreater(np.count_nonzero(np.abs(delta[surface]).max(axis=1) > 2), 20)
        self.assertGreater(np.count_nonzero(np.abs(delta[surface] - delta[0, 0]).max(axis=1) > 2), 20)
        self.assertGreater(light["pixels"]["pixels_changed"], 0)

    def test_forward_has_own_lighting(self):
        out = self.visible("11_evc0009_50_023", 23, [3, 8, 15])
        self.assertTrue(any("ForwardStatic" in p["name"] for p in out["prepared_programs"]))
        self.assertTrue(any(p["phase"] == "surface" for p in out["prepared_programs"]))
        self.assertTrue(any("no DPGI" in info for info in out["tracks"][0]["status"]["approximations"]))

    def test_forward_bokeh(self):
        self.stock.load(self.stock.named("11_em0113_51_100"))
        # The stock material hides almost the entire refracted background
        # when the scene is empty. Reveal it to measure the mip bias alone.
        self.session.set_material("x", 2, "TypeMesh", "Transparency", value=[0., 0.])
        report = self.session.compare("x", 2, [14], [{"edits": [
            dict(op="set_material", item="TypeMesh", parameter="Bokeh", value=[0., 0.])]}],
            out=self.temp.name, render=dict(width=637, height=355, yaw=5, pitch=-26, checkerboard=True))
        self.assertFalse(report["base"]["not_drawn"])
        change = report["variants"][0]["samples"][0]["pixels"]
        self.assertGreater(change["outside_repeat"], 1000)

    def test_moving_trails(self):
        for stem, index in (("11_em0082_00_005", 7), ("11_em0151_00_211", 1)):
            self.visible(stem, index, [3, 10, 19], {"owner": {0: [-2, 0, 0], 20: [2, 1, 0]}})

    def test_trail_scene_defaults(self):
        result = self.visible("11_em5223_000", 1, [20, 55, 105])
        self.assertTrue(any("DynamicMat_BAB" in p["scene_defaults"] for p in result["prepared_programs"]))


if __name__ == "__main__":
    unittest.main()
