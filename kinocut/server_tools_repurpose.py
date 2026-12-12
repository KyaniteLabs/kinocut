"""Content repurposing MCP tool registrations."""

from __future__ import annotations

import os
from typing import Any

from .ffmpeg_helpers import _validate_input_path
from .defaults import DEFAULT_QUALITY_GATE_SCORE
from .server_app import _result, _safe_tool, mcp


@mcp.tool()
@_safe_tool
def video_repurpose_plan(
    input_path: str,
    output_dir: str | None = None,
    platforms: list[str] | None = None,
) -> dict[str, Any]:
    """Create a dry-run local repurposing manifest for platform-ready assets."""
    input_path = _validate_input_path(input_path)
    from .engine_repurpose import repurpose_plan

    return _result(repurpose_plan(input_path, output_dir=output_dir, platforms=platforms))


@mcp.tool()
@_safe_tool
def video_repurpose(
    input_path: str,
    output_dir: str | None = None,
    platforms: list[str] | None = None,
    include_release_checkpoint: bool = True,
    min_score: float = DEFAULT_QUALITY_GATE_SCORE,
    start_job: bool = True,
    moment_selection_record_id: str | None = None,
) -> dict[str, Any]:
    """Submit one durable projectstore repurpose job for platform clips.

    The worker applies the requested release checkpoint policy before success.
    Submission acknowledges queued/running work, not quality or human acceptance.
    """
    input_path = _validate_input_path(input_path)
    from .paths import _auto_output_dir
    from .projectstore.repurpose import durable_repurpose

    project_dir = output_dir or _auto_output_dir(input_path, "repurpose-project")
    abs_project_dir = os.path.abspath(project_dir)
    payload = durable_repurpose(
        input_path,
        project_dir,
        platforms=platforms,
        start=start_job,
        moment_selection_record_id=moment_selection_record_id,
        include_release_checkpoint=include_release_checkpoint,
        min_score=min_score,
    )
    if isinstance(payload, dict):
        payload.setdefault("project_dir", abs_project_dir)
        for clip in payload.get("clips") or ():
            if isinstance(clip, dict):
                if isinstance(clip.get("output"), str) and "output_path" not in clip:
                    clip["output_path"] = os.path.abspath(os.path.join(abs_project_dir, clip["output"]))
                if isinstance(clip.get("receipt_ref"), str) and "receipt_path" not in clip:
                    clip["receipt_path"] = os.path.abspath(os.path.join(abs_project_dir, clip["receipt_ref"]))
    return _result(payload)
