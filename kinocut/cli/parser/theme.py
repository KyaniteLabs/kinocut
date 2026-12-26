"""CLI parser for `kino theme` (Film-Chemistry design-system selector)."""

from __future__ import annotations

import argparse

from ...film_chemistry_themes import (
    MAX_HALATION,
    MAX_PRESENCE,
    MIN_HALATION,
    MIN_PRESENCE,
    THEME_SYSTEM_IDS,
    VALID_POLARITY_PREFS,
)


def add_parsers(subparsers: argparse._SubParsersAction) -> None:
    """Register the `theme` CLI subcommand."""
    p = subparsers.add_parser("theme", help="Inspect or select Kinocut's Edit-Bay cinema-glass UI theme")
    p.add_argument(
        "action", nargs="?", default="status", choices=["status", "list", "set", "mode", "solid", "css", "omarchy"]
    )
    p.add_argument(
        "value", nargs="?", default=None, help="System id (or 'omarchy') for 'set', polarity for 'mode', or on/off"
    )
    p.add_argument("--system", choices=[*THEME_SYSTEM_IDS, "01", "02", "03", "omarchy"], default=None)
    p.add_argument("--mode", choices=list(VALID_POLARITY_PREFS), default=None)
    p.add_argument("--solid", choices=["on", "off"], default=None)
    p.add_argument(
        "--presence", type=float, default=None, help=f"--kc-presence ({MIN_PRESENCE:.2f}..{MAX_PRESENCE:.2f})"
    )
    p.add_argument(
        "--halation", type=float, default=None, help=f"--kc-halation ({MIN_HALATION:.2f}..{MAX_HALATION:.2f})"
    )
    p.add_argument("--json", action="store_true", help="Output structured JSON")
