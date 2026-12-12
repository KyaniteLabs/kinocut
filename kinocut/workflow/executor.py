"""Sequential render executor for the agent workflow engine.

Validates a job-spec (fail-closed), executes allowlisted ops sequentially,
hashes every input/output, and records the run into a workflow receipt.
Intermediates live in a per-run @work directory; cleaned on success, kept
on failure for resume. First engine fault aborts the job. Receipt assembly
lives in :mod:`kinocut.workflow.receipt`.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..errors import MCPVideoError
from ..ffmpeg_helpers import _reset_operation_inputs, _validate_artifact_path
from ..output_policy import with_output_policy
from ..publication import durable_receipt_ownership
from ..validation_errors import rejected_value
from ._errors import (
    INVALID_WORKFLOW_RECEIPT,
    INVALID_WORKFLOW_SPEC,
    INVALID_WORKFLOW_VARIANT,
    RESUME_SPEC_MISMATCH,
    RESUME_VARIANT_MISMATCH,
    UNSAFE_WORKFLOW_SOURCE,
    UNSUPPORTED_WORKFLOW_OP,
    workflow_error,
)
from ._versions import versions
from .composite import render_composite_step
from .inspector import read_receipt
from .ops import BurnInOpAdapter, CompositeOpAdapter, InternalRepurposeOpAdapter, OpAdapter, get_op_adapter
from .paths import (
    hash_inputs,
    make_run_dir,
    resolve_confined_input,
    resolve_engine_input,
    resolve_output,
)
from .planner import _confine_artifact_path, _hash_if_exists
from .receipt import (
    _build_receipt,
    _build_sources,
    _sanitize_error,
    _step_entry,
    _utcnow,
    _wrap_engine_exception,
    _write_receipt,
)
from .spec import WorkflowSpec, WorkflowStep, load_spec_bytes, parse_spec, validate_spec_path
from .status import RunStatus, StepStatus
from .validator import validate_workflow_spec
from .variants import apply_variant_overrides, validate_variant_id, variant_ids


@with_output_policy
def render_workflow(
    spec_path: str,
    resume_receipt: str | None = None,
    save_receipt: str | None = None,
    keep_intermediates: bool = False,
    variant: str | None = None,
    all_variants: bool = False,
    save_receipt_dir: str | None = None,
    *,
    allow_internal_ops: bool = False,
) -> dict[str, Any]:
    """Execute a workflow job-spec (optionally a variant, or every variant).

    With ``variant=<name>`` the named variant's overrides are merged before render
    and the receipt records ``workflow.variant``; with ``all_variants=True`` every
    declared variant is rendered in turn and a batch summary is returned (see
    ``_render_all_variants``). ``keep_intermediates=True`` retains the ``@work``
    intermediates even on success and records the ``keep-intermediates`` cleanup
    policy. ``variant``/``all_variants``/``resume_receipt`` are mutually exclusive
    where they cannot compose (fail-closed).

    For a single render: validates first (fail-closed), runs each allowlisted op
    in spec order via its engine binding, hashing every consumed input and each
    produced output. Intermediates live in a per-invocation ``@work`` directory
    (cleaned on success unless ``keep_intermediates``; kept on failure). Optionally
    writes the receipt JSON to ``save_receipt``.

    ``resume_receipt`` is a prior render receipt (from a job that failed with its
    intermediates kept). Resume is fail-closed per §5a: the current ``spec_hash``
    MUST equal the receipt's (``resume_spec_mismatch``) AND the receipt's
    ``workflow.variant`` must equal the requested ``variant`` (``resume_variant_mismatch``)
    — since ``spec_hash`` is the whole-file hash it does not distinguish variants,
    so the variant name is checked explicitly. A step is SKIPPED (reused) iff its
    prior status is ``completed`` AND its recorded input hashes still match AND
    (for output-producing ops) its recorded output file still exists and re-hashes
    to the recorded ``output_hash``. The FIRST step failing any check is the resume
    point; it and every step after it re-run.

    Fail-closed: the first step whose engine raises ``MCPVideoError`` aborts the
    job; the failure is recorded on the receipt (still written to ``save_receipt``
    when provided) and then re-raised.
    """
    if all_variants:
        if variant is not None:
            raise workflow_error("pass either variant=<name> or all_variants=True, not both", INVALID_WORKFLOW_SPEC)
        if resume_receipt is not None:
            raise workflow_error(
                "all_variants cannot be combined with resume; resume a single variant's receipt",
                INVALID_WORKFLOW_SPEC,
            )
        return _render_all_variants(
            spec_path, save_receipt_dir, keep_intermediates, allow_internal_ops=allow_internal_ops
        )
    return _render_one(
        spec_path, resume_receipt, save_receipt, variant, keep_intermediates, allow_internal_ops=allow_internal_ops
    )


def _render_one(
    spec_path: str,
    resume_receipt: str | None,
    save_receipt: str | None,
    variant: str | None,
    keep_intermediates: bool,
    *,
    _preloaded: tuple[Path, dict[str, Any], str] | None = None,
    allow_internal_ops: bool = False,
) -> dict[str, Any]:
    """Render exactly one spec (base or a single variant) and return its receipt."""
    verdict, spec, workspace_root, spec_hash = _load_render_spec(
        spec_path, variant, _preloaded=_preloaded, allow_internal_ops=allow_internal_ops
    )
    source_paths: dict[str, str] = verdict["source_paths"]
    output_paths: dict[str, str] = verdict["output_paths"]
    resuming, prior_by_id, run_dir_rel, run_dir_abs = _resolve_run_dir(
        resume_receipt, spec_hash, workspace_root, variant
    )
    # The load phase above reads the spec, sources, and a prior resume receipt
    # that execution then re-persists in place — a legitimate write-back, not a
    # self-overwrite. Reset the guard's operation scope so only the steps' own
    # declared inputs are protected.
    _reset_operation_inputs(preserve_writes=True)
    receipt_ownership: contextlib.AbstractContextManager[Any] = contextlib.nullcontext()
    if save_receipt is not None:
        if not isinstance(save_receipt, str) or not save_receipt:
            raise workflow_error("save_receipt must be a non-empty file path", INVALID_WORKFLOW_SPEC)
        _confine_artifact_path(save_receipt, workspace_root, "save_receipt")
        Path(save_receipt).parent.mkdir(parents=True, exist_ok=True)
        receipt_ownership = durable_receipt_ownership(Path(save_receipt))
    with receipt_ownership:
        hash_cache: dict[str, str | None] = {}
        work_paths: dict[str, Path] = {}  # @work name -> absolute path on disk
        sources = _build_sources(verdict, workspace_root, hash_cache)
        steps_receipt, intermediates, failure, failed_index, resumed_from = _execute_steps(
            spec,
            workspace_root,
            run_dir_rel,
            run_dir_abs,
            output_paths,
            source_paths,
            work_paths,
            hash_cache,
            prior_by_id,
            resuming,
            save_receipt,
            verdict,
            variant,
            spec_hash,
            sources,
            keep_intermediates,
            allow_internal_ops=allow_internal_ops,
        )
        return _finalize_render(
            spec.steps,
            failure,
            failed_index,
            run_dir_abs,
            intermediates,
            verdict,
            variant,
            spec_hash,
            sources,
            steps_receipt,
            workspace_root,
            hash_cache,
            run_dir_rel,
            keep_intermediates,
            resuming,
            resumed_from,
            save_receipt,
        )


# --- Single-spec render helpers ---


def _load_render_spec(
    spec_path: str,
    variant: str | None,
    *,
    _preloaded: tuple[Path, dict[str, Any], str] | None = None,
    allow_internal_ops: bool = False,
) -> tuple[dict[str, Any], WorkflowSpec, Path, str]:
    """Read once, hash, validate and parse the spec (eliminating read-between-validate TOCTOU)."""
    if _preloaded is not None:
        resolved, data, spec_hash = _preloaded
    else:
        resolved = validate_spec_path(spec_path)
        raw, data = load_spec_bytes(resolved)
        spec_hash = "sha256:" + hashlib.sha256(raw).hexdigest()
    verdict = validate_workflow_spec(
        spec_path, variant=variant, _preloaded=(resolved, data), allow_internal_ops=allow_internal_ops
    )
    effective = apply_variant_overrides(data, variant) if variant is not None else data
    spec = parse_spec(effective)  # real param/input VALUES (verdict carries only names)
    workspace_root = Path(os.path.realpath(resolved.parent))
    return verdict, spec, workspace_root, spec_hash


def _snapshot_output(output_abs: Path | None) -> tuple[int, int, int] | None:
    if output_abs is None:
        return None
    try:
        st = output_abs.stat()
    except OSError:
        return None
    return (st.st_ino, st.st_mtime_ns, st.st_size)


def _verify_step_output(
    step: WorkflowStep, adapter: OpAdapter, output_abs: Path | None, before: tuple[int, int, int] | None
) -> None:
    if not adapter.has_output or output_abs is None:
        return
    if not output_abs.is_file():
        raise workflow_error(
            f"step {rejected_value(step.id)!r} completed without creating its declared output",
            "missing_step_output",
        )
    st = output_abs.stat()
    if st.st_size == 0:
        raise workflow_error(
            f"step {rejected_value(step.id)!r} wrote an empty output file",
            "missing_step_output",
        )
    if before is not None and (st.st_ino, st.st_mtime_ns, st.st_size) == before:
        raise workflow_error(
            f"step {rejected_value(step.id)!r} left a pre-existing output untouched instead of producing a fresh artifact",
            "stale_step_output",
        )


def _resolve_run_dir(
    resume_receipt: str | None, spec_hash: str, workspace_root: Path, variant: str | None
) -> tuple[bool, dict[str, dict[str, Any]], str, Path]:
    """Pick resume vs fresh run dir; return (resuming, prior_by_id, run_dir_rel, run_dir_abs)."""
    resuming = resume_receipt is not None
    if resuming:
        prior_by_id, run_dir_rel, run_dir_abs = _load_resume(resume_receipt, spec_hash, workspace_root, variant)
    else:
        prior_by_id = {}
        run_dir_rel, run_dir_abs = make_run_dir(workspace_root, spec_hash)
    return resuming, prior_by_id, run_dir_rel, run_dir_abs


def _run_and_verify_step(
    adapter: OpAdapter,
    step: WorkflowStep,
    workspace_root: Path,
    source_paths: dict[str, str],
    work_paths: dict[str, Path],
    output_abs: Path | None,
    run_dir_abs: Path,
) -> None:
    before_stat = _snapshot_output(output_abs) if adapter.has_output else None
    _run_step(adapter, step, workspace_root, source_paths, work_paths, output_abs, run_dir_abs)
    _verify_step_output(step, adapter, output_abs, before_stat)


def _execute_steps(
    spec: WorkflowSpec,
    workspace_root: Path,
    run_dir_rel: str,
    run_dir_abs: Path,
    output_paths: dict[str, str],
    source_paths: dict[str, str],
    work_paths: dict[str, Path],
    hash_cache: dict[str, str | None],
    prior_by_id: dict[str, dict[str, Any]],
    resuming: bool,
    save_receipt: str | None,
    verdict: dict[str, Any],
    variant: str | None,
    spec_hash: str,
    sources: list[dict[str, Any]],
    keep_intermediates: bool,
    allow_internal_ops: bool = False,
) -> tuple[list[dict[str, Any]], list[str], MCPVideoError | None, int, str | None]:
    """Run each spec step sequentially; return (receipts, intermediates, failure, idx, resumed_from)."""
    steps_receipt: list[dict[str, Any]] = []
    intermediates: list[str] = []
    failure: MCPVideoError | None = None
    failed_index = -1
    resumed_from: str | None = None
    _persist = _make_persist_fn(
        save_receipt,
        steps_receipt,
        intermediates,
        spec.steps,
        verdict,
        variant,
        spec_hash,
        sources,
        workspace_root,
        hash_cache,
        run_dir_rel,
        keep_intermediates,
        resuming,
    )
    for index, step in enumerate(spec.steps):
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
            _persist(status=RunStatus.IN_PROGRESS, resumed_from=resumed_from)
            continue
        if still_reusing:  # first step that could not be reused = the resume point
            resumed_from = step.id
        started_at = _utcnow()
        try:
            _run_and_verify_step(adapter, step, workspace_root, source_paths, work_paths, output_abs, run_dir_abs)
        except Exception as exc:  # fail closed on ANY engine fault, not only MCPVideoError
            failure = _record_failed_step(
                steps_receipt, step, exc, input_hashes, output_rel, started_at, workspace_root
            )
            failed_index = index
            break
        output_hash = _hash_if_exists(output_abs, hash_cache) if output_abs is not None else None
        if output_rel is not None and output_rel.startswith(run_dir_rel + "/"):
            intermediates.append(output_rel)
        steps_receipt.append(
            _step_entry(step, StepStatus.COMPLETED, input_hashes, output_rel, output_hash, started_at, _utcnow())
        )
        _persist(status=RunStatus.IN_PROGRESS, resumed_from=resumed_from)
    return steps_receipt, intermediates, failure, failed_index, resumed_from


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


def _finalize_render(
    spec_steps: list[WorkflowStep],
    failure: MCPVideoError | None,
    failed_index: int,
    run_dir_abs: Path,
    intermediates: list[str],
    verdict: dict[str, Any],
    variant: str | None,
    spec_hash: str,
    sources: list[dict[str, Any]],
    steps_receipt: list[dict[str, Any]],
    workspace_root: Path,
    hash_cache: dict[str, str | None],
    run_dir_rel: str,
    keep_intermediates: bool,
    resuming: bool,
    resumed_from: str | None,
    save_receipt: str | None,
) -> dict[str, Any]:
    """Append pending steps on failure, clean up, build + write the terminal receipt."""
    if failure is not None:
        for step in spec_steps[failed_index + 1 :]:
            steps_receipt.append(_step_entry(step, StepStatus.PENDING, {}, step.output, None, None, None))
    cleaned = _apply_cleanup(
        run_dir_abs,
        intermediates,
        workspace_root,
        success=failure is None,
        keep_intermediates=keep_intermediates,
    )
    receipt = _build_receipt(
        verdict=verdict,
        variant=variant,
        spec_hash=spec_hash,
        spec_steps=spec_steps,
        sources=sources,
        steps_receipt=steps_receipt,
        workspace_root=workspace_root,
        hash_cache=hash_cache,
        run_dir_rel=run_dir_rel,
        intermediates=intermediates,
        cleaned=cleaned,
        keep_intermediates=keep_intermediates,
        resuming=resuming,
        resumed_from=resumed_from,
        status=RunStatus.FAILED if failure is not None else RunStatus.COMPLETED,
    )
    if save_receipt is not None:
        _write_receipt(receipt, save_receipt, workspace_root, overwrite=True)
    if failure is not None:
        raise failure
    return receipt


# --- Batch variants ----------------------------------------------------------


def _render_all_variants(
    spec_path: str,
    save_receipt_dir: str | None,
    keep_intermediates: bool,
    *,
    allow_internal_ops: bool = False,
) -> dict[str, Any]:
    """Render EVERY declared variant in turn; return a ``workflow_batch`` summary.

    Each variant renders into its OWN unique ``@work`` run dir (no cross-variant
    leakage) and its own receipt (``workflow.variant`` set, distinct auto-named
    outputs). When ``save_receipt_dir`` is given, each variant's receipt is also
    written to ``<dir>/<variant>.json``. Fail-closed: the first variant whose
    render raises aborts the batch (its failed receipt is still written) and the
    error propagates.
    """
    resolved = validate_spec_path(spec_path)
    raw, data = load_spec_bytes(resolved)
    ids = variant_ids(data)
    if not ids:
        raise workflow_error("all_variants requested but the spec declares no variants", INVALID_WORKFLOW_SPEC)
    spec_hash = "sha256:" + hashlib.sha256(raw).hexdigest()
    workspace_root = Path(os.path.realpath(resolved.parent))
    snapshot = (resolved, data, spec_hash)
    _reject_variant_output_collisions(
        spec_path, ids, _preloaded=(resolved, data), allow_internal_ops=allow_internal_ops
    )
    if save_receipt_dir is not None:
        _ensure_receipt_dir(save_receipt_dir, workspace_root)

    receipts: list[dict[str, Any]] = []
    for variant_id in ids:
        save_path = _variant_receipt_path(save_receipt_dir, variant_id)
        receipts.append(
            _render_one(
                spec_path,
                None,
                save_path,
                variant_id,
                keep_intermediates,
                _preloaded=snapshot,
                allow_internal_ops=allow_internal_ops,
            )
        )

    return {
        "schema_version": 1,
        "receipt_kind": "workflow_batch",
        "tool": "video_workflow_render",
        "versions": versions(),
        "spec_hash": spec_hash,
        "workflow": {"name": data.get("name"), "variant": None},
        "count": len(receipts),
        "variants": receipts,
        "status": RunStatus.COMPLETED,
    }


def _reject_variant_output_collisions(
    spec_path: str,
    ids: list[str],
    *,
    _preloaded: tuple[Path, dict[str, Any]] | None = None,
    allow_internal_ops: bool = False,
) -> None:
    """Fail closed when two variants resolve an output to the SAME path.

    Auto-naming keeps default outputs distinct per variant, but two variants can
    each override ``outputs.<id>.path`` to the same file and silently overwrite
    one another. Precompute every variant's resolved (workspace-relative) output
    paths and reject any duplicate before rendering starts.
    """
    seen: dict[str, str] = {}  # resolved output path -> owning variant id
    for variant_id in ids:
        verdict = validate_workflow_spec(
            spec_path, variant=variant_id, _preloaded=_preloaded, allow_internal_ops=allow_internal_ops
        )
        for output_path in verdict["output_paths"].values():
            prior = seen.get(output_path)
            if prior is not None:
                raise workflow_error(
                    f"variants {rejected_value(prior)!r} and {rejected_value(variant_id)!r} both write an output "
                    f"to {rejected_value(output_path)!r}; "
                    "give each variant a distinct output path",
                    INVALID_WORKFLOW_VARIANT,
                )
            seen[output_path] = variant_id


def _ensure_receipt_dir(save_receipt_dir: str, workspace_root: Path | None = None) -> None:
    if not isinstance(save_receipt_dir, str) or not save_receipt_dir:
        raise workflow_error("save_receipt_dir must be a non-empty directory path", INVALID_WORKFLOW_SPEC)
    _validate_artifact_path(save_receipt_dir)  # block traversal / symlink / system-dir / dotfile targets
    if workspace_root is not None:
        _confine_artifact_path(save_receipt_dir, workspace_root, "save_receipt_dir")
    Path(save_receipt_dir).mkdir(parents=True, exist_ok=True)


def _variant_receipt_path(save_receipt_dir: str | None, variant_id: str) -> str | None:
    """Per-variant receipt path ``<dir>/<safe-variant>.json`` (None when no dir given)."""
    if save_receipt_dir is None:
        return None
    safe = validate_variant_id(variant_id)
    return str(Path(save_receipt_dir) / f"{safe}.json")


# --- Resume ------------------------------------------------------------------


def _load_resume(
    resume_receipt: str, spec_hash: str, workspace_root: Path, variant: str | None
) -> tuple[dict[str, dict[str, Any]], str, Path]:
    """Load + gate a prior receipt for resume (fail-closed per §5a)."""
    prior = read_receipt(resume_receipt)  # raises invalid_workflow_receipt on unreadable/malformed JSON
    prior_hash = prior.get("spec_hash")
    if prior_hash != spec_hash:
        raise workflow_error(
            f"resume receipt spec_hash {rejected_value(prior_hash)!r} does not match the current spec_hash "
            f"{rejected_value(spec_hash)!r}; "
            "this is a different job",
            RESUME_SPEC_MISMATCH,
        )
    prior_variant = (prior.get("workflow") or {}).get("variant") if isinstance(prior.get("workflow"), dict) else None
    if prior_variant != variant:
        raise workflow_error(
            f"resume receipt is for variant {prior_variant!r} but variant {rejected_value(variant)!r} was requested; "
            "resume each variant against its own receipt",
            RESUME_VARIANT_MISMATCH,
        )
    prior_steps = prior.get("steps")
    if not isinstance(prior_steps, list):
        raise workflow_error("resume receipt has no step list to resume from", INVALID_WORKFLOW_RECEIPT)
    prior_by_id = {s["id"]: s for s in prior_steps if isinstance(s, dict) and s.get("id")}
    work_dir_rel = prior.get("work_dir")
    if not isinstance(work_dir_rel, str) or not work_dir_rel:
        raise workflow_error("resume receipt is missing the work_dir to resume into", INVALID_WORKFLOW_RECEIPT)
    run_dir_abs = Path(os.path.realpath(workspace_root / work_dir_rel))
    try:
        run_dir_abs.relative_to(workspace_root)
    except ValueError:
        raise workflow_error("resume receipt work_dir escapes the workspace root", UNSAFE_WORKFLOW_SOURCE) from None
    run_dir_abs.mkdir(parents=True, exist_ok=True)  # recreated if the prior dir was deleted (steps then re-run)
    return prior_by_id, work_dir_rel, run_dir_abs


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


# --- Step execution ----------------------------------------------------------


def _run_step(
    adapter: OpAdapter,
    step: WorkflowStep,
    workspace_root: Path,
    source_paths: dict[str, str],
    work_paths: dict[str, Path],
    output_abs: Path | None,
    run_dir_abs: Path,
) -> None:
    """Invoke the backing engine function for one step (fail-closed)."""
    adapter.validate_param_values(step.params, step.id)  # defense in depth: re-check values at the engine boundary
    if isinstance(adapter, CompositeOpAdapter):
        # composite synthesizes a workspace-confined nested layer spec from its @refs.
        # source_ids/work_ids drive the render-time re-validation (validate/render TOCTOU guard).
        render_composite_step(
            adapter,
            step,
            workspace_root,
            source_paths,
            work_paths,
            run_dir_abs,
            output_abs,
            resolve_confined_input,
            set(source_paths),
            set(work_paths),
        )
        return
    if isinstance(adapter, BurnInOpAdapter):
        # burn_in binds TWO typed path inputs: srcs[0] -> input_path (video),
        # srcs[1] -> subtitle_path (subtitle). Both ride the SAME confined multi-input
        # resolution as merge's clips (workspace confinement + per-element hashing);
        # ``style`` is the only tunable and was value-checked above.
        resolved_srcs = [
            str(resolve_confined_input(ref, workspace_root, source_paths, work_paths))
            for ref in step.inputs[adapter.input_key]
        ]
        if len(resolved_srcs) != 2:
            raise workflow_error(
                f"step {rejected_value(step.id)!r} (burn_in) requires exactly two srcs refs: [video, subtitle]",
                INVALID_WORKFLOW_SPEC,
            )
        kwargs = dict(step.params)
        kwargs[adapter.engine_input_param] = resolved_srcs[0]
        kwargs[adapter.engine_subtitle_param] = resolved_srcs[1]
        if adapter.has_output:
            kwargs["output_path"] = str(output_abs)
        adapter.engine_fn(**kwargs)
        return
    resolved_input = resolve_engine_input(adapter, step.inputs, workspace_root, source_paths, work_paths)
    kwargs: dict[str, Any] = dict(step.params)
    kwargs[adapter.engine_input_param] = resolved_input
    if adapter.has_output:
        kwargs["output_path"] = str(output_abs)
    if isinstance(adapter, InternalRepurposeOpAdapter):
        kwargs["analysis_cache_dir"] = str(run_dir_abs / "analysis_cache")
    adapter.engine_fn(**kwargs)


# --- Cleanup -----------------------------------------------------------------


def _apply_cleanup(
    run_dir_abs: Path,
    intermediates: list[str],
    workspace_root: Path,
    *,
    success: bool,
    keep_intermediates: bool = False,
) -> bool:
    """Remove manifest-tracked intermediates on success; keep on failure.

    ``keep_intermediates`` overrides clean-on-success and retains every
    intermediate (§5a policy line). Only ever deletes files that resolve inside
    THIS run's @work directory.
    """
    if keep_intermediates or not success:
        return False
    run_real = Path(os.path.realpath(run_dir_abs))
    for rel in intermediates:
        real = Path(os.path.realpath(workspace_root / rel))
        try:
            real.relative_to(run_real)
        except ValueError:
            continue  # refuse to delete anything outside the run dir
        if real.is_file():
            real.unlink()
    with contextlib.suppress(OSError):  # best-effort tidy of the now-empty run dir
        run_real.rmdir()
    return True


# Re-exported so existing `from kinocut.workflow.executor import attach_receipt_lineage`
# (projectstore.render_runner + tests) keeps working. ``_write_receipt`` is already bound
# above (executor uses it) so it is reachable without a second import.
from .receipt import attach_receipt_lineage  # noqa: E402, F401
