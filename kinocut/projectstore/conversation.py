"""Durable conversation command journal for voice-editing sessions (V01 contract section 3).

One command = one journal entry, then one kernel revision, then the entry's ``committed``
supersession — all under the store's existing project lock, so one command commits at a time
across processes and a redelivered or racing command id reads the settled entry instead of
racing it. A crash between any two appends releases the lock and is reconstructed from the
journal (:func:`reconcile_session`): the entry stores the full removal descriptor, not only its
hash, so the revision it describes is found — or completed exactly once — and never duplicated.

Session state is a pure function of the journal plus the revision records: an *edit sequence*
(the root revision and every committed set/adjust/clear revision) with a *cursor* and a *redo
stack*. Undo and redo are forward revisions that re-pin the cursor (contract D4); any new edit
clears the redo stack, so a redo branch never outlives a later edit.

Concurrency contract: every public entry point here takes ``_project_lock`` once and only calls
the ``*_locked`` kernels inside it (the lock is an flock and not re-entrant). Nothing in this
module writes a record, a revision or a status outside that lock.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from kinocut.contracts._errors import INVALID_RECORD, contract_error
from kinocut.contracts.adapter import validate_record
from kinocut.contracts.conversation import (
    CommandReceipt,
    CommandStatus,
    OUTPUT_PROFILE_VERSION,
    ConversationCommandRecord,
    FrameRange,
    SourceIdentity,
    command_status_transition,
)
from kinocut.contracts.trusted_execution import EditRevisionRecord
from kinocut.errors import MCPVideoError
from kinocut.projectstore.compat import compile_repurpose_slice_locked
from kinocut.projectstore.disfluency_cuts import compile_frame_removal_plan, frame_removal_descriptor
from kinocut.projectstore.edit_projects import append_revision_locked, get_branch, redo_locked
from kinocut.projectstore.store import Project, _project_lock, append_record_locked, read_records

CREATED_BY = "tool:conversation"
RECORD_KIND = "conversation_command"
_EDIT_KINDS = frozenset({"set_removal", "adjust_removal", "clear_removal"})
_CURSOR_KINDS = frozenset({"undo", "redo"})
# Artifact requests never change the revision: they journal the binding (revision, ranges, profile,
# preview) they were authorized against and commit in place, so a later edit cannot retarget them.
_ARTIFACT_KINDS = frozenset({"request_preview", "export"})
_CUT_LABELS = ("One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Eleven", "Twelve")

__all__ = [
    "CREATED_BY",
    "OUTPUT_PROFILE_VERSION",
    "RECORD_KIND",
    "CommandRejected",
    "SessionState",
    "advance_epoch",
    "cut_id_for",
    "latest_commands",
    "payload_digest",
    "read_journal",
    "receipt_for",
    "reconcile_session",
    "reject_command",
    "root_revision",
    "session_state",
    "start_session",
    "submit_command",
]


class CommandRejected(MCPVideoError):
    """A command the kernel refuses before mutating; ``rejection_code`` is the observable code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message, error_type="validation_error", code=code)
        self.rejection_code = code


@dataclass(frozen=True)
class SessionState:
    """Reconstructed session state: edit sequence (root first), cursor, redo stack, epoch, cuts."""

    edit_sequence: tuple[str, ...] = ()
    cursor: int = 0
    redo_stack: tuple[int, ...] = ()
    epoch: int = 0
    cut_ordinal: int = 0
    edits: tuple[ConversationCommandRecord, ...] = ()  # committed set/adjust/clear entries that made a revision

    @property
    def head_edit_revision_id(self) -> str | None:
        """The edit revision whose state is current (``None`` until the session is started)."""
        return self.edit_sequence[self.cursor] if self.edit_sequence else None

    @property
    def can_undo(self) -> bool:
        return self.cursor > 0

    @property
    def can_redo(self) -> bool:
        return bool(self.redo_stack)

    def active_cut(self) -> ConversationCommandRecord | None:
        """The committed removal entry for the current edit revision, or ``None`` when none is active."""
        current = self.head_edit_revision_id
        for entry in self.edits:
            if entry.result_revision_id == current:
                return entry if entry.cut_id is not None else None
        return None


