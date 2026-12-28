"""Scene/showinfo parsers must read real FFmpeg 9.1 decoder text verbatim.

Fixtures are verbatim stderr/stdout captured from FFmpeg 9.1
(libavfilter 12.8.100) running the exact commands the product runs:

- scene times: ``ffmpeg -i scene-clip.mp4 -vf "select='gt(scene,0.3)',showinfo"
  -f null -`` on a clip concatenated from three 1 s solid-color segments, so
  the only scene cuts sit at exactly 1.0 s and 2.0 s.
- showinfo integrity: ``ffmpeg -v info -i damaged.ts -map 0:v:0 -vf showinfo
  -frames:v 41 -f null -`` on a 2 s 10 fps mpeg2video transport stream with
  eight 0xff bytes overwritten at offset 7000. The real decoder printed both
  the classic ``[mpeg2video @ ...]`` diagnostics and FFmpeg 9.x's new
  ``[vist#0:0/mpeg2video @ ...] [dec:...] corrupt decoded frame`` line.
- frame/packet metadata: the ``ffprobe -show_frames``/``-show_packets`` JSON
  commands from ``kinocut.aivideo.inspection.temporal_checks`` on a clean
  25 frame 25 fps clip.

The ``configuration:`` banner line (a machine-specific configure command) is
replaced by a placeholder; no parsed line touches it.
"""

from __future__ import annotations

import json

import pytest

from kinocut.aivideo.inspection.temporal_checks import (
    _decoded_frame_metadata,
    _parse_showinfo_corrupt_intervals,
    _playable_video_end,
    _video_packet_end,
)
from kinocut.engine_detect_scenes import _parse_scene_times

SCENES_STDERR = """\
Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'scene-clip.mp4':
  Duration: 00:00:03.00, start: 0.000000, bitrate: 9 kb/s
  Stream #0:0[0x1](und): Video: h264 (High) (avc1 / 0x31637661), yuv420p(progressive), 160x120 [SAR 1:1 DAR 4:3], 5 kb/s, 25 fps, 25 tbr, 12800 tbn (default)
Stream mapping:
  Stream #0:0 -> #0:0 (h264 (native) -> wrapped_avframe (native))
Press [q] to stop, [?] for help
[Parsed_showinfo_1 @ 0x88ac6a340] config in time_base: 1/12800, frame_rate: 25/1
[Parsed_showinfo_1 @ 0x88ac6a340] config out time_base: 0/0, frame_rate: 0/0
[Parsed_showinfo_1 @ 0x88ac6a340] n:   0 pts:  12800 pts_time:1       duration:    512 duration_time:0.04    fmt:yuv420p cl:left sar:1/1 s:160x120 i:P iskey:1 type:I checksum:76CCA7AB plane_checksum:[E7F003B4 F2F394FF 64B00EF8] mean:[41 240 110] stdev:[0.0 0.0 0.0]
[Parsed_showinfo_1 @ 0x88ac6a340] color_range:unknown color_space:unknown color_primaries:unknown color_trc:unknown
Output #0, null, to 'pipe:':
  Metadata:
    encoder         : Lavf63.16.100
  Stream #0:0(und): Video: wrapped_avframe, yuv420p(progressive), 160x120 [SAR 1:1 DAR 4:3], q=2-31, 200 kb/s, 25 fps, 25 tbn (default)
    Metadata:
      encoder         : Lavc63.24.100 wrapped_avframe
[Parsed_showinfo_1 @ 0x88ac6a340] n:   1 pts:  25600 pts_time:2       duration:    512 duration_time:0.04    fmt:yuv420p cl:left sar:1/1 s:160x120 i:P iskey:0 type:B checksum:48DC561C plane_checksum:[859CBC59 16CDAA9A 81FCEF0B] mean:[81 91 81] stdev:[0.0 0.0 0.0]
[Parsed_showinfo_1 @ 0x88ac6a340] color_range:unknown color_space:unknown color_primaries:unknown color_trc:unknown
[out#0/null @ 0x88ac68180] video:1KiB audio:0KiB subtitle:0KiB other streams:0KiB global headers:0KiB muxing overhead: unknown
frame=    2 fps=0.0 q=-0.0 Lsize=N/A time=00:00:02.04 bitrate=N/A speed= 840x elapsed=0:00:00.00
"""

