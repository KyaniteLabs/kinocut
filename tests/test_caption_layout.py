"""The caption layout is one model for the burn renderer and the safe-area QA.

At kinocut ``ce7abd5d`` the QA estimator modelled a 64 px cue anchored at 90 % of the frame
while the burn drew a 22 px strip 10 px above the bottom edge: all seven cues of a whisper
track rendered 140 px below the vertical safe edge and the short cue still passed. These tests
pin the shared layout (``kinocut.subtitle_layout``): the estimator's box is the renderer's
plan, and the ink libass renders lands inside the safe box and inside that plan.
"""

from __future__ import annotations

import shutil
import string
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from kinocut import subtitle_layout
from kinocut.aivideo.subtitle_qa import (
    PLATFORM_PROFILES,
    SubtitleCue,
    _estimate_subtitle_box,
    qa_subtitle_safe_area,
)
from kinocut.errors import MCPVideoError
from kinocut.ffmpeg_helpers import _run_ffmpeg, _run_ffmpeg_bytes
from kinocut.subtitle_layout import (
    advance_em,
    ass_timestamp,
    caption_script,
    caption_style,
    measure_caption_ink,
    plan_caption_layout,
    plan_caption_track,
    safe_bounds,
)
from kinocut.subtitles_common import filter_safe_ass_workdir

_PROJECT = "proj-subtitle-qa"
needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="requires FFmpeg")
VERTICAL = PLATFORM_PROFILES["vertical"]
SAFE = safe_bounds(VERTICAL)  # (86, 154, 994, 1766) on a 1080x1920 frame
Box = tuple[int, int, int, int]

# Whisper-shaped cues plus the width and line-count edges of the vertical profile.
NATURAL_CUES = [
    "This is a test.",
    "No sense.",
    "Welcome to the vertical video pipeline test.",
    "Welcome to the Kayaite Lab's dog food test for the vertical video pipeline.",
    "This clip is at least 30 seconds long so that the caption stage has real work to do.",
    "We are checking that the repurpose command produces a full frame vertical instead of a padded band.",
    "Supercalifragilisticexpialidocious antidisestablishmentarianism pneumonoultramicroscopicsilicovolcanoconiosis",
    "Brackets {and} a back\\slash, a line\nbreak, a tab\there",
    "こんにちは世界 これはテストです",
]
EDGE_CUES = ["n" * 28, "n" * 29]  # the widest one-word line at the profile size, then one glyph past it


def _cues(texts: Sequence[str], step: float = 0.25) -> tuple[SubtitleCue, ...]:
    return tuple(
        SubtitleCue(index=i, start=round(i * step + 0.02, 3), end=round((i + 1) * step - 0.02, 3), text=text)
        for i, text in enumerate(texts)
    )


def _srt_time(seconds: float) -> str:
    ms = round(seconds * 1000)
    return f"{ms // 3600000:02d}:{ms % 3600000 // 60000:02d}:{ms % 60000 // 1000:02d},{ms % 1000:03d}"


def _write_srt(path: Path, cues: Sequence[SubtitleCue]) -> str:
    path.write_text(
        "".join(f"{i + 1}\n{_srt_time(c.start)} --> {_srt_time(c.end)}\n{c.text}\n\n" for i, c in enumerate(cues)),
        encoding="utf-8",
    )
    return str(path)


def _bright_ink(frame: bytes, width: int, height: int, floor: int = 24) -> Box | None:
    """Independent oracle: box of pixels brighter than ``floor`` in a gray frame of a black reel."""
    top = None
    bottom = left = right = 0
    for y in range(height):
        row = frame[y * width : (y + 1) * width]
        first = next((x for x in range(width) if row[x] > floor), None)
        if first is None:
            continue
        last = max(x for x in range(width) if row[x] > floor)
        if top is None:
            top, left = y, first
        bottom, right = y + 1, max(right, last + 1)
        left = min(left, first)
    return None if top is None else (left, top, right - left, bottom - top)


def _frame(video: str, seconds: float) -> bytes:
    return _run_ffmpeg_bytes(
        [
            "-v",
            "error",
            "-ss",
            f"{seconds:.3f}",
            "-i",
            video,
            "-frames:v",
            "1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "gray",
            "pipe:1",
        ]
    )


def _inside(box: Box, bounds: tuple[int, int, int, int]) -> bool:
    left, top, right, bottom = bounds
    return left <= box[0] and top <= box[1] and box[0] + box[2] <= right and box[1] + box[3] <= bottom


