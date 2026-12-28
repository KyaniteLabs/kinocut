"""Corruption parsing must read FFmpeg 9.1 decoder diagnostics verbatim.

SHOWINFO_CORRUPT_STDERR is the verbatim stderr (media replaced by this text)
of ``ffmpeg -v info -i damaged.ts -map 0:v:0 -vf showinfo -frames:v 41
-f null -`` — the integrity scan ``inspect_temporal_media`` runs — on
FFmpeg 9.1 decoding a 2 s 10 fps mpeg2video transport stream whose payload
bytes were overwritten at two offsets. FFmpeg 9.1 printed three real
corruption diagnostics: the classic ``[mpeg2video @ ...] ac-tex damaged``
and ``concealing`` pair, and the new nested-component line
``[vist#0:0/mpeg2video @ ...] [dec:mpeg2video @ ...] corrupt decoded
frame`` right before the frame at pts_time:0.2. No media bytes are
committed; the text carries only FFmpeg's own diagnostics.
"""

from __future__ import annotations

import pytest

from kinocut.aivideo.inspection.temporal_checks import _parse_showinfo_corrupt_intervals
from kinocut.defaults import DEFAULT_FPS

SHOWINFO_CORRUPT_STDERR = "[mpeg2video @ 0xc53074e00] too many threads/slices (5), reducing to 4\n[mpeg2video @ 0xc53074e00] ac-tex damaged at 2 1\n[mpeg2video @ 0xc53074e00] Warning MVs not available\n[mpeg2video @ 0xc53074e00] concealing 4 DC, 4 AC, 4 MV errors in P frame\n[Parsed_showinfo_0 @ 0xc53009380] config in time_base: 1/90000, frame_rate: 10/1\n[Parsed_showinfo_0 @ 0xc53009380] config out time_base: 0/0, frame_rate: 0/0\n[Parsed_showinfo_0 @ 0xc53009380] n:   0 pts:      0 pts_time:0       duration:   9000 duration_time:0.1     fmt:yuv420p cl:left sar:1/1 s:64x64 i:P iskey:1 type:I checksum:FAEE5440 plane_checksum:[D62348DF 2732EF40 AB4E1C12] mean:[85 124 135] stdev:[54.5 53.0 54.3]\n[Parsed_showinfo_0 @ 0xc53009380]   side data - AVPanScan: (24 bytes)\n[Parsed_showinfo_0 @ 0xc53009380]   side data - GOP timecode: 00:00:00:00\n[Parsed_showinfo_0 @ 0xc53009380] color_range:tv color_space:unknown color_primaries:unknown color_trc:unknown\nOutput #0, null, to 'pipe:':\n  Metadata:\n    encoder         : Lavf63.16.100\n  Stream #0:0: Video: wrapped_avframe, yuv420p(tv, progressive), 64x64 [SAR 1:1 DAR 1:1], q=2-31, 200 kb/s, 10 fps, 10 tbn\n    Metadata:\n      encoder         : Lavc63.24.100 wrapped_avframe\n[Parsed_showinfo_0 @ 0xc53009380] n:   1 pts:   9000 pts_time:0.1     duration:   9000 duration_time:0.1     fmt:yuv420p cl:left sar:1/1 s:64x64 i:P iskey:0 type:P checksum:6C5C5729 plane_checksum:[102B4843 7438F0C7 599F1E10] mean:[84 124 135] stdev:[54.3 52.7 53.3]\n[Parsed_showinfo_0 @ 0xc53009380]   side data - AVPanScan: (24 bytes)\n[Parsed_showinfo_0 @ 0xc53009380] color_range:tv color_space:unknown color_primaries:unknown color_trc:unknown\n[vist#0:0/mpeg2video @ 0xc52c68300] [dec:mpeg2video @ 0xc53024280] corrupt decoded frame\n[Parsed_showinfo_0 @ 0xc53009380] n:   2 pts:  18000 pts_time:0.2     duration:   9000 duration_time:0.1     fmt:yuv420p cl:left sar:1/1 s:64x64 i:P iskey:0 type:P checksum:253C4C1A plane_checksum:[9CAD3BD8 1B2CF6F8 775F193B] mean:[84 126 134] stdev:[52.0 50.0 52.0]\n[Parsed_showinfo_0 @ 0xc53009380]   side data - AVPanScan: (24 bytes)\n[Parsed_showinfo_0 @ 0xc53009380] color_range:tv color_space:unknown color_primaries:unknown color_trc:unknown\n[Parsed_showinfo_0 @ 0xc53009380] n:   3 pts:  27000 pts_time:0.3     duration:   9000 duration_time:0.1     fmt:yuv420p cl:left sar:1/1 s:64x64 i:P iskey:0 type:P checksum:617C47FB plane_checksum:[5F09365D 712AF9D0 153417BF] mean:[83 126 134] stdev:[50.5 48.7 51.1]\n[Parsed_showinfo_0 @ 0xc53009380]   side data - AVPanScan: (24 bytes)\n[Parsed_showinfo_0 @ 0xc53009380] color_range:tv color_space:unknown color_primaries:unknown color_trc:unknown\n"

