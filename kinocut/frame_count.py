"""Slot arithmetic of a frame-indexed cut, split out of ``frame_slots`` when the eleventh audit's fix
took that module past the project's line limit.

The slot a stamp lands in, how many frames the render outputs for the kept ranges, and the first pair
of pictures that share a slot. Nothing here reads a file: the listings come from ``frame_slots``.
"""

from __future__ import annotations

from bisect import bisect_left
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:  # a window is made by the module that reads the listings; only its slots are read here
    from .frame_slots import _Window


class _FrameSlots(NamedTuple):
    """What the source's packet times say about a cut's frame slots (no decode).

    ``slots`` is how many frames the render outputs for the kept ranges: every slot of the
    cut's rate a range names, holes included -- the render repeats a frame into a slot a
    variable-rate source holds none in, and its clock starts at the range's first slot, so the
    cut's first picture fills the slots before it -- up to the source's last picture where the
    source ends inside a range, and nothing where no range holds a picture at all. ``collision`` names
    the first slot the source holds two
    frames in and when each of the two presents, in whole microseconds after the origin: a cut
    by frame index cannot keep both, and the slot and the times are what the source's own clock
    says -- its frame numbers are not known here, only the cut's slots are. A source that
    cannot be measured raises instead of reporting either.
    """

    slots: int
    collision: tuple[int, int, int] | None


def _slot_of(ticks: int, fps_num: int, fps_den: int, time_base: tuple[int, int]) -> int:
    """The cut's slot a frame at ``ticks`` (stream clock ticks after the origin) fills.

    ``floor(t * fps + 1/2)`` in whole ticks: a frame exactly on a boundary, time
    ``t = (k + 1/2) / fps``, fills the later slot, ``k + 1``. The render's ``select`` applies
    this very expression to the same ticks (``_frame_cut_video_filter``), and its ``fps`` filter
    rounds the same way when it rescales. Stamps are read as the integer ``pts`` in the stream's
    time base, never as the printed ``pts_time``: six decimals turn 1/30 s into 33,333
    microseconds, a third of a microsecond short of the 15 fps boundary it lies on.
    """
    num, den = time_base
    return (2 * ticks * fps_num * num + fps_den * den) // (2 * fps_den * den)


def _micros_after(ticks: int, num: int, den: int) -> int:
    """Whole microseconds after the origin, to the nearest: what a collision's two times are reported in."""
    return (2 * ticks * num * 1_000_000 + den) // (2 * den)


def _count_slots(
    times: list[int],
    spans: list[tuple[int, int, int | None]],
    fps_num: int,
    fps_den: int,
    time_base: tuple[int, int],
) -> _FrameSlots:
    """The frames the render outputs for the kept ranges, and the first pair of frames that share a slot, from sorted times.

    A span is a kept range and the slot of the source's last picture when the file ends inside
    the range, else ``None``. Every slot a range names shows a picture: its own, the one before
    it, or the cut's first picture where the range opens on empty slots. Where the source ends
    inside a range, the cut ends at its last picture; a range whole past that end shows nothing.
    A cut that holds no picture in any range shows nothing either: there is no picture to fill
    a slot with.
    """
    num, den = time_base
    scaled = [time * 2 * fps_num * num for time in times]
    slots = 0
    held = False  # whether any range holds a picture (``times`` also carries a merged window's gap)
    collision: tuple[int, int, int] | None = None
    for start, end, last in spans:
        slots += max(0, (end if last is None else min(end, last + 1)) - start)
        first = bisect_left(scaled, (2 * start - 1) * fps_den * den)
        last_index = bisect_left(scaled, (2 * end - 1) * fps_den * den)
        if last_index <= first:
            continue
        held = True
        if collision is None:
            previous = _slot_of(times[first], fps_num, fps_den, time_base)
            for index in range(first + 1, last_index):
                current = _slot_of(times[index], fps_num, fps_den, time_base)
                if current == previous:
                    # the slot and when each picture presents, in microseconds after the origin
                    collision = (
                        current,
                        _micros_after(times[index - 1], num, den),
                        _micros_after(times[index], num, den),
                    )
                    break
                previous = current
    return _FrameSlots(slots if held else 0, collision)


def _spans(
    keep: list[tuple[int, int]], windows: list[_Window], ends: list[int | None]
) -> list[tuple[int, int, int | None]]:
    """Each kept range with what its window learned about where the source ends."""
    return [
        (start, end, ends[index])
        for start, end in keep
        for index, bound in enumerate(windows)
        if bound.first <= start < bound.last
    ]
