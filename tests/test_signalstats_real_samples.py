"""Signalstats/black-coverage readers must read real FFmpeg 9.1 output verbatim.

Fixtures are verbatim captured output of the commands the product runs
(FFmpeg 9.1 / ffprobe 9.1, libavfilter 12.8.100):

- ``ffprobe -v error -f lavfi -i "movie=plain.mp4,signalstats" -show_entries
  "frame=pix_fmt,color_range,color_transfer:frame_tags=lavfi.signalstats.*"
  -of "compact=p=0:nk=0"`` — the shape ``SignalReduction.consume`` reads after
  ``read_signalstats`` rewrites ``-of json`` to compact. Clip: 25 frames of
  testsrc2 160x120 (first five frames embedded).
- the same command on an all-black clip (YAVG is exactly 16 in limited range).
- ``ffmpeg -v error -nostdin -i plain.mp4 -an -vf "...signalstats,
  metadata=mode=print:file=-" -f null -`` stdout — the shape
  ``MetadataReduction.consume`` reads (first two frames embedded).
- ``ffmpeg -i plain.mp4 -vf "tblend=all_mode=difference,signalstats,
  metadata=mode=print" -f null -`` stderr — read by the design-quality motion
  measurement's ``split("=")[-1]`` reader (a contiguous excerpt embedded).
- ``ffprobe -v error -f lavfi -i "movie=blacklead.mp4,blackdetect=d=0.1:pix_th=0.10"
  -show_frames -show_entries "frame=best_effort_timestamp_time,duration_time,
  pkt_duration_time:frame_tags=lavfi.black_start,lavfi.black_end" -of compact``
  — read by ``_black_coverage_from_frames``. Clip: 1 s black + 1 s picture,
  so black coverage is exactly half.
"""

from __future__ import annotations

import subprocess

import pytest

from kinocut.design_quality.guardrails.analysis import AnalysisMixin
from kinocut.errors import MCPVideoError
from kinocut.quality_signal_reader import MetadataReduction, SignalReduction
from kinocut.watching.metrics import _black_coverage_from_frames

SIGNALSTATS_COMPACT_LINES = """\
pix_fmt=yuv420p|color_range=unknown|color_transfer=unknown|tag:lavfi.signalstats.YMIN=7|tag:lavfi.signalstats.YLOW=41|tag:lavfi.signalstats.YAVG=111.424|tag:lavfi.signalstats.YHIGH=210|tag:lavfi.signalstats.YMAX=221|tag:lavfi.signalstats.UAVG=131.156|tag:lavfi.signalstats.VAVG=129.911|tag:lavfi.signalstats.SATAVG=98.5406
pix_fmt=yuv420p|color_range=unknown|color_transfer=unknown|tag:lavfi.signalstats.YMIN=0|tag:lavfi.signalstats.YLOW=41|tag:lavfi.signalstats.YAVG=111.312|tag:lavfi.signalstats.YHIGH=210|tag:lavfi.signalstats.YMAX=221|tag:lavfi.signalstats.UAVG=131.522|tag:lavfi.signalstats.VAVG=129.92|tag:lavfi.signalstats.SATAVG=97.8256
pix_fmt=yuv420p|color_range=unknown|color_transfer=unknown|tag:lavfi.signalstats.YMIN=5|tag:lavfi.signalstats.YLOW=41|tag:lavfi.signalstats.YAVG=111.386|tag:lavfi.signalstats.YHIGH=210|tag:lavfi.signalstats.YMAX=221|tag:lavfi.signalstats.UAVG=131.57|tag:lavfi.signalstats.VAVG=129.867|tag:lavfi.signalstats.SATAVG=97.3137
pix_fmt=yuv420p|color_range=unknown|color_transfer=unknown|tag:lavfi.signalstats.YMIN=0|tag:lavfi.signalstats.YLOW=41|tag:lavfi.signalstats.YAVG=111.092|tag:lavfi.signalstats.YHIGH=208|tag:lavfi.signalstats.YMAX=221|tag:lavfi.signalstats.UAVG=132.198|tag:lavfi.signalstats.VAVG=129.855|tag:lavfi.signalstats.SATAVG=96.7348
pix_fmt=yuv420p|color_range=unknown|color_transfer=unknown|tag:lavfi.signalstats.YMIN=0|tag:lavfi.signalstats.YLOW=41|tag:lavfi.signalstats.YAVG=111.046|tag:lavfi.signalstats.YHIGH=175|tag:lavfi.signalstats.YMAX=221|tag:lavfi.signalstats.UAVG=132.376|tag:lavfi.signalstats.VAVG=129.837|tag:lavfi.signalstats.SATAVG=96.3598
"""

