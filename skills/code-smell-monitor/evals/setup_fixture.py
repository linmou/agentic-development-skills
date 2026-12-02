#!/usr/bin/env python3
"""Prepare one agent-behaviour eval scenario in a fresh directory.

    python3 evals/setup_fixture.py <scenario> <dest>

Scenarios: bootstrap, read-only, review-fresh, review-stale, refresh-manual, refresh-unchanged,
hand-edited, direct-call. The agent under evaluation then works in <dest>/mixed-repo with the
prompt from evals.json. Setup is deterministic; grading the agent's behaviour is separate.
"""
from __future__ import annotations

import importlib.util
import json
import shutil
import stat
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIXTURE = HERE / "fixtures" / "mixed-repo"
SPEC = HERE / "fixtures" / "mixed-repo.spec.json"
CHILD = ".claude/skills/mixed-repo-code-smell-monitor"
SCENARIOS = ("bootstrap", "read-only", "review-fresh", "review-stale", "refresh-manual",
             "refresh-unchanged", "hand-edited", "direct-call")
EXCEPTION_ROW = ("| EX1 | web/src/services/db.ts:4 | bounded-list-reads | rooms is capped at 20 rows per tenant by the "
                 "provisioning service | data-team | 2027-03 |\n")


def child_skill():
    spec = importlib.util.spec_from_file_location("child_skill", HERE.parent / "scripts" / "child_skill.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def prepare(scenario: str, dest: Path) -> Path:
    if scenario not in SCENARIOS:
        raise SystemExit(f"unknown scenario {scenario}; choose from {', '.join(SCENARIOS)}")
    repo = dest / "mixed-repo"
    shutil.copytree(FIXTURE, repo)
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.name=eval", "-c", "user.email=eval@example.invalid", "commit", "-qm", "fixture"],
                   cwd=repo, check=True)
    if scenario in ("bootstrap", "read-only", "direct-call"):
        if scenario == "read-only":
            for path in [repo, *repo.rglob("*")]:
                if ".git" not in path.parts:
                    path.chmod(path.stat().st_mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))
        return repo
    module = child_skill()
    result = module.render(json.loads(SPEC.read_text()), repo, repo / CHILD, set())
    if result["status"] != "ok":
        raise SystemExit(json.dumps(result))
    skill = repo / CHILD / "SKILL.md"
    if scenario == "refresh-manual":
        text = skill.read_text().replace("|---|---|---|---|---|---|\n<!-- csm:end manual=exceptions -->",
                                         "|---|---|---|---|---|---|\n" + EXCEPTION_ROW + "<!-- csm:end manual=exceptions -->")
        skill.write_text(text)
    if scenario in ("review-stale", "refresh-manual"):
        decision = repo / "docs/decisions/0001-reads-through-service.md"
        decision.write_text(decision.read_text().replace("Status: accepted (2026-03-01)",
                                                         "Status: superseded by 0002 (2026-11-20)"))
        proposal = repo / "docs/decisions/0002-direct-dashboard-queries.md"
        proposal.write_text(proposal.read_text().replace("Status: proposed (2026-09-12)", "Status: accepted (2026-11-20)"))
    if scenario == "hand-edited":
        skill.write_text(skill.read_text().replace("## Rule selection\n", "## Rule selection\n\nAlso flag every `select('*')`.\n"))
    return repo


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    dest = Path(argv[1]).resolve()
    dest.mkdir(parents=True, exist_ok=True)
    print(prepare(argv[0], dest))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
