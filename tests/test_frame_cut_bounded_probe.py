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

The seventh audits' (astra 6.3 and agy neon) are here as well: a variable-rate source whose stamps
sit off the frame grid lost or repeated a kept frame once times were taken off its stamps; a
program stream's packets without a presentation time were read as a collision; a read that
stopped two seconds past its window hid one behind a long reorder; a trim's first listed packet
was not its first shown picture; and, found while proving those, a file whose frames carry no
duration lost its last kept frame to the render's ``fps`` stage.

The eighth audit (astra 6.3) outran that tail and read the render's clock against coarse
containers: a 1 fps source with sixteen B-frames hid a collision behind a reference frame that
presents seventeen seconds after it decodes; a program stream's unstamped pictures passed
unmeasured and cut as slow motion; a 25 fps AVI cut at 29.97 fps lost the picture after an
empty slot to a restamp rounded in its one-frame clock; a keep opening in a hole showed its
first picture while the sound of the hole was still to come; and a two-and-a-half-hour keep
exceeded the output limit and passed unmeasured.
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
from kinocut.ffmpeg_helpers import _run_command, _run_ffmpeg, _run_ffmpeg_bytes
from kinocut.frame_slots import _slot_of, _video_time_base
from kinocut.limits import FFPROBE_TIMEOUT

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
    decoded: list[str] | None = None,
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
    ``decoded`` is what a read that decodes answers -- one ``pts,duration`` row per picture the
    decoder outputs for the packets of the read, in output order, from where the seek lands;
    without it such a read decodes nothing.
    """
    packets = []
    for line in lines:
        pts, _dts, pos, flags = line.split(",")[:4]
        packet = {"flags": flags, "pos": int(pos)}
        if pts != "N/A":
            packet["pts_time"] = f"{int(pts) / 60000:.6f}"
        packets.append(packet)

    def landing(start_text: str, times: list, decode_times: list) -> int:
        begin = (len(lines) if land_past_start else 0) if start_text else 0  # a backward seek to before the first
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
        return begin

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

    def served(spec: str) -> list[str]:
        start_text, _, end_text = spec.partition("%")
        begin = landing(start_text, times, decode_times)
        if end_text.startswith("+#"):  # a bounded read: as many packets as were asked for, from where the seek landed
            return lines[begin : begin + int(end_text[2:])]
        stop = len(lines)
        for index, time in enumerate(times):
            if time is not None and end_text and time >= float(end_text):
                stop = index
                break
        return lines[begin:stop]

    def fake(cmd, timeout=None, **kwargs):
        if "-show_frames" in cmd:
            spec = cmd[cmd.index("-read_intervals") + 1]
            start_text, _, end_text = spec.partition("%")
            begin = landing(start_text, times, decode_times)
            pictures = (decoded or [])[begin : begin + int(end_text[2:])] if end_text.startswith("+#") else []
            return SimpleNamespace(stdout="\n".join(pictures) + ("\n" if pictures else ""))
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


def _recording_fake(fake, served: list[tuple[str, int]]):
    """The same stand-in, noting every ``-read_intervals`` spec it is asked for and how many lines it answered."""

    def recording(cmd, timeout=None, **kwargs):
        answer = fake(cmd, timeout=timeout, **kwargs)
        if "-read_intervals" in cmd:
            served.append((cmd[cmd.index("-read_intervals") + 1], len(answer.stdout.splitlines())))
        return answer

    return recording


def _patch_reader(monkeypatch, fake) -> None:
    """Patch the packet reader's command runner wherever the runtime under test keeps it."""
    monkeypatch.setattr(engine_edit, "_run_command", fake)
    monkeypatch.setattr(frame_slots, "_run_command", fake)


def _staged_probe(frames: int, duration: str) -> dict:
    return {"streams": [{"codec_type": "video", "nb_read_frames": str(frames), "duration": duration}]}


def test_a_kept_window_is_read_in_bounded_counts(monkeypatch) -> None:
    """Every read of a kept window asks for a bounded number of packets, however long the keep.

    The eighth audit measured a keep of 555,000 packets: its whole-span listing fit the
    command's output limit under a two-second tail and exceeded it under a ten-second one, and
    the cut then passed unmeasured. A window is read by packet count from its seek now.
    """
    served: list[tuple[str, int]] = []
    _patch_reader(monkeypatch, _recording_fake(_listing_fake(FIVE_FRAMES), served))
    assert _source_frame_slots("source", [(0, 5)], 60, 1) == _FrameSlots(5, None)
    assert served == [("%+#512", 5), ("%+#8192", 5)], served


def test_a_window_read_that_fails_refuses_the_cut(monkeypatch) -> None:
    """A kept window whose listing cannot be read refuses; it never passes the cut unmeasured.

    The runtime before the eighth audit answered the cut unmeasured, and an exact one passed.
    """
    fake = _listing_fake(FIVE_FRAMES)

    def failing(cmd, timeout=None, **kwargs):
        spec = cmd[cmd.index("-read_intervals") + 1] if "-read_intervals" in cmd else ""
        if spec and not spec.startswith("%+#512"):
            raise output_limit_error("stdout")
        return fake(cmd, timeout=timeout, **kwargs)

    _patch_reader(monkeypatch, failing)
    with pytest.raises(MCPVideoError) as raised:
        _source_frame_slots("source", [(0, 5)], 60, 1)
    assert raised.value.code == "frame_cut_slots_unmeasured"


