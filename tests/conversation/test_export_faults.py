"""Fault families 6-9 of the verifier protocol (§7) on previews and exports: 14 named cases.

Every case asserts an *observed* outcome read back from the kernel job head, the receipt head and
the filesystem — never an assumed one — and the named invariant: an artifact stays bound to its
revision (6), canceled staging is never published (7), media and journal are reconciled before any
retry with no duplicate completion (8), and changed source bytes invalidate the dependent action
with the recovery explained (9). Media steps run on the deterministic stand-in (``FakeBackend``) so
each case exercises the ordering and recovery logic, not ffmpeg; the real engine path is covered by
``test_objective_checks.py``.
"""

from __future__ import annotations

import errno
import os
from pathlib import Path

import pytest

from tests.conversation._support import (
    FakeBackend,
    authorize_export,
    controller as make_controller,
    cut,
    dead_pid,
    fake_run_job,
    request_preview,
    small_fixture,
    turn,
)

from kinocut.conversation import exports, previews
from kinocut.conversation.exports import ExportError
from kinocut.projectstore import render_jobs
from kinocut.projectstore.render_jobs import RenderJobStatus


def _fixture(tmp_path: Path, name: str):
    """A controller with one committed cut (53,77), a fake media backend, the destination and the clip."""
    media, _ = small_fixture(tmp_path / "fx")
    ctl = make_controller(tmp_path / "p", media, session_id=f"session:{name}")
    cut(ctl, "cut-1", 53, 77)
    return ctl, FakeBackend(), tmp_path / "out" / "export.mp4", media


def _status(ctl, command_id="export-1"):
    status = ctl.export_status(command_id)
    assert status is not None
    return status


def _receipts(ctl, auth):
    return exports.receipts(ctl.project)[auth.job_id]


# --- family 6: stale preview arriving after a new edit / export finishing after a new edit (4) ----------------


def test_f6_1_stale_preview_arriving_after_new_edit_stays_bound_and_never_replaces_current(tmp_path: Path) -> None:
    ctl, backend, _, _media = _fixture(tmp_path, "f6-1")
    late = request_preview(ctl, "preview-1")
    r1 = ctl.get_state().revision_id
    turn(ctl, "cut-2", {"operation": "adjust_removal", "start_frame": 54})
    r2 = ctl.get_state().revision_id
    done = previews.prepare(ctl.project, late.preview_id, source=ctl.source, backend=backend)
    assert done.state == "ready" and done.revision_id == r1 and done.ranges_frames == ((53, 77),)
    snapshot = ctl.get_state()
    assert snapshot.revision_id == r2
    assert snapshot.preview.state == "stale" and snapshot.preview.bound_revision_id == r1  # type: ignore[union-attr]
    assert snapshot.active_cut.range.start_frame == 54  # the current UI was not replaced


def test_f6_2_displayed_preview_is_visibly_stale_after_the_edit(tmp_path: Path) -> None:
    ctl, backend, _, _media = _fixture(tmp_path, "f6-2")
    shown = previews.prepare(
        ctl.project, request_preview(ctl, "preview-1").preview_id, source=ctl.source, backend=backend
    )
    assert ctl.get_state().preview.state == "current"  # type: ignore[union-attr]
    turn(ctl, "cut-2", {"operation": "adjust_removal", "start_frame": 54})
    preview = ctl.get_state().preview
    assert preview.state == "stale" and preview.artifact_identity == shown.artifact_identity  # type: ignore[union-attr]


def test_f6_3_export_finishing_after_new_edit_stays_bound_to_its_revision_and_discloses_it(tmp_path: Path) -> None:
    ctl, backend, dest, _media = _fixture(tmp_path, "f6-3")
    auth = authorize_export(ctl, "export-1")
    r1 = auth.revision_id
    turn(ctl, "cut-2", {"operation": "adjust_removal", "start_frame": 54})
    fake_run_job(ctl.project, auth.job_id)
    receipt = exports.finish(ctl.project, auth, destination=str(dest), source=ctl.source, backend=backend)
    assert receipt.revision_id == r1 and receipt.retained_ranges_frames == ((0, 53), (77, ctl.source.frame_count))
    assert "predates_current_revision" in receipt.warnings
    assert render_jobs.get_render_job(ctl.project, auth.job_id).revision_id == r1
    status = _status(ctl)
    assert status.outcome == "completed" and status.predates_current and "predates" in status.message
    assert ctl.get_state().active_cut.range.start_frame == 54  # the new edit is untouched