NESTED_ONLY_CORRUPT_STDERR = "\n".join(
    (
        "[vist#0:0/mpeg2video @ 0xc52c68300] [dec:mpeg2video @ 0xc53024280] corrupt decoded frame",
        "[Parsed_showinfo_0 @ 0xc53009380] n:   2 pts:  18000 pts_time:0.2     duration:   9000 duration_time:0.1",
    )
)


def test_real_ffmpeg9_stderr_flags_every_corruption_diagnostic():
    # Three printed diagnostics coalesce into two frame spans: the classic
    # pair both precede frame n:0, the nested line precedes frame n:2.
    assert SHOWINFO_CORRUPT_STDERR.count("corrupt decoded frame") == 1
    assert SHOWINFO_CORRUPT_STDERR.count("ac-tex damaged") == 1
    assert SHOWINFO_CORRUPT_STDERR.count("concealing ") == 1

    intervals = _parse_showinfo_corrupt_intervals(SHOWINFO_CORRUPT_STDERR, 2.0, 2.0)

    assert [(item.start, item.end) for item in intervals] == [
        (pytest.approx(0.0), pytest.approx(0.1)),
        (pytest.approx(0.2), pytest.approx(0.3)),
    ]
    assert all(item.reason_code == "decode_error" for item in intervals)


def test_ffmpeg9_nested_component_corrupt_line_flags_the_decoded_frame():
    intervals = _parse_showinfo_corrupt_intervals(NESTED_ONLY_CORRUPT_STDERR, 4.0, 4.0)

    assert len(intervals) == 1
    assert intervals[0].start == pytest.approx(0.2)
    assert intervals[0].end == pytest.approx(0.3)


@pytest.mark.parametrize(
    ("stderr", "expected_start"),
    (
        # FFmpeg 5-8 wordings: component-prefixed "in stream N" and the
        # colon-prefixed decode error stay recognised.
        (
            "\n".join(
                (
                    "[mpeg2video @ 0x1234] corrupt decoded frame in stream 0",
                    "[Parsed_showinfo_0] n: 2 pts: 18000 pts_time:0.2 pos: 7000",
                )
            ),
            0.2,
        ),
        (
            "\n".join(
                (
                    "error while decoding stream #0:0: Invalid data found when processing input",
                    "[Parsed_showinfo_0] n: 1 pts: 9000 pts_time:0.1 pos: 4000",
                )
            ),
            0.1,
        ),
        (
            "\n".join(
                (
                    "[mpeg2video @ 0x1234] ac-tex damaged at 2 1",
                    "[mpeg2video @ 0x1234] concealing 4 DC, 4 AC, 4 MV errors in P frame",
                    "[Parsed_showinfo_0] n: 0 pts: 0 pts_time:0 pos: 1",
                )
            ),
            0.0,
        ),
    ),
)
def test_older_ffmpeg_corruption_wordings_still_yield_intervals(stderr, expected_start):
    intervals = _parse_showinfo_corrupt_intervals(stderr, 4.0, 4.0)

    assert len(intervals) == 1
    assert intervals[0].start == pytest.approx(expected_start)
    assert intervals[0].end > intervals[0].start


@pytest.mark.parametrize(
    "stderr",
    (
        # Decoder mentions in stream mapping, benign nested decoder messages,
        # marker phrases in metadata or source names are not corruption.
        "\n".join(
            (
                "Stream mapping:",
                "  Stream #0:0 -> #0:0 (mpeg2video (native) -> wrapped_avframe (native))",
                "[Parsed_showinfo_0 @ 0x1] n:   0 pts:      0 pts_time:0       duration:   9000 duration_time:0.1",
            )
        ),
        "\n".join(
            (
                "[vist#0:0/mpeg2video @ 0x1] [dec:mpeg2video @ 0x2] Warning MVs not available",
                "[Parsed_showinfo_0 @ 0x1] n:   0 pts:      0 pts_time:0       duration:   9000 duration_time:0.1",
            )
        ),
        "\n".join(
            (
                "[mov @ 0x1234] metadata title=concealing client",
                "[Parsed_showinfo_0 @ 0x1] n:   0 pts: 0 pts_time:0.0 pos: 1",
            )
        ),
        "\n".join(
            (
                "Input #0, mov, from 'invalid frame.mov':",
                "[Parsed_showinfo_0 @ 0x1] n:   0 pts: 0 pts_time:0.0 pos: 1",
            )
        ),
    ),
)
def test_lines_that_merely_mention_decoders_are_not_corruption(stderr):
    assert _parse_showinfo_corrupt_intervals(stderr, 1.0, 1.0) == ()


