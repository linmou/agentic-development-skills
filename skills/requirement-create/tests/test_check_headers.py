#!/usr/bin/env python3
# Tests for requirement-create/scripts/check_headers.py: each hierarchy document's header must match its row in the rules file.

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_headers.py"

RULES = """\
# Requirement rules

## Layers

| Layer | Documents | Owns | Does not own | Changed by | Verified by |
| --- | --- | --- | --- | --- | --- |
| Root constitution | `root/const.md` | Values | Mechanisms | Owner decision only | Owner review |
| Contracts | `prd/prd.md` | Behavior | Values | Owner decision, or inference tagged [ASSUMPTION] | Code tests |

## Checks
"""

ROOT_HEADER = """\
---
title: Root
---

> **Layer:** Root constitution
> **Owns:** Values
> **Does not own:** Mechanisms
> **Changed by:** Owner decision only
> **Verified by:** Owner review
> **Parent:** —
> **Children:** ../prd/prd.md
> **Recorded in:** const.md
> **Authority:** ../RULES.md

# Root
"""

PRD_HEADER = """\
> Unrelated quote first.

> **Layer:** Contracts
> **Owns:** Behavior
> **Does not own:**   Values
> **Changed by:** Owner decision, or inference tagged [ASSUMPTION]
> **Verified by:** Code tests
> **Parent:** ../root/const.md
> **Children:** none
> **Recorded in:** prd.md
> **Authority:** ../RULES.md
"""


class HeadersTest(unittest.TestCase):
    def make(self, rules: str = RULES, root: str = ROOT_HEADER, prd: str = PRD_HEADER) -> Path:
        tmp = Path(tempfile.mkdtemp())
        (tmp / "root").mkdir()
        (tmp / "prd").mkdir()
        (tmp / "RULES.md").write_text(rules, encoding="utf-8")
        (tmp / "root" / "const.md").write_text(root, encoding="utf-8")
        (tmp / "prd" / "prd.md").write_text(prd, encoding="utf-8")
        return tmp

    def run_check(self, tmp: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, str(SCRIPT), str(tmp / "RULES.md")], capture_output=True, text=True)

    def test_matching_headers_pass(self) -> None:
        r = self.run_check(self.make())
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_drifted_field_reported(self) -> None:
        r = self.run_check(self.make(prd=PRD_HEADER.replace("Owns:** Behavior", "Owns:** Behavior and values")))
        self.assertEqual(r.returncode, 1)
        self.assertIn("'Owns' is 'Behavior and values', rules file says 'Behavior'", r.stdout)

    def test_missing_header_and_missing_field(self) -> None:
        r = self.run_check(self.make(prd="# PRD without header\n"))
        self.assertIn("no governance header", r.stdout)
        r = self.run_check(self.make(prd=PRD_HEADER.replace("> **Verified by:** Code tests\n", "")))
        self.assertIn("header lacks 'Verified by'", r.stdout)

    def test_bad_authority_and_paths(self) -> None:
        prd = PRD_HEADER.replace("../RULES.md", "../OTHER.md").replace("../root/const.md", "../root/gone.md")
        r = self.run_check(self.make(prd=prd))
        self.assertIn("'Authority' must point to", r.stdout)
        self.assertIn("'Parent' path '../root/gone.md' does not exist", r.stdout)

    def test_document_pattern_matching_nothing(self) -> None:
        r = self.run_check(self.make(rules=RULES.replace("`prd/prd.md`", "`prd/missing.md`")))
        self.assertIn("matches no file", r.stdout)

    def test_document_under_two_layers(self) -> None:
        rules = RULES.replace("`root/const.md`", "`root/const.md`, `prd/prd.md`")
        r = self.run_check(self.make(rules=rules))
        self.assertIn("listed under both", r.stdout)

    def test_glob_documents(self) -> None:
        r = self.run_check(self.make(rules=RULES.replace("`prd/prd.md`", "`prd/*.md`")))
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_malformed_rules_file_is_usage_error(self) -> None:
        for rules in ("# no layers\n", "## Layers\n\nno table\n",
                      "## Layers\n\n| Layer | Owns |\n| --- | --- |\n| A | B |\n",
                      "## Layers\n\n| Layer | Documents |\n| --- | --- |\n| A | b | extra |\n"):
            r = self.run_check(self.make(rules=rules))
            self.assertEqual(r.returncode, 2, rules)


if __name__ == "__main__":
    unittest.main()
