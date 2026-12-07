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

    def test_go_scope_without_catalog_tools_is_incomplete_not_clean(self):
        """The runner hard-codes no baseline for other stacks: without a child's catalog tools a Go scope only gets
        the repository-wide secret scan, so coverage is incomplete rather than a false clean result."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            repo = root / "go-svc"
            (repo / "internal").mkdir(parents=True)
            (repo / "go.mod").write_text("module example.com/svc\n\ngo 1.22\n")
            (repo / "internal/handler.go").write_text("package internal\nfunc Handle() {}\n")
            files = monitor.repo_files(repo, [repo / "internal"])
            stack = monitor.detect_stack(repo, files)
            self.assertEqual(stack, {"python": False, "javascript": False, "typescript": False, "go": True})
            self.assertFalse(hasattr(monitor, "run_universal_baseline_checks"))
            bin_dir = root / "bin"
            bin_dir.mkdir()
            (bin_dir / "gitleaks").write_text("#!/bin/sh\nexit 0\n")
            (bin_dir / "gitleaks").chmod(0o755)
            out_dir = root / "report"
            with mock.patch.dict(os.environ, {"PATH": f"{bin_dir}:{os.environ.get('PATH', '')}"}), \
                 mock.patch.object(sys, "argv", ["monitor", "--repo", str(repo), "--scope", "internal",
                                                 "--install", "never", "--out", str(out_dir)]), \
                 mock.patch("builtins.print"):
                self.assertEqual(monitor.main(), 0)
            summary = json.loads((out_dir / "summary.json").read_text())
            self.assertEqual({item["name"] for item in summary["results"]}, {"gitleaks"})
            self.assertEqual(summary["coverage"]["categories"], {"security": "covered"})

    def test_js_suite_is_skipped_for_a_scope_without_js_files(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder) / "web"
            (repo / "supabase/migrations").mkdir(parents=True)
            (repo / "package.json").write_text("{}")
            (repo / "supabase/migrations/001.sql").write_text("select 1;\n")
            out_dir = Path(folder) / "report"
            with mock.patch.dict(os.environ, {"PATH": str(Path(folder))}), \
                 mock.patch.object(sys, "argv", ["monitor", "--repo", str(repo), "--scope", "supabase",
                                                 "--install", "never", "--out", str(out_dir)]), \
                 mock.patch("builtins.print"):
                self.assertEqual(monitor.main(), 0)
            names = {item["name"] for item in json.loads((out_dir / "summary.json").read_text())["results"]}
            self.assertFalse(names & {"eslint", "jscpd", "knip_dead_code", "depcheck"}, names)

    def test_child_runner_finds_tools_in_its_own_tools_folder_without_local_detectors(self):
        """A scope command without --local-detectors must still see tools the child installed (e.g. gitleaks)."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            child = root / "child"
            (child / "scripts").mkdir(parents=True)
            for script in SCRIPT.parent.glob("*.py"):
                (child / "scripts" / script.name).write_text(script.read_text())
            gitleaks = child / ".tools/go/bin/gitleaks"
            gitleaks.parent.mkdir(parents=True)
            gitleaks.write_text("#!/bin/sh\nexit 0\n")
            gitleaks.chmod(0o755)
            repo = root / "svc"
            (repo / "internal").mkdir(parents=True)
            (repo / "go.mod").write_text("module example.com/svc\n")
            (repo / "internal/handler.go").write_text("package internal\n")
            out_dir = root / "report"
            env = dict(os.environ, PATH="/usr/bin:/bin", PYTHONDONTWRITEBYTECODE="1")
            done = subprocess.run([sys.executable, str(child / "scripts/code_smell_monitor.py"), "--repo", str(repo),
                                   "--scope", "internal", "--install", "never", "--out", str(out_dir)],
                                  capture_output=True, text=True, env=env)
            self.assertEqual(done.returncode, 0, done.stderr)
            results = {item["name"]: item["status"] for item in json.loads((out_dir / "summary.json").read_text())["results"]}
            self.assertEqual(results.get("gitleaks"), "clean", results)


if __name__ == "__main__":
    unittest.main()
