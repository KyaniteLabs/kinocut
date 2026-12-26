"""Tests for AI-powered video features.

These tests use optional dependencies and gracefully skip if not installed.
"""

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import types
import urllib.request
from pathlib import Path
from unittest.mock import patch

# Add parent directory to path for direct execution
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
from mcp_video.errors import InputFileError, MCPVideoError


def has_ffmpeg() -> bool:
    return shutil.which("ffmpeg") is not None


def has_ffprobe() -> bool:
    return shutil.which("ffprobe") is not None


requires_ffmpeg = pytest.mark.skipif(not has_ffmpeg(), reason="FFmpeg not installed")

requires_ffprobe = pytest.mark.skipif(not has_ffprobe(), reason="FFprobe not installed")


# ---------------------------------------------------------------------------
# ai_remove_silence Tests
# ---------------------------------------------------------------------------


def create_video_with_silence(output_path: str, duration: float = 5) -> str:
    """Create test video with silent audio section.

    Creates a video with:
    - 2 seconds of sine wave audio
    - 1 second of silence
    - 2 seconds of sine wave audio
    """
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"color=c=blue:s=320x240:d={duration}",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=1000:duration=2",
        "-f",
        "lavfi",
        "-i",
        "anullsrc=r=44100:cl=mono",  # silence
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=1000:duration=2",
        "-filter_complex",
        "[1:a][2:a][3:a]concat=n=3:v=0:a=1[a]",
        "-map",
        "0:v",
        "-map",
        "[a]",
        "-pix_fmt",
        "yuv420p",
        "-shortest",
        output_path,
    ]
    subprocess.run(cmd, capture_output=True, check=True)
    return output_path


def get_video_duration(video_path: str) -> float:
    """Get video duration using ffprobe."""
    probe_cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        video_path,
    ]
    result = subprocess.run(probe_cmd, capture_output=True, text=True, check=True)
    return float(result.stdout.strip())


@requires_ffmpeg
@requires_ffprobe
def test_remove_silence_missing_file():
    """Test that ai_remove_silence raises InputFileError for missing video."""
    from mcp_video.ai_engine import ai_remove_silence

    with tempfile.TemporaryDirectory() as tmpdir:
        nonexistent_video = os.path.join(tmpdir, "nonexistent.mp4")
        output_video = os.path.join(tmpdir, "output.mp4")

        with pytest.raises(InputFileError, match="Input file error"):
            ai_remove_silence(nonexistent_video, output_video)


# ---------------------------------------------------------------------------
# ai_transcribe Tests
# ---------------------------------------------------------------------------


def create_video_with_speech(output_path: str) -> str:
    """Create test video with synthetic speech audio."""
    # Create a simple video with sine wave that simulates speech
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "lavfi",
        "-i",
        "color=c=green:s=320x240:d=3",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:duration=3",
        "-pix_fmt",
        "yuv420p",
        "-shortest",
        output_path,
    ]
    subprocess.run(cmd, capture_output=True, check=True)
    return output_path


@pytest.fixture
def skip_if_no_whisper():
    """Skip test if whisper is not installed."""
    if importlib.util.find_spec("whisper") is None:
        pytest.skip("Whisper not installed, skipping test")


@pytest.fixture
def sample_speech_video():
    """Create a temporary video with synthetic audio."""
    with tempfile.TemporaryDirectory() as tmpdir:
        video_path = os.path.join(tmpdir, "input.mp4")
        create_video_with_speech(video_path)
        yield video_path


class TestTranscription:
    """Tests for ai_transcribe function."""

    def test_transcribe_missing_whisper_dependency(self, monkeypatch):
        """Missing Whisper should raise a structured dependency error."""
        import builtins

        real_import = builtins.__import__

        def mock_import(name, *args, **kwargs):
            if name == "whisper":
                raise ImportError("No module named 'whisper'")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", mock_import)

        from mcp_video.ai_engine import ai_transcribe

        with pytest.raises(MCPVideoError, match="Whisper not installed") as exc_info:
            ai_transcribe("video.mp4")

        assert exc_info.value.error_type == "dependency_error"
        assert exc_info.value.code == "missing_whisper"

    def test_transcribe_ffmpeg_extraction_failure(self, monkeypatch, skip_if_no_whisper, sample_video):
        """FFmpeg extraction failure should surface as ProcessingError."""
        from mcp_video.ai_engine import ai_transcribe
        from mcp_video.errors import ProcessingError

        monkeypatch.setattr(
            "mcp_video.ai_engine.subprocess.run", lambda *a, **k: type("R", (), {"returncode": 1, "stderr": "boom"})()
        )

        with pytest.raises(ProcessingError, match="FFmpeg processing failed"):
            ai_transcribe(sample_video)

    def test_transcribe_with_srt_output(self, monkeypatch, sample_speech_video):
        """Test that SRT file is created when output_srt is provided."""
        from mcp_video.ai_engine import ai_transcribe

        class FakeWhisperModel:
            def transcribe(self, _audio_path, **_options):
                return {
                    "text": "hello launch",
                    "language": "en",
                    "segments": [{"start": 0.0, "end": 1.0, "text": "hello launch"}],
                }

        fake_whisper = types.SimpleNamespace(load_model=lambda _model: FakeWhisperModel())
        monkeypatch.setitem(sys.modules, "whisper", fake_whisper)

        with tempfile.TemporaryDirectory() as tmpdir:
            output_srt = os.path.join(tmpdir, "output.srt")

            ai_transcribe(
                sample_speech_video,
                output_srt=output_srt,
                model="tiny",
            )

            # SRT file should exist
            assert os.path.exists(output_srt), "SRT file should be created"

            # SRT file should have content
            srt_content = Path(output_srt).read_text(encoding="utf-8")
            assert len(srt_content) > 0, "SRT file should not be empty"


