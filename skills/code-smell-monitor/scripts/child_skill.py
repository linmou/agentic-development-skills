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

It only writes inside the child skill directory (or --out for a dry run).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

SCHEMA = "csm-child/1"
INVENTORY_SCHEMA = "csm-inventory/1"
UPSTREAM = Path(__file__).resolve().parents[1]
GENERATOR = "code-smell-monitor/scripts/child_skill.py"
NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")

SKIP_DIRS = {
    ".git", "node_modules", ".venv", "venv", "env", "__pycache__", "dist", "build", ".next",
    ".nuxt", ".code-smell-monitor", ".tox", ".mypy_cache", ".ruff_cache", ".pytest_cache",
    "coverage", ".turbo", ".cache", "target", "vendor", ".serena", ".idea", ".vscode",
}
MANIFESTS = {
    "package.json": "javascript", "pyproject.toml": "python", "setup.py": "python",
    "setup.cfg": "python", "requirements.txt": "python", "go.mod": "go", "Cargo.toml": "rust",
    "pom.xml": "java", "build.gradle": "java", "build.gradle.kts": "kotlin", "Gemfile": "ruby",
    "composer.json": "php", "deno.json": "typescript",
}
LOCKFILES = {
    "package-lock.json": "npm ci", "pnpm-lock.yaml": "pnpm install --frozen-lockfile",
    "yarn.lock": "yarn install --immutable", "bun.lockb": "bun install --frozen-lockfile",
    "bun.lock": "bun install --frozen-lockfile", "poetry.lock": "poetry install",
    "uv.lock": "uv sync --frozen", "Pipfile.lock": "pipenv sync", "go.sum": "", "Cargo.lock": "",
}
EXTENSIONS = {
    ".py": "python", ".ts": "typescript", ".tsx": "typescript", ".mts": "typescript",
    ".cts": "typescript", ".js": "javascript", ".jsx": "javascript", ".mjs": "javascript",
    ".cjs": "javascript", ".go": "go", ".rs": "rust", ".java": "java", ".kt": "kotlin",
    ".rb": "ruby", ".php": "php", ".cs": "csharp", ".swift": "swift", ".sql": "sql",
}
SUPPORTED_STACKS = {"python", "javascript", "typescript"}
ANALYZER_PATTERNS = [
    (re.compile(r"^(eslint\.config\.(js|cjs|mjs|ts)|\.eslintrc(\..+)?)$"), "eslint"),
    (re.compile(r"^tsconfig(\..+)?\.json$"), "tsc"),
    (re.compile(r"^(knip\.(json|jsonc|ts|js)|\.knip\.jsonc?)$"), "knip"),
    (re.compile(r"^\.dependency-cruiser\.(js|cjs|mjs|json)$"), "dependency-cruiser"),
    (re.compile(r"^\.jscpd\.json$"), "jscpd"),
    (re.compile(r"^biome\.jsonc?$"), "biome"),
    (re.compile(r"^\.?ruff\.toml$"), "ruff"),
    (re.compile(r"^\.?mypy\.ini$"), "mypy"),
    (re.compile(r"^\.?pylintrc$"), "pylint"),
    (re.compile(r"^\.flake8$"), "flake8"),
    (re.compile(r"^\.bandit$"), "bandit"),
    (re.compile(r"^\.gitleaks\.toml$"), "gitleaks"),
    (re.compile(r"^\.?semgrep\.ya?ml$"), "semgrep"),
    (re.compile(r"^\.golangci\.ya?ml$"), "golangci-lint"),
    (re.compile(r"^\.pre-commit-config\.yaml$"), "pre-commit"),
    (re.compile(r"^sonar-project\.properties$"), "sonar"),
]
PYPROJECT_TOOLS = ("ruff", "mypy", "vulture", "bandit", "pylint", "pyright", "radon")
PACKAGE_JSON_TOOLS = {"eslintConfig": "eslint", "knip": "knip", "jscpd": "jscpd", "prettier": "prettier"}
INSTRUCTION_FILES = {"AGENTS.md", "CLAUDE.md", "GEMINI.md", "CONTRIBUTING.md", "ARCHITECTURE.md", ".cursorrules"}
DECISION_DIRS = {"adr", "adrs", "decisions", "architecture", "rfc", "rfcs", "design"}
SKILLS_DIRS = [".agents/skills", ".claude/skills", ".codex/skills", ".cursor/skills", ".github/skills", "skills"]
SCRIPT_KEYS = ("lint", "typecheck", "type-check", "check", "test")

# Managed blocks, in document order, and the spec sections each renders.
BLOCKS = ["workflow", "upstream", "packages", "analyzers", "rules", "constraints",
          "data-access", "detectors", "coverage", "provenance"]
