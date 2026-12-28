"""Engine ``frame_cut``: frame-indexed join is exact at 24/25/30 fps, landscape and portrait, with or without audio."""

from __future__ import annotations

import array
import json
import subprocess
import wave
from pathlib import Path

import pytest

from kinocut.engine_edit import (
    _assert_frame_cut_output,
    _frame_cut_audio_cmd,
    _frame_cut_audio_filter,
    _frame_cut_video_cmd,
    _frame_cut_video_filter,
    _frame_seconds,
    frame_cut,
)
from kinocut.engine_probe import probe, probe_exact
from kinocut.errors import MCPVideoError
from kinocut.ffmpeg_helpers import _run_ffmpeg, _run_ffprobe_json
from kinocut.stream_clock import _audio_clock
from tests.conversation._support import output_ids, small_fixture, source_ids

from kinocut.conversation.compiler import source_identity


def _ids(output, manifest):
    return output_ids(output, manifest)


def _stream_durations(path) -> tuple[float, float | None]:
    """Per-stream durations of a rendered file, straight from ffprobe (video, audio|None)."""
    out = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,duration",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    streams = json.loads(out)["streams"]
    video = next(float(s["duration"]) for s in streams if s["codec_type"] == "video")
    audio = next((float(s["duration"]) for s in streams if s["codec_type"] == "audio"), None)
    return video, audio


def _assert_stream_durations(output, *, expected_seconds: float, fps: int, with_audio: bool = True) -> None:
    """Both stream durations must match the requested join to within one frame (F-V01-2)."""
    video, audio = _stream_durations(output)
    tolerance = 1 / fps + 1e-6
    assert abs(video - expected_seconds) <= tolerance, (video, expected_seconds)
    if with_audio:
        assert audio is not None
        assert abs(audio - expected_seconds) <= tolerance, (audio, expected_seconds)
        assert abs(audio - video) <= tolerance, (audio, video)
    else:
        assert audio is None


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


def test_engine_join_keeps_every_single_frame_range(tmp_path) -> None:
    """Auditor's F-V01-2 case: four singleton ranges must render as four frames.

    concat advances its clock by a range's first-to-last pts span, and a one-frame range has
    none, so all kept frames used to land on one pts and the muxer silently dropped half the
    join (2 frames, 80 ms video against a 160 ms audio track). The kept frames are now chosen
    on one timeline and shifted by the gaps before them, and the engine fails closed unless
    the output holds every frame the source holds in the ranges.
    """
    media, manifest = small_fixture(tmp_path / "fx", fps=25, seconds=1)
    output = tmp_path / "singletons.mp4"
    frame_cut(str(media), [[0, 1], [3, 4], [6, 7], [9, 10]], 25, 1, 25, output_path=str(output))
    assert probe_exact(str(output)).frame_count == 4
    assert _ids(output, manifest) == [0, 3, 6, 9]
    _assert_stream_durations(output, expected_seconds=0.16, fps=25)


def test_engine_join_mixed_single_and_multi_frame_ranges(tmp_path) -> None:
    """A join mixing singleton and multi-frame ranges loses nothing at any segment boundary."""
    media, manifest = small_fixture(tmp_path / "fx", seconds=4)  # 24 fps, 96 frames
    output = tmp_path / "mixed.mp4"
    keep = [[0, 1], [2, 5], [7, 8], [10, 12]]
    frame_cut(str(media), keep, 24, 1, 96, output_path=str(output))
    assert probe_exact(str(output)).frame_count == 7
    assert _ids(output, manifest) == [0, 2, 3, 4, 7, 10, 11]
    _assert_stream_durations(output, expected_seconds=7 / 24, fps=24)


