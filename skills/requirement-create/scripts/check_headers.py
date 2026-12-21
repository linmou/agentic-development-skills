#!/usr/bin/env python3
# Check that every requirement document listed in a project's rules file carries a header matching its layer row.
"""Compare each hierarchy document's governance header with its row in the rules file.

Copied into a project by the requirement-create skill; the line below records the
skill version the copy came from, so a stale copy can be detected.
requirement-create version: 0.1.0
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

VERSION = "0.1.0"
LAYERS_HEADING = re.compile(r"^##\s+Layers\s*$")
FIELD = re.compile(r"^\*\*([^*:]+):\*\*\s*(.*)$")
PATH_FIELDS = ("Parent", "Children", "Recorded in")
NONE_VALUES = {"", "—", "-", "none"}
NOT_COMPARED = {"Documents"}


def split_row(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def norm(text: str) -> str:
    return " ".join(text.split())


def read_layers(rules: Path) -> tuple[list[str], list[dict[str, str]]]:
    lines = rules.read_text(encoding="utf-8").splitlines()
    start = next((i for i, line in enumerate(lines) if LAYERS_HEADING.match(line)), None)
    if start is None:
        raise ValueError(f"{rules}: no '## Layers' heading")
    table = []
    for line in lines[start + 1 :]:
        if line.startswith("#"):
            break
        if line.lstrip().startswith("|"):
            table.append(line)
        elif table:
            break
    if len(table) < 3:
        raise ValueError(f"{rules}: '## Layers' has no table with rows")
    columns = split_row(table[0])
    for required in ("Layer", "Documents"):
        if required not in columns:
            raise ValueError(f"{rules}: layer table lacks a '{required}' column")
    rows = []
    for line in table[2:]:
        cells = split_row(line)
        if len(cells) != len(columns):
            raise ValueError(f"{rules}: row has {len(cells)} cells, header has {len(columns)}: {line.strip()}")
        rows.append(dict(zip(columns, cells)))
    return columns, rows


def split_paths(value: str) -> list[str]:
    return [p.strip().strip("`").strip() for p in value.split(",") if p.strip().strip("`").strip()]


def read_header(doc: Path) -> dict[str, str] | None:
    """Return the fields of the first blockquote, within the first 80 lines, that has a Layer field."""
    fields: dict[str, str] = {}
    for line in doc.read_text(encoding="utf-8").splitlines()[:80] + [""]:
        if line.startswith(">"):
            m = FIELD.match(line[1:].strip())
            if m:
                fields[m.group(1).strip()] = m.group(2).strip()
        elif "Layer" in fields:
            return fields
        else:
            fields = {}
    return None


def check(rules: Path) -> list[str]:
    columns, rows = read_layers(rules)
    base = rules.parent
    errors: list[str] = []
    owner: dict[Path, str] = {}
    compared = [c for c in columns if c not in NOT_COMPARED]
    for row in rows:
        patterns = split_paths(row["Documents"])
        if not patterns:
            errors.append(f"{rules}: layer '{row['Layer']}' lists no documents")
        for pattern in patterns:
            matches = sorted(p for p in base.glob(pattern) if p.is_file())
            if not matches:
                errors.append(f"{rules}: layer '{row['Layer']}' document '{pattern}' matches no file")
            for doc in matches:
                doc = doc.resolve()
                if doc == rules.resolve():
                    continue
                if doc in owner and owner[doc] != row["Layer"]:
                    errors.append(f"{doc}: listed under both '{owner[doc]}' and '{row['Layer']}'")
                    continue
                if doc in owner:
                    continue
                owner[doc] = row["Layer"]
                errors.extend(check_doc(doc, row, compared, rules))
    return errors


def check_doc(doc: Path, row: dict[str, str], compared: list[str], rules: Path) -> list[str]:
    header = read_header(doc)
    if header is None:
        return [f"{doc}: no governance header (a blockquote with **Layer:**)"]
    errors = []
    for column in compared:
        if column not in header:
            errors.append(f"{doc}: header lacks '{column}'")
        elif norm(header[column]) != norm(row[column]):
            errors.append(f"{doc}: '{column}' is '{header[column]}', rules file says '{row[column]}'")
    authority = header.get("Authority", "")
    target = (doc.parent / authority.strip("`")).resolve() if authority else None
    if target is None or target != rules.resolve():
        errors.append(f"{doc}: 'Authority' must point to {rules}")
    for field in PATH_FIELDS:
        value = header.get(field)
        if value is None:
            errors.append(f"{doc}: header lacks '{field}'")
            continue
        if value.strip().lower() in NONE_VALUES:
            continue
        for path in split_paths(value):
            if not any(doc.parent.glob(path)) and not (doc.parent / path).exists():
                errors.append(f"{doc}: '{field}' path '{path}' does not exist")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("rules", type=Path, help="the project's rules file")
    parser.add_argument("--version", action="version", version=VERSION)
    args = parser.parse_args()
    try:
        errors = check(args.rules)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    for error in errors:
        print(error)
    print(f"{len(errors)} problem(s)")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
