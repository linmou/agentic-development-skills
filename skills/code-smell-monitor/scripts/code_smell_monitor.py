#!/usr/bin/env python3
# Purpose: Run scoped, tool-based code smell monitoring for a repository and preserve objective reports.

from __future__ import annotations

import argparse
import csv
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, cast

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
    "lizard": "lizard",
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
LIZARD_CCN_THRESHOLD = 15
LIZARD_LENGTH_THRESHOLD = 100
LIZARD_PARAMS_THRESHOLD = 6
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


def run_python_checks(repo: Path, paths: list[str], raw_dir: Path, install_mode: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    install_results: list[dict[str, Any]] = []
    if install_mode == "missing":
        install_results = install_python_tools(repo, list(PYTHON_TOOLS))

    commands = [
        ("ruff", ["ruff", "check", "--output-format", "json", *paths]),
        ("radon_cc", ["radon", "cc", "-s", "-j", *paths]),
        ("radon_mi", ["radon", "mi", "-j", *paths]),
        ("vulture", ["vulture", *paths, "--min-confidence", "80"]),
        ("bandit", ["bandit", "-q", "-r", *paths, "-f", "json"]),
        ("mypy", ["mypy", *paths]),
    ]
    results: list[dict[str, Any]] = []
    for name, cmd in commands:
        if not executable_exists(cmd[0]):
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


def run_js_checks(repo: Path, paths: list[str], raw_dir: Path, has_typescript: bool, install_mode: str) -> list[dict[str, Any]]:
    package = package_json(repo)
    scripts = package.get("scripts", {})
    scripts = scripts if isinstance(scripts, dict) else {}

    commands: list[tuple[str, list[str] | None, int]] = []
    if "lint" in scripts:
        commands.append(("package_lint", run_node_script(repo, "lint"), 600))
    if paths:
        commands.append(("eslint", node_runner(repo, "eslint", ["--format", "json", *paths], install_mode), 600))
        commands.append(("jscpd", node_runner(repo, "jscpd", jscpd_args(paths, raw_dir), install_mode), 600))
        commands.append(("knip_dead_code", node_runner(repo, "knip", ["--reporter", "json"], install_mode), 600))
        commands.append(("knip_production", node_runner(repo, "knip", ["--production", "--reporter", "json"], install_mode), 600))
        commands.append(("madge_circular", node_runner(repo, "madge", ["--circular", "--json", *paths], install_mode), 600))
    if paths:
        commands.append(("behavioral_redundancy", ["node", str(Path(__file__).with_name("behavioral_redundancy.cjs")), "--repo", str(repo)], 600))
    commands.append(("depcheck", node_runner(repo, "depcheck", ["--json"], install_mode), 600))
    commands.append(("package_audit", audit_command(repo), 600))
    if "typecheck" in scripts:
        commands.append(("package_typecheck", run_node_script(repo, "typecheck"), 600))
    elif has_typescript:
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


def parse_lizard_csv(stdout: str) -> dict[str, Any]:
    """Parse `lizard --csv` rows into structured function metrics and threshold warnings."""
    functions: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    for row in csv.reader(io.StringIO(stdout)):
        if len(row) < 11:
            continue
        try:
            nloc, ccn, tokens, params, length = (int(row[i]) for i in range(5))
            start_line, end_line = int(row[9]), int(row[10])
        except ValueError:
            continue
        entry = {
            "file": row[6], "name": row[7], "long_name": row[8],
            "nloc": nloc, "complexity": ccn, "tokens": tokens, "params": params, "length": length,
            "start_line": start_line, "end_line": end_line,
        }
        functions.append(entry)
        if ccn > LIZARD_CCN_THRESHOLD or length > LIZARD_LENGTH_THRESHOLD or params > LIZARD_PARAMS_THRESHOLD:
            warnings.append(entry)
    functions.sort(key=lambda item: (item["complexity"], item["length"]), reverse=True)
    return {"functions": functions, "warnings": warnings}


def run_universal_baseline_checks(
    repo: Path, paths: list[str], raw_dir: Path, install_mode: str, include_jscpd: bool = True
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Run lightweight language-agnostic complexity (`lizard`) and duplication (`jscpd`) checks."""
    install_results: list[dict[str, Any]] = []
    results: list[dict[str, Any]] = []
    if not paths:
        return install_results, results
    if install_mode == "missing":
        install_results.extend(install_python_tools(repo, ["lizard"]))
    lizard_cmd = ["lizard", "--csv", *paths]
    if not executable_exists("lizard"):
        lizard_res = {"cmd": lizard_cmd, "exit_code": 127, "stdout": "", "stderr": "lizard not found",
                      "duration_seconds": 0, "timed_out": False}
    else:
        lizard_res = run_command(lizard_cmd, repo, timeout=600)
    write_raw(raw_dir, "lizard", lizard_res)
    if lizard_res["exit_code"] in (0, 1):
        parsed = parse_lizard_csv(lizard_res["stdout"])
        (raw_dir / "lizard.json").write_text(json.dumps(parsed, indent=2), encoding="utf-8")
    results.append({"name": "lizard", **lizard_res})

    if include_jscpd:
        jscpd_cmd = node_runner(repo, "jscpd", jscpd_args(paths, raw_dir), install_mode)
        if jscpd_cmd is None:
            jscpd_res = {"cmd": ["jscpd"], "exit_code": 127, "stdout": "", "stderr": "jscpd not found",
                         "duration_seconds": 0, "timed_out": False}
        else:
            jscpd_res = run_command(jscpd_cmd, repo, timeout=600)
        write_raw(raw_dir, "jscpd", jscpd_res)
        maybe_json_file(raw_dir, "jscpd", jscpd_res)
        results.append({"name": "jscpd", **jscpd_res})
    return install_results, results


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

    lizard = load_json(raw_dir / "lizard.json")
    if isinstance(lizard, dict):
        funcs = lizard.get("functions", [])
        warns = lizard.get("warnings", [])
        if isinstance(funcs, list):
            headlines["lizard_highest_complexity"] = funcs[:10]
        if isinstance(warns, list):
            headlines["lizard_warnings"] = len(warns)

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
    "ruff": {1}, "vulture": {3}, "bandit": {1}, "mypy": {1}, "lizard": {1},
    "package_lint": {1}, "eslint": {1}, "jscpd": {1}, "knip_dead_code": {1}, "knip_production": {1},
    "depcheck": {1}, "package_audit": {1}, "package_typecheck": {1},
    "tsc_no_emit": {1}, "gitleaks": {1},
}
JSON_RESULTS = {
    "ruff", "radon_cc", "radon_mi", "bandit", "lizard", "eslint",
    "madge_circular", "depcheck", "knip_dead_code", "knip_production", "behavioral_redundancy",
}
CATEGORIES = {
    "ruff": ("complexity", "dead_code", "static_safety"),
    "radon_cc": ("complexity",), "radon_mi": ("complexity",), "lizard": ("complexity",),
    "vulture": ("dead_code",), "bandit": ("security",), "mypy": ("static_safety",),
    "package_lint": ("static_safety",),
    "eslint": ("complexity", "dead_code", "static_safety"),
    "jscpd": ("duplication",), "knip_dead_code": ("dead_code",),
    "knip_production": ("production_reachability",),
    "behavioral_redundancy": ("behavioral_redundancy",),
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
    if name == "lizard":
        lizard_data = load_json(raw / "lizard.json")
        if not isinstance(lizard_data, dict) or not isinstance(lizard_data.get("warnings"), list):
            return "failed"
        return "findings" if (code or lizard_data["warnings"]) else "clean"
    if name == "jscpd":
        jscpd_data = load_json(raw / "jscpd_report" / "jscpd-report.json")
        if isinstance(jscpd_data, dict) and isinstance(jscpd_data.get("duplicates"), list):
            return "findings" if (code or jscpd_data["duplicates"]) else "clean"
        return "findings" if code else "clean"
    if name == "behavioral_redundancy":
        result = load_json(raw / "behavioral_redundancy.json")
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
        for cat in result.get("categories") or CATEGORIES.get(result["name"], ()):
            categories.setdefault(cat, []).append(result["status"])
    out = {}
    for cat, statuses in categories.items():
        covered = sum(status in ("clean", "findings") for status in statuses)
        out[cat] = (
            "covered" if covered == len(statuses) else
            "partial" if covered or "partial" in statuses else
            "unavailable" if all(v == "unavailable" for v in statuses) else "failed"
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
    other_paths = relative_args(repo, [path for path in scoped_paths
                                       if path.is_dir() or path.suffix in OTHER_STACK_EXTENSIONS])
    has_other_stack = any(enabled for name, enabled in stack.items()
                          if name not in ("python", "javascript", "typescript"))

    install_results: list[dict[str, Any]] = []
    results: list[dict[str, Any]] = []

    if not args.architecture_only and stack["python"] and py_paths:
        py_install_results, py_results = run_python_checks(repo, py_paths, raw_dir, args.install)
        install_results.extend(py_install_results)
        results.extend(py_results)
    if not args.architecture_only and stack["javascript"]:
        results.extend(run_js_checks(repo, js_paths, raw_dir, stack["typescript"], args.install))
    if not args.architecture_only and has_other_stack and other_paths:
        uni_install, uni_results = run_universal_baseline_checks(
            repo, other_paths, raw_dir, args.install, include_jscpd=not stack["javascript"]
        )
        install_results.extend(uni_install)
        results.extend(uni_results)
    if not args.architecture_only and any(stack.values()):
        results.append(run_secret_check(repo, raw_dir))
    if local_detectors is not None and not args.architecture_only:
        results.extend(local_detectors.run(args.local_detectors.resolve(), repo, scope_args, raw_dir))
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
    summary = {
        "coverage": coverage,
        "behavioral_redundancy": load_json(raw_dir / "behavioral_redundancy.json"),
        "architecture": architecture,
        "requirement_interpretation": interpretation,
        "local_detectors": [
            {"name": item["name"], "status": item["status"], "categories": item["categories"],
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
