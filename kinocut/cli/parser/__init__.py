"""CLI argument parser subpackage."""

from __future__ import annotations

import argparse

from ...defaults import DEFAULT_OVERWRITE

from . import advanced
from . import ai
from . import audio
from . import audio_mix
from . import motion_acceptance
from . import core
from . import effects
from . import image
from . import layout
from . import media
from . import quality
from . import rescue
from . import postrescue
from . import hyperframes
from . import workflow
from . import inspection
from . import aivideo
from . import release
from . import shorts
from . import sound
from . import intent
from . import revideo


class _KinocutArgumentParser(argparse.ArgumentParser):
    """ArgumentParser that resolves unified positional/``-i`` single-input arguments."""

    def parse_known_args(self, args=None, namespace=None):
        ns, extras = super().parse_known_args(args, namespace)
        if getattr(ns, "_single_input_command", False):
            pos_val = getattr(ns, "input", None)
            flag_val = getattr(ns, "input_flag", None)
            if pos_val is not None and flag_val is not None:
                self.error("provide the input path either positionally or with -i/--input, not both")
            resolved = flag_val if flag_val is not None else pos_val
            if resolved is None:
                self.error("the following arguments are required: input (positional or -i/--input)")
            ns.input = resolved
            ns._single_input_command = False
        return ns, extras


def _enable_input_flag(subparsers: argparse._SubParsersAction) -> None:
    """Allow single-input subcommands to accept both positional <input> and -i/--input."""
    for subparser in subparsers.choices.values():
        positionals = [a for a in subparser._actions if not a.option_strings]
        if len(positionals) != 1:
            continue
        pos = positionals[0]
        if pos.dest != "input" or pos.nargs is not None:
            continue
        opts = subparser._option_string_actions
        if "--input" in opts:
            continue
        pos.nargs = "?"
        pos.default = None
        flags = ("--input",) if "-i" in opts else ("-i", "--input")
        subparser.add_argument(
            *flags,
            dest="input_flag",
            metavar="INPUT",
            help="Input file path (alternative to positional input)",
        )
        subparser.set_defaults(_single_input_command=True)


def build_parser() -> argparse.ArgumentParser:
    """Build and return the Kinocut CLI argument parser."""
    parser = _KinocutArgumentParser(
        prog="kino",
        description="Kinocut - trusted video editing for AI agents (and humans)",
        epilog=(
            "Namespaced aliases: `kino <group> <action> ...` rewrites to the matching "
            "flat command (e.g. `kino aivideo verdict` -> `kino video-verdict`). "
            "Groups: aivideo, audio, qa, edit, shorts, sound. The flat command set above is unchanged."
        ),
    )
    parser.add_argument(
        "--mcp",
        action="store_true",
        help="Run as MCP server (default mode)",
    )
    parser.add_argument(
        "--overwrite",
        dest="allow_existing_output",
        action="store_true",
        default=DEFAULT_OVERWRITE,
        help="Explicitly allow replacing existing media; pre-existing non-media files remain protected",
    )
    parser.add_argument(
        "--format",
        choices=["text", "json", "auto"],
        default="text",
        help="Output format: text (default), json, or auto (json when stdout is piped)",
    )
    parser.add_argument(
        "--version",
        action="store_true",
        help="Show version and exit",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Enable verbose logging to stderr",
    )
    parser.add_argument(
        "--log-file",
        default=None,
        metavar="PATH",
        help="Write structured DEBUG logs to PATH (implies verbose to file; combine with -v for stderr too)",
    )
    subparsers = parser.add_subparsers(dest="command", help="CLI commands")

    core.add_parsers(subparsers)
    media.add_parsers(subparsers)
    effects.add_parsers(subparsers)
    advanced.add_parsers(subparsers)
    audio.add_parsers(subparsers)
    audio_mix.add_parsers(subparsers)
    motion_acceptance.add_parsers(subparsers)
    ai.add_parsers(subparsers)
    hyperframes.add_parsers(subparsers)
    layout.add_parsers(subparsers)
    image.add_parsers(subparsers)
    quality.add_parsers(subparsers)
    workflow.add_parsers(subparsers)
    rescue.add_parsers(subparsers)
    postrescue.add_parsers(subparsers)
    inspection.add_parsers(subparsers)
    aivideo.add_parsers(subparsers)
    release.add_parsers(subparsers)
    shorts.add_parsers(subparsers)
    sound.add_parsers(subparsers)
    intent.add_parsers(subparsers)
    revideo.add_parsers(subparsers)
    _enable_input_flag(subparsers)

    return parser