class TestSRTFormatting:
    """Tests for SRT formatting utilities."""

    def test_seconds_to_srt_time(self):
        """Test conversion of seconds to SRT time format."""
        from mcp_video.ffmpeg_helpers import _seconds_to_srt_time

        # Test various time values
        assert _seconds_to_srt_time(0) == "00:00:00,000"
        assert _seconds_to_srt_time(1.5) == "00:00:01,500"
        assert _seconds_to_srt_time(61.123) == "00:01:01,122"  # Float precision
        assert _seconds_to_srt_time(3661.999) == "01:01:01,998"  # Float precision

    def test_format_srt_skips_empty_text(self):
        """Test that segments with empty text are skipped."""
        from mcp_video.ai_engine import _format_srt

        segments = [
            {"start": 0.0, "end": 2.0, "text": "Valid text"},
            {"start": 2.0, "end": 3.0, "text": "   "},  # Empty/whitespace
            {"start": 3.0, "end": 4.0, "text": "More text"},
        ]
        result = _format_srt(segments)

        # Should only have entries for non-empty text
        assert result.count("Valid text") == 1
        assert result.count("More text") == 1
        # Second segment should be skipped, so only 2 entries total
        assert result.count("-->") == 2


def test_ai_scene_detect_missing_file_does_not_create_parent_dir(tmp_path, monkeypatch):
    """AI scene detection validates input before shared ffprobe helper can touch paths."""
    from mcp_video.ai_engine import ai_scene_detect

    missing_video = tmp_path / "missing" / "video.mp4"
    monkeypatch.setattr("mcp_video.ai_engine._standard_scene_detect", lambda *_args, **_kwargs: [])
    imagehash_module = types.ModuleType("imagehash")
    pil_module = types.ModuleType("PIL")
    image_module = types.ModuleType("PIL.Image")
    pil_module.Image = image_module
    monkeypatch.setitem(sys.modules, "imagehash", imagehash_module)
    monkeypatch.setitem(sys.modules, "PIL", pil_module)
    monkeypatch.setitem(sys.modules, "PIL.Image", image_module)

    with pytest.raises(InputFileError):
        ai_scene_detect(str(missing_video), use_ai=True)

    assert not missing_video.parent.exists()


def test_ai_scene_detect_ai_mode_rejects_invalid_threshold(sample_video, monkeypatch):
    """AI mode should validate threshold before doing expensive frame extraction."""
    from mcp_video.ai_engine import ai_scene_detect

    imagehash_module = types.ModuleType("imagehash")
    image_module = types.ModuleType("PIL.Image")
    pil_module = types.ModuleType("PIL")
    pil_module.Image = image_module
    monkeypatch.setitem(sys.modules, "imagehash", imagehash_module)
    monkeypatch.setitem(sys.modules, "PIL", pil_module)
    monkeypatch.setitem(sys.modules, "PIL.Image", image_module)

    with pytest.raises(MCPVideoError, match="threshold"):
        ai_scene_detect(sample_video, threshold=5.0, use_ai=True)


def test_ai_scene_detect_caps_ai_frame_extraction_rate(tmp_path, monkeypatch):
    """Long AI scene scans should increase frame interval instead of extracting unbounded frames."""
    from mcp_video.ai_engine import ai_scene_detect
    from mcp_video.defaults import DEFAULT_FFMPEG_TIMEOUT
    from mcp_video.limits import MAX_AI_SCENE_FRAMES

    video = tmp_path / "video.mp4"
    video.write_bytes(b"fixture input; extraction command runner is mocked")

    imagehash_module = types.ModuleType("imagehash")
    image_module = types.ModuleType("PIL.Image")
    pil_module = types.ModuleType("PIL")
    pil_module.Image = image_module
    monkeypatch.setitem(sys.modules, "imagehash", imagehash_module)
    monkeypatch.setitem(sys.modules, "PIL", pil_module)
    monkeypatch.setitem(sys.modules, "PIL.Image", image_module)
    monkeypatch.setattr("mcp_video.ai_engine.scene._run_ffprobe_json", lambda _path: {"format": {"duration": "1200"}})

    seen_cmds = []

    def fake_run(cmd, *, timeout):
        assert timeout == DEFAULT_FFMPEG_TIMEOUT
        assert cmd[cmd.index("-i") + 1] == str(video)
        seen_cmds.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr("mcp_video.ai_engine.scene._run_command", fake_run)

    assert ai_scene_detect(str(video), threshold=0.3, use_ai=True) == []

    vf_arg = seen_cmds[0][seen_cmds[0].index("-vf") + 1]
    expected_interval = 1200 / MAX_AI_SCENE_FRAMES
    assert vf_arg.startswith(f"fps=1/{expected_interval}")


