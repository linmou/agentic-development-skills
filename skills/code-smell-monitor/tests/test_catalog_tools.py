#!/usr/bin/env python3
"""Offline tests for catalog tools (scripts/toolchain.py, local_detectors.py, child_skill.py install-tools): output
adapters, part filtering, install state gating, toolchain verification, the child's status self-check and the
shared per-repository install linked from every worktree.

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
child_skill = load("child_skill")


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

    def cli(self, *args):
        return subprocess.run([sys.executable, str(HERE / "scripts/toolchain.py"), *args, "--child", str(self.child)],
                              capture_output=True, text=True)

    def test_status_cli_is_a_self_check_that_fails_until_tools_are_verified(self):
        self.assertEqual(self.cli("status").returncode, 1)  # not installed
        self.install_fake()
        self.assertEqual(self.cli("status").returncode, 1)  # installed, not verified
        toolchain.verify(self.child, tools_dir=self.tools)
        self.assertEqual(self.cli("status").returncode, 0)
        self.tool["install"]["version"] = "2.0.0"  # toolchain.json edited after the install
        write(self.child / "toolchain.json", json.dumps({"schema": "csm-toolchain/1", "tools": [self.tool]}))
        self.assertEqual(self.cli("status").returncode, 1)

    def test_child_install_cli_is_refused_and_points_to_the_meta_skill(self):
        done = self.cli("install")
        self.assertEqual(done.returncode, 2)
        self.assertIn("child_skill.py install-tools", done.stdout)
        self.assertFalse(self.tools.exists())


class SharedInstallTests(unittest.TestCase):
    """child_skill.py install-tools: one install in git's common dir, linked from the child in every worktree."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.repo, self.worktree = root / "repo", root / "wt"
        self.child_rel = ".agents/skills/demo-code-smell-monitor"
        self.child = self.repo / self.child_rel
        tool = {"id": "fake-sql", "areas": ["static_safety"], "mode": "static", "maturity": "stable",
                "install": {"method": "npm", "package": "fake-sql", "version": "1.0.0", "bin": "fake-sql"},
                "run": ["{bin}", "{scope_paths}"], "output": "squawk_json",
                "fixtures": {"positive": ["fixtures/positive/bad.sql"], "negative": ["fixtures/negative/good.sql"]}}
        write(self.child / "toolchain.json", json.dumps({"schema": "csm-toolchain/1", "tools": [tool]}))
        write(self.child / "fixtures/positive/bad.sql", "BAD\n")
        write(self.child / "fixtures/negative/good.sql", "select 1;\n")
        (self.child / "detectors").mkdir()
        write(self.child / "detectors/.keep", "")
        write(self.child / ".gitignore", "__pycache__/\n.tools\n")  # what render generates
        git =["git", "-c", "user.email=t@t", "-c", "user.name=t"]
        for cmd in (["init", "-q"], ["add", "."], ["commit", "-qm", "init"], ["worktree", "add", "-q", str(self.worktree)]):
            subprocess.run(git + cmd, cwd=self.repo, check=True, capture_output=True)
        self.shared = child_skill.shared_tools_dir(self.repo, self.child)

    def tearDown(self):
        self.tmp.cleanup()

    def install(self, repo, child):
        binary = self.shared / "npm/node_modules/.bin/fake-sql"  # what npm install would leave behind
        write(binary, FAKE_TOOL.format(python=sys.executable))
        binary.chmod(binary.stat().st_mode | stat.S_IEXEC)
        with mock.patch.object(child_skill, "bundled", return_value=toolchain), \
                mock.patch.object(toolchain, "_run", return_value={"exit_code": 0}):
            return child_skill.install_tools(repo, child)

    def test_one_install_serves_every_worktree(self):
        self.assertEqual(self.shared, (self.repo / ".git").resolve() / "code-smell-monitor/tools/demo-code-smell-monitor")
        self.assertEqual(child_skill.shared_tools_dir(self.worktree, self.worktree / self.child_rel), self.shared)
        report = self.install(self.repo, self.child)
        self.assertTrue(report["valid"], report)
        self.assertEqual(report["warnings"], [])
        self.assertTrue((self.child / ".tools").is_symlink())
        status = subprocess.run(["git", "status", "--porcelain"], cwd=self.repo, capture_output=True, text=True).stdout
        self.assertEqual(status, "")  # the symlink stays out of version control
        worktree_child = self.worktree / self.child_rel
        self.assertEqual(toolchain.status(worktree_child)["tools"][0]["installed"], False)  # nothing linked yet
        child_skill.link_tools(worktree_child, self.shared)
        self.assertEqual(toolchain.status(worktree_child)["tools"][0]["verified"], True)  # no second install
        child_skill.link_tools(worktree_child, self.shared)  # idempotent
        self.assertEqual((worktree_child / ".tools").resolve(), self.shared.resolve())

    def test_local_install_is_never_replaced_silently(self):
        write(self.child / ".tools/state.json", "{}")
        with self.assertRaisesRegex(ValueError, "local install"):
            child_skill.install_tools(self.repo, self.child)
        self.assertTrue((self.child / ".tools/state.json").is_file())

    def test_concurrent_installs_take_turns_on_the_shared_folder(self):
        import fcntl
        import threading
        self.shared.mkdir(parents=True, exist_ok=True)
        holder = (self.shared / ".lock").open("w")
        fcntl.flock(holder, fcntl.LOCK_EX)  # another worktree is mid-install
        done = threading.Event()
        threading.Thread(target=lambda: (self.install(self.repo, self.child), done.set()), daemon=True).start()
        self.assertFalse(done.wait(0.5))  # waits instead of writing into the folder
        fcntl.flock(holder, fcntl.LOCK_UN)
        holder.close()
        self.assertTrue(done.wait(10))

    def test_verify_from_another_worktree_waits_for_a_running_install(self):
        """validate --run-fixtures and the child's own verify write the shared state.json too."""
        import fcntl
        import threading
        self.install(self.repo, self.child)
        holder = (self.shared / ".lock").open("w")
        fcntl.flock(holder, fcntl.LOCK_EX)  # another worktree is mid-install
        done = threading.Event()
        threading.Thread(target=lambda: (toolchain.verify(self.child), done.set()), daemon=True).start()
        self.assertFalse(done.wait(0.5))
        fcntl.flock(holder, fcntl.LOCK_UN)
        holder.close()
        self.assertTrue(done.wait(10))
        self.assertEqual(sorted(p.name for p in self.shared.iterdir() if p.name.startswith("state.json")), ["state.json"])

    def test_no_other_writer_runs_between_install_and_verify(self):
        import threading
        events, competitor = [], []
        real_install, real_verify = toolchain.install, toolchain.verify

        def other_worktree():
            with toolchain.hold(self.shared):
                events.append("other")

        def install(*args, **kwargs):
            report = real_install(*args, **kwargs)
            competitor.append(threading.Thread(target=other_worktree))
            competitor[0].start()
            competitor[0].join(0.3)  # would get in here if install released the lock
            return report

        def verify(*args, **kwargs):
            report = real_verify(*args, **kwargs)
            events.append("verify")
            return report

        with mock.patch.object(toolchain, "install", side_effect=install), \
                mock.patch.object(toolchain, "verify", side_effect=verify):
            self.assertTrue(self.install(self.repo, self.child)["valid"])
        competitor[0].join(10)
        self.assertEqual(events, ["verify", "other"])

    def test_child_copy_without_shared_lock_is_refused(self):
        import types
        old_copy = types.SimpleNamespace(install=toolchain.install, verify=toolchain.verify)
        with mock.patch.object(child_skill, "bundled", return_value=old_copy):
            with self.assertRaisesRegex(ValueError, "refresh the child"):
                child_skill.install_tools(self.repo, self.child)

    def test_install_tools_cli_exit_codes(self):
        cli = [sys.executable, str(HERE / "scripts/child_skill.py"), "install-tools"]
        plain = Path(self.tmp.name) / "plain"
        write(plain / "child/toolchain.json", "{}")
        outside = subprocess.run([*cli, "--repo", str(plain), "--child", "child"], capture_output=True, text=True)
        self.assertEqual(outside.returncode, 2)
        self.assertIn("not a git checkout", outside.stdout)
        write(self.child / ".tools/state.json", "{}")  # a real local install
        refused = subprocess.run([*cli, "--repo", str(self.repo), "--child", self.child_rel], capture_output=True, text=True)
        self.assertEqual(refused.returncode, 2)
        self.assertIn("local install", refused.stdout)

    def test_old_directory_only_ignore_pattern_is_reported(self):
        write(self.child / ".gitignore", "__pycache__/\n.tools/\n")  # children rendered before the shared link
        report = self.install(self.repo, self.child)
        self.assertTrue(report["valid"], report)
        self.assertIn("not git-ignored", report["warnings"][0])

    def test_stale_link_is_repointed(self):
        other = Path(self.tmp.name) / "elsewhere"
        other.mkdir()
        (self.child / ".tools").symlink_to(other, target_is_directory=True)
        child_skill.link_tools(self.child, self.shared)
        self.assertEqual((self.child / ".tools").resolve(), self.shared.resolve())

    def test_failed_install_step_is_invalid_and_skips_verify(self):
        with mock.patch.object(child_skill, "bundled", return_value=toolchain), \
                mock.patch.object(toolchain, "_run", return_value={"exit_code": 1, "cmd": ["npm"], "stderr": "ENOSPC"}):
            report = child_skill.install_tools(self.repo, self.child)
        self.assertFalse(report["valid"])
        self.assertIsNone(report["verify"])

    def test_outside_git_and_without_toolchain_are_errors(self):
        plain = Path(self.tmp.name) / "plain"
        write(plain / "child/toolchain.json", "{}")
        with self.assertRaisesRegex(ValueError, "not a git checkout"):
            child_skill.install_tools(plain, plain / "child")
        with self.assertRaisesRegex(ValueError, "no toolchain.json"):
            child_skill.install_tools(self.repo, self.repo / "missing")


@unittest.skipUnless(os.environ.get("CSM_LIVE_CATALOG"), "set CSM_LIVE_CATALOG=1 to install and verify real catalog tools")
class LiveCatalogTests(unittest.TestCase):
    def test_every_managed_catalog_tool_passes_its_fixtures(self):
        with tempfile.TemporaryDirectory() as folder:
            done = subprocess.run([sys.executable, str(HERE / "scripts/toolchain.py"), "install", "--catalog",
                                   "--child", str(HERE), "--tools-dir", folder], capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stdout[-4000:] + done.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()
