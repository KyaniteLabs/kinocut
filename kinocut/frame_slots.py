"""Packet-slot measurement for frame cuts: a bounded packet read that is complete for what it judges.

Split out of ``engine_edit`` when the fifth audit found the bounded windows blind (findings 1
and 9): ffprobe stops a window's read at the first packet, in decode order, whose presentation
time reaches the window's end, so B-frames presented inside the window but decoded after that
packet were never listed; a seek that lands past the window's end returns an empty listing (a
MOV's preroll rebases its seek targets); side data can follow the flags in a CSV line; and a
file none of whose picture packets carries a timestamp was read as unmeasured where the
contract says it refuses.

The sixth audit (agy neon) found what that left. A second window's seek lands back at the
earlier keyframe when two kept ranges lie inside one group of pictures, so the first window's
packets came back a second time and fabricated a collision. ``pts_time`` prints six decimals:
a 30 fps frame at 1/30 s read as 33,333 microseconds and fell on the wrong side of the 15 fps
slot boundary the render's ``select`` put it on, so the collision went unseen and the cut
dropped a frame. An AVI stamps its packets with ``dts`` only and refused as unreadable. And a
stream-copied trim of a long-GOP recording keeps the frames before its cut point as
discard-marked preroll, more than 512 of them, so the first shown frame was never found.

Closing that audit's last two points found what all of it shared with the fifth: a listing was
trusted by where its first packet presented, and a transport stream's first packet presents
anywhere. An MP4, a MOV or a Matroska seeks to a keyframe; a transport stream seeks by decode
time to the last packet that decodes no later than its target, whatever its picture, so its
listing began one to three frames short of the window and the frames it never listed were the
ones it judges. A cut at half the source's rate of an H.264 or HEVC transport stream passed
every slot that holds two frames, with one dropped in silence, on a file an MP4 refused. A
listing is trusted by what it can prove now: it holds a keyframe that presents no later than the
window's start -- nothing presented after a keyframe decodes before it -- or it was read from
the file's beginning; one that proves neither is read again from twice as far back.

The seventh audits (astra 6.3 and agy neon) read that proof against its two ends and found the
measurement answering for pictures the render does not keep. A keyframe proves where a listing
begins and nothing about where it ends: a reference frame that presents more than two seconds
after it decodes -- sixteen B-frames at 5 fps, a three-second jump in a file's stamps -- held
the window's last slot alone, and the B-frames before it were never listed. The origin was the
first packet listed, and a stream-copied trim opens on a reorder whose first packet presents
after its second, so every slot boundary sat half a frame off the render's. And a packet with
no ``pts`` took its ``dts`` beside packets that have both: a program stream's picture then read
as a second picture at the time of the one before it, and the whole container family refused a
collision it does not have, where 2.5.0 cut it.
"""

from __future__ import annotations

from bisect import bisect_left
from typing import NamedTuple

from .errors import MCPVideoError
from .ffmpeg_helpers import _run_command
from .limits import FFPROBE_TIMEOUT

# How far a window's read runs past the last slot boundary it judges, in microseconds. The
# read stops at the first packet whose presentation time reaches the end; a B-frame presented
# before that point can decode after it, so the tail must exceed the file's whole presentation
# lag behind decode order. The deepest mainstream reorder is x264's sixteen consecutive B
# frames, which lag presentation by seventeen frame periods: 0.57 s at 30 fps and 3.4 s at
# 5 fps. Ten seconds covers that down to 2 fps, and a jump of several seconds in a file's
# stamps; two seconds did not, and are proven too short on a 5 fps -bf 16 file and on a file
# with a three-second jump before a reference picture, on every pinned FFmpeg. The cost is
# only metadata lines: the listing names times, positions and flags, so it grows with packet
# count, never with packet size, and ten seconds is 600 lines at 60 fps.
WINDOW_TAIL_MICROS = 10_000_000

# How far a window's read is moved back when its listing shows no keyframe at or before the
# window's start, and how often: each read that still shows none is followed by one from twice
# as far back, as far as the file's start. A transport stream lands mid-group of pictures, and a
# group of pictures is seconds long at most in any recording FFmpeg writes, so the doubling
# reaches its keyframe in a few short reads where reading from the file's start each time would
# grow with the file.
WINDOW_PULLBACK_MICROS = 1_000_000

