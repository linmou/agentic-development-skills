#!/usr/bin/env python3
# Purpose: Run scoped, tool-based code smell monitoring for a repository and preserve objective reports.

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Any, cast

sys.dont_write_bytecode = True  # never leave __pycache__ inside a skill folder


PYTHON_TOOLS = {
    "ruff": ["ruff"],
    "radon": ["radon"],
    "vulture": ["vulture"],
    "bandit": ["bandit"],
    "mypy": ["mypy"],
}

PYTHON_PIP_PACKAGES = {
    "ruff": "ruff",
    "radon": "radon",
    "vulture": "vulture",
    "bandit": "bandit",
    "mypy": "mypy",
}

NODE_NPX_PACKAGES = {
    "eslint": "eslint",
    "jscpd": "jscpd",
    "knip": "knip",
    "madge": "madge",
    "depcheck": "depcheck",
    "tsc": "typescript",
    "depcruise": "dependency-cruiser",
}

PY_EXTENSIONS = {".py"}
JS_EXTENSIONS = {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"}
OTHER_STACK_EXTENSIONS = {
    ".go": "go", ".rs": "rust", ".java": "java", ".kt": "kotlin",
    ".rb": "ruby", ".php": "php", ".cs": "csharp", ".swift": "swift",
    ".dart": "dart", ".ex": "elixir", ".exs": "elixir", ".erl": "erlang",
    ".c": "c", ".h": "c", ".cc": "cpp", ".cpp": "cpp", ".cxx": "cpp", ".hpp": "cpp", ".hh": "cpp",
    ".m": "objective-c", ".mm": "objective-c", ".scala": "scala", ".sc": "scala",
    ".clj": "clojure", ".cljs": "clojure", ".hs": "haskell", ".lua": "lua",
    ".r": "r", ".R": "r", ".jl": "julia", ".pl": "perl", ".pm": "perl",
    ".fs": "fsharp", ".fsx": "fsharp", ".vb": "vbnet", ".zig": "zig",
    ".nim": "nim", ".cr": "crystal", ".groovy": "groovy", ".ml": "ocaml", ".sol": "solidity",
}
OTHER_STACK_MANIFESTS = {
    "go.mod": "go", "Cargo.toml": "rust", "pom.xml": "java", "build.gradle": "java",
    "build.gradle.kts": "kotlin", "Gemfile": "ruby", "composer.json": "php",
    "pubspec.yaml": "dart", "mix.exs": "elixir", "rebar.config": "erlang",
    "CMakeLists.txt": "cpp", "meson.build": "c", "build.sbt": "scala",
    "Package.swift": "swift", "stack.yaml": "haskell", "project.clj": "clojure",
    "deps.edn": "clojure", "dune-project": "ocaml", "build.zig": "zig", "Project.toml": "julia",
}
OTHER_MANIFEST_PATTERNS = [
    (re.compile(r".+\.csproj$"), "csharp"),
    (re.compile(r".+\.fsproj$"), "fsharp"),
    (re.compile(r".+\.vbproj$"), "vbnet"),
    (re.compile(r".+\.cabal$"), "haskell"),
    (re.compile(r".+\.gemspec$"), "ruby"),
]
IGNORED_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "env",
    "__pycache__",
    "node_modules",
    "dist",
    "build",
    ".next",
    ".nuxt",
    "coverage",
    ".code-smell-monitor",
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run scoped code smell monitor tools.")
    parser.add_argument("--repo", default=".", help="Repository root.")
    parser.add_argument("--scope", nargs="+", default=["."], help="Files or directories to inspect, relative to repo.")
    parser.add_argument("--out", default="", help="Output directory. Defaults to .code-smell-monitor/<timestamp>.")
    parser.add_argument("--install", choices=["missing", "never"], default="missing", help="Install missing common tools for detected stacks.")
    parser.add_argument("--changed-only", action="store_true", help="Replace scope with git changed files under the repo.")
    parser.add_argument("--architecture", action="store_true", help="Run optional universal architecture graph checks.")
    parser.add_argument("--architecture-only", action="store_true", help="Run architecture adapters without unrelated detectors.")
    parser.add_argument("--requirements", type=Path, help="Optional preauthored JSON evidence mappings (legacy); not required for agent-led interpretation.")
    parser.add_argument("--workspace-root", type=Path, help="Root for optional requirement document citations; defaults to --repo and must contain it.")
    parser.add_argument("--architecture-max-degree", type=int, default=12, help="Fan-in/out review threshold.")
    parser.add_argument("--fail-on-tool-error", action="store_true", help="Exit non-zero when any tool cannot run cleanly.")
    parser.add_argument("--local-detectors", type=Path, help="Child skill local detector manifest (csm-detectors/1).")
    parser.add_argument("--child-skill", default="", help="Log-only: the child skill whose command this run is.")
    return parser.parse_args()


def run_command(cmd: list[str], cwd: Path, timeout: int = 300) -> dict[str, Any]:
    started = time.time()
    try:
        completed = subprocess.run(
            cmd,
            cwd=str(cwd),
            text=True,
            errors="replace",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            check=False,
        )
        return {
            "cmd": cmd,
            "exit_code": completed.returncode,
            "stdout": completed.stdout,
            "stderr": completed.stderr,
            "duration_seconds": round(time.time() - started, 3),
            "timed_out": False,
        }
    except subprocess.TimeoutExpired as exc:
        return {
            "cmd": cmd,
            "exit_code": 124,
            "stdout": decode_output(exc.stdout),
            "stderr": decode_output(exc.stderr) or f"Timed out after {timeout} seconds",
            "duration_seconds": round(time.time() - started, 3),
            "timed_out": True,
        }

    except OSError as exc:
        return {
            "cmd": cmd, "exit_code": 127 if isinstance(exc, FileNotFoundError) else 126,
            "stdout": "", "stderr": str(exc),
            "duration_seconds": round(time.time() - started, 3), "timed_out": False,
        }


def decode_output(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value if isinstance(value, str) else ""


def load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def repo_files(repo: Path, scope_paths: list[Path]) -> list[Path]:
    files: list[Path] = []
    for scope in scope_paths:
        if scope.is_file():
            files.append(scope)
            continue
        if not scope.exists():
            continue
        for root, dirs, names in os.walk(scope):
            dirs[:] = [item for item in dirs if item not in IGNORED_DIRS]
            for name in names:
                path = Path(root) / name
                try:
                    path.relative_to(repo)
                except ValueError:
                    continue
                files.append(path)
    return sorted(set(files))


def relative_args(repo: Path, paths: list[Path]) -> list[str]:
    values: list[str] = []
    for path in paths:
        try:
            values.append(str(path.relative_to(repo)))
        except ValueError:
            values.append(str(path))
    return values


def git_changed_files(repo: Path) -> list[Path]:
    result = run_command(["git", "diff", "--name-only", "HEAD"], repo, timeout=60)
    if result["exit_code"] != 0:
        return []
    paths: list[Path] = []
    for line in result["stdout"].splitlines():
        candidate = repo / line.strip()
        if candidate.exists() and candidate.is_file():
            paths.append(candidate)
    return paths


def detect_stack(repo: Path, files: list[Path]) -> dict[str, bool]:
    names = {path.name for path in repo.iterdir()} if repo.exists() else set()
    suffixes = {path.suffix for path in files}
    detected: dict[str, bool] = {
        "python": bool(PY_EXTENSIONS & suffixes) or bool({"pyproject.toml", "setup.py", "requirements.txt"} & names),
        "javascript": bool(JS_EXTENSIONS & suffixes) or "package.json" in names,
        "typescript": bool({".ts", ".tsx", ".mts", ".cts"} & suffixes) or "tsconfig.json" in names,
    }
    other: set[str] = set()
    for suffix in suffixes:
        if suffix in OTHER_STACK_EXTENSIONS:
            other.add(OTHER_STACK_EXTENSIONS[suffix])
    for name in names:
        if name in OTHER_STACK_MANIFESTS:
            other.add(OTHER_STACK_MANIFESTS[name])
        else:
            for pattern, kind in OTHER_MANIFEST_PATTERNS:
                if pattern.match(name):
                    other.add(kind)
    for kind in sorted(other):
        detected[kind] = True
    return detected


def package_json(repo: Path) -> dict[str, Any]:
    data = load_json(repo / "package.json")
    return data if isinstance(data, dict) else {}


def package_manager(repo: Path) -> str:
    if (repo / "pnpm-lock.yaml").exists():
        return "pnpm"
    if (repo / "yarn.lock").exists():
        return "yarn"
    return "npm"


def executable_exists(name: str) -> bool:
    return shutil.which(name) is not None


def install_python_tools(repo: Path, tools: list[str]) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    missing = [tool for tool in tools if not executable_exists(tool)]
    if not missing:
        return results
    packages = [PYTHON_PIP_PACKAGES[tool] for tool in missing]
    results.append(run_command([sys.executable, "-m", "pip", "install", "--user", *packages], repo, timeout=600))
    return results


def npx_cmd(package: str, binary: str) -> list[str]:
    return ["npx", "--yes", "-p", package, binary]


def write_raw(raw_dir: Path, name: str, result: dict[str, Any]) -> None:
    raw_dir.mkdir(parents=True, exist_ok=True)
    (raw_dir / f"{name}.stdout.txt").write_text(result["stdout"], encoding="utf-8")
    (raw_dir / f"{name}.stderr.txt").write_text(result["stderr"], encoding="utf-8")
    meta = {key: value for key, value in result.items() if key not in {"stdout", "stderr"}}
    (raw_dir / f"{name}.meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")


def maybe_json_file(raw_dir: Path, name: str, result: dict[str, Any]) -> Any:
    output_path = raw_dir / f"{name}.stdout.txt"
    parsed = load_json(output_path)
    if parsed is not None:
        (raw_dir / f"{name}.json").write_text(json.dumps(parsed, indent=2), encoding="utf-8")
    return parsed


PathsFor = Callable[[str], "list[str] | None"]


def all_checks(paths: list[str]) -> PathsFor:
    """No child selection: every check runs on the whole (language-filtered) scope."""
    return lambda _name: paths


def run_python_checks(repo: Path, paths: list[str], raw_dir: Path, install_mode: str,
                      paths_for: PathsFor | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    paths_for = paths_for or all_checks(paths)
    install_results: list[dict[str, Any]] = []
    if install_mode == "missing":
        install_results = install_python_tools(repo, list(PYTHON_TOOLS))

    templates: list[tuple[str, Callable[[list[str]], list[str]]]] = [
        ("ruff", lambda p: ["ruff", "check", "--output-format", "json", *p]),
        ("radon_cc", lambda p: ["radon", "cc", "-s", "-j", *p]),
        ("radon_mi", lambda p: ["radon", "mi", "-j", *p]),
        ("vulture", lambda p: ["vulture", *p, "--min-confidence", "80"]),
        ("bandit", lambda p: ["bandit", "-q", "-r", *p, "-f", "json"]),
        ("mypy", lambda p: ["mypy", *p]),
        ("python_brittle_parsing", lambda p: [sys.executable, str(Path(__file__).with_name("python_brittle_parsing.py")), "--repo", str(repo), "--scope", *p]),
    ]
    commands = [(name, build(selected)) for name, build in templates if (selected := paths_for(name))]
    results: list[dict[str, Any]] = []
    for name, cmd in commands:
        if not (Path(cmd[0]).is_file() or executable_exists(cmd[0])):
            result = {"cmd": cmd, "exit_code": 127, "stdout": "", "stderr": f"{cmd[0]} not found", "duration_seconds": 0, "timed_out": False}
        else:
            result = run_command(cmd, repo, timeout=600)
        write_raw(raw_dir, name, result)
        maybe_json_file(raw_dir, name, result)
        results.append({"name": name, **result})
    return install_results, results


def node_runner(repo: Path, tool: str, args: list[str], install_mode: str) -> list[str] | None:
    local_bin = repo / "node_modules" / ".bin" / tool
    if local_bin.exists():
        return [str(local_bin), *args]
    if executable_exists(tool):
        return [tool, *args]
    if install_mode == "never":
        return None
    if tool == 'depcruise':
        return ['npx', '--yes', '--package', NODE_NPX_PACKAGES[tool],
                '--package', 'typescript', tool, *args]
    return [*npx_cmd(NODE_NPX_PACKAGES[tool], tool), *args]


def run_node_script(repo: Path, script: str) -> list[str]:
    manager = package_manager(repo)
    if manager == "pnpm":
        return ["pnpm", "run", script]
    if manager == "yarn":
        return ["yarn", script]
    return ["npm", "run", script]


def audit_command(repo: Path) -> list[str]:
    manager = package_manager(repo)
    if manager == "pnpm":
        return ["pnpm", "audit", "--json"]
    if manager == "yarn":
        return ["yarn", "npm", "audit", "--json"]
    return ["npm", "audit", "--json"]


def run_secret_check(repo: Path, raw_dir: Path) -> dict[str, Any]:
    command = [
        "gitleaks",
        "detect",
        "--no-banner",
        "--redact",
        "--report-format",
        "json",
        "--report-path",
        str(raw_dir / "gitleaks.json"),
    ]
    if not executable_exists("gitleaks"):
        result = {
            "cmd": command,
            "exit_code": 127,
            "stdout": "",
            "stderr": "gitleaks not found",
            "duration_seconds": 0,
            "timed_out": False,
        }
    else:
        result = run_command(command, repo, timeout=600)
    write_raw(raw_dir, "gitleaks", result)
    return {"name": "gitleaks", **result}


def jscpd_args(paths: list[str], raw_dir: Path) -> list[str]:
    ignored = ",".join(
        f"**/{directory}/**"
        for directory in (".git", "node_modules", ".code-smell-monitor", "coverage", "dist", "build")
    )
    return [
        "--reporters",
        "json",
        "--output",
        str(raw_dir / "jscpd_report"),
        "--ignore",
        ignored,
        *paths,
    ]


def run_js_checks(repo: Path, paths: list[str], raw_dir: Path, has_typescript: bool, install_mode: str,
                  paths_for: PathsFor | None = None) -> list[dict[str, Any]]:
    """The JS/TS suite. `paths_for(check)` gives the scope paths a check may see (its parts' files when a child selected
    it for some parts), or None/[] when the check must not run here."""
    paths_for = paths_for or all_checks(paths)
    package = package_json(repo)
    scripts = package.get("scripts", {})
    scripts = scripts if isinstance(scripts, dict) else {}

    commands: list[tuple[str, list[str] | None, int]] = []
    if "lint" in scripts and paths_for("package_lint"):
        commands.append(("package_lint", run_node_script(repo, "lint"), 600))
    if selected := paths_for("eslint"):
        commands.append(("eslint", node_runner(repo, "eslint", ["--format", "json", *selected], install_mode), 600))
    if selected := paths_for("jscpd"):
        commands.append(("jscpd", node_runner(repo, "jscpd", jscpd_args(selected, raw_dir), install_mode), 600))
    if paths_for("knip_dead_code"):
        commands.append(("knip_dead_code", node_runner(repo, "knip", ["--reporter", "json"], install_mode), 600))
    if paths_for("knip_production"):
        commands.append(("knip_production", node_runner(repo, "knip", ["--production", "--reporter", "json"], install_mode), 600))
    if selected := paths_for("madge_circular"):
        commands.append(("madge_circular", node_runner(repo, "madge", ["--circular", "--json", *selected], install_mode), 600))
    if paths_for("behavioral_redundancy"):
        commands.append(("behavioral_redundancy", ["node", str(Path(__file__).with_name("behavioral_redundancy.cjs")), "--repo", str(repo)], 600))
    if selected := paths_for("brittle_parsing"):
        commands.append(("brittle_parsing", ["node", str(Path(__file__).with_name("brittle_parsing.cjs")), "--repo", str(repo), "--scope", *selected], 600))
    if paths_for("depcheck"):
        commands.append(("depcheck", node_runner(repo, "depcheck", ["--json"], install_mode), 600))
    if paths_for("package_audit"):
        commands.append(("package_audit", audit_command(repo), 600))
    if "typecheck" in scripts and paths_for("package_typecheck"):
        commands.append(("package_typecheck", run_node_script(repo, "typecheck"), 600))
    elif has_typescript and paths_for("tsc_no_emit"):
        commands.append(("tsc_no_emit", node_runner(repo, "tsc", ["--noEmit"], install_mode), 600))

    results: list[dict[str, Any]] = []
    for name, cmd, timeout in commands:
        if cmd is None:
            result = {"cmd": [name], "exit_code": 127, "stdout": "", "stderr": f"{name} not found", "duration_seconds": 0, "timed_out": False}
        else:
            result = run_command(cmd, repo, timeout=timeout)
        write_raw(raw_dir, name, result)
        maybe_json_file(raw_dir, name, result)
        results.append({"name": name, **result})
    return results


def extract_headlines(raw_dir: Path) -> dict[str, Any]:
    headlines: dict[str, Any] = {}

    ruff = load_json(raw_dir / "ruff.json")
    if isinstance(ruff, list):
        headlines["ruff_findings"] = len(ruff)
        headlines["ruff_top_codes"] = top_counts(item.get("code", "unknown") for item in ruff if isinstance(item, dict))

    radon_cc = load_json(raw_dir / "radon_cc.json")
    if isinstance(radon_cc, dict):
        blocks: list[dict[str, Any]] = []
        for file_name, values in radon_cc.items():
            if isinstance(values, list):
                for item in values:
                    if isinstance(item, dict):
                        blocks.append({"file": file_name, "name": item.get("name"), "complexity": item.get("complexity"), "rank": item.get("rank")})
        blocks.sort(key=lambda item: item.get("complexity") or 0, reverse=True)
        headlines["highest_complexity"] = blocks[:10]

    jscpd_report = load_json(raw_dir / "jscpd_report" / "jscpd-report.json")
    if isinstance(jscpd_report, dict) and isinstance(jscpd_report.get("duplicates"), list):
        headlines["jscpd_clones"] = len(jscpd_report["duplicates"])

    bandit = load_json(raw_dir / "bandit.json")
    if isinstance(bandit, dict):
        findings = bandit.get("results", [])
        headlines["bandit_findings"] = len(findings) if isinstance(findings, list) else 0

    eslint = load_json(raw_dir / "eslint.json")
    if isinstance(eslint, list):
        error_count = 0
        warning_count = 0
        for item in eslint:
            if isinstance(item, dict):
                error_count += int(item.get("errorCount", 0) or 0)
                warning_count += int(item.get("warningCount", 0) or 0)
        headlines["eslint_errors"] = error_count
        headlines["eslint_warnings"] = warning_count

    madge = load_json(raw_dir / "madge_circular.json")
    if isinstance(madge, list):
        headlines["circular_dependencies"] = len(madge)
        headlines["circular_dependency_samples"] = madge[:10]

    depcheck = load_json(raw_dir / "depcheck.json")
    if isinstance(depcheck, dict):
        headlines["unused_dependencies"] = depcheck.get("dependencies", [])
        headlines["missing_dependencies"] = depcheck.get("missing", {})

    knip = load_json(raw_dir / "knip_dead_code.json")
    if isinstance(knip, dict):
        categories = ("files", "dependencies", "devDependencies", "unlisted", "exports", "types", "duplicates")
        issues = knip.get("issues")
        if isinstance(issues, list):
            findings = {}
            for issue in issues:
                if not isinstance(issue, dict):
                    continue
                for category in categories:
                    value = issue.get(category)
                    if isinstance(value, list):
                        findings[category] = findings.get(category, 0) + len(value)
            headlines["knip_findings"] = findings
        else:
            headlines["knip_findings"] = {
                category: len(knip.get(category, []))
                for category in categories
                if isinstance(knip.get(category), list)
            }

    production = load_json(raw_dir / "knip_production.json")
    if isinstance(production, dict):
        headlines["knip_production_findings"] = knip_counts(production)
        if isinstance(knip, dict):
            only = sorted(knip_records(production) - knip_records(knip))
            headlines["knip_production_only_candidates"] = [
                {"file": file, "category": category, "symbol": symbol}
                for file, category, symbol in only
            ]
            headlines["knip_production_only_note"] = (
                "Candidates are reported by production-mode Knip but not ordinary Knip; "
                "this does not prove test-only references or exclude dynamic/public consumers."
            )
    behavioral = load_json(raw_dir / "behavioral_redundancy.json")
    if isinstance(behavioral, dict):
        findings = behavioral.get("findings", [])
        headlines["behavioral_redundancy_findings"] = findings if isinstance(findings, list) else []
        headlines["behavioral_redundancy_status"] = behavioral.get("status", "unknown")
    sp_findings: list[dict[str, Any]] = []
    sp_statuses: list[str] = []
    for sp_name in ("brittle_parsing", "python_brittle_parsing"):
        sp_payload = load_json(raw_dir / f"{sp_name}.json")
        if isinstance(sp_payload, dict):
            sp_statuses.append(str(sp_payload.get("status", "unknown")))
            if isinstance(sp_payload.get("findings"), list):
                sp_findings.extend(item for item in sp_payload["findings"] if isinstance(item, dict))
    if sp_statuses:
        headlines["structured_parsing_findings"] = sp_findings
        headlines["structured_parsing_status"] = (
            "covered" if all(s == "covered" for s in sp_statuses) else
            "partial" if any(s in ("covered", "partial") for s in sp_statuses) else
            sp_statuses[0]
        )
    return headlines


def knip_counts(payload: dict[str, Any]) -> dict[str, int]:
    """Count unused-code categories across supported Knip JSON reporter shapes."""
    categories = ("files", "exports", "types", "dependencies", "devDependencies", "unlisted", "duplicates")
    issues = payload.get("issues")
    groups = issues if isinstance(issues, list) else [payload]
    counts: dict[str, int] = {}
    for group in groups:
        if isinstance(group, dict):
            for category in categories:
                entries = group.get(category)
                if isinstance(entries, list):
                    counts[category] = counts.get(category, 0) + len(entries)
    return counts


def knip_records(payload: dict[str, Any]) -> set[tuple[str, str, str]]:
    """Stable exact comparison, not a claim of reachability completeness."""
    categories = ("files", "exports", "types")
    issues = payload.get("issues")
    groups = issues if isinstance(issues, list) else [payload]
    records: set[tuple[str, str, str]] = set()
    for group in groups:
        if not isinstance(group, dict):
            continue
        file = str(group.get("file", ""))
        for category in categories:
            entries = group.get(category)
            if not isinstance(entries, list):
                continue
            for entry in entries:
                if isinstance(entry, str):
                    records.add((file if category != "files" else entry, category, entry if category != "files" else ""))
                elif isinstance(entry, dict):
                    symbol = str(entry.get("name", entry.get("file", entry.get("path", ""))))
                    records.add((file if category != "files" else symbol, category, symbol if category != "files" else ""))
    return records


def top_counts(values: Any) -> list[dict[str, Any]]:
    counts: dict[str, int] = {}
    for value in values:
        counts[str(value)] = counts.get(str(value), 0) + 1
    return [{"name": key, "count": value} for key, value in sorted(counts.items(), key=lambda item: item[1], reverse=True)[:10]]


FINDINGS_CODES = {
    "ruff": {1}, "vulture": {3}, "bandit": {1}, "mypy": {1},
    "package_lint": {1}, "eslint": {1}, "jscpd": {1}, "knip_dead_code": {1}, "knip_production": {1},
    "depcheck": {1}, "package_audit": {1}, "package_typecheck": {1},
    "tsc_no_emit": {1}, "gitleaks": {1},
}
JSON_RESULTS = {
    "ruff", "radon_cc", "radon_mi", "bandit", "eslint",
    "madge_circular", "depcheck", "knip_dead_code", "knip_production",
    "behavioral_redundancy", "brittle_parsing", "python_brittle_parsing",
}
CATEGORIES = {
    "ruff": ("complexity", "dead_code", "static_safety"),
    "radon_cc": ("complexity",), "radon_mi": ("complexity",),
    "vulture": ("dead_code",), "bandit": ("security",), "mypy": ("static_safety",),
    "python_brittle_parsing": ("structured_parsing",),
    "package_lint": ("static_safety",),
    "eslint": ("complexity", "dead_code", "static_safety"),
    "jscpd": ("duplication",), "knip_dead_code": ("dead_code",),
    "knip_production": ("production_reachability",),
    "behavioral_redundancy": ("behavioral_redundancy",),
    "brittle_parsing": ("structured_parsing",),
    "madge_circular": ("coupling",), "depcheck": ("dependency_health",),
    "package_audit": ("dependency_health",), "package_typecheck": ("static_safety",),
    "tsc_no_emit": ("static_safety",), "gitleaks": ("security",),
}


def detector_status(item: dict[str, Any], raw: Path) -> str:
    name, code = item["name"], item["exit_code"]
    if item["timed_out"] or code == 124:
        return "timed_out"
    if code in (126, 127):
        return "unavailable"
    if code != 0 and code not in FINDINGS_CODES.get(name, set()):
        return "failed"
    if name in JSON_RESULTS and load_json(raw / (name + ".json")) is None:
        return "failed"
    if name == "jscpd":
        jscpd_data = load_json(raw / "jscpd_report" / "jscpd-report.json")
        if isinstance(jscpd_data, dict) and isinstance(jscpd_data.get("duplicates"), list):
            return "findings" if (code or jscpd_data["duplicates"]) else "clean"
        return "findings" if code else "clean"
    if name in ("behavioral_redundancy", "brittle_parsing", "python_brittle_parsing"):
        result = load_json(raw / f"{name}.json")
        if not isinstance(result, dict) or result.get("status") == "failed":
            return "failed"
        if result.get("status") == "partial":
            return "partial"
        if result.get("status") != "covered" or not isinstance(result.get("findings"), list):
            return "failed"
        return "findings" if result["findings"] else "clean"
    if name == "gitleaks" and code == 1 and load_json(raw / "gitleaks.json") is None:
        return "failed"
    return "findings" if code else "clean"


def coverage_status(results: list[dict[str, Any]]) -> dict[str, Any]:
    categories: dict[str, list[str]] = {}
    for result in results:
        if result["status"] == "not_applicable":
            continue  # a catalog tool whose parts have no file in this scope
        for cat in result.get("categories") or CATEGORIES.get(result["name"], ()):
            categories.setdefault(cat, []).append(result["status"])
    out = {}
    for cat, statuses in categories.items():
        covered = sum(status in ("clean", "findings") for status in statuses)
        out[cat] = (
            "covered" if covered == len(statuses) else
            statuses[0] if not covered and len(set(statuses)) == 1 and statuses[0] in RUNTIME_STATUS.values() else
            "partial" if covered or "partial" in statuses else
            "unavailable" if all(v in ("unavailable", "unverified") for v in statuses) else "failed"
        )
    return {"complete": bool(out) and all(v == "covered" for v in out.values()),
            "categories": out}


def write_report(out_dir: Path, summary: dict[str, Any], results: list[dict[str, Any]], install_results: list[dict[str, Any]]) -> None:
    lines: list[str] = []
    lines.append("# Code Smell Monitor Report")
    lines.append("")
    lines.append(f"- repo: `{summary['repo']}`")
    lines.append(f"- scope: `{', '.join(summary['scope'])}`")
    lines.append(f"- detected stacks: `{', '.join(name for name, enabled in summary['stack'].items() if enabled) or 'none'}`")
    lines.append(f"- output: `{summary['out_dir']}`")
    lines.append("")
    lines.append("## Coverage")
    lines.append("Complete: " + str(summary["coverage"]["complete"]))
    for category, status in summary["coverage"]["categories"].items():
        lines.append("- " + category + ": " + status)
    lines.append("")
    lines.append("## Headline Signals")
    if summary["headlines"]:
        for key, value in summary["headlines"].items():
            rendered = json.dumps(value, indent=2) if isinstance(value, (list, dict)) else str(value)
            lines.append(f"- `{key}`: {rendered}")
    else:
        lines.append("- No structured headline metrics extracted. Inspect raw outputs.")
    lines.append("")
    lines.append("## Tool Results")
    for result in results:
        lines.append(f"- `{result['name']}` exit `{result['exit_code']}` in `{result['duration_seconds']}`s: `{' '.join(result['cmd'])}`")
    if install_results:
        lines.append("")
        lines.append("## Installation Commands")
        for result in install_results:
            lines.append(f"- exit `{result['exit_code']}`: `{' '.join(result['cmd'])}`")
    lines.append("")
    lines.append("## Review Prompts")
    lines.append("- Check highest-complexity functions before extracting abstractions.")
    lines.append("- Treat dead-code reports as suspected when routing, decorators, plugins, or dynamic imports exist.")
    lines.append("- Compare Knip normal vs production-mode candidates without deleting or excluding tests from the repository.")
    lines.append("- For reachable implementation or repeated-execution overlap, review call paths, event triggers, and resource reads; imports alone are insufficient.")
    lines.append("- For brittle structured-input parsing candidates, confirm with a grammar-valid counterexample (nested delimiters, escaped quotes, comments, reordered fields) before classifying as confirmed_structural_failure; prefer shared typed interfaces or real parsers over regex.")
    lines.append("- Investigate circular dependencies before moving shared code.")
    lines.append("- Keep security/dependency findings separate from maintainability findings.")
    lines.append("- Re-run the same scope after changes and compare this report with the new one.")
    behavioral = load_json(out_dir / "raw" / "behavioral_redundancy.json")
    if isinstance(behavioral, dict):
        lines.append("")
        lines.append("## Behavioral redundancy candidates (advisory)")
        lines.append(f"- coverage: `{behavioral.get('status', 'unknown')}`; files analyzed: `{behavioral.get('scanned_files', 0)}`")
        for finding in behavioral.get("findings", []):
            if not isinstance(finding, dict):
                continue
            location = finding.get("source") or finding.get("at") or {}
            if not isinstance(location, dict):
                location = {}
            lines.append(f"- `{finding.get('type', 'unknown')}`: `{location.get('file', 'unknown')}:{location.get('line', '?')}`; resource `{finding.get('resource', 'unknown')}`; classification `candidate`")
            lines.append(f"  - details: {json.dumps(finding, ensure_ascii=False)}")
        if behavioral.get("omissions"):
            lines.append(f"- omissions: {json.dumps(behavioral['omissions'], ensure_ascii=False)}")
    sp_adapters = []
    for item in results:
        if item.get("name") in ("brittle_parsing", "python_brittle_parsing"):
            payload = load_json(out_dir / "raw" / f"{item['name']}.json")
            sp_adapters.append((item["name"], item.get("status", "unknown"), payload if isinstance(payload, dict) else None))
    if not sp_adapters:
        for sp_name in ("brittle_parsing", "python_brittle_parsing"):
            payload = load_json(out_dir / "raw" / f"{sp_name}.json")
            if isinstance(payload, dict):
                sp_adapters.append((sp_name, str(payload.get("status", "unknown")), payload))
    if sp_adapters:
        lines.append("")
        lines.append("## Brittle structured-input parsing candidates (advisory)")
        for sp_name, item_status, payload in sp_adapters:
            if payload is None:
                lines.append(f"- `{sp_name}`: status `{item_status}` (no structured output; check `raw/{sp_name}.stderr.txt`)")
                continue
            lines.append(f"- `{sp_name}` (`{payload.get('detector', 'unknown')}`): coverage `{payload.get('status', item_status)}`; files analyzed: `{payload.get('scanned_files', 0)}`")
            for finding in payload.get("findings", []):
                if not isinstance(finding, dict):
                    continue
                location = finding.get("location") or {}
                if not isinstance(location, dict):
                    location = {}
                lines.append(
                    f"  - `{finding.get('pattern', 'unknown')}` at `{location.get('file', 'unknown')}:{location.get('line', '?')}` "
                    f"(format `{finding.get('input_format', 'unknown')}`, `{finding.get('classification', 'suspected_mismatch')}`, confidence `{finding.get('confidence', 'unknown')}`)"
                )
                prov = finding.get("provenance")
                if isinstance(prov, dict):
                    prov_parts = [f"kind={prov.get('kind', 'unknown')}"]
                    if prov.get("source_hint"):
                        prov_parts.append(f"source={prov['source_hint']}")
                    if prov.get("via"):
                        prov_parts.append(f"via={prov['via']}")
                    lines.append(f"    - provenance: {', '.join(prov_parts)}")
                lines.append(f"    - extraction: `{finding.get('extraction_logic', '')}`")
                lines.append(f"    - failure mechanism: {finding.get('failure_mechanism', '')}")
                rem = finding.get("recommended_remediation")
                if isinstance(rem, dict):
                    lines.append(f"    - remediation (preferred): {rem.get('preferred', '')}")
                    lines.append(f"    - remediation (parser): {rem.get('parser_alternative', '')}")
            if payload.get("omissions"):
                lines.append(f"  - omissions: {json.dumps(payload['omissions'], ensure_ascii=False)}")
            for limitation in payload.get("limitations") or []:
                lines.append(f"  - limitation: {limitation}")
    local = [item for item in results if item.get("local")]
    if local:
        lines.append("")
        lines.append("## Local detector candidates (advisory)")
        for item in local:
            result = item.get("result") or {}
            lines.append(f"- `{item['name']}` status `{item['status']}`; categories `{', '.join(item['categories'])}`")
            for finding in result.get("findings") or []:
                if isinstance(finding, dict):
                    lines.append(f"  - `{finding.get('type', 'unknown')}` `{finding.get('file', '?')}:{finding.get('line', '?')}` "
                                 f"label `{finding.get('evidence_label', 'static_risk')}`: {finding.get('message', '')}")
            if result.get("omissions"):
                lines.append(f"  - omissions: {json.dumps(result['omissions'], ensure_ascii=False)}")
    lines.append("")
    (out_dir / "code_smell_report.md").write_text("\n".join(lines), encoding="utf-8")


def run_architecture(repo: Path, raw_dir: Path, install_mode: str, max_degree: int) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run dependency-cruiser for JS/TS, preserving every result and coverage state."""
    options = ["--output-type", "json", "--exclude",
               r"(^|/)(node_modules|\.git|dist|build|coverage|\.code-smell-monitor)(/|$)",
               "--do-not-follow", r"(^|/)node_modules/"]
    if not any((repo / name).is_file() for name in (
        '.dependency-cruiser.js', '.dependency-cruiser.cjs', '.dependency-cruiser.mjs',
        '.dependency-cruiser.json')):
        options.append('--no-config')
    if (repo / 'tsconfig.json').is_file():
        options.extend(['--ts-config', 'tsconfig.json'])
    command = node_runner(repo, "depcruise", [*options, "."], install_mode)
    if command is None:
        result: dict[str, Any] = {"cmd": ["depcruise"], "exit_code": 127, "stdout": "",
                  "stderr": "dependency-cruiser is unavailable", "duration_seconds": 0, "timed_out": False}
    else:
        result = run_command(command, repo, timeout=600)
    write_raw(raw_dir, "architecture_depcruise", result)
    status = ("timed_out" if result["timed_out"] else "unavailable" if result["exit_code"] in (126, 127)
              else "failed")
    outcome: dict[str, Any] = {
        "status": status, "analysis_scope": "package", "detector": "dependency-cruiser",
        "findings": [], "enforced_violations": 0, "graph": None,
    }
    if not result["timed_out"] and result["exit_code"] not in (126, 127, 124):
        try:
            payload = json.loads(result["stdout"])
            spec = importlib.util.spec_from_file_location(
                "architecture_graph", Path(__file__).with_name("architecture_graph.py"))
            if spec is None or spec.loader is None:
                raise ValueError("architecture analyzer not found")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            analyzed = module.analyze(payload, max_degree=max_degree)
            if result["exit_code"] in (0, 1):
                outcome.update(analyzed)
                unresolved = [{'source': m['source'], 'module': d.get('module')}
                              for m in payload['modules'] for d in m.get('dependencies', [])
                              if d.get('couldNotResolve')]
                outcome['unresolved_imports'] = unresolved
                expected = {p.relative_to(repo).as_posix() for p in repo_files(repo, [repo])
                            if p.suffix in JS_EXTENSIONS}
                represented = {m['source'] for m in payload['modules']}
                missing = sorted(expected - represented)
                outcome['files_discovered'] = len(expected)
                outcome['unrepresented_files'] = missing
                outcome["status"] = "partial" if unresolved or missing else "covered"
                outcome['limitations'] = ['Static dependency-cruiser graph; generated/dependency '
                                          'directories excluded, node_modules not followed. '
                                          'Project configuration may further restrict coverage; '
                                          'unrepresented source files are reported. Transpilation '
                                          'can omit type-only imports.']
            else:
                outcome["status"] = "failed"
        except (ValueError, TypeError, OSError, RecursionError) as exc:
            outcome["status"] = "failed"
            outcome["error"] = str(exc)
    (raw_dir / "architecture_summary.json").write_text(json.dumps(outcome, indent=2))
    return outcome, {"name": "architecture_depcruise", **result, "status": outcome["status"],
                     "analysis_scope": "package"}


def bundled_module(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + '.py'))
    if spec is None or spec.loader is None:
        raise ValueError(f'{name} is unavailable')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def analyze_architecture(repo: Path, raw: Path, stack: dict[str, bool],
                         install_mode: str, max_degree: int) -> dict[str, Any]:
    adapters = []
    if stack['javascript']:
        js, _ = run_architecture(repo, raw, install_mode, max_degree)
        adapters.append(js)
    if stack['python']:
        python: dict[str, Any] = {'detector': 'python-ast', 'analysis_scope': 'repository',
                  'status': 'failed', 'findings': [], 'graph': None, 'enforced_violations': 0}
        try:
            payload, evidence = bundled_module('python_architecture').collect(repo)
            (raw / 'architecture_python.json').write_text(json.dumps(payload, indent=2), encoding='utf-8')
            python.update(bundled_module('architecture_graph').analyze(payload, max_degree))
            python.update(evidence)
        except (ValueError, TypeError, OSError, RecursionError) as exc:
            python['error'] = str(exc)
        (raw / 'architecture_python_summary.json').write_text(json.dumps(python, indent=2), encoding='utf-8')
        adapters.append(python)
    for extra in sorted(k for k, v in stack.items() if v and k not in ('python', 'javascript', 'typescript')):
        adapters.append({
            'detector': f'{extra}-architecture',
            'analysis_scope': 'repository',
            'status': 'unavailable',
            'findings': [],
            'graph': None,
            'enforced_violations': 0,
            'limitations': [
                f'No bundled architecture graph adapter for {extra}; configure a SARIF or local architecture detector in --local-detectors.'
            ],
        })
    statuses = [a['status'] for a in adapters]
    status = ('covered' if statuses and all(s == 'covered' for s in statuses) else
              'partial' if any(s in ('covered', 'partial') for s in statuses) else
              'failed' if 'failed' in statuses else 'unavailable')
    # Same paths may occur in different language adapters; merge evidence by stable ID.
    findings = {f['id']: f for a in adapters for f in a['findings']}
    outcome = {'status': status, 'analysis_scope': 'repository/package (see adapters)',
               'adapters': adapters, 'findings': sorted(findings.values(), key=lambda f: f['id']),
               'enforced_violations': sum(a['enforced_violations'] for a in adapters)}
    (raw / 'architecture_summary.json').write_text(json.dumps(outcome, indent=2), encoding='utf-8')
    return outcome


def write_architecture_report(out: Path, architecture: dict[str, Any], interpretation: dict[str, Any]) -> None:
    with (out / 'code_smell_report.md').open('a', encoding='utf-8') as report:
        report.write('\n## Architecture\nStatus: ' + architecture['status'] + '\n')
        for adapter in architecture['adapters']:
            report.write(f"- {adapter['detector']}: {adapter['status']}; scope: {adapter['analysis_scope']}; "
                         f"graph: {json.dumps(adapter['graph'])}\n")
            report.write(f"  Unresolved imports: {len(adapter.get('unresolved_imports', []))}; "
                         f"unrepresented files: {len(adapter.get('unrepresented_files', []))}; "
                         'details: raw/architecture_summary.json\n')
            for limitation in adapter.get('limitations', []):
                report.write('- Limitation: ' + limitation + '\n')
            if adapter.get('error'):
                report.write('- Error: ' + adapter['error'] + '\n')
        report.write('Confirmed error-rule violations: ' + str(architecture['enforced_violations']) + '\n')
        for finding in architecture['findings']:
            report.write(f"- {finding['id']}: {finding['classification']}, {finding['category']} "
                         f"at {finding['source']}; evidence: {json.dumps(finding['evidence'], ensure_ascii=False)}\n")
        report.write('\n## Requirement-aware interpretation\nStatus: ' + interpretation['status'] + '\n')
        for limitation in interpretation.get('limitations', []):
            report.write('- ' + limitation + '\n')
        if interpretation.get('error'):
            report.write('- Error: ' + interpretation['error'] + '\n')
        for requirement in interpretation['requirements']:
            report.write('- Verified source record: ' + json.dumps(requirement, ensure_ascii=False) + '\n')
        for association in interpretation['associations']:
            report.write('- Impact hypothesis: ' + json.dumps(association, ensure_ascii=False) + '\n')
        report.write('Unmapped findings: ' + json.dumps(interpretation['unmapped_findings']) + '\n')


class BuiltinSelection:
    """The builtin checks a child selected for one package (`builtin` in its detector manifest), each limited to the
    package parts the check's tool was selected for."""

    def __init__(self, entries: list[dict[str, Any]], parts_order: list[str], repo: Path, scope: list[str], ld: Any) -> None:
        self.parts: dict[str, list[str] | None] = {}
        for entry in entries:
            for check in entry.get("checks", []):
                previous = self.parts.get(check, [])
                wanted = entry.get("parts")
                self.parts[check] = None if wanted is None or previous is None else sorted({*previous, *wanted})
        self.parts_order, self.repo, self.scope, self.ld = parts_order, repo, scope, ld
        self._files: dict[tuple[str, ...], list[str]] = {}

    def selected(self, check: str) -> bool:
        return check in self.parts

    def files(self, parts: list[str]) -> list[str]:
        key = tuple(parts)
        if key not in self._files:
            self._files[key] = self.ld.filter_parts({"parts": parts}, self.scope, self.repo, self.parts_order)
        return self._files[key]

    def paths_for(self, suite_paths: list[str], extensions: set[str]) -> PathsFor:
        def paths(check: str) -> list[str] | None:
            if check not in self.parts:
                return None
            parts = self.parts[check]
            if parts is None:
                return suite_paths
            return [item for item in self.files(parts) if Path(item).suffix in extensions] or None
        return paths


RUNTIME_STATUS = {"pending": "awaiting_decision", "approved": "run_separately"}


def runtime_check_results(ld: Any, manifest_path: Path, repo: Path, scope: list[str]) -> list[dict[str, Any]]:
    """Runtime checks never run in a scope command. A pending one is reported as `awaiting_decision` (a human has not
    decided whether it may run) and an approved one as `run_separately`, for every scope holding files of its parts, so
    a scope report never implies those areas were measured."""
    manifest = ld.load_manifest(manifest_path)
    out = []
    for entry in manifest.get("runtime_checks") or []:
        status = RUNTIME_STATUS.get(entry.get("decision"))
        if status is None:
            continue
        if entry.get("parts") and not ld.filter_parts({"parts": entry["parts"]}, scope, repo, manifest.get("parts_order") or []):
            continue
        note = ("awaiting a human decision; see *Decisions for a human* in the child skill" if status == "awaiting_decision"
                else "approved runtime check; run its commands from the child skill separately")
        out.append({"name": f"runtime:{entry['tool']}", "local": True, "format": "runtime", "categories": list(entry.get("areas") or []),
                    "advisory": False, "cmd": [], "exit_code": 0, "stdout": "", "stderr": note, "duration_seconds": 0.0,
                    "timed_out": False, "status": status, "result": None})
    return out


def builtin_selection(ld: Any, manifest_path: Path | None, repo: Path, scope: list[str]) -> BuiltinSelection | None:
    """None (run every builtin check) unless the child's manifest lists its selected builtin tools."""
    if ld is None or manifest_path is None:
        return None
    manifest = ld.load_manifest(manifest_path)
    if not isinstance(manifest.get("builtin"), list):
        return None
    return BuiltinSelection(manifest["builtin"], manifest.get("parts_order") or [], repo, scope, ld)


def main() -> int:
    args = parse_args()
    args.architecture = args.architecture or args.architecture_only
    if args.architecture_max_degree < 1 or (args.requirements and not args.architecture) or (args.workspace_root and not args.requirements):
        print('positive architecture threshold, --architecture for --requirements, and --requirements for --workspace-root are required', file=sys.stderr)
        return 2
    repo = Path(args.repo).resolve()
    if not repo.exists():
        print(f"repo does not exist: {repo}", file=sys.stderr)
        return 2

    if args.changed_only:
        scoped_paths = git_changed_files(repo)
    else:
        scoped_paths = [(repo / item).resolve() for item in args.scope]

    if any(not path.is_relative_to(repo) for path in scoped_paths):
        print("scope must stay inside the repository", file=sys.stderr)
        return 2
    if not args.changed_only and any(not path.exists() for path in scoped_paths):
        print("scope path does not exist", file=sys.stderr)
        return 2
    files = repo_files(repo, scoped_paths)
    if not files:
        print("no files found for scope", file=sys.stderr)
        return 2
    local_detectors = bundled_module("local_detectors") if args.local_detectors else None
    if local_detectors is not None:
        try:
            local_detectors.load_manifest(args.local_detectors)
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2

    stack = detect_stack(repo, files)
    timestamp = time.strftime("%Y%m%d-%H%M%S")
    out_dir = Path(args.out).resolve() if args.out else repo / ".code-smell-monitor" / timestamp
    raw_dir = out_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)

    scope_args = relative_args(repo, scoped_paths)
    py_paths = relative_args(repo, [path for path in scoped_paths if path.is_dir() or path.suffix in PY_EXTENSIONS])
    js_paths = relative_args(repo, [path for path in scoped_paths if path.is_dir() or path.suffix in JS_EXTENSIONS])
    has_py_files = any(path.suffix in PY_EXTENSIONS for path in files)
    has_js_files = any(path.suffix in JS_EXTENSIONS for path in files)
    # Catalog tools installed for a child (child_skill.py install-tools) are also visible to the built-in suites, e.g.
    # gitleaks. A child runs its own copy of this script, so its .tools link sits next to scripts/; a manifest passed in
    # names its child too.
    tools_dirs = [Path(__file__).resolve().parent.parent / ".tools"]
    if args.local_detectors:
        tools_dirs.insert(0, args.local_detectors.resolve().parent.parent / ".tools")
    extra = list(dict.fromkeys(str(folder / sub) for folder in tools_dirs
                               for sub in ("npm/node_modules/.bin", "py/bin", "go/bin") if (folder / sub).is_dir()))
    if extra:
        os.environ["PATH"] = os.pathsep.join([*extra, os.environ.get("PATH", "")])

    install_results: list[dict[str, Any]] = []
    results: list[dict[str, Any]] = []

    selection = builtin_selection(local_detectors, args.local_detectors, repo, scope_args)
    py_for = selection.paths_for(py_paths, PY_EXTENSIONS) if selection else None
    js_for = selection.paths_for(js_paths, JS_EXTENSIONS) if selection else None
    if not args.architecture_only and stack["python"] and py_paths and has_py_files:
        py_install_results, py_results = run_python_checks(repo, py_paths, raw_dir, args.install, py_for)
        install_results.extend(py_install_results)
        results.extend(py_results)
    if not args.architecture_only and stack["javascript"] and has_js_files:
        results.extend(run_js_checks(repo, js_paths, raw_dir, stack["typescript"], args.install, js_for))
    if not args.architecture_only and any(stack.values()) and (selection is None or selection.selected("gitleaks")):
        results.append(run_secret_check(repo, raw_dir))
    if local_detectors is not None and not args.architecture_only:
        results.extend(local_detectors.run(args.local_detectors.resolve(), repo, scope_args, raw_dir))
        results.extend(runtime_check_results(local_detectors, args.local_detectors.resolve(), repo, scope_args))
    architecture = None
    interpretation = None
    if args.architecture:
        architecture = analyze_architecture(repo, raw_dir, stack, args.install, args.architecture_max_degree)
        try:
            interpretation = bundled_module('requirement_interpretation').interpret(
                repo, architecture, args.requirements, workspace_root=args.workspace_root)
        except (ValueError, TypeError, OSError) as exc:
            interpretation = {'status': 'failed', 'error': str(exc), 'requirements': [],
                              'associations': [], 'unmapped_findings': [f['id'] for f in architecture['findings']]}
        (raw_dir / 'requirement_interpretation.json').write_text(json.dumps(interpretation, indent=2), encoding='utf-8')


    package_detectors = {"knip_dead_code", "knip_production", "depcheck", "package_audit",
                         "package_typecheck", "tsc_no_emit", "package_lint"}
    for item in results:
        item["status"] = item["status"] if item.get("local") else detector_status(item, raw_dir)
        item["analysis_scope"] = (
            "repository" if item["name"] == "gitleaks" else
            "package" if item["name"] in package_detectors else "requested"
        )
    coverage = coverage_status(results)
    if architecture is not None:
        coverage['categories']['architecture'] = architecture['status']
        coverage['complete'] = all(v == 'covered' for v in coverage['categories'].values())
    headlines = extract_headlines(raw_dir)
    knip_statuses = {item["name"]: item["status"] for item in results if item["name"] in ("knip_dead_code", "knip_production")}
    if any(knip_statuses.get(name) not in ("clean", "findings") for name in ("knip_dead_code", "knip_production")):
        headlines.pop("knip_production_only_candidates", None)
        headlines.pop("knip_production_only_note", None)
        headlines["knip_production_comparison"] = "incomplete: both normal and production Knip must run successfully"
    sp_results = [item for item in results if item["name"] in ("brittle_parsing", "python_brittle_parsing")]
    sp_outputs: list[dict[str, Any]] = []
    for item in sp_results:
        payload = load_json(raw_dir / f"{item['name']}.json")
        if isinstance(payload, dict):
            sp_outputs.append(payload)
        else:
            sp_outputs.append({
                "detector": item["name"],
                "category": "structured_parsing",
                "analysis_scope": item.get("analysis_scope", "requested"),
                "status": item["status"],
                "scanned_files": 0,
                "findings": [],
                "error": item.get("stderr", "") or f"{item['name']} status: {item['status']}",
            })
    sp_coverage_status = coverage["categories"].get("structured_parsing")
    if sp_coverage_status is not None:
        headlines["structured_parsing_status"] = sp_coverage_status
        headlines.setdefault("structured_parsing_findings", [])
    structured_parsing = (
        {
            "status": sp_coverage_status or headlines.get("structured_parsing_status", "unknown"),
            "adapters": sp_outputs,
            "findings": headlines.get("structured_parsing_findings", []),
        }
        if sp_outputs else None
    )
    summary = {
        "coverage": coverage,
        "behavioral_redundancy": load_json(raw_dir / "behavioral_redundancy.json"),
        "structured_parsing": structured_parsing,
        "architecture": architecture,
        "requirement_interpretation": interpretation,
        "local_detectors": [
            {"name": item["name"], "status": item["status"], "categories": item["categories"],
             "advisory": bool(item.get("advisory")),
             "findings": len((item.get("result") or {}).get("findings") or []),
             "raw": f"raw/{item['name'].replace(':', '_')}.json"}
            for item in results if item.get("local")
        ] if local_detectors is not None else None,
        "child_skill": args.child_skill or None,
        "repo": str(repo),
        "scope": scope_args,
        "out_dir": str(out_dir),
        "stack": stack,
        "install_mode": args.install,
        "headlines": headlines,
        "results": [{key: value for key, value in item.items() if key not in {"stdout", "stderr", "result"}} for item in results],
        "install_results": [{key: value for key, value in item.items() if key not in {"stdout", "stderr"}} for item in install_results],
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    write_report(out_dir, summary, results, install_results)
    if architecture is not None:
        write_architecture_report(out_dir, architecture, cast(dict[str, Any], interpretation))

    print(str(out_dir))
    if not coverage["complete"]:
        print("WARNING: incomplete detector coverage", file=sys.stderr)
    if args.architecture and architecture and architecture["status"] not in ("covered",):
        print("WARNING: architecture coverage incomplete", file=sys.stderr)
    if interpretation and interpretation['status'] == 'failed':
        print('ERROR: requirement interpretation failed: ' + interpretation['error'], file=sys.stderr)
        return 2
    if args.architecture and architecture and architecture["enforced_violations"] > 0:
        return 1
    if args.fail_on_tool_error and (
        not coverage["complete"] or any(item["exit_code"] != 0 for item in install_results)
        or (args.architecture and architecture and architecture["status"] != "covered")
    ):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