def test_ai_scene_detect_ai_mode_returns_json_safe_hash_diffs(tmp_path, monkeypatch):
    """Perceptual hash results should not leak NumPy scalars into JSON responses."""
    import json
    import numpy as np

    from mcp_video.ai_engine import ai_scene_detect
    from mcp_video.defaults import DEFAULT_FFMPEG_TIMEOUT

    video = tmp_path / "video.mp4"
    video.write_bytes(b"fixture input; extraction command runner is mocked")

    class FakeHash:
        def __init__(self, value: int):
            self.value = value

        def __sub__(self, other):
            return np.int64(abs(self.value - other.value))

    imagehash_module = types.ModuleType("imagehash")
    hash_values = iter([FakeHash(0), FakeHash(42)])
    imagehash_module.phash = lambda _img: next(hash_values)
    image_module = types.ModuleType("PIL.Image")
    seen_images = []

    def fake_open(path):
        seen_images.append(path)
        return object()

    image_module.open = fake_open
    pil_module = types.ModuleType("PIL")
    pil_module.Image = image_module
    monkeypatch.setitem(sys.modules, "imagehash", imagehash_module)
    monkeypatch.setitem(sys.modules, "PIL", pil_module)
    monkeypatch.setitem(sys.modules, "PIL.Image", image_module)
    monkeypatch.setattr("mcp_video.ai_engine.scene._run_ffprobe_json", lambda _path: {"format": {"duration": "1"}})

    def fake_run(cmd, *, timeout):
        assert timeout == DEFAULT_FFMPEG_TIMEOUT
        assert cmd[cmd.index("-i") + 1] == str(video)
        frame_pattern = Path(cmd[-1])
        frame_pattern.parent.mkdir(parents=True, exist_ok=True)
        (frame_pattern.parent / "frame_0001.jpg").write_bytes(b"one")
        (frame_pattern.parent / "frame_0002.jpg").write_bytes(b"two")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr("mcp_video.ai_engine.scene._run_command", fake_run)

    scenes = ai_scene_detect(str(video), threshold=0.3, use_ai=True)

    assert scenes == [{"timestamp": 0.5, "frame": None, "hash_diff": 42}]
    json.dumps({"scenes": scenes})


def test_require_audio_stream_propagates_probe_errors(monkeypatch):
    from mcp_video.ai_engine.spatial import _require_audio_stream
    from mcp_video.errors import ProcessingError

    expected = ProcessingError("ffprobe video.mp4", 1, "corrupt input")
    monkeypatch.setattr("mcp_video.ai_engine.spatial._run_ffprobe_json", lambda _video: (_ for _ in ()).throw(expected))

    with pytest.raises(ProcessingError, match="FFmpeg processing failed"):
        _require_audio_stream("video.mp4")


@requires_ffmpeg
def test_spatial_audio_rejects_video_without_audio(sample_video_no_audio, tmp_path):
    """Spatial audio should fail clearly before FFmpeg pan filters when audio is absent."""
    from mcp_video.ai_engine import audio_spatial

    with pytest.raises(MCPVideoError, match="audio stream"):
        audio_spatial(
            sample_video_no_audio,
            str(tmp_path / "out.mp4"),
            [{"time": 0, "azimuth": 0, "elevation": 0}],
        )


# ---------------------------------------------------------------------------
# ai_color_grade Tests
# ---------------------------------------------------------------------------


class TestColorGrade:
    """Tests for ai_color_grade function."""

    @requires_ffmpeg
    def test_color_grade_all_styles(self):
        """Test that all style presets work."""
        from mcp_video.ai_engine import ai_color_grade

        with tempfile.TemporaryDirectory() as tmpdir:
            input_video = os.path.join(tmpdir, "input.mp4")

            # Create test video
            cmd = [
                "ffmpeg",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "color=c=green:s=320x240:d=1",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=1000:duration=1",
                "-pix_fmt",
                "yuv420p",
                "-shortest",
                input_video,
            ]
            subprocess.run(cmd, capture_output=True, check=True)

            # Test each style preset
            for style in ["cinematic", "vintage", "warm", "cool", "dramatic", "auto"]:
                output_video = os.path.join(tmpdir, f"output_{style}.mp4")
                result = ai_color_grade(input_video, output_video, style=style)
                assert os.path.exists(result), f"Output not created for style: {style}"
                assert os.path.getsize(result) > 0, f"Output is empty for style: {style}"

    def test_reference_color_analysis_failure_is_an_error_not_a_neutral_grade(self):
        """A failed analysis must not report a successful match that graded nothing."""
        from mcp_video.ai_engine.color import _match_reference_colors
        from mcp_video.errors import MCPVideoError

        with pytest.raises(MCPVideoError) as exc:
            _match_reference_colors("/nonexistent/input.mp4", "/nonexistent/reference.mp4")
        assert exc.value.code == "reference_match_failed"
        assert exc.value.error_type == "processing_error"

    @requires_ffmpeg
    def test_reference_match_actually_moves_the_colours_toward_the_reference(self):
        """The stats regex never matched real FFmpeg output, so matching was a permanent no-op."""
        from mcp_video.ai_engine.color import _match_reference_colors

        with tempfile.TemporaryDirectory() as tmpdir:
            blue = os.path.join(tmpdir, "blue.mp4")
            red = os.path.join(tmpdir, "red.mp4")
            for path, colour in ((blue, "blue"), (red, "red")):
                subprocess.run(
                    [
                        "ffmpeg",
                        "-y",
                        "-loglevel",
                        "error",
                        "-f",
                        "lavfi",
                        "-i",
                        f"color=c={colour}:s=64x64:d=0.3:r=10",
                        "-pix_fmt",
                        "yuv420p",
                        path,
                    ],
                    check=True,
                )
            params = _match_reference_colors(blue, red)

        # A blue source matched to a red reference needs more red and less blue than unity.
        assert params["red"] > 1.3
        assert params["blue"] < 0.8

    @requires_ffmpeg
    def test_color_grade_invalid_style(self):
        """Unknown styles raise instead of silently grading with `auto`."""
        from mcp_video.ai_engine import ai_color_grade

        with tempfile.TemporaryDirectory() as tmpdir:
            input_video = os.path.join(tmpdir, "input.mp4")
            output_video = os.path.join(tmpdir, "output.mp4")

            # Create test video
            cmd = [
                "ffmpeg",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "color=c=gray:s=320x240:d=1",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=1000:duration=1",
                "-pix_fmt",
                "yuv420p",
                "-shortest",
                input_video,
            ]
            subprocess.run(cmd, capture_output=True, check=True)

            with pytest.raises(MCPVideoError, match="Unknown color grade style"):
                ai_color_grade(input_video, output_video, style="invalid_style")
            assert not os.path.exists(output_video), "No output should be written for an invalid style"


