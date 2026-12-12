"""Step execution, reuse, and progressive-receipt helpers for the workflow executor."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..errors import MCPVideoError
from ..validation_errors import rejected_value
from ._errors import UNSUPPORTED_WORKFLOW_OP, workflow_error
from .ops import OpAdapter, get_op_adapter
from .paths import hash_inputs, resolve_output
from .planner import _hash_if_exists
from .receipt import (
    _build_receipt,
    _sanitize_error,
    _step_entry,
    _utcnow,
    _wrap_engine_exception,
    _write_receipt,
)
from .spec import WorkflowStep
from .status import RunStatus, StepStatus


def _step_reusable(
    prior: dict[str, Any] | None,
    adapter: OpAdapter,
    current_input_hashes: dict[str, str | None],
    output_abs: Path | None,
    hash_cache: dict[str, str | None],
) -> bool:
    """Skip-iff gate (§5a.2): reuse a step only when its product is still valid."""
    if prior is None or prior.get("status") != StepStatus.COMPLETED:
        return False
    if prior.get("input_hashes") != current_input_hashes:
        return False
    if not adapter.has_output:
        return True
    if output_abs is None or not output_abs.is_file():
        return False
    current = _hash_if_exists(output_abs, hash_cache)
    return current is not None and current == prior.get("output_hash")


def _make_persist_fn(
    save_receipt: str | None,
    steps_receipt: list[dict[str, Any]],
    intermediates: list[str],
    spec_steps: list[WorkflowStep],
    verdict: dict[str, Any],
    variant: str | None,
    spec_hash: str,
    sources: list[dict[str, Any]],
    workspace_root: Path,
    hash_cache: dict[str, str | None],
    run_dir_rel: str,
    keep_intermediates: bool,
    resuming: bool,
) -> Callable[..., None]:
    """Build the progressive-receipt writer (no-op when ``save_receipt`` is None)."""

    def _persist(*, status: RunStatus, resumed_from: str | None) -> None:
        """Atomically persist a progressive receipt (no-op when save_receipt is None)."""
        if save_receipt is None:
            return
        snapshot = list(steps_receipt) + [
            _step_entry(step, StepStatus.PENDING, {}, step.output, None, None, None)
            for step in spec_steps[len(steps_receipt) :]
        ]
        _write_receipt(
            _build_receipt(
                verdict=verdict,
                variant=variant,
                spec_hash=spec_hash,
                spec_steps=spec_steps,
                sources=sources,
                steps_receipt=snapshot,
                workspace_root=workspace_root,
                hash_cache=hash_cache,
                run_dir_rel=run_dir_rel,
                intermediates=intermediates,
                cleaned=False,
                keep_intermediates=keep_intermediates,
                resuming=resuming,
                resumed_from=resumed_from,
                status=status,
            ),
            save_receipt,
            workspace_root,
            overwrite=True,
        )

    return _persist


def _record_reused_step(
    steps_receipt: list[dict[str, Any]],
    intermediates: list[str],
    step: WorkflowStep,
    prior: dict[str, Any],
    input_hashes: dict[str, str | None],
    output_rel: str | None,
    output_abs: Path | None,
    run_dir_rel: str,
    hash_cache: dict[str, str | None],
) -> None:
    """Record a reused (skipped) step and track any intermediate output."""
    output_hash = _hash_if_exists(output_abs, hash_cache) if output_abs is not None else None
    if output_rel is not None and output_rel.startswith(run_dir_rel + "/"):
        intermediates.append(output_rel)
    steps_receipt.append(
        _step_entry(
            step,
            StepStatus.COMPLETED,
            input_hashes,
            output_rel,
            output_hash,
            prior.get("started_at"),
            prior.get("ended_at"),
            skipped=True,
        )
    )


def _record_failed_step(
    steps_receipt: list[dict[str, Any]],
    step: WorkflowStep,
    exc: Exception,
    input_hashes: dict[str, str | None],
    output_rel: str | None,
    started_at: str,
    workspace_root: Path,
) -> MCPVideoError:
    """Wrap an engine exception, record the failed step, and return the error."""
    err = exc if isinstance(exc, MCPVideoError) else _wrap_engine_exception(exc, step, workspace_root)
    steps_receipt.append(
        _step_entry(
            step,
            StepStatus.FAILED,
            input_hashes,
            output_rel,
            None,
            started_at,
            _utcnow(),
            error=_sanitize_error(err, workspace_root),
        )
    )
    return err


def _prepare_step_inputs(
    step: WorkflowStep,
    workspace_root: Path,
    run_dir_rel: str,
    run_dir_abs: Path,
    output_paths: dict[str, str],
    source_paths: dict[str, str],
    work_paths: dict[str, Path],
    hash_cache: dict[str, str | None],
    *,
    allow_internal_ops: bool,
) -> tuple[OpAdapter, str | None, Path | None, dict[str, str | None]]:
    """Resolve adapter, output target, and input hashes for one workflow step."""
    adapter = get_op_adapter(step.op, allow_internal_ops=allow_internal_ops)
    if adapter is None:
        raise workflow_error(
            f"step {rejected_value(step.id)!r} uses unsupported workflow op: {rejected_value(step.op)!r}",
            UNSUPPORTED_WORKFLOW_OP,
        )
    output_rel, output_abs = resolve_output(
        step.output, workspace_root, run_dir_rel, run_dir_abs, output_paths, work_paths
    )
    input_hashes = hash_inputs(step.inputs, workspace_root, source_paths, work_paths, hash_cache, adapter)
    return adapter, output_rel, output_abs, input_hashes


def _execute_or_reuse_step(
    step: WorkflowStep,
    *,
    workspace_root: Path,
    run_dir_rel: str,
    run_dir_abs: Path,
    output_paths: dict[str, str],
    source_paths: dict[str, str],
    work_paths: dict[str, Path],
    hash_cache: dict[str, str | None],
    prior_by_id: dict[str, dict[str, Any]],
    resuming: bool,
    resumed_from: str | None,
    steps_receipt: list[dict[str, Any]],
    intermediates: list[str],
    allow_internal_ops: bool,
    run_and_verify_fn: Callable[..., None],
) -> tuple[str | None, MCPVideoError | None]:
    """Execute or reuse one step, updating receipts/intermediates; return (resumed_from, failure)."""
    adapter, output_rel, output_abs, input_hashes = _prepare_step_inputs(
        step,
        workspace_root,
        run_dir_rel,
        run_dir_abs,
        output_paths,
        source_paths,
        work_paths,
        hash_cache,
        allow_internal_ops=allow_internal_ops,
    )
    still_reusing = resuming and resumed_from is None
    if still_reusing and _step_reusable(prior_by_id.get(step.id), adapter, input_hashes, output_abs, hash_cache):
        _record_reused_step(
            steps_receipt,
            intermediates,
            step,
            prior_by_id[step.id],
            input_hashes,
            output_rel,
            output_abs,
            run_dir_rel,
            hash_cache,
        )
        return resumed_from, None
    if still_reusing:  # first step that could not be reused = the resume point
        resumed_from = step.id
    started_at = _utcnow()
    try:
        run_and_verify_fn(adapter, step, workspace_root, source_paths, work_paths, output_abs, run_dir_abs)
    except Exception as exc:  # fail closed on ANY engine fault, not only MCPVideoError
        return resumed_from, _record_failed_step(
            steps_receipt, step, exc, input_hashes, output_rel, started_at, workspace_root
        )
    output_hash = _hash_if_exists(output_abs, hash_cache) if output_abs is not None else None
    if output_rel is not None and output_rel.startswith(run_dir_rel + "/"):
        intermediates.append(output_rel)
    steps_receipt.append(
        _step_entry(step, StepStatus.COMPLETED, input_hashes, output_rel, output_hash, started_at, _utcnow())
    )
    return resumed_from, None
