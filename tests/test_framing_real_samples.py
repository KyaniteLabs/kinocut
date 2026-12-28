"""Framing and black-lead readers must read real FFmpeg 9.1 cropdetect/blackdetect text.

Fixtures are verbatim stderr captured from FFmpeg 9.1 (libavfilter 12.8.100)
running the exact commands the product runs:

- cropdetect: ``ffmpeg -v info -i letterbox.mp4 -vf cropdetect=limit=18:round=2
  -frames:v 3 -f null -`` on a clip built as a 320x180 picture padded onto a
  320x240 black canvas at y=30, so the only true crop box is 320:180:0:30.
- blackdetect: ``ffmpeg -v info -i blacklead.mp4 -t 10.000 -vf
  setpts=PTS-STARTPTS,blackdetect=d=0 -f null -`` on a clip of 1 s black
  followed by 1 s picture (50 frames @ 25 fps).

The ``configuration:`` banner line (a machine-specific configure command) is
replaced by a placeholder; no parsed line touches it.
"""

from __future__ import annotations

import subprocess

import pytest

from kinocut.models import VideoInfo
from kinocut.quality_framing import _parse_cropdetect_boxes
from kinocut.quality_lead import find_black_lead

CROPDETECT_STDERR = """\
ffmpeg version 9.1 Copyright (c) 2000-2026 the FFmpeg developers
  built with Apple clang version 21.0.0 (clang-2100.4.1.1)
  <configuration banner line trimmed: machine-specific configure flags>
Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'letterbox.mp4':
  Duration: 00:00:02.00, start: 0.000000, bitrate: 240 kb/s
  Stream #0:0[0x1](und): Video: h264 (High) (avc1 / 0x31637661), yuv420p(progressive), 320x240 [SAR 1:1 DAR 4:3], 235 kb/s, 25 fps, 25 tbr, 12800 tbn (default)
Stream mapping:
  Stream #0:0 -> #0:0 (h264 (native) -> wrapped_avframe (native))
Output #0, null, to 'pipe:':
  Stream #0:0(und): Video: wrapped_avframe, yuv420p(progressive), 320x240 [SAR 1:1 DAR 4:3], q=2-31, 200 kb/s, 25 fps, 25 tbn (default)
[Parsed_cropdetect_0 @ 0x8fd00a640] x1:0 x2:319 y1:30 y2:209 w:320 h:180 x:0 y:30 pts:1024 t:0.080000 limit:18.000000 crop=320:180:0:30
[Parsed_cropdetect_0 @ 0x8fd00a640] x1:0 x2:319 y1:30 y2:209 w:320 h:180 x:0 y:30 pts:1536 t:0.120000 limit:18.000000 crop=320:180:0:30
[out#0/null @ 0x8fd008780] video:1KiB audio:0KiB subtitle:0KiB other streams:0KiB global headers:0KiB muxing overhead: unknown
frame=    3 fps=0.0 q=-0.0 Lsize=N/A time=00:00:00.12 bitrate=N/A speed=53.5x elapsed=0:00:00.00
"""

BLACKLEAD_STDERR_TAIL = """\
Output #0, null, to 'pipe:':
  Stream #0:0(und): Video: wrapped_avframe, yuv420p(progressive), 160x120 [SAR 1:1 DAR 4:3], q=2-31, 200 kb/s, 25 fps, 25 tbn (default)
[Parsed_blackdetect_1 @ 0x8fd033b40] black_start:0 black_end:1 black_duration:1
[out#0/null @ 0x8fd031980] video:21KiB audio:0KiB subtitle:0KiB other streams:0KiB global headers:0KiB muxing overhead: unknown
frame=   50 fps=0.0 q=-0.0 Lsize=N/A time=00:00:02.00 bitrate=N/A speed= 573x elapsed=0:00:00.00
"""

