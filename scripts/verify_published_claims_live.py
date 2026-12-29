#!/usr/bin/env python3
"""Fail closed unless all official registries match the published claim."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any
from collections.abc import Callable

ROOT = Path(__file__).resolve().parents[1]
CLAIMS = ROOT / "docs" / "public_claims.json"
USER_AGENT = "kinocut-verify-published-claims/2.0"
TIMEOUT = 20
MAX_RESPONSE_BYTES = 2 * 1024 * 1024


def _headers(url: str) -> dict[str, str]:
    headers = {"User-Agent": USER_AGENT}
    # Unauthenticated api.github.com calls from shared CI runners hit the
    # per-IP rate limit (HTTP 403); send the job token only to GitHub's API.
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token and urllib.parse.urlsplit(url).hostname == "api.github.com":
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _get_json(url: str) -> tuple[int, dict[str, Any] | None, str]:
    request = urllib.request.Request(url, headers=_headers(url))
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
            if len(raw) > MAX_RESPONSE_BYTES:
                return response.status, None, "response exceeded byte limit"
            body = json.loads(raw.decode("utf-8"))
            if not isinstance(body, dict):
                return response.status, None, "expected JSON object"
            return response.status, body, ""
    except urllib.error.HTTPError as exc:
        return exc.code, None, f"HTTP {exc.code}"
    except (urllib.error.URLError, TimeoutError, OSError, UnicodeError, json.JSONDecodeError) as exc:
        return 0, None, str(exc)


def load_claimed_published(path: Path = CLAIMS) -> str:
    data = json.loads(path.read_text(encoding="utf-8"))
    version = data.get("published_version")
    if not isinstance(version, str) or not version.strip():
        raise SystemExit("docs/public_claims.json missing published_version")
    return version.strip()


def _version(url: str, extract: Callable[[dict[str, Any]], object]) -> tuple[str | None, str]:
    status, body, error = _get_json(url)
    if status != 200 or body is None:
        return None, error or f"HTTP {status}"
    try:
        value = extract(body)
    except (KeyError, TypeError):
        return None, "unexpected response schema"
    if not isinstance(value, str) or not value.strip():
        return None, "missing version"
    return value.removeprefix("v"), ""


def pypi_latest(package: str = "kinocut") -> tuple[str | None, str]:
    return _version(f"https://pypi.org/pypi/{package}/json", lambda body: body["info"]["version"])


def npm_latest(package: str = "kinocut") -> tuple[str | None, str]:
    return _version(f"https://registry.npmjs.org/{package}/latest", lambda body: body["version"])


def github_latest_release(repo: str = "KyaniteLabs/kinocut") -> tuple[str | None, str]:
    return _version(f"https://api.github.com/repos/{repo}/releases/latest", lambda body: body["tag_name"])


def mcp_registry_latest(server: str = "tech.kyanitelabs/kinocut") -> tuple[str | None, str]:
    identifier = urllib.parse.quote(server, safe="")
    return _version(
        f"https://registry.modelcontextprotocol.io/v0/servers/{identifier}/versions/latest",
        lambda body: body["server"]["version"],
    )


PROVIDERS = (
    ("pypi", pypi_latest),
    ("npm", npm_latest),
    ("github_release", github_latest_release),
    ("mcp_registry", mcp_registry_latest),
)


def _probe_failures(claimed: str, providers) -> dict[str, str]:
    failures: dict[str, str] = {}
    for name, probe in providers:
        version, error = probe()
        print(f"{name}={version or 'unresolved'}")
        if version is None:
            failures[name] = f"{name}: {error or 'unresolved'}"
        elif version != claimed:
            failures[name] = f"{name}: expected {claimed}, got {version}"
    return failures


def verify_claim(
    claimed: str,
    settle_seconds: float = 0,
    interval: float = 15,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> list[str]:
    """Probe every provider; re-probe only the failing ones until ``settle_seconds`` pass.

    Registries serve a fresh upload after a short delay (npm took about a minute
    for 1.16.1 and 2.0.0), so a check that runs right after publishing needs a
    window before it fails closed.
    """
    deadline = clock() + settle_seconds
    failures = _probe_failures(claimed, PROVIDERS)
    while failures and clock() + interval <= deadline:
        print(f"waiting {interval:g}s for: {', '.join(failures)}")
        sleep(interval)
        failures = _probe_failures(claimed, [p for p in PROVIDERS if p[0] in failures])
    return list(failures.values())


def site_llms_has_version(version: str, url: str = "https://kinocut.dev/llms.txt") -> tuple[str | None, str]:
    request = urllib.request.Request(url, headers=_headers(url))
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            text = response.read(MAX_RESPONSE_BYTES).decode("utf-8", errors="replace")
            if response.status != 200:
                return None, f"HTTP {response.status}"
            return (version, "") if version in text else (None, f"{url} does not mention {version}")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return None, str(exc)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--claims", type=Path, default=CLAIMS)
    parser.add_argument(
        "--settle-seconds",
        type=float,
        default=0,
        help="keep re-probing lagging providers for this long before failing",
    )
    parser.add_argument(
        "--check-site",
        action="store_true",
        help="also confirm https://kinocut.dev/llms.txt advertises published_version",
    )
    args = parser.parse_args(argv)
    claimed = load_claimed_published(args.claims)
    print(f"claimed_published={claimed}")
    failures = verify_claim(claimed, settle_seconds=args.settle_seconds)
    if args.check_site:
        site_ver, site_err = site_llms_has_version(claimed)
        print(f"site_llms={site_ver or 'stale'}")
        if site_ver != claimed:
            failures.append(f"site_llms: {site_err or f'expected {claimed}'}")
    if failures:
        print("FAIL: " + "; ".join(failures), file=sys.stderr)
        return 1
    print("OK: all official providers match published_version")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
