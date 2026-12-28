"""Bounded packet probe for frame cuts: kept windows over the byte limit, and missing packet times.

The fourth audit's findings 6 and 10: a long recording's whole-source packet listing burst the
command byte limit and refused cuts 2.5.0 rendered, and a packet with no ``pts_time`` was dropped
silently, reporting an unmeasurable source as measured. The probe now reads the origin from the
file's first packets and the kept ranges' windows in one bounded call, and reports a listing it
cannot measure as unmeasured instead of refusing the cut.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

import kinocut.engine_edit as engine_edit
from kinocut.bounded_process import output_limit_error
from kinocut.engine_edit import _FrameSlots, _assert_frame_cut_output, _source_frame_slots, frame_cut
from kinocut.engine_probe import probe_exact
from kinocut.errors import MCPVideoError
from kinocut.ffmpeg_helpers import _run_ffmpeg

FIVE_FRAMES = [
    "0.000000,K__",
    "0.016667,K__",
    "0.033333,K__",
    "0.050000,K__",
    "0.066667,K__",
]


def _listing_fake(lines: list[str], *, fail_listing: bool = False):
    """A stand-in packet probe: CSV for the bounded reader, JSON for the whole-source listing.

    The untouched runtime reads every packet as one JSON document and names no
    ``-read_intervals``; the bounded reader asks for CSV windows. The fake answers both shapes
    with the same five packets, so a test runs red on either runtime's own command.
    """
    csv_text = "\n".join(lines) + "\n"
    packets = []
    for line in lines:
        time_text, _, flags = line.partition(",")
        packet = {"flags": flags}
        if time_text != "N/A":
            packet["pts_time"] = time_text
        packets.append(packet)

    def fake(cmd, timeout=None, **kwargs):
        if "-read_intervals" not in cmd:
            if fail_listing:
                raise output_limit_error("stdout")
            return SimpleNamespace(stdout=json.dumps({"packets": packets}))
        spec = cmd[cmd.index("-read_intervals") + 1]
        if fail_listing and not spec.startswith("%+#"):
            raise output_limit_error("stdout")
        return SimpleNamespace(stdout=csv_text)

    return fake


def _staged_probe(frames: int, duration: str) -> dict:
    return {"streams": [{"codec_type": "video", "nb_read_frames": str(frames), "duration": duration}]}


def test_a_kept_window_listing_over_the_byte_limit_is_reported_unmeasured(monkeypatch) -> None:
    """An enormous kept span reports the cut unmeasured instead of refusing it.

    The untouched runtime raises ``command_stdout_limit_exceeded`` out of the whole-source
    listing and the cut dies; 2.5.0 returned the frames asked for.
    """
    monkeypatch.setattr(engine_edit, "_run_command", _listing_fake(FIVE_FRAMES, fail_listing=True))
    measured = _source_frame_slots("source", [(0, 5)], 60, 1)
    assert measured == _FrameSlots(None, None)


def test_a_missing_packet_time_reports_the_source_unmeasured(monkeypatch) -> None:
    """One of five displayed packets with no ``pts_time`` says the source cannot be measured.

    The untouched runtime drops the packet and reports the cut as measured with five slots.
    """
    lines = [*FIVE_FRAMES]
    lines[2] = "N/A,K__"
    monkeypatch.setattr(engine_edit, "_run_command", _listing_fake(lines))
    measured = _source_frame_slots("source", [(0, 5)], 60, 1)
    assert measured == _FrameSlots(None, None)


def test_every_packet_discard_still_refuses_as_unmeasured(monkeypatch) -> None:
    """A listing where every packet is discard holds no readable time and still refuses."""
    lines = [line.replace("K__", "_D_") for line in FIVE_FRAMES]
    monkeypatch.setattr(engine_edit, "_run_command", _listing_fake(lines))
    with pytest.raises(MCPVideoError) as raised:
        _source_frame_slots("source", [(0, 5)], 60, 1)
    assert raised.value.code == "frame_cut_slots_unmeasured"


def test_one_discard_in_the_middle_is_measured_on_the_shown_frames(monkeypatch) -> None:
    """A discard-marked packet needs no time: the cut is measured on the four frames shown."""
    lines = [*FIVE_FRAMES]
    lines[2] = "0.033333,_D_"
    monkeypatch.setattr(engine_edit, "_run_command", _listing_fake(lines))
    measured = _source_frame_slots("source", [(0, 5)], 60, 1)
    assert measured == _FrameSlots(5, None)


def test_a_short_cut_of_an_unmeasurable_source_refuses_as_unmeasured(monkeypatch) -> None:
    """A short render of a source with a missing packet time refuses with the unmeasured wording.

    The untouched runtime reports the same short render against the five slots its listing
    measured; the unmeasured source now refuses with ``an unmeasured number of frames``.
    """
    lines = [*FIVE_FRAMES]
    lines[2] = "N/A,K__"
    monkeypatch.setattr(engine_edit, "_run_command", _listing_fake(lines))
    monkeypatch.setattr(engine_edit, "_run_ffprobe_json", lambda *a, **k: _staged_probe(4, "0.066667"))
    with pytest.raises(MCPVideoError) as raised:
        _assert_frame_cut_output("staged", "source", [(0, 5)], fps_num=60, fps_den=1, has_audio=False)
    assert raised.value.code == "frame_cut_output_mismatch"
    assert "an unmeasured number of frames" in str(raised.value)


def test_an_exact_cut_of_an_unmeasurable_source_passes(monkeypatch) -> None:
    """An exact render of a source with a missing packet time still passes the exactness check."""
    lines = [*FIVE_FRAMES]
    lines[2] = "N/A,K__"
    monkeypatch.setattr(engine_edit, "_run_command", _listing_fake(lines))
    monkeypatch.setattr(engine_edit, "_run_ffprobe_json", lambda *a, **k: _staged_probe(5, "0.083333"))
    _assert_frame_cut_output("staged", "source", [(0, 5)], fps_num=60, fps_den=1, has_audio=False)


def test_an_exact_cut_passes_when_the_kept_listing_exceeds_the_limit(monkeypatch) -> None:
    """A kept listing over the byte limit does not refuse a cut whose frames all came through.

    The untouched runtime refuses even the exact cut: the limit error escapes the probe.
    """
    monkeypatch.setattr(engine_edit, "_run_command", _listing_fake(FIVE_FRAMES, fail_listing=True))
    monkeypatch.setattr(engine_edit, "_run_ffprobe_json", lambda *a, **k: _staged_probe(5, "0.083333"))
    _assert_frame_cut_output("staged", "source", [(0, 5)], fps_num=60, fps_den=1, has_audio=False)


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

    With the 16 KiB ceiling this test applies, the untouched runtime's whole-source JSON listing
    exceeds the limit and the cut refuses with ``command_stdout_limit_exceeded``; the bounded
    probe reads 512 head packets and the kept window instead and the cut renders its five frames.
    """
    source = _ten_second_sixty_fps_recording(tmp_path / "recording.mp4")
    real = engine_edit._run_command

    def limited(cmd, timeout=None, **kwargs):
        return real(cmd, timeout=timeout, stdout_limit=16 * 1024, **kwargs)

    monkeypatch.setattr(engine_edit, "_run_command", limited)
    output = tmp_path / "cut.mp4"
    frame_cut(source, [[0, 5]], 60, 1, None, output_path=str(output))
    assert probe_exact(str(output)).frame_count == 5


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

    Touching windows share their boundary packet; read as separate intervals the packet would
    come back twice and fabricate a collision at every boundary.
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
