#!/usr/bin/env python3
"""Fail closed for required-check proxy jobs wrapping skippable work jobs."""

from __future__ import annotations

import argparse
import sys


def evaluate(work_result: str, no_work: str) -> tuple[bool, str]:
    normalized_result = work_result.strip().lower()
    normalized_no_work = no_work.strip().lower()
    if normalized_result == "success":
        return True, "passed: the work job succeeded"
    if normalized_no_work == "true" and normalized_result == "skipped":
        return True, "satisfied with no work: no matching changes required this job"
    return False, f"this check cannot pass while work job outcome is {work_result!r} (no_work={no_work!r})"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-name", required=True, help="Display name of the wrapped work job")
    parser.add_argument("--work-result", required=True, help="GitHub Actions needs.<job>.result")
    parser.add_argument("--no-work", required=True, help="true when change detection requested no work")
    args = parser.parse_args(argv)
    ok, message = evaluate(args.work_result, args.no_work)
    print(f"work job: {args.work_name}  outcome: {args.work_result}  no work requested: {args.no_work}")
    if ok:
        print(message)
        return 0
    print(f"::error::{args.work_name}: {message}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