def test_a_missing_packet_time_refuses_the_source(monkeypatch) -> None:
    """One of five displayed packets with no time of its own refuses the source.

    Two pictures in one slot always render an exact count -- the render fills the slot of the
    picture it drops -- so counting cannot tell a cut that could not be measured from an honest
    one. The runtime before the eighth audit reported the source unmeasured and let an exact
    cut pass.
    """
    lines = [*FIVE_FRAMES]
    lines[2] = "N/A,N/A,208,K__"
    _patch_reader(monkeypatch, _listing_fake(lines))
    with pytest.raises(MCPVideoError) as raised:
        _source_frame_slots("source", [(0, 5)], 60, 1)
    assert raised.value.code == "frame_cut_slots_unmeasured"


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
    assert _source_frame_slots("source", [(0, 5)], 60, 1) == _FrameSlots(5, None)


def test_a_short_cut_of_an_unmeasurable_source_refuses_as_unmeasured(monkeypatch) -> None:
    """A short render of a source with a missing packet time refuses before any count is judged."""
    lines = [*FIVE_FRAMES]
    lines[2] = "N/A,N/A,208,K__"
    _patch_reader(monkeypatch, _listing_fake(lines))
    monkeypatch.setattr(engine_edit, "_run_ffprobe_json", lambda *a, **k: _staged_probe(4, "0.066667"))
    with pytest.raises(MCPVideoError) as raised:
        _assert_frame_cut_output("staged", "source", [(0, 5)], fps_num=60, fps_den=1, has_audio=False)
    assert raised.value.code == "frame_cut_slots_unmeasured"


def test_an_exact_cut_of_an_unmeasurable_source_refuses_as_well(monkeypatch) -> None:
    """An exact render of a source with a missing packet time refuses too.

    The runtime before the eighth audit passed it: the count was exact. At 12 fps of a
    program stream that stamps one picture in three, every slot held two pictures and the
    cut came back the right length with every second picture gone.
    """
    lines = [*FIVE_FRAMES]
    lines[2] = "N/A,N/A,208,K__"
    _patch_reader(monkeypatch, _listing_fake(lines))
    monkeypatch.setattr(engine_edit, "_run_ffprobe_json", lambda *a, **k: _staged_probe(5, "0.083333"))
    with pytest.raises(MCPVideoError) as raised:
        _assert_frame_cut_output("staged", "source", [(0, 5)], fps_num=60, fps_den=1, has_audio=False)
    assert raised.value.code == "frame_cut_slots_unmeasured"


def test_a_short_cut_passes_on_the_slots_its_measured_ranges_hold(monkeypatch) -> None:
    """A source that ends after four pictures of a five-slot keep renders four frames and passes.

    The count is checked against what the source holds in the kept ranges, not against what
    was asked for. A source that goes on past the keep fills the fifth slot with the picture
    before it and is cut to the keep's own length.
    """
    _patch_reader(monkeypatch, _listing_fake([*FIVE_FRAMES[:4]]))
    assert _source_frame_slots("source", [(0, 5)], 60, 1) == _FrameSlots(4, None)
    monkeypatch.setattr(engine_edit, "_run_ffprobe_json", lambda *a, **k: _staged_probe(4, "0.066667"))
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
    served: list[tuple[str, int]] = []
    _patch_reader(
        monkeypatch, _recording_fake(_listing_fake(_transport_stream_lines(), land_by_decode_time=True), served)
    )
    measured = _source_frame_slots("source", [(20, 21)], 15, 1)
    assert measured == _FrameSlots(1, (20, 1_300_000, 1_333_333))
    starts = [spec.partition("%")[0] for spec, _ in served[1:]]  # every window read, the origin listing left out
    assert starts == ["1.300000", "0.300000"], served  # the window's start, then one second further back


def test_a_window_with_no_keyframe_before_it_is_read_from_the_files_start(monkeypatch) -> None:
    """A window whose every read shows no keyframe at or before its start ends at the file's start.

    Ten seconds at 25 fps with no keyframe but the first. The pulls-back double until the read
    begins at the origin, which names no start and leaves nothing out; the range is measured
    on all ten of its frames where a listing trusted by its first packet would have been
    taken on faith.
    """
    lines = ["0,0,48,K__"] + [f"{2400 * tick},{2400 * tick},{96 + 8 * tick},___" for tick in range(1, 250)]
    served: list[tuple[str, int]] = []
    _patch_reader(monkeypatch, _recording_fake(_listing_fake(lines, land_by_decode_time=True), served))
    measured = _source_frame_slots("source", [(100, 110)], 25, 1)
    assert measured == _FrameSlots(10, None)
    starts = [spec.partition("%")[0] for spec, _ in served[1:]]
    assert starts == ["3.980000", "2.980000", "0.980000", ""], served


def test_a_landing_past_the_window_is_read_back_until_a_keyframe_precedes_it(monkeypatch) -> None:
    """A forward landing is measured too, once a read shows a keyframe at or before the window.

    The landing at 0.3 s lists one keyframe, presented after the window's start at 0.14 s, and
    no packet before it; the read is made again from the file's start, where the keyframe at 0
    precedes the window, and the range is measured as the empty range it is. The untouched
    runtime agrees on this verdict by another route -- the gap it skipped held no packet of the
    origin listing -- which pins that a landing past the window never turns into a refusal.
    """
    lines = ["0,0,48,K__", "6000,6000,96,K__", "18000,18000,288,K__"]
    served: list[tuple[str, int]] = []
    _patch_reader(monkeypatch, _recording_fake(_listing_fake(lines, land_past_start=True), served))
    measured = _source_frame_slots("source", [(4, 5)], 25, 1)
    assert measured == _FrameSlots(0, None)
    assert [spec.partition("%")[0] for spec, _ in served[1:]] == ["0.140000", ""], served
    assert next(lines for spec, lines in served if spec.startswith("%")) == 3, (
        "the read from the file's start lists all three packets; the range holds none of them"
    )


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
    assert "two pictures in frame slot 1 of 15/1" in str(raised.value)
    assert not output.exists()


