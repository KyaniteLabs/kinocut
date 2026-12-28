"""Kinocut reads FFmpeg's frame-hash output to prove a salvage derivative keeps the source's picture.

A framemd5 line has six fields, and the frame's md5 is the sixth. From format version 2, the default
from FFmpeg 9 on, a packet that carries coded side data gets a tail after that md5: ``S=<count>``
and then a size and a hash per element. That last hash describes the side data, not the frame.

Salvage decodes to raw frames, and FFmpeg puts no side data on those packets, so the command salvage
runs prints no tail today. A stream copy out of an MPEG-TS does print one. The samples below are the
real output of both, from one two-frame clip on FFmpeg 9.1.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
from pathlib import Path

import pytest

from kinocut.aivideo.salvage_checks import _decoded_frame_hashes, _parse_frame_hashes
from kinocut.errors import MCPVideoError

# `ffmpeg -i clip.mp4 -map 0:v:0 -an -f framemd5 -`
_DECODED = (
    "#format: frame checksums\n"
    "#version: 2\n"
    "#hash: MD5\n"
    "#software: Lavf63.16.100\n"
    "#tb 0: 1/10\n"
    "#media_type 0: video\n"
    "#codec_id 0: rawvideo\n"
    "#dimensions 0: 64x64\n"
    "#sar 0: 1/1\n"
    "#stream#, dts,        pts, duration,     size, hash\n"
    "0,          0,          0,        1,     6144, 4411ab2e0a6a8e75ae698eadd2a1a0ed\n"
    "0,          1,          1,        1,     6144, 1070adb5c52b032adcda843bfa74862c\n"
)
# the same clip decoded with `-format_version 1`. Identical but for the version line.
_DECODED_V1 = _DECODED.replace("#version: 2", "#version: 1")
_DECODED_HASHES = ["md5:4411ab2e0a6a8e75ae698eadd2a1a0ed", "md5:1070adb5c52b032adcda843bfa74862c"]

# `ffmpeg -i clip.ts -map 0:v:0 -an -c copy -f framemd5 -`, after `ffmpeg -i clip.mp4 -map 0:v:0 -c copy clip.ts`.
# Each copied packet carries one element of coded side data. The two frames differ; the side data's
# hash is the same on both lines.
_STREAM_COPY = (
    "#format: frame checksums\n"
    "#version: 2\n"
    "#hash: MD5\n"
    "#extradata 0,                              33, a2c9a6383a0a81ea0be7f755de47cb02\n"
    "#software: Lavf63.16.100\n"
    "#tb 0: 1/90000\n"
    "#media_type 0: video\n"
    "#codec_id 0: h264\n"
    "#dimensions 0: 64x64\n"
    "#sar 0: 1/1\n"
    "#stream#, dts,        pts, duration,     size, hash\n"
    "0,          0,          0,     9000,     1450, c7863f863ef6589a21c74dd221b7ca6c, S=1,        1, ec2d11028766e06ac33648e2f0a67320\n"
    "0,       9000,       9000,     9000,     1435, 02e44cc1b8947104ddb7356b6fd02a3c, S=1,        1, ec2d11028766e06ac33648e2f0a67320\n"
)
_STREAM_COPY_HEADER = "".join(line + "\n" for line in _STREAM_COPY.splitlines()[:11])
_FIRST_PACKET = "0,          0,          0,     9000,     1450, c7863f863ef6589a21c74dd221b7ca6c"
_STREAM_COPY_HASHES = ["md5:c7863f863ef6589a21c74dd221b7ca6c", "md5:02e44cc1b8947104ddb7356b6fd02a3c"]
_SIDEDATA_HASH = "ec2d11028766e06ac33648e2f0a67320"
_TAIL = f"S=1,        1, {_SIDEDATA_HASH}"


def test_both_framemd5_versions_read_the_same_hashes_in_frame_order() -> None:
    assert _parse_frame_hashes(_DECODED) == tuple(_DECODED_HASHES)
    assert _parse_frame_hashes(_DECODED_V1) == tuple(_DECODED_HASHES)


def test_the_hash_of_coded_side_data_is_never_read_as_the_frame_hash() -> None:
    """Two different frames, one side-data hash: taking the last field would call them both alike."""
    read = _parse_frame_hashes(_STREAM_COPY)

    assert read == tuple(_STREAM_COPY_HASHES)
    assert f"md5:{_SIDEDATA_HASH}" not in read
    assert len(set(_STREAM_COPY_HASHES)) == 2


def test_a_header_that_names_another_hash_is_still_read_by_position_and_checked_as_md5() -> None:
    assert _parse_frame_hashes(_DECODED.replace("#hash: MD5", "#hash: SHA256")) == tuple(_DECODED_HASHES)


@pytest.mark.parametrize(
    "tail",
    [
        f"S=2,        1, {_SIDEDATA_HASH}",  # two announced, one printed
        f"       1, {_SIDEDATA_HASH}",  # no count: a tail Kinocut does not know
        f"S=1,   forty, {_SIDEDATA_HASH}",  # the size is not a number
        "S=1",  # no size, no hash
        "S=1,        1",  # a size, no hash
        f"S=²,        1, {_SIDEDATA_HASH}",  # a digit FFmpeg does not print and int() refuses
    ],
    ids=["count-mismatch", "unknown-tail", "size-not-a-number", "missing-size", "missing-hash", "count-not-ascii"],
)
def test_a_line_with_a_malformed_tail_makes_the_whole_sequence_unavailable(tail: str) -> None:
    with pytest.raises(MCPVideoError, match="decoded frame hash is unavailable") as caught:
        _parse_frame_hashes(_STREAM_COPY_HEADER + f"{_FIRST_PACKET}, {tail}\n")
    assert caught.value.code == "salvage_verification_failed"


def test_a_sequence_with_one_unreadable_line_is_refused_rather_than_shortened() -> None:
    unreadable = _STREAM_COPY_HEADER + f"{_FIRST_PACKET}\nnot a frame line\n"
    with pytest.raises(MCPVideoError, match="decoded frame hash is unavailable"):
        _parse_frame_hashes(unreadable)


def test_empty_output_and_a_digest_that_is_not_md5_are_refused() -> None:
    with pytest.raises(MCPVideoError, match="decoded frame hash is unavailable"):
        _parse_frame_hashes("")
    truncated = _STREAM_COPY_HEADER + f"{_FIRST_PACKET[:-2]}\n"
    with pytest.raises(MCPVideoError, match="decoded frame hash is unavailable"):
        _parse_frame_hashes(truncated)


def _ffmpeg() -> str:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        pytest.skip("FFmpeg is not installed")
    return ffmpeg


def _run(ffmpeg: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([ffmpeg, "-v", "error", *args], capture_output=True, text=True, timeout=60)


def _two_frame_clip(ffmpeg: str, tmp_path) -> Path:
    clip = tmp_path / "clip.mp4"
    built = _run(
        ffmpeg,
        "-y",
        "-f",
        "lavfi",
        "-i",
        "testsrc=size=64x64:rate=10",
        "-t",
        "0.2",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        str(clip),
    )
    if built.returncode != 0:
        pytest.skip(f"this FFmpeg build cannot encode H.264: {built.stderr.strip()[-160:]}")
    return clip


@pytest.mark.parametrize(("codec", "suffix"), [("libx264", ".mp4"), ("flv", ".flv")])
def test_decoded_frames_are_hashed_by_their_own_bytes(tmp_path, codec, suffix) -> None:
    """Real FFmpeg, decoded frames. The oracle is independent of framemd5: the md5 of each frame's raw bytes."""
    ffmpeg = _ffmpeg()
    clip = tmp_path / f"clip{suffix}"
    built = _run(
        ffmpeg,
        "-y",
        "-f",
        "lavfi",
        "-i",
        "testsrc=size=64x64:rate=10",
        "-t",
        "0.2",
        "-c:v",
        codec,
        "-pix_fmt",
        "yuv420p",
        str(clip),
    )
    if built.returncode != 0:
        pytest.skip(f"this FFmpeg build cannot encode with {codec}: {built.stderr.strip()[-160:]}")

    printed = _run(ffmpeg, "-i", str(clip), "-map", "0:v:0", "-an", "-f", "framemd5", "-").stdout
    # Salvage's own command decodes. A decoded frame arrives at the muxer without coded side data.
    assert "S=" not in printed
    size = int(next(line for line in printed.splitlines() if line and not line.startswith("#")).split(",")[4])
    raw = subprocess.run(
        [ffmpeg, "-v", "error", "-i", str(clip), "-map", "0:v:0", "-an", "-f", "rawvideo", "-"],
        capture_output=True,
        check=True,
        timeout=60,
    ).stdout
    assert len(raw) % size == 0
    frames = [raw[offset : offset + size] for offset in range(0, len(raw), size)]

    assert len(frames) == 2
    assert _decoded_frame_hashes(clip) == tuple(
        "md5:" + hashlib.md5(frame, usedforsecurity=False).hexdigest() for frame in frames
    )


