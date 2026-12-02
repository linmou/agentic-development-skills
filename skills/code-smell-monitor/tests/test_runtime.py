#!/usr/bin/env python3
"""Offline regression tests for code-smell-monitor process and coverage semantics."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "code_smell_monitor.py"
spec = importlib.util.spec_from_file_location("code_smell_monitor", SCRIPT)
monitor = importlib.util.module_from_spec(spec)
spec.loader.exec_module(monitor)


class MonitorRuntimeTests(unittest.TestCase):
    def test_missing_executable_is_reported(self):
        result = monitor.run_command(["__nonexistent_code_smell_tool__"], Path.cwd())
        self.assertEqual(result["exit_code"], 127)
        self.assertIn("No such file", result["stderr"])

    def test_timeout_bytes_are_decoded(self):
        error = subprocess.TimeoutExpired(["fake"], 1, output=b"partial \\xff", stderr=b"failed \\xff")
        with mock.patch.object(monitor.subprocess, "run", side_effect=error):
            result = monitor.run_command(["fake"], Path.cwd(), timeout=1)
        self.assertEqual(result["exit_code"], 124)
        self.assertIsInstance(result["stdout"], str)
        self.assertIsInstance(result["stderr"], str)
        self.assertTrue(result["timed_out"])

    def test_findings_are_not_execution_errors(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "ruff.json").write_text('[{"code":"F401"}]')
            self.assertEqual(monitor.detector_status(
                {"name": "ruff", "exit_code": 1, "timed_out": False}, root), "findings")
            self.assertEqual(monitor.detector_status(
                {"name": "ruff", "exit_code": 127, "timed_out": False}, root), "unavailable")
            self.assertEqual(monitor.detector_status(
                {"name": "ruff", "exit_code": 124, "timed_out": True}, root), "timed_out")
            (root / "ruff.json").write_text("not-json")
            self.assertEqual(monitor.detector_status(
                {"name": "ruff", "exit_code": 1, "timed_out": False}, root), "failed")

    def test_partial_coverage_is_not_success(self):
        results = [{"name": "ruff", "status": "clean"},
                   {"name": "radon_cc", "status": "unavailable"}]
        coverage = monitor.coverage_status(results)
        self.assertFalse(coverage["complete"])
        self.assertEqual(coverage["categories"]["complexity"], "partial")

    def test_outside_scope_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder) / "repo"
            repo.mkdir()
            (repo / "ok.py").write_text("print('hi')")
            outside = Path(folder) / "outside.py"
            outside.write_text("print('hi')")
            with mock.patch.object(sys, "argv", ["monitor", "--repo", str(repo),
                                                "--scope", str(outside), "--install", "never"]):
                self.assertEqual(monitor.main(), 2)

    def test_universal_baseline_for_go_and_rust_stacks(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            repo = root / "go-svc"
            (repo / "internal").mkdir(parents=True)
            (repo / "go.mod").write_text("module example.com/svc\n\ngo 1.22\n")
            (repo / "internal/handler.go").write_text("package internal\nfunc Handle() {}\n")
            files = monitor.repo_files(repo, [repo / "internal"])
            stack = monitor.detect_stack(repo, files)
            self.assertEqual(stack, {"python": False, "javascript": False, "typescript": False, "go": True})

            csv_sample = (
                '18,4,95,2,20,"Handle@1-20@internal/handler.go","internal/handler.go","Handle","Handle(w, r)",1,20\n'
                '90,22,450,7,120,"Mega@22-141@internal/handler.go","internal/handler.go","Mega","Mega(a,b,c,d,e,f,g)",22,141\n'
            )
            parsed = monitor.parse_lizard_csv(csv_sample)
            self.assertEqual(parsed["functions"][0]["name"], "Mega")
            self.assertEqual(len(parsed["warnings"]), 1)

            bin_dir = root / "bin"
            bin_dir.mkdir()
            (bin_dir / "lizard").write_text(f"#!/bin/sh\nprintf '%s' '{csv_sample}'\nexit 1\n")
            (bin_dir / "jscpd").write_text(
                "#!/bin/sh\n"
                "out=''\n"
                "while [ $# -gt 0 ]; do\n"
                "  if [ \"$1\" = \"--output\" ]; then out=\"$2\"; shift 2; else shift; fi\n"
                "done\n"
                "mkdir -p \"$out\"\n"
                "printf '{\"duplicates\":[{\"lines\":18}]}' > \"$out/jscpd-report.json\"\n"
                "exit 0\n"
            )
            (bin_dir / "gitleaks").write_text("#!/bin/sh\nexit 0\n")
            for tool in ("lizard", "jscpd", "gitleaks"):
                (bin_dir / tool).chmod(0o755)

            out_dir = root / "report"
            env_path = f"{bin_dir}:{os.environ.get('PATH', '')}"
            with mock.patch.dict(os.environ, {"PATH": env_path}), \
                 mock.patch.object(sys, "argv", ["monitor", "--repo", str(repo), "--scope", "internal",
                                                 "--install", "never", "--out", str(out_dir)]), \
                 mock.patch("builtins.print"):
                self.assertEqual(monitor.main(), 0)
            summary = json.loads((out_dir / "summary.json").read_text())
            self.assertTrue(summary["coverage"]["complete"], summary["coverage"])
            self.assertEqual(summary["coverage"]["categories"],
                             {"complexity": "covered", "duplication": "covered", "security": "covered"})
            self.assertEqual(summary["headlines"]["lizard_warnings"], 1)
            self.assertEqual(summary["headlines"]["jscpd_clones"], 1)
            statuses = {item["name"]: item["status"] for item in summary["results"]}
            self.assertEqual(statuses, {"lizard": "findings", "jscpd": "findings", "gitleaks": "clean"})

            out_arch = root / "report-arch"
            with mock.patch.dict(os.environ, {"PATH": str(bin_dir)}), \
                 mock.patch.object(sys, "argv", ["monitor", "--repo", str(repo), "--scope", "internal",
                                                 "--architecture", "--install", "never", "--out", str(out_arch)]), \
                 mock.patch("builtins.print"):
                self.assertEqual(monitor.main(), 0)
            arch_summary = json.loads((out_arch / "summary.json").read_text())
            self.assertEqual(arch_summary["architecture"]["status"], "unavailable")
            self.assertFalse(arch_summary["coverage"]["complete"])


if __name__ == "__main__":
    unittest.main()
