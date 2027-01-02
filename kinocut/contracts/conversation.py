"""Voice-editing conversation records, contract version 1 (V01 frozen contract sections 3-5).

Every model here is immutable and rejects unknown fields. The model (LLM) may emit an
:class:`EditProposal`; the controller validates it and assigns every id — a model-supplied
revision, command id or receipt is never trusted. The journal record
(:class:`ConversationCommandRecord`) is the durable command log the kernel reconciles from.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field, model_validator

from kinocut.contracts._common import RecordBase, Sha256, ValueObject
from kinocut.contracts.trusted_execution import EditProjectId, JobId

CONTRACT_VERSION = 1

#: Caller-generated session identity (bounded, filename-safe, never a path).
SessionId = Annotated[str, Field(pattern=r"^session:[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")]
#: Kernel-assigned stable cut identity; a different removal gets a new id, never a recycled one.
CutId = Annotated[str, Field(pattern=r"^cut:[0-9a-f]{32}$")]
#: Caller-generated command identity, unique per session; redelivery is deduplicated on it.
CommandId = Annotated[str, Field(min_length=1, max_length=128)]
_REJECTION_CODES: frozenset[str] = frozenset(
    {
        "command_id_reuse",
        "stale_revision",
        "superseded_epoch",
        "invalid_range",
        "range_beyond_source",
        "empty_output",
        "unknown_cut",
        "ambiguous_junction",
        "nothing_to_undo",
        "not_redoable",
        "unsupported_operation",
        "unknown_field",
        "source_changed",
        "unsupported_property",
        "commit_failed",
        "nothing_to_export",
        "nothing_to_render",
    }
)
CommandKind = Literal[
    "set_removal",
    "adjust_removal",
    "clear_removal",
    "undo",
    "redo",
    "advance_epoch",
    "request_preview",
    "export",
]
PreviewDomain = Literal["original", "edited"]
OUTPUT_PROFILE_VERSION = "v1.0-1080p-crf23-aac128"
PREVIEW_PROFILE_VERSION = "v1.0-preview-crf35-ultrafast-quarter"


class CommandStatus(StrEnum):
    """Journal entry lifecycle: a fresh entry is ``appended`` and settles exactly once."""

    APPENDED = "appended"
    COMMITTED = "committed"
    REJECTED = "rejected"


_COMMAND_TRANSITIONS: dict[CommandStatus, frozenset[CommandStatus]] = {
    CommandStatus.APPENDED: frozenset({CommandStatus.COMMITTED, CommandStatus.REJECTED}),
    CommandStatus.COMMITTED: frozenset(),
    CommandStatus.REJECTED: frozenset(),
}


def command_status_transition(current: CommandStatus | None, target: CommandStatus) -> bool:
    """``None -> appended`` for a new entry; ``appended -> committed | rejected``; settled entries never move."""
    if current is None:
        return target is CommandStatus.APPENDED
    return target in _COMMAND_TRANSITIONS[current]


ProposalOperation = Literal["set_removal", "adjust_removal", "clear_removal", "request_preview", "export"]
TimeDomain = Literal["original", "edited"]


class FrameRange(ValueObject):
    """Half-open ``[start_frame, end_frame)`` in source frame indices (contract D1)."""

    start_frame: int = Field(ge=0)
    end_frame: int = Field(ge=1)

    @model_validator(mode="after")
    def _ordered(self) -> FrameRange:
        if self.end_frame <= self.start_frame:
            raise ValueError("end_frame must be greater than start_frame")
        return self


class SourceIdentity(ValueObject):
    """``sha256(bytes)`` plus the media fingerprint every dependent operation is bound to (contract §3)."""

    sha256: Sha256
    width: int = Field(ge=1)
    height: int = Field(ge=1)
    fps_num: int = Field(ge=1)
    fps_den: int = Field(ge=1)
    frame_count: int = Field(ge=1)
    vcodec: str = Field(min_length=1, max_length=32)
    pix_fmt: str = Field(min_length=1, max_length=32)
    acodec: str = Field(min_length=1, max_length=32)
    sample_rate: int = Field(ge=1)
    channels: int = Field(ge=1)
    rotation: int = Field(ge=0, le=359)


class TurnEnvelope(ValueObject):
    """One interpreted user turn as the controller receives it (the model never fills ids)."""

    contract_version: Literal[1] = 1
    session_id: SessionId
    command_id: CommandId
    epoch: int = Field(ge=0)
    base_revision_id: Sha256 | None = None
    turn_ref: str = Field(min_length=1, max_length=128)
    utterance: str = Field(max_length=4096)
    time_domain: TimeDomain = "original"
    selection: FrameRange | None = None


class EditProposal(ValueObject):
    """A closed-set operation proposal; ``args`` fields are typed and validated against the operation."""

    contract_version: Literal[1] = 1
    operation: ProposalOperation
    range: FrameRange | None = None
    cut_ref: str | None = Field(default=None, max_length=64)
    start_frame: int | None = Field(default=None, ge=0)
    end_frame: int | None = Field(default=None, ge=1)
    time_domain: TimeDomain = "original"
    turn_ref: str = Field(min_length=1, max_length=128)
    # artifact requests (V04): what to preview, or the preview the user saw when exporting
    preview_domain: PreviewDomain | None = None
    preview_identity: Sha256 | None = None

    @model_validator(mode="after")
    def _args_match_operation(self) -> EditProposal:
        if self.operation == "request_preview":
            if self.preview_identity is not None or self.range is not None or self.cut_ref is not None:
                raise ValueError("request_preview takes at most a preview_domain")
        elif self.operation == "export":
            if self.preview_domain is not None or self.range is not None or self.cut_ref is not None:
                raise ValueError("export takes at most a preview_identity")
        elif self.preview_domain is not None or self.preview_identity is not None:
            raise ValueError(f"{self.operation} takes no preview arguments")
        if self.operation == "set_removal":
            if (
                self.range is None
                or self.cut_ref is not None
                or self.start_frame is not None
                or self.end_frame is not None
            ):
                raise ValueError("set_removal takes exactly a range")
        elif self.operation == "adjust_removal":
            if self.range is not None or (self.start_frame is None and self.end_frame is None):
                raise ValueError("adjust_removal takes start_frame and/or end_frame")
        elif self.operation == "clear_removal":
            if self.range is not None or self.start_frame is not None or self.end_frame is not None:
                raise ValueError("clear_removal takes no range")
        elif (
            self.range is not None
            or self.cut_ref is not None
            or self.start_frame is not None
            or self.end_frame is not None
        ):
            raise ValueError(f"{self.operation} takes no arguments")
        return self


class Clarification(ValueObject):
    """A focused question asked before any mutation (contract §4-5); never a model self-confidence call."""

    contract_version: Literal[1] = 1
    question_id: str = Field(min_length=1, max_length=128)
    reason_code: Literal[
        "ambiguous_reference",
        "ambiguous_junction",
        "uncertain_numeral",
        "conflicting_instructions",
        "stale_context",
        "unsupported_scope",
    ]
    question: str = Field(min_length=1, max_length=512)
    options: tuple[str, ...] = Field(default=(), max_length=3)
    retry_allowance_remaining: int = Field(ge=0)


class JobSnapshot(ValueObject):
    """A running or finished job as the session reports it (states map 1:1 to render_jobs)."""

    job_id: JobId
    kind: Literal["render", "preview", "export"]
    status: str = Field(min_length=1, max_length=32)
    stage: str | None = None
    progress: int | None = Field(default=None, ge=0, le=100)
    revision_id: Sha256


class PreviewState(ValueObject):
    """Preview binding (filled by the preview package; the snapshot never invents one).

    ``preparing`` names a requested preview whose media does not exist yet (no artifact identity);
    ``stale`` names a preview bound to a revision other than the current one — it stays bound to
    that revision and is never shown as the current preview.
    """

    artifact_identity: Sha256 | None
    bound_revision_id: Sha256
    state: Literal["preparing", "current", "stale"]


class ActiveCut(ValueObject):
    """The single active contiguous removal: stable id and label, half-open source frames."""

    cut_id: CutId
    label: str = Field(min_length=1, max_length=32)
    range: FrameRange


class SessionSnapshot(ValueObject):
    """Authoritative session state outside the model transcript (contract §3)."""

    contract_version: Literal[1] = 1
    session_id: SessionId
    epoch: int = Field(ge=0)
    source: SourceIdentity
    revision_id: Sha256 | None = None
    revision_number: int = Field(ge=0)
    active_cut: ActiveCut | None = None
    can_undo: bool = False
    can_redo: bool = False
    time_domain: TimeDomain = "original"
    selection: FrameRange | None = None
    active_clarification: Clarification | None = None
    preview: PreviewState | None = None
    running_jobs: tuple[JobSnapshot, ...] = ()
    allowed_operations: tuple[ProposalOperation, ...] = (
        "set_removal",
        "adjust_removal",
        "clear_removal",
        "request_preview",
        "export",
    )


class CommandReceipt(ValueObject):
    """The recorded outcome of one command; a redelivered command id returns this unchanged."""

    contract_version: Literal[1] = 1
    session_id: SessionId
    command_id: CommandId
    payload_digest: Sha256
    kind: CommandKind
    epoch: int = Field(ge=0)
    outcome: Literal["committed", "rejected", "unchanged"]
    rejection_code: str | None = None
    revision_id: Sha256 | None = None
    revision_number: int | None = Field(default=None, ge=0)
    cut_id: CutId | None = None
    label: str | None = None
    ranges_frames: tuple[tuple[int, int], ...] = ()
    operation_id: Sha256 | None = None
    job_id: JobId | None = None
    message: str = Field(default="", max_length=512)

    @model_validator(mode="after")
    def _codes_are_closed(self) -> CommandReceipt:
        if self.rejection_code is not None and self.rejection_code not in _REJECTION_CODES:
            raise ValueError("unknown rejection code")
        if (self.outcome == "rejected") != (self.rejection_code is not None):
            raise ValueError("a rejected receipt carries a rejection code and only a rejected one does")
        return self


class ConversationCommandRecord(RecordBase):
    """Durable command-journal entry: the descriptor is stored, not only its hash.

    ``status`` moves ``appended`` -> ``committed`` | ``rejected`` by supersession (append-only store).
    A crash between the ``appended`` write and the revision update is reconciled from this record:
    the descriptor re-compiles to the operation id, so the revision can be found or completed
    without a second mutation.
    """

    record_kind: Literal["conversation_command"] = "conversation_command"
    session_id: SessionId
    edit_project_id: EditProjectId
    command_id: CommandId
    payload_digest: Sha256
    kind: CommandKind
    epoch: int = Field(ge=0)
    base_revision_id: Sha256 | None = None
    status: CommandStatus
    rejection_code: str | None = Field(default=None, max_length=64)
    source_digest: Sha256 | None = None
    frame_rate: tuple[int, int] | None = None
    frame_count: int | None = Field(default=None, ge=1)
    ranges_frames: tuple[tuple[int, int], ...] = ()
    cut_id: CutId | None = None
    label: str | None = Field(default=None, max_length=32)
    cut_ordinal: int | None = Field(default=None, ge=1)
    result_revision_id: Sha256 | None = None
    cursor_revision_id: Sha256 | None = None  # undo/redo: the edit revision whose state becomes current
    # Artifact requests (request_preview / export) are bound, never mutating: they journal the
    # revision they were authorized against plus the preview domain / profile / preview identity.
    preview_domain: PreviewDomain | None = None
    preview_identity: Sha256 | None = None
    output_profile_version: str | None = Field(default=None, min_length=1, max_length=64)
    job_id: JobId | None = None

    @model_validator(mode="after")
    def _status_shape(self) -> ConversationCommandRecord:
        if (self.status == "rejected") != (self.rejection_code is not None):
            raise ValueError("only a rejected journal entry carries a rejection code")
        if self.status == "committed" and self.result_revision_id is None:
            raise ValueError("a committed journal entry names its revision")
        if self.kind == "request_preview" and self.status != CommandStatus.REJECTED and self.preview_domain is None:
            raise ValueError("a preview request names its domain")
        if self.kind == "export" and self.status != CommandStatus.REJECTED and self.output_profile_version is None:
            raise ValueError("an export authorization names its output profile version")
        if self.kind not in {"request_preview", "export"} and (
            self.preview_domain is not None
            or self.preview_identity is not None
            or self.output_profile_version is not None
            or self.job_id is not None
        ):
            raise ValueError("preview and export bindings belong to artifact requests only")
        if (
            self.kind in {"set_removal", "adjust_removal"}
            and self.status == "appended"
            and (
                self.source_digest is None
                or self.frame_rate is None
                or self.frame_count is None
                or not self.ranges_frames
            )
        ):
            raise ValueError("a removal journal entry stores its full descriptor")
        return self


PreviewAround = Literal["cut", "range"]
PreviewRecordState = Literal["preparing", "ready", "failed", "canceled"]


class PreviewRecord(RecordBase):
    """Durable preview manifest: a preview is bound to the revision it was requested against.

    ``preparing`` until media exists; ``ready`` carries the artifact identity (the sha256 of the
    produced bytes — never invented) and a workspace-relative artifact path. Each step supersedes
    the previous record of the same ``preview_id``; the binding fields never change.
    """

    record_kind: Literal["conversation_preview"] = "conversation_preview"
    session_id: SessionId
    edit_project_id: EditProjectId
    preview_id: Sha256
    requested_by: CommandId
    source_digest: Sha256
    revision_id: Sha256
    domain: PreviewDomain
    around: PreviewAround = "cut"
    ranges_frames: tuple[tuple[int, int], ...] = ()
    state: PreviewRecordState
    artifact_identity: Sha256 | None = None
    artifact_path: str | None = Field(default=None, pattern=r"^\.kinocut/previews/[0-9a-f]{64}\.mp4$")
    output_profile_version: str = Field(default=PREVIEW_PROFILE_VERSION, min_length=1, max_length=64)
    failure_code: str | None = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def _ready_shape(self) -> PreviewRecord:
        if (self.state == "ready") != (self.artifact_identity is not None and self.artifact_path is not None):
            raise ValueError("only a ready preview has an artifact, and it always has both identity and path")
        if (self.state == "failed") != (self.failure_code is not None):
            raise ValueError("only a failed preview carries a failure code")
        return self


TurnOutcome = Literal["proposal", "clarification", "control_result", "unsupported", "error"]


class TurnResult(ValueObject):
    """What one turn produced: the authoritative snapshot plus at most one receipt or clarification."""

    contract_version: Literal[1] = 1
    turn_ref: str = Field(min_length=1, max_length=128)
    outcome: TurnOutcome
    snapshot: SessionSnapshot
    receipt: CommandReceipt | None = None
    clarification: Clarification | None = None
    message: str = Field(default="", max_length=512)

    @model_validator(mode="after")
    def _one_payload(self) -> TurnResult:
        if self.receipt is not None and self.clarification is not None:
            raise ValueError("a turn carries at most one of receipt or clarification")
        if self.outcome == "clarification" and self.clarification is None:
            raise ValueError("a clarification outcome carries the clarification")
        return self


__all__ = [
    "CONTRACT_VERSION",
    "OUTPUT_PROFILE_VERSION",
    "PREVIEW_PROFILE_VERSION",
    "ActiveCut",
    "Clarification",
    "CommandKind",
    "CommandReceipt",
    "CommandStatus",
    "ConversationCommandRecord",
    "CutId",
    "EditProposal",
    "FrameRange",
    "JobSnapshot",
    "PreviewAround",
    "PreviewDomain",
    "PreviewRecord",
    "PreviewRecordState",
    "PreviewState",
    "ProposalOperation",
    "SessionId",
    "SessionSnapshot",
    "SourceIdentity",
    "TimeDomain",
    "TurnEnvelope",
    "TurnOutcome",
    "TurnResult",
    "command_status_transition",
]
