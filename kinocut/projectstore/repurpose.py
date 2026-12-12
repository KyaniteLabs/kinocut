"""Durable one-command repurpose route over projectstore render jobs."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from kinocut.engine_repurpose import PLATFORM_PRESETS, _select_platforms
from kinocut.engine_resize import VALID_FIT_MODES
from kinocut.errors import MCPVideoError
from kinocut.ffmpeg_helpers import _validate_input_path
from kinocut.publication import validate_artifact_location
from kinocut.defaults import DEFAULT_QUALITY_GATE_SCORE
from kinocut.repurpose_compiled import VALID_CLIP_MODES, ClipMode
from kinocut.repurpose_policy import repurpose_release_policy
from kinocut.projectstore import store
from kinocut.projectstore.cas import ingest_blob
from kinocut.projectstore.compat import (
    compile_repurpose_slice,
    materialize_workflow_sources,
    synthesize_workflow_spec,
)
from kinocut.projectstore.edit_projects import create_edit_project
from kinocut.projectstore.render_jobs import job_spec_path, start_render_job, submit_render_job
from kinocut.contracts.adapter import validate_record
from kinocut.contracts._errors import INVALID_RECORD, contract_error
from kinocut.contracts.trusted_execution import MomentSelectionRecord, RepurposeSelectionBindingRecord


def _media_type(path: str) -> str:
    suffix = Path(path).suffix.casefold()
    return {
        ".mov": "video/quicktime",
        ".webm": "video/webm",
        ".mkv": "video/x-matroska",
    }.get(suffix, "video/mp4")


def _operations(source_digest: str, platforms: list[str]) -> list[dict[str, Any]]:
    return [
        {
            "kind": "reframe",
            "source": source_digest,
            "width": PLATFORM_PRESETS[platform]["width"],
            "height": PLATFORM_PRESETS[platform]["height"],
        }
        for platform in platforms
    ]


def _install_spec(project: store.Project, spec: dict[str, Any], platforms: list[str]) -> Path:
    for index, platform in enumerate(platforms):
        spec["outputs"][f"out{index}"]["path"] = f".kinocut/repurpose/{platform}.mp4"
    path = project.root / "repurpose_spec.json"
    if path.is_symlink():
        raise contract_error("repurpose spec path must not be a symlink", INVALID_RECORD)
    validate_artifact_location(str(path), "repurpose spec")
    encoded = json.dumps(spec, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    with store._project_lock(project), store._mapped_os_errors():
        store._write_atomically(path, lambda output: output.write(encoded), binary=True)
    return path


def _bind_selection(
    project: store.Project,
    edit_project_id: str,
    revision_id: str | None,
    moment_selection_record_id: str | None,
) -> RepurposeSelectionBindingRecord | None:
    """Bind only a reviewed selection owned by this project."""
    selection_binding = None
    if moment_selection_record_id is not None:
        matches = [
            record
            for record in store.read_records(project, "moment_selection")
            if isinstance(record, MomentSelectionRecord) and record.record_id == moment_selection_record_id
        ]
        if len(matches) != 1:
            raise contract_error("repurpose selection is not owned by this project", INVALID_RECORD)
        selection_binding = store.append_record(
            project,
            validate_record(
                RepurposeSelectionBindingRecord,
                {
                    "project_id": project.project_id,
                    "created_by": "tool:repurpose",
                    "edit_project_id": edit_project_id,
                    "revision_id": revision_id,
                    "moment_selection_record_id": matches[0].record_id,
                },
            ),
        )
    if selection_binding is not None and not isinstance(selection_binding, RepurposeSelectionBindingRecord):
        raise contract_error("repurpose selection binding has an invalid type", INVALID_RECORD)
    return selection_binding


def _repurpose_steps(
    platforms: list[str],
    *,
    fit_mode: str,
    clip_mode: ClipMode,
    target_duration: float | None,
    legacy_captions: bool,
    moment_selection_record_id: str | None,
) -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = []
    for index, platform in enumerate(platforms):
        params: dict[str, Any] = {
            "platform": platform,
            "fit_mode": fit_mode,
            "clip_mode": clip_mode,
            "legacy_captions": legacy_captions,
        }
        if target_duration is not None:
            params["target_duration"] = float(target_duration)
        if moment_selection_record_id is not None:
            params["moment_selection_record_id"] = moment_selection_record_id
        steps.append(
            {
                "id": f"repurpose_{platform.replace('-', '_')}",
                "op": "repurpose_variant",
                "inputs": {"src": "@sources.src0"},
                "params": params,
                "output": f"@outputs.out{index}",
            }
        )
    return steps


def _validate_durable_repurpose_args(
    *,
    fit_mode: str,
    clip_mode: ClipMode,
    target_duration: float | None,
    legacy_captions: bool,
) -> None:
    if fit_mode not in VALID_FIT_MODES:
        raise MCPVideoError(
            "fit_mode must be crop, blur, reframe, or pad",
            error_type="validation_error",
            code="invalid_parameter",
        )
    if clip_mode not in VALID_CLIP_MODES:
        raise MCPVideoError(
            "clip_mode must be auto, highlight, or full",
            error_type="validation_error",
            code="invalid_parameter",
        )
    if target_duration is not None and (
        isinstance(target_duration, bool)
        or not isinstance(target_duration, (int, float))
        or not math.isfinite(float(target_duration))
        or float(target_duration) <= 0
    ):
        raise MCPVideoError(
            "target_duration must be a positive finite number",
            error_type="validation_error",
            code="invalid_parameter",
        )
    if type(legacy_captions) is not bool:
        raise MCPVideoError(
            "legacy_captions must be a boolean",
            error_type="validation_error",
            code="invalid_parameter",
        )


def _build_repurpose_clips(
    project: store.Project,
    selected: list[str],
    synthesis: Any,
    job_id: str,
    revision_id: str,
) -> list[dict[str, Any]]:
    clips: list[dict[str, Any]] = []
    for index, platform in enumerate(selected):
        rel_output = (
            (job_spec_path(project, job_id).parent / synthesis.spec["outputs"][f"out{index}"]["path"])
            .relative_to(project.root)
            .as_posix()
        )
        rel_receipt = f".kinocut/jobs/{job_id.removeprefix('job:')}/receipt.json"
        clips.append(
            {
                "platform": platform,
                "output": rel_output,
                "output_path": str((project.root / rel_output).resolve()),
                "job_id": job_id,
                "revision_id": revision_id,
                "receipt_ref": rel_receipt,
                "receipt_path": str((project.root / rel_receipt).resolve()),
            }
        )
    return clips


def _submit_repurpose_job(
    project: store.Project,
    *,
    edit_project_id: str,
    revision_id: str,
    operations: list[dict[str, Any]],
    selected: list[str],
    fit_mode: str,
    clip_mode: ClipMode,
    target_duration: float | None,
    legacy_captions: bool,
    moment_selection_record_id: str | None,
    policy: Any,
    start: bool,
) -> tuple[Any, Any, Any]:
    synthesis = synthesize_workflow_spec(
        project,
        edit_project_id,
        operations,
        base_revision_id=revision_id,
    )
    synthesis.spec["steps"] = _repurpose_steps(
        selected,
        fit_mode=fit_mode,
        clip_mode=clip_mode,
        target_duration=target_duration,
        legacy_captions=legacy_captions,
        moment_selection_record_id=moment_selection_record_id,
    )
    synthesis.spec["repurpose_release_policy"] = policy.model_dump(mode="json")
    spec_path = _install_spec(project, synthesis.spec, selected)
    job = submit_render_job(
        project,
        edit_project_id=edit_project_id,
        revision_id=revision_id,
        spec_path=str(spec_path),
        created_by="tool:repurpose",
    )
    materialize_workflow_sources(project, job.job_id, synthesis)
    status = start_render_job(project, job.job_id) if start else job
    return synthesis, job, status


def durable_repurpose(
    input_path: str,
    project_dir: str,
    *,
    platforms: list[str] | None = None,
    start: bool = True,
    moment_selection_record_id: str | None = None,
    include_release_checkpoint: bool = True,
    min_score: float = DEFAULT_QUALITY_GATE_SCORE,
    fit_mode: str = "crop",
    clip_mode: ClipMode = "auto",
    target_duration: float | None = None,
    legacy_captions: bool = False,
) -> dict[str, Any]:
    """Create one revision and async render job for N platform clips."""

    policy = repurpose_release_policy(include_release_checkpoint, min_score)
    _validate_durable_repurpose_args(
        fit_mode=fit_mode,
        clip_mode=clip_mode,
        target_duration=target_duration,
        legacy_captions=legacy_captions,
    )
    source_path = _validate_input_path(input_path)
    selected = _select_platforms(platforms)
    project = store.open_project(project_dir)
    source = ingest_blob(project, source_path, media_type=_media_type(source_path))
    edit = create_edit_project(project, created_by="tool:repurpose")
    operations = _operations(source.digest, selected)
    revision = compile_repurpose_slice(project, edit.edit_project_id, operations)
    if revision.record_id is None:
        raise contract_error("repurpose revision is missing its durable identity", INVALID_RECORD)
    selection_binding = _bind_selection(project, edit.edit_project_id, revision.record_id, moment_selection_record_id)
    synthesis, job, status = _submit_repurpose_job(
        project,
        edit_project_id=edit.edit_project_id,
        revision_id=revision.record_id,
        operations=operations,
        selected=selected,
        fit_mode=fit_mode,
        clip_mode=clip_mode,
        target_duration=target_duration,
        legacy_captions=legacy_captions,
        moment_selection_record_id=moment_selection_record_id,
        policy=policy,
        start=start,
    )
    return {
        "success": True,
        "operation": "repurpose",
        "project_id": project.project_id,
        "project_dir": str(project.root.resolve()),
        "edit_project_id": edit.edit_project_id,
        "revision_id": revision.record_id,
        "job_id": job.job_id,
        "status": status.status.value,
        "source_digest": source.digest,
        "selection_binding_record_id": selection_binding.record_id if selection_binding is not None else None,
        "clips": _build_repurpose_clips(project, selected, synthesis, job.job_id, revision.record_id),
        "release_policy": policy.model_dump(mode="json"),
    }


__all__ = ["durable_repurpose"]
