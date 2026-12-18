#!/usr/bin/env python3
"""Detector catalog access, framework detection and file-to-part assignment.

A package is split into *parts*: each source file belongs to the first active part framework (catalog order)
whose languages and path globs match it, or else to a plain language part named after its language. Libraries
(e.g. supabase-js, firestore) are attached to the parts that use them. Discovery, rendering and the detector
runner all use the same assignment, so a tool only ever runs on files of the parts it was selected for.

The catalog lives at `<skill>/catalog/catalog.json` in the meta-skill and in every generated child.
"""
from __future__ import annotations

import json
import re
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

sys.dont_write_bytecode = True  # never leave __pycache__ inside a skill folder

CATALOG_SCHEMA = "csm-catalog/1"
CATALOG_PATH = Path(__file__).resolve().parents[1] / "catalog" / "catalog.json"
MATURITY_RANK = {"stable": 0, "experimental": 1, "starter": 2}
METHOD_RANK = {"builtin": 0, "bundled": 1}
# Fields a human fills when approving a runtime check (see child_skill.validate_toolchain).
DECISION_FIELDS = ("target", "connection_env", "edits")
# The checks code_smell_monitor.py runs itself; each belongs to exactly one builtin catalog tool.
BUILTIN_CHECKS = ("ruff", "radon_cc", "radon_mi", "vulture", "bandit", "mypy", "python_brittle_parsing",
                  "package_lint", "eslint", "jscpd", "knip_dead_code", "knip_production",
                  "behavioral_redundancy", "brittle_parsing", "madge_circular", "depcheck",
                  "package_audit", "package_typecheck", "tsc_no_emit", "gitleaks")
MANAGED_METHODS = ("npm", "pip", "go", "system")
IMPORT_SCAN_LIMIT = 400  # files read per part when looking for library imports
IMPORT_SCAN_BYTES = 65536


def load_catalog(path: Path | None = None) -> dict[str, Any]:
    catalog_path = path or CATALOG_PATH
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    errors = validate_catalog(catalog)
    if errors:
        raise ValueError(f"invalid catalog {catalog_path}: " + "; ".join(errors))
    return catalog


def validate_catalog(catalog: Any, base: Path | None = None) -> list[str]:
    """Structural checks; `base` (the catalog folder) also checks fixture and rule paths exist."""
    errors: list[str] = []
    if not isinstance(catalog, dict) or catalog.get("schema") != CATALOG_SCHEMA:
        return [f"schema must be {CATALOG_SCHEMA}"]
    areas = catalog.get("areas")
    languages = catalog.get("languages")
    if not isinstance(areas, dict) or not areas:
        errors.append("areas: mapping required")
        areas = {}
    if not isinstance(languages, dict) or not languages:
        errors.append("languages: mapping required")
        languages = {}
    ids: set[str] = set()
    for index, fw in enumerate(catalog.get("frameworks") or []):
        where = f"frameworks[{index}]"
        if not isinstance(fw, dict) or not fw.get("id") or fw.get("kind") not in ("part", "library"):
            errors.append(f"{where}: id and kind part|library required")
            continue
        if fw["id"] in ids or fw["id"] in languages:
            errors.append(f"{where}: duplicate id {fw['id']}")
        ids.add(fw["id"])
        if fw["kind"] == "part":
            if not fw.get("paths") or not fw.get("languages"):
                errors.append(f"{where}: part needs languages and paths")
            for lang in fw.get("languages", []):
                if lang not in languages:
                    errors.append(f"{where}: unknown language {lang}")
            for area in fw.get("areas", []):
                if area not in areas:
                    errors.append(f"{where}: unknown area {area}")
        if not isinstance(fw.get("signals"), dict) or not fw["signals"]:
            errors.append(f"{where}: signals required")
    errors += validate_tools(catalog.get("tools") or [], catalog, base)
    return errors


