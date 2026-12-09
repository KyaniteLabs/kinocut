"""Regression tests for Kinocut 2.2.0 vertical-video dogfood fixes (#894-#897)."""

from __future__ import annotations

import shutil
import subprocess
import urllib.error
from pathlib import Path
from typing import ClassVar

import pytest

from kinocut.ai_engine.transcribe import _load_whisper_model
from kinocut.cli.parser import build_parser
from kinocut.direct import executor
from kinocut.engine_probe import probe
from kinocut.engine_repurpose import repurpose
from kinocut.engine_resize import resize
from kinocut.errors import MCPVideoError, ProcessingError, retry_context, retry_message
from kinocut.quality_guardrails import assert_quality, quality_check
from kinocut.server_tools_ai import video_release_checkpoint
from kinocut.server_tools_direct import video_direct, video_direct_apply

needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="requires FFmpeg")


def _ffmpeg(*args: str) -> bytes:
    return subprocess.run(
        ["ffmpeg", "-y", "-v", "error", *args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=True,
        timeout=60,
    ).stdout


def _cropdetect_box(video: str) -> tuple[int, int, int, int]:
    proc = subprocess.run(
        ["ffmpeg", "-v", "info", "-i", video, "-vf", "cropdetect=24:2:0", "-frames:v", "16", "-f", "null", "-"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    import re

    matches = re.findall(r"crop=(\d+):(\d+):(\d+):(\d+)", proc.stderr)
    assert matches, proc.stderr
    w, h, x, y = matches[-1]
    return int(w), int(h), int(x), int(y)


def _make_16x9_clip(path: Path, *, duration: float = 1.5, size: str = "640x360") -> str:
    _ffmpeg(
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=size={size}:rate=12:duration={duration}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={duration}",
        "-af",
        "volume=-14dB",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(path),
    )
    return str(path)


@needs_ffmpeg
def test_framing_skips_hard_black_leader_and_preserves_letterbox_detection(tmp_path: Path, monkeypatch) -> None:
    from kinocut import quality_framing

    measure_framing = quality_framing.measure_framing

    black_lead = tmp_path / "black-lead.mp4"
    _ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "color=c=black:s=640x360:r=12:d=2",
        "-f",
        "lavfi",
        "-i",
        "testsrc2=s=640x360:r=12:d=2",
        "-filter_complex",
        "[0:v][1:v]concat=n=2:v=1:a=0[v]",
        "-map",
        "[v]",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        str(black_lead),
    )
    measured = measure_framing(str(black_lead))
    assert "_error" not in measured, measured
    assert measured["window_start_seconds"] == pytest.approx(2.0, abs=0.1)
    assert measured["is_padded_vertical"] is False

    vertical_lead = tmp_path / "vertical-black-lead.mp4"
    _ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "color=c=black:s=1080x1920:r=12:d=2",
        "-f",
        "lavfi",
        "-i",
        "testsrc2=s=1080x1920:r=12:d=4",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:duration=6",
        "-filter_complex",
        "[0:v][1:v]concat=n=2:v=1:a=0[v]",
        "-map",
        "[v]",
        "-map",
        "2:a",
        "-af",
        "loudnorm=I=-16:TP=-1.5:LRA=11",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(vertical_lead),
    )
    checkpoint = video_release_checkpoint(str(vertical_lead), output_dir=str(tmp_path / "lead-review"))
    framing = next(check for check in checkpoint["quality"]["checks"] if check["name"] == "framing")
    assert framing["passed"] is True
    assert framing["details"]["window_start_seconds"] == pytest.approx(2.0, abs=0.1)

    letterboxed = tmp_path / "letterboxed-black-lead.mp4"
    _ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "color=c=black:s=640x360:r=12:d=2",
        "-f",
        "lavfi",
        "-i",
        "color=c=black:s=640x360:r=12:d=2",
        "-filter_complex",
        "[1:v]drawbox=x=0:y=60:w=640:h=240:color=white:t=fill[content];[0:v][content]concat=n=2:v=1:a=0[v]",
        "-map",
        "[v]",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        str(letterboxed),
    )
    measured_letterboxed = measure_framing(str(letterboxed))
    assert "_error" not in measured_letterboxed, measured_letterboxed
    assert measured_letterboxed["window_start_seconds"] == pytest.approx(2.0, abs=0.1)
    assert measured_letterboxed["is_letterboxed"] is True

    picture_only = _make_16x9_clip(tmp_path / "picture-only.mp4", duration=3.0)
    original_cropdetect = quality_framing._run_cropdetect
    starts = []

    def capture_cropdetect(path, **kwargs):
        starts.append(kwargs.get("start"))
        return original_cropdetect(path, **kwargs)

    monkeypatch.setattr(quality_framing, "_run_cropdetect", capture_cropdetect)
    picture_metrics = measure_framing(picture_only)
    assert "_error" not in picture_metrics, picture_metrics
    assert starts == [None]
    assert "window_start_seconds" not in picture_metrics


