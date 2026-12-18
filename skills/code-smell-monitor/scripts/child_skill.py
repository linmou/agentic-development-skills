#!/usr/bin/env python3
"""Generate, validate and refresh a repository-owned code-smell-monitor child skill.

The agent owns discovery judgment and writes the child *spec*; this tool owns the
mechanical parts that must be reproducible: a deterministic repository inventory,
rendering managed SKILL.md blocks, input fingerprints, staleness and validation.

Subcommands:
  discover  inventory package roots, stacks, analyzers, skills dirs and existing children
  render    write (or, with --dry-run, preview) the child skill from a spec
  spec      print a child's recorded spec (the starting point for a refresh)
  stale     compare a child's recorded inputs with the repository and upstream
  validate  check a child skill is discoverable, executable and internally consistent
  install-tools  install and verify a child's catalog tools once per repository (git common dir) and
            link the child's git-ignored `.tools/` to that shared install

It only writes inside the child skill directory (or --out for a dry run), except install-tools' shared install.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True
UPSTREAM = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from monitor_freshness import (  # noqa: E402  shared with generated children, which carry a copy
    ANALYZER_PATTERNS, AUXILIARY_SCRIPT_EXTENSIONS, DECISION_DIRS, EXTENSIONS, INSTRUCTION_FILES, INVENTORY_SCHEMA,
    JS_TS_EXTENSIONS, KNOWN_STACKS, LOCKFILES, MANAGED_RE, MANIFESTS, PACKAGE_JSON_TOOLS, PYPROJECT_TOOLS, SCHEMA,
    SCRIPT_KEYS, SKILLS_DIRS, SKIP_DIRS, SUPPORTED_STACKS, TEST_FILE_RE, TYPE_STUB_EXTENSIONS,
    discover, discovery_digest, freshness, is_git, list_files, manifest_kind, owning_root, read_frontmatter, rel, sha,
)
import frameworks  # noqa: E402  detector catalog, also copied into every child
GENERATOR = "code-smell-monitor child_skill.py"
NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")


# All copyable toolkit files, plus stack-selective subsets so children only carry adapters their stacks use.
COPIED_SCRIPTS = ["code_smell_monitor.py", "architecture_graph.py", "python_architecture.py", "python_brittle_parsing.py", "requirement_interpretation.py",
                  "local_detectors.py", "monitor_freshness.py", "frameworks.py", "toolchain.py", "behavioral_redundancy.cjs", "brittle_parsing.cjs", "data_access.cjs",
                  "focused_redundancy.py", "compact_redundancy.py", "source_inventory.cjs"]
COPIED_REFERENCES = ["review-workflow.md", "agent-interpretation.md", "architecture-analysis.md", "redundancy-review.md",
                     "data-access-review.md", "structured-parsing-review.md", "focused-review.md", "tool_matrix.md"]

CORE_SCRIPTS = {"code_smell_monitor.py", "local_detectors.py", "monitor_freshness.py", "frameworks.py", "toolchain.py"}
CATALOG_DIR = UPSTREAM / "catalog"
PYTHON_SCRIPTS = {"architecture_graph.py", "python_architecture.py", "python_brittle_parsing.py", "requirement_interpretation.py"}
JS_SCRIPTS = {"architecture_graph.py", "requirement_interpretation.py", "behavioral_redundancy.cjs", "brittle_parsing.cjs",
              "data_access.cjs", "focused_redundancy.py", "compact_redundancy.py", "source_inventory.cjs"}
CORE_REFERENCES = {"review-workflow.md", "agent-interpretation.md", "data-access-review.md", "tool_matrix.md"}
PYTHON_REFERENCES = {"architecture-analysis.md", "structured-parsing-review.md"}
JS_REFERENCES = {"architecture-analysis.md", "redundancy-review.md", "focused-review.md", "structured-parsing-review.md"}


def copied_sources(spec: dict[str, Any] | None = None) -> dict[str, Path]:
    if spec is None:
        scripts, refs = COPIED_SCRIPTS, COPIED_REFERENCES
    else:
        stacks = {s for pkg in spec.get("packages", []) if isinstance(pkg, dict) for s in pkg.get("stacks", [])}
        uses_arch = any(isinstance(pkg, dict) and pkg.get("architecture") for pkg in spec.get("packages", []))
        want_scripts = set(CORE_SCRIPTS)
        want_refs = set(CORE_REFERENCES)
        if "python" in stacks:
            want_scripts |= PYTHON_SCRIPTS
            want_refs |= PYTHON_REFERENCES
        if {"javascript", "typescript"} & stacks:
            want_scripts |= JS_SCRIPTS
            want_refs |= JS_REFERENCES
        elif uses_arch:
            want_scripts |= {"architecture_graph.py", "requirement_interpretation.py"}
            want_refs |= {"architecture-analysis.md"}
        scripts = [name for name in COPIED_SCRIPTS if name in want_scripts]
        refs = [name for name in COPIED_REFERENCES if name in want_refs]
    files = {f"scripts/{name}": UPSTREAM / "scripts" / name for name in scripts}
    files.update({f"references/{name}": UPSTREAM / "references" / name for name in refs})
    files["catalog/catalog.json"] = CATALOG_DIR / "catalog.json"
    if spec is not None:
        catalog = frameworks.load_catalog()
        tools = {tool["id"]: tool for tool in catalog["tools"]}
        for tool_id in sorted({entry.get("tool") for entry in spec.get("toolchain", []) if isinstance(entry, dict)}):
            tool = tools.get(tool_id)
            if not tool:
                continue
            script = (tool.get("install") or {}).get("script")
            if (tool.get("install") or {}).get("method") == "bundled" and script and script.endswith(".py"):
                files[f"scripts/{script}"] = UPSTREAM / "scripts" / script  # bundled runnable tool, copied only when selected
            folders = [*(tool.get("fixtures") or {}).get("positive", []), *(tool.get("fixtures") or {}).get("negative", [])]
            folders += [tool["rules"]] if tool.get("rules") else []
            for folder in folders:
                source = CATALOG_DIR / folder
                members = [source] if source.is_file() else sorted(item for item in source.rglob("*") if item.is_file())
                files.update({f"catalog/{item.relative_to(CATALOG_DIR).as_posix()}": item for item in members})
    return files


# Managed blocks, in document order, and the spec sections each renders.
BLOCKS = ["workflow", "toolkit", "packages", "toolchain", "analyzers", "rules", "constraints",
          "data-access", "detectors", "coverage", "provenance"]
MANUAL = {
    "manual-rules": "## Manual rules\n\nRules maintained by people. Refresh never rewrites this section.\n\n"
                    "| id | rule | scope | reason | owner |\n|---|---|---|---|---|\n",
    "exceptions": "## Justified exceptions\n\nAccepted findings that reviews report as `excepted`, not as new issues. "
                  "Refresh never rewrites this section.\n\n"
                  "| id | location | finding or rule | justification | owner | review by |\n|---|---|---|---|---|---|\n",
}
MANUAL_RE = re.compile(r"<!-- csm:begin manual=([a-z-]+) -->\n(.*?)<!-- csm:end manual=\1 -->", re.S)


# ---------------------------------------------------------------- helpers

def dumps(value: Any) -> str:
    return json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def slug(text: str) -> str:
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", text.lower())).strip("-") or "root"


def cell(value: Any) -> str:
    if isinstance(value, (list, tuple)):
        value = ", ".join(str(item) for item in value)
    text = str(value if value not in (None, "") else "—")
    return text.replace("|", "\\|").replace("\n", " ")


def table(header: list[str], rows: list[list[Any]]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(cell(item) for item in row) + " |" for row in rows]
    return "\n".join(lines) + "\n"


def inside(repo: Path, value: str) -> Path | None:
    target = (repo / value).resolve()
    try:
        target.relative_to(repo.resolve())
    except ValueError:
        return None
    return target


def strip_lines(value: str) -> str:
    """'src/a.ts:10-20' -> 'src/a.ts'."""
    return re.sub(r":\d+(-\d+)?$", "", value)


def upstream_version() -> str:
    return json.loads((UPSTREAM / "contract.json").read_text())["version"]


# ---------------------------------------------------------------- discovery

def draft_spec(inventory: dict[str, Any]) -> dict[str, Any]:
    packages = []
    for package in inventory["packages"]:
        if not package["stacks"]:
            continue
        packages.append({
            "root": package["root"], "stacks": package["stacks"], "install": package["install"],
            "existing_checks": [f"npm run {key}" for key in package["scripts"]],
            "architecture": False,
            "scopes": [{"name": "package", "paths": [package["root"]], "purpose": "TODO: replace with the smallest meaningful review scopes"}],
        })
    return {
        "schema": SCHEMA, "repo_name": inventory["repo_name"],
        "skills_dir": inventory["proposed_skills_dir"] or ".agents/skills",
        "packages": packages,
        "analyzers": [{"name": item["analyzer"], "config": item["path"], "package": item["package"],
                       "use": "TODO: how reviews use this configuration"} for item in inventory["analyzer_configs"]],
        "rules": [], "constraints": [], "data_access": {"query_apis": [], "entrypoints": []},
        "toolchain": draft_toolchain(inventory), "local_tools": [], "detectors": [], "gaps": draft_gaps(inventory),
        "runtime_checks": draft_runtime_checks(inventory),
        "unknowns": ["Governing decisions not yet assessed: read instruction and decision candidates before adding constraints."],
    }


# ---------------------------------------------------------------- detector catalog and toolchain

def catalog_tools(spec: dict[str, Any] | None = None) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    catalog = frameworks.load_catalog()
    return catalog, frameworks.tool_index(catalog, (spec or {}).get("local_tools", []))


def inventory_parts(inventory: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    return {package["root"]: package.get("parts", []) for package in inventory.get("packages", [])}


def effective_toolchain(spec: dict[str, Any]) -> list[dict[str, Any]]:
    """The spec's toolchain plus the data-access detector for every package with query-API descriptors:
    writing a descriptor is what selects that detector."""
    entries = [entry for entry in spec.get("toolchain", []) if isinstance(entry, dict)]
    for package in spec.get("packages", []):
        if isinstance(package, dict) and query_descriptors(spec, package) and not any(
                entry.get("tool") == "data-access-descriptors" and entry.get("package") == package.get("root") for entry in entries):
            entries.append({"tool": "data-access-descriptors", "package": package["root"], "implicit": True})
    return entries


def catalog_candidates(inventory: dict[str, Any], spec: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Per package, part and area: applicable tools in selection order. Reference for the agent's toolchain choice."""
    catalog, tools = catalog_tools(spec)
    out = []
    for package in inventory.get("packages", []):
        for row in frameworks.candidates(package.get("parts", []), tools, catalog):
            out.append({"package": package["root"], **row})
    return out


def draft_toolchain(inventory: dict[str, Any]) -> list[dict[str, Any]]:
    """Every applicable builtin runner check (they cost no install), plus the first stable candidate for every package,
    part and area still uncovered; the agent reviews and edits it."""
    catalog, tools = catalog_tools()
    chosen: dict[tuple[str, str], set[str]] = {}
    for row in catalog_candidates(inventory):
        usable = [tool for tool in row["tools"] if "query_api_descriptor" not in tools[tool].get("requires", [])]
        builtin = [tool for tool in usable if (tools[tool].get("install") or {}).get("method") == "builtin"]
        for tool in builtin:
            chosen.setdefault((row["package"], tool), set()).add(row["part"])
        stable = [tool for tool in usable if tools[tool].get("maturity") == "stable"]
        pick = None if builtin else (stable or usable or [None])[0]
        if pick:
            chosen.setdefault((row["package"], pick), set()).add(row["part"])
    return [{"tool": tool, "package": root, "parts": sorted(parts)} for (root, tool), parts in sorted(chosen.items())]


def draft_runtime_checks(inventory: dict[str, Any]) -> list[dict[str, Any]]:
    """A pending runtime check wherever a runtime tool could cover a cell the draft toolchain leaves uncovered. Only a
    human moves it to approved or declined; the agent never decides it."""
    _, tools = catalog_tools()
    spec = {"packages": [{"root": package["root"]} for package in inventory.get("packages", []) if package.get("stacks")],
            "toolchain": draft_toolchain(inventory), "gaps": []}
    parts_by_root = inventory_parts(inventory)
    wanted: dict[tuple[str, str], set[str]] = {}
    for row in coverage_matrix(spec, inventory):
        if row["tools"]:
            continue
        part = next(item for item in parts_by_root.get(row["package"], []) if item["id"] == row["part"])
        for suggestion in frameworks.runtime_suggestions([part], tools):
            if row["area"] in suggestion["areas"]:
                wanted.setdefault((row["package"], suggestion["tool"]), set()).add(row["part"])
    return [{"tool": tool, "package": root, "parts": sorted(parts), "decision": "pending"}
            for (root, tool), parts in sorted(wanted.items())]


