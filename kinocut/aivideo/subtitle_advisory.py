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
from .subtitle_qa import PLATFORM_PROFILES, SubtitleQaReport, _resolve_profile, subtitle_qa

if TYPE_CHECKING:
    from ..subtitle_layout import CaptionLayout


class SubtitleAdvisoryStatus(StrEnum):
    """Typed status values for advisory subtitle QA summaries."""

    PASSED = "passed"
    FAILED = "failed"
    UNAVAILABLE = "unavailable"


def _convert_and_qa(
    media: str,
    source: str,
    input_format: str | None,
    profile: str | None,
    ink_boxes: Sequence[Sequence[int] | None] | None = None,
) -> SubtitleQaReport:
    with TemporaryDirectory(prefix="kc_sub_qa_") as work:
        srt = str(Path(work) / "dialogue.srt")
        cmd = ["-f", input_format] if input_format else []
        cmd.extend(["-i", _validate_input_path(source), "-map", "0:s:0", srt])
        _run_ffmpeg(cmd)
        return subtitle_qa(media, srt, project_id="local-captions", profile=profile, ink_boxes=ink_boxes)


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


def _scaled(box: Sequence[int] | None, frame: tuple[int, int], size: tuple[int, int]) -> list[int] | None:
    """One measured ink box restated in ``size`` pixels; the safe box is a share of each axis."""
    if box is None:
        return None
    x, right = round(box[0] * size[0] / frame[0]), round((box[0] + box[2]) * size[0] / frame[0])
    y, bottom = round(box[1] * size[1] / frame[1]), round((box[1] + box[3]) * size[1] / frame[1])
    return [x, y, right - x, bottom - y]


def _burned_report(
    media: str, captions: str, profile: str | None, burn_ass: str
) -> tuple[SubtitleQaReport, tuple[list[int] | None, ...], dict[str, Any]]:
    """Judge the captions that were burned: measure each burned event's ink, then run the QA on those pixels.

    The burn kept its own style, so the script alone does not say what was drawn: every event is
    rendered again with the script, the recorded force_style and the frame size the burn used.
    """
    from ..subtitle_layout import measure_caption_ink, script_resolution
    from ..subtitles_common import filter_safe_ass_workdir, probe_display_dimensions, recorded_burn_style

    script = Path(burn_ass).read_text(encoding="utf-8")
    frame = script_resolution(script) or probe_display_dimensions(media)
    style = recorded_burn_style(script)
    with TemporaryDirectory(prefix="kc_caption_ink_") as work:
        ink = measure_caption_ink(
            script,
            width=frame[0],
            height=frame[1],
            workdir=filter_safe_ass_workdir(work),
            options=f":force_style='{style}'" if style else "",
        )
    name = profile or _resolve_profile(None, media).platform
    area = PLATFORM_PROFILES[name]
    boxes = tuple(_scaled(box, frame, (area.display_width, area.display_height)) for box in ink)
    report = _report(media, captions, name, burn_ass=burn_ass, ink_boxes=boxes)
    # Boxes are stated in the profile's pixels; say so when they were measured on another frame size.
    measured = {} if frame == (area.display_width, area.display_height) else {"ink_frame_px": list(frame)}
    return report, boxes, measured


def _report(
    media: str,
    captions: str,
    profile: str | None,
    burn_ass: str | None = None,
    ink_boxes: Sequence[Sequence[int] | None] | None = None,
) -> SubtitleQaReport:
    suffix = Path(captions).suffix.lower()
    if suffix == ".ass":
        return _convert_and_qa(media, burn_ass or captions, "ass", profile, ink_boxes)
    if suffix == ".vtt" and burn_ass:
        return _convert_and_qa(media, burn_ass, "ass", profile, ink_boxes)
    try:
        report = subtitle_qa(media, captions, project_id="local-captions", profile=profile, ink_boxes=ink_boxes)
        if report.cue_count or not (burn_ass or suffix == ".vtt"):
            return report
    except (MCPVideoError, ValueError, OSError, OverflowError):
        if not (burn_ass or suffix == ".vtt"):
            raise
    if burn_ass:
        return _convert_and_qa(media, burn_ass, "ass", profile, ink_boxes)
    return _convert_and_qa(media, captions, "webvtt", profile, ink_boxes)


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
    libass drew and the summary carries the measured boxes. With a burned script and no plan, the
    burned events are rendered again with their own style and judged the same way, so no verdict
    describes a layout the renderer did not use.
    """
    try:
        if layouts is not None and profile and burn_ass:
            report, boxes = _rendered_report(media, captions, profile, burn_ass, layouts)
            measured = {}
        elif burn_ass:
            report, boxes, measured = _burned_report(media, captions, profile, burn_ass)
        else:
            report, boxes, measured = _report(media, captions, profile), (), {}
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
        summary.update(measured)
    return summary
