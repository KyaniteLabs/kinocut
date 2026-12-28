"""Where a file's streams sit on the clock an FFmpeg render reads, and the silence a late track needs.

FFmpeg starts a file's clock at the file's start, so the first video frame sits at its stream's
start less the file's, and the audio may begin after that frame or before it. A cut that restarts
a range's audio at the track's first sample moves the sound by that difference. These helpers give
the numbers that keep it with its frames.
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
    """Where a file's streams sit for a cut: the first video frame's time and the audio track's
    start after it, both in microseconds on the clock the render reads, then the audio's rate.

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


def _leading_silence(micros: int, rate: int | None) -> str:
    """An ``adelay`` of ``micros``: in samples when the rate is known, else in whole milliseconds."""
    if micros <= 0:
        return ""
    if rate:
        return f"adelay={(micros * rate + 500_000) // 1_000_000}S:all=1,"
    return f"adelay={(micros + 500) // 1_000}:all=1,"


def _audio_range_filter(origin: int, start: int, end: int, length: int, lead: int, rate: int | None) -> str:
    """The filters that read one range's audio on the render's clock and make it exactly as long
    as its frames.

    ``origin`` is the first video frame's time on that clock; ``start`` and ``end`` are the range's
    frame times counted from that frame and ``length`` the time they take; ``lead`` is the audio
    track's start after the same frame; all in microseconds. The range is read from its first
    frame's time, so one that begins before the track does opens with silence as long as the gap.
    Whatever is missing at its end is padded, and every frame is re-stamped from its sample count:
    the pad FFmpeg adds after an empty range carries wrong timestamps.
    """
    delay = _leading_silence(lead - start, rate)
    window_start = max(origin + start, 0)
    window_end = max(origin + end, 0)
    return (
        f"atrim=start={_micros_text(window_start)}:end={_micros_text(window_end)},asetpts=PTS-STARTPTS,{delay}"
        f"apad=whole_dur={_micros_text(length)},atrim=end={_micros_text(length)},asetpts=N/SR/TB"
    )