def draft_gaps(inventory: dict[str, Any]) -> list[dict[str, Any]]:
    """A TODO gap for every package, part and area the draft toolchain leaves uncovered and no runtime check could
    cover; the agent must explain each."""
    spec = {"packages": [{"root": package["root"]} for package in inventory.get("packages", []) if package.get("stacks")],
            "toolchain": draft_toolchain(inventory), "gaps": [], "runtime_checks": draft_runtime_checks(inventory)}
    return [{"area": row["area"], "package": row["package"], "part": row["part"],
             "reason": "TODO: no catalog tool selected; explain why this area is not covered, or add a local tool"}
            for row in coverage_matrix(spec, inventory) if not row["tools"] and not row["pending_decision"]]


def selected_parts(entry: dict[str, Any], tool: dict[str, Any], parts: list[dict[str, Any]]) -> list[str]:
    wanted = entry.get("parts")
    return [part["id"] for part in parts if (not wanted or part["id"] in wanted) and frameworks.applies(tool, part)]


def coverage_matrix(spec: dict[str, Any], inventory: dict[str, Any]) -> list[dict[str, Any]]:
    """One row per package, part and area: the selected tools, a recorded gap, or nothing (uncovered)."""
    catalog, tools = catalog_tools(spec)
    parts_by_root = inventory_parts(inventory)
    rows = []
    for package in spec.get("packages", []):
        root = package["root"]
        for part in parts_by_root.get(root, []):
            for area in frameworks.part_areas(part, catalog):
                covering = []
                for entry in effective_toolchain(spec):
                    tool = tools.get(entry.get("tool"))
                    if entry.get("package") != root or not tool or area not in tool["areas"]:
                        continue
                    if part["id"] in selected_parts(entry, tool, parts_by_root.get(root, [])):
                        covering.append(tool["id"])
                for detector in spec.get("detectors", []):  # repository detectors (custom or native/SARIF)
                    if area in detector.get("categories", []) and (not detector.get("packages") or root in detector["packages"]) \
                            and (not detector.get("parts") or part["id"] in detector["parts"]):
                        covering.append(f"detector:{detector['id']}")
                runtime = runtime_cells(spec, tools, root, part, area)
                covering += [f"runtime:{tool_id}" for tool_id in runtime["approved"]]
                gap = next((gap for gap in spec.get("gaps", []) if gap.get("area") == area
                            and gap.get("package") in (None, root) and gap.get("part") in (None, part["id"])), None)
                pending = runtime["pending"] if not covering else []
                rows.append({"package": root, "part": part["id"], "area": area, "tools": covering,
                             "gap": gap.get("reason") if gap and not covering else None,
                             "not_applicable": bool(gap and not covering and gap.get("not_applicable")),
                             "pending_decision": pending})
    return rows


