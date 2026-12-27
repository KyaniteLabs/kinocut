"""Kinocut reads FFmpeg's stream-hash output to prove an approved audio stream was preserved.

FFmpeg writes that output in two shapes. Version 1, the default up to FFmpeg 8, names the hash on every
line. Version 2, the default from FFmpeg 9 on, names it once in a header. The samples below are real
output of one file, so both must yield the same tokens in the same order.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from kinocut.engine_body_swap import _parse_stream_hashes

_FIRST = "fb35261bbdab3e276d8108071b6aa197eb31f7b0d9949eef1f75dde50f22c972"
_SECOND = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"

_VERSION_1 = f"#format: stream hash\n#tb 0: 1/44100\n#codec_id 0: aac\n0,a,SHA256={_FIRST}\n1,a,SHA256={_SECOND}\n"

# ffmpeg 9.1: -f streamhash -hash sha256 -
_VERSION_2 = (
    "#format: stream checksums\n"
    "#version: 2\n"
    "#hash: SHA256\n"
    "#extradata 0,                               5, e1d9202ffd952e4a2732fa1093c81702a05a553570e848fb8e670c958c05c101\n"
    "#software: Lavf63.16.100\n"
    "#tb 0: 1/44100\n"
    "#media_type 0: audio\n"
    "#codec_id 0: aac\n"
    "#sample_rate 0: 44100\n"
    "#channel_layout_name 0: mono\n"
    "#stream#, size, hash\n"
    f"0,       25912, {_FIRST}\n"
    f"1,           0, {_SECOND}\n"
)


def test_both_streamhash_versions_read_the_same_hashes_in_stream_order() -> None:
    expected = [f"sha256:{_FIRST}", f"sha256:{_SECOND}"]
    assert _parse_stream_hashes(_VERSION_1) == expected
    assert _parse_stream_hashes(_VERSION_2) == expected


def test_a_hash_that_is_not_sha256_and_a_shape_that_is_unknown_read_as_no_hashes() -> None:
    assert _parse_stream_hashes(_VERSION_2.replace("#hash: SHA256", "#hash: MD5")) == [], "header names the hash"
    assert _parse_stream_hashes(_VERSION_1.replace("SHA256=", "MD5=")) == [], "version 1 names it per line"
    assert _parse_stream_hashes("#format: something new\n") == [], "a format Kinocut does not know fails closed"
    assert _parse_stream_hashes("") == []


# ffmpeg 9.1 on an MP3, a FLAC and an OGG that carry the same ReplayGain tags. The stream hashes
# differ; the hash after "S=1" describes the tags and is the same in all three lines.
_TAGGED = (
    "#format: stream checksums\n#version: 2\n#hash: SHA256\n#stream#, size, hash\n"
    "0,       16300, f4aa58ccc13e5280069b1f8b820cec3131ca50ebd5544dd427a6cb1dd4361be7, S=1,       16, ad4268f92680cb4b4dad55a167f5740015547c12f796c6ddc9658b834693e46c\n"
    "0,       30753, 7b585fdafbfb9a0f99c80b6ed0272d8975b13db05d725ad39d8f727e6301e14f, S=1,       16, ad4268f92680cb4b4dad55a167f5740015547c12f796c6ddc9658b834693e46c\n"
    "0,        3421, c48697d3604d03626eacf9881e093dc758e8ced862ab88fd2e50179d51e00b48, S=1,       16, ad4268f92680cb4b4dad55a167f5740015547c12f796c6ddc9658b834693e46c\n"
)
_TAGGED_HASHES = [
    "sha256:f4aa58ccc13e5280069b1f8b820cec3131ca50ebd5544dd427a6cb1dd4361be7",
    "sha256:7b585fdafbfb9a0f99c80b6ed0272d8975b13db05d725ad39d8f727e6301e14f",
    "sha256:c48697d3604d03626eacf9881e093dc758e8ced862ab88fd2e50179d51e00b48",
]


def test_the_hash_of_coded_side_data_is_never_read_as_the_stream_hash() -> None:
    """Three different streams, one tag hash: taking the last field would call them all alike."""
    assert _parse_stream_hashes(_TAGGED) == _TAGGED_HASHES


@pytest.mark.parametrize(
    "line",
    [
        _TAGGED.splitlines()[4].replace("S=1", "S=2"),  # announces two elements, prints one
        _TAGGED.splitlines()[4].replace(", S=1,", ", 1,"),  # a tail Kinocut does not know
        _TAGGED.splitlines()[4].replace("       16", "sixteen"),
        _TAGGED.splitlines()[4].split(",")[0] + ", " + _TAGGED.splitlines()[4].split(",")[2],  # no size field
    ],
    ids=["count-mismatch", "unknown-tail", "size-not-a-number", "missing-size"],
)
def test_a_line_with_a_malformed_tail_yields_no_hash(line: str) -> None:
    assert _parse_stream_hashes("#hash: SHA256\n" + line + "\n") == []


def _stream_hash_output(path, *extra: str) -> str:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        pytest.skip("FFmpeg not installed")
    return subprocess.run(
        [
            ffmpeg,
            "-v",
            "error",
            "-i",
            str(path),
            "-map",
            "0:a",
            "-c",
            "copy",
            "-f",
            "streamhash",
            "-hash",
            "sha256",
            *extra,
            "-",
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    ).stdout


def _mp3(path, *, tagged: bool) -> Path:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        pytest.skip("FFmpeg not installed")
    command = [ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-c:a", "libmp3lame"]
    if tagged:
        command += ["-metadata", "REPLAYGAIN_TRACK_GAIN=-7.89 dB", "-metadata", "REPLAYGAIN_TRACK_PEAK=0.500000"]
    built = subprocess.run([*command, str(path)], capture_output=True, timeout=60)
    if built.returncode != 0:
        pytest.skip("this FFmpeg build cannot encode MP3")
    return path


def test_replaygain_tagged_audio_is_hashed_by_its_stream_and_not_by_its_tags(tmp_path) -> None:
    """Real FFmpeg. From 9 it prints the tags' hash after the stream hash; the stream hash must win."""
    from kinocut.engine_body_swap import _whole_audio_hashes

    plain = _mp3(tmp_path / "plain.mp3", tagged=False)
    tagged = _mp3(tmp_path / "tagged.mp3", tagged=True)
    default = _stream_hash_output(tagged)
    # Version 1 names the hash per line and has no side data; it is the reference where FFmpeg offers it.
    reference = subprocess.run(
        [
            shutil.which("ffmpeg"),
            "-v",
            "error",
            "-i",
            str(tagged),
            "-map",
            "0:a",
            "-c",
            "copy",
            "-f",
            "streamhash",
            "-hash",
            "sha256",
            "-format_version",
            "1",
            "-",
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    expected = _parse_stream_hashes(reference.stdout) if reference.returncode == 0 else _parse_stream_hashes(default)

    observed = _whole_audio_hashes(str(tagged), 1)
    assert observed == expected, "the stream hash is what version 1 reports"
    assert observed == _whole_audio_hashes(str(plain), 1), "tags are not stream bytes"
    if "S=" in default:
        tail = next(line for line in default.splitlines() if "S=" in line).split(",")[-1].strip()
        assert observed != ["sha256:" + tail.lower()], "the tags' hash was read as the stream hash"
