"""Revision-bound exports (voice contract F07, §7): authorization, publication, cancellation, recovery.

Authorize → ``export`` is journaled like any command (duplicate delivery returns the recorded
outcome; a stale base or superseded epoch is refused) and commits *in place*: the authorization
names the head it was validated against, the removal ranges, the output profile version and — only
when the user saw one — the preview identity. Nothing can retarget it afterwards: an edit that lands
later changes the head, not the authorization. The authorization owns exactly one kernel render job,
named deterministically from (session, command), submitted while its revision is still the head.

Finish → after that job succeeded, the bound revision's render is encoded to the D10 export profile
into a *staged* file inside the job's private directory (durable across crashes), hashed, verified by
the I7 objective checks, then published to the destination under the project lock while re-checking
the job for a stop request. Each step supersedes the :class:`ExportReceipt`: ``staged`` →
``verifying`` → ``published``; anything the system cannot decide alone ends in
``reconciliation_needed`` with a warning code.

Recover → :func:`reconcile` reconciles media and journal before any retry: staged bytes that were
never published are published once; a destination that already holds the authorized bytes is adopted
(lost receipt after publication) and never published twice; a destination holding other bytes is
never overwritten. Staged bytes whose objective checks failed are never published: :func:`reconcile`
re-runs the checks first and refuses before any write while they fail again (the same bound render
encodes to the same bytes, so a new encode is a new authorization). Cancellation of a queued/running
export is the kernel's; a cancel that lands before publication removes the stage and nothing is
published, a cancel that lands after publication is refused by the kernel and the observed outcome
is ``completed``.
"""

from __future__ import annotations

import errno
import hashlib
import os
import shutil
from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from kinocut.contracts._common import ValueObject
from kinocut.contracts.conversation import (
    OUTPUT_PROFILE_VERSION,
    CommandReceipt,
    ConversationCommandRecord,
    SourceIdentity,
)
from kinocut.contracts.export_receipt import ExportReceipt, ObjectiveChecks
from kinocut.conversation._media import (
    EXPORT_CREATED_BY,
    KernelMediaBackend,
    MediaBackend,
    MediaFailed,
    ensure_render_job,
    job_output_path,
    retained_ranges,
    sha256_file,
)
from kinocut.conversation._objective import FrameIdOracle, run_objective_checks
from kinocut.errors import MCPVideoError
from kinocut.projectstore import conversation as journal
from kinocut.projectstore import render_jobs
from kinocut.projectstore.render_jobs import RenderJobRecord, RenderJobStatus
from kinocut.projectstore.store import Project, _project_lock, append_record_locked, read_records, validate_record
from kinocut.publication import atomic_output

#: The one byte copy of a publication (module attribute so a test can inject a full disk).
_copyfileobj = shutil.copyfileobj
RECORD_KIND = "export_receipt"
ExportOutcome = Literal["pending", "completed", "canceled", "failed", "reconciliation_needed"]
_EXCLUDED = frozenset(
    {"record_id", "supersedes", "created_at", "schema_version", "record_kind", "project_id", "created_by"}
)
_STAGE_NAME = "export_stage.mp4"