# =============================================================================
# Spatial Audio Tests
# =============================================================================


def create_stereo_video(output_path):
    """Create video with stereo audio."""
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "lavfi",
        "-i",
        "color=c=orange:s=320x240:d=5",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=1000:duration=5",
        "-ac",
        "2",  # stereo
        "-pix_fmt",
        "yuv420p",
        "-shortest",
        output_path,
    ]
    subprocess.run(cmd, capture_output=True, check=True)
    return output_path


def get_audio_channels(video_path):
    """Get audio channel count."""
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "a:0",
        "-show_entries",
        "stream=channels",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        video_path,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    return int(result.stdout.strip())


@requires_ffmpeg
@requires_ffprobe
def test_spatial_audio():
    """Test 3D spatial audio positioning."""
    from mcp_video.ai_engine import audio_spatial

    with tempfile.TemporaryDirectory() as tmpdir:
        input_video = os.path.join(tmpdir, "input.mp4")
        output_video = os.path.join(tmpdir, "output.mp4")

        create_stereo_video(input_video)

        # Test simple spatial positioning
        positions = [
            {"time": 0, "azimuth": -45, "elevation": 0},  # left
            {"time": 2.5, "azimuth": 0, "elevation": 30},  # center, up
            {"time": 5, "azimuth": 45, "elevation": 0},  # right
        ]

        result = audio_spatial(input_video, output_video, positions, method="simple")

        assert os.path.exists(result), "Output not created"
        channels = get_audio_channels(result)
        print(f"✓ Spatial audio created: {channels} channels")
        print(f"✓ Positions applied: {len(positions)} keyframes")


@requires_ffmpeg
def test_spatial_audio_invalid_method():
    """Test that spatial audio raises ValueError for invalid method."""
    from mcp_video.ai_engine import audio_spatial

    with tempfile.TemporaryDirectory() as tmpdir:
        input_video = os.path.join(tmpdir, "input.mp4")
        output_video = os.path.join(tmpdir, "output.mp4")

        create_stereo_video(input_video)

        positions = [{"time": 0, "azimuth": 0, "elevation": 0}]

        with pytest.raises(MCPVideoError, match="Method must be one of"):
            audio_spatial(input_video, output_video, positions, method="invalid")


@requires_ffmpeg
def test_spatial_audio_empty_positions():
    """Test that spatial audio raises ValueError for empty positions."""
    from mcp_video.ai_engine import audio_spatial

    with tempfile.TemporaryDirectory() as tmpdir:
        input_video = os.path.join(tmpdir, "input.mp4")
        output_video = os.path.join(tmpdir, "output.mp4")

        create_stereo_video(input_video)

        with pytest.raises(MCPVideoError, match="At least one position must be provided"):
            audio_spatial(input_video, output_video, [])

    # Linear interpolation: 1.0 - (45/90)*0.3 = 1.0 - 0.15 = 0.85


# ---------------------------------------------------------------------------
# ai_upscale Tests
# ---------------------------------------------------------------------------


def create_low_res_video(output_path, resolution="160x120"):
    """Create low-res test video."""
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"color=c=red:s={resolution}:d=2",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=1000:duration=2",
        "-pix_fmt",
        "yuv420p",
        "-shortest",
        output_path,
    ]
    subprocess.run(cmd, capture_output=True)
    return output_path


def get_video_resolution(video_path):
    """Get video resolution."""
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=width,height",
        "-of",
        "csv=s=x:p=0",
        video_path,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    return result.stdout.strip()


def realesrgan_installed():
    """Check if realesrgan is installed."""
    return importlib.util.find_spec("realesrgan") is not None


requires_realesrgan = pytest.mark.skipif(not realesrgan_installed(), reason="Real-ESRGAN not installed")


@requires_ffmpeg
@requires_ffprobe
@requires_realesrgan
def test_ai_upscale():
    """Test AI video upscaling with Real-ESRGAN."""
    from mcp_video.ai_engine import ai_upscale

    with tempfile.TemporaryDirectory() as tmpdir:
        input_video = os.path.join(tmpdir, "input.mp4")
        output_video = os.path.join(tmpdir, "output.mp4")

        create_low_res_video(input_video, "160x120")
        input_res = get_video_resolution(input_video)
        print(f"Input resolution: {input_res}")

        result = ai_upscale(input_video, output_video, scale=2)

        output_res = get_video_resolution(output_video)
        print(f"Output resolution: {output_res}")
        print(f"✓ Upscaled from {input_res} to {output_res}")

        # Verify output file exists
        assert os.path.exists(result), "Output file should exist"
        assert os.path.exists(output_video), "Output video should exist"


