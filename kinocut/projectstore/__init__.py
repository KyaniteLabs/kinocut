"""Content-addressed, append-only, lock-guarded private project store.

The project store is the durable home for canonical AI-video records and their
content-addressed media assets. Its guarantees:

* **Content-addressed** — assets retain their compatible named layout while
  canonical CAS blobs have exactly one immutable path per sha256 digest.
* **Append-only** — records are never edited or deleted; a correction is a new
  record that supersedes an earlier one by ``record_id``.
* **Lock-guarded & atomic** — every mutation holds an exclusive project lock and
  swaps files with :func:`os.replace`, so a failed write can never corrupt the
  prior state.
* **Private** — records carry project-relative paths only; no home path,
  username, or absolute host path is ever stored.

Public surface: :func:`open_project`, :func:`append_record`,
:func:`read_records`, :func:`ingest_asset`, :func:`ingest_blob`,
:func:`resolve_blob`, :func:`rebuild_indexes`, and the :class:`Project` handle.
The internal Phase-1 edit-project repository adds
:func:`create_edit_project`, :func:`get_edit_project`, and
:func:`append_revision`.
"""

from __future__ import annotations

from kinocut.projectstore.cas import ingest_blob, resolve_blob
from kinocut.projectstore.compat import (
    CAS_PRODUCER_KINDS,
    CLOSED_KINDS,
    NormalizedOperation,
    WorkflowSpecSynthesis,
    compile_operations,
    compile_repurpose_slice,
    materialize_workflow_sources,
    synthesize_workflow_spec,
)
from kinocut.projectstore.disfluency_cuts import (
    DisfluencyCutPlan,
    FrameRemovalPlan,
    apply_disfluency_cut_plan,
    apply_frame_removal_plan,
    compile_disfluency_cut_plan,
    compile_frame_removal_plan,
    submit_disfluency_cut_job,
    submit_frame_removal_job,
)
from kinocut.projectstore.edit_projects import (
    append_revision,
    checkout,
    create_edit_project,
    diff_revisions,
    fork_revision,
    get_branch,
    get_edit_project,
    list_branches,
    redo,
    undo,
)
from kinocut.projectstore.event_retention import retain_events
from kinocut.projectstore.events import (
    ack_events,
    append_event,
    event_poll,
    get_event_cursor,
    poll_for_consumer,
    sanitize_event_summary,
)
from kinocut.projectstore.ingest import ingest_asset
from kinocut.projectstore.render_jobs import (
    cancel_render_job,
    get_render_job,
    job_spec_path,
    reconcile_render_jobs,
    render_job_status,
    resume_render_job,
    submit_render_job,
    terminate_render_job,
)
from kinocut.projectstore.render_runner import start_render_job
from kinocut.projectstore.repurpose import durable_repurpose
from kinocut.projectstore.semantic_indexes import (
    find_moments,
    load_semantic_index,
    persist_moment_selection,
    persist_semantic_index,
)
from kinocut.projectstore.store import (
    Project,
    append_record,
    open_project,
    read_records,
    rebuild_indexes,
)

__all__ = [
    "CAS_PRODUCER_KINDS",
    "CLOSED_KINDS",
    "DisfluencyCutPlan",
    "FrameRemovalPlan",
    "NormalizedOperation",
    "Project",
    "WorkflowSpecSynthesis",
    "ack_events",
    "append_event",
    "append_record",
    "append_revision",
    "apply_disfluency_cut_plan",
    "apply_frame_removal_plan",
    "cancel_render_job",
    "checkout",
    "compile_disfluency_cut_plan",
    "compile_frame_removal_plan",
    "compile_operations",
    "compile_repurpose_slice",
    "create_edit_project",
    "diff_revisions",
    "durable_repurpose",
    "event_poll",
    "find_moments",
    "fork_revision",
    "get_branch",
    "get_edit_project",
    "get_event_cursor",
    "get_render_job",
    "ingest_asset",
    "ingest_blob",
    "job_spec_path",
    "list_branches",
    "load_semantic_index",
    "materialize_workflow_sources",
    "open_project",
    "persist_moment_selection",
    "persist_semantic_index",
    "poll_for_consumer",
    "read_records",
    "rebuild_indexes",
    "reconcile_render_jobs",
    "redo",
    "render_job_status",
    "resolve_blob",
    "resume_render_job",
    "retain_events",
    "sanitize_event_summary",
    "start_render_job",
    "submit_disfluency_cut_job",
    "submit_frame_removal_job",
    "submit_render_job",
    "synthesize_workflow_spec",
    "terminate_render_job",
    "undo",
]