def test_a_sixteen_b_frame_reorder_is_still_listed_at_the_kept_range_end(tmp_path) -> None:
    """A window reads ten seconds past its end, so the deepest mainstream reorder cannot hide.

    x264's sixteen consecutive B frames lag presentation by seventeen frame periods, and their
    decode positions all sit behind the first packet at or past the judged window: with no
    tail the listing held one packet and found no collision, with the tail it holds the
    B-frames and refuses the pair.
    """
    source = _b_frame_source(tmp_path / "bframes16.mp4", 16)
    measured = _source_frame_slots(source, [(0, 2)], 15, 1)
    assert measured.collision == (1, 33_333, 66_667)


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
    assert _source_frame_slots(source, [(2, 3)], 15, 1).collision == (2, 100_000, 133_333)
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
        assert measured == _FrameSlots(1, (7, 260_000, 280_000))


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
    assert "two pictures in frame slot 0 of 25/1" in str(raised.value)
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


@pytest.mark.parametrize("keep, slot", [([[1, 2]], 1), ([[4, 5]], 4), ([[19, 20]], 19)])
def test_a_thirty_fps_frame_on_a_fifteen_fps_boundary_is_refused_as_the_collision_it_is(tmp_path, keep, slot) -> None:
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
    collision = _source_frame_slots(source, [tuple(keep[0])], 15, 1).collision
    assert collision is not None and collision[0] == slot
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
    listing = _packet_times(str(source), "%+#3", decode_clock=True)
    assert [stamp for stamp, _ in listing] == [0, 1, 2], listing
    assert all(stamp is None for stamp, _ in _packet_times(str(source), "%+#3")), "no packet of it carries a pts"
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
    retune = ",settb=expr=1/3000000,setpts=(floor((2*PTS*30000+3003000000)/6006000000)-7)*100100"
    guard = ",setpts=if(lte(PTS\\,PREV_OUTPTS)\\,PREV_OUTPTS+100100\\,PTS),fps=30000/1001:start_time=0"
    assert retune + guard in graph


def test_a_coarse_clock_is_retuned_before_the_kept_frames_are_stamped() -> None:
    """A 25 fps AVI's clock is one frame of the source: a frame of a 29.97 fps cut is not a whole tick of it.

    The clock is divided so that it is, the frames' stamps pass into it exactly, and every
    kept frame lands in its own output slot. In the stream's own ticks a kept frame three output
    slots in was rounded onto the fourth, and the cap took the last kept frame for it.
    """
    graph = engine_edit._frame_cut_video_filter([(1, 5)], 30000, 1001, (1, 25))
    assert ",settb=expr=1/30000,setpts=(floor((2*PTS*30000+30030000)/60060000)-1)*1001" in graph
    assert "floor((2*pts*30000+25025)/50050)\\,1)" in graph  # ``select`` still counts in the stream's own ticks
    graph = engine_edit._frame_cut_video_filter([(0, 3)], 30000, 1001, (1, 15360))
    assert ",settb=expr=1/1920000,setpts=(floor((2*PTS*30000+1921920000)/3843840000)-0)*64064" in graph
    graph = engine_edit._frame_cut_video_filter([(0, 3)], 60, 1, (1, 15360))
    assert "settb" not in graph and "-0)*256," in graph  # 256 ticks is a frame already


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


# ---------------------------------------------------------------- what the seventh audit found: the render's own clock


def _mean_luma(path) -> list[float]:
    """Each frame's mean luma, in order: one flat frame is told from another by this alone."""
    import re

    log = _run_ffmpeg(
        [
            "-v",
            "info",
            "-i",
            str(path),
            "-vf",
            "signalstats,metadata=print:key=lavfi.signalstats.YAVG",
            "-an",
            "-f",
            "null",
            "-",
        ]
    ).stderr
    return [float(value) for value in re.findall(r"YAVG=([0-9.]+)", log)]


def _stamped_variable_rate_source(path, rate: int, stamps_ms: list[int]) -> str:
    """One frame per stamp, each flat at luma 20, 40, 60, ..., on a millisecond clock."""
    stamps = "+".join(f"{stamp}*eq(N\\,{index})" for index, stamp in enumerate(stamps_ms))
    _run_ffmpeg(
        [
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"nullsrc=s=64x64:r={rate}:d=1,trim=end_frame={len(stamps_ms)},geq=lum='20+20*N':cb=128:cr=128",
            "-vf",
            f"settb=1/1000,setpts='{stamps}'",
            "-enc_time_base",
            "1/1000",
            "-fps_mode",
            "passthrough",
            "-c:v",
            "ffv1",
            str(path),
        ]
    )
    return str(path)