@requires_ffmpeg
def test_ai_upscale_import_error_message_mentions_opencv_contrib(sample_video, tmp_path):
    """ImportError fallback should point users to the supported OpenCV package."""
    from mcp_video.ai_engine import ai_upscale

    output_video = str(tmp_path / "output.mp4")

    with (
        patch("mcp_video.ai_engine.upscale._ai_upscale_opencv", side_effect=ImportError),
        pytest.raises(MCPVideoError, match="opencv-contrib-python"),
    ):
        ai_upscale(sample_video, output_video, scale=2)


@requires_ffmpeg
def test_ai_stem_separation_missing_demucs_dependency(monkeypatch, sample_video, tmp_path):
    """Missing Demucs should raise a structured dependency error."""
    import builtins

    real_import = builtins.__import__

    def mock_import(name, *args, **kwargs):
        if name.startswith("demucs"):
            raise ImportError("No module named 'demucs'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", mock_import)

    from mcp_video.ai_engine import ai_stem_separation

    with pytest.raises(MCPVideoError, match="Demucs not installed") as exc_info:
        ai_stem_separation(sample_video, str(tmp_path))

    assert exc_info.value.error_type == "dependency_error"
    assert exc_info.value.code == "missing_demucs"


def test_ai_stem_separation_demucs_timeout(monkeypatch, sample_video, tmp_path):
    from mcp_video.ai_engine import ai_stem_separation
    from mcp_video.errors import ProcessingError

    fake_demucs = types.ModuleType("demucs")
    fake_separate = types.ModuleType("demucs.separate")
    fake_demucs.separate = fake_separate
    monkeypatch.setitem(sys.modules, "demucs", fake_demucs)
    monkeypatch.setitem(sys.modules, "demucs.separate", fake_separate)
    monkeypatch.setattr("mcp_video.ai_engine.stem._get_video_duration", lambda _path: 1.0)

    calls = []

    def fake_run(cmd, *args, **kwargs):
        calls.append(cmd)
        if os.path.basename(cmd[0]) in {"ffmpeg", "ffmpeg.exe"}:
            return subprocess.CompletedProcess(cmd, 0, "", "")
        raise subprocess.TimeoutExpired(cmd, timeout=kwargs.get("timeout"))

    monkeypatch.setattr(subprocess, "run", fake_run)

    with pytest.raises(ProcessingError, match="Demucs command timed out"):
        ai_stem_separation(sample_video, str(tmp_path))

    assert any(cmd[:3] == [sys.executable, "-m", "demucs.separate"] for cmd in calls)


@requires_ffmpeg
@pytest.mark.skipif(importlib.util.find_spec("demucs") is None, reason="Demucs not installed")
def test_ai_stem_separation_ffmpeg_extraction_failure(monkeypatch, sample_video, tmp_path):
    """Stem separation extraction failures should surface as ProcessingError."""
    from mcp_video.ai_engine import ai_stem_separation
    from mcp_video.errors import ProcessingError

    class FakeRun:
        returncode = 1
        stderr = "boom"

    monkeypatch.setattr("mcp_video.ai_engine.subprocess.run", lambda *a, **k: FakeRun())

    with pytest.raises(ProcessingError, match="FFmpeg processing failed"):
        ai_stem_separation(sample_video, str(tmp_path))


@requires_ffmpeg
@requires_realesrgan
def test_ai_upscale_invalid_scale():
    """Test ai_upscale with invalid scale parameter."""
    from mcp_video.ai_engine import ai_upscale

    with tempfile.TemporaryDirectory() as tmpdir:
        input_video = os.path.join(tmpdir, "input.mp4")
        create_low_res_video(input_video, "160x120")
        output_video = os.path.join(tmpdir, "output.mp4")

        with pytest.raises(MCPVideoError) as exc_info:
            ai_upscale(input_video, output_video, scale=3)  # Invalid scale

        assert "scale" in str(exc_info.value).lower()
        print(f"✓ Correctly raised MCPVideoError for invalid scale: {exc_info.value}")


class TestUpscaleHelpers:
    """Unit tests for extracted ai_upscale helpers."""

    def test_extract_frames_raises_when_no_frames(self, monkeypatch, tmp_path):
        from mcp_video.ai_engine.upscale import _extract_frames
        from mcp_video.errors import ProcessingError

        def fake_run_ffmpeg(cmd, timeout=None):
            return type("Result", (), {"returncode": 0, "stderr": ""})()

        monkeypatch.setattr("mcp_video.ai_engine.upscale._run_command", fake_run_ffmpeg)
        with pytest.raises(ProcessingError, match="No frames extracted"):
            _extract_frames("/fake/video.mp4", tmp_path)

    def test_reconstruct_video_with_audio(self, monkeypatch, tmp_path):
        from mcp_video.ai_engine.upscale import _reconstruct_video

        calls = []

        def fake_run_ffmpeg(cmd, timeout=None):
            calls.append(cmd)
            return type("Result", (), {"returncode": 0, "stderr": ""})()

        monkeypatch.setattr("mcp_video.ai_engine.upscale._run_command", fake_run_ffmpeg)
        frame_pattern = tmp_path / "frame_%04d.png"
        output = tmp_path / "out.mp4"
        _reconstruct_video(frame_pattern, output, 24.0, audio_source="/fake/audio.aac")

        cmd = calls[0]
        assert "/fake/audio.aac" in cmd
        assert "-c:a" in cmd
        assert "copy" in cmd
        assert "-shortest" not in cmd
        assert "0:v:0" in cmd
        assert "1:a:0" in cmd

    def test_init_opencv_sr_missing_module(self, monkeypatch):
        from mcp_video.ai_engine.upscale import _init_opencv_sr
        from mcp_video.errors import MCPVideoError

        class FakeCv2:
            pass

        monkeypatch.setitem(__import__("sys").modules, "cv2", FakeCv2())
        with pytest.raises(MCPVideoError, match="dnn_superres"):
            _init_opencv_sr(2, "/fake/model.pb")


