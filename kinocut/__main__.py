"""Kinocut CLI entry point."""

from __future__ import annotations

import contextlib
import importlib
import json
import logging
import re
import sys
import time
from collections.abc import Callable
from typing import Any

from .cli.command_names import COMMAND_TO_PARSER_MODULE
from .cli.parser import build_fast_parser, build_parser, build_root_parser

logger = logging.getLogger(__name__)

_BOOLEAN_GLOBALS = frozenset({"-v", "--verbose", "--mcp", "--version", "--overwrite"})
_VALUE_GLOBALS = frozenset({"--format", "--log-file"})
_VALID_FORMATS = frozenset({"text", "json", "auto"})

# Ordered handler specs matching the full fallback dispatch order.
_HANDLER_SPECS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "handlers_core",
        "handle_initial_command",
        (
            "add-audio",
            "add-text",
            "convert",
            "crop",
            "doctor",
            "edit",
            "export",
            "extract-audio",
            "extract-frame",
            "fade",
            "info",
            "merge",
            "preview",
            "resize",
            "rotate",
            "speed",
            "storyboard",
            "subtitles",
            "thumbnail",
            "trim",
            "watermark",
        ),
    ),
    ("handlers_direct", "handle_direct_command", ("direct",)),
    ("handlers_conversation", "handle_conversation_command", ("conversation",)),
    (
        "handlers_aivideo",
        "handle_aivideo_commands",
        ("video-acceptance-eval", "video-body-swap", "video-salvage", "video-verdict"),
    ),
    (
        "handlers_release",
        "handle_release_commands",
        (
            "video-benchmark-run",
            "video-capabilities",
            "video-cost-ledger",
            "video-learning-report",
            "video-publish-gate",
            "video-recipe-capture",
            "video-review-decision",
            "video-review-package",
        ),
    ),
    (
        "handlers_revideo",
        "handle_revideo_commands",
        ("revideo-install", "revideo-materialize", "revideo-render", "revideo-render-job"),
    ),
    (
        "handlers_shorts",
        "handle_shorts_commands",
        ("shorts-package", "shorts-plan-create", "shorts-plan-show", "shorts-render", "shorts-review"),
    ),
    (
        "handlers_sound",
        "handle_sound_commands",
        (
            "sound-capabilities",
            "sound-master-render",
            "sound-mix-render",
            "sound-plan-validate",
            "sound-qa-asr",
            "sound-qa-loudness",
            "sound-voice-batch",
        ),
    ),
    (
        "handlers_inspection",
        "handle_inspection_commands",
        ("video-ingest", "video-inspect-temporal", "video-preflight"),
    ),
    (
        "handlers_workflow",
        "handle_workflow_commands",
        ("workflow-inspect", "workflow-plan", "workflow-render", "workflow-validate"),
    ),
    ("handlers_rescue", "handle_rescue_commands", ("rescue-inspect", "rescue-plan", "rescue-render")),
    (
        "handlers_postrescue",
        "handle_post_rescue_commands",
        (
            "composition-plan",
            "creative-autopilot-plan",
            "remote-egress-plan",
            "restoration-plan",
            "semantic-query",
            "semantic-timeline",
            "timeline-edit-plan",
            "visual-transform-plan",
        ),
    ),
    (
        "handlers_effects",
        "handle_effect_command",
        ("effect-chromatic-aberration", "effect-glow", "effect-noise", "effect-scanlines", "effect-vignette"),
    ),
    (
        "handlers_transitions",
        "handle_transition_command",
        ("transition-glitch", "transition-morph", "transition-pixelate"),
    ),
    (
        "handlers_composition",
        "handle_composition_command",
        (
            "composite-layers",
            "video-layout-grid",
            "video-layout-pip",
            "video-mograph-count",
            "video-mograph-progress",
            "video-text-animated",
        ),
    ),
    (
        "handlers_media",
        "handle_media_commands",
        (
            "apply-mask",
            "audio-waveform",
            "batch",
            "blur",
            "chroma-key",
            "color-grade",
            "compare-quality",
            "create-from-images",
            "detect-scenes",
            "export-frames",
            "filter",
            "generate-subtitles",
            "hls-segment",
            "normalize-audio",
            "overlay-video",
            "read-metadata",
            "repurpose",
            "repurpose-plan",
            "reverse",
            "split-screen",
            "stabilize",
            "template",
            "templates",
            "write-metadata",
        ),
    ),
    (
        "handlers_hyperframes",
        "handle_hyperframes_commands",
        (
            "hyperframes-add-block",
            "hyperframes-benchmark",
            "hyperframes-capture",
            "hyperframes-catalog",
            "hyperframes-compositions",
            "hyperframes-doctor",
            "hyperframes-info",
            "hyperframes-init",
            "hyperframes-inspect",
            "hyperframes-pipeline",
            "hyperframes-preview",
            "hyperframes-remove-background",
            "hyperframes-render",
            "hyperframes-snapshot",
            "hyperframes-still",
            "hyperframes-transcribe",
            "hyperframes-tts",
            "hyperframes-validate",
        ),
    ),
    (
        "handlers_ai",
        "handle_ai_commands",
        (
            "video-ai-color-grade",
            "video-ai-remove-silence",
            "video-ai-scene-detect",
            "video-ai-stem-separation",
            "video-ai-transcribe",
            "video-ai-upscale",
            "video-analyze",
        ),
    ),
    ("handlers_audio_mix", "handle_audio_mix_commands", ("duck-audio", "mix-audio")),
    ("handlers_motion_acceptance", "handle_motion_acceptance_commands", ("record-motion-acceptance",)),
    (
        "handlers_audio",
        "handle_audio_commands",
        (
            "audio-bed",
            "audio-compose",
            "audio-effects",
            "audio-preset",
            "audio-sequence",
            "audio-synthesize",
            "video-add-generated-audio",
            "video-audio-spatial",
        ),
    ),
    (
        "handlers_advanced",
        "handle_advanced_commands",
        (
            "release-checkpoint",
            "video-auto-chapters",
            "video-design-quality-check",
            "video-extract-frame",
            "video-fix-design-issues",
            "video-info-detailed",
            "video-quality-check",
        ),
    ),
    (
        "handlers_image",
        "handle_image_commands",
        (
            "image-analyze-product",
            "image-edit",
            "image-extract-colors",
            "image-generate-palette",
            "still-gate",
            "still-grade",
            "still-match",
            "still-package",
        ),
    ),
    (
        "handlers_intent",
        "handle_intent_commands",
        (
            "brand-kit",
            "cutfile-render",
            "cutfile-validate",
            "edit-session",
            "estimate",
            "hook-candidates",
            "init",
            "intent",
            "language-coverage",
            "metric-qc",
            "otio-export",
            "otio-import",
            "propose-broll",
            "propose-mutations",
            "publish-validate",
            "qc-narrative",
            "qc-vision",
            "review-decide",
            "review-run",
            "review-ui",
            "seek-frame",
            "translate-captions",
        ),
    ),
    ("handlers_theme", "handle_theme_command", ("theme",)),
)