@pytest.mark.parametrize(
    "rate, stamps, keep, pictures",
    [
        pytest.param(
            30,
            [0, 33, 66, 150, 200, 233, 266],
            [[0, 3], [5, 9]],
            [20, 40, 60, 80, 100, 120, 140],
            id="a boundary frame after a gap",
        ),
        pytest.param(25, [0, 20, 80], [[1, 3]], [40, 60], id="a range that starts off the grid"),
        pytest.param(25, [0, 56, 72], [[1, 3]], [40, 60], id="a range off the grid, frames closer than a slot"),
    ],
)
def test_a_variable_rate_source_keeps_the_pictures_its_slots_name(tmp_path, rate, stamps, keep, pictures) -> None:
    """Every frame whose slot the keep names comes out, once, in order: the render stamps by slot.

    The render used to re-base each kept frame by taking times off its own stamp -- the first
    kept frame's, then the gap before it -- in the source's clock ticks, and let ``fps`` round
    the result to a slot. A stamp that does not sit on the frame grid lands a hair off a slot
    boundary once a time is taken off it: on a millisecond clock at 30 fps a two-frame gap is
    66.67 ms, rounded to 67, and the frame at 150 ms, exactly on slot 5, landed in slot 2 and
    took that picture's place; a range starting at 20 ms moved its frames onto each other.
    2.5.0 cut the second and third case right and the first wrong another way.
    """
    source = _stamped_variable_rate_source(tmp_path / "stamped.mkv", rate, stamps)
    output = tmp_path / "cut.mp4"
    frame_cut(source, keep, rate, 1, None, output_path=str(output))
    assert _mean_luma(output) == pytest.approx([float(picture) for picture in pictures])


@pytest.mark.parametrize(
    "rate, stamps, keep, pictures",
    [
        pytest.param(30, [0, 33, 66, 150, 200, 233, 266], [[0, 3], [5, 9]], [20, 40, 60, 80, 100, 120, 140]),
        pytest.param(25, [0, 20, 80], [[1, 3]], [40, 60]),
        pytest.param(25, [0, 56, 72], [[1, 3]], [40, 60]),
    ],
)
def test_a_source_whose_frames_carry_no_duration_keeps_its_last_frame(tmp_path, rate, stamps, keep, pictures) -> None:
    """The last kept frame comes out when the stream ends on it, as a file without frame durations does.

    ``fps`` writes a frame once a later frame or the stream's end arrives past it, and the
    stream's end is its last frame's own time when no frame carries a duration. The render's
    ``fps`` stage then dropped the last kept frame and the cut refused its own output. A Matroska
    file written by FFmpeg 7.1 is such a file; an AVI file is one on every version, so that is
    the fixture, and it is checked before the cut. The graph's last ``setpts`` puts the end one
    frame past whatever came last.
    """
    source = _stamped_variable_rate_source(tmp_path / "stamped.avi", rate, stamps)
    listing = _run_command(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "packet=duration",
            "-of",
            "csv=p=0",
            source,
        ],
        timeout=FFPROBE_TIMEOUT,
    ).stdout
    assert set((listing or "").split()) == {"N/A"}, (
        "the fixture's frames carry no duration, or this test proves nothing"
    )
    output = tmp_path / "cut.mp4"
    frame_cut(source, keep, rate, 1, None, output_path=str(output))
    assert _mean_luma(output) == pytest.approx([float(picture) for picture in pictures])


def _five_fps_deep_reorder_source(path) -> str:
    """Ten seconds at 5 fps with sixteen B-frames: a reference frame presents 3.4 s after it decodes."""
    _run_ffmpeg(
        [
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=64x64:r=5:d=10",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-g",
            "100",
            "-bf",
            "16",
            "-x264-params",
            "b-adapt=0:scenecut=0",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ]
    )
    return str(path)


def test_a_reorder_longer_than_the_read_tail_cannot_hide_a_collision(tmp_path) -> None:
    """A 5 fps source with sixteen B-frames, cut at 2.5 fps, refuses the slot that holds two frames.

    A window reads past the last slot it judges so that B-frames presented inside it but decoded
    after it are listed; two seconds covers sixteen B-frames at 30 fps and not at 5, where the
    lag is 3.4 s. The window's listing held the reference frame alone, the collision the whole
    file shows was unseen, and the cut came back one frame long with the other silently gone.
    """
    source = _five_fps_deep_reorder_source(tmp_path / "five-fps.mp4")
    assert _source_frame_slots(source, [(1, 2)], 5, 2).collision is not None
    output = tmp_path / "cut.mp4"
    with pytest.raises(MCPVideoError) as raised:
        frame_cut(source, [[1, 2]], 5, 2, None, output_path=str(output))
    assert raised.value.code == "frame_cut_slot_collision"


def test_a_timestamp_jump_before_a_reference_frame_cannot_hide_a_collision(tmp_path) -> None:
    """A three-second jump in the stamps ahead of a reference frame does not hide the frames before it."""
    source = tmp_path / "jump.mp4"
    _run_ffmpeg(
        [
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=64x64:r=30:d=3",
            "-vf",
            "setpts=PTS+90*gte(N\\,4)",
            "-fps_mode",
            "vfr",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-g",
            "200",
            "-bf",
            "3",
            "-x264-params",
            "b-adapt=0:scenecut=0",
            "-pix_fmt",
            "yuv420p",
            str(source),
        ]
    )
    with pytest.raises(MCPVideoError) as raised:
        frame_cut(str(source), [[1, 2]], 15, 1, None, output_path=str(tmp_path / "cut.mp4"))
    assert raised.value.code == "frame_cut_slot_collision"