SIGNALSTATS_BLACK_LINES = """\
pix_fmt=yuv420p|color_range=unknown|color_transfer=unknown|tag:lavfi.signalstats.YMIN=16|tag:lavfi.signalstats.YAVG=16|tag:lavfi.signalstats.YMAX=16
pix_fmt=yuv420p|color_range=unknown|color_transfer=unknown|tag:lavfi.signalstats.YMIN=16|tag:lavfi.signalstats.YAVG=16|tag:lavfi.signalstats.YMAX=16
pix_fmt=yuv420p|color_range=unknown|color_transfer=unknown|tag:lavfi.signalstats.YMIN=16|tag:lavfi.signalstats.YAVG=16|tag:lavfi.signalstats.YMAX=16
"""

SIGNALSTATS_META_PRINT = """\
frame:0    pts:0       pts_time:0
lavfi.signalstats.YMIN=7
lavfi.signalstats.YLOW=41
lavfi.signalstats.YAVG=111.424
lavfi.signalstats.YHIGH=210
lavfi.signalstats.YMAX=221
lavfi.signalstats.UMIN=3
lavfi.signalstats.ULOW=16
lavfi.signalstats.UAVG=131.156
lavfi.signalstats.UHIGH=236
lavfi.signalstats.UMAX=248
lavfi.signalstats.VMIN=8
lavfi.signalstats.VLOW=16
lavfi.signalstats.VAVG=129.911
lavfi.signalstats.VHIGH=240
lavfi.signalstats.VMAX=244
lavfi.signalstats.SATMIN=0
lavfi.signalstats.SATLOW=28
lavfi.signalstats.SATAVG=98.5406
lavfi.signalstats.SATHIGH=119
lavfi.signalstats.SATMAX=131
lavfi.signalstats.HUEMED=169
lavfi.signalstats.HUEAVG=190.31
lavfi.signalstats.YDIF=0
lavfi.signalstats.UDIF=0
lavfi.signalstats.VDIF=0
lavfi.signalstats.YBITDEPTH=8
lavfi.signalstats.UBITDEPTH=8
lavfi.signalstats.VBITDEPTH=8
frame:1    pts:512     pts_time:0.04
lavfi.signalstats.YMIN=0
lavfi.signalstats.YLOW=41
lavfi.signalstats.YAVG=111.312
"""