SHOWINFO_CLEAN_EXCERPT = """\
[Parsed_showinfo_0 @ 0x924c4a700] config in time_base: 1/12800, frame_rate: 25/1
[Parsed_showinfo_0 @ 0x924c4a700] config out time_base: 0/0, frame_rate: 0/0
[Parsed_showinfo_0 @ 0x924c4a700] n:   0 pts:      0 pts_time:0       duration:    512 duration_time:0.04    fmt:yuv420p cl:left sar:1/1 s:160x120 i:P iskey:1 type:I checksum:F8A7C6D2 plane_checksum:[7451A6B2 38209BB4 B0BB845D] mean:[111 131 130] stdev:[56.5 70.0 77.9]
[Parsed_showinfo_0 @ 0x924c4a700]   side data - H.26[45] User Data Unregistered SEI message: UUID=dc45e9bd-e6d9-48b7-962c-d820d923eeef
[Parsed_showinfo_0 @ 0x924c4a700] color_range:unknown color_space:unknown color_primaries:unknown color_trc:unknown
[Parsed_showinfo_0 @ 0x924c4a700] n:   1 pts:    512 pts_time:0.04    duration:    512 duration_time:0.04    fmt:yuv420p cl:left sar:1/1 s:160x120 i:P iskey:0 type:B checksum:3973C570 plane_checksum:[B9049E4A FF66A28F A2258488] mean:[111 132 130] stdev:[56.3 69.4 77.8]
[Parsed_showinfo_0 @ 0x924c4a700] color_range:unknown color_space:unknown color_primaries:unknown color_trc:unknown
[Parsed_showinfo_0 @ 0x924c4a700] n:   2 pts:   1024 pts_time:0.08    duration:    512 duration_time:0.04    fmt:yuv420p cl:left sar:1/1 s:160x120 i:P iskey:0 type:B checksum:392DCAE1 plane_checksum:[65F2A3D2 CBE6A378 9E918388] mean:[111 132 130] stdev:[56.0 68.8 77.9]
[Parsed_showinfo_0 @ 0x924c4a700] color_range:unknown color_space:unknown color_primaries:unknown color_trc:unknown
"""

