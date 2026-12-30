# Tests scripts/sync_skills.py for safe, configurable, idempotent multi-target skill sync.

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
SYNCER = REPOSITORY_ROOT / "scripts" / "sync_skills.py"


def write_skill(skills_root: Path, name: str) -> Path:
    skill_dir = skills_root / name
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: test skill\n---\n",
        encoding="utf-8",
    )
    return skill_dir


def run_syncer(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SYNCER), *args],
        check=False,
        capture_output=True,
        text=True,
    )


def test_links_direct_skills_and_ignores_nested_non_skills(tmp_path: Path) -> None:
    source_root = tmp_path / "source"
    destination = tmp_path / "runtime"
    alpha = write_skill(source_root / "skills", "alpha")
    beta = write_skill(source_root / "skills", "beta")
    nested = alpha / "references" / "nested"
    nested.mkdir(parents=True)
    (nested / "SKILL.md").write_text("nested", encoding="utf-8")
    (source_root / "skills" / "not-a-skill.txt").write_text("ignore", encoding="utf-8")

    result = run_syncer(str(destination), str(source_root))

    assert result.returncode == 0, result.stderr
    assert (destination / "alpha").is_symlink()
    assert (destination / "alpha").resolve() == alpha.resolve()
    assert (destination / "beta").is_symlink()
    assert (destination / "beta").resolve() == beta.resolve()
    assert not (destination / "nested").exists()
    assert not (destination / "not-a-skill.txt").exists()


def test_linker_is_idempotent_for_existing_correct_links(tmp_path: Path) -> None:
    source_root = tmp_path / "source"
    destination = tmp_path / "runtime"
    skill = write_skill(source_root / "skills", "alpha")
    target_before = (skill / "SKILL.md").read_bytes()
    target_stat_before = (skill / "SKILL.md").stat()

    first = run_syncer(str(destination), str(source_root))
    before = (destination / "alpha").lstat() if (destination / "alpha").is_symlink() else None
    second = run_syncer(str(destination), str(source_root))
    after = (destination / "alpha").lstat() if (destination / "alpha").is_symlink() else None

    assert first.returncode == 0, first.stderr
    assert second.returncode == 0, second.stderr
    assert before is not None
    assert after is not None
    assert after.st_ino == before.st_ino
    assert (destination / "alpha").resolve() == skill.resolve()
    assert (skill / "SKILL.md").read_bytes() == target_before
    assert (skill / "SKILL.md").stat().st_mtime_ns == target_stat_before.st_mtime_ns


def test_linker_refuses_to_overwrite_real_path(tmp_path: Path) -> None:
    source_root = tmp_path / "source"
    destination = tmp_path / "runtime"
    write_skill(source_root / "skills", "alpha")
    existing = destination / "alpha"
    existing.mkdir(parents=True)
    marker = existing / "keep.txt"
    marker.write_text("preserve", encoding="utf-8")

    result = run_syncer(str(destination), str(source_root))

    assert result.returncode != 0
    assert "conflict" in result.stderr.lower()
    assert existing.is_dir()
    assert marker.read_text(encoding="utf-8") == "preserve"


def test_linker_refuses_different_existing_symlink(tmp_path: Path) -> None:
    source_root = tmp_path / "source"
    destination = tmp_path / "runtime"
    write_skill(source_root / "skills", "alpha")
    other = tmp_path / "other"
    other.mkdir()
    existing = destination / "alpha"
    destination.mkdir()
    existing.symlink_to(other, target_is_directory=True)

    result = run_syncer(str(destination), str(source_root))

    assert result.returncode != 0
    assert "conflict" in result.stderr.lower()
    assert existing.is_symlink()
    assert existing.resolve() == other.resolve()


def test_linker_rejects_source_and_destination_collision(tmp_path: Path) -> None:
    source_root = tmp_path / "source"
    skill = write_skill(source_root / "skills", "alpha")

    def snapshot(root: Path) -> dict[str, tuple[str, bytes | str]]:
        result: dict[str, tuple[str, bytes | str]] = {}
        for path in root.rglob("*"):
            relative = path.relative_to(root).as_posix()
            if path.is_symlink():
                result[relative] = ("symlink", path.readlink().as_posix())
            elif path.is_file():
                result[relative] = ("file", path.read_bytes())
            elif path.is_dir():
                result[relative] = ("dir", b"")
        return result

    before = snapshot(source_root)
    result = run_syncer(str(source_root / "skills"), str(source_root))
    after = snapshot(source_root)

    assert result.returncode != 0
    assert "collision" in result.stderr.lower()
    assert after == before
    assert skill.exists()


