#!/usr/bin/env python3
"""Offline tests for child-skill local detectors: manifest validation, coverage semantics, runner integration, fixtures."""
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def load(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


local = load("local_detectors")
monitor = load("code_smell_monitor")

# Flags files containing "select('*')" without ".limit(" — a toy unbounded-read detector.
DETECTOR = r'''
import json, sys
from pathlib import Path
args = dict(zip(sys.argv[1::2], sys.argv[2::2]))
mode = args.get("--mode", "ok")
if mode == "crash":
    sys.exit(3)
repo = Path(args["--repo"])
findings = []
for rel in Path(args["--scope-file"]).read_text().split():
    path = repo / rel
    files = [p for p in path.rglob("*") if p.is_file()] if path.is_dir() else [path]
    for file in files:
        for number, line in enumerate(file.read_text().splitlines(), 1):
            if "select('*')" in line and ".limit(" not in line:
                findings.append({"type": "unbounded_read", "file": str(file.relative_to(repo)), "line": number,
                                 "evidence_label": "static_risk", "message": "select without bound"})
status = "partial" if mode == "partial" else "covered"
Path(args["--out"]).write_text(json.dumps({"status": status, "findings": findings, "omissions": []}))
sys.exit(1 if findings else 0)
'''


def detector(id_="unbounded", mode="ok", command=None):
    return {"id": id_, "categories": ["data_access"],
            "command": command or [sys.executable, "{manifest_dir}/detector.py", "--repo", "{repo}", "--scope-file",
                                   "{scope_file}", "--out", "{out}", "--mode", mode]}


class LocalDetectorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        (self.repo / "src").mkdir(parents=True)
        (self.repo / "src/page.py").write_text("rows = db.table('users').select('*')\n")
        (self.repo / "src/ok.py").write_text("rows = db.table('users').select('*').limit(20)\n")
        self.manifest_dir = self.root / "child/detectors"
        self.manifest_dir.mkdir(parents=True)
        (self.manifest_dir / "detector.py").write_text(DETECTOR)

    def tearDown(self):
        self.tmp.cleanup()

    def manifest(self, *detectors, name="root.json"):
        path = self.manifest_dir / name
        path.write_text(json.dumps({"schema": "csm-detectors/1", "detectors": list(detectors)}))
        return path

    def test_manifest_validation(self):
        for bad in ({"schema": "x", "detectors": []},
                    {"schema": "csm-detectors/1", "detectors": [detector(), detector()]},
                    {"schema": "csm-detectors/1", "detectors": [{"id": "a", "command": "node x", "categories": ["c"]}]},
                    {"schema": "csm-detectors/1", "detectors": [{"id": "a", "command": ["node"], "categories": []}]}):
            path = self.root / "bad.json"
            path.write_text(json.dumps(bad))
            with self.assertRaises(ValueError):
                local.load_manifest(path)
        (self.root / "broken.json").write_text("{")
        with self.assertRaises(ValueError):
            local.load_manifest(self.root / "broken.json")

    def test_statuses_follow_shared_coverage_semantics(self):
        raw = self.root / "raw"
        results = local.run(self.manifest(detector("good"), detector("partial", "partial"), detector("crash", "crash"),
                                          detector("missing", command=["__no_such_detector__"])),
                            self.repo, ["src"], raw)
        statuses = {item["name"]: item["status"] for item in results}
        self.assertEqual(statuses, {"local:good": "findings", "local:partial": "partial",
                                    "local:crash": "failed", "local:missing": "unavailable"})
        self.assertEqual(json.loads((raw / "local_good.json").read_text())["findings"][0]["file"], "src/page.py")
        self.assertTrue((raw / "local_crash.log").is_file())
        clean = local.run(self.manifest(detector("clean")), self.repo, ["src/ok.py"], raw)[0]
        self.assertEqual(clean["status"], "clean")
        coverage = monitor.coverage_status([{"name": "x", "status": "clean", "categories": ["data_access"]},
                                            {"name": "y", "status": "unavailable", "categories": ["data_access"]}])
        self.assertEqual(coverage["categories"]["data_access"], "partial")
        self.assertFalse(coverage["complete"])

    def run_monitor(self, *extra):
        out = self.root / "out"
        argv = ["monitor", "--repo", str(self.repo), "--scope", "src", "--install", "never", "--out", str(out), *extra]
        with mock.patch.object(sys, "argv", argv), mock.patch("builtins.print"):
            code = monitor.main()
        summary = json.loads((out / "summary.json").read_text()) if (out / "summary.json").is_file() else None
        return code, summary, out

    def test_runner_reports_local_detectors_and_child_skill(self):
        code, summary, out = self.run_monitor("--local-detectors", str(self.manifest(detector())),
                                              "--child-skill", ".agents/skills/repo-code-smell-monitor")
        self.assertEqual(code, 0)
        self.assertEqual(summary["child_skill"], ".agents/skills/repo-code-smell-monitor")
        self.assertEqual(summary["local_detectors"], [{"name": "local:unbounded", "status": "findings",
                                                       "categories": ["data_access"], "findings": 1,
                                                       "raw": "raw/local_unbounded.json"}])
        self.assertEqual(summary["coverage"]["categories"]["data_access"], "covered")
        self.assertIn("unbounded_read", (out / "code_smell_report.md").read_text())

    def test_runner_failing_local_detector_is_incomplete_not_clean(self):
        _, summary, _ = self.run_monitor("--local-detectors", str(self.manifest(detector(mode="crash"))))
        self.assertEqual(summary["coverage"]["categories"]["data_access"], "failed")
        self.assertFalse(summary["coverage"]["complete"])

    def test_runner_rejects_invalid_manifest_as_request_error(self):
        bad = self.root / "bad.json"
        bad.write_text("{}")
        with mock.patch("builtins.print"):
            code, summary, _ = self.run_monitor("--local-detectors", str(bad))
        self.assertEqual(code, 2)
        self.assertIsNone(summary)

    def test_without_local_detectors_summary_is_unchanged(self):
        _, summary, _ = self.run_monitor()
        self.assertIsNone(summary["local_detectors"])
        self.assertIsNone(summary["child_skill"])
        self.assertNotIn("data_access", summary["coverage"]["categories"])

    def test_fixture_check_requires_positive_and_negative_behaviour(self):
        fixtures = self.root / "fixtures"
        (fixtures / "positive").mkdir(parents=True)
        (fixtures / "negative").mkdir()
        (fixtures / "positive/a.py").write_text("db.table('t').select('*')\n")
        (fixtures / "negative/a.py").write_text("db.table('t').select('*').limit(5)\n")
        good = dict(detector(), fixtures={"positive": ["fixtures/positive"], "negative": ["fixtures/negative"]})
        report = local.check_fixtures(self.manifest(good), self.root)
        self.assertTrue(report["valid"], report)
        self.assertEqual(len(report["checks"]), 2)
        swapped = dict(detector(), fixtures={"positive": ["fixtures/negative"], "negative": ["fixtures/positive"]})
        report = local.check_fixtures(self.manifest(swapped), self.root)
        self.assertFalse(report["valid"])
        self.assertEqual(len(report["errors"]), 2)
        missing = dict(detector(), fixtures={"positive": ["fixtures/positive"]})
        self.assertFalse(local.check_fixtures(self.manifest(missing), self.root)["valid"])


def typescript_available():
    if not shutil.which("node"):
        return False
    return subprocess.run(["node", "-e", "require('typescript')"], capture_output=True).returncode == 0


@unittest.skipUnless(typescript_available(), "node with the typescript package is required")
class SharedDataAccessDetectorTests(unittest.TestCase):
    def test_shared_detector_runs_through_local_detector_manifest(self):
        fixtures = Path(__file__).resolve().parent / "fixtures" / "data_access"
        with tempfile.TemporaryDirectory() as folder:
            manifest = Path(folder) / "web.json"
            manifest.write_text(json.dumps({"schema": "csm-detectors/1", "detectors": [{
                "id": "data-access", "shared": True, "categories": ["data_access"],
                "command": ["node", "{upstream}/data_access.cjs", "--repo", "{repo}", "--scope-file", "{scope_file}",
                            "--out", "{out}", "--query-apis", str(fixtures / "positive" / "query-apis.json")]}]}))
            positive = local.run(manifest, fixtures / "positive", ["src"], Path(folder) / "raw")[0]
            negative = local.run(manifest, fixtures / "negative", ["src"], Path(folder) / "raw")[0]
            report = local.check_fixtures(manifest, Path(folder))
        self.assertEqual(positive["status"], "findings", positive["stderr"])
        self.assertEqual(negative["status"], "clean", negative["stderr"])
        self.assertEqual(report, {"valid": True, "checks": [], "errors": []})


if __name__ == "__main__":
    unittest.main()