@needs_ffmpeg
def test_all_black_clip_fails_closed_with_black_source_diagnostic(tmp_path: Path) -> None:
    from kinocut.quality_framing import measure_framing
    from kinocut.quality_guardrails import VisualQualityGuardrails

    black = tmp_path / "all-black.mp4"
    _ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "color=c=black:s=640x360:r=12:d=4",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:duration=4",
        "-af",
        "volume=-14dB",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(black),
    )
    measured = measure_framing(str(black))
    assert "_error" in measured
    assert "source is black" in measured["_error"]["black_lead"]
    report = VisualQualityGuardrails().check_framing(str(black))
    assert report.passed is False
    assert report.score == 0.0
    assert report.message == "Framing geometry unavailable (analysis failed)"
    checkpoint = video_release_checkpoint(str(black), output_dir=str(tmp_path / "black-review"))
    assert checkpoint["success"] is False
    assert "Framing geometry unavailable (analysis failed)" in checkpoint["error"]["message"]


def _black_lead_clip(path: Path, *, lead_frames: int, size: str, picture_seconds: float = 4.0) -> str:
    """A clip whose first ``lead_frames`` frames are hard black, then picture."""
    fps = 12
    lead_seconds = lead_frames / fps
    _ffmpeg(
        "-f",
        "lavfi",
        "-i",
        f"color=c=black:s={size}:r={fps}:d={lead_seconds}",
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=s={size}:r={fps}:d={picture_seconds}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={lead_seconds + picture_seconds}",
        "-filter_complex",
        "[0:v][1:v]concat=n=2:v=1:a=0[v]",
        "-map",
        "[v]",
        "-map",
        "2:a",
        "-af",
        "loudnorm=I=-16:TP=-1.5:LRA=11",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(path),
    )
    return str(path)


def _trimmed_control(path: Path, *, size: str, picture_seconds: float = 4.0) -> str:
    """The same picture and audio as the black-leader clip, without the leader."""
    fps = 12
    _ffmpeg(
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=s={size}:r={fps}:d={picture_seconds}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={picture_seconds}",
        "-af",
        "loudnorm=I=-16:TP=-1.5:LRA=11",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(path),
    )
    return str(path)


@needs_ffmpeg
@pytest.mark.parametrize("lead_frames", [12, 24, 72])
@pytest.mark.parametrize("size", ["1920x1080", "1080x1920"])
def test_black_leader_checkpoint_verdict_matches_trimmed_control(tmp_path: Path, lead_frames: int, size: str) -> None:
    """A hard black leader must not change the release-checkpoint verdict.

    Product's acceptance: a source with N pure-black leading frames gets the
    same verdict as the same source with the leader trimmed. The leader is not
    picture the author chose, so every measurement window must start at the
    first picture frame.
    """
    lead = _black_lead_clip(tmp_path / f"lead-{lead_frames}-{size}.mp4", lead_frames=lead_frames, size=size)
    control = _trimmed_control(tmp_path / f"control-{lead_frames}-{size}.mp4", size=size)

    lead_report = quality_check(lead, fail_on_warning=False)
    control_report = quality_check(control, fail_on_warning=False)

    lead_failures = {c["name"] for c in lead_report["checks"] if not c["passed"]}
    control_failures = {c["name"] for c in control_report["checks"] if not c["passed"]}
    assert lead_failures == control_failures, (lead_failures, control_failures)
    assert lead_report["all_passed"] == control_report["all_passed"] is True
    assert lead_report["overall_score"] == pytest.approx(control_report["overall_score"], abs=0.5)

    # Every picture check measures the same window in both clips, so the
    # leader must not move a single one of them.
    window_checks = ("brightness", "contrast", "saturation", "color_balance", "temporal_motion")
    lead_checks = {c["name"]: c for c in lead_report["checks"]}
    control_checks = {c["name"]: c for c in control_report["checks"]}
    for name in window_checks:
        assert lead_checks[name]["score"] == pytest.approx(control_checks[name]["score"], abs=0.5), name

    # The leader is skipped, and the picture after it is what gets judged.
    framing = lead_checks["framing"]
    assert framing["passed"] is True
    assert framing["details"]["window_start_seconds"] == pytest.approx(lead_frames / 12, abs=0.15)

    lead_checkpoint = video_release_checkpoint(lead, output_dir=str(tmp_path / f"lead-review-{lead_frames}"))
    control_checkpoint = video_release_checkpoint(control, output_dir=str(tmp_path / f"ctrl-review-{lead_frames}"))
    assert lead_checkpoint["success"] is control_checkpoint["success"] is True


