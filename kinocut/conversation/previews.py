"""Revision-bound previews (voice contract F06, §3): a preview belongs to the revision it was asked for.

Request → the journal validates and records ``request_preview`` against the current head (duplicate
delivery returns the recorded outcome; a stale base or superseded epoch is refused), then one
``conversation_preview`` record in state ``preparing`` carries the binding: source digest, revision,
removal ranges, domain (``original`` | ``edited``) and window (``cut`` | ``range``). For the edited
domain the bound revision's kernel render job is named now, so the preview can be produced later
without touching "whatever is current".

Prepare → renders *the bound revision* (never the current one), windows it around the cut when asked
and encodes it with ``engine_preview.preview`` (D10 preview profile). The artifact identity is the
sha256 of the bytes that exist; it is never invented.

Observe → :func:`current` reports the session's newest preview as ``current`` only while its bound
revision is the session's current revision, else ``stale``. A late preview of an older revision is
stored bound to that revision and can never become the current preview; a displayed preview becomes
visibly ``stale`` the moment an edit lands.
"""

from __future__ import annotations

import contextlib
import hashlib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from kinocut.contracts._common import ValueObject
from kinocut.contracts.conversation import (
    PREVIEW_PROFILE_VERSION,
    CommandReceipt,
    PreviewAround,
    PreviewDomain,
    PreviewRecord,
    PreviewState,
    SourceIdentity,
)
from kinocut.errors import MCPVideoError
from kinocut.conversation._media import (
    PREVIEW_CREATED_BY,
    KernelMediaBackend,
    MediaBackend,
    MediaFailed,
    ensure_render_job,
    retained_frame_count,
    sha256_file,
)
from kinocut.projectstore import conversation as journal
from kinocut.projectstore.store import Project, _project_lock, append_record_locked, read_records, validate_record

#: Half-width of the ``cut`` window: one second of source frames, never fewer than 12 frames.
CUT_WINDOW_SECONDS = 1
RECORD_KIND = "conversation_preview"
_PREVIEW_DIR = ".kinocut/previews"
_EXCLUDED = frozenset(
    {"record_id", "supersedes", "created_at", "schema_version", "record_kind", "project_id", "created_by"}
)


def _now() -> str:
    return datetime.now(UTC).isoformat()


def preview_id_for(session_id: str, command_id: str) -> str:
    """The stable identity of one preview request: derived from (session, command), never random."""
    return "sha256:" + hashlib.sha256(f"kinocut.conversation.preview/v1|{session_id}|{command_id}".encode()).hexdigest()


def render_job_id_for(preview_id: str) -> str:
    return "job:" + hashlib.sha256(f"kinocut.conversation.preview-job/v1|{preview_id}".encode()).hexdigest()


class PreviewTicket(ValueObject):
    """What a preview request returned: the command receipt and, when authorized, the bound record."""

    receipt: CommandReceipt
    record: PreviewRecord | None = None

    @property
    def preview_id(self) -> str | None:
        return self.record.preview_id if self.record else None