def test_engine_join_range_ending_on_last_frame(tmp_path) -> None:
    """A tail of singleton ranges reaching the source's final frame keeps every frame.

    One-frame segments used to collide at one pts on the concat clock and the muxer dropped
    them, so the last source frame was the one most at risk (the same tail the FFmpeg 7.1
    shared-graph teardown used to eat).
    """
    media, manifest = small_fixture(tmp_path / "fx", seconds=4)  # 24 fps, 96 frames
    output = tmp_path / "tail.mp4"
    keep = [[0, 2], [91, 92], [93, 94], [95, 96]]
    frame_cut(str(media), keep, 24, 1, 96, output_path=str(output))
    assert probe_exact(str(output)).frame_count == 5
    assert _ids(output, manifest) == [0, 1, 91, 93, 95]
    _assert_stream_durations(output, expected_seconds=5 / 24, fps=24)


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
    slot = "floor((2*pts*24+24)/48)"  # a frame's slot, counted in whole stream ticks: a tick a frame here
    two_video = _frame_cut_video_filter([(0, 53), (77, 384)], 24, 1, (1, 24))
    assert two_video == (
        # the clock starts at the first frame, whatever its timestamp in the file, and frames are
        # chosen by the slot their stamp fills, at the midpoints before and after each range, on
        # one timeline; select keeps nothing unless the graph's clock is the stream's own
        "[0:v]setpts=PTS-STARTPTS,trim=end=16.000000,select=eq(TB\\,1/24)*("
        f"gte({slot}\\,0)*lt({slot}\\,53)+gte({slot}\\,77)*lt({slot}\\,384)),"
        # they lose the 24 frames between the two ranges (F-V01-2), and come out at the cut's
        # rate with every duration stamped, which FFmpeg 7.1 needs to keep the last frame,
        # capped at the length of the slots the keep names (360 here, not frame 384's time)
        f"setpts=round((floor((2*PTS*24+24)/48)-0-24*gte(floor((2*PTS*24+24)/48)\\,77))*1/(24*TB)),setpts=if(lte(PTS\\,PREV_OUTPTS)\\,PREV_OUTPTS+1/(24*TB)\\,PTS),fps=24/1,trim=end=15.000000[vout]"
    )
    two_audio = _frame_cut_audio_filter([(0, 53), (77, 384)], 24, 1, input_index=1)
    assert two_audio == (
        # the track is put on its own clock before the ranges split from it, and each range repairs
        # the track first, so an internal gap stands as the silence it is
        "[1:a]asetpts=PTS-STARTPTS,asplit=2[ai0][ai1];"
        "[ai0]aresample=async=1:first_pts=0:min_hard_comp=0.01:max_soft_comp=0,atrim=start=0.000000:end=2.208333,asetpts=PTS-STARTPTS,"
        "apad=whole_dur=2.208333,atrim=end=2.208333,asetpts=N/SR/TB[a0];"
        "[ai1]aresample=async=1:first_pts=0:min_hard_comp=0.01:max_soft_comp=0,atrim=start=3.208333:end=16.000000,asetpts=PTS-STARTPTS,"
        "apad=whole_dur=12.791667,atrim=end=12.791667,asetpts=N/SR/TB[a1];"
        "[a0][a1]concat=n=2:v=0:a=1[aout]"
    )
    one = _frame_cut_video_filter([(20, 96)], 24, 1, (1, 24))
    assert (
        one == "[0:v]setpts=PTS-STARTPTS,trim=end=4.000000,select=eq(TB\\,1/24)*(gte(floor((2*pts*24+24)/48)\\,20)"
        "*lt(floor((2*pts*24+24)/48)\\,96)),setpts=round((floor((2*PTS*24+24)/48)-20)*1/(24*TB)),setpts=if(lte(PTS\\,PREV_OUTPTS)\\,PREV_OUTPTS+1/(24*TB)\\,PTS),fps=24/1,trim=end=3.166666[vout]"
    )
    one_audio = _frame_cut_audio_filter([(20, 96)], 24, 1, input_index=1)
    assert one_audio == (
        "[1:a]asetpts=PTS-STARTPTS,aresample=async=1:first_pts=0:min_hard_comp=0.01:max_soft_comp=0,"
        "atrim=start=0.833333:end=4.000000,asetpts=PTS-STARTPTS,"
        "apad=whole_dur=3.166667,atrim=end=3.166667,asetpts=N/SR/TB[aout]"
    )
    cut_back = _frame_cut_audio_filter([(20, 96)], 24, 1, input_index=1, video_seconds=2.5)
    assert cut_back.endswith("asetpts=N/SR/TB[ajoined];[ajoined]atrim=end=2.500000[aout]")