COMMAND_TO_HANDLER: dict[str, tuple[str, str]] = {
    cmd: (module, func) for module, func, cmds in _HANDLER_SPECS for cmd in cmds
}


class _LazyConsole:
    """Defer rich/formatting import until console output is actually emitted."""

    def __init__(self, attr: str) -> None:
        self._attr = attr

    def print(self, *args: Any, **kwargs: Any) -> Any:
        from .cli import formatting

        return getattr(formatting, self._attr).print(*args, **kwargs)


console = _LazyConsole("console")
err_console = _LazyConsole("err_console")


# Import failures rendered for the console must not leak filesystem paths.
# Any whitespace-delimited token containing a path separator collapses to a
# placeholder; module names ("fcntl", "kinocut.server") carry no separators
# and survive untouched.
_PATH_TOKEN = re.compile(r"\S*[/\\]\S*")


def _import_mcp_server() -> Any:
    from .server import mcp

    return mcp


def _render_import_failure(exc: ImportError) -> str:
    """Render an import failure as literal text, free of paths and rich markup."""
    from rich.markup import escape

    text = _PATH_TOKEN.sub("[path]", f"{type(exc).__name__}: {exc}")
    return escape(text)


@contextlib.contextmanager
def _isolated_mcp_stdio():
    """Redirect fd 1 / sys.stdout to stderr before server import and yield the private JSON-RPC fd."""
    try:
        stdout_fd = sys.stdout.fileno()
        stderr_fd = sys.stderr.fileno()
    except (AttributeError, OSError, ValueError):
        yield None
        return
    import os

    proto_fd = os.dup(stdout_fd)
    saved_stdout = sys.stdout
    try:
        sys.stdout.flush()
        os.dup2(stderr_fd, stdout_fd)
        sys.stdout = sys.stderr
        yield proto_fd
    finally:
        with contextlib.suppress(OSError):
            os.dup2(proto_fd, stdout_fd)
        with contextlib.suppress(OSError):
            os.close(proto_fd)
        sys.stdout = saved_stdout