def _now() -> str:
    return datetime.now(UTC).isoformat()


# --- reads (lock-free; every mutating entry point re-reads under the lock) ---------------------------


def read_journal(project: Project, session_id: str) -> list[ConversationCommandRecord]:
    """Every journal entry of one session in append order (superseded entries included)."""
    return [
        r
        for r in read_records(project, RECORD_KIND)
        if isinstance(r, ConversationCommandRecord) and r.session_id == session_id
    ]


def latest_commands(project: Project, session_id: str) -> dict[str, ConversationCommandRecord]:
    """The newest entry per command id (a status supersession replaces the entry it supersedes)."""
    latest: dict[str, ConversationCommandRecord] = {}
    for entry in read_journal(project, session_id):
        latest[entry.command_id] = entry
    return latest


def payload_digest(kind: str, args: Mapping[str, Any], epoch: int, base_revision_id: str | None) -> str:
    """``sha256`` over the canonical JSON of the command payload (kind, typed args, epoch, base)."""
    payload = {"kind": kind, "args": _plain(args), "epoch": epoch, "base_revision_id": base_revision_id}
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _plain(value: Any) -> Any:
    """Canonical JSON for the payload digest; a range digests the same whatever shape carried it."""
    if isinstance(value, FrameRange):
        return [value.start_frame, value.end_frame]
    if isinstance(value, Mapping):
        if "start_frame" in value and "end_frame" in value and len(value) == 2:
            return [int(value["start_frame"]), int(value["end_frame"])]
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def cut_id_for(session_id: str, ordinal: int) -> tuple[str, str]:
    """Deterministic ``cut_id`` and spoken label for a session's n-th distinct removal."""
    digest = hashlib.sha256(json.dumps([session_id, ordinal], separators=(",", ":")).encode()).hexdigest()
    word = _CUT_LABELS[ordinal - 1] if ordinal <= len(_CUT_LABELS) else str(ordinal)
    return f"cut:{digest[:32]}", f"Cut {word}"


def session_state(
    project: Project, session_id: str, *, entries: list[ConversationCommandRecord] | None = None
) -> SessionState:
    """Rebuild the cursor/redo/epoch/cut state from committed journal entries (pure read).

    A committed entry whose result revision equals its base is a no-op (``unchanged``) and moves
    nothing but the epoch. Callers that already hold the journal pass ``entries`` to avoid a second read.
    """
    edits: list[ConversationCommandRecord] = []
    entries = read_journal(project, session_id) if entries is None else entries
    sequence: list[str] = []
    if entries:
        root = root_revision(project, entries[0].edit_project_id)
        if root is not None:
            sequence.append(root)
    cursor, redo_stack, epoch, ordinal = 0, [], 0, 0
    for entry in entries:
        if entry.status != CommandStatus.COMMITTED:
            continue
        epoch = max(epoch, entry.epoch)
        if entry.result_revision_id is None or entry.result_revision_id == entry.base_revision_id:
            continue
        if entry.kind in _EDIT_KINDS:
            edits.append(entry)
            sequence.append(entry.result_revision_id)
            cursor = len(sequence) - 1
            redo_stack = []
            ordinal = max(ordinal, entry.cut_ordinal or 0)
        elif entry.kind == "undo" and cursor > 0:
            cursor -= 1
            redo_stack.append(cursor + 1)
        elif entry.kind == "redo" and redo_stack:
            cursor = redo_stack.pop()
    return SessionState(
        edit_sequence=tuple(sequence),
        cursor=cursor,
        redo_stack=tuple(redo_stack),
        epoch=epoch,
        cut_ordinal=ordinal,
        edits=tuple(edits),
    )


def root_revision(project: Project, edit_project_id: str) -> str | None:
    """Revision 1 of the edit project (no parent, no removal): the state a session's cursor starts at."""
    for record in read_records(project, "edit_revision"):
        if record.edit_project_id == edit_project_id and record.parent_revision_id is None:
            return record.record_id
    return None