def test_filter_graph_reads_a_late_audio_track_from_where_the_render_finds_it() -> None:
    """The track starts 278667 µs after the first video frame, which is at 0; 48 kHz.

    The graph puts the track on its own clock before anything reads a time, and the windows are cut
    at rounded sample indexes from one origin (the track's first sample, 13376 in): the first range
    begins before the track does and opens with 13376 samples of silence, the gap to the sample;
    the second range reads source samples 58624 to 82624, exactly what its frame times cover, so
    adjacent ranges tile the source as one span. Lengths are counted in samples when the rate is
    known, and the restamp after a delay stops the pad from trusting timestamps the delay moved.
    The repair keeps the track's rate (``osr``): a render writing another one converts after the
    window, never before it, so every count stays a count at the track's rate.
    """
    late = _frame_cut_audio_filter([(0, 10), (45, 60)], 30, 1, input_index=1, clock=(0, 278667, 48000))
    assert late == (
        "[1:a]asetpts=PTS-STARTPTS,asplit=2[ai0][ai1];"
        "[ai0]aresample=async=1:first_pts=0:min_hard_comp=0.01:max_soft_comp=0:osr=48000,atrim=start_sample=0:end_sample=2624,"
        "asetpts=PTS-STARTPTS,adelay=13376S:all=1,asetpts=N/SR/TB,"
        "apad=whole_len=16000,atrim=end_sample=16000,asetpts=N/SR/TB[a0];"
        "[ai1]aresample=async=1:first_pts=0:min_hard_comp=0.01:max_soft_comp=0:osr=48000,atrim=start_sample=58624:end_sample=82624,"
        "asetpts=PTS-STARTPTS,"
        "apad=whole_len=24000,atrim=end_sample=24000,asetpts=N/SR/TB[a1];"
        "[a0][a1]concat=n=2:v=0:a=1[aout]"
    )
    untyped = _frame_cut_audio_filter([(0, 10)], 30, 1, input_index=1, clock=(0, 278667, None))
    assert untyped.endswith(
        "atrim=start=0.000000:end=0.054666,asetpts=PTS-STARTPTS,adelay=279:all=1,asetpts=N/SR/TB,"
        "apad=whole_dur=0.333333,atrim=end=0.333333,asetpts=N/SR/TB[aout]"
    )
    # the first video frame sits a second into the file's clock and the audio starts before it:
    # the range reads the track from the frame's own time, source samples 72000 to 120000
    video_late = _frame_cut_audio_filter([(15, 45)], 30, 1, input_index=1, clock=(1_000_000, -1_000_000, 48000))
    assert (
        "atrim=start_sample=72000:end_sample=120000,asetpts=PTS-STARTPTS,apad=whole_len=48000,atrim=end_sample=48000"
        in video_late
    )
    # an MPEG-TS: the file's clock starts where the video does, 0.3 s before the audio; a range
    # wholly before the track reads nothing and is padded to its frame times
    transport = _frame_cut_audio_filter([(0, 6)], 30, 1, input_index=1, clock=(0, 300000, 48000))
    assert (
        "atrim=start_sample=0:end_sample=0,asetpts=PTS-STARTPTS,adelay=14400S:all=1,"
        "asetpts=N/SR/TB,apad=whole_len=9600,atrim=end_sample=9600" in transport
    )


def test_the_audio_clock_is_read_from_one_probe_of_the_source() -> None:
    def probe(video, audio, file="0.000000"):
        streams = [{"codec_type": "video"}, {"codec_type": "audio", "sample_rate": "48000"}]
        if video is not None:
            streams[0]["start_time"] = video
        if audio is not None:
            streams[1]["start_time"] = audio
        return {"format": {"start_time": file}, "streams": streams}

    assert _audio_clock(probe("0.000000", "0.278667")) == (0, 278667, 48000)  # a late track in an MP4
    assert _audio_clock(probe("1.000000", "0.000000")) == (1_000_000, -1_000_000, 48000)  # video after the audio
    assert _audio_clock(probe("1.400000", "1.700000", file="1.400000")) == (0, 300000, 48000)  # both late, together
    assert _audio_clock(probe(None, None)) == (0, 0, 48000)  # nothing reported: no offset
    assert _audio_clock({"format": {}, "streams": []}) == (0, 0, None)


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