# Packets of the origin listing, read from the file's start with no seek; and how many a second
# read takes when every one of them is discard-marked. A stream-copied trim of a long-GOP
# recording keeps the frames before its cut point as discard-marked preroll (540 in the file
# that showed this), and the origin is the first packet that is not one of them.
HEAD_PACKETS = 512
HEAD_PACKETS_PAST_PREROLL = 8192

# The largest whole number a double carries exactly. The render's ``select`` counts slots in
# integers too, but inside FFmpeg's expression evaluator, which computes in doubles.
_EXACT_DOUBLE = 2**53


class _FrameSlots(NamedTuple):
    """What the source's packet times say about a cut's frame slots (no decode).

    ``slots`` is how many slots of the cut's rate the kept ranges' time spans fill, holes
    included: the render repeats a frame into a slot a variable-rate source holds none in, so
    the span predicts the output count. ``collision`` names the first slot the source holds two
    frames in and when each of the two presents, in whole microseconds after the origin: a cut
    by frame index cannot keep both, and the slot and the times are what the source's own clock
    says -- its frame numbers are not known here, only the cut's slots are.
    A source whose packet times cannot be read at all raises instead of reporting either; one
    that cannot be measured (a non-discard packet with no time, a kept listing past the
    command byte limit) reports neither, with ``slots`` ``None``.
    """

    slots: int | None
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


def _slots_count_in_doubles(ticks: int, fps_num: int, fps_den: int, time_base: tuple[int, int]) -> bool:
    """Whether ``select`` can count the slot of a frame as late as ``ticks`` without rounding.

    Its expression multiplies the tick count by the rate and the clock before it divides; past
    a double's exact range that product rounds, and a boundary frame lands where this module's
    whole numbers say it does not.
    """
    num, den = time_base
    return 2 * ticks * fps_num * num + fps_den * den < _EXACT_DOUBLE


def _video_time_base(input_path: str) -> tuple[int, int] | None:
    """The first video stream's time base, the unit its packet stamps are counted in; ``None`` when unreadable.

    ffprobe 6 and 7 print an MPEG-TS stream's row twice, the second time with an empty field
    after it (``1/90000,``); the time base is whichever comma-separated field on the first
    line that reads as a fraction.
    """
    cmd = [
        "ffprobe",
        "-v",
        "quiet",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=time_base",
        "-of",
        "csv=p=0",
        input_path,
    ]
    try:
        first_line = (_run_command(cmd, timeout=FFPROBE_TIMEOUT).stdout or "").splitlines()[0]
        for field in first_line.split(","):
            num, slash, den = field.strip().partition("/")
            if slash and num.strip().isdigit() and den.strip().isdigit() and int(num) > 0 and int(den) > 0:
                return int(num), int(den)
    except (MCPVideoError, IndexError):
        return None
    return None


def _stamp(text: str) -> int | None:
    """Integer ticks for a listed ``pts`` or ``dts``; ``None`` for ffprobe's "N/A"."""
    try:
        return int(text)
    except ValueError:
        return None


def _shown(flags: str) -> bool:
    """Whether a listed packet is picture the render shows: not discard-marked."""
    return "D" not in flags