class ExportError(MCPVideoError):
    """An export step refused or failed; ``code`` is the observed, privacy-safe cause."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message, error_type="processing_error", code=code)


def _now() -> str:
    return datetime.now(UTC).isoformat()


def job_id_for(session_id: str, command_id: str) -> str:
    """The one kernel job an export authorization owns: derived from (session, command), never random."""
    return "job:" + hashlib.sha256(f"kinocut.conversation.export-job/v1|{session_id}|{command_id}".encode()).hexdigest()


class ExportAuthorization(ValueObject):
    """What one export was bound to when it was authorized — immutable by construction."""

    session_id: str
    edit_project_id: str
    command_id: str
    authorization_id: str
    payload_digest: str
    source_digest: str
    revision_id: str
    revision_number: int = Field(ge=0)
    ranges_frames: tuple[tuple[int, int], ...]
    retained_ranges_frames: tuple[tuple[int, int], ...]
    frame_count: int = Field(ge=1)
    expected_frames: int = Field(ge=1)
    output_profile_version: str
    preview_identity: str | None = None
    job_id: str


class ExportTicket(ValueObject):
    """What an export request returned: the command receipt and, when authorized, the binding."""

    receipt: CommandReceipt
    authorization: ExportAuthorization | None = None


def authorization_from_entry(
    project: Project, entry: ConversationCommandRecord, *, frame_count: int
) -> ExportAuthorization:
    """The binding a committed ``export`` journal entry carries (the revision number read from the kernel)."""
    retained = retained_ranges(entry.ranges_frames, frame_count)
    revision = journal.revision_by_id(project, entry.result_revision_id)
    return ExportAuthorization(
        session_id=entry.session_id,
        edit_project_id=entry.edit_project_id,
        command_id=entry.command_id,
        authorization_id=entry.record_id,
        payload_digest=entry.payload_digest,
        source_digest=entry.source_digest or "",
        revision_id=entry.result_revision_id or "",
        revision_number=revision.revision_number if revision else 0,
        ranges_frames=entry.ranges_frames,
        retained_ranges_frames=retained,
        frame_count=frame_count,
        expected_frames=sum(e - s for s, e in retained),
        output_profile_version=entry.output_profile_version or OUTPUT_PROFILE_VERSION,
        preview_identity=entry.preview_identity,
        job_id=job_id_for(entry.session_id, entry.command_id),
    )


def authorization_for(controller: Any, command_id: str) -> ExportAuthorization | None:
    """The committed authorization of ``command_id`` in this session, if there is one."""
    project = controller.project
    entry = journal.latest_commands(project, controller.session_id).get(command_id)
    if entry is None or entry.kind != "export" or entry.status != journal.CommandStatus.COMMITTED:
        return None
    return authorization_from_entry(project, entry, frame_count=controller.source.frame_count)


def authorize(
    controller: Any,
    *,
    command_id: str,
    epoch: int,
    base_revision_id: str,
    preview_identity: str | None = None,
) -> ExportTicket:
    """Bind an export to (source, revision, profile, preview); the binding is journaled before any media exists."""
    from kinocut.conversation import previews

    project = controller.project
    args = {"preview_identity": preview_identity}
    record = previews.identity_of(project, controller.session_id, preview_identity) if preview_identity else None
    if preview_identity is not None and (
        record is None or record.revision_id != base_revision_id or record.ranges_frames != _active_ranges(controller)
    ):
        receipt = journal.reject_command(
            project,
            session_id=controller.session_id,
            edit_project_id=controller.edit_project_id,
            kind="export",
            args=args,
            epoch=epoch,
            command_id=command_id,
            base_revision_id=base_revision_id,
            code="unsupported_property",
            message="preview_identity does not name a ready preview of the current revision and cut",
        )
        return ExportTicket(receipt=receipt)
    receipt = journal.submit_command(
        project,
        session_id=controller.session_id,
        edit_project_id=controller.edit_project_id,
        source=controller.source,
        kind="export",
        args=args,
        epoch=epoch,
        command_id=command_id,
        base_revision_id=base_revision_id,
    )
    if receipt.outcome != "committed":
        return ExportTicket(receipt=receipt)
    entry = journal.latest_commands(project, controller.session_id)[command_id]
    auth = authorization_from_entry(project, entry, frame_count=controller.source.frame_count)
    if receipt.message == "recorded outcome":  # a redelivery reports the recorded outcome, nothing new
        return ExportTicket(receipt=receipt.model_copy(update={"job_id": auth.job_id}), authorization=auth)
    message = "export authorized; render not started"
    try:
        job = ensure_job(project, auth, source=controller.source)
        message = f"export authorized; render {job.status.value}"
    except MediaFailed as exc:
        message = f"export authorized; render not started ({exc.code})"
    return ExportTicket(
        receipt=receipt.model_copy(update={"job_id": auth.job_id, "message": message}), authorization=auth
    )


def _active_ranges(controller: Any) -> tuple[tuple[int, int], ...]:
    active = journal.session_state(controller.project, controller.session_id).active_cut()
    return active.ranges_frames if active is not None else ()


def ensure_job(project: Project, auth: ExportAuthorization, *, source: SourceIdentity) -> RenderJobRecord:
    """The authorization's one render job; submitted at most once and only while its revision is the head."""
    return ensure_render_job(
        project,
        edit_project_id=auth.edit_project_id,
        source=source,
        revision_id=auth.revision_id,
        ranges_frames=auth.ranges_frames,
        job_id=auth.job_id,
        created_by=EXPORT_CREATED_BY,
    )