def _protocol_text_stream(raw_protocol: Any) -> Any:
    """Wrap the protocol descriptor for the SDK: UTF-8, and a line ends in one newline on every system.

    Left at its default, a text wrapper on Windows ends a line with ``\\r\\n``. The SDK's own stdio
    server writes ``\\n``, and so does this one.
    """
    import io

    return io.TextIOWrapper(raw_protocol, encoding="utf-8", newline="\n")


class _SdkCannotIsolateStdio(RuntimeError):
    """The mcp SDK does not expose the low-level server that isolated stdio mode hands the protocol to."""


def _run_mcp_stdio_isolated(mcp: Any, proto_fd: int | None = None) -> None:
    """Run the MCP stdio server over ``proto_fd`` when stdout is isolated, else over the inherited stdio.

    With isolation the protocol must leave through ``proto_fd`` and nothing else may. An SDK that
    does not expose its low-level server cannot be told where to write; running it anyway would
    answer the client on a descriptor nobody reads, which is a hang. That is refused instead.
    """
    lowlevel = getattr(mcp, "_lowlevel_server", None)
    if proto_fd is None:
        mcp.run()
        return
    if lowlevel is None:
        raise _SdkCannotIsolateStdio(
            "this mcp SDK does not expose the low-level server that isolated stdio mode needs; "
            "Kinocut is written against mcp 2.x"
        )
    import os
    import anyio
    from mcp.server.stdio import stdio_server

    async def _serve() -> None:
        raw_proto = os.fdopen(proto_fd, "wb", buffering=0, closefd=False)
        async with stdio_server(stdout=anyio.wrap_file(_protocol_text_stream(raw_proto))) as (
            read_stream,
            write_stream,
        ):
            await lowlevel.run(read_stream, write_stream, lowlevel.create_initialization_options())

    anyio.run(_serve)


def _installed_incompatible_mcp_version() -> str | None:
    """Return the installed ``mcp`` version when present and outside ``>=2.3,<3``."""
    import importlib.metadata
    import importlib.util
    import re

    if importlib.util.find_spec("mcp") is None:
        return None
    try:
        ver = importlib.metadata.version("mcp")
    except importlib.metadata.PackageNotFoundError:
        return None
    nums = [int(part) for part in re.findall(r"\d+", ver.split("+", 1)[0])[:2]]
    if len(nums) >= 2 and (2, 3) <= (nums[0], nums[1]) < (3, 0):
        return None
    return ver


