"""Every caption verdict describes the pixels its own burn drew (card t_5b03b397).

On master ``5074aaf7`` a judged legacy burn reported ``passed`` with no safe-area finding while its
ink sat 76 to 144 px below the safe edge, on every path that was not the 9:16 ``repurpose`` burn:
the estimate modelled the shared layout, not the 22 px style the renderer used. These tests pin
the change. A burn that keeps its own style is judged from the ink libass drew for it; the 16:9 and
1:1 ``repurpose`` variants lay captions out for their safe area, with ``legacy_captions`` as the way
back; ``kino subtitles`` and ``video_shorts`` get an opt-in caption profile; and the default
placement does not move (``tests/test_shorts_single_pass.py`` still pins its ink rows).

The ``youtube`` preset carries no caption block, so at 16:9 nothing ships that burns captions
(Product's ruling 1 on the card). 16:9 is proven on the engine path, and a YouTube package is proven
to draw no caption and to report no caption verdict.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from kinocut import engine_repurpose
from kinocut.aivideo.subtitle_qa import PLATFORM_PROFILES, SubtitleCue
from kinocut.cli.parser import build_parser
from kinocut.engine_repurpose import repurpose
from kinocut.engine_subtitles import SubtitlesResult, burn_subtitles, subtitles
from kinocut.errors import MCPVideoError
from kinocut.ffmpeg_helpers import _run_ffmpeg
from kinocut.models import EditResult
from kinocut.product import shorts_flow
from kinocut.repurpose_captions import caption_layout
from kinocut.subtitle_layout import CaptionRenderSpec, platform_profile_for, resolve_caption_render_spec, safe_bounds
from kinocut.subtitles_common import BURN_STYLE_MARK, parse_force_style, recorded_burn_style
from tests.test_caption_layout import _bright_ink, _frame, _inside, _write_srt
from tests.test_cli import run_cli, run_cli_json

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="requires FFmpeg")

SAFE = {name: safe_bounds(profile) for name, profile in PLATFORM_PROFILES.items()}
# Three of the base-line cues of card t_5b03b397: a short one, the long one, a short one.
CUE_TEXTS = [
    "Hi.",
    "This caption is long enough to wrap onto several lines once the layout is safe-area aware.",
    "Last cue.",
]
# Every cue keeps a readable pace and ends before a 14 s clip's end card appears (its last 2.5 s).
CUE_TIMES = [(0.5, 3.5), (4.0, 8.0), (8.5, 10.5)]
REEL_SECONDS = 14


def _cues_and_srt(path: Path) -> tuple[tuple[SubtitleCue, ...], str]:
    cues = tuple(
        SubtitleCue(index=index, start=start, end=end, text=text)
        for index, ((start, end), text) in enumerate(zip(CUE_TIMES, CUE_TEXTS, strict=True))
    )
    return cues, _write_srt(path, cues)


def _reel(path: Path, width: int, height: int, *, tone: bool = False) -> str:
    """A black clip: captions on it are the only bright ink, so a frame is its own oracle."""
    args = ["-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=black:s={width}x{height}:r=25:d={REEL_SECONDS}"]
    if tone:
        args += [
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={REEL_SECONDS}",
            "-af",
            "volume=-14dB",
            "-shortest",
        ]
    args += ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]
    if tone:
        args += ["-c:a", "aac"]
    _run_ffmpeg([*args, str(path)])
    return str(path)


def _ink(video: str, at: float, width: int, height: int, *, from_row: int = 0) -> tuple[int, int, int, int] | None:
    """Bright ink of the gray frame at ``at``, ignoring the rows above ``from_row``."""
    frame = _frame(video, at)
    if from_row:
        frame = frame[from_row * width :]
        height -= from_row
    box = _bright_ink(frame, width, height)
    return None if box is None else (box[0], box[1] + from_row, box[2], box[3])


#: The probe counts the stroke as ink and the black reel shows the white fill alone: 3 px for the 22 px
#: legacy style, up to 8 px for the laid-out styles, whose stroke grows with the font.
LEGACY_SLACK, LAID_OUT_SLACK = 4, 8


def _brackets(box: list[int], ink: tuple[int, int, int, int], slack: int = LEGACY_SLACK) -> bool:
    """The QA box holds the ink a viewer sees and exceeds it by less than the stroke."""
    left, top, right, bottom = ink[0], ink[1], ink[0] + ink[2], ink[1] + ink[3]
    return (
        box[0] <= left
        and left <= right <= box[0] + box[2]
        and box[1] <= top
        and top <= bottom <= box[1] + box[3]
        and left - box[0] <= slack
        and top - box[1] <= slack
        and box[0] + box[2] - right <= slack
        and box[1] + box[3] - bottom <= slack
    )


def _midpoints() -> list[float]:
    return [(start + end) / 2 for start, end in CUE_TIMES]


# --------------------------------------------------------------------------- #
# A legacy-styled burn is judged from the ink it drew
# --------------------------------------------------------------------------- #


@needs_ffmpeg
def test_a_judged_legacy_burn_reports_its_real_placements_as_overflows(tmp_path):
    """Criterion 4: the default style still draws its strip under the safe edge, and the verdict says so."""
    reel = _reel(tmp_path / "reel.mp4", 1080, 1920)
    cues, srt = _cues_and_srt(tmp_path / "cues.srt")
    out = str(tmp_path / "legacy.mp4")

    _, summary = burn_subtitles(reel, srt, output_path=out, qa_profile="vertical")

    assert summary["status"] == "failed" and summary["passed"] is False
    assert summary["profile"] == "vertical" and summary["geometry"] == "rendered"
    assert summary["cue_count"] == len(cues) and summary["findings"] == {"safe_area": len(cues)}
    assert summary["safe_area_violations"] == len(cues)
    # The regression test of criterion 4: the QA box of each legacy cue is held against the ink
    # measured on a frame of the real burned file. They agree to within the stroke, and both sit
    # below the safe edge, where every cue passed before this change.
    for cue, box, at in zip(cues, summary["cue_ink_px"], _midpoints(), strict=True):
        assert box is not None and box[1] + box[3] > SAFE["vertical"][3]
        ink = _ink(out, at, 1080, 1920)
        assert ink is not None and _brackets(box, ink), (cue.text, box, ink)
        assert ink[1] + ink[3] > SAFE["vertical"][3]


@needs_ffmpeg
def test_a_judged_burn_without_a_named_profile_is_judged_against_its_frames_own_profile(tmp_path):
    reel = _reel(tmp_path / "wide.mp4", 1920, 1080)
    _cues, srt = _cues_and_srt(tmp_path / "cues.srt")

    edit = subtitles(reel, srt, output_path=str(tmp_path / "checked.mp4"), check_captions=True)

    assert isinstance(edit, SubtitlesResult)
    verdict = edit.caption_qa
    assert verdict["profile"] == "horizontal" and verdict["geometry"] == "rendered"
    assert verdict["findings"] == {"safe_area": len(CUE_TEXTS)}
    for box in verdict["cue_ink_px"]:
        assert box[1] + box[3] > SAFE["horizontal"][3]
    assert edit.warnings == [f"Subtitle QA: failed (safe_area={len(CUE_TEXTS)})."]


@needs_ffmpeg
def test_a_style_that_lifts_legacy_captions_into_the_safe_area_passes_on_its_ink(tmp_path):
    reel = _reel(tmp_path / "reel.mp4", 1080, 1920)
    _cues, srt = _cues_and_srt(tmp_path / "cues.srt")
    out = str(tmp_path / "lifted.mp4")

    _, summary = burn_subtitles(reel, srt, output_path=out, style="FontSize=48,MarginV=260", check_captions=True)

    short = [box for box, text in zip(summary["cue_ink_px"], CUE_TEXTS, strict=True) if len(text) < 30]
    assert len(short) == 2 and all(_inside(box, SAFE["vertical"]) for box in short)
    # The long cue wraps to nearly the full 1080 px width, past both safe edges: only it overflows.
    assert summary["geometry"] == "rendered" and summary["findings"] == {"safe_area": 1}
    ink = _ink(out, _midpoints()[0], 1080, 1920)
    assert ink is not None and _brackets(short[0], ink)  # the style keeps the 2 px stroke
    assert _inside(ink, SAFE["vertical"])


# --------------------------------------------------------------------------- #
# kino subtitles: default untouched, opt-in caption profile
# --------------------------------------------------------------------------- #


@needs_ffmpeg
def test_subtitles_default_returns_no_verdict_and_the_opt_in_profile_carries_one(tmp_path):
    reel = _reel(tmp_path / "wide.mp4", 1920, 1080)
    cues, srt = _cues_and_srt(tmp_path / "cues.srt")

    plain = subtitles(reel, srt, output_path=str(tmp_path / "default.mp4"))
    laid_out = subtitles(reel, srt, output_path=str(tmp_path / "profile.mp4"), caption_profile="horizontal")

    assert type(plain) is EditResult and plain.warnings == [] and "caption_qa" not in plain.model_dump()
    assert isinstance(laid_out, SubtitlesResult) and laid_out.warnings == []
    verdict = laid_out.caption_qa
    assert verdict["status"] == "passed" and verdict["geometry"] == "rendered"
    assert verdict["profile"] == "horizontal" and verdict["cue_count"] == len(cues)
    for box, at in zip(verdict["cue_ink_px"], _midpoints(), strict=True):
        assert _inside(box, SAFE["horizontal"])
        ink = _ink(laid_out.output_path, at, 1920, 1080)
        assert ink is not None and _brackets(box, ink, LAID_OUT_SLACK)
        assert _inside(ink, SAFE["horizontal"])
    # The default burn still draws its strip 10 px above the bottom edge.
    legacy = _ink(plain.output_path, _midpoints()[0], 1920, 1080)
    assert legacy is not None and legacy[1] + legacy[3] >= 1050 and legacy[1] + legacy[3] <= 1075


def test_the_recorded_burn_style_is_validated_again_before_any_filter_is_built():
    style = "FontSize=48,MarginV=260"
    assert recorded_burn_style(f"[Script Info]\n{BURN_STYLE_MARK} {style}\n") == parse_force_style(style)
    assert recorded_burn_style("[Script Info]\nPlayResX: 384\n") is None
    with pytest.raises(MCPVideoError) as refused:
        recorded_burn_style(BURN_STYLE_MARK + " FontSize=48',drawbox=x=0:y=0:w=10:t=10\n")
    assert refused.value.code == "invalid_subtitle_style"


def test_cli_subtitles_offers_the_caption_profiles_and_repurpose_the_way_back():
    parser = build_parser()
    command = parser.parse_args(["subtitles", "in.mp4", "c.srt", "--caption-profile", "square"])
    assert command.caption_profile == "square"
    assert parser.parse_args(["subtitles", "in.mp4", "c.srt"]).caption_profile is None
    with pytest.raises(SystemExit):
        parser.parse_args(["subtitles", "in.mp4", "c.srt", "--caption-profile", "widescreen"])
    assert parser.parse_args(["repurpose", "in.mp4"]).legacy_captions is False
    assert parser.parse_args(["repurpose", "in.mp4", "--legacy-captions"]).legacy_captions is True


@needs_ffmpeg
def test_cli_subtitles_reports_the_verdict_of_an_opted_in_profile(tmp_path):
    reel = _reel(tmp_path / "wide.mp4", 1920, 1080)
    _cues, srt = _cues_and_srt(tmp_path / "cues.srt")

    opted = json.loads(
        run_cli_json("subtitles", reel, srt, "--caption-profile", "horizontal", "-o", str(tmp_path / "a.mp4")).stdout
    )
    default = json.loads(run_cli_json("subtitles", reel, srt, "-o", str(tmp_path / "b.mp4")).stdout)
    panel = run_cli("subtitles", reel, srt, "--caption-profile", "horizontal", "-o", str(tmp_path / "c.mp4"))

    assert opted["caption_qa"]["geometry"] == "rendered" and opted["caption_qa"]["passed"] is True
    assert "caption_qa" not in default
    assert "Caption QA: passed (rendered, horizontal, 3 cues)" in panel.stdout


# --------------------------------------------------------------------------- #
# video_shorts: default placement untouched, opt-in caption profile
# --------------------------------------------------------------------------- #


def test_shorts_style_options_carry_the_caption_profile():
    assert shorts_flow._style_options(None) == (None, "high", "pad", None)
    assert shorts_flow._style_options("FontSize=42") == ("FontSize=42", "high", "pad", None)
    assert shorts_flow._style_options({"fit_mode": "crop", "caption_profile": "vertical"}) == (
        None,
        "high",
        "crop",
        "vertical",
    )
    with pytest.raises(MCPVideoError) as refused:
        shorts_flow._style_options({"caption_profile": ["vertical"]})
    assert refused.value.code == "invalid_parameter"


@needs_ffmpeg
def test_shorts_opt_in_profile_lays_captions_inside_the_safe_area_and_judges_them_from_ink(tmp_path, sample_video):
    result = shorts_flow.video_shorts(
        sample_video,
        [(0, 1, "Hello safe area")],
        style={"caption_profile": "vertical"},
        output_path=str(tmp_path / "s.mp4"),
    )
    step = next(step for step in result["receipt"]["steps"] if step["stage"] == "captions")
    verdict = step["subtitle_qa"]

    assert verdict["status"] == "passed" and verdict["geometry"] == "rendered" and verdict["profile"] == "vertical"
    (box,) = verdict["cue_ink_px"]
    assert _inside(box, SAFE["vertical"])
    # Below the padded picture the frame is black, so the burned caption is the only bright ink.
    ink = _ink(result["output_path"], 0.5, 1080, 1920, from_row=1400)
    assert ink is not None and _brackets(box, ink, LAID_OUT_SLACK)
    assert _inside(ink, SAFE["vertical"])


@needs_ffmpeg
def test_shorts_default_verdict_reports_the_old_strip_and_the_strip_does_not_move(tmp_path, sample_video):
    result = shorts_flow.video_shorts(sample_video, [(0, 1, "Hi")], output_path=str(tmp_path / "s.mp4"))
    step = next(step for step in result["receipt"]["steps"] if step["stage"] == "captions")
    verdict = step["subtitle_qa"]

    assert verdict["status"] == "failed" and verdict["passed"] is False
    assert verdict["geometry"] == "rendered" and verdict["findings"] == {"safe_area": 1}
    (box,) = verdict["cue_ink_px"]
    assert box[1] + box[3] > SAFE["vertical"][3]
    ink = _ink(result["output_path"], 0.5, 1080, 1920, from_row=1400)
    assert ink is not None and _brackets(box, ink)
    assert ink[1] >= 1760 and ink[1] + ink[3] <= 1920  # the bottom 160 px, as tests/test_shorts_single_pass.py pins


# --------------------------------------------------------------------------- #
# repurpose: every aspect lays captions out for its safe area; legacy is the way back
# --------------------------------------------------------------------------- #


def test_the_caption_layout_follows_the_variant_aspect_and_the_way_back_skips_9x16():
    square = {"width": 1080, "height": 1080, "aspect_ratio": "1:1"}
    wide = {"width": 1920, "height": 1080, "aspect_ratio": "16:9"}
    tall = {"width": 1080, "height": 1920, "aspect_ratio": "9:16"}
    assert caption_layout(wide, legacy_captions=False) == ("horizontal", "safe-area")
    assert caption_layout(square, legacy_captions=False) == ("square", "safe-area")
    assert caption_layout(tall, legacy_captions=False) == ("vertical", "safe-area")
    assert caption_layout(wide, legacy_captions=True) == (None, "legacy")
    assert caption_layout(square, legacy_captions=True) == (None, "legacy")
    assert caption_layout(tall, legacy_captions=True) == ("vertical", "safe-area")  # the 9:16 path is untouched
    assert platform_profile_for(1080, 1080) == "square"
    assert platform_profile_for(1920, 1080) == "horizontal"
    assert platform_profile_for(540, 960) == "vertical"
    assert platform_profile_for(1440, 1080) is None


def test_a_variant_burns_through_its_aspects_layout_and_the_way_back_burns_the_old_style(monkeypatch, tmp_path):
    calls: list[dict] = []

    def burn(_source, _srt, *, output_path, **kwargs):
        calls.append(kwargs)
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_bytes(b"burned")
        return SimpleNamespace(output_path=output_path), {"status": "passed", "passed": True, "cue_count": 1}

    monkeypatch.setattr(engine_repurpose, "burn_subtitles", burn)
    video, captions = tmp_path / "02_normalized.mp4", tmp_path / "captions.srt"
    video.write_bytes(b"video")
    captions.write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n", encoding="utf-8")
    for aspect, width, height, expected in (("16:9", 1920, 1080, "horizontal"), ("1:1", 1080, 1080, "square")):
        variant = {"width": width, "height": height, "aspect_ratio": aspect, "hyperframes_blocks": ["captions-minimal"]}
        engine_repurpose._apply_variant_blocks(str(video), str(tmp_path / aspect), variant, captions_srt=str(captions))
        assert calls[-1] == {"check_captions": True, "caption_profile": expected}
        assert variant["captions"]["layout"] == "safe-area"
    variant = {"width": 1920, "height": 1080, "aspect_ratio": "16:9", "hyperframes_blocks": ["captions-minimal"]}
    engine_repurpose._apply_variant_blocks(
        str(video), str(tmp_path / "legacy"), variant, captions_srt=str(captions), legacy_captions=True
    )
    assert calls[-1] == {"check_captions": True, "caption_profile": None}
    assert variant["captions"]["layout"] == "legacy"


def _variant(layout: str, findings: dict, *, status: str = "failed", passed: bool = False) -> dict:
    return {
        "platform": "youtube",
        "captions": {
            "rendered": True,
            "layout": layout,
            "qa": {"status": status, "passed": passed, "cue_count": 3, "findings": findings},
        },
    }


def test_the_caption_gate_refuses_everything_but_the_placement_of_legacy_captions():
    # The old placement is what the caller asked for, so where those captions sit is not a refusal.
    engine_repurpose._assert_caption_qa(_variant("legacy", {"safe_area": 3}))
    with pytest.raises(MCPVideoError) as placement:
        engine_repurpose._assert_caption_qa(_variant("safe-area", {"safe_area": 3}))
    assert placement.value.code == "caption_qa_failed" and "safe_area=3" in str(placement.value)
    # A legacy package is still refused for its timing, and only the timing is named.
    with pytest.raises(MCPVideoError) as timing:
        engine_repurpose._assert_caption_qa(_variant("legacy", {"safe_area": 3, "reading_speed": 1}))
    assert "reading_speed=1" in str(timing.value) and "safe_area" not in str(timing.value)
    with pytest.raises(MCPVideoError) as unreadable:
        engine_repurpose._assert_caption_qa(_variant("legacy", {}, status="unavailable", passed=False))
    assert "unavailable" in str(unreadable.value)
    # A verdict that contradicts itself is never a pass.
    with pytest.raises(MCPVideoError):
        engine_repurpose._assert_caption_qa(_variant("legacy", {"safe_area": 1}, passed=True))
    with pytest.raises(MCPVideoError):
        engine_repurpose._assert_caption_qa(_variant("legacy", {"safe_area": 1}, status="passed", passed=False))


@pytest.fixture(scope="module")
def repurpose_reel(tmp_path_factory) -> tuple[str, str]:
    """A black 16:9 clip with tone audio and three cues, all before the end card."""
    root = tmp_path_factory.mktemp("caption-parity-reel")
    return _reel(root / "reel.mp4", 1920, 1080, tone=True), _cues_and_srt(root / "cues.srt")[1]


@needs_ffmpeg
def test_repurpose_lays_out_square_captions_and_judges_them_from_ink(tmp_path, repurpose_reel):
    reel, srt = repurpose_reel
    package = tmp_path / "package"

    result = repurpose(
        reel, output_dir=str(package), platforms=["instagram-post"], captions_srt=srt, include_release_checkpoint=False
    )

    captions = result["variants"][0]["captions"]
    assert captions["layout"] == "safe-area"
    verdict = captions["qa"]
    assert verdict["status"] == "passed" and verdict["geometry"] == "rendered" and verdict["profile"] == "square"
    assert verdict["safe_area_px"] == list(SAFE["square"])
    output = result["variants"][0]["output_path"]
    assert Path(output).is_file()
    for index, (box, at) in enumerate(zip(verdict["cue_ink_px"], _midpoints(), strict=True)):
        assert _inside(box, SAFE["square"]), (index, box)
        ink = _ink(output, at, 1080, 1080)
        assert ink is not None and _brackets(box, ink, LAID_OUT_SLACK) and _inside(ink, SAFE["square"]), (
            index,
            box,
            ink,
        )
    stored = json.loads((package / "repurpose_manifest.json").read_text(encoding="utf-8"))
    assert stored["variants"][0]["captions"]["layout"] == "safe-area"


@needs_ffmpeg
def test_legacy_captions_restore_the_old_placement_and_the_package_is_still_rendered(tmp_path, repurpose_reel):
    reel, srt = repurpose_reel

    result = repurpose(
        reel,
        output_dir=str(tmp_path / "package"),
        platforms=["instagram-post"],
        captions_srt=srt,
        include_release_checkpoint=False,
        legacy_captions=True,
    )

    captions = result["variants"][0]["captions"]
    assert captions["layout"] == "legacy"
    verdict = captions["qa"]
    assert verdict["status"] == "failed" and verdict["passed"] is False and verdict["geometry"] == "rendered"
    assert verdict["export_blocking"] is False
    assert verdict["policy_exception"] == "legacy_caption_placement"
    assert verdict["findings"] == {"safe_area": len(CUE_TEXTS)}
    output = result["variants"][0]["output_path"]
    assert Path(output).is_file()  # not refused for where the old captions sit
    for box, at in zip(verdict["cue_ink_px"], _midpoints(), strict=True):
        assert box[1] + box[3] > SAFE["square"][3]
        ink = _ink(output, at, 1080, 1080, from_row=940)
        assert ink is not None and _brackets(box, ink), (box, ink)
    stored = json.loads((tmp_path / "package" / "repurpose_manifest.json").read_text(encoding="utf-8"))
    assert stored["variants"][0]["captions"]["layout"] == "legacy"


# --------------------------------------------------------------------------- #
# repurpose at 16:9: Product's ruling 1 (card comment 21187) replaces the 16:9 run by two checks
# --------------------------------------------------------------------------- #

#: The horizontal safe box as Product states it in ruling 1a, in display pixels of a 1920x1080 frame.
HORIZONTAL_SAFE = (192, 108, 1728, 972)


@needs_ffmpeg
def test_the_16x9_engine_path_lays_captions_inside_the_horizontal_safe_box_and_judges_them_from_ink(tmp_path):
    """Ruling 1a: the real 1920x1080 burn, with no stand-in for it.

    The base line is this burn in its legacy style (card comment 21063): no cue inside the safe box
    and up to 98 px past its bottom edge, reported ``passed`` from an estimate.
    """
    reel = _reel(tmp_path / "wide.mp4", 1920, 1080)
    cues, srt = _cues_and_srt(tmp_path / "cues.srt")
    out = str(tmp_path / "wide-captioned.mp4")

    edit, verdict = burn_subtitles(reel, srt, output_path=out, check_captions=True, caption_profile="horizontal")

    assert edit.output_path == out and Path(out).is_file()
    assert verdict["status"] == "passed" and verdict["passed"] is True
    assert verdict["profile"] == "horizontal" and verdict["geometry"] == "rendered"
    assert verdict["cue_count"] == len(cues) and verdict["findings"] == {}
    assert SAFE["horizontal"] == HORIZONTAL_SAFE and verdict["safe_area_px"] == list(HORIZONTAL_SAFE)
    for box, at in zip(verdict["cue_ink_px"], _midpoints(), strict=True):
        assert _inside(box, HORIZONTAL_SAFE), box
        ink = _ink(out, at, 1920, 1080)
        assert ink is not None and _brackets(box, ink, LAID_OUT_SLACK), (box, ink)
        assert _inside(ink, HORIZONTAL_SAFE), ink


@needs_ffmpeg
def test_the_16x9_youtube_package_burns_no_captions_and_reports_no_verdict(tmp_path):
    """Ruling 1b: the ``youtube`` preset carries no caption block, so a caption track handed to it
    draws nothing and gets no verdict. ``passed`` from an estimate was the defect; none is right."""
    reel = _reel(tmp_path / "wide.mp4", 1920, 1080, tone=True)
    _cues, srt = _cues_and_srt(tmp_path / "cues.srt")
    handed_dir, control_dir = tmp_path / "handed", tmp_path / "control"

    def package(output: Path, **kwargs) -> dict:
        return repurpose(
            reel, output_dir=str(output), platforms=["youtube"], include_release_checkpoint=False, **kwargs
        )

    (handed,) = package(handed_dir, captions_srt=srt)["variants"]
    (control,) = package(control_dir)["variants"]

    assert handed["aspect_ratio"] == "16:9" and handed["rendered_blocks"] == ["yt-lower-third", "logo-outro"]
    assert "captions" not in handed and "captions" not in control  # so there is no caption verdict
    stored = json.loads((handed_dir / "repurpose_manifest.json").read_text(encoding="utf-8"))
    assert "captions" not in stored["variants"][0]
    assert not (handed_dir / "youtube" / "03_captioned.mp4").exists()  # no caption pass ran
    # Every cue frame is the frame of the package rendered without a caption track.
    for at in _midpoints():
        burned, bare = _frame(handed["output_path"], at), _frame(control["output_path"], at)
        assert len(burned) == len(bare) == 1920 * 1080
        assert max(abs(a - b) for a, b in zip(burned, bare, strict=True)) <= 8, at


def test_caption_render_spec_ties_renderer_margins_to_safe_area():
    for name in ("vertical", "square", "horizontal"):
        profile = PLATFORM_PROFILES[name]
        spec = resolve_caption_render_spec(profile, profile.subtitle_font_size_px)
        assert isinstance(spec, CaptionRenderSpec)
        assert spec.display_width == profile.display_width
        assert spec.display_height == profile.display_height
        assert spec.safe_area_px == safe_bounds(profile)
        assert spec.alignment == 2
        pad = spec.style.outline + spec.style.shadow
        assert spec.style.margin_l == spec.safe_area_px[0] + pad
        assert spec.style.margin_r == (spec.display_width - spec.safe_area_px[2]) + pad


def _diff_ink_box(
    captioned: bytes, control: bytes, width: int, height: int, delta: int = 24
) -> tuple[int, int, int, int] | None:
    """Differential pixel bounding box between identical filtergraphs with vs without captions."""
    top = None
    bottom = left = right = 0
    for y in range(height):
        start = y * width
        row_diffs = [x for x in range(width) if abs(captioned[start + x] - control[start + x]) > delta]
        if not row_diffs:
            continue
        if top is None:
            top, left = y, row_diffs[0]
        else:
            left = min(left, row_diffs[0])
        bottom, right = y + 1, max(right, row_diffs[-1] + 1)
    return None if top is None else (left, top, right - left, bottom - top)


@needs_ffmpeg
@pytest.mark.parametrize(("profile_name", "width", "height"), [("square", 1080, 1080), ("horizontal", 1920, 1080)])
def test_lossless_differential_filtergraph_matches_measured_cue_ink_px(tmp_path, profile_name, width, height):
    """Compare identical textured renders WITH vs WITHOUT captions against QA's cue_ink_px."""
    src = str(tmp_path / f"textured-{profile_name}.mp4")
    _run_ffmpeg(
        [
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=c=#243447:s={width}x{height}:r=25:d={REEL_SECONDS}",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "0",
            "-pix_fmt",
            "yuv420p",
            src,
        ]
    )
    _cues, srt = _cues_and_srt(tmp_path / "cues.srt")
    out = str(tmp_path / f"captioned-{profile_name}.mp4")

    _edit, verdict = burn_subtitles(src, srt, output_path=out, check_captions=True, caption_profile=profile_name)

    assert verdict["status"] == "passed" and verdict["geometry"] == "rendered"
    for box, at in zip(verdict["cue_ink_px"], _midpoints(), strict=True):
        assert box is not None and _inside(box, SAFE[profile_name])
        diff_box = _diff_ink_box(_frame(out, at), _frame(src, at), width, height)
        assert diff_box is not None and _brackets(box, diff_box, LAID_OUT_SLACK), (profile_name, box, diff_box)


@needs_ffmpeg
def test_caption_profile_rejects_conflicting_style_and_unknown_profile(tmp_path):
    reel = _reel(tmp_path / "reel.mp4", 1080, 1920)
    _cues, srt = _cues_and_srt(tmp_path / "cues.srt")

    with pytest.raises(MCPVideoError) as style_conflict:
        subtitles(reel, srt, output_path=str(tmp_path / "c1.mp4"), style="FontSize=24", caption_profile="vertical")
    assert style_conflict.value.code == "invalid_parameter"

    with pytest.raises(MCPVideoError) as bad_profile:
        subtitles(reel, srt, output_path=str(tmp_path / "c2.mp4"), caption_profile="ultrawide")
    assert bad_profile.value.code == "caption_profile_mismatch"

    with pytest.raises(MCPVideoError) as bad_shorts_type:
        shorts_flow._style_options({"caption_profile": 123})
    assert bad_shorts_type.value.code == "invalid_parameter"