def _awkward_source(path, *, audio_seconds, audio_start=0.0, every_third_frame=False) -> str:
    """A two-second 30 fps clip with an audio track as long as asked, optionally starting late or with sparse frames."""
    args = ["-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=160x120:duration=2:rate=30"]
    if audio_start:
        args += ["-itsoffset", str(audio_start)]
    args += [
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={audio_seconds}:sample_rate=48000",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-c:a",
        "aac",
    ]
    if every_third_frame:
        args += ["-vf", "select='not(mod(n\\,3))'", "-fps_mode", "vfr"]
    _run_ffmpeg([*args, str(path)])
    return str(path)


ONE_FRAME = 1 / 30 + 1e-6
AUDIO_TOLERANCE = ONE_FRAME + 1024 / 48000  # a video frame and one AAC frame


def _frames(path) -> int:
    return probe_exact(str(path)).frame_count


def test_a_shorter_audio_track_is_padded_to_the_video_instead_of_refusing_the_cut(tmp_path) -> None:
    """The audio track ends 100 ms before the video. 2.5.0 cut this; the output's audio now covers the video."""
    source = _awkward_source(tmp_path / "short.mp4", audio_seconds=1.9)
    for name, keep, frames in (("whole", [[0, 60]], 60), ("end", [[45, 60]], 15), ("join", [[0, 10], [45, 60]], 25)):
        output = tmp_path / f"short-{name}.mp4"
        frame_cut(source, keep, 30, 1, None, output_path=str(output))
        assert _frames(output) == frames, name
        video, audio = _stream_durations(output)
        assert abs(video - frames / 30) <= ONE_FRAME and abs(audio - video) <= AUDIO_TOLERANCE, name


def test_a_range_with_no_source_audio_is_silence_not_a_refusal(tmp_path) -> None:
    """The audio track ends at 0.5 s; a cut of the last half second keeps its audio stream, silent."""
    source = _awkward_source(tmp_path / "early-end.mp4", audio_seconds=0.5)
    for name, keep, frames in (("end", [[45, 60]], 15), ("join", [[0, 10], [45, 60]], 25)):
        output = tmp_path / f"early-end-{name}.mp4"
        frame_cut(source, keep, 30, 1, None, output_path=str(output))
        assert _frames(output) == frames, name
        video, audio = _stream_durations(output)
        assert audio is not None and abs(audio - video) <= AUDIO_TOLERANCE, name


def test_a_later_audio_track_starts_each_range_where_its_frames_start(tmp_path) -> None:
    """The audio track starts 0.3 s in. A join's second range must begin its audio on its own first frame.

    The one-pass graph 2.5.0 used kept the two aligned; rendering the audio in a second pass
    had let the second range's audio run early by the late start.
    """
    source = _awkward_source(tmp_path / "late.mp4", audio_seconds=1.7, audio_start=0.3)
    output = tmp_path / "late-join.mp4"
    frame_cut(source, [[0, 10], [45, 60]], 30, 1, None, output_path=str(output))
    assert _frames(output) == 25
    video, audio = _stream_durations(output)
    assert abs(video - 25 / 30) <= ONE_FRAME and abs(audio - video) <= AUDIO_TOLERANCE


SYNC_TOLERANCE = 0.005  # five milliseconds: a mishandled AAC frame would be twenty-one


def _burst_position(path) -> float | None:
    """Where the 1 kHz burst begins on a file's own clock: the first sample above -30 dBFS."""
    pcm = Path(path).with_name(Path(path).name + ".burst.wav")
    _run_ffmpeg(
        [
            "-i",
            str(path),
            "-vn",
            "-af",
            "aresample=async=1:first_pts=0",
            "-ac",
            "1",
            "-ar",
            "48000",
            "-c:a",
            "pcm_s16le",
            str(pcm),
        ]
    )
    with wave.open(str(pcm)) as handle:
        samples = array.array("h")
        samples.frombytes(handle.readframes(handle.getnframes()))
    pcm.unlink()
    return next((index / 48000 for index, value in enumerate(samples) if abs(value) > 983), None)


def _assert_burst(path, expected: float | None, name) -> None:
    found = _burst_position(path)
    if expected is None:
        assert found is None, (name, found)
    else:
        assert found is not None and abs(found - expected) <= SYNC_TOLERANCE, (name, found, expected)


