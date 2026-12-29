#!/usr/bin/env python3
"""Decide whether a master push re-tests a tree its pull request already passed.

A squash or rebase merge of an up-to-date pull request produces a master commit
whose tree is byte-identical to the pull request head. That head already passed
the same workflow on its ``pull_request`` run, so running the suite again on
master tests nothing new. This helper prints ``tested=true`` only when all of
these hold, and ``tested=false`` otherwise:

* the pushed commit is the merge commit of a merged pull request into master;
* the pull request head's tree equals the pushed commit's tree;
* the newest ``pull_request`` run of the same workflow file for that head
  completed with conclusion ``success``;
* for ``ci.yml``, both real pytest shard jobs (``Test shard 1/2 (Python 3.14)``
  and ``Test shard 2/2 (Python 3.14)``) ran ``Run test shard`` and succeeded.

Any API error, missing data or ambiguity prints ``tested=false`` so the caller
runs every check (fail-open to testing, never skip-to-green).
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

DEFAULT_SHARD_JOBS = (
    "Test shard 1/2 (Python 3.14)",
    "Test shard 2/2 (Python 3.14)",
)
DEFAULT_SHARD_STEP = "Run test shard"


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


def _tree(fetch: Fetch, repository: str, sha: str) -> str | None:
    commit = fetch(f"/repos/{repository}/git/commits/{sha}")
    tree = commit.get("tree") if isinstance(commit, dict) else None
    return tree.get("sha") if isinstance(tree, dict) else None


def _job_step_succeeded(jobs: list[dict[str, Any]], run_id: int, job_name: str, step_name: str) -> tuple[bool, str]:
    matched = [job for job in jobs if isinstance(job, dict) and job.get("name") == job_name]
    if not matched:
        return False, f"ci.yml run {run_id} has no {job_name} job"
    job = matched[-1]
    if job.get("status") != "completed" or job.get("conclusion") != "success":
        return False, f"{job_name} job in run {run_id} is {job.get('status')}/{job.get('conclusion')}"
    steps = job.get("steps")
    if not isinstance(steps, list) or not steps:
        return False, f"{job_name} job in run {run_id} reported no step outcomes"
    ran = any(
        isinstance(step, dict) and step.get("name") == step_name and step.get("conclusion") == "success"
        for step in steps
    )
    if not ran:
        return False, f"{job_name} job in run {run_id} skipped {step_name}"
    return True, ""


def _ci_pytest_executed(
    fetch: Fetch,
    repository: str,
    run_id: Any,
    job_names: tuple[str, ...],
    step_name: str,
) -> tuple[bool, str]:
    """Verify the matched ci.yml PR run actually executed pytest shards rather than skipping to green."""
    if not isinstance(run_id, int):
        return False, "matched ci.yml run has no integer id"
    jobs_payload = fetch(f"/repos/{repository}/actions/runs/{run_id}/jobs?per_page=100")
    jobs = jobs_payload.get("jobs", []) if isinstance(jobs_payload, dict) else []
    for job_name in job_names:
        ok, reason = _job_step_succeeded(jobs, run_id, job_name, step_name)
        if not ok:
            return False, reason
    return True, ""


def decide(
    fetch: Fetch,
    repository: str,
    sha: str,
    workflow: str,
    *,
    job_name: str | None = None,
    step_name: str = DEFAULT_SHARD_STEP,
) -> tuple[bool, str]:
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
        return False, f"{len(merged)} merged pull requests own {sha}"
    pull = merged[0]
    head = pull.get("head", {}).get("sha") if isinstance(pull.get("head"), dict) else None
    if not isinstance(head, str) or len(head) != 40:
        return False, f"pull request #{pull.get('number')} has no head SHA"

    pushed_tree = _tree(fetch, repository, sha)
    head_tree = _tree(fetch, repository, head)
    if not pushed_tree or pushed_tree != head_tree:
        return False, f"tree of {sha} differs from pull request #{pull.get('number')} head {head}"

    query = urllib.parse.urlencode({"head_sha": head, "event": "pull_request", "per_page": 100})
    data = fetch(f"/repos/{repository}/actions/workflows/{urllib.parse.quote(workflow)}/runs?{query}")
    runs = [
        run
        for run in (data.get("workflow_runs", []) if isinstance(data, dict) else [])
        if isinstance(run, dict) and run.get("head_sha") == head and run.get("event") == "pull_request"
    ]
    if not runs:
        return False, f"no pull_request run of {workflow} for {head}"
    newest = max(runs, key=lambda run: (run.get("run_number", 0), run.get("run_attempt", 0), run.get("id", 0)))
    if newest.get("status") != "completed" or newest.get("conclusion") != "success":
        return (
            False,
            f"newest {workflow} run {newest.get('id')} for {head} is {newest.get('status')}/{newest.get('conclusion')}",
        )
    if workflow == "ci.yml":
        job_names = (job_name,) if job_name else DEFAULT_SHARD_JOBS
        executed, reason = _ci_pytest_executed(fetch, repository, newest.get("id"), job_names, step_name)
        if not executed:
            return False, reason
    return (
        True,
        f"tree of {sha} equals pull request #{pull.get('number')} head {head}, which passed {workflow} in run {newest.get('id')}",
    )


def main(argv: list[str] | None = None, fetch: Fetch | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repository", required=True)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--workflow", required=True, help="workflow file name, e.g. ci.yml")
    parser.add_argument(
        "--job-name",
        default=None,
        help="override ci.yml job name (default checks Test shard 1/2 (Python 3.14) and Test shard 2/2 (Python 3.14))",
    )
    parser.add_argument(
        "--step-name",
        default=DEFAULT_SHARD_STEP,
        help="step inside the shard job(s) that must have succeeded (default: %(default)s)",
    )
    args = parser.parse_args(argv)
    try:
        if fetch is None:
            fetch = _fetch_with(os.environ.get("GITHUB_API_URL", "https://api.github.com"), os.environ["GITHUB_TOKEN"])
        tested, reason = decide(
            fetch, args.repository, args.sha, args.workflow, job_name=args.job_name, step_name=args.step_name
        )
    except Exception as error:  # any failure means "run everything"
        tested, reason = False, f"could not decide ({type(error).__name__}: {error})"
    print(f"{'Skipping' if tested else 'Running'} the {args.workflow} suite: {reason}", file=sys.stderr)
    print(f"tested={'true' if tested else 'false'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
