"""Real-FFmpeg behavioral tests for kinocut.transitions_engine."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from kinocut.errors import MCPVideoError
from kinocut.ffmpeg_helpers import _get_video_duration
from kinocut.transitions_engine import transition_glitch, transition_morph, transition_pixelate

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg not installed")


@pytest.fixture(scope="module")
def clips(tmp_path_factory: pytest.TempPathFactory) -> tuple[str, str]:
    root = tmp_path_factory.mktemp("transitions")
    first = root / "clip1.mp4"
    second = root / "clip2.mp4"
    for path, color in ((first, "red"), (second, "blue")):
        subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"color=c={color}:s=64x64:r=12:d=0.6",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                str(path),
            ],
            check=True,
            timeout=60,
        )
    return str(first), str(second)


@pytest.mark.parametrize(
    "fn,kwargs",
    [
        (transition_glitch, {"duration": 0.25, "intensity": 0.4}),
        (transition_pixelate, {"duration": 0.25, "pixel_size": 16}),
        (transition_morph, {"duration": 0.25, "mesh_size": 8}),
    ],
)
def test_transition_renders_overlapping_video(clips: tuple[str, str], tmp_path: Path, fn, kwargs: dict) -> None:
    clip1, clip2 = clips
    output = tmp_path / f"{fn.__name__}.mp4"
    returned = fn(clip1, clip2, str(output), **kwargs)
    assert returned == str(output)
    assert output.is_file() and output.stat().st_size > 0
    dur = _get_video_duration(str(output))
    assert 0.7 <= dur < 1.2


def test_transition_clamps_offset_when_duration_exceeds_first_clip(clips: tuple[str, str], tmp_path: Path) -> None:
    clip1, clip2 = clips
    for fn in (transition_glitch, transition_pixelate, transition_morph):
        out = tmp_path / f"clamp_{fn.__name__}.mp4"
        fn(clip1, clip2, str(out), duration=0.8)
        assert out.is_file() and _get_video_duration(str(out)) > 0.0


def test_transition_rejects_invalid_parameters(clips: tuple[str, str], tmp_path: Path) -> None:
    clip1, clip2 = clips
    out = str(tmp_path / "invalid.mp4")
    with pytest.raises(MCPVideoError, match="duration must be positive"):
        transition_glitch(clip1, clip2, out, duration=0.0)
    with pytest.raises(MCPVideoError, match="intensity must be 0-1"):
        transition_glitch(clip1, clip2, out, intensity=1.5)
    with pytest.raises(MCPVideoError, match="pixel_size must be at least 2"):
        transition_pixelate(clip1, clip2, out, pixel_size=1)
    with pytest.raises(MCPVideoError, match="duration must be positive"):
        transition_pixelate(clip1, clip2, out, duration=-0.1)
    with pytest.raises(MCPVideoError, match="duration must be positive"):
        transition_morph(clip1, clip2, out, duration=0.0)
    with pytest.raises(MCPVideoError, match="mesh_size must be at least 2"):
        transition_morph(clip1, clip2, out, mesh_size=1)