class ExportStatus(ValueObject):
    """The observed state of one export: job head from the kernel, publication from the receipts."""

    authorization: ExportAuthorization
    job_status: str | None
    job_error_code: str | None = None
    publication_state: str | None = None
    receipt: ExportReceipt | None = None
    outcome: ExportOutcome
    predates_current: bool
    message: str = ""


def receipts(project: Project) -> dict[str, ExportReceipt]:
    """Current export receipts by job id (receipts superseded by a later step are history)."""
    records = [r for r in read_records(project, RECORD_KIND) if isinstance(r, ExportReceipt)]
    superseded = {r.supersedes for r in records if r.supersedes}
    return {r.job_id: r for r in records if r.record_id not in superseded}


def status(project: Project, auth: ExportAuthorization, *, current_revision_id: str | None = None) -> ExportStatus:
    """Observed outcome only: every field is read back from the kernel job head and the receipt head."""
    job = render_jobs.find_render_job(project, auth.job_id)
    receipt = receipts(project).get(auth.job_id)
    predates = current_revision_id is not None and current_revision_id != auth.revision_id
    job_status = job.status.value if job else None
    canceled = job is not None and (job.status is RenderJobStatus.CANCELLED or job.stage == "cancellation_requested")
    if canceled:
        outcome: ExportOutcome = "canceled"
        message = "export canceled before publication"
    elif receipt is not None and receipt.publication_state == "published":
        outcome = "completed"
        message = f"export of revision {receipt.revision_id[7:19]} published"
    elif receipt is not None and receipt.publication_state == "reconciliation_needed":
        outcome = "reconciliation_needed"
        message = "export needs reconciliation: " + ", ".join(receipt.warnings)
    elif job is None:
        outcome = "pending"
        message = "export authorized; its render was not started"
    elif job.status is RenderJobStatus.FAILED:
        outcome = "failed"
        message = f"export render failed: {job.error_code}"
    else:
        outcome = "pending"
        message = "export authorized; render queued" if job.status is RenderJobStatus.QUEUED else "export rendering"
    if predates:
        message += "; it predates the current revision"
    return ExportStatus(
        authorization=auth,
        job_status=job_status,
        job_error_code=job.error_code if job else None,
        publication_state=receipt.publication_state if receipt else None,
        receipt=receipt,
        outcome=outcome,
        predates_current=predates,
        message=message,
    )


def staged_path(project: Project, job_id: str) -> Path:
    """The durable staging file inside the job's private directory (never the destination)."""
    return job_output_path(project, job_id).parents[2] / _STAGE_NAME


