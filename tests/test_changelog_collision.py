"""Fail when two pull requests edit the same CHANGELOG.md anchor.

Prevents the 3-way CHANGELOG merge conflicts that hit parallel PRs (#1027, #1028, #1029)
and forced extra rebases and CI reruns during the 2.5.1 release window.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".github" / "scripts" / "check_changelog_collision.py"

BASE_CHANGELOG = """# Changelog

## 2.5.1 - 2026-12-27

### Added

- Omarchy integration.

### Changed

- Server runs on mcp 2.x.

### Fixed

- Frame-cut single-frame ranges keep every frame.
- Merge keeps audio when probe fails.
"""


def _load_guard():
    spec = importlib.util.spec_from_file_location("check_changelog_collision", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _git(cwd: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(
        [
            "git",
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "-c",
            "commit.gpgSign=false",
            *args,
        ],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def test_two_prs_appending_to_the_same_fixed_anchor_fail(tmp_path: Path) -> None:
    """Two branches both adding a bullet under `## 2.5.1 > ### Fixed` collide."""
    guard = _load_guard()
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "--initial-branch=master")
    (repo / "CHANGELOG.md").write_text(BASE_CHANGELOG, encoding="utf-8")
    _git(repo, "add", "CHANGELOG.md")
    _git(repo, "commit", "-q", "-m", "base")

    _git(repo, "checkout", "-q", "-b", "pr-framecut")
    (repo / "CHANGELOG.md").write_text(
        BASE_CHANGELOG + "- Frame-cut preroll read extends past 512 packets.\n", encoding="utf-8"
    )
    _git(repo, "commit", "-qam", "framecut changelog")

    _git(repo, "checkout", "-q", "master")
    _git(repo, "checkout", "-q", "-b", "pr-omarchy")
    (repo / "CHANGELOG.md").write_text(
        BASE_CHANGELOG + "- Omarchy sync preflights unusable data directories.\n", encoding="utf-8"
    )
    _git(repo, "commit", "-qam", "omarchy changelog")

    collisions = guard.check_local_branches("master", ["pr-framecut", "pr-omarchy"], cwd=repo)
    assert len(collisions) == 1
    rendered = collisions[0].format()
    assert "pr-framecut" in rendered and "pr-omarchy" in rendered
    assert "### Fixed" in rendered or "Fixed" in rendered


def test_two_prs_editing_disjoint_sections_far_apart_pass(tmp_path: Path) -> None:
    """Disjoint anchors separated by more than the 3-line merge context do not collide."""
    guard = _load_guard()
    padded = (
        "# Changelog\n\n## 2.5.1 - 2026-12-27\n\n### Added\n\n- Added one.\n"
        + "".join(f"- Added item {i}.\n" for i in range(6))
        + "\n### Fixed\n\n- Fixed one.\n"
    )
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "--initial-branch=master")
    (repo / "CHANGELOG.md").write_text(padded, encoding="utf-8")
    _git(repo, "add", "CHANGELOG.md")
    _git(repo, "commit", "-q", "-m", "base")

    _git(repo, "checkout", "-q", "-b", "pr-added")
    (repo / "CHANGELOG.md").write_text(
        padded.replace("- Added one.\n", "- Added one.\n- Added two.\n"), encoding="utf-8"
    )
    _git(repo, "commit", "-qam", "added entry")

    _git(repo, "checkout", "-q", "master")
    _git(repo, "checkout", "-q", "-b", "pr-fixed")
    (repo / "CHANGELOG.md").write_text(padded + "- Fixed two.\n", encoding="utf-8")
    _git(repo, "commit", "-qam", "fixed entry")

    assert guard.check_local_branches("master", ["pr-added", "pr-fixed"], cwd=repo) == []


def test_forbid_on_branch_rejects_changelog_edit(tmp_path: Path, monkeypatch) -> None:
    """During a release freeze, feature/fix PRs must not edit CHANGELOG.md."""
    guard = _load_guard()
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "--initial-branch=master")
    (repo / "CHANGELOG.md").write_text(BASE_CHANGELOG, encoding="utf-8")
    _git(repo, "add", "CHANGELOG.md")
    _git(repo, "commit", "-q", "-m", "base")

    _git(repo, "checkout", "-q", "-b", "fix/sample")
    (repo / "CHANGELOG.md").write_text(BASE_CHANGELOG + "- Sneaky edit.\n", encoding="utf-8")
    _git(repo, "commit", "-qam", "edit changelog")

    monkeypatch.chdir(repo)
    assert guard.main(["--forbid-on-branch", "--base", "master"]) == 1
