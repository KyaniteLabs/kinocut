"""Shared helpers for the conversation (voice editing V02) tests: small frame-ID fixtures and controllers."""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "benchmarks" / "voice"))

import make_fixture  # noqa: E402
from frame_ids import judge, load_geometry, read_frame_ids  # noqa: E402

from kinocut.conversation.compiler import source_identity  # noqa: E402
from kinocut.conversation.controller import ConversationController  # noqa: E402
from kinocut.contracts.conversation import TurnEnvelope  # noqa: E402
from kinocut.contracts.export_receipt import ObjectiveChecks  # noqa: E402
from kinocut.projectstore import ingest_blob, open_project  # noqa: E402
from kinocut.projectstore import render_jobs, render_runner  # noqa: E402

SMALL = {"width": 192, "height": 108, "fps": 24, "seconds": 8}


def small_fixture(tmp_path: Path, name: str = "small", **overrides) -> tuple[Path, dict]:
    """A deterministic bit-cell clip (default 192x108, 24 fps, 8 s, 192 frames) plus its manifest."""
    params = {**SMALL, **overrides}
    manifest = make_fixture.build(str(tmp_path / name), name=name, **params)
    return Path(manifest["file"]), manifest


def controller(
    project_dir: Path, media: Path, *, session_id: str, strict_profile: bool = False
) -> ConversationController:
    project = open_project(project_dir)
    digest = ingest_blob(project, str(media), media_type="video/mp4").digest
    return ConversationController(
        project, session_id=session_id, source=source_identity(digest, str(media)), strict_profile=strict_profile
    )


def turn(
    controller: ConversationController,
    command_id: str,
    proposal: dict | None,
    *,
    epoch: int = 1,
    base=None,
    time_domain: str = "original",
):
    """Submit one turn against the current head (or an explicit base) with a typed proposal dict."""
    state = controller.get_state()
    envelope = TurnEnvelope(
        session_id=controller.session_id,
        command_id=command_id,
        epoch=epoch,
        base_revision_id=state.revision_id if base is None else base,
        turn_ref=f"turn:{command_id}",
        utterance=(proposal or {}).get("operation", "none"),
        time_domain=time_domain,  # type: ignore[arg-type]
    )
    if proposal is None:
        return controller.submit_turn(envelope, None)
    return controller.submit_turn(envelope, {**proposal, "turn_ref": envelope.turn_ref})


def cut(controller: ConversationController, command_id: str, start: int, end: int, **kwargs):
    return turn(
        controller,
        command_id,
        {"operation": "set_removal", "range": {"start_frame": start, "end_frame": end}},
        **kwargs,
    )


def render_and_run(controller: ConversationController, command_id: str = "render") -> tuple[object, Path]:
    """Queue the current revision's render, run the kernel job in-process, and return (job, output path)."""

    receipt = controller.render(command_id=command_id)
    assert receipt.job_id is not None
    project = controller.project
    render_jobs.mark_running(project, receipt.job_id, os.getpid())
    assert render_runner.run_job(project, receipt.job_id) == "succeeded"
    output = render_jobs.job_spec_path(project, receipt.job_id).parent / ".kinocut" / "repurpose" / "out_0.mp4"
    return receipt, output


def geometry_for(manifest: dict) -> dict:
    """The bit-cell geometry of a generated fixture, read from its manifest (any size)."""
    fixture = Path(manifest["file"])
    beside = fixture.with_name(fixture.stem + "_manifest.json")
    if not beside.exists():  # the sealed V01 fixture ships one shared fixture_manifest.json
        beside = fixture.with_name("fixture_manifest.json")
    return load_geometry(str(beside))


def gate(output: Path, cut_range: list[int], manifest: dict) -> dict:
    """Judge one rendered cut with the oracle readers (ids, count, guards, audio onset, first pts)."""
    return judge(str(output), cut_range, manifest["decoded_frames"], geometry_for(manifest), fps=manifest["fps"])


def source_ids(media: Path, manifest: dict) -> list[int]:
    return read_frame_ids(str(media), geometry_for(manifest))["ids"]


