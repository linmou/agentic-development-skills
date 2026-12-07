#!/usr/bin/env python3
"""Offline tests for catalog tools: output adapters, part filtering, install state gating and toolchain verification.

Set CSM_LIVE_CATALOG=1 to also install every managed catalog tool into a temporary folder and run its fixtures
(needs network, npm, Python venv and Go; takes a few minutes).
"""
import importlib.util
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, HERE / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


local = load("local_detectors")
sql = load("sql_complexity")
toolchain = load("toolchain")


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def adapt(self, fmt, stdout="", stderr="", exit_code=0, options=None):
        return local.adapt(fmt, stdout, stderr, exit_code, self.repo, self.repo, options or {}, "static_risk")

    def test_lizard_csv_flags_only_functions_over_a_threshold(self):
        rows = (f'40,16,200,2,45,"f@1-45@{self.repo}/a.go","{self.repo}/a.go","f","f()",1,45\n'
                f'5,2,20,1,5,"g@50-55@{self.repo}/a.go","{self.repo}/a.go","g","g()",50,55\n'
                f'5,2,20,9,5,"h@60-65@{self.repo}/a.go","{self.repo}/a.go","h","h(...)",60,65\n')
        result = self.adapt("lizard_csv", rows)
        self.assertEqual(result["status"], "covered")
        self.assertEqual([(item["file"], item["line"], item["complexity"]) for item in result["findings"]],
                         [("a.go", 1, 16), ("a.go", 60, 2)])
        self.assertEqual(self.adapt("lizard_csv", rows, options={"max_ccn": 20, "max_params": 10})["findings"], [])

    def test_jscpd_report_and_zero_sources_is_partial(self):
        report = {"duplicates": [{"lines": 12, "firstFile": {"name": f"{self.repo}/db/a.sql", "start": 3},
                                  "secondFile": {"name": "db/b.sql", "start": 8}}],
                  "statistics": {"total": {"sources": 2}}}
        write(self.repo / "jscpd-report.json", json.dumps(report))
        result = self.adapt("jscpd_json")
        self.assertEqual(result["status"], "covered")
        self.assertEqual(result["findings"][0]["file"], "db/a.sql")
        self.assertEqual(result["findings"][0]["duplicate_of"], {"file": "db/b.sql", "line": 8})
        write(self.repo / "jscpd-report.json", json.dumps({"duplicates": [], "statistics": {"total": {"sources": 0}}}))
        self.assertEqual(self.adapt("jscpd_json")["status"], "partial")
        (self.repo / "jscpd-report.json").unlink()
        self.assertIsNone(self.adapt("jscpd_json"))

    def test_deno_lint_json_and_parse_errors(self):
        payload = {"diagnostics": [{"code": "no-unused-vars", "message": "x is never used", "filename": f"{self.repo}/f/index.ts",
                                    "range": {"start": {"line": 4, "col": 6}}}],
                   "errors": [{"file_path": f"{self.repo}/f/bad.ts", "message": "Expected ;"}]}
        result = self.adapt("deno_lint_json", json.dumps(payload))
        self.assertEqual((result["status"], result["findings"][0]["type"], result["findings"][0]["line"]), ("partial", "no-unused-vars", 4))
        self.assertEqual(result["omissions"], [{"file": "f/bad.ts", "message": "Expected ;"}])
        self.assertIsNone(self.adapt("deno_lint_json", "not json"))

    def test_deno_check_text_pairs_errors_with_locations(self):
        stderr = ("\x1b[0m\x1b[1mTS2322 [ERROR]: Type 'string' is not assignable to type 'number'.\n"
                  "const n: number = 'x';\n      ^\n"
                  f"    at file://{self.repo}/f/index.ts:3:7\n\nerror: Type checking failed.\n")
        result = self.adapt("deno_check_text", stderr=stderr, exit_code=1)
        self.assertEqual(result["status"], "covered")
        self.assertEqual([(item["type"], item["file"], item["line"]) for item in result["findings"]], [("TS2322", "f/index.ts", 3)])
        self.assertIsNone(self.adapt("deno_check_text", stderr="segfault", exit_code=1))
        partial = self.adapt("deno_check_text", stderr="error: Module not found \"https://x\".\n", exit_code=1)
        self.assertEqual(partial["status"], "partial")

    def test_squawk_lines_are_one_based_and_syntax_errors_are_omissions(self):
        payload = [{"file": "m/001.sql", "line": 0, "rule_name": "require-concurrent-index-creation", "message": "lock"},
                   {"file": "m/002.sql", "line": 4, "rule_name": "syntax-error", "message": "bad"}]
        result = self.adapt("squawk_json", json.dumps(payload))
        self.assertEqual((result["status"], result["findings"][0]["line"]), ("partial", 1))
        self.assertEqual(result["omissions"][0]["line"], 5)
        self.assertEqual(self.adapt("squawk_json", "")["status"], "covered")

    def test_deno_info_records_become_import_cycles_and_failed_files_omissions(self):
        def graph(*edges):
            modules = {}
            for src, dst in edges:
                modules.setdefault(src, []).append(dst)
            return json.dumps({"modules": [
                {"specifier": f"file://{self.repo}/{src}", "local": f"{self.repo}/{src}",
                 "dependencies": [{"specifier": f"./{dst}", "code": {"specifier": f"file://{self.repo}/{dst}"}} for dst in dsts]}
                for src, dsts in modules.items()] + [{"specifier": "https://esm.sh/x", "local": "/cache/x"}]})
        records = [graph(("f/a.ts", "f/b.ts"), ("f/b.ts", "f/a.ts"), ("f/b.ts", "f/c.ts")),
                   graph(("f/c.ts", "f/d.ts")), json.dumps({"file": "f/bad.ts", "error": "Module not found"})]
        result = self.adapt("deno_info_json", local.RECORD_SEP.join(records))
        self.assertEqual(result["status"], "partial")
        self.assertEqual([item["cycle"] for item in result["findings"]], [["f/a.ts", "f/b.ts"]])
        self.assertEqual(result["omissions"], [{"file": "f/bad.ts", "message": "Module not found"}])
        self.assertEqual(self.adapt("deno_info_json", graph(("f/a.ts", "f/a.ts")))["findings"][0]["cycle"], ["f/a.ts"])
        self.assertIsNone(self.adapt("deno_info_json", "not json"))

    def test_classify_new_statuses(self):
        self.assertEqual(local.classify(0, False, {"status": "not_applicable", "findings": []}), "not_applicable")
        self.assertEqual(local.classify(0, False, {"status": "unverified", "findings": []}), "unverified")


