"""Bounded packet-slot measurement for frame cuts.

Reads the first video stream in whole stream ticks without loading whole recordings:
- A listing is trusted only when it starts at file origin or contains a keyframe presenting at or
  before the window start (doubling pullback when mid-GOP, e.g. MPEG-TS decode-time seeks).
- Reads are bounded by packet count and must either reach EOF or include ``WINDOW_TAIL_PICTURES``
  shown pictures past the window end (covering any decoder reorder buffer); oversized windows
  split while carrying the parent's listing, pulled-back seek, and EOF state.
- Files without any ``pts`` (e.g. AVI) use ``dts`` as decode clock and shift decoded windows onto
  the decode clock origin via ``_decoded_clock_origin`` (cached per source).
- Streams with unstamped pictures beside stamped ones (e.g. MPEG-PS) decode the proven window via
  JSON frame listings (immune to Display Matrix side data); flushed frames without timestamps take
  the render's duration-extended time via ``_render_times``.
- Head listings grow up to ``WINDOW_PACKETS`` past discard-marked preroll; heads opening unstamped
  or before their first keyframe (open-GOP trims) use ``_decoded_origin`` and ignore dropped
  packets presenting before it.
- Unmeasurable sources refuse with ``frame_cut_slots_unmeasured``; missing ``ffprobe`` and process
  ownership/cleanup errors always propagate. Slot math lives in ``frame_count``.
"""

from __future__ import annotations

import json
from typing import NamedTuple

from .errors import FFprobeNotFoundError, MCPVideoError
from .frame_count import _FrameSlots, _count_slots, _render_times, _slot_of, _spans
from .ffmpeg_helpers import _run_command
from .limits import FFPROBE_EXACT_TIMEOUT, FFPROBE_TIMEOUT


def _reraise_if_fatal(exc: BaseException) -> None:
    """Never swallow a missing ffprobe binary or a process-ownership/cleanup failure."""
    if isinstance(exc, FFprobeNotFoundError) or (
        isinstance(exc, MCPVideoError) and exc.code in {"process_ownership_unavailable", "process_cleanup_failed"}
    ):
        raise exc


# Shown pictures a window's listing must hold past the window's end before it stands for the
# window. ffprobe lists packets in decode order and a picture presenting inside the window can
# decode after one that presents past it, so a listing is complete only once no later-decoded
# picture can present inside the window any more. A decoder outputs pictures in presentation
# order and holds the ones awaiting output in its picture buffer, which holds at most sixteen
# pictures in H.264 and HEVC and fewer in every other codec FFmpeg writes; once thirty-two
# pictures presenting past the window's end have been decoded, a picture decoded later would
# have to be output before all of them and could not have been held. The old fixed tail was a
# guess at the file's reorder: ten seconds is outrun by sixteen B-frames at 1 fps.
WINDOW_TAIL_PICTURES = 32

# Packets of one bounded read: the first try for a window, and the most a read asks for before
# the window is split in two. The listing names times, a position and flags, so a line is thirty
# to eighty bytes; a transport stream's lines carry side data and run longer, so the largest
# listing is under half the command's output limit.
WINDOW_PACKETS_FIRST = 8192
WINDOW_PACKETS = 131072

# The most packets of one read that is decoded. A window with pictures that carry no
# presentation time is measured by decoding them, which costs a pass of the decoder where
# listing packets costs none, so such a window is split sooner: a keep of any length is still
# measured, in windows of this many pictures.
WINDOW_DECODED_PACKETS = 16384

# Two kept ranges are read as one window while they lie this close together: the second one's
# seek lands back at the first one's keyframe anyway, and one listing answers for both.
WINDOW_MERGE_MICROS = 10_000_000

# How far a window's read is moved back when its listing shows no keyframe at or before the
# window's start, and how often: each read that still shows none is followed by one from twice
# as far back, as far as the file's start. A transport stream lands mid-group of pictures, and a
# group of pictures is seconds long at most in any recording FFmpeg writes, so the doubling
# reaches its keyframe in a few short reads where reading from the file's start each time would
# grow with the file.
WINDOW_PULLBACK_MICROS = 1_000_000

