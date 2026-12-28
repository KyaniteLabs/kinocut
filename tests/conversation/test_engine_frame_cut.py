"""Engine ``frame_cut``: frame-indexed join is exact at 24/25/30 fps, landscape and portrait, with or without audio."""

from __future__ import annotations

import subprocess

import pytest

from kinocut.engine_edit import (
    _frame_cut_audio_cmd,
    _frame_cut_audio_filter,
    _frame_cut_video_cmd,
    _frame_cut_video_filter,
    _frame_seconds,
    frame_cut,
)
from kinocut.engine_probe import probe, probe_exact
from kinocut.errors import MCPVideoError
from kinocut.ffmpeg_helpers import _run_ffmpeg
from tests.conversation._support import output_ids, small_fixture, source_ids

from kinocut.conversation.compiler import source_identity


def _ids(output, manifest):
    return output_ids(output, manifest)


@pytest.mark.parametrize(("fps", "seconds"), [(24, 8), (25, 8), (30, 8)])
def test_engine_join_keeps_exact_source_frames_at_each_qualified_rate(tmp_path, fps, seconds) -> None:
    media, manifest = small_fixture(tmp_path / "fx", fps=fps, seconds=seconds, gop=fps * 2)
    total = fps * seconds
    assert source_ids(media, manifest) == list(range(total))
    for start, end in ((53, 77), (54, 78)):
        output = tmp_path / f"cut_{start}.mp4"
        result = frame_cut(str(media), [[0, start], [end, total]], fps, 1, total, output_path=str(output))
        expect = list(range(0, start)) + list(range(end, total))
        ids = _ids(output, manifest)
        assert ids == expect, (fps, start, ids[:3], ids[start - 2 : start + 2])
        assert probe(str(output)).duration == pytest.approx((total - (end - start)) / fps, abs=1 / fps)
        exact = probe_exact(str(output))
        assert exact.frame_count == total - (end - start)
        first = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "packet=pts_time",
                "-of",
                "csv=p=0",
                str(output),
            ],
            capture_output=True,
            text=True,
        ).stdout.split()
        assert min(float(v) for v in first) == 0.0  # the joined timeline starts at zero (F-V01-1 fixed)
        assert result.success and result.operation == "frame_cut"


def test_engine_join_is_exact_on_a_portrait_source(tmp_path) -> None:
    media, manifest = small_fixture(tmp_path / "fx", width=108, height=192, seconds=4)
    assert source_ids(media, manifest) == list(range(96))
    output = tmp_path / "portrait.mp4"
    frame_cut(str(media), [[0, 30], [50, 96]], 24, 1, 96, output_path=str(output))
    info = probe(str(output))
    assert (info.width, info.height) == (108, 192)  # displayed dims = source
    assert _ids(output, manifest) == list(range(0, 30)) + list(range(50, 96))
    assert source_identity("sha256:" + "0" * 64, str(output)).frame_count == 76


def test_engine_join_without_audio(tmp_path) -> None:
    media, manifest = small_fixture(tmp_path / "fx", seconds=4)
    silent = tmp_path / "silent.mp4"
    _run_ffmpeg(["-i", str(media), "-an", "-c:v", "copy", str(silent)])
    output = tmp_path / "cut_silent.mp4"
    frame_cut(str(silent), [[0, 20], [40, 96]], 24, 1, 96, output_path=str(output))
    assert probe(str(output)).audio_codec is None
    assert _ids(output, manifest) == list(range(0, 20)) + list(range(40, 96))


def test_engine_head_only_tail_only_and_middle_removals(tmp_path) -> None:
    media, manifest = small_fixture(tmp_path / "fx", seconds=4)
    cases = [
        ([[20, 96]], list(range(20, 96))),
        ([[0, 70]], list(range(0, 70))),
        ([[10, 30], [50, 80]], list(range(10, 30)) + list(range(50, 80))),
    ]
    for keep, expect in cases:
        output = tmp_path / f"keep_{len(keep)}_{keep[0][0]}.mp4"
        frame_cut(str(media), keep, 24, 1, 96, output_path=str(output))
        assert _ids(output, manifest) == expect, keep