def output_ids(output: Path, manifest: dict) -> list[int]:
    return read_frame_ids(str(output), geometry_for(manifest))["ids"]


__all__ = [
    "SMALL",
    "controller",
    "cut",
    "gate",
    "geometry_for",
    "output_ids",
    "render_and_run",
    "small_fixture",
    "source_ids",
    "turn",
]


# --- V04: previews and exports -------------------------------------------------------------------------------


def dead_pid() -> int:
    """The pid of a process that has already exited (quiescent by observation, never signalled)."""
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


class FakeBackend:
    """A deterministic media stand-in for journal/recovery tests: bytes are content, checks are all true.

    It is a test double, documented as such: the real engine is exercised by the objective-check and
    fault-family tests on real fixtures; the ordering/recovery invariants do not depend on media.
    """

    def __init__(self, *, decoded_frames: int | None = None) -> None:
        self.encodes = 0
        self.previews = 0
        self.checks_run = 0
        self.decoded_frames = decoded_frames

    def rendered_revision(self, project, *, edit_project_id, source, revision_id, ranges_frames, job_id, created_by):
        from kinocut.conversation._media import ensure_render_job, job_output_path

        job = ensure_render_job(
            project,
            edit_project_id=edit_project_id,
            source=source,
            revision_id=revision_id,
            ranges_frames=ranges_frames,
            job_id=job_id,
            created_by=created_by,
        )
        if job.status.value != "succeeded":
            fake_run_job(project, job.job_id)
        return job_output_path(project, job_id)

    def source_media(self, project, source):
        from kinocut.projectstore.cas import resolve_blob

        return resolve_blob(project, source.sha256)

    def window(self, media, *, keep, fps, frame_count, output):
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(Path(media).read_bytes())
        return output

    def preview_encode(self, media, output):
        self.previews += 1
        output.write_bytes(b"preview:" + Path(media).read_bytes()[:64])

    def export_encode(self, rendered, staged):
        self.encodes += 1
        staged.parent.mkdir(parents=True, exist_ok=True)
        staged.write_bytes(b"export:" + hashlib.sha256(Path(rendered).read_bytes()).digest())

    def container_shape(self, staged, *, fps):
        return self.decoded_frames or 0, self.decoded_frames or 0

    def objective_checks(self, staged, *, source, retained, expected_frames, geometry=None):
        self.checks_run += 1
        return ObjectiveChecks(
            decode_ok=True,
            dims_ok=True,
            cfr_ok=True,
            boundaries_within_1_frame=True,
            sync_within_1_frame=True,
            stream_policy_ok=True,
            measured=True,
            decoded_frames=self.decoded_frames or expected_frames,
            details=("fake backend: all checks true",),
        )


def fake_run_job(project, job_id: str, *, pid: int | None = None) -> None:
    """Move a QUEUED kernel job to SUCCEEDED the way a runner would, leaving a deterministic output file."""
    from kinocut.conversation._media import job_output_path

    if render_jobs.find_render_job(project, job_id).status.value == "queued":
        render_jobs.mark_running(project, job_id, pid if pid is not None else dead_pid())
    output = job_output_path(project, job_id)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(b"render:" + job_id.encode())
    render_jobs.mark_succeeded(project, job_id, {"steps": [{"id": "frame_cut", "status": "completed"}]})


def authorize_export(controller, command_id: str = "export-1", *, epoch: int = 1, **proposal):
    from kinocut.conversation import exports

    head = controller.get_state().revision_id
    ticket = exports.authorize(
        controller,
        command_id=command_id,
        epoch=epoch,
        base_revision_id=head,
        preview_identity=proposal.get("preview_identity"),
    )
    assert ticket.authorization is not None, ticket.receipt.message
    return ticket.authorization


def request_preview(controller, command_id: str = "preview-1", *, epoch: int = 1, domain: str = "edited"):
    from kinocut.conversation import previews

    head = controller.get_state().revision_id
    ticket = previews.request(
        controller,
        command_id=command_id,
        epoch=epoch,
        base_revision_id=head,
        domain=domain,  # type: ignore[arg-type]
    )
    assert ticket.record is not None, ticket.receipt.message
    return ticket.record