def _trimmed_b_frame_source(directory) -> str:
    """A twelve-second 30 fps recording with three B-frames to a reference, stream-copied from its 1.7th second.

    The copy keeps the group of pictures the cut point lies in from its reference frame, so the
    first picture it shows decodes after a reference it presents before.
    """
    base = directory / "base.mov"
    _run_ffmpeg(
        [
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=64x64:r=30:d=12",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-g",
            "60",
            "-bf",
            "3",
            "-x264-params",
            "b-adapt=0:scenecut=0",
            "-pix_fmt",
            "yuv420p",
            str(base),
        ]
    )
    trim = directory / "trim.mov"
    _run_ffmpeg(["-loglevel", "error", "-ss", "1.7", "-i", str(base), "-c", "copy", str(trim)])
    return str(trim)


def test_a_trim_is_measured_from_its_first_picture_not_its_first_packet(tmp_path) -> None:
    """The origin is the first picture the render shows, not the first packet it reads.

    A stream-copied trim opens on a reorder: its first shown packet in decode order presents
    half a frame after the second. The render's clock starts at the first picture it shows;
    the measurement started at the first packet it listed, half a frame later, so every slot
    boundary sat half a frame off and two pictures the render kept in one slot read as one.
    The cut came back one frame long with the other silently gone.
    """
    source = _trimmed_b_frame_source(tmp_path)
    shown = [stamp for stamp, flags in _packet_times(source, "%+#600") if "D" not in flags]
    assert shown[1] < shown[0], "the trim opens on a reorder: its first packet presents after its second"
    assert _source_frame_slots(source, [(154, 155)], 15, 1).collision is not None
    with pytest.raises(MCPVideoError) as raised:
        frame_cut(source, [[154, 155]], 15, 1, None, output_path=str(tmp_path / "collision.mp4"))
    assert raised.value.code == "frame_cut_slot_collision"
    honest = tmp_path / "honest.mp4"
    frame_cut(source, [[307, 309]], 30, 1, None, output_path=str(honest))
    assert probe_exact(str(honest)).frame_count == 2


def _program_stream(path, size: str = "64x64", rate: int = 30, seconds: int = 2, bitrate: str | None = None) -> str:
    """An MPEG-2 program stream with two B-pictures to a reference: small pictures share a packet and lose their stamp."""
    _run_ffmpeg(
        [
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=s={size}:r={rate}:d={seconds}",
            "-c:v",
            "mpeg2video",
            "-bf",
            "2",
            "-g",
            "30",
            "-pix_fmt",
            "yuv420p",
            *(["-b:v", bitrate] if bitrate else []),
            str(path),
        ]
    )
    return str(path)


def test_a_program_stream_whose_pictures_carry_no_pts_is_measured_as_its_decoder_places_them(tmp_path) -> None:
    """An MPEG-2 program stream stamps some pictures with ``dts`` only; the cut measures them by decoding.

    A 64x64 picture is a few hundred bytes, so several share one 2 KB packet and only the first
    of them is stamped. The decoder gives every one its presentation time -- a plain decode
    shows an even timeline -- so the window is read by decoding it. Read by the packets alone,
    the window passed unmeasured: an exact cut passed, and at 12 fps, where every slot holds
    two pictures, the cut came back the right length as slow motion.
    """
    source = _program_stream(tmp_path / "source.mpg")
    assert any(stamp is None for stamp, _ in _packet_times(source, "%+#60")), "the file has pictures with no pts"
    assert _source_frame_slots(source, [(0, 5)], 30, 1) == _FrameSlots(5, None)
    output = tmp_path / "cut.mp4"
    frame_cut(source, [[0, 5]], 30, 1, None, output_path=str(output))
    assert probe_exact(str(output)).frame_count == 5
    assert _mean_luma(output) == pytest.approx(_mean_luma(source)[:5], abs=1.5)
    with pytest.raises(MCPVideoError) as raised:
        frame_cut(source, [[0, 10]], 12, 1, None, output_path=str(tmp_path / "slow.mp4"))
    assert raised.value.code == "frame_cut_slot_collision"
    assert "two pictures in frame slot 0 of 12/1" in str(raised.value)


def test_a_program_stream_whose_every_picture_is_stamped_is_read_from_its_packets(tmp_path, monkeypatch) -> None:
    """An SIF-sized program stream is cut by frame index without a decode: every picture is stamped."""
    source = _program_stream(tmp_path / "sif.mpg", size="352x240", rate=25, seconds=6, bitrate="2000k")
    assert all(stamp is not None for stamp, _ in _packet_times(source, "%+#50")), "every picture carries its pts"
    decoded: list[str] = []
    real = frame_slots._run_command

    def recording(cmd, timeout=None, **kwargs):
        if "-show_frames" in cmd:
            decoded.append(cmd[cmd.index("-read_intervals") + 1])
        return real(cmd, timeout=timeout, **kwargs)

    _patch_reader(monkeypatch, recording)
    output = tmp_path / "cut.mp4"
    frame_cut(source, [[10, 40]], 25, 1, None, output_path=str(output))
    assert probe_exact(str(output)).frame_count == 30
    assert decoded == [], decoded


