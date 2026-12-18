#!/usr/bin/env python3
"""Offline regression tests for python_brittle_parsing.py and code_smell_monitor.py structured_parsing integration."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


py_bp = load("python_brittle_parsing")
monitor = load("code_smell_monitor")


class PythonBrittleParsingTests(unittest.TestCase):
    def run_fixture(self, files: dict[str, str], scope: list[str] | None = None) -> dict:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for rel, content in files.items():
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding="utf-8")
            return py_bp.analyze(root, scope or ["."])

    def test_positive_nested_delimiters_sql_json_and_source_assertions(self) -> None:
        result = self.run_fixture({
            "tests/test_drift.py": (
                "import re\n"
                "from pathlib import Path\n"
                "src = Path('api/index.ts').read_text()\n"
                "body = re.search(r'function handle[\\s\\S]*?\\}', src)\n"
                "sql = Path('migrations/001.sql').read_text()\n"
                "stmts = sql.split(';')\n"
                "cfg = Path('settings.json').read_text()\n"
                "prompt = re.search(r'\"prompt\":\\s*\"([^\"]*)\"', cfg)\n"
                "stripped = re.sub(r'//.*', '', src)\n"
                "chunk = src[src.find('MARKER'):]\n"
                "val = re.search(r'temperature:\\s*(\\d+)', chunk)\n"
                "section = src[src.find('def a'):src.find('def b')]\n"
                "assert 'secret' not in section\n"
            ),
        })
        self.assertEqual(result["status"], "covered")
        patterns = {f["pattern"] for f in result["findings"]}
        self.assertIn("nested_delimiter_mismatch", patterns)
        self.assertIn("escaped_or_commented_token_mismatch", patterns)
        self.assertIn("unbounded_scope_extraction", patterns)
        self.assertIn("false_pass_source_assertion", patterns)
        for finding in result["findings"]:
            self.assertEqual(finding["classification"], "suspected_mismatch")
            self.assertTrue(finding["recommended_remediation"]["preferred"])
            self.assertTrue(finding["recommended_remediation"]["parser_alternative"])

    def test_positive_markup_and_markdown(self) -> None:
        result = self.run_fixture({
            "scripts/scrape.py": (
                "import re\n"
                "from pathlib import Path\n"
                "html = Path('page.html').read_text()\n"
                "divs = re.findall(r'<div[^>]*>[\\s\\S]*?</div>', html)\n"
                "md = Path('README.md').read_text()\n"
                "blocks = re.findall(r'```[\\s\\S]*?```', md)\n"
            ),
        })
        self.assertEqual(result["status"], "covered")
        markup = [f for f in result["findings"] if f["pattern"] == "markup_grammar_mismatch"]
        self.assertEqual(len(markup), 2)
        self.assertEqual(sorted(f["input_format"] for f in markup), ["markdown", "markup"])

    def test_negative_fixed_format_tokenization_and_json_loads(self) -> None:
        result = self.run_fixture({
            "src/valid.py": (
                "import json\n"
                "import re\n"
                "from pathlib import Path\n"
                "UUID_RE = re.compile(r'^[0-9a-f-]{36}$')\n"
                "DATE_RE = re.compile(r'^\\d{4}-\\d{2}-\\d{2}$')\n"
                "def check(s: str) -> bool:\n"
                "    return bool(UUID_RE.match(s) or DATE_RE.match(s))\n"
                "def words(text: str) -> list[str]:\n"
                "    return re.split(r'\\s+', text.strip())\n"
                "def load_cfg() -> dict:\n"
                "    data = json.loads(Path('config.json').read_text())\n"
                "    assert re.match(r'^[a-z0-9_-]+$', data['name'])\n"
                "    return data\n"
                "def parse_cli_and_url(arg: str, url: str) -> tuple:\n"
                "    return (re.search(r'--config=.*', arg), re.sub(r'^https?://', '', url))\n"
            ),
        })
        self.assertEqual(result["status"], "covered")
        self.assertEqual(result["findings"], [])

    def test_syntax_error_reports_partial_and_never_executes_code(self) -> None:
        result = self.run_fixture({
            "src/broken.py": "raise RuntimeError('MUST NOT RUN')\ndef bad(:\n",
        })
        self.assertEqual(result["status"], "partial")
        self.assertEqual(len(result["omissions"]["parse_errors"]), 1)

    def test_scope_restricts_analyzed_files(self) -> None:
        result = self.run_fixture({
            "ci/check.py": (
                "from pathlib import Path\n"
                "sql = Path('001.sql').read_text()\n"
                "parts = sql.split(';')\n"
            ),
            "src/other.py": (
                "import re\n"
                "from pathlib import Path\n"
                "s = Path('a.ts').read_text()\n"
                "m = re.search(r'function f[\\s\\S]*?\\}', s)\n"
            ),
        }, scope=["ci/check.py"])
        self.assertEqual(result["scanned_files"], 1)
        self.assertEqual(len(result["findings"]), 1)
        self.assertEqual(result["findings"][0]["location"]["file"], "ci/check.py")


class MonitorStructuredParsingIntegrationTests(unittest.TestCase):
    def test_detector_status_and_coverage_semantics(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            raw = Path(folder)
            (raw / "brittle_parsing.json").write_text(json.dumps({
                "status": "covered",
                "findings": [{"id": "bp-1", "pattern": "nested_delimiter_mismatch"}],
            }))
            self.assertEqual(monitor.detector_status(
                {"name": "brittle_parsing", "exit_code": 0, "timed_out": False}, raw), "findings")
            (raw / "brittle_parsing.json").write_text(json.dumps({"status": "covered", "findings": []}))
            self.assertEqual(monitor.detector_status(
                {"name": "brittle_parsing", "exit_code": 0, "timed_out": False}, raw), "clean")
            (raw / "brittle_parsing.json").write_text(json.dumps({"status": "partial", "findings": []}))
            self.assertEqual(monitor.detector_status(
                {"name": "brittle_parsing", "exit_code": 0, "timed_out": False}, raw), "partial")
            self.assertEqual(monitor.detector_status(
                {"name": "brittle_parsing", "exit_code": 127, "timed_out": False}, raw), "unavailable")

            cov = monitor.coverage_status([{"name": "brittle_parsing", "status": "unavailable"}])
            self.assertFalse(cov["complete"])
            self.assertEqual(cov["categories"]["structured_parsing"], "unavailable")

    def test_end_to_end_python_runner_writes_summary_markdown_and_raw_without_blocking(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            repo = root / "repo"
            out = root / "out"
            (repo / "tests").mkdir(parents=True)
            (repo / "tests" / "test_sql.py").write_text(
                "import re\n"
                "from pathlib import Path\n"
                "sql = Path('schema.sql').read_text()\n"
                "stmts = sql.split(';')\n",
                encoding="utf-8",
            )
            res = subprocess.run(
                [sys.executable, str(SCRIPTS / "code_smell_monitor.py"),
                 "--repo", str(repo), "--scope", "tests/test_sql.py",
                 "--out", str(out), "--install", "never"],
                capture_output=True, text=True, check=False,
            )
            # Findings never cause CI-blocking exit code (only enforced architecture violations or --fail-on-tool-error do)
            self.assertEqual(res.returncode, 0, res.stderr)
            summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["coverage"]["categories"]["structured_parsing"], "covered")
            self.assertIsNotNone(summary["structured_parsing"])
            self.assertEqual(len(summary["structured_parsing"]["findings"]), 1)
            self.assertTrue((out / "raw" / "python_brittle_parsing.json").is_file())
            report = (out / "code_smell_report.md").read_text(encoding="utf-8")
            self.assertIn("Brittle structured-input parsing candidates (advisory)", report)
            self.assertIn("unbounded_scope_extraction", report)
            self.assertIn("tests/test_sql.py", report)
            self.assertIn("provenance:", report)
            self.assertIn("limitation:", report)

    def test_mixed_stack_unavailable_js_adapter_stays_partial_everywhere(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            repo = root / "repo"
            out = root / "out"
            repo.mkdir()
            (repo / "a.py").write_text("from pathlib import Path\ns = Path('x.sql').read_text()\np = s.split(';')\n", encoding="utf-8")
            (repo / "b.js").write_text("const x = 1;\n", encoding="utf-8")
            orig_run = monitor.run_command

            def fake_run(cmd, cwd, timeout=300):
                if any("brittle_parsing.cjs" in str(part) for part in cmd):
                    return {"cmd": cmd, "exit_code": 127, "stdout": "", "stderr": "typescript not available",
                            "duration_seconds": 0.01, "timed_out": False}
                if any("python_brittle_parsing.py" in str(part) for part in cmd):
                    return orig_run(cmd, cwd, timeout=timeout)
                return {"cmd": cmd, "exit_code": 127, "stdout": "", "stderr": "unavailable",
                        "duration_seconds": 0.0, "timed_out": False}

            with mock.patch.object(monitor, "run_command", side_effect=fake_run), \
                 mock.patch.object(sys, "argv", ["monitor", "--repo", str(repo), "--scope", ".", "--out", str(out), "--install", "never"]):
                code = monitor.main()
            self.assertEqual(code, 0)
            summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["coverage"]["categories"]["structured_parsing"], "partial")
            self.assertEqual(summary["headlines"]["structured_parsing_status"], "partial")
            self.assertEqual(summary["structured_parsing"]["status"], "partial")
            self.assertEqual(len(summary["structured_parsing"]["adapters"]), 2)
            report = (out / "code_smell_report.md").read_text(encoding="utf-8")
            self.assertIn("`brittle_parsing`: status `unavailable`", report)
            self.assertIn("limitation:", report)


if __name__ == "__main__":
    unittest.main()