SHOWINFO_CORRUPT_EXCERPT = """\
[mpeg2video @ 0x733058e00] ac-tex damaged at 2 1
[mpeg2video @ 0x733058e00] Warning MVs not available
[mpeg2video @ 0x733058e00] concealing 4 DC, 4 AC, 4 MV errors in P frame
[Parsed_showinfo_0 @ 0x732c98e40] config in time_base: 1/90000, frame_rate: 10/1
[Parsed_showinfo_0 @ 0x732c98e40] config out time_base: 0/0, frame_rate: 0/0
[Parsed_showinfo_0 @ 0x732c98e40] n:   0 pts:      0 pts_time:0       duration:   9000 duration_time:0.1     fmt:yuv420p cl:left sar:1/1 s:64x64 i:P iskey:1 type:I checksum:FAEE5440 plane_checksum:[D62348DF 2732EF40 AB4E1C12] mean:[85 124 135] stdev:[54.5 53.0 54.3]
[Parsed_showinfo_0 @ 0x732c98e40]   side data - AVPanScan: (24 bytes)
[Parsed_showinfo_0 @ 0x732c98e40]   side data - GOP timecode: 00:00:00:00
[Parsed_showinfo_0 @ 0x732c98e40] color_range:tv color_space:unknown color_primaries:unknown color_trc:unknown
Output #0, null, to 'pipe:':
  Metadata:
    encoder         : Lavf63.16.100
  Stream #0:0: Video: wrapped_avframe, yuv420p(tv, progressive), 64x64 [SAR 1:1 DAR 1:1], q=2-31, 200 kb/s, 10 fps, 10 tbn
    Metadata:
      encoder         : Lavc63.24.100 wrapped_avframe
[Parsed_showinfo_0 @ 0x732c98e40] n:   1 pts:   9000 pts_time:0.1     duration:   9000 duration_time:0.1     fmt:yuv420p cl:left sar:1/1 s:64x64 i:P iskey:0 type:P checksum:6C5C5729 plane_checksum:[102B4843 7438F0C7 599F1E10] mean:[84 124 135] stdev:[54.3 52.7 53.3]
[Parsed_showinfo_0 @ 0x732c98e40]   side data - AVPanScan: (24 bytes)
[Parsed_showinfo_0 @ 0x732c98e40] color_range:tv color_space:unknown color_primaries:unknown color_trc:unknown
[vist#0:0/mpeg2video @ 0x732c6c300] [dec:mpeg2video @ 0x73301c280] corrupt decoded frame
[Parsed_showinfo_0 @ 0x732c98e40] n:   2 pts:  18000 pts_time:0.2     duration:   9000 duration_time:0.1     fmt:yuv420p cl:left sar:1/1 s:64x64 i:P iskey:0 type:P checksum:253C4C1A plane_checksum:[9CAD3BD8 1B2CF6F8 775F193B] mean:[84 126 134] stdev:[52.0 50.0 52.0]
[Parsed_showinfo_0 @ 0x732c98e40]   side data - AVPanScan: (24 bytes)
[Parsed_showinfo_0 @ 0x732c98e40] color_range:tv color_space:unknown color_primaries:unknown color_trc:unknown
[Parsed_showinfo_0 @ 0x732c98e40] n:   3 pts:  27000 pts_time:0.3     duration:   9000 duration_time:0.1     fmt:yuv420p cl:left sar:1/1 s:64x64 i:P iskey:0 type:P checksum:617C47FB plane_checksum:[5F09365D 712AF9D0 153417BF] mean:[83 126 134] stdev:[50.5 48.7 51.1]
[Parsed_showinfo_0 @ 0x732c98e40]   side data - AVPanScan: (24 bytes)
"""

FRAMES_JSON = """\
{
    "frames": [
        {
            "best_effort_timestamp_time": "0.000000",
            "duration_time": "0.040000",
            "side_data_list": [
                {
                    "side_data_type": "H.26[45] User Data Unregistered SEI message"
                }
            ]
        },
        {
            "best_effort_timestamp_time": "0.040000",
            "duration_time": "0.040000"
        },
        {
            "best_effort_timestamp_time": "0.080000",
            "duration_time": "0.040000"
        },
        {
            "best_effort_timestamp_time": "0.120000",
            "duration_time": "0.040000"
        }
    ]
}
"""

PACKETS_JSON = """\
{
    "packets": [
        {
            "pts_time": "0.000000",
            "dts_time": "-0.080000",
            "duration_time": "0.040000"
        },
        {
            "pts_time": "0.160000",
            "dts_time": "-0.040000",
            "duration_time": "0.040000"
        },
        {
            "pts_time": "0.080000",
            "dts_time": "0.000000",
            "duration_time": "0.040000"
        },
        {
            "pts_time": "0.040000",
            "dts_time": "0.040000",
            "duration_time": "0.040000"
        }
    ]
}
"""


class _Completed:
    """Stand-in for _run_command's CompletedProcess with the captured stdout."""

    def __init__(self, stdout: str) -> None:
        self.stdout = stdout
        self.stderr = ""


def test_real_scene_select_stderr_yields_the_built_cut_times():
    times = _parse_scene_times(SCENES_STDERR)
    # The clip is three concatenated 1 s solid-color segments: cuts at 1 s, 2 s.
    assert times == [1.0, 2.0]
    # Independent count: FFmpeg 9.1 prints integer times without a decimal.
    assert SCENES_STDERR.count("pts_time:") == len(times)


