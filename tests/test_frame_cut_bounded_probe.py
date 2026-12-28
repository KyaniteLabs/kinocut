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

FIVE_FRAMES = [
    "0.000000,48,K__",
    "0.016667,120,K__",
    "0.033333,208,K__",
    "0.050000,264,K__",
    "0.066667,320,K__",
]


def _listing_fake(lines: list[str], *, fail_listing: bool = False, land_past_start: bool = False):
    """A stand-in packet probe that honours the interval it is asked for.

    The fourth audit's fake returned the same packets whatever interval the reader named,
    with no positions and no side-data fields, so it could not catch a window that read the
    wrong packets. This fake parses the ``-read_intervals`` spec: a ``%+#N`` head read answers
    the first N packets; a ``start%end`` window answers from where a demuxer's backward seek
    lands -- the last packet at or before the start -- up to the first packet at or past the
    end, which it does not list, as ffprobe does not. ``land_past_start`` makes the seek land
    at the first packet past the start instead, as a MOV's preroll rebase does, so the
    listing cannot show it read from the window's beginning. Every CSV line carries the
    position between the time and the flags, and side-data fields may follow the flags, as an
    MPEG-TS packet's do. The runtime before the bounded probe read the whole source as one
    JSON document with no ``-read_intervals``; the fake answers that shape too, so a test
    runs red on either runtime's own command.
    """
    packets = []
    for line in lines:
        time_text, pos, flags = line.split(",")[:3]
        packet = {"flags": flags, "pos": int(pos)}
        if time_text != "N/A":
            packet["pts_time"] = time_text
        packets.append(packet)

    def served(spec: str) -> list[str]:
        if spec.startswith("%+#"):
            return lines[: int(spec[3:])]
        start_text, _, end_text = spec.partition("%")
        times = []
        for line in lines:
            try:
                times.append(float(line.split(",")[0]))
            except ValueError:
                times.append(None)  # a packet with no time neither lands nor stops a read
        stop = len(lines)
        for index, time in enumerate(times):
            if time is not None and end_text and time >= float(end_text):
                stop = index
                break
        begin = len(lines) if land_past_start else 0  # a backward seek to before the first
        # packet lands at the file's start; a forward-seek landing past everything lands at EOF
        if start_text:
            for index, time in enumerate(times):
                if time is None:
                    continue
                if land_past_start:
                    if time >= float(start_text):
                        begin = index
                        break
                elif time <= float(start_text):
                    begin = index
        return lines[begin:stop]

    def fake(cmd, timeout=None, **kwargs):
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
    lines[2] = "N/A,208,K__"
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
    lines[2] = "0.033333,208,_D_"
    _patch_reader(monkeypatch, _listing_fake(lines))
    measured = _source_frame_slots("source", [(0, 5)], 60, 1)
    assert measured == _FrameSlots(5, None)


def test_a_short_cut_of_an_unmeasurable_source_refuses_as_unmeasured(monkeypatch) -> None:
    """A short render of a source with a missing packet time refuses with the unmeasured wording.

    The untouched runtime reports the same short render against the five slots its listing
    measured; the unmeasured source now refuses with ``an unmeasured number of frames``.
    """
    lines = [*FIVE_FRAMES]
    lines[2] = "N/A,208,K__"
    _patch_reader(monkeypatch, _listing_fake(lines))
    monkeypatch.setattr(engine_edit, "_run_ffprobe_json", lambda *a, **k: _staged_probe(4, "0.066667"))
    with pytest.raises(MCPVideoError) as raised:
        _assert_frame_cut_output("staged", "source", [(0, 5)], fps_num=60, fps_den=1, has_audio=False)
    assert raised.value.code == "frame_cut_output_mismatch"
    assert "an unmeasured number of frames" in str(raised.value)


def test_an_exact_cut_of_an_unmeasurable_source_passes(monkeypatch) -> None:
    """An exact render of a source with a missing packet time still passes the exactness check."""
    lines = [*FIVE_FRAMES]
    lines[2] = "N/A,208,K__"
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


def test_a_window_listing_beyond_the_origin_listings_span_reports_unmeasured(monkeypatch) -> None:
    """A seek that lands past everything the origin listing enumerates cannot prove coverage.

    The origin listing enumerates the file's first 512 packets; a landing past that span has
    no witness for the packets between the window's start and the landing, so the cut reports
    unmeasured instead of counting what the landing happened to leave in. The untouched
    runtime counts the late listing as an empty -- but measured -- range.
    """
    lines = [f"{index / 1000:.6f},48,K__" for index in range(600)] + ["1.000000,1600,K__", "1.001000,1700,K__"]
    _patch_reader(monkeypatch, _listing_fake(lines, land_past_start=True))
    measured = _source_frame_slots("source", [(580, 581)], 25, 1)
    assert measured == _FrameSlots(None, None)


def test_a_landing_the_origin_listing_proves_skipped_nothing_is_measured(monkeypatch) -> None:
    """A landing inside the origin listing's span with an empty skipped gap stays measured.

    The origin listing enumerates every packet from the file's start, so a landing whose gap
    -- the window's start up to the first listed packet -- holds none of its packets skipped
    nothing, and the range is measured as the empty range it is. The untouched runtime agrees
    on the verdict, which pins the proof against growing into a blanket refusal.
    """
    lines = ["0.000000,48,K__", "0.100000,96,K__", "0.300000,288,K__"]
    _patch_reader(monkeypatch, _listing_fake(lines, land_past_start=True))
    measured = _source_frame_slots("source", [(4, 5)], 25, 1)
    assert measured == _FrameSlots(0, None)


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
    check with one source frame silently gone.
    """
    source = _b_frame_source(tmp_path / "bframes.mp4", 3)
    output = tmp_path / "cut.mp4"
    with pytest.raises(MCPVideoError) as raised:
        frame_cut(source, [[0, 2]], 15, 1, None, output_path=str(output))
    assert raised.value.code == "frame_cut_slot_collision"
    assert "frames 0 and 1" in str(raised.value)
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
    assert measured.collision == (0, 1, 0)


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
