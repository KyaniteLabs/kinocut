"""The export publication gate: staged bytes that failed the objective checks never reach the destination.

Round 2 of the Security review (F1/F2). ``reconcile`` is the recovery the ``objective_check_failed``
error names, so it has to re-run the checks on a failed receipt and refuse — before any write —
while they fail again, as an ``ExportError`` with a code rather than the receipt validator's
contract error, and it has to publish once the checks pass. The guidance of ``finish`` and
``reconcile`` may never point at each other. Every assertion is an observed outcome read back from
the receipt head, the receipt journal, the kernel job and the filesystem, on the deterministic
stand-in backend (``FakeBackend``); the real engine path is covered by ``test_objective_checks.py``.
"""

from __future__ import annotations

import errno
from pathlib import Path

import pytest

from tests.conversation._support import (
    FakeBackend,
    authorize_export,
    controller as make_controller,
    cut,
    fake_run_job,
    small_fixture,
)

from kinocut.conversation import exports
from kinocut.conversation.exports import ExportError
from kinocut.contracts.export_receipt import ExportReceipt, ObjectiveChecks
from kinocut.contracts.trusted_execution import RenderJobStatus
from kinocut.projectstore.store import read_records

_WAY_OUT = "new export"  # the way out both refusals name: a new export authorization


class _RefusingBackend(FakeBackend):
    """``FakeBackend`` whose objective checks fail while ``fail_checks`` is set (fault injection)."""

    def __init__(self) -> None:
        super().__init__()
        self.fail_checks = True

    def objective_checks(self, staged, *, source, retained, expected_frames, geometry=None):
        verdict = super().objective_checks(
            staged, source=source, retained=retained, expected_frames=expected_frames, geometry=geometry
        )
        if not self.fail_checks:
            return verdict
        return ObjectiveChecks(
            decode_ok=False,
            dims_ok=True,
            cfr_ok=True,
            boundaries_within_1_frame=True,
            sync_within_1_frame=True,
            stream_policy_ok=True,
            measured=True,
            decoded_frames=verdict.decoded_frames,
            details=("injected: the export does not decode",),
        )


def _fixture(tmp_path: Path, name: str, *, refusing: bool = True):
    """A committed cut (53,77), a succeeded bound job, the destination and the authorization."""
    media, _ = small_fixture(tmp_path / "fx")
    ctl = make_controller(tmp_path / "p", media, session_id=f"session:{name}")
    cut(ctl, "cut-1", 53, 77)
    backend = _RefusingBackend() if refusing else FakeBackend()
    auth = authorize_export(ctl, "export-1")
    fake_run_job(ctl.project, auth.job_id)
    return ctl, backend, tmp_path / "out" / "export.mp4", auth


def _finish(ctl, backend, dest, auth):
    return exports.finish(ctl.project, auth, destination=str(dest), source=ctl.source, backend=backend)


def _reconcile(ctl, backend, dest, auth):
    return exports.reconcile(ctl.project, auth, destination=str(dest), source=ctl.source, backend=backend)


def _head(ctl, auth) -> ExportReceipt:
    return exports.receipts(ctl.project)[auth.job_id]


def _journal(ctl, auth) -> list[str]:
    """Every receipt record of the job in journal order, by publication state."""
    return [
        r.publication_state
        for r in read_records(ctl.project, exports.RECORD_KIND)
        if isinstance(r, ExportReceipt) and r.job_id == auth.job_id
    ]


def _outcome(ctl) -> str:
    status = ctl.export_status("export-1")
    assert status is not None
    return status.outcome


def _nothing_published(dest: Path) -> bool:
    """No destination file, and the destination directory holds nothing (or was never created)."""
    return not dest.exists() and not (dest.parent.exists() and any(dest.parent.iterdir()))


# --- F1: a failed verdict is never published, by finish, by reconcile, or by the gate itself -------------


