"""Original Wilds draw stream output, camera fades and unchanged rasterization."""
from __future__ import annotations

import json
from pathlib import Path
import struct
import tempfile
import unittest

from stock import Stock
import fastmatpreview
from file_handlers.mmtr.resident import RENDER_TARGET, TEXTURE_2D
from file_handlers.sdf.hlsl import compile_hlsl_source
from tools.efx_mcp.vertices import selection, summarize


TRIANGLE = """
struct V {float4 pos : SV_Position; float4 color : Color;};
V vertex(uint id : SV_VertexID) {
    V v;
    v.pos = float4(id == 1 ? 1 : -1, id == 2 ? 1 : -1, 0.5, 1);
    v.color = float4(0.25, 0.5, 0.75, id * 0.5);
    return v;
}
float4 pixel(V v) : SV_Target {return v.color;}
"""


class StreamTests(unittest.TestCase):
    def setUp(self):
        self.scene = fastmatpreview.Scene(False)
        self.vs = compile_hlsl_source(TRIANGLE, entry_point="vertex", target="vs_5_0")
        ps = compile_hlsl_source(TRIANGLE, entry_point="pixel", target="ps_5_0")
        self.target = self.scene.texture(28, 64, 64, 1, 1, TEXTURE_2D, RENDER_TARGET, bytes(4 * 64 * 64))
        self.job = dict(vertex_shader=self.vs, pixel_shader=ps, vertex_buffers=[], elements=[], indices=None,
                        topology=4, draw=(3, 1, 0, 0, 0), tables=[], heap=[], size=(64, 64),
                        viewport=(0., 0., 64., 64., 0., 1.), scissor=(0, 0, 64, 64),
                        targets=[(28, self.target)], depth=None, rasterizer=(3, 1, 0, 0, 0, 0, 1),
                        depth_stencil=(0, 0, 8, 0, 255, 255, (1, 1, 1, 8), (1, 1, 1, 8), 0),
                        blend=(0, 0, [(0, 2, 1, 1, 2, 1, 1, 15)]))

    def test_counter_and_pipeline(self):
        scene = self.scene
        regular = scene.draw(self.job)
        image, = scene.run([regular], [self.target])
        self.assertTrue(max(image))
        target = scene.buffer(bytes(16 + 32 * 12), 0, 0)
        clear = scene.copy_bytes(target, 0, scene.buffer(bytes(16), 0, 0), 0, 16)
        fields, available = selection(self.vs, {"*"})
        self.assertEqual(available, ["SV_Position0", "Color0"])
        layout = [(name, index, 0, n) for name, index, n, _ in fields]
        draw = scene.draw(self.job | dict(stream_output=(target, layout)))
        for steps, count in (([clear, draw], 3), ([draw], 6), ([clear, draw, regular], 3), ([clear, regular], 0)):
            raw, captured = scene.run(steps, [target, self.target])
            self.assertEqual(captured, image)
            self.assertEqual(struct.unpack_from("<I", raw)[0], 32 * count)
            info = summarize(raw, fields, 3, (64, 64))
            self.assertEqual(info["vertices"], count)
            if count:
                self.assertEqual(info["records"][0]["values"]["SV_Position0"], [-1, -1, .5, 1])
                self.assertEqual(info["records"][0]["pixel"], [0., 64.])
                self.assertEqual(info["alpha_range"], [0., 1.])
        # The same shader pair with a different output signature needs a separate PSO.
        alpha = scene.draw(self.job | dict(stream_output=(target, [("Color", 0, 3, 1)])))
        raw, = scene.run([clear, alpha], [target])
        self.assertEqual(struct.unpack_from("<I", raw)[0], 12)
        self.assertEqual(struct.unpack_from("<3f", raw, 16), (0., .5, 1.))

    def test_invalid(self):
        self.assertTrue(fastmatpreview.STREAM_OUTPUT)
        out = self.scene.buffer(bytes(144), 0, 0)
        for fields in [[], [("Color", 0, 4, 1)], [("Color", 0, 0, 0)], [("Color", 0, 3, 2)],
                       [("", 0, 0, 1)], [("Color", 0, 0, 4)] * 33]:
            with self.assertRaises(ValueError):
                self.scene.draw(self.job | dict(stream_output=(out, fields)))
        tiny = self.scene.buffer(bytes(16), 0, 0)
        with self.assertRaises((ValueError, RuntimeError)):
            self.scene.draw(self.job | dict(stream_output=(tiny, [("SV_Position", 0, 0, 4)])))
        self.assertIn("unavailable", summarize(struct.pack("<I", 4000) + bytes(28),
                                               [("SV_Position", 0, 4, "<f4")], 3, (64, 64)))

class OutputTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.s = cls.stock.session

    def compare(self, stem, index, distance, item, edits):
        self.stock.load(self.stock.named(stem))
        variants = [dict(edits=[dict(item=item, values=value)]) for value in edits]
        with tempfile.TemporaryDirectory() as folder:
            r = self.s.compare("x", index, [0, 3, 8], variants, out=folder, scene=dict(stable_slots=True),
                               render=dict(position=[0, 0, distance], pitch=0, yaw=0, only=[index], width=480,
                                           height=270, background=[80, 80, 80], vertex_samples=4))
            json.dumps(r, allow_nan=False)
            for row in (r["base"], r["repeat"], *r["variants"]):
                self.assertFalse(row["not_drawn"])
                for sample in row["samples"]:
                    output, = sample["vertex_output"]
                    self.assertNotIn("unavailable", output)
                    self.assertLessEqual(len(output["records"]), 4)
            for sample in r["repeat"]["samples"]:
                self.assertEqual(sample["pixels"]["changed"], 0)
                self.assertFalse(sample["changes"])
        return tuple(q["samples"] for q in (r["base"], *r["variants"]))

    def test_depth(self):
        a, b, c = self.compare("11_it01_902", 7, 1.8, "FadeByDepth",
                               [dict(nearStart=.1, nearEnd=.5), dict(nearStart=1., nearEnd=3.)])
        self.assertEqual(b[0]["vertex_output"][0]["positive_w"], 0)
        for i in (1, 2):
            x, y, z = [r[i]["vertex_output"][0] for r in (a, b, c)]
            self.assertEqual(x["vertices"], 300)
            self.assertEqual(x["positive_w"], 0)
            self.assertEqual(x["alpha_range"], [0., 0.])
            self.assertEqual(y["positive_alpha"], 300)
            self.assertGreater(y["alpha_range"][1], z["alpha_range"][1])
            self.assertGreater(b[i]["pixels"]["changed"], 0)
            self.assertIn("vertex_output[0].positive_w", b[i]["changes"])
            for r, s in zip(y["records"], z["records"], strict=True):
                self.assertEqual(r["vertex"], s["vertex"])
                w = r["values"]["SV_Position0"][3]
                self.assertAlmostEqual(s["values"]["Color0"][3], r["values"]["Color0"][3] * (w - 1) / 2, places=5)

    def test_angles(self):
        a, b, c = self.compare("11_guide_102", 2, 7., "FadeByAngle", [dict(inverse=0), dict(alphaRate=.5)])
        self.assertEqual(a[2]["vertex_output"][0]["positive_w"], 0)
        self.assertEqual(b[2]["vertex_output"][0]["positive_w"], 162)
        self.assertAlmostEqual(c[2]["vertex_output"][0]["alpha_range"][1], .5, places=5)
        a, b, c = self.compare("11_hit_blow_000", 7, 7., "FadeByEmitterAngle",
                               [dict(alphaRate=1.), dict(cone=.01, spread=.1)])
        self.assertEqual([r[2]["vertex_output"][0]["positive_w"] for r in (a, b, c)], [90, 144, 0])

    def test_same_images(self):
        for stem, index in [("11_em0070_11_006", 2), ("11_it00_902", 1)]:
            self.stock.load(self.stock.named(stem))
            args = dict(scene=dict(stable_slots=True), only=[index], size=(480, 270),
                        position=[0, 0, 7], pitch=0, yaw=0, fit="all")
            with tempfile.TemporaryDirectory() as folder:
                normal = self.s.render("x", [3, 8], folder, **args)
                original = [Path(q["path"]).read_bytes() for q in normal["images"]]
                self.assertTrue(all("vertex_output" not in q for q in normal["images"]))
                samples = self.s.render("x", [3, 8], folder, **args, vertex_samples=2, vertex_fields=["*"])
                for data, image in zip(original, samples["images"], strict=True):
                    self.assertEqual(data, Path(image["path"]).read_bytes())
                    self.assertFalse(image["failures"])
                    self.assertTrue(image["vertex_output"])
                    for draw in image["vertex_output"]:
                        self.assertNotIn("unavailable", draw)
                        if draw["vertices"]:
                            first = draw["records"][0]
                            self.assertEqual(set(draw["available"]), set(first["values"]))
                draw_types = {d["family"] for q in samples["images"] for d in q["vertex_output"]}
                self.assertTrue({"particles", "gpu", "mesh"} <= draw_types if index == 2 else "gpu_mesh" in draw_types)

    def test_options(self):
        self.stock.load(self.stock.named("11_it01_902"))
        for args in [dict(vertex_samples=True), dict(vertex_samples=65), dict(vertex_fields=["Color"]),
                     dict(vertex_samples=3, vertex_fields="*")]:
            with self.assertRaises(ValueError):
                self.s.render("x", [0], ".", **args)


if __name__ == "__main__":
    unittest.main()
