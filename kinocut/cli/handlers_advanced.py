"""CLI handlers for quality, info, and advanced analysis commands."""

from __future__ import annotations

from typing import Any

from ._dispatch import model_dict, output_path_payload, run_with_output
from .common import _with_spinner as _with_spinner
from .formatting import (
    _format_auto_chapters,
    _format_design_quality,
    _format_fix_design_issues,
    _format_quality_check,
    _format_release_checkpoint_text,
    _format_thumbnail_text,
    _format_video_info_detailed,
)
from .runner import CommandRunner, _out as _out, engine_cmd


def _chapter_dict(chapter: Any) -> dict[str, Any]:
    if isinstance(chapter, (list, tuple)):
        return {"timestamp": chapter[0], "description": chapter[1]}
    return {"timestamp": chapter.get("timestamp", ""), "description": chapter.get("description", "")}


def _register_analysis_command_handlers(runner: CommandRunner) -> None:
    """Register chapter/frame/info and release-checkpoint handlers."""

    def _auto_chapters(a, j):
        from ..effects_engine import auto_chapters

        run_with_output(
            "Detecting chapters...",
            auto_chapters,
            j,
            a.input,
            threshold=a.threshold,
            formatter=_format_auto_chapters,
            json_transform=lambda r: {"chapters": [_chapter_dict(c) for c in r]},
        )

    def _info_detailed(a, j):
        from ..effects_engine import video_info_detailed

        run_with_output(
            "Getting detailed info...", video_info_detailed, j, a.input, formatter=_format_video_info_detailed
        )

    def _release_checkpoint(a, j):
        # Pure passthrough of the MCP video_release_checkpoint tool (same
        # validations, hard gate, artifacts, and result shape — no logic here).
        from ..server_tools_ai import video_release_checkpoint

        run_with_output(
            "Running release checkpoint...",
            video_release_checkpoint,
            j,
            a.input,
            output_dir=a.output_dir,
            min_score=a.min_score,
            frame_count=a.frame_count,
            require_audio=a.require_audio,
            profile=a.profile,
            profile_reason=a.profile_reason,
            formatter=_format_release_checkpoint_text,
            exit_on_fail=lambda r: not r.get("success", False),
        )

    runner.register("video-auto-chapters", _auto_chapters)
    runner.register(
        "video-extract-frame",
        engine_cmd(
            "mcp_video.engine:thumbnail",
            "Extracting frame...",
            "input",
            formatter=_format_thumbnail_text,
            timestamp="timestamp",
            output_path="output",
        ),
    )
    runner.register("video-info-detailed", _info_detailed)
    runner.register("release-checkpoint", _release_checkpoint)


def _register_quality_command_handlers(runner: CommandRunner) -> None:
    """Register quality and design-quality handlers."""

    def _quality_check(a, j):
        from ..quality_guardrails import quality_check

        run_with_output(
            "Running quality check...",
            quality_check,
            j,
            a.input,
            fail_on_warning=a.fail_on_warning,
            profile=a.profile,
            formatter=_format_quality_check,
            exit_on_fail=lambda r: a.fail_on_warning and not r.get("all_passed", False),
        )

    def _design_quality(a, j):
        from ..design_quality import design_quality_check

        run_with_output(
            "Running design quality check...",
            design_quality_check,
            j,
            a.input,
            auto_fix=a.auto_fix,
            strict=a.strict,
            formatter=_format_design_quality,
            json_transform=model_dict,
        )

    def _fix_design(a, j):
        from ..design_quality import fix_design_issues

        run_with_output(
            "Fixing design issues...",
            fix_design_issues,
            j,
            a.input,
            a.output,
            formatter=_format_fix_design_issues,
            json_transform=output_path_payload,
        )

    runner.register("video-quality-check", _quality_check)
    runner.register("video-design-quality-check", _design_quality)
    runner.register("video-fix-design-issues", _fix_design)


def handle_advanced_commands(args: Any, *, use_json: bool) -> bool:
    """Handle quality, info, and advanced analysis commands extracted from the main dispatcher."""
    runner = CommandRunner(args, use_json)
    _register_analysis_command_handlers(runner)
    _register_quality_command_handlers(runner)
    return runner.dispatch()