def test_f6_4_export_citing_a_preview_cannot_be_retargeted_by_later_edits(tmp_path: Path) -> None:
    ctl, backend, dest, _media = _fixture(tmp_path, "f6-4")
    shown = previews.prepare(
        ctl.project, request_preview(ctl, "preview-1").preview_id, source=ctl.source, backend=backend
    )
    auth = authorize_export(ctl, "export-1", preview_identity=shown.artifact_identity)
    turn(ctl, "cut-2", {"operation": "adjust_removal", "start_frame": 54})
    assert exports.authorization_for(ctl, "export-1") == auth
    fake_run_job(ctl.project, auth.job_id)
    receipt = exports.finish(ctl.project, auth, destination=str(dest), source=ctl.source, backend=backend)
    assert receipt.preview_identity == shown.artifact_identity and receipt.revision_id == auth.revision_id
    # a later export may not cite that preview: it shows another state
    head = ctl.get_state().revision_id
    refused = exports.authorize(
        ctl, command_id="export-2", epoch=1, base_revision_id=head, preview_identity=shown.artifact_identity
    )
    assert refused.authorization is None and refused.receipt.rejection_code == "unsupported_property"


# --- family 7: cancellation racing completion (4) ----------------------------------------------------------------


def test_f7_1_cancel_of_a_queued_export_cancels_and_nothing_is_ever_published(tmp_path: Path) -> None:
    ctl, backend, dest, _media = _fixture(tmp_path, "f7-1")
    auth = authorize_export(ctl, "export-1")
    job = exports.cancel(ctl.project, auth)
    assert job.status is RenderJobStatus.CANCELLED
    assert _status(ctl).outcome == "canceled"
    with pytest.raises(ExportError) as info:
        exports.finish(ctl.project, auth, destination=str(dest), source=ctl.source, backend=backend)
    assert info.value.code in {"export_canceled", "export_not_ready"}
    assert (not dest.exists() and not dest.parent.exists()) or not any(dest.parent.iterdir())
    assert auth.job_id not in exports.receipts(ctl.project)


def test_f7_2_cancel_of_a_running_export_with_a_quiescent_runner_cancels_and_nothing_is_published(
    tmp_path: Path,
) -> None:
    ctl, backend, dest, _media = _fixture(tmp_path, "f7-2")
    auth = authorize_export(ctl, "export-1")
    render_jobs.mark_running(ctl.project, auth.job_id, dead_pid())
    job = exports.cancel(ctl.project, auth)
    assert job.status is RenderJobStatus.CANCELLED
    with pytest.raises(ExportError) as info:
        exports.finish(ctl.project, auth, destination=str(dest), source=ctl.source, backend=backend)
    assert info.value.code == "export_canceled" and not dest.exists()
    assert _status(ctl).outcome == "canceled"


def test_f7_3_stop_requested_runner_cannot_complete_and_the_stage_is_never_published(tmp_path: Path) -> None:
    ctl, backend, dest, _media = _fixture(tmp_path, "f7-3")
    auth = authorize_export(ctl, "export-1")
    render_jobs.mark_running(ctl.project, auth.job_id, os.getpid())  # a live runner: the stop stays unconfirmed
    job = exports.cancel(ctl.project, auth)
    assert job.status is RenderJobStatus.RUNNING and job.stage == "cancellation_requested"
    from kinocut.errors import MCPVideoError

    with pytest.raises(MCPVideoError, match="stop is requested"):
        render_jobs.mark_succeeded(ctl.project, auth.job_id, {"steps": []})  # completion is refused by the kernel
    with pytest.raises(ExportError) as info:
        exports.finish(ctl.project, auth, destination=str(dest), source=ctl.source, backend=backend)
    assert info.value.code == "export_canceled" and not dest.exists()
    assert _status(ctl).outcome == "canceled"