FAKE_TOOL = """#!{python}
import json, sys
from pathlib import Path
hits = [{{"file": name, "line": 0, "rule_name": "bad-thing", "message": "bad"}}
        for name in sys.argv[1:] if Path(name).is_file() and "BAD" in Path(name).read_text()]
print(json.dumps(hits))
"""


class SqlComplexityTests(unittest.TestCase):
    def body(self, text):
        return [(r["name"], sql.measure(r["body"])) for r in sql.routines(sql.strip_comments(text))]

    def test_branches_conditions_loops_and_handlers_are_counted(self):
        text = """CREATE OR REPLACE FUNCTION public.f(x int) RETURNS int LANGUAGE plpgsql AS $fn$
        BEGIN
          IF x > 1 AND x < 9 THEN RETURN 1; ELSIF x = 0 OR x IS NULL THEN RETURN 0; END IF;
          FOR i IN 1..3 LOOP NULL; END LOOP;
          RETURN CASE WHEN x > 5 THEN 2 ELSE 3 END;
        EXCEPTION WHEN others THEN RETURN -1;
        END; $fn$;"""
        # 1 + IF + ELSIF + 2 WHEN + LOOP + AND + OR
        self.assertEqual(self.body(text), [("public.f", {"complexity": 8, "length": 6, "nesting": 2})])

    def test_strings_nested_dollar_quotes_comments_and_subquery_filters_are_not_branches(self):
        text = """-- IF WHEN AND OR in a comment
        DO $outer$
        DECLARE doc jsonb := $doc$["if you see it, when in doubt, report it or ask"]$doc$;
        BEGIN
          IF EXISTS (SELECT 1 FROM t WHERE a = 1 AND b = 2 OR c = 3) THEN RAISE NOTICE 'if and or when'; END IF;
        END $outer$;
        INSERT INTO t VALUES (1) ON CONFLICT DO NOTHING;"""
        self.assertEqual(self.body(text), [("DO block", {"complexity": 2, "length": 4, "nesting": 2})])

    def test_analyze_reports_only_routines_over_a_threshold(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder)
            write(repo / "db/m.sql", "CREATE FUNCTION a() RETURNS int LANGUAGE sql AS $$ SELECT 1 $$;\n"
                  + "CREATE FUNCTION b() RETURNS int LANGUAGE plpgsql AS $$ BEGIN " + "IF true THEN NULL; END IF; " * 20 + "RETURN 1; END $$;\n")
            write(repo / "node_modules/x/m.sql", "CREATE FUNCTION c() RETURNS int LANGUAGE plpgsql AS $$ BEGIN " + "IF true THEN NULL; END IF; " * 20 + "END $$;\n")
            result = sql.analyze(repo, ["."], 15, 100, 5)
        self.assertEqual([(item["file"], item["line"], item["complexity"]) for item in result["findings"]], [("db/m.sql", 2, 21)])