def _same_box(actual: Box | None, expected: Box, tolerance: int = 2) -> bool:
    return actual is not None and all(abs(a - b) <= tolerance for a, b in zip(actual, expected, strict=True))


def _measurement(finding, name: str) -> float:
    return next(m.value for m in finding.measurements if m.name == name)


# --------------------------------------------------------------------------- #
# The model: metrics, wrap, font size, anchor
# --------------------------------------------------------------------------- #


def test_arial_table_covers_printable_ascii_and_nothing_else() -> None:
    table = subtitle_layout._ARIAL_ADVANCE_PER_MILLE
    assert set(table) == set(string.printable[:95])
    assert all(100 <= width <= 1100 for width in table.values())


def test_ass_timestamp_keeps_the_overlay_writer_s_format() -> None:
    assert ass_timestamp(0.0) == "0:00:00.00"
    assert ass_timestamp(3661.987) == "1:01:01.99"
    assert ass_timestamp(-3.0) == "0:00:00.00"


def test_wrap_keeps_the_profile_line_length_while_the_cue_fits_its_line_budget() -> None:
    plan = plan_caption_layout("Welcome to the vertical video pipeline test.", profile=VERTICAL)
    assert plan.lines == ("Welcome to the vertical", "video pipeline test.")
    assert plan.font_size == VERTICAL.subtitle_font_size_px and not plan.overflows


def test_wrap_falls_back_to_the_safe_width_and_then_steps_the_font_down() -> None:
    # 99 characters: more than three 28-character lines, so the cue wraps to the safe width alone.
    long = plan_caption_layout(NATURAL_CUES[5], profile=VERTICAL)
    assert len(long.lines) == VERTICAL.max_lines and not long.overflows
    assert any(len(line) > VERTICAL.max_chars_per_line for line in long.lines)
    assert long.font_size < VERTICAL.subtitle_font_size_px
    # The widest one-word line at the profile size fits; one glyph past it needs a smaller font.
    assert plan_caption_layout(EDGE_CUES[0], profile=VERTICAL).font_size == VERTICAL.subtitle_font_size_px
    wider = plan_caption_layout(EDGE_CUES[1], profile=VERTICAL)
    assert wider.font_size < VERTICAL.subtitle_font_size_px and not wider.overflows
    assert (long.font_size, wider.font_size) == (60, 60)


def test_a_cue_no_allowed_size_fits_is_returned_at_the_floor_and_flagged() -> None:
    floor = round(VERTICAL.subtitle_font_size_px * subtitle_layout.DEFAULT_CAPTION_MIN_FONT_SCALE)
    for text in ("W" * 44, "A" * 200, "word " * 80):
        plan = plan_caption_layout(text, profile=VERTICAL)
        assert plan.overflows and plan.font_size == floor
        assert plan.x >= 0 and plan.y >= 0 and plan.width > 0 and plan.height > 0
        assert plan.x + plan.width <= VERTICAL.display_width and plan.y + plan.height <= VERTICAL.display_height


def test_every_profile_style_holds_its_stroke_inside_the_safe_box() -> None:
    for profile in PLATFORM_PROFILES.values():
        left, _top, right, bottom = safe_bounds(profile)
        for font_size in range(round(profile.subtitle_font_size_px / 2), profile.subtitle_font_size_px + 1):
            style = caption_style(profile, font_size)
            stroke = style.outline + style.shadow
            assert style.margin_l >= left + stroke and style.margin_r >= profile.display_width - right + stroke
            assert profile.display_height - style.margin_v + stroke <= bottom


def test_anchor_and_line_height_come_from_the_profile() -> None:
    centered = plan_caption_layout("Hi", profile=VERTICAL)
    assert centered.y + centered.height == round(VERTICAL.subtitle_anchor_y_pct * VERTICAL.display_height)
    assert centered.x + centered.width // 2 == round(VERTICAL.subtitle_anchor_x_pct * VERTICAL.display_width)
    raised = plan_caption_layout("Hi", profile=replace(VERTICAL, subtitle_anchor_y_pct=0.5))
    assert raised.y + raised.height == 960


