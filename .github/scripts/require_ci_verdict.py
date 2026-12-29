#!/usr/bin/env python3
"""Refuse to publish a commit whose CI has not passed with real execution.

Lists the workflow runs recorded for one exact commit and requires the newest
run of every named workflow to have concluded ``success``. For ``ci.yml``, this
also verifies that the real execution jobs (``Test shard 1/2 (Python 3.14)``,
``Test shard 2/2 (Python 3.14)``, ``Version drift``, ``Lint``, and
``Package surface``) completed ``success`` rather than skipping or echoing
green. If a push run skipped shards because its tree matched a merged pull
request head, this traces back to that PR head's newest ``pull_request`` run
with the same tree SHA and verifies those jobs succeeded there.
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

REQUIRED_CI_JOBS = (
    "Test shard 1/2 (Python 3.14)",
    "Test shard 2/2 (Python 3.14)",
    "Version drift",
    "Lint",
    "Package surface",
)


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


def _missing_real_jobs(fetch: Fetch, repository: str, run_id: Any) -> list[str]:
    if not isinstance(run_id, int):
        return [f"run has no integer id ({run_id!r})"]
    payload = fetch(f"/repos/{repository}/actions/runs/{run_id}/jobs?per_page=100")
    jobs = payload.get("jobs", []) if isinstance(payload, dict) else []
    by_name: dict[str, dict[str, Any]] = {}
    for job in jobs:
        if isinstance(job, dict) and isinstance(job.get("name"), str):
            by_name[job["name"]] = job
    missing: list[str] = []
    for name in REQUIRED_CI_JOBS:
        job = by_name.get(name)
        if not job:
            missing.append(f"{name} missing")
        elif job.get("status") != "completed" or job.get("conclusion") != "success":
            missing.append(f"{name} is {job.get('status')}/{job.get('conclusion')}")
    return missing


def _tree_sha(fetch: Fetch, repository: str, sha: str) -> str | None:
    commit = fetch(f"/repos/{repository}/git/commits/{sha}")
    tree = commit.get("tree") if isinstance(commit, dict) else None
    return tree.get("sha") if isinstance(tree, dict) else None


def _trace_owning_pr_ci(fetch: Fetch, repository: str, sha: str, workflow: str) -> tuple[bool, str]:
    pulls = fetch(f"/repos/{repository}/commits/{sha}/pulls")
    merged = [
        pull
        for pull in (pulls if isinstance(pulls, list) else [])
        if isinstance(pull, dict)
        and pull.get("merged_at")
        and pull.get("merge_commit_sha") == sha
        and isinstance(pull.get("base"), dict)
        and pull["base"].get("ref") == "master"
    ]
    if len(merged) != 1:
        return False, f"skipped ci.yml jobs on {sha} cannot be traced ({len(merged)} owning merged PRs)"
    head = merged[0].get("head", {}).get("sha") if isinstance(merged[0].get("head"), dict) else None
    if not isinstance(head, str) or len(head) != 40:
        return False, f"owning PR #{merged[0].get('number')} has no head SHA"
    if not _tree_sha(fetch, repository, sha) or _tree_sha(fetch, repository, sha) != _tree_sha(fetch, repository, head):
        return False, f"tree of {sha} differs from owning PR #{merged[0].get('number')} head {head}"
    query = urllib.parse.urlencode({"head_sha": head, "event": "pull_request", "per_page": 100})
    data = fetch(f"/repos/{repository}/actions/workflows/{urllib.parse.quote(workflow)}/runs?{query}")
    runs = [
        run
        for run in (data.get("workflow_runs", []) if isinstance(data, dict) else [])
        if isinstance(run, dict) and run.get("head_sha") == head and run.get("event") == "pull_request"
    ]
    if not runs:
        return False, f"no pull_request {workflow} run recorded for owning PR head {head}"
    pr_run = _newest(runs)
    if pr_run.get("status") != "completed" or pr_run.get("conclusion") != "success":
        return (
            False,
            f"owning PR {workflow} run {pr_run.get('id')} is {pr_run.get('status')}/{pr_run.get('conclusion')}",
        )
    missing = _missing_real_jobs(fetch, repository, pr_run.get("id"))
    if missing:
        return False, f"owning PR {workflow} run {pr_run.get('id')} skipped required jobs: {', '.join(missing)}"
    return True, f"{workflow} traced to PR #{merged[0].get('number')} run {pr_run.get('id')} (all required jobs passed)"


def verdict(fetch: Fetch, repository: str, sha: str, workflow: str) -> tuple[bool, str]:
    """Return whether the newest run of ``workflow`` on exactly ``sha`` concluded ``success`` with real execution."""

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
        return False, f"the newest {workflow} run for {sha} ({newest.get('id')}) is still {status}"
    conclusion = newest.get("conclusion")
    if conclusion != "success":
        return False, f"the newest {workflow} run for {sha} ({newest.get('id')}) concluded {conclusion}"
    if workflow == "ci.yml":
        missing = _missing_real_jobs(fetch, repository, newest.get("id"))
        if missing:
            traced_ok, traced_reason = _trace_owning_pr_ci(fetch, repository, sha, workflow)
            if traced_ok:
                return True, f"{workflow} run {newest.get('id')} passed on {sha}; {traced_reason}"
            return (
                False,
                f"{workflow} run {newest.get('id')} skipped required jobs ({', '.join(missing)}); {traced_reason}",
            )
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