def finish(
    project: Project,
    auth: ExportAuthorization,
    *,
    destination: str,
    source: SourceIdentity,
    backend: MediaBackend | None = None,
    source_path: str | None = None,
    geometry: FrameIdOracle | None = None,
) -> ExportReceipt:
    """Encode, verify and publish one authorized export; resumable from staged bytes, idempotent when published.

    Raises :class:`ExportError` with the observed cause (``export_not_ready``, ``export_canceled``,
    ``source_changed``, ``objective_check_failed``, ``disk_full``, ``destination_conflict``,
    ``reconciliation_needed``). Nothing is published unless the bound job succeeded, the source
    bytes still match the bound identity, every objective check passed and no cancellation was
    requested at the moment of publication. ``objective_check_failed`` names the way out:
    :func:`reconcile` re-runs the checks; a new encode needs a new export authorization.
    """
    backend = backend or KernelMediaBackend()
    current = receipts(project).get(auth.job_id)
    if current is not None and current.publication_state == "published":
        return current
    staged = staged_path(project, auth.job_id)
    job = render_jobs.get_render_job(project, auth.job_id)
    if job.status is not RenderJobStatus.SUCCEEDED:
        code = (
            "export_canceled"
            if job.status is RenderJobStatus.CANCELLED or job.stage == "cancellation_requested"
            else "export_not_ready"
        )
        raise ExportError(code, f"the bound render job is {job.stage or job.status.value}")
    if current is not None and current.publication_state == "reconciliation_needed":
        # after the job check on purpose: a canceled job is reported as canceled here and by
        # reconcile, never as "reconcile first" pointing back at this refusal
        raise _reconciliation_refusal(current, staged_gone=not staged.is_file())
    try:
        source_ok = source.sha256 == auth.source_digest and (
            source_path is None or sha256_file(Path(source_path)) == auth.source_digest
        )
    except OSError:  # missing or unreadable bytes are a change too, never a raw filesystem error
        source_ok = False
    if not source_ok:
        raise ExportError(
            "source_changed",
            "the source bytes no longer match the identity this export was bound to; "
            "re-import the clip and export again",
        )
    fps = Fraction(source.fps_num, source.fps_den)
    staged_ok = staged.is_file() and current is not None and sha256_file(staged) == current.output_sha256
    if not staged_ok:
        if staged.exists():
            staged.unlink()
        staged.parent.mkdir(parents=True, exist_ok=True)
        try:
            backend.export_encode(job_output_path(project, auth.job_id), staged)
        except MCPVideoError as exc:
            raise ExportError(exc.code or "export_encode_failed", "the export encode failed") from exc
        frames, duration = backend.container_shape(staged, fps=fps)
        current = _append_staged(
            project, auth, source, staged, started=job.created_at, output_frames=frames, output_duration=duration
        )
    verifying = _supersede(project, current, publication_state="verifying")
    checks = backend.objective_checks(
        staged,
        source=source,
        retained=auth.retained_ranges_frames,
        expected_frames=auth.expected_frames,
        geometry=geometry,
    )
    if not checks.all_ok:
        _supersede(
            project,
            verifying,
            publication_state="reconciliation_needed",
            objective_checks=checks,
            warnings=(*verifying.warnings, "objective_check_failed"),
        )
        raise _objective_failed(checks, next_step="reconcile re-runs the checks; " + _NEW_AUTHORIZATION)
    return _publish(project, auth, verifying, staged, destination, checks=checks)


_NEW_AUTHORIZATION = "encoding again needs a new export authorization"


def _objective_failed(checks: ObjectiveChecks, *, next_step: str) -> ExportError:
    """The refusal for staged bytes that did not pass every objective check.

    Always an :class:`ExportError` with a code; the receipt validator's contract error stays
    unreachable from publication. ``next_step`` names the true way out for the caller.
    """
    return ExportError("objective_check_failed", "; ".join(checks.details) + "; nothing was published; " + next_step)


def _reconciliation_refusal(head: ExportReceipt, *, staged_gone: bool) -> ExportError:
    """Refuse a ``reconciliation_needed`` export that this call cannot advance, naming the true way out.

    ``finish`` and ``reconcile`` share this so their guidance never points at each other: staged
    bytes that are gone need a new export authorization (``finish`` refuses the receipt);
    anything else is recovered by :func:`reconcile`.
    """
    if staged_gone:
        return ExportError(
            "reconciliation_needed",
            "this export needs reconciliation ("
            + ", ".join(head.warnings)
            + ") and its staged bytes are gone; authorize a new export to encode again",
        )
    return ExportError("reconciliation_needed", "reconcile this export before retrying: " + ", ".join(head.warnings))


def _publish(
    project: Project,
    auth: ExportAuthorization,
    verifying: ExportReceipt,
    staged: Path,
    destination: str,
    *,
    checks: ObjectiveChecks,
    warnings: tuple[str, ...] | None = None,
) -> ExportReceipt:
    """Publish staged bytes under the project lock, re-checking the job for a stop request first.

    ``warnings`` are the standing warnings the published receipt keeps (transient failure codes of an
    earlier attempt are dropped here rather than by another record).

    The one publication gate: a verdict that is not measured all-ok refuses here, before the lock and
    before any byte is written, whatever the caller concluded.
    """
    if not checks.all_ok:
        raise _objective_failed(
            checks, next_step="a failed or unmeasured verdict is never published; " + _NEW_AUTHORIZATION
        )
    standing = verifying.warnings if warnings is None else warnings
    with _project_lock(project):
        job = render_jobs.find_render_job(project, auth.job_id)
        if job is None or job.status is not RenderJobStatus.SUCCEEDED:
            _supersede_locked(
                project,
                verifying,
                publication_state="reconciliation_needed",
                objective_checks=checks,
                warnings=(*standing, "canceled_before_publication"),
            )
            raise ExportError("export_canceled", "a cancellation landed before publication; nothing was published")
        target = Path(destination)
        if os.path.lexists(target):
            if target.is_file() and sha256_file(target) == verifying.output_sha256:
                return _supersede_locked(
                    project,
                    verifying,
                    publication_state="published",
                    objective_checks=checks,
                    warnings=(*_without(standing, "canceled_before_publication"), "receipt_recovered"),
                    finished_at=_now(),
                )
            _supersede_locked(
                project,
                verifying,
                publication_state="reconciliation_needed",
                objective_checks=checks,
                warnings=(*standing, "destination_conflict"),
            )
            raise ExportError(
                "destination_conflict", "the destination already holds other bytes; it was not overwritten"
            )
        try:
            with (
                atomic_output(os.fspath(target)) as temporary,
                staged.open("rb") as reader,
                open(temporary, "wb") as writer,
            ):
                _copyfileobj(reader, writer, 1 << 20)
        except OSError as exc:
            raise _publication_failure(project, verifying, checks, exc, locked=True) from exc
        except MCPVideoError as exc:
            raise _publication_failure(project, verifying, checks, exc, locked=True) from exc
        return _supersede_locked(
            project,
            verifying,
            publication_state="published",
            objective_checks=checks,
            warnings=_without(standing, "canceled_before_publication"),
            finished_at=_now(),
        )