def _run_mcp_mode(import_server: Callable[[], Any] = _import_mcp_server) -> None:
    """Start the MCP server, reporting import failures under their real cause.

    Only the genuine absence of the ``mcp`` package (a ``ModuleNotFoundError``)
    keeps the install hint. Any other import failure in the server tree
    previously masqueraded as a missing ``mcp`` package (#445), hiding the real
    error from users.
    """

    try:
        with _isolated_mcp_stdio() as proto_fd:
            mcp = import_server()
            from ._mcpb_observation import observe_mcp_run_boundary
            from .errors import MCPVideoError

            try:
                observe_mcp_run_boundary()
            except MCPVideoError:
                err_console.print("[red]MCP mode failed to start:[/red] supervised process observation failed.")
                sys.exit(1)
            _run_mcp_stdio_isolated(mcp, proto_fd)
    except _SdkCannotIsolateStdio as exc:
        err_console.print(f"[red]MCP mode failed to start:[/red] {exc}")
        sys.exit(1)
    except ValueError as exc:
        # Invalid KINOCUT_TOOLS configuration: surface selection raises
        # ValueError listing the allowed modes/profiles. Report it as a
        # teachable configuration error, never a raw traceback (#t_e3775201).
        err_console.print(f"[red]MCP mode failed to start:[/red] invalid tool-surface configuration: {exc}")
        err_console.print(
            "Retry with KINOCUT_TOOLS unset (curated default), 'core', 'all', or 'profile:<name>' "
            "(see kino doctor / the README tool-surface section).",
        )
        sys.exit(2)
    except ImportError as exc:
        missing = getattr(exc, "name", None)
        if isinstance(exc, ModuleNotFoundError) and (missing == "mcp" or str(missing).startswith("mcp.")):
            from ._install_hints import pip_install_hint

            incompatible = _installed_incompatible_mcp_version() if str(missing).startswith("mcp.") else None
            if incompatible is not None:
                err_console.print(
                    f"[red]MCP mode requires the 'mcp' package (mcp>=2.3,<3), but mcp {incompatible} is installed "
                    f"(missing module {missing!r}).[/red]\n"
                    "Upgrade with: [bold]pip install --upgrade 'mcp>=2.3,<3'[/bold]"
                )
            else:
                err_console.print(
                    f"[red]MCP mode requires the 'mcp' package.[/red]\nInstall with: [bold]{pip_install_hint(quoted=False)}[/bold]",
                )
        else:
            err_console.print(f"[red]MCP mode failed to start:[/red] {_render_import_failure(exc)}")
        sys.exit(1)


def _rewrite_namespaced_argv(argv: list[str]) -> list[str]:
    """Rewrite a namespaced ``group action`` argv prefix to the matching flat command.

    Scans ``argv`` (the tail past the program name) over the recognized global
    options — boolean ``-v``/``--verbose``/``--mcp``/``--version`` and the value-taking
    ``--format VALUE`` (also ``--format=VALUE``). When the first positional token is a
    namespace group whose following token resolves via
    :func:`kinocut.cli.namespaces.resolve_namespaced`, the ``(group, action)`` pair is
    replaced by the flat command name and every other token is preserved verbatim.
    Anything else — an unrecognized option, no action following the group, an unknown
    group/action, or an option value in the action slot — returns ``argv`` unchanged so
    argparse handles it natively. The flat command set is never modified.
    """

    from .cli.namespaces import resolve_namespaced

    i = 0
    n = len(argv)
    while i < n:
        arg = argv[i]
        if arg in _BOOLEAN_GLOBALS:
            i += 1
            continue
        if arg in _VALUE_GLOBALS:
            if i + 1 >= n:
                return argv  # malformed flag; defer to argparse
            i += 2
            continue
        if arg.startswith("--format=") or arg.startswith("--log-file="):
            i += 1
            continue
        if arg.startswith("-"):
            # Unknown option: never risk treating its value as the group.
            return argv
        if i + 1 >= n:
            return argv  # group present without a paired action
        flat = resolve_namespaced(arg, argv[i + 1])
        if flat is None:
            return argv  # unknown group/action — fall through unchanged
        return [*argv[:i], flat, *argv[i + 2 :]]
    return argv


