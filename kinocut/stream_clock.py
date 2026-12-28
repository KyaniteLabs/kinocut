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
    stream's start less the file's. A time the probe does not report counts as zero.
    """
    audio = _get_audio_stream(data) or {}
    video = _get_video_stream(data) or {}
    file_start = _probe_time(data.get("format", {}).get("start_time")) or 0.0
    audio_start, video_start = _probe_time(audio.get("start_time")), _probe_time(video.get("start_time"))
    origin = round((video_start - file_start) * 1_000_000) if video_start is not None else 0
    lead = round((audio_start - video_start) * 1_000_000) if audio_start is not None and video_start is not None else 0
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
    when the probe reported one. The window runs on the track's own clock, so a range that begins
    before the track does opens with silence as long as the gap and one past its end reads nothing;
    the ``adelay`` puts that silence in front again. Whatever the window misses is padded, and
    every sample is re-stamped from the range's sample count, which the pad FFmpeg adds after an
    empty range would stamp wrong: the count between rounded sample indexes makes consecutive
    ranges sum exactly to the span they cover. After a delay the samples are re-stamped once more,
    because the pad then counts the delay as stream time. Without a rate the pad and trim stay in
    seconds and the delay in milliseconds.
    """
    window_start, window_end = max(start - lead, 0), max(end - lead, 0)
    delay = _leading_silence(lead - start, rate)
    if rate:
        samples = _sample_index(end, rate) - _sample_index(start, rate)
        pad, trim = f"apad=whole_len={samples}", f"atrim=end_sample={samples}"
    else:
        length = _micros_text(end - start)
        pad, trim = f"apad=whole_dur={length}", f"atrim=end={length}"
    restamped = "asetpts=N/SR/TB," if delay else ""
    return (
        f"atrim=start={_micros_text(window_start)}:end={_micros_text(window_end)},asetpts=PTS-STARTPTS,{delay}"
        f"{restamped}{pad},{trim},asetpts=N/SR/TB"
    )
