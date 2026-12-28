"""Failed renders never leave a partial file at the caller's output path.

The effects, glitch, shader, transitions, mograph and object-matte engines
used to render straight to the caller's path: a failure or interruption left
a truncated, unplayable file behind (and truncated a pre-existing output).
These tests pin the staged publication contract: bytes land in a staging file
first and the output is replaced only after the render succeeds.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from kinocut import engine_glitch, engine_glitch_shader, transitions_engine
from kinocut.effects_engine import core, layout, mograph, text
from kinocut.errors import MCPVideoError, ProcessingError
from kinocut.ffmpeg_helpers import _run_ffmpeg, _run_ffprobe_json
from kinocut.tool_registry import TOOL_NAMES_BY_MODULE

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="needs FFmpeg")

# The registry names every glitch writer one-to-one; the two that carry their
# own dedicated cases above (the plain -vf graph and the filter_complex graph)
# are excluded, the rest are pinned here as they are registered.
GLITCH_WRITERS = tuple(
    name
    for name in TOOL_NAMES_BY_MODULE["server_tools_glitch"]
    if name not in ("glitch_rgb_shift", "glitch_turbulent_displacement")
)


@pytest.fixture
def source(tmp_path):
    path = tmp_path / "source.mp4"
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=320x240:rate=15:duration=0.5",
            "-f",
            "lavfi",
            "-i",
            "sine=d=0.5",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(path),
        ]
    )
    return path


@pytest.fixture
def frame_dir(tmp_path):
    frames = tmp_path / "frames"
    frames.mkdir()
    _run_ffmpeg(["-f", "lavfi", "-i", "testsrc2=size=320x240:rate=10:duration=0.6", str(frames / "frame_%06d.png")])
    return frames


@pytest.fixture
def subtitles(tmp_path):
    path = tmp_path / "subs.srt"
    path.write_text("1\n00:00:00,000 --> 00:00:00,400\nhello\n", encoding="utf-8")
    return path


def broken_runner(real, *, combine_only=False):
    """Write a partial payload to the output path, then fail like a dead FFmpeg."""

    def run(cmd, *args, **kwargs):
        probes_or_frames = os.path.basename(cmd[0]) == "ffprobe" or (combine_only and "-framerate" not in cmd)
        if probes_or_frames:
            return real(cmd, *args, **kwargs)
        Path(cmd[-1]).write_bytes(b"partial render bytes")
        raise ProcessingError("ffmpeg", 1, "simulated mid-render failure")

    return run


def _patch_runner(monkeypatch, module, *, combine_only=False):
    monkeypatch.setattr(module, "_run_command", broken_runner(module._run_command, combine_only=combine_only))


def _assert_nothing_published(output: Path, directory: Path) -> None:
    assert not output.exists()
    assert [name for name in os.listdir(directory) if name.startswith(".kinocut_tmp_")] == []


def test_effect_failure_leaves_no_output(source, tmp_path, monkeypatch):
    _patch_runner(monkeypatch, core)
    output = tmp_path / "out.mp4"
    with pytest.raises(ProcessingError):
        core.effect_vignette(str(source), str(output))
    _assert_nothing_published(output, tmp_path)


def test_layout_pip_failure_leaves_no_output(source, tmp_path, monkeypatch):
    _patch_runner(monkeypatch, layout)
    output = tmp_path / "out.mp4"
    with pytest.raises(ProcessingError):
        layout.layout_pip(str(source), str(source), str(output))
    _assert_nothing_published(output, tmp_path)


def test_text_subtitles_failure_leaves_no_output(source, subtitles, tmp_path, monkeypatch):
    _patch_runner(monkeypatch, text)
    output = tmp_path / "out.mp4"
    with pytest.raises(ProcessingError):
        text.text_subtitles(str(source), str(subtitles), str(output))
    _assert_nothing_published(output, tmp_path)


def test_text_animated_failure_leaves_no_output(source, tmp_path, monkeypatch):
    _patch_runner(monkeypatch, text)
    output = tmp_path / "out.mp4"
    with pytest.raises(ProcessingError):
        text.text_animated(str(source), "hi", str(output), duration=0.3)
    _assert_nothing_published(output, tmp_path)


def test_mograph_count_failure_leaves_no_output(tmp_path, monkeypatch):
    _patch_runner(monkeypatch, mograph, combine_only=True)
    output = tmp_path / "out.mp4"
    with pytest.raises(ProcessingError):
        mograph.mograph_count(0, 9, 0.4, str(output))
    _assert_nothing_published(output, tmp_path)


def test_glitch_failure_leaves_no_output(source, tmp_path, monkeypatch):
    _patch_runner(monkeypatch, engine_glitch)
    output = tmp_path / "out.mp4"
    with pytest.raises(ProcessingError):
        engine_glitch.glitch_rgb_shift(str(source), str(output))
    _assert_nothing_published(output, tmp_path)


def test_glitch_filter_complex_failure_leaves_no_output(source, tmp_path, monkeypatch):
    _patch_runner(monkeypatch, engine_glitch)
    output = tmp_path / "out.mp4"
    with pytest.raises(ProcessingError):
        engine_glitch.glitch_turbulent_displacement(str(source), str(output))
    _assert_nothing_published(output, tmp_path)


def test_shader_assemble_failure_leaves_no_output(frame_dir, tmp_path, monkeypatch):
    _patch_runner(monkeypatch, engine_glitch_shader)
    output = tmp_path / "out.mp4"
    with pytest.raises(ProcessingError):
        engine_glitch_shader._assemble_video(str(frame_dir), None, str(output), fps="10")
    _assert_nothing_published(output, tmp_path)


def test_matte_failure_leaves_no_output(frame_dir, tmp_path, monkeypatch):
    encode = _matte_encode()
    _patch_runner(monkeypatch, encode)
    output = tmp_path / "out.webm"
    with pytest.raises(ProcessingError):
        encode.write_alpha_video(frame_dir, str(output), 10.0, "frame_%06d.png")
    _assert_nothing_published(output, tmp_path)


def test_transition_failure_leaves_no_output(source, tmp_path, monkeypatch):
    _patch_runner(monkeypatch, transitions_engine)
    monkeypatch.setattr(transitions_engine, "_get_video_duration", lambda path: 0.5)
    output = tmp_path / "out.mp4"
    with pytest.raises(ProcessingError):
        transitions_engine.transition_pixelate(str(source), str(source), str(output))
    _assert_nothing_published(output, tmp_path)


def test_effect_chromatic_aberration_failure_leaves_no_output(source, tmp_path, monkeypatch):
    _patch_runner(monkeypatch, core)
    output = tmp_path / "out.mp4"
    with pytest.raises(ProcessingError):
        core.effect_chromatic_aberration(str(source), str(output))
    _assert_nothing_published(output, tmp_path)


def test_effect_scanlines_failure_leaves_no_output(source, tmp_path, monkeypatch):
    _patch_runner(monkeypatch, core)
    output = tmp_path / "out.mp4"
    with pytest.raises(ProcessingError):
        core.effect_scanlines(str(source), str(output))
    _assert_nothing_published(output, tmp_path)


def test_effect_noise_failure_leaves_no_output(source, tmp_path, monkeypatch):
    _patch_runner(monkeypatch, core)
    output = tmp_path / "out.mp4"
    with pytest.raises(ProcessingError):
        core.effect_noise(str(source), str(output))
    _assert_nothing_published(output, tmp_path)


def test_effect_glow_failure_leaves_no_output(source, tmp_path, monkeypatch):
    _patch_runner(monkeypatch, core)
    output = tmp_path / "out.mp4"
    with pytest.raises(ProcessingError):
        core.effect_glow(str(source), str(output))
    _assert_nothing_published(output, tmp_path)


def test_layout_grid_failure_leaves_no_output(source, tmp_path, monkeypatch):
    _patch_runner(monkeypatch, layout)
    output = tmp_path / "out.mp4"
    with pytest.raises(ProcessingError):
        layout.layout_grid([str(source)] * 4, "2x2", str(output))
    _assert_nothing_published(output, tmp_path)


def test_mograph_progress_failure_leaves_no_output(tmp_path, monkeypatch):
    _patch_runner(monkeypatch, mograph, combine_only=True)
    output = tmp_path / "out.mp4"
    with pytest.raises(ProcessingError):
        mograph.mograph_progress(0.4, str(output))
    _assert_nothing_published(output, tmp_path)


@pytest.mark.parametrize("writer", GLITCH_WRITERS)
def test_glitch_writer_failure_leaves_no_output(source, tmp_path, monkeypatch, writer):
    _patch_runner(monkeypatch, engine_glitch)
    output = tmp_path / "out.mp4"
    with pytest.raises(ProcessingError):
        getattr(engine_glitch, writer)(str(source), str(output))
    _assert_nothing_published(output, tmp_path)


def test_glitch_transition_failure_leaves_no_output(source, tmp_path, monkeypatch):
    _patch_runner(monkeypatch, transitions_engine)
    monkeypatch.setattr(transitions_engine, "_get_video_duration", lambda path: 0.5)
    output = tmp_path / "out.mp4"
    with pytest.raises(ProcessingError):
        transitions_engine.transition_glitch(str(source), str(source), str(output))
    _assert_nothing_published(output, tmp_path)


def test_morph_transition_failure_leaves_no_output(source, tmp_path, monkeypatch):
    _patch_runner(monkeypatch, transitions_engine)
    monkeypatch.setattr(transitions_engine, "_get_video_duration", lambda path: 0.5)
    output = tmp_path / "out.mp4"
    with pytest.raises(ProcessingError):
        transitions_engine.transition_morph(str(source), str(source), str(output))
    _assert_nothing_published(output, tmp_path)


def test_failure_preserves_preexisting_output(source, tmp_path, monkeypatch, overwrite_consent):
    _patch_runner(monkeypatch, core)
    output = tmp_path / "out.mp4"
    output.write_bytes(b"original sentinel bytes")
    with pytest.raises(ProcessingError):
        core.effect_vignette(str(source), str(output))
    assert output.read_bytes() == b"original sentinel bytes"
    assert set(p.name for p in tmp_path.iterdir()) == {"source.mp4", "out.mp4"}


def test_replacement_still_requires_consent(source, tmp_path, monkeypatch):
    _patch_runner(monkeypatch, core)
    output = tmp_path / "out.mp4"
    output.write_bytes(b"original sentinel bytes")
    with pytest.raises(MCPVideoError) as exc:
        core.effect_vignette(str(source), str(output))
    assert exc.value.code == "output_exists"
    assert output.read_bytes() == b"original sentinel bytes"


def test_effect_publishes_playable_output(source, tmp_path):
    output = tmp_path / "out.mp4"
    result = core.effect_vignette(str(source), str(output))
    assert result == str(output)
    assert _run_ffprobe_json(str(output))["streams"][0]["codec_name"] == "h264"


def test_layout_pip_publishes_playable_output(source, tmp_path):
    output = tmp_path / "out.mp4"
    result = layout.layout_pip(str(source), str(source), str(output))
    assert result == str(output)
    assert _run_ffprobe_json(str(output))["streams"][0]["codec_name"] == "h264"


@pytest.mark.skipif(
    os.name == "nt",
    reason="the burn-in render needs the subtitles filter (libass), which the Windows lane's "
    "choco ffmpeg build is not verified to ship",
)
def test_text_subtitles_publishes_playable_output(source, subtitles, tmp_path):
    output = tmp_path / "out.mp4"
    result = text.text_subtitles(str(source), str(subtitles), str(output))
    assert result == str(output)
    assert _run_ffprobe_json(str(output))["streams"][0]["codec_name"] == "h264"


def test_mograph_count_publishes_playable_output(tmp_path):
    output = tmp_path / "out.mp4"
    result = mograph.mograph_count(0, 9, 0.4, str(output))
    assert result == str(output)
    assert _run_ffprobe_json(str(output))["streams"][0]["codec_name"] == "h264"


def test_glitch_publishes_playable_output(source, tmp_path):
    output = tmp_path / "out.mp4"
    result = engine_glitch.glitch_rgb_shift(str(source), str(output))
    assert result.output_path == str(output)
    assert _run_ffprobe_json(str(output))["streams"][0]["codec_name"] == "h264"


def test_shader_assemble_publishes_playable_output(frame_dir, tmp_path):
    output = tmp_path / "out.mp4"
    result = engine_glitch_shader._assemble_video(str(frame_dir), None, str(output), fps="10")
    assert result == {"output": str(output)}
    assert _run_ffprobe_json(str(output))["streams"][0]["codec_name"] == "h264"


def test_matte_publishes_playable_output(frame_dir, tmp_path):
    encode = _matte_encode()
    output = tmp_path / "out.webm"
    result = encode.write_alpha_video(frame_dir, str(output), 10.0, "frame_%06d.png")
    assert result == str(output)
    assert _run_ffprobe_json(str(output))["streams"][0]["codec_name"] == "vp9"


def test_transition_publishes_playable_output(source, tmp_path):
    output = tmp_path / "out.mp4"
    result = transitions_engine.transition_pixelate(str(source), str(source), str(output))
    assert result == str(output)
    assert _run_ffprobe_json(str(output))["streams"][0]["codec_name"] == "h264"


# ---------------------------------------------------------------------------
# PIL writers: the same contract for the still-image outputs.
# The object-matte module imports Pillow at import time and the core runtime
# lane installs no image extras, so every matte test skips gracefully there.
# ---------------------------------------------------------------------------


def broken_image_save(monkeypatch):
    """Fail Image.save mid-write: partial bytes land, then the save dies."""
    pytest.importorskip("PIL.Image", reason="the object-matte writer needs the image extra")
    from PIL import Image

    def save(self, fp, *args, **kwargs):
        Path(fp).write_bytes(b"partial still bytes")
        raise OSError(28, "simulated interrupted still save")

    monkeypatch.setattr(Image.Image, "save", save)


def _matte_encode():
    pytest.importorskip("PIL", reason="the object-matte writer needs the image extra")
    from kinocut.object_matte import encode

    return encode


def test_matte_png_failure_leaves_no_output(tmp_path, monkeypatch):
    encode = _matte_encode()
    broken_image_save(monkeypatch)
    from PIL import Image

    output = tmp_path / "cutout.png"
    with pytest.raises(MCPVideoError):
        encode.write_png(Image.new("RGBA", (8, 8)), str(output))
    _assert_nothing_published(output, tmp_path)


def test_matte_png_failure_preserves_preexisting_output(tmp_path, monkeypatch, overwrite_consent):
    encode = _matte_encode()
    broken_image_save(monkeypatch)
    from PIL import Image

    output = tmp_path / "cutout.png"
    output.write_bytes(b"original sentinel bytes")
    with pytest.raises(MCPVideoError):
        encode.write_png(Image.new("RGBA", (8, 8)), str(output))
    assert output.read_bytes() == b"original sentinel bytes"
    assert set(p.name for p in tmp_path.iterdir()) == {"cutout.png"}


def test_matte_png_publishes_rgba_output(tmp_path):
    encode = _matte_encode()
    from PIL import Image

    output = tmp_path / "cutout.png"
    result = encode.write_png(Image.new("RGBA", (8, 8), color=(255, 0, 0, 255)), str(output))
    assert result == str(output)
    with Image.open(output) as published:
        assert published.mode == "RGBA"


def test_still_save_failure_leaves_no_output(tmp_path, monkeypatch):
    broken_image_save(monkeypatch)
    numpy = pytest.importorskip("numpy")
    from kinocut.still_plates.io import save_rgb_array

    output = tmp_path / "graded.png"
    with pytest.raises(MCPVideoError):
        save_rgb_array(numpy.zeros((8, 8, 3), dtype=numpy.float32), output)
    _assert_nothing_published(output, tmp_path)
