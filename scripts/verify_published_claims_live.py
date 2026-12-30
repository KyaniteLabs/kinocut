#!/usr/bin/env python3
"""Fail closed unless all official registries match the published claim."""

from __future__ import annotations

import argparse
import json
import os
import re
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


_PUBLISHED_LLMS_LINE_RE = re.compile(r"^\s*[-*]?\s*\*\*(?:Latest published release|Published)\s*:?\*\*", re.IGNORECASE)


def site_llms_has_version(version: str, url: str = "https://kinocut.dev/llms.txt") -> tuple[str | None, str]:
    request = urllib.request.Request(url, headers=_headers(url))
    ver_re = re.compile(rf"(?<![\d.]){re.escape(version)}(?![\d.])")
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            text = response.read(MAX_RESPONSE_BYTES).decode("utf-8", errors="replace")
            if response.status != 200:
                return None, f"HTTP {response.status}"
            for line in text.splitlines():
                if _PUBLISHED_LLMS_LINE_RE.match(line) and ver_re.search(line):
                    return version, ""
            return None, f"{url} published line does not match {version}"
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return None, str(exc)


PAGES_BASE_URL = "https://kyanitelabs.github.io/kinocut"
_OWNED_CATALOG_HOSTS = frozenset({"kinocut.dev", "kyanitelabs.github.io"})


def _check_http_ok(url: str, *, method: str = "HEAD") -> tuple[bool, str]:
    request = urllib.request.Request(url, headers=_headers(url), method=method)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            if method == "GET":
                response.read(1)
            return (response.status == 200, f"HTTP {response.status}")
    except urllib.error.HTTPError as exc:
        if method == "HEAD" and exc.code == 405:
            return _check_http_ok(url, method="GET")
        return False, f"HTTP {exc.code}"
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return False, str(exc)


def _api_catalog_owned_hrefs(body: dict[str, Any]) -> list[str]:
    linkset = body.get("linkset")
    if not isinstance(linkset, list):
        return []
    hrefs: list[str] = []
    for entry in linkset:
        if not isinstance(entry, dict):
            continue
        for rel in ("service-desc", "service-doc"):
            links = entry.get(rel)
            if not isinstance(links, list):
                continue
            for item in links:
                if not isinstance(item, dict):
                    continue
                href = item.get("href")
                if not isinstance(href, str) or not href.strip():
                    continue
                host = (urllib.parse.urlsplit(href).hostname or "").lower()
                if host in _OWNED_CATALOG_HOSTS:
                    hrefs.append(href)
    return hrefs


def _probe_pages_checks(claimed: str, base_url: str, only: set[str] | None = None) -> dict[str, str]:
    base = base_url.rstrip("/")
    failures: dict[str, str] = {}

    def _want(key: str) -> bool:
        return only is None or key in only

    if _want("pages_llms"):
        llms_ver, llms_err = site_llms_has_version(claimed, f"{base}/llms.txt")
        print(f"pages_llms={llms_ver or 'stale'}")
        if llms_ver != claimed:
            failures["pages_llms"] = f"pages_llms: {llms_err or f'expected {claimed}'}"

    if _want("pages_server_json"):
        server_ver, server_err = _version(f"{base}/server.json", lambda body: body["version"])
        print(f"pages_server_json={server_ver or 'unresolved'}")
        if server_ver != claimed:
            failures["pages_server_json"] = (
                f"pages_server_json: {server_err or f'expected {claimed}, got {server_ver}'}"
            )

    if _want("pages_mcp_json"):
        mcp_status, mcp_body, mcp_err = _get_json(f"{base}/.well-known/mcp.json")
        mcp_ok = mcp_status == 200 and mcp_body is not None
        print(f"pages_mcp_json={'ok' if mcp_ok else 'fail'}")
        if not mcp_ok:
            failures["pages_mcp_json"] = f"pages_mcp_json: {mcp_err or f'HTTP {mcp_status}'}"

    if _want("pages_api_catalog"):
        cat_status, cat_body, cat_err = _get_json(f"{base}/.well-known/api-catalog")
        cat_linkset = cat_body.get("linkset") if cat_body is not None else None
        if cat_status != 200 or cat_body is None or not isinstance(cat_linkset, list) or not cat_linkset:
            print("pages_api_catalog=fail")
            failures["pages_api_catalog"] = f"pages_api_catalog: {cat_err or f'HTTP {cat_status} or missing linkset'}"
        else:
            owned_hrefs = _api_catalog_owned_hrefs(cat_body)
            if not owned_hrefs:
                print("pages_api_catalog=fail")
                failures["pages_api_catalog"] = "pages_api_catalog: no owned service-desc/service-doc hrefs found"
            else:
                bad_hrefs: list[str] = []
                for href in owned_hrefs:
                    ok, err = _check_http_ok(href, method="HEAD")
                    if not ok:
                        bad_hrefs.append(f"{href} ({err})")
                print(f"pages_api_catalog={'ok' if not bad_hrefs else 'fail'}")
                if bad_hrefs:
                    failures["pages_api_catalog"] = f"pages_api_catalog: {', '.join(bad_hrefs)}"

    if _want("pages_chrome_zip"):
        zip_ok, zip_err = _check_http_ok(f"{base}/downloads/kinocut-chrome-companion-latest.zip", method="HEAD")
        if zip_ok:
            meta_status, meta_body, meta_err = _get_json(f"{base}/downloads/latest.json")
            if meta_status == 200 and meta_body is not None:
                meta_ver = meta_body.get("version")
                if meta_ver != claimed:
                    zip_ok = False
                    zip_err = f"latest.json version expected {claimed}, got {meta_ver!r}"
            elif meta_status != 404:
                zip_ok = False
                zip_err = f"latest.json: {meta_err or f'HTTP {meta_status}'}"
        print(f"pages_chrome_zip={'ok' if zip_ok else 'fail'}")
        if not zip_ok:
            failures["pages_chrome_zip"] = f"pages_chrome_zip: {zip_err}"

    return failures


def verify_pages_surface(
    claimed: str,
    base_url: str = PAGES_BASE_URL,
    settle_seconds: float = 0,
    interval: float = 15,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> list[str]:
    """Probe live GitHub Pages discovery assets and owned api-catalog targets."""
    deadline = clock() + settle_seconds
    failures = _probe_pages_checks(claimed, base_url)
    while failures and clock() + interval <= deadline:
        print(f"waiting {interval:g}s for pages: {', '.join(failures)}")
        sleep(interval)
        failures = _probe_pages_checks(claimed, base_url, only=set(failures))
    return list(failures.values())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--claims", type=Path, default=CLAIMS)
    source.add_argument("--version", help="explicit published version to verify instead of reading --claims")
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
    parser.add_argument(
        "--check-pages",
        action="store_true",
        help="also confirm live GitHub Pages discovery files, owned api-catalog hrefs, and Chrome Companion ZIP",
    )
    args = parser.parse_args(argv)
    claimed = args.version.strip().removeprefix("v") if args.version else load_claimed_published(args.claims)
    print(f"claimed_published={claimed}")
    failures = verify_claim(claimed, settle_seconds=args.settle_seconds)
    if args.check_site:
        site_ver, site_err = site_llms_has_version(claimed)
        print(f"site_llms={site_ver or 'stale'}")
        if site_ver != claimed:
            failures.append(f"site_llms: {site_err or f'expected {claimed}'}")
    if args.check_pages:
        failures.extend(verify_pages_surface(claimed, settle_seconds=args.settle_seconds))
    if failures:
        print("FAIL: " + "; ".join(failures), file=sys.stderr)
        return 1
    print("OK: all official providers match published_version")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