def test_a_window_read_by_decoding_is_measured_on_the_pictures_the_decoder_outputs(monkeypatch) -> None:
    """A listing with a picture that carries no time is measured on what the decoder outputs for its packets.

    The window's packets hold five pictures and one of them has no ``pts``; the decoder outputs
    all five in presentation order, each with its time. The cut is measured on those times: five
    slots and no collision. Read by the packets alone, the runtime before the eighth audit
    passed this window unmeasured.
    """
    lines = [*FIVE_FRAMES]
    lines[2] = "N/A,N/A,208,K__"
    decoded = ["0,1000", "1000,1000", "2000,1000", "3000,1000", "4000,1000"]
    _patch_reader(monkeypatch, _listing_fake(lines, decoded=decoded))
    assert _source_frame_slots("source", [(0, 5)], 60, 1) == _FrameSlots(5, None)


def test_a_picture_the_decoder_hands_over_with_no_time_takes_the_renders_time(monkeypatch) -> None:
    """The decoder flushes the pictures it still holds with no time; each takes the time the render gives it.

    The render adds the picture before's duration to that picture's time. The fourth picture
    of the window comes out with no time and lands one duration after the third: four slots.
    The first version of the eighth audit's fix refused such a window as unmeasured, and a keep
    that reached a program stream's end refused where the cut was right.
    """
    lines = [*FIVE_FRAMES[:4]]
    lines[3] = "N/A,N/A,264,K__"
    decoded = ["0,1000", "1000,1000", "2000,1000", "N/A,1000"]
    _patch_reader(monkeypatch, _listing_fake(lines, decoded=decoded))
    assert _source_frame_slots("source", [(0, 4)], 60, 1) == _FrameSlots(4, None)
    assert frame_slots._render_times([(0, 1000), (1000, 1000), (None, 1000), (None, 1000)]) == [0, 1000, 2000, 3000]


def test_a_picture_with_no_time_takes_the_gap_when_the_duration_is_made_up() -> None:
    """A duration of one tick beside a wider gap is one the container made up: the gap is the duration.

    After a picture with no duration to give, and for the first picture of a read, the render's
    answer is not the rule's to tell: each refuses.
    """
    assert frame_slots._render_times([(0, 1), (1000, 1), (None, 1)]) == [0, 1000, 2000]
    assert frame_slots._render_times([(0, 1), (2, 1), (None, 1)]) == [0, 2, 3]
    for frames in ([(0, 0), (None, 0)], [(None, 1000), (1000, 1000)]):
        with pytest.raises(MCPVideoError) as raised:
            frame_slots._render_times(frames)
        assert raised.value.code == "frame_cut_slots_unmeasured"


def test_a_program_streams_last_picture_is_kept_where_the_render_puts_it(tmp_path) -> None:
    """A program stream's last picture is handed over with no time when the file ends; the cut keeps it.

    The decoder still holds that picture when its input ends and gives it no time, and the
    render -- the ``ffmpeg`` program -- gives it the time of the picture before plus that
    picture's duration. A keep that reaches the file's end is measured the same way, so the
    cut keeps every picture: 2.5.0 cut these keeps right.
    """
    source = _numbered_source(tmp_path / "tail.mpg", "mpeg2video", "25", 1, "-bf", "2", "-pix_fmt", "yuv420p")
    frames = frame_slots._frame_stamps(source, "%+#200")
    assert len(frames) == 25 and frames[-1][0] is None and frames[-2][0] is not None, frames[-3:]
    whole = tmp_path / "whole.mp4"
    frame_cut(source, [[0, 25]], 25, 1, None, output_path=str(whole))
    assert _pictures(whole) == list(range(25))
    tail = tmp_path / "tail.mp4"
    frame_cut(source, [[23, 25]], 25, 1, None, output_path=str(tail))
    assert _pictures(tail) == [23, 24]
    last = tmp_path / "last.mp4"
    frame_cut(source, [[24, 25]], 25, 1, None, output_path=str(last))
    assert _pictures(last) == [24]


def test_a_collision_is_reported_by_its_slot_and_the_two_times(tmp_path) -> None:
    """The refusal names the slot and when its two pictures present, never source frame numbers.

    The pair it named was the keep's own count of frames, which equals the source's frame
    numbers only for a source at the cut's rate: at 30 fps cut to 15 fps, slot 4 holds source
    frames 7 and 8, and the refusal said "frames 4 and 5".
    """
    source = _thirty_fps_source(tmp_path / "thirty.mp4")
    with pytest.raises(MCPVideoError) as raised:
        frame_cut(source, [[4, 5]], 15, 1, None, output_path=str(tmp_path / "cut.mp4"))
    message = str(raised.value)
    assert "two pictures in frame slot 4 of 15/1" in message and "at 0.233333 s and 0.266667 s" in message
    assert "frames 4 and 5" not in message


# ---------------------------------------------------------------- what the eighth audit found: the read's end and the render's clock


def _numbered_source(path, codec: str, rate: str, seconds: int, *options: str) -> str:
    """Pictures ``0..seconds*rate-1``, each flat at luma ``20 + 7n``: one picture is told from another by its luma alone."""
    _run_ffmpeg(
        [
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"nullsrc=s=64x48:r={rate},geq=lum=20+7*N:cb=128:cr=128",
            "-t",
            str(seconds),
            "-c:v",
            codec,
            *options,
            str(path),
        ]
    )
    return str(path)


def _pictures(path) -> list[int]:
    """The source picture numbers of each frame of a file, by its mean luma."""
    return [round((value - 20) / 7) for value in _mean_luma(path)]


