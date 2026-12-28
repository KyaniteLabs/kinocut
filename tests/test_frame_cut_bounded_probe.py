"""Bounded packet probe for frame cuts: complete windows, honest listings, missing packet times.

The fourth audit's findings 6 and 10 brought the bounded windows; the fifth audit's findings 1
and 9 found what they missed: ffprobe stops a window's read at the first packet whose
presentation time reaches the window's end, so B-frames presented inside the window but
decoded after it were never listed and a collision the whole-file read refused was accepted;
a MOV's preroll landed its seek past the window and answered with an empty listing; MPEG-TS
side data after the flags was read as the flags; a raw elementary stream with no timestamps
at all passed as unmeasured where it refuses; and the same recording shifted by two seconds
got a different collision verdict from float slot arithmetic. A variable-rate source that
leaves holes inside a kept range was refused one frame over its span; the render's ``fps``
output is now capped at the last kept slot and the cut is exact.

The sixth audit's (agy neon) frame-cut findings are here too: a second window's seek lands
back at the earlier keyframe when two kept ranges lie inside one group of pictures, so the
first window's packets came back twice and fabricated a collision; ``pts_time`` prints six
decimals, so a frame exactly on a half-frame boundary fell on the wrong side of it; an AVI
stamps its packets with ``dts`` only and refused as unreadable; and a trim with more than 512
discard-marked preroll packets never found its first shown frame.

And what closing that audit found in every window read: a transport stream seeks by decode
time and lands mid-group of pictures, so its listing began a frame or three short of the
window and was trusted by where its first packet presented. A cut at half the source's rate
of an H.264 or HEVC transport stream passed every slot that holds two frames with one of them
dropped in silence. A listing is trusted by a keyframe at or before the window's start now, or
by a read from the file's start, and a listing that shows neither is read again from further
back.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

import kinocut.engine_edit as engine_edit
import kinocut.frame_slots as frame_slots
from kinocut.bounded_process import output_limit_error
from kinocut.engine_edit import _FrameSlots, _assert_frame_cut_output, _packet_times, _source_frame_slots, frame_cut
from kinocut.engine_probe import probe_exact
from kinocut.errors import MCPVideoError
from kinocut.ffmpeg_helpers import _run_ffmpeg
from kinocut.frame_slots import _slot_of, _video_time_base

# Five frames of a 60 fps source on a 1/60000 clock, as ffprobe prints them: pts, dts, pos, flags.
FIVE_FRAMES = [
    "0,0,48,K__",
    "1000,1000,120,K__",
    "2000,2000,208,K__",
    "3000,3000,264,K__",
    "4000,4000,320,K__",
]
TIME_BASE = "1/60000"


def _listing_fake(
    lines: list[str],
    *,
    fail_listing: bool = False,
    land_past_start: bool = False,
    land_by_decode_time: bool = False,
):
    """A stand-in packet probe that honours the interval it is asked for.

    The fourth audit's fake returned the same packets whatever interval the reader named,
    with no positions and no side-data fields, so it could not catch a window that read the
    wrong packets. This fake parses the ``-read_intervals`` spec: a ``%+#N`` head read answers
    the first N packets; a ``start%end`` window answers from where a demuxer's backward seek
    lands -- the last keyframe at or before the start, the way a file with one group of
    pictures lands every seek back at its first frame -- up to the first packet at or past the
    end, which it does not list, as ffprobe does not. ``land_past_start`` makes the seek land
    at the first packet past the start instead, as a MOV's preroll rebase does.
    ``land_by_decode_time`` makes it land on the last packet that decodes no later than the
    start, keyframe or not, the way a transport stream does. Every CSV line carries ``pts``,
    ``dts`` and the position before the flags, and side-data fields may follow the flags, as
    an MPEG-TS packet's do; the stream's time base is ``TIME_BASE``. The runtime before the
    bounded probe read the whole source as one JSON document with no ``-read_intervals``; the
    fake answers that shape too, so a test runs red on either runtime's own command.
    """
    packets = []
    for line in lines:
        pts, _dts, pos, flags = line.split(",")[:4]
        packet = {"flags": flags, "pos": int(pos)}
        if pts != "N/A":
            packet["pts_time"] = f"{int(pts) / 60000:.6f}"
        packets.append(packet)

    def served(spec: str) -> list[str]:
        if spec.startswith("%+#"):
            return lines[: int(spec[3:])]
        start_text, _, end_text = spec.partition("%")
        times, decode_times = [], []
        for line in lines:
            fields = line.split(",")
            try:
                times.append(int(fields[0]) / 60000)
            except ValueError:
                times.append(None)  # a packet with no time neither lands nor stops a read
            try:
                decode_times.append(int(fields[1]) / 60000)
            except ValueError:
                decode_times.append(None)
        stop = len(lines)
        for index, time in enumerate(times):
            if time is not None and end_text and time >= float(end_text):
                stop = index
                break
        begin = len(lines) if land_past_start else 0  # a backward seek to before the first
        # packet lands at the file's start; a forward-seek landing past everything lands at EOF
        if start_text:
            for index, time in enumerate(decode_times if land_by_decode_time else times):
                if time is None:
                    continue
                if land_past_start:
                    if time >= float(start_text):
                        begin = index
                        break
                elif land_by_decode_time:
                    if time <= float(start_text):
                        begin = index  # wherever the decode clock lands, on a picture the decoder can start from or not
                elif time <= float(start_text) and "K" in lines[index].split(",")[3]:
                    begin = index  # the demuxer lands on the last keyframe, never on a frame it cannot start from
        return lines[begin:stop]

    def fake(cmd, timeout=None, **kwargs):
        if "-show_packets" not in cmd:
            return SimpleNamespace(stdout=TIME_BASE + "\n")
        if "-read_intervals" not in cmd:
            if fail_listing:
                raise output_limit_error("stdout")
            return SimpleNamespace(stdout=json.dumps({"packets": packets}))
        spec = cmd[cmd.index("-read_intervals") + 1]
        if fail_listing and not spec.startswith("%+#"):
            raise output_limit_error("stdout")
        answer = served(spec)
        return SimpleNamespace(stdout="\n".join(answer) + ("\n" if answer else ""))

    return fake


def _recording_fake(fake, served: list[str]):
    """The same stand-in, noting every ``-read_intervals`` spec it is asked for."""

    def recording(cmd, timeout=None, **kwargs):
        if "-read_intervals" in cmd:
            served.append(cmd[cmd.index("-read_intervals") + 1])
        return fake(cmd, timeout=timeout, **kwargs)

    return recording


def _patch_reader(monkeypatch, fake) -> None:
    """Patch the packet reader's command runner wherever the runtime under test keeps it."""
    monkeypatch.setattr(engine_edit, "_run_command", fake)
    monkeypatch.setattr(frame_slots, "_run_command", fake)


