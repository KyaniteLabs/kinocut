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
from kinocut.errors import MCPVideoError, retry_context, retry_message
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
