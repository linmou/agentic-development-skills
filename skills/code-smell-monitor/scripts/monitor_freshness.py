#!/usr/bin/env python3
"""Repository inventory and child-skill freshness for code-smell-monitor.

Generated child skills carry a copy of this file and run it on their own:

    python3 <child>/scripts/monitor_freshness.py --repo . --child <child>

It compares the child's provenance.json with the repository (recorded input fingerprints, scope
paths, package roots, stacks and analyzer configs), reports hand edits to generated SKILL.md blocks,
and checks that the child's copied scripts and references still match the recorded hashes.
Exit 0 fresh, 1 stale, 2 error. It reads only; it never writes.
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

sys.dont_write_bytecode = True  # never leave __pycache__ inside a child skill

SCHEMA = "csm-child/1"
INVENTORY_SCHEMA = "csm-inventory/1"

SKIP_DIRS = {
    ".git", "node_modules", ".venv", "venv", "env", "__pycache__", "dist", "build", ".next",
    ".nuxt", ".code-smell-monitor", ".tox", ".mypy_cache", ".ruff_cache", ".pytest_cache",
    "coverage", ".turbo", ".cache", "target", "vendor", ".serena", ".idea", ".vscode",
}
MANIFESTS = {
    "package.json": "javascript", "pyproject.toml": "python", "setup.py": "python",
    "setup.cfg": "python", "requirements.txt": "python", "go.mod": "go", "Cargo.toml": "rust",
    "pom.xml": "java", "build.gradle": "java", "build.gradle.kts": "kotlin", "Gemfile": "ruby",
    "composer.json": "php", "deno.json": "typescript", "pubspec.yaml": "dart", "mix.exs": "elixir",
    "rebar.config": "erlang", "CMakeLists.txt": "cpp", "meson.build": "c", "build.sbt": "scala",
    "Package.swift": "swift", "stack.yaml": "haskell", "project.clj": "clojure", "deps.edn": "clojure",
    "dune-project": "ocaml", "build.zig": "zig", "Project.toml": "julia",
}
MANIFEST_PATTERNS = [(re.compile(r".+\.csproj$"), "csharp"), (re.compile(r".+\.fsproj$"), "fsharp"),
                     (re.compile(r".+\.vbproj$"), "vbnet"), (re.compile(r".+\.cabal$"), "haskell"),
                     (re.compile(r".+\.gemspec$"), "ruby")]


def manifest_kind(name: str) -> str | None:
    return MANIFESTS.get(name) or next((kind for pattern, kind in MANIFEST_PATTERNS if pattern.match(name)), None)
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
    ".vue": "vue", ".svelte": "svelte", ".astro": "astro", ".dart": "dart", ".ex": "elixir", ".exs": "elixir",
    ".erl": "erlang", ".c": "c", ".h": "c", ".cc": "cpp", ".cpp": "cpp", ".cxx": "cpp", ".hpp": "cpp", ".hh": "cpp",
    ".m": "objective-c", ".mm": "objective-c", ".scala": "scala", ".sc": "scala", ".clj": "clojure", ".cljs": "clojure",
    ".hs": "haskell", ".lua": "lua", ".r": "r", ".R": "r", ".jl": "julia", ".pl": "perl", ".pm": "perl",
    ".fs": "fsharp", ".fsx": "fsharp", ".vb": "vbnet", ".zig": "zig", ".nim": "nim", ".cr": "crystal",
    ".groovy": "groovy", ".ml": "ocaml", ".sh": "shell", ".bash": "shell", ".ps1": "powershell", ".sol": "solidity",
}
# Extensions that are not program source. Anything else unrecognised is reported as unclassified, never ignored.
NON_SOURCE = {
    ".md", ".mdx", ".mdc", ".rst", ".txt", ".adoc", ".json", ".jsonc", ".json5", ".yaml", ".yml", ".toml", ".ini", ".cfg",
    ".conf", ".env", ".lock", ".xml", ".csv", ".tsv", ".html", ".htm", ".css", ".scss", ".sass", ".less", ".svg",
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".bmp", ".tiff", ".pdf", ".woff", ".woff2", ".ttf", ".otf",
    ".eot", ".mp3", ".mp4", ".wav", ".webm", ".mov", ".zip", ".gz", ".tgz", ".tar", ".jar", ".map", ".snap",
    ".feature", ".gitignore", ".gitattributes", ".gitkeep", ".editorconfig", ".npmrc", ".nvmrc", ".prettierrc",
    ".eslintignore", ".dockerignore", ".properties", ".log", ".pem", ".crt", ".key", ".pub", ".sum", ".mod",
    ".ipynb", ".pptx", ".docx", ".xlsx", ".drawio", ".excalidraw", ".bak", ".patch", ".diff", ".tmpl", ".template",
    ".example", ".sample", ".j2", ".hbs", ".ejs", ".mustache", ".graphql", ".gql", ".proto", ".sql", ".prisma",
    ".tf", ".tfvars", ".hcl", ".dockerfile", ".plist", ".pbxproj", ".xcconfig", ".storyboard", ".xib", ".gradle",
    ".lockb", ".tsbuildinfo", ".DS_Store", ".icns", ".avif", ".heic", ".jsonl", ".parquet", ".db", ".sqlite",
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
MANAGED_RE = re.compile(r"<!-- csm:begin managed=([a-z-]+) -->\n(.*?)<!-- csm:end managed=\1 -->", re.S)


def sha(data: bytes | str) -> str:
    return hashlib.sha256(data.encode() if isinstance(data, str) else data).hexdigest()


def rel(path: Path, root: Path) -> str:
    text = path.relative_to(root).as_posix()
    return text or "."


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
    """Parse the YAML subset skills use: scalars, one-level maps and lists of scalars."""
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
        if line.startswith((" ", "\t", "-")) and parent is not None:
            item = line.strip()
            if item.startswith("- "):
                if not isinstance(data[parent], list):
                    data[parent] = []
                data[parent].append(item[2:].strip())
            elif isinstance(data[parent], dict):
                key, _, value = item.partition(":")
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


def owning_root(path: str, roots: list[str]) -> str | None:
    best = None
    for root in roots:
        if root == "." or path == root or path.startswith(root + "/"):
            if best is None or len(root) > len(best):
                best = root
    return best


def discover(repo: Path) -> dict[str, Any]:
    # Skill folders (a SKILL.md directly under a skills directory, including this child with its detectors and
    # fixtures) are not application code. Other code that happens to live under e.g. `skills/` stays in scope.
    every = list_files(repo)
    skill_folders = sorted({str(Path(item).parent) for item in every
                            if Path(item).name == "SKILL.md"
                            and any(str(parent) in SKILLS_DIRS for parent in Path(item).parents)})
    skill_folders = [folder for folder in skill_folders
                     if not any(folder.startswith(other + "/") for other in skill_folders)]
    files = [item for item in every if not any(item.startswith(folder + "/") for folder in skill_folders)]
    names = {item: Path(item).name for item in files}
    roots = sorted({rel((repo / item).parent, repo) for item, name in names.items() if manifest_kind(name)})
    packages = []
    for root in roots:
        base = repo / root
        manifests = sorted(item.name for item in base.iterdir() if item.is_file() and manifest_kind(item.name))
        stacks = {manifest_kind(name) for name in manifests}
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
    unclassified: dict[str, int] = {}
    for item in files:
        suffix = Path(item).suffix
        if suffix and suffix not in EXTENSIONS and suffix.lower() not in NON_SOURCE and not manifest_kind(Path(item).name):
            unclassified[suffix] = unclassified.get(suffix, 0) + 1
    instructions = sorted(item for item, name in names.items() if name in INSTRUCTION_FILES)
    decision_files = sorted(item for item in files
                            if Path(item).parent.name.lower() in DECISION_DIRS and item.endswith((".md", ".mdx", ".rst", ".txt")))
    decision_dirs = sorted({str(Path(item).parent) for item in decision_files})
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
        "decision_dir_candidates": decision_dirs, "governing_doc_candidates": sorted(set(instructions) | set(decision_files)),
        "governing_doc_hashes": {item: sha((repo / item).read_bytes()) for item in sorted(set(instructions) | set(decision_files))},
        "skill_folders_excluded": skill_folders, "skills_dirs": skills_dirs,
        "proposed_skills_dir": proposed, "existing_children": children, "unsupported": unsupported,
        "unowned_sources": unowned_sources, "unclassified_extensions": dict(sorted(unclassified.items())),
        "note": "Inventory facts only. Instruction and decision candidates have unknown authority until the agent reads them.",
    }


def discovery_digest(inventory: dict[str, Any]) -> dict[str, Any]:
    """The structural facts whose change makes a child stale."""
    return {
        "package_roots": [package["root"] for package in inventory["packages"]],
        "stacks": {package["root"]: package["stacks"] for package in inventory["packages"]},
        "analyzer_configs": sorted(f"{item['path']}#{item['analyzer']}" for item in inventory["analyzer_configs"]),
        "governing_docs": inventory.get("governing_doc_hashes", {}),
        "unowned_sources": {kind: entry["dirs"] for kind, entry in inventory.get("unowned_sources", {}).items()},
        "unclassified_extensions": sorted(inventory.get("unclassified_extensions", {})),
    }


def freshness(repo: Path, child: Path) -> dict[str, Any]:
    """Compare a child skill's provenance with the repository; needs nothing outside the child."""
    provenance_path = child / "provenance.json"
    if not provenance_path.is_file():
        return {"status": "error", "errors": [f"{provenance_path} missing"]}
    provenance = json.loads(provenance_path.read_text())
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
    for key in ("package_roots", "analyzer_configs", "governing_docs"):
        if key not in before:
            continue  # recorded by an older generator; compared after the next refresh
        added = sorted(set(after.get(key, [])) - set(before.get(key, [])))
        removed = sorted(set(before.get(key, [])) - set(after.get(key, [])))
        changed_docs = sorted(path for path in set(after.get(key, [])) & set(before.get(key, []))
                              if isinstance(before[key], dict) and before[key][path] != after[key][path])
        if added or removed or changed_docs:
            structure[key] = {"added": added, "removed": removed, **({"modified": changed_docs} if changed_docs else {})}
    for key in ("unowned_sources", "unclassified_extensions"):
        if key in before and before[key] != after.get(key):
            structure[key] = {"before": before[key], "after": after.get(key)}
    stacks = {root: stack for root, stack in after.get("stacks", {}).items() if before.get("stacks", {}).get(root, stack) != stack}
    if stacks:
        structure["stacks"] = stacks
    if "package_roots" in structure or "stacks" in structure:
        affected |= {"packages", "coverage"}
    if "analyzer_configs" in structure:
        affected |= {"analyzers", "coverage"}
    if "governing_docs" in structure:
        affected |= {"constraints"}
    if "unowned_sources" in structure or "unclassified_extensions" in structure:
        affected |= {"coverage"}
    _, body = read_frontmatter((child / "SKILL.md").read_text()) if (child / "SKILL.md").is_file() else ({}, "")
    recorded = provenance.get("blocks", {})
    edited = sorted(match.group(1) for match in MANAGED_RE.finditer(body)
                    if recorded.get(match.group(1)) not in (None, sha(match.group(2))))
    copied = provenance.get("copied", {}).get("files", {})
    modified_copies = sorted(name for name, digest in copied.items()
                             if not (child / name).is_file() or sha((child / name).read_bytes()) != digest)
    status = "stale" if affected or changed or structure else "fresh"
    return {
        "status": status, "affected_blocks": sorted(affected), "changed_inputs": changed,
        "missing_scope_paths": missing_scopes, "structure_changes": structure, "hand_edited_blocks": edited,
        "modified_copies": modified_copies,
        "copied_from": {key: value for key, value in provenance.get("copied", {}).items() if key != "files"},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Report whether a code smell monitor child skill is fresh.")
    parser.add_argument("--repo", default=".")
    parser.add_argument("--child", type=Path, required=True)
    args = parser.parse_args(argv)
    repo = Path(args.repo).resolve()
    child = args.child if args.child.is_absolute() else repo / args.child
    result = freshness(repo, child)
    print(json.dumps(result, indent=2, sort_keys=True))
    return {"fresh": 0, "stale": 1}.get(result["status"], 2)


if __name__ == "__main__":
    sys.exit(main())
