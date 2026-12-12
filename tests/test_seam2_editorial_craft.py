"""Seam 2 behavioral tests: editorial discovery, T2 planner, T3 dual-path reframe, and animated caption extrema."""

from __future__ import annotations

import shutil
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from kinocut.ai_engine import ai_transcribe
from kinocut.aivideo.subtitle_qa import PLATFORM_PROFILES, SubtitleCue, qa_subtitle_safe_area
from kinocut.direct import executor, parse_direction, plan_direction
from kinocut.ffmpeg_helpers import _run_ffmpeg, _run_ffmpeg_bytes
from kinocut.product.captions import WordTiming, word_timings_from_transcript_segments
from kinocut.product.highlight_discovery import (
    discover_highlights,
    extract_audio_energy_signals,
    resolve_effective_ceiling,
    select_clip_window,
)
from kinocut.product.models import HighlightDiscoveryConfig, TranscriptSegment
from kinocut.repurpose_captions import compile_styled_captions
from kinocut.subtitle_layout import measure_caption_ink, measure_caption_ink_extrema, safe_bounds
from kinocut.te.goal_cutfile import compile_goal_to_cutfile
from kinocut.visual_intelligence import (
    CropBudget,
    CropTarget,
    LandmarkKind,
    analyze_local_subjects,
    extract_local_frame_evidence,
    plan_subject_aware_reframe,
    render_reframe_plan,
)

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="requires FFmpeg")


def _seg(seg_id: str, start: float, end: float, text: str) -> TranscriptSegment:
    return TranscriptSegment(segment_id=seg_id, start=start, end=end, text=text)


def _frame_rgb(video: str, seconds: float) -> bytes:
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
            "rgb24",
            "pipe:1",
        ]
    )


def _frame_gray(video: str, seconds: float) -> bytes:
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


# --------------------------------------------------------------------------- #
# 1. Single-pass transcription preserves word_timestamps=True
# --------------------------------------------------------------------------- #


def test_single_pass_transcribe_enables_word_timestamps_and_preserves_words(tmp_path: Path, monkeypatch) -> None:
    media = tmp_path / "clip.mp4"
    media.write_bytes(b"clip")
    model = Mock()
    model.transcribe.return_value = {
        "text": "Hello world.",
        "language": "en",
        "segments": [
            {
                "id": 0,
                "start": 0.0,
                "end": 1.2,
                "text": "Hello world.",
                "words": [
                    {"word": "Hello", "start": 0.0, "end": 0.5, "probability": 0.98},
                    {"word": "world.", "start": 0.6, "end": 1.2, "probability": 0.95},
                ],
            }
        ],
    }
    monkeypatch.setitem(sys.modules, "whisper", SimpleNamespace(load_model=lambda _: model))
    monkeypatch.setattr("kinocut.ai_engine.transcribe._get_video_duration", lambda _: 12.0)
    monkeypatch.setattr("kinocut.ai_engine.transcribe._extract_transcription_audio", lambda *_: None)

    result = ai_transcribe(str(media), model="tiny", language="en")

    assert model.transcribe.call_args.kwargs.get("word_timestamps") is True
    assert len(result["segments"][0]["words"]) == 2
    timings = word_timings_from_transcript_segments(result["segments"])
    assert [w.word for w in timings] == ["Hello", "world."]
    assert timings[0].start == 0.0 and timings[1].end == 1.2


# --------------------------------------------------------------------------- #
# 2. Highlight discovery: non-saturating scores, non-0:00 ties, clip_mode
# --------------------------------------------------------------------------- #


def test_highlight_discovery_scores_are_non_saturating_and_tie_break_away_from_zero() -> None:
    filler_intro = " ".join(["um uh okay so we are just going to talk about the thing today and stuff."] * 6)
    rich_story = (
        "Why did our deployment latency drop by 73% overnight? Because the critical bottleneck was not the database "
        "query itself; instead, repeated serialization inside the worker loop caused 4x memory churn. "
        "When we replaced that loop with streaming buffers, the payoff was immediate and measurable for every user!"
    )
    transcript = (
        _seg("intro", 0.0, 35.0, filler_intro),
        _seg("story", 40.0, 75.0, rich_story),
    )
    result = discover_highlights(
        transcript,
        config=HighlightDiscoveryConfig(min_duration=15.0, max_duration=45.0, max_clips=4),
    )
    assert len(result.candidates) == 2
    assert all(0.0 < c.confidence < 1.0 for c in result.candidates)
    assert result.candidates[0].start == 40.0
    assert result.candidates[0].confidence > result.candidates[1].confidence

    # Identical text/duration at t=0 and t=30 must deterministically prefer non-0:00.
    tied = (
        _seg("early", 0.0, 20.0, "This complete idea lands cleanly with evidence."),
        _seg("later", 30.0, 50.0, "This complete idea lands cleanly with evidence."),
    )
    tied_result = discover_highlights(
        tied,
        config=HighlightDiscoveryConfig(min_duration=10.0, max_duration=30.0, max_clips=2),
    )
    assert tied_result.candidates[0].start == 30.0