# Packets of the origin listing, read from the file's start with no seek: the first read, and
# the second one a head cut by its bound with fewer than thirty-two shown pictures gets before
# the read grows eightfold. A stream-copied trim of a long-GOP recording keeps the frames before
# its cut point as discard-marked preroll (540 in the file that showed this), and the earliest
# picture the render shows can sit behind them, inside a reorder.
HEAD_PACKETS = 512
HEAD_PACKETS_PAST_PREROLL = 8192

# The largest whole number a double carries exactly. The render's ``select`` counts slots in
# integers too, but inside FFmpeg's expression evaluator, which computes in doubles.
_EXACT_DOUBLE = 2**53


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
    except (MCPVideoError, IndexError) as exc:
        _reraise_if_fatal(exc)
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


def _packet_times(input_path: str, read_intervals: str, decode_clock: bool = False) -> list[tuple[int | None, str]]:
    """The video stream's packet stamps and flags inside ``read_intervals``, one ffprobe call.

    Each record is the packet's stamp in the stream's time base and its flags. The listing
    names ``pts``, ``dts``, ``pos`` and ``flags`` in CSV, so it grows with the packets read and
    not with the file. ffprobe prints the fields in its own order -- ``pts``, ``dts``, ``pos``,
    ``flags`` -- and side data follows the flags (an MPEG-TS picture packet carries ``MPEGTS
    Stream ID`` and its value), so the flags are read from the fourth field, never from the
    last, whatever follows them. The stamp is the ``pts`` of a listing where any packet has
    one, and a packet with none yields ``None``: a missing time is a verdict. Only a file none
    of whose packets carries a ``pts`` is read by ``dts`` -- an AVI stamps every packet with
    ``dts`` and nothing else, and the render's clock is that stamp there -- and that is decided
    once for the file by ``_head_listing``, never per listing: a program stream stamps most
    packets with both and leaves a few without a ``pts``, and read by ``dts`` beside the
    others such a picture took the presentation time of the one before it. A line with fewer
    than the four requested fields is not a listing this reader can trust and raises; callers
    report that as unmeasured.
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
    stamps = [_stamp(fields[1 if decode_clock else 0]) for fields in rows]
    return [(stamp, fields[3]) for stamp, fields in zip(stamps, rows, strict=True)]


def _head_listing(input_path: str) -> tuple[list[tuple[int | None, str]], bool]:
    """The file's first packets, read from its start with no seek, as far as the first shown frame.

    Every listing is bounded. A first read of ``HEAD_PACKETS`` that is cut by its bound and holds
    fewer than ``WINDOW_TAIL_PICTURES`` shown pictures is read again, because the earliest time a
    shown packet presents is not known yet: a stream-copied trim of a long-GOP recording keeps
    the frames before its cut point as preroll, and the first shown frame sits behind them,
    inside a reorder whose earlier-presenting pictures come later in the file. The read grows to
    ``HEAD_PACKETS_PAST_PREROLL`` and then eightfold until the file ends inside it, which holds
    the source's last pictures, or it holds that many shown pictures, which is past any reorder.
    No read asks for more than ``WINDOW_PACKETS``; a head of that many packets with fewer shown
    pictures answers an empty listing: the source is refused as unmeasured rather than measured
    from an origin behind its first picture. The second value says whether the file is read by
    its decode clock: no packet in the listing carries a ``pts``, and the read is made again for
    decode times. Preroll that carries no time of any kind does not decide that for the pictures
    behind it: only a shown picture without a clock does. A read that fails answers an empty
    listing.
    """
    try:
        count = HEAD_PACKETS
        while True:
            head = _packet_times(input_path, f"%+#{count}")
            decode_clock = bool(head) and all(stamp is None for stamp, _ in head)
            if decode_clock:
                by_clock = _packet_times(input_path, f"%+#{len(head)}", decode_clock=True)
                if by_clock and any(stamp is not None for stamp, _ in by_clock):
                    head = by_clock
                elif not any(_shown(flags) for _, flags in head):
                    decode_clock = False  # preroll with no clock of any kind: the pictures behind it may have one
                else:
                    return by_clock, True  # shown pictures with no time to read: the caller refuses the source
            shown = sum(1 for stamp, flags in head if stamp is not None and _shown(flags))
            if len(head) < count or shown >= WINDOW_TAIL_PICTURES:
                return head, decode_clock
            if count >= WINDOW_PACKETS:
                return [], False  # the largest read holds fewer shown pictures than a reorder is long
            count = min(WINDOW_PACKETS, HEAD_PACKETS_PAST_PREROLL if count == HEAD_PACKETS else count * 8)
    except (MCPVideoError, ValueError) as exc:
        _reraise_if_fatal(exc)
        return [], False


def _unmeasurable() -> MCPVideoError:
    """The typed refusal for a source whose clock cannot be read at all."""
    return MCPVideoError(
        "The source's video packet times could not be read, so its frame slots cannot be counted; "
        "a cut by frame index refuses a source it cannot measure",
        error_type="processing_error",
        code="frame_cut_slots_unmeasured",
    )


def _unreadable_window() -> MCPVideoError:
    """The typed refusal for a kept slot whose packets cannot be read whole within the bounded read."""
    return MCPVideoError(
        "The source's kept packets could not be read whole, so its frame slots cannot be counted; "
        "a cut by frame index refuses a source it cannot measure",
        error_type="processing_error",
        code="frame_cut_slots_unmeasured",
    )


_Reading = tuple[list[tuple[int | None, str]], int, bool]


class _WindowTooLong(Exception):
    """A window's listing, read to its packet bound, still proves nothing about the window's end.

    It carries that listing, the seek it was read from and whether the file ended inside it: a
    window split in two begins its left half on that same seek, pulled back or not, so the
    listing already read there stands for the whole of the half's first read and a read that
    decodes starts where the parent's would have.
    """

    def __init__(self, listing: list[tuple[int | None, str]], seek: int, ended: bool):
        super().__init__()
        self.listing = listing
        self.seek = seek
        self.ended = ended


class _Window(NamedTuple):
    """One read window: where its read seeks and the span it judges.

    ``begin`` is the seek target in microseconds times the clock's denominator -- half a frame
    before the window's first slot, clamped to the origin, so a window there is read from the
    file's beginning. ``low`` and ``high`` bound the judged half-open span in the exact units
    ``_count_slots`` compares in: a stamp's distance from the origin in ticks, times two, times
    the cut's rate and a microsecond. ``first`` and ``last`` are the slots the span covers,
    what a window is split by.
    """

    begin: int
    low: int
    high: int
    first: int
    last: int


def _window(first: int, last: int, origin: int, fps_num: int, fps_den: int, time_base: tuple[int, int]) -> _Window:
    """The window of slots ``first..last-1`` of a cut at ``fps_num/fps_den`` over the origin ``origin``."""
    num, den = time_base
    half_frame = 500_000 * fps_den * den // fps_num  # where to read from: a whole number of scaled microseconds
    judged = fps_den * den * 1_000_000  # what to count: exact, a half frame before frame 0 is this far out
    begin = max(origin * num * 1_000_000 + (2 * first - 1) * half_frame, origin * num * 1_000_000)
    return _Window(begin, (2 * first - 1) * judged, (2 * last - 1) * judged, first, last)


def _window_specs(
    keep: list[tuple[int, int]], fps_num: int, fps_den: int, origin: int, time_base: tuple[int, int]
) -> list[_Window]:
    """The kept ranges' read windows, merged where they lie close together.

    A window runs from half a frame before its first range's first frame -- clamped to the
    origin, so the read starts at the file's beginning: a seek at the origin is exactly what a
    MOV's preroll rebase lands past the window's end, and an empty listing reports nothing -- to
    half a frame past its last range's end. Ranges less than ``WINDOW_MERGE_MICROS`` apart are
    read as one window that spans the gap between them: a touching range pair's second seek
    lands wherever, and two ranges inside one group of pictures are both answered by the read
    of either. The gap's packets are judged by no range (``_count_slots`` bounds by the keep)
    and are counted nowhere.
    """
    num, den = time_base
    scale, merge = num * 1_000_000, WINDOW_MERGE_MICROS * den
    half_frame = 500_000 * fps_den * den // fps_num
    runs: list[list[int]] = []  # per run: its first slot, its last slot, and where its last range ends
    for first, last in keep:
        begin = max(origin * scale + (2 * first - 1) * half_frame, origin * scale)
        if runs and begin <= runs[-1][2] + merge:
            runs[-1][1] = last
        else:
            runs.append([first, last, 0])
        runs[-1][2] = origin * scale + (2 * last - 1) * half_frame
    return [_window(first, last, origin, fps_num, fps_den, time_base) for first, last, _ in runs]


def _interval(seek: int, count: int, origin: int, den: int) -> str:
    """One ``-read_intervals`` specification: ``count`` packets from the seek, or from the file's start."""
    start_text = "" if seek <= origin else _seconds_text(seek, den)
    return f"{start_text}%+#{count}"