def _packet_times(input_path: str, read_intervals: str) -> list[tuple[int | None, str]]:
    """The video stream's packet stamps and flags inside ``read_intervals``, one ffprobe call.

    Each record is the packet's stamp in the stream's time base and its flags. The listing
    names ``pts``, ``dts``, ``pos`` and ``flags`` in CSV, so it grows with the packets read and
    not with the file. ffprobe prints the fields in its own order -- ``pts``, ``dts``, ``pos``,
    ``flags`` -- and side data follows the flags (an MPEG-TS picture packet carries ``MPEGTS
    Stream ID`` and its value), so the flags are read from the fourth field, never from the
    last, whatever follows them. The stamp is the ``pts`` of a listing where any packet has
    one, and a packet with none yields ``None``: a missing time is a verdict. Only a listing
    where no packet carries a ``pts`` is read by ``dts`` -- an AVI stamps every packet with
    ``dts`` and nothing else, and the render's clock is that stamp there. A program stream
    stamps most packets with both and leaves a few without a ``pts``; read by ``dts`` beside
    the others, such a picture took the presentation time of the one before it and every such
    file refused a collision it does not have. A line with fewer than the four requested
    fields is not a listing this reader can trust and raises; callers report that as unmeasured.
    """
    cmd = [
        "ffprobe",
        "-v",
        "quiet",
        "-select_streams",
        "v:0",
        "-show_packets",
        "-show_entries",
        "packet=pts,dts,flags,pos",
        "-read_intervals",
        read_intervals,
        "-of",
        "csv=p=0",
        input_path,
    ]
    rows = [line.split(",") for line in (_run_command(cmd, timeout=FFPROBE_TIMEOUT).stdout or "").splitlines() if line]
    if any(len(fields) < 4 for fields in rows):
        raise ValueError("packet listing is missing a requested field")
    stamps = [_stamp(fields[0]) for fields in rows]
    if all(stamp is None for stamp in stamps):  # no packet presents: the decode clock is this stream's own
        stamps = [_stamp(fields[1]) for fields in rows]
    return [(stamp, fields[3]) for stamp, fields in zip(stamps, rows, strict=True)]


def _head_listing(input_path: str) -> list[tuple[int | None, str]]:
    """The file's first packets, read from its start with no seek, as far as the first shown frame.

    Every listing is bounded. A first read of ``HEAD_PACKETS`` that holds nothing but
    discard-marked packets is followed by one of ``HEAD_PACKETS_PAST_PREROLL``: a stream-copied
    trim of a long-GOP recording keeps the frames before its cut point as preroll, and the
    first shown frame sits behind them. A read that fails answers an empty listing.
    """
    try:
        head = _packet_times(input_path, f"%+#{HEAD_PACKETS}")
        if head and not any(_shown(flags) for _, flags in head):
            return _packet_times(input_path, f"%+#{HEAD_PACKETS_PAST_PREROLL}")
        return head
    except (MCPVideoError, ValueError):
        return []


def _unmeasurable() -> MCPVideoError:
    """The typed refusal for a source whose clock cannot be read at all."""
    return MCPVideoError(
        "The source's video packet times could not be read, so its frame slots cannot be counted; "
        "a cut by frame index refuses a source it cannot measure",
        error_type="processing_error",
        code="frame_cut_slots_unmeasured",
    )


class _Window(NamedTuple):
    """One read window: where its read begins and ends, and the span it judges.

    ``start`` and ``end`` are the read's bounds in microseconds times the clock's denominator;
    a read of the window may begin further back than ``start`` (``_source_frame_slots``) and
    always ends at ``end``. ``low`` and ``high`` bound the judged half-open span in the exact
    units ``_count_slots`` compares in: a stamp's distance from the origin in ticks, times two,
    times the cut's rate and a microsecond. The two are never mixed; the read's bounds only
    choose what to read, the judged bounds decide.
    """

    spec: str
    start: int
    low: int
    high: int
    end: int


