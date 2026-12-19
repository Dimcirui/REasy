"""Match Wilds input and live slot words on actual CPU/GPU timelines."""
from __future__ import annotations

import json
import unittest
from unittest.mock import patch

import numpy as np

from check_catalog import stdio
from check_wind import still_particle
from stock import Stock
from tools.efx_mcp.session import AgentError


class GpuTraceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.session = cls.stock.session

    def load(self, stem, index):
        self.stock.load(self.stock.named(stem))
        return self.session.documents["x"].document.effect.emitters[index]

    def wind(self):
        e = self.load("11_it01_902", 7)
        wind = still_particle(e)
        wind.update({"initialTransitionRate.s": 0., "initialTransitionRate.r": 0.,
                     "transitionRate.s": 1., "transitionRate.r": 0., "transitionWaitFrame": 0,
                     "transitionBlendFrame": 0, "maxSpeed": 100., "transitionThreshold": 0.})
        self.session.item(e, "Life").fields.update(keepFrame=(128, 128))
        return dict(wind=[6, 0, 0], stable_slots=True)

    def test_chunk_and_stride(self):
        scene = self.wind()
        result = self.session.trace("x", 7, [0, 1, 2, 63, 64, 65], scene=scene, fields=["*"],
                                    gpu_items=["*", "Unknown"], slots=[0, 10], check_draws=False)
        json.dumps(result, allow_nan=False)
        layout = result["gpu_layout"]
        self.assertEqual(layout["unmatched"], ["Unknown"])
        self.assertEqual(layout["structures"]["velocity"], dict(offset=64 * 32, stride=16))
        self.assertEqual(layout["items"]["Life"]["slot_stride"], 8)
        self.assertEqual(layout["items"]["Velocity3D"]["slot_offset"], 50 * 24)
        for row in result["samples"]:
            self.assertEqual(row["gpu_emitter"]["maxParticle"], 50)
            self.assertNotIn("gpu_unavailable", row)
            self.assertEqual(len(row["gpu_items"]["PtVortexelWind"]["u32"]), 6)
            live, dead = row["particles"]
            self.assertNotIn("gpu", dead)
            frame = row["frame"]
            self.assertEqual(live["life"]["stage"], "keep")
            self.assertEqual(live["life"]["total"], 128)
            self.assertEqual(live["life"]["remaining"], 128 - frame)
            if frame:
                self.assertEqual(live["life"]["alpha"], 1.)
            else:
                self.assertNotIn("alpha", live["life"])
            self.assertEqual(live["gpu"]["Life"]["u32"][0], (3 << 28) | (128 << 14) | (128 - frame))
            record = live["record"]
            self.assertAlmostEqual(record["prevGlobal"][0], max(frame - 1, 0) / 10, 5)
            self.assertAlmostEqual(record["seconds"], frame / 60, 5)
            self.assertEqual(record["frame"], frame)
            self.assertEqual(record["color"], [179, 191, 255, 255])
            self.assertEqual(record["colorRate"], 200.)
            np.testing.assert_allclose(record["velocity"], [6 if frame else 0, 0, 0], atol=1e-5)

    def test_compare(self):
        scene = self.wind()
        changes = [[dict(item="PtVortexelWind", values={"transitionRate.s": 0.25})],
                   [dict(item="Life", values={"keepFrame": [110, 110]})]]
        result = self.session.compare("x", 7, [0, 3, 9], [dict(edits=e) for e in changes],
                                      scene=scene, gpu_items=["PtVortexelWind", "Life"])
        self.assertTrue(all(not s["changes"] for s in result["repeat"]["samples"]))
        wind, life = result["variants"]
        self.assertEqual(wind["samples"][0]["changes"]["gpu_items.PtVortexelWind"]["offsets"], [0])
        self.assertNotIn("record.velocity", wind["samples"][0]["changes"])
        self.assertIn("record.velocity", wind["samples"][1]["changes"])
        self.assertNotIn("gpu.PtVortexelWind", wind["samples"][1]["changes"])
        delta = life["samples"][1]["changes"]
        self.assertEqual(delta["life.remaining"]["after"], 107)
        self.assertEqual(delta["gpu.Life"]["offsets"], [0])
        self.assertEqual(delta["gpu.Life"]["xor"], [((128 ^ 110) << 14) | (125 ^ 107)])

    def test_pause_and_uv(self):
        self.load("11_evc0013_50_086", 2)
        r = self.session.trace("x", 2, [0, 5, 6, 7, 8], fields=["color", "frame"], gpu_items=["UVSequence"],
                               actions={"6": "pause", "8": "resume"})
        a, b, c, d, e = r["samples"]
        self.assertEqual(a["particles"][0]["uv"]["blend"], 0.)
        self.assertEqual(b["particles"], c["particles"])
        self.assertEqual(b["particles"], d["particles"])
        self.assertNotEqual(b["particles"], e["particles"])
        p = b["particles"][0]
        self.assertEqual(p["uv"]["cell"], [0.875, 0.5])
        self.assertEqual(p["uv"]["previous_cell"], [0.75, 0.5])
        self.assertAlmostEqual(p["uv"]["blend"], 0.4, 5)
        self.assertEqual(set(p["record"]), {"color", "frame"})
        self.assertEqual(b["gpu_items"]["UVSequence"]["u32"][6] & 1024, 1024)

    def test_cloud_release(self):
        emitter = self.load("11_cm_oilburn_fire", 2)
        self.session.item(emitter, "ParentOptions").fields.update(particleUseLocal=1)
        scene = {"point_clouds": {"2": {"0": [[3, 0, 0]], "2": [[13, 0, 0]], "4": [], "6": [[23, 0, 0]]}},
                 "stable_slots": True}
        r = self.session.trace("x", 2, [0, 2, 4, 6], scene=scene, gpu_items=["PointCloudEmitter", "ParentOptions"],
                               fields=["transformX"], slots=[0])
        rows = r["samples"]
        self.assertEqual([r["gpu_items"]["PointCloudEmitter"]["u32"][2:] for r in rows],
                         [[1, 1], [1, 1], [0, 1], [1, 0]])
        a, b, c, d = [r["particles"][0] for r in rows]
        self.assertEqual(a["point_index"], 0)
        self.assertEqual(b["record"]["transformX"][-1], 13.)
        self.assertNotIn("point_index", c)
        self.assertEqual(d["gpu"]["PointCloudEmitter"]["u32"], [0xffffffff])
        self.assertEqual(d["gpu"]["ParentOptions"]["f32"][0], 0.)
        self.assertAlmostEqual(c["world"][0], d["world"][0], 5)

    def test_early_flush(self):
        self.load("11_em0022_00_310", 23)
        with patch("file_handlers.efx.motion.device.READBACK_BUDGET", 1):
            r = self.session.trace("x", 23, [0, 1, 2, 3], gpu_items=["Life"], scene={"stable_slots": True})
        for row in r["samples"]:
            for p in row["particles"]:
                self.assertEqual(p["world"], p["mesh_world"][3::4])
                self.assertEqual(p["gpu"]["Life"]["u32"][0] & 0x3fff, p["life"]["remaining"])

    def test_protocol_and_errors(self):
        self.wind()
        with self.assertRaises(AgentError):
            self.session.trace("x", 7, [0], fields=["unknown"])
        with self.assertRaises(AgentError):
            self.session.trace("x", 7, [0], gpu_items="Life")
        self.load("11_it10_002", 3)
        with self.assertRaises(AgentError):
            self.session.trace("x", 3, [0], gpu_items=["Life"])
        _, result = stdio(("efx_open", dict(path="pak://11_it01_902", name="x", summary=True)),
                          ("efx_trace", dict(name="x", container=7, frames=[2], gpu_items=["Life"], limit=1)))
        self.assertIn("Life", result["samples"][0]["particles"][0]["gpu"])


if __name__ == "__main__":
    unittest.main()