def _late_track_source(path, *, audio_start: float) -> str:
    """A two-second 30 fps clip whose audio track starts late and carries a 1 kHz burst half a second in."""
    burst = str(path) + ".burst.m4a"
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=1000:duration=2:sample_rate=48000",
            "-af",
            "volume=0:enable='not(between(t,0.5,0.6))'",
            "-c:a",
            "aac",
            burst,
        ]
    )
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=160x120:duration=2:rate=30",
            "-itsoffset",
            str(audio_start),
            "-i",
            burst,
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-c:a",
            "copy",
            str(path),
        ]
    )
    Path(burst).unlink()
    return str(path)


def test_a_track_that_starts_late_keeps_its_silence_in_front_of_the_frames_it_precedes(tmp_path) -> None:
    """The audio track starts 0.3 s after the first frame and carries a burst.

    2.5.0 started every range that began before the track at the track's first sample, so the whole
    clip's sound came 0.28 s early, in every container and codec tried (MP4, MOV, MKV, WebM and
    MPEG-TS; AAC, AC-3, MP2, PCM and Opus). The gap is silence now; a range that begins after the
    track reads as it did.
    """
    source = _late_track_source(tmp_path / "late-burst.mp4", audio_start=0.3)
    where = _burst_position(source)
    assert where is not None and abs(where - 0.812) <= SYNC_TOLERANCE, where
    for name, keep, frames, expected in (
        ("whole", [[0, 60]], 60, where),
        ("straddle", [[0, 30]], 30, where),
        ("before", [[0, 6]], 6, None),
        ("after", [[15, 45]], 30, where - 0.5),
        ("join", [[0, 10], [15, 45]], 40, 10 / 30 + where - 0.5),
    ):
        output = tmp_path / f"late-burst-{name}.mp4"
        frame_cut(source, keep, 30, 1, None, output_path=str(output))
        assert _frames(output) == frames, name
        _assert_burst(output, expected, name)


def _late_container_source(
    path,
    *,
    muxer,
    audio_codec,
    audio_start=0.3,
    fps="25",
    fps_num=25,
    fps_den=1,
    frames=50,
    audio_rate=48000,
    burst=(0.5, 0.6),
):
    """A clip whose audio track starts ``audio_start`` seconds after the first frame and carries a
    1 kHz burst. The picture and the track are made apart and copied together: ``-itsoffset`` on a
    generated picture is misread by FFmpeg 6.1."""
    seconds = frames * fps_den / fps_num
    video = f"{path}.video.mp4"
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=size=160x120:duration={seconds:.4f}:rate={fps}",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            video,
        ]
    )
    track = f"{path}.track.wav"
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=1000:duration={max(seconds, burst[1]) + 1.0:.4f}:sample_rate={audio_rate}",
            "-af",
            f"volume=0:enable='not(between(t,{burst[0]},{burst[1]}))'",
            "-c:a",
            "pcm_s16le",
            track,
        ]
    )
    offset = ["-itsoffset", str(audio_start)] if audio_start else []
    _run_ffmpeg(
        [
            "-i",
            video,
            *offset,
            "-i",
            track,
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-c:v",
            "copy",
            "-c:a",
            audio_codec,
            "-f",
            muxer,
            str(path),
        ]
    )
    Path(video).unlink()
    Path(track).unlink()
    return str(path)


def _track_burst(path) -> float | None:
    """Where the 1 kHz burst begins, counted from the decoded track's first sample."""
    raw = Path(path).with_name(Path(path).name + ".track.raw")
    _run_ffmpeg(
        [
            "-i",
            str(path),
            "-map",
            "0:a:0",
            "-af",
            "asetpts=PTS-STARTPTS",
            "-ac",
            "1",
            "-ar",
            "48000",
            "-f",
            "s16le",
            str(raw),
        ]
    )
    samples = array.array("h")
    samples.frombytes(raw.read_bytes())
    raw.unlink()
    found = next((index for index, value in enumerate(samples) if abs(value) > 983), None)
    return found / 48000 if found is not None else None