def _window_specs(
    keep: list[tuple[int, int]], fps_num: int, fps_den: int, origin: int, time_base: tuple[int, int]
) -> list[_Window]:
    """The kept ranges' read windows, extended past their ends and merged where they touch.

    A window runs from half a frame before its first range's first frame -- clamped to the
    origin, and written without a start when that clamps to the origin itself, so the read
    starts at the file's beginning: a seek at the origin is exactly what a MOV's preroll
    rebase lands past the window's end, and an empty listing reports nothing -- to half a frame
    past its last range's end plus ``WINDOW_TAIL_MICROS``, so a B-frame presented inside the
    window but decoded after the first packet at or past its end is still listed. The judged
    half-open ``[low, high)`` span drops everything the tail added, and everything a seek that
    landed further back handed back from before the window: two kept ranges inside one group
    of pictures make the second window's seek land at the first keyframe, which lists the first
    window's packets again. Ranges whose extended windows would overlap are read as one window:
    a touching range pair listed as two intervals shares its boundary packet, and the second
    interval's seek could land anywhere.
    """
    num, den = time_base
    scale = num * 1_000_000
    half_frame = 500_000 * fps_den * den // fps_num  # where to read from: a whole number of scaled microseconds
    judged = fps_den * den * 1_000_000  # what to count: exact, a half frame before frame 0 is this far out
    tail = WINDOW_TAIL_MICROS * den
    windows: list[list[int]] = []  # per window: the judged low, the judged high, the read's begin, the read's end
    for start, end in keep:
        read_begin = max(origin * scale + (2 * start - 1) * half_frame, origin * scale)
        read_end = origin * scale + (2 * end - 1) * half_frame + tail
        if windows and read_begin <= windows[-1][3]:
            windows[-1][1], windows[-1][3] = (2 * end - 1) * judged, read_end
        else:
            windows.append([(2 * start - 1) * judged, (2 * end - 1) * judged, read_begin, read_end])
    return [
        _Window(_interval(begin, read_end, origin * scale, den), begin, low, high, read_end)
        for low, high, begin, read_end in windows
    ]


def _interval(window_start: int, window_end: int, origin: int, den: int) -> str:
    """One ``-read_intervals`` specification for a window; a window that begins at the origin names no start."""
    start_text = "" if window_start <= origin else _seconds_text(window_start, den)
    return f"{start_text}%{_seconds_text(window_end, den)}"


def _seconds_text(scaled_micros: int, den: int) -> str:
    """Exact seconds text for a time in microseconds times ``den``, sign included, never an exponent."""
    micros = scaled_micros // den
    sign, value = ("-", -micros) if micros < 0 else ("", micros)
    return f"{sign}{value // 1_000_000}.{value % 1_000_000:06d}"


def _holds_keyframe_before(listing: list[tuple[int | None, str]], window_start: int, scale: int) -> bool:
    """Whether a window's listing proves it left out nothing the window judges.

    The read begins where the demuxer's seek landed and goes on in decode order. A keyframe
    in the listing that presents no later than the window's start proves the rest is there:
    a picture presented after a keyframe decodes after it, so every frame inside the window
    came after that keyframe and was listed. The first packet's own time proves nothing: a
    transport stream's seek lands by decode time, one to three frames before the window's
    first, on a frame that presents inside it or just before it, and the frames decoded ahead
    of that landing -- which present as much as a reorder later -- are the ones left out.
    """
    return any(stamp is not None and "K" in flags and stamp * scale <= window_start for stamp, flags in listing)


def _micros_after(ticks: int, num: int, den: int) -> int:
    """Whole microseconds after the origin, to the nearest: what a collision's two times are reported in."""
    return (2 * ticks * num * 1_000_000 + den) // (2 * den)


def _count_slots(
    times: list[int], keep: list[tuple[int, int]], fps_num: int, fps_den: int, time_base: tuple[int, int]
) -> _FrameSlots:
    """The slots the kept ranges' spans fill, and the first pair of frames that share one, from sorted times."""
    num, den = time_base
    scaled = [time * 2 * fps_num * num for time in times]
    slots = 0
    collision: tuple[int, int, int] | None = None
    for start, end in keep:
        first = bisect_left(scaled, (2 * start - 1) * fps_den * den)
        last = bisect_left(scaled, (2 * end - 1) * fps_den * den)
        if last <= first:
            continue
        slots += (
            _slot_of(times[last - 1], fps_num, fps_den, time_base)
            - _slot_of(times[first], fps_num, fps_den, time_base)
            + 1
        )
        if collision is None:
            previous = _slot_of(times[first], fps_num, fps_den, time_base)
            for index in range(first + 1, last):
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
    return _FrameSlots(slots, collision)


