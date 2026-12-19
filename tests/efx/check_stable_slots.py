"""Repeatable partial bursts while keeping the Wilds emission and update kernels."""
from __future__ import annotations

import struct
from types import SimpleNamespace
import unittest

import numpy as np

from stock import Stock, VERSION
from file_handlers.efx.motion.rules import gpu_rules
from file_handlers.efx.motion.stable_slots import eligible, selection_steps
from file_handlers.mmtr.resident import Resident, UNORDERED_ACCESS
from tools.efx_mcp.scene import inputs


def constants(count, flags=0, head=-1):
    data = bytearray(288)
    struct.pack_into("<II", data, 236, count, flags)
    struct.pack_into("<i", data, 272, head)
    return bytes(data)


class StableTests(unittest.TestCase):
    def test_mode(self):
        self.assertTrue(eligible(constants(40), 240))
        self.assertFalse(eligible(constants(0), 240))
        self.assertFalse(eligible(constants(240), 240))
        self.assertFalse(eligible(constants(40, head=16), 240))
        self.assertFalse(eligible(constants(40, 1 << 28), 240))
        self.assertFalse(inputs(VERSION)[0]["stable_slots"])
        with self.assertRaises(ValueError):
            inputs(VERSION, {"stable_slots": "false"})
        with self.assertRaises(ValueError):
            inputs(5965310, {"stable_slots": True})

    def test_selection_and_restore(self):
        resident = Resident(True)
        scene = resident.scene
        capacity, aligned, groups, count = 165, 192, 2, 33
        records = np.zeros(aligned * 384 // 4, np.uint32)
        at = aligned * 28 // 4
        state = records[at:at + aligned]
        state[::4] = 1
        state[1::4] = 512
        state[2::4] = 0x40000
        state[3::4] = 0x8000
        instances = struct.pack("<11I", capacity, 0, *([0] * 9))
        args = struct.pack("<3I", groups, 1, 1)
        buffers = {name: scene.buffer(data, UNORDERED_ACCESS, 0)
                   for name, data in (("ParticleStructures", records.tobytes()), ("EmitterInstances", instances),
                                      ("UpdateIndirectArgs", args))}
        emitter = scene.buffer(constants(count), 0, 1)
        try:
            run = SimpleNamespace(scene=scene, buffers=buffers, aligned=aligned)
            select, release = selection_steps(run, emitter)
            chosen, = scene.run([select], [buffers["ParticleStructures"]])
            free = np.flatnonzero((state[:groups * 64] & 519) == 0)
            parked = free[count:]
            expected = state.copy()
            expected[parked] = 512
            np.testing.assert_array_equal(np.frombuffer(chosen, np.uint32, aligned, at * 4), expected)
            after, counters = scene.run([release], [buffers["ParticleStructures"], buffers["EmitterInstances"]])
            expected[parked] = state[parked] & 0x40000
            np.testing.assert_array_equal(np.frombuffer(after, np.uint32, aligned, at * 4), expected)
            self.assertEqual(struct.unpack_from("<I", counters, 4)[0], len(parked))
        finally:
            scene.release([emitter, *buffers.values()])

    def test_counts_and_slots(self):
        stock = Stock()
        stock.load(stock.named("11_em0022_00_310"))
        kwargs = dict(limit=240, check_draws=False)
        frames = [0, 1, 2, 3, 4, 5]
        def trace(stable):
            return stock.session.trace("x", 23, frames, scene={"stable_slots": stable}, **kwargs)
        stable, normal = trace(True), trace(False)
        self.assertNotIn("stable_slots", gpu_rules(VERSION)["device"])
        self.assertTrue(any("Stable slots" in s for s in stable["status"]["approximations"]))
        self.assertFalse(any("Stable slots" in s for s in normal["status"]["approximations"]))
        for i, (a, b) in enumerate(zip(stable["samples"], normal["samples"], strict=True)):
            self.assertEqual(a["count"], b["count"])
            self.assertEqual(a["count"], 40 * (i + 1))
            self.assertEqual([p["slot"] for p in a["particles"]], list(range(a["count"])))


if __name__ == "__main__":
    unittest.main()
