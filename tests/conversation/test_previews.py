"""V04 previews (contract F06, §3): a preview is bound to the revision and cut it was requested against.

AC3: a late preview of an older revision never replaces the current preview; a displayed preview is
visibly stale after an edit. The media steps run on the deterministic stand-in (``FakeBackend``) —
the binding and staleness are journal facts; the real engine path is exercised by
``test_objective_checks.py`` on real fixtures.
"""

from __future__ import annotations

from pathlib import Path

from tests.conversation._support import (
    FakeBackend,
    controller as make_controller,
    cut,
    request_preview,
    small_fixture,
    turn,
)

from kinocut.conversation import previews
from kinocut.projectstore import render_jobs


def _prepared(ctl, record, backend=None):
    return ctl.project and previews.prepare(ctl.project, record.preview_id, source=ctl.source, backend=backend)


def test_preview_request_is_journaled_and_bound_before_any_media_exists(tmp_path: Path) -> None:
    media, _ = small_fixture(tmp_path / "fx")
    ctl = make_controller(tmp_path / "p", media, session_id="session:preview-bind")
    cut(ctl, "cut-1", 53, 77)
    head = ctl.get_state().revision_id
    record = request_preview(ctl, "preview-1", domain="edited")
    assert record.state == "preparing" and record.artifact_identity is None
    assert record.revision_id == head and record.ranges_frames == ((53, 77),)
    assert record.requested_by == "preview-1" and record.preview_id == previews.preview_id_for(
        ctl.session_id, "preview-1"
    )
    # the bound revision's render job was named at request time (one job, deterministic id)
    job = render_jobs.find_render_job(ctl.project, previews.render_job_id_for(record.preview_id))
    assert job is not None and job.revision_id == head and job.created_by == "tool:conversation-preview"
    # the snapshot reports a preparing preview of the current revision, never an invented artifact
    snapshot = ctl.get_state()
    assert snapshot.preview is not None
    assert snapshot.preview.state == "preparing" and snapshot.preview.artifact_identity is None
    assert snapshot.preview.bound_revision_id == head
    assert [(j.kind, j.status) for j in snapshot.running_jobs] == [("preview", "queued")]
    assert snapshot.revision_id == head  # a preview request never changes the revision


def test_redelivered_preview_request_returns_the_same_bound_record(tmp_path: Path) -> None:
    media, _ = small_fixture(tmp_path / "fx")
    ctl = make_controller(tmp_path / "p", media, session_id="session:preview-dedup")
    cut(ctl, "cut-1", 53, 77)
    first = request_preview(ctl, "preview-1")
    head = ctl.get_state().revision_id
    again = previews.request(ctl, command_id="preview-1", epoch=1, base_revision_id=head, domain="edited")
    assert again.record is not None and again.record.record_id == first.record_id
    assert again.receipt.message == "recorded outcome"
    other = previews.request(ctl, command_id="preview-1", epoch=1, base_revision_id=head, domain="original")
    assert other.record is None and other.receipt.rejection_code == "command_id_reuse"
    assert len(previews.records(ctl.project, ctl.session_id)) == 1


def test_late_preview_of_an_older_revision_never_becomes_the_current_preview(tmp_path: Path) -> None:
    media, _ = small_fixture(tmp_path / "fx")
    ctl = make_controller(tmp_path / "p", media, session_id="session:preview-late")
    backend = FakeBackend()
    cut(ctl, "cut-1", 53, 77)
    r1 = ctl.get_state().revision_id
    late = request_preview(ctl, "preview-1")  # preparing for r1
    # the user edits before the preview arrives
    turn(ctl, "cut-2", {"operation": "adjust_removal", "start_frame": 54})
    r2 = ctl.get_state().revision_id
    assert r2 != r1
    # the late preview completes now: it is stored bound to r1 and shown as stale, never current
    done = _prepared(ctl, late, backend)
    assert done.state == "ready" and done.revision_id == r1 and done.ranges_frames == ((53, 77),)
    snapshot = ctl.get_state()
    assert snapshot.revision_id == r2
    assert snapshot.preview is not None and snapshot.preview.state == "stale"
    assert snapshot.preview.bound_revision_id == r1 and snapshot.preview.artifact_identity == done.artifact_identity
    assert (ctl.project.root / done.artifact_path).is_file()  # type: ignore[arg-type]
    # a preview of the new revision becomes current once ready; the late one is history
    fresh = request_preview(ctl, "preview-2")
    assert ctl.get_state().preview.state == "preparing"  # type: ignore[union-attr]
    _prepared(ctl, fresh, backend)
    snapshot = ctl.get_state()
    assert snapshot.preview.state == "current" and snapshot.preview.bound_revision_id == r2  # type: ignore[union-attr]
    # re-running the late completion changes nothing and re-encodes nothing
    again = _prepared(ctl, late, backend)
    assert again.record_id == done.record_id and backend.previews == 2
    assert ctl.get_state().preview.bound_revision_id == r2  # type: ignore[union-attr]


