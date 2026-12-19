"""Absent terrain on regular and effect mesh paths. Requires Wilds' material masters."""
from __future__ import annotations

import struct
import unittest
from unittest.mock import patch

from stock import Stock
from file_handlers.efx.motion.rules import gpu_rules
from file_handlers.mesh.scene_mesh_effects import master_program
from file_handlers.mmtr.material_preview import (
    MaterialPreviewError, _engine_heap_fields, _heap_fields_kept, _heap_indices, _material_reads, _no_ground_overlays,
    empty_ground)
from file_handlers.mmtr.mmtr_file import parse_drawn_master
from file_handlers.mmtr.profiles.re_engine_bindless_material import HeapIndices


class GroundTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        stock = Stock()
        path = "MaterialShader/Variation/Base_Detail_Top_GBlend_Ice.mmtr"
        blob = stock.reader.get_file("natives/stm/" + path.lower() + ".250206176").read()
        doc = parse_drawn_master(blob, "MHWS", path)
        target = gpu_rules(5571972)["device"]["target"]
        cls.program, cls.contracts = master_program(doc, target, "ADirectDeferredStaticInstancingVfx", path)
        cls.shader = bytes(cls.program.shader("pixel").payload)
        cls.pixel = cls.contracts["pixel"]

    def test_locator(self):
        blocks, heap = empty_ground(self.program, self.contracts)
        self.assertEqual(len(heap), 1)
        self.assertEqual(heap[0][2], (0,))
        data = blocks["CBGroundCvtLocator"]
        self.assertEqual(len(data), 432)
        self.assertEqual(struct.unpack_from("<8f", data, 16), (0., 0., 1., 0., 0., 0., -1., -1.))
        self.assertEqual(blocks["CBGroundVirtualTexture"], bytes(2704))
        layout = self.pixel.buffer("CBGroundCvtLocator")
        self.assertEqual(_heap_fields_kept(layout, bytes(432), data), data)
        captured = struct.pack("<2I", 7, 4) + bytes(424)
        self.assertEqual(_engine_heap_fields(layout, captured), captured)
        self.assertEqual(_heap_fields_kept(layout, captured, data), captured)

    def test_virtual_handles(self):
        ix = _heap_indices(self.pixel, self.shader)
        name = "CBGroundVirtualTexture"
        seen = []
        for entry in _material_reads(self.pixel, self.shader).engine:
            if entry.dimension != "texture2d":
                continue
            handle = entry.handle
            offset, = [i for i in (2080, 2608) if ix.excluded(handle, name, i, 0)]
            seen.append(offset)
            self.assertFalse(ix.excluded(handle, name, offset, 1))
            self.assertFalse(ix.excluded(handle, name, offset + 4, 0))
            self.assertFalse(ix.excluded(handle, "Unrelated", offset, 0))
            live = bytearray(2704)
            struct.pack_into("<I", live, offset, 1)
            self.assertFalse(_no_ground_overlays(self.pixel, live, ix, handle))
            self.assertTrue(_no_ground_overlays(self.pixel, bytes(2704), ix, handle))
        self.assertCountEqual(seen, [2080] * 4 + [2608] * 2)
        with patch.object(HeapIndices, "excluded", return_value=False), self.assertRaises(MaterialPreviewError):
            empty_ground(self.program, self.contracts)


if __name__ == "__main__":
    unittest.main()