def test_finish_refuses_failed_objective_checks_and_publishes_nothing(tmp_path: Path) -> None:
    ctl, backend, dest, auth = _fixture(tmp_path, "gate-1")
    with pytest.raises(ExportError) as info:
        _finish(ctl, backend, dest, auth)
    assert type(info.value) is ExportError and info.value.code == "objective_check_failed"
    assert "the export does not decode" in str(info.value) and "nothing was published" in str(info.value)
    assert "reconcile re-runs the checks" in str(info.value) and _WAY_OUT in str(info.value)
    assert backend.checks_run == 1
    assert _nothing_published(dest)  # refused bytes never left the stage
    head = _head(ctl, auth)
    assert head.publication_state == "reconciliation_needed" and "objective_check_failed" in head.warnings
    assert head.objective_checks.measured and not head.objective_checks.all_ok  # measured means ran, not passed
    assert _journal(ctl, auth) == ["staged", "verifying", "reconciliation_needed"]


def test_reconcile_refuses_a_failed_receipt_again_before_any_write(tmp_path: Path) -> None:
    ctl, backend, dest, auth = _fixture(tmp_path, "gate-2")
    with pytest.raises(ExportError):
        _finish(ctl, backend, dest, auth)
    staged = exports.staged_path(ctl.project, auth.job_id)
    refused = staged.read_bytes()
    with pytest.raises(ExportError) as info:
        _reconcile(ctl, backend, dest, auth)
    # an ExportError with a code — not the receipt validator's contract error after the copy
    assert type(info.value) is ExportError and info.value.code == "objective_check_failed"
    assert "failed again" in str(info.value) and _WAY_OUT in str(info.value)
    assert backend.checks_run == 2  # the harness was re-run on the failed receipt
    assert backend.encodes == 1  # from the staged bytes, no re-encode
    assert _nothing_published(dest)  # the refused bytes were not written
    assert staged.read_bytes() == refused
    assert _journal(ctl, auth) == [
        "staged",
        "verifying",
        "reconciliation_needed",
        "verifying",
        "reconciliation_needed",
    ]  # no published record; the head is a fresh refusal carrying the re-measured verdict
    head = _head(ctl, auth)
    assert "objective_check_failed" in head.warnings and head.objective_checks.measured
    assert not head.objective_checks.all_ok
    assert _outcome(ctl) == "reconciliation_needed"
    with pytest.raises(ExportError) as again:
        _reconcile(ctl, backend, dest, auth)
    assert again.value.code == "objective_check_failed" and backend.checks_run == 3  # refuses every time


def test_reconcile_recovers_once_the_objective_checks_pass(tmp_path: Path) -> None:
    ctl, backend, dest, auth = _fixture(tmp_path, "gate-3")
    with pytest.raises(ExportError):
        _finish(ctl, backend, dest, auth)
    backend.fail_checks = False
    receipt = _reconcile(ctl, backend, dest, auth)
    assert backend.checks_run == 2 and backend.encodes == 1  # re-measured, not re-encoded
    assert receipt.publication_state == "published" and receipt.objective_checks.all_ok
    assert "objective_check_failed" not in receipt.warnings
    assert dest.read_bytes() == exports.staged_path(ctl.project, auth.job_id).read_bytes()
    assert _outcome(ctl) == "completed"
    assert _journal(ctl, auth) == ["staged", "verifying", "reconciliation_needed", "verifying", "published"]
    assert _reconcile(ctl, backend, dest, auth).record_id == receipt.record_id  # published once


def test_publish_gate_refuses_a_verdict_that_is_not_all_ok_before_any_write(tmp_path: Path, monkeypatch) -> None:
    ctl, backend, dest, auth = _fixture(tmp_path, "gate-4", refusing=False)
    real_supersede = exports._supersede

    class Crash(BaseException):
        pass

    def crash_before_verify(project, head, **changes):
        if changes.get("publication_state") == "verifying":
            raise Crash()  # died right after the staged receipt was durable
        return real_supersede(project, head, **changes)

    monkeypatch.setattr(exports, "_supersede", crash_before_verify)
    with pytest.raises(Crash):
        _finish(ctl, backend, dest, auth)
    monkeypatch.setattr(exports, "_supersede", real_supersede)
    head = _head(ctl, auth)
    assert head.publication_state == "staged"
    staged = exports.staged_path(ctl.project, auth.job_id)
    failed = ObjectiveChecks(
        decode_ok=False,
        dims_ok=True,
        cfr_ok=True,
        boundaries_within_1_frame=True,
        sync_within_1_frame=True,
        stream_policy_ok=True,
        measured=True,
        decoded_frames=24,
        details=("injected: failed verdict handed straight to the gate",),
    )
    for verdict in (failed, head.objective_checks):  # measured-and-failed, and the unmeasured placeholder
        with pytest.raises(ExportError) as info:
            exports._publish(ctl.project, auth, head, staged, str(dest), checks=verdict)
        assert type(info.value) is ExportError and info.value.code == "objective_check_failed"
        assert _WAY_OUT in str(info.value)
    assert _nothing_published(dest)
    assert _journal(ctl, auth) == ["staged"]  # the gate refused before the lock: no record, no byte