def _publication_failure(
    project: Project, head: ExportReceipt, checks: ObjectiveChecks, exc: BaseException, *, locked: bool = False
) -> ExportError:
    """Record a failed publication as ``reconciliation_needed`` (``locked``: the caller holds the lock)."""
    code = "disk_full" if _is_enospc(exc) else "publication_failed"
    changes = {
        "publication_state": "reconciliation_needed",
        "objective_checks": checks,
        "warnings": (*head.warnings, code),
    }
    (_supersede_locked if locked else _supersede)(project, head, **changes)
    return ExportError(code, "the destination could not be written; nothing was published")


def reconcile(
    project: Project,
    auth: ExportAuthorization,
    *,
    destination: str,
    source: SourceIdentity,
    backend: MediaBackend | None = None,
    geometry: FrameIdOracle | None = None,
) -> ExportReceipt:
    """Reconcile media and journal before a retry; never publishes twice and never overwrites.

    * no receipt, or the job is not succeeded → :func:`finish` decides (nothing to reconcile yet);
    * ``staged`` / ``verifying`` / ``reconciliation_needed`` with intact staged bytes → re-run the
      checks whenever the recorded verdict did not pass (unmeasured or failed), then publish once;
      a verdict that fails again refuses before any write;
    * destination already holds the authorized bytes → adopted (``receipt_recovered``);
    * staged bytes gone → :func:`finish` encodes again while the receipt is not itself
      ``reconciliation_needed``; otherwise the way out is a new export authorization.
    """
    backend = backend or KernelMediaBackend()
    current = receipts(project).get(auth.job_id)
    job = render_jobs.find_render_job(project, auth.job_id)
    if (
        current is None
        or current.publication_state == "published"
        or job is None
        or job.status is not RenderJobStatus.SUCCEEDED
    ):
        return finish(project, auth, destination=destination, source=source, backend=backend, geometry=geometry)
    staged = staged_path(project, auth.job_id)
    if not staged.is_file() or sha256_file(staged) != current.output_sha256:
        if current.publication_state == "reconciliation_needed":
            raise _reconciliation_refusal(current, staged_gone=True)
        raise ExportError("reconciliation_needed", "the staged bytes are gone; encode again with finish()")
    warnings = _without(
        _without(_without(current.warnings, "disk_full"), "publication_failed"), "objective_check_failed"
    )
    checks = current.objective_checks
    if not checks.all_ok:  # measured-and-failed counts: a failed receipt's verdict is re-run, never trusted
        verifying = _supersede(project, current, publication_state="verifying")
        checks = backend.objective_checks(
            staged,
            source=source,
            retained=auth.retained_ranges_frames,
            expected_frames=auth.expected_frames,
            geometry=geometry,
        )
        if not checks.all_ok:
            _supersede(
                project,
                verifying,
                publication_state="reconciliation_needed",
                objective_checks=checks,
                warnings=(*warnings, "objective_check_failed"),
            )
            raise _objective_failed(
                checks, next_step="the checks failed again on the staged bytes; " + _NEW_AUTHORIZATION
            )
        current = verifying
    return _publish(project, auth, current, staged, destination, checks=checks, warnings=warnings)


