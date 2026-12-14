#!/usr/bin/env python3
"""Check, verify and (meta-skill only) install the catalog tools a child skill selected, under the child's `.tools/`.

    python3 <child>/scripts/toolchain.py status    # self-check: exit 1 when a selected tool is missing or unverified
    python3 <child>/scripts/toolchain.py verify    # run each tool on its positive and negative fixtures

Installing is the code-smell-monitor meta-skill's job: `child_skill.py install-tools` installs a child's tools once
per repository and links the child's `.tools/` to that shared install. In the meta-skill, `install --catalog`
installs and verifies every managed catalog tool against its fixtures (into `--tools-dir`, default `<skill>/.tools`),
which is how catalog entries are tested.

Nothing is installed into the repository or its dependency manifests: npm packages go to `.tools/npm`, Python
packages to the `.tools/py` virtual environment, Go binaries to `.tools/go/bin`; `system` tools must already be on
PATH. A tool counts toward review coverage only after its fixtures pass for the exact pinned version
(`.tools/state.json`). `.tools/` is ignored by version control.
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import functools
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Iterator

sys.dont_write_bytecode = True  # never leave __pycache__ inside a skill folder

SCHEMA = "csm-toolchain/1"
STATE_SCHEMA = "csm-toolstate/1"
SCRIPTS = Path(__file__).resolve().parent


def _local_detectors() -> Any:
    spec = importlib.util.spec_from_file_location("csm_local_detectors", SCRIPTS / "local_detectors.py")
    module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


CATALOG_MODE = False


def load_toolchain(child: Path) -> dict[str, Any]:
    if CATALOG_MODE:
        catalog = json.loads((child / "catalog" / "catalog.json").read_text(encoding="utf-8"))
        tools = []
        for tool in catalog["tools"]:
            entry = dict(tool)
            if entry.get("fixtures"):
                entry["fixtures"] = {kind: [f"catalog/{item}" for item in items] for kind, items in entry["fixtures"].items()}
            if entry.get("rules"):
                entry["rules"] = f"catalog/{entry['rules']}"
            tools.append(entry)
        return {"schema": SCHEMA, "catalog_version": catalog["version"], "tools": tools}
    data = json.loads((child / "toolchain.json").read_text(encoding="utf-8"))
    if data.get("schema") != SCHEMA or not isinstance(data.get("tools"), list):
        raise ValueError(f"toolchain.json must declare schema {SCHEMA} and a tools list")
    return data


def provision(tool: dict[str, Any]) -> dict[str, Any] | None:
    """The install recipe of a tool: its own (managed tools) or the provision of a builtin runner tool."""
    install = tool.get("install") or {}
    if install.get("method") in ("npm", "pip", "go", "system"):
        return install
    nested = install.get("provision")
    return nested if isinstance(nested, dict) else None


def bundled(tool: dict[str, Any]) -> bool:
    """A script shipped in the child's scripts/ folder: nothing to install, but its fixtures still run."""
    return (tool.get("install") or {}).get("method") == "bundled"


def _run(cmd: list[str], env: dict[str, str] | None = None, cwd: Path | None = None) -> dict[str, Any]:
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=cwd, timeout=1800)
        return {"cmd": cmd, "exit_code": done.returncode, "stderr": done.stderr[-2000:]}
    except FileNotFoundError as exc:
        return {"cmd": cmd, "exit_code": 127, "stderr": str(exc)}
    except subprocess.TimeoutExpired:
        return {"cmd": cmd, "exit_code": 124, "stderr": "timed out"}


_LOCAL = threading.local()  # folders this thread already holds


