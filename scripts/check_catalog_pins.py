#!/usr/bin/env python3
"""Report plugin catalogs that launch an older Kinocut than the latest PyPI release.

The Hermes Agent community catalog launches whatever ``uvx kinocut==X`` its
listing pins, so a release reaches catalog users only after a re-pin PR
(``scripts/repin_marketplaces.sh``). This check makes a stale pin visible.

    python scripts/check_catalog_pins.py            # exit 1 when a pin is behind
    python scripts/check_catalog_pins.py --latest 2.0.0
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

PYPI_URL = "https://pypi.org/pypi/kinocut/json"
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
OWNED_REMOTE_CATALOGS = {
    "Homebrew tap": "https://api.github.com/repos/KyaniteLabs/homebrew-tap/contents/Formula/kinocut.rb",
}
EXTERNAL_CATALOGS = {
    "Hermes Agent catalog": "https://api.github.com/repos/NousResearch/hermes-agent/contents/plugin-catalog/kinocut.yaml",
}
CATALOGS = {**OWNED_REMOTE_CATALOGS, **EXTERNAL_CATALOGS}
REPO_MCP = Path(__file__).resolve().parents[1] / "plugins" / "kinocut" / "mcp.json"
PIN = re.compile(r"kinocut==([0-9][0-9A-Za-z.+-]*)")
BREW_SDIST_URL = re.compile(r'^\s*url\s+"https://[^"]+/kinocut-([0-9][0-9A-Za-z.+-]*)\.tar\.gz"', re.MULTILINE)


def _headers(url: str) -> dict[str, str]:
    headers = {"User-Agent": "kinocut-catalog-pin-check"}
    if url.startswith("https://api.github.com/"):
        headers["Accept"] = "application/vnd.github.raw"
        token = os.environ.get("GITHUB_TOKEN", "").strip()
        if token:
            headers["Authorization"] = f"Bearer {token}"
    return headers


def _get(url: str, *, opener=urllib.request.urlopen) -> str:
    req = urllib.request.Request(url, headers=_headers(url))
    with opener(req, timeout=30) as resp:
        raw = resp.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ValueError(f"response from {url} exceeded {MAX_RESPONSE_BYTES} bytes")
        return raw.decode("utf-8")


def _key(version: str) -> tuple[int, ...]:
    return tuple(int(p) for p in re.findall(r"\d+", version.split("+")[0])[:3])


def pins_in(text: str) -> set[str]:
    return set(PIN.findall(text)) or set(BREW_SDIST_URL.findall(text))


def _fetch_catalog(name: str, url: str, *, opener=urllib.request.urlopen) -> tuple[str | None, str | None]:
    try:
        content = _get(url) if opener is urllib.request.urlopen else _get(url, opener=opener)
        return content, None
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 429):
            return None, f"stale (HTTP {exc.code} rate-limited or forbidden)"
        return None, f"stale (HTTP {exc.code})"
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return None, f"stale ({type(exc).__name__})"


def main(argv: list[str] | None = None, *, opener=urllib.request.urlopen) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--latest", help="Compare against this version instead of PyPI's latest")
    parser.add_argument(
        "--external-advisory",
        action="store_true",
        help="Report lagging third-party catalogs as warnings while internal repo pins still fail",
    )
    args = parser.parse_args(argv)
    if args.latest:
        latest = args.latest
    else:
        pypi_body = _get(PYPI_URL) if opener is urllib.request.urlopen else _get(PYPI_URL, opener=opener)
        latest = json.loads(pypi_body)["info"]["version"]

    internal_results: dict[str, tuple[str | None, str | None]] = {
        "plugins/kinocut/mcp.json": (REPO_MCP.read_text(encoding="utf-8"), None),
        **{name: _fetch_catalog(name, url, opener=opener) for name, url in OWNED_REMOTE_CATALOGS.items()},
    }
    external_results: dict[str, tuple[str | None, str | None]] = {
        name: _fetch_catalog(name, url, opener=opener) for name, url in EXTERNAL_CATALOGS.items()
    }

    stale = 0
    advisory = 0
    for is_external, sources in ((False, internal_results), (True, external_results)):
        for name, (text, err) in sources.items():
            if err is not None or text is None:
                prefix = "ADVISORY " if is_external and args.external_advisory else ""
                print(f"{prefix}{name}: {err or 'stale (empty response)'}")
                if is_external and args.external_advisory:
                    advisory += 1
                else:
                    stale += 1
                continue
            pins = pins_in(text)
            if not pins:
                print(f"{name}: no kinocut== pin found")
                if is_external and args.external_advisory:
                    advisory += 1
                else:
                    stale += 1
                continue
            behind = sorted(p for p in pins if _key(p) < _key(latest))
            if behind:
                prefix = "ADVISORY " if is_external and args.external_advisory else ""
                print(f"{prefix}{name}: launches kinocut=={', '.join(behind)}; latest is {latest}")
                if is_external and args.external_advisory:
                    advisory += 1
                else:
                    stale += 1
            else:
                print(f"{name}: up to date ({', '.join(sorted(pins))})")
    if stale or advisory:
        print("Re-pin with: bash scripts/repin_marketplaces.sh")
    return 1 if stale else 0


if __name__ == "__main__":
    sys.exit(main())
