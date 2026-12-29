"""The head read's edges and a split window's left part, each on the listing reads it makes.

The fix for the frame cut's late origin had a first version that was never pushed; the next audit
broke it three ways, and each is a test here:

- a file read by its decode clock, with preroll ahead of its first shown picture;
- preroll packets that carry no time at all, in a file whose pictures carry one;
- a window that splits after a pullback: its left part keeps the keyframe its parent proved the
  start with and is decoded from the seek the parent pulled back to, and a part that ends at the
  file's end decodes only through its own end.

Nothing here runs FFmpeg: ``_packet_times`` and ``_frame_stamps`` are answered from rows, and every
test says which reads it expects.
"""

from __future__ import annotations

import pytest

import kinocut.frame_slots as frame_slots
from kinocut.frame_slots import _FrameSlots, _source_frame_slots

TICK = 512  # a 30 fps picture on a 1/15360 clock
TIME_BASE = (1, 15360)


def _preroll_head(discards: int, shown: int, *, stamped: bool = True, preroll_stamped: bool = True) -> list:
    """A stream-copied trim's packets in decode order: preroll, a reference that presents two pictures
    after the trim's first, the two B-pictures that present before it, then the rest."""
    rows = [(-TICK * (discards - index), "K_D" if index == 0 else "__D") for index in range(discards)]
    if not preroll_stamped:
        rows = [(None, flags) for _, flags in rows]
    rows += [(2 * TICK, "K__"), (0, "___"), (TICK, "___")]
    rows += [(index * TICK, "K__" if index % 600 == 0 else "___") for index in range(3, shown)]
    if not stamped:
        rows = [(None, flags) for _, flags in rows]
    return rows


def _decode_clock_rows(rows: list) -> list:
    """The same packets as a decode-clock read answers them: each stamped with its place in decode order."""
    return [(index * TICK, flags) for index, (_, flags) in enumerate(rows)]


def _reader(
    monkeypatch: pytest.MonkeyPatch,
    rows: list,
    *,
    decode_rows: list | None = None,
    fps: int = 30,
    land=None,
    time_base: tuple[int, int] = TIME_BASE,
):
    """``_packet_times`` answered from *rows*: a ``%+#N`` read gives the first N, a ``start%+#N`` read N from
    where the start lands -- where ``land`` puts it, or its seconds times the rate. Returns the list that
    notes every read as ``(spec, by decode clock)``."""
    calls: list[tuple[str, bool]] = []

    def read(_path, spec, decode_clock=False):
        calls.append((spec, decode_clock))
        start, _, count = spec.partition("%+#")
        table = rows if not decode_clock or decode_rows is None else decode_rows
        begin = 0 if not start else (land(start) if land else round(float(start) * fps))
        return table[begin : begin + int(count)]

    monkeypatch.setattr(frame_slots, "_packet_times", read)
    monkeypatch.setattr(frame_slots, "_video_time_base", lambda _path: time_base)
    return calls


@pytest.mark.parametrize("discards", [400, 511, 512, 600])
def test_a_file_read_by_its_decode_clock_with_preroll_is_cut_from_its_first_picture(monkeypatch, discards) -> None:
    """No packet carries a ``pts`` and the first shown picture sits behind preroll: the read grows and is
    answered by the decode clock each time, until it holds the pictures it needs."""
    rows = _preroll_head(discards, 60, stamped=False)
    calls = _reader(monkeypatch, rows, decode_rows=_decode_clock_rows(rows))
    assert _source_frame_slots("clockless.mov", [(0, 29)], 30, 1) == _FrameSlots(29, None)
    head = [spec for spec, _ in calls if spec.startswith("%+#")]
    assert head[0] == "%+#512" and len(head) > 1, "the first read holds too few shown pictures: it grows"