def test_clip_mode_cutoff_contracts() -> None:
    assert resolve_effective_ceiling("auto", preset_max_duration=180.0) == 60.0
    assert resolve_effective_ceiling("auto", preset_max_duration=45.0) == 45.0
    assert resolve_effective_ceiling("auto", target_duration=30.0, preset_max_duration=90.0) == 30.0
    assert resolve_effective_ceiling("highlight", preset_max_duration=None) == 45.0
    assert resolve_effective_ceiling("highlight", target_duration=25.0, preset_max_duration=60.0) == 25.0
    assert resolve_effective_ceiling("full", preset_max_duration=90.0) == 90.0

    transcript = (
        _seg("intro", 0.0, 30.0, "Welcome everybody to the channel today."),
        _seg("peak", 35.0, 75.0, "Here is the critical lesson: 80% of failures happen because teams skip QA!"),
    )

    # Short clip <= effective_ceiling stays full verbatim under clip_mode="auto".
    short_sel = select_clip_window(45.0, transcript[:1], clip_mode="auto", preset_max_duration=180.0)
    assert short_sel.mode_applied == "full"
    assert (short_sel.start, short_sel.end) == (0.0, 45.0)

    # Longer clip > effective_ceiling triggers highlight_discovery under clip_mode="auto".
    long_sel = select_clip_window(120.0, transcript, clip_mode="auto", preset_max_duration=180.0)
    assert long_sel.mode_applied == "highlight"
    assert long_sel.start == 35.0 and long_sel.end == 75.0

    # Explicit span always stays verbatim regardless of clip_mode.
    explicit_sel = select_clip_window(120.0, transcript, clip_mode="highlight", explicit_start=0.0, explicit_end=30.0)
    assert explicit_sel.mode_applied == "explicit"
    assert (explicit_sel.start, explicit_sel.end) == (0.0, 30.0)


@needs_ffmpeg
def test_extract_audio_energy_signals_finds_non_zero_energetic_peak(tmp_path: Path) -> None:
    clip = tmp_path / "energy.mp4"
    # 0..5s very quiet (-40dB), 5..10s loud energetic burst (-6dB)
    _run_ffmpeg(
        [
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=320x180:r=10:d=10",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=10",
            "-af",
            "volume='if(lt(t,5),0.01,0.5)':eval=frame",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-c:a",
            "aac",
            str(clip),
        ]
    )
    signals = extract_audio_energy_signals(str(clip), window_seconds=1.0)
    assert len(signals) >= 8
    early_avg = sum(s.score for s in signals if s.timestamp < 4.5) / 4.0
    late_avg = sum(s.score for s in signals if s.timestamp > 5.5) / 4.0
    assert late_avg > early_avg + 0.3

    sel = select_clip_window(10.0, (), clip_mode="highlight", target_duration=3.0, signals=signals)
    assert sel.start >= 4.0


# --------------------------------------------------------------------------- #
# 3. Direct & Goal Cutfile Planner (Approved T2)
# --------------------------------------------------------------------------- #


