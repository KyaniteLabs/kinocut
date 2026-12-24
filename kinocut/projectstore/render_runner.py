"""Detached render-job runner (internal).

``start_render_job`` is the parent API (re-exported from
:mod:`kinocut.projectstore.render_jobs`): it spawns this module
(``python -m kinocut.projectstore.render_runner --project <root> --job-id <id>``)
in a new session with stdio detached, persists RUNNING with the child PID, and
returns promptly. The child (``main``) opens the project, observes a cooperative
cancel, resumes from an existing receipt when one is present, invokes the
synchronous workflow engine with ``keep_intermediates=True``, and records the
terminal (succeeded/failed) via the render-job repository.
Stop requests make the runner leave execution; the stop controller/reconciliation
owns the terminal record after observing group quiescence and lease release.

INTERNAL ONLY: no daemon, no public MCP/CLI surface, no raw host path persisted.
"""

from __future__ import annotations

import argparse
import contextlib
import logging
from typing import Any
from pathlib import Path
import os
import sys
import time

from kinocut.projectstore._filelock import lock_exclusive
from kinocut.errors import MCPVideoError
from kinocut.publication import durable_receipt_ownership, with_output_policy
from kinocut.request_log import redact_text
from kinocut.type_names import exception_kind
from kinocut.projectstore.render_jobs import (
    INTERNAL_OP_JOB_CREATORS,
    RenderJobStatus,
    get_render_job,
    job_lease_path,
    job_receipt_path,
    job_spec_path,
    mark_failed,
    _runner_stop_observer,
    mark_succeeded,
    start_render_job,
)
from kinocut.projectstore.store import Project, open_project
from kinocut.projectstore.render_control import watch_runner_stop
from kinocut.contracts.trusted_execution import STOP_REQUEST_STAGES, RenderJobStage, render_job_stage
from kinocut.workflow.executor import attach_receipt_lineage, render_workflow

logger = logging.getLogger(__name__)

__all__ = ["run_job", "start_render_job"]


@with_output_policy
def run_job(project: Project, job_id: str) -> str:
    """Run one job until completion or a stop request and return its outcome label.

    Observes a cooperative cancel, then invokes the synchronous workflow engine
    with the stored frozen spec, resuming from an existing receipt, and records
    the terminal (succeeded/failed) with bounded failure text.
    A requested cancelled/failed label means this runner leaves execution; its
    stored job remains RUNNING until the stop controller confirms quiescence.
    """
    if get_render_job(project, job_id).status is RenderJobStatus.CANCELLED:
        return "cancelled"
    if requested := _requested_stop_label(project, job_id):
        return requested
    receipt_path = job_receipt_path(project, job_id)
    resume_receipt = str(receipt_path) if receipt_path.exists() else None
    # Production ALWAYS invokes the synchronous workflow engine with keep_intermediates=True;
    # the executor writes a valid progressive receipt after every completed stage, so a
    # killed/resumed run reads ONE authoritative resume cursor (no fixture/parallel path).
    try:
        with durable_receipt_ownership(receipt_path):
            return _run_owned_job(project, job_id, receipt_path, resume_receipt)
    except Exception as exc:
        logger.warning("Durable receipt admission failed", exc_info=True)
        code = exc.code if isinstance(exc, MCPVideoError) else "receipt_ownership_failed"
        mark_failed(project, job_id, code, "Durable receipt ownership could not be verified")
        return "failed"


def _resolve_repurpose_selection_spans(project: Project, head: Any) -> dict[str, list[list[float]]] | None:
    """Lazily resolve any bound MomentSelectionRecord spans inside the detached Render runner."""
    from kinocut.contracts._errors import INVALID_RECORD, contract_error
    from kinocut.contracts.trusted_execution import MomentSelectionRecord, RepurposeSelectionBindingRecord
    from kinocut.projectstore import store
    from kinocut.projectstore.semantic_indexes import load_semantic_index

    bindings = [
        record
        for record in store.read_records(project, "repurpose_selection_binding")
        if isinstance(record, RepurposeSelectionBindingRecord)
        and record.edit_project_id == head.edit_project_id
        and record.revision_id == head.revision_id
    ]
    if not bindings:
        return None
    binding = bindings[-1]
    selections = [
        record
        for record in store.read_records(project, "moment_selection")
        if isinstance(record, MomentSelectionRecord) and record.record_id == binding.moment_selection_record_id
    ]
    if len(selections) != 1:
        raise contract_error("bound moment selection record is missing", INVALID_RECORD)
    selection = selections[0]
    index = load_semantic_index(project, selection.edit_project_id, selection.revision_id, selection.index_digest)
    by_id = {doc.span_id: doc for doc in index.documents}
    spans: list[list[float]] = []
    for span_id in selection.selected_span_ids:
        doc = by_id.get(span_id)
        if doc is None or doc.source_end_seconds <= doc.source_start_seconds:
            raise contract_error(
                "bound moment selection span could not be resolved from semantic index",
                INVALID_RECORD,
            )
        spans.append([float(doc.source_start_seconds), float(doc.source_end_seconds)])
    spans.sort(key=lambda pair: (pair[0], pair[1]))
    record_key = selection.record_id or binding.moment_selection_record_id
    return {record_key: spans}


