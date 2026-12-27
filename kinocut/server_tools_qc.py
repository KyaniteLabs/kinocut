"""MCP tool registrations for closed-world quality control and release checkpoints."""

from __future__ import annotations

from typing import Any

from mcp.types import ToolAnnotations

from .defaults import DEFAULT_QUALITY_GATE_SCORE
from .errors import MCPVideoError
from .ffmpeg_helpers import _validate_input_path
from .output_policy import read_only
from .quality_profiles import QUALITY_PROFILES
from .server_app import _error_result, _result, _safe_tool, _validation_error, mcp
from .validation_errors import rejected_value


@mcp.tool(
    annotations=ToolAnnotations(
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    )
)
@_safe_tool
@read_only
def video_quality_check(
    input_path: str,
    fail_on_warning: bool = False,
    profile: str = "default",
) -> dict[str, Any]:
    """Run visual quality checks on a video.

    Analyzes brightness, contrast, saturation, audio levels,
    and color balance. Returns quality scores and recommendations.

    Args:
        input_path: Absolute path to video file
        fail_on_warning: If True, treat warnings as failures
        profile: Content profile for the picture heuristics: default (camera
            footage), dark-grade (footage graded dark on purpose),
            ui-capture-dark or ui-capture-light. Recorded in the report.
    """
    if profile not in QUALITY_PROFILES:
        return _validation_error(
            f"Invalid profile: must be one of {sorted(QUALITY_PROFILES)}, got {rejected_value(profile)}"
        )
    input_path = _validate_input_path(input_path)
    from .quality_guardrails import quality_check

    report = quality_check(input_path, fail_on_warning, profile=profile)
    if fail_on_warning and not report.get("all_passed", False):
        return _error_result(
            MCPVideoError(
                f"Quality gate failed: score {float(report.get('overall_score') or 0.0)} below release threshold",
                error_type="quality_error",
                code="quality_gate_failed",
                suggested_action={
                    "auto_fix": False,
                    "description": (
                        "Inspect storyboard/thumbnail, fix visual/audio issues, then rerun quality checks."
                    ),
                },
            )
        )
    return _result(report)


@mcp.tool(
    annotations=ToolAnnotations(
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=False,
        open_world_hint=False,
    )
)
@_safe_tool
def video_release_checkpoint(
    input_path: str,
    output_dir: str | None = None,
    min_score: float = DEFAULT_QUALITY_GATE_SCORE,
    frame_count: int = 6,
    require_audio: bool = True,
    profile: str = "default",
    profile_reason: str | None = None,
) -> dict[str, Any]:
    """Create preview artifacts only after the video passes quality gates.

    Use this before publishing or chaining more polish effects. It runs a hard
    quality gate, then writes a thumbnail and storyboard for human inspection.
    A video with no audio stream fails the gate unless ``require_audio`` is
    explicitly disabled. ``profile`` (default, dark-grade,
    ui-capture-dark, ui-capture-light) picks the picture heuristics and is
    recorded in the checkpoint; under a non-default profile its relaxed bands
    are hard limits. If the cut would fail under the default profile, another
    profile passes only with
    ``profile_reason`` saying why it fits; the reason is kept in the report.
    """
    if profile not in QUALITY_PROFILES:
        return _validation_error(
            f"Invalid profile: must be one of {sorted(QUALITY_PROFILES)}, got {rejected_value(profile)}"
        )
    if min_score < 0 or min_score > 100:
        return _validation_error(f"min_score must be 0-100, got {min_score}")
    if frame_count < 1:
        return _validation_error(f"frame_count must be at least 1, got {frame_count}")
    input_path = _validate_input_path(input_path)
    from .engine_release_checkpoint import release_checkpoint

    return _result(
        release_checkpoint(input_path, output_dir, min_score, frame_count, require_audio, profile, profile_reason)
    )


@mcp.tool(
    annotations=ToolAnnotations(
        read_only_hint=False,
        destructive_hint=True,
        idempotent_hint=False,
        open_world_hint=False,
    )
)
@_safe_tool
def video_design_quality_check(
    input_path: str,
    auto_fix: bool = False,
    strict: bool = False,
) -> dict[str, Any]:
    """Run comprehensive design quality analysis on a video.

    Checks layout, typography, color, motion, and composition quality.
    Can automatically fix issues where possible.

    Args:
        input_path: Absolute path to video file
        auto_fix: If True, automatically apply fixes
        strict: If True, treat warnings as errors
    """
    input_path = _validate_input_path(input_path)
    from .design_quality import design_quality_check

    return _result(design_quality_check(input_path, auto_fix=auto_fix, strict=strict))