def head_revision(project: Project, edit_project_id: str) -> str | None:
    return get_branch(project, edit_project_id).head_revision_id


def revision_by_id(project: Project, revision_id: str | None) -> EditRevisionRecord | None:
    if revision_id is None:
        return None
    for record in read_records(project, "edit_revision"):
        if record.record_id == revision_id:
            return record  # type: ignore[return-value]
    raise contract_error("revision not found", INVALID_RECORD)


def operation_id_for(entry: ConversationCommandRecord) -> str | None:
    """Re-compile the entry's stored descriptor to its durable operation id."""
    if entry.source_digest is None or entry.frame_rate is None or entry.frame_count is None or not entry.ranges_frames:
        return None
    return compile_frame_removal_plan(
        source_digest=entry.source_digest,
        frame_rate=entry.frame_rate,
        frame_count=entry.frame_count,
        ranges_frames=entry.ranges_frames,
    ).operation_id


def receipt_for(project: Project, entry: ConversationCommandRecord, message: str = "") -> CommandReceipt:
    """The recorded outcome of one journal entry as the adapter-facing receipt."""
    return _receipt(entry, project, message)


# --- locked writes: every function below this line is called with the project lock held ------------------


def start_session_locked(project: Project, edit_project_id: str) -> str:
    """Append the root revision (no removal) a session's edit sequence grows from; idempotent, lock held."""
    head = head_revision(project, edit_project_id)
    if head is not None:
        return head
    return append_revision_locked(
        project, edit_project_id, operation_ids=(), base_revision_id=None, created_by=CREATED_BY
    ).record_id


def start_session(project: Project, edit_project_id: str) -> str:
    """Append the root revision (no removal) a session's edit sequence grows from; idempotent."""
    with _project_lock(project):
        return start_session_locked(project, edit_project_id)


def _append(project: Project, fields: Mapping[str, Any], supersedes: str | None = None) -> ConversationCommandRecord:
    """Append one journal entry; the caller holds the project lock (see the module docstring)."""
    record = validate_record(
        ConversationCommandRecord,
        {
            **fields,
            "project_id": project.project_id,
            "created_by": CREATED_BY,
            "created_at": _now(),
            **({"supersedes": supersedes} if supersedes else {}),
        },
    )
    return append_record_locked(project, record)  # type: ignore[return-value]


def _superseding(entry: ConversationCommandRecord, **changes: Any) -> dict[str, Any]:
    """The same journal entry with new status fields (everything else byte-identical).

    The lifecycle is checked here, at the one place a status changes: a settled entry never moves.
    """
    target = changes.get("status")
    if isinstance(target, CommandStatus) and not command_status_transition(entry.status, target):
        raise contract_error(f"a {entry.status} journal entry cannot become {target}", INVALID_RECORD)
    excluded = {"record_id", "supersedes", "created_at", "schema_version", "record_kind", "project_id", "created_by"}
    return {**entry.model_dump(mode="json", exclude=excluded), **changes}


def _receipt(entry: ConversationCommandRecord, project: Project, message: str) -> CommandReceipt:
    revision = revision_by_id(project, entry.result_revision_id) if entry.status == CommandStatus.COMMITTED else None
    return CommandReceipt(
        session_id=entry.session_id,
        command_id=entry.command_id,
        payload_digest=entry.payload_digest,
        kind=entry.kind,
        epoch=entry.epoch,
        outcome="rejected" if entry.status == CommandStatus.REJECTED else "committed",
        rejection_code=entry.rejection_code,
        revision_id=revision.record_id if revision else None,
        revision_number=revision.revision_number if revision else None,
        cut_id=entry.cut_id,
        label=entry.label,
        ranges_frames=entry.ranges_frames,
        operation_id=operation_id_for(entry),
        job_id=entry.job_id,
        message=message,
    )