def validate_toolchain(spec: dict[str, Any], repo: Path, inventory: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    catalog = frameworks.load_catalog()
    local = spec.get("local_tools", [])
    if not isinstance(local, list):
        return ["local_tools: list required"]
    errors += frameworks.validate_tools(local, catalog, base=repo, where_prefix="local_tools")
    catalog_ids = {tool["id"] for tool in catalog["tools"]}
    for index, tool in enumerate(local):
        where = f"local_tools[{index}]"
        if isinstance(tool, dict) and tool.get("id") in catalog_ids:
            errors.append(f"{where}.id: {tool['id']} is a catalog tool; choose another id")
        policy = tool.get("policy") if isinstance(tool, dict) else None
        if not isinstance(policy, dict) or not policy.get("sources") or not policy.get("statement"):
            errors.append(f"{where}.policy: statement and sources (repository rules that allow this tool) required")
        else:
            for path in policy["sources"]:
                check_path(repo, path, f"{where}.policy.sources", errors)
        if isinstance(tool, dict) and tool.get("rules"):
            check_path(repo, tool["rules"], f"{where}.rules", errors)
    _, tools = catalog_tools(spec)
    parts_by_root = inventory_parts(inventory)
    roots = {package.get("root") for package in spec.get("packages", []) if isinstance(package, dict)}
    seen: set[tuple[str, str]] = set()
    for index, entry in enumerate(spec.get("toolchain", [])):
        where = f"toolchain[{index}]"
        if not require(entry, ["tool", "package"], where, errors):
            continue
        tool = tools.get(entry["tool"])
        if tool is None:
            errors.append(f"{where}.tool: unknown tool {entry['tool']!r} (catalog or local_tools)")
            continue
        if entry["package"] not in roots:
            errors.append(f"{where}.package: {entry['package']} is not a listed package root")
            continue
        if (entry["package"], entry["tool"]) in seen:
            errors.append(f"{where}: {entry['tool']} listed twice for {entry['package']}")
        seen.add((entry["package"], entry["tool"]))
        parts = parts_by_root.get(entry["package"], [])
        known = {part["id"] for part in parts}
        for part in entry.get("parts", []) or []:
            if part not in known:
                errors.append(f"{where}.parts: {part} is not a discovered part of {entry['package']} ({', '.join(sorted(known))})")
            elif not frameworks.applies(tool, next(item for item in parts if item["id"] == part)):
                errors.append(f"{where}.parts: {entry['tool']} does not apply to {part}")
        if not selected_parts(entry, tool, parts):
            errors.append(f"{where}: {entry['tool']} applies to no part of {entry['package']}")
        if "query_api_descriptor" in tool.get("requires", []):
            package = next(item for item in spec["packages"] if item.get("root") == entry["package"])
            if not query_descriptors(spec, package):
                errors.append(f"{where}: {entry['tool']} needs a data_access.query_apis descriptor for {entry['package']}")
        if tool.get("mode") == "runtime":
            errors.append(f"{where}: runtime tool {entry['tool']} cannot run in scope commands; list it under runtime_checks")
    for index, entry in enumerate(spec.get("runtime_checks", [])):
        errors += validate_runtime_check(entry, f"runtime_checks[{index}]", tools, roots, parts_by_root, repo)
    for row in coverage_matrix(spec, inventory):
        if not row["tools"] and not row["gap"] and not row["pending_decision"]:
            candidates = next((item["tools"] for item in catalog_candidates(inventory, spec)
                               if item["package"] == row["package"] and item["part"] == row["part"] and item["area"] == row["area"]), [])
            hint = f"select one of {', '.join(candidates)}" if candidates else "no catalog tool applies; add a local tool"
            runtime = sorted({item["tool"] for item in frameworks.runtime_suggestions(
                [part for part in parts_by_root.get(row["package"], []) if part["id"] == row["part"]], tools)
                if row["area"] in item["areas"]})
            hint += f"; or record a pending runtime check for a human to decide ({', '.join(runtime)})" if runtime else ""
            errors.append(f"coverage: {row['package']} / {row['part']} / {row['area']} is uncovered: {hint}, "
                          "or record a gap with this area, package and part")
    return errors


DECISIONS = ("pending", "approved", "declined")
ENV_NAME = re.compile(r"^[A-Z_][A-Z0-9_]*$")


def validate_runtime_check(entry: Any, where: str, tools: dict[str, Any], roots: set[Any],
                           parts_by_root: dict[str, list[dict[str, Any]]], repo: Path) -> list[str]:
    """A runtime check is a decision a human owns. The agent may only record it as `pending`; `approved` and
    `declined` carry who decided and when, and an approval names the fields the tool's `decision.requires` lists."""
    errors: list[str] = []
    if not require(entry, ["tool", "package", "decision"], where, errors) or \
            not all(isinstance(entry, dict) and entry.get(key) for key in ("tool", "package", "decision")):
        if isinstance(entry, dict) and "approved_by" in entry:
            errors.append(f"{where}: use decision: approved with decided_by and decided_on instead of approved_by")
        return errors
    tool = tools.get(entry["tool"])
    if tool is None or tool.get("mode") != "runtime":
        return errors + [f"{where}.tool: {entry['tool']!r} is not a runtime tool"]
    if entry["package"] not in roots:
        errors.append(f"{where}.package: {entry['package']} is not a listed package root")
    parts = parts_by_root.get(entry["package"], [])
    for part in entry.get("parts", []) or []:
        found = next((item for item in parts if item["id"] == part), None)
        if found is None or not frameworks.applies(tool, found):
            errors.append(f"{where}.parts: {entry['tool']} does not apply to {part} in {entry['package']}")
    decision = entry["decision"]
    if decision not in DECISIONS:
        return errors + [f"{where}.decision: one of {', '.join(DECISIONS)}"]
    decided = [key for key in ("decided_by", "decided_on") if entry.get(key)]
    if decision == "pending":
        if decided:
            errors.append(f"{where}: a pending decision has no {' or '.join(decided)}; set decision when a human decides")
        return errors
    for key in ("decided_by", "decided_on"):
        if not entry.get(key):
            errors.append(f"{where}.{key}: required for a {decision} decision (the human who decided, and the date)")
    if decision == "declined":
        if not entry.get("reason"):
            errors.append(f"{where}.reason: required for a declined decision")
        return errors
    for key in (tool.get("decision") or {}).get("requires", []):
        if key == "edits":
            if not isinstance(entry.get("edits"), list):
                errors.append(f"{where}.edits: list of the files changed to enable this check required")
            continue
        if not entry.get(key):
            errors.append(f"{where}.{key}: required to approve {entry['tool']}")
    if entry.get("connection_env") and not ENV_NAME.match(str(entry["connection_env"])):
        errors.append(f"{where}.connection_env: the NAME of an environment variable (e.g. CSM_DB_URL), never a connection string")
    for path in entry.get("edits", []) or []:
        check_path(repo, path, f"{where}.edits", errors)
    return errors


def runtime_cells(spec: dict[str, Any], tools: dict[str, Any], root: str, part: dict[str, Any], area: str) -> dict[str, list[str]]:
    """Runtime checks for one cell, by decision."""
    out: dict[str, list[str]] = {decision: [] for decision in DECISIONS}
    for entry in spec.get("runtime_checks", []):
        tool = tools.get(entry.get("tool")) if isinstance(entry, dict) else None
        if not tool or entry.get("package") != root or area not in tool["areas"] or not frameworks.applies(tool, part):
            continue
        if entry.get("parts") and part["id"] not in entry["parts"]:
            continue
        if entry.get("decision") in out:
            out[entry["decision"]].append(tool["id"])
    return out


def tool_entry(tool: dict[str, Any], repo: Path, child: Path) -> dict[str, Any]:
    """A toolchain.json entry: install recipe, run template and child-relative fixture and rule paths."""
    def child_path(path: str) -> str:
        if tool.get("origin") == "catalog":
            return f"catalog/{path}"
        return os.path.relpath(repo / path, child)

    fixtures = tool.get("fixtures") or {}
    entry = {key: tool[key] for key in ("id", "title", "areas", "mode", "maturity", "install", "run", "output", "options",
                                        "timeout", "misses") if key in tool}
    entry["origin"] = tool.get("origin", "catalog")
    if fixtures:
        entry["fixtures"] = {kind: [child_path(item) for item in fixtures.get(kind, [])] for kind in ("positive", "negative")}
    if tool.get("rules"):
        entry["rules"] = child_path(tool["rules"])
    return entry


def toolchain_file(spec: dict[str, Any], repo: Path) -> dict[str, Any] | None:
    if "toolchain" not in spec:
        return None
    catalog, tools = catalog_tools(spec)
    child = child_dir(repo, spec)
    ids = sorted({entry["tool"] for entry in effective_toolchain(spec) if entry.get("tool") in tools})
    return {"schema": "csm-toolchain/1", "catalog_version": catalog["version"],
            "tools": [tool_entry(tools[tool_id], repo, child) for tool_id in ids]}


def toolchain_detectors(spec: dict[str, Any], package: dict[str, Any], inventory: dict[str, Any]) -> list[dict[str, Any]]:
    """Detector-manifest entries for the runnable tools selected for one package."""
    if "toolchain" not in spec:
        return []
    _, tools = catalog_tools(spec)
    child = child_dir(Path("."), spec)
    parts = inventory_parts(inventory).get(package["root"], [])
    out = []
    for entry in effective_toolchain(spec):
        tool = tools.get(entry.get("tool"))
        if entry.get("package") != package["root"] or not tool or not tool.get("run"):
            continue
        install = tool.get("install") or {}
        resolved = tool_entry(tool, Path("."), child)
        item = {"id": tool["id"], "catalog": tool["id"], "command": tool["run"], "format": tool.get("output", "csm"),
                "categories": tool["areas"], "parts": selected_parts(entry, tool, parts),
                "tool": {"id": tool["id"], "method": install.get("method"), "bin": install.get("bin"), "version": install.get("version")}}
        if resolved.get("rules"):
            item["rules"] = resolved["rules"]
        for key in ("options", "timeout"):
            if key in tool:
                item[key] = tool[key]
        if tool.get("maturity") != "stable":
            item["advisory"] = True
        out.append(item)
    return out


def bundled_parts(spec: dict[str, Any], package: dict[str, Any], inventory: dict[str, Any], tool_id: str) -> list[str] | None:
    """Parts a selected bundled tool runs on, or None when the spec has no toolchain (legacy: whole scope)."""
    if "toolchain" not in spec:
        return None
    _, tools = catalog_tools(spec)
    entry = next((item for item in effective_toolchain(spec) if item.get("tool") == tool_id and item.get("package") == package["root"]), None)
    if entry is None:
        return []
    return selected_parts(entry, tools[tool_id], inventory_parts(inventory).get(package["root"], []))


# ---------------------------------------------------------------- spec validation

def check_path(repo: Path, value: Any, where: str, errors: list[str], directory: bool | None = None) -> None:
    if not isinstance(value, str) or not value:
        errors.append(f"{where}: path required")
        return
    target = inside(repo, strip_lines(value))
    if target is None:
        errors.append(f"{where}: {value} is outside the repository")
    elif not target.exists():
        errors.append(f"{where}: {value} does not exist")
    elif directory is True and not target.is_dir():
        errors.append(f"{where}: {value} is not a directory")


def require(item: Any, keys: list[str], where: str, errors: list[str]) -> bool:
    if not isinstance(item, dict):
        errors.append(f"{where}: object required")
        return False
    for key in keys:
        if item.get(key) in (None, "", []):
            errors.append(f"{where}.{key}: required")
    return True


def unique(items: list[Any], key: str, where: str, errors: list[str]) -> None:
    seen = set()
    for item in items:
        if isinstance(item, dict) and item.get(key) in seen:
            errors.append(f"{where}: duplicate {key} {item.get(key)!r}")
        if isinstance(item, dict):
            seen.add(item.get(key))


def _strings(value: Any, path: str = "") -> list[tuple[str, str]]:
    if isinstance(value, str):
        return [(path or "spec", value)]
    if isinstance(value, dict):
        return [item for key, sub in value.items() for item in _strings(sub, f"{path}.{key}" if path else key)]
    if isinstance(value, list):
        return [item for index, sub in enumerate(value) for item in _strings(sub, f"{path}[{index}]")]
    return []


def validate_spec(spec: dict[str, Any], repo: Path, inventory: dict[str, Any] | None = None) -> list[str]:
    errors: list[str] = []
    if spec.get("schema") != SCHEMA:
        errors.append(f"schema: expected {SCHEMA}")
    for key in ("repo_name", "skills_dir"):
        if not isinstance(spec.get(key), str) or not spec.get(key):
            errors.append(f"{key}: required")
    if isinstance(spec.get("skills_dir"), str) and inside(repo, spec["skills_dir"]) is None:
        errors.append("skills_dir: outside the repository")
    packages = spec.get("packages")
    if not isinstance(packages, list) or not packages:
        errors.append("packages: at least one package root required")
        packages = []
    unique(packages, "root", "packages", errors)
    for index, package in enumerate(packages):
        where = f"packages[{index}]"
        if not require(package, ["root", "stacks", "scopes"], where, errors):
            continue
        check_path(repo, package.get("root"), f"{where}.root", errors, directory=True)
        for stack in package.get("stacks", []):
            if stack not in KNOWN_STACKS:
                errors.append(f"{where}.stacks: unknown stack {stack!r}")
        unique(package.get("scopes", []), "name", f"{where}.scopes", errors)
        for number, scope in enumerate(package.get("scopes", [])):
            swhere = f"{where}.scopes[{number}]"
            if require(scope, ["name", "paths", "purpose"], swhere, errors):
                for path in scope.get("paths", []):
                    check_path(repo, path, f"{swhere}.paths", errors)
                    root = package.get("root", ".")
                    if root != "." and not (path == root or str(path).startswith(root + "/")):
                        errors.append(f"{swhere}.paths: {path} is outside package root {root}")
    for index, analyzer in enumerate(spec.get("analyzers", [])):
        if require(analyzer, ["name", "config"], f"analyzers[{index}]", errors):
            check_path(repo, analyzer.get("config"), f"analyzers[{index}].config", errors)
    configs = {item.get("config") for item in spec.get("analyzers", []) if isinstance(item, dict)}
    for section in ("rules", "constraints"):
        items = spec.get(section, [])
        unique(items, "id", section, errors)
        for index, item in enumerate(items):
            where = f"{section}[{index}]"
            keys = ["id", "category", "selection", "reason", "evidence"] if section == "rules" else \
                ["id", "statement", "sources", "authority", "applies_to"]
            if not require(item, keys, where, errors):
                continue
            if section == "rules" and item.get("selection") not in ("enabled", "advisory", "disabled"):
                errors.append(f"{where}.selection: enabled, advisory or disabled")
            for path in item.get("evidence" if section == "rules" else "sources", []):
                check_path(repo, path, f"{where}.{'evidence' if section == 'rules' else 'sources'}", errors)
            enforcement = item.get("enforcement", "advisory")
            if enforcement not in ("advisory", "configured"):
                errors.append(f"{where}.enforcement: advisory or configured")
            if enforcement == "configured" and item.get("config") not in configs:
                errors.append(f"{where}.enforcement: configured requires config naming a listed analyzer configuration")
    data = spec.get("data_access", {}) or {}
    for index, api in enumerate(data.get("query_apis", [])):
        where = f"data_access.query_apis[{index}]"
        if require(api, ["name", "call", "sources"], where, errors):
            for path in api.get("sources", []):
                check_path(repo, path, f"{where}.sources", errors)
            roots = {package.get("root") for package in packages if isinstance(package, dict)}
            for root in api.get("packages", []):
                if root not in roots:
                    errors.append(f"{where}.packages: {root} is not a listed package root")
            descriptor = api.get("descriptor")
            if descriptor is not None:
                entry = descriptor.get("entry", {}) if isinstance(descriptor, dict) else {}
                if not (entry.get("methods") or entry.get("functions")):
                    errors.append(f"{where}.descriptor.entry: methods or functions required")
                for key in ("read", "write", "bounds", "bound_args", "read_resources", "write_resources"):
                    if not isinstance(descriptor.get(key, []), list):
                        errors.append(f"{where}.descriptor.{key}: list required")
    for index, obs in enumerate(data.get("observations", [])):
        where = f"data_access.observations[{index}]"
        if require(obs, ["file", "line", "source", "summary"], where, errors):
            check_path(repo, obs.get("file"), f"{where}.file", errors)
            check_path(repo, obs.get("source"), f"{where}.source", errors)
    for index, entry in enumerate(data.get("entrypoints", [])):
        if require(entry, ["name", "paths"], f"data_access.entrypoints[{index}]", errors):
            for path in entry.get("paths", []):
                check_path(repo, path, f"data_access.entrypoints[{index}].paths", errors)
    placeholders = [path for path, value in _strings(spec) if re.match(r"\s*TODO\b", value)]
    errors += [f"{path}: replace the draft placeholder" for path in placeholders]
    unique(spec.get("detectors", []), "id", "detectors", errors)
    for index, detector in enumerate(spec.get("detectors", [])):
        where = f"detectors[{index}]"
        required_keys = ["id", "command", "categories"] if isinstance(detector, dict) and detector.get("shared") else \
            ["id", "command", "categories", "path", "fixtures"]
        if require(detector, required_keys, where, errors):
            command = detector.get("command")
            if not isinstance(command, list) or not all(isinstance(arg, str) and arg for arg in command):
                errors.append(f"{where}.command: argv list of strings required")
            fmt = detector.get("format", "csm")
            if fmt not in ("csm", "sarif"):
                errors.append(f"{where}.format: 'csm' or 'sarif' required")
            if detector.get("path") is not None:
                check_path(repo, detector.get("path"), f"{where}.path", errors)
            roots = {package.get("root") for package in packages if isinstance(package, dict)}
            for root in detector.get("packages", []):
                if root not in roots:
                    errors.append(f"{where}.packages: {root} is not a listed package root")
            fixtures = detector.get("fixtures")
            if fixtures is not None or not detector.get("shared"):
                fixtures = fixtures if isinstance(fixtures, dict) else {}
                if not fixtures.get("positive") or not fixtures.get("negative"):
                    errors.append(f"{where}.fixtures: positive and negative fixtures required")
                else:
                    for kind in ("positive", "negative"):
                        for path in fixtures[kind]:
                            check_path(repo, path, f"{where}.fixtures.{kind}", errors)
    for index, gap in enumerate(spec.get("gaps", [])):
        if require(gap, ["area", "reason"], f"gaps[{index}]", errors) and gap.get("package") is not None:
            if gap["package"] not in {package.get("root") for package in packages if isinstance(package, dict)}:
                errors.append(f"gaps[{index}].package: {gap['package']} is not a listed package root")
        if isinstance(gap, dict) and "not_applicable" in gap:
            if not isinstance(gap["not_applicable"], bool):
                errors.append(f"gaps[{index}].not_applicable: true or false required")
            elif gap["not_applicable"] and not (gap.get("package") and gap.get("part")):
                errors.append(f"gaps[{index}].not_applicable: name the package and part the area does not apply to")
    if not isinstance(spec.get("unknowns", []), list):
        errors.append("unknowns: list required")
    if "toolchain" in spec and not errors:
        if not isinstance(spec["toolchain"], list):
            return errors + ["toolchain: list required"]
        inventory = inventory if inventory is not None else discover(repo)
        errors += validate_toolchain(spec, repo, inventory)
        tool_ids = {entry.get("tool") for entry in spec["toolchain"] if isinstance(entry, dict)}
        errors += [f"detectors: id {item['id']} collides with a toolchain tool" for item in spec.get("detectors", [])
                   if isinstance(item, dict) and item.get("id") in tool_ids]
    return errors


# ---------------------------------------------------------------- rendering

def skill_name(spec: dict[str, Any]) -> str:
    return spec.get("skill_name") or f"{slug(spec['repo_name'])}-code-smell-monitor"


def child_dir(repo: Path, spec: dict[str, Any]) -> Path:
    return repo / spec["skills_dir"] / skill_name(spec)


def report_dir(package: dict[str, Any], scope: dict[str, Any]) -> str:
    return f".code-smell-monitor/{slug(package['root'])}-{slug(scope['name'])}"


def query_descriptors(spec: dict[str, Any], package: dict[str, Any]) -> dict[str, Any] | None:
    """The csm-query-apis/1 file for one JS/TS package, or None when no API has a descriptor."""
    data = spec.get("data_access") or {}
    apis = [{"name": api["name"], **api["descriptor"]} for api in data.get("query_apis", [])
            if api.get("descriptor") and (not api.get("packages") or package["root"] in api["packages"])]
    if not apis or not {"javascript", "typescript"} & set(package.get("stacks", [])):
        return None
    root = package["root"]
    observations = []
    for obs in data.get("observations", []):
        file = obs["file"]
        if root == "." or file.startswith(root + "/"):
            observations.append({**obs, "file": file if root == "." else file[len(root) + 1:]})
    return {"schema": "csm-query-apis/1", "apis": apis, "observations": observations}


JS_STACKS = {"javascript", "typescript"}
JS_EXTENSIONS = tuple(sorted(JS_TS_EXTENSIONS))


def owning_package(spec: dict[str, Any], path: str) -> dict[str, Any] | None:
    best = None
    for package in spec.get("packages", []):
        root = package["root"]
        if (root == "." or path == root or path.startswith(root + "/")) and (best is None or len(root) > len(best["root"])):
            best = package
    return best


def local_data_access_covered(spec: dict[str, Any], package: dict[str, Any]) -> bool:
    return any("data_access" in item.get("categories", [])
               and (not item.get("packages") or package["root"] in item["packages"])
               for item in spec.get("detectors", []))


def entrypoint_analyzed(spec: dict[str, Any], path: str) -> bool:
    package = owning_package(spec, path)
    if not package:
        return False
    if local_data_access_covered(spec, package):
        return True
    return bool(query_descriptors(spec, package) and path.endswith(JS_EXTENSIONS))


def query_api_detector_label(spec: dict[str, Any], api: dict[str, Any]) -> str:
    target_pkgs = [package for package in spec.get("packages", [])
                   if not api.get("packages") or package["root"] in api["packages"]]
    js_roots = [package["root"] for package in target_pkgs
                if api.get("descriptor") and (JS_STACKS & set(package.get("stacks", [])))]
    local_roots = [package["root"] for package in target_pkgs if local_data_access_covered(spec, package)]
    if js_roots:
        non_js = [package["root"] for package in target_pkgs
                  if not (JS_STACKS & set(package.get("stacks", []))) and not local_data_access_covered(spec, package)]
        suffix = f"; {', '.join(non_js)} unanalyzed (non-JS/TS)" if non_js else ""
        return f"scripts/data_access.cjs ({', '.join(js_roots)}){suffix}"
    if local_roots:
        return f"local detector ({', '.join(local_roots)})"
    if api.get("descriptor"):
        return "none (JS/TS detector only)"
    return "none (no descriptor)"


def gap_candidates(inventory: dict[str, Any], spec: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Reference coverage-gap candidates from discovery and data-access hints.

    Surfaced in `discover` output and as non-blocking `render` warnings when unmentioned; never
    force-injected into SKILL.md, because the agent owns repo-specific gap selection and wording.
    """
    gaps: list[dict[str, Any]] = []
    listed_map = {package["root"]: package for package in (spec or {}).get("packages", []) if isinstance(package, dict)}
    for item in inventory.get("unsupported", []):
        root, _, lang = item.partition(":")
        tokens = [t.lower() for t in (root, lang) if t and t != "."] or [item.lower()]
        if spec is None or root not in listed_map or lang not in listed_map[root].get("stacks", []):
            gaps.append({"area": f"stack {item}",
                         "reason": "The runner has no built-in suite for this stack; list the package and select "
                                   "catalog tools for its parts (discover lists candidates), or record the gap.",
                         "match_tokens": tokens})
        else:
            pkg = listed_map[root]
            if "toolchain" not in spec:
                covered_cats = {cat for det in package_detectors(spec, pkg) for cat in det.get("categories", [])}
                uncovered_cats = sorted({"static_safety", "dead_code"} - covered_cats)
                if uncovered_cats:
                    gaps.append({"area": f"checks in {root} ({lang})",
                                 "reason": "No built-in suite covers this stack; select catalog tools or configure a "
                                           f"native/SARIF detector, or record {', '.join(uncovered_cats)} gaps.",
                                 "match_tokens": tokens})
    if spec is None and not inventory.get("packages"):
        gaps.append({"area": "package roots", "reason": "No package manifest found; select scopes manually.",
                     "match_tokens": ["package roots"]})
    for kind, entry in inventory.get("unowned_sources", {}).items():
        gaps.append({"area": f"{kind} outside package roots",
                     "reason": f"{entry['files']} files in {', '.join(entry['dirs'])} belong to no package manifest; "
                               "the scope commands do not cover them.",
                     "match_tokens": [kind.lower()]})
    if spec is None and not inventory.get("analyzer_configs"):
        gaps.append({"area": "analyzer configuration",
                     "reason": "No repository analyzer configuration found; bundled defaults only.",
                     "match_tokens": ["analyzer"]})
    catalog = [folder for folder in inventory.get("skill_folders_excluded", []) if not folder.startswith(".")]
    if catalog:
        roots = sorted({folder.split("/")[0] for folder in catalog})
        gaps.append({"area": "skill folders",
                     "reason": f"{len(catalog)} skill folder(s) under {', '.join(roots)} "
                               "are skipped by discovery; review them as code only through an explicit scope.",
                     "match_tokens": ["skill"]})
    if spec is None:
        return gaps
    listed = set(listed_map)
    for package in inventory.get("packages", []):
        if package["supported"] and package["root"] not in listed:
            gaps.append({"area": f"package {package['root']}",
                         "reason": "Discovered package root with a supported stack that no scope covers.",
                         "match_tokens": [package["root"].lower()]})
    discovered = {package["root"]: package["stacks"] for package in inventory.get("packages", [])}
    data = spec.get("data_access") or {}
    apis = data.get("query_apis", [])
    if apis or data.get("entrypoints"):
        for api in apis:
            target_pkgs = [p for p in spec.get("packages", []) if not api.get("packages") or p["root"] in api["packages"]]
            if not api.get("descriptor"):
                if not target_pkgs or any(not local_data_access_covered(spec, p) for p in target_pkgs):
                    gaps.append({"area": f"data access: {api['name']}",
                                 "reason": "No descriptor or local data-access detector analyzes this query API.",
                                 "match_tokens": [api["name"].lower()]})
            else:
                for root in api.get("packages", []):
                    pkg = next((p for p in spec.get("packages", []) if p["root"] == root), None)
                    if pkg and not (JS_STACKS & set(pkg.get("stacks", []))) and not local_data_access_covered(spec, pkg):
                        gaps.append({"area": f"data access: {api['name']} in {root}",
                                     "reason": "The bundled data-access detector analyzes JS/TS only; this package's queries are not analyzed.",
                                     "match_tokens": [api["name"].lower(), *( [root.lower()] if root != "." else [] )]})
        for package in spec.get("packages", []):
            if local_data_access_covered(spec, package):
                continue
            if not (JS_STACKS & set(package.get("stacks", []))):
                stacks_list = package.get("stacks", [])
                tokens = [s.lower() for s in stacks_list] + ([package["root"].lower()] if package["root"] != "." else [])
                gaps.append({"area": f"data access in {package['root']}",
                             "reason": f"The bundled data-access detector analyzes JS/TS only; {', '.join(stacks_list)} "
                                       "query paths in this package are not analyzed.",
                             "match_tokens": tokens or ["data access"]})
            else:
                others = sorted(set(discovered.get(package["root"], package.get("stacks", []))) - JS_STACKS - {"sql"})
                if others and query_descriptors(spec, package):
                    tokens = [s.lower() for s in others] + ([package["root"].lower()] if package["root"] != "." else [])
                    gaps.append({"area": f"data access in {package['root']} ({', '.join(others)})",
                                 "reason": "Non-test non-JS/TS source exists in this package; bundled data_access.cjs "
                                           "analyzes JS/TS only and marks non-JS/TS files in a reviewed scope partial.",
                                 "match_tokens": tokens})
        for entry in data.get("entrypoints", []):
            uncovered = [path for path in entry.get("paths", []) if not entrypoint_analyzed(spec, path)]
            if uncovered:
                gaps.append({"area": f"data access entrypoint {entry['name']}",
                             "reason": f"{', '.join(uncovered)} is not covered by a configured data-access detector.",
                             "match_tokens": [entry["name"].lower(), *(p.lower() for p in uncovered)]})
    return gaps


def unmentioned_gap_warnings(inventory: dict[str, Any], spec: dict[str, Any]) -> list[str]:
    # Structured per-area coverage gaps (with a package) answer the coverage table, not these repository-level candidates.
    recorded_text = " ".join(f"{item.get('area', '')} {item.get('reason', '')}".lower() for item in spec.get("gaps", [])
                             if not item.get("package"))
    warnings: list[str] = []
    for candidate in gap_candidates(inventory, spec):
        area = candidate["area"]
        tokens = candidate.get("match_tokens", [])
        if area.lower() in recorded_text or (tokens and any(token in recorded_text for token in tokens)
                                             and all(token in recorded_text for token in tokens[:1])):
            continue
        warnings.append(f"candidate coverage gap not mentioned in spec.gaps (review with repo judgment): {area} — {candidate['reason']}")
    return warnings


def package_detectors(spec: dict[str, Any], package: dict[str, Any],
                      inventory: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    detectors = [item for item in spec.get("detectors", []) if not item.get("packages") or package["root"] in item["packages"]]
    if query_descriptors(spec, package):
        item: dict[str, Any] = {"id": "data-access", "shared": True, "categories": ["data_access"], "command": [
            "node", "{scripts}/data_access.cjs", "--repo", "{repo}", "--scope-file", "{scope_file}", "--out", "{out}",
            "--query-apis", f"{{manifest_dir}}/{slug(package['root'])}.query-apis.json"]}
        parts = bundled_parts(spec, package, inventory, "data-access-descriptors") if inventory is not None else None
        if parts:
            item["parts"] = parts
        detectors.insert(0, item)
    if inventory is not None:
        detectors += toolchain_detectors(spec, package, inventory)
    elif any(entry.get("package") == package["root"] for entry in spec.get("toolchain", [])):
        detectors += [{"id": entry["tool"], "categories": []} for entry in spec.get("toolchain", [])
                      if entry.get("package") == package["root"] and (catalog_tools(spec)[1].get(entry["tool"]) or {}).get("run")]
    return detectors


def manifest_path(spec: dict[str, Any], package: dict[str, Any]) -> str:
    return f"{spec['skills_dir']}/{skill_name(spec)}/detectors/{slug(package['root'])}.json"


def scope_request(spec: dict[str, Any], package: dict[str, Any], scope: dict[str, Any]) -> dict[str, Any]:
    """The upstream Request for one scope; repo-relative paths, run from the repository root."""
    root = package["root"]
    paths = [Path(path).relative_to(root).as_posix() or "." if root != "." else path for path in scope["paths"]]
    request: dict[str, Any] = {"repo": root, "scope": paths, "install": "never", "out": report_dir(package, scope)}
    if package.get("architecture"):
        request["architecture"] = True
    if package_detectors(spec, package) or "toolchain" in spec:  # the manifest also carries the builtin selection
        request["local_detectors"] = manifest_path(spec, package)
    request["child_skill"] = f"{spec['skills_dir']}/{skill_name(spec)}"
    return request


FLAGS = {"repo": "--repo", "scope": "--scope", "install": "--install", "architecture": "--architecture",
         "local_detectors": "--local-detectors", "out": "--out", "child_skill": "--child-skill"}


def scope_command(spec: dict[str, Any], package: dict[str, Any], scope: dict[str, Any]) -> str:
    parts = [f"python3 {spec['skills_dir']}/{skill_name(spec)}/scripts/code_smell_monitor.py"]
    request = scope_request(spec, package, scope)
    for key in [key for key in FLAGS if key in request]:
        value = request[key]
        if value is True:
            parts.append(FLAGS[key])
        else:
            parts.append(f"{FLAGS[key]} {' '.join(value) if isinstance(value, list) else value}")
    return " ".join(parts)


def inputs_by_block(spec: dict[str, Any], repo: Path) -> dict[str, list[str]]:
    blocks: dict[str, set[str]] = {block: set() for block in BLOCKS}
    for package in spec.get("packages", []):
        base = repo / package["root"]
        if base.is_dir():
            for item in sorted(base.iterdir()):
                if item.is_file() and (manifest_kind(item.name) or item.name in LOCKFILES):
                    blocks["packages"].add(rel(item, repo))
    for analyzer in spec.get("analyzers", []):
        blocks["analyzers"].add(analyzer["config"])
    for rule in spec.get("rules", []):
        blocks["rules"] |= {strip_lines(path) for path in rule.get("evidence", [])}
    for constraint in spec.get("constraints", []):
        blocks["constraints"] |= {strip_lines(path) for path in constraint.get("sources", [])}
    for api in (spec.get("data_access") or {}).get("query_apis", []):
        blocks["data-access"] |= {strip_lines(path) for path in api.get("sources", [])}
    for obs in (spec.get("data_access") or {}).get("observations", []):
        blocks["data-access"].add(strip_lines(obs["source"]))
    for detector in spec.get("detectors", []):
        if detector.get("path"):
            blocks["detectors"].add(strip_lines(detector["path"]))
    return {block: sorted(path for path in paths if (repo / path).is_file()) for block, paths in blocks.items() if paths}


def fingerprints(paths: list[str], repo: Path) -> dict[str, str | None]:
    return {path: sha((repo / path).read_bytes()) if (repo / path).is_file() else None for path in paths}


def render_blocks(spec: dict[str, Any], repo: Path, version: str, inventory: dict[str, Any] | None = None) -> dict[str, str]:
    inventory = inventory if inventory is not None else discover(repo)
    discovered = {package["root"]: package["stacks"] for package in inventory.get("packages", [])}
    spec = {**spec, "packages": [{**package, "discovered_stacks": discovered.get(package["root"], package.get("stacks", []))}
                                 for package in spec.get("packages", [])]}
    name = skill_name(spec)
    child = f"{spec['skills_dir']}/{name}"
    blocks: dict[str, str] = {}
    statuses = json.loads((UPSTREAM / "contract.json").read_text())["rules"]
    blocks["workflow"] = (
        "## Review workflow\n\n"
        "Every review runs this sequence with this skill's own files; it needs no other skill.\n\n"
        "1. **Check freshness.** Run the freshness command in *Toolkit*. `fresh` → continue. `stale` → name the "
        "affected sections in the report and treat them as provisional; bringing them back in line is a refresh "
        "(the `code-smell-monitor` skill's *Refresh* mode), not part of the review. `modified_copies` → report that "
        "the copied toolkit was edited locally.\n"
        + (f"   Then self-check the tools: `python3 {child}/scripts/toolchain.py status` (exit 0: every selected tool is "
           "installed and verified for its pinned version). Exit 1 → get them installed before any scope command; "
           "installing is the `code-smell-monitor` skill's *Install tools* mode, not part of the review. If they "
           "cannot be installed, the result is `incomplete` and the report names the missing tools.\n"
           if "toolchain" in spec else "")
        + "2. **Pick the smallest scope** from *Package roots and commands* that covers the change or question; add paths "
        "only when the question needs them.\n"
        "3. **Run the scope command** and read its result `status` with *Toolkit → Result rules*. Local detectors run "
        "inside the same command.\n"
        f"4. **Interpret** findings with *Rule selection*, *Architecture and data-access constraints*, *Manual rules* "
        f"and `{child}/references/review-workflow.md`. Findings matching *Justified exceptions* are reported as "
        "`excepted`.\n"
        "5. **Report** in the run's `code_smell_report.md`: status, scope, commands, findings with evidence labels, "
        "excepted findings, and every *Coverage gaps* entry that touches the scope.\n\n"
        "**Done when** each reported finding cites a location and evidence label, and the report states the status, "
        "freshness and coverage gaps for the reviewed scope.\n"
    )
    all_stacks = {s for pkg in spec.get("packages", []) for s in pkg.get("stacks", [])}
    req_parts = ["Python 3.10+"]
    if JS_STACKS & all_stacks:
        req_parts.append("Node.js with `typescript` resolvable from the package for the JS/TS adapters")
    if "toolchain" in spec:
        req_parts.append("the catalog tools in *Toolchain and coverage*, installed into this skill's `.tools/` folder")
    req_parts.append("the repository's own or SARIF analyzers where commands use them")
    blocks["toolkit"] = (
        "## Toolkit\n\n"
        f"This skill is self-contained. `{child}/scripts/` holds its analyzers and `{child}/references/` its "
        f"interpretation guides, copied from `code-smell-monitor` contract `{version}`; `provenance.json` records "
        "their hashes. Put project-specific logic in `detectors/`, not in the copies. Run everything from the "
        "repository root.\n\n"
        "Freshness (exit 0 fresh, 1 stale):\n\n"
        f"```bash\npython3 {child}/scripts/monitor_freshness.py --repo . --child {child}\n```\n\n"
        f"Requirements: {'; '.join(req_parts)}. Missing tools are reported as unavailable coverage.\n\n"
        "Result rules (status: first match wins):\n\n" + "\n".join(f"- {rule}" for rule in statuses) + "\n"
    )
    rows, setup = [], []
    for package in spec["packages"]:
        if package.get("install"):
            setup.append(f"- `{package['root']}`: `{package['install']}` (project dependencies; run only when allowed)")
        for check in package.get("existing_checks", []):
            setup.append(f"- `{package['root']}`: existing check `{check}`")
        for scope in package["scopes"]:
            rows.append([f"`{package['root']}`", scope["name"], scope["purpose"], f"`{scope_command(spec, package, scope)}`"])
    blocks["packages"] = (
        "## Package roots and commands\n\n"
        "Run from the repository root. Keep a command's flags unchanged when comparing runs and add a suffix to `--out` "
        "for a before/after pair.\n\n" + table(["package root", "scope", "purpose", "command"], rows)
        + ("\nSetup and existing checks:\n\n" + "\n".join(setup) + "\n" if setup else "")
    )
    blocks["toolchain"] = toolchain_block(spec, repo, inventory, child)
    analyzers = spec.get("analyzers", [])
    blocks["analyzers"] = "## Analyzer configuration\n\n" + (
        table(["analyzer", "config", "package", "use"],
              [[item["name"], f"`{item['config']}`", item.get("package"), item.get("use")] for item in analyzers])
        if analyzers else "No repository analyzer configuration recorded; reviews use bundled defaults.\n")
    rules = spec.get("rules", [])
    blocks["rules"] = (
        "## Rule selection\n\n"
        "`enabled` rules are reported as findings, `advisory` rules as review candidates, `disabled` rules are not "
        "reported. Only `configured` enforcement backed by an analyzer configuration may block; everything else is "
        "advisory.\n\n" + (table(["id", "category", "selection", "enforcement", "reason", "evidence"],
                                 [[item["id"], item["category"], item["selection"], item.get("enforcement", "advisory"),
                                   item["reason"], item["evidence"]] for item in rules])
                           if rules else "No project-specific rule selection recorded; upstream defaults apply.\n"))
    constraints = spec.get("constraints", [])
    blocks["constraints"] = (
        "## Architecture and data-access constraints\n\n"
        "Constraints come from repository sources with the authority recorded here. Inferred intent stays advisory.\n\n"
        + (table(["id", "statement", "sources", "authority", "enforcement", "applies to", "conflicts"],
                 [[item["id"], item["statement"], item["sources"], item["authority"],
                   item.get("enforcement", "advisory"), item["applies_to"], item.get("conflicts")] for item in constraints])
           if constraints else "No governing constraints recorded. Absence of constraints is a coverage gap, not approval.\n"))
    data = spec.get("data_access") or {}
    apis, entries = data.get("query_apis", []), data.get("entrypoints", [])
    text = "## Data access\n\n"
    if apis:
        text += "Query APIs:\n\n" + table(
            ["name", "call shape", "bounds", "pagination", "data-access detector", "sources"],
            [[api["name"], f"`{api['call']}`", api.get("bounds"), api.get("pagination"),
              query_api_detector_label(spec, api), api["sources"]] for api in apis])
    if entries:
        text += "\nEntrypoints whose load paths matter for over-fetching, client-side pagination, N+1 and repeated reads:\n\n"
        text += table(["entrypoint", "paths", "data-access detector", "notes"],
                      [[item["name"], item["paths"],
                        "yes" if all(entrypoint_analyzed(spec, path) for path in item["paths"]) else "no (see coverage gaps)",
                        item.get("notes")] for item in entries])
    observations = data.get("observations", [])
    if observations:
        text += "\nCited observations (the only basis for `observed` findings):\n\n" + table(
            ["location", "kind", "source", "summary"],
            [[f"{obs['file']}:{obs['line']}", obs.get("kind"), obs["source"], obs["summary"]] for obs in observations])
    if not apis and not entries:
        text += "No query APIs or entrypoints recorded.\n"
    text += ("\nStatic findings are `static_risk`. Only an existing trace, query log or query plan supports `observed` "
             "cost; cite it. Static evidence never establishes how many rows or scans executed.\n")
    blocks["data-access"] = text
    detectors = spec.get("detectors", [])
    shared_roots = [package["root"] for package in spec["packages"] if query_descriptors(spec, package)]
    shared = ("The `data-access` detector (`scripts/data_access.cjs`) runs on JS/TS ASTs only with the *Data access* "
              f"query-API descriptors for {', '.join(f'`{root}`' for root in shared_roots)}; non-test non-JS/TS source "
              "files or unmatched descriptors in a reviewed scope are reported as `partial`. It was fixture-tested in "
              "`code-smell-monitor` before it was copied.\n\n") if shared_roots else ""

    def _det_source(item: dict[str, Any]) -> str:
        base = f"`{item['path']}`" if item.get("path") else f"`{item['command'][0]}`"
        return f"{base} (sarif)" if item.get("format") == "sarif" else base

    def _det_fixtures(item: dict[str, Any]) -> str:
        fix = item.get("fixtures")
        if isinstance(fix, dict) and (fix.get("positive") or fix.get("negative")):
            return f"{len(fix.get('positive', []))} positive / {len(fix.get('negative', []))} negative"
        return "external tool"

    blocks["detectors"] = "## Local detectors\n\n" + shared + (
        "Scope commands pass the package's manifest with `--local-detectors`. Check them against their fixtures with "
        f"`python3 {child}/scripts/local_detectors.py --manifest {child}/detectors/<package>.json --base .`.\n\n"
        + table(["id", "categories", "packages", "source", "fixtures"],
              [[item["id"], item["categories"], item.get("packages") or "all", _det_source(item), _det_fixtures(item)]
               for item in detectors])
        + "\nA local detector that fails or is missing makes coverage `incomplete`.\n"
        if detectors else "No project-local detectors.\n")
    gaps = [gap for gap in spec.get("gaps", []) if not gap.get("not_applicable")]
    not_applicable = [gap for gap in spec.get("gaps", []) if gap.get("not_applicable")]
    unknowns = spec.get("unknowns", [])
    blocks["coverage"] = "## Coverage gaps and unknowns\n\nCarry every entry touching the reviewed scope into the report.\n\n" + (
        table(["area", "reason"], [[gap["area"] + (f" ({gap['package']} / {gap['part']})" if gap.get("part") else ""), gap["reason"]]
                                   for gap in gaps])
        if gaps else "No repository-specific coverage gaps recorded in spec; consult the Data access detector columns and per-scope runtime coverage status (`partial` / `incomplete` / `unavailable`) rather than treating unanalyzed stacks as clean.\n") + (
        "\nUnknowns:\n\n" + "\n".join(f"- {item}" for item in unknowns) + "\n" if unknowns else "") + (
        "\nNot applicable (the area has nothing to review in that part; report it as not applicable, not as a gap):\n\n"
        + table(["package", "part", "area", "reason"], [[gap["package"], gap["part"], gap["area"], gap["reason"]] for gap in not_applicable])
        if not_applicable else "")
    inputs = inputs_by_block(spec, repo)
    listed = sorted({path for paths in inputs.values() for path in paths})
    blocks["provenance"] = (
        "## Provenance\n\n"
        f"Generated by `{GENERATOR}` ({SCHEMA}) from `code-smell-monitor` contract `{version}`. `provenance.json` "
        "holds the spec, input fingerprints, block hashes and copied-file hashes that the freshness check compares.\n\n"
        + (f"Fingerprinted inputs ({len(listed)}): " + ", ".join(f"`{path}`" for path in listed) + "\n" if listed else "")
    )
    return blocks


def toolchain_block(spec: dict[str, Any], repo: Path, inventory: dict[str, Any], child: str) -> str:
    head = "## Toolchain and coverage\n\n"
    if "toolchain" not in spec:
        return head + ("This child predates the detector catalog: reviews run the runner's built-in suites only. "
                       "Refresh it to select catalog tools per package part and record coverage per area.\n")
    catalog, tools = catalog_tools(spec)
    matrix = coverage_matrix(spec, inventory)
    areas = list(catalog["areas"])
    parts_by_root = inventory_parts(inventory)
    rows = []
    for package in spec["packages"]:
        for part in parts_by_root.get(package["root"], []):
            cells = []
            for area in areas:
                row = next((item for item in matrix if item["package"] == package["root"] and item["part"] == part["id"]
                            and item["area"] == area), None)
                cells.append("n/a" if row is None else ", ".join(row["tools"]) if row["tools"]
                             else "awaiting decision" if row["pending_decision"]
                             else "not applicable" if row["not_applicable"] else "gap" if row["gap"] else "**uncovered**")
            libs = f" ({', '.join(part['libraries'])})" if part.get("libraries") else ""
            rows.append([f"`{package['root']}`", f"{part['id']}{libs}", part["files"], *cells])
    text = (head + "Each package is split into parts: frameworks from the detector catalog, or plain languages. Every "
            "part and review area has a selected tool or a recorded gap (`gap`, see *Coverage gaps*); `n/a` areas do "
            "not apply to that kind of part, and `not applicable` cells were judged empty for this repository. A tool runs only on the scope files of the parts it was selected for.\n\n"
            + table(["package", "part", "files", *areas], rows))
    used = sorted({entry["tool"] for entry in effective_toolchain(spec) if entry.get("tool") in tools}, key=lambda t: frameworks.rank(tools[t]))
    tool_rows = []
    for tool_id in used:
        tool = tools[tool_id]
        install = tool.get("install") or {}
        how = install.get("method")
        if how in ("npm", "pip", "go"):
            how = f"{how} `{install['package']}@{install['version']}`"
        elif how == "builtin":
            nested = install.get("provision") or {}
            how = f"runner {install.get('suite')} suite" + (f"; provision {nested['method']} `{nested['package']}@{nested['version']}`" if nested else "")
        packages = sorted({entry["package"] for entry in effective_toolchain(spec) if entry.get("tool") == tool_id})
        tool_rows.append([f"`{tool_id}`" + (" (local)" if tool.get("origin") == "local" else ""), tool.get("maturity"), how,
                          ", ".join(tool["areas"]), ", ".join(f"`{root}`" for root in packages), tool.get("misses")])
    text += "\nSelected tools:\n\n" + table(["tool", "maturity", "source", "areas", "packages", "misses"], tool_rows)
    text += ("\n`experimental` and `starter` tools report advisory findings only. The `code-smell-monitor` skill "
             "installs the managed tools once per repository and links this skill's git-ignored `.tools/` to that "
             "shared install, so every worktree uses it (nothing is added to the repository's own dependencies). "
             "Self-check them with:\n\n"
             f"```bash\npython3 {child}/scripts/toolchain.py status\n```\n\n"
             "A tool that is not installed is `unavailable` and one whose fixtures have not passed is `unverified`; "
             "neither counts as coverage.\n")
    local = spec.get("local_tools", [])
    if local:
        text += "\nTools added for this repository (not in the catalog), with the repository rule that allows each:\n\n" + table(
            ["tool", "allowed by", "sources"], [[f"`{tool['id']}`", tool["policy"]["statement"], tool["policy"]["sources"]] for tool in local])
    text += runtime_section(spec, tools, parts_by_root)
    return text


def runtime_section(spec: dict[str, Any], tools: dict[str, Any], parts_by_root: dict[str, list[dict[str, Any]]]) -> str:
    """Runtime checks: pending decisions written for the human who must make them, then approved and declined ones."""
    checks = [entry for entry in spec.get("runtime_checks", []) if isinstance(entry, dict) and entry.get("tool") in tools]
    covered = {(entry["package"], entry["tool"]) for entry in checks}
    unrecorded = sorted({(package["root"], row["tool"], row["part"]) for package in spec["packages"]
                         for row in frameworks.runtime_suggestions(parts_by_root.get(package["root"], []), tools)
                         if (package["root"], row["tool"]) not in covered})
    text = ""
    pending = [entry for entry in checks if entry.get("decision") == "pending"]
    if pending:
        text += ("\n### Decisions for a human\n\nThese checks need access the agent must not grant itself (a live database, "
                 "or edits to test configuration). Reviews never run them, and the matching coverage cells read "
                 "*awaiting decision* until a person decides. Agents: show each question to the user verbatim; do not "
                 "answer it, and never ask for or store a credential.\n")
        for entry in pending:
            decision = tools[entry["tool"]].get("decision") or {}
            parts = ", ".join(entry.get("parts") or [part["id"] for part in parts_by_root.get(entry["package"], [])
                                                     if frameworks.applies(tools[entry["tool"]], part)])
            fields = ", ".join(f"`{key}`" for key in ["decided_by", "decided_on", *decision.get("requires", [])])
            text += (f"\n**`{entry['tool']}` for `{entry['package']}` ({parts})**\n\n"
                     f"- Question: {decision.get('question')}\n- Reads: {decision.get('reads')}\n- Risks: {decision.get('risks')}\n"
                     f"- If declined: {decision.get('if_declined', 'the area stays a coverage gap.')}\n"
                     f"- To approve, set `decision: approved` and {fields} on this `runtime_checks` entry of the spec "
                     "(`connection_env` is the *name* of an environment variable holding the connection string, never "
                     "the string itself), then re-render. To decline, set `decision: declined`, `decided_by`, "
                     "`decided_on` and `reason`.\n")
    approved = [entry for entry in checks if entry.get("decision") == "approved"]
    if approved:
        text += "\nRuntime checks a person approved (run them by hand or in tests, never from scope commands):\n\n" + table(
            ["tool", "package", "decided by", "on", "target", "connection env", "edited files"],
            [[entry["tool"], entry["package"], entry.get("decided_by"), entry.get("decided_on"), entry.get("target", ""),
              entry.get("connection_env", ""), entry.get("edits", [])] for entry in approved])
        for entry in approved:
            commands = tools[entry["tool"]].get("commands") or []
            if commands:
                env = entry.get("connection_env") or "CONNECTION_ENV"
                text += (f"\n`{entry['tool']}` read-only commands (target: {entry.get('target', 'unspecified')}):\n\n```bash\n"
                         + "\n".join(command.replace("${connection_env}", "${" + env + "}") for command in commands) + "\n```\n")
    declined = [entry for entry in checks if entry.get("decision") == "declined"]
    if declined:
        text += "\nRuntime checks a person declined:\n\n" + table(
            ["tool", "package", "decided by", "on", "reason"],
            [[entry["tool"], entry["package"], entry.get("decided_by"), entry.get("decided_on"), entry.get("reason")] for entry in declined])
    if unrecorded:
        text += ("\nRuntime tools also apply to: " + ", ".join(f"`{tool}` ({root} / {part})" for root, tool, part in unrecorded)
                 + ". Record one as a pending runtime check to put the question to a human.\n")
    return text


def compose_new(spec: dict[str, Any], blocks: dict[str, str]) -> str:
    parts = [f"# {spec['repo_name']} code smell monitor\n",
             "Repository-owned monitor generated and refreshed by the upstream `code-smell-monitor` meta-skill. "
             "Edit only the *Manual rules* and *Justified exceptions* sections, or text outside the "
             "`csm:begin`/`csm:end` markers; refresh rewrites managed blocks.\n"]
    order = BLOCKS[:-1]
    for block in order:
        parts.append(f"<!-- csm:begin managed={block} -->\n{blocks[block]}<!-- csm:end managed={block} -->\n")
    for block, default in MANUAL.items():
        parts.append(f"<!-- csm:begin manual={block} -->\n{default}<!-- csm:end manual={block} -->\n")
    parts.append(f"<!-- csm:begin managed=provenance -->\n{blocks['provenance']}<!-- csm:end managed=provenance -->\n")
    return "\n".join(parts)


def _entries(lines: list[str], indent: str = "") -> list[list[Any]]:
    """Group frontmatter lines into [key, lines] entries at one indentation level; comments and continuations stay attached."""
    entries: list[list[Any]] = []
    in_scalar_indent: int | None = None
    for line in lines:
        stripped = line.strip()
        cur_indent = len(line) - len(line.lstrip(" \t"))
        if in_scalar_indent is not None:
            if not stripped or cur_indent > in_scalar_indent:
                entries[-1][1].append(line)
                continue
            in_scalar_indent = None
        if stripped.startswith("#") and cur_indent <= len(indent):
            entries.append([None, [line]])
            continue
        body = line[len(indent):] if line.startswith(indent) else None
        starts = (body is not None and body[:1] not in ("", " ", "\t", "-", "#")
                  and not body.lstrip().startswith("#") and ":" in body)
        if starts:
            key, _, val = body.partition(":")
            entries.append([key.strip(), [line]])
            val_clean = val.split("#", 1)[0].strip() if val.strip().startswith(("|", ">")) else val.strip()
            if re.match(r"^[|>][+-]?\d*$", val_clean):
                in_scalar_indent = cur_indent
        elif entries:
            entries[-1][1].append(line)
        else:
            entries.append([None, [line]])
    return entries


def _meta_entries(lines: list[str]) -> list[list[Any]]:
    entries: list[list[Any]] = []
    in_scalar_indent: int | None = None
    for line in lines:
        stripped = line.strip()
        cur_indent = len(line) - len(line.lstrip(" \t"))
        if in_scalar_indent is not None:
            if not stripped or cur_indent > in_scalar_indent:
                entries[-1][1].append(line)
                continue
            in_scalar_indent = None
        if stripped.startswith("#"):
            entries.append([None, [line]])
            continue
        starts = bool(stripped) and not stripped.startswith(("-", "#")) and ":" in stripped
        if starts:
            key, _, val = stripped.partition(":")
            entries.append([key.strip(), [line]])
            val_clean = val.split("#", 1)[0].strip() if val.strip().startswith(("|", ">")) else val.strip()
            if re.match(r"^[|>][+-]?\d*$", val_clean):
                in_scalar_indent = cur_indent
        elif entries:
            entries[-1][1].append(line)
        else:
            entries.append([None, [line]])
    return entries


def _is_csm_req(value: str) -> bool:
    token = value.strip().strip("'\"")
    return token == "code-smell-monitor" or token.startswith("code-smell-monitor@")


def frontmatter_text(spec: dict[str, Any], existing: str) -> str:
    """Regenerate name, description and metadata.generated-by; keep other keys, comments and formatting intact."""
    name = skill_name(spec)
    description = (f"Repository-specific code smell monitoring for {spec['repo_name']}. Use for scoped code quality, "
                   "redundant code or execution, data-access, dependency and architecture smell review in this "
                   "repository, using its own copied analyzers with this repository's package roots, rule selection "
                   "and constraints.")
    norm = existing.replace("\r\n", "\n")
    raw: list[str] = []
    if norm.startswith("---\n") and norm.find("\n---\n", 4) >= 0:
        raw = norm[4:norm.find("\n---\n", 4)].splitlines()
    out = [f"name: {name}", f"description: {description}"]
    generated = f"generated-by: {GENERATOR} ({SCHEMA})"
    meta_block: list[str] | None = None
    for key, lines in _entries(raw):
        if key in ("name", "description"):
            continue
        if key != "metadata":
            out += lines
            continue
        inline_val = lines[0].split(":", 1)[1].strip()
        if inline_val and not inline_val.startswith("#"):
            parsed = read_frontmatter(f"---\nmetadata: {inline_val}\n---\n")[0].get("metadata", {})
            kept_inline: list[str] = []
            for k, v in (parsed.items() if isinstance(parsed, dict) else []):
                if k == "generated-by":
                    continue
                if k == "requires":
                    vals = [x for x in (v if isinstance(v, list) else [v]) if x and not _is_csm_req(str(x))]
                    if vals:
                        kept_inline.append(f"  requires: {', '.join(str(x) for x in vals)}")
                    continue
                kept_inline.append(f"  {k}: {v}")
            meta_block = ["metadata:", *kept_inline, f"  {generated}"]
            continue
        body = lines[1:]
        indent = next((line[:len(line) - len(line.lstrip())] for line in body
                       if line.strip() and not line.lstrip().startswith(("#", "-"))), "  ")
        kept: list[str] = []
        for sub, sub_lines in _meta_entries(body):
            if sub == "generated-by":
                continue
            if sub == "requires":
                head = sub_lines[0].split(":", 1)[1].strip()
                if head and not head.startswith("#"):
                    values = [item.strip() for item in head.strip("[]").split(",")
                              if item.strip() and not _is_csm_req(item)]
                    if values:
                        kept.append(f"{indent}requires: {', '.join(values)}")
                else:
                    items = [line for line in sub_lines[1:]
                             if not (line.strip().startswith("- ") and _is_csm_req(line.strip()[2:]))]
                    if any(line.strip().startswith("- ") for line in items):
                        kept += [sub_lines[0], *items]
                continue
            kept += sub_lines
        meta_block = ["metadata:", *kept, f"{indent}{generated}"]
    out += meta_block or ["metadata:", f"  {generated}"]
    return "---\n" + "\n".join(out) + "\n---\n"


MANIFEST_KEYS = ("id", "shared", "catalog", "format", "evidence_label", "command", "categories", "parts", "tool", "rules",
                 "options", "advisory", "timeout", "fixtures")


def builtin_entries(spec: dict[str, Any], package: dict[str, Any], inventory: dict[str, Any] | None) -> list[dict[str, Any]] | None:
    """The runner checks of the builtin tools selected for one package, each with the parts it was selected for.
    None for a child without a toolchain: the runner then runs every builtin check, as before the catalog."""
    if "toolchain" not in spec:
        return None
    _, tools = catalog_tools(spec)
    parts = inventory_parts(inventory).get(package["root"], []) if inventory is not None else None
    out = []
    for entry in effective_toolchain(spec):
        tool = tools.get(entry.get("tool"))
        if entry.get("package") != package["root"] or not tool or (tool.get("install") or {}).get("method") != "builtin":
            continue
        item: dict[str, Any] = {"tool": tool["id"], "checks": list(tool.get("checks") or [])}
        if parts is not None:
            item["parts"] = selected_parts(entry, tool, parts)
        elif entry.get("parts"):
            item["parts"] = list(entry["parts"])
        out.append(item)
    return sorted(out, key=lambda item: item["tool"])


def manifest_runtime_checks(spec: dict[str, Any], package: dict[str, Any]) -> list[dict[str, Any]]:
    """Pending and approved runtime checks of one package, so scope reports can say the area was not measured."""
    _, tools = catalog_tools(spec)
    out = []
    for entry in spec.get("runtime_checks", []):
        tool = tools.get(entry.get("tool")) if isinstance(entry, dict) else None
        if not tool or entry.get("package") != package["root"] or entry.get("decision") not in ("pending", "approved"):
            continue
        item = {"tool": tool["id"], "decision": entry["decision"], "areas": list(tool["areas"])}
        if entry.get("parts"):
            item["parts"] = list(entry["parts"])
        out.append(item)
    return out


def detector_manifests(spec: dict[str, Any], inventory: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    manifests = {}
    parts_order = {package["root"]: package.get("active_parts", []) for package in (inventory or {}).get("packages", [])}
    for package in spec["packages"]:
        detectors = package_detectors(spec, package, inventory)
        builtin = builtin_entries(spec, package, inventory)
        if detectors or builtin is not None:
            manifest: dict[str, Any] = {"schema": "csm-detectors/1"}
            if "toolchain" in spec:
                manifest["parts_order"] = parts_order.get(package["root"], [])
                manifest["builtin"] = builtin
                runtime = manifest_runtime_checks(spec, package)
                if runtime:
                    manifest["runtime_checks"] = runtime
            manifest["detectors"] = [{key: item[key] for key in MANIFEST_KEYS if key in item} for item in detectors]
            manifests[f"{slug(package['root'])}.json"] = manifest
        descriptors = query_descriptors(spec, package)
        if descriptors:
            manifests[f"{slug(package['root'])}.query-apis.json"] = descriptors
    return manifests


# Managed blocks from earlier generator versions: renamed blocks are replaced in place, retired ones removed.
RENAMED_BLOCKS = {"upstream": "toolkit"}


def splice(text: str, blocks: dict[str, str], recorded: dict[str, str], overwrite: set[str]) -> tuple[str, list[str], list[str]]:
    """Replace managed blocks in place; returns text, refused (hand-edited) ids and appended ids."""
    found = {match.group(1): match.group(2) for match in MANAGED_RE.finditer(text)}
    current = {block: RENAMED_BLOCKS.get(block, block) for block in found}
    refused = [block for block, content in found.items()
               if (current[block] not in blocks or content != blocks[current[block]])
               and recorded.get(block) not in (None, sha(content))
               and block not in overwrite and "all" not in overwrite]
    if refused:
        return text, sorted(refused), []

    def replace(match: re.Match[str]) -> str:
        block = current[match.group(1)]
        if block not in blocks:
            return ""  # retired block, unedited
        return f"<!-- csm:begin managed={block} -->\n{blocks[block]}<!-- csm:end managed={block} -->"

    text = re.sub(r"\n{3,}", "\n\n", MANAGED_RE.sub(replace, text))
    appended = [block for block in BLOCKS if block not in current.values()]
    for block in appended:
        rendered = f"<!-- csm:begin managed={block} -->\n{blocks[block]}<!-- csm:end managed={block} -->"
        later = [f"<!-- csm:begin managed={name} -->" for name in BLOCKS[BLOCKS.index(block) + 1:]]
        anchor = next((marker for marker in later if marker in text), None)
        if anchor:  # a block added by a newer generator goes to its place in document order
            text = text.replace(anchor, rendered + "\n\n" + anchor, 1)
        else:
            text = text.rstrip("\n") + f"\n\n{rendered}\n"
    missing_manual = [block for block in MANUAL if f"<!-- csm:begin manual={block} -->" not in text]
    for block in missing_manual:
        text = text.rstrip("\n") + f"\n\n<!-- csm:begin manual={block} -->\n{MANUAL[block]}<!-- csm:end manual={block} -->\n"
    return text, [], appended + [f"manual:{block}" for block in missing_manual]


def render(spec: dict[str, Any], repo: Path, target: Path, overwrite: set[str]) -> dict[str, Any]:
    version = upstream_version()
    target_rel = rel(target.resolve(), repo.resolve()) if target.resolve().is_relative_to(repo.resolve()) else None
    inventory = discover(repo, extra_skill_folders=(target_rel,) if target_rel else ())
    errors = validate_spec(spec, repo, inventory)
    if errors:
        return {"status": "error", "errors": errors}
    blocks = render_blocks(spec, repo, version, inventory)
    skill_path, provenance_path = target / "SKILL.md", target / "provenance.json"
    recorded: dict[str, str] = {}
    previous_generated: list[str] = []
    previous_copies: dict[str, str] = {}
    if provenance_path.is_file():
        previous = json.loads(provenance_path.read_text())
        recorded, previous_generated = previous.get("blocks", {}), previous.get("generated", [])
        previous_copies = previous.get("copied", {}).get("files", {})
    copies = {name: source.read_bytes() for name, source in copied_sources(spec).items()}
    edited_copies = sorted(name for name, digest in previous_copies.items()
                           if (target / name).is_file() and sha((target / name).read_bytes()) not in (digest, sha(copies.get(name, b"")))
                           and "copies" not in overwrite and "all" not in overwrite)
    if edited_copies:
        return {"status": "error", "errors": [f"copied file {name} was edited in the child; move the change to detectors/ "
                                              "or pass --overwrite-edited copies" for name in edited_copies]}
    warnings: list[str] = []
    if skill_path.is_file():
        existing = skill_path.read_text()
        _, body = read_frontmatter(existing)
        if not MANAGED_RE.search(body):
            return {"status": "error", "errors": [f"{skill_path} exists without csm markers; choose another skill name or merge it by hand"]}
        if not recorded:
            warnings.append("no provenance.json: managed blocks treated as generator-owned")
        body, refused, appended = splice(body, blocks, recorded, overwrite)
        if refused:
            return {"status": "error", "errors": [f"managed block {block!r} was edited by hand; move the edit to a manual section "
                                                  f"or pass --overwrite-edited {block}" for block in refused]}
        warnings += [f"restored missing block {block}" for block in appended]
    else:
        existing, body = "", compose_new(spec, blocks)
    warnings += unmentioned_gap_warnings(inventory, spec)
    skill_text = frontmatter_text(spec, existing) + "\n" + body.lstrip("\n")
    inputs = inputs_by_block(spec, repo)
    all_inputs = sorted({path for paths in inputs.values() for path in paths})
    generated = {f"detectors/{name}": dumps(manifest) for name, manifest in detector_manifests(spec, inventory).items()}
    toolchain = toolchain_file(spec, repo)
    if toolchain is not None:
        generated["toolchain.json"] = dumps(toolchain)
    generated[".gitignore"] = "__pycache__/\n.tools\n"  # no trailing slash: .tools is a symlink, not a directory
    provenance = {
        "schema": SCHEMA, "generator": GENERATOR, "spec": spec,
        "copied": {"from": "code-smell-monitor", "contract": version,
                   "files": {name: sha(content) for name, content in sorted(copies.items())}},
        "generated": sorted(generated),
        "discovery": discovery_digest(inventory),
        "inputs": {path: {"sha256": digest, "blocks": sorted(block for block, paths in inputs.items() if path in paths)}
                   for path, digest in fingerprints(all_inputs, repo).items()},
        "blocks": {block: sha(content) for block, content in sorted(blocks.items())},
    }
    # provenance.json last: an interrupted write leaves the child detectably stale rather than falsely fresh.
    files: dict[str, str | bytes] = {"SKILL.md": skill_text, **generated, **copies, "provenance.json": dumps(provenance)}
    written, unchanged, removed = [], [], []
    try:
        for name in sorted((set(previous_generated) | set(previous_copies)) - set(generated) - set(copies)):
            if (target / name).is_file():
                (target / name).unlink()
                removed.append(name)
        for name, content in files.items():
            path = target / name
            data = content.encode() if isinstance(content, str) else content
            if path.is_file() and path.read_bytes() == data:
                unchanged.append(name)
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            if name.startswith("scripts/"):
                path.chmod(0o755 if data.startswith(b"#!") else 0o644)
            written.append(name)
        cache = target / "scripts" / "__pycache__"
        if cache.is_dir():
            shutil.rmtree(cache)
            removed.append("scripts/__pycache__")
    except OSError as exc:
        return {"status": "error", "errors": [f"cannot write the child at {target}: {exc}"], "written": written}
    return {"status": "ok", "child": str(target), "written": written, "unchanged": unchanged, "removed": removed,
            "warnings": warnings}


# ---------------------------------------------------------------- staleness and validation

def load_provenance(child: Path) -> dict[str, Any]:
    return json.loads((child / "provenance.json").read_text())


def stale(repo: Path, child: Path) -> dict[str, Any]:
    """The child's own freshness check, plus whether this code-smell-monitor has newer copies to offer."""
    result = freshness(repo, child)
    if result["status"] == "error":
        return result
    prov = load_provenance(child)
    copied = prov.get("copied", {})
    current = {name: sha(source.read_bytes()) for name, source in copied_sources(prov.get("spec")).items()}
    differing = sorted(name for name in set(current) | set(copied.get("files", {}))
                       if current.get(name) != copied.get("files", {}).get(name))
    result["update_available"] = {"available": bool(differing), "copied_contract": copied.get("contract"),
                                  "current_contract": upstream_version(), "files": differing}
    return result


def validate_child(repo: Path, child: Path, run_fixtures: bool = False) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    skill = child / "SKILL.md"
    if not skill.is_file():
        return {"valid": False, "errors": [f"{skill} missing"], "warnings": []}
    raw_text = skill.read_text()
    front, body = read_frontmatter(raw_text)
    name = front.get("name")
    if name != child.name:
        errors.append(f"frontmatter name {name!r} must equal directory name {child.name!r}")
    if not isinstance(name, str) or not NAME_RE.match(name) or len(name) > 64:
        errors.append("name must be lowercase letters, digits and hyphens, at most 64 characters")
    if name == "code-smell-monitor":
        errors.append("child name must differ from the upstream meta-skill")
    description = front.get("description")
    if not isinstance(description, str) or not description or len(description) > 1024:
        errors.append("description required, at most 1024 characters")
    meta = front.get("metadata") if isinstance(front.get("metadata"), dict) else {}
    reqs = meta.get("requires", [])
    req_items = reqs if isinstance(reqs, list) else ([reqs] if reqs else [])
    if any(_is_csm_req(str(item)) for item in req_items):
        errors.append("metadata.requires must not declare code-smell-monitor; children are self-contained")
    text = raw_text.replace("\r\n", "\n")
    if "CODE_SMELL_MONITOR_HOME" in text:
        errors.append("SKILL.md must not resolve another skill's files (CODE_SMELL_MONITOR_HOME)")
    child_rel = rel(child.resolve(), repo.resolve()) if child.resolve().is_relative_to(repo.resolve()) else None
    parent_ref = re.compile(
        r"(?<![.\w-])code-smell-monitor/(?:(?:scripts|references|evals|tests)(?=/|[\s`'\"()]|$)|(?:contract\.json|SKILL\.md)\b)"
    )
    copied_pat = "|".join(re.escape(item) for item in COPIED_SCRIPTS)
    copied_script_ref = re.compile(r"([^\s`'\"(]+)\bscripts/(?:" + copied_pat + r")\b")
    upstream_paths = {str(UPSTREAM), str(UPSTREAM.resolve())}
    own_files = [skill, *((child / "detectors").rglob("*") if (child / "detectors").is_dir() else [])]
    for path in own_files:
        if path.is_file():
            content = path.read_text(errors="replace")
            if parent_ref.search(content) or any(item in content for item in upstream_paths):
                errors.append(f"{path.relative_to(child)} refers to the code-smell-monitor skill's files; children use only their own copies")
            for match in copied_script_ref.finditer(content):
                prefix = match.group(1)
                if prefix and not (child_rel and prefix == f"{child_rel}/") and prefix not in ("./", "{scripts}/"):
                    errors.append(f"{path.relative_to(child)} runs `{match.group(0)}`, which is not this child's own script")
    seen_keys: dict[str, int] = {}
    if text.startswith("---\n") and text.find("\n---\n", 4) >= 0:
        raw = text[4:text.find("\n---\n", 4)].splitlines()
        for key, lines in _entries(raw):
            if key:
                seen_keys[key] = seen_keys.get(key, 0) + 1
            inline_meta = lines[0].split(":", 1)[1].strip() if key == "metadata" else ""
            if key == "metadata" and (not inline_meta or inline_meta.startswith("#")):
                subs = [sub for sub, _ in _meta_entries(lines[1:]) if sub]
                errors += [f"frontmatter metadata.{sub} appears more than once" for sub in sorted(set(subs)) if subs.count(sub) > 1]
    errors += [f"frontmatter key {key} appears more than once" for key, count in seen_keys.items() if key and count > 1]
    if (child / "scripts" / "__pycache__").exists():
        warnings.append("scripts/__pycache__ exists; remove it (generated .gitignore keeps it out of version control)")
    if child_rel:
        for path in sorted(set(re.findall(re.escape(child_rel) + r"/[\w./-]+", text))):
            if "<" not in path and not (repo / path.rstrip(".")).exists():
                errors.append(f"SKILL.md names {path}, which does not exist")
    present = {match.group(1) for match in MANAGED_RE.finditer(body)}
    errors += [f"managed block {block!r} missing" for block in BLOCKS if block not in present]
    manual = {match.group(1) for match in MANUAL_RE.finditer(body)}
    errors += [f"manual section {block!r} missing" for block in MANUAL if block not in manual]
    if not (child / "provenance.json").is_file():
        errors.append("provenance.json missing")
    else:
        provenance = load_provenance(child)
        errors += [f"spec: {error}" for error in validate_spec(provenance.get("spec", {}), repo)]
        expected = child_dir(repo, provenance.get("spec", {})) if provenance.get("spec", {}).get("skills_dir") else None
        if expected and expected.resolve() != child.resolve():
            errors.append(f"child lives at {child}, spec places it at {expected}")
        recorded = provenance.get("blocks", {})
        warnings += [f"managed block {match.group(1)!r} differs from its rendered hash (hand edit)"
                     for match in MANAGED_RE.finditer(body) if recorded.get(match.group(1)) not in (None, sha(match.group(2)))]
        for name, digest in provenance.get("copied", {}).get("files", {}).items():
            if not (child / name).is_file():
                errors.append(f"copied file {name} missing")
            elif sha((child / name).read_bytes()) != digest:
                warnings.append(f"copied file {name} differs from its recorded hash (local edit)")
        if not provenance.get("copied", {}).get("files"):
            errors.append("provenance.json records no copied toolkit; re-render the child")
    fixtures = []
    manifests = sorted(path for path in (child / "detectors").glob("*.json")
                       if not path.name.endswith(".query-apis.json")) if (child / "detectors").is_dir() else []
    if run_fixtures and manifests:
        module = bundled("local_detectors", child / "scripts")
        for manifest in manifests:
            try:
                report = module.check_fixtures(manifest, repo)
            except ValueError as exc:
                report = {"valid": False, "checks": [], "errors": [str(exc)]}
            fixtures += report["checks"]
            errors += [f"{manifest.name}: {error}" for error in report["errors"]]
    if (child / "toolchain.json").is_file():
        module = bundled("toolchain", child / "scripts") if (child / "scripts" / "toolchain.py").is_file() else None
        if module is None:
            errors.append("toolchain.json present but scripts/toolchain.py missing")
        else:
            state = module.status(child)
            missing = [row["id"] for row in state["tools"] if row["installed"] is False]
            unverified = [row["id"] for row in state["tools"] if row["installed"] and row["verified"] is False]
            if missing:
                warnings.append(f"catalog tools not installed (reviews report them unavailable): {', '.join(missing)}; "
                                f"run python3 {UPSTREAM / 'scripts' / 'child_skill.py'} install-tools --repo . --child {child_rel or child}")
            if run_fixtures and not missing:
                report = module.verify(child)
                errors += [f"toolchain: {error}" for error in report["errors"]]
                fixtures += [{"detector": tool_id, **check} for tool_id, entry in report["tools"].items()
                             for check in entry.get("checks", [])]
            elif unverified:
                warnings.append(f"catalog tools installed but not verified: {', '.join(unverified)}")
    try:
        recorded_spec = json.loads((child / "provenance.json").read_text(encoding="utf-8")).get("spec") or {}
    except (OSError, json.JSONDecodeError):
        recorded_spec = {}
    pending = [f"{entry.get('tool')} ({entry.get('package')})" for entry in recorded_spec.get("runtime_checks", [])
               if isinstance(entry, dict) and entry.get("decision") == "pending"]
    if pending:
        warnings.append(f"runtime checks awaiting a human decision (see *Decisions for a human* in SKILL.md): {', '.join(pending)}")
    result: dict[str, Any] = {"valid": not errors, "errors": errors, "warnings": warnings}
    if run_fixtures:
        result["fixture_checks"] = fixtures
    return result


def shared_tools_dir(repo: Path, child: Path) -> Path:
    """One tool install per repository, inside git's common dir: shared by every worktree and tracked by none."""
    done = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
                          cwd=repo, capture_output=True, text=True)
    if done.returncode != 0:
        raise ValueError(f"{repo} is not a git checkout; pass --tools-dir")
    return Path(done.stdout.strip()) / "code-smell-monitor" / "tools" / child.name


def link_tools(child: Path, shared: Path) -> None:
    """Point the child's `.tools` at the shared install; never replace a real local install silently."""
    shared.mkdir(parents=True, exist_ok=True)
    link = child / ".tools"
    if link.is_symlink():
        if link.resolve() == shared.resolve():
            return
        link.unlink()
    elif link.exists():
        raise ValueError(f"{link} is a local install; remove it so {child.name} can link the shared install at {shared}")
    link.symlink_to(shared, target_is_directory=True)


def install_tools(repo: Path, child: Path, tools_dir: Path | None = None) -> dict[str, Any]:
    """Install and verify a child's selected tools in the shared folder, then link the child's `.tools` to it."""
    if not (child / "toolchain.json").is_file():
        raise ValueError(f"{child} has no toolchain.json")
    shared = tools_dir or shared_tools_dir(repo, child)
    link_tools(child, shared)
    # The child's own copy installs and verifies, so fixtures run through the same adapters its reviews use.
    toolchain = bundled("toolchain", child / "scripts")
    if not hasattr(toolchain, "hold"):
        raise ValueError(f"{child}/scripts/toolchain.py predates shared installs; refresh the child first")
    # One lock across install and verify: another worktree cannot swap a pinned binary between the two steps.
    with toolchain.hold(shared):
        report: dict[str, Any] = {"tools_dir": str(shared), **toolchain.install(child, tools_dir=shared)}
        failed = any(step["exit_code"] != 0 for step in report["steps"])
        report["verify"] = None if failed else toolchain.verify(child, tools_dir=shared)
    ignored = subprocess.run(["git", "check-ignore", "-q", str(child / ".tools")], cwd=repo, capture_output=True)
    report["warnings"] = [] if ignored.returncode == 0 else [
        f"{child / '.tools'} is not git-ignored (the child's .gitignore predates the shared link); refresh the child"]
    report["valid"] = not failed and report["verify"]["valid"]
    return report


def bundled(name: str, folder: Path | None = None) -> Any:
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, (folder or UPSTREAM / "scripts") / f"{name}.py")
    module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