def _run_owned_job(project: Project, job_id: str, receipt_path: Path, resume_receipt: str | None) -> str:
    try:
        head = get_render_job(project, job_id)
        internal_ops = head.created_by in INTERNAL_OP_JOB_CREATORS
        if head.created_by == "tool:repurpose":
            from kinocut.repurpose_compiled import bind_durable_selection_spans

            selection_spans = _resolve_repurpose_selection_spans(project, head)
            with bind_durable_selection_spans(selection_spans):
                result = render_workflow(
                    spec_path=str(job_spec_path(project, job_id)),
                    resume_receipt=resume_receipt,
                    save_receipt=str(receipt_path),
                    keep_intermediates=True,
                    allow_internal_ops=True,
                )
        else:
            result = render_workflow(
                spec_path=str(job_spec_path(project, job_id)),
                resume_receipt=resume_receipt,
                save_receipt=str(receipt_path),
                keep_intermediates=True,
                allow_internal_ops=internal_ops,
            )
        if isinstance(result, dict):
            from .repurpose_policy import enforce_repurpose_release_policy

            result = enforce_repurpose_release_policy(project, job_id, result)
    except Exception as exc:  # defensive: never lose a terminal
        if requested := _requested_stop_label(project, job_id):
            return requested
        logger.warning("Detached workflow render failed", exc_info=True)
        if isinstance(exc, MCPVideoError):
            error = exc.to_dict()
            mark_failed(project, job_id, error["code"], error["message"])
        else:
            mark_failed(project, job_id, "internal_error", "An internal error occurred. Check server logs for details.")
        return "failed"
    if requested := _requested_stop_label(project, job_id):
        return requested
    if isinstance(result, dict):
        try:
            # The engine returns the authoritative receipt without transport metadata;
            # derive/persist lineage directly from it — never reread the file.
            result = _attach_job_lineage(project, job_id, receipt_path, result)
        except Exception:  # lineage is required provenance: never succeed without it
            logger.warning("Detached workflow lineage attachment failed", exc_info=True)
            if requested := _requested_stop_label(project, job_id):
                return requested
            mark_failed(project, job_id, "lineage_failed", "workflow receipt lineage could not be attached")
            return "failed"
        try:
            mark_succeeded(project, job_id, result)
        except MCPVideoError:
            if requested := _requested_stop_label(project, job_id):
                return requested
            raise
        return "succeeded"
    mark_failed(project, job_id, "render_failed", "Workflow engine returned no receipt")
    return "failed"


def _requested_stop_label(project: Project, job_id: str) -> str | None:
    head = get_render_job(project, job_id)
    stage = render_job_stage(head.status, head.stage)
    if stage in STOP_REQUEST_STAGES:
        return "cancelled" if stage is RenderJobStage.CANCELLATION_REQUESTED else "failed"
    return None


def _attach_job_lineage(project: Project, job_id: str, receipt_path: Path, receipt: dict[str, Any]) -> dict[str, Any]:
    """Fail-closed: attach a validated ``ReceiptLineage`` to the returned receipt.

    Derives lineage from the authoritative receipt the synchronous engine already
    returned (carrying its recorded source/output hashes and ``versions``) and the
    persisted job identity, then atomically rewrites the canonical receipt path —
    strictly additive (per-step hashes and the cleanup manifest are preserved) and
    confined to the project workspace. Lineage is REQUIRED provenance for a
    detached render job: any derive/write failure propagates to the caller so the
    job is failed rather than recorded as succeeded without valid lineage. Returns
    the enriched receipt.

    The workflow engine returns receipt data directly; MCP transport envelopes
    never enter this worker. A copy preserves the caller-owned receipt while
    lineage is added and persisted.
    """
    head = get_render_job(project, job_id)
    return attach_receipt_lineage(
        dict(receipt),
        edit_project_id=head.edit_project_id,
        revision_id=head.revision_id,
        job_id=head.job_id,
        save_receipt=str(receipt_path),
        workspace_root=project.root,
    )


def _await_running_identity(project: Project, job_id: str) -> None:
    """Block (bounded) until the persisted RUNNING record names this process as its runner.

    Closes the child-before-parent-mark-running race: the lease-owning child may render only
    after its own RUNNING record carries this PID, so it never renders on behalf of a stale or
    mismatched runner.
    """
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        job = get_render_job(project, job_id)
        if job.status is RenderJobStatus.RUNNING and job.runner_pid == os.getpid():
            return
        time.sleep(0.01)
    raise RuntimeError("render job did not reach RUNNING with this runner's PID")


def main(argv: list[str]) -> int:
    """Subprocess entry: ``--project <root> --job-id <id>``."""
    parser = argparse.ArgumentParser(prog="kinocut.projectstore.render_runner")
    parser.add_argument("--project", required=True)
    parser.add_argument("--job-id", required=True)
    args = parser.parse_args(argv)
    project = open_project(args.project)
    lease = job_lease_path(project, args.job_id)
    lease.parent.mkdir(parents=True, exist_ok=True)
    with lease.open("a+b") as lease_handle:
        lock_exclusive(lease_handle)
        try:
            _await_running_identity(project, args.job_id)
            from kinocut.process_guardian_owner import bind_worker_lease

            with (
                bind_worker_lease(lease_handle.fileno()),
                watch_runner_stop(_runner_stop_observer(project, args.job_id, os.getpid())),
            ):
                run_job(project, args.job_id)
        except Exception as exc:  # defensive: record a bounded failure, never hang the job
            logger.warning("Detached render runner failed", exc_info=True)
            with contextlib.suppress(Exception):
                if _requested_stop_label(project, args.job_id) is None:
                    if isinstance(exc, MCPVideoError):
                        error = exc.to_dict()
                        code = str(error.get("code") or "render_failed")
                        message = redact_text(str(error.get("message") or "Render failed"))[:256]
                    else:
                        code = "render_failed"
                        message = redact_text(f"Render runner failed ({exception_kind(exc)})")[:256]
                    mark_failed(project, args.job_id, code, message)
    return 0


if __name__ == "__main__":  # pragma: no cover - subprocess entry
    raise SystemExit(main(sys.argv[1:]))