def _reject(project: Project, fields: Mapping[str, Any], code: str, message: str) -> CommandReceipt:
    return _receipt(
        _append(project, {**fields, "status": CommandStatus.REJECTED, "rejection_code": code}), project, message
    )


def _reuse_receipt(
    existing: ConversationCommandRecord, *, digest: str, kind: str, epoch: int, command_id: str
) -> CommandReceipt:
    """The same command id came back with another payload: refused, and never journaled under that id."""
    return CommandReceipt(
        session_id=existing.session_id,
        command_id=command_id,
        payload_digest=digest,
        kind=kind,  # type: ignore[arg-type]
        epoch=epoch,
        outcome="rejected",
        rejection_code="command_id_reuse",
        message="command_id was already recorded for a different payload",
    )


def _recorded_outcome(
    project: Project,
    edit_project_id: str,
    existing: ConversationCommandRecord,
    *,
    digest: str,
    kind: str,
    epoch: int,
    command_id: str,
) -> CommandReceipt:
    """Answer a taken command id from its journal entry (settling an interrupted commit first).

    The caller holds the project lock, so the settle here cannot race the original writer: either
    that writer finished before the lock changed hands (the entry is settled) or it crashed (we finish).
    """
    if existing.payload_digest != digest:
        return _reuse_receipt(existing, digest=digest, kind=kind, epoch=epoch, command_id=command_id)
    if existing.status == CommandStatus.APPENDED:
        _reconcile_locked(project, edit_project_id, existing.session_id)
        existing = latest_commands(project, existing.session_id)[command_id]
    return _receipt(existing, project, "recorded outcome")


# --- public commands: each takes the project lock exactly once ------------------------------------------------


def advance_epoch(
    project: Project, session_id: str, edit_project_id: str, *, epoch: int, command_id: str
) -> CommandReceipt:
    """Record that an interpretive turn superseded earlier ones: lower epochs can no longer commit.

    A taken command id is answered from its record, or refused as ``command_id_reuse`` for another
    payload, exactly like :func:`submit_command`. An interrupt carries no base revision (the caller
    supplies only the epoch), so its digest covers the payload alone; the live head is recorded on
    the entry for state reconstruction but never enters the digest. A redelivery after another
    commit moved the head therefore answers the recorded outcome, not a payload collision.
    """
    with _project_lock(project):
        head = head_revision(project, edit_project_id)
        if head is None:
            raise contract_error("the session has no revision yet", INVALID_RECORD)
        digest = payload_digest("advance_epoch", {"epoch": epoch}, epoch, None)
        existing = latest_commands(project, session_id).get(command_id)
        if existing is not None:
            return _recorded_outcome(
                project,
                edit_project_id,
                existing,
                digest=digest,
                kind="advance_epoch",
                epoch=epoch,
                command_id=command_id,
            )
        return _receipt(
            _append(
                project,
                {
                    "session_id": session_id,
                    "edit_project_id": edit_project_id,
                    "command_id": command_id,
                    "payload_digest": digest,
                    "kind": "advance_epoch",
                    "epoch": epoch,
                    "base_revision_id": head,
                    "status": CommandStatus.COMMITTED,
                    "result_revision_id": head,
                },
            ),
            project,
            f"epoch {epoch}",
        )


def reject_command(
    project: Project,
    *,
    session_id: str,
    edit_project_id: str,
    kind: str,
    args: Mapping[str, Any],
    epoch: int,
    command_id: str,
    base_revision_id: str | None,
    code: str,
    message: str,
) -> CommandReceipt:
    """Journal a refusal the controller decided before validation (e.g. an unqualified source property).

    A taken command id is answered from its record — or refused as ``command_id_reuse`` for another
    payload — exactly like :func:`submit_command`; a refusal never shadows the real outcome.
    """
    with _project_lock(project):
        digest = payload_digest(kind, args, epoch, base_revision_id)
        existing = latest_commands(project, session_id).get(command_id)
        if existing is not None:
            return _recorded_outcome(
                project, edit_project_id, existing, digest=digest, kind=kind, epoch=epoch, command_id=command_id
            )
        return _reject(
            project,
            {
                "session_id": session_id,
                "edit_project_id": edit_project_id,
                "command_id": command_id,
                "payload_digest": digest,
                "kind": kind,
                "epoch": epoch,
                "base_revision_id": base_revision_id,
            },
            code,
            message,
        )