ALLBLACK_STDERR_TAIL = """\
Output #0, null, to 'pipe:':
  Stream #0:0(und): Video: wrapped_avframe, yuv420p(progressive), 160x120 [SAR 1:1 DAR 4:3], q=2-31, 200 kb/s, 25 fps, 25 tbn (default)
[Parsed_blackdetect_1 @ 0x87cc5e340] black_start:0 black_end:1.96 black_duration:1.96
[out#0/null @ 0x87cc31980] video:24KiB audio:0KiB subtitle:0KiB other streams:0KiB global headers:0KiB muxing overhead: unknown
frame=   50 fps=0.0 q=-0.0 Lsize=N/A time=00:00:02.00 bitrate=N/A speed= 500x elapsed=0:00:00.00
"""


def test_real_cropdetect_lines_yield_the_built_geometry():
    boxes = _parse_cropdetect_boxes(CROPDETECT_STDERR)
    # Independent count: every "crop=" occurrence in the captured text.
    assert len(boxes) == CROPDETECT_STDERR.count("crop=")
    # The clip was built with the picture at y=30 on a 320x240 canvas.
    assert set(boxes) == {(320, 180, 0, 30)}


def test_truncated_cropdetect_line_is_skipped():
    # A torn stderr line that stops before the crop box must not yield a box.
    truncated = CROPDETECT_STDERR.split("crop=")[0]
    assert _parse_cropdetect_boxes(truncated) == []


def test_negative_offsets_are_refused_even_where_the_regex_matches():
    # The parser's own filter (w,h > 0, x,y >= 0) must hold on real-shaped text.
    assert _parse_cropdetect_boxes("crop=320:180:-4:30") == []
    assert _parse_cropdetect_boxes("crop=320:-180:0:30") == []
    assert _parse_cropdetect_boxes("crop=0:180:0:30") == []


@pytest.fixture
def stubbed_probe(tmp_path, monkeypatch):
    """Replace the probe step so the parser test stays text-only."""

    def _probe(video):
        return VideoInfo(path=video, duration=2.0, width=160, height=120, fps=25.0, codec="h264")

    monkeypatch.setattr("kinocut.quality_lead.probe", _probe)
    return tmp_path / "source.mp4"


def _stub_ffmpeg_run(monkeypatch, stderr: str) -> list[list[str]]:
    commands: list[list[str]] = []

    def _run(cmd, **kwargs):
        commands.append(list(cmd))
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr=stderr)

    monkeypatch.setattr("kinocut.quality_lead.subprocess.run", _run)
    return commands


def test_real_blackdetect_line_gives_the_built_black_leader(stubbed_probe, monkeypatch):
    commands = _stub_ffmpeg_run(monkeypatch, BLACKLEAD_STDERR_TAIL)
    lead, note = find_black_lead(str(stubbed_probe))
    # The clip is 1 s black + 1 s picture at 25 fps: the lead is one second,
    # minus the half-frame slack the caller applies.
    assert lead == pytest.approx(1.0 - 0.5 / 25.0)
    assert note == "1.000 s black leader before the first picture frame"
    # The command the product runs is the captured one.
    assert commands[0][commands[0].index("-vf") + 1] == "setpts=PTS-STARTPTS,blackdetect=d=0"


def test_real_all_black_clip_is_refused_as_source_is_black(stubbed_probe, monkeypatch):
    # FFmpeg 9.1 prints black_end:1.96 for a 2.0 s all-black clip: the final
    # frame interval never closes. The parser's 2x slack margin must absorb
    # that and still fail closed instead of reporting a picture frame.
    _stub_ffmpeg_run(monkeypatch, ALLBLACK_STDERR_TAIL)
    lead, note = find_black_lead(str(stubbed_probe))
    assert lead is None
    assert note == "no picture throughout its 2.0 s: source is black"


def test_truncated_blackdetect_line_reports_no_black_segment(stubbed_probe, monkeypatch):
    # Missing the black_duration field: the regex must not match a torn line.
    torn = BLACKLEAD_STDERR_TAIL.replace("black_start:0 black_end:1 black_duration:1", "black_start:0 black_end:1")
    _stub_ffmpeg_run(monkeypatch, torn)
    lead, note = find_black_lead(str(stubbed_probe))
    assert lead is None
    assert note == "black-lead scan reported no black segment"