def _seconds_text(scaled_micros: int, den: int) -> str:
    """Exact seconds text for a time in microseconds times ``den``, sign included, never an exponent."""
    micros = scaled_micros // den
    sign, value = ("-", -micros) if micros < 0 else ("", micros)
    return f"{sign}{value // 1_000_000}.{value % 1_000_000:06d}"


def _keyframe_at_or_before(listing: list[tuple[int | None, str]], window_start: int, scale: int) -> int | None:
    """Where a window's listing proves it left out nothing the window judges, or ``None``.

    The read begins where the demuxer's seek landed and goes on in decode order. A keyframe
    in the listing that presents no later than the window's start proves the rest is there:
    a picture presented after a keyframe decodes after it, so every frame inside the window
    came after that keyframe and was listed. The first packet's own time proves nothing: a
    transport stream's seek lands by decode time, one to three frames before the window's
    first, on a frame that presents inside it or just before it, and the frames decoded ahead
    of that landing -- which present as much as a reorder later -- are the ones left out.
    """
    return next(
        (
            index
            for index, (stamp, flags) in enumerate(listing)
            if stamp is not None and "K" in flags and stamp * scale <= window_start
        ),
        None,
    )


def _window_listing(
    input_path: str,
    window: _Window,
    origin: int,
    fps_num: int,
    time_base: tuple[int, int],
    decode_clock: bool,
    known: _Reading | None = None,
    origin_cache: dict[str, int] | None = None,
) -> tuple[list[tuple[int | None, str]], bool]:
    """One window's listing and whether the file ended inside its read: read by packet count from wherever proves its beginning.

    The first read seeks to the window's start for ``WINDOW_PACKETS_FIRST`` packets, or takes
    ``known``, a listing read from that same seek -- the listing a split window's parent read,
    with the seek it was read from, pulled back or not, and whether the file ended inside it. A
    listing that holds
    no keyframe presenting at or before it (``_keyframe_at_or_before``) is not trusted: the
    read is made again from ``WINDOW_PULLBACK_MICROS`` earlier, and from twice as far back
    again while that still holds none, until it begins at the file's start, where nothing can
    have been left out. A seek that landed past the window's end (a MOV's preroll rebases its
    targets) answers an empty listing, which holds no keyframe either, and is read again the
    same way. The listing stands for the window when the file ended inside the read (fewer
    packets came than were asked for) or when it holds ``WINDOW_TAIL_PICTURES`` shown pictures
    presenting past the window's end. Otherwise the window holds more packets than the read
    covered, the read is made again for eight times as many, and at ``WINDOW_PACKETS`` the
    window is ``_WindowTooLong`` for the caller to split; no read asks for more. A listing that
    stands and holds a picture with no time from its proving keyframe on is answered by
    ``_decoded_window`` instead. On a file read by its decode clock that answer is moved onto the
    clock's origin first (``_decoded_clock_origin``): the decoder hands pictures over on their
    presentation times, which begin where the render's clock does, a reorder after the decode
    clock does. ``origin`` is the origin's stamp in raw stream ticks; ``origin_scaled`` converts
    it to microseconds times the clock's denominator, the unit seek bounds speak. The second value
    says whether the file ended inside the read:
    then the listing holds the source's last picture; otherwise the source goes on past the
    window.
    """
    num, den = time_base
    scale = num * 1_000_000
    origin_scaled = origin * scale
    rows, known_seek, ended = known if known is not None else (None, window.begin, False)
    seek = known_seek
    pullback = WINDOW_PULLBACK_MICROS * den
    count = _first_count(window)
    while True:
        # the parent's listing stands whole: cut to this window's first count it could lose the keyframe
        held = rows if rows is not None and seek == known_seek and (ended or len(rows) >= count) else None
        try:
            listing: list[tuple[int | None, str]] = (
                held
                if held is not None
                else _packet_times(input_path, _interval(seek, count, origin_scaled, den), decode_clock)
            )
        except (MCPVideoError, ValueError) as exc:
            _reraise_if_fatal(exc)
            raise _unmeasurable() from None
        proof = 0 if seek <= origin_scaled else _keyframe_at_or_before(listing, window.begin, scale)
        if proof is None:
            seek, pullback, ended = max(origin_scaled, seek - pullback), pullback * 2, False
            continue
        ended = len(listing) < count or (held is not None and ended)  # the file ended inside the read
        if not ended and _pictures_past(listing, window, origin, scale, fps_num) < WINDOW_TAIL_PICTURES:
            if count >= WINDOW_PACKETS:
                raise _WindowTooLong(listing, seek, False)
            count = min(WINDOW_PACKETS, count * 8)
            continue
        if not _unstamped_in(listing[proof:]):
            return listing, ended
        decoded, ended = _decoded_window(input_path, listing, seek, ended, window, origin, fps_num, time_base)
        if not decode_clock:
            return decoded, ended
        if origin_cache is not None and input_path in origin_cache:
            clock_origin = origin_cache[input_path]
        else:
            clock_origin = _decoded_clock_origin(input_path)
            if origin_cache is not None:
                origin_cache[input_path] = clock_origin
        shift = clock_origin - origin  # the decode clock's origin is the first packet's time
        return [(stamp - shift if stamp is not None else None, flags) for stamp, flags in decoded], ended


