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
import re
import sys
import urllib.request
from pathlib import Path

PYPI_URL = "https://pypi.org/pypi/kinocut/json"
OWNED_REMOTE_CATALOGS = {
    "Homebrew tap": "https://raw.githubusercontent.com/KyaniteLabs/homebrew-tap/main/Formula/kinocut.rb",
}
EXTERNAL_CATALOGS = {
    "Hermes Agent catalog": "https://raw.githubusercontent.com/NousResearch/hermes-agent/main/plugin-catalog/kinocut.yaml",
}
CATALOGS = {**OWNED_REMOTE_CATALOGS, **EXTERNAL_CATALOGS}
REPO_MCP = Path(__file__).resolve().parents[1] / "plugins" / "kinocut" / "mcp.json"
PIN = re.compile(r"kinocut==([0-9][0-9A-Za-z.+-]*)")
BREW_VERSION = re.compile(r'^\s*version\s+"([0-9][0-9A-Za-z.+-]*)"', re.MULTILINE)
BREW_SDIST_URL = re.compile(r'^\s*url\s+"https://[^"]+/kinocut-([0-9][0-9A-Za-z.+-]*)\.tar\.gz"', re.MULTILINE)


def _get(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "kinocut-catalog-pin-check"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8")


def _key(version: str) -> tuple[int, ...]:
    return tuple(int(p) for p in re.findall(r"\d+", version.split("+")[0])[:3])


def pins_in(text: str) -> set[str]:
    pins = set(PIN.findall(text))
    if not pins:
        pins = set(BREW_VERSION.findall(text)) or set(BREW_SDIST_URL.findall(text))
    return pins


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--latest", help="Compare against this version instead of PyPI's latest")
    parser.add_argument(
        "--external-advisory",
        action="store_true",
        help="Report lagging third-party catalogs as warnings while internal repo pins still fail",
    )
    args = parser.parse_args(argv)
    latest = args.latest or json.loads(_get(PYPI_URL))["info"]["version"]

    internal = {
        "plugins/kinocut/mcp.json": REPO_MCP.read_text(encoding="utf-8"),
        **{name: _get(url) for name, url in OWNED_REMOTE_CATALOGS.items()},
    }
    external = {name: _get(url) for name, url in EXTERNAL_CATALOGS.items()}

    stale = 0
    advisory = 0
    for is_external, sources in ((False, internal), (True, external)):
        for name, text in sources.items():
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
