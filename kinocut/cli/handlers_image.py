"""CLI handlers for image analysis commands."""

from __future__ import annotations

from typing import Any

from ._dispatch import model_dict, run_with_output
from .common import _with_spinner as _with_spinner
from .formatting import (
    _format_analyze_product,
    _format_extract_colors,
    _format_generate_palette,
)
from .runner import CommandRunner, _out as _out


def _register_color_commands(runner: CommandRunner) -> None:
    """Register image color extraction, palette, and product analysis commands."""

    def _extract_colors(a, j):
        from ..image_engine import extract_colors

        run_with_output(
            "Extracting colors...",
            extract_colors,
            j,
            a.input,
            n_colors=a.n_colors,
            formatter=_format_extract_colors,
            json_transform=model_dict,
        )

    def _generate_palette(a, j):
        from ..image_engine import generate_palette

        run_with_output(
            "Generating palette...",
            generate_palette,
            j,
            a.input,
            harmony=a.harmony,
            n_colors=a.n_colors,
            formatter=lambda res: _format_generate_palette(res, a.harmony),
            json_transform=model_dict,
        )

    def _analyze_product(a, j):
        from ..image_engine import analyze_product

        run_with_output(
            "Analyzing product...",
            analyze_product,
            j,
            a.input,
            use_ai=a.use_ai,
            n_colors=a.n_colors,
            formatter=_format_analyze_product,
            json_transform=model_dict,
        )

    runner.register("image-extract-colors", _extract_colors)
    runner.register("image-generate-palette", _generate_palette)
    runner.register("image-analyze-product", _analyze_product)


def _register_still_commands(runner: CommandRunner) -> None:
    """Register still match, grade, and gate commands."""

    def _still_match(a, j):
        from ..still_plates import still_match

        run_with_output(
            "Matching stills to hero...",
            still_match,
            j,
            hero=a.hero,
            inputs=list(a.inputs),
            output_dir=a.output_dir,
            formatter=lambda res: f"still-match ok → {res.get('output_dir')} ({len(res.get('outputs', []))} files)",
        )

    def _still_grade(a, j):
        from ..still_plates import still_grade

        run_with_output(
            "Grading stills...",
            still_grade,
            j,
            inputs=list(a.inputs),
            output_dir=a.output_dir,
            hero=getattr(a, "hero", None),
            lut_path=getattr(a, "lut_path", None),
            signal_mode=bool(getattr(a, "signal_mode", False)),
            formatter=lambda res: f"still-grade stages={res.get('stages')} → {res.get('output_dir')}",
        )

    def _still_gate(a, j):
        from ..still_plates import still_gate

        run_with_output(
            "Gating still package...",
            still_gate,
            j,
            inputs=list(a.inputs),
            output_dir=a.output_dir,
            formatter=lambda res: f"still-gate {'PASS' if res.get('passed') else 'FAIL'} → {res.get('contact_sheet')}",
            exit_on_fail=lambda res: not res.get("passed"),
        )

    runner.register("still-match", _still_match)
    runner.register("still-grade", _still_grade)
    runner.register("still-gate", _still_gate)


def _register_still_workflow_commands(runner: CommandRunner) -> None:
    """Register image-edit and still-package workflow commands."""

    def _image_edit(a, j):
        from ..still_plates import image_edit

        run_with_output(
            "Editing still toward establish...",
            image_edit,
            j,
            source=a.source,
            reference=a.reference,
            intent=a.intent,
            output_dir=a.output_dir,
            prefer=getattr(a, "prefer", "edit"),
            allow_paid_gen=bool(getattr(a, "allow_paid_gen", False)),
            dry_run=bool(getattr(a, "dry_run", False)),
            formatter=lambda res: f"image-edit {res.get('status')} dry_run={res.get('dry_run')}",
        )

    def _still_package(a, j):
        from ..still_plates import still_package

        run_with_output(
            "Running still package workflow...",
            still_package,
            j,
            establish=a.establish,
            beats=list(a.beats),
            output_dir=a.output_dir,
            apply_grade=not bool(getattr(a, "no_grade", False)),
            lut_path=getattr(a, "lut_path", None),
            signal_mode=bool(getattr(a, "signal_mode", False)),
            dry_run=bool(getattr(a, "dry_run", False)),
            formatter=lambda res: f"still-package {res.get('status')} → {res.get('output_dir')}",
            exit_on_fail=lambda res: not res.get("dry_run") and not res.get("passed", True),
        )

    runner.register("image-edit", _image_edit)
    runner.register("still-package", _still_package)


def handle_image_commands(args: Any, *, use_json: bool) -> bool:
    """Handle image analysis commands extracted from the main dispatcher."""
    runner = CommandRunner(args, use_json)
    _register_color_commands(runner)
    _register_still_commands(runner)
    _register_still_workflow_commands(runner)
    return runner.dispatch()