MANUAL = {
    "manual-rules": "## Manual rules\n\nRules maintained by people. Refresh never rewrites this section.\n\n"
                    "| id | rule | scope | reason | owner |\n|---|---|---|---|---|\n",
    "exceptions": "## Justified exceptions\n\nAccepted findings that reviews report as `excepted`, not as new issues. "
                  "Refresh never rewrites this section.\n\n"
                  "| id | location | finding or rule | justification | owner | review by |\n|---|---|---|---|---|---|\n",
}
MANAGED_RE = re.compile(r"<!-- csm:begin managed=([a-z-]+) -->\n(.*?)<!-- csm:end managed=\1 -->", re.S)
MANUAL_RE = re.compile(r"<!-- csm:begin manual=([a-z-]+) -->\n(.*?)<!-- csm:end manual=\1 -->", re.S)


# ---------------------------------------------------------------- helpers

def sha(data: bytes | str) -> str:
    return hashlib.sha256(data.encode() if isinstance(data, str) else data).hexdigest()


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


def rel(path: Path, root: Path) -> str:
    text = path.relative_to(root).as_posix()
    return text or "."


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


def caret(version: str) -> str:
    major, minor, _ = version.split(".")
    return f"^{major}.{minor}.0"


def satisfies(version: str, requirement: str) -> bool:
    """Support the caret ranges this tool generates (and exact versions)."""
    have = tuple(int(part) for part in version.split("."))
    if requirement.startswith("^"):
        want = tuple(int(part) for part in requirement[1:].split("."))
        if want[0] == 0:
            return have[:2] == want[:2] and have >= want
        return have[0] == want[0] and have >= want
    return have == tuple(int(part) for part in requirement.lstrip("=").split("."))


# ---------------------------------------------------------------- discovery

def list_files(repo: Path) -> list[str]:
    try:
        result = subprocess.run(["git", "ls-files", "-co", "--exclude-standard", "-z"], cwd=repo,
                                capture_output=True, check=True)
        files = [item for item in result.stdout.decode("utf-8", "replace").split("\0") if item]
        files = [item for item in files if not SKIP_DIRS.intersection(Path(item).parts[:-1])]
        return sorted(item for item in files if (repo / item).is_file())
    except (OSError, subprocess.CalledProcessError):
        found = []
        for current, dirs, names in os.walk(repo):
            dirs[:] = sorted(name for name in dirs if name not in SKIP_DIRS)
            base = Path(current)
            found += [rel(base / name, repo) for name in names]
        return sorted(found)


def is_git(repo: Path) -> bool:
    return subprocess.run(["git", "rev-parse", "--is-inside-work-tree"], cwd=repo,
                          capture_output=True).returncode == 0