def test_caption_text_is_normalized_and_escaped() -> None:
    plan = plan_caption_layout("a  line\nbreak, a\ttab \x00 and {braces} and \\slash", profile=VERTICAL)
    assert plan.text == "a line break, a tab and {braces} and \\slash"
    script = caption_script(_cues([plan.text]), (plan,), profile=VERTICAL)
    dialogue = next(line for line in script.splitlines() if line.startswith("Dialogue:"))
    # braces are escaped, a backslash is drawn as itself, and the planned break is an explicit \N
    assert dialogue.endswith("a line break, a tab and\\N\\{braces\\} and \\slash")


def test_caption_script_is_one_event_per_cue_in_the_profile_resolution() -> None:
    cues = _cues(["This is a test.", EDGE_CUES[1], "W" * 44])
    plans = plan_caption_track(cues, profile=VERTICAL)
    script = caption_script(cues, plans, profile=VERTICAL)
    lines = script.splitlines()
    assert "PlayResX: 1080" in lines and "PlayResY: 1920" in lines and "WrapStyle: 0" in lines
    sizes = sorted({plan.font_size for plan in plans}, reverse=True)
    styles = [line for line in lines if line.startswith("Style: KC")]
    assert [line.split(",")[2] for line in styles] == [str(size) for size in sizes]
    events = [line for line in lines if line.startswith("Dialogue:")]
    assert len(events) == len(cues) == subtitle_layout.count_ass_events(script)
    assert events[0].endswith(f",KC{sizes[0]},,0,0,0,,This is a test.")
    assert events[1].endswith(",,0,0,0,," + EDGE_CUES[1])  # a one-word cue carries no line break


def test_caption_script_supports_off_center_anchor_and_rejects_invalid_anchor_or_timing() -> None:
    off_center = replace(VERTICAL, subtitle_anchor_x_pct=0.3)
    cues = _cues(["Hi"])
    off_script = caption_script(cues, plan_caption_track(cues, profile=off_center), profile=off_center)
    assert "\\pos(324," in off_script

    out_of_bounds = replace(VERTICAL, subtitle_anchor_x_pct=1.2)
    with pytest.raises(MCPVideoError) as refused:
        caption_script(cues, plan_caption_track(cues, profile=out_of_bounds), profile=out_of_bounds)
    assert refused.value.code == "caption_anchor_unsupported"
    for start, end in ((1.0, 1.0), (2.0, 1.0), (float("nan"), 1.0)):
        bad = (SubtitleCue(index=0, start=start, end=end, text="Hi"),)
        with pytest.raises(MCPVideoError) as invalid:
            caption_script(bad, plan_caption_track(bad, profile=VERTICAL), profile=VERTICAL)
        assert invalid.value.code == "invalid_subtitle_qa_input"


# --------------------------------------------------------------------------- #
# The estimator reports the renderer's plan; measured ink overrides it
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("text", ["", "Hi", *NATURAL_CUES, *EDGE_CUES, "W" * 44])
def test_the_estimator_box_is_the_renderers_plan(text: str) -> None:
    plan = plan_caption_layout(text, profile=VERTICAL)
    box = _estimate_subtitle_box(text, VERTICAL)
    assert (box.x, box.y, box.width, box.height) == (plan.x, plan.y, plan.width, plan.height)
    assert box.fits is (not plan.overflows)


def test_measured_ink_decides_the_verdict_not_the_estimate() -> None:
    cues = _cues(["A" * 200, "Hi"])  # the estimate would refuse the first cue and pass the second
    inside, outside = (400, 1600, 200, 80), (10, 1800, 200, 80)
    run = lambda boxes: qa_subtitle_safe_area(cues, profile=VERTICAL, project_id=_PROJECT, boxes=boxes)  # noqa: E731

    assert run([inside, inside]) == ()
    findings, unfit = run([inside, outside]), run([inside, None])
    assert [(f.detector.rsplit(":", 1)[-1], _measurement(f, "cue_index")) for f in findings] == [("safe_area", 1)]
    assert [(f.detector.rsplit(":", 1)[-1], _measurement(f, "cue_index")) for f in unfit] == [("safe_area", 1)]
    assert _measurement(findings[0], "layout_fits") == 1.0 and _measurement(findings[0], "overflow_bottom_px") > 0
    assert _measurement(unfit[0], "layout_fits") == 0.0 and _measurement(unfit[0], "subtitle_box_width_px") == 0


