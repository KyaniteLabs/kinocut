"""Packet-slot measurement for frame cuts: a bounded packet read that is complete for what it judges.

Split out of ``engine_edit`` when the fifth audit found the bounded windows blind (findings 1
and 9): ffprobe stops a window's read at the first packet, in decode order, whose presentation
time reaches the window's end, so B-frames presented inside the window but decoded after that
packet are never listed; a seek that lands past the window's end returns an empty listing (a
MOV's preroll rebases its seek targets); side data can follow the flags in a CSV line; and a
file none of whose picture packets carries a timestamp was read as unmeasured where the
contract says it refuses.
"""

from __future__ import annotations

import math
from bisect import bisect_left
from typing import NamedTuple

from .errors import MCPVideoError
from .ffmpeg_helpers import _run_command
from .limits import FFPROBE_TIMEOUT

# How far a window's read runs past the last slot boundary it judges, in microseconds. The
# read stops at the first packet whose presentation time reaches the end; a B-frame presented
# before that point can decode after it, so the tail must exceed the file's whole presentation
# lag behind decode order. The deepest mainstream reorder is x264's sixteen consecutive B
# frames, which lag presentation by seventeen frame periods (0.57 s at 30 fps); two seconds
# covers that several times over, and is proven on a -bf 16 file on every pinned FFmpeg. The
# cost is only metadata lines: the listing names times, positions and flags, so it grows with
# packet count, never with packet size.
WINDOW_TAIL_MICROS = 2_000_000

# Packets of the origin listing, read from the file's start with no seek.
HEAD_PACKETS = 512


class _FrameSlots(NamedTuple):
    """What the source's packet times say about a cut's frame slots (no decode).

    ``slots`` is how many slots of the cut's rate the kept ranges' time spans fill, holes
    included: the render repeats a frame into a slot a variable-rate source holds none in, so
    the span predicts the output count. ``collision`` names the first pair of frames the
    source holds in one slot, with the slot they share: a cut by frame index cannot keep both.
    A source whose packet times cannot be read at all raises instead of reporting either; one
    that cannot be measured (a non-discard packet with no time, a window listing whose
    completeness cannot be proven, a kept listing past the command byte limit) reports
    neither, with ``slots`` ``None``.
    """

    slots: int | None
    collision: tuple[int, int, int] | None


def _slot_of(time_us: int, fps_num: int, fps_den: int) -> int:
    """The cut's slot a frame at ``time_us`` (microseconds after the origin) fills.

    Exact integer arithmetic: ``floor(t * fps + 1/2)``. The render's ``select`` keeps a frame
    in slot ``k`` when its time lies in ``[(k-1/2)/fps, (k+1/2)/fps)``, so a frame exactly on
    a boundary -- time ``t = (k+1/2)/fps`` -- fills the later slot, ``k + 1``; this is that
    rule, in whole microseconds. Floats are never used, so a frame lands in the same slot
    whatever the file's start offset: ``2.26 - 2.0`` rounds differently than ``0.26`` itself,
    and the old float arithmetic turned that into a different collision verdict for the same
    recording shifted by two seconds.
    """
    return (2 * time_us * fps_num + fps_den * 1_000_000) // (2 * fps_den * 1_000_000)


def _micros_stamp(micros: int) -> str:
    """Exact seconds text for integer microseconds, sign included, never an exponent."""
    sign, value = ("-", -micros) if micros < 0 else ("", micros)
    return f"{sign}{value // 1_000_000}.{value % 1_000_000:06d}"


def _to_micros(time: float | None) -> int | None:
    """Integer microseconds for a listed ``pts_time``; ``None`` for a packet with no time.

    ffprobe prints six decimals, so ``round`` recovers the exact stamp a float can carry.
    """
    return round(time * 1_000_000) if time is not None else None