def test_t2_direct_and_goal_cutfile_route_editorial_requests_and_preserve_literal() -> None:
    transcript = (
        _seg("open", 0.0, 45.0, "Um hello everyone, thanks for joining us today."),
        _seg(
            "best",
            50.0,
            95.0,
            "Because this architecture cuts latency by 65%, the critical lesson is to measure rendered pixels first!",
        ),
    )
    probe_meta = {"duration": 120.0, "width": 1920, "height": 1080, "has_audio": True}

    editorial = plan_direction(
        parse_direction("cut the best 45 seconds for tiktok with captions"),
        probe_meta,
        transcript=transcript,
    ).to_dict()
    tools = [step["tool"] for step in editorial["steps"]]
    assert "video_ai_remove_silence" in tools
    trim_step = next(step for step in editorial["steps"] if step["tool"] == "video_trim")
    assert trim_step["args"]["start"] == 50.0
    assert trim_step["args"]["duration"] == 45.0
    assert editorial["estimate"]["clip_mode"] == "highlight"
    assert editorial["estimate"]["editorial_selection"]["candidate_id"]

    literal = plan_direction(
        parse_direction("keep the first 30 seconds for tiktok"),
        probe_meta,
        transcript=transcript,
    ).to_dict()
    literal_trim = next(step for step in literal["steps"] if step["tool"] == "video_trim")
    assert literal_trim["args"]["start"] == 0.0
    assert literal_trim["args"]["duration"] == 30.0
    assert literal["estimate"]["clip_mode"] == "explicit"

    goal_ed = compile_goal_to_cutfile(
        "cut the best 45 seconds vertical",
        source="media/talk.mp4",
        source_duration=120.0,
        transcript=transcript,
    )
    assert goal_ed["clip_mode"] == "highlight"
    assert goal_ed["ops"][0]["op"] == "trim"
    assert goal_ed["ops"][0]["start"] == 50.0
    assert goal_ed["disfluency_cleanup"] is True

    goal_lit = compile_goal_to_cutfile(
        "first 30s vertical",
        source="media/talk.mp4",
        source_duration=120.0,
        transcript=transcript,
    )
    assert goal_lit["clip_mode"] == "explicit"
    assert goal_lit["ops"][0] == {"op": "trim", "start": 0, "duration": 30.0}


@needs_ffmpeg
def test_direct_executor_review_selects_non_zero_audio_peak_for_best_cut(tmp_path: Path) -> None:
    clip = tmp_path / "talk.mp4"
    _run_ffmpeg(
        [
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=320x180:r=10:d=10",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=10",
            "-af",
            "volume='if(lt(t,5.5),0.01,0.6)':eval=frame",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-c:a",
            "aac",
            str(clip),
        ]
    )
    res = executor.review(str(clip), "cut the best 3 seconds", output_path=str(tmp_path / "out.mp4"))
    assert res["success"] is True
    trim_step = next(step for step in res["plan"]["steps"] if step["tool"] == "video_trim")
    assert trim_step["args"]["start"] >= 4.0


# --------------------------------------------------------------------------- #
# 4. Dual-Path FrameEvidence Subject Tracker & Damped Reframe (Approved T3)
# --------------------------------------------------------------------------- #


@needs_ffmpeg
def test_ffmpeg_tracker_damped_reframe_and_shot_cut_reset_decoded_pixels(tmp_path: Path) -> None:
    src = tmp_path / "two_shots.mp4"
    out = tmp_path / "reframed.mp4"
    # 0..2s: bright white subject on the far left (x=50);
    # 2..4s: hard shot cut (bright background shift + subject snaps to far right x=530).
    _run_ffmpeg(
        [
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=640x360:r=10:d=2",
            "-f",
            "lavfi",
            "-i",
            "color=c=#203050:s=640x360:r=10:d=2",
            "-filter_complex",
            "[0:v]drawbox=x=50:y=80:w=70:h=200:color=white:t=fill[v0];"
            "[1:v]drawbox=x=520:y=80:w=70:h=200:color=yellow:t=fill[v1];"
            "[v0][v1]concat=n=2:v=1:a=0[v]",
            "-map",
            "[v]",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            str(src),
        ]
    )

    analysis, tracking = analyze_local_subjects(str(src), sample_fps=2.0, backend="ffmpeg")
    assert tracking.backend_used == "ffmpeg"
    assert any(1.5 <= cut <= 2.6 for cut in tracking.shot_cuts)

    plan = plan_subject_aware_reframe(
        analysis=analysis,
        targets=(
            CropTarget(target_id="portrait", aspect_width=9, aspect_height=16, output_width=180, output_height=320),
        ),
        crop_budget=CropBudget(max_subject_loss=0.25, max_source_crop_fraction=0.75),
        min_tracking_confidence=0.45,
        max_center_step=0.25,
        max_pan_velocity=0.5,
        damping=0.6,
        shot_cuts=tracking.shot_cuts,
    )
    assert plan.variants[0].status == "ready"
    receipt = render_reframe_plan(str(src), str(out), plan, "portrait")
    assert receipt.output_sha256

    # Check decoded output frames at t=1.0s (left subject) and t=3.2s (right subject after cut reset).
    for ts in (1.0, 3.2):
        frame = _frame_rgb(str(out), ts)
        bright_xs = [
            x for y in range(320) for x in range(180) if max(frame[(y * 180 + x) * 3 : (y * 180 + x) * 3 + 3]) > 180
        ]
        assert len(bright_xs) > 100, f"expected subject pixels in reframed output at t={ts}"
        centroid_x = sum(bright_xs) / len(bright_xs)
        assert 20 <= centroid_x <= 160, f"subject escaped crop at t={ts}: centroid={centroid_x}"


