#!/usr/bin/env python3
# Check grounding coverage between two requirement layers: every child item cites a parent id, every parent id is cited.
"""Report ungrounded child items, unknown citations and uncited parent ids.

The project supplies every pattern (they live in its rules file's Checks section);
nothing about id formats is assumed here except that a cited id is letters, an
optional hyphen, then digits.
requirement-create version: 0.1.0
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

VERSION = "0.1.0"
TOKEN = re.compile(r"[A-Za-z]+-?\d+")


def compile_with_group(pattern: str, name: str, need_group: bool) -> re.Pattern[str]:
    try:
        rx = re.compile(pattern)
    except re.error as exc:
        raise ValueError(f"--{name}: invalid regex: {exc}") from exc
    if need_group and rx.groups < 1:
        raise ValueError(f"--{name}: regex needs a capture group for the id")
    return rx


def read_defined(files: list[Path], define: re.Pattern[str], skip: re.Pattern[str] | None) -> tuple[dict[str, bool], list[str]]:
    """Map each defined id to whether it must be cited; list duplicate definitions."""
    defined: dict[str, bool] = {}
    errors = []
    for path in files:
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            m = define.search(line)
            if not m:
                continue
            ident = m.group(1)
            if ident in defined:
                errors.append(f"{path}:{n}: '{ident}' defined twice")
            defined[ident] = not (skip and skip.search(line))
    return defined, errors


def check(args: argparse.Namespace) -> list[str]:
    define = compile_with_group(args.define, "define", True)
    item = compile_with_group(args.item, "item", True)
    cite = compile_with_group(args.cite, "cite", False)
    skip_defined = compile_with_group(args.skip_defined, "skip-defined", False) if args.skip_defined else None
    skip_item = compile_with_group(args.skip_item, "skip-item", False) if args.skip_item else None

    defined, errors = read_defined(args.parent, define, skip_defined)
    if not defined:
        return [f"--define matched nothing in {', '.join(map(str, args.parent))}"]

    cited: set[str] = set()
    items: dict[str, tuple[str, bool, bool]] = {}  # id -> (location, required, grounded)
    for path in args.child:
        current: str | None = None
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            m = item.search(line)
            if m:
                current = m.group(1)
                if current in items:
                    errors.append(f"{path}:{n}: item '{current}' appears twice")
                required = not (skip_item and skip_item.search(line))
                items[current] = (f"{path}:{n}", required, False)
            c = cite.search(line)
            if not c:
                continue
            text = c.group(1) if cite.groups else c.group(0)
            for token in TOKEN.findall(text):
                if token not in defined:
                    errors.append(f"{path}:{n}: cites '{token}', not defined in the parent")
                    continue
                cited.add(token)
                if current is not None:
                    loc, req, _ = items[current]
                    items[current] = (loc, req, True)

    if not items:
        errors.append(f"--item matched nothing in {', '.join(map(str, args.child))}")
    for ident, (loc, required, grounded) in items.items():
        if required and not grounded:
            errors.append(f"{loc}: '{ident}' has no grounding")
    for ident, required in defined.items():
        if required and ident not in cited:
            errors.append(f"parent '{ident}' is cited by no child item")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--parent", type=Path, nargs="+", required=True, help="files that define the cited ids")
    parser.add_argument("--define", required=True, help="regex on a parent line; group 1 is the defined id")
    parser.add_argument("--child", type=Path, nargs="+", required=True, help="files whose items must be grounded")
    parser.add_argument("--item", required=True, help="regex on the line that starts a child item; group 1 is its id")
    parser.add_argument("--cite", required=True, help="regex on a citation line; group 1, if any, holds the cited ids")
    parser.add_argument("--skip-defined", help="regex: a matching definition line need not be cited (e.g. withdrawn)")
    parser.add_argument("--skip-item", help="regex: a matching item line need not be grounded (e.g. withdrawn)")
    parser.add_argument("--version", action="version", version=VERSION)
    args = parser.parse_args()
    try:
        errors = check(args)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    for error in errors:
        print(error)
    print(f"{len(errors)} problem(s)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
