#!/usr/bin/env python3
"""Static, advisory detector for brittle regex/string-slicing parsing of structured input in Python.

Uses Python's standard-library ast + tokenize modules. Never imports or executes target code.
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import re
import sys
import tokenize
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

PY_EXTENSIONS = {".py"}
SKIP_DIRS = {
    ".git", ".hg", ".svn", ".venv", "venv", "env", "__pycache__", "node_modules",
    "dist", "build", ".next", ".nuxt", "coverage", ".code-smell-monitor", "vendor", ".tools",
}

EXT_FORMAT = {
    ".py": "source_code", ".ts": "source_code", ".tsx": "source_code", ".js": "source_code",
    ".jsx": "source_code", ".mjs": "source_code", ".cjs": "source_code", ".go": "source_code",
    ".rs": "source_code", ".java": "source_code", ".kt": "source_code", ".rb": "source_code",
    ".php": "source_code", ".cs": "source_code", ".c": "source_code", ".cpp": "source_code",
    ".h": "source_code", ".sh": "source_code", ".swift": "source_code", ".scala": "source_code",
    ".sql": "sql",
    ".json": "json_or_config", ".jsonc": "json_or_config", ".yaml": "json_or_config",
    ".yml": "json_or_config", ".toml": "json_or_config", ".ini": "json_or_config",
    ".html": "markup", ".htm": "markup", ".xml": "markup", ".svg": "markup", ".xhtml": "markup",
    ".md": "markdown", ".mdx": "markdown",
}

REMEDIATION = {
    "source_code": {
        "preferred": "Eliminate source-text parsing by importing a shared typed module, config object, or runtime-neutral contract.",
        "parser_alternative": "Use Python's ast + tokenize (or a language-specific parser such as tree-sitter) rather than regexes.",
    },
    "sql": {
        "preferred": "Share typed schema/query metadata or inspect catalog definitions structurally rather than regex-matching raw SQL.",
        "parser_alternative": "Use a grammar-aware SQL parser (e.g. sqlglot, pglast, sqlparse) that handles comments, quotes, and nested blocks.",
    },
    "json_or_config": {
        "preferred": "Consume the parsed configuration object directly through a typed loader or shared module.",
        "parser_alternative": "Use json.loads, tomllib.loads, or yaml.safe_load followed by schema validation rather than regex extraction.",
    },
    "markup": {
        "preferred": "Consume structured data before serialization or use a typed template interface instead of scraping rendered markup.",
        "parser_alternative": "Use an HTML/XML parser (e.g. html.parser, xml.etree.ElementTree, lxml, BeautifulSoup) rather than regexes.",
    },
    "markdown": {
        "preferred": "Store machine-consumed metadata in structured frontmatter/JSON rather than scraping prose blocks with regexes.",
        "parser_alternative": "Use a Markdown AST parser (e.g. markdown-it-py, mistune) to inspect headings, fences, and links.",
    },
    "file_text_unknown": {
        "preferred": "Consume a shared typed interface or structured data format instead of extracting fields from raw file text.",
        "parser_alternative": "Identify the input grammar and use an established parser for that format rather than regex/string slicing.",
    },
}

SAFE_PARSER_CALLS = {
    "json.loads", "json.load", "ast.parse", "tomllib.loads", "tomllib.load",
    "yaml.safe_load", "yaml.load", "ET.fromstring", "ElementTree.fromstring",
    "BeautifulSoup", "loads", "safe_load",
}

RE_METHODS = {"search", "match", "fullmatch", "findall", "finditer", "sub", "subn", "split"}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Static AST detector for brittle regex/slicing parsing in Python.")
    parser.add_argument("--repo", default=".", help="Repository root.")
    parser.add_argument("--scope", nargs="+", default=[], help="Files or directories relative to repo.")
    parser.add_argument("--scope-file", default="", help="Optional newline-delimited list of relative scope paths.")
    parser.add_argument("--out", default="", help="Optional JSON output path.")
    parser.add_argument("--max-files", type=int, default=6000, help="Maximum files to inspect.")
    args = parser.parse_args(argv)
    if args.max_files < 1:
        raise ValueError("Invalid --max-files")
    if args.scope_file:
        extra = [line.strip() for line in Path(args.scope_file).read_text(encoding="utf-8").splitlines() if line.strip()]
        args.scope.extend(extra)
    if not args.scope:
        args.scope = ["."]
    return args


def collect_files(repo: Path, scope_entries: list[str], limit: int) -> tuple[list[Path], list[Path], list[dict[str, str]]]:
    repo = repo.resolve()
    found: list[Path] = []
    omitted: list[Path] = []
    traversal_errors: list[dict[str, str]] = []
    seen: set[Path] = set()

    def add_file(path: Path) -> None:
        if path in seen or path.suffix not in PY_EXTENSIONS:
            return
        seen.add(path)
        if len(found) < limit:
            found.append(path)
        else:
            omitted.append(path)

    def on_error(exc: OSError) -> None:
        traversal_errors.append({"source": str(exc.filename), "error": str(exc)})

    for entry in scope_entries:
        full = (repo / entry).resolve()
        if not full.is_relative_to(repo) or full.is_symlink() or not full.exists():
            continue
        if full.is_file():
            add_file(full)
        elif full.is_dir():
            for root, dirs, names in os.walk(full, onerror=on_error):
                root_path = Path(root)
                kept_dirs = []
                for d in sorted(dirs):
                    child = root_path / d
                    if d in SKIP_DIRS or child.is_symlink():
                        continue
                    if child != full and (child / "SKILL.md").is_file():
                        continue
                    kept_dirs.append(d)
                dirs[:] = kept_dirs
                for name in sorted(names):
                    item = root_path / name
                    if not item.is_symlink() and item.is_relative_to(repo):
                        add_file(item)

    return sorted(found), omitted, traversal_errors


def format_from_hint(hint: str | None) -> str | None:
    if not hint:
        return None
    cleaned = hint.strip().strip("'\"")
    ext = Path(cleaned.split("?")[0]).suffix.lower()
    return EXT_FORMAT.get(ext)


def dotted_name(node: ast.AST | None) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        left = dotted_name(node.value)
        return f"{left}.{node.attr}" if left else node.attr
    return ""


def is_anchored_fixed_scalar_regex(pattern: str) -> bool:
    if not pattern:
        return False
    if not ((pattern.startswith("^") or pattern.startswith(r"\A")) and (pattern.endswith("$") or pattern.endswith(r"\Z"))):
        return False
    if re.search(r"\[\\s\\S\]|\[\\S\\s\]|\[\^[\}\]\);]\]|\.\*[\?\+]?", pattern):
        return False
    if re.search(r"\\\{.*\\\}|<[^>]+>", pattern):
        return False
    return True


def is_pure_lexical_regex(pattern: str) -> bool:
    if not pattern:
        return False
    if re.fullmatch(r"(?:\\r\?\\n|\\n|\\s\+|\\s\*|\[\\s,;\]\+|\\t|\[\^a-z0-9\]|\\\.\([a-z0-9|]+\)\$?)", pattern, re.I):
        return True
    return False


def has_nested_delimiter_regex(pattern: str) -> bool:
    brace_body = bool(re.search(r"\\\{[\s\S]*?(?:\[\\s\\S\]|\[\\S\\s\]|\[\^\\?\}\]|\.\*).*?\\\}", pattern))
    bracket_body = bool(re.search(r"\\\[[\s\S]*?(?:\[\\s\\S\]|\[\\S\\s\]|\[\^\\?\]\]|\.\*).*?\\\]", pattern))
    paren_body = bool(re.search(r"\\\([\s\S]*?(?:\[\\s\\S\]|\[\\S\\s\]|\[\^\\?\)\]|\.\*).*?\\\)", pattern))
    decl_to_close = bool(re.search(r"\b(?:def|class|function|const|CREATE|BEGIN)\b[\s\S]*?(?:\[\\s\\S\]\*|\[\^;\]\+|\[\^\\?\}\]\*|\.\*\?)", pattern))
    stop_at_brace = bool(re.search(r"(?:\[\\s\\S\]\*\?|\[\^\\?\}\]\*|\[\^\\?\}\]\+)\\?\}", pattern))
    return brace_body or bracket_body or paren_body or decl_to_close or stop_at_brace


def has_markup_grammar_regex(pattern: str) -> bool:
    html_pair = bool(re.search(r"<[a-zA-Z][\w:-]*[^>]*>[\s\S]*?<\\?/[a-zA-Z][\w:-]*>", pattern))
    html_generic = bool(re.search(r"<(?:\\w\+|\(\[a-zA-Z\][^)]*\)|\(\[\^>\]\+\))[^>]*>[\s\S]*?<\\?/", pattern))
    md_fence = bool(re.search(r"```[\s\S]*?(?:\[\\s\\S\]|\.\*)[\s\S]*?```", pattern))
    return html_pair or html_generic or md_fence


def has_escaped_or_comment_regex(pattern: str, prov: dict[str, Any] | None = None) -> bool:
    quoted_prop = bool(re.search(r"(?:[\"'][^\"'\s]+[\"']|\w+)\s*[:=]\s*\\s\*[\"']\(\[\^[\"']\]\*\)[\"']", pattern)) or (
        bool(re.search(r"[\"']\(\[\^[\"']\]\*\)[\"']", pattern)) and bool(re.search(r"[:=]", pattern))
    )
    if quoted_prop:
        return True
    if not prov:
        return False
    # Exclude URL protocol regexes (https?://, ://) and CLI flag regexes (--flag)
    if re.search(r":\\?/\\?/", pattern) or re.search(r"--[a-zA-Z]", pattern):
        return False
    line_comment = bool(re.search(r"(?:^|\(\?:|\\s|\^)\\?/\\?/(?:\.\*|\[\^\\n\]\*|\[\^\\r\\n\]\*)", pattern))
    block_comment = bool(re.search(r"\\?/\\\*[\s\S]*?(?:\[\\s\\S\]|\.\*)[\s\S]*?\\\*\\?/", pattern))
    sql_comment = prov.get("format") == "sql" and bool(re.search(r"(?:^|\(\?:|\\s|\^)--(?:\.\*|\\s)", pattern))
    return line_comment or block_comment or sql_comment


def has_property_or_decl_extraction_regex(pattern: str) -> bool:
    if re.search(r"(?:\\b)?[a-zA-Z_][\w$]*\s*:\s*\\s\*", pattern):
        return True
    if re.search(r"\b(?:def|class|function|const|export|CREATE|SELECT|TABLE|INSERT)\b", pattern):
        return True
    if re.search(r"[a-zA-Z_][\w$]*\\s\*=\\s\*", pattern):
        return True
    return False


def is_structural_split_delim(delim: str | None, fmt: str) -> bool:
    if not delim:
        return False
    if delim == ";" and fmt in ("sql", "source_code"):
        return True
    return bool(re.search(r"\b(?:def|class|function|await|CREATE|SELECT|BEGIN|END|export|import)\b", delim))


def analyze_file(repo: Path, path: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    rel = path.relative_to(repo).as_posix()
    try:
        with tokenize.open(path) as stream:
            source = stream.read()
        tree = ast.parse(source, filename=rel)
    except (SyntaxError, UnicodeError, OSError, LookupError) as exc:
        return [], [{"file": rel, "line": getattr(exc, "lineno", 1) or 1, "message": str(exc)}]

    lines = source.splitlines()
    string_consts: dict[str, str] = {}
    regex_vars: dict[str, str] = {}
    safe_parsed_vars: set[str] = set()
    provenance: dict[str, dict[str, Any]] = {}
    open_handles: dict[str, dict[str, Any]] = {}
    helper_fns: dict[str, dict[str, Any]] = {}

    def snippet(node: ast.AST) -> str:
        text = ast.get_source_segment(source, node) or ""
        if not text and hasattr(node, "lineno") and 1 <= node.lineno <= len(lines):
            text = lines[node.lineno - 1]
        clean = " ".join(text.split())
        return clean if len(clean) <= 160 else clean[:157] + "..."

    def eval_str(node: ast.AST | None) -> str | None:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.Name) and node.id in string_consts:
            return string_consts[node.id]
        if isinstance(node, ast.JoinedStr):
            parts = []
            for v in node.values:
                if isinstance(v, ast.Constant) and isinstance(v.value, str):
                    parts.append(v.value)
                elif isinstance(v, ast.FormattedValue):
                    inner = eval_str(v.value)
                    parts.append(inner if inner is not None else "{...}")
            return "".join(parts)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left, right = eval_str(node.left), eval_str(node.right)
            if left is not None and right is not None:
                return left + right
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            left, right = eval_str(node.left), eval_str(node.right)
            if left is not None and right is not None:
                return f"{left}/{right}"
        if isinstance(node, ast.Call):
            fn = dotted_name(node.func)
            if fn in ("Path", "pathlib.Path", "os.path.join"):
                parts = [eval_str(a) or "" for a in node.args]
                joined = "/".join(p for p in parts if p)
                return joined or None
        return None

    def is_safe_parser(node: ast.AST | None) -> bool:
        if isinstance(node, ast.Call):
            fn = dotted_name(node.func)
            if fn in SAFE_PARSER_CALLS:
                return True
            if fn.endswith((".loads", ".load", ".parse", ".fromstring", ".safe_load")):
                return True
        return False

    def extract_regex(node: ast.AST | None) -> str | None:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.Name) and node.id in regex_vars:
            return regex_vars[node.id]
        if isinstance(node, ast.Call) and dotted_name(node.func) == "re.compile" and node.args:
            return eval_str(node.args[0])
        return eval_str(node)

    def file_read_prov(node: ast.AST | None) -> dict[str, Any] | None:
        if not isinstance(node, ast.Call):
            return None
        fn = dotted_name(node.func)
        if isinstance(node.func, ast.Attribute) and node.func.attr == "read_text":
            hint = eval_str(node.func.value) or dotted_name(node.func.value)
            fmt = format_from_hint(hint) or "file_text_unknown"
            return {"kind": "file_read", "format": fmt, "source_hint": (hint or "")[:120], "via": "Path.read_text", "line": node.lineno}
        if isinstance(node.func, ast.Attribute) and node.func.attr == "read":
            if isinstance(node.func.value, ast.Name) and node.func.value.id in open_handles:
                return dict(open_handles[node.func.value.id])
            if isinstance(node.func.value, ast.Call) and dotted_name(node.func.value.func) == "open" and node.func.value.args:
                hint = eval_str(node.func.value.args[0]) or ""
                fmt = format_from_hint(hint) or "file_text_unknown"
                return {"kind": "file_read", "format": fmt, "source_hint": hint[:120], "via": "open().read()", "line": node.lineno}
        if fn == "open" and node.args:
            hint = eval_str(node.args[0]) or ""
            fmt = format_from_hint(hint) or "file_text_unknown"
            return {"kind": "file_read", "format": fmt, "source_hint": hint[:120], "via": "open()", "line": node.lineno}
        return None

    def get_prov(node: ast.AST | None) -> dict[str, Any] | None:
        if node is None:
            return None
        if is_safe_parser(node):
            return None
        direct = file_read_prov(node)
        if direct and not (isinstance(node, ast.Call) and dotted_name(node.func) == "open"):
            return direct
        if isinstance(node, ast.Name):
            if node.id in safe_parsed_vars:
                return None
            return provenance.get(node.id)
        if isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Slice):
            base = get_prov(node.value)
            if not base:
                return None
            low = ast.dump(node.slice.lower) if node.slice.lower else ""
            up = ast.dump(node.slice.upper) if node.slice.upper else ""
            has_low_find = "find" in low or "index" in low
            has_up_find = "find" in up or "index" in up
            if has_low_find and not node.slice.upper:
                return {**base, "slice_kind": "unbounded_marker_slice", "via": f"{base['via']} -> [find():]"}
            if has_low_find and has_up_find:
                return {**base, "slice_kind": "fragile_boundary_slice", "via": f"{base['via']} -> [find():find()]"}
            return base
        if isinstance(node, ast.Call):
            fn = dotted_name(node.func)
            if fn in helper_fns and helper_fns[fn].get("return_prov"):
                return helper_fns[fn]["return_prov"]
            if isinstance(node.func, ast.Attribute):
                recv = get_prov(node.func.value)
                if recv and node.func.attr == "split" and node.args:
                    delim = eval_str(node.args[0])
                    if is_structural_split_delim(delim, recv["format"]):
                        return {**recv, "slice_kind": "lexical_construct_split", "via": f"{recv['via']} -> .split({delim!r})"}
                    return recv
        return None

    # Pass 1: collect bindings, open handles, functions, and propagate intra-file provenance
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            helper_fns[node.name] = {
                "node": node,
                "params": [arg.arg for arg in node.args.args],
                "return_prov": None,
            }
        elif isinstance(node, ast.With):
            for item in node.items:
                if isinstance(item.optional_vars, ast.Name) and isinstance(item.context_expr, ast.Call):
                    if dotted_name(item.context_expr.func) == "open" and item.context_expr.args:
                        hint = eval_str(item.context_expr.args[0]) or ""
                        fmt = format_from_hint(hint) or "file_text_unknown"
                        open_handles[item.optional_vars.id] = {
                            "kind": "file_read", "format": fmt, "source_hint": hint[:120],
                            "via": "with open().read()", "line": item.context_expr.lineno,
                        }

    for _ in range(2):
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                name = node.targets[0].id
                if is_safe_parser(node.value):
                    safe_parsed_vars.add(name)
                    continue
                sv = eval_str(node.value)
                if sv is not None:
                    string_consts[name] = sv
                if isinstance(node.value, ast.Call) and dotted_name(node.value.func) == "re.compile" and node.value.args:
                    pat = eval_str(node.value.args[0])
                    if pat is not None:
                        regex_vars[name] = pat
                pr = get_prov(node.value)
                if pr and name not in provenance:
                    provenance[name] = pr
            elif isinstance(node, ast.For) and isinstance(node.target, ast.Name):
                pr = get_prov(node.iter)
                if pr and node.target.id not in provenance:
                    provenance[node.target.id] = pr
            elif isinstance(node, ast.Call):
                fn = dotted_name(node.func)
                if fn in helper_fns:
                    params = helper_fns[fn]["params"]
                    for idx, arg in enumerate(node.args):
                        if idx < len(params):
                            pr = get_prov(arg)
                            if pr and params[idx] not in provenance:
                                provenance[params[idx]] = {**pr, "via": f"{pr['via']} -> param {fn}({params[idx]})"}
        for fn_name, info in helper_fns.items():
            for sub in ast.walk(info["node"]):
                if isinstance(sub, ast.Return) and sub.value is not None:
                    rp = get_prov(sub.value)
                    if rp:
                        info["return_prov"] = rp

    # Pass 2: collect findings
    findings: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, int, str]] = set()

    def add_finding(node: ast.AST, pattern: str, fmt: str, prov: dict[str, Any] | None, mechanism: str, confidence: str | None = None) -> None:
        line = getattr(node, "lineno", 1)
        col = getattr(node, "col_offset", 0) + 1
        key = (rel, line, pattern)
        if key in seen_keys:
            return
        seen_keys.add(key)
        resolved_fmt = fmt or (prov["format"] if prov else "file_text_unknown")
        findings.append({
            "id": f"pybp-{len(findings) + 1}",
            "pattern": pattern,
            "classification": "suspected_mismatch",
            "confidence": confidence or ("high" if prov and prov.get("kind") == "file_read" else "medium"),
            "location": {"file": rel, "line": line, "column": col},
            "input_format": resolved_fmt,
            "provenance": (
                {"kind": prov["kind"], "source_hint": prov.get("source_hint"), "via": prov.get("via")}
                if prov else {"kind": "structural_pattern_cue", "source_hint": None, "via": None}
            ),
            "extraction_logic": snippet(node),
            "failure_mechanism": mechanism,
            "recommended_remediation": REMEDIATION.get(resolved_fmt, REMEDIATION["file_text_unknown"]),
        })

    def inspect_regex(node: ast.AST, target_node: ast.AST | None, pat_node: ast.AST | None, is_assertion: bool = False) -> None:
        pattern = extract_regex(pat_node)
        if not pattern or is_anchored_fixed_scalar_regex(pattern) or is_pure_lexical_regex(pattern):
            return
        if isinstance(target_node, ast.Name) and target_node.id in safe_parsed_vars:
            return
        if is_safe_parser(target_node):
            return
        prov = get_prov(target_node)

        if has_markup_grammar_regex(pattern):
            fmt = prov["format"] if prov and prov["format"] != "file_text_unknown" else ("markdown" if "```" in pattern else "markup")
            add_finding(node, "markup_grammar_mismatch", fmt, prov,
                        "Regex matching markup tags or fenced blocks breaks on nested elements, attributes containing '>', comments, or variable-length fences.",
                        "high" if prov else "medium")
            return
        if has_nested_delimiter_regex(pattern):
            add_finding(node, "nested_delimiter_mismatch", prov["format"] if prov else "source_code", prov,
                        "Regex matching delimited blocks or declarations stops early at the first nested delimiter or matches delimiters inside strings/comments.",
                        "high" if prov else "medium")
            return
        if has_escaped_or_comment_regex(pattern, prov):
            fmt = prov["format"] if prov else ("json_or_config" if ('"' in pattern or "'" in pattern) else "source_code")
            add_finding(node, "escaped_or_commented_token_mismatch", fmt, prov,
                        "Regex matching quoted strings with negated character classes or stripping comments breaks on escaped quotes or comment tokens inside string literals.",
                        "high" if prov else "medium")
            return
        if is_assertion and prov:
            add_finding(node, "false_pass_source_assertion", prov["format"], prov,
                        "Source-level regex assertion over raw or sliced structured text can falsely pass when unrelated scopes or comments contain a match.",
                        "high")
            return
        if prov and (has_property_or_decl_extraction_regex(pattern) or prov.get("slice_kind") in ("unbounded_marker_slice", "lexical_construct_split")):
            add_finding(node, "unbounded_scope_extraction", prov["format"], prov,
                        "Unanchored regex extraction over structured source/SQL/config text can match repeated properties in unrelated scopes, nested blocks, or comments.",
                        "high")

    for node in ast.walk(tree):
        if isinstance(node, ast.Assert):
            if isinstance(node.test, ast.Call):
                fn = dotted_name(node.test.func)
                if fn.startswith("re.") and fn.split(".")[-1] in RE_METHODS and len(node.test.args) >= 2:
                    inspect_regex(node, node.test.args[1], node.test.args[0], is_assertion=True)
            elif isinstance(node.test, ast.Compare) and len(node.test.ops) == 1 and isinstance(node.test.ops[0], ast.NotIn):
                pr = get_prov(node.test.comparators[0])
                if pr and pr.get("slice_kind") in ("fragile_boundary_slice", "unbounded_marker_slice"):
                    add_finding(node, "false_pass_source_assertion", pr["format"], pr,
                                "Negative substring assertion on a find()-sliced source range can vacuously pass if markers are reordered or absent.",
                                "high")
        elif isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Slice):
            pr = get_prov(node)
            if pr and pr.get("slice_kind") == "unbounded_marker_slice":
                add_finding(node, "unbounded_scope_extraction", pr["format"], pr,
                            "Slicing structured source from find(marker) to EOF leaves the end boundary open; downstream matches can bind to later scopes.",
                            "high")
            elif pr and pr.get("slice_kind") == "fragile_boundary_slice":
                add_finding(node, "false_pass_source_assertion", pr["format"], pr,
                            "Slicing between two find() markers depends on declaration order and silently produces an empty string if markers are reordered.",
                            "high")
        elif isinstance(node, ast.Call):
            fn = dotted_name(node.func)
            # re.search(pat, text), re.findall(pat, text), re.sub(pat, repl, text), etc.
            if fn.startswith("re.") and fn.split(".")[-1] in RE_METHODS:
                method = fn.split(".")[-1]
                if method in ("sub", "subn") and len(node.args) >= 3:
                    inspect_regex(node, node.args[2], node.args[0])
                elif len(node.args) >= 2:
                    inspect_regex(node, node.args[1], node.args[0])
            # compiled_pattern.search(text)
            elif isinstance(node.func, ast.Attribute) and node.func.attr in RE_METHODS and isinstance(node.func.value, ast.Name) and node.func.value.id in regex_vars and node.args:
                target = node.args[1] if node.func.attr in ("sub", "subn") and len(node.args) >= 2 else node.args[0]
                inspect_regex(node, target, node.func.value)
            # text.split(';') on SQL/source
            elif isinstance(node.func, ast.Attribute) and node.func.attr == "split" and node.args:
                recv = get_prov(node.func.value)
                delim = eval_str(node.args[0])
                if recv and is_structural_split_delim(delim, recv["format"]):
                    add_finding(node, "unbounded_scope_extraction", recv["format"], recv,
                                f"Splitting {recv['format']} on lexical token {delim!r} ignores string literals, comments, and nested blocks.",
                                "high")

    return findings, []


def analyze(repo: Path, scope_entries: list[str], max_files: int = 6000) -> dict[str, Any]:
    repo = repo.resolve()
    files, omitted, traversal_errors = collect_files(repo, scope_entries, max_files)
    all_findings: list[dict[str, Any]] = []
    parse_errors: list[dict[str, Any]] = []
    for path in files:
        findings, errors = analyze_file(repo, path)
        parse_errors.extend(errors)
        for item in findings:
            item["id"] = f"pybp-{len(all_findings) + 1}"
            all_findings.append(item)
    status = "partial" if (parse_errors or omitted or traversal_errors) else "covered"
    return {
        "status": status,
        "detector": "python-ast",
        "category": "structured_parsing",
        "analysis_scope": "requested",
        "scanned_files": len(files),
        "omissions": {
            "file_limit": len(omitted),
            "parse_errors": parse_errors,
            "traversal_errors": traversal_errors,
        },
        "findings": all_findings,
        "limitations": [
            "AST and intra-module provenance inspection cannot resolve dynamic runtime values or cross-module string flows.",
            "All automated findings are suspected_mismatch candidates; confirm with a grammar-valid counterexample before reporting a confirmed_structural_failure.",
            "Ordinary lexical regexes, anchored fixed-format scalar validation, and post-parser checks are excluded by design.",
            "No target code is imported, executed, or modified.",
        ],
    }


def main(argv: list[str] | None = None) -> int:
    try:
        args = parse_args(argv)
        repo = Path(args.repo).resolve()
        result = analyze(repo, args.scope, args.max_files)
        payload = json.dumps(result, indent=2) + "\n"
        if args.out:
            out_path = Path(args.out)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(payload, encoding="utf-8")
        else:
            sys.stdout.write(payload)
        return 2 if result["status"] == "failed" else 0
    except Exception as exc:
        sys.stderr.write(f"{exc}\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