def _try_fast_root_help(argv: list[str]) -> bool:
    """Handle pure top-level ``-h``/``--help`` without importing all 23 parser modules."""
    has_help = False
    i = 0
    n = len(argv)
    while i < n:
        arg = argv[i]
        if arg in {"-h", "--help"}:
            has_help = True
            i += 1
        elif arg in _BOOLEAN_GLOBALS:
            i += 1
        elif arg in _VALUE_GLOBALS:
            if i + 1 >= n:
                return False
            i += 2
        elif arg.startswith("--format=") or arg.startswith("--log-file="):
            i += 1
        else:
            return False
    if not has_help:
        return False
    build_root_parser().parse_args(argv)
    return True


def _try_fast_version(argv: list[str]) -> bool:
    """Handle pure ``--version`` invocations without loading subparsers or rich."""
    has_version = False
    verbose = False
    log_file: str | None = None
    i = 0
    n = len(argv)
    while i < n:
        arg = argv[i]
        if arg == "--version":
            has_version = True
            i += 1
        elif arg in {"-v", "--verbose"}:
            verbose = True
            i += 1
        elif arg in _BOOLEAN_GLOBALS:
            i += 1
        elif arg == "--format":
            if i + 1 >= n or argv[i + 1] not in _VALID_FORMATS:
                return False
            i += 2
        elif arg.startswith("--format="):
            if arg.split("=", 1)[1] not in _VALID_FORMATS:
                return False
            i += 1
        elif arg == "--log-file":
            if i + 1 >= n:
                return False
            log_file = argv[i + 1]
            i += 2
        elif arg.startswith("--log-file="):
            log_file = arg.split("=", 1)[1]
            i += 1
        else:
            return False
    if not has_version:
        return False
    _configure_logging(verbose=verbose, log_file=log_file)
    from . import __version__

    print(f"Kinocut {__version__}")
    return True


def _extract_command(argv: list[str]) -> str | None:
    """Return the first positional command token if unambiguous, else ``None``."""
    i = 0
    n = len(argv)
    while i < n:
        arg = argv[i]
        if arg in _BOOLEAN_GLOBALS:
            i += 1
            continue
        if arg in _VALUE_GLOBALS:
            if i + 1 >= n:
                return None
            i += 2
            continue
        if arg.startswith("--format=") or arg.startswith("--log-file="):
            i += 1
            continue
        if arg.startswith("-"):
            return None
        return arg
    return None


def _configure_logging(*, verbose: bool, log_file: str | None) -> None:
    """Attach structured DEBUG logging to stderr and/or a file."""
    if not verbose and not log_file:
        return
    fmt = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    if verbose:
        sh = logging.StreamHandler(sys.stderr)
        sh.setLevel(logging.DEBUG)
        sh.setFormatter(fmt)
        root.addHandler(sh)
    if log_file:
        fh = logging.FileHandler(log_file, encoding="utf-8")
        fh.setLevel(logging.DEBUG)
        fh.setFormatter(fmt)
        root.addHandler(fh)
        logger.debug("Structured logging enabled; file=%s verbose_stderr=%s", log_file, verbose)


def _dispatch_cli(args: object, *, use_json: bool) -> bool:
    command = getattr(args, "command", None)
    target = COMMAND_TO_HANDLER.get(command) if isinstance(command, str) else None
    if target is not None:
        module_name, func_name = target
        handler = getattr(importlib.import_module(f".cli.{module_name}", __package__), func_name)
        return bool(handler(args, use_json=use_json))
    for module_name, func_name, _cmds in _HANDLER_SPECS:
        handler = getattr(importlib.import_module(f".cli.{module_name}", __package__), func_name)
        if handler(args, use_json=use_json):
            return True
    return False