def _first_count(window: _Window) -> int:
    """Packets of a window's first read: four for every slot it judges, the tail, and never fewer than the least."""
    return min(WINDOW_PACKETS, max(WINDOW_PACKETS_FIRST, 4 * (window.last - window.first) + WINDOW_TAIL_PICTURES))


def _unstamped_in(rows: list[tuple[int | None, str]]) -> bool:
    """Whether a shown row of the listing carries no time."""
    return any(stamp is None for stamp, flags in rows if _shown(flags))


def _opens_unstamped(rows: list[tuple[int | None, str]]) -> bool:
    """Whether the listing's opening shows a picture that carries no time beside pictures that do.

    An AVI written with B-pictures stamps its reference pictures with ``dts`` only: the first
    packet that carries a ``pts`` is a B-picture's, one or more pictures after the first one the
    decoder outputs. Only the opening is read: a picture with no time deeper in the stream, after
    the keyframe it opens on, presents after that keyframe and is not the first one shown, and a
    window that holds it is measured by decoding it as before.
    """
    for stamp, flags in rows:
        if not _shown(flags):
            continue
        if stamp is None:
            return True
        if "K" in flags:
            return False
    return False


def _opens_before_its_keyframe(rows: list[tuple[int | None, str]]) -> bool:
    """Whether a listing opens on pictures that present before the keyframe that proves them.

    A picture decoded after a keyframe presents after it, unless the group of pictures is
    open. A stream-copied trim of an open-GOP MPEG-2 stream then opens on B-pictures that
    present before its first keyframe and reference pictures the cut left out: the decoder
    drops them and the render's clock starts at the keyframe, while the listing counts them
    as pictures. A picture listed ahead of any keyframe at all cannot decode either. A
    discard-marked preroll is another thing: the decoder keeps it for reference and shows
    none of it, so a picture that presents before the keyframe behind it does decode, and a
    listing that holds one is trusted. Only the opening is read: deeper in a stream, a
    picture presenting before its group's keyframe references the group before it.
    """
    key: int | None = None
    key_seen = False
    for stamp, flags in rows:
        if "D" in flags:
            return False
        if "K" in flags:
            key_seen = True
            if stamp is not None and key is None:
                key = stamp
            continue
        if stamp is not None and (not key_seen or (key is not None and stamp < key)):
            return True
    return False


