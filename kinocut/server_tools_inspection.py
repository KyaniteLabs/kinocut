"""MCP adapters for content-addressed inspection operations."""

from __future__ import annotations

from typing import Any

from mcp.types import ToolAnnotations

from .output_policy import read_only
from .server_app import _result, _safe_tool, mcp


@mcp.tool()
@_safe_tool
def video_ingest(
    project_dir: str,
    source_path: str,
    lineage: dict[str, Any] | None = None,
    usage_rights_status: str = "unknown",
    usage_rights_evidence_ref: str | None = None,
) -> dict[str, Any]:
    """Ingest immutable source bytes into an existing or new private project."""
    from .aivideo.surfaces import run_inspection_operation

    return _result(
        run_inspection_operation(
            "ingest",
            project_dir,
            source_path=source_path,
            lineage=lineage,
            usage_rights_status=usage_rights_status,
            usage_rights_evidence_ref=usage_rights_evidence_ref,
        )
    )


@mcp.tool()
@_safe_tool
def video_preflight(project_dir: str, asset_id: str) -> dict[str, Any]:
    """Run unified technical, loudness, color, and decode preflight."""
    from .aivideo.surfaces import run_inspection_operation

    return _result(run_inspection_operation("preflight", project_dir, asset_id=asset_id))


@mcp.tool()
@_safe_tool
def video_inspect_temporal(
    project_dir: str,
    asset_id: str,
    declared_regions: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build and persist the complete deterministic temporal evidence package."""
    from .aivideo.surfaces import run_inspection_operation

    return _result(
        run_inspection_operation(
            "inspect_temporal",
            project_dir,
            asset_id=asset_id,
            declared_regions=declared_regions,
        )
    )


# Note for K24-5 integration: register "video_job_status" into
# kinocut/tool_registry.py (TOOL_NAMES_BY_MODULE["server_tools_inspection"],
# which places it in closed-world video_qc_ops) and operation_aliases.py,
# then regenerate the MCP surface baseline.
@mcp.tool(
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
)
@_safe_tool
@read_only
def video_job_status(project_dir: str, job_id: str) -> dict[str, Any]:
    """Read durable render/repurpose job progress and output clip readiness without modifying state."""
    import json
    from pathlib import Path, PurePosixPath

    from .projectstore.render_jobs import (
        _load_receipt,
        job_receipt_path,
        job_spec_path,
        render_job_status,
    )
    from .projectstore.store import open_project, safe_target

    project = open_project(project_dir)
    status_info = render_job_status(project, job_id)
    receipt = _load_receipt(project, job_id, strict=True) or {}
    raw_steps = receipt.get("steps")
    steps = [s for s in raw_steps if isinstance(s, dict)] if isinstance(raw_steps, list) else []
    completed_steps = sum(1 for s in steps if s.get("status") == "completed")
    stage_total = status_info.get("stage_total") or 0
    total_steps = max(len(steps), int(stage_total))
    if total_steps > 0:
        percent = round(min(100.0, (completed_steps / total_steps) * 100.0), 1)
    elif status_info.get("status") in {"completed", "succeeded", "done"}:
        percent = 100.0
    else:
        percent = 0.0

    spec_file = job_spec_path(project, job_id)
    receipt_file = job_receipt_path(project, job_id)
    job_dir = spec_file.parent
    clips: list[dict[str, Any]] = []
    if spec_file.is_file():
        spec_data = json.loads(spec_file.read_text(encoding="utf-8"))
        outputs = spec_data.get("outputs") if isinstance(spec_data, dict) else None
        if isinstance(outputs, dict):
            for out_id, out_cfg in outputs.items():
                if not isinstance(out_cfg, dict) or not isinstance(out_cfg.get("path"), str):
                    continue
                rel_out = out_cfg["path"]
                abs_out = (job_dir / rel_out).resolve()
                # Ensure path stays inside project root.
                rel_to_proj = abs_out.relative_to(project.root.resolve())
                safe_out = safe_target(project, PurePosixPath(rel_to_proj.as_posix()))
                exists = safe_out.is_file()
                clip_entry: dict[str, Any] = {
                    "output_id": out_id,
                    "platform": Path(rel_out).stem,
                    "output": rel_to_proj.as_posix(),
                    "output_path": str(safe_out),
                    "receipt_path": str(receipt_file.resolve()),
                    "exists": exists,
                }
                if exists:
                    clip_entry["media_line"] = f"MEDIA:{safe_out}"
                clips.append(clip_entry)

    payload: dict[str, Any] = {
        "success": True,
        "operation": "video_job_status",
        "project_dir": str(project.root.resolve()),
        "job_id": status_info["job_id"],
        "status": status_info["status"],
        "stage": status_info["stage"],
        "stage_index": status_info["stage_index"],
        "stage_total": status_info["stage_total"],
        "steps": steps,
        "completed_steps": completed_steps,
        "total_steps": total_steps,
        "percent": percent,
        "completed_artifacts": status_info["completed_artifacts"],
        "receipt_path": str(receipt_file.resolve()),
        "clips": clips,
        "error_code": status_info.get("error_code"),
        "error_message": status_info.get("error_message"),
    }
    if len(clips) == 1 and clips[0].get("exists"):
        payload["output_path"] = clips[0]["output_path"]
        payload["media_line"] = clips[0]["media_line"]
    return _result(payload)
