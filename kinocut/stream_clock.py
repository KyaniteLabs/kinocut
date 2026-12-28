"""Where a file's streams sit on the clock an FFmpeg render reads, and the silence a late track needs.

FFmpeg starts a file's clock at the file's start, so the first video frame sits at its stream's
start less the file's, and the audio may begin after that frame or before it. A cut that restarts
a range's audio at the track's first sample moves the sound by that difference. These helpers give
the numbers that keep it with its frames: every caller puts the track on its own clock first
(``asetpts=PTS-STARTPTS``), and the ranges are then read on that clock, in samples when the rate
is known.
"""

from __future__ import annotations

import math

from .engine_media_timeline import _parse_probe_duration
from .engine_runtime_utils import _get_audio_stream, _get_video_stream

AudioClock = tuple[int, int, int | None]

# A timestamp jump smaller than aresample's default min_hard_comp (0.1 s) is treated as jitter
# and closed: a 64 ms gap moved to the end of the track because later sound was pulled earlier.
# 0.01 s sits above real timestamp jitter (Matroska stamps carry 1 ms granularity, TS 11 us), so
# a continuous track never triggers hard compensation and passes through sample for sample.
# Any step of 10 ms or more stands as silence where it is and later sound keeps its place. That
# is below one audio frame at 48 kHz (1024 samples, 21.3 ms) on purpose, and it has a cost: a
# single packet stamped 10 ms or more late, in a track that loses no samples, is read as a gap,
# so as many samples as it is late are muted there and dropped from the packet that follows.
# Closing such a step instead would pull every later sound earlier by the step.
_GAP_REPAIR_MIN_HARD_COMP_SECONDS = 0.01

# A track whose timestamps jump is repaired on its own clock before anything reads it: the gap is
# materialized as silence and later sound keeps its place, while a continuous track passes through
# unchanged (no soft compensation, so nothing is stretched or squeezed).
_GAP_REPAIR = f"aresample=async=1:first_pts=0:min_hard_comp={_GAP_REPAIR_MIN_HARD_COMP_SECONDS}:max_soft_comp=0"


def _micros_text(micros: int) -> str:
    """Microseconds as FFmpeg reads seconds: six decimals, never an exponent."""
    return f"{micros // 1_000_000}.{micros % 1_000_000:06d}"


def _probe_time(value: object) -> float | None:
    """A start time from ffprobe, signed: an audio track may start before the first video frame."""
    try:
        time = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return time if math.isfinite(time) else None


def _audio_clock(data: dict) -> AudioClock:
    """Where a file's streams sit for a cut: the first video frame's time on the render's clock and
    the audio track's start after it, both in microseconds, then the audio's rate.

    The render starts a file's clock at the file's start, so its first video frame is at the video
    stream's start less the file's. A stream whose start the probe does not report starts with the
    file, each stream on its own.
    """
    audio = _get_audio_stream(data) or {}
    video = _get_video_stream(data) or {}
    file_start = _probe_time(data.get("format", {}).get("start_time"))
    if file_start is None:
        file_start = 0.0
    audio_start = _probe_time(audio.get("start_time"))
    if audio_start is None:
        audio_start = file_start
    video_start = _probe_time(video.get("start_time"))
    if video_start is None:
        video_start = file_start
    origin = round((video_start - file_start) * 1_000_000)
    lead = round((audio_start - video_start) * 1_000_000)
    rate = _parse_probe_duration(audio.get("sample_rate"))
    return origin, lead, int(rate) if rate else None


def _sample_index(micros: int, rate: int) -> int:
    """The sample a time on the track's own clock falls on, rounded to the nearest whole sample."""
    return (micros * rate + 500_000) // 1_000_000


def _leading_silence(micros: int, rate: int | None) -> str:
    """An ``adelay`` of ``micros``: in samples when the rate is known, else in whole milliseconds."""
    if micros <= 0:
        return ""
    if rate:
        return f"adelay={(micros * rate + 500_000) // 1_000_000}S:all=1,"
    return f"adelay={(micros + 500) // 1_000}:all=1,"


def _audio_range_filter(start: int, end: int, lead: int, rate: int | None) -> str:
    """The filters that read one range's audio on the track's own clock and make it exactly as long
    as its frames.

    The caller has already put the track on its own clock with ``asetpts=PTS-STARTPTS``: ``start``
    and ``end`` are the range's frame times counted from the first video frame and ``lead`` the
    audio track's start after that frame, all in microseconds; ``rate`` is the track's sample rate
    when the probe reported one. The repair first materializes an internal gap (a track whose
    timestamps jump) as silence on the track's own clock, so later sound keeps its place and a
    continuous track passes through unchanged. The window is then cut on rounded sample indexes
    from one origin: ``R0`` and ``R1``, the range's first and last output samples, and ``L``, the
    track's first sample against the first video frame (it may be negative). The source window is
    ``[R0 - L, R1 - L)``, a range that begins before the track does opens with ``max(L - R0, 0)``
    samples of silence, and the pad and trim make ``R1 - R0`` samples, so adjacent ranges tile the
    source exactly as one span. The re-stamp from the range's sample count keeps the pad FFmpeg
    adds after an empty range from lying about timestamps; after a delay the samples are
    re-stamped once more, because the pad then counts the delay as stream time. Without a rate the
    window, pad and trim stay in seconds and the delay in whole milliseconds.

    The repair keeps the track's rate: it is the first filter that can convert, so a render writing
    another rate would have it convert there, and every sample count after it would then count at
    that other rate (a merge normalizes a 48 kHz track to 44.1 kHz, which made 96,000 samples of
    window into 2.177 s of sound).
    """
    repair = f"{_GAP_REPAIR},"
    if rate:
        repair = f"{_GAP_REPAIR}:osr={rate},"
        first, r0, r1 = (_sample_index(value, rate) for value in (lead, start, end))
        window = f"atrim=start_sample={max(r0 - first, 0)}:end_sample={max(r1 - first, 0)}"
        delay = f"adelay={max(first - r0, 0)}S:all=1," if first > r0 else ""
        samples = r1 - r0
        pad, trim = f"apad=whole_len={samples}", f"atrim=end_sample={samples}"
    else:
        window = f"atrim=start={_micros_text(max(start - lead, 0))}:end={_micros_text(max(end - lead, 0))}"
        delay = _leading_silence(lead - start, rate)
        length = _micros_text(end - start)
        pad, trim = f"apad=whole_dur={length}", f"atrim=end={length}"
    restamped = "asetpts=N/SR/TB," if delay else ""
    return f"{repair}{window},asetpts=PTS-STARTPTS,{delay}{restamped}{pad},{trim},asetpts=N/SR/TB"
