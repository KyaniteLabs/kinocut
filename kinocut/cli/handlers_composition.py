"""CLI handlers for motion graphics and layout commands."""

from __future__ import annotations

from typing import Any

from ._dispatch import model_dict, run_path_panel, run_with_output
from .common import _parse_json_arg, _with_spinner as _with_spinner
from .formatting import (
    _format_composite_layers_text,
    _format_path_panel as _format_path_panel,
)
from .runner import CommandRunner, _out as _out


def _register_mograph_commands(runner: CommandRunner) -> None:
    """Register motion-graphics commands (animated text, counter, progress bar)."""

    def _text_animated(a, j):
        from ..effects_engine import text_animated

        run_path_panel(
            "Adding animated text...",
            f"Animated text ({a.animation})",
            text_animated,
            j,
            a.input,
            a.text,
            a.output,
            animation=a.animation,
            font=a.font,
            size=a.size,
            color=a.color,
            position=a.position,
            start=a.start,
            duration=a.duration,
            typewriter_speed=getattr(a, "typewriter_speed", 0.08),
        )

    def _mograph_count(a, j):
        from ..effects_engine import mograph_count

        style = _parse_json_arg(a.style, "style", json_mode=j) if a.style else None
        run_path_panel(
            "Generating counter...",
            f"Counter ({a.start}-{a.end})",
            mograph_count,
            j,
            a.start,
            a.end,
            a.duration,
            a.output,
            style=style,
            fps=a.fps,
        )

    def _mograph_progress(a, j):
        from ..effects_engine import mograph_progress

        run_path_panel(
            "Generating progress animation...",
            f"Progress bar ({a.style})",
            mograph_progress,
            j,
            a.duration,
            a.output,
            style=a.style,
            color=a.color,
            track_color=a.track_color,
            fps=a.fps,
        )

    runner.register("video-text-animated", _text_animated)
    runner.register("video-mograph-count", _mograph_count)
    runner.register("video-mograph-progress", _mograph_progress)


def _register_layout_commands(runner: CommandRunner) -> None:
    """Register layout commands (grid and picture-in-picture)."""

    def _layout_grid(a, j):
        from ..effects_engine import layout_grid

        run_path_panel(
            "Creating grid layout...",
            f"Grid layout ({a.layout})",
            layout_grid,
            j,
            a.inputs,
            a.layout,
            a.output,
            gap=a.gap,
            padding=a.padding,
            background=a.background,
        )

    def _layout_pip(a, j):
        from ..effects_engine import layout_pip

        run_path_panel(
            "Creating PIP layout...",
            f"PIP ({a.position})",
            layout_pip,
            j,
            a.main,
            a.pip,
            a.output,
            position=a.position,
            size=a.size,
            margin=a.margin,
            border=a.border,
            border_color=a.border_color,
            border_width=a.border_width,
            rounded_corners=a.rounded_corners,
        )

    runner.register("video-layout-grid", _layout_grid)
    runner.register("video-layout-pip", _layout_pip)


def _register_composite_commands(runner: CommandRunner) -> None:
    """Register the composite-layers command."""

    def _composite_layers(a, j):
        from ..engine_composite_layers import composite_layers

        run_with_output(
            "Compositing layers...",
            composite_layers,
            j,
            a.spec,
            output_path=a.output,
            save_layer_plan=a.save_layer_plan,
            dry_run=a.dry_run,
            formatter=_format_composite_layers_text,
            json_transform=model_dict,
        )

    runner.register("composite-layers", _composite_layers)


def handle_composition_command(args: Any, *, use_json: bool) -> bool:
    """Handle motion graphics and layout commands extracted from main."""
    runner = CommandRunner(args, use_json)
    _register_mograph_commands(runner)
    _register_layout_commands(runner)
    _register_composite_commands(runner)
    return runner.dispatch()
