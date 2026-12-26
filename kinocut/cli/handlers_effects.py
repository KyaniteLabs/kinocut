"""CLI handlers for visual effect commands."""

from __future__ import annotations

from typing import Any

from ._dispatch import run_path_panel
from .common import _auto_output, _with_spinner as _with_spinner
from .formatting import _format_path_panel as _format_path_panel
from .runner import CommandRunner, _out as _out


def _run_effect(
    name: str,
    label: str,
    title: str,
    suffix: str,
    a: Any,
    j: bool,
    **kwargs: Any,
) -> None:
    from .. import effects_engine

    out = a.output or _auto_output(a.input, suffix)
    run_path_panel(label, title, getattr(effects_engine, name), j, a.input, out, **kwargs)


def handle_effect_command(args: Any, *, use_json: bool) -> bool:
    """Handle visual effect commands extracted from the main dispatcher."""
    runner = CommandRunner(args, use_json)
    runner.register(
        "effect-vignette",
        lambda a, j: _run_effect(
            "effect_vignette",
            "Applying vignette...",
            "Vignette applied",
            "vignette",
            a,
            j,
            intensity=a.intensity,
            radius=a.radius,
            smoothness=a.smoothness,
        ),
    )
    runner.register(
        "effect-glow",
        lambda a, j: _run_effect(
            "effect_glow",
            "Applying glow...",
            "Glow applied",
            "glow",
            a,
            j,
            intensity=a.intensity,
            radius=a.radius,
            threshold=a.threshold,
        ),
    )
    runner.register(
        "effect-noise",
        lambda a, j: _run_effect(
            "effect_noise",
            "Applying noise...",
            "Noise applied",
            "noise",
            a,
            j,
            intensity=a.intensity,
            mode=a.mode,
            animated=not a.static,
        ),
    )
    runner.register(
        "effect-scanlines",
        lambda a, j: _run_effect(
            "effect_scanlines",
            "Applying scanlines...",
            "Scanlines applied",
            "scanlines",
            a,
            j,
            line_height=a.line_height,
            opacity=a.opacity,
            flicker=a.flicker,
        ),
    )
    runner.register(
        "effect-chromatic-aberration",
        lambda a, j: _run_effect(
            "effect_chromatic_aberration",
            "Applying chromatic aberration...",
            "Chromatic aberration applied",
            "chromatic",
            a,
            j,
            intensity=a.intensity,
            angle=a.angle,
        ),
    )
    return runner.dispatch()