def _staged_probe(frames: int, duration: str) -> dict:
    return {"streams": [{"codec_type": "video", "nb_read_frames": str(frames), "duration": duration}]}


def test_a_kept_window_listing_over_the_byte_limit_is_reported_unmeasured(monkeypatch) -> None:
    """An enormous kept span reports the cut unmeasured instead of refusing it.

    The untouched runtime raises ``command_stdout_limit_exceeded`` out of the whole-source
    listing and the cut dies; 2.5.0 returned the frames asked for.
    """
    _patch_reader(monkeypatch, _listing_fake(FIVE_FRAMES, fail_listing=True))
    measured = _source_frame_slots("source", [(0, 5)], 60, 1)
    assert measured == _FrameSlots(None, None)


def test_a_missing_packet_time_reports_the_source_unmeasured(monkeypatch) -> None:
    """One of five displayed packets with no ``pts_time`` says the source cannot be measured.

    The untouched runtime drops the packet and reports the cut as measured with five slots.
    """
    lines = [*FIVE_FRAMES]
    lines[2] = "N/A,N/A,208,K__"
    _patch_reader(monkeypatch, _listing_fake(lines))
    measured = _source_frame_slots("source", [(0, 5)], 60, 1)
    assert measured == _FrameSlots(None, None)


def test_every_packet_discard_still_refuses_as_unmeasured(monkeypatch) -> None:
    """A listing where every packet is discard holds no readable time and still refuses."""
    lines = [line.replace("K__", "_D_") for line in FIVE_FRAMES]
    _patch_reader(monkeypatch, _listing_fake(lines))
    with pytest.raises(MCPVideoError) as raised:
        _source_frame_slots("source", [(0, 5)], 60, 1)
    assert raised.value.code == "frame_cut_slots_unmeasured"


def test_one_discard_in_the_middle_is_measured_on_the_shown_frames(monkeypatch) -> None:
    """A discard-marked packet needs no time: the cut is measured on the four frames shown."""
    lines = [*FIVE_FRAMES]
    lines[2] = "2000,2000,208,_D_"
    _patch_reader(monkeypatch, _listing_fake(lines))
    measured = _source_frame_slots("source", [(0, 5)], 60, 1)
    assert measured == _FrameSlots(5, None)


def test_a_short_cut_of_an_unmeasurable_source_refuses_as_unmeasured(monkeypatch) -> None:
    """A short render of a source with a missing packet time refuses with the unmeasured wording.

    The untouched runtime reports the same short render against the five slots its listing
    measured; the unmeasured source now refuses with ``an unmeasured number of frames``.
    """
    lines = [*FIVE_FRAMES]
    lines[2] = "N/A,N/A,208,K__"
    _patch_reader(monkeypatch, _listing_fake(lines))
    monkeypatch.setattr(engine_edit, "_run_ffprobe_json", lambda *a, **k: _staged_probe(4, "0.066667"))
    with pytest.raises(MCPVideoError) as raised:
        _assert_frame_cut_output("staged", "source", [(0, 5)], fps_num=60, fps_den=1, has_audio=False)
    assert raised.value.code == "frame_cut_output_mismatch"
    assert "an unmeasured number of frames" in str(raised.value)