def validate_tools(tools: list[Any], catalog: dict[str, Any], base: Path | None = None, where_prefix: str = "tools") -> list[str]:
    errors: list[str] = []
    areas = catalog.get("areas") or {}
    framework_ids = {fw.get("id") for fw in catalog.get("frameworks") or [] if isinstance(fw, dict)}
    seen: set[str] = set()
    for index, tool in enumerate(tools):
        where = f"{where_prefix}[{index}]"
        if not isinstance(tool, dict) or not tool.get("id"):
            errors.append(f"{where}: id required")
            continue
        if tool["id"] in seen:
            errors.append(f"{where}: duplicate id {tool['id']}")
        seen.add(tool["id"])
        if not tool.get("areas") or any(area not in areas for area in tool.get("areas", [])):
            errors.append(f"{where}.areas: known areas required")
        if tool.get("mode") not in ("static", "runtime"):
            errors.append(f"{where}.mode: static or runtime")
        if tool.get("maturity") not in MATURITY_RANK:
            errors.append(f"{where}.maturity: stable, experimental or starter")
        applies = tool.get("applies_to")
        if not isinstance(applies, dict) or not applies:
            errors.append(f"{where}.applies_to: required")
            applies = {}
        for key in ("frameworks_any", "frameworks_none", "libraries_any"):
            for fw in applies.get(key, []):
                if fw not in framework_ids:
                    errors.append(f"{where}.applies_to.{key}: unknown framework {fw}")
        install = tool.get("install")
        method = install.get("method") if isinstance(install, dict) else None
        if method not in (*MANAGED_METHODS, "builtin", "bundled"):
            errors.append(f"{where}.install.method: npm, pip, go, system, builtin or bundled")
            continue
        if method in MANAGED_METHODS:
            for key in ("package", "version", "bin") if method != "system" else ("bin",):
                if not install.get(key):
                    errors.append(f"{where}.install.{key}: required")
            if tool.get("mode") == "static":
                if not isinstance(tool.get("run"), list) or not tool["run"]:
                    errors.append(f"{where}.run: argv list required")
                if not tool.get("output"):
                    errors.append(f"{where}.output: required")
                fixtures = tool.get("fixtures") or {}
                if not fixtures.get("positive") or not fixtures.get("negative"):
                    errors.append(f"{where}.fixtures: positive and negative fixtures required")
                elif base is not None:
                    for kind in ("positive", "negative"):
                        for item in fixtures[kind]:
                            if not (base / item).exists():
                                errors.append(f"{where}.fixtures.{kind}: {item} missing")
        if method == "builtin":
            checks = tool.get("checks")
            if not isinstance(checks, list) or not checks or not set(checks) <= set(BUILTIN_CHECKS):
                errors.append(f"{where}.checks: the runner checks this builtin tool owns, from {', '.join(BUILTIN_CHECKS)}")
        if method == "bundled" and tool.get("run"):
            if not tool.get("output"):
                errors.append(f"{where}.output: required")
            fixtures = tool.get("fixtures") or {}
            if not fixtures.get("positive") or not fixtures.get("negative"):
                errors.append(f"{where}.fixtures: positive and negative fixtures required")
        if tool.get("mode") == "runtime":
            decision = tool.get("decision")
            if not isinstance(decision, dict) or not all(decision.get(key) for key in ("question", "reads", "risks")):
                errors.append(f"{where}.decision: question, reads and risks required (a human decides whether this runs)")
            elif not set(decision.get("requires", [])) <= set(DECISION_FIELDS):
                errors.append(f"{where}.decision.requires: only {', '.join(DECISION_FIELDS)}")
        if method in MANAGED_METHODS:
            if tool.get("rules") and base is not None and not (base / tool["rules"]).is_dir():
                errors.append(f"{where}.rules: {tool['rules']} missing")
    return errors


def tool_index(catalog: dict[str, Any], local_tools: Iterable[dict[str, Any]] = ()) -> dict[str, dict[str, Any]]:
    tools = {tool["id"]: dict(tool, origin="catalog") for tool in catalog.get("tools", [])}
    for tool in local_tools:
        if isinstance(tool, dict) and tool.get("id"):
            tools[tool["id"]] = dict(tool, origin="local")
    return tools


