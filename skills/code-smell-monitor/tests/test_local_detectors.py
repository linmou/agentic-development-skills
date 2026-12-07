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
                                                       "categories": ["data_access"], "advisory": False, "findings": 1,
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

    def test_sarif_stdout_and_file_ingestion_codeflows_and_scope_paths(self):
        sarif_emitter = self.manifest_dir / "sarif_rule.py"
        sarif_emitter.write_text(
            "import json, sys\n"
            "from pathlib import Path\n"
            "mode = sys.argv[1]\n"
            "out_arg = sys.argv[2]\n"
            "paths = sys.argv[3:]\n"
            "results = []\n"
            "for rel in paths:\n"
            "    target = Path(rel)\n"
            "    files = sorted(p for p in target.rglob('*') if p.is_file()) if target.is_dir() else [target]\n"
            "    for f in files:\n"
            "        for idx, line in enumerate(f.read_text().splitlines(), 1):\n"
            "            if 'db.Query(' in line and 'for ' in f.read_text():\n"
            "                results.append({\n"
            "                    'ruleId': 'go-n-plus-one',\n"
            "                    'level': 'warning',\n"
            "                    'message': {'text': 'DB query inside loop'},\n"
            "                    'locations': [{'physicalLocation': {\n"
            "                        'artifactLocation': {'uri': 'file://' + str(f.resolve())},\n"
            "                        'region': {'startLine': idx, 'startColumn': 5}\n"
            "                    }}],\n"
            "                    'codeFlows': [{'threadFlows': [{'locations': [\n"
            "                        {'location': {'physicalLocation': {'artifactLocation': {'uri': f.as_posix()}, 'region': {'startLine': 1}},\n"
            "                                      'message': {'text': 'loop entry'}}},\n"
            "                        {'location': {'physicalLocation': {'artifactLocation': {'uri': f.as_posix()}, 'region': {'startLine': idx}},\n"
            "                                      'message': {'text': 'query call'}}}\n"
            "                    ]}]}]\n"
            "                })\n"
            "results.append({'ruleId': 'ignored-pass', 'kind': 'pass', 'message': {'text': 'ok'}})\n"
            "results.append({'ruleId': 'suppressed-rule', 'level': 'warning', 'suppressions': [{'kind': 'inSource'}],\n"
            "                'message': {'text': 'suppressed'}})\n"
            "invocations = [{'executionSuccessful': mode != 'exec-error',\n"
            "                'toolExecutionNotifications': (\n"
            "                    [{'level': 'error', 'message': {'text': 'invalid rule yaml'}}] if mode == 'exec-error'\n"
            "                    else [{'level': 'warning', 'message': {'text': 'skipped syntax error'},\n"
            "                           'locations': [{'physicalLocation': {'artifactLocation': {'uri': 'bad.go'}}}]}] if mode == 'partial'\n"
            "                    else [])}]\n"
            "doc = {'version': '2.1.0', 'runs': [{'tool': {'driver': {'name': 'ast-grep'}}, 'invocations': invocations,\n"
            "                                     'results': [] if mode == 'exec-error' else results}]}\n"
            "if out_arg != '-':\n"
            "    Path(out_arg).write_text(json.dumps(doc))\n"
            "else:\n"
            "    print(json.dumps(doc))\n"
        )
        (self.repo / "pkg/a").mkdir(parents=True)
        (self.repo / "pkg/b").mkdir(parents=True)
        (self.repo / "pkg/a/bad.go").write_text("for _, id := range ids {\n    db.Query(id)\n}\n")
        (self.repo / "pkg/b/good.go").write_text("db.QueryBatch(ids)\n")
        stdout_det = {"id": "sg-stdout", "categories": ["data_access"], "format": "sarif",
                      "command": [sys.executable, "{manifest_dir}/sarif_rule.py", "ok", "-", "{scope_paths}"]}
        file_det = {"id": "golangci", "categories": ["static_safety"], "format": "sarif", "evidence_label": "configured",
                    "command": [sys.executable, "{manifest_dir}/sarif_rule.py", "ok", "{out}", "{scope_paths}"]}
        partial_det = {"id": "sg-partial", "categories": ["data_access"], "format": "sarif",
                       "command": [sys.executable, "{manifest_dir}/sarif_rule.py", "partial", "-", "{scope_paths}"]}
        err_det = {"id": "sg-err", "categories": ["data_access"], "format": "sarif",
                   "command": [sys.executable, "{manifest_dir}/sarif_rule.py", "exec-error", "-", "{scope_paths}"]}
        raw = self.root / "raw_sarif"
        items = local.run(self.manifest(stdout_det, file_det, partial_det, err_det), self.repo, ["pkg/a", "pkg/b"], raw)
        by_name = {item["name"]: item for item in items}
        self.assertEqual(by_name["local:sg-stdout"]["status"], "findings")
        finding = by_name["local:sg-stdout"]["result"]["findings"][0]
        self.assertEqual((finding["rule_id"], finding["file"], finding["line"], finding["evidence_label"]),
                         ("go-n-plus-one", "pkg/a/bad.go", 2, "static_risk"))
        self.assertEqual(len(finding["code_flows"][0]), 2)
        self.assertTrue((raw / "local_sg-stdout.sarif.json").is_file())
        self.assertEqual(by_name["local:golangci"]["status"], "findings")
        self.assertEqual(by_name["local:golangci"]["result"]["findings"][0]["evidence_label"], "configured")
        clean_only = local.run(self.manifest(stdout_det), self.repo, ["pkg/b"], raw)[0]
        self.assertEqual(clean_only["status"], "clean")
        self.assertEqual(by_name["local:sg-partial"]["status"], "partial")
        self.assertEqual(by_name["local:sg-err"]["status"], "failed")
        with_fixtures = {**stdout_det, "fixtures": {"positive": ["repo/pkg/a"], "negative": ["repo/pkg/b"]}}
        fix_report = local.check_fixtures(self.manifest(with_fixtures), self.root)
        self.assertTrue(fix_report["valid"], fix_report)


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
                "command": ["node", "{scripts}/data_access.cjs", "--repo", "{repo}", "--scope-file", "{scope_file}",
                            "--out", "{out}", "--query-apis", str(fixtures / "positive" / "query-apis.json")]}]}))
            positive = local.run(manifest, fixtures / "positive", ["src"], Path(folder) / "raw")[0]
            negative = local.run(manifest, fixtures / "negative", ["src"], Path(folder) / "raw")[0]
            report = local.check_fixtures(manifest, Path(folder))
        self.assertEqual(positive["status"], "findings", positive["stderr"])
        self.assertEqual(negative["status"], "clean", negative["stderr"])
        self.assertEqual(report, {"valid": True, "checks": [], "errors": []})


if __name__ == "__main__":
    unittest.main()