def cancel(project: Project, auth: ExportAuthorization) -> RenderJobRecord:
    """Cancel the export's job through the kernel; a completed job is refused (observed, not assumed)."""
    return render_jobs.cancel_render_job(project, auth.job_id)


# --- receipt helpers (each append supersedes the previous receipt of the export) ----------------------


def _base_fields(project: Project, head: ExportReceipt) -> dict[str, Any]:
    """The head's fields without its identity, ready to be re-stamped on the superseding record."""
    return {
        **head.model_dump(mode="json", exclude=_EXCLUDED),
        "project_id": project.project_id,
        "created_by": head.created_by,
        "created_at": _now(),
    }


def _unmeasured() -> ObjectiveChecks:
    return ObjectiveChecks(
        decode_ok=False,
        dims_ok=False,
        cfr_ok=False,
        boundaries_within_1_frame=False,
        sync_within_1_frame=False,
        stream_policy_ok=False,
        details=("not yet measured",),
    )


def _warnings(project: Project, auth: ExportAuthorization) -> tuple[str, ...]:
    head = journal.head_revision(project, auth.edit_project_id)
    return ("predates_current_revision",) if head is not None and head != auth.revision_id else ()


def _without(warnings: tuple[str, ...], code: str) -> tuple[str, ...]:
    return tuple(w for w in warnings if w != code)


def _is_enospc(exc: BaseException) -> bool:
    seen: set[int] = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        if isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
            return True
        exc = exc.__cause__  # type: ignore[assignment]
    return False


def _append_staged(
    project: Project,
    auth: ExportAuthorization,
    source: SourceIdentity,
    staged: Path,
    *,
    started: str,
    output_frames: int,
    output_duration: int,
) -> ExportReceipt:
    receipt = validate_record(
        ExportReceipt,
        {
            "session_id": auth.session_id,
            "edit_project_id": auth.edit_project_id,
            "job_id": auth.job_id,
            "source_identity": source.model_dump(mode="json"),
            "revision_id": auth.revision_id,
            "output_profile_version": auth.output_profile_version,
            "preview_identity": auth.preview_identity,
            "retained_ranges_frames": [list(r) for r in auth.retained_ranges_frames],
            "output_sha256": sha256_file(staged),
            "output_frames": output_frames,
            "output_duration_frames": output_duration,
            "objective_checks": _unmeasured().model_dump(mode="json"),
            "publication_state": "staged",
            "started_at": started,
            "finished_at": None,
            "model_execution_location": "local",
            "warnings": _warnings(project, auth),
            "project_id": project.project_id,
            "created_by": journal.CREATED_BY,
            "created_at": _now(),
        },
    )
    with _project_lock(project):
        return append_record_locked(project, receipt)  # type: ignore[return-value]


def _supersede(project: Project, head: ExportReceipt, **changes: Any) -> ExportReceipt:
    """Supersede the export's current receipt (takes the project lock; never call it with the lock held)."""
    with _project_lock(project):
        return _supersede_locked(project, head, **changes)


def _supersede_locked(project: Project, head: ExportReceipt, **changes: Any) -> ExportReceipt:
    """Supersede the export's current receipt while the caller holds the project lock."""
    fields = {**_base_fields(project, head), **changes}
    checks = changes.get("objective_checks")
    if isinstance(checks, ObjectiveChecks) and checks.decoded_frames:
        fields["output_frames"] = checks.decoded_frames  # the decoded count replaces the container count
    latest = receipts(project).get(head.job_id)
    if latest is None or latest.record_id != head.record_id:
        return latest if latest is not None else head
    return append_record_locked(  # type: ignore[return-value]
        project, validate_record(ExportReceipt, {**fields, "supersedes": head.record_id})
    )


__all__ = [
    "EXPORT_CREATED_BY",
    "RECORD_KIND",
    "ExportAuthorization",
    "ExportError",
    "ExportOutcome",
    "ExportStatus",
    "ExportTicket",
    "authorization_for",
    "authorization_from_entry",
    "authorize",
    "cancel",
    "ensure_job",
    "finish",
    "job_id_for",
    "receipts",
    "reconcile",
    "run_objective_checks",
    "staged_path",
    "status",
]