@needs_ffmpeg
@pytest.mark.parametrize("fit_mode", ["crop", "blur", "reframe"])
def test_resize_16x9_to_9x16_fill_modes_have_no_black_bars(tmp_path: Path, fit_mode: str) -> None:
    src = _make_16x9_clip(tmp_path / "wide.mp4")
    out = tmp_path / f"out_{fit_mode}.mp4"
    res = resize(src, aspect_ratio="9:16", quality="low", output_path=str(out), fit_mode=fit_mode)
    info = probe(res.output_path)
    assert (info.width, info.height) == (1080, 1920)
    cw, ch, _x, _y = _cropdetect_box(res.output_path)
    assert cw >= 1072 and ch >= 1912, (fit_mode, cw, ch)


@needs_ffmpeg
def test_resize_defaults_to_full_frame_crop_on_9x16(tmp_path: Path) -> None:
    src = _make_16x9_clip(tmp_path / "wide.mp4")
    out = tmp_path / "default_916.mp4"
    resize(src, aspect_ratio="9:16", quality="low", output_path=str(out))
    _cw, ch, _x, _y = _cropdetect_box(str(out))
    assert ch >= 1912


@needs_ffmpeg
def test_resize_reframe_tracks_offcenter_activity(tmp_path: Path) -> None:
    src = tmp_path / "offcenter.mp4"
    # Dark frame with bright moving box only on the far right (x=480..620 in 640x360)
    _ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "color=c=0x101010:s=640x360:r=10:d=1.0",
        "-vf",
        "drawbox=x='480+10*sin(t*6)':y=60:w=120:h=240:color=0xffaa00:t=fill",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        str(src),
    )
    out = tmp_path / "reframed.mp4"
    resize(str(src), aspect_ratio="9:16", quality="low", output_path=str(out), fit_mode="reframe")
    frame = _ffmpeg("-i", str(out), "-frames:v", "1", "-pix_fmt", "gray", "-f", "rawvideo", "pipe:1")
    assert max(frame) > 100


@needs_ffmpeg
def test_release_checkpoint_fails_padded_vertical_with_named_reason(tmp_path: Path) -> None:
    src = _make_16x9_clip(tmp_path / "wide.mp4")
    padded = tmp_path / "padded_916.mp4"
    resize(src, aspect_ratio="9:16", quality="low", output_path=str(padded), fit_mode="pad")
    res = video_release_checkpoint(str(padded), output_dir=str(tmp_path / "review"))
    assert res["success"] is False
    msg = res["error"]["message"].lower()
    assert "padding" in msg or "letterbox" in msg
    assert "non-native vertical" in msg
    assert "consider increasing saturation" not in msg


@needs_ffmpeg
def test_brand_dark_accent_video_passes_default_release_gate(tmp_path: Path) -> None:
    clip = tmp_path / "brand_dark.mp4"
    vf = ",".join(
        [
            "drawbox=x=0:y=0:w=1080:h=1920:color=0x262626:t=fill",
            "drawbox=x=80:y=160:w=920:h=1500:color=0x323232:t=fill",
            "drawbox=x=140:y=260:w=520:h=90:color=0x38bdf8:t=fill",
            "drawbox=x=140:y=390:w=520:h=90:color=0xf59e0b:t=fill",
            "drawbox=x='140+30*sin(t*4)':y=540:w=760:h=360:color=0xe5e5e5:t=fill",
        ]
    )
    _ffmpeg(
        "-f",
        "lavfi",
        "-i",
        "color=c=0x262626:s=1080x1920:d=1.5:r=10",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:duration=1.5",
        "-vf",
        vf,
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(clip),
    )
    qc = quality_check(str(clip))
    sat = next(c for c in qc["checks"] if c["name"] == "saturation")
    assert sat["passed"] is True and sat["details"].get("brand_dark_accent_chroma") is True
    report = assert_quality(str(clip))
    assert report["gate_passed"] is True