def _frame_stamps(input_path: str, read_intervals: str) -> list[tuple[int | None, int]]:
    """Every picture the decoder outputs inside ``read_intervals``: its presentation time and its duration, in output order.

    One ffprobe call that decodes: the same decoder, fed the same packets, that hands the
    render its frames. Frames are read as JSON so side data (for example a Display Matrix on a
    rotated MP4) cannot shift or split fields the way CSV rows can. A picture the decoder still
    holds when the read ends comes out at the flush with no time (``None``), its duration intact.
    Malformed JSON or a missing frames array raises; callers report that as unmeasured.
    """
    cmd = [
        "ffprobe",
        "-v",
        "quiet",
        "-select_streams",
        "v:0",
        "-read_intervals",
        read_intervals,
        "-show_frames",
        "-show_entries",
        "frame=best_effort_timestamp,duration",
        "-of",
        "json",
        input_path,
    ]
    payload = json.loads(_run_command(cmd, timeout=FFPROBE_EXACT_TIMEOUT).stdout or "{}")
    frames = payload.get("frames") if isinstance(payload, dict) else None
    if not isinstance(frames, list):
        raise ValueError("frame listing is missing frames array")
    parsed: list[tuple[int | None, int]] = []
    for frame in frames:
        if not isinstance(frame, dict):
            raise ValueError("frame listing entry is not an object")
        raw_ts = frame.get("best_effort_timestamp")
        raw_dur = frame.get("duration")
        stamp = _stamp(str(raw_ts)) if raw_ts is not None else None
        duration = (_stamp(str(raw_dur)) or 0) if raw_dur is not None else 0
        parsed.append((stamp, duration))
    return parsed


