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
    p.add_argument(
        "--install",
        action="store_true",
        help="omarchy: hook the theme switch, add the launcher entry, link the skill, follow the theme",
    )
    p.add_argument("--remove", action="store_true", help="omarchy: take everything --install added out again")
    p.add_argument("--sync", action="store_true", help="omarchy: write the live theme file now, for open pages")
    p.add_argument("--dry-run", action="store_true", help="Print what --install or --remove would do; change nothing")
    p.add_argument("--no-hook", action="store_true", dest="no_hook", help="--install without the theme-set hook")
    p.add_argument(
        "--no-launcher", action="store_true", dest="no_launcher", help="--install without the launcher entry"
    )
    p.add_argument("--no-skill", action="store_true", dest="no_skill", help="--install without linking the skill")
    p.add_argument(
        "--no-follow", action="store_true", dest="no_follow", help="--install without switching to follow Omarchy"
    )
    p.add_argument("--quiet", action="store_true", help="Print nothing on success")
