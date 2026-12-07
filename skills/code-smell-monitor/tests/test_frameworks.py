#!/usr/bin/env python3
"""Offline tests for frameworks.py: the detector catalog, framework detection, part assignment and tool ranking."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
spec_obj = importlib.util.spec_from_file_location("frameworks", HERE / "scripts" / "frameworks.py")
frameworks = importlib.util.module_from_spec(spec_obj)
spec_obj.loader.exec_module(frameworks)


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


class CatalogTests(unittest.TestCase):
    def test_shipped_catalog_is_valid_and_every_fixture_and_rule_folder_exists(self):
        catalog = json.loads((HERE / "catalog/catalog.json").read_text())
        self.assertEqual(frameworks.validate_catalog(catalog, base=HERE / "catalog"), [])
        managed = [tool for tool in catalog["tools"] if tool["install"]["method"] in ("npm", "pip", "go")]
        for tool in managed:
            self.assertTrue(tool["install"]["version"][0].isdigit() or tool["install"]["version"].startswith("v"), tool["id"])
            self.assertTrue(tool["misses"], tool["id"])

    def test_deno_check_never_rewrites_the_repository_lockfile(self):
        tool = next(item for item in frameworks.load_catalog()["tools"] if item["id"] == "deno-check")
        self.assertIn("--no-lock", tool["run"])  # without it, deno check rewrote PhishingTrainingProgram's deno.lock

    def test_managed_static_tools_need_run_output_and_both_fixture_kinds(self):
        catalog = frameworks.load_catalog()
        bad = [{"id": "x", "areas": ["complexity"], "mode": "static", "maturity": "stable", "applies_to": {"languages_any": ["go"]},
                "install": {"method": "npm", "package": "x", "version": "1.0.0", "bin": "x"}, "fixtures": {"positive": ["a"]}}]
        errors = frameworks.validate_tools(bad, catalog)
        self.assertTrue(any("run" in error for error in errors), errors)
        self.assertTrue(any("output" in error for error in errors), errors)
        self.assertTrue(any("fixtures" in error for error in errors), errors)
        unknown = [{**bad[0], "id": "y", "areas": ["speed"], "applies_to": {"frameworks_any": ["rails"]}}]
        errors = frameworks.validate_tools(unknown, catalog)
        self.assertTrue(any("areas" in error for error in errors) and any("rails" in error for error in errors), errors)

    def test_globs(self):
        regex = frameworks.glob_regex
        self.assertTrue(regex("supabase/functions/**").match("supabase/functions/api/index.ts"))
        self.assertTrue(regex("**/*.sql").match("a.sql") and regex("**/*.sql").match("db/m/a.sql"))
        self.assertFalse(regex("supabase/functions/*/index.ts").match("supabase/functions/a/b/index.ts"))
        self.assertTrue(regex("src/*.{ts,tsx}").match("src/App.tsx"))
        self.assertFalse(regex("src/*.{ts,tsx}").match("src/App.js"))


class DetectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.pkg = Path(self.tmp.name) / "web"
        self.catalog = frameworks.load_catalog()

    def tearDown(self):
        self.tmp.cleanup()

    def test_react_supabase_package_splits_into_edge_sql_and_react_parts(self):
        write(self.pkg / "package.json", json.dumps({"dependencies": {"react": "18", "@supabase/supabase-js": "2"}}))
        files = {"src/App.tsx": "import { createClient } from '@supabase/supabase-js';\n",
                 "src/util.js": "export const x = 1;\n",
                 "supabase/functions/api/index.ts": "import { createClient } from 'https://esm.sh/@supabase/supabase-js@2';\n",
                 "supabase/functions/api/util.ts": "export const y = 2;\n",
                 "supabase/migrations/001.sql": "select 1;\n"}
        for name, text in files.items():
            write(self.pkg / name, text)
        result = frameworks.detect(self.pkg, sorted(files), self.catalog)
        self.assertEqual(result["active_parts"], ["supabase-edge-functions", "postgres-sql", "react"])
        parts = {part["id"]: part for part in result["parts"]}
        self.assertEqual(parts["supabase-edge-functions"]["files"], 2)
        self.assertEqual(parts["supabase-edge-functions"]["libraries"], ["supabase-js"])
        self.assertEqual(parts["postgres-sql"]["libraries"], [])  # a JS client is not a library of SQL files
        self.assertEqual(parts["react"]["languages"], ["javascript", "typescript"])
        order = result["active_parts"]
        self.assertEqual(frameworks.assign_part("supabase/functions/api/index.ts", order, self.catalog), "supabase-edge-functions")
        self.assertEqual(frameworks.assign_part("supabase/migrations/001.sql", order, self.catalog), "postgres-sql")
        self.assertEqual(frameworks.assign_part("src/App.tsx", order, self.catalog), "react")
        self.assertIsNone(frameworks.assign_part("README.md", order, self.catalog))

    def test_plain_language_parts_without_framework_signals(self):
        write(self.pkg / "go.mod", "module example.com/x\n\nrequire gorm.io/gorm v1.25.0\n")
        write(self.pkg / "main.go", "package main\n")
        result = frameworks.detect(self.pkg, ["main.go"], self.catalog)
        self.assertEqual(result, {"active_parts": [], "parts": [
            {"id": "go", "kind": "language", "languages": ["go"], "files": 1, "libraries": []}]})
        self.assertIn("gorm.io/gorm", frameworks.package_dependencies(self.pkg))

    def test_candidates_rank_builtin_then_managed_then_starter(self):
        tools = frameworks.tool_index(self.catalog)
        react = {"id": "react", "languages": ["typescript"], "libraries": ["firestore"]}
        rows = {row["area"]: row["tools"] for row in frameworks.candidates([react], tools, self.catalog)}
        self.assertEqual(rows["complexity"][0], "js-eslint")
        self.assertIn("lizard", rows["complexity"])
        self.assertLess(rows["complexity"].index("js-eslint"), rows["complexity"].index("lizard"))
        self.assertEqual(rows["data_access"], ["data-access-descriptors", "ast-grep-firestore"])
        edge = {"id": "supabase-edge-functions", "languages": ["typescript"], "libraries": []}
        rows = {row["area"]: row["tools"] for row in frameworks.candidates([edge], tools, self.catalog)}
        self.assertNotIn("js-eslint", rows["static_safety"])
        self.assertEqual(rows["static_safety"][:2], ["deno-check", "deno-lint"])
        sql = {"id": "postgres-sql", "languages": ["sql"], "libraries": []}
        self.assertEqual(frameworks.part_areas(sql, self.catalog),
                         ["complexity", "duplication", "static_safety", "security", "data_access"])


if __name__ == "__main__":
    unittest.main()
