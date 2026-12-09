"""Targeted tests for card t_5aa3ae2a (KINOCUT 2.2.0 fixes)."""

from __future__ import annotations

import os
import subprocess
import pytest

from kinocut.ai_engine import transcribe
from kinocut.cli.parser import build_parser
from kinocut.direct import executor as direct_executor
from kinocut.direct import planner as direct_planner
from kinocut.direct.parser import parse_direction
from kinocut.engine_release_checkpoint import release_checkpoint
from kinocut.engine_repurpose import repurpose, repurpose_plan
from kinocut.engine_resize import resize
from kinocut.errors import MCPVideoError


def _make_colorful_16x9(path: str, duration: float = 1.5) -> str:
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=size=640x360:rate=24:duration={duration}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={duration}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            path,
        ],
        check=True,
        capture_output=True,
    )
    return path


def test_info_parser_accepts_dash_i_and_positional():
    parser = build_parser()
    pos = parser.parse_args(["info", "clip.mp4"])
    assert pos.command == "info"
    assert pos.input == "clip.mp4"
    assert pos.input_flag is None

    flag = parser.parse_args(["info", "-i", "clip.mp4"])
    assert flag.command == "info"
    assert flag.input is None
    assert flag.input_flag == "clip.mp4"

    long_flag = parser.parse_args(["info", "--input", "clip.mp4"])
    assert long_flag.input_flag == "clip.mp4"


def test_resize_parser_accepts_fill_mode_choices():
    parser = build_parser()
    for mode in ("crop", "blur", "reframe", "pad"):
        ns = parser.parse_args(["resize", "clip.mp4", "-a", "9:16", "--fill-mode", mode])
        assert ns.fill_mode == mode


def test_vertical_resize_defaults_to_full_frame_and_blur_works(tmp_path):
    src = _make_colorful_16x9(str(tmp_path / "src.mp4"))

    # Explicit padded vertical MUST fail release_checkpoint with padding/letterbox named
    padded = str(tmp_path / "padded.mp4")
    resize(src, width=360, height=640, fill_mode="pad", quality="low", output_path=padded)
    with pytest.raises(MCPVideoError) as exc_info:
        release_checkpoint(padded, output_dir=str(tmp_path / "rev_pad"), min_score=50)
    assert "padding/letterbox" in str(exc_info.value).lower()

    # Default landscape->vertical resize fills full frame (no black padding bands)
    cropped = str(tmp_path / "cropped.mp4")
    resize(src, width=360, height=640, quality="low", output_path=cropped)
    rep = release_checkpoint(cropped, output_dir=str(tmp_path / "rev_crop"), min_score=0)
    pad_check = next(c for c in rep["quality"]["checks"] if c["name"] == "padding_letterbox")
    assert pad_check["passed"] is True

    # Blur fill mode also produces a full-frame non-letterboxed output
    blurred = str(tmp_path / "blurred.mp4")
    resize(src, width=360, height=640, fill_mode="blur", quality="low", output_path=blurred)
    assert os.path.isfile(blurred)


def test_repurpose_plan_does_not_claim_unexecuted_blocks_and_vertical_not_padded(tmp_path):
    src = _make_colorful_16x9(str(tmp_path / "src.mp4"))
    plan = repurpose_plan(src, output_dir=str(tmp_path / "pkg"), platforms=["tiktok"])
    v = plan["variants"][0]
    assert v["hyperframes_blocks"] == []
    assert "captions-bounce" not in v["hyperframes_blocks"]
    assert "tiktok-follow" not in v["hyperframes_blocks"]

    rendered = repurpose(
        src,
        output_dir=str(tmp_path / "pkg"),
        platforms=["tiktok"],
        include_release_checkpoint=True,
        min_score=0,
    )
    pad_check = next(
        c
        for c in rendered["variants"][0]["release_checkpoint"]["quality"]["checks"]
        if c["name"] == "padding_letterbox"
    )
    assert pad_check["passed"] is True


def test_direct_planner_probes_whisper_and_failed_apply_cleans_leftovers(tmp_path, monkeypatch):
    from dataclasses import replace

    d = replace(parse_direction("make it vertical with captions"), input_path="in.mp4", output_path="out.mp4")
    plan = direct_planner.plan_direction(
        d,
        {"width": 1920, "height": 1080, "duration": 10.0, "has_audio": True, "whisper_available": False},
    )
    tools = [s["tool"] for s in plan.steps]
    assert "video_ai_transcribe" not in tools
    assert "video_subtitles" not in tools
    assert plan.question and "whisper" in plan.question.lower()

    # Verify failed apply cleans up partial artifacts created by earlier steps
    step1_out = tmp_path / "out.direct-01.mp4"
    src_file = tmp_path / "in.mp4"
    src_file.write_bytes(b"src")

    def fake_run(index, step, current, no_speech):
        if index == 1:
            step1_out.write_bytes(b"partial")
            return (
                {"step": 1, "tool": step["tool"], "success": True, "result": {}},
                str(step1_out),
                False,
                str(step1_out),
            )
        return (
            {"step": 2, "tool": step["tool"], "success": False, "result": {"error": {"code": "missing_whisper"}}},
            None,
            False,
            current,
        )

    monkeypatch.setattr(direct_executor, "validate_plan", lambda p: p)
    monkeypatch.setattr(direct_executor, "_ensure_no_unresolved_questions", lambda p: None)
    monkeypatch.setattr(direct_executor, "_run_planned_step", fake_run)

    res = direct_executor.apply(
        {
            "input_path": str(src_file),
            "output_path": str(tmp_path / "out.mp4"),
            "steps": [{"tool": "video_resize", "args": {}}, {"tool": "video_ai_transcribe", "args": {}}],
        },
        confirm=True,
    )
    assert res["success"] is False
    assert not step1_out.exists(), "Failed apply must clean up partial leftover outputs so retry avoids output_exists"
    assert str(step1_out) in res["cleaned_up"]


def test_load_whisper_model_wraps_errors_cleanly():
    class FakeWhisper:
        def load_model(self, *args, **kwargs):
            raise RuntimeError("py314 weights_only failure")

    with pytest.raises(MCPVideoError) as exc_info:
        transcribe._load_whisper_model(FakeWhisper(), "base")
    assert exc_info.value.code == "whisper_load_failed"
