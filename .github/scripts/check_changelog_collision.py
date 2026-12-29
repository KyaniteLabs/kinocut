#!/usr/bin/env python3
"""Fail when two pull requests (or local branches) edit the same CHANGELOG.md anchor.

Three parallel PRs in the 2.5.1 release window (#1027, #1028, #1029) each appended to
the same top anchor of ``CHANGELOG.md``, causing three-way merge conflicts and forced
rebases + CI reruns. This checker parses unified diffs of ``CHANGELOG.md`` against a
base ref, extracts every hunk's line span and owning ``## <release>`` / ``### <section>``
anchor, and reports collisions whenever two changes:

1. Overlap in base-file line ranges (within ``--context`` lines, default 3 — the exact
   radius where ``git merge`` / GitHub squash-merge raises a conflict), OR
2. Both insert into the same section anchor (e.g. both append at the top/bottom of
   ``## 2.5.1 / ### Fixed`` or ``## Unreleased / ### Fixed``).

Modes:
  --diff-files A.patch B.patch   Compare two local unified diff files (used by tests/local).
  --local-branches base b1 b2... Compare ``git diff base...branch -- CHANGELOG.md`` locally.
  --github-pr OWNER/REPO PR      Compare PR's CHANGELOG.md diff against all other open PRs
                                 targeting the same base branch via ``gh``.
  --forbid-on-branch             Exit 1 if the current diff touches ``CHANGELOG.md`` at all
                                 (useful during an open release-branch freeze).
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$")
H2_RE = re.compile(r"^##\s+(.+?)\s*$")
H3_RE = re.compile(r"^###\s+(.+?)\s*$")


@dataclass(frozen=True)
class ChangelogHunk:
    """One unified-diff hunk in ``CHANGELOG.md`` with its enclosing heading anchor."""

    source: str
    old_start: int
    old_count: int
    h2: str
    h3: str

    @property
    def old_end(self) -> int:
        # An insertion-only hunk (old_count == 0) anchors at old_start.
        return self.old_start + max(self.old_count, 1) - 1

    @property
    def anchor(self) -> str:
        return f"{self.h2} > {self.h3}" if self.h3 else self.h2


def _index_headings(base_lines: list[str]) -> tuple[list[str], list[str]]:
    """Map 1-indexed line number -> active (## heading, ### heading) in base CHANGELOG.md."""
    h2_at = ["<top>"] * (len(base_lines) + 2)
    h3_at = [""] * (len(base_lines) + 2)
    cur_h2 = "<top>"
    cur_h3 = ""
    for lineno, line in enumerate(base_lines, start=1):
        m2 = H2_RE.match(line)
        if m2:
            cur_h2 = m2.group(1)
            cur_h3 = ""
        else:
            m3 = H3_RE.match(line)
            if m3:
                cur_h3 = m3.group(1)
        h2_at[lineno] = cur_h2
        h3_at[lineno] = cur_h3
    h2_at[-1] = cur_h2
    h3_at[-1] = cur_h3
    return h2_at, h3_at


def extract_changelog_hunks(diff_text: str, base_changelog: str, source: str) -> list[ChangelogHunk]:
    """Parse ``CHANGELOG.md`` hunks from a unified diff (single-file or multi-file patch)."""
    base_lines = base_changelog.splitlines()
    h2_at, h3_at = _index_headings(base_lines)
    in_changelog = False
    has_file_headers = any(line.startswith(("diff --git ", "--- ", "+++ ")) for line in diff_text.splitlines())
    if not has_file_headers:
        in_changelog = True

    hunks: list[ChangelogHunk] = []
    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            in_changelog = line.endswith(" b/CHANGELOG.md") or " a/CHANGELOG.md " in line
            continue
        if line.startswith("+++ "):
            target = line[4:].strip()
            in_changelog = target in ("b/CHANGELOG.md", "CHANGELOG.md")
            continue
        if not in_changelog:
            continue
        match = HUNK_RE.match(line)
        if not match:
            continue
        old_start = int(match.group(1))
        old_count = int(match.group(2)) if match.group(2) is not None else 1
        probe = min(max(old_start, 1), len(base_lines) + 1)
        hunks.append(
            ChangelogHunk(
                source=source,
                old_start=old_start,
                old_count=old_count,
                h2=h2_at[probe],
                h3=h3_at[probe],
            )
        )
    return hunks


@dataclass(frozen=True)
class Collision:
    left: ChangelogHunk
    right: ChangelogHunk
    reason: str

    def format(self) -> str:
        return (
            f"CHANGELOG collision between {self.left.source} "
            f"(L{self.left.old_start}-{self.left.old_end}, {self.left.anchor}) and "
            f"{self.right.source} "
            f"(L{self.right.old_start}-{self.right.old_end}, {self.right.anchor}): {self.reason}"
        )


def find_collisions(
    hunks_by_source: dict[str, list[ChangelogHunk]],
    *,
    context: int = 3,
    same_anchor_fails: bool = True,
) -> list[Collision]:
    """Return every colliding pair of CHANGELOG hunks across distinct sources."""
    sources = sorted(hunks_by_source)
    collisions: list[Collision] = []
    for idx, left_name in enumerate(sources):
        for right_name in sources[idx + 1 :]:
            for left in hunks_by_source[left_name]:
                for right in hunks_by_source[right_name]:
                    lines_close = (
                        left.old_start - context <= right.old_end and right.old_start - context <= left.old_end
                    )
                    if lines_close:
                        collisions.append(
                            Collision(left, right, f"hunks overlap within {context}-line git merge context")
                        )
                    elif same_anchor_fails and left.anchor == right.anchor:
                        collisions.append(
                            Collision(left, right, f"both edit the same CHANGELOG section anchor ({left.anchor})")
                        )
    return collisions


def _git(*args: str, cwd: Path | None = None) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    return result.stdout


def _gh(*args: str) -> str:
    result = subprocess.run(
        ["gh", *args],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    return result.stdout


def check_local_branches(base_ref: str, branches: list[str], cwd: Path | None = None) -> list[Collision]:
    base_changelog = _git("show", f"{base_ref}:CHANGELOG.md", cwd=cwd)
    hunks_by_source: dict[str, list[ChangelogHunk]] = {}
    for branch in branches:
        diff = _git("diff", "-U3", f"{base_ref}...{branch}", "--", "CHANGELOG.md", cwd=cwd)
        hunks = extract_changelog_hunks(diff, base_changelog, source=branch)
        if hunks:
            hunks_by_source[branch] = hunks
    return find_collisions(hunks_by_source)


def check_github_pr(repo: str, pr_number: int, base_changelog: str) -> list[Collision]:
    me = json.loads(_gh("pr", "view", str(pr_number), "--repo", repo, "--json", "number,baseRefName,headRefName,files"))
    my_files = {entry.get("path") for entry in me.get("files") or []}
    if "CHANGELOG.md" not in my_files:
        return []
    base_branch = me["baseRefName"]
    my_diff = _gh("pr", "diff", str(pr_number), "--repo", repo)
    hunks_by_source: dict[str, list[ChangelogHunk]] = {
        f"PR #{pr_number}": extract_changelog_hunks(my_diff, base_changelog, source=f"PR #{pr_number}")
    }
    if not hunks_by_source[f"PR #{pr_number}"]:
        return []

    others = json.loads(
        _gh(
            "pr",
            "list",
            "--repo",
            repo,
            "--state",
            "open",
            "--base",
            base_branch,
            "--limit",
            "50",
            "--json",
            "number,files",
        )
    )
    for other in others:
        num = int(other["number"])
        if num == pr_number:
            continue
        other_files = {entry.get("path") for entry in other.get("files") or []}
        if "CHANGELOG.md" not in other_files:
            continue
        other_diff = _gh("pr", "diff", str(num), "--repo", repo)
        other_hunks = extract_changelog_hunks(other_diff, base_changelog, source=f"PR #{num}")
        if other_hunks:
            hunks_by_source[f"PR #{num}"] = other_hunks
    return find_collisions(hunks_by_source)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--diff-files", nargs="+", type=Path, help="Unified diff files to compare")
    mode.add_argument("--local-branches", nargs="+", help="Local branches/refs to compare against --base")
    mode.add_argument("--github-pr", nargs=2, metavar=("OWNER/REPO", "PR_NUMBER"))
    mode.add_argument(
        "--forbid-on-branch",
        action="store_true",
        help="Fail if HEAD..--base touches CHANGELOG.md (use on fix PRs during release freeze)",
    )
    parser.add_argument("--base", default="origin/master", help="Base git ref (default: origin/master)")
    parser.add_argument("--base-changelog", type=Path, help="Path to base CHANGELOG.md (for --diff-files)")
    parser.add_argument("--context", type=int, default=3)
    args = parser.parse_args(argv)

    if args.forbid_on_branch:
        changed = _git("diff", "--name-only", f"{args.base}...HEAD").splitlines()
        if "CHANGELOG.md" in changed:
            print(
                "FAIL: CHANGELOG.md is edited on a feature/fix PR during a release freeze. "
                "Drop the CHANGELOG.md hunk and record the entry once when rebuilding the release branch.",
                file=sys.stderr,
            )
            return 1
        print("OK: branch does not edit CHANGELOG.md.")
        return 0

    if args.diff_files:
        base_text = (
            args.base_changelog.read_text(encoding="utf-8")
            if args.base_changelog
            else Path("CHANGELOG.md").read_text(encoding="utf-8")
        )
        hunks_by_source = {
            path.name: extract_changelog_hunks(path.read_text(encoding="utf-8"), base_text, source=path.name)
            for path in args.diff_files
        }
        collisions = find_collisions(hunks_by_source, context=args.context)
    elif args.local_branches:
        collisions = check_local_branches(args.base, args.local_branches)
    else:
        repo, pr_str = args.github_pr
        base_text = Path("CHANGELOG.md").read_text(encoding="utf-8")
        collisions = check_github_pr(repo, int(pr_str), base_text)

    if not collisions:
        print("OK: no CHANGELOG.md anchor collisions.")
        return 0
    for collision in collisions:
        print(f"::error::{collision.format()}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