@contextlib.contextmanager
def hold(tools_dir: Path) -> Iterator[None]:
    """Exclusive lock on a tools folder, which worktrees share through their `.tools` link. Re-entrant in one
    process, so a caller can keep it across install and verify while each also locks on its own."""
    tools_dir.mkdir(parents=True, exist_ok=True)
    key, held = tools_dir.resolve(), _LOCAL.__dict__.setdefault("held", set())
    if key in held:
        yield
        return
    with (tools_dir / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        held.add(key)
        try:
            yield
        finally:
            held.discard(key)


def _locked(fn: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
    @functools.wraps(fn)
    def wrapper(child: Path, only: set[str] | None = None, tools_dir: Path | None = None) -> dict[str, Any]:
        tools_dir = tools_dir or child / ".tools"
        with hold(tools_dir):
            return fn(child, only, tools_dir)
    return wrapper


@_locked
def install(child: Path, only: set[str] | None, tools_dir: Path) -> dict[str, Any]:
    selected = [tool for tool in load_toolchain(child)["tools"] if (not only or tool["id"] in only) and provision(tool)]
    recipes = {tool["id"]: provision(tool) or {} for tool in selected}
    steps: list[dict[str, Any]] = []
    npm = {recipe["package"]: recipe["version"] for recipe in recipes.values() if recipe.get("method") == "npm"}
    if npm:
        folder = tools_dir / "npm"
        folder.mkdir(exist_ok=True)
        existing: dict[str, str] = {}
        if (folder / "package.json").is_file():
            existing = json.loads((folder / "package.json").read_text()).get("dependencies", {}) or {}
        manifest = {"name": "csm-tools", "private": True, "dependencies": {**existing, **npm}}
        (folder / "package.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        steps.append(_run(["npm", "install", "--no-audit", "--no-fund", "--loglevel=error"], cwd=folder))
    pip = sorted(f"{recipe['package']}=={recipe['version']}" for recipe in recipes.values() if recipe.get("method") == "pip")
    if pip:
        venv = tools_dir / "py"
        if not (venv / "bin" / "python").exists():
            steps.append(_run([sys.executable, "-m", "venv", str(venv)]))
        steps.append(_run([str(venv / "bin" / "python"), "-m", "pip", "install", "--disable-pip-version-check", "-q", *pip]))
    for recipe in recipes.values():
        if recipe.get("method") == "go":
            env = dict(os.environ, GOBIN=str(tools_dir / "go" / "bin"))
            steps.append(_run(["go", "install", f"{recipe['package']}@{recipe['version']}"], env=env))
    ld = _local_detectors()
    state = _state(tools_dir)
    for tool in selected:
        recipe = recipes[tool["id"]]
        binary = ld.tool_bin({"method": recipe.get("method"), "bin": recipe.get("bin")}, tools_dir)
        entry = state["tools"].setdefault(tool["id"], {})
        if entry.get("version") != recipe.get("version"):
            entry.update(verified=False, checks=[])
        if not tool.get("run"):
            entry.update(verified=None, checks=[])  # provisioned for a built-in runner suite; nothing to run here
        entry.update(version=recipe.get("version"), installed=binary is not None, bin=binary)
    _save_state(tools_dir, state)
    return {"steps": steps, "tools": {tool["id"]: state["tools"][tool["id"]] for tool in selected}}


def _state(tools_dir: Path) -> dict[str, Any]:
    state = _local_detectors().load_state(tools_dir)
    if state.get("schema") != STATE_SCHEMA:
        state = {"schema": STATE_SCHEMA, "tools": {}}
    state.setdefault("tools", {})
    return state


def _save_state(tools_dir: Path, state: dict[str, Any]) -> None:
    tools_dir.mkdir(exist_ok=True)
    state["updated"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    partial = tools_dir / f"state.json.{os.getpid()}"
    partial.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(partial, tools_dir / "state.json")  # readers such as `status` never see a half-written file


def detector_for(tool: dict[str, Any]) -> dict[str, Any]:
    recipe = provision(tool) or {}
    return {"id": tool["id"], "command": tool["run"], "format": tool.get("output", "csm"),
            "categories": tool["areas"], "options": tool.get("options") or {}, "rules": tool.get("rules"),
            "timeout": tool.get("timeout", 300),
            "tool": {"id": tool["id"], "method": recipe.get("method") or (tool.get("install") or {}).get("method"),
                     "bin": recipe.get("bin"), "version": recipe.get("version")}}


@_locked
def verify(child: Path, only: set[str] | None, tools_dir: Path) -> dict[str, Any]:
    """Run each runnable tool on its fixtures: positive must give findings, negative must be clean."""
    ld = _local_detectors()
    state = _state(tools_dir)
    errors: list[str] = []
    for tool in load_toolchain(child)["tools"]:
        if (only and tool["id"] not in only) or not tool.get("run") or not (provision(tool) or bundled(tool)):
            continue
        fixtures = tool.get("fixtures") or {}
        checks: list[dict[str, Any]] = []
        detector = detector_for(tool)
        for kind in ("positive", "negative"):
            for fixture in fixtures.get(kind, []):
                path = (child / fixture).resolve()
                if not path.exists():
                    checks.append({"fixture": fixture, "kind": kind, "ok": False, "status": "missing"})
                    continue
                root = path if path.is_dir() else path.parent
                with tempfile.TemporaryDirectory() as folder:
                    item = ld.run_one(detector, root, ld.fixture_files(path), child / "detectors", Path(folder) / "out.json",
                                      tools_dir=tools_dir, require_verified=False)
                expected = "findings" if kind == "positive" else "clean"
                checks.append({"fixture": fixture, "kind": kind, "status": item["status"], "expected": expected,
                               "ok": item["status"] == expected, "stderr": item["stderr"].strip()[:300]})
        ok = bool(checks) and all(check["ok"] for check in checks) and bool(fixtures.get("positive")) and bool(fixtures.get("negative"))
        entry = state["tools"].setdefault(tool["id"], {})
        entry.update(version=(provision(tool) or {}).get("version"), verified=ok, checks=checks)
        if not ok:
            errors += [f"{tool['id']}: {check['kind']} fixture {check['fixture']} gave {check['status']}"
                       + (f" ({check.get('stderr')})" if check.get("stderr") else "") for check in checks if not check["ok"]] \
                or [f"{tool['id']}: positive and negative fixtures required"]
    _save_state(tools_dir, state)
    return {"valid": not errors, "errors": errors, "tools": state["tools"]}


def status(child: Path, tools_dir: Path | None = None) -> dict[str, Any]:
    ld = _local_detectors()
    tools_dir = tools_dir or child / ".tools"
    state = _state(tools_dir)
    rows = []
    for tool in load_toolchain(child)["tools"]:
        recipe = provision(tool)
        entry = state["tools"].get(tool["id"], {})
        installed = bool(recipe) and ld.tool_bin({"method": recipe.get("method"), "bin": recipe.get("bin")}, tools_dir) is not None
        rows.append({"id": tool["id"], "method": (tool.get("install") or {}).get("method"), "version": (recipe or {}).get("version"),
                     "installed": installed if recipe else (True if bundled(tool) else None),
                     "verified": (bool(entry.get("verified")) and entry.get("version") == (recipe or {}).get("version"))
                     if (recipe or bundled(tool)) and tool.get("run") else None})
    return {"tools": rows}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", choices=["install", "verify", "status"])
    parser.add_argument("--child", type=Path, default=SCRIPTS.parent, help="child skill folder (default: this script's skill)")
    parser.add_argument("--only", nargs="*", help="limit to these tool ids")
    parser.add_argument("--no-verify", action="store_true", help="install without running fixtures")
    parser.add_argument("--catalog", action="store_true", help="meta-skill only: every managed tool in catalog/catalog.json")
    parser.add_argument("--tools-dir", type=Path, help="install folder (default: <child>/.tools)")
    args = parser.parse_args(argv)
    global CATALOG_MODE
    CATALOG_MODE = args.catalog
    child = args.child.resolve()
    tools_dir = args.tools_dir.resolve() if args.tools_dir else None
    only = set(args.only) if args.only else None
    if args.command == "install" and not args.catalog:
        print(json.dumps({"valid": False, "errors": [
            "child tools are installed by the code-smell-monitor skill: "
            "python3 <code-smell-monitor>/scripts/child_skill.py install-tools --repo . --child <child>"]}, indent=2))
        return 2
    try:
        if args.command == "install":
            report: dict[str, Any] = install(child, only, tools_dir)
            if any(step["exit_code"] != 0 for step in report["steps"]):
                print(json.dumps(report, indent=2))
                return 1
            if not args.no_verify:
                report["verify"] = verify(child, only, tools_dir)
                print(json.dumps(report, indent=2))
                return 0 if report["verify"]["valid"] else 1
        elif args.command == "verify":
            report = verify(child, only, tools_dir)
            print(json.dumps(report, indent=2))
            return 0 if report["valid"] else 1
        else:
            report = status(child, tools_dir)
            print(json.dumps(report, indent=2))
            return 1 if any(row["installed"] is False or row["verified"] is False for row in report["tools"]) else 0
        print(json.dumps(report, indent=2))
        return 0
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"valid": False, "errors": [str(exc)]}, indent=2))
        return 2


if __name__ == "__main__":
    sys.exit(main())
