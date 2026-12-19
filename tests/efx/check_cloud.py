"""PointCloudEmitter scene data, device packing, emitter state and Stage controls."""
from __future__ import annotations

import json
import unittest
from unittest.mock import patch

import numpy as np

from stock import Stock
from file_handlers.efx.editor.library import Library
from file_handlers.efx.editor.stage import StagePanel
from file_handlers.efx.editor.state import EditorState
from file_handlers.efx.playback.cloud import PointClouds, Points
from tools.efx_mcp.scene import inputs


class CloudTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.session = cls.stock.session

    def load(self, stem="11_cm_grassburn_fire"):
        self.stock.load(self.stock.named(stem))
        return self.session.documents["x"].document.effect

    def test_validation(self):
        with self.assertRaises(ValueError):
            inputs(5965310, {"point_clouds": {"0": []}})
        for invalid in ([], {"-2": []}, {"00": []}, {0: [], "0": []}, {"0": {"-1": []}},
                        {"0": [0, 1, 2]}, {"0": [[1, 2]]}, {"0": [[0, np.inf, 0]]}, {"0": [[0] * 16]}):
            with self.subTest(value=invalid), self.assertRaises(ValueError):
                PointClouds(invalid)

    def test_replay_buffer(self):
        poses = Points({"3": [[1, 2, 3]], "8": [], "10": [[1, 0, 2], [2, 0, 1]], "11": [np.eye(4)]})
        raw = bytearray(48)
        packed = poses.pack(raw)
        for t in (0, 3, 4, 8, 9, 10, 11, 12, 4):
            current, previous = poses.at(t)
            row = packed(t)
            self.assertEqual([row["@points"], row["@previous"]], [len(current) // 64, len(previous) // 64])
            start = row["@cloudOffset"]
            self.assertEqual(raw[start:start + len(current + previous)], current + previous)

    def test_all_stock(self):
        scene = {"point_clouds": {str(i): {"0": [[i, 0, 0]], "3": [[2, 0, 0], [3, 0, 0]], "6": []}
                                  for i in range(5)}, "stable_slots": True}
        seen = 0
        for stem in ("grassburn_fire", "oilburn_fire", "grassburn_smoke", "oilburn_smoke"):
            self.load("11_cm_" + stem)
            for row in self.session.simulate("x", frames=16, check_draws=True, scene=scene)["emitters"]:
                self.assertTrue(row["status"]["draw_checked"], row)
                self.assertFalse(row["status"]["limits"])
                self.assertEqual(row["peak_count"], 9)
                seen += 1
        self.assertEqual(seen, 13)

    def test_select_and_follow(self):
        self.load()
        scene = {"point_clouds": {"3": {"0": [[5, 0, 0]], "2": [[8, 0, 0]], "4": [], "6": [[18, 0, 0]]}}}
        rows = self.session.trace("x", 3, [0, 2, 4, 6], slots=[0], scene=scene)["samples"]
        self.assertEqual([s["count"] for s in rows], [1, 3, 4, 5])
        self.assertEqual([s["particles"][0].get("point_index") for s in rows], [0, 0, None, None])
        self.assertAlmostEqual(rows[3]["particles"][0]["world"][0], rows[2]["particles"][0]["world"][0], 5)
        self.assertAlmostEqual(rows[1]["particles"][0]["world"][0] - rows[0]["particles"][0]["world"][0], 3, 5)
        missing = self.session.trace("x", 5, [0], scene=scene)
        self.assertFalse(missing["samples"][0]["point_list"]["supplied"])
        self.assertEqual(missing["status"]["limits"]["spawns"][0][0], "cloud")
        empty = self.session.trace("x", 5, [0], scene={"point_clouds": {"2": []}})
        self.assertTrue(empty["samples"][0]["point_list"]["supplied"])
        self.assertEqual(empty["samples"][0]["count"], 0)
        self.assertNotIn("spawns", empty["status"]["limits"])

    def test_local_or_world(self):
        effect = self.load()
        item = self.session.item(effect.emitters[4], "PointCloudEmitter")
        points = [[2, 1, 0], [5, 1, 0], [10, 0, 0]]
        owner = [15, 0, 0]
        scene = {"owner": {"0": owner}, "point_clouds": {"0": points}}
        item.fields["usePointListID"] = 0
        for local in (1, 0):
            item.fields["usePointCloudLocal"] = local
            row, = self.session.trace("x", 4, [1], scene=scene, fields=["transform"], limit=6)["samples"]
            self.assertEqual(len(row["particles"]), 6)
            for p in row["particles"]:
                point = points[p["point_index"]]
                self.assertEqual(p["world"], point)
                self.assertEqual(p["record"]["transform"][12:15], point if local else owner)

    def test_stage(self):
        self.load()
        held = self.session.documents["x"]
        state = EditorState(held.document, Library(self.session._host(held)))
        panel = StagePanel(state)
        keys = {"0": [[0, 1, 0]]}
        with patch("file_handlers.efx.editor.stage.QInputDialog.getMultiLineText",
                   side_effect=[(json.dumps(keys), True), ("", True)]) as ask:
            panel._clouds()
            self.assertIn("0, 1, 2, 3, 4", ask.call_args.args[2])
            self.assertEqual(state.point_clouds.values, keys)
            panel._clouds()
            self.assertIsNone(state.point_clouds)
        panel.deleteLater()
        self.assertFalse(held.document.modified)


if __name__ == "__main__":
    unittest.main()
