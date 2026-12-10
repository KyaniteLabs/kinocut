"""Compact advisory QA of caption timings and of the caption layout, estimated or as rendered."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from enum import StrEnum
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Any

from ..errors import MCPVideoError
from ..ffmpeg_helpers import _run_ffmpeg, _validate_input_path
from .subtitle_qa import PLATFORM_PROFILES, SubtitleQaReport, subtitle_qa

if TYPE_CHECKING:
    from ..subtitle_layout import CaptionLayout


class SubtitleAdvisoryStatus(StrEnum):
    """Typed status values for advisory subtitle QA summaries."""

    PASSED = "passed"
    FAILED = "failed"
    UNAVAILABLE = "unavailable"


def _convert_and_qa(media: str, source: str, input_format: str | None, profile: str | None) -> SubtitleQaReport:
    with TemporaryDirectory(prefix="kc_sub_qa_") as work:
        srt = str(Path(work) / "dialogue.srt")
        cmd = ["-f", input_format] if input_format else []
        cmd.extend(["-i", _validate_input_path(source), "-map", "0:s:0", srt])
        _run_ffmpeg(cmd)
        return subtitle_qa(media, srt, project_id="local-captions", profile=profile)


def _rendered_report(
    media: str, captions: str, profile: str, burn_ass: str, layouts: Sequence[CaptionLayout]
) -> tuple[SubtitleQaReport, tuple[tuple[int, int, int, int] | None, ...]]:
    """Judge the captions that were burned: measure each event's ink, then run the QA on those pixels."""
    from ..subtitle_layout import measure_caption_ink
    from ..subtitles_common import filter_safe_ass_workdir

    safe_area = PLATFORM_PROFILES.get(profile)
    if safe_area is None:
        raise MCPVideoError("unknown caption profile", error_type="validation_error", code="caption_profile_mismatch")
    with TemporaryDirectory(prefix="kc_caption_ink_") as work:
        ink = measure_caption_ink(
            Path(burn_ass).read_text(encoding="utf-8"),
            width=safe_area.display_width,
            height=safe_area.display_height,
            workdir=filter_safe_ass_workdir(work),
        )
    if len(ink) != len(layouts):
        raise MCPVideoError(
            "burned caption events do not match the laid-out cues",
            error_type="processing_error",
            code="caption_ink_unavailable",
        )
    # A cue no allowed layout fits fails the gate even when its ink happens to land inside the box.
    boxes = tuple(None if layout.overflows else box for layout, box in zip(layouts, ink, strict=True))
    return subtitle_qa(media, captions, project_id="local-captions", profile=profile, ink_boxes=boxes), boxes


def _report(media: str, captions: str, profile: str | None, burn_ass: str | None = None) -> SubtitleQaReport:
    suffix = Path(captions).suffix.lower()
    if suffix == ".ass":
        return _convert_and_qa(media, burn_ass or captions, "ass", profile)
    if suffix == ".vtt" and burn_ass:
        return _convert_and_qa(media, burn_ass, "ass", profile)
    try:
        report = subtitle_qa(media, captions, project_id="local-captions", profile=profile)
        if report.cue_count or not (burn_ass or suffix == ".vtt"):
            return report
    except (MCPVideoError, ValueError, OSError, OverflowError):
        if not (burn_ass or suffix == ".vtt"):
            raise
    if burn_ass:
        return _convert_and_qa(media, burn_ass, "ass", profile)
    return _convert_and_qa(media, captions, "webvtt", profile)


def subtitle_advisory(
    media: str,
    captions: str,
    *,
    profile: str | None = None,
    burn_ass: str | None = None,
    layouts: Sequence[CaptionLayout] | None = None,
) -> dict[str, Any]:
    """Never claim a pass when cues are absent or the format/probe could not be inspected.

    With ``layouts`` (the plan the burn rendered), the safe-area verdict is read from the ink
    libass drew and the summary carries the measured boxes.
    """
    try:
        if layouts is not None and profile and burn_ass:
            report, boxes = _rendered_report(media, captions, profile, burn_ass, layouts)
        else:
            report, boxes = _report(media, captions, profile, burn_ass=burn_ass), ()
    except (MCPVideoError, ValueError, OSError, OverflowError):
        return {"status": SubtitleAdvisoryStatus.UNAVAILABLE.value, "passed": None, "profile": profile}
    counts = Counter(finding.detector.rsplit(":", 1)[-1] for finding in report.findings)
    passed = bool(report.cue_count) and not counts
    status = SubtitleAdvisoryStatus.PASSED if passed else SubtitleAdvisoryStatus.FAILED
    summary: dict[str, Any] = {
        "status": status.value,
        "passed": passed,
        "profile": report.profile_name,
        "cue_count": report.cue_count,
        "max_cps": round(report.max_cps, 3),
        "overlap_count": counts["overlap"],
        "safe_area_violations": counts["safe_area"],
        "findings": dict(sorted(counts.items())),
    }
    if report.geometry == "rendered" and report.profile_name in PLATFORM_PROFILES:
        from ..subtitle_layout import safe_bounds

        summary["geometry"] = "rendered"
        summary["safe_area_px"] = list(safe_bounds(PLATFORM_PROFILES[report.profile_name]))
        summary["cue_ink_px"] = [list(box) if box is not None else None for box in boxes]
    return summary