# ---------------------------------------------------------------------------
# analyze_video Tests
# ---------------------------------------------------------------------------


def create_simple_video(output_path: str, duration: float = 3) -> str:
    """Create a minimal test video with audio."""
    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"color=c=red:s=320x240:d={duration}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={duration}",
        "-map",
        "0:v",
        "-map",
        "1:a",
        "-pix_fmt",
        "yuv420p",
        "-shortest",
        output_path,
    ]
    subprocess.run(cmd, capture_output=True, check=True)
    return output_path


@requires_ffmpeg
@requires_ffprobe
def test_analyze_video_no_transcript():
    """analyze_video returns metadata/scenes/audio/quality without Whisper."""
    from mcp_video.ai_engine import analyze_video

    with tempfile.TemporaryDirectory() as tmpdir:
        video = create_simple_video(str(Path(tmpdir) / "test.mp4"))
        result = analyze_video(video, include_transcript=False)

    assert result["success"] is True
    assert result["transcript"] is None

    meta = result["metadata"]
    assert meta["width"] == 320
    assert meta["height"] == 240
    assert meta["duration"] > 0

    # scenes list should be present (even if empty for a short clip)
    assert isinstance(result["scenes"], list)


def test_analyze_video_null_byte_path():
    """analyze_video raises InputFileError for null-byte paths."""
    from mcp_video.ai_engine import analyze_video

    with pytest.raises(InputFileError):
        analyze_video("path/with\x00null", include_transcript=False)


@requires_ffmpeg
@requires_ffprobe
def test_analyze_video_errors_are_non_fatal():
    """A sub-analysis failure does not abort the whole result."""
    from unittest.mock import patch
    from mcp_video.ai_engine import analyze_video

    with tempfile.TemporaryDirectory() as tmpdir:
        video = create_simple_video(str(Path(tmpdir) / "test.mp4"))

        with patch("mcp_video.quality_guardrails.quality_check", side_effect=RuntimeError("mock quality failure")):
            result = analyze_video(video, include_transcript=False)

    assert result["success"] is True
    assert result["quality"] is None
    quality_errors = [e for e in result["errors"] if e["section"] == "quality"]
    assert len(quality_errors) == 1
    assert "mock quality failure" in quality_errors[0]["error"]


@requires_ffmpeg
@requires_ffprobe
def test_analyze_video_extracts_colors_by_default(monkeypatch):
    """analyze_video should not swallow a NotImplemented colors placeholder."""
    from mcp_video.ai_engine import analyze_video

    with tempfile.TemporaryDirectory() as tmpdir:
        video = create_simple_video(str(Path(tmpdir) / "test.mp4"))
        result = analyze_video(video, include_transcript=False, include_scenes=False, include_audio=False)

    assert result["success"] is True
    assert result["colors"] is not None
    assert result["colors"]["colors"]
    assert not [error for error in result["errors"] if error["section"] == "colors"]


@requires_ffmpeg
@requires_ffprobe
def test_video_info_detailed_returns_representative_colors():
    """video_info_detailed should not advertise dominant_colors as an unimplemented None."""
    from mcp_video.effects_engine import video_info_detailed

    with tempfile.TemporaryDirectory() as tmpdir:
        video = create_simple_video(str(Path(tmpdir) / "test.mp4"))
        result = video_info_detailed(video)

    assert result["dominant_colors"]
    assert result["dominant_colors"][0].startswith("#")
    assert result["dominant_colors"][0] != "#000000"


def test_validate_analysis_output_paths_blocks_system_prefixes():
    """_validate_analysis_output_paths rejects writes to system directories."""
    from mcp_video.ai_engine import _validate_analysis_output_paths
    from mcp_video.errors import MCPVideoError

    with pytest.raises(MCPVideoError, match="escapes safe directory") as exc_info:
        _validate_analysis_output_paths(output_srt="/etc/passwd.srt", output_txt=None, output_md=None, output_json=None)
    assert exc_info.value.code == "unsafe_path"

    with pytest.raises(MCPVideoError, match="escapes safe directory"):
        _validate_analysis_output_paths(
            output_srt=None, output_txt="/usr/local/out.txt", output_md=None, output_json=None
        )

    with pytest.raises(MCPVideoError, match="escapes safe directory"):
        _validate_analysis_output_paths(output_srt=None, output_txt=None, output_md="/root/file.md", output_json=None)

    with pytest.raises(MCPVideoError, match="escapes safe directory"):
        _validate_analysis_output_paths(
            output_srt=None, output_txt=None, output_md=None, output_json="/var/log/out.json"
        )


def test_validate_analysis_output_paths_allows_safe_paths(tmp_path, monkeypatch):
    """_validate_analysis_output_paths allows normal user / tmp paths."""
    from mcp_video.ai_engine import _validate_analysis_output_paths

    monkeypatch.chdir(tmp_path)
    _validate_analysis_output_paths(
        output_srt=str(tmp_path / "transcript.srt"),
        output_txt=str(tmp_path / "out.txt"),
        output_md="relative/path.md",
        output_json=None,
    )
    assert not list(tmp_path.iterdir()), "validation must not create output directories or files"


