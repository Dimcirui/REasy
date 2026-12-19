"""Shared CPU mesh tables within one EFX spawn batch."""
from __future__ import annotations

from collections import defaultdict
import unittest

from stock import Stock, VERSION
from tools.efx_mcp.metrics import timeline
from tools.efx_mcp.scene import inputs


class MeshBatchTests(unittest.TestCase):
    def test_instanced_buffers(self):
        stock = Stock()
        stock.load(stock.named("11_gm606_000_01"))
        doc = stock.session.documents["x"]
        scene = dict(stable_slots=True, ground=0, owner={"0": [0, 0, 0], "10": [.25, .5, .25]})
        t = timeline(doc.document, stock.session._host(doc), 4, 0, packs=True, **inputs(VERSION, scene)[0])
        logical, stored, largest = 0, {}, 0
        for frame in t.mesh_draws:
            grouped = defaultdict(list)
            for d in frame:
                if d.run is None and d.offsets:
                    grouped[id(d.offsets)].append(d)
            for group in grouped.values():
                largest = max(largest, len(group))
                first = group[0]
                self.assertEqual(len({d.part for d in group}), len(group))
                for d in group:
                    for name in ("user", "rows", "world"):
                        row = getattr(d, name)
                        self.assertIs(row, getattr(first, name))
                        self.assertIsInstance(row, bytes)
                        logical += len(row)
                        stored[id(row)] = len(row)
        self.assertGreater(largest, 50)
        self.assertLess(sum(stored.values()), logical / 20)


if __name__ == "__main__":
    unittest.main()
