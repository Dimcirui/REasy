"""Repeat controls, changes to particle data vs draw bindings, and undo safety in the MCP lab."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from check_catalog import stdio
from tools.efx_mcp.session import AgentError, Session

ZERO = {"item": "FlowMap", "values": {"strength.s": 0, "strength.r": 0}}
SWAP = {"item": "FlowMap", "values": {"texture": "Art/VFX/Texture/Common/FlowMap/11_flowmap_003_MSK4.tex"}}


class ComparisonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.session = Session()

    def setUp(self):
        self.session.open("pak://11_it10_002", "flow", summary=True, replace=True)
        self.document = self.session._doc("flow").document

    def test_batch(self):
        original = self.document.write()
        result = self.session.batch("flow", 3, [ZERO, SWAP])
        self.assertEqual(result["undo_steps"], 1)
        changed = self.document.write()
        self.assertNotEqual(original, changed)
        self.session.undo("flow")
        self.assertEqual(original, self.document.write())
        with self.assertRaisesRegex(AgentError, "edit 1"):
            self.session.batch("flow", 3, [ZERO, dict(item="Life", values={"bogus": 123})])
        self.assertEqual(original, self.document.write())
        self.assertTrue(self.document.undo_stack.canRedo())
        self.session.redo("flow")
        self.assertEqual(changed, self.document.write())

    def test_no_edit(self):
        self.session.set("flow", "emitters", 3, "FlowMap", {"strength.s": 0.6})
        original = self.document.write()
        now = self.document.undo_stack.index()
        result = self.session.compare("flow", 3, [5, 17], [{"edits": [ZERO]}, {"edits": [SWAP]}])
        for f in result["repeat"]["samples"]:
            self.assertFalse(f["changes"])
        a, b = result["variants"]
        self.assertAlmostEqual(a["samples"][0]["changes"]["record.flowStrength"]["before"], 0.6)
        self.assertFalse(b["samples"][0]["changes"])
        self.assertTrue(b["samples"][0]["draw_metadata_changed"])
        with self.assertRaisesRegex(AgentError, "edit 0"):
            self.session.compare("flow", 3, [5], [{"edits": [dict(op="save")]}], repeat=False)
        self.assertEqual(list(self.session.documents), ["flow"])
        self.assertTrue(self.document.modified)
        self.assertEqual(now, self.document.undo_stack.index())
        self.assertEqual(original, self.document.write())

    def test_pixels(self):
        with tempfile.TemporaryDirectory() as target:
            r = self.session.compare("flow", 3, [5, 17], [dict(edits=[ZERO]), dict(edits=[SWAP])],
                                     out=target, render=dict(pitch=-60, yaw=20))
            self.assertEqual(json.loads(Path(r["report"]).read_text(encoding="utf8"))["container"], 3)
            for frame in r["repeat"]["samples"]:
                self.assertEqual(frame["pixels"]["changed"], 0)
            for variant in r["variants"]:
                self.assertTrue(Path(variant["trace"]).is_file())
                for frame in variant["samples"]:
                    self.assertGreater(frame["pixels"]["outside_repeat"], 0)
                    self.assertEqual(frame["image"]["failures"], [])
            self.assertFalse(r["variants"][0]["samples"][0]["draw_metadata_changed"])
            self.assertFalse(r["variants"][1]["samples"][0]["changes"])

    def test_protocol(self):
        doc, result, applied = stdio(
            ("efx_open", dict(path="pak://11_it10_002", name="x", summary=True)),
            ("efx_compare", dict(name="x", container=3, frames=[5], variants=[dict(edits=[ZERO])], repeat=False)),
            ("efx_batch", dict(name="x", container=3, edits=[ZERO, SWAP])))
        self.assertNotIn("repeat", result)
        self.assertEqual(result["path"], doc["path"])
        self.assertEqual(applied["undo_steps"], 1)


if __name__ == "__main__":
    unittest.main()
