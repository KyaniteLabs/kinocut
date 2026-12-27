"""The BT.2020-to-BT.709 chain converts colour, not only the colour tags."""

import shutil
import subprocess
from pathlib import Path

import pytest

from kinocut.encoder_contract import _detect_hdr_10bit_transfer, resolve_hdr_10bit_conversion

# A 64x64 ten-bit BT.2020 clip: mid-grey on the left, a fully saturated red on the right.
W = H = 64
RED_Y = 0.2627 * 0.75  # BT.2020 non-constant luma of (0.75, 0, 0)


def _ffmpeg_lists() -> str:
    listing = ""
    for section in ("-encoders", "-filters"):
        proc = subprocess.run(
            ["ffmpeg", "-hide_banner", section], capture_output=True, text=True, timeout=60, check=False
        )
        listing += proc.stdout + proc.stderr
    return listing


def _make_bt2020_clip(path: Path) -> None:
    def code(value: int) -> bytes:
        return value.to_bytes(2, "little")

    luma = (code(64 + 876 // 2) * (W // 2) + code(round(64 + 876 * RED_Y)) * (W // 2)) * H
    cb = (code(512) * (W // 4) + code(round(512 + 896 * (0 - RED_Y) / 1.8814)) * (W // 4)) * (H // 2)
    cr = (code(512) * (W // 4) + code(round(512 + 896 * (0.75 - RED_Y) / 1.4746)) * (W // 4)) * (H // 2)
    path.with_suffix(".yuv").write_bytes((luma + cb + cr) * 4)
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "yuv420p10le",
            "-s",
            f"{W}x{H}",
            "-r",
            "24",
            "-i",
            str(path.with_suffix(".yuv")),
            "-c:v",
            "libx265",
            "-preset",
            "ultrafast",
            "-x265-params",
            "colorprim=bt2020:transfer=bt2020-10:colormatrix=bt2020nc:range=limited:lossless=1:log-level=error",
            "-pix_fmt",
            "yuv420p10le",
            "-tag:v",
            "hvc1",
            str(path),
        ],
        check=True,
        capture_output=True,
        timeout=120,
    )


def _half_mean_rgb(path: Path) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """Mean BT.709 RGB of the middle of each half, read the way the file's tags say."""
    proc = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(path),
            "-frames:v",
            "1",
            "-vf",
            "scale=in_color_matrix=bt709:in_range=tv,format=rgb24",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-",
        ],
        capture_output=True,
        check=True,
        timeout=120,
    )
    rgb = proc.stdout
    assert len(rgb) == W * H * 3, f"unexpected frame size {len(rgb)}"
    means = []
    for x0 in (W // 8, W // 2 + W // 8):
        red = green = blue = 0
        for y in range(H // 4, 3 * H // 4):
            for x in range(x0, x0 + W // 4):
                r, g, b = rgb[(y * W + x) * 3 : (y * W + x) * 3 + 3]
                red, green, blue = red + r, green + g, blue + b
        count = (H // 2) * (W // 4)
        means.append((red / count, green / count, blue / count))
    return means[0], means[1]


def test_bt2020_input_without_hdr_transfer_is_converted_not_only_relabelled(tmp_path: Path) -> None:
    """The chain must turn BT.2020 colour into BT.709 colour; the BT.709 tag alone is not a conversion."""
    lists = _ffmpeg_lists()
    if shutil.which("ffmpeg") is None or " libx265 " not in lists or " colorspace " not in lists:
        pytest.skip("needs an FFmpeg build with libx265 and the colorspace filter")
    clip = tmp_path / "bt2020.mp4"
    _make_bt2020_clip(clip)
    assert _detect_hdr_10bit_transfer(str(clip)) == "bt2020_untagged"

    vf, extra, codec = resolve_hdr_10bit_conversion((str(clip),), "libx264", None, ["-pix_fmt", "yuv420p"])
    assert vf and codec is None and "-colorspace" in extra
    out = tmp_path / "bt709.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            str(clip),
            "-vf",
            vf,
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-qp",
            "0",
            *extra,
            str(out),
        ],
        check=True,
        capture_output=True,
        timeout=120,
    )
    grey, red = _half_mean_rgb(out)

    assert max(grey) - min(grey) <= 3 and 122 <= grey[0] <= 134, grey
    # BT.2020's red primary lies outside BT.709, so the converted red is brighter than its 0.75 source signal (191) and stays saturated.
    assert red[0] >= 225 and red[1] <= 12 and red[2] <= 12, red
