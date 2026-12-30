#!/usr/bin/env python3
"""Synchronize direct skill directories across a hub and agent runtimes."""

from __future__ import annotations

import argparse
import os
import shlex
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
HOOK_MARKER = "# managed-by: agentic-development-skills/scripts/sync_skills.py"
MANAGED_HOOKS = ("post-merge", "post-commit", "post-rewrite", "post-checkout")


def is_skill_dir(path: Path) -> bool:
    if path.name.startswith("."):
        return False
    return path.is_dir() and (path / "SKILL.md").is_file()


def discover_skills(skills_root: Path) -> list[Path]:
    if not skills_root.is_dir():
        raise ValueError(f"source is not a directory: {skills_root}")
    return sorted(
        (entry for entry in skills_root.iterdir() if is_skill_dir(entry)),
        key=lambda p: p.name,
    )


def resolve_destination(destination: Path) -> Path:
    if destination.exists() or destination.is_symlink():
        return destination.resolve()
    parent = destination.parent
    if not parent.exists():
        return Path(os.path.abspath(destination))
    return parent.resolve() / destination.name


def check_collision(source_root: Path, destination: Path) -> None:
    source_abs = source_root.resolve()
    dest_abs = resolve_destination(destination)
    if dest_abs == source_abs or source_abs in dest_abs.parents:
        raise ValueError(f"source/destination collision: {destination}")


def validate_destination_kind(destination: Path) -> None:
    if destination.is_symlink() or (destination.exists() and not destination.is_dir()):
        raise ValueError(f"destination is not a directory: {destination}")


def prune_broken_symlinks(directory: Path, dry_run: bool = False) -> list[Path]:
    removed: list[Path] = []
    if not directory.is_dir():
        return removed
    for entry in sorted(directory.iterdir(), key=lambda p: p.name):
        if entry.is_symlink() and not entry.exists():
            if not dry_run:
                entry.unlink()
            removed.append(entry)
    return removed


def link_stage(
    sources: list[Path],
    destination: Path,
    *,
    prune: bool = False,
    skip_conflicts: bool = False,
    dry_run: bool = False,
    virtual_skills: list[Path] | None = None,
) -> tuple[list[tuple[Path, Path]], list[Path], list[str]]:
    validate_destination_kind(destination)
    for src in sources:
        check_collision(src, destination)

    skill_entries: dict[str, Path] = {}
    conflicts: list[str] = []

    for src in sources:
        if not src.exists() and dry_run and virtual_skills is not None:
            continue
        for skill_dir in discover_skills(src):
            existing_src = skill_entries.get(skill_dir.name)
            if existing_src is not None and existing_src.resolve() != skill_dir.resolve():
                msg = f"conflict between sources for {skill_dir.name}: {existing_src} vs {skill_dir}"
                if not skip_conflicts:
                    raise ValueError(msg)
                conflicts.append(msg)
                continue
            skill_entries[skill_dir.name] = skill_dir

    for vskill in virtual_skills or ():
        skill_entries.setdefault(vskill.name, vskill)

    pruned: list[Path] = []
    if prune and destination.exists():
        pruned = prune_broken_symlinks(destination, dry_run=dry_run)

    to_link: list[tuple[Path, Path]] = []
    for name in sorted(skill_entries):
        skill_dir = skill_entries[name]
        link_path = destination / name
        if link_path.is_symlink():
            if link_path.exists() and link_path.resolve() == skill_dir.resolve():
                continue
            if dry_run and prune and not link_path.exists():
                to_link.append((link_path, skill_dir))
                continue
            msg = f"conflict at {link_path}"
            if not skip_conflicts:
                raise ValueError(msg)
            conflicts.append(msg)
            continue
        if link_path.exists():
            if link_path.resolve() == skill_dir.resolve():
                continue
            msg = f"conflict at {link_path}"
            if not skip_conflicts:
                raise ValueError(msg)
            conflicts.append(msg)
            continue
        to_link.append((link_path, skill_dir))

    if not dry_run:
        destination.mkdir(parents=True, exist_ok=True)
        for link_path, skill_dir in to_link:
            link_path.symlink_to(skill_dir, target_is_directory=True)

    return to_link, pruned, conflicts


