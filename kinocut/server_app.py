"""Shared MCP server app and result helpers."""

from __future__ import annotations

import asyncio
import contextlib
from contextvars import ContextVar
import functools
import inspect
import json
from collections.abc import Callable
from importlib import metadata as _importlib_metadata
from typing import Any

import pydantic_core
from mcp.server.caching import CacheHint
from mcp.server.mcpserver import Context
from mcp.types import Icon

from .errors import MCPVideoError, retry_context
from .operation_results import _error_result as _error_result, _result as _result
from .server_tasks import _TaskMiddleware, _TaskStore
from .server_tool_contracts import _ContractMCPServer


def _product_version() -> str:
    """Return the real kinocut version for the MCP handshake.

    Prefers installed package metadata (the dist-info a user actually
    installed) and falls back to the source-tree ``__version__`` for
    uninstalled checkouts. Without this, the server would report the
    MCP SDK's version as ``serverInfo.version``, so clients and store listings
    could not see which kinocut release they are talking to.
    """
    try:
        return _importlib_metadata.version("kinocut")
    except _importlib_metadata.PackageNotFoundError:
        from . import __version__ as _source_version

        return _source_version


mcp = _ContractMCPServer(
    "kinocut",
    # Clients show the title in their server lists; the name stays the wire identifier.
    title="Kinocut",
    version=_product_version(),
    website_url="https://kinocut.dev/",
    icons=[
        Icon(src="https://kinocut.dev/img/brand/icon-512.png", mime_type="image/png", sizes=["512x512"]),
        Icon(src="https://kinocut.dev/favicon.svg", mime_type="image/svg+xml", sizes=["any"]),
    ],
    cache_hints={
        "tools/list": CacheHint(ttl_ms=300_000, scope="public"),
        "prompts/list": CacheHint(ttl_ms=300_000, scope="public"),
        "resources/list": CacheHint(ttl_ms=60_000, scope="private"),
        "resources/templates/list": CacheHint(ttl_ms=300_000, scope="public"),
    },
    instructions=(
        "Kinocut is a video editing MCP server. Default path: inspect (info/doctor) → "
        "plan (video_intent or cutfile) → render → quality check → human review. "
        "Do not publish without QC and a human gate. Prefer video_intent verbs over "
        "listing every tool. The default surface reaches every operation through the "
        "typed family tools (video_edit_ops, video_plan_ops, ...): pick the operation "
        "with list_operations, pass its exact arguments in params. "
        "Paths should be absolute. Output is auto-generated if omitted. "
        "Paths are on the machine running this server: if your shell cannot see "
        "an output, the server runs in a container or on another host, so inspect "
        "it with Kinocut tools instead of re-running the job locally."
    ),
)

# mcp 2.x wraps every inbound message in an OpenTelemetry span. Nothing leaves the
# process unless an exporter is installed, but Kinocut promises no telemetry in the
# core product path, so the middleware goes instead of staying dormant. Removing it
# from this list is the opt-out the SDK documents.
_lowlevel_server = getattr(mcp, "_lowlevel_server", None)
if _lowlevel_server is None or not isinstance(getattr(_lowlevel_server, "middleware", None), list):
    raise RuntimeError(
        "Kinocut requires mcp>=2.3,<3 exposing mcp._lowlevel_server.middleware; "
        "refusing to start with telemetry/result-text middleware disabled."
    )
_lowlevel_server.middleware[:] = [
    item
    for item in _lowlevel_server.middleware
    if type(item).__name__ != "OpenTelemetryMiddleware" and "otel" not in type(item).__module__.lower()
]


def _indented(text: str) -> str | None:
    """Return ``text`` as JSON indented by two spaces, or None when it is not the SDK's to indent.

    A refusal Kinocut writes itself goes out on one line, as it always has; the SDK serializes with
    pydantic-core, which leaves no space after a separator, so that line is never the SDK's.
    """
    try:
        value = json.loads(text)
    except ValueError:
        return None
    if text == json.dumps(value):
        return None
    return pydantic_core.to_json(value, fallback=str, indent=2).decode()