# --- F2: the guidance of finish and reconcile never points at itself ----------------------------------------


def test_gone_staged_bytes_after_disk_full_name_a_new_authorization_on_both_sides(tmp_path: Path, monkeypatch) -> None:
    ctl, backend, dest, auth = _fixture(tmp_path, "gate-5", refusing=False)
    real_copy = exports._copyfileobj

    def no_space(*args, **kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(exports, "_copyfileobj", no_space)
    with pytest.raises(ExportError) as info:
        _finish(ctl, backend, dest, auth)
    monkeypatch.setattr(exports, "_copyfileobj", real_copy)
    assert info.value.code == "disk_full"
    head = _head(ctl, auth)
    assert head.publication_state == "reconciliation_needed" and "disk_full" in head.warnings
    exports.staged_path(ctl.project, auth.job_id).unlink()  # the stage did not survive
    for step in (_finish, _reconcile):
        with pytest.raises(ExportError) as refused:
            step(ctl, backend, dest, auth)
        assert refused.value.code == "reconciliation_needed"
        assert "disk_full" in str(refused.value) and _WAY_OUT in str(refused.value)
        assert "reconcile this export" not in str(refused.value) and "finish()" not in str(refused.value)
    assert _nothing_published(dest) and backend.encodes == 1
    assert _head(ctl, auth).record_id == head.record_id  # a refusal is not a journal step


def test_cancel_landing_before_publication_is_reported_as_canceled_on_both_sides(tmp_path: Path, monkeypatch) -> None:
    ctl, backend, dest, auth = _fixture(tmp_path, "gate-6", refusing=False)
    real_get, real_find = exports.render_jobs.get_render_job, exports.render_jobs.find_render_job

    def cancelled(job):
        return job.model_copy(update={"status": RenderJobStatus.CANCELLED})

    # finish() looks at the job unlocked through get_render_job; the gate looks again under the
    # project lock through find_render_job. The cancel lands between the two looks.
    monkeypatch.setattr(
        exports.render_jobs, "find_render_job", lambda project, job_id: cancelled(real_find(project, job_id))
    )
    with pytest.raises(ExportError) as info:
        _finish(ctl, backend, dest, auth)
    assert info.value.code == "export_canceled" and not dest.exists()
    head = _head(ctl, auth)
    assert head.publication_state == "reconciliation_needed" and "canceled_before_publication" in head.warnings
    assert exports.staged_path(ctl.project, auth.job_id).is_file()
    # while the kernel job is cancelled, finish and reconcile both report the cancel — neither
    # sends the user to reconcile and back
    monkeypatch.setattr(
        exports.render_jobs, "get_render_job", lambda project, job_id: cancelled(real_get(project, job_id))
    )
    for step in (_finish, _reconcile):
        with pytest.raises(ExportError) as refused:
            step(ctl, backend, dest, auth)
        assert refused.value.code == "export_canceled"
        assert _head(ctl, auth).record_id == head.record_id
    # once the job is succeeded, the refusal names reconcile and reconcile publishes exactly once,
    # dropping the transient cancel code
    monkeypatch.setattr(exports.render_jobs, "find_render_job", real_find)
    monkeypatch.setattr(exports.render_jobs, "get_render_job", real_get)
    with pytest.raises(ExportError) as refused:
        _finish(ctl, backend, dest, auth)
    assert refused.value.code == "reconciliation_needed" and "reconcile this export" in str(refused.value)
    receipt = _reconcile(ctl, backend, dest, auth)
    assert receipt.publication_state == "published" and "canceled_before_publication" not in receipt.warnings
    assert backend.encodes == 1 and dest.is_file()