def test_displayed_preview_is_visibly_stale_after_an_edit_and_bound_to_what_the_user_saw(tmp_path: Path) -> None:
    media, _ = small_fixture(tmp_path / "fx")
    ctl = make_controller(tmp_path / "p", media, session_id="session:preview-stale")
    backend = FakeBackend()
    cut(ctl, "cut-1", 53, 77)
    r1 = ctl.get_state().revision_id
    shown = _prepared(ctl, request_preview(ctl, "preview-1"), backend)
    snapshot = ctl.get_state()
    assert snapshot.preview.state == "current" and snapshot.preview.artifact_identity == shown.artifact_identity  # type: ignore[union-attr]
    cut(ctl, "cut-2", 10, 20)
    snapshot = ctl.get_state()
    assert snapshot.preview.state == "stale"
    assert (
        snapshot.preview.artifact_identity == shown.artifact_identity
    )  # still the bytes the user saw  # type: ignore[union-attr]
    assert snapshot.preview.bound_revision_id == r1 != snapshot.revision_id


def test_preview_prepare_binds_to_the_record_not_to_the_current_head(tmp_path: Path) -> None:
    """The media comes from the bound revision's job; the current head's job is never touched."""
    media, _ = small_fixture(tmp_path / "fx")
    ctl = make_controller(tmp_path / "p", media, session_id="session:preview-bind2")
    backend = FakeBackend()
    cut(ctl, "cut-1", 53, 77)
    record = request_preview(ctl, "preview-1")
    cut(ctl, "cut-2", 54, 78)  # a different removal -> new head, new cut id
    done = _prepared(ctl, record, backend)
    assert done.state == "ready" and done.revision_id == record.revision_id
    bound_job = render_jobs.get_render_job(ctl.project, previews.render_job_id_for(record.preview_id))
    assert bound_job.revision_id == record.revision_id != ctl.get_state().revision_id
    assert bound_job.status.value == "succeeded"


def test_preview_domain_original_reads_the_source_and_edit_without_cut_is_refused(tmp_path: Path) -> None:
    media, _ = small_fixture(tmp_path / "fx")
    ctl = make_controller(tmp_path / "p", media, session_id="session:preview-original")
    backend = FakeBackend()
    refused = turn(ctl, "preview-0", {"operation": "request_preview"})
    assert refused.receipt.rejection_code == "nothing_to_render"  # type: ignore[union-attr]
    original = request_preview(ctl, "preview-1", domain="original")
    done = _prepared(ctl, original, backend)
    assert done.state == "ready" and done.domain == "original" and done.ranges_frames == ()
    bad = previews.request(
        ctl,
        command_id="preview-2",
        epoch=1,
        base_revision_id=ctl.get_state().revision_id,
        domain="edited",  # type: ignore[arg-type]
    )
    assert bad.record is None and bad.receipt.rejection_code == "nothing_to_render"


def test_preview_prepare_with_changed_source_fails_closed(tmp_path: Path) -> None:
    media, _ = small_fixture(tmp_path / "fx")
    ctl = make_controller(tmp_path / "p", media, session_id="session:preview-source")
    cut(ctl, "cut-1", 53, 77)
    record = request_preview(ctl, "preview-1")
    from kinocut.conversation.compiler import source_identity
    from kinocut.projectstore import ingest_blob, open_project

    other = small_fixture(tmp_path / "fx2", "other", width=192, height=108, fps=24, seconds=2)[0]

    digest = ingest_blob(open_project(tmp_path / "p"), str(other)).digest
    other_source = source_identity(digest, str(other))
    failed = previews.prepare(ctl.project, record.preview_id, source=other_source, backend=FakeBackend())
    assert failed.state == "failed" and failed.failure_code == "source_changed"
    assert failed.artifact_identity is None
