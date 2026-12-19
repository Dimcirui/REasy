"""Offline PlayEfx/PlayEmitter and nested diagnostics on the Wilds stock resources."""

from __future__ import annotations

import json
import unittest

from stock import Stock, VERSION
from file_handlers.efx.borrowed import lifted_files
from file_handlers.efx.codec import write_effect
from file_handlers.efx.editor.library import Library
from file_handlers.efx.editor.timeline import _timeline
from file_handlers.efx.playback.rules import playback_rules
from file_handlers.efx.playback.timeline import tracked
from file_handlers.efx.schema import name_hash


class LaunchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = Stock()
        cls.session = cls.stock.session

    def setUp(self):
        self.data = self.stock.load(self.stock.named("11_it05_021_jimen"))
        opened = self.session.documents["x"]
        self.effect = opened.document.effect
        self.lib = Library(self.session._host(opened))
        self.action = self.effect.actions[0].items[0]
        self.path = self.action.extras["resourceHandle"]

    def test_lift_cache(self):
        source = self.lib.effect(self.path)
        self.assertEqual(source.version, VERSION)
        before = write_effect(source)
        back, reads = {}, []
        get = lifted_files(VERSION, lambda path: reads.append(path) or source, back)
        made = get(self.path)
        self.assertIs(made, get(self.path.upper().replace("/", "\\")))
        self.assertEqual(reads, [self.path])
        self.assertEqual(made.version, 5965310)
        self.assertIs(back[id(made)], source)
        self.assertIsNone(lifted_files(VERSION, lambda _: made, {})(self.path))
        timeline = _timeline(self.effect, playback_rules(VERSION), 0, 3, files=self.lib.effect, uvs=self.lib.uvs)
        parent = next(t for t in timeline.tracks if t.index == 1)
        read, children, file = parent.launch.plays[0]
        self.assertTrue(file)
        self.assertIs(read, source)
        self.assertEqual(len(children), 3)
        for child in children:
            self.assertIs(child.container, source.emitters[child.index])
            self.assertEqual(child.source_path, self.path)
            self.assertEqual(child.top_index, 1)
        self.assertEqual(write_effect(self.effect), self.data)
        self.assertEqual(write_effect(source), before)

    def test_missing_and_cycle(self):
        made = _timeline(self.effect, playback_rules(VERSION), 0, 3, files=lambda _: None, uvs=self.lib.uvs)
        root = next(t for t in made.tracks if t.index == 1)
        self.assertIn(("file", self.path), root.launch.files)
        made = _timeline(self.effect, playback_rules(VERSION), 0, 3, files=lambda _: self.effect, uvs=self.lib.uvs)
        self.assertIn(("again", self.path), [problem for t in tracked(made.tracks)
                                            for l in t.launches() for problem in l.files])

    def test_child_metrics(self):
        def play():
            return self.session.simulate("x", 20, only=[1], check_draws=True, include_children=True)["emitters"][0]
        row = play()
        json.dumps(row, allow_nan=False)
        self.assertEqual([r["path"] for r in row["children"]], [f"1/PtLife[0]/{n}" for n in (1, 2, 3)])
        self.assertEqual([r["peak_count"] for r in row["children"]], [1, 1, 5])
        self.assertFalse(row["status"]["launch_problems"])
        for child in row["children"]:
            self.assertEqual(child["source"], self.path)
            self.assertTrue(child["status"]["draw_checked"])
            self.assertIn("age_max", child["samples"][0])
        self.assertNotIn("children", self.session.simulate("x", 2, only=[1])["emitters"][0])
        self.action.extras["resourceHandle"] = "Art/VFX/EffectEditor/absent-preview-test.efx"
        self.assertEqual(play()["status"]["launch_problems"][0]["reason"], "file")

    def test_multiple_instances(self):
        self.stock.load(self.stock.named("11_pl_slinger_025_jimen"))
        row = self.session.simulate("x", 36, only=[14], every=1, include_children=True)["emitters"][0]
        self.assertEqual(len(row["children"]), 3)
        for child in row["children"]:
            self.assertEqual(child["parameter_sources"], {"SkillLv": "file"})
            samples = child["samples"]
            self.assertEqual(len({s["frame"] for s in samples}), len(samples))
            self.assertEqual(child["peak_count"], max(s["count"] for s in samples))
            self.assertEqual(child["peak_count"], 12)

    def test_overridden_defaults(self):
        self.stock.load(self.stock.named("11_em1023_00_010"))
        opened = self.session.documents["x"]
        effect = opened.document.effect
        lib = Library(self.session._host(opened))
        from file_handlers.efx.motion.rules import motion_rules
        timeline = _timeline(effect, playback_rules(VERSION), 0, 1, files=lib.effect, uvs=lib.uvs,
                             resources=lib.resource, motion=motion_rules(VERSION))
        track = next(t for t in timeline.tracks if t.index == 2)
        file, children, _ = track.launch.plays[0]
        self.assertEqual(file.extern_parameters[0].values["value"], 10.)
        params = children[0].parameters
        self.assertEqual(params.origins, {"Length": "parent"})
        self.assertEqual(params.values[name_hash("Length")], 5.)
        self.assertEqual(params.motion.parameters[name_hash("Length")][0], 5.)

    def test_embedded(self):
        self.stock.load(self.stock.named("11_it01_902"))
        row = self.session.simulate("x", 6, only=[9], include_children=True)["emitters"][0]
        self.assertTrue(row["children"])
        self.assertTrue(all(child["source"] is None for child in row["children"]))


if __name__ == "__main__":
    unittest.main()
