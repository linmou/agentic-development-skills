#!/usr/bin/env python3
"""Offline tests for child_skill.py: inventory, render idempotency, ownership, staleness and validation."""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parents[1]
spec_obj = importlib.util.spec_from_file_location("child_skill", HERE / "scripts" / "child_skill.py")
child_skill = importlib.util.module_from_spec(spec_obj)
spec_obj.loader.exec_module(child_skill)
sys.path.insert(0, str(Path(__file__).resolve().parent))
CHECKER = HERE.parent / "skill-contract" / "scripts" / "check_contracts.py"


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def build_repo(root: Path) -> Path:
    repo = root / "Demo App"
    write(repo / "pyproject.toml", "[project]\nname='demo'\n[tool.ruff]\nline-length = 100\n")
    write(repo / "src/demo/api.py", "def handler():\n    return 1\n")
    write(repo / "web/package.json", json.dumps({"scripts": {"lint": "eslint .", "typecheck": "tsc", "dev": "vite"}}))
    write(repo / "web/package-lock.json", "{}")
    write(repo / "web/tsconfig.json", "{}")
    write(repo / "web/eslint.config.js", "export default [];\n")
    write(repo / "web/src/pages/Home.tsx", "export function Home() { return null; }\n")
    write(repo / "web/src/services/db.ts", "export const db = {};\n")
    write(repo / "tools/go.mod", "module tools\n")
    write(repo / "tools/main.go", "package main\n")
    write(repo / "AGENTS.md", "Use the service layer for all database reads.\n")
    write(repo / "docs/adr/0001-data-access.md", "# Reads go through services/db.ts\nStatus: accepted\n")
    write(repo / ".agents/skills/other/SKILL.md", "---\nname: other\ndescription: x\n---\n")
    write(repo / "node_modules/pkg/package.json", "{}")
    return repo


def cover_with_gaps(spec: dict, repo: Path) -> None:
    """Record a gap for every package, part and area the spec's toolchain leaves uncovered."""
    rows = child_skill.coverage_matrix(spec, child_skill.discover(repo))
    spec["gaps"] += [{"area": row["area"], "package": row["package"], "part": row["part"],
                      "reason": f"No tool selected for {row['part']} in this test."} for row in rows if not row["tools"] and not row["gap"] and not row["pending_decision"]]


def full_spec(repo: Path) -> dict:
    spec = child_skill.draft_spec(child_skill.discover(repo))
    spec["packages"] = [pkg for pkg in spec["packages"] if pkg["root"] in (".", "web")]
    for package in spec["packages"]:
        if package["root"] == "web":
            package["scopes"] = [{"name": "pages", "paths": ["web/src/pages"], "purpose": "page load paths"},
                                 {"name": "services", "paths": ["web/src/services"], "purpose": "data access layer"}]
            package["architecture"] = True
        else:
            package["scopes"] = [{"name": "api", "paths": ["src/demo"], "purpose": "python API"}]
    for analyzer in spec["analyzers"]:
        analyzer["use"] = "project lint rules"
    spec["rules"] = [{"id": "unbounded-read", "category": "data-access", "selection": "advisory",
                      "reason": "Pages load lists", "evidence": ["web/src/services/db.ts:1"]}]
    spec["constraints"] = [{"id": "reads-via-services", "statement": "Database reads go through services/db.ts",
                            "sources": ["docs/adr/0001-data-access.md:1-2", "AGENTS.md"], "authority": "accepted ADR",
                            "applies_to": ["web/src"]}]
    spec["data_access"] = {"query_apis": [{"name": "db", "call": "db.from(table).select()", "bounds": ["limit"],
                                           "sources": ["web/src/services/db.ts"]}],
                           "entrypoints": [{"name": "Home", "paths": ["web/src/pages/Home.tsx"]}]}
    roots = {package["root"] for package in spec["packages"]}
    spec["toolchain"] = [entry for entry in spec["toolchain"] if entry["package"] in roots]
    spec["gaps"] = [{**gap, "reason": f"No catalog tool covers {gap['area']} for {gap['part']} in this demo."}
                    for gap in spec["gaps"] if gap["package"] in roots]
    spec["gaps"].append({"area": "stack tools:go",
                         "reason": "No bundled analyzer; use the repository's own tools or report unavailable coverage."})
    spec["unknowns"] = []
    return spec


class ChildSkillTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = build_repo(Path(self.tmp.name))
        self.spec = full_spec(self.repo)
        self.child = self.repo / ".agents/skills/demo-app-code-smell-monitor"

    def tearDown(self):
        self.tmp.cleanup()

    def render(self, spec=None, overwrite=()):
        return child_skill.render(spec or self.spec, self.repo, child_skill.child_dir(self.repo, spec or self.spec), set(overwrite))

    def test_discover_nested_mixed_and_unsupported(self):
        inventory = child_skill.discover(self.repo)
        roots = {item["root"]: item for item in inventory["packages"]}
        self.assertEqual(sorted(roots), [".", "tools", "web"])
        self.assertEqual(roots["web"]["supported"], ["javascript", "typescript"])
        self.assertEqual(roots["web"]["install"], "npm ci")
        self.assertEqual(sorted(roots["web"]["scripts"]), ["lint", "typecheck"])
        self.assertEqual(roots["tools"]["supported"], [])
        self.assertIn("tools:go", inventory["unsupported"])
        self.assertNotIn("node_modules/pkg", roots)
        write(self.repo / ".agents/skills/other/scripts/tool.go", "package main\n")
        write(self.repo / ".agents/skills/other/package.json", "{}")
        again = child_skill.discover(self.repo)
        self.assertEqual(sorted(item["root"] for item in again["packages"]), [".", "tools", "web"])
        self.assertEqual(again["skills_dirs"], [{"path": ".agents/skills", "skills": 1}])
        analyzers = {(item["path"], item["analyzer"]) for item in inventory["analyzer_configs"]}
        self.assertIn(("pyproject.toml", "ruff"), analyzers)
        self.assertIn(("web/eslint.config.js", "eslint"), analyzers)
        self.assertEqual(inventory["proposed_skills_dir"], ".agents/skills")
        self.assertIn("AGENTS.md", inventory["instruction_candidates"])
        self.assertIn("docs/adr", inventory["decision_dir_candidates"])
        draft = child_skill.draft_spec(inventory)
        self.assertEqual([item["root"] for item in draft["packages"]], [".", "tools", "web"])
        self.assertTrue(draft["gaps"])
        self.assertTrue(all(gap["reason"].startswith("TODO") and gap["package"] and gap["part"] for gap in draft["gaps"]))
        candidates = [gap["area"] for gap in child_skill.gap_candidates(inventory)]
        self.assertIn("stack tools:go", candidates)

    def test_code_under_a_skills_directory_is_inventoried_unless_it_is_a_skill(self):
        write(self.repo / "skills/billing/package.json", "{}")
        write(self.repo / "skills/billing/src/index.ts", "export {};\n")
        write(self.repo / "skills/notes-skill/SKILL.md", "---\nname: notes-skill\ndescription: x\n---\n")
        write(self.repo / "skills/notes-skill/package.json", "{}")
        inventory = child_skill.discover(self.repo)
        roots = [item["root"] for item in inventory["packages"]]
        self.assertIn("skills/billing", roots)
        self.assertNotIn("skills/notes-skill", roots)
        self.assertIn("skills/notes-skill", inventory["skill_folders_excluded"])
        write(self.repo / "skills/group/nested/SKILL.md", "---\nname: nested\ndescription: x\n---\n")
        write(self.repo / "skills/group/nested/package.json", "{}")
        inventory = child_skill.discover(self.repo)
        self.assertNotIn("skills/group/nested", [item["root"] for item in inventory["packages"]])

    def test_discover_embedded_configs_and_unowned_sources(self):
        write(self.repo / "web/package.json", json.dumps({"eslintConfig": {"extends": ["react-app"]}, "knip": {}}))
        write(self.repo / "tools/../scripts/seed.ts", "export {};\n")
        (self.repo / "pyproject.toml").unlink()
        inventory = child_skill.discover(self.repo)
        analyzers = {(item["path"], item["analyzer"]) for item in inventory["analyzer_configs"]}
        self.assertTrue({("web/package.json", "eslint"), ("web/package.json", "knip")} <= analyzers)
        self.assertEqual(inventory["unowned_sources"]["python"], {"files": 1, "dirs": ["src"]})
        self.assertEqual(inventory["unowned_sources"]["typescript"], {"files": 1, "dirs": ["scripts"]})
        gaps = [gap["area"] for gap in child_skill.gap_candidates(inventory)]
        self.assertIn("python outside package roots", gaps)

    def test_render_is_valid_and_self_contained(self):
        result = self.render()
        self.assertEqual(result["status"], "ok", result)
        text = (self.child / "SKILL.md").read_text()
        self.assertTrue(text.startswith("---\nname: demo-app-code-smell-monitor\n"))
        self.assertNotIn("requires:", text)
        self.assertNotIn("CODE_SMELL_MONITOR_HOME", text)
        rel = ".agents/skills/demo-app-code-smell-monitor"
        self.assertIn(f"python3 {rel}/scripts/code_smell_monitor.py --repo web --scope src/pages --install never --architecture", text)
        self.assertIn("tools:go", text)
        for name in child_skill.COPIED_SCRIPTS:
            self.assertTrue((self.child / "scripts" / name).is_file(), name)
        for name in child_skill.COPIED_REFERENCES:
            self.assertTrue((self.child / "references" / name).is_file(), name)
        upstream = str(HERE)
        for path in self.child.rglob("*"):
            if path.is_file() and path.name != "provenance.json":
                self.assertNotIn(upstream, path.read_text(errors="replace"), path)
        validation = child_skill.validate_child(self.repo, self.child)
        self.assertTrue(validation["valid"], validation)

    def test_child_runs_after_the_parent_skill_is_deleted(self):
        upstream = Path(self.tmp.name) / "skills" / "code-smell-monitor"
        shutil.copytree(HERE, upstream, ignore=shutil.ignore_patterns("tests", "evals", "__pycache__"))
        spec_ = importlib.util.spec_from_file_location("child_skill_temp_parent", upstream / "scripts" / "child_skill.py")
        temp_parent = importlib.util.module_from_spec(spec_)
        spec_.loader.exec_module(temp_parent)
        self.spec["data_access"]["query_apis"][0]["descriptor"] = {"entry": {"methods": ["from"]}, "read": ["select"],
                                                                   "bounds": ["limit", "single"]}
        result = temp_parent.render(self.spec, self.repo, temp_parent.child_dir(self.repo, self.spec), set())
        self.assertEqual(result["status"], "ok", result)
        shutil.rmtree(upstream)
        child = self.child
        for path in child.rglob("*"):
            if path.is_file():
                self.assertNotIn(str(upstream), path.read_text(errors="replace"), path)
        fresh = subprocess.run([sys.executable, "-I", str(child / "scripts/monitor_freshness.py"), "--repo", str(self.repo),
                                "--child", str(child)], capture_output=True, text=True)
        self.assertEqual(fresh.returncode, 0, fresh.stdout + fresh.stderr)
        rel = ".agents/skills/demo-app-code-smell-monitor"
        run = subprocess.run([sys.executable, "-I", f"{rel}/scripts/code_smell_monitor.py", "--repo", "web", "--scope",
                              "src/pages", "--install", "never", "--local-detectors", f"{rel}/detectors/web.json",
                              "--out", ".code-smell-monitor/web-pages"], cwd=self.repo, capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        summary = json.loads((self.repo / ".code-smell-monitor/web-pages/summary.json").read_text())
        local = [item for item in summary["results"] if item["name"] == "local:data-access"]
        self.assertEqual(len(local), 1)
        script_args = [arg for item in summary["results"] for arg in item["cmd"] if arg.endswith((".py", ".cjs"))]
        self.assertTrue(script_args)
        self.assertTrue(all(Path(arg).resolve().is_relative_to(child.resolve()) for arg in script_args), script_args)
        self.assertFalse(upstream.exists())

    def test_rerender_unchanged_inputs_writes_nothing(self):
        self.render()
        before = {path: path.read_bytes() for path in self.child.rglob("*") if path.is_file()}
        result = self.render()
        self.assertEqual(result["written"], [])
        self.assertEqual(before, {path: path.read_bytes() for path in self.child.rglob("*") if path.is_file()})
        self.assertEqual(child_skill.stale(self.repo, self.child)["status"], "fresh")

    def test_refresh_preserves_manual_sections_and_outside_text(self):
        self.render()
        skill = self.child / "SKILL.md"
        text = skill.read_text()
        text = text.replace("|---|---|---|---|---|---|\n<!-- csm:end manual=exceptions -->",
                            "|---|---|---|---|---|---|\n| EX1 | web/src/pages/Home.tsx | unbounded-read | admin page, 20 rows | ana | 2027-06 |\n"
                            "<!-- csm:end manual=exceptions -->")
        text = text.replace("<!-- csm:begin manual=manual-rules -->", "Team note kept verbatim.\n\n<!-- csm:begin manual=manual-rules -->")
        skill.write_text(text)
        write(self.repo / "web/package.json", json.dumps({"scripts": {"lint": "eslint ."}}))
        report = child_skill.stale(self.repo, self.child)
        self.assertEqual(report["status"], "stale")
        self.assertEqual(report["affected_blocks"], ["packages"])
        self.spec["packages"][1]["existing_checks"] = ["npm run lint"]
        result = self.render()
        self.assertEqual(result["written"], ["SKILL.md", "provenance.json"])
        refreshed = skill.read_text()
        self.assertIn("| EX1 | web/src/pages/Home.tsx |", refreshed)
        self.assertIn("Team note kept verbatim.", refreshed)
        self.assertNotIn("npm run typecheck", refreshed)
        self.assertEqual(child_skill.stale(self.repo, self.child)["status"], "fresh")

    def test_stale_reports_structure_sources_and_missing_scopes(self):
        self.render()
        write(self.repo / "docs/adr/0001-data-access.md", "# Superseded\n")
        write(self.repo / "web/knip.json", "{}")
        write(self.repo / "admin/package.json", "{}")
        (self.repo / "web/src/pages/Home.tsx").unlink()
        (self.repo / "web/src/pages").rmdir()
        report = child_skill.stale(self.repo, self.child)
        self.assertEqual(report["status"], "stale")
        self.assertTrue({"constraints", "analyzers", "packages", "coverage"} <= set(report["affected_blocks"]))
        self.assertEqual(report["structure_changes"]["package_roots"]["added"], ["admin"])
        self.assertIn("web/knip.json#knip", report["structure_changes"]["analyzer_configs"]["added"])
        self.assertEqual(report["missing_scope_paths"], ["web/src/pages"])

    def test_hand_edited_managed_block_is_not_overwritten(self):
        self.render()
        skill = self.child / "SKILL.md"
        skill.write_text(skill.read_text().replace("## Rule selection\n", "## Rule selection\n\nLocal tweak.\n"))
        self.assertEqual(child_skill.stale(self.repo, self.child)["hand_edited_blocks"], ["rules"])
        self.spec["rules"][0]["selection"] = "enabled"
        refused = self.render()
        self.assertEqual(refused["status"], "error")
        self.assertIn("rules", refused["errors"][0])
        self.assertIn("Local tweak.", skill.read_text())
        accepted = self.render(overwrite=["rules"])
        self.assertEqual(accepted["status"], "ok")
        self.assertNotIn("Local tweak.", skill.read_text())

    def test_frontmatter_keeps_foreign_keys_and_drops_parent_dependency(self):
        self.render()
        skill = self.child / "SKILL.md"
        skill.write_text(skill.read_text().replace("metadata:\n", "license: MIT\nmetadata:\n  owner: data-team\n"
                                                   "  requires: other-skill@^2.0.0, code-smell-monitor@^1.1.0\n"))
        self.render()
        front, _ = child_skill.read_frontmatter(skill.read_text())
        self.assertEqual(front["license"], "MIT")
        self.assertEqual(front["metadata"]["owner"], "data-team")
        self.assertEqual(front["metadata"]["requires"], "other-skill@^2.0.0")

    def test_spec_validation_rejects_unsupported_claims(self):
        spec = json.loads(json.dumps(self.spec))
        spec["constraints"][0]["sources"] = ["docs/missing.md", "../outside.md"]
        spec["rules"][0]["enforcement"] = "configured"
        spec["packages"][0]["stacks"].append("cobol-99")
        spec["packages"][1]["scopes"][0]["paths"] = ["src/demo"]
        spec["detectors"] = [{"id": "n1", "command": "node x.js", "covers": "n+1", "fixtures": {"positive": ["a"]}}]
        errors = "\n".join(child_skill.validate_spec(spec, self.repo))
        for expected in ("docs/missing.md does not exist", "outside the repository", "configured requires config",
                         "unknown stack 'cobol-99'", "outside package root", "positive and negative fixtures"):
            self.assertIn(expected, errors)
        self.assertEqual(self.render(spec)["status"], "error")
        self.assertFalse(self.child.exists())

    def test_existing_unmanaged_skill_is_never_overwritten(self):
        write(self.child / "SKILL.md", "---\nname: demo-app-code-smell-monitor\ndescription: hand written\n---\nmine\n")
        result = self.render()
        self.assertEqual(result["status"], "error")
        self.assertIn("without csm markers", result["errors"][0])
        self.assertIn("mine", (self.child / "SKILL.md").read_text())

    def test_read_only_repository_requires_dry_run(self):
        spec_file = Path(self.tmp.name) / "spec.json"
        spec_file.write_text(json.dumps(self.spec))
        with mock.patch.object(child_skill.os, "access", return_value=False):
            self.assertEqual(child_skill.main(["render", "--repo", str(self.repo), "--spec", str(spec_file)]), 2)
            out = Path(self.tmp.name) / "preview"
            self.assertEqual(child_skill.main(["render", "--repo", str(self.repo), "--spec", str(spec_file),
                                               "--dry-run", str(out)]), 0)
        self.assertFalse(self.child.exists())
        self.assertTrue((out / "demo-app-code-smell-monitor/SKILL.md").is_file())

    def test_copied_toolkit_edits_and_updates_are_reported(self):
        self.render()
        report = child_skill.stale(self.repo, self.child)
        self.assertEqual(report["status"], "fresh")
        self.assertFalse(report["update_available"]["available"])
        copy = self.child / "references/tool_matrix.md"
        copy.write_text(copy.read_text() + "\nlocal note\n")
        report = child_skill.stale(self.repo, self.child)
        self.assertEqual(report["status"], "fresh")
        self.assertEqual(report["modified_copies"], ["references/tool_matrix.md"])
        self.assertFalse(report["update_available"]["available"])
        refused = self.render()
        self.assertEqual(refused["status"], "error")
        self.assertIn("references/tool_matrix.md", refused["errors"][0])
        self.assertEqual(self.render(overwrite=["copies"])["written"], ["references/tool_matrix.md"])
        self.assertEqual(child_skill.stale(self.repo, self.child)["modified_copies"], [])
        newer = Path(self.tmp.name) / "newer_tool_matrix.md"
        newer.write_text("updated upstream guide\n")
        sources = dict(child_skill.copied_sources(self.spec), **{"references/tool_matrix.md": newer})
        with mock.patch.object(child_skill, "copied_sources", return_value=sources):
            update = child_skill.stale(self.repo, self.child)["update_available"]
            self.assertEqual((update["available"], update["files"]), (True, ["references/tool_matrix.md"]))
            self.assertEqual(self.render()["written"], ["references/tool_matrix.md", "provenance.json"])
        self.assertEqual(copy.read_text(), "updated upstream guide\n")

    def test_renamed_and_retired_blocks_from_older_children(self):
        self.render()
        skill = self.child / "SKILL.md"
        text = skill.read_text()
        old_toolkit = child_skill.MANAGED_RE.search(text[text.index("managed=toolkit") - 20:]).group(0)
        legacy = text.replace(old_toolkit, "<!-- csm:begin managed=upstream -->\n## Shared analyzers\n\nold\n"
                                           "<!-- csm:end managed=upstream -->\n\n<!-- csm:begin managed=retired -->\nx\n"
                                           "<!-- csm:end managed=retired -->")
        skill.write_text(legacy)
        provenance = json.loads((self.child / "provenance.json").read_text())
        provenance["blocks"].update({"upstream": child_skill.sha("## Shared analyzers\n\nold\n"), "retired": child_skill.sha("x\n")})
        (self.child / "provenance.json").write_text(json.dumps(provenance))
        self.assertEqual(self.render()["status"], "ok")
        self.assertEqual(skill.read_text(), text)

    def test_agent_owned_gaps_factual_detector_columns_and_advisory_warnings(self):
        self.spec["data_access"]["query_apis"][0]["descriptor"] = {"entry": {"methods": ["from"]}, "read": ["select"]}
        self.spec["data_access"]["query_apis"].append({"name": "orm", "call": "db.table(t)", "sources": ["src/demo/api.py"],
                                                       "packages": ["."], "descriptor": {"entry": {"methods": ["table"]}}})
        self.spec["data_access"]["query_apis"].append({"name": "raw", "call": "cursor.execute(sql)", "sources": ["src/demo/api.py"]})
        self.spec["data_access"]["entrypoints"].append({"name": "api", "paths": ["src/demo/api.py"]})
        self.spec["gaps"] = []
        self.spec.pop("toolchain")  # legacy spec: free-text gaps only, no per-area coverage table
        result = self.render()
        self.assertEqual(result["status"], "ok")
        warnings_text = "\n".join(result["warnings"])
        for expected_area in ("stack tools:go", "data access: orm in .", "data access: raw", "data access entrypoint api"):
            self.assertIn(expected_area, warnings_text)
        text = (self.child / "SKILL.md").read_text()
        coverage = text[text.index("managed=coverage"):text.index("csm:end managed=coverage")]
        self.assertIn("No repository-specific coverage gaps recorded in spec", coverage)
        self.assertNotIn("| stack tools:go |", coverage)
        self.assertNotIn("cover the selected rules", text)
        self.assertIn("| db | `db.from(table).select()` | limit | — | scripts/data_access.cjs (web); . unanalyzed (non-JS/TS) |", text)
        self.assertIn("| orm | `db.table(t)` | — | — | none (JS/TS detector only) |", text)
        self.assertIn("| raw | `cursor.execute(sql)` | — | — | none (no descriptor) |", text)
        self.assertIn("| api | src/demo/api.py | no (see coverage gaps) |", text)
        self.assertIn("| Home | web/src/pages/Home.tsx | yes |", text)
        # Once the agent records repo-specific gaps in spec.gaps, warnings disappear and SKILL.md renders only spec.gaps
        self.spec["gaps"] = [
            {"area": "go CLI in tools", "reason": "tools/ uses Go; run go vet separately."},
            {"area": "python orm & raw SQL in api", "reason": "src/demo/api.py (orm, raw, api entrypoint) is Python outside JS/TS data_access.cjs."},
        ]
        refreshed = self.render()
        self.assertEqual(refreshed["warnings"], [])
        updated_cov = (self.child / "SKILL.md").read_text().split("managed=coverage")[1]
        self.assertIn("| go CLI in tools |", updated_cov)
        self.assertIn("| python orm & raw SQL in api |", updated_cov)
        self.assertNotIn("| stack tools:go |", updated_cov)

    def test_frontmatter_lists_and_unknown_keys_survive_refresh_verbatim(self):
        self.render()
        skill = self.child / "SKILL.md"
        extra = "allowed-tools:\n  - Bash\n  - Read\nlicense: MIT\n"
        skill.write_text(skill.read_text().replace("metadata:\n", extra + "metadata:\n  owner: data-team\n", 1))
        before = skill.read_text()
        self.render()
        after = skill.read_text()
        self.assertEqual(after, before)
        front, _ = child_skill.read_frontmatter(after)
        self.assertEqual(front["allowed-tools"], ["Bash", "Read"])

    def test_validate_rejects_any_reference_to_parent_files(self):
        self.render()
        skill = self.child / "SKILL.md"
        clean = skill.read_text()
        for reference in (f"python3 {HERE}/scripts/code_smell_monitor.py", "~/.agents/skills/code-smell-monitor/scripts/x.py",
                          "See ~/.agents/skills/code-smell-monitor/evals/evals.json"):
            skill.write_text(clean + "\n" + reference + "\n")
            errors = child_skill.validate_child(self.repo, self.child)["errors"]
            self.assertTrue(any("refers to the code-smell-monitor skill" in error for error in errors), reference)
        # Hidden report dir `.code-smell-monitor/evals-web-eval-web` must never be misread as parent `code-smell-monitor/evals`
        skill.write_text(clean + "\n--out .code-smell-monitor/evals-web-eval-web\n")
        self.assertTrue(child_skill.validate_child(self.repo, self.child)["valid"])
        skill.write_text(clean)
        write(self.child / "detectors/run.sh", "node ~/.claude/skills/code-smell-monitor/scripts/data_access.cjs\n")
        self.assertFalse(child_skill.validate_child(self.repo, self.child)["valid"])

    def test_new_governing_documents_make_constraints_stale(self):
        self.render()
        write(self.repo / "docs/adr/0002-ban-direct-queries.md", "Status: accepted\n")
        report = child_skill.stale(self.repo, self.child)
        self.assertEqual(report["status"], "stale")
        self.assertIn("constraints", report["affected_blocks"])
        self.assertEqual(report["structure_changes"]["governing_docs"]["added"], ["docs/adr/0002-ban-direct-queries.md"])
        write(self.repo / "web/CLAUDE.md", "notes\n")
        self.assertIn("web/CLAUDE.md", child_skill.stale(self.repo, self.child)["structure_changes"]["governing_docs"]["added"])

    def test_older_provenance_without_governing_docs_is_not_falsely_stale(self):
        self.render()
        provenance = json.loads((self.child / "provenance.json").read_text())
        del provenance["discovery"]["governing_docs"]
        (self.child / "provenance.json").write_text(json.dumps(provenance))
        self.assertEqual(child_skill.stale(self.repo, self.child)["status"], "fresh")

    def test_unwritable_skills_directory_is_an_error_not_a_crash(self):
        if os.geteuid() == 0:
            self.skipTest("root ignores write permissions")
        skills = self.repo / ".agents/skills"
        skills.chmod(0o555)
        try:
            result = self.render()
        finally:
            skills.chmod(0o755)
        self.assertEqual(result["status"], "error")
        self.assertIn("cannot write the child", result["errors"][0])

    def test_child_leaves_no_bytecode_and_ignores_caches(self):
        self.render()
        self.assertEqual((self.child / ".gitignore").read_text(), "__pycache__/\n.tools\n")
        subprocess.run([sys.executable, str(self.child / "scripts/code_smell_monitor.py"), "--repo", ".", "--scope",
                        "src/demo", "--install", "never", "--out", ".code-smell-monitor/x"], cwd=self.repo, capture_output=True)
        subprocess.run([sys.executable, str(self.child / "scripts/monitor_freshness.py"), "--repo", ".", "--child",
                        str(self.child)], cwd=self.repo, capture_output=True)
        child_skill.validate_child(self.repo, self.child, run_fixtures=True)
        self.assertEqual(list(self.child.rglob("__pycache__")), [])
        (self.child / "scripts/__pycache__").mkdir()
        self.assertIn("scripts/__pycache__", self.render()["removed"])

    def test_mixed_stack_package_and_repo_scripts_pass_validation(self):
        write(self.repo / "web/scripts/sync.py", "db.table('rooms').select('*').execute()\n")
        write(self.repo / "scripts/deploy.py", "print('deploy')\n")
        self.spec["data_access"]["query_apis"][0]["descriptor"] = {"entry": {"methods": ["from"]}, "read": ["select"]}
        self.spec["data_access"]["entrypoints"].append({"name": "sync", "paths": ["web/scripts/sync.py"]})
        uncovered = self.render()
        self.assertEqual(uncovered["status"], "error")
        self.assertTrue(any(error.startswith("coverage: web / python / ") for error in uncovered["errors"]), uncovered)
        cover_with_gaps(self.spec, self.repo)
        result = self.render()
        self.assertEqual(result["status"], "ok", result)
        self.assertTrue(any("data access in web (python)" in w for w in result["warnings"]))
        self.assertTrue(any("data access entrypoint sync" in w for w in result["warnings"]))
        text = (self.child / "SKILL.md").read_text()
        self.assertIn("| sync | web/scripts/sync.py | no (see coverage gaps) |", text)
        # Cite both web/scripts/sync.py and scripts/deploy.py in manual exceptions; validate_child must pass (AC1)
        skill = self.child / "SKILL.md"
        skill.write_text(text.replace(
            "|---|---|---|---|---|---|\n<!-- csm:end manual=exceptions -->",
            "|---|---|---|---|---|---|\n| EX1 | web/scripts/sync.py | manual | run via python3 scripts/deploy.py | ops | 2027 |\n<!-- csm:end manual=exceptions -->"
        ))
        validation = child_skill.validate_child(self.repo, self.child)
        self.assertTrue(validation["valid"], validation)

    def without_root_package(self):
        (self.repo / "pyproject.toml").unlink()
        self.spec["packages"] = [package for package in self.spec["packages"] if package["root"] != "."]
        self.spec["toolchain"] = [entry for entry in self.spec["toolchain"] if entry["package"] != "."]
        self.spec["gaps"] = [gap for gap in self.spec["gaps"] if gap.get("package") != "."]
        self.spec["analyzers"] = [item for item in self.spec["analyzers"] if item["config"] != "pyproject.toml"]

    def test_discover_cli_emits_gap_candidates_and_extension_counts(self):
        self.without_root_package()
        write(self.repo / "admin/package.json", "{}")
        write(self.repo / "admin/index.ts", "export {};\n")
        write(self.repo / "skills/notes/SKILL.md", "---\nname: notes\ndescription: x\n---\n")
        write(self.repo / "loose/tool.ts", "export {};\n")
        proc = subprocess.run([sys.executable, str(HERE / "scripts/child_skill.py"), "discover", "--repo", str(self.repo)],
                              capture_output=True, text=True, check=True)
        payload = json.loads(proc.stdout)
        self.assertIn(".ts", payload["extension_counts"])
        areas = {item["area"] for item in payload["gap_candidates"]}
        self.assertTrue({"stack tools:go", "skill folders", "typescript outside package roots"} <= areas, areas)
        self.spec["gaps"] = [gap for gap in self.spec["gaps"] if gap.get("package")]  # keep per-area coverage gaps
        result = self.render()
        warn_text = "\n".join(result["warnings"])
        for area in ("stack tools:go", "package admin", "skill folders", "typescript outside package roots"):
            self.assertIn(area, warn_text)

    def test_draft_placeholders_are_rejected(self):
        draft = child_skill.draft_spec(child_skill.discover(self.repo))
        errors = child_skill.validate_spec(draft, self.repo)
        self.assertTrue(any("replace the draft placeholder" in error for error in errors), errors)

    def test_frontmatter_round_trip_nested_lists_comments_and_discovery(self):
        self.render()
        skill = self.child / "SKILL.md"
        body = skill.read_text().split("\n---\n", 1)[1]
        # 1) Deeper-indented nested list + comment containing colon + block scalar with blank line
        skill.write_text(
            "---\nname: x\ndescription: >-\n  Scoped review: details\n\n  second para\n"
            "# team note: preserve this comment\n"
            "metadata:\n    owner: data-team # inline comment: ok\n    notes: |\n      line one: a\n\n      line two: b\n"
            "    requires:\n      - other@^1.0.0\n      - code-smell-monitor@^1.1.0\n    generated-by: old\n---\n" + body
        )
        self.assertEqual(self.render()["status"], "ok")
        text = skill.read_text()
        self.assertIn("# team note: preserve this comment", text)
        self.assertIn("    notes: |\n      line one: a\n\n      line two: b", text)
        self.assertIn("    requires:\n      - other@^1.0.0", text)
        self.assertNotIn("code-smell-monitor@", text)
        front, _ = child_skill.read_frontmatter(text)
        self.assertIsInstance(front["metadata"], dict)
        self.assertEqual(front["metadata"]["owner"], "data-team")
        self.assertEqual(front["metadata"]["notes"], "line one: a\n\nline two: b")
        self.assertEqual(front["metadata"]["requires"], ["other@^1.0.0"])
        self.assertEqual(child_skill.discover(self.repo)["existing_children"], [".agents/skills/demo-app-code-smell-monitor"])
        self.assertTrue(child_skill.validate_child(self.repo, self.child)["valid"])

        # 2) Flush-indented nested list (`indent == child_key_indent`) + multi-line forbidden requires check
        skill.write_text(
            "---\nname: demo-app-code-smell-monitor\ndescription: y\nmetadata:\n  owner: ops\n  requires:\n"
            "  - other@^1.0.0\n  - code-smell-monitor@^1.1.0\n  generated-by: code-smell-monitor child_skill.py (csm-child/1)\n---\n" + body
        )
        val_before = child_skill.validate_child(self.repo, self.child)
        self.assertFalse(val_before["valid"])
        self.assertTrue(any("metadata.requires must not declare code-smell-monitor" in e for e in val_before["errors"]))
        self.assertEqual(child_skill.discover(self.repo)["existing_children"], [".agents/skills/demo-app-code-smell-monitor"])
        self.assertEqual(self.render()["status"], "ok")
        front_flush, _ = child_skill.read_frontmatter(skill.read_text())
        self.assertEqual(front_flush["metadata"]["requires"], ["other@^1.0.0"])
        self.assertEqual(front_flush["metadata"]["owner"], "ops")

        # 3) Inline flow map in metadata + mixed 4-space/2-space metadata indentation are accepted (relaxed regulation)
        skill.write_text("---\nname: x\ndescription: y\nmetadata: {owner: data-team, requires: code-smell-monitor@^1.1.0}\n---\n" + body)
        self.assertEqual(self.render()["status"], "ok")
        front_flow, _ = child_skill.read_frontmatter(skill.read_text())
        self.assertEqual(front_flow["metadata"]["owner"], "data-team")
        self.assertNotIn("requires", front_flow["metadata"])
        skill.write_text("---\nname: demo-app-code-smell-monitor\ndescription: y\nmetadata:\n    owner: a\n  generated-by: code-smell-monitor child_skill.py (csm-child/1)\n---\n" + body)
        self.assertTrue(child_skill.validate_child(self.repo, self.child)["valid"])
        self.assertEqual(self.render()["status"], "ok")

    def test_validate_rejects_external_copied_scripts_and_env_home(self):
        self.render()
        skill = self.child / "SKILL.md"
        clean = skill.read_text()
        for line in ('python3 "$CSM_HOME"/scripts/code_smell_monitor.py --repo .',
                     "node ${TOOLS}/scripts/data_access.cjs",
                     "python3 ../other/scripts/monitor_freshness.py"):
            skill.write_text(clean + "\n" + line + "\n")
            errors = child_skill.validate_child(self.repo, self.child)["errors"]
            self.assertTrue(any("not this child's own script" in error for error in errors), line)
        skill.write_text(clean + "\nCODE_SMELL_MONITOR_HOME=/tmp/x\n")
        self.assertFalse(child_skill.validate_child(self.repo, self.child)["valid"])

    def test_changed_governing_document_marks_constraints_stale(self):
        write(self.repo / "docs/adr/0003-proposal.md", "Status: proposed\n")
        self.render()
        write(self.repo / "docs/adr/0003-proposal.md", "Status: accepted\n")
        report = child_skill.stale(self.repo, self.child)
        self.assertEqual(report["structure_changes"]["governing_docs"]["modified"], ["docs/adr/0003-proposal.md"])
        self.assertIn("constraints", report["affected_blocks"])

    def test_new_unowned_source_directories_mark_coverage_stale(self):
        self.without_root_package()
        self.render()
        write(self.repo / "jobs/nightly.ts", "export {};\n")
        report = child_skill.stale(self.repo, self.child)
        self.assertIn("unowned_sources", report["structure_changes"])
        self.assertIn("coverage", report["affected_blocks"])

    def test_component_files_are_discovered_and_warned_when_unmentioned(self):
        write(self.repo / "web/src/pages/Rooms.vue", "<script setup>supabase.from('rooms').select('*')</script>\n")
        self.spec["data_access"]["query_apis"][0]["descriptor"] = {"entry": {"methods": ["from"]}, "read": ["select"]}
        inventory = child_skill.discover(self.repo)
        self.assertIn("web:vue", inventory["unsupported"])
        result = self.render()
        warn_text = "\n".join(result["warnings"])
        self.assertIn("stack web:vue", warn_text)
        self.assertIn("data access in web (vue)", warn_text)

    def test_placeholder_check_allows_ordinary_mentions_of_todo(self):
        self.spec["rules"][0]["reason"] = "Track TODO comments left in page loaders"
        self.assertEqual(child_skill.validate_spec(self.spec, self.repo), [])
        self.spec["rules"][0]["reason"] = "TODO: explain"
        self.assertTrue(child_skill.validate_spec(self.spec, self.repo))

    def test_prose_reference_to_parent_skill_file_is_rejected(self):
        self.render()
        skill = self.child / "SKILL.md"
        skill.write_text(skill.read_text() + "\nSee ~/.agents/skills/code-smell-monitor/SKILL.md for details.\n")
        self.assertFalse(child_skill.validate_child(self.repo, self.child)["valid"])

    def test_other_ecosystems_are_discovered_and_structural_changes_mark_stale(self):
        write(self.repo / "mobile/pubspec.yaml", "name: app\n")
        write(self.repo / "mobile/lib/main.dart", "void main() {}\n")
        write(self.repo / "native/CMakeLists.txt", "project(x)\n")
        write(self.repo / "native/src/core.cpp", "int main() {}\n")
        write(self.repo / "desktop/App.csproj", "<Project/>\n")
        write(self.repo / "desktop/Program.cs", "class P {}\n")
        inventory = child_skill.discover(self.repo)
        self.assertTrue({"mobile:dart", "native:cpp", "desktop:csharp"} <= set(inventory["unsupported"]), inventory["unsupported"])
        result = self.render()
        warn_text = "\n".join(result["warnings"])
        for area in ("stack mobile:dart", "stack native:cpp", "stack desktop:csharp"):
            self.assertIn(area, warn_text)
        write(self.repo / "server/mix.exs", "defmodule X do end\n")
        report = child_skill.stale(self.repo, self.child)
        self.assertIn("server", report["structure_changes"]["package_roots"]["added"])

    def test_noise_free_discovery_and_structural_freshness(self):
        self.without_root_package()
        self.render()
        self.assertEqual(child_skill.stale(self.repo, self.child)["status"], "fresh")
        # Everyday config, dotfiles, Dockerfiles, .pyi stubs, .specify scaffolding, shell scripts, and tests stay fresh
        write(self.repo / ".env.local", "SECRET=1\n")
        write(self.repo / "Dockerfile.dev", "FROM node:20\n")
        write(self.repo / ".gitignore", "dist/\n")
        write(self.repo / "web/src/types.pyi", "def f() -> int: ...\n")
        write(self.repo / ".specify/integrations/codex/update.ps1", "Write-Host ok\n")
        write(self.repo / "scripts/deploy.sh", "#!/bin/sh\necho ok\n")
        write(self.repo / "web/src/services/test_aiService.py", "def test_ok(): pass\n")
        inventory = child_skill.discover(self.repo)
        self.assertNotIn("unclassified_extensions", inventory)
        web_pkg = next(item for item in inventory["packages"] if item["root"] == "web")
        self.assertEqual(web_pkg["stacks"], ["javascript", "typescript"])
        self.assertEqual(web_pkg["unsupported"], [])
        self.assertEqual(inventory["unowned_sources"], {"python": {"files": 1, "dirs": ["src"]}})
        self.assertEqual(child_skill.stale(self.repo, self.child)["status"], "fresh")

    def test_python_and_node_extension_and_exclusion_parity(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        proc = subprocess.run(
            [node, "-e",
             "const m = require('./scripts/data_access.cjs');"
             "const samples = ['src/test_aiService.py', 'src/__tests__/a.test.ts', 'pkg/foo_test.go', 'src/app.ts', 'src/job.py'];"
             "console.log(JSON.stringify({js: m.JS_TS_EXTENSIONS, other: m.OTHER_LANGUAGES, stubs: m.TYPE_STUB_EXTENSIONS,"
             " aux: m.AUXILIARY_SCRIPT_EXTENSIONS, testMatches: Object.fromEntries(samples.map(s => [s, m.TEST_FILE.test(s)]))}));"],
            cwd=HERE, capture_output=True, text=True, check=True,
        )
        exported = json.loads(proc.stdout)
        self.assertEqual(set(exported["js"]), child_skill.JS_TS_EXTENSIONS)
        self.assertEqual(set(exported["stubs"]), child_skill.TYPE_STUB_EXTENSIONS)
        self.assertEqual(set(exported["aux"]), child_skill.AUXILIARY_SCRIPT_EXTENSIONS)
        py_other = {ext: lang for ext, lang in child_skill.EXTENSIONS.items()
                    if ext not in child_skill.JS_TS_EXTENSIONS and lang != "sql"}
        self.assertEqual(exported["other"], py_other)
        for sample, node_matched in exported["testMatches"].items():
            self.assertEqual(bool(child_skill.TEST_FILE_RE.search(sample)), node_matched, sample)

    def test_yaml_block_scalars_in_metadata_are_kept_and_valid(self):
        self.render()
        skill = self.child / "SKILL.md"
        text = skill.read_text().replace("metadata:\n", "metadata:\n  notes: |\n    first line\n    second line\n", 1)
        skill.write_text(text)
        self.assertEqual(self.render()["status"], "ok")
        self.assertIn("  notes: |\n    first line\n    second line\n", skill.read_text())
        self.assertTrue(child_skill.validate_child(self.repo, self.child)["valid"])

    def test_legacy_child_files_are_removed_on_refresh(self):
        self.render()
        provenance = json.loads((self.child / "provenance.json").read_text())
        legacy = "references/calls/code-smell-monitor/root-api.json"
        write(self.child / legacy, "{}")
        provenance["generated"].append(legacy)
        (self.child / "provenance.json").write_text(json.dumps(provenance))
        self.assertIn(legacy, self.render()["removed"])

    def test_git_inventory_respects_ignore(self):
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        write(self.repo / ".gitignore", "generated/\n")
        write(self.repo / "generated/package.json", "{}")
        roots = [item["root"] for item in child_skill.discover(self.repo)["packages"]]
        self.assertNotIn("generated", roots)
        self.assertIn("web", roots)

    def test_local_detectors_render_manifest_and_fixture_checks(self):
        import test_local_detectors as toy
        detectors = self.child / "detectors"
        write(detectors / "detector.py", toy.DETECTOR)
        write(self.child / "fixtures/positive/a.py", "db.table('t').select('*')\n")
        write(self.child / "fixtures/negative/a.py", "db.table('t').select('*').limit(5)\n")
        rel = ".agents/skills/demo-app-code-smell-monitor"
        self.spec["detectors"] = [dict(toy.detector(), path=f"{rel}/detectors/detector.py", packages=["."],
                                       fixtures={"positive": [f"{rel}/fixtures/positive"],
                                                 "negative": [f"{rel}/fixtures/negative"]})]
        self.assertEqual(self.render()["status"], "ok")
        manifest = json.loads((detectors / "root.json").read_text())
        self.assertEqual(manifest["schema"], "csm-detectors/1")
        web = json.loads((detectors / "web.json").read_text())  # no detectors, but it carries the builtin selection
        self.assertEqual(web["detectors"], [])
        self.assertIn("js-eslint", [item["tool"] for item in web["builtin"]])
        text = (self.child / "SKILL.md").read_text()
        self.assertIn(f"--local-detectors {rel}/detectors/root.json", text)
        validation = child_skill.validate_child(self.repo, self.child, run_fixtures=True)
        self.assertTrue(validation["valid"], validation)
        self.assertEqual([check["ok"] for check in validation["fixture_checks"]], [True, True])
        write(self.child / "fixtures/negative/a.py", "db.table('t').select('*')\n")
        self.assertFalse(child_skill.validate_child(self.repo, self.child, run_fixtures=True)["valid"])
        self.assertEqual(child_skill.stale(self.repo, self.child)["status"], "fresh")
        write(detectors / "detector.py", toy.DETECTOR + "\n# changed\n")
        self.assertEqual(child_skill.stale(self.repo, self.child)["affected_blocks"], ["detectors"])
        self.spec["detectors"] = []
        self.render()
        remaining = [item["id"] for item in json.loads((detectors / "root.json").read_text())["detectors"]]
        self.assertNotIn(toy.detector()["id"], remaining)  # catalog tools selected for "." stay in the manifest
        self.assertTrue((detectors / "detector.py").is_file())

    def test_query_api_descriptors_enable_shared_data_access_detector(self):
        write(self.repo / "web/traces/home.json", "{}")
        self.spec["data_access"]["query_apis"][0]["descriptor"] = {
            "entry": {"methods": ["from"]}, "resource_arg": 0, "read": ["select"], "bounds": ["limit", "range", "single"]}
        self.spec["data_access"]["observations"] = [{"file": "web/src/pages/Home.tsx", "line": 1, "kind": "unbounded_read",
                                                     "source": "web/traces/home.json", "summary": "trace shows full read"}]
        self.assertEqual(self.render()["status"], "ok")
        detectors = self.child / "detectors"
        self.assertTrue({"web.json", "web.query-apis.json"} <= {path.name for path in detectors.iterdir()})
        self.spec["data_access"]["query_apis"][0]["packages"] = ["."]
        self.assertEqual(self.render()["removed"], ["detectors/web.query-apis.json"])
        self.assertEqual([item["id"] for item in json.loads((detectors / "web.json").read_text())["detectors"]], [])
        self.spec["data_access"]["query_apis"][0]["packages"] = ["web"]
        self.render()
        manifest = json.loads((detectors / "web.json").read_text())["detectors"][0]
        self.assertEqual((manifest["id"], manifest["shared"]), ("data-access", True))
        self.assertIn("{scripts}/data_access.cjs", manifest["command"])
        descriptors = json.loads((detectors / "web.query-apis.json").read_text())
        self.assertEqual(descriptors["observations"][0]["file"], "src/pages/Home.tsx")
        text = (self.child / "SKILL.md").read_text()
        self.assertIn("The `data-access` detector (`scripts/data_access.cjs`)", text)
        self.assertIn("web/traces/home.json", text)
        validation = child_skill.validate_child(self.repo, self.child, run_fixtures=True)
        self.assertTrue(validation["valid"], validation)
        self.assertEqual(validation["fixture_checks"], [])
        write(self.repo / "web/traces/home.json", '{"changed": true}')
        self.assertIn("data-access", child_skill.stale(self.repo, self.child)["affected_blocks"])
        bad = json.loads(json.dumps(self.spec))
        bad["data_access"]["query_apis"][0]["descriptor"] = {"entry": {}}
        bad["data_access"]["observations"][0]["source"] = "web/traces/missing.json"
        errors = "\n".join(child_skill.validate_spec(bad, self.repo))
        self.assertIn("methods or functions required", errors)
        self.assertIn("missing.json does not exist", errors)

    def test_every_package_part_and_area_needs_a_tool_or_a_gap(self):
        inventory = child_skill.discover(self.repo)
        self.assertEqual(child_skill.validate_spec(self.spec, self.repo, inventory), [])
        gap = next(item for item in self.spec["gaps"] if item.get("part") == "react" or item.get("package") == "web")
        self.spec["gaps"].remove(gap)
        errors = "\n".join(child_skill.validate_spec(self.spec, self.repo, inventory))
        self.assertIn(f"coverage: {gap['package']} / {gap['part']} / {gap['area']} is uncovered", errors)
        self.spec["gaps"].append(gap)
        entry = next(item for item in self.spec["toolchain"] if item["package"] == "web")
        self.spec["toolchain"].remove(entry)
        errors = "\n".join(child_skill.validate_spec(self.spec, self.repo, inventory))
        self.assertIn("is uncovered: select one of", errors)
        self.assertIn(entry["tool"], errors)

    def test_local_tools_need_repository_policy_and_runtime_tools_need_approval(self):
        inventory = child_skill.discover(self.repo)
        write(self.repo / "tools/lint/fixtures/bad.go", "package main\n")
        write(self.repo / "tools/lint/fixtures/good.go", "package main\n")
        tool = {"id": "go-house-lint", "areas": ["static_safety"], "mode": "static", "maturity": "experimental",
                "applies_to": {"languages_any": ["go"]}, "install": {"method": "system", "bin": "golint-house"},
                "run": ["{bin}", "{scope_paths}"], "output": "sarif",
                "fixtures": {"positive": ["tools/lint/fixtures/bad.go"], "negative": ["tools/lint/fixtures/good.go"]}}
        self.spec["local_tools"] = [tool]
        errors = "\n".join(child_skill.validate_spec(self.spec, self.repo, inventory))
        self.assertIn("local_tools[0].policy: statement and sources", errors)
        tool["policy"] = {"statement": "AGENTS.md allows repository lint tools", "sources": ["AGENTS.md", "docs/missing.md"]}
        errors = "\n".join(child_skill.validate_spec(self.spec, self.repo, inventory))
        self.assertIn("docs/missing.md does not exist", errors)
        tool["policy"]["sources"] = ["AGENTS.md"]
        self.assertEqual(child_skill.validate_spec(self.spec, self.repo, inventory), [])
        self.spec["local_tools"].append({**tool, "id": "lizard"})
        self.assertIn("lizard is a catalog tool", "\n".join(child_skill.validate_spec(self.spec, self.repo, inventory)))
        runtime = {**tool, "id": "query-counter", "mode": "runtime", "areas": ["data_access"],
                   "applies_to": {"languages_any": ["python"]}}
        self.spec["local_tools"] = [tool, runtime]
        errors = "\n".join(child_skill.validate_spec(self.spec, self.repo, inventory))
        self.assertIn("local_tools[1].decision: question, reads and risks required", errors)
        runtime["decision"] = {"question": "Add a query counter to the pytest config?", "reads": "Query counts per test.",
                               "risks": "Edits conftest.py.", "requires": ["edits"]}
        self.spec["toolchain"].append({"tool": "query-counter", "package": "."})
        errors = "\n".join(child_skill.validate_spec(self.spec, self.repo, inventory))
        self.assertIn("runtime tool query-counter cannot run in scope commands", errors)
        self.spec["toolchain"].pop()
        self.spec["runtime_checks"] = [{"tool": "query-counter", "package": ".", "approved_by": "me", "edits": []}]
        self.assertIn("use decision: approved", "\n".join(child_skill.validate_spec(self.spec, self.repo, inventory)))
        self.spec["runtime_checks"] = [{"tool": "query-counter", "package": ".", "decision": "approved"}]
        errors = "\n".join(child_skill.validate_spec(self.spec, self.repo, inventory))
        self.assertIn("runtime_checks[0].decided_by: required", errors)
        self.assertIn("runtime_checks[0].edits: list", errors)
        self.spec["runtime_checks"] = [{"tool": "query-counter", "package": ".", "decision": "approved",
                                        "decided_by": "repo owner in chat", "decided_on": "2026-12-07", "edits": ["pyproject.toml"]}]
        self.assertEqual(child_skill.validate_spec(self.spec, self.repo, inventory), [])

    def test_live_database_checks_are_a_human_decision(self):
        write(self.repo / "web/supabase/migrations/001.sql", "create table t (id int);\n")
        inventory = child_skill.discover(self.repo)
        draft = child_skill.draft_spec(inventory)
        pending = [entry for entry in draft["runtime_checks"] if entry["tool"] == "postgres-live-query-review"]
        self.assertEqual(pending, [{"tool": "postgres-live-query-review", "package": "web", "parts": ["postgres-sql"], "decision": "pending"}])
        self.assertFalse([gap for gap in draft["gaps"] if gap.get("part") == "postgres-sql" and gap["area"] == "data_access"])
        self.assertIn("sql-complexity", [entry["tool"] for entry in draft["toolchain"] if entry["package"] == "web"])
        self.spec["toolchain"] = [entry for entry in draft["toolchain"] if entry["package"] in ("web", ".")]
        self.spec["gaps"] = [gap for gap in self.spec["gaps"] if not gap.get("part")]
        self.spec["runtime_checks"] = pending
        cover_with_gaps(self.spec, self.repo)
        self.assertEqual(child_skill.validate_spec(self.spec, self.repo, inventory), [])
        row = next(item for item in child_skill.coverage_matrix(self.spec, inventory)
                   if item["part"] == "postgres-sql" and item["area"] == "data_access")
        self.assertEqual((row["tools"], row["pending_decision"]), ([], ["postgres-live-query-review"]))
        self.assertEqual(self.render()["status"], "ok")
        text = (self.child / "SKILL.md").read_text()
        self.assertIn("### Decisions for a human", text)
        self.assertIn("May reviews connect to a live Postgres database", text)
        self.assertIn("awaiting decision", text)
        self.assertNotIn("psql", text)  # no commands until a human approves
        self.assertIn("awaiting a human decision", "\n".join(child_skill.validate_child(self.repo, self.child)["warnings"]))
        # The agent cannot approve on its own: approval needs who, when, target and an env var NAME.
        self.spec["runtime_checks"] = [{**pending[0], "decided_by": "agent"}]
        self.assertIn("a pending decision has no decided_by", "\n".join(child_skill.validate_spec(self.spec, self.repo, inventory)))
        self.spec["runtime_checks"] = [{**pending[0], "decision": "approved", "decided_by": "repo owner", "decided_on": "2026-12-07",
                                        "target": "local supabase", "connection_env": "postgres://user:pw@host/db"}]
        self.assertIn("NAME of an environment variable", "\n".join(child_skill.validate_spec(self.spec, self.repo, inventory)))
        self.spec["runtime_checks"][0]["connection_env"] = "CSM_DB_URL"
        self.assertEqual(child_skill.validate_spec(self.spec, self.repo, inventory), [])
        row = next(item for item in child_skill.coverage_matrix(self.spec, inventory)
                   if item["part"] == "postgres-sql" and item["area"] == "data_access")
        self.assertEqual(row["tools"], ["runtime:postgres-live-query-review"])
        self.render()
        text = (self.child / "SKILL.md").read_text()
        self.assertIn('psql "${CSM_DB_URL}"', text)
        self.assertNotIn("### Decisions for a human", text)
        self.spec["runtime_checks"] = [{**pending[0], "decision": "declined", "decided_by": "repo owner", "decided_on": "2026-12-07"}]
        errors = "\n".join(child_skill.validate_spec(self.spec, self.repo, inventory))
        self.assertIn("reason: required", errors)
        self.assertIn("postgres-sql / data_access is uncovered", errors)  # declined: the cell needs a written gap

    def test_a_cell_gap_can_be_marked_not_applicable(self):
        inventory = child_skill.discover(self.repo)
        gap = next(item for item in self.spec["gaps"] if item.get("part"))
        gap["not_applicable"] = True
        self.assertEqual(child_skill.validate_spec(self.spec, self.repo, inventory), [])
        row = next(item for item in child_skill.coverage_matrix(self.spec, inventory)
                   if (item["package"], item["part"], item["area"]) == (gap["package"], gap["part"], gap["area"]))
        self.assertTrue(row["not_applicable"])
        self.assertEqual(self.render()["status"], "ok")
        text = (self.child / "SKILL.md").read_text()
        self.assertIn("not applicable", text)
        self.assertIn(f"| {gap['package']} | {gap['part']} | {gap['area']} |", text)
        self.spec["gaps"].append({"area": "coupling", "reason": "x", "not_applicable": True})
        self.assertIn("name the package and part", "\n".join(child_skill.validate_spec(self.spec, self.repo, inventory)))
        self.spec["gaps"][-1] = {"area": "coupling", "reason": "x", "not_applicable": "yes"}
        self.assertIn("true or false", "\n".join(child_skill.validate_spec(self.spec, self.repo, inventory)))

    def test_a_block_added_by_a_newer_generator_is_inserted_in_document_order(self):
        self.assertEqual(self.render()["status"], "ok")
        skill = self.child / "SKILL.md"
        text = skill.read_text()
        begin, end = "<!-- csm:begin managed=toolchain -->", "<!-- csm:end managed=toolchain -->"
        older = text[:text.index(begin)] + text[text.index(end) + len(end):]
        skill.write_text(older)
        self.render()
        text = skill.read_text()
        later = [f"<!-- csm:begin managed={name} -->" for name in child_skill.BLOCKS[child_skill.BLOCKS.index("toolchain") + 1:]]
        following = min(text.index(marker) for marker in later if marker in text)
        self.assertLess(text.index(begin), following)
        self.assertGreater(text.index(begin), text.index("<!-- csm:begin managed=packages -->"))

    def test_polyglot_go_child_stack_selective_copies_and_sarif_detectors(self):
        go_repo = Path(self.tmp.name) / "go-orders"
        write(go_repo / "go.mod", "module example.com/orders\n\ngo 1.22\n")
        write(go_repo / "go.sum", "")
        write(go_repo / ".golangci.yml", "version: '2'\nlinters:\n  default: standard\n")
        write(go_repo / "sgconfig.yml", "ruleDirs:\n  - rules\n")
        write(go_repo / "AGENTS.md", "# Orders Service\nAll SQL queries inside loops are forbidden; use batch IN queries.\n")
        write(go_repo / "internal/store/orders.go",
              "package store\nfunc LoadOrders(db DB, ids []string) {\n  for _, id := range ids { db.Query(id) }\n}\n")
        subprocess.run(["git", "init", "-q"], cwd=go_repo, check=True)

        inv = child_skill.discover(go_repo)
        self.assertEqual([pkg["stacks"] for pkg in inv["packages"]], [["go"]])
        analyzers = {(item["path"], item["analyzer"]) for item in inv["analyzer_configs"]}
        self.assertTrue({(".golangci.yml", "golangci-lint"), ("sgconfig.yml", "ast-grep")} <= analyzers)

        child_rel = ".agents/skills/go-orders-code-smell-monitor"
        child_path = go_repo / child_rel
        sarif_rule = child_path / "detectors/go_loop_query.py"
        write(sarif_rule,
              "import json, sys\nfrom pathlib import Path\n"
              "results = []\n"
              "for arg in sys.argv[1:]:\n"
              "    t = Path(arg)\n"
              "    files = sorted(p for p in t.rglob('*.go') if p.is_file()) if t.is_dir() else [t]\n"
              "    for f in files:\n"
              "        txt = f.read_text()\n"
              "        if 'for ' in txt and 'db.Query(' in txt:\n"
              "            results.append({'ruleId': 'go-loop-query', 'level': 'warning',\n"
              "                            'message': {'text': 'db.Query called inside loop'},\n"
              "                            'locations': [{'physicalLocation': {'artifactLocation': {'uri': f.as_posix()},\n"
              "                                                                'region': {'startLine': 3}}}]})\n"
              "print(json.dumps({'version': '2.1.0', 'runs': [{'tool': {'driver': {'name': 'ast-grep'}}, 'results': results}]}))\n")
        write(child_path / "fixtures/pos/bad.go", "package p\nfunc f() { for _, x := range xs { db.Query(x) } }\n")
        write(child_path / "fixtures/neg/good.go", "package p\nfunc f() { db.QueryBatch(xs) }\n")

        spec = child_skill.draft_spec(inv)
        spec["packages"][0]["scopes"] = [{"name": "store", "paths": ["internal/store"], "purpose": "SQL order persistence"}]
        spec["analyzers"] = [{"name": item["analyzer"], "config": item["path"], "package": item["package"],
                              "use": "Go lint and AST rule config"} for item in inv["analyzer_configs"]]
        spec["rules"] = [{"id": "go-lint", "category": "static_safety", "selection": "enabled",
                          "enforcement": "configured", "config": ".golangci.yml",
                          "reason": "Declared Go lint policy", "evidence": [".golangci.yml:1"]}]
        spec["constraints"] = [{"id": "no-loop-sql", "statement": "SQL queries inside loops are forbidden",
                                "sources": ["AGENTS.md:2"], "authority": "AGENTS.md", "applies_to": ["internal/store"]}]
        spec["data_access"] = {
            "query_apis": [{"name": "db", "call": "db.Query(sql, ...)", "bounds": ["LIMIT"],
                            "sources": ["internal/store/orders.go:3"]}],
            "entrypoints": [{"name": "LoadOrders", "paths": ["internal/store/orders.go"], "notes": "order batch loader"}],
        }
        spec["detectors"] = [
            {"id": "golangci-lint", "shared": True, "format": "sarif", "evidence_label": "configured",
             "categories": ["static_safety", "dead_code"],
             "command": ["golangci-lint", "run", "--output.sarif.path={out}", "{scope_paths}"]},
            {"id": "go-loop-query", "format": "sarif", "categories": ["data_access"],
             "path": f"{child_rel}/detectors/go_loop_query.py",
             "command": [sys.executable, "{manifest_dir}/go_loop_query.py", "{scope_paths}"],
             "fixtures": {"positive": [f"{child_rel}/fixtures/pos"], "negative": [f"{child_rel}/fixtures/neg"]}},
        ]
        spec["gaps"] = [{**gap, "reason": f"No catalog tool covers {gap['area']} for Go in this repository."}
                        for gap in spec["gaps"] if gap["area"] not in ("static_safety", "dead_code", "data_access")]
        spec["unknowns"] = []
        self.assertEqual(sorted(entry["tool"] for entry in spec["toolchain"]), ["gitleaks", "jscpd", "lizard"])

        rendered = child_skill.render(spec, go_repo, child_path, set())
        self.assertEqual(rendered["status"], "ok", rendered)
        self.assertEqual(rendered["warnings"], [])

        copied_scripts = sorted(p.name for p in (child_path / "scripts").iterdir())
        self.assertEqual(copied_scripts, ["code_smell_monitor.py", "frameworks.py", "local_detectors.py",
                                          "monitor_freshness.py", "toolchain.py"])
        copied_refs = sorted(p.name for p in (child_path / "references").iterdir())
        self.assertEqual(copied_refs, ["agent-interpretation.md", "data-access-review.md", "review-workflow.md", "tool_matrix.md"])
        self.assertTrue((child_path / "catalog/catalog.json").is_file())
        self.assertTrue((child_path / "catalog/fixtures/lizard/positive").is_dir())
        self.assertFalse((child_path / "catalog/fixtures/squawk").exists())  # only selected tools' fixtures
        toolchain = json.loads((child_path / "toolchain.json").read_text())
        self.assertEqual([tool["id"] for tool in toolchain["tools"]], ["gitleaks", "jscpd", "lizard"])
        self.assertEqual(toolchain["tools"][2]["fixtures"]["positive"], ["catalog/fixtures/lizard/positive"])
        manifest = json.loads((child_path / "detectors/root.json").read_text())
        self.assertEqual(manifest["parts_order"], [])
        catalog_detectors = {item["id"]: item for item in manifest["detectors"] if item.get("catalog")}
        self.assertEqual(sorted(catalog_detectors), ["jscpd", "lizard"])
        self.assertEqual(catalog_detectors["lizard"]["parts"], ["go"])
        skill_text = (child_path / "SKILL.md").read_text()
        self.assertIn("## Toolchain and coverage", skill_text)
        self.assertIn("scripts/toolchain.py status", skill_text)
        self.assertNotIn("toolchain.py install", skill_text)  # installing belongs to the meta-skill
        workflow = skill_text.split("<!-- csm:begin managed=workflow -->")[1].split("<!-- csm:end managed=workflow -->")[0]
        self.assertIn("self-check the tools", workflow)
        self.assertIn("*Install tools* mode", workflow)

        py_only_copies = set(child_skill.copied_sources({"packages": [{"root": ".", "stacks": ["python"]}]}) )
        self.assertFalse(any(name.endswith(".cjs") for name in py_only_copies))
        self.assertIn("scripts/python_architecture.py", py_only_copies)
        ts_only_copies = set(child_skill.copied_sources({"packages": [{"root": ".", "stacks": ["typescript"]}]}) )
        self.assertNotIn("scripts/python_architecture.py", ts_only_copies)
        self.assertIn("scripts/data_access.cjs", ts_only_copies)

        validation = child_skill.validate_child(go_repo, child_path, run_fixtures=True)
        self.assertTrue(validation["valid"], validation)
        self.assertEqual(len(validation["fixture_checks"]), 2)
        self.assertTrue(any("not installed" in warning for warning in validation["warnings"]), validation["warnings"])
        stale_report = child_skill.stale(go_repo, child_path)
        self.assertEqual(stale_report["status"], "fresh", stale_report)
        self.assertFalse(stale_report["update_available"]["available"], stale_report["update_available"])

        # Uninstalled catalog tools are unavailable, so the review is incomplete rather than falsely clean.
        bin_dir = Path(self.tmp.name) / "go-bins"
        bin_dir.mkdir()
        write(bin_dir / "gitleaks", "#!/bin/sh\nexit 0\n")
        write(bin_dir / "golangci-lint",
              "#!/bin/sh\n"
              "for arg in \"$@\"; do\n"
              "  case \"$arg\" in --output.sarif.path=*) out=\"${arg#*=}\";; esac\n"
              "done\n"
              "printf '{\"version\":\"2.1.0\",\"runs\":[{\"tool\":{\"driver\":{\"name\":\"golangci-lint\"}},\"results\":[]}]}' > \"$out\"\n")
        for tool in ("gitleaks", "golangci-lint"):
            (bin_dir / tool).chmod(0o755)
        env = {**os.environ, "PATH": f"{bin_dir}:{os.environ.get('PATH', '')}"}
        command = [sys.executable, f"{child_rel}/scripts/code_smell_monitor.py", "--repo", ".", "--scope", "internal/store",
                   "--install", "never", "--local-detectors", f"{child_rel}/detectors/root.json",
                   "--out", ".code-smell-monitor/go-store", "--child-skill", child_rel]
        subprocess.run(command, cwd=go_repo, env=env, capture_output=True, text=True, check=True)
        summary = json.loads((go_repo / ".code-smell-monitor/go-store/summary.json").read_text())
        self.assertFalse(summary["coverage"]["complete"])
        self.assertEqual(summary["coverage"]["categories"]["complexity"], "unavailable")

        # Installed and verified tools (simulated in .tools/) count as coverage.
        tools_dir = child_path / ".tools"
        write(tools_dir / "py/bin/lizard", "#!/bin/sh\nexit 0\n")
        write(tools_dir / "npm/node_modules/.bin/jscpd",
              "#!/bin/sh\nout=''\nwhile [ $# -gt 0 ]; do\n"
              "  if [ \"$1\" = \"--output\" ]; then out=\"$2\"; shift 2; else shift; fi\ndone\n"
              "printf '{\"duplicates\":[],\"statistics\":{\"total\":{\"sources\":1}}}' > \"$out/jscpd-report.json\"\n")
        for tool in ("py/bin/lizard", "npm/node_modules/.bin/jscpd"):
            (tools_dir / tool).chmod(0o755)
        write(tools_dir / "state.json", json.dumps({"schema": "csm-toolstate/1", "tools": {
            "lizard": {"version": "1.26.1", "verified": True}, "jscpd": {"version": "5.4.3", "verified": True}}}))
        run_res = subprocess.run(command, cwd=go_repo, env=env, capture_output=True, text=True, check=True)
        self.assertEqual(run_res.returncode, 0)
        summary = json.loads((go_repo / ".code-smell-monitor/go-store/summary.json").read_text())
        self.assertTrue(summary["coverage"]["complete"], summary["coverage"])
        self.assertEqual(summary["coverage"]["categories"]["data_access"], "covered")
        self.assertEqual(summary["coverage"]["categories"]["static_safety"], "covered")
        self.assertEqual(summary["coverage"]["categories"]["complexity"], "covered")
        self.assertEqual(summary["coverage"]["categories"]["duplication"], "covered")
        report_md = (go_repo / ".code-smell-monitor/go-store/code_smell_report.md").read_text()
        self.assertIn("go-loop-query", report_md)


if __name__ == "__main__":
    unittest.main()