def submit_command(
    project: Project,
    *,
    session_id: str,
    edit_project_id: str,
    source: SourceIdentity,
    kind: str,
    args: Mapping[str, Any],
    epoch: int,
    command_id: str,
    base_revision_id: str | None,
) -> CommandReceipt:
    """Validate, journal, commit and journal again; a redelivered command id returns its recorded outcome.

    Fault families 1-3 of the verifier protocol: duplicate delivery (same payload) returns the
    recorded outcome with no second mutation; the same command id with another payload is
    ``command_id_reuse`` (never journaled under that id, so it cannot shadow the real outcome);
    a stale base revision is ``stale_revision``; a superseded epoch is ``superseded_epoch``.
    Rejections are journaled so the code stays observable after a restart. The whole sequence
    runs under the project lock, so two processes delivering the same id serialise: the second
    reads the first one's settled entry.
    """
    with _project_lock(project):
        return _submit_locked(
            project,
            session_id=session_id,
            edit_project_id=edit_project_id,
            source=source,
            kind=kind,
            args=args,
            epoch=epoch,
            command_id=command_id,
            base_revision_id=base_revision_id,
        )


def _submit_locked(
    project: Project,
    *,
    session_id: str,
    edit_project_id: str,
    source: SourceIdentity,
    kind: str,
    args: Mapping[str, Any],
    epoch: int,
    command_id: str,
    base_revision_id: str | None,
) -> CommandReceipt:
    state = session_state(project, session_id)
    head = head_revision(project, edit_project_id)
    digest = payload_digest(kind, args, epoch, base_revision_id)
    fields = {
        "session_id": session_id,
        "edit_project_id": edit_project_id,
        "command_id": command_id,
        "payload_digest": digest,
        "kind": kind,
        "epoch": epoch,
        "base_revision_id": base_revision_id,
    }
    existing = latest_commands(project, session_id).get(command_id)
    if existing is not None:
        return _recorded_outcome(
            project, edit_project_id, existing, digest=digest, kind=kind, epoch=epoch, command_id=command_id
        )
    if epoch < state.epoch:
        return _reject(project, fields, "superseded_epoch", f"epoch {epoch} was superseded by epoch {state.epoch}")
    if head is None or base_revision_id != head:
        return _reject(
            project, fields, "stale_revision", "the expected base revision is not the current head; refresh and retry"
        )
    plan = plan_command(state, session_id, source, kind, args)
    if isinstance(plan, CommandRejected):
        return _reject(project, fields, plan.rejection_code, str(plan))
    if plan is None:  # a no-op edit (same removal as the current state): nothing to commit
        return _receipt(
            _append(project, {**fields, "status": CommandStatus.COMMITTED, "result_revision_id": head}),
            project,
            "unchanged",
        )
    return _commit_entry(project, _append(project, _appended_fields(fields, source, plan)))


def _appended_fields(fields: Mapping[str, Any], source: SourceIdentity, plan: _Planned) -> dict[str, Any]:
    """The durable intent of a validated command: its full descriptor, cut identity and cursor target."""
    descriptor = (
        {
            "source_digest": source.sha256,
            "frame_rate": (source.fps_num, source.fps_den),
            "frame_count": source.frame_count,
            "ranges_frames": plan.ranges_frames,
        }
        if plan.ranges_frames
        else {}
    )
    cut = {"cut_id": plan.cut_id, "label": plan.label, "cut_ordinal": plan.cut_ordinal} if plan.cut_id else {}
    cursor = {"cursor_revision_id": plan.cursor_revision_id} if plan.cursor_revision_id else {}
    binding = (
        {
            "preview_domain": plan.preview_domain,
            "preview_identity": plan.preview_identity,
            "output_profile_version": plan.output_profile_version,
            "job_id": plan.job_id,
        }
        if plan.artifact_kind in _ARTIFACT_KINDS
        else {}
    )
    return {**fields, "status": CommandStatus.APPENDED, **descriptor, **cut, **cursor, **binding}


