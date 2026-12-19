"""Search, validate and save a copy of a shipped Wilds effect. Also exercises the MCP stdio entry point."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from stock import VERSION
from tools.efx_mcp.session import AgentError, Session


def stdio(*calls):
    server = Path(__file__).resolve().parents[2] / "tools/efx_mcp/server.py"
    lines = [dict(method="tools/call", params=dict(name=name, arguments=args)) for name, args in calls]
    data = "".join(json.dumps(dict(jsonrpc="2.0", id=i, **line)) + "\n" for i, line in enumerate(lines))
    proc = subprocess.run([sys.executable, "-B", "-X", "utf8", str(server)], input=data, capture_output=True,
                          encoding="utf8", timeout=120, check=True)
    answers = [json.loads(line) for line in proc.stdout.splitlines()]
    if [a["id"] for a in answers] != list(range(len(lines))) or any(a["result"].get("isError") for a in answers):
        raise AssertionError(proc.stderr or str(answers)[:500])
    return [json.loads(a["result"]["content"][0]["text"]) for a in answers]


class CatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.session = Session()

    def test_page(self):
        params = dict(contains="11_IT10_002.", items=["FlowMap", "UVSequence"], version=VERSION,
                      where={"FlowMap.texture": {"contains": "/FLOWMAP/"}}, select=["FlowMap.strength.s"], limit=1)
        a = self.session.find_examples(**params)
        self.assertEqual((a["matches"], a["files"], a["searched"], a["next_offset"]), (2, 1, 1, 1))
        b = self.session.find_examples(**params, offset=a["next_offset"])
        self.assertEqual(b["missing_fields"], {})
        self.assertIsNone(b["next_offset"])
        row = b["examples"][0]
        self.assertEqual(row["container"], 3)
        held = self.session.open(row["path"], "p", summary=True)
        self.assertEqual(held["path"], row["path"])
        fields = self.session.get("p", "emitters", 3, "FlowMap")["fields"]
        self.assertEqual(row["values"]["FlowMap.strength.s"], fields["strength.s"])
        self.assertEqual(self.session.find_examples(**params, exclude=["RgbWater"])["matches"], 1)

    def test_copy(self):
        self.session.open("pak://11_it10_002", "local", summary=True)
        with self.assertRaises(AgentError):
            self.session.save("local")
        original = self.session._doc("local").document.write()
        self.session.set("local", "emitters", 3, "FlowMap", {"strength.s": 1.234})
        with self.assertRaises(AgentError):
            self.session.open("pak://11_it10_002", "local")
        self.assertTrue(self.session.validate("local")["roundtrip"])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / f"测试.efx.{VERSION}"
            with self.assertRaises(AgentError):
                self.session.save("local", str(path) + "0")
            self.session.save("local", str(path))
            self.assertFalse(self.session.validate("local")["modified"])
            self.assertNotEqual(original, path.read_bytes())
            self.session.undo("local")
            self.session.save("local")
            self.assertEqual(original, path.read_bytes())
        self.session.close("local")
        self.session.open("pak://11_it10_002.efx", "original")
        self.assertEqual(original, self.session._doc("original").document.write())

    def test_root_filters(self):
        path = "FluidParticleEmitterTarget.userDataPath"
        filters = dict(contains="11_em0158_00_711")
        roots = self.session.find_examples(**filters, kind="roots", select=[path])
        root, = roots["examples"]
        self.assertTrue(root["root"])
        self.assertEqual((root["kind"], root["container"]), ("emitters", 0))
        args = filters | {"items": ["FluidParticleEmitter"],
                          "where": {"root." + path: {"contains": "11_EM0158_2dfluid"}}}
        source, = self.session.find_examples(**args)["examples"]
        self.assertEqual(source["container"], 5)
        self.assertEqual(source["values"]["root." + path], root["values"][path])
        self.assertFalse(self.session.find_examples(**filters, items=["FluidParticleEmitterTarget"])["matches"])
        self.assertFalse(self.session.find_examples(**filters, exclude=["root.FluidParticleEmitterTarget"])["matches"])

    def test_warnings(self):
        self.session.open("pak://11_em0157_00_100", "odd")
        report = self.session.validate("odd")
        self.assertTrue(report["valid"])
        self.assertTrue(any(p.get("container") == 3 and p.get("type") == "TypeMeshClip"
                            and p["level"] == "warning" for p in report["issues"]))
        with self.assertRaises(AgentError):
            self.session.get("odd", "emitters", 3, "TypeMeshClip#-1")

    def test_protocol(self):
        found, doc, checked, sim = stdio(
            ("efx_find_examples", dict(contains="11_it10_002.", items=["FlowMap"])),
            ("efx_open", dict(path="pak://11_it10_002", name="x", summary=True)),
            ("efx_validate", dict(name="x")),
            ("efx_simulate", dict(name="x", frames=5, only=[3], check_draws=True)))
        self.assertEqual(found["examples"][0]["path"], doc["path"])
        self.assertTrue(checked["valid"])
        self.assertTrue(sim["emitters"][0]["status"]["draw_checked"])


if __name__ == "__main__":
    unittest.main()
