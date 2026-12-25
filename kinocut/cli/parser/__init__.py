"""CLI argument parser subpackage."""

from __future__ import annotations

import argparse
from difflib import get_close_matches
import importlib

from ...defaults import DEFAULT_OVERWRITE
from ...errors import truncate_echo
from ..command_names import COMMAND_TO_PARSER_MODULE, PARSER_COMMANDS as _PARSER_COMMANDS


_ROOT_HELP = (
    "Common commands by task:\n"
    "  Inspect      doctor, info, extract-frame\n"
    "  Edit         trim, merge, edit\n"
    "  Audio        normalize-audio, audio-preset, audio-synthesize\n"
    "  Hyperframes  hyperframes-render, hyperframes-inspect, hyperframes-preview\n"
    "  Review       review-run, review-decide, release-checkpoint\n"
    "  Shorts       shorts-plan-show, shorts-review, shorts-render\n"
    "  Theme        theme\n"
    "\n"
    "Run 'kino <command> --help' for command options.\n"
    "Some commands accept a namespaced alias, such as 'kino aivideo verdict'\n"
    "for 'kino video-verdict'. Alias groups: aivideo, audio, qa, edit, shorts, sound.\n"
    "See docs/CLI_REFERENCE.md for the full command reference."
)


class _KinocutArgumentParser(argparse.ArgumentParser):
    """ArgumentParser that resolves unified positional/``-i`` single-input arguments."""

    def _check_value(self, action: argparse.Action, value: str) -> None:
        if action.dest != "command" or action.choices is None or value in action.choices:
            super()._check_value(action, value)
            return
        label = truncate_echo(value)
        matches = get_close_matches(label, action.choices, n=1)
        hint = f" Did you mean {matches[0]!r}?" if matches else ""
        raise argparse.ArgumentError(action, f"unknown command {label!r}.{hint} See 'kino --help'.")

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


def _create_root_parser() -> tuple[_KinocutArgumentParser, argparse._SubParsersAction]:
    """Create the root Kinocut CLI parser and its empty subparsers container."""
    parser = _KinocutArgumentParser(
        prog="kino",
        usage="%(prog)s [options] <command> ...",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Kinocut - trusted video editing for AI agents (and humans)",
        epilog=_ROOT_HELP,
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
    subparsers = parser.add_subparsers(dest="command", metavar="<command>", help=argparse.SUPPRESS)
    return parser, subparsers


def build_root_parser() -> argparse.ArgumentParser:
    """Build only the top-level parser without importing any subcommand modules."""
    parser, _subparsers = _create_root_parser()
    return parser


def build_parser() -> argparse.ArgumentParser:
    """Build and return the full Kinocut CLI argument parser."""
    parser, subparsers = _create_root_parser()
    for module_name in _PARSER_COMMANDS:
        importlib.import_module(f".{module_name}", __name__).add_parsers(subparsers)
    _enable_input_flag(subparsers)
    return parser


def build_fast_parser(command: str) -> argparse.ArgumentParser:
    """Build a parser containing only the submodule owning ``command``.

    Falls back to :func:`build_parser` for unknown command names so error
    messages and ``Did you mean ...?`` suggestions remain unchanged.
    """
    module_name = COMMAND_TO_PARSER_MODULE.get(command)
    if module_name is None:
        return build_parser()
    parser, subparsers = _create_root_parser()
    importlib.import_module(f".{module_name}", __name__).add_parsers(subparsers)
    _enable_input_flag(subparsers)
    return parser
