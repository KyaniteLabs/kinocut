#!/usr/bin/env python3
"""Fail a test lane that did not run the tests it claims to run.

Reads a pytest JUnit file and requires at least ``--min-executed`` tests to have passed
and at most ``--max-skipped`` to have been skipped. A platform that silently stops
running a whole class of tests (a capability probe that turns false, a fixture that
fails to build) can then no longer report success: the numbers are a budget, and
going outside it fails the lane until someone changes the budget on purpose.
"""

from __future__ import annotations

import argparse
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def verdict(path: Path, min_executed: int, max_skipped: int) -> tuple[bool, list[str]]:
    """Return ``(passed, problems)`` for one JUnit file against one budget."""
    if not path.is_file():
        return False, [f"{path} does not exist: pytest wrote no report"]
    suites = ET.parse(path).getroot()  # noqa: S314 - pytest wrote this private runner file
    counts = {"tests": 0, "skipped": 0, "failures": 0, "errors": 0}
    for suite in suites.iter("testsuite"):
        for key in counts:
            counts[key] += int(suite.get(key, 0))
    executed = counts["tests"] - counts["skipped"]
    problems = []
    if counts["failures"] or counts["errors"]:
        problems.append(f"{counts['failures']} failures and {counts['errors']} errors")
    if executed < min_executed:
        problems.append(f"{executed} tests executed, fewer than the {min_executed} this lane must run")
    if counts["skipped"] > max_skipped:
        problems.append(f"{counts['skipped']} tests skipped, more than the {max_skipped} this lane may skip")
    return not problems, problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("junit", type=Path)
    parser.add_argument("--min-executed", type=int, required=True)
    parser.add_argument("--max-skipped", type=int, required=True)
    args = parser.parse_args(argv)
    passed, problems = verdict(args.junit, args.min_executed, args.max_skipped)
    if passed:
        print(f"Lane ran its tests: at least {args.min_executed} executed, at most {args.max_skipped} skipped.")
        return 0
    for problem in problems:
        print(f"::error::Lane budget not met: {problem}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