def _packet_times(input_path: str, read_intervals: str) -> list[tuple[float | None, str]]:
    """The video stream's packet times and flags inside ``read_intervals``, one ffprobe call.

    The listing names ``pts_time``, ``pos`` and ``flags`` in CSV, so it grows with the packets
    read and not with the file. ffprobe prints the fields in its own order -- ``pts_time``,
    ``pos``, ``flags`` -- and side data follows the flags (an MPEG-TS picture packet carries
    ``MPEGTS Stream ID`` and its value), so the flags are read from the third field, never
    from the last, whatever follows them. A packet whose stamp does not parse ("N/A",
    ffprobe's stamp for no time) yields ``None``: a missing time is a verdict. A line with
    fewer than the three requested fields is not a listing this reader can trust and raises;
    callers report that as unmeasured. An interval whose seek reaches back over an earlier
    window hands the same packet back again, so a line seen twice is dropped, while two
    distinct packets at one time keep their own lines.
    """
    cmd = [
        "ffprobe",
        "-v",
        "quiet",
        "-select_streams",
        "v:0",
        "-show_packets",
        "-show_entries",
        "packet=pts_time,flags,pos",
        "-read_intervals",
        read_intervals,
        "-of",
        "csv=p=0",
        input_path,
    ]
    records: list[tuple[float | None, str]] = []
    seen: set[str] = set()
    for line in (_run_command(cmd, timeout=FFPROBE_TIMEOUT).stdout or "").splitlines():
        if not line or line in seen:
            continue
        seen.add(line)
        fields = line.split(",")
        if len(fields) < 3:
            raise ValueError("packet listing is missing a requested field")
        try:
            time = float(fields[0])
        except ValueError:
            time = None
        if time is not None and not math.isfinite(time):
            time = None
        records.append((time, fields[2]))
    return records


def _window_specs(keep: list[tuple[int, int]], fps_num: int, fps_den: int, origin_us: int) -> list[tuple[str, int]]:
    """The kept ranges' read windows, extended past their ends and merged where they touch.

    Returns ``(read_intervals, window_start_micros)`` pairs, one per window. A window runs
    from half a frame before its first range's first frame -- clamped to the origin, and
    written without a start when that clamps to the origin itself, so the read starts at the
    file's beginning: a seek at the origin is exactly what a MOV's preroll rebase lands past
    the window's end, and an empty listing reports nothing -- to half a frame past its last
    range's end plus ``WINDOW_TAIL_MICROS``, so a B-frame presented inside the window but
    decoded after the first packet at or past its end is still listed. The judged half-open
    ``[low, high)`` comparisons drop everything the tail added. Ranges whose extended windows
    would overlap are read as one window: a touching range pair listed as two intervals shares
    its boundary packet, and the second interval's seek could land anywhere.
    ``window_start_micros`` is where the seek must land at or before for the listing to be
    provably complete; a window read from the file's beginning reports the origin there.
    """
    half_frame = 500_000 * fps_den
    groups: list[list[int]] = []
    for start, end in keep:
        bound_start = origin_us + (2 * start - 1) * half_frame // fps_num
        bound_end = origin_us + (2 * end - 1) * half_frame // fps_num + WINDOW_TAIL_MICROS
        if groups and bound_start <= groups[-1][1]:
            groups[-1][1] = bound_end
        else:
            groups.append([max(bound_start, origin_us), bound_end])
    specs: list[tuple[str, int]] = []
    for window_start, window_end in groups:
        start_text = "" if window_start <= origin_us else _micros_stamp(window_start)
        specs.append((f"{start_text}%{_micros_stamp(window_end)}", window_start))
    return specs


def _listing_covers(listing: list[tuple[float | None, str]], window_start: int, head_stamps: list[int]) -> bool:
    """Whether a window's listing proves the read began at or before the window's start.

    The read begins where the demuxer's seek landed. A listed packet at or before the window's
    start proves it read from there. A later landing can still be proven: the origin listing
    enumerates every packet from the file's start with no seek, so a landing whose skipped gap
    -- the window's start up to the first listed packet -- holds no origin-listed packet
    skipped nothing. A landing past the origin listing's span, a listing with no readable
    stamp at all (a seek that landed past the window's end and answered empty), or one that
    skipped a packet the origin listing shows proves nothing and leaves the window unproven.
    """
    stamps = [stamp for time, _ in listing if (stamp := _to_micros(time)) is not None]
    if stamps and stamps[0] <= window_start:
        return True
    if not stamps or not head_stamps or stamps[0] > head_stamps[-1]:
        return False
    return not any(window_start <= stamp < stamps[0] for stamp in head_stamps)


