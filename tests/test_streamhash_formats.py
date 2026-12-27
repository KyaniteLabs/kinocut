"""Kinocut reads FFmpeg's stream-hash output to prove an approved audio stream was preserved.

FFmpeg writes that output in two shapes. Version 1, the default up to FFmpeg 8, names the hash on every
line. Version 2, the default from FFmpeg 9 on, names it once in a header. The samples below are real
output of one file, so both must yield the same tokens in the same order.
"""

from __future__ import annotations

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
