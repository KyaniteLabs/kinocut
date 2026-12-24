"""Shared helpers for the conversation (voice editing V02) tests: small frame-ID fixtures and controllers."""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "benchmarks" / "voice"))

import make_fixture  # noqa: E402
from frame_ids import judge, load_geometry, read_frame_ids  # noqa: E402

from kinocut.conversation.compiler import source_identity  # noqa: E402
from kinocut.conversation.controller import ConversationController  # noqa: E402
from kinocut.contracts.conversation import TurnEnvelope  # noqa: E402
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