def _decoded_samples(path, rate: int) -> int:
    """How many samples the file's audio decodes to, at its own rate."""
    pcm = Path(path).with_name(Path(path).name + ".count.wav")
    _run_ffmpeg(["-i", str(path), "-map", "0:a:0", "-vn", "-ac", "1", "-ar", str(rate), "-c:a", "pcm_s16le", str(pcm)])
    with wave.open(str(pcm)) as handle:
        frames = handle.getnframes()
    pcm.unlink()
    return frames


def test_a_later_range_of_a_late_mpegts_track_keeps_the_burst_with_its_frames(tmp_path) -> None:
    """An MPEG-TS whose MP2 track starts 0.3 s after the first frame (25 fps), frames 10 to 34.

    The audio is rendered in a second pass from the source alone, and FFmpeg then starts that
    input's clock at the audio stream's start: the discarded video does not count, so windows read
    from the file's start took the wrong part of the track and the burst landed one track-delay
    early. The range is compared against the burst's position on a stream-copy of the source.
    """
    source = _late_container_source(
        tmp_path / "late.ts", muxer="mpegts", audio_codec="mp2", audio_start=0.3, burst=(0.412, 0.512)
    )
    reference = tmp_path / "reference.mp4"
    _run_ffmpeg(["-i", source, "-map", "0:v:0", "-map", "0:a:0", "-c", "copy", str(reference)])
    _, lead, _ = _audio_clock(_run_ffprobe_json(str(reference)))
    where = _track_burst(reference)
    assert where is not None, "the reference carries no burst"
    output = tmp_path / "late-range.mp4"
    frame_cut(source, [[10, 35]], 25, 1, None, output_path=str(output))
    assert _frames(output) == 25
    _assert_burst(output, where + lead / 1_000_000 - 10 / 25, "later range")


def test_a_join_of_ranges_on_a_late_pcm_track_keeps_its_lengths_and_the_burst(tmp_path) -> None:
    """Matroska/PCM 48 kHz, the track 0.3 s late, a burst 0.5-0.6 s into it (25 fps).

    After an ``adelay`` the pad counted the delay as stream time and the timestamps lied, so the
    ranges came out the wrong length and the second range's burst ran early by the delay. The
    ranges now count in samples from the track's own clock: the output carries exactly 1.2 s and
    1.08 s (whole samples), and the burst lands where its frames are.
    """
    source = _late_container_source(
        tmp_path / "late.mkv", muxer="matroska", audio_codec="pcm_s16le", audio_start=0.3, burst=(0.5, 0.6)
    )
    origin, lead, rate = _audio_clock(_run_ffprobe_json(source))
    assert (origin, lead, rate) == (0, 300000, 48000), (origin, lead, rate)
    track_burst = _track_burst(source)
    assert track_burst is not None, "the source carries no burst"
    for name, keep, samples, expected in (
        ("five", [[0, 5], [10, 35]], 57600, 5 / 25 + track_burst - (10 / 25 - lead / 1_000_000)),
        ("two", [[0, 2], [10, 35]], 51840, 2 / 25 + track_burst - (10 / 25 - lead / 1_000_000)),
    ):
        output = tmp_path / f"late-join-{name}.mp4"
        frame_cut(source, keep, 25, 1, None, output_path=str(output))
        _, audio = _stream_durations(output)
        assert round(audio * rate) == samples, name
        # FFmpeg 6.1's decoder hands the last AAC frame back padded; 9.1 trims it to the sample.
        assert abs(_decoded_samples(output, rate) - samples) <= 1024, name
        _assert_burst(output, expected, name)


def test_a_range_that_straddles_the_tracks_start_is_exactly_its_length_long(tmp_path) -> None:
    """A 1 s range over a track that starts 0.3 s in: exactly 48000 samples, with the tone on time."""
    source = _late_container_source(
        tmp_path / "straddle.mkv", muxer="matroska", audio_codec="pcm_s16le", audio_start=0.3, burst=(0.5, 0.6)
    )
    output = tmp_path / "straddle.mp4"
    frame_cut(source, [[0, 30]], 30, 1, None, output_path=str(output))
    _, audio = _stream_durations(output)
    assert round(audio * 48000) == 48000
    assert abs(_decoded_samples(output, 48000) - 48000) <= 1024
    _assert_burst(output, _track_burst(source) + 0.3, "straddle")