def test_format_md_contains_timestamps():
    """_format_md includes bold HH:MM:SS timestamps."""
    from mcp_video.ai_engine import _format_md

    segments = [
        {"start": 65.0, "end": 67.0, "text": "One minute in"},
        {"start": 3661.0, "end": 3663.0, "text": "One hour in"},
    ]
    result = _format_md(segments)
    assert "**[00:01:05]**" in result
    assert "**[01:01:01]**" in result
    assert "One minute in" in result
    assert "One hour in" in result


@requires_ffmpeg
@requires_ffprobe
def test_analyze_video_writes_txt_output():
    """analyze_video writes plain-text transcript file when output_txt is given."""
    from unittest.mock import patch
    from mcp_video.ai_engine import analyze_video

    fake_transcribe_result = {
        "transcript": "Hello world",
        "segments": [{"id": 0, "start": 0.0, "end": 1.0, "text": "Hello world", "tokens": []}],
        "language": "en",
    }

    with tempfile.TemporaryDirectory() as tmpdir:
        video = create_simple_video(str(Path(tmpdir) / "test.mp4"))
        txt_path = str(Path(tmpdir) / "transcript.txt")

        with patch("mcp_video.ai_engine.ai_transcribe", return_value=fake_transcribe_result):
            result = analyze_video(
                video,
                include_transcript=True,
                output_txt=txt_path,
                include_scenes=False,
                include_audio=False,
                include_quality=False,
                include_chapters=False,
                include_colors=False,
            )

        assert result["success"] is True
        assert result["transcript"]["txt_path"] == txt_path
        assert Path(txt_path).read_text(encoding="utf-8") == "Hello world"


# ---------------------------------------------------------------------------
# URL resolution helper tests
# ---------------------------------------------------------------------------


def test_is_safe_url_restores_socket_default_timeout(monkeypatch):
    """SSRF DNS lookup timeout must not clobber an embedding app's global socket default."""
    import socket

    from mcp_video.ai_engine.download import _is_safe_url

    previous_timeout = socket.getdefaulttimeout()
    socket.setdefaulttimeout(3.5)

    def fake_getaddrinfo(*args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("93.184.216.34", 80))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    try:
        assert _is_safe_url("https://example.com/video.mp4") is True
        assert socket.getdefaulttimeout() == 3.5
    finally:
        socket.setdefaulttimeout(previous_timeout)


def test_direct_download_rechecks_connected_peer_ip(monkeypatch, tmp_path):
    from mcp_video.ai_engine.download import _download_direct_url

    class FakeSock:
        def getpeername(self):
            return ("127.0.0.1", 443)

    class FakeResponse:
        def __init__(self):
            self.fp = types.SimpleNamespace(raw=types.SimpleNamespace(_sock=FakeSock()))

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def read(self, _size):
            return b"video"

    class FakeOpener:
        def open(self, *_args, **_kwargs):
            return FakeResponse()

    handlers_received = []

    def fake_build_opener(*handlers):
        handlers_received.extend(handlers)
        return FakeOpener()

    monkeypatch.setattr("mcp_video.ai_engine.download._is_safe_url", lambda _url: True)
    monkeypatch.setattr("urllib.request.build_opener", fake_build_opener)

    with pytest.raises(MCPVideoError, match="SSRF"):
        _download_direct_url("https://example.com/video.mp4", str(tmp_path))

    assert not (tmp_path / "video.mp4").exists()
    proxy_handlers = [h for h in handlers_received if isinstance(h, urllib.request.ProxyHandler)]
    assert proxy_handlers and proxy_handlers[0].proxies == {}


def test_safe_resolved_addrs_rejects_all_private(monkeypatch):
    """_safe_resolved_addrs must reject hostnames that resolve only to private IPs."""
    import socket

    from mcp_video.ai_engine.download import _safe_resolved_addrs

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("10.0.0.1", 80))],
    )

    with pytest.raises(MCPVideoError, match="SSRF"):
        _safe_resolved_addrs("internal.example.com", 80)


def test_safe_resolved_addrs_filters_mixed(monkeypatch):
    """_safe_resolved_addrs must filter out private addresses from mixed results."""
    import socket

    from mcp_video.ai_engine.download import _safe_resolved_addrs

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *a, **k: [
            (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("10.0.0.1", 80)),
            (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("93.184.216.34", 80)),
        ],
    )
    safe = _safe_resolved_addrs("mixed.example.com", 80)
    assert len(safe) == 1
    assert safe[0][1][0] == "93.184.216.34"


def test_safe_resolved_addrs_rejects_link_local(monkeypatch):
    """_safe_resolved_addrs must reject 169.254.x.x."""
    import socket

    from mcp_video.ai_engine.download import _safe_resolved_addrs

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("169.254.1.1", 80))],
    )
    with pytest.raises(MCPVideoError, match="SSRF"):
        _safe_resolved_addrs("metadata.google.internal", 80)


def test_pinned_http_connection_pins_validated_ip(monkeypatch):
    """_PinnedHTTPConnection must resolve and pin address at __init__ time."""
    import socket

    from mcp_video.ai_engine.download import _PinnedHTTPConnection

    resolved_addrs = [(socket.AF_INET, ("93.184.216.34", 80))]

    monkeypatch.setattr(
        "mcp_video.ai_engine.download._safe_resolved_addrs",
        lambda host, port: resolved_addrs,
    )

    conn = _PinnedHTTPConnection("example.com:80", timeout=10)
    assert conn._pinned_sockaddr == ("93.184.216.34", 80)