@pytest.mark.parametrize(
    "boxes", [[(1, 2, 3)], [(1, 2, 3, 4, 5)], [(-1, 2, 3, 4)], [(1.0, 2, 3, 4)], [(True, 2, 3, 4)]]
)
def test_malformed_ink_boxes_are_rejected(boxes: list[Sequence[int]]) -> None:
    with pytest.raises(MCPVideoError) as invalid:
        qa_subtitle_safe_area(_cues(["Hi"]), profile=VERTICAL, project_id=_PROJECT, boxes=boxes)
    assert invalid.value.code == "invalid_subtitle_qa_input"
    with pytest.raises(MCPVideoError) as mismatch:
        qa_subtitle_safe_area(_cues(["Hi"]), profile=VERTICAL, project_id=_PROJECT, boxes=[(0, 0, 1, 1)] * 2)
    assert mismatch.value.code == "invalid_subtitle_qa_input"


# --------------------------------------------------------------------------- #
# What libass really draws
# --------------------------------------------------------------------------- #


def _probe(texts: Sequence[str], font_size: int = 64) -> list[Box | None]:
    """Ink of each text drawn alone and unwrapped at ``font_size`` on the renderer's gray field."""
    header = (
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\nWrapStyle: 2\nScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
        "MarginL, MarginR, MarginV, Encoding\n"
        f"Style: C,Arial,{font_size},&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,2,0,0,0,1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    script = header + "".join(f"Dialogue: 0,0:00:00.00,0:00:10.00,C,,0,0,0,,{text}\n" for text in texts)
    with TemporaryDirectory(prefix="kc_test_probe_") as work:
        return list(measure_caption_ink(script, width=1080, height=1920, workdir=filter_safe_ass_workdir(work)))


@pytest.fixture(scope="module")
def arial_metric_renderer() -> None:
    """Skip when libass does not resolve Arial to a metric-compatible font (Arial, Liberation Sans)."""
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        pytest.skip("requires FFmpeg")
    box = _probe(["n" * 10])[0]
    # Arial: 10 x 0.556 em x 57.29 px = 318.6 px of advance, about 310 px of ink.
    if box is None or not 300 <= box[2] <= 320:
        pytest.skip("libass does not resolve Arial to an Arial-metric font on this host")


@needs_ffmpeg
def test_every_arial_advance_matches_the_rendered_font(arial_metric_renderer) -> None:
    glyphs = [chr(code) for code in range(0x20, 0x7F)]
    em_px = 64 / subtitle_layout._ARIAL_LINE_EM
    n = advance_em("n") * em_px
    boxes = _probe(["n n n n n n n" if glyph == " " else glyph * 12 for glyph in glyphs])
    for glyph, box in zip(glyphs, boxes, strict=True):
        assert box is not None, repr(glyph)
        drawn = (box[2] - 7 * n) / 6 if glyph == " " else box[2] / 12
        assert abs(drawn - advance_em(glyph) * em_px) < 4.0, repr(glyph)  # the end glyphs' side bearings


@needs_ffmpeg
def test_every_dialogue_event_yields_exactly_one_measured_box(tmp_path: Path) -> None:
    cues = _cues(["This is a test.", EDGE_CUES[1], "W" * 44])
    script = caption_script(cues, plan_caption_track(cues, profile=VERTICAL), profile=VERTICAL)
    ink = measure_caption_ink(script, width=1080, height=1920, workdir=str(tmp_path))
    assert len(ink) == 3 and all(box is not None for box in ink)
    assert _inside(ink[0], SAFE) and _inside(ink[1], SAFE) and not _inside(ink[2], SAFE)
    with pytest.raises(MCPVideoError) as refused:
        measure_caption_ink("[Script Info]\nScriptType: v4.00+\n", width=1080, height=1920, workdir=str(tmp_path))
    assert refused.value.code == "subtitle_no_cues"


@pytest.fixture(scope="module")
def vertical_reel(tmp_path_factory) -> dict[str, object]:
    """Every matrix cue burned through the production path onto a black 1080x1920 reel."""
    from kinocut.engine_subtitles import burn_subtitles

    root = tmp_path_factory.mktemp("caption-layout")
    clip, burned = root / "reel.mp4", root / "burned.mp4"
    cues = _cues([*NATURAL_CUES, *EDGE_CUES])
    srt = _write_srt(root / "cues.srt", cues)
    _run_ffmpeg(
        [
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=c=black:s=1080x1920:r=25:d={len(cues) * 0.25 + 0.4:.2f}",
            str(clip),
        ]
    )
    _, summary = burn_subtitles(str(clip), srt, output_path=str(burned), caption_profile="vertical")
    frames = [_bright_ink(_frame(str(burned), (cue.start + cue.end) / 2), 1080, 1920) for cue in cues]
    return {
        "clip": str(clip),
        "srt": srt,
        "cues": cues,
        "plans": plan_caption_track(cues, profile=VERTICAL),
        "frames": frames,
        "summary": summary,
    }


@needs_ffmpeg
def test_the_layout_is_opt_in_a_profile_only_burn_keeps_the_legacy_strip_and_is_judged_from_its_own_ink(
    tmp_path, vertical_reel
):
    """``qa_profile`` alone is the Shorts path: legacy style and placement, nothing moved.

    Since card t_5b03b397 the verdict is read from the ink that burn drew, so the strip it keeps
    below the safe edge is reported instead of passed.
    """
    from kinocut.engine_subtitles import burn_subtitles

    out = str(tmp_path / "legacy.mp4")
    _, summary = burn_subtitles(vertical_reel["clip"], vertical_reel["srt"], output_path=out, qa_profile="vertical")
    assert summary["profile"] == "vertical" and summary["geometry"] == "rendered"
    assert summary["passed"] is False and len(summary["cue_ink_px"]) == summary["cue_count"]
    assert summary["safe_area_violations"] == summary["findings"]["safe_area"] == summary["cue_count"]
    frame = _bright_ink(_frame(out, 0.125), 1080, 1920)
    assert frame is not None and frame[1] > SAFE[3]  # the 22 px strip below the safe edge, as before
    assert all(ink is not None and ink[1] + ink[3] > SAFE[3] for ink in summary["cue_ink_px"])
    with pytest.raises(MCPVideoError) as refused:
        burn_subtitles(
            vertical_reel["clip"],
            vertical_reel["srt"],
            output_path=str(tmp_path / "conflict.mp4"),
            style="FontSize=40",
            caption_profile="vertical",
        )
    assert refused.value.code == "invalid_parameter"


@needs_ffmpeg
def test_natural_cues_render_inside_the_safe_box_whatever_the_font(vertical_reel) -> None:
    for cue, plan, frame in zip(vertical_reel["cues"], vertical_reel["plans"], vertical_reel["frames"], strict=True):
        if cue.text not in NATURAL_CUES:
            continue
        assert not plan.overflows and frame is not None, cue.text
        assert _inside(frame, SAFE), (cue.text, frame)


@needs_ffmpeg
def test_rendered_ink_is_inside_the_plan_and_has_the_planned_lines(vertical_reel, arial_metric_renderer) -> None:
    cues, plans, frames, summary = (vertical_reel[name] for name in ("cues", "plans", "frames", "summary"))
    assert summary["geometry"] == "rendered" and summary["safe_area_px"] == list(SAFE)
    for index, (cue, plan, frame) in enumerate(zip(cues, plans, frames, strict=True)):
        measured = summary["cue_ink_px"][index]
        if plan.overflows:
            assert measured is None and frame is not None and not _inside(frame, SAFE), cue.text
            continue
        assert measured is not None and _inside(measured, SAFE), cue.text
        # The probe sees the black stroke over gray; the black reel shows the white ink alone.
        style = caption_style(VERTICAL, plan.font_size)
        assert _same_box(
            frame,
            (
                measured[0] + style.outline,
                measured[1] + style.outline,
                measured[2] - 2 * style.outline - style.shadow,
                measured[3] - 2 * style.outline - style.shadow,
            ),
        ), cue.text
        # The plan is an envelope of the ink, and its line count is the one libass drew.
        assert plan.x <= measured[0] and plan.y <= measured[1], cue.text
        assert measured[0] + measured[2] <= plan.x + plan.width, cue.text
        assert measured[1] + measured[3] <= plan.y + plan.height, cue.text
        assert (len(plan.lines) - 1) * plan.font_size < measured[3] <= len(plan.lines) * plan.font_size + 8, cue.text


@needs_ffmpeg
def test_the_production_safe_area_verdict_is_read_from_measured_ink(vertical_reel) -> None:
    """No safe-area finding for ink that is inside the box; the reel's 0.2 s cues are simply too fast to read."""
    summary = vertical_reel["summary"]
    assert summary["geometry"] == "rendered" and len(summary["cue_ink_px"]) == summary["cue_count"] == len(
        NATURAL_CUES
    ) + len(EDGE_CUES)
    assert summary["safe_area_violations"] == 0
    assert summary["findings"] == {"reading_speed": len(NATURAL_CUES) + len(EDGE_CUES)}
