"""Shared GitHub API helpers for CI-evidence workflow scripts."""

from __future__ import annotations

import json
import urllib.request
from collections.abc import Callable
from typing import Any

Fetch = Callable[[str], Any]


def fetch_with(api_url: str, token: str) -> Fetch:
    """Return a bounded HTTPS-only JSON fetcher for the GitHub REST API."""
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


def tree_sha(fetch: Fetch, repository: str, sha: str) -> str | None:
    """Return the Git tree SHA for commit *sha*, or None when unavailable."""
    commit = fetch(f"/repos/{repository}/git/commits/{sha}")
    tree = commit.get("tree") if isinstance(commit, dict) else None
    return tree.get("sha") if isinstance(tree, dict) else None


def owning_merged_prs(fetch: Fetch, repository: str, sha: str, *, base_ref: str = "master") -> list[dict[str, Any]]:
    """Return merged PRs into *base_ref* whose merge commit is *sha*."""
    pulls = fetch(f"/repos/{repository}/commits/{sha}/pulls")
    return [
        pull
        for pull in (pulls if isinstance(pulls, list) else [])
        if isinstance(pull, dict)
        and pull.get("merged_at")
        and pull.get("merge_commit_sha") == sha
        and isinstance(pull.get("base"), dict)
        and pull["base"].get("ref") == base_ref
    ]


def newest_run(runs: list[dict[str, Any]]) -> dict[str, Any]:
    """Select the newest workflow run by number, attempt, and id."""
    return max(runs, key=lambda run: (run.get("run_number", 0), run.get("run_attempt", 0), run.get("id", 0)))