class ToolStateTests(unittest.TestCase):
    """A fake npm tool in .tools/ that speaks the squawk JSON format."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.child, self.repo = root / "child", root / "repo"
        self.tools = self.child / ".tools"
        self.tool = {"id": "fake-sql", "areas": ["static_safety"], "mode": "static", "maturity": "stable",
                     "applies_to": {"languages_any": ["sql"]},
                     "install": {"method": "npm", "package": "fake-sql", "version": "1.0.0", "bin": "fake-sql"},
                     "run": ["{bin}", "{scope_paths}"], "output": "squawk_json",
                     "fixtures": {"positive": ["fixtures/fake-sql/positive/bad.sql"], "negative": ["fixtures/fake-sql/negative/good.sql"]}}
        write(self.child / "toolchain.json", json.dumps({"schema": "csm-toolchain/1", "tools": [self.tool]}))
        write(self.child / "fixtures/fake-sql/positive/bad.sql", "BAD\n")
        write(self.child / "fixtures/fake-sql/negative/good.sql", "select 1;\n")
        (self.child / "detectors").mkdir()
        write(self.repo / "db/a.sql", "BAD\n")
        write(self.repo / "src/app.ts", "BAD\n")
        self.detector = toolchain.detector_for(self.tool)

    def tearDown(self):
        self.tmp.cleanup()

    def install_fake(self):
        binary = self.tools / "npm/node_modules/.bin/fake-sql"
        write(binary, FAKE_TOOL.format(python=sys.executable))
        binary.chmod(binary.stat().st_mode | stat.S_IEXEC)

    def run_one(self, scope, **kwargs):
        return local.run_one(self.detector, self.repo, scope, self.child / "detectors", Path(self.tmp.name) / "out.json",
                             tools_dir=self.tools, **kwargs)

    def test_missing_binary_is_unavailable_then_unverified_until_fixtures_pass(self):
        self.assertEqual(self.run_one(["db"])["status"], "unavailable")
        self.install_fake()
        self.assertEqual(self.run_one(["db"])["status"], "unverified")
        report = toolchain.verify(self.child, tools_dir=self.tools)
        self.assertTrue(report["valid"], report["errors"])
        self.assertTrue(report["tools"]["fake-sql"]["verified"])
        item = self.run_one(["db/a.sql"])
        self.assertEqual(item["status"], "findings")
        self.assertEqual(item["result"]["findings"][0]["file"], "db/a.sql")
        self.assertEqual(toolchain.status(self.child, self.tools)["tools"][0]["verified"], True)

    def test_verify_fails_when_the_negative_fixture_has_findings(self):
        self.install_fake()
        write(self.child / "fixtures/fake-sql/negative/good.sql", "BAD\n")
        report = toolchain.verify(self.child, tools_dir=self.tools)
        self.assertFalse(report["valid"])
        self.assertIn("negative fixture", report["errors"][0])
        self.assertEqual(self.run_one(["db"])["status"], "unverified")

    def test_version_change_resets_verification(self):
        self.install_fake()
        toolchain.verify(self.child, tools_dir=self.tools)
        self.tool["install"]["version"] = "2.0.0"
        write(self.child / "toolchain.json", json.dumps({"schema": "csm-toolchain/1", "tools": [self.tool]}))
        with mock.patch.object(toolchain, "_run", return_value={"exit_code": 0}):  # no real npm install
            toolchain.install(self.child, tools_dir=self.tools)
        self.assertEqual(toolchain.status(self.child, self.tools)["tools"][0]["verified"], False)

    def test_file_placeholder_runs_the_tool_once_per_scope_file(self):
        script = self.tools / "npm/node_modules/.bin/one-file"
        write(script, "#!" + sys.executable + "\nimport json, sys\nprint(json.dumps({'modules': [], 'seen': sys.argv[1:]}))\n")
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
        write(self.repo / "f/a.ts", "export {};\n")
        write(self.repo / "f/node_modules/x.ts", "export {};\n")
        seen = []
        real = local._call
        def spy(cmd, *args):
            seen.append(cmd[1:])
            return real(cmd, *args)
        detector = {"id": "one-file", "command": ["{bin}", "{file}"], "format": "deno_info_json", "categories": ["coupling"],
                    "tool": {"id": "one-file", "method": "npm", "bin": "one-file", "version": "1"}}
        with mock.patch.object(local, "_call", side_effect=spy):
            item = local.run_one(detector, self.repo, ["f", "db/a.sql"], self.child / "detectors", Path(self.tmp.name) / "o.json",
                                 tools_dir=self.tools, require_verified=False)
        self.assertEqual(item["status"], "clean")
        self.assertEqual(sorted(seen), [["db/a.sql"], ["f/a.ts"]])  # directories expanded, node_modules skipped

    def test_parts_filter_keeps_only_the_detectors_part_and_empty_is_not_applicable(self):
        self.install_fake()
        toolchain.verify(self.child, tools_dir=self.tools)
        detector = {**self.detector, "parts": ["postgres-sql"]}
        files = local.filter_parts(detector, ["."], self.repo, ["postgres-sql"])
        self.assertEqual(files, ["db/a.sql"])
        item = local.run_one(detector, self.repo, ["src"], self.child / "detectors", Path(self.tmp.name) / "o.json",
                             tools_dir=self.tools, parts_order=["postgres-sql"])
        self.assertEqual(item["status"], "not_applicable")


@unittest.skipUnless(os.environ.get("CSM_LIVE_CATALOG"), "set CSM_LIVE_CATALOG=1 to install and verify real catalog tools")
class LiveCatalogTests(unittest.TestCase):
    def test_every_managed_catalog_tool_passes_its_fixtures(self):
        with tempfile.TemporaryDirectory() as folder:
            done = subprocess.run([sys.executable, str(HERE / "scripts/toolchain.py"), "install", "--catalog",
                                   "--child", str(HERE), "--tools-dir", folder], capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stdout[-4000:] + done.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()