def test_f7_4_cancel_after_completion_is_refused_and_the_observed_outcome_is_completed(tmp_path: Path) -> None:
    ctl, backend, dest, _media = _fixture(tmp_path, "f7-4")
    auth = authorize_export(ctl, "export-1")
    fake_run_job(ctl.project, auth.job_id)
    receipt = exports.finish(ctl.project, auth, destination=str(dest), source=ctl.source, backend=backend)
    from kinocut.errors import MCPVideoError

    with pytest.raises(MCPVideoError, match="cannot be cancelled"):
        exports.cancel(ctl.project, auth)
    status = _status(ctl)
    assert status.outcome == "completed" and status.publication_state == "published"
    assert dest.is_file() and _receipts(ctl, auth).output_sha256 == receipt.output_sha256


# --- family 8: worker death / disk exhaustion / lost receipt after publication (4) --------------------------------


def test_f8_1_worker_death_is_observed_failed_and_a_fresh_authorization_completes_once(tmp_path: Path) -> None:
    ctl, backend, dest, _media = _fixture(tmp_path, "f8-1")
    auth = authorize_export(ctl, "export-1")
    render_jobs.mark_running(ctl.project, auth.job_id, dead_pid())  # the runner died mid-render
    assert _status(ctl).outcome == "pending"  # observed: still "rendering" until reconciled
    changed = render_jobs.reconcile_render_jobs(ctl.project, is_alive=lambda pid: False)
    assert [j.status for j in changed] == [RenderJobStatus.FAILED] and changed[0].error_code == "orphaned_runner"
    status = _status(ctl)
    assert status.outcome == "failed" and "orphaned_runner" in status.message and not dest.exists()
    with pytest.raises(ExportError):
        exports.finish(ctl.project, auth, destination=str(dest), source=ctl.source, backend=backend)
    # retry = a new authorization (one retry per failed operation); it publishes exactly once
    retry = authorize_export(ctl, "export-2")
    fake_run_job(ctl.project, retry.job_id)
    receipt = exports.finish(ctl.project, retry, destination=str(dest), source=ctl.source, backend=backend)
    assert receipt.publication_state == "published" and dest.is_file()
    assert [r.publication_state for r in _history(ctl, auth)] == []  # nothing was ever staged for the dead one