def test_direct_plan_probes_whisper_before_rendering(tmp_path: Path, monkeypatch) -> None:
    src = tmp_path / "src.mp4"
    src.write_bytes(b"fixture")
    out = tmp_path / "out.mp4"
    monkeypatch.setattr(
        executor, "probe", lambda _: {"duration": 30.0, "width": 1920, "height": 1080, "has_audio": True}
    )
    monkeypatch.setattr(
        executor,
        "_probe_whisper_status",
        lambda model="base": {
            "backend": "whisper",
            "whisper_installed": False,
            "model_cached": False,
            "offline": False,
        },
    )
    res = video_direct(str(src), "make it 10s vertical with captions", output_path=str(out))
    assert res["success"] is False
    assert res["error"]["code"] == "missing_whisper"
    assert "transcribe" in res["error"]["message"].lower()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["src.mp4"]


def test_direct_failed_apply_cleans_leftovers_so_retry_succeeds(tmp_path: Path, monkeypatch) -> None:
    src = tmp_path / "src.mp4"
    src.write_bytes(b"fixture")
    out = tmp_path / "out.mp4"
    monkeypatch.setattr(
        executor, "probe", lambda _: {"duration": 30.0, "width": 1920, "height": 1080, "has_audio": True}
    )
    monkeypatch.setattr(
        executor,
        "_probe_whisper_status",
        lambda model="base": {"backend": "whisper", "whisper_installed": True, "model_cached": True, "offline": False},
    )
    plan = video_direct(str(src), "make it vertical with captions", output_path=str(out))["plan"]

    attempt = {"n": 0}

    def run_step(tool: str, args: dict) -> dict:
        if tool == "video_resize":
            Path(args["output_path"]).write_bytes(b"resized")
            return {"success": True, "output_path": args["output_path"]}
        if tool == "video_ai_transcribe":
            attempt["n"] += 1
            if attempt["n"] == 1:
                return {
                    "success": False,
                    "error": {"type": "network_error", "code": "whisper_download_failed", "message": "dns fail"},
                }
            Path(args["output_srt"]).write_text("1\n00:00:00,000 --> 00:00:01,000\nHi\n", encoding="utf-8")
            return {
                "success": True,
                "transcript": "Hi",
                "segments": [{"start": 0, "end": 1, "text": "Hi"}],
                "output_srt": args["output_srt"],
            }
        Path(args["output_path"]).write_bytes(b"final")
        return {"success": True, "output_path": args["output_path"]}

    monkeypatch.setattr(executor, "_run_step", run_step)
    failed = video_direct_apply(plan, confirm=True)
    assert failed["success"] is False
    step1_file = Path(plan["steps"][0]["args"]["output_path"])
    assert not step1_file.exists()

    # Retry WITHOUT --overwrite succeeds cleanly (no output_exists on own leftover).
    retried = video_direct_apply(plan, confirm=True)
    assert retried["success"] is True, retried
    assert out.is_file()


def test_whisper_download_network_error_names_host_without_bad_flags() -> None:
    class FakeWhisper:
        _MODELS: ClassVar[dict[str, str]] = {"base": "https://openaipublic.azureedge.net/main/whisper/models/base.pt"}

        @staticmethod
        def load_model(_name: str):
            raise urllib.error.URLError("[Errno -3] Temporary failure in name resolution")

    with pytest.raises(MCPVideoError) as exc:
        _load_whisper_model(FakeWhisper(), "base")
    assert exc.value.code == "whisper_download_failed"
    assert "openaipublic.azureedge.net" in str(exc.value)
    with retry_context("direct", cli=True):
        msg = retry_message(str(exc.value), exc.value.code)
    assert "corrected flags" not in msg
    assert "restore network access" in msg