def _window_listing(
    input_path: str, window: _Window, origin: int, time_base: tuple[int, int]
) -> list[tuple[int | None, str]]:
    """One window's listing, read from wherever proves it whole; a read that fails raises for the caller.

    The first read seeks to the window's start. A listing that holds no keyframe presenting at
    or before it (``_holds_keyframe_before``) is not trusted: the read is made again from
    ``WINDOW_PULLBACK_MICROS`` earlier, and from twice as far back again while that still holds
    none, until it begins at the file's start, where nothing can have been left out. A seek
    that landed past the window's end (a MOV's preroll rebases its targets) answers an empty
    listing, which holds no keyframe either, and is read again the same way. ``origin`` is the
    origin's stamp in microseconds times the clock's denominator, the unit the bounds speak.
    """
    num, den = time_base
    begin, pullback = window.start, WINDOW_PULLBACK_MICROS * den
    while True:
        listing = _packet_times(input_path, _interval(begin, window.end, origin, den))
        if begin <= origin or _holds_keyframe_before(listing, window.start, num * 1_000_000):
            return listing
        begin, pullback = max(origin, begin - pullback), pullback * 2


def _source_frame_slots(
    input_path: str,
    keep: list[tuple[int, int]],
    fps_num: int,
    fps_den: int,
    time_base: tuple[int, int] | None = None,
) -> _FrameSlots:
    """Count the frame slots the source fills inside the kept ranges, from its packet times (no decode).

    The read is bounded: the origin -- the first picture the render shows, the earliest time a
    shown packet presents, which in a stream-copied trim that opens on a reorder is not its
    first packet -- comes from one small listing of the file's first packets, and one further
    call per window reads the packets inside the kept ranges' ``-read_intervals`` windows, so
    the listing grows with the kept frames and not with the file. A window is read from wherever
    proves its listing whole (``_window_listing``): a transport stream's seek lands mid-group
    of pictures, and the listing it answered was judged on the frames it happened to leave in.
    A window listing that cannot be read (past the command byte limit, or a read FFprobe fails)
    or a shown packet with no stamp reports the cut unmeasured (``slots`` ``None``, no
    collision verdict): an exact cut passes and a short one is refused with the unmeasured
    wording. A source none of whose shown packets carries a stamp -- a raw elementary stream --
    refuses outright with ``frame_cut_slots_unmeasured``, as the contract documents, and so
    does one whose time base cannot be read. Only the first video stream is read, the stream
    the render maps. Stamps are whole stream ticks: a frame lands in the same slot whatever the
    file's start offset, a coarse container clock (Matroska stamps milliseconds) counts the
    slot a frame really sits in, and a 30 fps frame on a 15 fps boundary lands where the
    render's ``select`` puts it. A packet two windows both list, as happens when two kept
    ranges lie inside one group of pictures and the second seek lands back at the first
    keyframe, is counted once. Two packets that land in one slot inside a kept range are
    reported as the collision of the slot and the two times, and a discard-marked packet (a
    MOV's preroll at negative timestamps) is not picture, is not counted, and needs no time.
    """
    unmeasured = _FrameSlots(None, None)
    time_base = time_base or _video_time_base(input_path)
    if time_base is None:
        raise _unmeasurable()
    head = _head_listing(input_path)
    shown = [(stamp, flags) for stamp, flags in head if _shown(flags)]
    if not shown or all(stamp is None for stamp, _ in shown):
        raise _unmeasurable()
    if any(stamp is None for stamp, _ in shown):
        return unmeasured
    num, _ = time_base
    scale = num * 1_000_000
    origin = min(stamp for stamp, _ in shown)  # the first picture the render shows, not the first packet it reads
    times: list[int] = []
    for window in _window_specs(keep, fps_num, fps_den, origin, time_base):
        try:
            listing = _window_listing(input_path, window, origin * scale, time_base)
        except (MCPVideoError, ValueError):
            return unmeasured
        if any(stamp is None for stamp, flags in listing if _shown(flags)):
            return unmeasured
        # only what the window judges: a read from further back hands back earlier windows' packets
        times.extend(
            stamp - origin
            for stamp, flags in listing
            if stamp is not None
            and _shown(flags)
            and window.low <= (stamp - origin) * scale * 2 * fps_num < window.high
        )
    times.sort()
    return _count_slots(times, keep, fps_num, fps_den, time_base)