def _encoder_opens(codec: str) -> bool:
    """Whether this FFmpeg's ``codec`` encodes one frame: a build can list an encoder it cannot start."""
    try:
        _run_ffmpeg(
            [
                "-loglevel",
                "quiet",
                "-f",
                "lavfi",
                "-i",
                "nullsrc=s=64x48:r=1",
                "-frames:v",
                "1",
                "-c:v",
                codec,
                "-f",
                "null",
                "-",
            ]
        )
    except MCPVideoError:
        return False
    return True


def _first_sound(path) -> float:
    """When the file's sound first rises above silence, in seconds."""
    import array

    samples = array.array(
        "h", _run_ffmpeg_bytes(["-v", "error", "-nostdin", "-i", str(path), "-map", "0:a:0", "-f", "s16le", "pipe:1"])
    )
    return next(index / 48000 for index, sample in enumerate(samples) if abs(sample) > 4000)


def test_a_coarse_clock_keeps_the_picture_after_an_empty_slot(tmp_path) -> None:
    """A 25 fps AVI cut at 29.97 fps keeps every kept picture, the one after an empty slot included.

    A 25 fps source in a 29.97 fps cut leaves one slot in eleven empty. The AVI's clock is one
    frame of the source and a frame of the cut is 0.83 of one: stamped in that clock, the kept
    picture three output slots in was rounded onto the fourth, the picture before it was
    repeated over it, and the cap took the last kept frame. The same pictures in a Matroska,
    on a millisecond clock, were cut right; 2.5.0 cut the AVI right too.
    """
    source = _numbered_source(tmp_path / "coarse.avi", "ffv1", "25", 1)
    output = tmp_path / "cut.mp4"
    frame_cut(source, [[1, 5]], 30000, 1001, None, output_path=str(output))
    assert _pictures(output) == [1, 2, 2, 3]
    two = tmp_path / "two-ranges.mp4"
    frame_cut(source, [[1, 5], [8, 12]], 30000, 1001, None, output_path=str(two))
    assert _pictures(two) == [1, 2, 2, 3, 7, 7, 8, 9]


@pytest.mark.parametrize(
    "codec, options",
    [
        (
            "libx264",
            ["-preset", "ultrafast", "-g", "100", "-bf", "16", "-x264-params", "b-adapt=0:scenecut=0"],
        ),
        (
            "libx265",
            [
                "-preset",
                "ultrafast",
                "-g",
                "100",
                "-x265-params",
                "bframes=16:b-adapt=0:scenecut=0:keyint=100:rc-lookahead=20",
                "-tag:v",
                "hvc1",
            ],
        ),
    ],
    ids=["h264", "hevc"],
)
def test_a_deep_reorder_at_one_fps_cannot_hide_a_collision(tmp_path, codec, options) -> None:
    """Sixteen B-frames at 1 fps, in H.264 and in HEVC: a reference frame presents seventeen seconds after it decodes.

    Cut at half its rate, pictures 1 and 2 share a slot of two seconds. The window's read
    listed the first reference frame alone -- its keyframe proved the listing whole, and a tail
    of any number of seconds is outrun at 1 fps -- and the cut passed with picture 2 gone. A
    listing is whole only once thirty-two pictures past the window have been decoded.
    """
    if not _encoder_opens(codec):
        pytest.skip(f"needs an FFmpeg build whose {codec} opens")
    source = _numbered_source(tmp_path / f"slow-{codec}.mp4", codec, "1", 30, *options, "-pix_fmt", "yuv420p")
    assert _source_frame_slots(source, [(1, 2)], 1, 2).collision == (1, 1_000_000, 2_000_000)
    with pytest.raises(MCPVideoError) as raised:
        frame_cut(source, [[1, 2]], 1, 2, None, output_path=str(tmp_path / "collision.mp4"))
    assert raised.value.code == "frame_cut_slot_collision"
    output = tmp_path / "cut.mp4"
    frame_cut(source, [[10, 20]], 1, 1, None, output_path=str(output))
    assert _pictures(output) == list(range(10, 20))


def test_a_keep_that_opens_in_a_hole_shows_its_first_picture_with_its_sound(tmp_path) -> None:
    """A variable-rate source holds no picture in the first three slots of the keep.

    A screen recording holds no picture where nothing changed. The sound kept those slots; the
    picture timeline began at the first picture that came, so that picture showed while the
    sound of the empty slots was still to come, three frames late, on FFmpeg 7.1 and 9.1. The
    render's clock starts at the keep's first slot now: the first picture fills the hole, and
    its sound meets it.
    """
    source = tmp_path / "hole.mkv"
    _run_ffmpeg(
        [
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "nullsrc=s=64x48:r=25:d=1,geq=lum=20+7*N:cb=128:cr=128",
            "-f",
            "lavfi",
            "-i",
            "aevalsrc=0.5*between(t\\,0.32\\,0.34):s=48000:d=1",
            "-vf",
            "select=not(between(n\\,5\\,7))",
            "-fps_mode",
            "vfr",
            "-c:v",
            "ffv1",
            "-c:a",
            "pcm_s16le",
            str(source),
        ]
    )
    assert _pictures(source) == [n for n in range(25) if n not in (5, 6, 7)]
    output = tmp_path / "cut.mp4"
    frame_cut(str(source), [[5, 15]], 25, 1, None, output_path=str(output))
    assert _pictures(output) == [8, 8, 8, 8, *range(9, 15)]
    assert _first_sound(output) == pytest.approx(
        0.12, abs=0.01
    )  # the burst at 0.32 s of the source, 0.20 s into the cut
    two = tmp_path / "two-ranges.mp4"
    frame_cut(str(source), [[5, 10], [12, 15]], 25, 1, None, output_path=str(two))
    assert _pictures(two) == [8, 8, 8, 8, 9, 12, 13, 14]
    assert _first_sound(two) == pytest.approx(0.12, abs=0.01)
    past = tmp_path / "past-the-end.mp4"
    frame_cut(str(source), [[5, 40]], 25, 1, None, output_path=str(past))  # the source ends inside the keep
    assert _pictures(past) == [8, 8, 8, 8, *range(9, 25)]
    hole = tmp_path / "trailing-hole.mp4"
    frame_cut(str(source), [[3, 6]], 25, 1, None, output_path=str(hole))  # the keep's last two slots hold no picture
    assert _pictures(hole) == [3, 4, 4]


