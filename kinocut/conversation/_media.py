"""The media steps behind previews and exports, behind one small protocol.

The conversation layer journals *bindings* (which revision, which ranges, which profile) and never
renders "whatever is current". The actual media work — rendering a bound revision through its
kernel job, windowing media around the cut, encoding the D10 preview/export profiles and running the
I7 objective checks — sits behind :class:`MediaBackend` so the journal/recovery invariants can be
exercised with a deterministic stand-in (protocol sequences) while production uses
:class:`KernelMediaBackend`, which calls the kernel and the engine and nothing else.
"""

from __future__ import annotations

import hashlib
from fractions import Fraction
from pathlib import Path
from typing import Protocol

from kinocut.contracts.conversation import SourceIdentity
from kinocut.contracts.export_receipt import ObjectiveChecks
from kinocut.errors import MCPVideoError
from kinocut.projectstore import render_jobs
from kinocut.projectstore import render_runner
from kinocut.projectstore.cas import resolve_blob
from kinocut.projectstore.disfluency_cuts import compile_frame_removal_plan, submit_frame_removal_job
from kinocut.projectstore.render_jobs import RenderJobRecord, RenderJobStatus
from kinocut.projectstore.store import Project

PREVIEW_CREATED_BY = "tool:conversation-preview"
EXPORT_CREATED_BY = "tool:conversation-export"


class MediaFailed(MCPVideoError):
    """A media step refused or failed; ``code`` names the observed cause (privacy-safe)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message, error_type="processing_error", code=code)


def retained_ranges(ranges_frames: tuple[tuple[int, int], ...], frame_count: int) -> tuple[tuple[int, int], ...]:
    """The kept source frames (half-open) that remain after removing ``ranges_frames``."""
    kept: list[tuple[int, int]] = []
    cursor = 0
    for start, end in sorted(ranges_frames):
        if start > cursor:
            kept.append((cursor, start))
        cursor = max(cursor, end)
    if cursor < frame_count:
        kept.append((cursor, frame_count))
    return tuple(kept)


def retained_frame_count(ranges_frames: tuple[tuple[int, int], ...], frame_count: int) -> int:
    return sum(end - start for start, end in retained_ranges(ranges_frames, frame_count))


def job_output_path(project: Project, job_id: str) -> Path:
    """Where the workflow executor lands the single rendered output of a one-renderable job."""
    return render_jobs.job_spec_path(project, job_id).parent / ".kinocut" / "repurpose" / "out_0.mp4"


def ensure_render_job(
    project: Project,
    *,
    edit_project_id: str,
    source: SourceIdentity,
    revision_id: str,
    ranges_frames: tuple[tuple[int, int], ...],
    job_id: str,
    created_by: str,
) -> RenderJobRecord:
    """The one kernel job that renders ``revision_id`` for an artifact request, submitted at most once.

    A job named ``job_id`` that already exists is returned as is (any state); otherwise it is
    submitted against the bound revision. The kernel refuses to submit a job for a revision that is
    no longer the branch head, which surfaces as :class:`MediaFailed` ``revision_not_renderable``.
    """
    existing = render_jobs.find_render_job(project, job_id)
    if existing is not None:
        return existing
    plan = compile_frame_removal_plan(
        source_digest=source.sha256,
        frame_rate=(source.fps_num, source.fps_den),
        frame_count=source.frame_count,
        ranges_frames=ranges_frames,
    )
    try:
        return submit_frame_removal_job(
            project, edit_project_id, revision_id, plan, created_by=created_by, job_id=job_id
        )
    except MCPVideoError as exc:
        raise MediaFailed("revision_not_renderable", str(exc)) from exc


class MediaBackend(Protocol):
    """The media steps previews and exports need; every implementation stays bound to one revision."""

    def rendered_revision(
        self,
        project: Project,
        *,
        edit_project_id: str,
        source: SourceIdentity,
        revision_id: str,
        ranges_frames: tuple[tuple[int, int], ...],
        job_id: str,
        created_by: str,
    ) -> Path: ...

    def source_media(self, project: Project, source: SourceIdentity) -> Path: ...

    def window(
        self,
        media: Path,
        *,
        keep: list[list[int]],
        fps: tuple[int, int],
        frame_count: int,
        output: Path,
    ) -> Path: ...

    def preview_encode(self, media: Path, output: Path) -> None: ...

    def export_encode(self, rendered: Path, staged: Path) -> None: ...

    def objective_checks(
        self,
        staged: Path,
        *,
        source: SourceIdentity,
        retained: tuple[tuple[int, int], ...],
        expected_frames: int,
        geometry: object | None = None,
    ) -> ObjectiveChecks: ...

    def container_shape(self, staged: Path, *, fps: Fraction) -> tuple[int, int]:
        """(container frame count, duration in output frames) read from the staged file's metadata."""
        ...


class KernelMediaBackend:
    """Production backend: the kernel render job for the bound revision, then the engine."""

    def rendered_revision(
        self,
        project: Project,
        *,
        edit_project_id: str,
        source: SourceIdentity,
        revision_id: str,
        ranges_frames: tuple[tuple[int, int], ...],
        job_id: str,
        created_by: str,
    ) -> Path:
        job = ensure_render_job(
            project,
            edit_project_id=edit_project_id,
            source=source,
            revision_id=revision_id,
            ranges_frames=ranges_frames,
            job_id=job_id,
            created_by=created_by,
        )
        if job.status is RenderJobStatus.QUEUED:
            render_runner.run_job(project, job_id)
            job = render_jobs.get_render_job(project, job_id)
        if job.status is not RenderJobStatus.SUCCEEDED:
            raise MediaFailed(
                f"render_{job.status.value}", f"the bound render job ended {job.status.value}: {job.error_code}"
            )
        output = job_output_path(project, job_id)
        if not output.is_file():
            raise MediaFailed("render_output_missing", "the succeeded render job left no output file")
        return output

    def source_media(self, project: Project, source: SourceIdentity) -> Path:
        return resolve_blob(project, source.sha256)

    def window(
        self,
        media: Path,
        *,
        keep: list[list[int]],
        fps: tuple[int, int],
        frame_count: int,
        output: Path,
    ) -> Path:
        from kinocut.engine_edit import frame_cut

        result = frame_cut(
            str(media), keep, fps_num=fps[0], fps_den=fps[1], frame_count=frame_count, output_path=str(output)
        )
        return Path(result.output_path)

    def preview_encode(self, media: Path, output: Path) -> None:
        from kinocut.engine_preview import preview

        preview(str(media), output_path=str(output))

    def export_encode(self, rendered: Path, staged: Path) -> None:
        from kinocut.engine_export import export_video

        export_video(str(rendered), output_path=str(staged), quality="high")

    def objective_checks(
        self,
        staged: Path,
        *,
        source: SourceIdentity,
        retained: tuple[tuple[int, int], ...],
        expected_frames: int,
        geometry: object | None = None,
    ) -> ObjectiveChecks:
        from kinocut.conversation._objective import run_objective_checks

        return run_objective_checks(
            staged, source=source, retained=retained, expected_frames=expected_frames, geometry=geometry
        )

    def container_shape(self, staged: Path, *, fps: Fraction) -> tuple[int, int]:
        from kinocut.conversation._objective import container_frames, duration_frames

        return container_frames(staged), duration_frames(staged, fps)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()


__all__ = [
    "EXPORT_CREATED_BY",
    "PREVIEW_CREATED_BY",
    "KernelMediaBackend",
    "MediaBackend",
    "MediaFailed",
    "ensure_render_job",
    "job_output_path",
    "retained_frame_count",
    "retained_ranges",
    "sha256_file",
]
