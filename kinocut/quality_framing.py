"""Framing and letterbox/pillarbox geometry measurement for quality guardrails."""

from __future__ import annotations

import logging
import re
import subprocess
from typing import Any

from .engine_probe import probe
from .engine_runtime_utils import _ffmpeg
from .limits import QUALITY_GUARDRAILS_TIMEOUT
from .offline import offline_media_command
from .quality_profiles import VISUAL_PROFILE_CHECKS

logger = logging.getLogger(__name__)

_CROPDETECT_RE = re.compile(r"crop=(\d+):(\d+):(\d+):(\d+)")
_BAND_FRACTION_THRESHOLD = 0.12
_MIN_SYM_BAND_PX = 16
_VERTICAL_ACTIVE_AREA_MIN = 0.60
_WIDESCREEN_IN_VERTICAL_RATIO = 1.1
NO_AUDIO_STREAM_REASON = "no_audio_stream"


def _parse_cropdetect_boxes(stderr: str) -> list[tuple[int, int, int, int]]:
    return [
        (int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))) for m in _CROPDETECT_RE.finditer(stderr)
    ]


def _run_cropdetect(video: str, *, max_analyze_seconds: float | None = None) -> list[tuple[int, int, int, int]]:
    limit_args = ["-t", f"{float(max_analyze_seconds):.3f}"] if max_analyze_seconds and max_analyze_seconds > 0 else []
    cmd = offline_media_command(
        [
            _ffmpeg(),
            "-v",
            "info",
            "-i",
            video,
            *limit_args,
            "-vf",
            "cropdetect=limit=18:round=2",
            "-frames:v",
            "24",
            "-f",
            "null",
            "-",
        ]
    )
    proc = subprocess.run(  # noqa: S603
        cmd,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=QUALITY_GUARDRAILS_TIMEOUT,
        check=False,
    )
    return _parse_cropdetect_boxes(proc.stderr or "")


def measure_framing(video: str, *, max_analyze_seconds: float | None = None) -> dict[str, Any]:
    """Measure active picture geometry and letterbox/pillarbox black bands."""
    info = probe(video)
    fw = getattr(info, "display_width", None) or info.width
    fh = getattr(info, "display_height", None) or info.height
    if not fw or not fh:
        return {"_error": "Video has zero dimensions"}

    boxes = _run_cropdetect(video, max_analyze_seconds=max_analyze_seconds)
    if not boxes:
        return {
            "frame_width": fw,
            "frame_height": fh,
            "active_width": fw,
            "active_height": fh,
            "offset_x": 0,
            "offset_y": 0,
            "active_area_fraction": 1.0,
            "letterbox_fraction": 0.0,
            "pillarbox_fraction": 0.0,
            "is_vertical": fh > fw,
            "is_letterboxed": False,
            "is_pillarboxed": False,
            "is_non_native_vertical": False,
            "is_padded_vertical": False,
            "all_black": False,
        }

    # Use the largest active box across sampled frames so fade-ins don't cause false positives.
    active_w, active_h, offset_x, offset_y = max(boxes, key=lambda b: (b[0] * b[1], -b[2], -b[3]))
    active_w = max(0, min(fw, active_w))
    active_h = max(0, min(fh, active_h))
    all_black = active_w <= 16 or active_h <= 16
    top_bar = offset_y
    bottom_bar = max(0, fh - (offset_y + active_h))
    left_bar = offset_x
    right_bar = max(0, fw - (offset_x + active_w))
    active_area_fraction = 0.0 if all_black else (active_w * active_h) / (fw * fh)
    letterbox_fraction = 0.0 if all_black else max(0.0, (fh - active_h) / fh)
    pillarbox_fraction = 0.0 if all_black else max(0.0, (fw - active_w) / fw)
    is_vertical = fh > fw
    is_letterboxed = (
        not all_black
        and letterbox_fraction >= _BAND_FRACTION_THRESHOLD
        and ((top_bar >= _MIN_SYM_BAND_PX and bottom_bar >= _MIN_SYM_BAND_PX) or letterbox_fraction >= 0.40)
    )
    is_pillarboxed = (
        not all_black
        and pillarbox_fraction >= _BAND_FRACTION_THRESHOLD
        and left_bar >= _MIN_SYM_BAND_PX
        and right_bar >= _MIN_SYM_BAND_PX
    )
    is_non_native_vertical = (
        not all_black and is_vertical and active_h > 0 and (active_w / active_h) > _WIDESCREEN_IN_VERTICAL_RATIO
    )
    is_padded_vertical = (
        not all_black
        and is_vertical
        and (is_letterboxed or active_area_fraction < _VERTICAL_ACTIVE_AREA_MIN or is_non_native_vertical)
    )
    return {
        "frame_width": fw,
        "frame_height": fh,
        "active_width": active_w,
        "active_height": active_h,
        "offset_x": offset_x,
        "offset_y": offset_y,
        "active_area_fraction": round(active_area_fraction, 4),
        "letterbox_fraction": round(letterbox_fraction, 4),
        "pillarbox_fraction": round(pillarbox_fraction, 4),
        "is_vertical": is_vertical,
        "is_letterboxed": is_letterboxed,
        "is_pillarboxed": is_pillarboxed,
        "is_non_native_vertical": is_non_native_vertical,
        "is_padded_vertical": is_padded_vertical,
        "all_black": all_black,
    }