TBLEND_META_PRINT_STDERR = """\
Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'plain.mp4':
Stream mapping:
  Stream #0:0 -> #0:0 (h264 (native) -> wrapped_avframe (native))
Press [q] to stop, [?] for help
[Parsed_metadata_2 @ 0x7f5033cc0] frame:0    pts:512     pts_time:0.04
[Parsed_metadata_2 @ 0x7f5033cc0] lavfi.signalstats.YMIN=0
[Parsed_metadata_2 @ 0x7f5033cc0] lavfi.signalstats.YLOW=0
[Parsed_metadata_2 @ 0x7f5033cc0] lavfi.signalstats.YAVG=2.48344
[Parsed_metadata_2 @ 0x7f5033cc0] lavfi.signalstats.YHIGH=2
[Parsed_metadata_2 @ 0x7f5033cc0] lavfi.signalstats.YMAX=143
[Parsed_metadata_2 @ 0x7f5033cc0] frame:1    pts:1024    pts_time:0.08
[Parsed_metadata_2 @ 0x7f5033cc0] lavfi.signalstats.YMIN=0
[Parsed_metadata_2 @ 0x7f5033cc0] lavfi.signalstats.YLOW=0
[Parsed_metadata_2 @ 0x7f5033cc0] lavfi.signalstats.YAVG=2.41302
[Parsed_metadata_2 @ 0x7f5033cc0] lavfi.signalstats.YHIGH=3
[Parsed_metadata_2 @ 0x7f5033cc0] lavfi.signalstats.YMAX=144
[Parsed_metadata_2 @ 0x7f5033cc0] frame:2    pts:1536    pts_time:0.12
[Parsed_metadata_2 @ 0x7f5033cc0] lavfi.signalstats.YMIN=0
[Parsed_metadata_2 @ 0x7f5033cc0] lavfi.signalstats.YLOW=0
[Parsed_metadata_2 @ 0x7f5033cc0] lavfi.signalstats.YAVG=2.40474
[out#0/null @ 0x7f5031a40] video:10KiB audio:0KiB subtitle:0KiB other streams:0KiB global headers:0KiB muxing overhead: unknown
frame=   24 fps=0.0 q=-0.0 Lsize=N/A time=00:00:01.00 bitrate=N/A speed= 135x elapsed=0:00:00.00
"""

BLACK_COVERAGE_COMPACT = """\
frame|best_effort_timestamp_time=0.000000|duration_time=0.040000|tag:lavfi.black_start=0|side_datum/h_26_45__user_data_unregistered_sei_message:side_data_type=H.26[45] User Data Unregistered SEI message
frame|best_effort_timestamp_time=0.040000|duration_time=0.040000
frame|best_effort_timestamp_time=0.080000|duration_time=0.040000
frame|best_effort_timestamp_time=0.120000|duration_time=0.040000
frame|best_effort_timestamp_time=0.160000|duration_time=0.040000
frame|best_effort_timestamp_time=0.200000|duration_time=0.040000
frame|best_effort_timestamp_time=0.240000|duration_time=0.040000
frame|best_effort_timestamp_time=0.280000|duration_time=0.040000
frame|best_effort_timestamp_time=0.320000|duration_time=0.040000
frame|best_effort_timestamp_time=0.360000|duration_time=0.040000
frame|best_effort_timestamp_time=0.400000|duration_time=0.040000
frame|best_effort_timestamp_time=0.440000|duration_time=0.040000
frame|best_effort_timestamp_time=0.480000|duration_time=0.040000
frame|best_effort_timestamp_time=0.520000|duration_time=0.040000
frame|best_effort_timestamp_time=0.560000|duration_time=0.040000
frame|best_effort_timestamp_time=0.600000|duration_time=0.040000
frame|best_effort_timestamp_time=0.640000|duration_time=0.040000
frame|best_effort_timestamp_time=0.680000|duration_time=0.040000
frame|best_effort_timestamp_time=0.720000|duration_time=0.040000
frame|best_effort_timestamp_time=0.760000|duration_time=0.040000
frame|best_effort_timestamp_time=0.800000|duration_time=0.040000
frame|best_effort_timestamp_time=0.840000|duration_time=0.040000
frame|best_effort_timestamp_time=0.880000|duration_time=0.040000
frame|best_effort_timestamp_time=0.920000|duration_time=0.040000
frame|best_effort_timestamp_time=0.960000|duration_time=0.040000
frame|best_effort_timestamp_time=1.000000|duration_time=0.040000|tag:lavfi.black_end=1
frame|best_effort_timestamp_time=1.040000|duration_time=0.040000
frame|best_effort_timestamp_time=1.080000|duration_time=0.040000
frame|best_effort_timestamp_time=1.120000|duration_time=0.040000
frame|best_effort_timestamp_time=1.160000|duration_time=0.040000
frame|best_effort_timestamp_time=1.200000|duration_time=0.040000
frame|best_effort_timestamp_time=1.240000|duration_time=0.040000
frame|best_effort_timestamp_time=1.280000|duration_time=0.040000
frame|best_effort_timestamp_time=1.320000|duration_time=0.040000
frame|best_effort_timestamp_time=1.360000|duration_time=0.040000
frame|best_effort_timestamp_time=1.400000|duration_time=0.040000
frame|best_effort_timestamp_time=1.440000|duration_time=0.040000
frame|best_effort_timestamp_time=1.480000|duration_time=0.040000
frame|best_effort_timestamp_time=1.520000|duration_time=0.040000
frame|best_effort_timestamp_time=1.560000|duration_time=0.040000
frame|best_effort_timestamp_time=1.600000|duration_time=0.040000
frame|best_effort_timestamp_time=1.640000|duration_time=0.040000
frame|best_effort_timestamp_time=1.680000|duration_time=0.040000
frame|best_effort_timestamp_time=1.720000|duration_time=0.040000
frame|best_effort_timestamp_time=1.760000|duration_time=0.040000
frame|best_effort_timestamp_time=1.800000|duration_time=0.040000
frame|best_effort_timestamp_time=1.840000|duration_time=0.040000
frame|best_effort_timestamp_time=1.880000|duration_time=0.040000
frame|best_effort_timestamp_time=1.920000|duration_time=0.040000
frame|best_effort_timestamp_time=1.960000|duration_time=0.040000
"""


