"""Explicit review and durable compilation of semantic disfluency cuts."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from itertools import pairwise
import json

from pydantic import Field

from kinocut.contracts._common import Sha256, ValueObject
from kinocut.contracts._errors import INVALID_RECORD, contract_error
from kinocut.errors import ValidationError as MCPValidationError
from kinocut.semantic.edl import EditApproval, EditDecisionList, EditOperation
from kinocut.semantic.models import SemanticTimeline

from . import store
from .compat import (
    _int,
    _normalize_operation,
    _operation_id,
    compile_operations,
    compile_repurpose_slice,
    materialize_workflow_sources,
    synthesize_workflow_spec,
)
from .render_jobs import submit_render_job
from .store import Project


class DisfluencyCutPlan(ValueObject):
    semantic_timeline_sha256: Sha256
    edl_sha256: Sha256
    approval_sha256: Sha256
    selected_edit_ids: tuple[str, ...] = Field(min_length=1)
    source_digest: Sha256
    keep_segments: tuple[tuple[float, float], ...] = Field(min_length=1)
    operation_id: Sha256


def compile_disfluency_cut_plan(
    *,
    timeline: SemanticTimeline,
    edl: EditDecisionList,
    selected_edit_ids: Sequence[str],
    source_digest: str,
) -> DisfluencyCutPlan:
    """Compile explicit selections to one typed cut plan without mutating a project."""

    if edl.semantic_timeline_sha256 != timeline.timeline_sha256:
        raise MCPValidationError("edl", "must reference the exact semantic timeline")
    approval = EditApproval.create(edl=edl, selected_edit_ids=selected_edit_ids)
    selected = [edit for edit in edl.edits if edit.edit_id in approval.selected_edit_ids]
    if any(edit.operation is not EditOperation.DELETE for edit in selected):
        raise MCPValidationError("selected_edit_ids", "disfluency cuts may select only delete proposals")
    removed = _merge_ranges((edit.source_start_seconds, edit.source_end_seconds) for edit in selected)
    keep = _invert_ranges(removed, timeline.source.duration_seconds)
    if not keep:
        raise MCPValidationError("selected_edit_ids", "cuts may not remove the entire source")
    descriptor = {"kind": "silence_cut", "source": source_digest, "keep_segments": keep}
    operation_id = compile_operations((descriptor,))[0]
    return DisfluencyCutPlan(
        semantic_timeline_sha256=timeline.timeline_sha256,
        edl_sha256=edl.edl_sha256,
        approval_sha256=approval.approval_sha256,
        selected_edit_ids=approval.selected_edit_ids,
        source_digest=source_digest,
        keep_segments=keep,
        operation_id=operation_id,
    )


def _plan_descriptor(plan: DisfluencyCutPlan) -> dict:
    return {
        "kind": "silence_cut",
        "source": plan.source_digest,
        "keep_segments": plan.keep_segments,
    }


def apply_disfluency_cut_plan(
    project: Project,
    edit_project_id: str,
    plan: DisfluencyCutPlan,
    *,
    base_revision_id: str | None = None,
):
    """Append one revision from an already-reviewed plan; never select edits implicitly."""

    descriptor = _plan_descriptor(plan)
    if compile_operations((descriptor,))[0] != plan.operation_id:
        raise MCPValidationError("plan", "operation identity does not match the reviewed cut plan")
    return compile_repurpose_slice(project, edit_project_id, (descriptor,), base_revision_id=base_revision_id)


def submit_disfluency_cut_job(
    project: Project,
    edit_project_id: str,
    revision_id: str,
    plan: DisfluencyCutPlan,
):
    """Submit the reviewed typed cut as a normal projectstore workflow job."""

    return _submit_cut_job(project, edit_project_id, revision_id, _plan_descriptor(plan))


class FrameRemovalPlan(ValueObject):
    """A frame-indexed removal (V01 contract D1/D5): half-open source ranges, no authored floats."""

    source_digest: Sha256
    frame_rate: tuple[int, int]  # reduced (numerator, denominator)
    frame_count: int = Field(ge=1)  # decoded source frame count N
    ranges_frames: tuple[tuple[int, int], ...] = Field(min_length=1)  # removed [start_frame, end_frame)
    keep_frames: tuple[tuple[int, int], ...] = Field(min_length=1)  # derived complement
    operation_id: Sha256


def frame_removal_descriptor(
    *,
    source_digest: str,
    frame_rate: tuple[int, int] | list[int],
    frame_count: int,
    ranges_frames: Sequence[tuple[int, int]],
) -> dict:
    """The canonical ``silence_cut`` descriptor for a frame-indexed removal (kernel-normalised keys only).

    Nothing is coerced here: every frame, both rate terms and the count must already be an ``int``
    (a ``bool`` is not one). A float, a bool or a numeric string that reaches this entry is refused
    with the kernel's typed ``invalid_record`` — the same refusal the raw descriptor path gives —
    instead of being truncated into the id of the plan it never was (the F-V01-4 class). Ordering,
    overlap and the source bound stay with the kernel normaliser, as before.
    """
    if not isinstance(frame_rate, (list, tuple)) or len(frame_rate) != 2:
        raise contract_error("silence_cut frame_rate must be a [numerator, denominator] pair", INVALID_RECORD)
    count = _int(frame_count, "silence_cut frame_count", minimum=1)
    ranges = []
    for index, entry in enumerate(ranges_frames):
        if not isinstance(entry, (list, tuple)) or len(entry) != 2:
            raise contract_error(
                f"silence_cut ranges_frames[{index}] must be a [start_frame, end_frame] pair", INVALID_RECORD
            )
        ranges.append(
            [
                _int(entry[0], f"silence_cut ranges_frames[{index}] start_frame", minimum=0),
                _int(entry[1], f"silence_cut ranges_frames[{index}] end_frame", minimum=1),
            ]
        )
    return {
        "kind": "silence_cut",
        "source": source_digest,
        "ranges_frames": ranges,
        "frame_rate": [
            _int(frame_rate[0], "silence_cut frame_rate numerator", minimum=1),
            _int(frame_rate[1], "silence_cut frame_rate denominator", minimum=1),
        ],
        "frame_count": count,
    }


def compile_frame_removal_plan(
    *,
    source_digest: str,
    frame_rate: tuple[int, int] | list[int],
    frame_count: int,
    ranges_frames: Sequence[tuple[int, int]],
) -> FrameRemovalPlan:
    """Compile frame-indexed removed ranges to one typed plan without mutating a project.

    The kernel normaliser validates every range (``0 <= start < end <= frame_count``, ordered,
    non-overlapping, at least one retained frame) fail-closed; ``keep_frames`` is derived here from
    the same complement the lowerer uses, so the plan, the descriptor and the rendered spec agree.
    """
    descriptor = frame_removal_descriptor(
        source_digest=source_digest, frame_rate=frame_rate, frame_count=frame_count, ranges_frames=ranges_frames
    )
    normalized = _normalize_operation(descriptor, 0)
    removed = tuple((start, end) for start, end in normalized.params["ranges_frames"])
    keep = tuple((start, end) for start, end in normalized.params["keep_frames"])
    rate = normalized.params["frame_rate"]
    return FrameRemovalPlan(
        source_digest=source_digest,
        frame_rate=(rate[0], rate[1]),
        frame_count=normalized.params["frame_count"],
        ranges_frames=removed,
        keep_frames=keep,
        operation_id=_operation_id(normalized),
    )


def apply_frame_removal_plan(
    project: Project,
    edit_project_id: str,
    plan: FrameRemovalPlan,
    *,
    base_revision_id: str | None = None,
    created_by: str = "agent",
):
    """Append one revision from an already-compiled frame-indexed plan; the id must still match."""

    descriptor = frame_removal_descriptor(
        source_digest=plan.source_digest,
        frame_rate=plan.frame_rate,
        frame_count=plan.frame_count,
        ranges_frames=plan.ranges_frames,
    )
    if compile_operations((descriptor,))[0] != plan.operation_id:
        raise MCPValidationError("plan", "operation identity does not match the reviewed cut plan")
    return compile_repurpose_slice(
        project, edit_project_id, (descriptor,), base_revision_id=base_revision_id, created_by=created_by
    )


def submit_frame_removal_job(
    project: Project,
    edit_project_id: str,
    revision_id: str,
    plan: FrameRemovalPlan,
    *,
    created_by: str = "tool:disfluency-cut",
    job_id: str | None = None,
):
    """Submit the compiled frame-indexed removal as a normal projectstore workflow job.

    ``created_by`` must be an internal-op creator (``render_jobs.INTERNAL_OP_JOB_CREATORS``);
    ``job_id`` lets a durable authorization name its one job (re-submission returns that job).
    """

    descriptor = frame_removal_descriptor(
        source_digest=plan.source_digest,
        frame_rate=plan.frame_rate,
        frame_count=plan.frame_count,
        ranges_frames=plan.ranges_frames,
    )
    return _submit_cut_job(project, edit_project_id, revision_id, descriptor, created_by=created_by, job_id=job_id)


def _submit_cut_job(
    project: Project,
    edit_project_id: str,
    revision_id: str,
    descriptor: dict,
    *,
    created_by: str = "tool:disfluency-cut",
    job_id: str | None = None,
):
    """Lower one reviewed cut descriptor against the pinned head revision and queue its render job."""

    synthesis = synthesize_workflow_spec(
        project,
        edit_project_id,
        (descriptor,),
        base_revision_id=revision_id,
    )
    # A named job writes its transient spec under its own name so two in-flight submissions never
    # overwrite each other's spec before the frozen copy is taken.
    spec_name = "disfluency_cut_spec.json" if job_id is None else f"disfluency_cut_spec_{job_id[4:]}.json"
    spec_path = project.root / spec_name
    encoded = json.dumps(synthesis.spec, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    with store._mapped_os_errors():
        store._write_atomically(spec_path, lambda output: output.write(encoded), binary=True)
    job = submit_render_job(
        project,
        edit_project_id=edit_project_id,
        revision_id=revision_id,
        spec_path=str(spec_path),
        created_by=created_by,
        job_id=job_id,
    )
    materialize_workflow_sources(project, job.job_id, synthesis)
    return job


def _merge_ranges(ranges: Iterable[tuple[float, float]]) -> tuple[tuple[float, float], ...]:
    ordered = sorted(ranges)
    if not ordered:
        raise MCPValidationError("selected_edit_ids", "at least one proposal must be selected")
    merged = [ordered[0]]
    for start, end in ordered[1:]:
        previous_start, previous_end = merged[-1]
        if start <= previous_end:
            merged[-1] = (previous_start, max(previous_end, end))
        else:
            merged.append((start, end))
    return tuple(merged)


def _invert_ranges(
    removed: tuple[tuple[float, float], ...],
    duration: float,
) -> tuple[tuple[float, float], ...]:
    keep = []
    cursor = 0.0
    for start, end in removed:
        if start > cursor:
            keep.append((cursor, start))
        cursor = max(cursor, end)
    if cursor < duration:
        keep.append((cursor, duration))
    if any(current[0] < previous[1] for previous, current in pairwise(keep)):
        raise MCPValidationError("selected_edit_ids", "compiled keep ranges overlap")
    return tuple(keep)


__all__ = [
    "DisfluencyCutPlan",
    "FrameRemovalPlan",
    "apply_disfluency_cut_plan",
    "apply_frame_removal_plan",
    "compile_disfluency_cut_plan",
    "compile_frame_removal_plan",
    "frame_removal_descriptor",
    "submit_disfluency_cut_job",
    "submit_frame_removal_job",
]
