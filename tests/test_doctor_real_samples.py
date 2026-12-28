"""The doctor's version parser must read the real `ffmpeg -version` banner.

The fixtures below are the verbatim first stdout lines of `ffmpeg -version`
and `ffprobe -version` from FFmpeg 9.1 (Homebrew ffmpeg-full 9.1, libavfilter
12.8.100). The host probe (`kinocut.host_probes._command_version`) hands the
parser exactly the first stdout line, so only that line is captured here.
"""

from kinocut.doctor import _is_recognized_ffmpeg_snapshot, _parse_ffmpeg_version

FFMPEG_9_1_FIRST_LINE = "ffmpeg version 9.1 Copyright (c) 2000-2026 the FFmpeg developers"
FFPROBE_9_1_FIRST_LINE = "ffprobe version 9.1 Copyright (c) 2007-2026 the FFmpeg developers"


def test_real_ffmpeg_9_1_banner_parses_major_nine():
    assert _parse_ffmpeg_version(FFMPEG_9_1_FIRST_LINE) == 9


def test_real_ffprobe_9_1_banner_parses_major_nine():
    assert _parse_ffmpeg_version(FFPROBE_9_1_FIRST_LINE, tool_name="ffprobe") == 9


def test_real_banner_minor_is_not_folded_into_major():
    # 9.1 must be major 9, not 91: the banner says "9.1", the regex takes (\d+).
    banner = FFMPEG_9_1_FIRST_LINE.replace("9.1", "9.1.1")
    assert _parse_ffmpeg_version(banner) == 9


def test_truncated_real_banner_fails_closed_to_none():
    # A banner cut off before the version number must not yield a version:
    # the doctor then reports "unrecognized_version" instead of guessing.
    assert _parse_ffmpeg_version("ffmpeg version") is None
    assert _parse_ffmpeg_version("ffmpeg version Copyright (c) 2000-2026") is None


def test_empty_banner_is_none():
    assert _parse_ffmpeg_version(None) is None
    assert _parse_ffmpeg_version("") is None


def test_a_line_of_another_shape_is_none():
    # The tblend/progress line FFmpeg prints on stderr must never parse.
    assert _parse_ffmpeg_version("frame=   50 fps=0.0 q=-0.0 Lsize=N/A time=00:00:02.00") is None
    # Another tool's banner must not parse for ffmpeg's probe.
    assert _parse_ffmpeg_version(FFPROBE_9_1_FIRST_LINE) is None


def test_n_prefixed_banner_still_parses_the_major():
    # The parser deliberately accepts an "n" prefix (see its regex); pin it.
    assert _parse_ffmpeg_version("ffmpeg version n7.1.1-9-g8b10d154db") == 7


def test_git_snapshot_banner_shape_is_recognized_without_a_major():
    # The snapshot shapes come from _is_recognized_ffmpeg_snapshot's own
    # regex; no snapshot binary is installed here, so these lines exercise
    # the shapes the code promises to accept rather than a captured banner.
    assert _parse_ffmpeg_version("ffmpeg version N-111111-gdeadbeef") is None
    assert _is_recognized_ffmpeg_snapshot("ffmpeg version N-111111-gdeadbeef", "ffmpeg")
    assert _is_recognized_ffmpeg_snapshot("ffmpeg version git-2024-01-01-abcdef0", "ffmpeg")
    assert not _is_recognized_ffmpeg_snapshot("ffmpeg version", "ffmpeg")