def request(
    controller: Any,
    *,
    command_id: str,
    epoch: int,
    base_revision_id: str,
    domain: PreviewDomain = "edited",
    around: PreviewAround = "cut",
) -> PreviewTicket:
    """Authorize a preview of ``base_revision_id``; the binding is journaled before any media exists."""
    project = controller.project
    receipt = journal.submit_command(
        project,
        session_id=controller.session_id,
        edit_project_id=controller.edit_project_id,
        source=controller.source,
        kind="request_preview",
        args={"domain": domain, "around": around},
        epoch=epoch,
        command_id=command_id,
        base_revision_id=base_revision_id,
    )
    if receipt.outcome != "committed" or receipt.revision_id is None:
        return PreviewTicket(receipt=receipt)
    entry = journal.latest_commands(project, controller.session_id)[command_id]
    preview_id = preview_id_for(controller.session_id, command_id)
    with _project_lock(project):
        record = head(project, preview_id)
        created = record is None
        if record is None:
            record = append_record_locked(  # type: ignore[assignment]
                project,
                validate_record(
                    PreviewRecord,
                    {
                        "session_id": controller.session_id,
                        "edit_project_id": controller.edit_project_id,
                        "preview_id": preview_id,
                        "requested_by": command_id,
                        "source_digest": controller.source.sha256,
                        "revision_id": receipt.revision_id,
                        "domain": domain,
                        "around": around,
                        "ranges_frames": entry.ranges_frames,
                        "state": "preparing",
                        "output_profile_version": PREVIEW_PROFILE_VERSION,
                        "project_id": project.project_id,
                        "created_by": journal.CREATED_BY,
                        "created_at": _now(),
                    },
                ),
            )
    if domain == "edited":
        # Bind the render now, while the revision is still the head; a refusal is observed at prepare.
        with contextlib.suppress(MediaFailed):
            ensure_render_job(
                project,
                edit_project_id=controller.edit_project_id,
                source=controller.source,
                revision_id=receipt.revision_id,
                ranges_frames=entry.ranges_frames,
                job_id=render_job_id_for(preview_id),
                created_by=PREVIEW_CREATED_BY,
            )
    message = "preview requested" if created else receipt.message  # a redelivery reports the recorded outcome
    return PreviewTicket(receipt=receipt.model_copy(update={"message": message}), record=record)


def heads(project: Project) -> dict[str, PreviewRecord]:
    """Current preview records by preview id (records superseded by a later step are history)."""
    records = [r for r in read_records(project, RECORD_KIND) if isinstance(r, PreviewRecord)]
    superseded = {r.supersedes for r in records if r.supersedes}
    return {r.preview_id: r for r in records if r.record_id not in superseded}


def head(project: Project, preview_id: str) -> PreviewRecord | None:
    return heads(project).get(preview_id)


def records(project: Project, session_id: str) -> list[PreviewRecord]:
    """The session's current preview records in append order."""
    return [r for r in heads(project).values() if r.session_id == session_id]


def artifact_path(project: Project, record: PreviewRecord) -> Path:
    if record.artifact_path is None:
        raise MediaFailed("preview_not_ready", "this preview has no artifact yet")
    return project.root / record.artifact_path


def window_keep(record: PreviewRecord, frame_count: int, fps: tuple[int, int]) -> list[list[int]] | None:
    """The frame-indexed window around the cut in the preview's own domain, or ``None`` for the whole clip."""
    if record.around == "range" or not record.ranges_frames:
        return None
    half = max(12, round(fps[0] / fps[1] * CUT_WINDOW_SECONDS))
    start, end = record.ranges_frames[0]
    if record.domain == "edited":
        lo, hi = max(0, start - half), min(frame_count, start + half)
    else:
        lo, hi = max(0, start - half), min(frame_count, end + half)
    if hi - lo < 2:
        return None
    return [[lo, hi]]