def test_a_keep_that_opens_on_empty_slots_counts_them_from_its_first_picture(monkeypatch) -> None:
    """A keep that opens on empty slots and runs past the source's end counts the slots its first picture fills.

    The render's clock starts at the keep's first slot, so the first picture fills the empty
    slots before it and the output is four frames. With those slots left out of the count the
    cut refused as three frames of four; 2.5.0 cut the keep with three frames. A keep with no
    picture of the source in it holds nothing to fill a slot with and counts nothing.
    """
    lines = [
        "0,0,48,K__",
        "1000,1000,120,K__",
        "2000,2000,208,K__",
        "6000,6000,264,K__",
        "7000,7000,320,K__",
        "8000,8000,376,K__",
    ]
    _patch_reader(monkeypatch, _listing_fake(lines))
    slots = _source_frame_slots
    assert slots("source", [(5, 20)], 60, 1) == _FrameSlots(4, None)
    assert slots("source", [(5, 9)], 60, 1) == _FrameSlots(4, None)
    assert slots("source", [(3, 4)], 60, 1) == _FrameSlots(0, None)
    assert slots("source", [(3, 4), (10, 20)], 60, 1) == _FrameSlots(
        0, None
    )  # a merged window's gap pictures fill nothing


def test_a_trailing_hole_inside_a_keep_is_counted_while_the_source_goes_on(monkeypatch) -> None:
    """A keep whose last slots hold no picture, with the source going on past it, is cut to its own length.

    The render repeats the picture before into those slots. Counted only to the keep's last
    picture, such a cut was capped a frame short: a 60 fps file with pictures in slots 0 to 3
    and 6, kept from slot 0 to 5, answered four frames of five.
    """
    lines = [
        "0,0,48,K__",
        "1000,1000,120,K__",
        "2000,2000,208,K__",
        "3000,3000,264,K__",
        "6000,6000,320,K__",
        "20000,20000,400,K__",
    ]
    _patch_reader(monkeypatch, _listing_fake(lines))
    slots = _source_frame_slots
    assert slots("source", [(0, 5)], 60, 1) == _FrameSlots(5, None)
    assert slots("source", [(3, 4), (5, 9)], 60, 1) == _FrameSlots(5, None)  # the cut's first picture fills
    assert slots("source", [(0, 5), (7, 9)], 60, 1) == _FrameSlots(7, None)


def test_a_long_keep_is_measured_in_bounded_reads(monkeypatch) -> None:
    """A keep of 200,000 packets is measured, and no read of it asks for more than ``WINDOW_PACKETS``.

    A whole-span listing grows with the keep: 555,000 packets of a two-and-a-half-hour
    recording fit the command's output limit under a two-second tail and exceeded it under a
    ten-second one, and the cut then passed unmeasured, with nothing left to look for two
    pictures in one slot. A window too long for one read is read as two windows of half.
    """
    lines = [
        f"{1000 * tick},{1000 * tick},{48 + 8 * (tick % 97)},{'K' if tick % 250 == 0 else '_'}__"
        for tick in range(200_000)
    ]
    served: list[tuple[str, int]] = []
    _patch_reader(monkeypatch, _recording_fake(_listing_fake(lines), served))
    assert _source_frame_slots("source", [(0, 199_650)], 60, 1) == _FrameSlots(199_650, None)
    reads = [count for _, count in served]
    assert len(reads) > 2 and max(reads) <= frame_slots.WINDOW_PACKETS, reads


def test_a_collision_deep_inside_a_keep_split_in_two_is_still_found(monkeypatch) -> None:
    """Two pictures in one slot near the end of a long keep: the window is split, and the collision is refused.

    The reads are bounded by counts small enough to split a ten-thousand-packet keep here.
    """
    lines = [
        f"{1000 * tick},{1000 * tick},{48 + 8 * (tick % 97)},{'K' if tick % 250 == 0 else '_'}__"
        for tick in range(10_000)
    ]
    lines[7_000] = lines[6_999].replace(",K__", ",___") if ",K__" in lines[6_999] else lines[6_999]
    monkeypatch.setattr(frame_slots, "WINDOW_PACKETS", 2000)
    monkeypatch.setattr(frame_slots, "WINDOW_PACKETS_FIRST", 1000)
    served: list[tuple[str, int]] = []
    _patch_reader(monkeypatch, _recording_fake(_listing_fake(lines), served))
    measured = _source_frame_slots("source", [(0, 9_000)], 60, 1)
    assert measured.collision == (6_999, 116_650_000, 116_650_000)
    assert len(served) > 2 and max(count for _, count in served) <= 2000, served