# ---------------------------------------------------------------- globs and assignment

@lru_cache(maxsize=512)
def glob_regex(pattern: str) -> re.Pattern[str]:
    """Translate a path glob (`**`, `*`, `?`, `{a,b}`) into a regex over posix paths."""
    out, i = "", 0
    while i < len(pattern):
        char = pattern[i]
        if pattern.startswith("**/", i):
            out += "(?:.*/)?"
            i += 3
            continue
        if pattern.startswith("**", i):
            out += ".*"
            i += 2
            continue
        if char == "*":
            out += "[^/]*"
        elif char == "?":
            out += "[^/]"
        elif char == "{":
            end = pattern.find("}", i)
            if end == -1:
                out += re.escape(char)
            else:
                out += "(?:" + "|".join(re.escape(part) for part in pattern[i + 1:end].split(",")) + ")"
                i = end
        else:
            out += re.escape(char)
        i += 1
    return re.compile("^" + out + "$")


def matches(path: str, patterns: Iterable[str]) -> bool:
    return any(glob_regex(pattern).match(path) for pattern in patterns)


def language_of(path: str, catalog: dict[str, Any]) -> str | None:
    suffix = Path(path).suffix
    return next((lang for lang, exts in catalog["languages"].items() if suffix in exts), None)


def part_frameworks(catalog: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {fw["id"]: fw for fw in catalog["frameworks"] if fw["kind"] == "part"}


def assign_part(path: str, active_parts: list[str], catalog: dict[str, Any]) -> str | None:
    """The part a package-relative file belongs to: the first active part framework matching it, else its language."""
    language = language_of(path, catalog)
    if language is None:
        return None
    frameworks = part_frameworks(catalog)
    for part in active_parts:
        fw = frameworks.get(part)
        if fw and language in fw["languages"] and matches(path, fw["paths"]):
            return part
    return language


# ---------------------------------------------------------------- dependency manifests

def _deps_package_json(text: str) -> set[str]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return set()
    deps: set[str] = set()
    for key in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
        if isinstance(data.get(key), dict):
            deps |= set(data[key])
    return deps


def _deps_python(text: str) -> set[str]:
    names = re.findall(r"""^\s*["']?([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[[^\]]*\])?\s*(?:[<>=!~;"',]|$)""", text, re.M)
    return {name.lower().replace("_", "-") for name in names}


def _deps_go(text: str) -> set[str]:
    return set(re.findall(r"^\s*(?:require\s+)?([a-zA-Z0-9.\-]+\.[a-z]+/[^\s]+)\s+v", text, re.M))


def _deps_deno(text: str) -> set[str]:
    return {spec.split("@")[0] if not spec.startswith("@") else "@" + spec[1:].split("@")[0]
            for spec in re.findall(r'"(?:npm|jsr):([^"]+)"', text)}


DEP_READERS = {
    "package.json": _deps_package_json, "requirements.txt": _deps_python, "pyproject.toml": _deps_python,
    "setup.cfg": _deps_python, "go.mod": _deps_go, "deno.json": _deps_deno, "deno.jsonc": _deps_deno,
}


def package_dependencies(package_dir: Path) -> set[str]:
    deps: set[str] = set()
    for name, reader in DEP_READERS.items():
        path = package_dir / name
        if path.is_file():
            deps |= reader(path.read_text(encoding="utf-8", errors="replace"))
    return deps


def _imports(package_dir: Path, files: list[str], needles: list[str]) -> bool:
    for item in files[:IMPORT_SCAN_LIMIT]:
        try:
            with (package_dir / item).open("r", encoding="utf-8", errors="replace") as handle:
                text = handle.read(IMPORT_SCAN_BYTES)
        except OSError:
            continue
        if any(needle in text for needle in needles):
            return True
    return False


# ---------------------------------------------------------------- detection

def detect(package_dir: Path, files: list[str], catalog: dict[str, Any]) -> dict[str, Any]:
    """Parts and libraries of one package. `files` are package-relative production source files."""
    deps = package_dependencies(package_dir)
    frameworks = part_frameworks(catalog)
    active: list[str] = []
    for fw in catalog["frameworks"]:
        if fw["kind"] != "part":
            continue
        signals = fw["signals"]
        hit = bool(set(signals.get("deps_any", [])) & deps) or (
            bool(signals.get("files_any")) and any(matches(item, signals["files_any"]) for item in files))
        if hit:
            active.append(fw["id"])
    groups: dict[str, list[str]] = {}
    for item in files:
        part = assign_part(item, active, catalog)
        if part:
            groups.setdefault(part, []).append(item)
    parts = []
    for part, members in sorted(groups.items(), key=lambda kv: (kv[0] not in active, active.index(kv[0]) if kv[0] in active else 0, kv[0])):
        fw = frameworks.get(part)
        languages = sorted({language_of(item, catalog) for item in members} - {None})  # type: ignore[arg-type]
        libraries = []
        for lib in catalog["frameworks"]:
            if lib["kind"] != "library":
                continue
            signals = lib["signals"]
            if lib.get("languages") and not set(lib["languages"]) & set(languages):
                continue
            package_wide = fw is None or fw["paths"] == ["**"]
            if (package_wide and set(signals.get("deps_any", [])) & deps) or \
                    (signals.get("imports_any") and _imports(package_dir, members, signals["imports_any"])):
                libraries.append(lib["id"])
        parts.append({"id": part, "kind": "framework" if fw else "language", "languages": languages,
                      "files": len(members), "libraries": libraries})
    return {"active_parts": [part for part in active if part in groups], "parts": parts}


def part_areas(part: dict[str, Any], catalog: dict[str, Any]) -> list[str]:
    fw = part_frameworks(catalog).get(part["id"])
    if fw and fw.get("areas"):
        return list(fw["areas"])
    if part["languages"] == ["sql"]:
        sql = part_frameworks(catalog).get("postgres-sql") or {}
        return list(sql.get("areas") or catalog["areas"])
    return list(catalog["areas"])


def applies(tool: dict[str, Any], part: dict[str, Any]) -> bool:
    rule = tool.get("applies_to") or {}
    languages = rule.get("languages_any")
    if languages and "*" not in languages and not set(languages) & set(part["languages"]):
        return False
    if rule.get("frameworks_any") and part["id"] not in rule["frameworks_any"]:
        return False
    if part["id"] in rule.get("frameworks_none", []):
        return False
    if rule.get("libraries_any") and not set(rule["libraries_any"]) & set(part.get("libraries", [])):
        return False
    return True


def rank(tool: dict[str, Any]) -> tuple[int, int, str]:
    method = (tool.get("install") or {}).get("method", "")
    return MATURITY_RANK.get(tool.get("maturity", "starter"), 9), METHOD_RANK.get(method, 2), tool["id"]


def candidates(parts: list[dict[str, Any]], tools: dict[str, dict[str, Any]], catalog: dict[str, Any]) -> list[dict[str, Any]]:
    """Per part and area, the applicable static tools in selection order (stable, experimental, starter)."""
    out = []
    for part in parts:
        for area in part_areas(part, catalog):
            ranked = sorted((tool for tool in tools.values()
                             if tool.get("mode") == "static" and area in tool["areas"] and applies(tool, part)), key=rank)
            out.append({"part": part["id"], "area": area, "tools": [tool["id"] for tool in ranked]})
    return out


def runtime_suggestions(parts: list[dict[str, Any]], tools: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    return [{"part": part["id"], "tool": tool["id"], "areas": tool["areas"]}
            for part in parts for tool in tools.values() if tool.get("mode") == "runtime" and applies(tool, part)]
