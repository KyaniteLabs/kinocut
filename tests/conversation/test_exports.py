"""V04 export authorization (contract F07, §7): what an export is bound to can never be retargeted.

AC2: the authorization binds (source identity, revision, output profile version, preview identity when
available); edits during preview preparation never retarget it; completion names the revision and
discloses when it predates the current project. Media steps use the deterministic stand-in
(``FakeBackend``); the real D10 encode is exercised by ``test_objective_checks.py``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.conversation._support import (
    FakeBackend,
    authorize_export,
    controller as make_controller,
    cut,
    fake_run_job,
    request_preview,
    small_fixture,
    turn,
)

from kinocut.conversation import exports, previews
from kinocut.contracts.export_receipt import OUTPUT_PROFILE_VERSION, ExportReceipt, ObjectiveChecks
from kinocut.projectstore import render_jobs
from kinocut.projectstore import conversation as journal


def _published(ctl, auth, backend, dest: Path, **kw) -> ExportReceipt:
    fake_run_job(ctl.project, auth.job_id)
    return exports.finish(ctl.project, auth, destination=str(dest), source=ctl.source, backend=backend, **kw)


def test_export_authorization_binds_source_revision_profile_and_preview_identity(tmp_path: Path) -> None:
    media, _ = small_fixture(tmp_path / "fx")
    ctl = make_controller(tmp_path / "p", media, session_id="session:export-bind")
    backend = FakeBackend()
    cut(ctl, "cut-1", 53, 77)
    head = ctl.get_state().revision_id
    shown = previews.prepare(
        ctl.project, request_preview(ctl, "preview-1").preview_id, source=ctl.source, backend=backend
    )
    assert shown.state == "ready"
    auth = authorize_export(ctl, "export-1", preview_identity=shown.artifact_identity)
    assert auth.source_digest == ctl.source.sha256
    assert auth.revision_id == head and auth.revision_number == ctl.get_state().revision_number
    assert auth.ranges_frames == ((53, 77),) and auth.retained_ranges_frames == ((0, 53), (77, ctl.source.frame_count))
    assert auth.expected_frames == ctl.source.frame_count - 24
    assert auth.output_profile_version == OUTPUT_PROFILE_VERSION
    assert auth.preview_identity == shown.artifact_identity
    assert auth.job_id == exports.job_id_for(ctl.session_id, "export-1")
    # journaled as a committed, non-mutating command: the revision did not move
    entry = journal.latest_commands(ctl.project, ctl.session_id)["export-1"]
    assert entry.kind == "export" and entry.status == journal.CommandStatus.COMMITTED
    assert entry.result_revision_id == head and entry.preview_identity == shown.artifact_identity
    assert entry.job_id == auth.job_id or entry.job_id is None  # the job id is derived, never stored twice
    assert ctl.get_state().revision_id == head
    job = render_jobs.get_render_job(ctl.project, auth.job_id)
    assert job.revision_id == head and job.created_by == "tool:conversation-export"
    assert exports.job_id_for(ctl.session_id, "export-1") == auth.job_id  # deterministic
    # the receipt carries every binding; the published file is bit-identical to the staged bytes
    receipt = _published(ctl, auth, backend, tmp_path / "out" / "export.mp4")
    assert receipt.publication_state == "published"
    assert receipt.revision_id == head and receipt.preview_identity == shown.artifact_identity
    assert receipt.source_identity == ctl.source
    assert receipt.output_profile_version == OUTPUT_PROFILE_VERSION
    assert receipt.retained_ranges_frames == auth.retained_ranges_frames
    assert receipt.objective_checks.all_ok and receipt.output_sha256.startswith("sha256:")
    assert receipt.warnings == ()
    assert (tmp_path / "out" / "export.mp4").read_bytes() == exports.staged_path(ctl.project, auth.job_id).read_bytes()
    status = ctl.export_status("export-1")
    assert status is not None and status.outcome == "completed" and not status.predates_current


def test_edits_during_preparation_never_retarget_an_export_and_completion_names_its_revision(tmp_path: Path) -> None:
    media, _ = small_fixture(tmp_path / "fx")
    ctl = make_controller(tmp_path / "p", media, session_id="session:export-late")
    backend = FakeBackend()
    cut(ctl, "cut-1", 53, 77)
    r1 = ctl.get_state().revision_id
    auth = authorize_export(ctl, "export-1")
    assert auth.revision_id == r1 and auth.ranges_frames == ((53, 77),)
    # the user keeps editing while the export is prepared
    turn(ctl, "cut-2", {"operation": "adjust_removal", "start_frame": 54})
    r2 = ctl.get_state().revision_id
    assert r2 != r1
    unchanged = exports.authorization_for(ctl, "export-1")
    assert unchanged == auth  # byte-identical binding: revision, ranges, profile, preview
    receipt = _published(ctl, auth, backend, tmp_path / "out" / "export.mp4")
    assert receipt.revision_id == r1 and receipt.retained_ranges_frames == ((0, 53), (77, ctl.source.frame_count))
    assert receipt.warnings == ("predates_current_revision",)
    job = render_jobs.get_render_job(ctl.project, auth.job_id)
    assert job.revision_id == r1  # the render was bound to r1, never re-aimed at r2
    status = ctl.export_status("export-1")
    assert status is not None
    assert status.outcome == "completed" and status.predates_current
    assert "predates the current revision" in status.message
    assert ctl.get_state().revision_id == r2  # the project itself moved on
    # a new export under the new head binds the new cut; the old authorization is untouched
    fresh = authorize_export(ctl, "export-2")
    assert fresh.revision_id == r2 and fresh.ranges_frames == ((54, 77),) and fresh.job_id != auth.job_id
    assert exports.authorization_for(ctl, "export-1") == auth


def test_export_with_a_preview_of_another_revision_is_refused(tmp_path: Path) -> None:
    media, _ = small_fixture(tmp_path / "fx")
    ctl = make_controller(tmp_path / "p", media, session_id="session:export-preview")
    backend = FakeBackend()
    cut(ctl, "cut-1", 53, 77)
    shown = previews.prepare(
        ctl.project, request_preview(ctl, "preview-1").preview_id, source=ctl.source, backend=backend
    )
    cut(ctl, "cut-2", 10, 20)  # the preview the user saw is now of another state
    head = ctl.get_state().revision_id
    ticket = exports.authorize(
        ctl, command_id="export-1", epoch=1, base_revision_id=head, preview_identity=shown.artifact_identity
    )
    assert ticket.authorization is None
    assert ticket.receipt.rejection_code == "unsupported_property"
    assert exports.authorization_for(ctl, "export-1") is None
    unknown = exports.authorize(
        ctl, command_id="export-2", epoch=1, base_revision_id=head, preview_identity="sha256:" + "0" * 64
    )
    assert unknown.authorization is None and unknown.receipt.rejection_code == "unsupported_property"


def test_redelivered_export_command_returns_the_recorded_authorization(tmp_path: Path) -> None:
    media, _ = small_fixture(tmp_path / "fx")
    ctl = make_controller(tmp_path / "p", media, session_id="session:export-dedup")
    cut(ctl, "cut-1", 53, 77)
    head = ctl.get_state().revision_id
    first = exports.authorize(ctl, command_id="export-1", epoch=1, base_revision_id=head)
    again = exports.authorize(ctl, command_id="export-1", epoch=1, base_revision_id=head)
    assert again.authorization == first.authorization and again.receipt.message == "recorded outcome"
    reuse = exports.authorize(
        ctl, command_id="export-1", epoch=1, base_revision_id=head, preview_identity="sha256:" + "1" * 64
    )
    assert reuse.authorization is None and reuse.receipt.rejection_code == "command_id_reuse"
    # the reuse was never journaled under that id: the committed entry is the only settled record
    settled = [e for e in journal.read_journal(ctl.project, ctl.session_id) if e.command_id == "export-1"]
    assert {e.status for e in settled} == {"appended", "committed"} and len(settled) == 2
    # one job per authorization, however many times the request is observed
    exports.ensure_job(ctl.project, first.authorization, source=ctl.source)  # type: ignore[arg-type]
    assert render_jobs.find_render_job(ctl.project, first.authorization.job_id).job_id == first.authorization.job_id  # type: ignore[union-attr]


def test_export_without_an_edit_or_from_a_stale_base_is_refused_without_a_job(tmp_path: Path) -> None:
    media, _ = small_fixture(tmp_path / "fx")
    ctl = make_controller(tmp_path / "p", media, session_id="session:export-refuse")
    root = ctl.get_state().revision_id
    nothing = exports.authorize(ctl, command_id="export-0", epoch=1, base_revision_id=root)
    assert nothing.authorization is None and nothing.receipt.rejection_code == "nothing_to_export"
    cut(ctl, "cut-1", 53, 77)
    stale = exports.authorize(ctl, command_id="export-1", epoch=1, base_revision_id=root)
    assert stale.authorization is None and stale.receipt.rejection_code == "stale_revision"
    assert not any(j.created_by == "tool:conversation-export" for j in _all_jobs(ctl))


def test_export_snapshot_reports_the_bound_job_truthfully(tmp_path: Path) -> None:
    media, _ = small_fixture(tmp_path / "fx")
    ctl = make_controller(tmp_path / "p", media, session_id="session:export-snapshot")
    cut(ctl, "cut-1", 53, 77)
    auth = authorize_export(ctl, "export-1")
    jobs = [j for j in ctl.get_state().running_jobs if j.kind == "export"]
    assert [(j.job_id, j.status) for j in jobs] == [(auth.job_id, "queued")]
    # a fresh controller over the same project sees the same job (durable, not in-memory)
    again = make_controller(tmp_path / "p", media, session_id="session:export-snapshot")
    assert [j.job_id for j in again.get_state().running_jobs if j.kind == "export"] == [auth.job_id]
    fake_run_job(ctl.project, auth.job_id)
    assert [j.status for j in ctl.get_state().running_jobs if j.kind == "export"] == ["succeeded"]


def test_export_receipt_contract_shapes(tmp_path: Path) -> None:
    media, _ = small_fixture(tmp_path / "fx")
    ctl = make_controller(tmp_path / "p", media, session_id="session:export-shape")
    cut(ctl, "cut-1", 53, 77)
    auth = authorize_export(ctl, "export-1")
    receipt = _published(ctl, auth, FakeBackend(), tmp_path / "out" / "export.mp4")
    dumped = receipt.model_dump(mode="json")
    dumped.pop("record_id")  # identity is derived on write; the shapes below re-validate the fields
    assert dumped["contract_version"] == 1 and dumped["record_kind"] == "export_receipt"
    assert set(receipt.objective_checks.model_dump()) >= {
        "decode_ok",
        "dims_ok",
        "cfr_ok",
        "boundaries_within_1_frame",
        "sync_within_1_frame",
        "stream_policy_ok",
    }
    assert receipt.started_at and receipt.finished_at and receipt.model_execution_location == "local"
    with pytest.raises(ValueError, match="passed every objective check"):
        ExportReceipt(**{**dumped, "objective_checks": {**dumped["objective_checks"], "decode_ok": False}})
    with pytest.raises(ValueError, match="has not finished"):
        ExportReceipt(**{**dumped, "publication_state": "staged"})
    assert not ObjectiveChecks(
        decode_ok=True,
        dims_ok=True,
        cfr_ok=True,
        boundaries_within_1_frame=True,
        sync_within_1_frame=True,
        stream_policy_ok=True,
    ).all_ok  # unmeasured never passes


def _all_jobs(ctl):
    from kinocut.projectstore.store import read_records

    return [r for r in read_records(ctl.project, "render_job")]
