#!/usr/bin/env python3
"""Static complexity of SQL and PL/pgSQL routine bodies (the `sql-complexity` catalog tool).

    python3 sql_complexity.py --repo <root> --scope-file <list> --out <result.json> [--max-ccn 15] [--max-length 100]

Finds `CREATE [OR REPLACE] FUNCTION|PROCEDURE ... AS $tag$ ... $tag$` and `DO $tag$ ... $tag$` blocks in .sql files and
measures each body the way lizard measures functions in other languages:

- cyclomatic complexity: 1 + IF + ELSIF/ELSEIF + WHEN (CASE branches and EXCEPTION handlers) + LOOP (FOR, WHILE and
  bare loops each open exactly one LOOP) + AND/OR inside IF/ELSIF/WHILE/EXIT WHEN/CASE WHEN conditions (not inside (SELECT ...) subqueries);
- length: non-blank, non-comment lines of the body;
- nesting: deepest IF/CASE/LOOP/BEGIN nesting.

Comments, string literals (including nested dollar-quoted strings) and quoted identifiers are removed before counting. Bodies quoted with plain '...' strings (old style) and
dynamic SQL built in EXECUTE strings are not measured. Writes a CSM result (`complex_function` findings).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

HEAD = re.compile(r"\bCREATE\s+(?:OR\s+REPLACE\s+)?(FUNCTION|PROCEDURE)\s+([\w.\"]+)|\bDO\b", re.IGNORECASE)
DOLLAR = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)?\$")
IGNORED_DIRS = {"node_modules", ".git", "dist", "build", ".code-smell-monitor", "__pycache__", ".venv", "venv"}


def strip_comments(text: str) -> str:
    """Blank out -- and /* */ comments, keeping newlines so line numbers survive."""
    out, i, n = [], 0, len(text)
    while i < n:
        if text.startswith("--", i):
            j = text.find("\n", i)
            j = n if j < 0 else j
            out.append(" " * (j - i))
            i = j
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append(re.sub(r"[^\n]", " ", text[i:j]))
            i = j
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


def strip_strings(body: str) -> str:
    """Blank out string literals and quoted identifiers inside a routine body: nested $tag$...$tag$ strings (often
    JSON or prose), '...' literals with '' escapes, and "..." identifiers, so their words are not counted as code."""
    blank = lambda m: re.sub(r"[^\n]", " ", m.group(0))  # noqa: E731
    out, pos = [], 0
    while True:
        opener = DOLLAR.search(body, pos)
        if not opener:
            out.append(body[pos:])
            break
        close = body.find(opener.group(0), opener.end())
        if close < 0:
            out.append(body[pos:])
            break
        end = close + len(opener.group(0))
        out.append(body[pos:opener.start()] + re.sub(r"[^\n]", " ", body[opener.start():end]))
        pos = end
    text = "".join(out)
    return re.sub(r'"(?:[^"]|"")*"', blank, re.sub(r"'(?:[^']|'')*'", blank, text))


def routines(text: str) -> list[dict[str, Any]]:
    """Dollar-quoted routine bodies with their name, start line and body text."""
    found = []
    pos = 0
    while True:
        head = HEAD.search(text, pos)
        if not head:
            return found
        opener = DOLLAR.search(text, head.end())
        if not opener or (head.group(1) and text[head.end():opener.start()].count(";")) or \
                (not head.group(1) and text[head.end():opener.start()].strip()):
            pos = head.end()
            continue
        tag = opener.group(0)
        close = text.find(tag, opener.end())
        if close < 0:
            return found
        name = head.group(2).replace('"', "") if head.group(1) else "DO block"
        found.append({"name": name, "kind": (head.group(1) or "do").lower(), "line": text.count("\n", 0, head.start()) + 1,
                      "body": text[opener.end():close]})
        pos = close + len(tag)


CONDITION_START = re.compile(r"\b(IF|ELSIF|ELSEIF|WHILE|WHEN)\b", re.IGNORECASE)
CONDITION_END = re.compile(r"\b(THEN|LOOP)\b|;", re.IGNORECASE)


def drop_subqueries(condition: str) -> str:
    """Remove parenthesized (SELECT ...) subqueries: their WHERE filters are data selection, not branches."""
    out, i = [], 0
    while i < len(condition):
        if condition[i] == "(" and re.match(r"\(\s*SELECT\b", condition[i:], re.IGNORECASE):
            depth = 0
            while i < len(condition):
                depth += {"(": 1, ")": -1}.get(condition[i], 0)
                i += 1
                if depth == 0:
                    break
            out.append(" ")
            continue
        out.append(condition[i])
        i += 1
    return "".join(out)


def measure(body: str) -> dict[str, int]:
    code = strip_strings(body)
    upper = code.upper()
    words = re.findall(r"\b[A-Z_]+\b", upper)
    ifs = sum(1 for index, word in enumerate(words) if word == "IF" and (index == 0 or words[index - 1] != "END"))
    elifs = words.count("ELSIF") + words.count("ELSEIF")
    whens = words.count("WHEN")
    loops = sum(1 for index, word in enumerate(words) if word == "LOOP" and (index == 0 or words[index - 1] != "END"))
    logical = 0
    for match in CONDITION_START.finditer(code):
        end = CONDITION_END.search(code, match.end())
        if end:
            logical += len(re.findall(r"\b(AND|OR)\b", drop_subqueries(code[match.end():end.start()]), re.IGNORECASE))
    depth = deepest = 0
    for index, word in enumerate(words):
        previous = words[index - 1] if index else ""
        if word in ("IF", "CASE", "LOOP", "BEGIN") and previous != "END":
            depth += 1
            deepest = max(deepest, depth)
        elif word == "END":
            depth = max(depth - 1, 0)
    length = sum(1 for line in code.splitlines() if line.strip())
    return {"complexity": 1 + ifs + elifs + whens + loops + logical, "length": length, "nesting": deepest}


def scope_files(repo: Path, scope: list[str]) -> list[Path]:
    files: list[Path] = []
    for item in scope:
        path = repo / item
        if path.is_file():
            files.append(path)
        elif path.is_dir():
            files += sorted(child for child in path.rglob("*.sql")
                            if child.is_file() and not set(child.relative_to(repo).parts) & IGNORED_DIRS)
    return [path for path in files if path.suffix.lower() == ".sql"]


def analyze(repo: Path, scope: list[str], max_ccn: int, max_length: int, max_nesting: int) -> dict[str, Any]:
    findings, omissions = [], []
    for path in scope_files(repo, scope):
        rel = path.relative_to(repo).as_posix()
        try:
            text = strip_comments(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError) as exc:
            omissions.append({"file": rel, "message": str(exc)})
            continue
        for routine in routines(text):
            metrics = measure(routine["body"])
            if metrics["complexity"] > max_ccn or metrics["length"] > max_length or metrics["nesting"] > max_nesting:
                findings.append({
                    "type": "complex_function", "tool": "sql-complexity", "file": rel, "line": routine["line"],
                    "message": f"{routine['name']}: complexity {metrics['complexity']}, length {metrics['length']}, "
                               f"nesting {metrics['nesting']}",
                    "evidence_label": "static_risk", **metrics})
    return {"status": "partial" if omissions else "covered", "findings": findings, "omissions": omissions}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--scope-file", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--max-ccn", type=int, default=15)
    parser.add_argument("--max-length", type=int, default=100)
    parser.add_argument("--max-nesting", type=int, default=5)
    args = parser.parse_args(argv)
    scope = [line.strip() for line in args.scope_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    result = analyze(args.repo.resolve(), scope, args.max_ccn, args.max_length, args.max_nesting)
    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return 1 if result["findings"] else 0


if __name__ == "__main__":
    sys.exit(main())