def _decoded_window(
    input_path: str,
    packets: list[tuple[int | None, str]],
    seek: int,
    ended: bool,
    window: _Window,
    origin: int,
    fps_num: int,
    time_base: tuple[int, int],
) -> tuple[list[tuple[int | None, str]], bool]:
    """A window with pictures that carry no presentation time, measured as its decoder places them.

    A program stream stamps the first picture that starts in a packet and none that starts
    inside a packet written for another, so at DVD sizes a few pictures in a hundred carry no
    ``pts``. The decoder gives each its presentation time -- the render's timeline is even --
    and hands its pictures over in presentation order. The packet listing
    (``_window_listing``) has already proved which packets carry every picture inside the
    window and thirty-two past it: those, and no more, are decoded. A picture the decoder
    still holds at the read's end comes out with no time, and takes the time the render gives
    it (``_render_times``): while the read goes on it presents past the window, and at the
    file's end it is the last picture of the file, which the cut keeps where the render puts
    it. The packets decoded are those through the window's end and the thirty-two pictures past
    it, or all of them where the file ends first. More than ``WINDOW_DECODED_PACKETS`` packets
    to decode is ``_WindowTooLong``: the window is split and measured in parts, its left part
    decoded from this same seek. The second value says whether the file ended inside what was
    decoded: it did only where every packet of the listing was decoded, so a part that decoded
    through its own tail and no further never passes for the end of the file.
    """
    den = time_base[1]
    num = time_base[0]
    need = _packets_through_tail(packets, window, origin, num * 1_000_000, fps_num)
    if need > WINDOW_DECODED_PACKETS:
        raise _WindowTooLong(packets, seek, ended)
    try:
        frames = _frame_stamps(input_path, _interval(seek, need, origin * num * 1_000_000, den))
    except (MCPVideoError, ValueError) as exc:
        _reraise_if_fatal(exc)
        raise _unmeasurable() from None
    if not frames:
        raise _unmeasurable()  # nothing was decoded inside the read
    return [(stamp, "__") for stamp in _render_times(frames)], ended and need == len(packets)