@needs_ffmpeg
def test_repurpose_tiktok_full_frame_with_captions_and_end_card(tmp_path: Path) -> None:
    src = _make_16x9_clip(tmp_path / "wide.mp4", duration=2.0)
    srt = tmp_path / "captions.srt"
    srt.write_text("1\n00:00:00,100 --> 00:00:01,800\nHello vertical world\n", encoding="utf-8")
    out_dir = tmp_path / "pkg"
    res = repurpose(
        src,
        output_dir=str(out_dir),
        platforms=["tiktok"],
        include_release_checkpoint=True,
        captions_srt=str(srt),
    )
    assert res["success"] is True
    tt = res["variants"][0]
    assert tt["rendered_blocks"] == ["captions-bounce", "tiktok-follow"]
    assert tt["captions"]["rendered"] is True
    assert tt["release_checkpoint"]["quality"]["gate_passed"] is True
    info = probe(tt["output_path"])
    assert (info.width, info.height) == (1080, 1920)
    _cw, ch, _x, _y = _cropdetect_box(tt["output_path"])
    assert ch >= 1912


@needs_ffmpeg
def test_cli_info_accepts_dash_i_and_positional(tmp_path: Path) -> None:
    src = _make_16x9_clip(tmp_path / "clip.mp4", duration=0.5, size="160x90")
    parser = build_parser()
    assert parser.parse_args(["info", "-i", src]).input == src
    assert parser.parse_args(["info", src]).input == src
    assert parser.parse_args(["info", "--exact", "-i", src]).input == src
    assert parser.parse_args(["video-ai-transcribe", "-i", src]).input == src
    assert parser.parse_args(["resize", "-i", src, "-a", "9:16", "--fill-mode", "blur"]).fit_mode == "blur"
    with pytest.raises(SystemExit):
        parser.parse_args(["info"])
    with pytest.raises(SystemExit):
        parser.parse_args(["info", src, "-i", src])


def _stub_passing_non_framing_checks(monkeypatch, guardrails_cls) -> None:
    from kinocut.quality_guardrail_types import QualityReport

    monkeypatch.setattr(
        guardrails_cls,
        "check_brightness",
        lambda self, _v: QualityReport("brightness", True, 100.0, "ok"),
    )
    monkeypatch.setattr(
        guardrails_cls,
        "check_contrast",
        lambda self, _v: QualityReport("contrast", True, 100.0, "ok"),
    )
    monkeypatch.setattr(
        guardrails_cls,
        "check_saturation",
        lambda self, _v: QualityReport("saturation", True, 100.0, "ok"),
    )
    monkeypatch.setattr(
        guardrails_cls,
        "check_audio_levels",
        lambda self, _v: QualityReport("audio_levels", True, 100.0, "ok", {"has_audio": True}),
    )
    monkeypatch.setattr(
        guardrails_cls,
        "check_color_balance",
        lambda self, _v: QualityReport("color_balance", True, 100.0, "ok"),
    )
    monkeypatch.setattr(
        guardrails_cls,
        "check_motion",
        lambda self, _v: QualityReport("temporal_motion", True, 100.0, "ok"),
    )


@pytest.mark.parametrize(
    ("returncode", "stderr"),
    [
        (1, "Unknown filter cropdetect"),
        (1, "crop=1080:1920:0:0\nConversion failed!"),
        (0, ""),
        (0, "frame=24 fps=24.0 q=0.0 size=N/A"),
        (0, "crop=0:0:0:0"),
        (0, "crop=-318:-238:320:240"),
        (0, "crop=5000:5000:0:0"),
    ],
)
def test_framing_fails_closed_on_cropdetect_exit_or_invalid_output(
    tmp_path: Path, monkeypatch, returncode: int, stderr: str
) -> None:
    from types import SimpleNamespace

    from kinocut import quality_framing
    from kinocut.quality_guardrails import VisualQualityGuardrails

    clip = tmp_path / "sample.mp4"
    clip.write_bytes(b"fixture")
    monkeypatch.setattr(quality_framing, "probe", lambda _v: SimpleNamespace(width=1080, height=1920))
    monkeypatch.setattr(
        quality_framing.subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(["ffmpeg"], returncode, "", stderr),
    )

    if stderr != "crop=5000:5000:0:0":
        with pytest.raises((ProcessingError, RuntimeError)):
            quality_framing._run_cropdetect(str(clip))

    measured = quality_framing.measure_framing(str(clip))
    assert "_error" in measured
    assert "active_area_fraction" not in measured
    assert "is_padded_vertical" not in measured

    guardrails = VisualQualityGuardrails()
    framing = guardrails.check_framing(str(clip))
    assert framing.passed is False
    assert framing.score == 0.0
    assert "unavailable" in framing.message.lower()
    assert framing.details.get("diagnostic")

    _stub_passing_non_framing_checks(monkeypatch, VisualQualityGuardrails)
    with pytest.raises(MCPVideoError) as exc:
        assert_quality(str(clip), min_score=0.0, require_audio=False)
    assert exc.value.code == "quality_gate_failed"
    assert "unavailable" in str(exc.value).lower()