def _source_frame_slots(input_path: str, keep: list[tuple[int, int]], fps_num: int, fps_den: int) -> _FrameSlots:
    """Count the frame slots the source fills inside the kept ranges, from its packet times (no decode).

    The read is bounded: the origin -- the first video packet's time, which the render's clock
    starts at -- comes from one small listing of the file's first packets, and one further call
    per window reads the packets inside the kept ranges' ``-read_intervals`` windows, so the
    listing grows with the kept frames and not with the file. A window listing past the
    command byte limit, a non-discard packet without a finite timestamp, or a window whose
    listing cannot prove the seek landed at or before the window's start (a MOV preroll
    rebases a seek to its origin past the window's end and would otherwise answer with an
    empty listing) reports the cut unmeasured (``slots`` ``None``, no collision verdict): an
    exact cut passes and a short one is refused with the unmeasured wording. A source none of
    whose picture packets carries a timestamp -- a raw elementary stream -- refuses outright
    with ``frame_cut_slots_unmeasured``, as the contract documents. Only the first video
    stream is read, the stream the render maps. Slot arithmetic is exact integer microseconds
    after the origin (see ``_slot_of``), so a range's frames fill the same slots whatever the
    file's start offset, and a coarse container clock (Matroska stamps milliseconds) counts
    the slot a frame really sits in. Two packets that land in one slot inside a kept range are
    reported as the collision of the frame indices they claim, and a discard-marked packet (a
    MOV's preroll at negative timestamps) is not picture, is not counted, and needs no time.
    """
    unmeasured = _FrameSlots(None, None)
    try:
        head = _packet_times(input_path, f"%+#{HEAD_PACKETS}")
    except (MCPVideoError, ValueError):
        head = []
    shown = [(time, flags) for time, flags in head if "D" not in flags]
    readable = [time for time, _ in shown if time is not None]
    if not readable:
        raise MCPVideoError(
            "The source's video packet times could not be read, so its frame slots cannot be counted; "
            "a cut by frame index refuses a source it cannot measure",
            error_type="processing_error",
            code="frame_cut_slots_unmeasured",
        )
    if any(time is None for time, _ in shown):
        return unmeasured
    origin_us = _to_micros(readable[0]) or 0
    head_stamps = sorted({stamp for time, _ in head if (stamp := _to_micros(time)) is not None})
    times: list[int] = []
    for spec, window_start in _window_specs(keep, fps_num, fps_den, origin_us):
        try:
            listing = _packet_times(input_path, spec)
        except (MCPVideoError, ValueError):
            return unmeasured
        if any(time is None and "D" not in flags for time, flags in listing):
            return unmeasured
        if not _listing_covers(listing, window_start, head_stamps):
            return unmeasured
        times.extend(
            stamp - origin_us for time, flags in listing if (stamp := _to_micros(time)) is not None and "D" not in flags
        )
    times.sort()
    scaled = [time * 2 * fps_num for time in times]
    slots = 0
    collision: tuple[int, int, int] | None = None
    for start, end in keep:
        first = bisect_left(scaled, (2 * start - 1) * 1_000_000 * fps_den)
        last = bisect_left(scaled, (2 * end - 1) * 1_000_000 * fps_den)
        if last <= first:
            continue
        slots += _slot_of(times[last - 1], fps_num, fps_den) - _slot_of(times[first], fps_num, fps_den) + 1
        if collision is None:
            previous = _slot_of(times[first], fps_num, fps_den)
            for index in range(first + 1, last):
                current = _slot_of(times[index], fps_num, fps_den)
                if current == previous:
                    collision = (start + index - first - 1, start + index - first, current)
                    break
                previous = current
    return _FrameSlots(slots, collision)
