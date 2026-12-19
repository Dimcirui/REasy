"""Per-file group filters, launch isolation and scene chooser in Wilds."""
from __future__ import annotations

import unittest

from stock import Stock
from check_catalog import stdio
from PySide6.QtCore import Qt
from file_handlers.efx.editor.effect_groups import GroupDialog
from file_handlers.efx.playback.selection import ROOT, choices
from tools.efx_mcp.scene import inputs


class GroupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.session = cls.stock.session

    def load(self, stem):
        self.stock.load(self.stock.named(stem))
        return self.session.groups("x")

    def test_root(self):
        root = self.load("11_em_stab_000")["sources"][ROOT]
        self.assertEqual(root["ungrouped"], [12])
        self.assertFalse(root["unassigned"] or root["conflicts"])
        self.assertEqual([l["type"] for l in root["levels"]], [1, 0])
        rock = next(g for g in root["groups"] if g["name"] == "Rock")
        self.assertGreaterEqual(rock["rows"], 2)
        self.assertEqual(rock["indices"], [1, 3, 7, 8, 9, 10, 13, 14, 42])
        enabled = self.session.trace("x", 1, [0, 1], scene={"groups": "Rock"})
        disabled = self.session.trace("x", 1, [0, 1], scene={"groups": "Water"})
        self.assertTrue(enabled["status"]["group_enabled"])
        self.assertFalse(disabled["status"]["group_enabled"])
        self.assertTrue(all(r["count"] for r in enabled["samples"]))
        self.assertFalse(any(r["count"] for r in disabled["samples"]))
        self.assertNotIn("group_enabled", self.session.trace("x", 1, [0])["status"])

    def test_combined(self):
        self.load("11_em0002_00_500")
        for selection, expected in [("Group_1", range(10, 20)), ("Group_1&&&Water", range(20, 24)),
                                    (["Group_1", "Group_1&&&Water"], range(10, 24)), ([], [])]:
            rows = self.session.simulate("x", 6, scene=dict(groups=selection))["emitters"]
            self.assertEqual([r["index"] for r in rows if r["status"]["group_enabled"]], list(expected))
            self.assertFalse(any(r["peak_count"] for r in rows if r["index"] not in expected))

    def test_linked(self):
        key = "11_em_stab_000"
        report = self.load("11_em0156_00_052")
        self.assertFalse(report["missing"])
        self.assertIn(key, report["sources"])
        self.assertNotIn(key, self.session.groups("x", linked=False)["sources"])
        for sel, ids in [("Water", [12, 17, 18, 20, 22, 23, 24, 25]), ([], [12])]:
            scene = dict(ground=-1.25, groups={key: sel})
            res = self.session.simulate("x", 17, scene=scene, only=[1], check_draws=True, include_children=True)
            parent, = res["emitters"]
            self.assertNotIn("group_enabled", parent["status"])
            external = [c for c in parent["children"] if c["source"]]
            self.assertEqual([r["index"] for r in external if r["status"]["group_enabled"]], ids)
            self.assertFalse(any(r["peak_count"] for r in external if r["index"] not in ids))
            self.assertTrue(any(r["peak_count"] for r in external if r["index"] in ids))
            self.assertTrue(any(r["peak_count"] for r in parent["children"] if not r["source"]))

    def test_chooser(self):
        sources = self.load("11_em_stab_000")["sources"]
        dialog = GroupDialog(None, sources, {})
        self.assertEqual(dialog.selected(), {})
        item = dialog.tree.findItems("Water", Qt.MatchFlag.MatchExactly | Qt.MatchFlag.MatchRecursive)[0]
        dialog.isolate(item, 0)
        self.assertEqual(dialog.selected(), {ROOT: ["Water"]})
        item.setCheckState(0, Qt.CheckState.Unchecked)
        self.assertEqual(dialog.selected(), {ROOT: []})
        dialog.reset()
        self.assertEqual(dialog.selected(), {})
        dialog.deleteLater()

    def test_embedded(self):
        source = "$root#0.0"
        report = self.load("11_pl_slinger_035")
        self.assertIn(source, report["sources"])
        for sel, expected in [("ShinZaku", [0, 1, 2, 3, 6, 7, 8, 9, 10]), ([], [])]:
            scene = dict(groups={source: sel}, stable_slots=True)
            res = self.session.simulate("x", 5, scene=scene, only=[1], include_children=True)
            row, = res["emitters"]
            self.assertTrue(row["peak_count"])
            self.assertNotIn("group_enabled", row["status"])
            self.assertEqual([c["index"] for c in row["children"] if c["status"]["group_enabled"]], expected)
            self.assertTrue(all(c["status"]["group_source"] == source for c in row["children"]))
            self.assertEqual(bool(expected), any(c["peak_count"] for c in row["children"]))

    def test_validation(self):
        report = self.load("11_em0001_00_202")
        self.assertIn(4, report["sources"][ROOT]["conflicts"])
        for sel in ["Bad name", {"ghost": []}, ["", "invalid"], {ROOT: 1}, None]:
            with self.assertRaises(ValueError):
                self.session.simulate("x", 1, scene={"groups": sel})
        self.assertEqual(choices(["Rock", "Rock"]), {ROOT: ["Rock"]})
        with self.assertRaises(ValueError):
            inputs(5965310, dict(groups=[]))

    def test_protocol(self):
        _, report, trace = stdio(
            ("efx_open", dict(name="x", path="pak://11_em_stab_000", summary=True)),
            ("efx_groups", dict(name="x")),
            ("efx_trace", dict(name="x", container=1, frames=[0], scene={"groups": "Water"})))
        self.assertEqual(report["sources"][ROOT]["ungrouped"], [12])
        self.assertEqual(trace["samples"][0]["count"], 0)
        self.assertFalse(trace["status"]["group_enabled"])


if __name__ == "__main__":
    unittest.main()