def test_frame_count_mismatch_and_bad_keep_arguments_fail_closed(tmp_path) -> None:
    media, _ = small_fixture(tmp_path / "fx", seconds=4)
    out = str(tmp_path / "out.mp4")
    with pytest.raises(MCPVideoError) as info:
        frame_cut(str(media), [[0, 20]], 24, 1, 1000, output_path=out)
    assert info.value.code == "frame_count_mismatch"
    for bad in ([], [[20, 10]], [[0, 10], [5, 20]], [[0, 10.0]], [[True, 10]], [[0, 1000]], [[0, 10, 20]], "x"):
        with pytest.raises(MCPVideoError):
            frame_cut(str(media), bad, 24, 1, 96, output_path=out)  # type: ignore[arg-type]
    with pytest.raises(MCPVideoError):
        frame_cut(str(media), [[0, 20]], 0, 1, 96, output_path=out)
    with pytest.raises(MCPVideoError):
        frame_cut(str(media), [[0, 20]], 24, True, 96, output_path=out)
    assert not (tmp_path / "out.mp4").exists()


def test_frame_seconds_are_exact_microsecond_decimals() -> None:
    assert _frame_seconds(53, 24, 1) == "2.208333"
    assert _frame_seconds(77, 24, 1) == "3.208333"
    assert _frame_seconds(2 * 53 - 1, 24, 1, scale=2) == "2.187500"  # the midpoint before frame 53
    assert _frame_seconds(2 * 77 - 1, 24, 1, scale=2) == "3.187500"
    assert _frame_seconds(0, 24, 1) == "0.000000"
    assert _frame_seconds(1, 30000, 1001) == "0.033367"  # 1001/30000 s rounded to the nearest microsecond
    assert _frame_seconds(2 * 1 - 1, 30000, 1001, scale=2) == "0.016683"
    assert _frame_seconds(1, 25, 1) == "0.040000"
    assert _frame_seconds(-3, 24, 1) == "0.000000"  # never negative


def test_filter_graph_selects_midpoints_for_video_and_frame_times_for_audio() -> None:
    two_video = _frame_cut_video_filter([(0, 53), (77, 384)], 24, 1)
    assert two_video == (
        "[0:v]split=2[vi0][vi1];"
        "[vi0]trim=start=0:end=2.187500,setpts=PTS-STARTPTS[v0];"
        "[vi1]trim=start=3.187500:end=15.979167,setpts=PTS-STARTPTS[v1];"
        "[v0][v1]concat=n=2:v=1:a=0[vout]"
    )
    two_audio = _frame_cut_audio_filter([(0, 53), (77, 384)], 24, 1, input_index=1)
    assert two_audio == (
        "[1:a]asplit=2[ai0][ai1];"
        "[ai0]atrim=start=0.000000:end=2.208333,asetpts=PTS-STARTPTS[a0];"
        "[ai1]atrim=start=3.208333:end=16.000000,asetpts=PTS-STARTPTS[a1];"
        "[a0][a1]concat=n=2:v=0:a=1[aout]"
    )
    one = _frame_cut_video_filter([(20, 96)], 24, 1)
    assert one == "[0:v]trim=start=0.812500:end=3.979167,setpts=PTS-STARTPTS[vout]"
    one_audio = _frame_cut_audio_filter([(20, 96)], 24, 1, input_index=1)
    assert one_audio == "[1:a]atrim=start=0.833333:end=4.000000,asetpts=PTS-STARTPTS[aout]"


def test_frame_cut_renders_video_alone_and_remuxes_the_audio() -> None:
    """The audio branches must never share the render graph with the video tail.

    On FFmpeg 7.1 the CLI's filtergraph teardown could silently drop the final
    video frame when an audio branch finished the shared graph, so the video is
    encoded alone (`-an`) and the trimmed audio is muxed in beside stream-copied
    video. Pinning the command shapes keeps a future edit from rejoining them.
    """
    video_cmd = _frame_cut_video_cmd("src.mp4", "out.mp4", "GRAPH")
    assert video_cmd[:4] == ["-i", "src.mp4", "-c:v", "libx264"]
    assert video_cmd[video_cmd.index("-filter_complex") : video_cmd.index("out.mp4")] == [
        "-filter_complex",
        "GRAPH",
        "-map",
        "[vout]",
        "-an",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
    ]
    assert "-c:a" not in video_cmd
    audio_cmd = _frame_cut_audio_cmd("video.mp4", "src.mp4", "out.mp4", "AGRAPH")
    assert audio_cmd[:4] == ["-i", "video.mp4", "-i", "src.mp4"]
    assert audio_cmd[4:6] == ["-c:v", "copy"]
    assert audio_cmd[audio_cmd.index("-filter_complex") : audio_cmd.index("out.mp4")] == [
        "-filter_complex",
        "AGRAPH",
        "-map",
        "0:v:0",
        "-map",
        "[aout]",
        "-movflags",
        "+faststart",
    ]