def test_fifty_one_frame_ranges_decode_to_the_same_length_as_one_span(tmp_path) -> None:
    """Fifty one-frame ranges at 29.97 fps and 44.1 kHz must sum to the span they cover.

    Each range's length was a duration floored to whole samples by ``atrim=end``, so the join lost
    samples at every boundary: the fifty ranges ran measurably shorter than the same span cut in
    one range. Counting to rounded sample indexes sums exactly. The counts are read from the audio
    track's own duration: FFmpeg 6.1's decoder pads the last AAC frame, which would hide the loss.
    """
    source = _late_container_source(
        tmp_path / "rate.mkv",
        muxer="matroska",
        audio_codec="pcm_s16le",
        audio_start=0.0,
        fps="30000/1001",
        fps_num=30000,
        fps_den=1001,
        frames=50,
        audio_rate=44100,
        burst=(0.0, 1.7),
    )
    whole = tmp_path / "whole.mp4"
    frame_cut(source, [[0, 50]], 30000, 1001, None, output_path=str(whole))
    parts = tmp_path / "parts.mp4"
    frame_cut(source, [[k, k + 1] for k in range(50)], 30000, 1001, None, output_path=str(parts))
    # The tracks carry the same time (the muxers' microsecond bookkeeping differs by a few samples,
    # the defect was 21 on 9.1 and 44 on 6.1) and decode to the same count where 9.1 trims the tail.
    assert abs(round(_stream_durations(parts)[1] * 44100) - round(_stream_durations(whole)[1] * 44100)) <= 8
    assert abs(_decoded_samples(parts, 44100) - _decoded_samples(whole, 44100)) <= 2


def _frame_lumas(path) -> list[int]:
    """The mean luma of every frame, from a decode to 8 by 8 gray."""
    raw = Path(path).with_name(Path(path).name + ".gray")
    _run_ffmpeg(["-i", str(path), "-an", "-vf", "scale=8:8", "-pix_fmt", "gray", "-f", "rawvideo", str(raw)])
    data = raw.read_bytes()
    raw.unlink()
    return [sum(data[index : index + 64]) // 64 for index in range(0, len(data), 64)]


def _late_video_source(path) -> str:
    """Two seconds of 30 fps video whose first frame sits a second after the audio's first sample.

    Frames 0 to 14 are black and the rest white; the audio, three seconds long, carries a burst at
    1.77 s. The pieces are made apart and copied together: FFmpeg 6 reads ``-itsoffset`` on a
    generated picture as a longer picture.
    """
    video = str(path) + ".video.mp4"
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "color=black:size=64x64:rate=30:duration=0.5",
            "-f",
            "lavfi",
            "-i",
            "color=white:size=64x64:rate=30:duration=1.5",
            "-filter_complex",
            "[0:v][1:v]concat=n=2:v=1:a=0[v]",
            "-map",
            "[v]",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            video,
        ]
    )
    burst = str(path) + ".burst.m4a"
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=1000:duration=3:sample_rate=48000",
            "-af",
            "volume=0:enable='not(between(t,1.75,1.85))'",
            "-c:a",
            "aac",
            burst,
        ]
    )
    _run_ffmpeg(["-itsoffset", "1.0", "-i", video, "-i", burst, "-map", "0:v", "-map", "1:a", "-c", "copy", str(path)])
    Path(video).unlink()
    Path(burst).unlink()
    return str(path)


def _stream_start(path, codec_type: str) -> float:
    """A stream's start time as ffprobe reports it."""
    out = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            codec_type[0],
            "-show_entries",
            "stream=start_time",
            "-of",
            "csv=p=0",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    return float(out)


def test_a_source_whose_video_starts_after_its_audio_is_cut_by_its_own_frames(tmp_path) -> None:
    """The first video frame sits a second after the audio starts.

    2.5.0 read frame indices from the file's clock instead of the first frame's: for the ranges
    below it kept 15 black frames and the frames 15 to 39, reported success, and failed outright
    on the first range. Frame 0 is the first frame whatever its timestamp.
    """
    source = _late_video_source(tmp_path / "late-video.mp4")
    assert _frames(source) == 60, "the source is two seconds of video"
    assert _stream_start(source, "video") == pytest.approx(1.0, abs=1e-3), "and starts a second in"
    assert _stream_start(source, "audio") == 0.0, "after its audio"
    where = _burst_position(source)
    assert where is not None and abs(where - 1.770667) <= SYNC_TOLERANCE, where
    for name, keep, frames, white, expected in (
        ("middle", [[15, 45]], 30, True, where - 1.5),
        ("past-end", [[45, 70]], 15, True, None),
        ("head", [[0, 15]], 15, False, None),
    ):
        output = tmp_path / f"late-video-{name}.mp4"
        frame_cut(source, keep, 30, 1, None, output_path=str(output))
        lumas = _frame_lumas(output)
        assert len(lumas) == frames, (name, len(lumas))
        assert all(value > 200 for value in lumas) if white else all(value < 50 for value in lumas), (name, lumas[:3])
        _assert_burst(output, expected, name)


