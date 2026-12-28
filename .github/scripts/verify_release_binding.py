#!/usr/bin/env python3
"""Refuse when the working tree or the release tag left the audited commit.

Publication jobs check out one pinned commit — the exact commit whose CI
verdict the release audit accepted — and then confirm, immediately before
building or uploading anything, that HEAD is that commit and the release tag
still points at it, both in this checkout and on origin: a tag moved after
the checkout is invisible to the local refs. A tag moved after the audit
makes every remaining job fail instead of publishing from a revision nobody
tested.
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
        timeout=30,
    )
    return result.stdout.strip() if result.returncode == 0 else None


def _remote_tag_commit(tag: str) -> str | None:
    """Resolve the tag as origin sees it now: ``ls-remote`` reports the tag
    object and, with the ``^{}`` peel pattern, the commit an annotated tag names."""
    result = subprocess.run(
        ["git", "ls-remote", "--tags", "origin", f"refs/tags/{tag}", f"refs/tags/{tag}^{{}}"],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    if result.returncode != 0:
        detail = ((result.stderr or result.stdout).strip().splitlines() or ["git ls-remote failed"])[0]
        raise OSError(detail)
    refs = {}
    for line in result.stdout.splitlines():
        sha, _, refname = line.partition("\t")
        refs[refname] = sha
    return refs.get(f"refs/tags/{tag}^{{}}") or refs.get(f"refs/tags/{tag}")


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
    try:
        remote = _remote_tag_commit(args.tag)
    except (OSError, subprocess.TimeoutExpired) as error:
        detail = " ".join(str(error).split()) or "git ls-remote failed"
        print(f"::error::could not read {args.tag} from origin ({detail}); refusing.", file=sys.stderr)
        return 1
    if remote is None:
        print(f"::error::release tag {args.tag} does not exist on origin; refusing.", file=sys.stderr)
        return 1
    if remote != args.sha:
        print(
            f"::error::remote tag {args.tag} points at {remote}, not the audited {args.sha}; refusing.",
            file=sys.stderr,
        )
        return 1
    print(f"HEAD and {args.tag} both name the audited commit {args.sha}, here and on origin.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
