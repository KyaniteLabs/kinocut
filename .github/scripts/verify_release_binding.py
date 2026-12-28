#!/usr/bin/env python3
"""Refuse when the working tree or the release tag left the audited commit.

Publication jobs check out one pinned commit — the exact commit whose CI
verdict the release audit accepted — and then confirm, immediately before
building or uploading anything, that HEAD is that commit and the release tag
still points at it. A tag moved after the audit makes every remaining job fail
instead of publishing from a revision nobody tested.
"""

from __future__ import annotations

import argparse
import subprocess
import sys


def _rev_parse(revision: str) -> str | None:
    result = subprocess.run(
        ["git", "rev-parse", revision],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.strip() if result.returncode == 0 else None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tag", required=True, help="the release tag being published")
    parser.add_argument("--sha", required=True, help="the exact commit the release audit verified")
    args = parser.parse_args(argv)
    head = _rev_parse("HEAD")
    if head != args.sha:
        print(
            f"::error::checked out {head or 'nothing'} is not the audited commit {args.sha}; refusing.", file=sys.stderr
        )
        return 1
    tagged = _rev_parse(f"refs/tags/{args.tag}^{{commit}}")
    if tagged is None:
        print(f"::error::release tag {args.tag} does not exist in this checkout; refusing.", file=sys.stderr)
        return 1
    if tagged != args.sha:
        print(
            f"::error::release tag {args.tag} now points at {tagged}, not the audited {args.sha}; refusing.",
            file=sys.stderr,
        )
        return 1
    print(f"HEAD and {args.tag} both name the audited commit {args.sha}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