def test_hub_and_targets_prune_and_skip_conflicts(tmp_path: Path) -> None:
    src = tmp_path / "repo" / "skills"
    hub = tmp_path / "hub"
    target_a = tmp_path / "claude"
    target_b = tmp_path / "gemini"

    alpha = write_skill(src, "alpha")
    extra = write_skill(hub, "extra")
    target_a.mkdir(parents=True)
    target_b.mkdir(parents=True)

    # Broken symlinks to prune
    (hub / "stale-hub").symlink_to(tmp_path / "missing-hub")
    (target_a / "stale-target").symlink_to(tmp_path / "missing-target")

    # Conflicting real directory in target_a for extra
    (target_a / "extra").mkdir()
    (target_a / "extra" / "keep.txt").write_text("keep", encoding="utf-8")

    # Dry-run should preview without modifying
    dry = run_syncer(
        "--source", str(src),
        "--hub", str(hub),
        "--target", str(target_a),
        "--target", str(target_b),
        "--prune",
        "--skip-conflicts",
        "--dry-run",
    )
    assert dry.returncode == 0, dry.stderr
    assert not (hub / "alpha").exists()
    assert (hub / "stale-hub").is_symlink()

    # Real run
    res = run_syncer(
        "--source", str(src),
        "--hub", str(hub),
        "--target", str(target_a),
        "--target", str(target_b),
        "--prune",
        "--skip-conflicts",
    )
    assert res.returncode == 0, res.stderr
    assert "warning: conflict at" in res.stderr
    assert not (hub / "stale-hub").is_symlink()
    assert not (target_a / "stale-target").is_symlink()
    assert (hub / "alpha").resolve() == alpha.resolve()
    assert (target_a / "alpha").resolve() == alpha.resolve()
    assert (target_b / "alpha").resolve() == alpha.resolve()
    assert (target_b / "extra").resolve() == extra.resolve()
    assert (target_a / "extra").is_dir() and not (target_a / "extra").is_symlink()


def test_git_hooks_activate_only_on_main_branch(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-b", "main", str(repo)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)

    src = repo / "skills"
    alpha = write_skill(src, "alpha")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, capture_output=True)

    hub = tmp_path / "hub"
    target = tmp_path / "target"

    res = run_syncer(
        "--repo-root", str(repo),
        "--source", str(src),
        "--hub", str(hub),
        "--target", str(target),
        "--prune",
        "--skip-conflicts",
        "--install-git-hooks",
    )
    assert res.returncode == 0, res.stderr

    # Commit on a feature branch should NOT activate sync
    subprocess.run(["git", "-C", str(repo), "checkout", "-b", "feat/wip"], check=True, capture_output=True)
    write_skill(src, "wip-skill")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "wip"], check=True, capture_output=True)
    assert not (hub / "wip-skill").exists()

    # Switching back to main triggers post-checkout sync of main's skills only
    subprocess.run(["git", "-C", str(repo), "checkout", "main"], check=True, capture_output=True)
    assert (hub / "alpha").resolve() == alpha.resolve()
    assert (target / "alpha").resolve() == alpha.resolve()
    assert not (hub / "wip-skill").exists()

    # Merging feat/wip into main triggers post-merge sync
    subprocess.run(["git", "-C", str(repo), "merge", "--no-ff", "feat/wip", "-m", "merge wip"], check=True, capture_output=True)
    assert (hub / "wip-skill").exists()
    assert (target / "wip-skill").exists()


def test_hub_symlink_resolving_to_target_real_dir_is_not_conflict(tmp_path: Path) -> None:
    src = tmp_path / "repo" / "skills"
    hub = tmp_path / "hub"
    target = tmp_path / "codex"

    alpha = write_skill(src, "alpha")
    local = write_skill(target, "local-skill")
    hub.mkdir(parents=True)
    (hub / "local-skill").symlink_to(local, target_is_directory=True)

    res = run_syncer("--source", str(src), "--hub", str(hub), "--target", str(target))

    assert res.returncode == 0, res.stderr
    assert res.stderr == ""
    assert (target / "alpha").resolve() == alpha.resolve()
    assert local.is_dir() and not local.is_symlink()
