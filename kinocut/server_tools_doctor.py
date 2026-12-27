"""Core MCP environment doctor."""

from __future__ import annotations

from typing import Any

from mcp.types import ToolAnnotations

from .output_policy import read_only
from .server_app import _result, _safe_tool, _validation_error, mcp


@mcp.tool(
    annotations=ToolAnnotations(
        read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False
    )
)
@_safe_tool
@read_only
def video_doctor(
    workload: str | None = None,
    plan_path: str | None = None,
) -> dict[str, Any]:
    """Return a read-only JSON readiness verdict for the next video job.

    Args:
        workload: Optional workload profile: repurpose, subtitles,
            offline-transcription, hardware-export, or plan.
        plan_path: Optional path to a saved JSON plan when ``workload='plan'``.
    """
    from .doctor import VALID_DOCTOR_WORKLOADS, run_diagnostics, run_workload_diagnostics

    if workload is None and plan_path is None:
        # The report travels to whoever asked for it. A machine's directory
        # layout is the operator's, not the reader's.
        return _result(run_diagnostics(include_paths=False))
    target_workload = workload or "plan"
    if target_workload not in VALID_DOCTOR_WORKLOADS:
        return _validation_error(f"Invalid workload: must be one of {list(VALID_DOCTOR_WORKLOADS)}")
    return _result(run_workload_diagnostics(target_workload, plan_path=plan_path, include_paths=False))