def test_framing_fails_closed_on_timeout_and_empty_boxes(tmp_path: Path, monkeypatch) -> None:
    from types import SimpleNamespace

    from kinocut import quality_framing
    from kinocut.quality_guardrails import VisualQualityGuardrails

    clip = tmp_path / "sample.mp4"
    clip.write_bytes(b"fixture")
    monkeypatch.setattr(quality_framing, "probe", lambda _v: SimpleNamespace(width=1080, height=1920))
    _stub_passing_non_framing_checks(monkeypatch, VisualQualityGuardrails)

    def _timeout(*_a, **_kw):
        raise subprocess.TimeoutExpired(["ffmpeg"], 30)

    monkeypatch.setattr(quality_framing.subprocess, "run", _timeout)
    measured = quality_framing.measure_framing(str(clip))
    assert measured["_error"]["stage"] == "ffmpeg_cropdetect"
    assert "timed out" in measured["_error"]["message"]
    assert VisualQualityGuardrails().check_framing(str(clip)).passed is False
    with pytest.raises(MCPVideoError, match="unavailable"):
        assert_quality(str(clip), min_score=0.0, require_audio=False)

    monkeypatch.setattr(quality_framing, "_run_cropdetect", lambda *_a, **_kw: [])
    measured_empty = quality_framing.measure_framing(str(clip))
    assert "_error" in measured_empty
    assert VisualQualityGuardrails().check_framing(str(clip)).passed is False
    with pytest.raises(MCPVideoError, match="unavailable"):
        assert_quality(str(clip), min_score=0.0, require_audio=False)


def test_framing_fails_closed_on_probe_errors_and_measure_exceptions(tmp_path: Path, monkeypatch) -> None:
    from types import SimpleNamespace

    from kinocut import quality_framing, quality_guardrail_checks
    from kinocut.quality_guardrails import VisualQualityGuardrails

    clip = tmp_path / "sample.mp4"
    clip.write_bytes(b"fixture")
    _stub_passing_non_framing_checks(monkeypatch, VisualQualityGuardrails)

    monkeypatch.setattr(quality_framing, "probe", lambda _v: (_ for _ in ()).throw(RuntimeError("probe boom")))
    measured_err = quality_framing.measure_framing(str(clip))
    assert measured_err["_error"]["stage"] == "ffprobe_geometry"
    assert VisualQualityGuardrails().check_framing(str(clip)).passed is False
    with pytest.raises(MCPVideoError, match="unavailable"):
        assert_quality(str(clip), min_score=0.0, require_audio=False)

    monkeypatch.setattr(quality_framing, "probe", lambda _v: SimpleNamespace(width=0, height=0))
    measured_zero = quality_framing.measure_framing(str(clip))
    assert measured_zero["_error"]["stage"] == "ffprobe_geometry"
    assert VisualQualityGuardrails().check_framing(str(clip)).passed is False
    with pytest.raises(MCPVideoError, match="unavailable"):
        assert_quality(str(clip), min_score=0.0, require_audio=False)

    monkeypatch.setattr(
        quality_guardrail_checks,
        "measure_framing",
        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("unexpected")),
    )
    with pytest.raises(MCPVideoError, match="Quality gate failed"):
        assert_quality(str(clip), min_score=0.0, require_audio=False)

    monkeypatch.setattr(VisualQualityGuardrails, "_measure_framing", lambda self, _v: {})
    assert VisualQualityGuardrails().check_framing(str(clip)).passed is False
    with pytest.raises(MCPVideoError, match="Quality gate failed"):
        assert_quality(str(clip), min_score=0.0, require_audio=False)

    monkeypatch.setattr(
        VisualQualityGuardrails,
        "_measure_framing",
        lambda self, _v: {
            "frame_width": 1080,
            "frame_height": 1920,
            "active_width": 0,
            "active_height": 0,
            "active_area_fraction": 0.0,
            "letterbox_fraction": 0.0,
            "pillarbox_fraction": 0.0,
            "all_black": True,
        },
    )
    assert VisualQualityGuardrails().check_framing(str(clip)).passed is False
    with pytest.raises(MCPVideoError, match="Quality gate failed"):
        assert_quality(str(clip), min_score=0.0, require_audio=False)
