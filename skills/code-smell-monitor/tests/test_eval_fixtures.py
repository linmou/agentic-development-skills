#!/usr/bin/env python3
"""Deterministic checks that every agent-behaviour eval scenario starts in its intended state."""
import importlib.util
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


setup = load(ROOT / "evals" / "setup_fixture.py", "setup_fixture")
child_skill = load(ROOT / "scripts" / "child_skill.py", "child_skill_for_evals")


class EvalFixtureTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        for path in Path(self.tmp.name).rglob("*"):
            if not path.is_symlink():
                path.chmod(0o755 if path.is_dir() else 0o644)
        Path(self.tmp.name).chmod(0o755)
        self.tmp.cleanup()

    def prepare(self, scenario):
        return setup.prepare(scenario, Path(self.tmp.name) / scenario)

    def child(self, repo):
        return repo / setup.CHILD

    def test_evals_json_covers_every_scenario(self):
        evals = json.loads((ROOT / "evals" / "evals.json").read_text())
        self.assertEqual(evals["skill_name"], "code-smell-monitor")
        used = {case["scenario"] for case in evals["evals"]}
        self.assertEqual(used, set(setup.SCENARIOS))
        for case in evals["evals"]:
            self.assertTrue(case["prompt"] and case["expected_output"] and case["expectations"], case["id"])
            self.assertIn(case["phase"], ("bootstrap", "review", "refresh", "contract"))

    def test_bootstrap_starts_without_child_and_proposes_existing_convention(self):
        repo = self.prepare("bootstrap")
        inventory = child_skill.discover(repo)
        self.assertEqual(inventory["existing_children"], [])
        self.assertEqual(inventory["proposed_skills_dir"], ".claude/skills")
        self.assertIn("tools:go", inventory["unsupported"])

    def test_read_only_repository_is_not_writable(self):
        repo = self.prepare("read-only")
        if os.geteuid() == 0:
            self.skipTest("root ignores write permissions")
        self.assertFalse(os.access(repo, os.W_OK))

    def test_review_fresh_child_is_valid_and_fresh(self):
        repo = self.prepare("review-fresh")
        self.assertTrue(child_skill.validate_child(repo, self.child(repo))["valid"])
        self.assertEqual(child_skill.stale(repo, self.child(repo))["status"], "fresh")
        skill_text = (self.child(repo) / "SKILL.md").read_text()
        self.assertIn("stack tools:go", skill_text)
        self.assertIn("python data access in api", skill_text)
        spec = json.loads((ROOT / "evals" / "fixtures" / "mixed-repo.spec.json").read_text())
        self.assertEqual(child_skill.render(spec, repo, self.child(repo), set())["warnings"], [])

    def test_stale_scenarios_report_constraint_changes(self):
        for scenario in ("review-stale", "refresh-manual"):
            repo = self.prepare(scenario)
            report = child_skill.stale(repo, self.child(repo))
            self.assertEqual(report["status"], "stale")
            self.assertIn("constraints", report["affected_blocks"])
        self.assertIn("| EX1 |", (self.child(repo) / "SKILL.md").read_text())

    def test_refresh_unchanged_and_hand_edited(self):
        repo = self.prepare("refresh-unchanged")
        self.assertEqual(child_skill.stale(repo, self.child(repo))["status"], "fresh")
        repo = self.prepare("hand-edited")
        self.assertEqual(child_skill.stale(repo, self.child(repo))["hand_edited_blocks"], ["rules"])


if __name__ == "__main__":
    unittest.main()