def prepare(
    project: Project, preview_id: str, *, source: SourceIdentity, backend: MediaBackend | None = None
) -> PreviewRecord:
    """Produce the media for a preview's *bound* revision; idempotent and safe to run late.

    Nothing here reads the session's current revision: the binding comes from the record. A record
    that already left ``preparing`` is returned unchanged, so a redelivered or late completion never
    re-encodes and never rebinds. The source fingerprint is the one the controller holds; its digest
    must equal the digest the request was bound to, else ``source_changed``.
    """
    backend = backend or KernelMediaBackend()
    record = head(project, preview_id)
    if record is None:
        raise MediaFailed("unknown_preview", "no preview request of that identity exists")
    if record.state != "preparing":
        return record
    if source.sha256 != record.source_digest:
        return _supersede(project, record, state="failed", failure_code="source_changed")
    fps = (source.fps_num, source.fps_den)
    try:
        if record.domain == "edited":
            media = backend.rendered_revision(
                project,
                edit_project_id=record.edit_project_id,
                source=source,
                revision_id=record.revision_id,
                ranges_frames=record.ranges_frames,
                job_id=render_job_id_for(preview_id),
                created_by=PREVIEW_CREATED_BY,
            )
            count = retained_frame_count(record.ranges_frames, source.frame_count)
        else:
            media = backend.source_media(project, source)
            count = source.frame_count
        keep = window_keep(record, count, fps)
        if keep is not None:
            media = backend.window(
                media, keep=keep, fps=fps, frame_count=count, output=_window_path(project, preview_id)
            )
        out_dir = project.root / _PREVIEW_DIR
        out_dir.mkdir(parents=True, exist_ok=True)
        relative = f"{_PREVIEW_DIR}/{preview_id[7:]}.mp4"
        backend.preview_encode(media, project.root / relative)
        identity = sha256_file(project.root / relative)
    except MCPVideoError as exc:
        return _supersede(project, record, state="failed", failure_code=exc.code or "preview_failed")
    return _supersede(project, record, state="ready", artifact_identity=identity, artifact_path=relative)


def current(
    project: Project, session_id: str, *, revision_id: str | None, ranges_frames: tuple[tuple[int, int], ...] = ()
) -> PreviewState | None:
    """The session's preview as the snapshot reports it: the newest preview record, truthfully bound."""
    return current_from_records(records(project, session_id), revision_id=revision_id, ranges_frames=ranges_frames)


def current_from_records(
    session_records: list[PreviewRecord], *, revision_id: str | None, ranges_frames: tuple[tuple[int, int], ...] = ()
) -> PreviewState | None:
    """The newest preview record as the snapshot reports it (``current`` only while bound to the current state).

    ``current`` only while the bound revision *and* removal ranges are the session's current ones;
    otherwise ``stale`` — including a still-preparing preview of an older state, so the UI never
    waits on it. (An undo moves the shown state without moving the branch head, hence the ranges.)
    """
    live = [r for r in session_records if r.state in {"ready", "preparing"}]  # append order
    if not live:
        return None
    newest = live[-1]
    bound = newest.revision_id == revision_id and newest.ranges_frames == ranges_frames
    state = "stale" if not bound else "current" if newest.state == "ready" else "preparing"
    return PreviewState(artifact_identity=newest.artifact_identity, bound_revision_id=newest.revision_id, state=state)


def identity_of(project: Project, session_id: str, artifact_identity: str) -> PreviewRecord | None:
    """The ready preview whose artifact has that identity, if the session produced one."""
    for record in records(project, session_id):
        if record.state == "ready" and record.artifact_identity == artifact_identity:
            return record
    return None


# --- locked helpers --------------------------------------------------------------------------------


def _supersede(project: Project, record: PreviewRecord, **changes: Any) -> PreviewRecord:
    fields = {
        **record.model_dump(mode="json", exclude=_EXCLUDED),
        "project_id": project.project_id,
        "created_by": record.created_by,
        "created_at": _now(),
        **changes,
    }
    if changes.get("state") == "failed":
        fields.pop("artifact_identity", None)
        fields.pop("artifact_path", None)
    with _project_lock(project):
        latest = head(project, record.preview_id)
        if latest is None or latest.record_id != record.record_id:
            return latest if latest is not None else record
        return append_record_locked(  # type: ignore[return-value]
            project, validate_record(PreviewRecord, {**fields, "supersedes": record.record_id})
        )


def _window_path(project: Project, preview_id: str) -> Path:
    path = project.root / _PREVIEW_DIR / f"{preview_id[7:]}_window.mp4"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


__all__ = [
    "CUT_WINDOW_SECONDS",
    "RECORD_KIND",
    "PreviewTicket",
    "artifact_path",
    "current",
    "current_from_records",
    "head",
    "heads",
    "identity_of",
    "prepare",
    "preview_id_for",
    "records",
    "render_job_id_for",
    "request",
    "window_keep",
]