@needs_ffmpeg
def test_opencv_tracker_upgrade_path_emits_face_landmarks_and_parity(tmp_path: Path, monkeypatch) -> None:
    src = tmp_path / "face_fixture.mp4"
    _run_ffmpeg(
        [
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=640x360:r=10:d=2",
            "-vf",
            "drawbox=x=420:y=70:w=90:h=120:color=white:t=fill",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            str(src),
        ]
    )

    class FakeCascade:
        def empty(self) -> bool:
            return False

        def detectMultiScale(self, _arr, **_kwargs):
            # Returns face box in 320x180 analysis coordinates on the right side.
            return [(210, 35, 45, 60)]

    fake_cv2 = SimpleNamespace(
        CascadeClassifier=lambda *_a: FakeCascade(),
        data=SimpleNamespace(haarcascades=""),
    )
    monkeypatch.setitem(sys.modules, "cv2", fake_cv2)

    tracking = extract_local_frame_evidence(str(src), sample_fps=2.0, backend="auto")
    assert tracking.backend_used == "opencv"
    assert tracking.frames[0].subjects[0].face_landmarks[0].kind == LandmarkKind.FACE
    assert tracking.frames[0].subjects[0].box.center_x > 0.6


# --------------------------------------------------------------------------- #
# 5. Animated ASS Captions, Word Alignment & Extrema Ink QA
# --------------------------------------------------------------------------- #


@needs_ffmpeg
def test_animated_caption_styles_render_distinct_pixels_and_honor_alignment_contract(tmp_path: Path) -> None:
    profile = PLATFORM_PROFILES["vertical"]
    cues = (SubtitleCue(index=0, start=0.0, end=2.0, text="Hello world"),)
    words = (
        WordTiming(word="Hello", start=0.0, end=0.9, probability=0.99),
        WordTiming(word="world", start=0.9, end=2.0, probability=0.99),
    )

    # 1. Explicit degradation when word timings are missing and interpolation is disallowed.
    degraded = compile_styled_captions(cues, profile=profile, style_block="captions-bounce")
    assert degraded.style_requested == "captions-bounce"
    assert degraded.style_applied == "captions-minimal"
    assert degraded.word_alignment == "unavailable"
    assert degraded.degraded_from == "captions-bounce"

    degraded_k = compile_styled_captions(cues, profile=profile, style_block="captions-karaoke")
    assert degraded_k.style_applied == "captions-minimal"
    assert degraded_k.degraded_from == "captions-karaoke"

    # 2. Explicit interpolation provenance when allowed.
    interpolated = compile_styled_captions(
        cues,
        profile=profile,
        style_block="captions-bounce",
        allow_interpolated_words=True,
    )
    assert interpolated.style_applied == "captions-bounce"
    assert interpolated.word_alignment == "interpolated"
    assert interpolated.degraded_from is None

    # 3. Measured word alignment compiles distinct ASS & produces distinct rendered pixels across all 4 styles.
    rendered_frames: dict[str, bytes] = {}
    clip = tmp_path / "black.mp4"
    _run_ffmpeg(
        [
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=1080x1920:r=25:d=2.2",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            str(clip),
        ]
    )
    for style_block in ("captions-bounce", "captions-slam", "captions-karaoke", "captions-minimal"):
        compiled = compile_styled_captions(cues, profile=profile, style_block=style_block, words=words)
        assert compiled.style_applied == style_block
        assert compiled.degraded_from is None
        if style_block != "captions-slam":
            assert compiled.word_alignment == "measured"
        ass_file = tmp_path / f"{style_block}.ass"
        ass_file.write_text(compiled.script, encoding="utf-8")
        out_mp4 = tmp_path / f"{style_block}.mp4"
        _run_ffmpeg(
            [
                "-v",
                "error",
                "-y",
                "-i",
                str(clip),
                "-vf",
                f"subtitles={ass_file}",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                str(out_mp4),
            ]
        )
        # Sample near bounce peak (t=0.08s) + karaoke highlight (t=0.40s) via rgb bytes at t=0.08s
        rendered_frames[style_block] = _frame_rgb(str(out_mp4), 0.08)

    styles = list(rendered_frames)
    for i, left in enumerate(styles):
        for right in styles[i + 1 :]:
            assert rendered_frames[left] != rendered_frames[right], f"{left} and {right} rendered identical pixels"