@dataclass(frozen=True)
class _Planned:
    """What a validated command will commit: a removal descriptor, a clear, or a cursor move."""

    ranges_frames: tuple[tuple[int, int], ...] = ()
    cut_id: str | None = None
    label: str | None = None
    cut_ordinal: int | None = None
    cursor_revision_id: str | None = None  # undo/redo: the edit revision whose state becomes current
    # artifact requests: the binding they were authorized against
    artifact_kind: str | None = None
    preview_domain: str | None = None
    preview_identity: str | None = None
    output_profile_version: str | None = None
    job_id: str | None = None


def _int_frame(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise CommandRejected("invalid_range", f"{name} must be an integer source frame index")
    return value


def _cut_ref_matches(active: ConversationCommandRecord, ref: Any) -> bool:
    return ref in (None, "", active.cut_id, active.label)


def _frame_range(raw: Any) -> tuple[int, int] | None:
    """``[start_frame, end_frame)`` from a ``FrameRange``, a mapping with both keys, or a 2-tuple."""
    if isinstance(raw, FrameRange):
        return raw.start_frame, raw.end_frame
    if isinstance(raw, Mapping):
        if "start_frame" not in raw or "end_frame" not in raw:
            return None
        return _int_frame(raw["start_frame"], "start_frame"), _int_frame(raw["end_frame"], "end_frame")
    if isinstance(raw, (list, tuple)) and len(raw) == 2:
        return _int_frame(raw[0], "start_frame"), _int_frame(raw[1], "end_frame")
    return None


def plan_command(
    state: SessionState,
    session_id: str,
    source: SourceIdentity,
    kind: str,
    args: Mapping[str, Any],
) -> _Planned | CommandRejected | None:
    """Validate a mutation against the current state; return what to commit, a rejection, or ``None`` for a no-op."""
    from kinocut.conversation.time_ranges import RangeRejected, merge_ranges, validate_range

    active = state.active_cut()
    try:
        if kind == "set_removal":
            span = _frame_range(args.get("range"))
            if span is None:
                raise CommandRejected("invalid_range", "a removal needs a [start_frame, end_frame) range")
            removed = merge_ranges([validate_range(*span, source.frame_count)], source.frame_count)
            if active is not None and removed == active.ranges_frames:
                return None
            ordinal = state.cut_ordinal + 1
            cut_id, label = cut_id_for(session_id, ordinal)
            return _Planned(ranges_frames=removed, cut_id=cut_id, label=label, cut_ordinal=ordinal)
        if kind == "adjust_removal":
            if active is None:
                return CommandRejected("unknown_cut", "there is no active cut to adjust")
            if not _cut_ref_matches(active, args.get("cut_ref")):
                return CommandRejected("unknown_cut", "no active cut matches that reference")
            old_start, old_end = active.ranges_frames[0]
            span = _frame_range(args.get("range"))
            if span is None:
                start = (
                    old_start if args.get("start_frame") is None else _int_frame(args.get("start_frame"), "start_frame")
                )
                end = old_end if args.get("end_frame") is None else _int_frame(args.get("end_frame"), "end_frame")
                span = (start, end)
            removed = merge_ranges([validate_range(*span, source.frame_count)], source.frame_count)
            if removed == active.ranges_frames:
                return None
            return _Planned(
                ranges_frames=removed, cut_id=active.cut_id, label=active.label, cut_ordinal=active.cut_ordinal
            )
        if kind == "clear_removal":
            if active is None:
                return CommandRejected("unknown_cut", "there is no active cut to clear")
            if not _cut_ref_matches(active, args.get("cut_ref")):
                return CommandRejected("unknown_cut", "no active cut matches that reference")
            return _Planned()
        if kind == "undo":
            if not state.can_undo:
                return CommandRejected("nothing_to_undo", "there is nothing to undo")
            target = state.edit_sequence[state.cursor - 1]
            return _Planned(cursor_revision_id=target)
        if kind == "redo":
            if not state.can_redo:
                return CommandRejected("not_redoable", "there is nothing to redo")
            return _Planned(cursor_revision_id=state.edit_sequence[state.redo_stack[-1]])
        if kind in _ARTIFACT_KINDS:
            return _plan_artifact(state, kind, args)
    except RangeRejected as exc:
        return CommandRejected(exc.rejection_code, str(exc))
    return CommandRejected("unsupported_operation", f"{kind} is not a mutating operation of this build")


def _plan_artifact(state: SessionState, kind: str, args: Mapping[str, Any]) -> _Planned | CommandRejected:
    """Plan a preview or an export: it binds what it was authorized against and changes no revision."""
    active = state.active_cut()
    if kind == "request_preview":
        domain = args.get("domain", "edited")
        if domain not in {"original", "edited"}:
            return CommandRejected("unsupported_property", "a preview domain is 'original' or 'edited'")
        if domain == "edited" and active is None:
            return CommandRejected("nothing_to_render", "there is no edit to preview yet")
        return _Planned(
            ranges_frames=active.ranges_frames if active is not None else (),
            cut_id=active.cut_id if active is not None else None,
            label=active.label if active is not None else None,
            cut_ordinal=active.cut_ordinal if active is not None else None,
            artifact_kind=kind,
            preview_domain=domain,
        )
    if active is None:
        return CommandRejected("nothing_to_export", "there is no edit to export yet")
    preview_identity = args.get("preview_identity")
    if preview_identity is not None and not _is_sha256(preview_identity):
        return CommandRejected("unsupported_property", "preview_identity must be a sha256 artifact identity")
    return _Planned(
        ranges_frames=active.ranges_frames,
        cut_id=active.cut_id,
        label=active.label,
        cut_ordinal=active.cut_ordinal,
        artifact_kind=kind,
        preview_identity=preview_identity,
        output_profile_version=OUTPUT_PROFILE_VERSION,
    )


def _is_sha256(value: Any) -> bool:
    return (
        isinstance(value, str)
        and value.startswith("sha256:")
        and len(value) == 71
        and all(c in "0123456789abcdef" for c in value[7:])
    )


def _commit_entry(project: Project, entry: ConversationCommandRecord) -> CommandReceipt:
    """Apply one ``appended`` journal entry through the locked kernels, then supersede it as committed.

    A crash anywhere in here releases the lock and leaves the ``appended`` entry for
    :func:`reconcile_session`; a kernel refusal (the base is no longer the head) is journaled as
    ``stale_revision``.
    """
    base = entry.base_revision_id
    try:
        if entry.kind in _ARTIFACT_KINDS:
            # Bound, never mutating: the authorization names the head it was validated against.
            revision = revision_by_id(project, base)
            if revision is None:
                raise contract_error("the authorized revision no longer exists", INVALID_RECORD)
        elif entry.kind in {"set_removal", "adjust_removal"}:
            plan = compile_frame_removal_plan(
                source_digest=entry.source_digest,  # type: ignore[arg-type]
                frame_rate=entry.frame_rate,  # type: ignore[arg-type]
                frame_count=entry.frame_count,  # type: ignore[arg-type]
                ranges_frames=entry.ranges_frames,
            )
            descriptor = frame_removal_descriptor(
                source_digest=plan.source_digest,
                frame_rate=plan.frame_rate,
                frame_count=plan.frame_count,
                ranges_frames=plan.ranges_frames,
            )
            revision = compile_repurpose_slice_locked(
                project, entry.edit_project_id, (descriptor,), base_revision_id=base, created_by=CREATED_BY
            )
        elif entry.kind == "clear_removal":
            revision = append_revision_locked(
                project, entry.edit_project_id, operation_ids=(), base_revision_id=base, created_by=CREATED_BY
            )
        elif entry.kind in _CURSOR_KINDS:
            revision = redo_locked(
                project,
                entry.edit_project_id,
                replayed_revision_id=entry.cursor_revision_id,  # type: ignore[arg-type]
                base_revision_id=base,
                created_by=CREATED_BY,
            )
        else:
            raise contract_error("journal entry is not a mutating command", INVALID_RECORD)
    except MCPVideoError as exc:
        code = "stale_revision" if head_revision(project, entry.edit_project_id) != base else "commit_failed"
        rejected = _append(
            project, _superseding(entry, status=CommandStatus.REJECTED, rejection_code=code), supersedes=entry.record_id
        )
        return _receipt(rejected, project, str(exc))
    done = _append(
        project,
        _superseding(entry, status=CommandStatus.COMMITTED, result_revision_id=revision.record_id),
        supersedes=entry.record_id,
    )
    return _receipt(done, project, "committed")


def reconcile_session(project: Project, edit_project_id: str, session_id: str) -> list[CommandReceipt]:
    """Finish every journal entry left ``appended`` by a crash, exactly once each (under the project lock).

    For each unfinished entry: if its epoch was superseded meanwhile (an interrupt landed after
    the crash) it is closed as ``superseded_epoch`` even though the head never moved; else if the
    revision it describes already exists (same parent, same operation id or cursor state, and
    claimed by no other committed entry) the entry is marked committed; else if the head still
    equals its base the command is completed now; else the entry is closed as ``stale_revision``.
    No path appends a second revision for one command id.
    """
    with _project_lock(project):
        return _reconcile_locked(project, edit_project_id, session_id)


def _reconcile_locked(project: Project, edit_project_id: str, session_id: str) -> list[CommandReceipt]:
    receipts: list[CommandReceipt] = []
    epoch_now = session_state(project, session_id).epoch
    # Only the newest entry per command id counts: a superseded "appended" entry is history, not work.
    for entry in latest_commands(project, session_id).values():
        if entry.status != CommandStatus.APPENDED:
            continue
        matching = _find_committed_revision(project, edit_project_id, session_id, entry)
        if matching is not None:
            done = _append(
                project,
                _superseding(entry, status=CommandStatus.COMMITTED, result_revision_id=matching),
                supersedes=entry.record_id,
            )
            receipts.append(_receipt(done, project, "reconciled"))
        elif entry.epoch < epoch_now:
            done = _append(
                project,
                _superseding(entry, status=CommandStatus.REJECTED, rejection_code="superseded_epoch"),
                supersedes=entry.record_id,
            )
            receipts.append(_receipt(done, project, "reconciled: the turn that issued this command was superseded"))
        elif head_revision(project, edit_project_id) == entry.base_revision_id:
            receipts.append(_commit_entry(project, entry))
        else:
            done = _append(
                project,
                _superseding(entry, status=CommandStatus.REJECTED, rejection_code="stale_revision"),
                supersedes=entry.record_id,
            )
            receipts.append(_receipt(done, project, "reconciled: the head moved on before the command committed"))
    return receipts


def _find_committed_revision(
    project: Project, edit_project_id: str, session_id: str, entry: ConversationCommandRecord
) -> str | None:
    claimed = {
        other.result_revision_id
        for other in read_journal(project, session_id)
        if other.status == CommandStatus.COMMITTED and other.command_id != entry.command_id
    }
    target = revision_by_id(project, entry.cursor_revision_id) if entry.kind in _CURSOR_KINDS else None
    operation_id = operation_id_for(entry)
    for record in read_records(project, "edit_revision"):
        if record.edit_project_id != edit_project_id or record.parent_revision_id != entry.base_revision_id:
            continue
        if record.record_id in claimed or record.created_by != CREATED_BY:
            continue
        if entry.kind in {"set_removal", "adjust_removal"} and record.operation_ids == (operation_id,):
            return record.record_id
        if entry.kind == "clear_removal" and record.operation_ids == ():
            return record.record_id
        if target is not None and record.operation_ids == target.operation_ids:
            return record.record_id
    return None