def _packets_through_tail(
    packets: list[tuple[int | None, str]], window: _Window, origin: int, scale: int, fps_num: int
) -> int:
    """How many packets of a listing carry every picture inside the window and the thirty-two that end it."""
    past = 0
    for index, (stamp, flags) in enumerate(packets):
        past += stamp is not None and _shown(flags) and window.high <= (stamp - origin) * scale * 2 * fps_num
        if past == WINDOW_TAIL_PICTURES:
            return index + 1
    return len(packets)


def _pictures_past(
    listing: list[tuple[int | None, str]], window: _Window, origin: int, scale: int, fps_num: int
) -> int:
    """How many shown, stamped packets of the listing present at or past the window's end."""
    return sum(
        1
        for stamp, flags in listing
        if stamp is not None and _shown(flags) and window.high <= (stamp - origin) * scale * 2 * fps_num
    )


def _head_decode_packets(head: list[tuple[int | None, str]]) -> int:
    """How many packets of the head a decode reads to hold the file's first picture.

    Through the later of the first shown packet and the first keyframe, and
    ``WINDOW_TAIL_PICTURES`` past it: a head that opens on pictures no keyframe proves decodes
    to nothing before that keyframe, and the tail is past any reorder.
    """
    first_shown = next((index for index, (_, flags) in enumerate(head) if _shown(flags)), None)
    if first_shown is None:
        raise _unmeasurable()
    first_key = next((index for index, (_, flags) in enumerate(head) if "K" in flags), first_shown)
    return max(first_shown, first_key) + WINDOW_TAIL_PICTURES


def _decoded_clock_origin(input_path: str) -> int:
    """The time of the first picture the decoder outputs from the file's start, on a file read by its decode clock.

    The decode clock's origin is the first packet's time, and the decoder hands pictures over on
    their presentation times, which begin where the render's clock does: a reorder after that, in
    a file with B-pictures. A decoded window read against the first of those times lands where
    the render puts it. The head is read for its shape and decoded as ``_decoded_origin`` decodes
    it; a head that cannot be read, or decodes to nothing, leaves the source unmeasured.
    """
    head, _ = _head_listing(input_path)
    if not head:
        raise _unmeasurable()
    return _decoded_origin(input_path, _head_decode_packets(head))


def _decoded_origin(input_path: str, packets: int) -> int:
    """The time of the first picture the decoder outputs from the file's start: where the render's clock starts.

    The render takes the first frame's own ``pts`` off before it reads a time, and that frame is
    the first one the decoder hands over, not the earliest time a listed packet carries. The
    head's read decodes ``packets``: through the later of the first shown packet and the first
    keyframe, and ``WINDOW_TAIL_PICTURES`` past it, which is past any reorder, so the first picture
    is out. A discard-marked preroll
    decodes to nothing on every FFmpeg from 6.1 on, so the first picture out is the first one
    shown. A read that decodes to nothing, or to a first picture with no time, leaves the render's
    first frame unplaced, and the source is unmeasured.
    """
    try:
        frames = _frame_stamps(input_path, f"%+#{packets}")
    except (MCPVideoError, ValueError) as exc:
        _reraise_if_fatal(exc)
        raise _unmeasurable() from None
    if not frames or frames[0][0] is None:
        raise _unmeasurable()
    return frames[0][0]