class _ResultText:
    """Indent the text the SDK writes beside a tool result, whichever mcp 2.x minor runs the server.

    The structured result is the same on every minor. The text beside it is not: mcp 2.3.0 indents
    it and 2.4.1 writes it on one line, while mcp 1.x, which 2.5.0 shipped with, indented it, so a
    client that reads the text would see different bytes on a system that ships the one than on a
    system that ships the other. Only that text is touched; a text Kinocut wrote keeps its form.
    """

    async def __call__(self, ctx: Any, call_next: Callable[[Any], Any]) -> Any:
        result = await call_next(ctx)
        if ctx.method != "tools/call" or not isinstance(result, dict) or result.get("structuredContent") is None:
            return result
        content = result.get("content")
        if not isinstance(content, list) or not content or not isinstance(content[0], dict):
            return result
        first = content[0]
        if first.get("type") != "text" or not isinstance(first.get("text"), str):
            return result
        text = _indented(first["text"])
        if text is None or text == first["text"]:
            return result
        return {**result, "content": [{**first, "text": text}, *content[1:]]}


_task_store = _TaskStore()
_lowlevel_server.middleware.insert(0, _ResultText())
_lowlevel_server.middleware.insert(0, _TaskMiddleware(mcp, _task_store, result_formatter=_indented))


def _validation_error(message: str, code: str = "invalid_parameter") -> dict[str, Any]:
    """Return a structured validation-error result for MCP tool handlers.

    Eliminates the repeated 5-line ``return _error_result(MCPVideoError(...))``
    pattern found in ~50+ server tool handlers.
    """
    return _error_result(MCPVideoError(message, error_type="validation_error", code=code))


_MCP_LOOP: ContextVar[asyncio.AbstractEventLoop | None] = ContextVar("kinocut_mcp_loop", default=None)
_PROGRESS_REPORTER: ContextVar[Callable[..., None] | None] = ContextVar("kinocut_progress_reporter", default=None)
_PROGRESS_STAGE: ContextVar[str | None] = ContextVar("kinocut_progress_stage", default=None)


@contextlib.contextmanager
def progress_stage(stage: str):
    """Label MCP progress notifications emitted within this block."""
    token = _PROGRESS_STAGE.set(stage)
    try:
        yield
    finally:
        _PROGRESS_STAGE.reset(token)


def _attach_media_metadata(res: Any, read_only_flag: bool) -> Any:
    if read_only_flag or not isinstance(res, dict):
        return res
    from .review_card import attach_review_metadata

    return attach_review_metadata(res)


async def _emit_progress(ctx: Any, percent: float, message: str) -> None:
    if ctx is None:
        return
    report_fn = getattr(ctx, "report_progress", None)
    if not callable(report_fn):
        return
    with contextlib.suppress(Exception):
        coro: Any = report_fn(percent, 100.0, message) if _accepts_message_arg(report_fn) else report_fn(percent, 100.0)
        await coro


def _wrap_delegated_tool(fn: Any) -> Any:
    """Wrap a family dispatcher with error handling without duplicating progress/review envelopes."""
    if inspect.iscoroutinefunction(fn):

        @functools.wraps(fn, assigned=(*functools.WRAPPER_ASSIGNMENTS, "__annotations__"))
        async def async_delegated(*args: Any, **kwargs: Any) -> dict[str, Any]:
            with retry_context(fn.__name__, kwargs):
                try:
                    return await fn(*args, **kwargs)
                except MCPVideoError as e:
                    return _error_result(e)
                except Exception as e:
                    return _error_result(e)

        return async_delegated

    @functools.wraps(fn, assigned=(*functools.WRAPPER_ASSIGNMENTS, "__annotations__"))
    def sync_delegated(*args: Any, **kwargs: Any) -> dict[str, Any]:
        with retry_context(fn.__name__, kwargs):
            try:
                return fn(*args, **kwargs)
            except MCPVideoError as e:
                return _error_result(e)
            except Exception as e:
                return _error_result(e)

    return sync_delegated


