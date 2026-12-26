"""Published 1.16.2 image-sequence regression coverage."""

from __future__ import annotations
import json
import subprocess
import sys
import pytest
from mcp_video.errors import MCPVideoError
from tests.image_sequence_fixtures import (
    _write_png,
    _probe_frames,
    _frame_hashes,
    _decode_rgb_frames,
    _mean_rgb,
    _color_distance,
    EXACT_RATES,
    SEQUENCE_COLORS,
    requires_ffmpeg,
)


@requires_ffmpeg
@pytest.mark.parametrize(("fps", "expected_rate"), EXACT_RATES)
@pytest.mark.parametrize("count", [1, 90])
def test_output_has_exactly_one_frame_per_input(tmp_path, fps, expected_rate, count):
    images = [_write_png(tmp_path / f"frame_{i:04d}.png", 16, 16) for i in range(count)]
    output = str(tmp_path / "exact.mp4")

    from mcp_video.engine_images import create_from_images

    create_from_images(images, output_path=output, fps=fps)

    frames, rate = _probe_frames(output)
    assert frames == count
    assert rate == expected_rate


@requires_ffmpeg
@pytest.mark.parametrize(("fps", "expected_rate"), EXACT_RATES)
def test_each_input_maps_to_one_ordered_output_frame(tmp_path, fps, expected_rate):
    """Ten visually distinct inputs must stay unique and in input order."""
    images = [_write_png(tmp_path / f"frame_{i:04d}.png", 16, 16, rgb=color) for i, color in enumerate(SEQUENCE_COLORS)]
    output = str(tmp_path / "ordered.mp4")

    from mcp_video.engine_images import create_from_images

    create_from_images(images, output_path=output, fps=fps)

    frames, rate = _probe_frames(output)
    assert frames == len(SEQUENCE_COLORS)
    assert rate == expected_rate

    hashes = _frame_hashes(output)
    assert len(hashes) == len(SEQUENCE_COLORS)
    assert len(set(hashes)) == len(SEQUENCE_COLORS), "duplicate or dropped frame detected"

    decoded = _decode_rgb_frames(output, 16, 16)
    assert len(decoded) == len(SEQUENCE_COLORS)
    observed = [_mean_rgb(frame) for frame in decoded]
    for index, actual in enumerate(observed):
        distances = [_color_distance(actual, expected) for expected in SEQUENCE_COLORS]
        best_match = min(range(len(distances)), key=distances.__getitem__)
        assert best_match == index, (
            f"frame {index} decoded as input {best_match}: expected {SEQUENCE_COLORS[index]}, got {actual}"
        )


@requires_ffmpeg
def test_list_file_supplies_one_thousand_paths(tmp_path):
    images = [_write_png(tmp_path / f"frame_{i:04d}.png", 16, 16) for i in range(1000)]
    list_file = tmp_path / "frames.txt"
    list_file.write_text("\n\n" + "\n".join(images) + "\n\n", encoding="utf-8")
    output = str(tmp_path / "listed.mp4")

    from mcp_video.engine_images import create_from_images

    create_from_images(list_file=str(list_file), output_path=output, fps=30)

    frames, rate = _probe_frames(output)
    assert frames == 1000
    assert rate == "30/1"


def test_list_file_and_images_are_mutually_exclusive(tmp_path):
    image = _write_png(tmp_path / "frame.png", 10, 10)
    list_file = tmp_path / "frames.txt"
    list_file.write_text(image + "\n", encoding="utf-8")

    from mcp_video.engine_images import create_from_images

    with pytest.raises(MCPVideoError) as exc_info:
        create_from_images([image], list_file=str(list_file))

    assert exc_info.value.error_type == "validation_error"


def test_list_file_with_missing_image_is_rejected(tmp_path):
    list_file = tmp_path / "frames.txt"
    list_file.write_text(str(tmp_path / "missing.png") + "\n", encoding="utf-8")

    from mcp_video.engine_images import create_from_images

    with pytest.raises(MCPVideoError):
        create_from_images(list_file=str(list_file))


def test_empty_list_file_is_rejected(tmp_path):
    list_file = tmp_path / "frames.txt"
    list_file.write_bytes(b"\n\n   \n")

    from mcp_video.engine_images import create_from_images

    with pytest.raises(MCPVideoError) as exc_info:
        create_from_images(list_file=str(list_file))

    assert exc_info.value.code == "empty_images"


@requires_ffmpeg
def test_duplicate_input_path_produces_two_frames(tmp_path):
    image = _write_png(tmp_path / "same.png", 16, 16, rgb=(255, 0, 0))
    output = str(tmp_path / "duplicate.mp4")

    from mcp_video.engine_images import create_from_images

    create_from_images([image, image], output_path=output, fps=24)

    frames, rate = _probe_frames(output)
    assert frames == 2
    assert rate == "24/1"
    hashes = _frame_hashes(output)
    assert len(hashes) == 2
    assert len(set(hashes)) == 1


@pytest.mark.parametrize("fps", [0, "30000/0", "abc"])
def test_invalid_frame_rates_are_rejected(fps):
    from mcp_video.engine_images import create_from_images

    with pytest.raises(MCPVideoError) as exc_info:
        create_from_images(["/nonexistent/image.png"], fps=fps)

    assert exc_info.value.error_type == "validation_error"


@requires_ffmpeg
def test_odd_dimension_inputs_are_normalized_into_ordered_sequence(tmp_path):
    colors = SEQUENCE_COLORS[:3]
    images = [_write_png(tmp_path / f"odd_{i}.png", 11, 11, rgb=color) for i, color in enumerate(colors)]
    output = str(tmp_path / "odd_sequence.mp4")

    from mcp_video.engine_images import create_from_images

    create_from_images(images, output_path=output, fps=25)

    frames, rate = _probe_frames(output)
    assert frames == len(colors)
    assert rate == "25/1"

    decoded = _decode_rgb_frames(output, 10, 10)
    assert len(decoded) == len(colors)
    for index, frame in enumerate(decoded):
        distances = [_color_distance(_mean_rgb(frame), expected) for expected in colors]
        assert min(range(len(distances)), key=distances.__getitem__) == index


@requires_ffmpeg
def test_mcp_tool_accepts_list_file_and_rational_rate(tmp_path):
    from mcp_video.server_tools_advanced import video_create_from_images

    images = [_write_png(tmp_path / f"frame_{i}.png", 16, 16) for i in range(3)]
    list_file = tmp_path / "frames.txt"
    list_file.write_text("\n".join(images) + "\n", encoding="utf-8")
    output = tmp_path / "mcp.mp4"

    result = video_create_from_images(
        list_file=str(list_file),
        output_path=str(output),
        fps="30000/1001",
    )

    assert result["success"] is True
    frames, rate = _probe_frames(str(output))
    assert frames == 3
    assert rate == "30000/1001"


@requires_ffmpeg
def test_cli_list_file_export_is_frame_exact(tmp_path):
    images = [_write_png(tmp_path / f"frame_{i}.png", 16, 16) for i in range(3)]
    list_file = tmp_path / "frames.txt"
    list_file.write_text("\n".join(images) + "\n", encoding="utf-8")
    output = tmp_path / "cli.mp4"

    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "mcp_video",
            "--format",
            "json",
            "create-from-images",
            "--list",
            str(list_file),
            "--fps",
            "24",
            "-o",
            str(output),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["success"] is True
    frames, rate = _probe_frames(str(output))
    assert frames == 3
    assert rate == "24/1"
