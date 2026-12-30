#!/usr/bin/env python3
"""Move every current install pin to a new release in one pass.

After a release is live on PyPI, every current install or launch instruction
(``pip install kinocut==X``, ``uvx kinocut==X``, ``--from mcp-video==Y`` and the
rest) has to name it; ``tests/test_install_pin_sweep.py`` fails until they do.
This script derives which lines are stale instructions from that test's own
``_offenders`` detector, rewriting pins only on flagged lines and leaving
historical prose records untouched:

- release sections and ``Published YYYY-MM-DD`` lines keep their versions;
- dated prose pairings (``1.6.31 shim -> kinocut 2.6.0 (mcp-video==1.6.31)``)
  are not flagged by ``_offenders`` and stay intact;
- ``README-PYPI.md``, ``SKILL.md``, and ``compat/mcp-video-shim/README.md``
  follow ``pyproject.toml``, not the published release.

It also lists current lines that still name the outgoing version in prose
("Published 1.16.5 lists 20 tools"), which need a human decision.

Usage:
    python scripts/sweep_install_pins.py --kinocut 2.0.0 --mcp-video 1.6.21          # dry run
    python scripts/sweep_install_pins.py --kinocut 2.0.0 --mcp-video 1.6.21 --apply
"""

from __future__ import annotations

import argparse
import base64
import importlib.util
import re
import sys
import tempfile
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEST = ROOT / "tests" / "test_install_pin_sweep.py"


def _load_sweep():
    spec = importlib.util.spec_from_file_location("install_pin_sweep", TEST)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _pin(distribution: str, version: str) -> re.Pattern[str]:
    """``kinocut==1.16.5``, ``kinocut[ai]==1.16.5`` or ``kinocut@1.16.5``, wherever it sits."""
    return re.compile(
        rf"(?<![A-Za-z0-9_.-]){re.escape(distribution)}(?P<extras>\[[a-z0-9,-]+\])?(?P<op>==|@){re.escape(version)}(?![0-9A-Za-z]|\.[0-9A-Za-z])"
    )


def _flagged_lines(text: str, relative: Path, expected: dict[str, str], sweep) -> set[int]:
    """Return 1-based line numbers flagged by ``test_install_pin_sweep._offenders``."""
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=relative.suffix, delete=False) as tmp:
        tmp.write(text)
        tmp_path = Path(tmp.name)
    try:
        entries = sweep._offenders(tmp_path, relative, expected_pins=expected)
    finally:
        tmp_path.unlink(missing_ok=True)
    flagged: set[int] = set()
    for entry in entries:
        parts = entry.split(":", 2)
        if len(parts) >= 2 and parts[1].isdigit():
            flagged.add(int(parts[1]))
    return flagged


def rewrite(
    text: str,
    old: dict[str, str],
    new: dict[str, str],
    sweep,
    *,
    relative: Path = Path("README.md"),
) -> tuple[str, int, list[tuple[int, str]]]:
    """Move current pins on ``old`` to ``new`` only on lines flagged by ``_offenders``.

    Returns the new text, the number of pins moved, and the current lines that
    still name an old version in prose (``Published 1.16.5 lists 20 tools``),
    which a person has to rewrite.
    """
    pins = {distribution: _pin(distribution, version) for distribution, version in old.items()}
    bare = re.compile(rf"(?<![0-9.]){'|'.join(re.escape(v) for v in set(old.values()) - set(new.values()))}(?![0-9])")
    flagged = _flagged_lines(text, relative, new, sweep)
    out: list[str] = []
    count = 0
    prose: list[tuple[int, str]] = []
    section_version: str | None = None
    for number, line in enumerate(text.splitlines(keepends=True), 1):
        stripped = line.strip()
        heading = sweep._RELEASE_HEADING.match(stripped)
        if stripped.startswith("#") or heading:
            section_version = heading.group(1) if heading else None
        if section_version is not None or sweep._PUBLISHED_LINE.match(stripped):
            # A release section or a dated line is a record: it keeps its version.
            out.append(line)
            continue
        if number in flagged:
            for distribution, pattern in pins.items():
                line, n = pattern.subn(rf"{distribution}\g<extras>\g<op>{new[distribution]}", line)
                count += n
        # Also move base64-encoded Cursor MCP deeplinks (`config=<b64>`).
        if "cursor-deeplink/mcp/install" in line and "config=" in line:

            def _rewrite_deeplink(match: re.Match[str]) -> str:
                raw_b64 = urllib.parse.unquote(match.group(1))
                try:
                    decoded = base64.b64decode(raw_b64).decode("utf-8")
                except Exception:
                    return match.group(0)
                updated, n_sub = pins["kinocut"].subn(rf"kinocut\g<extras>\g<op>{new['kinocut']}", decoded)
                if not n_sub:
                    return match.group(0)
                nonlocal count
                count += n_sub
                reencoded = urllib.parse.quote(base64.b64encode(updated.encode("utf-8")).decode("ascii"), safe="")
                return f"config={reencoded}"

            if "kinocut" in pins:
                line = re.sub(r"config=([A-Za-z0-9+/=%_-]+)", _rewrite_deeplink, line)
        if bare.pattern != "(?<![0-9.])(?![0-9])" and bare.search(line):
            prose.append((number, line.strip()))
        out.append(line)
    return "".join(out), count, prose


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--kinocut", required=True, help="the kinocut release to pin, e.g. 2.0.0")
    ap.add_argument("--mcp-video", required=True, help="the mcp-video shim release to pin, e.g. 1.6.21")
    ap.add_argument("--previous-kinocut", help="override outgoing kinocut version instead of reading EXPECTED_PINS")
    ap.add_argument("--previous-mcp-video", help="override outgoing mcp-video version instead of reading EXPECTED_PINS")
    ap.add_argument("--apply", action="store_true", help="write the files (default: dry run)")
    args = ap.parse_args()

    sweep = _load_sweep()
    old = dict(sweep.EXPECTED_PINS)
    if args.previous_kinocut:
        old["kinocut"] = args.previous_kinocut
    if args.previous_mcp_video:
        old["mcp-video"] = args.previous_mcp_video
    new = {"kinocut": args.kinocut, "mcp-video": args.mcp_video}
    if old == new:
        print(f"already pinned to {new}")
        return 0
    package = sweep._package_version()
    total = 0
    leftovers: list[str] = []
    for path in dict.fromkeys(sweep._current_files()):
        relative = path.relative_to(ROOT)
        before = path.read_text(encoding="utf-8")
        if relative.as_posix() == sweep.PACKAGE_DESCRIPTION:
            after, n, prose = rewrite(
                before, {**old, "kinocut": package}, {**new, "kinocut": package}, sweep, relative=relative
            )
        else:
            after, n, prose = rewrite(before, old, new, sweep, relative=relative)
        if n:
            total += n
            print(f"  {'WRITE' if args.apply else 'WOULD'} {relative}: {n} pin(s)")
            if args.apply:
                path.write_text(after, encoding="utf-8")
        leftovers += [f"  {relative}:{number}: {line[:160]}" for number, line in prose]

    print(
        f"  Note: EXPECTED_PINS in {TEST.relative_to(ROOT)} derives dynamically from docs/public_claims.json and compat/mcp-video-shim/pyproject.toml"
    )
    print(f"{total} pin(s) {'moved' if args.apply else 'would move'} from {old} to {new}")
    if leftovers:
        print(f"{len(leftovers)} current line(s) still name an old version in prose; rewrite them by hand:")
        print("\n".join(leftovers))
    return 0


if __name__ == "__main__":
    sys.exit(main())
