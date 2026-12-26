"""Subtitle temporal and safe-area QA tests (Plan 02 Task 8 / PR 5.1).

Covers cue overlap, meaningful gaps, reading-speed violations, missing lines,
EOF overflow, and deterministic platform safe-area profiles with full-display-
resolution collision evidence across vertical/horizontal/square fixtures.

Every pure-QA test (no FFmpeg) is prefixed ``test_qa_`` and the FFmpeg-required
end-to-end tests reuse the shared subtitle-render fixture support.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from kinocut.contracts.defect import DefectCode
from kinocut.errors import MCPVideoError
from kinocut.subtitles_eof import ClampWarning

_PROJECT = "proj-subtitle-qa"
_FFMPEG = shutil.which("ffmpeg")
_FFPROBE = shutil.which("ffprobe")
requires_ffmpeg = pytest.mark.skipif(not (_FFMPEG and _FFPROBE), reason="ffmpeg/ffprobe not installed")


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


def _target_id(cues):
    payload = json.dumps([[c.start, c.end, c.text] for c in cues]).encode("utf-8")
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def _srt_time(seconds):
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    ms = round((seconds % 1) * 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _write_srt(path, cues):
    """Write ``cues`` as ``(start, end, text)`` tuples to an SRT file."""
    lines = []
    for i, (start, end, text) in enumerate(cues, 1):
        lines.append(str(i))
        lines.append(f"{_srt_time(start)} --> {_srt_time(end)}")
        lines.append(text)
        lines.append("")
    Path(path).write_text("\n".join(lines), encoding="utf-8")
    return str(path)


def _write_vtt(path, cues):
    blocks = ["WEBVTT", ""]
    for start, end, text in cues:
        blocks.append(f"{_srt_time(start).replace(',', '.')} --> {_srt_time(end).replace(',', '.')}")
        blocks.append(text)
        blocks.append("")
    Path(path).write_text("\n".join(blocks), encoding="utf-8")
    return str(path)


def _measurements_dict(finding):
    return {m.name: m.value for m in finding.measurements}


# --------------------------------------------------------------------------- #
# Cue parsing
# --------------------------------------------------------------------------- #


def test_qa_parse_srt_cues(tmp_path):
    from kinocut.aivideo.subtitle_qa import parse_subtitle_cues

    path = _write_srt(tmp_path / "cues.srt", [(0.0, 2.0, "HELLO"), (2.0, 4.0, "WORLD")])
    cues = parse_subtitle_cues(path)
    assert len(cues) == 2
    assert (cues[0].start, cues[0].end, cues[0].text, cues[0].index) == (0.0, 2.0, "HELLO", 0)
    assert (cues[1].start, cues[1].end, cues[1].text, cues[1].index) == (2.0, 4.0, "WORLD", 1)


def test_qa_parse_vtt_cues(tmp_path):
    from kinocut.aivideo.subtitle_qa import parse_subtitle_cues

    path = _write_vtt(tmp_path / "cues.vtt", [(0.0, 2.0, "HELLO"), (2.0, 4.0, "WORLD")])
    cues = parse_subtitle_cues(path)
    assert len(cues) == 2
    assert cues[0].text == "HELLO"
    assert cues[1].text == "WORLD"


def test_qa_parse_empty_subtitle_file(tmp_path):
    from kinocut.aivideo.subtitle_qa import parse_subtitle_cues

    path = tmp_path / "empty.srt"
    path.write_text("", encoding="utf-8")
    assert parse_subtitle_cues(str(path)) == ()


def test_qa_parse_bad_subtitle_format_rejected(tmp_path):
    from kinocut.aivideo.subtitle_qa import parse_subtitle_cues

    path = tmp_path / "cues.ssa"
    path.write_text("junk", encoding="utf-8")
    with pytest.raises(MCPVideoError) as exc:
        parse_subtitle_cues(str(path))
    assert exc.value.code == "unsupported_subtitle_format"


def test_qa_parse_missing_file_rejected(tmp_path):
    from kinocut.aivideo.subtitle_qa import parse_subtitle_cues

    with pytest.raises(MCPVideoError):
        parse_subtitle_cues(str(tmp_path / "nonexistent.srt"))


# --------------------------------------------------------------------------- #
# Temporal QA — overlap
# --------------------------------------------------------------------------- #


def test_qa_detects_cue_overlap():
    from kinocut.aivideo.subtitle_qa import SubtitleCue, qa_subtitle_temporal

    cues = (
        SubtitleCue(index=0, start=0.0, end=3.0, text="first cue"),
        SubtitleCue(index=1, start=2.0, end=4.0, text="second cue"),
    )
    findings = qa_subtitle_temporal(cues, eof_seconds=10.0, project_id=_PROJECT, target_id=_target_id(cues))
    overlaps = [f for f in findings if f.detector.endswith(":overlap")]
    assert len(overlaps) == 1
    assert overlaps[0].defect_code == DefectCode.SUBTITLE_TIMING
    assert overlaps[0].time_range[0] == pytest.approx(2.0)
    assert overlaps[0].time_range[1] == pytest.approx(3.0)
    measurements = _measurements_dict(overlaps[0])
    assert measurements["overlap_seconds"] == pytest.approx(1.0)


# --------------------------------------------------------------------------- #
# Temporal QA — meaningful gap
# --------------------------------------------------------------------------- #


def test_qa_detects_meaningful_gap():
    from kinocut.aivideo.subtitle_qa import SubtitleCue, qa_subtitle_temporal

    cues = (
        SubtitleCue(index=0, start=0.0, end=2.0, text="first"),
        SubtitleCue(index=1, start=10.0, end=12.0, text="second"),
    )
    findings = qa_subtitle_temporal(cues, eof_seconds=15.0, project_id=_PROJECT, target_id=_target_id(cues))
    gaps = [f for f in findings if f.detector.endswith(":gap")]
    assert len(gaps) == 1
    assert gaps[0].defect_code == DefectCode.SUBTITLE_TIMING
    measurements = _measurements_dict(gaps[0])
    assert measurements["gap_seconds"] == pytest.approx(8.0)


# --------------------------------------------------------------------------- #
# Temporal QA — reading speed
# --------------------------------------------------------------------------- #


def test_qa_detects_reading_speed_violation():
    from kinocut.aivideo.subtitle_qa import SubtitleCue, qa_subtitle_temporal

    # 30 chars in 0.5 seconds = 60 cps — well above any standard threshold.
    text = "x" * 30
    cues = (SubtitleCue(index=0, start=0.0, end=0.5, text=text),)
    findings = qa_subtitle_temporal(cues, eof_seconds=10.0, project_id=_PROJECT, target_id=_target_id(cues))
    speed_findings = [f for f in findings if f.detector.endswith(":reading_speed")]
    assert len(speed_findings) == 1
    assert speed_findings[0].defect_code == DefectCode.SUBTITLE_TIMING
    measurements = _measurements_dict(speed_findings[0])
    assert measurements["reading_speed_cps"] == pytest.approx(60.0, abs=0.5)
    assert measurements["text_length_chars"] == 30


# --------------------------------------------------------------------------- #
# Temporal QA — missing lines
# --------------------------------------------------------------------------- #


def test_qa_detects_missing_lines_empty_text():
    from kinocut.aivideo.subtitle_qa import SubtitleCue, qa_subtitle_temporal

    cues = (
        SubtitleCue(index=0, start=0.0, end=2.0, text=""),
        SubtitleCue(index=1, start=2.0, end=4.0, text="   "),
    )
    findings = qa_subtitle_temporal(cues, eof_seconds=10.0, project_id=_PROJECT, target_id=_target_id(cues))
    missing = [f for f in findings if f.detector.endswith(":missing_text")]
    assert len(missing) == 2


# --------------------------------------------------------------------------- #
# Temporal QA — EOF overflow
# --------------------------------------------------------------------------- #


def test_qa_detects_eof_overflow_clamped():
    from kinocut.aivideo.subtitle_qa import SubtitleCue, qa_subtitle_temporal

    cues = (SubtitleCue(index=0, start=7.0, end=12.0, text="past end"),)
    findings = qa_subtitle_temporal(cues, eof_seconds=10.0, project_id=_PROJECT, target_id=_target_id(cues))
    eof_findings = [f for f in findings if f.detector.endswith(":eof_overflow")]
    assert len(eof_findings) == 1
    assert eof_findings[0].defect_code == DefectCode.SUBTITLE_OVERFLOW
    clamp_measure = next(m for m in eof_findings[0].measurements if m.name == "clamp_warning")
    assert ClampWarning.CLAMPED.value in clamp_measure.unit
    assert clamp_measure.value == 0.0


def test_qa_detects_eof_overflow_dropped():
    from kinocut.aivideo.subtitle_qa import SubtitleCue, qa_subtitle_temporal

    cues = (
        SubtitleCue(index=0, start=0.0, end=2.0, text="ok"),
        SubtitleCue(index=1, start=10.5, end=12.0, text="after eof"),
    )
    findings = qa_subtitle_temporal(cues, eof_seconds=10.0, project_id=_PROJECT, target_id=_target_id(cues))
    eof_findings = [f for f in findings if f.detector.endswith(":eof_overflow")]
    assert len(eof_findings) == 1
    clamp_measure = next(m for m in eof_findings[0].measurements if m.name == "clamp_warning")
    assert ClampWarning.DROPPED.value in clamp_measure.unit
    assert clamp_measure.value == 1.0


def test_qa_exact_eof_not_flagged():
    from kinocut.aivideo.subtitle_qa import SubtitleCue, qa_subtitle_temporal

    cues = (SubtitleCue(index=0, start=0.0, end=10.0, text="exact"),)
    findings = qa_subtitle_temporal(cues, eof_seconds=10.0, project_id=_PROJECT, target_id=_target_id(cues))
    assert not [f for f in findings if f.detector.endswith(":eof_overflow")]


# --------------------------------------------------------------------------- #
# Temporal QA — clean cues produce no findings
# --------------------------------------------------------------------------- #


def test_qa_clean_cues_produce_no_findings():
    from kinocut.aivideo.subtitle_qa import SubtitleCue, qa_subtitle_temporal

    cues = (
        SubtitleCue(index=0, start=0.0, end=2.0, text="Hello world."),
        SubtitleCue(index=1, start=2.5, end=4.5, text="Goodbye world."),
    )
    findings = qa_subtitle_temporal(cues, eof_seconds=10.0, project_id=_PROJECT, target_id=_target_id(cues))
    assert findings == ()


# --------------------------------------------------------------------------- #
# Safe-area QA — platform profiles
# --------------------------------------------------------------------------- #


def test_qa_safe_area_horizontal_normal_text_ok():
    from kinocut.aivideo.subtitle_qa import PLATFORM_PROFILES, SubtitleCue, qa_subtitle_safe_area

    profile = PLATFORM_PROFILES["horizontal"]
    cues = (SubtitleCue(index=0, start=0.0, end=2.0, text="Short caption"),)
    findings = qa_subtitle_safe_area(cues, profile=profile, project_id=_PROJECT, target_id=_target_id(cues))
    assert findings == ()


def test_qa_safe_area_collision_evidence_full_resolution():
    from kinocut.aivideo.subtitle_qa import PLATFORM_PROFILES, SubtitleCue, qa_subtitle_safe_area

    profile = PLATFORM_PROFILES["vertical"]
    cues = (SubtitleCue(index=0, start=0.0, end=2.0, text="Z" * 100),)
    findings = qa_subtitle_safe_area(cues, profile=profile, project_id=_PROJECT, target_id=_target_id(cues))
    assert len(findings) == 1
    finding = findings[0]
    measurements = _measurements_dict(finding)
    # Pixel-accurate bounding box at the platform's full display resolution.
    assert measurements["subtitle_box_x_px"] >= 0
    assert measurements["subtitle_box_y_px"] >= 0
    assert measurements["subtitle_box_width_px"] > 0
    assert measurements["subtitle_box_height_px"] > 0
    # The box must exceed at least one safe-area boundary.
    assert (
        measurements["overflow_left_px"] > 0
        or measurements["overflow_right_px"] > 0
        or measurements["overflow_top_px"] > 0
        or measurements["overflow_bottom_px"] > 0
    )


def test_qa_safe_area_overlay_collision():
    from kinocut.aivideo.subtitle_qa import PLATFORM_PROFILES, SubtitleCue, qa_subtitle_safe_area

    profile = PLATFORM_PROFILES["horizontal"]
    # Overlay region (logo) at bottom-right where subtitles also sit.
    overlay = {"x": 0.80, "y": 0.80, "width": 0.15, "height": 0.10}
    cues = (SubtitleCue(index=0, start=0.0, end=2.0, text="A" * 80),)
    findings = qa_subtitle_safe_area(
        cues,
        profile=profile,
        project_id=_PROJECT,
        target_id=_target_id(cues),
        overlay_regions=(overlay,),
    )
    collisions = [f for f in findings if f.detector.endswith(":overlay_collision")]
    assert len(collisions) >= 1
    measurements = _measurements_dict(collisions[0])
    assert measurements["display_width_px"] == profile.display_width


# --------------------------------------------------------------------------- #
# Determinism
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# Error handling
# --------------------------------------------------------------------------- #


def test_qa_invalid_eof_raises():
    from kinocut.aivideo.subtitle_qa import SubtitleCue, qa_subtitle_temporal

    cues = (SubtitleCue(index=0, start=0.0, end=2.0, text="ok"),)
    with pytest.raises(MCPVideoError) as exc:
        qa_subtitle_temporal(cues, eof_seconds=-1.0, project_id=_PROJECT, target_id=_target_id(cues))
    assert exc.value.code == "invalid_subtitle_qa_input"


def test_qa_bad_cue_timing_raises():
    from kinocut.aivideo.subtitle_qa import SubtitleCue, qa_subtitle_temporal

    # end before start — invalid cue
    cues = (SubtitleCue(index=0, start=5.0, end=2.0, text="bad"),)
    with pytest.raises(MCPVideoError) as exc:
        qa_subtitle_temporal(cues, eof_seconds=10.0, project_id=_PROJECT, target_id=_target_id(cues))
    assert exc.value.code == "invalid_subtitle_qa_input"


@pytest.mark.parametrize(
    ("start", "end"),
    [(float("nan"), 1.0), (False, 1.0)],
)
def test_qa_rejects_non_finite_or_boolean_cue_times(start, end):
    from kinocut.aivideo.subtitle_qa import SubtitleCue, qa_subtitle_temporal

    cues = (SubtitleCue(index=0, start=start, end=end, text="bad"),)
    with pytest.raises(MCPVideoError) as exc:
        qa_subtitle_temporal(cues, eof_seconds=10.0, project_id=_PROJECT, target_id=_target_id(cues))
    assert exc.value.code == "invalid_subtitle_qa_input"


@pytest.mark.parametrize(
    "kwargs",
    [{"reading_speed_cps_threshold": float("nan")}, {"gap_seconds_threshold": -1.0}],
)
def test_qa_rejects_invalid_temporal_thresholds(kwargs):
    from kinocut.aivideo.subtitle_qa import SubtitleCue, qa_subtitle_temporal

    cues = (SubtitleCue(index=0, start=0.0, end=1.0, text="ok"),)
    with pytest.raises(MCPVideoError) as exc:
        qa_subtitle_temporal(cues, eof_seconds=10.0, project_id=_PROJECT, **kwargs)
    assert exc.value.code == "invalid_subtitle_qa_input"


@pytest.mark.parametrize(
    ("field", "value"),
    [("display_width", 0), ("title_safe_margin_pct", float("nan")), ("max_lines", 0)],
)
def test_qa_rejects_invalid_safe_area_profile(field, value):
    from dataclasses import replace

    from kinocut.aivideo.subtitle_qa import (
        PLATFORM_PROFILES,
        SubtitleCue,
        qa_subtitle_safe_area,
    )

    profile = replace(PLATFORM_PROFILES["horizontal"], **{field: value})
    cues = (SubtitleCue(index=0, start=0.0, end=1.0, text="ok"),)
    with pytest.raises(MCPVideoError) as exc:
        qa_subtitle_safe_area(cues, profile=profile, project_id=_PROJECT)
    assert exc.value.code == "invalid_subtitle_qa_input"


@pytest.mark.parametrize(
    "overlay",
    [
        {"x": "bad", "y": 0.0, "width": 0.1, "height": 0.1},
        {"x": 0.95, "y": 0.0, "width": 0.1, "height": 0.1},
        {"x": 0.0, "y": 0.0, "width": 0.0, "height": 0.1},
    ],
)
def test_qa_rejects_malformed_overlay_geometry(overlay):
    from kinocut.aivideo.subtitle_qa import PLATFORM_PROFILES, SubtitleCue, qa_subtitle_safe_area

    cues = (SubtitleCue(index=0, start=0.0, end=1.0, text="ok"),)
    with pytest.raises(MCPVideoError) as exc:
        qa_subtitle_safe_area(
            cues,
            profile=PLATFORM_PROFILES["horizontal"],
            project_id=_PROJECT,
            overlay_regions=(overlay,),
        )
    assert exc.value.code == "invalid_subtitle_qa_input"


# --------------------------------------------------------------------------- #
# End-to-end with real media (FFmpeg required)
# --------------------------------------------------------------------------- #


def _make_video(path, width, height, seconds=3):
    subprocess.run(
        [
            _FFMPEG,
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"testsrc=size={width}x{height}:duration={seconds}:rate=15",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "28",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        capture_output=True,
        timeout=60,
    )
    if not Path(path).is_file():
        pytest.skip("could not generate fixture video")
    return str(path)


@requires_ffmpeg
@pytest.mark.parametrize(
    ("platform", "dims"),
    [("vertical", (216, 384)), ("horizontal", (384, 216)), ("square", (256, 256))],
)
def test_qa_end_to_end_subtitle_qa_with_real_media(tmp_path, platform, dims):
    from kinocut.aivideo.subtitle_qa import subtitle_qa

    width, height = dims
    media = _make_video(tmp_path / f"{platform}.mp4", width, height)
    srt = _write_srt(
        tmp_path / "cues.srt",
        [
            (0.0, 2.0, "First cue here."),
            (1.5, 3.0, "Overlapping second cue with a very long text " + "X" * 80),
        ],
    )
    report = subtitle_qa(
        media,
        srt,
        project_id=_PROJECT,
        profile=platform,
    )
    assert report.cue_count == 2
    assert report.eof_seconds > 0
    codes = {f.defect_code for f in report.findings}
    # The overlapping cues guarantee at least a timing finding.
    assert DefectCode.SUBTITLE_TIMING in codes


@requires_ffmpeg
def test_qa_end_to_end_clean_subtitles_no_findings(tmp_path):
    from kinocut.aivideo.subtitle_qa import subtitle_qa

    media = _make_video(tmp_path / "clean.mp4", 384, 216, seconds=5)
    srt = _write_srt(
        tmp_path / "clean.srt",
        [(0.0, 2.0, "Short cue."), (2.5, 4.0, "Second cue.")],
    )
    report = subtitle_qa(media, srt, project_id=_PROJECT, profile="horizontal")
    assert report.findings == ()


@requires_ffmpeg
def test_qa_end_to_end_eof_overflow(tmp_path):
    from kinocut.aivideo.subtitle_qa import subtitle_qa

    media = _make_video(tmp_path / "short.mp4", 216, 384, seconds=2)
    srt = _write_srt(tmp_path / "overflow.srt", [(0.0, 1.0, "ok"), (1.5, 5.0, "past end")])
    report = subtitle_qa(media, srt, project_id=_PROJECT, profile="vertical")
    eof_findings = [f for f in report.findings if f.detector.endswith(":eof_overflow")]
    assert len(eof_findings) >= 1


# --------------------------------------------------------------------------- #
# All findings are valid DefectFinding records
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# Shared-defaults divergence (AGENTS.md Rule 12)
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# Platform profiles — divergence from shared validation data (Rule 13)
# --------------------------------------------------------------------------- #
