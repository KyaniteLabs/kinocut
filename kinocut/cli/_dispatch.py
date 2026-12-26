"""Shared dispatch helpers for CLI command handlers."""

from __future__ import annotations

import inspect
from collections.abc import Callable, Mapping
from typing import Any

from . import common as _common
from . import formatting as _formatting
from . import runner as _runner

_DEFAULT_SPINNER = _common._with_spinner
_DEFAULT_PANEL = _formatting._format_path_panel
_DEFAULT_OUT = _runner._out


def _caller_globals() -> Mapping[str, Any]:
    frame = inspect.currentframe()
    try:
        cur = frame.f_back if frame is not None else None
        while cur is not None and cur.f_globals.get("__name__") == __name__:
            cur = cur.f_back
        return cur.f_globals if cur is not None else {}
    finally:
        del frame


def _resolve_hook(caller_globals: Mapping[str, Any], attr: str, owner: Any, default: Any) -> Any:
    local = caller_globals.get(attr)
    if local is not None and local is not default:
        return local
    return getattr(owner, attr)


def model_dict(result: Any) -> Any:
    """Serialize Pydantic results while leaving plain dicts/values untouched."""
    return result.model_dump() if hasattr(result, "model_dump") else result


def output_path_payload(result: Any) -> dict[str, Any]:
    """Wrap a returned output path in the standard CLI JSON envelope."""
    return {"success": True, "output_path": result}


def run_with_output(
    spinner_label: str,
    fn: Callable[..., Any],
    use_json: bool,
    *args: Any,
    formatter: Callable[[Any], Any] | None = None,
    json_transform: Callable[[Any], Any] | None = None,
    exit_on_fail: Callable[[Any], bool] | None = None,
    _globals: Mapping[str, Any] | None = None,
    **kwargs: Any,
) -> Any:
    """Run ``fn`` under a spinner, emit JSON/text output, and optionally exit 1."""
    cg = _caller_globals() if _globals is None else _globals
    spinner = _resolve_hook(cg, "_with_spinner", _common, _DEFAULT_SPINNER)
    emit = _resolve_hook(cg, "_out", _runner, _DEFAULT_OUT)
    result = spinner(spinner_label, fn, *args, **kwargs)
    emit(result, use_json, formatter, json_transform=json_transform)
    if exit_on_fail is not None and exit_on_fail(result):
        raise SystemExit(1)
    return result


def run_path_panel(
    spinner_label: str,
    panel_title: str,
    fn: Callable[..., Any],
    use_json: bool,
    *args: Any,
    **kwargs: Any,
) -> Any:
    """Run a path-producing command and format its panel or ``output_path`` JSON."""
    cg = _caller_globals()
    panel_fmt = _resolve_hook(cg, "_format_path_panel", _formatting, _DEFAULT_PANEL)
    return run_with_output(
        spinner_label,
        fn,
        use_json,
        *args,
        formatter=lambda res: panel_fmt(panel_title, res),
        json_transform=output_path_payload,
        _globals=cg,
        **kwargs,
    )