def test_safe_redirect_handler_rejects_private_redirect():
    """_SafeRedirectHandler must reject redirects to private IPs."""
    from mcp_video.ai_engine.download import _SafeRedirectHandler

    handler = _SafeRedirectHandler()

    with pytest.raises(MCPVideoError, match="SSRF"):
        handler.redirect_request(
            req=None,
            fp=None,
            code=302,
            msg="Found",
            headers=None,
            newurl="http://10.0.0.1/secret",
        )


def test_ai_transcribe_rejects_overlong_media_before_extraction(monkeypatch, sample_video):
    from mcp_video.ai_engine import ai_transcribe
    from mcp_video.limits import MAX_AI_TRANSCRIBE_DURATION

    class FakeWhisper:
        @staticmethod
        def load_model(_model):
            raise AssertionError("Whisper model should not load for overlong media")

    monkeypatch.setitem(sys.modules, "whisper", FakeWhisper)
    monkeypatch.setattr(
        "mcp_video.ai_engine.transcribe._get_video_duration", lambda _path: MAX_AI_TRANSCRIBE_DURATION + 1
    )

    with pytest.raises(MCPVideoError, match="duration"):
        ai_transcribe(sample_video)


def test_ai_stem_rejects_overlong_media_before_demucs(monkeypatch, sample_video, tmp_path):
    from mcp_video.ai_engine import ai_stem_separation
    from mcp_video.limits import MAX_AUDIO_DURATION

    fake_demucs = types.ModuleType("demucs")
    fake_separate = types.ModuleType("demucs.separate")

    def fail_main(_args):
        raise AssertionError("Demucs should not run for overlong media")

    fake_separate.main = fail_main
    fake_demucs.separate = fake_separate
    monkeypatch.setitem(sys.modules, "demucs", fake_demucs)
    monkeypatch.setitem(sys.modules, "demucs.separate", fake_separate)
    monkeypatch.setattr("mcp_video.ai_engine.stem._get_video_duration", lambda _path: MAX_AUDIO_DURATION + 1)

    with pytest.raises(MCPVideoError, match="duration"):
        ai_stem_separation(sample_video, str(tmp_path))


def test_ai_upscale_rejects_invalid_model_before_dependency(sample_video, tmp_path):
    from mcp_video.ai_engine import ai_upscale

    with pytest.raises(MCPVideoError, match="Unknown model"):
        ai_upscale(sample_video, str(tmp_path / "out.mp4"), model="not-a-model")


def test_ai_upscale_rejects_excessive_frame_count(monkeypatch, sample_video, tmp_path):
    from mcp_video.ai_engine import ai_upscale
    from mcp_video.limits import MAX_AI_UPSCALE_FRAMES

    monkeypatch.setattr("mcp_video.ai_engine.upscale._estimate_frame_count", lambda _path: MAX_AI_UPSCALE_FRAMES + 1)
    monkeypatch.setattr(
        "mcp_video.ai_engine.upscale._ai_upscale_opencv",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("upscale should not run")),
    )

    with pytest.raises(MCPVideoError, match="frame"):
        ai_upscale(sample_video, str(tmp_path / "out.mp4"), scale=2)


def test_ai_upscale_rejects_unknown_fps_for_resource_guard(monkeypatch, sample_video, tmp_path):
    from mcp_video.ai_engine import ai_upscale

    monkeypatch.setattr("mcp_video.ai_engine.upscale._get_video_duration", lambda _path: 10.0)
    monkeypatch.setattr("mcp_video.ai_engine.upscale._get_video_fps", lambda _path: None)

    with pytest.raises(MCPVideoError, match="frame rate"):
        ai_upscale(sample_video, str(tmp_path / "out.mp4"), scale=2)


def test_resolve_video_source_platform_url_requires_ytdlp(monkeypatch):
    """Platform URLs raise a dependency error when yt-dlp is not installed."""
    import builtins

    real_import = builtins.__import__

    def mock_import(name, *args, **kwargs):
        if name == "yt_dlp":
            raise ImportError("No module named 'yt_dlp'")
        return real_import(name, *args, **kwargs)

    # Bypass SSRF check so DNS availability doesn't affect the test
    monkeypatch.setattr("mcp_video.ai_engine.download._is_safe_url", lambda url: True)
    monkeypatch.setattr(builtins, "__import__", mock_import)

    from mcp_video.ai_engine import _resolve_video_source

    with pytest.raises(MCPVideoError, match="yt-dlp"):
        _resolve_video_source("https://www.youtube.com/watch?v=dQw4w9WgXcQ")


@requires_ffmpeg
@requires_ffprobe
def test_analyze_video_url_download(monkeypatch):
    """analyze_video downloads a direct URL to a temp file before analysing."""
    from mcp_video.ai_engine import analyze_video

    # Create a real local video to serve as the "downloaded" file
    with tempfile.TemporaryDirectory() as tmpdir:
        real_video = create_simple_video(str(Path(tmpdir) / "real.mp4"))

        # Patch _resolve_video_source to simulate a URL download
        def fake_resolve(video):
            # Pretend it was a URL, return the real local file, no temp dir to clean
            return real_video, None, "https://example.com/fake.mp4"

        monkeypatch.setattr("mcp_video.ai_engine._resolve_video_source", fake_resolve)

        result = analyze_video(
            "https://example.com/fake.mp4",
            include_transcript=False,
            include_scenes=False,
            include_audio=False,
            include_quality=False,
            include_chapters=False,
            include_colors=False,
        )

    assert result["success"] is True
    assert result["source_url"] == "https://example.com/fake.mp4"
    assert result["metadata"]["width"] == 320


# Add ai_upscale tests to __main__ block