def test_a_range_past_the_last_frame_keeps_what_the_source_holds(tmp_path) -> None:
    """Asking for frames 45 to 70 of a 60-frame source gives the last 15, with and without audio."""
    source = _awkward_source(tmp_path / "full.mp4", audio_seconds=2.0)
    silent = tmp_path / "silent.mp4"
    _run_ffmpeg(["-i", source, "-an", "-c:v", "copy", str(silent)])
    for name, path in (("with-audio", source), ("silent", str(silent))):
        output = tmp_path / f"past-end-{name}.mp4"
        frame_cut(path, [[45, 70]], 30, 1, None, output_path=str(output))
        assert _frames(output) == 15, name
        video, audio = _stream_durations(output)
        assert abs(video - 0.5) <= ONE_FRAME, name
        if name == "with-audio":
            assert abs(audio - 0.5) <= AUDIO_TOLERANCE
        else:
            assert audio is None


def test_a_sparse_source_comes_out_over_the_same_time_at_the_cuts_rate(tmp_path) -> None:
    """Every third frame of a 30 fps clip: 20 frames over two seconds.

    The cut keeps the real time of the ranges and the audio with it. Where the source holds no
    frame in a slot the previous one is repeated, and the count is what the source fills: 58 of
    the 60 named for the whole clip, whose last frame sits at 1.9 s, 23 of 25 for the join.
    """
    source = _awkward_source(tmp_path / "sparse.mp4", audio_seconds=2.0, every_third_frame=True)
    for name, keep, between, seconds in (
        ("whole", [[0, 60]], (58, 60), 2.0),
        ("join", [[0, 10], [45, 60]], (23, 25), 25 / 30),
    ):
        output = tmp_path / f"sparse-{name}.mp4"
        frame_cut(source, keep, 30, 1, None, output_path=str(output))
        assert between[0] <= _frames(output) <= between[1], name
        video, audio = _stream_durations(output)
        assert abs(video - seconds) <= 0.1 and abs(audio - video) <= AUDIO_TOLERANCE, name


def test_a_sparse_source_never_loses_a_compacted_frame(tmp_path) -> None:
    """Four one-frame ranges of the sparse clip land closer than its frames last.

    2.5.0 wrote three of the four without a word. The cut gives all four or refuses.
    """
    source = _awkward_source(tmp_path / "sparse.mp4", audio_seconds=2.0, every_third_frame=True)
    output = tmp_path / "sparse-singletons.mp4"
    try:
        frame_cut(source, [[0, 1], [3, 4], [6, 7], [9, 10]], 30, 1, None, output_path=str(output))
    except MCPVideoError as error:
        assert error.code == "frame_cut_output_mismatch"
        assert not output.exists()
        return
    assert _frames(output) == 4


def test_the_exactness_check_refuses_a_render_that_lost_frames_the_source_holds(tmp_path) -> None:
    source = _awkward_source(tmp_path / "full.mp4", audio_seconds=2.0)
    honest = tmp_path / "honest.mp4"
    frame_cut(source, [[45, 60]], 30, 1, None, output_path=str(honest))
    _assert_frame_cut_output(str(honest), source, [(45, 60)], fps_num=30, fps_den=1, has_audio=True)
    with pytest.raises(MCPVideoError) as info:
        _assert_frame_cut_output(str(honest), source, [(40, 60)], fps_num=30, fps_den=1, has_audio=True)
    assert info.value.code == "frame_cut_output_mismatch"
    assert "decoded to 15 frames of the 20 kept, the 20 their slots hold" in str(info.value)