def test_an_exact_cut_of_an_unmeasurable_source_passes(monkeypatch) -> None:
    """An exact render of a source with a missing packet time still passes the exactness check."""
    lines = [*FIVE_FRAMES]
    lines[2] = "N/A,N/A,208,K__"
    _patch_reader(monkeypatch, _listing_fake(lines))
    monkeypatch.setattr(engine_edit, "_run_ffprobe_json", lambda *a, **k: _staged_probe(5, "0.083333"))
    _assert_frame_cut_output("staged", "source", [(0, 5)], fps_num=60, fps_den=1, has_audio=False)


def test_an_exact_cut_passes_when_the_kept_listing_exceeds_the_limit(monkeypatch) -> None:
    """A kept listing over the byte limit does not refuse a cut whose frames all came through.

    The untouched runtime refuses even the exact cut: the limit error escapes the probe.
    """
    _patch_reader(monkeypatch, _listing_fake(FIVE_FRAMES, fail_listing=True))
    monkeypatch.setattr(engine_edit, "_run_ffprobe_json", lambda *a, **k: _staged_probe(5, "0.083333"))
    _assert_frame_cut_output("staged", "source", [(0, 5)], fps_num=60, fps_den=1, has_audio=False)


def _transport_stream_lines() -> list[str]:
    """Sixty frames of a 30 fps stream in decode order, three B-frames to a reference, keyframes at 0 and 28.

    Each group of four presents [g, g+3, g+1, g+2] and decodes in that order, so the frame
    presented third in a group decodes last and a reference frame presents three decode
    positions after it decodes: the shape a transport stream's seek lands inside.
    """
    frames = [group + offset for group in range(0, 60, 4) for offset in (0, 3, 1, 2)]
    return [
        f"{2000 * frame},{2000 * decode},{48 + 8 * decode},{'K' if frame in (0, 28) else '_'}__"
        for decode, frame in enumerate(frames)
    ]


def test_a_transport_stream_window_is_read_back_to_the_keyframe_before_it(monkeypatch) -> None:
    """A seek that lands inside the window is not trusted: the read moves back to a keyframe it can be.

    A transport stream lands on the last packet that decodes no later than the window's start,
    here the frame presented at 37/30 s, one frame inside the window. The frames that decode
    before it and present inside the window -- frame 39, presented at 39/30 s -- were left out
    of the listing, and the listing was taken as whole because its first packet presented at
    or before the window's start. Slot 20 of a 15 fps cut holds frames 39 and 40; measured on
    frame 40 alone the cut passed and the render dropped frame 39 in silence. The first
    listing shows no keyframe at or before the window's start; the second, from one second
    further back, shows the keyframe at 28/30 s and is whole from there.
    """
    served: list[str] = []
    _patch_reader(
        monkeypatch, _recording_fake(_listing_fake(_transport_stream_lines(), land_by_decode_time=True), served)
    )
    measured = _source_frame_slots("source", [(20, 21)], 15, 1)
    assert measured == _FrameSlots(1, (20, 21, 20))
    starts = [spec.partition("%")[0] for spec in served if not spec.startswith("%+#")]
    assert starts == ["1.300000", "0.300000"], served  # the window's start, then one second further back


def test_a_window_with_no_keyframe_before_it_is_read_from_the_files_start(monkeypatch) -> None:
    """A window whose every read shows no keyframe at or before its start ends at the file's start.

    Ten seconds at 25 fps with no keyframe but the first. The pulls-back double until the read
    begins at the origin, which names no start and leaves nothing out; the range is measured
    on all ten of its frames where a listing trusted by its first packet would have been
    taken on faith.
    """
    lines = ["0,0,48,K__"] + [f"{2400 * tick},{2400 * tick},{96 + 8 * tick},___" for tick in range(1, 250)]
    served: list[str] = []
    _patch_reader(monkeypatch, _recording_fake(_listing_fake(lines, land_by_decode_time=True), served))
    measured = _source_frame_slots("source", [(100, 110)], 25, 1)
    assert measured == _FrameSlots(10, None)
    specs = [spec for spec in served if not spec.startswith("%+#")]
    assert [spec.partition("%")[0] for spec in specs] == ["3.980000", "2.980000", "0.980000", ""], served


