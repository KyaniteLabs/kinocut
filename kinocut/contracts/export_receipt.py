"""``ExportReceipt`` v1 — the frozen record of one export (voice contract §7).

An export receipt says what an export was *bound to* (source identity, revision, output profile
version and, when the user saw one, the preview identity), what it *produced* (the sha256 of the
exported bytes, its frame count and duration), what the objective checks measured, and where the
bytes are in the publication lifecycle. Every value is measured: an artifact identity is the
hash of bytes that exist, the checks are the harness verdicts, and a preview identity is attached
only when that preview exists — never invented.

Human acceptance is a separate :class:`~kinocut.contracts.review.ReviewDecision` referencing
``output_sha256``; this record carries no acceptance and never implies one.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from kinocut.contracts._common import RecordBase, Sha256, ValueObject
from kinocut.contracts.conversation import SessionId, SourceIdentity
from kinocut.contracts.trusted_execution import EditProjectId, JobId

OUTPUT_PROFILE_VERSION = "v1.0-1080p-crf23-aac128"
OutputProfileVersion = Literal["v1.0-1080p-crf23-aac128"]

PublicationState = Literal["staged", "verifying", "published", "reconciliation_needed"]


class ObjectiveChecks(ValueObject):
    """The six I7 verdicts on one artifact; ``details`` carries the measured values, never paths.

    ``measured`` is false for the placeholder a staged receipt carries before the harness ran;
    ``all_ok`` requires a measured, all-true verdict. ``decoded_frames`` is the full-decode count.
    """

    decode_ok: bool
    dims_ok: bool
    cfr_ok: bool
    boundaries_within_1_frame: bool
    sync_within_1_frame: bool
    stream_policy_ok: bool
    measured: bool = False
    decoded_frames: int = Field(default=0, ge=0)
    details: tuple[str, ...] = ()

    @property
    def all_ok(self) -> bool:
        return self.measured and all(
            (
                self.decode_ok,
                self.dims_ok,
                self.cfr_ok,
                self.boundaries_within_1_frame,
                self.sync_within_1_frame,
                self.stream_policy_ok,
            )
        )


class ExportReceipt(RecordBase):
    """Durable export record; each lifecycle step supersedes the previous receipt of its export."""

    record_kind: Literal["export_receipt"] = "export_receipt"
    contract_version: Literal[1] = 1
    session_id: SessionId
    edit_project_id: EditProjectId
    job_id: JobId
    source_identity: SourceIdentity
    revision_id: Sha256
    output_profile_version: OutputProfileVersion = OUTPUT_PROFILE_VERSION
    preview_identity: Sha256 | None = None
    retained_ranges_frames: tuple[tuple[int, int], ...] = Field(min_length=1)
    output_sha256: Sha256
    output_frames: int = Field(ge=0)
    output_duration_frames: int = Field(ge=0)
    objective_checks: ObjectiveChecks
    publication_state: PublicationState
    started_at: str = Field(min_length=1, max_length=40)
    finished_at: str | None = Field(default=None, min_length=1, max_length=40)
    model_execution_location: str = Field(default="local", min_length=1, max_length=64)
    warnings: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _publication_shape(self) -> ExportReceipt:
        if self.publication_state == "published":
            if not self.objective_checks.all_ok:
                raise ValueError("a published export passed every objective check")
            if self.finished_at is None:
                raise ValueError("a published export names its finish time")
        if self.publication_state == "staged" and self.finished_at is not None:
            raise ValueError("a staged export has not finished")
        if len({w for w in self.warnings}) != len(self.warnings):
            raise ValueError("warnings are unique codes")
        return self


__all__ = [
    "OUTPUT_PROFILE_VERSION",
    "ExportReceipt",
    "ObjectiveChecks",
    "PublicationState",
]