def test_f8_2_disk_exhaustion_during_publication_leaves_reconciliation_needed_then_publishes_once(
    tmp_path: Path, monkeypatch
) -> None:
    ctl, backend, dest, _media = _fixture(tmp_path, "f8-2")
    auth = authorize_export(ctl, "export-1")
    fake_run_job(ctl.project, auth.job_id)
    real_copy = exports._copyfileobj

    def no_space(*args, **kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(exports, "_copyfileobj", no_space)
    with pytest.raises(ExportError) as info:
        exports.finish(ctl.project, auth, destination=str(dest), source=ctl.source, backend=backend)
    monkeypatch.setattr(exports, "_copyfileobj", real_copy)
    assert info.value.code == "disk_full"
    assert not dest.exists() and not list(dest.parent.iterdir())  # no partial file, no leftover stage
    head = _receipts(ctl, auth)
    assert head.publication_state == "reconciliation_needed" and "disk_full" in head.warnings
    assert _status(ctl).outcome == "reconciliation_needed"
    # reconciliation first, then the retry publishes exactly once from the staged bytes (no re-encode)
    assert backend.encodes == 1
    receipt = exports.reconcile(ctl.project, auth, destination=str(dest), source=ctl.source, backend=backend)
    assert receipt.publication_state == "published" and dest.is_file() and backend.encodes == 1
    assert [r.publication_state for r in _history(ctl, auth)] == [
        "staged",
        "verifying",
        "reconciliation_needed",
        "published",
    ]
    assert dest.read_bytes() == exports.staged_path(ctl.project, auth.job_id).read_bytes()


def test_f8_3_lost_receipt_after_publication_is_adopted_never_published_twice(tmp_path: Path, monkeypatch) -> None:
    ctl, backend, dest, _media = _fixture(tmp_path, "f8-3")
    auth = authorize_export(ctl, "export-1")
    fake_run_job(ctl.project, auth.job_id)
    real_supersede = exports._supersede_locked

    class Crash(BaseException):
        pass

    def crash_on_publish(project, head, **changes):
        if changes.get("publication_state") == "published":
            raise Crash()  # the process died after the link, before the receipt was appended
        return real_supersede(project, head, **changes)

    monkeypatch.setattr(exports, "_supersede_locked", crash_on_publish)
    with pytest.raises(Crash):
        exports.finish(ctl.project, auth, destination=str(dest), source=ctl.source, backend=backend)
    monkeypatch.setattr(exports, "_supersede_locked", real_supersede)
    assert dest.is_file()  # the bytes were published
    assert _receipts(ctl, auth).publication_state == "verifying"  # ...but the journal never heard of it
    identity = (dest.stat().st_dev, dest.stat().st_ino, dest.stat().st_mtime_ns)
    publications = []
    real_output = exports.atomic_output

    def counting_output(path):
        publications.append(path)
        return real_output(path)

    monkeypatch.setattr(exports, "atomic_output", counting_output)
    receipt = exports.reconcile(ctl.project, auth, destination=str(dest), source=ctl.source, backend=backend)
    assert receipt.publication_state == "published" and "receipt_recovered" in receipt.warnings
    after = (dest.stat().st_dev, dest.stat().st_ino, dest.stat().st_mtime_ns)
    assert publications == [] and after == identity  # adopted, never published twice
    assert backend.encodes == 1
    assert _status(ctl).outcome == "completed"


def test_f8_4_crash_after_staging_resumes_from_staged_bytes_and_publishes_once(tmp_path: Path, monkeypatch) -> None:
    ctl, backend, dest, _media = _fixture(tmp_path, "f8-4")
    auth = authorize_export(ctl, "export-1")
    fake_run_job(ctl.project, auth.job_id)
    real_supersede = exports._supersede

    class Crash(BaseException):
        pass

    def crash_before_verify(project, head, **changes):
        if changes.get("publication_state") == "verifying":
            raise Crash()  # died right after the staged receipt was durable
        return real_supersede(project, head, **changes)

    monkeypatch.setattr(exports, "_supersede", crash_before_verify)
    with pytest.raises(Crash):
        exports.finish(ctl.project, auth, destination=str(dest), source=ctl.source, backend=backend)
    monkeypatch.setattr(exports, "_supersede", real_supersede)
    assert _receipts(ctl, auth).publication_state == "staged" and not dest.exists()
    receipt = exports.reconcile(ctl.project, auth, destination=str(dest), source=ctl.source, backend=backend)
    assert receipt.publication_state == "published" and dest.is_file()
    assert backend.encodes == 1 and backend.checks_run == 1  # encoded once, verified once (the crash came first)
    assert [r.publication_state for r in _history(ctl, auth)] == ["staged", "verifying", "published"]


# --- family 9: changed / missing source bytes (2) -------------------------------------------------------------------


def test_f9_1_changed_source_bytes_invalidate_the_export_and_explain_recovery(tmp_path: Path) -> None:
    ctl, backend, dest, _media = _fixture(tmp_path, "f9-1")
    auth = authorize_export(ctl, "export-1")
    fake_run_job(ctl.project, auth.job_id)
    source_path = _media
    original = source_path.read_bytes()
    try:
        source_path.write_bytes(original[:-1024] + bytes(1024))  # replaced bytes
        with pytest.raises(ExportError) as info:
            exports.finish(
                ctl.project,
                auth,
                destination=str(dest),
                source=ctl.source,
                backend=backend,
                source_path=str(source_path),
            )
        assert info.value.code == "source_changed" and "re-import" in str(info.value)
        assert not dest.exists() and auth.job_id not in exports.receipts(ctl.project)
    finally:
        source_path.write_bytes(original)


def test_f9_2_missing_source_bytes_invalidate_the_export(tmp_path: Path) -> None:
    ctl, backend, dest, _media = _fixture(tmp_path, "f9-2")
    auth = authorize_export(ctl, "export-1")
    fake_run_job(ctl.project, auth.job_id)
    source_path = _media
    original = source_path.read_bytes()
    source_path.unlink()
    try:
        with pytest.raises(ExportError) as info:
            exports.finish(
                ctl.project,
                auth,
                destination=str(dest),
                source=ctl.source,
                backend=backend,
                source_path=str(source_path),
            )
        assert info.value.code == "source_changed" and not dest.exists()
    finally:
        source_path.write_bytes(original)


def _history(ctl, auth):
    from kinocut.projectstore.store import read_records

    from kinocut.contracts.export_receipt import ExportReceipt

    return [
        r
        for r in read_records(ctl.project, exports.RECORD_KIND)
        if isinstance(r, ExportReceipt) and r.job_id == auth.job_id
    ]