def report_missing_audio_stream(report: dict[str, Any]) -> bool:
    """Whether a quality report's audio_levels check failed for having no audio stream."""
    for check in report.get("checks", []):
        if check.get("name") != "audio_levels":
            continue
        details = check.get("details") or {}
        return details.get("reason") == NO_AUDIO_STREAM_REASON and check.get("passed") is not True
    return False


def profile_gate_failures(report: dict[str, Any]) -> list[str]:
    """Visual checks that fail a profile which makes its bands hard limits."""
    profile = report.get("profile") or {}
    if not profile.get("visual_checks_gate"):
        return []
    gated = (*VISUAL_PROFILE_CHECKS, "color_balance") if profile.get("name") == "dark-grade" else VISUAL_PROFILE_CHECKS
    return [c["name"] for c in report.get("checks", []) if c.get("name") in gated and c.get("passed") is not True]


def framing_gate_failure(report: dict[str, Any]) -> str | None:
    """Return the named framing failure reason if padding/letterbox/non-native geometry failed."""
    for check in report.get("checks", []):
        if check.get("name") == "framing" and check.get("passed") is not True:
            return str(check.get("message") or "padding/letterbox geometry failed")
    return None


def collect_gate_failures(
    report: dict[str, Any],
    *,
    min_score: float,
    score_ok: bool,
    audio_missing: bool,
    framing_failure: str | None,
    profile_failures: list[str],
    unexplained_switch: bool,
    baseline: dict[str, Any] | None,
    advisory_checks: tuple[str, ...],
) -> list[str]:
    failures: list[str] = []
    overall_score = float(report["overall_score"])
    if framing_failure:
        failures.append(framing_failure)
    if audio_missing:
        failures.append("no audio stream detected (audio required)")
    if profile_failures:
        failures.append(f"{report['profile']['name']} profile limits failed: {', '.join(profile_failures)}")
    if unexplained_switch and baseline is not None:
        failures.append(
            f"{report['profile']['name']} scores {overall_score:.1f} but the default profile scores "
            f"{float(baseline['overall_score']):.1f}; pass profile_reason to say why this profile fits the cut"
        )
    if not score_ok:
        failures.append(f"score {overall_score:.1f} < {min_score:.1f}")
        named = [
            f"{c['name']}: {c['message']}"
            for c in report.get("checks", [])
            if c.get("passed") is False
            and c.get("name") not in advisory_checks
            and c.get("name") != "framing"
            and not (framing_failure and c.get("name") == "saturation")
        ]
        failures.extend(named)
    return failures