def test_a_landing_past_the_window_is_read_back_until_a_keyframe_precedes_it(monkeypatch) -> None:
    """A forward landing is measured too, once a read shows a keyframe at or before the window.

    The landing at 0.3 s lists one keyframe, presented after the window's start at 0.14 s, and
    no packet before it; the read is made again from the file's start, where the keyframe at 0
    precedes the window, and the range is measured as the empty range it is. The untouched
    runtime agrees on this verdict by another route -- the gap it skipped held no packet of the
    origin listing -- which pins that a landing past the window never turns into a refusal.
    """
    lines = ["0,0,48,K__", "6000,6000,96,K__", "18000,18000,288,K__"]
    served: list[str] = []
    _patch_reader(monkeypatch, _recording_fake(_listing_fake(lines, land_past_start=True), served))
    measured = _source_frame_slots("source", [(4, 5)], 25, 1)
    assert measured == _FrameSlots(0, None)
    assert [spec.partition("%")[0] for spec in served if not spec.startswith("%+#")] == ["0.140000", ""], served


def _ten_second_sixty_fps_recording(path) -> str:
    _run_ffmpeg(
        [
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=64x64:r=60:d=10",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ]
    )
    return str(path)


def test_a_real_recording_is_cut_under_a_small_stdout_limit(tmp_path, monkeypatch) -> None:
    """Five frames of a 600-frame recording are cut when the whole-source listing cannot be read.

    With the 16 KiB ceiling this test applies, the pre-bounded runtime's whole-source JSON
    listing exceeds the limit and the cut refuses with ``command_stdout_limit_exceeded``; the
    bounded probe reads 512 head packets and the kept window instead and the cut renders its
    five frames.
    """
    source = _ten_second_sixty_fps_recording(tmp_path / "recording.mp4")
    real = frame_slots._run_command

    def limited(cmd, timeout=None, **kwargs):
        return real(cmd, timeout=timeout, stdout_limit=16 * 1024, **kwargs)

    _patch_reader(monkeypatch, limited)
    output = tmp_path / "cut.mp4"
    frame_cut(source, [[0, 5]], 60, 1, None, output_path=str(output))
    assert probe_exact(str(output)).frame_count == 5


def _sixty_second_recording(path) -> str:
    _run_ffmpeg(
        [
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=64x64:r=60:d=60",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ]
    )
    return str(path)


def test_the_last_frames_of_a_long_recording_are_cut_under_a_small_stdout_limit(tmp_path, monkeypatch) -> None:
    """A tail cut of a 3600-frame recording stays bounded: no whole-source listing is read.

    The whole-source JSON listing of the hour would be far over the 16 KiB ceiling this test
    applies; the tail window seeks once, lists a few packets past the keep, and the cut
    renders its five frames.
    """
    source = _sixty_second_recording(tmp_path / "recording.mp4")
    real = frame_slots._run_command

    def limited(cmd, timeout=None, **kwargs):
        return real(cmd, timeout=timeout, stdout_limit=16 * 1024, **kwargs)

    _patch_reader(monkeypatch, limited)
    output = tmp_path / "cut.mp4"
    frame_cut(source, [[3595, 3600]], 60, 1, None, output_path=str(output))
    assert probe_exact(str(output)).frame_count == 5


def _b_frame_source(path, b_frames: int) -> str:
    """Two seconds of 30 fps H.264 with a fixed run of B frames and no scene cuts."""
    _run_ffmpeg(
        [
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=64x64:r=30:d=2",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-bf",
            str(b_frames),
            "-x264-params",
            "b-adapt=0:scenecut=0",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ]
    )
    return str(path)


def test_a_b_frame_collision_at_the_kept_range_end_is_refused(tmp_path) -> None:
    """A 30 fps B-frame file cut to [0,2) at 15 fps refuses the collision its B-frames hold.

    The windowed read once stopped at the first packet at or past the window's end -- a P
    frame two thirds of a second out -- so the B-frames presented inside the window were never
    listed, the collision the whole-file read refused vanished, and the cut passed its output
    check with one source frame silently gone. The pair is frames 1 and 2: frame 1 sits at
    1/30 s, exactly on the boundary, and fills slot 1 with frame 2.
    """
    source = _b_frame_source(tmp_path / "bframes.mp4", 3)
    output = tmp_path / "cut.mp4"
    with pytest.raises(MCPVideoError) as raised:
        frame_cut(source, [[0, 2]], 15, 1, None, output_path=str(output))
    assert raised.value.code == "frame_cut_slot_collision"
    assert "frames 1 and 2 in the same frame slot (1)" in str(raised.value)
    assert not output.exists()


def test_a_sixteen_b_frame_reorder_is_still_listed_at_the_kept_range_end(tmp_path) -> None:
    """A window reads two seconds past its end, so the deepest mainstream reorder cannot hide.

    x264's sixteen consecutive B frames lag presentation by seventeen frame periods, and their
    decode positions all sit behind the first packet at or past the judged window: with no
    tail the listing held one packet and found no collision, with the tail it holds the
    B-frames and refuses the pair.
    """
    source = _b_frame_source(tmp_path / "bframes16.mp4", 16)
    measured = _source_frame_slots(source, [(0, 2)], 15, 1)
    assert measured.collision == (1, 2, 1)


def _preroll_source(directory) -> str:
    """A MOV whose picture starts 0.7 s of discard-marked preroll after the container does."""
    base = directory / "base.mp4"
    _run_ffmpeg(
        [
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=64x64:r=30:d=4",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-g",
            "60",
            "-pix_fmt",
            "yuv420p",
            str(base),
        ]
    )
    preroll = directory / "preroll.mov"
    _run_ffmpeg(["-loglevel", "error", "-y", "-ss", "0.7", "-i", str(base), "-c", "copy", str(preroll)])
    return str(preroll)


def test_a_mov_preroll_window_lists_its_shown_packets_and_refuses(tmp_path) -> None:
    """A preroll MOV's window is read from the file's beginning, so its packets are listed.

    A seek at the origin landed 1.3 s into this file -- past the window's end -- and answered
    an empty listing, so the cut passed its output check while the measurement saw nothing;
    the origin-clamped window does not seek and the collision the whole-file read refused is
    refused again.
    """
    source = _preroll_source(tmp_path)
    output = tmp_path / "cut.mp4"
    with pytest.raises(MCPVideoError) as raised:
        frame_cut(source, [[0, 5]], 15, 1, None, output_path=str(output))
    assert raised.value.code == "frame_cut_slot_collision"
    assert not output.exists()


def _mpeg_ts_source(path) -> str:
    _run_ffmpeg(
        [
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=64x64:r=30:d=1",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-f",
            "mpegts",
            str(path),
        ]
    )
    return str(path)


def test_mpeg_ts_side_data_is_not_read_as_the_flags(tmp_path) -> None:
    """An MPEG-TS listing carries side data after the flags and the flags keep their own field.

    The CSV line reads ``time,pos,flags,MPEGTS Stream ID,224``; reading the last field as the
    flags made every discard check ask a side-data value whether it was a discard.
    """
    source = _mpeg_ts_source(tmp_path / "source.ts")
    listing = _packet_times(source, "%+#3")
    assert listing, "the source listed no packets"
    assert listing[0][1] == "K__"


def _mpeg_ts_b_frame_source(path) -> str:
    """Two seconds of 30 fps H.264 with B-frames in a transport stream, a keyframe every half second."""
    _run_ffmpeg(
        [
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=64x64:r=30:d=2",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-g",
            "15",
            "-bf",
            "3",
            "-x264-params",
            "b-adapt=0:scenecut=0",
            "-pix_fmt",
            "yuv420p",
            "-f",
            "mpegts",
            str(path),
        ]
    )
    return str(path)


def test_a_transport_stream_cut_at_half_its_rate_refuses_the_slot_two_frames_fill(tmp_path) -> None:
    """A 30 fps transport stream with B-frames, cut at 15 fps, refuses the slot that holds two frames.

    The window's seek landed by decode time on a frame that presents before the window's first
    and decodes a frame ahead of it, so the frame decoded before that landing was never
    listed: slot 2 read as frame 3 alone. On an MP4 of the same pictures the cut refused, and
    on the transport stream it came back one frame long with the other silently gone, on
    every slot that holds two.
    """
    source = _mpeg_ts_b_frame_source(tmp_path / "bframes.ts")
    output = tmp_path / "cut.mp4"
    with pytest.raises(MCPVideoError) as raised:
        frame_cut(source, [[2, 3]], 15, 1, None, output_path=str(output))
    assert raised.value.code == "frame_cut_slot_collision"
    assert _source_frame_slots(source, [(2, 3)], 15, 1).collision == (2, 3, 2)
    assert not output.exists()


def test_a_transport_stream_is_measured_on_every_frame_it_holds(tmp_path) -> None:
    """The same source cut at its own rate counts all ten frames the keep names, and renders them.

    The window's listing missed frames the keep holds. Of sixteen ten-frame keeps on this
    file, three measured nine slots -- a count that passes a render one frame short -- and
    eight could not be counted at all. The render reads the whole file and was never wrong
    here; its check was.
    """
    source = _mpeg_ts_b_frame_source(tmp_path / "bframes.ts")
    assert _source_frame_slots(source, [(21, 31)], 30, 1) == _FrameSlots(10, None)
    output = tmp_path / "cut.mp4"
    frame_cut(source, [[21, 31]], 30, 1, None, output_path=str(output))
    assert probe_exact(str(output)).frame_count == 10


def _raw_elementary_source(path) -> str:
    _run_ffmpeg(
        [
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=64x64:r=30:d=1",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-f",
            "h264",
            str(path),
        ]
    )
    return str(path)


def test_a_raw_elementary_stream_with_no_timestamps_refuses(tmp_path) -> None:
    """A source none of whose picture packets carries a timestamp refuses outright.

    No packet time means no slot can be counted; the contract refuses such a source rather
    than passing it as unmeasured when its render happens to come back the right length.
    """
    source = _raw_elementary_source(tmp_path / "source.h264")
    output = tmp_path / "cut.mp4"
    with pytest.raises(MCPVideoError) as raised:
        frame_cut(source, [[0, 5]], 30, 1, None, output_path=str(output))
    assert raised.value.code == "frame_cut_slots_unmeasured"
    assert not output.exists()


def _fifty_fps_pair(directory) -> tuple[str, str]:
    """The same 50 fps recording at origin 0 and shifted two seconds, in Matroska."""
    paths = []
    for name, offset in (("base.mkv", None), ("offset.mkv", "2")):
        path = directory / name
        cmd = ["-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=64x64:r=50:d=1"]
        if offset:
            cmd += ["-output_ts_offset", offset]
        cmd += ["-c:v", "ffv1", str(path)]
        _run_ffmpeg(cmd)
        paths.append(str(path))
    return paths[0], paths[1]


def test_a_boundary_frame_lands_in_the_same_slot_from_either_start_offset(tmp_path) -> None:
    """Slot arithmetic in integer microseconds gives both start offsets the same verdict.

    A 50 fps frame at exactly 2.26 s sits on a 25 fps slot boundary; in floats
    ``2.26 - 2.0`` rounds to one side of ``0.26`` and ``0.26`` to the other, so the shifted
    recording once escaped the collision verdict its unshifted twin got.
    """
    base, offset = _fifty_fps_pair(tmp_path)
    for source in (base, offset):
        measured = _source_frame_slots(source, [(7, 8)], 25, 1)
        assert measured == _FrameSlots(1, (7, 8, 7))


def _sparse_variable_rate_source(path) -> str:
    """A 30 fps Matroska that drops every fourth frame, leaving holes inside the keep."""
    _run_ffmpeg(
        [
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=64x64:r=30:d=1",
            "-vf",
            "select='not(eq(mod(n\\,4),1))'",
            "-fps_mode",
            "vfr",
            "-c:v",
            "ffv1",
            str(path),
        ]
    )
    return str(path)


def test_a_sparse_variable_rate_source_is_cut_exact(tmp_path) -> None:
    """A variable-rate source with holes inside the keep fills its span and passes.

    Its five kept frames span five slots of the cut's rate, one held by no source frame; the
    render repeats a frame into the hole (as ``fps`` documents) and is capped at the last kept
    slot, so the output holds exactly the five frames the keep names. The untouched runtime
    decoded six -- one past the cap -- and refused the cut.
    """
    source = _sparse_variable_rate_source(tmp_path / "sparse.mkv")
    output = tmp_path / "cut.mp4"
    frame_cut(source, [[0, 5]], 30, 1, None, output_path=str(output))
    assert probe_exact(str(output)).frame_count == 5


@pytest.mark.parametrize(
    "keep, named",
    [([[20, 25]], 5), ([[2, 9]], 7), ([[0, 5], [20, 25]], 10)],
    ids=["a later single range", "a range with two holes", "two ranges"],
)
def test_a_sparse_cut_is_capped_at_the_slots_it_names_wherever_the_keep_starts(tmp_path, keep, named) -> None:
    """The cap after ``fps`` is the keep's own length, not its last frame index.

    The fifth audit's sparse case was one range starting at frame 0, where the two numbers agree.
    A range that starts later, or a second range, re-bases its frames to zero after the gaps are
    removed, so a cap at the last frame index's time sits past the whole output and trims
    nothing: ``fps`` pushed one frame more than the keep names and the cut was refused.
    """
    _run_ffmpeg(
        [
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=64x64:r=30:d=2",
            "-vf",
            "select='not(eq(mod(n\\,4),1))'",
            "-fps_mode",
            "vfr",
            "-c:v",
            "ffv1",
            str(tmp_path / "two-seconds.mkv"),
        ]
    )
    output = tmp_path / "cut.mp4"
    frame_cut(str(tmp_path / "two-seconds.mkv"), keep, 30, 1, None, output_path=str(output))
    assert probe_exact(str(output)).frame_count == named


def _uneven_matroska(path) -> str:
    """Ten frames at 0, 16, 80, 120, ... ms: frames 0 and 1 share slot 0 of a 25 fps cut."""
    _run_ffmpeg(
        [
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "nullsrc=s=64x64:r=25:d=0.4,geq=lum='20+20*N':cb=128:cr=128",
            "-vf",
            "settb=1/1000,setpts='if(eq(N,1),16,40*N)'",
            "-fps_mode",
            "passthrough",
            "-enc_time_base",
            "1/1000",
            "-c:v",
            "ffv1",
            str(path),
        ]
    )
    return str(path)


def test_a_fifty_range_cut_of_the_uneven_matroska_still_refuses_the_collision(tmp_path) -> None:
    """Fifty touching kept ranges read as merged windows and still refuse frames 0 and 1.

    Touching windows are one window: read as separate intervals the shared boundary packet
    would come back twice and fabricate a collision at every boundary.
    """
    source = _uneven_matroska(tmp_path / "uneven.mkv")
    keep = [[0, 2], *[[start, start + 1] for start in range(2, 51)]]
    assert len(keep) == 50
    output = tmp_path / "cut.mp4"
    with pytest.raises(MCPVideoError) as raised:
        frame_cut(source, keep, 25, 1, None, output_path=str(output))
    assert raised.value.code == "frame_cut_slot_collision"
    assert "frames 0 and 1" in str(raised.value)
    assert not output.exists()


def _one_group_of_pictures(path) -> str:
    """Ten seconds at 25 fps with no keyframe but the first: one group of pictures, 250 frames."""
    _run_ffmpeg(
        [
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=64x64:r=25:d=10",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-g",
            "250",
            "-bf",
            "2",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ]
    )
    return str(path)


def test_two_ranges_inside_one_group_of_pictures_are_not_a_collision(tmp_path) -> None:
    """Two kept ranges four seconds apart, inside one group of pictures, cut to twenty frames.

    The second window's seek lands back at the file's only keyframe and lists the first
    window's packets again. Counted twice they sat side by side in the sorted times and were
    read as two frames in one slot; a packet two windows both list is the same packet.
    """
    source = _one_group_of_pictures(tmp_path / "one-gop.mp4")
    output = tmp_path / "cut.mp4"
    frame_cut(source, [[0, 10], [100, 110]], 25, 1, None, output_path=str(output))
    assert probe_exact(str(output)).frame_count == 20
    assert _source_frame_slots(source, [(0, 10), (100, 110)], 25, 1) == _FrameSlots(20, None)


def test_a_packet_two_windows_list_is_counted_once(monkeypatch) -> None:
    """Through the stand-in probe: the same collision the real file fabricated does not appear.

    One keyframe opens the file and the kept ranges sit four seconds apart, so the second
    window's listing hands back the first window's packets: their lines are dropped the
    second time, and the cut measures twenty slots with no collision.
    """
    lines = ["0,0,48,K__"] + [f"{tick},{tick},{300 + tick},___" for tick in range(2400, 600_000, 2400)]
    _patch_reader(monkeypatch, _listing_fake(lines))
    measured = _source_frame_slots("source", [(0, 10), (100, 110)], 25, 1)
    assert measured == _FrameSlots(20, None)


def _thirty_fps_source(path) -> str:
    """Two seconds of 30 fps H.264."""
    _run_ffmpeg(
        [
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=64x64:r=30:d=2",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-g",
            "30",
            "-bf",
            "2",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ]
    )
    return str(path)


@pytest.mark.parametrize("keep, pair, slot", [([[1, 2]], 1, 1), ([[4, 5]], 4, 4), ([[19, 20]], 19, 19)])
def test_a_thirty_fps_frame_on_a_fifteen_fps_boundary_is_refused_as_the_collision_it_is(
    tmp_path, keep, pair, slot
) -> None:
    """A 30 fps source cut at 15 fps refuses the two frames that fill one slot, on every slot.

    ``pts_time`` printed 1/30 s as 0.033333, a third of a microsecond short of the boundary,
    so the measurement put frame 1 in slot 0 and saw one frame in slot 1 where the render's
    ``select`` kept two: the cut came back one frame long with the other silently gone.
    """
    source = _thirty_fps_source(tmp_path / "thirty.mp4")
    output = tmp_path / "cut.mp4"
    with pytest.raises(MCPVideoError) as raised:
        frame_cut(source, keep, 15, 1, None, output_path=str(output))
    assert raised.value.code == "frame_cut_slot_collision"
    assert _source_frame_slots(source, [tuple(keep[0])], 15, 1).collision == (pair, pair + 1, slot)
    assert not output.exists()


def _boundary_frames(path) -> str:
    """A 25 fps Matroska holding two frames, at 0 and at 0.58 s: the second sits exactly on slot 15's boundary."""
    _run_ffmpeg(
        [
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=64x64:r=50:d=1",
            "-vf",
            "select='eq(n\\,0)+eq(n\\,29)'",
            "-fps_mode",
            "vfr",
            "-c:v",
            "ffv1",
            str(path),
        ]
    )
    return str(path)


def test_a_frame_exactly_on_a_half_frame_boundary_is_kept_by_the_render(tmp_path) -> None:
    """A frame at 0.58 s fills slot 15 of a 25 fps cut, and the render keeps it for slot 15.

    In floats ``0.58 * 25`` is a hair under 14.5, so the old ``select`` left the frame out of
    slot 15's window and the cut rendered nothing; the window is counted in whole stream
    ticks now, the way the measurement counts it.
    """
    source = _boundary_frames(tmp_path / "boundary.mkv")
    listing = _packet_times(source, "%+#2")
    assert [stamp for stamp, _ in listing] == [0, 580], listing
    output = tmp_path / "cut.mp4"
    frame_cut(source, [[15, 16]], 25, 1, None, output_path=str(output))
    assert probe_exact(str(output)).frame_count == 1


def test_an_avi_is_cut_by_frame_index(tmp_path) -> None:
    """An AVI stamps its packets with ``dts`` only, and the cut reads that stamp, as the render does.

    Every ``pts`` read N/A, and the cut refused the whole container family as a source whose
    packet times could not be read.
    """
    source = tmp_path / "source.avi"
    _run_ffmpeg(
        [
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=64x64:r=25:d=1",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            str(source),
        ]
    )
    listing = _packet_times(str(source), "%+#3")
    assert [stamp for stamp, _ in listing] == [0, 1, 2], listing
    output = tmp_path / "cut.mp4"
    frame_cut(str(source), [[2, 7]], 25, 1, None, output_path=str(output))
    assert probe_exact(str(output)).frame_count == 5


def _trimmed_long_gop(path) -> str:
    """A twelve-second 60 fps recording in one group of pictures, stream-copied from its ninth second.

    Everything before the cut point stays in the file as discard-marked preroll: 540 packets
    ahead of the first shown frame.
    """
    base = path.with_name("long-gop.mov")
    _run_ffmpeg(
        [
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=64x64:r=60:d=12",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-g",
            "720",
            "-bf",
            "2",
            "-pix_fmt",
            "yuv420p",
            str(base),
        ]
    )
    _run_ffmpeg(["-loglevel", "error", "-y", "-ss", "9", "-i", str(base), "-c", "copy", str(path)])
    return str(path)


def test_a_trim_with_more_discard_preroll_than_one_head_read_holds_is_cut(tmp_path) -> None:
    """A stream-copied trim of a long-GOP recording is cut by frame index.

    The first shown frame sat past the 512-packet origin listing, so the cut refused the
    source as unreadable. When the first read holds nothing but discard-marked preroll, a
    second, longer one finds it.
    """
    source = _trimmed_long_gop(tmp_path / "trimmed.mov")
    preroll = sum(1 for _, flags in _packet_times(source, "%+#600") if "D" in flags)
    assert 512 <= preroll <= 600, preroll
    output = tmp_path / "cut.mp4"
    frame_cut(source, [[2, 7]], 60, 1, None, output_path=str(output))
    assert probe_exact(str(output)).frame_count == 5


def test_a_slot_boundary_is_counted_in_whole_stream_ticks() -> None:
    """1/30 s fills slot 1 of a 15 fps cut and 0.58 s slot 15 of a 25 fps cut: the later slot, in whole ticks.

    The render's ``select`` counts the same expression on the same ticks, so it can no longer
    disagree with the measurement where floats round under a boundary.
    """
    sixty = (1, 60000)
    assert _slot_of(2000, 15, 1, sixty) == 1
    assert _slot_of(1999, 15, 1, sixty) == 0
    assert _slot_of(-2001, 15, 1, sixty) == -1
    assert _slot_of(580000, 25, 1, (1, 1_000_000)) == 15
    assert _slot_of(250250, 30000, 1001, (1, 1_000_000)) == 8
    graph = engine_edit._frame_cut_video_filter([(7, 8)], 30000, 1001, (1, 1_000_000))
    assert "select=eq(TB\\,1/1000000)*(gte(floor((2*pts*30000+1001000000)/2002000000)\\,7)" in graph
    assert "setpts=PTS-STARTPTS,fps=30000/1001" in graph


def test_a_clock_too_fine_to_count_exactly_refuses_the_cut() -> None:
    """A gigahertz clock and a day of frames would round inside the evaluator's doubles; the cut refuses."""
    with pytest.raises(MCPVideoError) as raised:
        engine_edit._frame_cut_video_filter([(0, 2_000_000_000)], 25, 1, (1, 1_000_000_000))
    assert raised.value.code == "frame_cut_slots_unmeasured"
    engine_edit._frame_cut_video_filter([(0, 2_000_000_000)], 25, 1, (1, 90000))


def test_the_time_base_is_read_from_whichever_field_holds_the_fraction(monkeypatch) -> None:
    """ffprobe 6 and 7 print an MPEG-TS stream's row twice, the second time with an empty field after it.

    Read as one token, ``1/90000,`` does not parse and a whole container family refused as a
    source whose packet times could not be read, on those two versions only.
    """
    answers = iter(["1/90000,\n\n1/90000,\n", "1/15360\n", "N/A\n", ""])
    monkeypatch.setattr(frame_slots, "_run_command", lambda *a, **k: SimpleNamespace(stdout=next(answers)))
    assert _video_time_base("source") == (1, 90000)
    assert _video_time_base("source") == (1, 15360)
    assert _video_time_base("source") is None
    assert _video_time_base("source") is None
