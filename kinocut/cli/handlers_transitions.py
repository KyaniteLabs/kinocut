"""CLI handlers for transition commands."""

from __future__ import annotations

from typing import Any

from ._dispatch import run_path_panel
from .common import _with_spinner as _with_spinner
from .formatting import _format_path_panel as _format_path_panel
from .runner import CommandRunner, _out as _out


def _run_transition(name: str, label: str, title: str, a: Any, j: bool, **kwargs: Any) -> None:
    from .. import transitions_engine

    run_path_panel(
        label,
        title,
        getattr(transitions_engine, name),
        j,
        a.clip1,
        a.clip2,
        a.output,
        duration=a.duration,
        **kwargs,
    )


def handle_transition_command(args: Any, *, use_json: bool) -> bool:
    """Handle transition commands extracted from the main dispatcher."""
    runner = CommandRunner(args, use_json)
    runner.register(
        "transition-glitch",
        lambda a, j: _run_transition(
            "transition_glitch", "Applying glitch transition...", "Glitch transition", a, j, intensity=a.intensity
        ),
    )
    runner.register(
        "transition-morph",
        lambda a, j: _run_transition(
            "transition_morph", "Applying morph transition...", "Morph transition", a, j, mesh_size=a.mesh_size
        ),
    )
    runner.register(
        "transition-pixelate",
        lambda a, j: _run_transition(
            "transition_pixelate",
            "Applying pixelate transition...",
            "Pixelate transition",
            a,
            j,
            pixel_size=a.pixel_size,
        ),
    )
    return runner.dispatch()