def _lines(text: str) -> list[bytes]:
    return [line.encode() + b"\n" for line in text.strip("\n").split("\n")]


def test_real_compact_signalstats_lines_reduce_to_independent_means():
    reduction = SignalReduction(retain_values=True)
    for line in _lines(SIGNALSTATS_COMPACT_LINES):
        reduction.consume(line)
    assert reduction.frames == 5
    # Independent oracle: re-extract YAVG from the fixture by plain splitting.
    expected_yavg = [
        float(part.rsplit("=", 1)[1])
        for line in SIGNALSTATS_COMPACT_LINES.splitlines()
        for part in line.split("|")
        if part.startswith("tag:lavfi.signalstats.YAVG=")
    ]
    means = reduction.means()
    assert means["lavfi.signalstats.YAVG"] == pytest.approx(sum(expected_yavg) / len(expected_yavg))
    assert reduction.values["lavfi.signalstats.YAVG"] == pytest.approx(expected_yavg)
    # yuv420p is 8-bit, so the domain mapping must not rescale these values.
    assert means["lavfi.signalstats.YMIN"] == pytest.approx((7 + 0 + 5 + 0 + 0) / 5)


def test_real_black_clip_compact_lines_average_exactly_limited_range_black():
    reduction = SignalReduction()
    for line in _lines(SIGNALSTATS_BLACK_LINES):
        reduction.consume(line)
    assert reduction.frames == 3
    assert reduction.means()["lavfi.signalstats.YAVG"] == pytest.approx(16.0)


def test_compact_line_with_an_unknown_field_is_refused():
    damaged = _lines(SIGNALSTATS_COMPACT_LINES)[0].decode().strip() + "|tag:lavfi.signalstats.NOTATAG=1\n"
    reduction = SignalReduction()
    with pytest.raises(MCPVideoError, match="Invalid signalstats field"):
        reduction.consume(damaged.encode())


def test_torn_compact_line_does_not_pass_silently():
    # A real compact line cut off mid-fields leaves one entry without "=".
    torn = "pix_fmt=yuv420p|color_range\n"
    reduction = SignalReduction()
    with pytest.raises(ValueError):
        reduction.consume(torn.encode())


