#!/usr/bin/env python3
# Tests for requirement-create/scripts/check_grounding.py: grounding coverage between a parent and a child requirement layer.

from __future__ import annotations

import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_grounding.py"

PARENT = """\
| ID | Principle |
| --- | --- |
| P1 | Learner first |
| P2 | Supervision |
| C1 | No AI text to learner unsent (withdrawn) |
"""

CHILD = """\
#### FR-1: Join
**Grounding:** P1.

#### FR-2: Supervise
Text.
**Grounding:** P2, P1.
- **NFR-1 Speed.** Fast. **Grounding:** P1.
"""


class GroundingTest(unittest.TestCase):
    def run_check(self, parent: str, child: str, *extra: str) -> subprocess.CompletedProcess[str]:
        tmp = Path(tempfile.mkdtemp())
        (tmp / "parent.md").write_text(textwrap.dedent(parent), encoding="utf-8")
        (tmp / "child.md").write_text(textwrap.dedent(child), encoding="utf-8")
        args = [
            sys.executable, str(SCRIPT),
            "--parent", str(tmp / "parent.md"), "--define", r"^\| ((?:P|C)\d+) \|",
            "--child", str(tmp / "child.md"), "--item", r"^(?:#### |- \*\*)((?:N?FR)-\d+)",
            "--cite", r"\*\*Grounding:\*\* ([^.]*)",
            *extra,
        ]
        return subprocess.run(args, capture_output=True, text=True)

    def test_all_grounded_with_skipped_withdrawn_parent_passes(self) -> None:
        r = self.run_check(PARENT, CHILD, "--skip-defined", "withdrawn")
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_uncited_parent_reported(self) -> None:
        r = self.run_check(PARENT, CHILD)
        self.assertEqual(r.returncode, 1)
        self.assertIn("parent 'C1' is cited by no child item", r.stdout)

    def test_ungrounded_item_and_skip_item(self) -> None:
        child = CHILD + "#### FR-3: (withdrawn)\nGone.\n"
        r = self.run_check(PARENT, child, "--skip-defined", "withdrawn")
        self.assertIn("'FR-3' has no grounding", r.stdout)
        r = self.run_check(PARENT, child, "--skip-defined", "withdrawn", "--skip-item", "withdrawn")
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_citation_on_same_line_as_item(self) -> None:
        child = "- **NFR-1 Speed.** Fast. **Grounding:** P1, P2.\n"
        r = self.run_check(PARENT, child, "--skip-defined", "withdrawn")
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_unknown_citation_reported(self) -> None:
        r = self.run_check(PARENT, CHILD + "#### FR-9: X\n**Grounding:** P7.\n", "--skip-defined", "withdrawn")
        self.assertIn("cites 'P7', not defined in the parent", r.stdout)
        self.assertIn("'FR-9' has no grounding", r.stdout)

    def test_duplicates_reported(self) -> None:
        r = self.run_check(PARENT + "| P1 | Again |\n", CHILD + "#### FR-1: Again\n**Grounding:** P1.\n", "--skip-defined", "withdrawn")
        self.assertIn("'P1' defined twice", r.stdout)
        self.assertIn("item 'FR-1' appears twice", r.stdout)

    def test_patterns_matching_nothing_reported(self) -> None:
        r = self.run_check("no table\n", CHILD)
        self.assertEqual(r.returncode, 1)
        self.assertIn("--define matched nothing", r.stdout)
        r = self.run_check(PARENT, "no items\n", "--skip-defined", "withdrawn")
        self.assertIn("--item matched nothing", r.stdout)

    def test_regex_without_group_or_invalid_is_usage_error(self) -> None:
        tmp = Path(tempfile.mkdtemp())
        (tmp / "p.md").write_text(PARENT, encoding="utf-8")
        base = [sys.executable, str(SCRIPT), "--parent", str(tmp / "p.md"), "--child", str(tmp / "p.md"), "--cite", "x"]
        r = subprocess.run(base + ["--define", r"P\d+", "--item", r"(FR-\d+)"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        self.assertIn("capture group", r.stderr)
        r = subprocess.run(base + ["--define", "(", "--item", r"(FR-\d+)"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        self.assertIn("invalid regex", r.stderr)

    def test_missing_file_is_usage_error(self) -> None:
        r = subprocess.run(
            [sys.executable, str(SCRIPT), "--parent", "/nonexistent.md", "--define", "(x)",
             "--child", "/nonexistent.md", "--item", "(x)", "--cite", "x"],
            capture_output=True, text=True,
        )
        self.assertEqual(r.returncode, 2)


if __name__ == "__main__":
    unittest.main()
