"""Shared dispatch helpers for CLI command handlers."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .common import _with_spinner
from .formatting import _format_path_panel
from .runner import _out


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
    **kwargs: Any,
) -> Any:
    """Run ``fn`` under a spinner, emit JSON/text output, and optionally exit 1."""
    result = _with_spinner(spinner_label, fn, *args, **kwargs)
    _out(result, use_json, formatter, json_transform=json_transform)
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
    return run_with_output(
        spinner_label,
        fn,
        use_json,
        *args,
        formatter=lambda res: _format_path_panel(panel_title, res),
        json_transform=output_path_payload,
        **kwargs,
    )
