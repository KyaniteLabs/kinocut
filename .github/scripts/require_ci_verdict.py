#!/usr/bin/env python3
"""Refuse to publish a commit whose CI has not passed.

Lists the workflow runs recorded for one exact commit and requires the newest
run of every named workflow to have concluded ``success``. A newest run that is
queued or in progress means no verdict exists yet and fails this check, as do
cancelled, failed, ambiguous or missing runs, so a release can never be built
from a commit nobody tested or from a commit still being tested.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

Fetch = Callable[[str], Any]


def _fetch_with(api_url: str, token: str) -> Fetch:
    if not api_url.startswith("https://"):
        raise ValueError(f"refusing non-HTTPS API URL {api_url!r}")

    def fetch(path: str) -> Any:
        request = urllib.request.Request(  # noqa: S310 - HTTPS enforced above
            api_url.rstrip("/") + path,
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {token}",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        with urllib.request.urlopen(request, timeout=20) as response:  # noqa: S310 - HTTPS enforced above
            return json.load(response)

    return fetch


def _newest(runs: list[dict[str, Any]]) -> dict[str, Any]:
    return max(runs, key=lambda run: (run.get("run_number", 0), run.get("run_attempt", 0), run.get("id", 0)))


def verdict(fetch: Fetch, repository: str, sha: str, workflow: str) -> tuple[bool, str]:
    """Return whether the newest run of ``workflow`` on exactly ``sha`` concluded ``success``."""

    query = urllib.parse.urlencode({"head_sha": sha, "per_page": 100})
    data = fetch(f"/repos/{repository}/actions/workflows/{urllib.parse.quote(workflow)}/runs?{query}")
    runs = [
        run
        for run in (data.get("workflow_runs", []) if isinstance(data, dict) else [])
        if isinstance(run, dict) and run.get("head_sha") == sha
    ]
    if not runs:
        return False, f"no {workflow} run is recorded for {sha}"
    newest = _newest(runs)
    status = newest.get("status")
    if status != "completed":
        # A newer run still waiting or running supersedes an older pass: its
        # conclusion is not known yet, so there is no verdict to publish on.
        return False, f"the newest {workflow} run for {sha} ({newest.get('id')}) is still {status}"
    conclusion = newest.get("conclusion")
    if conclusion != "success":
        return False, f"the newest {workflow} run for {sha} ({newest.get('id')}) concluded {conclusion}"
    return True, f"{workflow} run {newest.get('id')} passed on {sha}"


def main(argv: list[str] | None = None, fetch: Fetch | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repository", required=True)
    parser.add_argument("--sha", required=True, help="the exact commit about to be published")
    parser.add_argument("--workflow", required=True, action="append", help="workflow file name; repeat per workflow")
    args = parser.parse_args(argv)
    if fetch is None:
        fetch = _fetch_with(os.environ.get("GITHUB_API_URL", "https://api.github.com"), os.environ["GITHUB_TOKEN"])
    failures: list[str] = []
    for workflow in args.workflow:
        try:
            passed, reason = verdict(fetch, args.repository, args.sha, workflow)
        except Exception as error:  # any doubt refuses to publish
            passed, reason = (
                False,
                f"could not read the {workflow} runs for {args.sha} ({type(error).__name__}: {error})",
            )
        print(("Passed: " if passed else "Refused: ") + reason, file=sys.stderr)
        if not passed:
            failures.append(reason)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