def test_real_metadata_print_stdout_reduces_to_independent_means():
    reduction = MetadataReduction()
    for line in _lines(SIGNALSTATS_META_PRINT):
        reduction.consume(line)
    reduction.finish()
    assert reduction.frames == 2
    means = reduction.means()
    # Independent oracle: the two captured YAVG values, averaged by hand.
    assert means["lavfi.signalstats.YAVG"] == pytest.approx((111.424 + 111.312) / 2)
    assert means["lavfi.signalstats.HUEAVG"] == pytest.approx(190.31)


def test_metadata_print_rejects_a_line_of_another_shape():
    reduction = MetadataReduction()
    reduction.consume(_lines(SIGNALSTATS_META_PRINT)[0])
    reduction.consume(b"lavfi.signalstats.YMIN=7\n")
    with pytest.raises(MCPVideoError, match="Invalid signalstats metadata"):
        reduction.consume(b"frame pts_time=broken\n")


def test_metadata_print_rejects_an_untracked_tag():
    reduction = MetadataReduction()
    reduction.consume(b"frame:0    pts:0       pts_time:0\n")
    with pytest.raises(MCPVideoError, match="Signalstats tag budget exceeded"):
        reduction.consume(b"lavfi.signalstats.UNTRACKED=1\n")


def test_real_tblend_stderr_yields_independent_motion_stats(tmp_path, monkeypatch):
    source = tmp_path / "plain.mp4"
    source.write_bytes(b"\x00")  # only path validation touches the file

    def _fake_run(cmd, **kwargs):
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr=TBLEND_META_PRINT_STDERR)

    monkeypatch.setattr("kinocut.design_quality.guardrails.analysis._run_command", _fake_run)
    stats = AnalysisMixin()._measure_temporal_motion(str(source))
    assert stats is not None
    assert stats["frames"] == TBLEND_META_PRINT_STDERR.count("lavfi.signalstats.YAVG=")
    # Independent oracle: the three captured YAVG values averaged by hand.
    assert stats["mean"] == pytest.approx((2.48344 + 2.41302 + 2.40474) / 3)
    assert stats["median"] == pytest.approx(2.41302)
    # All captured values sit above the 0.35 static floor: nothing is static.
    assert stats["static_fraction"] == 0.0


def test_torn_tblend_yavg_lines_fail_closed_to_none(tmp_path, monkeypatch):
    source = tmp_path / "plain.mp4"
    source.write_bytes(b"\x00")
    torn = (
        TBLEND_META_PRINT_STDERR.replace("YAVG=2.48344", "YAVG=")
        .replace("YAVG=2.41302", "YAVG=")
        .replace("YAVG=2.40474", "YAVG=")
    )

    def _fake_run(cmd, **kwargs):
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr=torn)

    monkeypatch.setattr("kinocut.design_quality.guardrails.analysis._run_command", _fake_run)
    # The docstring's promise: no values means None, never a fabricated pass.
    assert AnalysisMixin()._measure_temporal_motion(str(source)) is None


def test_real_black_coverage_compact_output_is_exactly_half():
    ratio = _black_coverage_from_frames(BLACK_COVERAGE_COMPACT.splitlines(keepends=True))
    # Built as 1 s black + 1 s picture: 25 of 50 frames are black.
    assert ratio == pytest.approx(0.5)


def test_black_coverage_line_of_another_shape_fails_closed():
    poisoned = BLACK_COVERAGE_COMPACT.splitlines()
    poisoned[10] = "pkt|pts_time=0.400000|duration_time=0.040000"
    assert _black_coverage_from_frames(poisoned) is None


def test_black_coverage_timestamp_regression_fails_closed():
    lines = BLACK_COVERAGE_COMPACT.splitlines()
    # A backwards timestamp breaks the interval math and must refuse.
    swapped = [lines[1], lines[0], *lines[2:]]
    assert _black_coverage_from_frames(swapped) is None