def _force_utf8_stdio() -> None:
    """Windows consoles default to a legacy code page; CLI text is Unicode.

    Help text and diagnostics contain non-ASCII characters (arrows, em dashes)
    that crash on cp1252 with ``EncodeError`` instead of rendering. Reconfigure
    to UTF-8 with replacement so output degrades gracefully everywhere (#447).
    """

    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        with contextlib.suppress(ValueError, OSError):
            reconfigure(encoding="utf-8", errors="replace")


def _emit_cli_error(exc: Exception, args: object, *, use_json: bool) -> None:
    """Render an uncaught CLI error in JSON or rich text mode."""
    if not use_json:
        from .cli.formatting import _format_error

        _format_error(exc, command=getattr(args, "command", None), arguments=vars(args))
        return
    from .errors import MCPVideoError, retry_context, retry_message
    from .request_log import redact_text

    if isinstance(exc, MCPVideoError):
        try:
            with retry_context(getattr(args, "command", "kino"), vars(args), cli=True):
                err_data = exc.to_dict()
        except Exception as dict_exc:
            logger.warning("MCPVideoError.to_dict() failed: %s", dict_exc)
            err_data = {
                "type": "internal_error",
                "code": "to_dict_failed",
                "message": retry_message(redact_text(str(exc)), "to_dict_failed"),
            }
        print(json.dumps({"success": False, "error": err_data}, indent=2), file=sys.stderr)
        return
    print(
        json.dumps(
            {
                "success": False,
                "error": {"type": "unknown", "message": retry_message(redact_text(str(exc)), "unknown")},
            },
            indent=2,
        ),
        file=sys.stderr,
    )


#: Commands that stay quiet however long they take: lookups, and the two a person opens to look at.
_NO_NOTICE_FOR = frozenset({"doctor", "info", "theme", "review-ui", "edit-session"})


def _notice_when_slow(args: Any, seconds: float) -> None:
    """Tell the desktop a long command finished (Omarchy notice, else libnotify), where there is one."""
    command = getattr(args, "command", None)
    if command is None or command in _NO_NOTICE_FOR or getattr(args, "mcp", False):
        return
    try:
        from .omarchy_native import notice_when_slow

        notice_when_slow(command, seconds)
    except Exception:  # noqa: S110 - a notice is a courtesy; it must never fail the command it reports on
        pass


def main() -> None:
    _force_utf8_stdio()
    raw_argv = sys.argv[1:]
    if _try_fast_version(raw_argv):
        return
    if _try_fast_root_help(raw_argv):
        return
    rewritten = _rewrite_namespaced_argv(raw_argv)
    command = _extract_command(rewritten)
    parser = build_fast_parser(command) if command in COMMAND_TO_PARSER_MODULE else build_parser()
    args = parser.parse_args(rewritten)

    _configure_logging(verbose=bool(getattr(args, "verbose", False)), log_file=getattr(args, "log_file", None))

    if args.version:
        from . import __version__

        print(f"Kinocut {__version__}")
        return

    if args.mcp or args.command is None:
        _run_mcp_mode()
        return

    from .cli.runner import resolve_use_json

    use_json = resolve_use_json(args.format, sys.stdout.isatty())

    started = time.monotonic()
    try:
        if args.command in {"doctor", "info"}:
            from .cli.handlers_core import handle_initial_command

            if handle_initial_command(args, use_json=use_json):
                return
        if args.command == "theme":
            from .cli.handlers_theme import handle_theme_command

            if handle_theme_command(args, use_json=use_json):
                return
        from .output_policy import output_operation

        with output_operation(args.allow_existing_output or getattr(args, "overwrite", False)):
            if _dispatch_cli(args, use_json=use_json):
                return

    except Exception as e:
        _emit_cli_error(e, args, use_json=use_json)
        sys.exit(1)
    finally:
        _notice_when_slow(args, time.monotonic() - started)


if __name__ == "__main__":
    main()