def test_real_scene_parser_ignores_progress_lines_and_torn_lines():
    # A truncated frame line without a number after pts_time: must not crash
    # or invent a time; the progress line carries "time" but not pts_time.
    torn = SCENES_STDERR.replace("pts_time:1 ", "pts_time:")
    assert _parse_scene_times(torn) == [2.0]
    assert _parse_scene_times("frame=    2 fps=0.0 q=-0.0 Lsize=N/A time=00:00:02.04") == []


def test_real_clean_showinfo_stderr_reports_no_corrupt_intervals():
    assert _parse_showinfo_corrupt_intervals(SHOWINFO_CLEAN_EXCERPT, 0.12, 0.12) == ()


def test_real_corrupt_stderr_bounds_each_diagnostic_to_its_frame():
    # The classic [mpeg2video @ ...] "ac-tex damaged"/"concealing" pair sits
    # before the n:0 frame line, and FFmpeg 9's nested-component line sits
    # before the n:2 line. Each interval is its own frame's span; the clean
    # frame n:1 between them owns none.
    intervals = _parse_showinfo_corrupt_intervals(SHOWINFO_CORRUPT_EXCERPT, 4.0, 4.0)
    assert [(round(interval.start, 6), round(interval.end, 6)) for interval in intervals] == [(0.0, 0.1), (0.2, 0.3)]
    assert all(interval.reason_code == "decode_error" for interval in intervals)


def test_ffmpeg_9_1_nested_component_corrupt_line_is_flagged():
    # FFmpeg 9.1 prints its corrupt-frame diagnostic with a nested component
    # prefix: "[vist#0:0/mpeg2video @ ...] [dec:mpeg2video @ ...] corrupt
    # decoded frame". The parser strips every component prefix, so the line
    # reads as "corrupt decoded frame" and the next showinfo frame owns the
    # interval. This test pinned the gap until the parser was fixed (#974);
    # it now holds the fix.
    new_style_only = (
        "[vist#0:0/mpeg2video @ 0x732c6c300] [dec:mpeg2video @ 0x73301c280] corrupt decoded frame\n"
        "[Parsed_showinfo_0 @ 0x732c98e40] n:   2 pts:  18000 pts_time:0.2     duration:   9000 duration_time:0.1"
    )
    intervals = _parse_showinfo_corrupt_intervals(new_style_only, 4.0, 4.0)
    assert len(intervals) == 1
    assert intervals[0].start == pytest.approx(0.2)
    assert intervals[0].end == pytest.approx(0.3)
    assert intervals[0].reason_code == "decode_error"


def test_real_frame_metadata_json_gives_the_built_frame_grid(monkeypatch):
    monkeypatch.setattr(
        "kinocut.aivideo.inspection.temporal_checks._run_command",
        lambda *args, **kwargs: _Completed(FRAMES_JSON),
    )
    metadata = _decoded_frame_metadata("descriptor-backed-source")
    assert len(metadata) == FRAMES_JSON.count("best_effort_timestamp_time")
    assert all(duration == pytest.approx(0.04) for _, duration in metadata)
    assert _playable_video_end(metadata) == pytest.approx(0.12 + 0.04)


def test_real_packet_json_out_of_pts_order_still_bounds_the_media(monkeypatch):
    # FFprobe lists packets in decode order; the captured excerpt starts at
    # pts 0.0 and its latest end must still be the last pts + duration.
    monkeypatch.setattr(
        "kinocut.aivideo.inspection.temporal_checks._run_command",
        lambda *args, **kwargs: _Completed(PACKETS_JSON),
    )
    assert _video_packet_end("descriptor-backed-source") == pytest.approx(0.16 + 0.04)


def test_damaged_frame_metadata_json_fails_closed(monkeypatch):
    # A payload of another shape (no frames key) is refused, per the product's
    # own promise: "inspection frame count is invalid or exceeds its limit".
    monkeypatch.setattr(
        "kinocut.aivideo.inspection.temporal_checks._run_command",
        lambda *args, **kwargs: _Completed(json.dumps({"frames": []})),
    )
    from kinocut.errors import MCPVideoError

    with pytest.raises(MCPVideoError, match="inspection frame count is invalid"):
        _decoded_frame_metadata("descriptor-backed-source")