def render_git_hook(
    hook_name: str,
    repo_root: Path,
    sync_script: Path,
    sync_args: list[str],
) -> str:
    quoted_cmd = " ".join(
        shlex.quote(part) for part in [sys.executable, str(sync_script), *sync_args]
    )
    checkout_guard = ""
    if hook_name == "post-checkout":
        checkout_guard = '[ "${3:-0}" = "1" ] || exit 0\n'
    return (
        "#!/bin/sh\n"
        f"{HOOK_MARKER}\n"
        "set -eu\n"
        f"{checkout_guard}"
        f"repo={shlex.quote(str(repo_root.resolve()))}\n"
        'top=$(git rev-parse --show-toplevel 2>/dev/null || true)\n'
        'branch=$(git symbolic-ref --quiet --short HEAD 2>/dev/null || true)\n'
        '[ "$top" = "$repo" ] && [ "$branch" = "main" ] || exit 0\n'
        f"exec {quoted_cmd}\n"
    )


def install_git_hooks(
    repo_root: Path,
    sources: list[Path],
    hub: Path | None,
    targets: list[Path],
    *,
    prune: bool,
    skip_conflicts: bool,
    dry_run: bool,
) -> list[Path]:
    git_dir = repo_root / ".git"
    if not git_dir.is_dir():
        raise ValueError(f"not a primary git repository checkout: {repo_root}")
    hooks_dir = git_dir / "hooks"
    sync_script = Path(__file__).resolve()

    sync_args: list[str] = []
    for src in sources:
        sync_args.extend(["--source", str(src)])
    if hub is not None:
        sync_args.extend(["--hub", str(hub)])
    for target in targets:
        sync_args.extend(["--target", str(target)])
    if prune:
        sync_args.append("--prune")
    if skip_conflicts:
        sync_args.append("--skip-conflicts")

    written: list[Path] = []
    for hook_name in MANAGED_HOOKS:
        hook_path = hooks_dir / hook_name
        if hook_path.exists() or hook_path.is_symlink():
            existing_text = hook_path.read_text(encoding="utf-8") if hook_path.is_file() else ""
            if HOOK_MARKER not in existing_text:
                raise ValueError(f"refusing to overwrite unmanaged hook: {hook_path}")
        content = render_git_hook(hook_name, repo_root, sync_script, sync_args)
        if not dry_run:
            hooks_dir.mkdir(parents=True, exist_ok=True)
            hook_path.write_text(content, encoding="utf-8")
            hook_path.chmod(0o755)
        written.append(hook_path)
    return written


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Synchronize direct skill directories across a hub and agent runtime targets."
    )
    parser.add_argument(
        "legacy_args",
        nargs="*",
        help="Optional positional compatibility form: DESTINATION [SOURCE_ROOT]",
    )
    parser.add_argument(
        "--source",
        action="append",
        dest="sources",
        type=Path,
        help="Skills source directory containing <skill>/SKILL.md (repeatable; defaults to <repo>/skills).",
    )
    parser.add_argument(
        "--hub",
        type=Path,
        help="Canonical hub skills directory (e.g. ~/.agents/skills).",
    )
    parser.add_argument(
        "--target",
        action="append",
        dest="targets",
        type=Path,
        help="Runtime destination skills directory (repeatable, e.g. ~/.claude/skills).",
    )
    parser.add_argument(
        "--prune",
        action="store_true",
        help="Remove broken symlinks in hub and target directories before linking.",
    )
    parser.add_argument(
        "--skip-conflicts",
        action="store_true",
        help="Warn and continue past conflicting destinations instead of aborting.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print planned actions without modifying the filesystem.",
    )
    parser.add_argument(
        "--install-git-hooks",
        action="store_true",
        help="Install main-branch-only git hooks in <repo>/.git/hooks/.",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=REPO_ROOT,
        help=argparse.SUPPRESS,
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.legacy_args:
        if args.sources or args.hub or args.targets or args.install_git_hooks:
            parser.error("positional DESTINATION [SOURCE_ROOT] cannot be combined with flag options")
        if len(args.legacy_args) > 2:
            parser.error("usage: sync_skills.py DESTINATION [SOURCE_ROOT]")
        destination = Path(args.legacy_args[0]).expanduser()
        source_root = (
            Path(args.legacy_args[1]).expanduser()
            if len(args.legacy_args) == 2
            else args.repo_root
        )
        if not source_root.is_dir():
            print(f"source root is not a directory: {source_root}", file=sys.stderr)
            return 1
        skills_root = source_root / "skills"
        if not skills_root.is_dir():
            print(f"skills directory is not a directory: {skills_root}", file=sys.stderr)
            return 1
        try:
            check_collision(source_root, destination)
            linked, pruned, conflicts = link_stage(
                [skills_root],
                destination,
                prune=args.prune,
                skip_conflicts=args.skip_conflicts,
                dry_run=args.dry_run,
            )
        except ValueError as err:
            print(str(err), file=sys.stderr)
            return 1
        for msg in conflicts:
            print(f"warning: {msg}", file=sys.stderr)
        return 0

    if args.hub is None and not args.targets:
        parser.error("provide DESTINATION [SOURCE_ROOT] or at least one of --hub / --target")

    sources = [p.expanduser() for p in args.sources] if args.sources else [args.repo_root / "skills"]
    hub = args.hub.expanduser() if args.hub else None
    targets = [p.expanduser() for p in args.targets] if args.targets else []

    try:
        for src in sources:
            if not src.is_dir():
                raise ValueError(f"source is not a directory: {src}")

        total_linked: list[tuple[Path, Path]] = []
        total_pruned: list[Path] = []
        total_conflicts: list[str] = []
        virtual_hub_skills: list[Path] = []

        if hub is not None:
            linked, pruned, conflicts = link_stage(
                sources,
                hub,
                prune=args.prune,
                skip_conflicts=args.skip_conflicts,
                dry_run=args.dry_run,
            )
            total_linked.extend(linked)
            total_pruned.extend(pruned)
            total_conflicts.extend(conflicts)
            if args.dry_run:
                virtual_hub_skills = [link_path for link_path, _ in linked]
            downstream_sources = [hub]
        else:
            downstream_sources = sources

        for target in targets:
            linked, pruned, conflicts = link_stage(
                downstream_sources,
                target,
                prune=args.prune,
                skip_conflicts=args.skip_conflicts,
                dry_run=args.dry_run,
                virtual_skills=virtual_hub_skills if args.dry_run else None,
            )
            total_linked.extend(linked)
            total_pruned.extend(pruned)
            total_conflicts.extend(conflicts)

        hooks_written: list[Path] = []
        if args.install_git_hooks:
            hooks_written = install_git_hooks(
                args.repo_root.expanduser(),
                sources,
                hub,
                targets,
                prune=args.prune,
                skip_conflicts=args.skip_conflicts,
                dry_run=args.dry_run,
            )
    except ValueError as err:
        print(str(err), file=sys.stderr)
        return 1

    prefix = "[dry-run] " if args.dry_run else ""
    for path in total_pruned:
        print(f"{prefix}pruned: {path}")
    for link_path, skill_dir in total_linked:
        print(f"{prefix}linked: {link_path} -> {skill_dir}")
    for hook_path in hooks_written:
        print(f"{prefix}hook: {hook_path}")
    for msg in total_conflicts:
        print(f"{prefix}warning: {msg}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