# ---------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("discover", help="inventory the repository")
    one.add_argument("--repo", default=".")
    one.add_argument("--draft-spec", type=Path, help="also write a draft child spec here")
    two = sub.add_parser("render", help="write the child skill from a spec")
    two.add_argument("--repo", default=".")
    two.add_argument("--spec", type=Path, help="child spec JSON; defaults to the child's provenance.json spec")
    two.add_argument("--child", type=Path, help="existing child directory (for refresh without --spec)")
    two.add_argument("--dry-run", type=Path, metavar="OUT", help="render into OUT instead of the repository (read-only mode)")
    two.add_argument("--overwrite-edited", action="append", default=[], metavar="BLOCK",
                     help="allow replacing a hand-edited managed block (repeatable; 'all' for every block)")
    three = sub.add_parser("stale", help="report whether a child skill is fresh")
    three.add_argument("--repo", default=".")
    three.add_argument("--child", type=Path, required=True)
    spec_cmd = sub.add_parser("spec", help="print a child's recorded spec")
    spec_cmd.add_argument("--repo", default=".")
    spec_cmd.add_argument("--child", type=Path, required=True)
    four = sub.add_parser("validate", help="check a child skill")
    four.add_argument("--repo", default=".")
    four.add_argument("--child", type=Path, required=True)
    four.add_argument("--run-fixtures", action="store_true", help="run local detectors against their fixtures")
    five = sub.add_parser("install-tools", help="install a child's tools once per repository and link its .tools/")
    five.add_argument("--repo", default=".")
    five.add_argument("--child", type=Path, required=True)
    five.add_argument("--tools-dir", type=Path, help="shared install folder (default: <git common dir>/code-smell-monitor/tools/<child>)")
    args = parser.parse_args(argv)
    repo = Path(args.repo).resolve()
    if not repo.is_dir():
        print(dumps({"status": "error", "errors": [f"{repo} is not a directory"]}), end="")
        return 2
    if args.command == "discover":
        inventory = {**discover(repo)}
        inventory["gap_candidates"] = gap_candidates(inventory)
        inventory["catalog_candidates"] = catalog_candidates(inventory)
        if args.draft_spec:
            args.draft_spec.parent.mkdir(parents=True, exist_ok=True)
            args.draft_spec.write_text(dumps(draft_spec(inventory)))
        print(dumps(inventory), end="")
        return 0
    if args.command == "render":
        if args.spec:
            spec = json.loads(args.spec.read_text())
        elif args.child:
            spec = load_provenance(repo / args.child if not args.child.is_absolute() else args.child)["spec"]
        else:
            parser.error("render needs --spec or --child")
        if args.dry_run:
            target = args.dry_run.resolve() / skill_name(spec)
        else:
            target = child_dir(repo, spec) if "skills_dir" in spec and "repo_name" in spec else repo
            if not os.access(repo, os.W_OK):
                print(dumps({"status": "error", "errors": ["repository is read-only; use --dry-run OUT for a provisional preview"]}), end="")
                return 2
        result = render(spec, repo, target, set(args.overwrite_edited))
        print(dumps(result), end="")
        return 0 if result["status"] == "ok" else 2
    child = args.child if args.child.is_absolute() else repo / args.child
    if args.command == "spec":
        print(dumps(load_provenance(child)["spec"]), end="")
        return 0
    if args.command == "stale":
        result = stale(repo, child)
        print(dumps(result), end="")
        return {"fresh": 0, "stale": 1}.get(result["status"], 2)
    if args.command == "install-tools":
        try:
            report = install_tools(repo, child, args.tools_dir.resolve() if args.tools_dir else None)
        except (OSError, ValueError) as exc:
            print(dumps({"valid": False, "errors": [str(exc)]}), end="")
            return 2
        print(dumps(report), end="")
        return 0 if report["valid"] else 1
    result = validate_child(repo, child, args.run_fixtures)
    print(dumps(result), end="")
    return 0 if result["valid"] else 1


if __name__ == "__main__":
    sys.exit(main())
