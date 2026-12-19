"""Wilds MCP timing, scene inputs and draw checks on stock data."""
import json
import unittest

from stock import Stock
from file_handlers.efx.codec import write_effect
from tools.efx_mcp import metrics
from tools.efx_mcp.scene import inputs


class MetricsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.session = cls.stock.session

    def play(self, index, **kwargs):
        data = self.session.simulate("x", frames=12, only=[index], **kwargs)
        json.dumps(data, allow_nan=False)
        return data["emitters"][0]

    def test_sampling(self):
        self.stock.load(self.stock.named("11_it01_900"))
        sparse = self.play(2, every=5)
        dense = self.play(2, every=1)
        self.assertEqual((sparse["peak_count"], sparse["peak_frame"]), (11, 3))
        self.assertLess(max(sample["count"] for sample in sparse["samples"]), sparse["peak_count"])
        self.assertEqual([sample for sample in dense["samples"] if sample["frame"] in (0, 5, 10, 11)],
                         sparse["samples"])
        self.assertFalse(sparse["status"]["draw_checked"])
        self.assertTrue(self.play(2, check_draws=True)["status"]["draw_checked"])

    def test_late_birth(self):
        self.stock.load(self.stock.named("11_it02_902"))
        row = self.play(7, every=10)
        self.assertEqual((row["first_frame"], row["last_frame"], row["live_frames"]), (2, 11, 10))
        self.assertEqual((row["peak_count"], row["peak_frame"]), (5, 6))
        self.assertEqual(row["samples"][0]["count"], 0)
        self.assertIn("life_alpha_mean", row["samples"][-1])

    def test_material_clip_unpaired_tail(self):
        for stem, index in (("11_em0157_00_100", 3), ("11_em0157_00_102", 15), ("11_em0157_00_109", 13)):
            data = self.stock.load(self.stock.named(stem))
            row = self.play(index, check_draws=True)
            self.assertFalse(row["status"]["not_built"])
            self.assertIn("TypeMeshClip: 2 curves, 3 parameters, using first 2 pairs", row["status"]["approximations"])
            self.assertEqual(write_effect(self.session.documents["x"].document.effect), data)
        with self.assertRaises(ValueError):
            inputs(5571972, {"mesh_timer": "unknown"})
        self.assertEqual(inputs(5571972, {"mesh_timer": "particle"})[0]["mesh_timer"], "particle")
        self.assertEqual(inputs(5571972)[0]["mesh_timer"], "emitter")

    def test_fluid_scope(self):
        import fastparticles
        for stem, index, reason in (("11_em0159_00_001", 5, "motion blur requires fluid velocity"),
                                    ("11_pl_pfluid_000", 1, "shared render target")):
            self.stock.load(self.stock.named(stem))
            row = self.play(index, check_draws=True)
            if getattr(fastparticles, "PARTICLE_GRID", False):
                self.assertFalse(row["status"]["not_built"])
                self.assertTrue(any(reason.split()[0] in text for text in row["status"]["approximations"]))
                self.assertEqual("FluidParticle2DSimulator: no GPU producer" in row["status"]["scene_missing"],
                                 index == 1)
            else:
                self.assertIn(f"FluidParticle2DSimulator: {reason}", row["status"]["not_built"])

    def test_scene(self):
        self.stock.load(self.stock.named("11_it00_907"))
        self.assertIn("PtProjection", self.play(1, scene={"ground": None})["status"]["scene_missing"])
        self.assertNotIn("PtProjection", self.play(1)["status"]["scene_missing"])
        self.stock.load(self.stock.named("11_it01_900"))
        fixed = self.play(2)
        moving = self.play(2, scene={"owner": {"0": [0, 0, 0], "10": [0, 1, 0]}})
        for a, b in zip(fixed["samples"], moving["samples"], strict=True):
            self.assertAlmostEqual(b["mean"][1] - a["mean"][1], min(a["frame"] / 10, 1), places=3)
        self.assertEqual(fixed, self.play(2))

    def test_scene_validation(self):
        for bad in ({"camera": {"far": 0}}, {"ground": float("nan")}, {"owner": {"0": [0, 0]}},
                    {"groundY": 0}, {"camera": {"size": [0, 0]}}):
            with self.assertRaises(ValueError):
                inputs(5571972, bad)
        self.assertIsNone(inputs(5571972, {"camera": False})[0]["view"])
        self.assertIsNone(inputs(5965310)[0]["view"])

    def test_independent_observers(self):
        self.stock.load(self.stock.named("11_it01_900"))
        opened = self.session.documents["x"]
        host = self.session._host(opened)
        calls = []

        def observe(frame, play):
            calls.append(frame)
            if frame == 1:
                metrics.timeline(opened.document, host, 4, 1)

        metrics.timeline(opened.document, host, 3, 0, observe=observe)
        self.assertEqual(calls, [0, 1, 2])

    def test_terrain_snap(self):
        for stem, index, offset in (("11_it05_025_jimen", 3, -0.1), ("11_it09_074", 8, 0.0)):
            self.stock.load(self.stock.named(stem))
            for height in (-2.0, 0.0, 2.0):
                row = self.play(index, scene={"ground": height}, check_draws=True)
                self.assertGreater(row["peak_count"], 0)
                self.assertTrue(row["status"]["draw_checked"])
                for sample in row["samples"]:
                    for key in ("min", "max", "mean"):
                        self.assertAlmostEqual(sample[key][1], height + offset, places=4)


if __name__ == "__main__":
    unittest.main()