def _safe_tool(fn: Any) -> Any:
    """Decorator that wraps an MCP tool handler with standard error handling.

    Catches ``MCPVideoError`` and unexpected exceptions, returning structured
    error results via ``_error_result()``.  Preserves the original function
    signature so ``@mcp.tool()`` can introspect parameters correctly.

    Eliminates the repeated 4-line try/except wrapper found in ~85+ server
    tool handlers::

        try:
            ...
        except MCPVideoError as e:
            return _error_result(e)
        except Exception as e:
            return _error_result(e)
    """

    from .output_policy import with_output_policy

    delegates_envelope = bool(getattr(fn, "_kinocut_delegates_envelope", False))
    is_read_only = bool(getattr(fn, "_kinocut_read_only", False))
    fn = with_output_policy(fn)
    if delegates_envelope:
        return _wrap_delegated_tool(fn)
    if inspect.iscoroutinefunction(fn):

        @functools.wraps(fn, assigned=(*functools.WRAPPER_ASSIGNMENTS, "__annotations__"))
        async def async_wrapper(*args: Any, **kwargs: Any) -> dict[str, Any]:
            with retry_context(fn.__name__, kwargs):
                ctx = kwargs.get("ctx")
                reporter = None if is_read_only else _mcp_progress_reporter(ctx)
                token = _PROGRESS_REPORTER.set(reporter) if reporter is not None else None
                try:
                    if not is_read_only:
                        await _emit_progress(ctx, 0.0, "starting")
                    res = await fn(*args, **kwargs)
                    if not is_read_only and isinstance(res, dict) and res.get("success") is True:
                        await _emit_progress(ctx, 100.0, "complete")
                    return _attach_media_metadata(res, is_read_only)
                except MCPVideoError as e:
                    return _error_result(e)
                except Exception as e:
                    return _error_result(e)
                finally:
                    if token is not None:
                        _PROGRESS_REPORTER.reset(token)

        return async_wrapper

    @functools.wraps(fn, assigned=(*functools.WRAPPER_ASSIGNMENTS, "__annotations__"))
    def wrapper(*args: Any, **kwargs: Any) -> dict[str, Any]:
        with retry_context(fn.__name__, kwargs):
            reporter = None if is_read_only else _mcp_progress_reporter(kwargs.get("ctx"))
            token = _PROGRESS_REPORTER.set(reporter) if reporter is not None else None
            try:
                if reporter is not None:
                    reporter(0.0, "starting")
                res = fn(*args, **kwargs)
                if reporter is not None and isinstance(res, dict) and res.get("success") is True:
                    reporter(100.0, "complete")
                return _attach_media_metadata(res, is_read_only)
            except MCPVideoError as e:
                return _error_result(e)
            except Exception as e:
                return _error_result(e)
            finally:
                if token is not None:
                    _PROGRESS_REPORTER.reset(token)

    return wrapper


def _accepts_message_arg(fn: Any) -> bool:
    try:
        params = list(inspect.signature(fn).parameters.values())
    except (TypeError, ValueError):
        return False
    if any(p.kind is inspect.Parameter.VAR_POSITIONAL for p in params):
        return True
    positional = [
        p for p in params if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    return len(positional) >= 3


def _mcp_progress_reporter(ctx: Context | None) -> Callable[..., None] | None:
    """Bridge a sync engine ``on_progress(percent[, message])`` callback to MCP progress
    notifications.

    Works both from async tools (running on the event loop) and from sync tools
    offloaded to worker threads via ``_MCP_LOOP``. Progress reporting must never
    break a render — failures are swallowed.
    """
    if ctx is None:
        return None
    loop: asyncio.AbstractEventLoop | None = None
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = _MCP_LOOP.get()
    if loop is None:
        return None
    accepts_message = _accepts_message_arg(getattr(ctx, "report_progress", None))

    def report(percent: float, message: str | None = None) -> None:
        stage_msg = message if message is not None else _PROGRESS_STAGE.get()
        with contextlib.suppress(Exception):
            coro = (
                ctx.report_progress(percent, 100.0, stage_msg)
                if accepts_message and stage_msg is not None
                else ctx.report_progress(percent, 100.0)
            )
            asyncio.run_coroutine_threadsafe(coro, loop)

    report._kinocut_accepts_message = True  # type: ignore[attr-defined]
    return report