def test_a_real_tail_from_a_stream_copy_is_read_from_its_own_field(tmp_path) -> None:
    """Real FFmpeg, real side data. The oracle does not use framemd5: the md5 of each packet's payload.

    The payload is the raw-data muxer's output, cut where the line's size field says. The lines also
    carry the tail, so the reader has to tell the frame's hash from the side data's.
    """
    ffmpeg = _ffmpeg()
    clip = _two_frame_clip(ffmpeg, tmp_path)
    transport = tmp_path / "clip.ts"
    remuxed = _run(ffmpeg, "-y", "-i", str(clip), "-map", "0:v:0", "-c", "copy", str(transport))
    if remuxed.returncode != 0:
        pytest.skip(f"this FFmpeg cannot write an MPEG-TS: {remuxed.stderr.strip()[-160:]}")
    printed = _run(
        ffmpeg,
        "-i",
        str(transport),
        "-map",
        "0:v:0",
        "-an",
        "-c",
        "copy",
        "-format_version",
        "2",
        "-f",
        "framemd5",
        "-",
    )
    lines = [line for line in printed.stdout.splitlines() if line and not line.startswith("#")]
    if printed.returncode != 0 or not lines or not all("S=" in line for line in lines):
        pytest.skip("this FFmpeg prints no coded side data on a stream copy")

    payload = subprocess.run(
        [ffmpeg, "-v", "error", "-i", str(transport), "-map", "0:v:0", "-c", "copy", "-f", "data", "-"],
        capture_output=True,
        check=True,
        timeout=60,
    ).stdout
    expected, offset = [], 0
    tails = set()
    for line in lines:
        fields = [field.strip() for field in line.split(",")]
        size = int(fields[4])
        expected.append("md5:" + hashlib.md5(payload[offset : offset + size], usedforsecurity=False).hexdigest())
        offset += size
        tails.add(",".join(fields[6:]))
    assert offset == len(payload)
    assert len(expected) >= 2 and len(set(expected)) == len(expected)
    assert len(tails) == 1, "the premise of this test: every packet carries the same side data"

    assert _parse_frame_hashes(printed.stdout) == tuple(expected)