def read_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Parse the simple YAML subset skills use: top-level scalars and one-level maps."""
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---\n", 4)
    if end < 0:
        return {}, text
    data: dict[str, Any] = {}
    parent: str | None = None
    for line in text[4:end].splitlines():
        if not line.strip():
            continue
        if line.startswith((" ", "\t")) and parent is not None:
            key, _, value = line.strip().partition(":")
            data[parent][key.strip()] = value.strip()
            continue
        key, _, value = line.partition(":")
        key, value = key.strip(), value.strip()
        if value:
            data[key] = value
            parent = None
        else:
            data[key] = {}
            parent = key
    return data, text[end + 5:]


def write_frontmatter(data: dict[str, Any]) -> str:
    lines = ["---"]
    for key, value in data.items():
        if isinstance(value, dict):
            lines.append(f"{key}:")
            lines += [f"  {sub}: {item}" for sub, item in value.items()]
        else:
            lines.append(f"{key}: {value}")
    return "\n".join(lines + ["---", ""])


def owning_root(path: str, roots: list[str]) -> str | None:
    best = None
    for root in roots:
        if root == "." or path == root or path.startswith(root + "/"):
            if best is None or len(root) > len(best):
                best = root
    return best


def discover(repo: Path) -> dict[str, Any]:
    # Skills (including this child's detectors and fixtures) are not application code.
    files = [item for item in list_files(repo) if not any(item.startswith(prefix + "/") for prefix in SKILLS_DIRS)]
    names = {item: Path(item).name for item in files}
    roots = sorted({rel((repo / item).parent, repo) for item, name in names.items() if name in MANIFESTS})
    packages = []
    for root in roots:
        base = repo / root
        manifests = sorted(name for name in MANIFESTS if (base / name).is_file())
        stacks = {MANIFESTS[name] for name in manifests}
        counts: dict[str, int] = {}
        for item in files:
            if owning_root(item, roots) == root and Path(item).suffix in EXTENSIONS:
                kind = EXTENSIONS[Path(item).suffix]
                counts[kind] = counts.get(kind, 0) + 1
        stacks |= {kind for kind, count in counts.items() if kind != "sql" and count}
        if (base / "tsconfig.json").is_file():
            stacks.add("typescript")
        lockfile = next((name for name in LOCKFILES if (base / name).is_file()), None)
        scripts = {}
        if (base / "package.json").is_file():
            try:
                declared = json.loads((base / "package.json").read_text()).get("scripts", {}) or {}
            except json.JSONDecodeError:
                declared = {}
            scripts = {key: declared[key] for key in SCRIPT_KEYS if key in declared}
        packages.append({
            "root": root, "manifests": manifests, "stacks": sorted(stacks), "file_counts": counts,
            "lockfile": lockfile, "install": LOCKFILES.get(lockfile or "", "") or None,
            "scripts": scripts, "supported": sorted(stacks & SUPPORTED_STACKS),
            "unsupported": sorted(stacks - SUPPORTED_STACKS - {"sql"}),
        })
    analyzers = []
    for item, name in names.items():
        tool = next((tool for pattern, tool in ANALYZER_PATTERNS if pattern.match(name)), None)
        if tool is None and name == "pyproject.toml":
            text = (repo / item).read_text(errors="replace")
            for candidate in PYPROJECT_TOOLS:
                if f"[tool.{candidate}" in text:
                    analyzers.append({"path": item, "analyzer": candidate, "package": owning_root(item, roots)})
        elif tool is None and name == "package.json":
            try:
                manifest = json.loads((repo / item).read_text())
            except (json.JSONDecodeError, UnicodeDecodeError):
                manifest = {}
            for key, candidate in PACKAGE_JSON_TOOLS.items():
                if isinstance(manifest, dict) and key in manifest:
                    analyzers.append({"path": item, "analyzer": candidate, "package": owning_root(item, roots)})
        elif tool:
            analyzers.append({"path": item, "analyzer": tool, "package": owning_root(item, roots)})
    unowned: dict[str, dict[str, Any]] = {}
    for item in files:
        kind = EXTENSIONS.get(Path(item).suffix)
        if kind and kind != "sql" and owning_root(item, roots) is None:
            entry = unowned.setdefault(kind, {"files": 0, "dirs": set()})
            entry["files"] += 1
            entry["dirs"].add(Path(item).parts[0] if len(Path(item).parts) > 1 else ".")
    unowned_sources = {kind: {"files": entry["files"], "dirs": sorted(entry["dirs"])} for kind, entry in sorted(unowned.items())}
    instructions = sorted(item for item, name in names.items() if name in INSTRUCTION_FILES)
    decision_dirs = sorted({str(Path(item).parent) for item in files
                            if Path(item).parent.name.lower() in DECISION_DIRS and item.endswith((".md", ".mdx", ".rst", ".txt"))})
    skills_dirs = []
    for candidate in SKILLS_DIRS:
        base = repo / candidate
        if base.is_dir():
            count = sum(1 for child in base.iterdir() if (child / "SKILL.md").is_file())
            if count or candidate != "skills":
                skills_dirs.append({"path": candidate, "skills": count})
    children = []
    for entry in skills_dirs:
        for child in sorted((repo / entry["path"]).iterdir()):
            skill = child / "SKILL.md"
            if skill.is_file():
                front, _ = read_frontmatter(skill.read_text(errors="replace"))
                meta = front.get("metadata") if isinstance(front.get("metadata"), dict) else {}
                if SCHEMA in str(meta.get("generated-by", "")):
                    children.append(rel(child, repo))
    proposed = max(skills_dirs, key=lambda entry: entry["skills"])["path"] if skills_dirs else None
    unsupported = sorted({f"{package['root']}:{stack}" for package in packages for stack in package["unsupported"]})
    return {
        "schema": INVENTORY_SCHEMA, "repo_name": repo.resolve().name, "is_git": is_git(repo),
        "writable": os.access(repo, os.W_OK), "file_count": len(files), "packages": packages,
        "analyzer_configs": analyzers, "instruction_candidates": instructions,
        "decision_dir_candidates": decision_dirs, "skills_dirs": skills_dirs,
        "proposed_skills_dir": proposed, "existing_children": children, "unsupported": unsupported,
        "unowned_sources": unowned_sources,
        "note": "Inventory facts only. Instruction and decision candidates have unknown authority until the agent reads them.",
    }


def discovery_digest(inventory: dict[str, Any]) -> dict[str, Any]:
    """The structural facts whose change makes a child stale."""
    return {
        "package_roots": [package["root"] for package in inventory["packages"]],
        "stacks": {package["root"]: package["stacks"] for package in inventory["packages"]},
        "analyzer_configs": sorted(f"{item['path']}#{item['analyzer']}" for item in inventory["analyzer_configs"]),
    }


def draft_spec(inventory: dict[str, Any]) -> dict[str, Any]:
    gaps = [{"area": f"stack {item}", "reason": "No bundled analyzer; use the repository's own tools or report unavailable coverage."}
            for item in inventory["unsupported"]]
    packages = []
    for package in inventory["packages"]:
        if not package["supported"]:
            continue
        packages.append({
            "root": package["root"], "stacks": package["supported"], "install": package["install"],
            "existing_checks": [f"npm run {key}" for key in package["scripts"]],
            "architecture": False,
            "scopes": [{"name": "package", "paths": [package["root"]], "purpose": "TODO: replace with the smallest meaningful review scopes"}],
        })
    if not inventory["packages"]:
        gaps.append({"area": "package roots", "reason": "No package manifest found; select scopes manually."})
    for kind, entry in inventory.get("unowned_sources", {}).items():
        gaps.append({"area": f"{kind} outside package roots",
                     "reason": f"{entry['files']} files in {', '.join(entry['dirs'])} belong to no package manifest; "
                               "the scope commands do not cover them."})
    if not inventory["analyzer_configs"]:
        gaps.append({"area": "analyzer configuration", "reason": "No repository analyzer configuration found; bundled defaults only."})
    return {
        "schema": SCHEMA, "repo_name": inventory["repo_name"],
        "skills_dir": inventory["proposed_skills_dir"] or ".agents/skills",
        "packages": packages,
        "analyzers": [{"name": item["analyzer"], "config": item["path"], "package": item["package"],
                       "use": "TODO: how reviews use this configuration"} for item in inventory["analyzer_configs"]],
        "rules": [], "constraints": [], "data_access": {"query_apis": [], "entrypoints": []},
        "detectors": [], "gaps": gaps,
        "unknowns": ["Governing decisions not yet assessed: read instruction and decision candidates before adding constraints."],
    }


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


def validate_spec(spec: dict[str, Any], repo: Path) -> list[str]:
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
        errors.append("packages: at least one supported package root required (record unsupported stacks in gaps)")
        packages = []
    unique(packages, "root", "packages", errors)
    for index, package in enumerate(packages):
        where = f"packages[{index}]"
        if not require(package, ["root", "stacks", "scopes"], where, errors):
            continue
        check_path(repo, package.get("root"), f"{where}.root", errors, directory=True)
        for stack in package.get("stacks", []):
            if stack not in SUPPORTED_STACKS:
                errors.append(f"{where}.stacks: {stack} has no bundled analyzer; record it in gaps")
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
    unique(spec.get("detectors", []), "id", "detectors", errors)
    for index, detector in enumerate(spec.get("detectors", [])):
        where = f"detectors[{index}]"
        if require(detector, ["id", "command", "categories", "path", "fixtures"], where, errors):
            command = detector.get("command")
            if not isinstance(command, list) or not all(isinstance(arg, str) and arg for arg in command):
                errors.append(f"{where}.command: argv list of strings required")
            check_path(repo, detector.get("path"), f"{where}.path", errors)
            roots = {package.get("root") for package in packages if isinstance(package, dict)}
            for root in detector.get("packages", []):
                if root not in roots:
                    errors.append(f"{where}.packages: {root} is not a listed package root")
            fixtures = detector.get("fixtures", {})
            if not isinstance(fixtures, dict) or not fixtures.get("positive") or not fixtures.get("negative"):
                errors.append(f"{where}.fixtures: positive and negative fixtures required")
            else:
                for kind in ("positive", "negative"):
                    for path in fixtures[kind]:
                        check_path(repo, path, f"{where}.fixtures.{kind}", errors)
    for index, gap in enumerate(spec.get("gaps", [])):
        require(gap, ["area", "reason"], f"gaps[{index}]", errors)
    if not isinstance(spec.get("unknowns", []), list):
        errors.append("unknowns: list required")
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


def package_detectors(spec: dict[str, Any], package: dict[str, Any]) -> list[dict[str, Any]]:
    detectors = [item for item in spec.get("detectors", []) if not item.get("packages") or package["root"] in item["packages"]]
    if query_descriptors(spec, package):
        detectors.insert(0, {"id": "data-access", "shared": True, "categories": ["data_access"], "command": [
            "node", "{upstream}/data_access.cjs", "--repo", "{repo}", "--scope-file", "{scope_file}", "--out", "{out}",
            "--query-apis", f"{{manifest_dir}}/{slug(package['root'])}.query-apis.json"]})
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
    if package_detectors(spec, package):
        request["local_detectors"] = manifest_path(spec, package)
    request["child_skill"] = f"{spec['skills_dir']}/{skill_name(spec)}"
    return request


FLAGS = {"repo": "--repo", "scope": "--scope", "install": "--install", "architecture": "--architecture",
         "local_detectors": "--local-detectors", "out": "--out", "child_skill": "--child-skill"}


def scope_command(spec: dict[str, Any], package: dict[str, Any], scope: dict[str, Any]) -> str:
    parts = ['python3 "$CODE_SMELL_MONITOR_HOME/scripts/code_smell_monitor.py"']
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
        for name in [*MANIFESTS, *LOCKFILES]:
            if (base / name).is_file():
                blocks["packages"].add(rel(base / name, repo))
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


def render_blocks(spec: dict[str, Any], repo: Path, version: str) -> dict[str, str]:
    name = skill_name(spec)
    child = f"{spec['skills_dir']}/{name}"
    blocks: dict[str, str] = {}
    blocks["workflow"] = (
        "## Review workflow\n\n"
        "Every review runs this sequence; it never re-runs the upstream meta-skill's repository discovery.\n\n"
        "1. **Check freshness.** Run the `stale` command in *Shared analyzers*. `fresh` → continue. `stale` → name the affected "
        "sections in the report and treat them as provisional; refresh them through the upstream `code-smell-monitor` "
        "*Refresh* mode when the repository is writable. `incompatible` or a missing upstream → stop with status `error`.\n"
        "2. **Pick the smallest scope** from *Package roots and commands* that covers the change or question; add paths "
        "only when the question needs them.\n"
        "3. **Run the scope command** and read its result `status` per the upstream call contract "
        "(`complete`, `incomplete`, `blocking_violations`, `error`). Run listed local detectors for the same scope.\n"
        "4. **Interpret** findings with *Rule selection*, *Architecture and data-access constraints*, *Manual rules* "
        "and the upstream `references/review-workflow.md`. Findings matching *Justified exceptions* are reported as "
        "`excepted`.\n"
        "5. **Report** in the run's `code_smell_report.md`: status, scope, commands, findings with evidence labels, "
        "excepted findings, and every *Coverage gaps* entry that touches the scope.\n\n"
        "**Done when** each reported finding cites a location and evidence label, and the report states the status, "
        "freshness and coverage gaps for the reviewed scope.\n"
    )
    blocks["upstream"] = (
        "## Shared analyzers\n\n"
        "This skill reuses the shared `code-smell-monitor` analyzers and evidence semantics; it ships no copy of them. "
        "Resolve them once per session (set `CODE_SMELL_MONITOR_HOME` to override the linked location):\n\n"
        "```bash\n"
        'export CODE_SMELL_MONITOR_HOME="${CODE_SMELL_MONITOR_HOME:-$(for d in "$HOME/.agents/skills" "$HOME/.claude/skills" '
        '"$HOME/.codex/skills"; do [ -f "$d/code-smell-monitor/contract.json" ] && echo "$d/code-smell-monitor" && break; done)}"\n'
        f'python3 "$CODE_SMELL_MONITOR_HOME/scripts/child_skill.py" stale --repo . --child {child}\n'
        "```\n\n"
        f"Generated against upstream contract `{version}`; `metadata.requires` states the compatible range. "
        "A missing upstream or an incompatible version is an `error`, never a reason to fall back to an ad hoc scan.\n"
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
        "Run from the repository root. Each command is one versioned upstream Request; keep its flags unchanged when "
        "comparing runs and add a suffix to `--out` for a before/after pair.\n\n" + table(["package root", "scope", "purpose", "command"], rows)
        + ("\nSetup and existing checks:\n\n" + "\n".join(setup) + "\n" if setup else "")
    )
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
        text += "Query APIs:\n\n" + table(["name", "call shape", "bounds", "pagination", "sources"],
                                          [[api["name"], f"`{api['call']}`", api.get("bounds"), api.get("pagination"),
                                            api["sources"]] for api in apis])
    if entries:
        text += "\nEntrypoints whose execution paths are reviewed for over-fetching, client-side pagination, N+1 and repeated reads:\n\n"
        text += table(["entrypoint", "paths", "notes"], [[item["name"], item["paths"], item.get("notes")] for item in entries])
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
    shared = ("The shared `data-access` detector (`data_access.cjs`) runs with the *Data access* query-API descriptors "
              f"for {', '.join(f'`{root}`' for root in shared_roots)}; it is fixture-tested upstream.\n\n") if shared_roots else ""
    blocks["detectors"] = "## Local detectors\n\n" + shared + (
        "Scope commands pass the package's manifest with `--local-detectors`. Check them against their fixtures with "
        f"`python3 \"$CODE_SMELL_MONITOR_HOME/scripts/child_skill.py\" validate --repo . --child {child} --run-fixtures`.\n\n"
        + table(["id", "categories", "packages", "source", "fixtures"],
              [[item["id"], item["categories"], item.get("packages") or "all", f"`{item['path']}`",
                f"{len(item['fixtures'].get('positive', []))} positive / {len(item['fixtures'].get('negative', []))} negative"]
               for item in detectors])
        + "\nA local detector that fails or is missing makes coverage `incomplete`.\n"
        if detectors else ("No project-local detectors.\n" if shared_roots else "None. Shared analyzers cover the selected rules.\n"))
    gaps, unknowns = spec.get("gaps", []), spec.get("unknowns", [])
    blocks["coverage"] = "## Coverage gaps and unknowns\n\nCarry every entry touching the reviewed scope into the report.\n\n" + (
        table(["area", "reason"], [[gap["area"], gap["reason"]] for gap in gaps]) if gaps else "No coverage gaps recorded.\n") + (
        "\nUnknowns:\n\n" + "\n".join(f"- {item}" for item in unknowns) + "\n" if unknowns else "")
    inputs = inputs_by_block(spec, repo)
    listed = sorted({path for paths in inputs.values() for path in paths})
    blocks["provenance"] = (
        "## Provenance\n\n"
        f"Generated by `{GENERATOR}` ({SCHEMA}) against upstream contract `{version}`. `provenance.json` holds the "
        "spec, input fingerprints and block hashes that `stale` compares.\n\n"
        + (f"Fingerprinted inputs ({len(listed)}): " + ", ".join(f"`{path}`" for path in listed) + "\n" if listed else "")
    )
    return blocks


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


def frontmatter_for(spec: dict[str, Any], version: str, existing: dict[str, Any]) -> dict[str, Any]:
    name = skill_name(spec)
    description = (f"Repository-specific code smell monitoring for {spec['repo_name']}. Use for scoped code quality, "
                   "redundant code or execution, data-access, dependency and architecture smell review in this "
                   "repository; runs the shared code-smell-monitor analyzers with this repository's package roots, "
                   "rule selection and constraints.")
    data = dict(existing)
    data["name"], data["description"] = name, description
    meta = dict(existing.get("metadata") or {})
    requires = [item.strip() for item in str(meta.get("requires", "")).split(",") if item.strip()]
    requires = [item for item in requires if not item.startswith("code-smell-monitor@")]
    meta["requires"] = ", ".join([f"code-smell-monitor@{caret(version)}", *requires])
    meta["generated-by"] = f"{GENERATOR} ({SCHEMA})"
    data["metadata"] = meta
    ordered = {key: data[key] for key in ("name", "description")}
    ordered.update({key: value for key, value in data.items() if key not in ordered})
    return ordered


def call_examples(spec: dict[str, Any]) -> dict[str, dict[str, Any]]:
    examples = {}
    for package in spec["packages"]:
        scope = package["scopes"][0]
        root = package["root"]
        request = scope_request(spec, package, scope)
        provenance = {"repo": "package root from Package roots and commands",
                      "scope": "smallest scope chosen in Review workflow step 2",
                      "install": "fixed to never for reproducible child reviews",
                      "out": "per-scope report directory recorded in the report",
                      "architecture": "package architecture setting in Package roots and commands",
                      "local_detectors": "package detector manifest generated from Local detectors",
                      "child_skill": "this child skill's directory"}
        provenance = {key: value for key, value in provenance.items() if key in request}
        examples[f"{slug(root)}-{slug(scope['name'])}.json"] = {
            "case": f"scoped review of {scope['name']} in {root}", "request": request, "provenance": provenance}
    return examples


def detector_manifests(spec: dict[str, Any]) -> dict[str, dict[str, Any]]:
    manifests = {}
    for package in spec["packages"]:
        detectors = package_detectors(spec, package)
        if detectors:
            manifests[f"{slug(package['root'])}.json"] = {"schema": "csm-detectors/1", "detectors": [
                {key: item[key] for key in ("id", "shared", "command", "categories", "timeout", "fixtures") if key in item}
                for item in detectors]}
        descriptors = query_descriptors(spec, package)
        if descriptors:
            manifests[f"{slug(package['root'])}.query-apis.json"] = descriptors
    return manifests


def splice(text: str, blocks: dict[str, str], recorded: dict[str, str], overwrite: set[str]) -> tuple[str, list[str], list[str]]:
    """Replace managed blocks in place; returns text, refused (hand-edited) ids and appended ids."""
    found = {match.group(1): match.group(2) for match in MANAGED_RE.finditer(text)}
    refused = [block for block, content in found.items()
               if block in blocks and content != blocks[block] and recorded.get(block) not in (None, sha(content))
               and block not in overwrite and "all" not in overwrite]
    if refused:
        return text, sorted(refused), []

    def replace(match: re.Match[str]) -> str:
        block = match.group(1)
        if block not in blocks:
            return match.group(0)
        return f"<!-- csm:begin managed={block} -->\n{blocks[block]}<!-- csm:end managed={block} -->"

    text = MANAGED_RE.sub(replace, text)
    appended = [block for block in BLOCKS if block not in found]
    for block in appended:
        text = text.rstrip("\n") + f"\n\n<!-- csm:begin managed={block} -->\n{blocks[block]}<!-- csm:end managed={block} -->\n"
    missing_manual = [block for block in MANUAL if f"<!-- csm:begin manual={block} -->" not in text]
    for block in missing_manual:
        text = text.rstrip("\n") + f"\n\n<!-- csm:begin manual={block} -->\n{MANUAL[block]}<!-- csm:end manual={block} -->\n"
    return text, [], appended + [f"manual:{block}" for block in missing_manual]


def render(spec: dict[str, Any], repo: Path, target: Path, overwrite: set[str]) -> dict[str, Any]:
    errors = validate_spec(spec, repo)
    if errors:
        return {"status": "error", "errors": errors}
    version = upstream_version()
    blocks = render_blocks(spec, repo, version)
    skill_path, provenance_path = target / "SKILL.md", target / "provenance.json"
    recorded: dict[str, str] = {}
    previous_generated: list[str] = []
    if provenance_path.is_file():
        previous = json.loads(provenance_path.read_text())
        recorded, previous_generated = previous.get("blocks", {}), previous.get("generated", [])
    warnings: list[str] = []
    if skill_path.is_file():
        existing = skill_path.read_text()
        front, body = read_frontmatter(existing)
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
        front, body = {}, compose_new(spec, blocks)
    skill_text = write_frontmatter(frontmatter_for(spec, version, front)) + "\n" + body.lstrip("\n")
    inputs = inputs_by_block(spec, repo)
    all_inputs = sorted({path for paths in inputs.values() for path in paths})
    generated = {f"references/calls/code-smell-monitor/{name}": dumps(example) for name, example in call_examples(spec).items()}
    generated.update({f"detectors/{name}": dumps(manifest) for name, manifest in detector_manifests(spec).items()})
    provenance = {
        "schema": SCHEMA, "generator": GENERATOR, "upstream_contract": version, "spec": spec,
        "generated": sorted(generated),
        "discovery": discovery_digest(discover(repo)),
        "inputs": {path: {"sha256": digest, "blocks": sorted(block for block, paths in inputs.items() if path in paths)}
                   for path, digest in fingerprints(all_inputs, repo).items()},
        "blocks": {block: sha(content) for block, content in sorted(blocks.items())},
    }
    files = {"SKILL.md": skill_text, "provenance.json": dumps(provenance), **generated}
    written, unchanged, removed = [], [], []
    for name in sorted(set(previous_generated) - set(generated)):
        if (target / name).is_file():
            (target / name).unlink()
            removed.append(name)
    for name, content in files.items():
        path = target / name
        if path.is_file() and path.read_text() == content:
            unchanged.append(name)
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        written.append(name)
    return {"status": "ok", "child": str(target), "written": written, "unchanged": unchanged, "removed": removed,
            "warnings": warnings}


# ---------------------------------------------------------------- staleness and validation

def load_provenance(child: Path) -> dict[str, Any]:
    return json.loads((child / "provenance.json").read_text())


def stale(repo: Path, child: Path) -> dict[str, Any]:
    if not (child / "provenance.json").is_file():
        return {"status": "error", "errors": [f"{child}/provenance.json missing; bootstrap the child first"]}
    provenance = load_provenance(child)
    affected: set[str] = set()
    changed = []
    for path, record in sorted(provenance.get("inputs", {}).items()):
        current = sha((repo / path).read_bytes()) if (repo / path).is_file() else None
        if current != record.get("sha256"):
            changed.append({"path": path, "change": "removed" if current is None else "modified", "blocks": record.get("blocks", [])})
            affected |= set(record.get("blocks", []))
    spec = provenance.get("spec", {})
    missing_scopes = [path for package in spec.get("packages", []) for scope in package.get("scopes", [])
                      for path in scope.get("paths", []) if not (repo / path).exists()]
    if missing_scopes:
        affected.add("packages")
    before, after = provenance.get("discovery", {}), discovery_digest(discover(repo))
    structure: dict[str, Any] = {}
    for key in ("package_roots", "analyzer_configs"):
        added = sorted(set(after.get(key, [])) - set(before.get(key, [])))
        removed = sorted(set(before.get(key, [])) - set(after.get(key, [])))
        if added or removed:
            structure[key] = {"added": added, "removed": removed}
    stacks = {root: stack for root, stack in after.get("stacks", {}).items() if before.get("stacks", {}).get(root, stack) != stack}
    if stacks:
        structure["stacks"] = stacks
    if "package_roots" in structure or "stacks" in structure:
        affected |= {"packages", "coverage"}
    if "analyzer_configs" in structure:
        affected |= {"analyzers", "coverage"}
    current_version = upstream_version()
    front, body = read_frontmatter((child / "SKILL.md").read_text()) if (child / "SKILL.md").is_file() else ({}, "")
    meta = front.get("metadata") if isinstance(front.get("metadata"), dict) else {}
    requirement = next((item.strip().split("@", 1)[1] for item in str(meta.get("requires", "")).split(",")
                        if item.strip().startswith("code-smell-monitor@")), None)
    compatible = bool(requirement) and satisfies(current_version, requirement)
    if current_version != provenance.get("upstream_contract"):
        affected |= {"upstream", "provenance"}
    recorded = provenance.get("blocks", {})
    edited = sorted(match.group(1) for match in MANAGED_RE.finditer(body)
                    if recorded.get(match.group(1)) not in (None, sha(match.group(2))))
    status = "incompatible" if not compatible else ("stale" if affected or changed or structure else "fresh")
    return {
        "status": status, "affected_blocks": sorted(affected), "changed_inputs": changed,
        "missing_scope_paths": missing_scopes, "structure_changes": structure, "hand_edited_blocks": edited,
        "upstream": {"recorded": provenance.get("upstream_contract"), "current": current_version,
                     "requires": requirement, "compatible": compatible},
    }


def validate_child(repo: Path, child: Path, run_fixtures: bool = False) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    skill = child / "SKILL.md"
    if not skill.is_file():
        return {"valid": False, "errors": [f"{skill} missing"], "warnings": []}
    front, body = read_frontmatter(skill.read_text())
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
    requirement = next((item.strip().split("@", 1)[1] for item in str(meta.get("requires", "")).split(",")
                        if item.strip().startswith("code-smell-monitor@")), None)
    if not requirement:
        errors.append("metadata.requires must declare code-smell-monitor")
    elif not satisfies(upstream_version(), requirement):
        errors.append(f"upstream contract {upstream_version()} does not satisfy {requirement}")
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
    for script in ("code_smell_monitor.py", "child_skill.py"):
        if not (UPSTREAM / "scripts" / script).is_file():
            errors.append(f"upstream script {script} missing")
    contract = json.loads((UPSTREAM / "contract.json").read_text())
    allowed = set(contract["request"]["properties"])
    calls = sorted((child / "references/calls/code-smell-monitor").glob("*.json"))
    if not calls:
        errors.append("no call example under references/calls/code-smell-monitor/")
    for path in calls:
        example = json.loads(path.read_text())
        request = example.get("request", {})
        unknown = sorted(set(request) - allowed)
        if unknown:
            errors.append(f"{path.name}: request fields {unknown} not in upstream contract")
        base = repo / request.get("repo", ".")
        for scope in request.get("scope", []):
            if not (base / scope).exists():
                errors.append(f"{path.name}: scope {scope} does not exist under {request.get('repo')}")
        for key in ("local_detectors", "child_skill"):
            if key in request and not (repo / request[key]).exists():
                errors.append(f"{path.name}: {key} {request[key]} does not exist")
    fixtures = []
    manifests = sorted(path for path in (child / "detectors").glob("*.json")
                       if not path.name.endswith(".query-apis.json")) if (child / "detectors").is_dir() else []
    if run_fixtures and manifests:
        module = bundled("local_detectors")
        for manifest in manifests:
            try:
                report = module.check_fixtures(manifest, repo)
            except ValueError as exc:
                report = {"valid": False, "checks": [], "errors": [str(exc)]}
            fixtures += report["checks"]
            errors += [f"{manifest.name}: {error}" for error in report["errors"]]
    result: dict[str, Any] = {"valid": not errors, "errors": errors, "warnings": warnings}
    if run_fixtures:
        result["fixture_checks"] = fixtures
    return result


def bundled(name: str) -> Any:
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, UPSTREAM / "scripts" / f"{name}.py")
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
    args = parser.parse_args(argv)
    repo = Path(args.repo).resolve()
    if not repo.is_dir():
        print(dumps({"status": "error", "errors": [f"{repo} is not a directory"]}), end="")
        return 2
    if args.command == "discover":
        inventory = discover(repo)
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
        return {"fresh": 0, "stale": 1, "incompatible": 1}.get(result["status"], 2)
    result = validate_child(repo, child, args.run_fixtures)
    print(dumps(result), end="")
    return 0 if result["valid"] else 1


if __name__ == "__main__":
    sys.exit(main())
