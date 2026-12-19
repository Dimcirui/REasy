"""Compare the CPU procedural wind evaluator against the Wilds WithVortexel shaders."""
from __future__ import annotations

from copy import deepcopy
import json
import tempfile
import unittest

from stock import Stock, VERSION
from check_wind import still_particle
import fastparticles
from file_handlers.efx.codec import write_effect
from file_handlers.efx.errors import EfxFormatError
from file_handlers.efx.motion.turbulence import Field, volume
from file_handlers.efx.playback.rules import playback_rules
from tools.efx_mcp.scene import inputs

SOURCE = "11_pl_slinger_036"
GPU, CPU = ("11_it01_902", 7), ("11_pl_slinger_029_jimen", 11)
LOCAL = bool(getattr(fastparticles, "LOCAL_WIND", 0))
IDENTITY = (1., 0., 0., 0., 0., 1., 0., 0., 0., 0., 1., 0., 0., 0., 0., 1.)


def fields(entry, key):
    return next(a.fields for a in entry.items if a.type == key)


class LocalWindTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.s = cls.stock.session

    def load(self, stem, index, document="x"):
        self.stock.load(self.stock.named(stem), document)
        return self.s.documents[document].document.effect.emitters[index]

    def setup_receiver(self, sample, link=False):
        source = self.load(SOURCE, 8, "source")
        index = sample[1]
        entry = self.load(*sample)
        wind = still_particle(entry)
        fields(entry, "Velocity3D").update(offset=(0., 0., 0.), size=(1., 1., 1.))
        wind.update({"initialTransitionRate.s": 0., "initialTransitionRate.r": 0., "transitionRate.s": 1.,
                     "transitionRate.r": 0., "transitionWaitFrame": 0, "transitionBlendFrame": 0,
                     "isTransitionWaitFramePerParticle": 0, "maxSpeed": 100., "transitionThreshold": 0.,
                     "isMergeGravity": 0})
        if not link:
            source = deepcopy(source)
            self.s.documents["x"].document.effect.emitters.append(source)
        f = fields(source, "VortexelWindEmitter")
        f.update({"speed": 6., "emitType": 0, "direction": 0, "shape": 1, "radius": 2., "attenuation": 0,
                  "axis.x": 1., "axis.y": 0., "axis.z": 0.})

        def positions(ambient=(0., 0., 0.), frames=4, **options):
            scene = dict(wind=ambient, **options)
            if link:
                scene["wind_sources"] = ["doc://source"]
            result = self.s.simulate("x", frames=frames, only=[index], every=1, scene=scene)["emitters"][0]
            return [x["mean"] for x in result["samples"]]

        return positions, f, fields(source, "Transform3D")

    def test_inputs(self):
        self.assertNotIn("VortexelWindEmitterExpression", playback_rules(5965310)["formula"]["passes"])
        for scene in (dict(local_wind=1), dict(wind=None, local_wind=True), dict(wind_sources=["x", "X"])):
            with self.assertRaises(ValueError):
                inputs(VERSION, scene)
        with self.assertRaises(ValueError):
            inputs(5965310, dict(local_wind=True))
        self.load(*GPU)
        with self.assertRaises(EfxFormatError):
            self.s.trace("x", GPU[1], [0], scene=dict(wind_sources=["doc://x"]))

    def test_handoff(self):
        positions, f, t = self.setup_receiver(GPU, link=True)
        self.assertEqual(positions(), [[0., 0., 0.], [.1, 0., 0.], [.2, 0., 0.], [.3, 0., 0.]])
        self.assertEqual(positions(local_wind=False), [[0., 0., 0.]] * 4)
        self.assertEqual(positions((2, 0, 0))[-1][0], .25)
        f["emitType"] = 1
        self.assertEqual(positions((2, 0, 0))[-1][0], .3)
        t["localPosition"] = (-3., 0., 0.)
        self.assertEqual(positions(), [[0., 0., 0.]] * 4)
        t["localPosition"] = (-1.5, 0., 0.)
        for f["attenuation"], expected in enumerate([.1, .04375, .068359375, .05, .025]):
            self.assertAlmostEqual(positions()[1][0], expected, delta=.0001)
        report = self.s.trace("x", GPU[1], [0, 1], scene=dict(wind_sources=["doc://source"]))
        before, after = (row["wind_field"] for row in report["samples"])
        self.assertFalse(before["sources"])
        self.assertEqual(after["sources"][0]["source"], "doc://source")
        if LOCAL:
            self.assertEqual(after["origin"], [1.5, 0., 0.])
            self.assertAlmostEqual(after["at_particles"][0]["velocity"][0], 1.425, places=4)
        json.dumps(report, allow_nan=False)

    @unittest.skipUnless(LOCAL, "rebuild fastparticles to test CPU wind volumes")
    def test_cpu_and_gpu(self):
        def series(sample):
            positions, f, t = self.setup_receiver(sample)
            t.update(localPosition=(-.6, -.2, .2), localRotation=(.5, -.2, .8))
            f.update({"size.x": 2.5, "size.y": 3.5, "size.z": 6., "radius": 2., "length": 3., "headRadius": .5,
                      "bottomRadius": 3., "axis.x": .2, "axis.y": -.4, "axis.z": -.8})
            result = []
            for i in range(4):
                for d in range(4):
                    f.update(shape=i, direction=d, attenuation=1 + (i + d) % 4, emitType=(d + i) % 2)
                    result.append(positions((1, 0, -1), 6))
            return result

        for i, (a, b) in enumerate(zip(series(CPU), series(GPU), strict=True)):
            for left, right in zip(a, b, strict=True):
                for x, y in zip(left, right, strict=True):
                    self.assertAlmostEqual(x, y, delta=.0002, msg=f"shape {i // 4}, direction {i % 4}")

    @unittest.skipUnless(LOCAL, "rebuild fastparticles to test CPU wind volumes")
    def test_groups_and_bounds(self):
        f = fields(self.load(SOURCE, 8), "VortexelWindEmitter") | {
            "direction": 0, "shape": 2, "length": 4., "headRadius": .5, "bottomRadius": 2., "attenuation": 0,
            "axis.x": 1., "axis.y": 0., "axis.z": 0.}

        def source(speed, accel=0):
            return volume(f | dict(speed=speed, emitType=accel), IDENTITY, (1., 1., 1.))

        field = Field()
        field.pending = (source(-2), source(9, 1), source(8, 1), source(-3, 1), source(-1))
        field.begin()
        packet = field.packet
        self.assertEqual((packet.accel, packet.overwrite), (3, 2))
        for point, expected in (((0, 0, 0), 4), ((1, -1.5, 0), 4), ((1, 1.5, 0), 1), ((0, 2.1, 0), 1)):
            self.assertEqual(tuple(fastparticles.wind_at(packet.records, packet.accel, (1, 0, 0), point)),
                             (expected, 0, 0))
        field.begin([source(1)] * 18)
        self.assertEqual(field.dropped, 4)
        for bad, count in ((bytes(79), 0), (bytes(80), 2), (bytes(80 * 17), 0), (bytes(80), -1)):
            with self.assertRaises(ValueError):
                fastparticles.wind_at(bad, count, (0, 0, 0), (0, 0, 0))

    def test_moving_expression(self):
        data = self.stock.load(self.stock.named("11_em0071_00_000"))
        scene = dict(owner={0: [0, 0, 0], 3: [0, 0, 0], 15: [1.2, 0, 0]})
        result = self.s.trace("x", 19, [3, 4, 5, 16, 17], scene=scene, expressions=["*"],
                              instances=["VortexelWindEmitter"])
        a, b, c, d, e = result["samples"]
        self.assertFalse(a["wind_field"]["next"])
        self.assertFalse(b["wind_field"]["sources"])
        slot = "VortexelWindEmitterExpression.vortexelWindEmitter."
        self.assertAlmostEqual(b["expressions"][slot + "speed"][0], 1.45152, places=5)
        self.assertAlmostEqual(b["expressions"][slot + "radius"][0], 3.456, places=5)
        self.assertEqual(b["wind_field"]["next"][0], c["wind_field"]["sources"][0])
        self.assertTrue(d["wind_field"]["sources"])
        self.assertFalse(e["wind_field"]["sources"])
        self.assertEqual(write_effect(self.s.documents["x"].document.effect), data)

    def test_billboard_volume(self):
        self.load("11_st101_wind_000", 1)
        report = self.s.trace("x", 1, [1, 10], scene={"wind": [3., 0., 0.]})
        start, end = (s["wind_field"]["sources"] for s in report["samples"])
        self.assertEqual(len(start), 15)
        self.assertAlmostEqual(start[0]["half_extents"][2], 12.5, places=4)
        self.assertGreater(end[0]["speed"], start[0]["speed"])

    def test_nested_and_projected_sources(self):
        from tools.efx_mcp.metrics import timeline
        self.load("11_em0082_00_000", 20)
        d = self.s.documents["x"]
        t = timeline(d.document, self.s._host(d), 45, 0, actions={8: "finish"}, packs=True, **inputs(VERSION, {})[0])
        self.assertEqual(min(t.wind_sources), 10)
        self.assertEqual(t.wind_sources[10][0].top_index, 20)
        self.assertEqual(t.wind_sources[10][0].summary()["speed"], 15.)
        self.load("11_gm008_000_01", 8)
        for ground, enabled in ((0., False), (-52., True)):
            report = self.s.trace("x", 8, [4], scene={"ground": ground})
            self.assertEqual(bool(report["samples"][0]["wind_field"]["sources"]), enabled)

    def test_holds_and_restart(self):
        self.load(SOURCE, 8)
        result = self.s.trace("x", 8, [12, 13, 14, 15, 16, 17],
                              actions={13: "pause", 15: "resume", 16: "start"})
        a, b, c, d, e, f = (s["wind_field"] for s in result["samples"])
        self.assertEqual(a, b)
        self.assertEqual(b, c)
        self.assertEqual(d["sources"], c["next"])
        self.assertFalse(e["sources"])
        self.assertEqual(e["next"], f["sources"])

    def test_gpu_replay(self):
        self.load("11_pl_slinger_042", 8)
        with tempfile.TemporaryDirectory() as folder:
            report = self.s.compare("x", 8, [0, 14], [dict(scene=dict(local_wind=False))],
                                    scene=dict(stable_slots=True), out=folder,
                                    render=dict(yaw=12, pitch=-15, width=640, height=360))
            self.assertFalse(report["base"]["not_drawn"])
            self.assertEqual([r["pixels"]["changed"] for r in report["repeat"]["samples"]], [0, 0])
            a, b = report["variants"][0]["samples"]
            self.assertEqual(a["pixels"]["changed"], 0)
            self.assertGreater(b["pixels"]["outside_repeat"], 50)


if __name__ == "__main__":
    unittest.main()
