"""Shared FastMCP app and result helpers."""

from __future__ import annotations

import asyncio
import contextlib
from contextvars import ContextVar
import functools
import inspect
from collections.abc import Callable
from importlib import metadata as _importlib_metadata
from typing import Any

import mcp.server.fastmcp.server as _fastmcp_server
from mcp.server.fastmcp import Context

from .errors import MCPVideoError, retry_context
from .operation_results import _error_result as _error_result, _result as _result
from .server_tool_contracts import _ContractFastMCP

# MCP 1.29 leaves Settings.lifespan as a forward reference. Rebuild it after the
# module is loaded so pydantic-settings 2.15 cannot emit warnings into JSON CLI stderr.
_fastmcp_server.Settings.model_rebuild(_types_namespace=vars(_fastmcp_server))


def _product_version() -> str:
    """Return the real kinocut version for the MCP handshake.

    Prefers installed package metadata (the dist-info a user actually
    installed) and falls back to the source-tree ``__version__`` for
    uninstalled checkouts. Without this, ``FastMCP`` reports the underlying
    MCP SDK version as ``serverInfo.version``, so clients and store listings
    cannot see which kinocut release they are talking to.
    """
    try:
        return _importlib_metadata.version("kinocut")
    except _importlib_metadata.PackageNotFoundError:
        from . import __version__ as _source_version

        return _source_version


mcp = _ContractFastMCP(
    "kinocut",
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

# FastMCP (mcp>=1.27,<2) does not forward a version to the lowlevel Server, so
# the handshake would report the MCP SDK's own version (e.g. "1.30.0") as
# serverInfo.version. The lowlevel Server reads ``version`` at connect time
# via ``create_initialization_options()``, so setting it here makes every
# client see the real kinocut release. The handshake test in tests/test_server.py
# guards this against SDK changes.
_lowlevel_server = getattr(mcp, "_mcp_server", None)
if _lowlevel_server is not None:
    _lowlevel_server.version = _product_version()


def _validation_error(message: str, code: str = "invalid_parameter") -> dict[str, Any]:
    """Return a structured validation-error result for MCP tool handlers.

    Eliminates the repeated 5-line ``return _error_result(MCPVideoError(...))``
    pattern found in ~50+ server tool handlers.
    """
    return _error_result(MCPVideoError(message, error_type="validation_error", code=code))


_MCP_LOOP: ContextVar[asyncio.AbstractEventLoop | None] = ContextVar("kinocut_mcp_loop", default=None)
_PROGRESS_REPORTER: ContextVar[Callable[[float], None] | None] = ContextVar("kinocut_progress_reporter", default=None)


def _attach_media_metadata(res: Any, read_only_flag: bool) -> Any:
    if read_only_flag or not isinstance(res, dict):
        return res
    from .review_card import attach_review_metadata

    return attach_review_metadata(res)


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

    is_read_only = bool(getattr(fn, "_kinocut_read_only", False))
    fn = with_output_policy(fn)
    if inspect.iscoroutinefunction(fn):

        @functools.wraps(fn, assigned=(*functools.WRAPPER_ASSIGNMENTS, "__annotations__"))
        async def async_wrapper(*args: Any, **kwargs: Any) -> dict[str, Any]:
            with retry_context(fn.__name__, kwargs):
                reporter = None if is_read_only else _mcp_progress_reporter(kwargs.get("ctx"))
                token = _PROGRESS_REPORTER.set(reporter) if reporter is not None else None
                try:
                    if reporter is not None:
                        reporter(0.0)
                    res = await fn(*args, **kwargs)
                    if reporter is not None and isinstance(res, dict) and res.get("success") is True:
                        reporter(100.0)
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
                    reporter(0.0)
                res = fn(*args, **kwargs)
                if reporter is not None and isinstance(res, dict) and res.get("success") is True:
                    reporter(100.0)
                return _attach_media_metadata(res, is_read_only)
            except MCPVideoError as e:
                return _error_result(e)
            except Exception as e:
                return _error_result(e)
            finally:
                if token is not None:
                    _PROGRESS_REPORTER.reset(token)

    return wrapper


def _mcp_progress_reporter(ctx: Context | None) -> Callable[[float], None] | None:
    """Bridge a sync engine ``on_progress(percent)`` callback to MCP progress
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

    def report(percent: float) -> None:
        with contextlib.suppress(Exception):
            asyncio.run_coroutine_threadsafe(ctx.report_progress(percent, 100.0), loop)

    return report