@needs_ffmpeg
def test_measure_caption_ink_catches_t0_and_peak_animation_extrema_overshoot(tmp_path: Path) -> None:
    profile = PLATFORM_PROFILES["vertical"]
    safe = safe_bounds(profile)
    # 28 'n' chars fit right up to the safe box at 100% scale, so any >115% overshoot leaves safe_bounds!
    edge_text = "n" * 28
    cues = (SubtitleCue(index=0, start=0.0, end=1.0, text=edge_text),)

    # Mid-cue bounce: 100% at t=0 (passes naive t=0 probe!) -> 130% at t=200ms -> 100% settled.
    bounce_ass = (
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\nWrapStyle: 0\nScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
        "MarginL, MarginR, MarginV, Encoding\n"
        "Style: KC64,Arial,64,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,4,2,2,92,92,313,1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        f"Dialogue: 0,0:00:00.00,0:00:01.00,KC64,,0,0,0,,{{\\fscx100\\fscy100\\t(100,200,\\fscx130\\fscy130)\\t(200,350,\\fscx100\\fscy100)}}{edge_text}\n"
    )
    extrema = measure_caption_ink_extrema(bounce_ass, width=1080, height=1920, workdir=str(tmp_path))[0]
    t0_box = extrema[0][1]
    peak_box = max((b for _t, b in extrema if b is not None), key=lambda b: b[2])
    assert t0_box is not None and t0_box[0] >= safe[0] and t0_box[0] + t0_box[2] <= safe[2]
    assert peak_box[2] > t0_box[2]
    assert peak_box[0] < safe[0] or peak_box[0] + peak_box[2] > safe[2]

    union_boxes = measure_caption_ink(bounce_ass, width=1080, height=1920, workdir=str(tmp_path))
    findings = qa_subtitle_safe_area(cues, profile=profile, project_id="proj-extrema", boxes=union_boxes)
    assert len(findings) == 1 and findings[0].detector.endswith(":safe_area")

    # Slam entrance: overshoots at t=0 (130%) even though it settles by t=140ms.
    slam_compiled = compile_styled_captions(cues, profile=profile, style_block="captions-slam")
    slam_boxes = measure_caption_ink(slam_compiled.script, width=1080, height=1920, workdir=str(tmp_path))
    slam_findings = qa_subtitle_safe_area(cues, profile=profile, project_id="proj-extrema", boxes=slam_boxes)
    assert len(slam_findings) == 1 and slam_findings[0].detector.endswith(":safe_area")


@needs_ffmpeg
def test_off_center_caption_placement_renders_at_requested_side_and_passes_when_clear(tmp_path: Path) -> None:
    left_profile = replace(PLATFORM_PROFILES["vertical"], subtitle_anchor_x_pct=0.28)
    cues = (SubtitleCue(index=0, start=0.0, end=2.0, text="Left cue"),)
    compiled = compile_styled_captions(cues, profile=left_profile, style_block="captions-minimal")
    boxes = measure_caption_ink(compiled.script, width=1080, height=1920, workdir=str(tmp_path))
    assert boxes[0] is not None
    center_x = boxes[0][0] + boxes[0][2] / 2.0
    assert abs(center_x - 0.28 * 1080) <= 16

    # Overlay on the right side does NOT collide with left-placed caption.
    right_overlay = ({"x": 0.55, "y": 0.75, "width": 0.35, "height": 0.15},)
    assert (
        qa_subtitle_safe_area(
            cues,
            profile=left_profile,
            project_id="proj-offcenter",
            overlay_regions=right_overlay,
            boxes=boxes,
        )
        == ()
    )

    # Overlay on the left side DOES collide.
    left_overlay = ({"x": 0.10, "y": 0.75, "width": 0.35, "height": 0.15},)
    collisions = qa_subtitle_safe_area(
        cues,
        profile=left_profile,
        project_id="proj-offcenter",
        overlay_regions=left_overlay,
        boxes=boxes,
    )
    assert any(f.detector.endswith(":overlay_collision") for f in collisions)