def test_damaged_capture_stays_bounded_and_privacy_safe():
    # A further-damaged copy of the capture: one diagnostic torn mid-word
    # (never a marker, so it invents nothing), one nested diagnostic before
    # the last frame, and one trailing diagnostic whose frame never reached
    # showinfo. Nothing resolves the trailing one and there is no undecoded
    # tail, so it is reported over the final decoded frame's span instead of
    # being dropped.
    damaged = "\n".join(
        (
            *SHOWINFO_CORRUPT_STDERR.splitlines(),
            "[vist#0:0/mpeg2video @ 0xc52c68300] [dec:mpeg2video @ 0xc53024280] corrupt decoded fra",
            "[Parsed_showinfo_0 @ 0xc53009380] n:   3 pts:  27000 pts_time:0.3     duration:   9000 duration_time:0.1",
            "[vist#0:0/mpeg2video @ 0xc52c68300] [dec:mpeg2video @ 0xc53024280] corrupt decoded frame",
            "[Parsed_showinfo_0 @ 0xc53009380] n:   4 pts:  36000 pts_time:0.4     duration:   9000 duration_time:0.1",
            "[vist#0:0/mpeg2video @ 0xc52c68300] [dec:mpeg2video @ 0xc53024280] corrupt decoded frame",
        )
    )

    intervals = _parse_showinfo_corrupt_intervals(damaged, 2.0, 2.0)

    assert [(item.start, item.end) for item in intervals] == [
        (pytest.approx(0.0), pytest.approx(0.1)),
        (pytest.approx(0.2), pytest.approx(0.3)),
        (pytest.approx(0.4), pytest.approx(0.5)),
        (pytest.approx(0.4), pytest.approx(2.0)),
    ]
    assert all(0.0 <= item.start < item.end <= 2.0 for item in intervals)
    assert all(item.reason_code == "decode_error" for item in intervals)
    dumped = "[" + ", ".join(item.model_dump_json() for item in intervals) + "]"
    assert "vist" not in dumped and "damaged" not in dumped and "0xc53009380" not in dumped


def test_trailing_ffmpeg9_diagnostic_flags_the_undecoded_tail():
    # A diagnostic after the last decoded frame promises the undecoded tail
    # up to the trusted media end is corrupt.
    stderr = "\n".join(
        (
            "[Parsed_showinfo_0 @ 0x1] n:   3 pts:  27000 pts_time:0.3     duration:   9000 duration_time:0.1",
            "[vist#0:0/mpeg2video @ 0x1] [dec:mpeg2video @ 0x2] corrupt decoded frame",
        )
    )

    intervals = _parse_showinfo_corrupt_intervals(stderr, 0.4, 2.0)

    assert [(item.start, item.end) for item in intervals] == [(pytest.approx(0.4), pytest.approx(2.0))]


def test_trailing_diagnostic_without_an_undecoded_tail_is_still_reported():
    # The whole media decoded, yet the decoder printed corruption after the
    # last frame reached showinfo: no later frame resolves it and there is no
    # tail to attach it to. It is reported over the final decoded frame's
    # span, never dropped.
    stderr = "\n".join(
        (
            "[Parsed_showinfo_0 @ 0x1] n:   3 pts:  27000 pts_time:0.3     duration:   9000 duration_time:0.1",
            "[vist#0:0/mpeg2video @ 0x1] [dec:mpeg2video @ 0x2] corrupt decoded frame",
        )
    )

    intervals = _parse_showinfo_corrupt_intervals(stderr, 0.4, 0.4)

    assert [(item.start, item.end) for item in intervals] == [(pytest.approx(0.3), pytest.approx(0.4))]
    assert all(item.reason_code == "decode_error" for item in intervals)


def test_a_zero_duration_frame_does_not_clear_pending_corruption():
    # The corrupted frame printed duration_time:0, which cannot bound an
    # interval; the diagnostic stays pending and the next decoded frame
    # resolves it.
    stderr = "\n".join(
        (
            "[vist#0:0/mpeg2video @ 0x1] [dec:mpeg2video @ 0x2] corrupt decoded frame",
            "[Parsed_showinfo_0 @ 0x1] n:   4 pts:  36000 pts_time:0.4     duration:   9000 duration_time:0",
            "[Parsed_showinfo_0 @ 0x1] n:   5 pts:  45000 pts_time:0.5     duration:   9000 duration_time:0.1",
        )
    )

    intervals = _parse_showinfo_corrupt_intervals(stderr, 0.6, 0.6)

    assert [(item.start, item.end) for item in intervals] == [(pytest.approx(0.5), pytest.approx(0.6))]


def test_a_pending_diagnostic_left_on_a_final_zero_duration_frame_is_reported():
    # Same defect with the zero-duration frame last: nothing ever resolves
    # the diagnostic, so the end-of-stderr report bounds it by one nominal
    # frame width at the decoded end.
    stderr = "\n".join(
        (
            "[vist#0:0/mpeg2video @ 0x1] [dec:mpeg2video @ 0x2] corrupt decoded frame",
            "[Parsed_showinfo_0 @ 0x1] n:   5 pts:  45000 pts_time:0.5     duration:   9000 duration_time:0",
        )
    )

    intervals = _parse_showinfo_corrupt_intervals(stderr, 0.5, 0.5)

    assert [(item.start, item.end) for item in intervals] == [
        (pytest.approx(0.5 - 1 / DEFAULT_FPS), pytest.approx(0.5))
    ]
