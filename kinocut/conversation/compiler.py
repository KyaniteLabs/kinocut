"""Frame-indexed removal compiler (V01 contract D1, D5; work package WP-V02).

The bridge from the conversation contract to the kernel: spoken frames become the kernel's
frame-indexed ``silence_cut`` descriptor, compiled through the existing durable path
(``compile_frame_removal_plan`` -> ``apply_frame_removal_plan`` -> ``submit_frame_removal_job``),
never a parallel media engine. The descriptor carries only integer frames and a rational rate;
engine seconds are derived inside the engine, and no adapter ever emits ``TimelineClip.start``
(F-V01-2). Unknown descriptor keys are rejected by the kernel (``unknown key(s)``).
"""

from __future__ import annotations

from collections.abc import Sequence
from fractions import Fraction

from kinocut.contracts.conversation import JobSnapshot, SourceIdentity
from kinocut.contracts.trusted_execution import RenderJobRecord
from kinocut.projectstore import render_jobs
from kinocut.projectstore.disfluency_cuts import FrameRemovalPlan, compile_frame_removal_plan, submit_frame_removal_job
from kinocut.projectstore.store import Project

from .time_ranges import RangeRejected, merge_ranges

PREVIEW_OPERATIONS: frozenset[str] = frozenset({"request_preview", "export"})
_QUALIFIED_RATES: frozenset[tuple[int, int]] = frozenset({(24, 1), (25, 1), (30, 1)})
_MIN_SECONDS, _MAX_SECONDS = 15, 60


def source_identity(digest: str, path: str) -> SourceIdentity:
    """Bind ``sha256(bytes)`` to the media fingerprint (decoded frame count, raw rational rate, streams)."""
    from kinocut.engine_probe import probe_exact

    info = probe_exact(path)
    numerator, _, denominator = (info.r_frame_rate or "0/1").partition("/")
    if info.frame_count is None or not denominator or info.pix_fmt is None:
        raise RangeRejected(
            "unsupported_property", "the source frame count, rate or pixel format could not be measured"
        )
    return SourceIdentity(
        sha256=digest,
        width=info.width,
        height=info.height,
        fps_num=int(numerator),
        fps_den=int(denominator),
        frame_count=info.frame_count,
        vcodec=info.codec,
        pix_fmt=info.pix_fmt,
        acodec=info.audio_codec or "none",
        sample_rate=info.audio_sample_rate or 0,
        channels=info.audio_channels or 0,
        rotation=info.rotation,
    )


def unsupported_properties(source: SourceIdentity) -> tuple[str, ...]:
    """Name every property outside the qualified media profile (contract section 1); empty when qualified."""
    findings: list[str] = []
    seconds = Fraction(source.frame_count * source.fps_den, source.fps_num)
    if not _MIN_SECONDS <= seconds <= _MAX_SECONDS:
        findings.append(f"duration {float(seconds):.3g}s outside {_MIN_SECONDS}-{_MAX_SECONDS}s")
    if (source.fps_num, source.fps_den) not in _QUALIFIED_RATES:
        findings.append(f"frame rate {source.fps_num}/{source.fps_den} is not CFR 24, 25 or 30")
    if (source.width, source.height) not in {(1920, 1080), (1080, 1920)}:
        findings.append(f"displayed size {source.width}x{source.height} is not 1920x1080 or 1080x1920")
    if source.vcodec != "h264" or source.pix_fmt != "yuv420p":
        findings.append(f"video {source.vcodec}/{source.pix_fmt} is not H.264 8-bit SDR")
    if source.acodec != "aac" or source.sample_rate != 48000 or source.channels not in (1, 2):
        findings.append(
            f"audio {source.acodec} {source.sample_rate}Hz {source.channels}ch is not one AAC 48 kHz mono/stereo stream"
        )
    return tuple(findings)


def compile_removal(source: SourceIdentity, ranges_frames: Sequence[tuple[int, int]]) -> FrameRemovalPlan:
    """Validate removed ranges with the D1 rule, merge them, and compile the kernel plan."""
    try:
        merged = merge_ranges(ranges_frames, source.frame_count)
    except RangeRejected as exc:
        raise exc
    return compile_frame_removal_plan(
        source_digest=source.sha256,
        frame_rate=(source.fps_num, source.fps_den),
        frame_count=source.frame_count,
        ranges_frames=merged,
    )


def render_removal(project: Project, edit_project_id: str, revision_id: str, plan: FrameRemovalPlan) -> RenderJobRecord:
    """Queue the compiled removal as a kernel render job pinned to ``revision_id`` (must be the head)."""
    return submit_frame_removal_job(project, edit_project_id, revision_id, plan)


def job_snapshot(project: Project, job: RenderJobRecord, kind: str = "render") -> JobSnapshot:
    """A job as the session reports it; the render_jobs status is surfaced verbatim (1:1 with F08)."""
    status = render_jobs.render_job_status(project, job.job_id)
    index, total = status.get("stage_index"), status.get("stage_total")
    progress = None if not index or not total else max(0, min(100, round(100 * index / total)))
    return JobSnapshot(
        job_id=job.job_id,
        kind=kind,  # type: ignore[arg-type]
        status=str(status["status"]),
        stage=status.get("stage"),
        progress=progress,
        revision_id=job.revision_id,
    )


__all__ = [
    "PREVIEW_OPERATIONS",
    "compile_removal",
    "job_snapshot",
    "render_removal",
    "source_identity",
    "unsupported_properties",
]