@pytest.mark.parametrize("discards", [512, 600])
def test_preroll_that_carries_no_time_does_not_turn_the_whole_file_to_its_decode_clock(monkeypatch, discards) -> None:
    """The first read holds nothing but preroll packets without a time of any kind; the file's pictures
    carry one. The read grows in ``pts`` and finds them."""
    rows = _preroll_head(discards, 60, preroll_stamped=False)
    calls = _reader(monkeypatch, rows)
    assert _source_frame_slots("untimed-preroll.mp4", [(0, 40)], 30, 1) == _FrameSlots(40, None)
    assert ("%+#8192", False) in calls, "the second read asks for presentation times, not the decode clock"


def _decodable(monkeypatch: pytest.MonkeyPatch, rows: list, rate: int, tick: int, land, keyframes: tuple) -> list:
    """``_frame_stamps`` answered as a decoder would from the same table: from the first keyframe at or
    after where the read lands, through as many packets as it asks for. Returns the reads it decoded."""
    decoded: list[str] = []

    def frames(_path, spec):
        decoded.append(spec)
        start, _, count = spec.partition("%+#")
        begin = land(start) if start else 0
        first = next(key for key in keyframes if key >= begin)  # a decoder starts at the next keyframe
        return [(index * tick, tick) for index in range(first, min(len(rows), begin + int(count)))]

    monkeypatch.setattr(frame_slots, "_frame_stamps", frames)
    return decoded


def test_a_split_windows_left_part_keeps_the_keyframe_its_parent_proved_the_start_with(monkeypatch) -> None:
    """The parent pulls back a second to find its keyframe, which then sits deep inside its listing; too
    long to decode whole, it splits. The left part reuses that listing whole: cut to its own first count
    it lost the keyframe, pulled back again, and refused a window it could measure."""
    tick, rate = 3600, 25
    monkeypatch.setattr(frame_slots, "WINDOW_PACKETS", 500)
    monkeypatch.setattr(frame_slots, "WINDOW_PACKETS_FIRST", 100)
    monkeypatch.setattr(frame_slots, "WINDOW_DECODED_PACKETS", 210)
    rows = [
        (index * tick if index != 210 else None, "K__" if index in (0, 195, 220) else "___") for index in range(1000)
    ]

    def land(start: str) -> int:
        seconds = float(start)
        return 200 if seconds >= 7.5 else 50 if seconds >= 6.5 else 0

    calls = _reader(monkeypatch, rows, fps=rate, land=land, time_base=(1, 90000))
    decoded = _decodable(monkeypatch, rows, rate, tick, land, (0, 195, 220))
    assert _source_frame_slots("pulled-back.mp4", [(200, 250)], rate, 1) == _FrameSlots(50, None)
    seeks = {spec.partition("%")[0] for spec, _ in calls if not spec.startswith("%+#")}
    assert "5.980000" not in seeks, "the left part never pulls back past the seek its parent proved the start at"
    assert decoded == ["6.980000%+#207"], decoded  # from the parent's pullback, through the tail of [200, 225)


def test_a_split_part_that_ends_at_the_files_end_is_decoded_from_its_parents_seek_through_its_own_end(
    monkeypatch,
) -> None:
    """A window reaching the file's end holds pictures with no time, more than one read may decode; it
    splits, and its left part decodes from the parent's seek only through its own end and the tail."""
    tick, rate = 3600, 25
    monkeypatch.setattr(frame_slots, "WINDOW_PACKETS", 500)
    monkeypatch.setattr(frame_slots, "WINDOW_PACKETS_FIRST", 100)
    monkeypatch.setattr(frame_slots, "WINDOW_DECODED_PACKETS", 150)
    rows = [(index * tick if index != 10 else None, "K__" if index in (0, 70) else "___") for index in range(250)]

    def land(start: str) -> int:
        return round(float(start) * rate)

    calls = _reader(monkeypatch, rows, fps=rate, land=land, time_base=(1, 90000))
    decoded = _decodable(monkeypatch, rows, rate, tick, land, (0, 70))
    assert _source_frame_slots("ends-inside.mp4", [(0, 150)], rate, 1) == _FrameSlots(150, None)
    assert decoded == ["%+#107"], decoded  # the left part, [0, 75), through its tail: not the parent's 250 packets
    assert calls, "the reads were made"
