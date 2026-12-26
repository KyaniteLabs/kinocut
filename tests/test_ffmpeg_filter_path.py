"""Escaping rules for paths embedded in FFmpeg filter option values.

Regression cover for two historical bugs, both verified against a real
``subtitles=`` burn-in (ffmpeg 7.x):

1. The Windows subtitle failure: an unquoted filter option value is unescaped
   twice, so a single-pass escape leaves the drive-letter colon acting as an
   option separator and lets the backslashes be eaten as escape characters.
2. The POSIX regressions of the first fix: unconditional backslash
   normalisation corrupted legal POSIX filenames (``/tmp/a\\b.ass`` opened as
   ``/tmp/a/b.ass``), and the filtergraph metacharacters ``, ; [ ] =`` passed
   through raw, splitting the filtergraph.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from kinocut.engine import probe, subtitles
from kinocut.ffmpeg_helpers import _escape_ffmpeg_filter_path
from tests.subtitle_render_test_support import _make_testsrc_video, requires_ffmpeg


class TestWindowsPaths:
    def test_windows_path_survives_both_unescaping_passes(self):
        # Unquoted with a double-escaped colon and forward-slashed separators:
        # quoting does not protect a colon from the option parser.
        assert _escape_ffmpeg_filter_path(r"C:\kctest\subs.ass") == "C\\\\:/kctest/subs.ass"

    def test_windows_unc_path_is_normalised(self):
        assert _escape_ffmpeg_filter_path(r"\\server\share\subs.ass") == "//server/share/subs.ass"


class TestPosixPaths:
    def test_plain_posix_path_is_quoted(self):
        assert _escape_ffmpeg_filter_path("/tmp/kinocut/subs.ass") == "'/tmp/kinocut/subs.ass'"

    def test_literal_backslash_is_preserved_not_eaten(self):
        # Regression: the unquoted form corrupted /tmp/a\b.ass into /tmp/a/b.ass.
        # The quoted single-pass form lets the backslash reach the filter.
        assert _escape_ffmpeg_filter_path("/tmp/a\\b.ass") == "'/tmp/a\\\\b.ass'"

    def test_filtergraph_metacharacters_are_escaped(self):
        # Regression: , ; [ ] = passed through raw and split the filtergraph.
        assert _escape_ffmpeg_filter_path("x,y.ass") == "'x\\,y.ass'"
        assert _escape_ffmpeg_filter_path("x;y.ass") == "'x\\;y.ass'"
        assert _escape_ffmpeg_filter_path("x[y].ass") == "'x\\[y\\].ass'"
        assert _escape_ffmpeg_filter_path("a=b.ass") == "'a\\=b.ass'"

    def test_posix_path_with_a_colon_is_escaped(self):
        assert _escape_ffmpeg_filter_path("/tmp/a:b/subs.ass") == "'/tmp/a\\:b/subs.ass'"


@requires_ffmpeg
@pytest.mark.skipif(os.name != "nt", reason="drive-qualified backslash paths require native Windows")
def test_windows_drive_and_backslash_paths_render_with_ffmpeg(tmp_path: Path):
    workdir = tmp_path / "drive path"
    workdir.mkdir()
    source = workdir / "source clip.mp4"
    subtitle = workdir / "caption file.srt"
    output = workdir / "rendered clip.mp4"

    for path in (source, subtitle, output):
        assert path.drive
        assert "\\" in str(path)

    _make_testsrc_video(source, 160, 120, seconds=1)
    subtitle.write_text("1\n00:00:00,000 --> 00:00:00,800\nWindows path\n", encoding="utf-8")

    result = subtitles(str(source), str(subtitle), output_path=str(output))

    assert result.success is True
    assert output.is_file()
    assert probe(str(output)).duration > 0