def _covered(
    input_path: str,
    window: _Window,
    origin: int,
    fps_num: int,
    fps_den: int,
    time_base: tuple[int, int],
    decode_clock: bool,
    origin_cache: dict[str, int] | None = None,
) -> list[tuple[_Window, list[tuple[int | None, str]], bool]]:
    """The listings that stand for ``window`` and for every part it had to be split into, each with whether the file ended in it.

    A window too long for one read is split at its middle slot into two windows judged side by
    side, each read from its own seek, until each stands; a single slot that still cannot be
    read whole cannot be split and refuses. A packet falls in exactly one part, by its stamp.
    The left half begins where its parent began, so it takes the parent's listing for its first
    read instead of reading the same packets again, and from the parent's seek: one the parent
    pulled back to find its keyframe is pulled back here too, and the pictures that decode only
    after that keyframe are measured in this part and not lost between the parts.
    """
    pending: list[tuple[_Window, _Reading | None]] = [(window, None)]
    covered = []
    while pending:
        part, known = pending.pop()
        try:
            listing, ended = _window_listing(
                input_path, part, origin, fps_num, time_base, decode_clock, known, origin_cache=origin_cache
            )
            covered.append((part, listing, ended))
        except _WindowTooLong as too_long:
            if part.last - part.first < 2:
                raise _unreadable_window() from None
            middle = (part.first + part.last) // 2
            for bound, bound_end in ((middle, part.last), (part.first, middle)):  # the left half is read next
                child = _window(bound, bound_end, origin, fps_num, fps_den, time_base)
                carried = (too_long.listing, too_long.seek, too_long.ended) if child.begin == part.begin else None
                pending.append((child, carried))
    return covered


def _source_frame_slots(
    input_path: str,
    keep: list[tuple[int, int]],
    fps_num: int,
    fps_den: int,
    time_base: tuple[int, int] | None = None,
) -> _FrameSlots:
    """Count the frame slots the first video stream fills inside ``keep`` from bounded packet reads.

    Uses ``_head_listing`` for the render origin (or ``_decoded_origin`` for unstamped or
    open-GOP heads), trusts each window only from a proving keyframe or file start, decodes
    windows containing unstamped packets via ``_decoded_window``, ignores discard-marked packets
    and frames dropped before a decoded origin, and refuses unmeasurable sources with
    ``frame_cut_slots_unmeasured``.
    """
    time_base = time_base or _video_time_base(input_path)
    if time_base is None:
        raise _unmeasurable()
    head, decode_clock = _head_listing(input_path)
    shown = [(stamp, flags) for stamp, flags in head if _shown(flags)]
    if not shown or all(stamp is None for stamp, _ in shown):
        raise _unmeasurable()
    num, _ = time_base
    scale = num * 1_000_000
    origin = min(stamp for stamp, _ in shown if stamp is not None)  # the first picture the render shows
    decoded_origin = not decode_clock and (_opens_unstamped(head) or _opens_before_its_keyframe(head))
    if decoded_origin:
        # the packets do not say where the render's clock starts: a reference picture with no time
        # beside pictures that have one, or a picture that presents before the keyframe ahead of it
        origin = _decoded_origin(input_path, _head_decode_packets(head))
    times: list[int] = []
    ends: list[
        int | None
    ] = []  # per window: the slot of the source's last picture where the file ended inside its read
    windows = _window_specs(keep, fps_num, fps_den, origin, time_base)
    origin_cache: dict[str, int] = {}
    for window in windows:
        last: int | None = None
        for part, listing, ended in _covered(
            input_path, window, origin, fps_num, fps_den, time_base, decode_clock, origin_cache=origin_cache
        ):
            times.extend(
                stamp - origin
                for stamp, flags in listing
                if stamp is not None
                and _shown(flags)
                # the decoder outputs pictures in presentation order, so a listed packet presenting
                # before the first one it output is a picture it dropped
                and (not decoded_origin or origin <= stamp)
                and part.low <= (stamp - origin) * scale * 2 * fps_num < part.high
            )
            if ended:
                final = [stamp - origin for stamp, flags in listing if stamp is not None and _shown(flags)]
                if final:
                    slot = _slot_of(max(final), fps_num, fps_den, time_base)
                    last = slot if last is None else max(last, slot)
        ends.append(last)
    times.sort()
    return _count_slots(times, _spans(keep, windows, ends), fps_num, fps_den, time_base)
