"""Basic edit operations for the FFmpeg engine."""

from __future__ import annotations

import json
import math
import os
import shutil
import tempfile
from itertools import pairwise
from collections.abc import Callable
from typing import Any, NamedTuple

from .frame_slots import _FrameSlots as _FrameSlots  # re-exported: the slot measurement's type
from .frame_slots import _packet_times as _packet_times  # re-exported: the packet listing the runtime reads
from .frame_slots import _EXACT_DOUBLE, _unmeasurable, _video_time_base
from .frame_slots import _source_frame_slots as _source_frame_slots  # re-exported: patched in tests
from .ffmpeg_helpers import _build_ffmpeg_cmd, _format_ffmpeg_number, _sanitize_ffmpeg_number
from .ffmpeg_helpers import _run_command, _run_ffprobe_json, _validate_input_path, _validate_output_path
from .engine_media_timeline import _parse_probe_duration
from .engine_runtime_utils import _build_edit_result, _get_audio_stream, _get_video_stream
from .engine_runtime_utils import _movflags_args, _transactional_edit
from .engine_runtime_utils import StagedProgress
from .stream_clock import _audio_clock, _audio_range_filter, _micros_text
from .limits import DEFAULT_CRF, DEFAULT_PRESET, FFPROBE_EXACT_TIMEOUT
from .paths import _auto_output
from .ffmpeg_helpers import _run_ffmpeg, _run_ffmpeg_with_progress
from .errors import CodecError, MCPVideoError, ProcessingError, reraise_if_fatal
from .models import EditResult
from .validation import MAX_TRIM_TIME_TEXT_LENGTH


def _time_to_seconds(value: str | float, *, bpm=None, fps=30.0, offset_s=0.0, steps_per_bar=64) -> float:
    """Convert a time string (HH:MM:SS or seconds) to float seconds."""
    if bpm is not None:
        return _grid_trim_times(value, None, None, bpm, fps, offset_s, steps_per_bar)[0]
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise MCPVideoError(
            "Trim time must be numeric seconds or a time string",
            error_type="validation_error",
            code="invalid_parameter",
        )
    try:
        if isinstance(value, str):
            if len(value) > MAX_TRIM_TIME_TEXT_LENGTH:
                raise MCPVideoError(
                    "Trim time string is too long",
                    error_type="validation_error",
                    code="invalid_parameter",
                )
            value = value.strip()
            if ":" in value:
                parts = value.split(":")
                if len(parts) == 2:
                    minutes, seconds = parts
                    value = int(minutes) * 60 + float(seconds)
                elif len(parts) == 3:
                    hours, minutes, seconds = parts
                    value = int(hours) * 3600 + int(minutes) * 60 + float(seconds)
        return _sanitize_ffmpeg_number(value, "trim time")
    except OverflowError:
        raise MCPVideoError(
            "Trim time must be a finite number",
            error_type="validation_error",
            code="invalid_parameter",
        ) from None


def _validate_trim_times(
    start: str | float,
    duration: str | float | None,
    end: str | float | None,
) -> float:
    """Validate and convert trim time parameters, returning the start time in seconds."""
    try:
        start_sec = _time_to_seconds(start)
    except ValueError:
        raise MCPVideoError(
            "start is not a valid time. Expected seconds or HH:MM:SS format.",
            error_type="validation_error",
            code="invalid_parameter",
        ) from None
    if start_sec < 0:
        raise MCPVideoError(
            f"Start time must be non-negative, got {start_sec}",
            error_type="validation_error",
            code="invalid_parameter",
        )

    if duration is not None:
        try:
            dur_sec = _time_to_seconds(duration)
        except ValueError:
            raise MCPVideoError(
                "duration is not a valid time. Expected seconds or HH:MM:SS format.",
                error_type="validation_error",
                code="invalid_parameter",
            ) from None
        if dur_sec <= 0:
            raise MCPVideoError(
                f"Duration must be positive, got {dur_sec}",
                error_type="validation_error",
                code="invalid_parameter",
            )

    if end is not None:
        try:
            end_sec = _time_to_seconds(end)
        except ValueError:
            raise MCPVideoError(
                "end is not a valid time. Expected seconds or HH:MM:SS format.",
                error_type="validation_error",
                code="invalid_parameter",
            ) from None
        if end_sec <= 0:
            raise MCPVideoError(
                f"End time must be positive, got {end_sec}",
                error_type="validation_error",
                code="invalid_parameter",
            )
        if end_sec <= start_sec:
            raise MCPVideoError(
                f"End time ({end_sec}s) must be greater than start time ({start_sec}s)",
                error_type="validation_error",
                code="invalid_parameter",
            )

    return start_sec


def _grid_trim_times(start, duration, end, bpm, fps, offset_s, steps_per_bar):
    from .music_grid import MusicalGrid

    try:
        grid = MusicalGrid(bpm, fps, offset_s, steps_per_bar)
        cuts = {}
        for name, value in (("start", start), ("end", end), ("duration", duration)):
            if value is None:
                continue
            if isinstance(value, str) and len(value) > MAX_TRIM_TIME_TEXT_LENGTH:
                raise ValueError
            if name == "start" and grid._parse(value) < 0:
                raise ValueError("Negative authored start")
            if name == "duration":
                relative = MusicalGrid(bpm, fps, 0, steps_per_bar, floor_ms=0)
                value = grid._parse(start) + relative._parse(value)
            cuts[name] = grid.cut(value)
        first = cuts["start"]["final_time"]
        messages = [
            f"Music grid {name}: frame={cut['frame']}, residual_ms={cut['residual_ms']!r}" for name, cut in cuts.items()
        ]
        length = cuts["duration"]["final_time"] - first if duration is not None else None
        return first, length, cuts["end"]["final_time"] if end is not None else None, messages
    except (TypeError, ValueError, OverflowError, ZeroDivisionError):
        raise MCPVideoError(
            "Invalid musical grid or trim time", error_type="validation_error", code="invalid_parameter"
        ) from None


def _build_trim_prefix(
    input_path: str,
    start_sec: float,
    duration: str | float | None,
    end: str | float | None,
    *,
    needs_clip_seconds: bool,
) -> tuple[list[str], float | None]:
    prefix: list[str] = []
    if start_sec > 0:
        prefix.extend(["-ss", _format_ffmpeg_number(start_sec)])
    prefix.extend(["-i", input_path])
    clip_seconds: float | None = None
    if duration is not None and duration != "":
        clip_seconds = _time_to_seconds(duration)
        prefix.extend(["-t", _format_ffmpeg_number(clip_seconds)])
    elif end is not None and end != "":
        # Input seeking rebases timestamps; convert the absolute endpoint.
        clip_seconds = _time_to_seconds(end) - start_sec
        prefix.extend(["-t", _format_ffmpeg_number(clip_seconds)])
    elif needs_clip_seconds:
        from .engine_probe import probe

        clip_seconds = probe(input_path).duration - start_sec
    return prefix, clip_seconds


def _build_trim_encode_args(staged: str, *, stream_copy: bool, input_path: str | None = None) -> list[str]:
    if stream_copy:
        return ["-map", "0:v?", "-map", "0:a?", "-map", "0:s?", "-c", "copy", *_movflags_args(staged), staged]
    from .encoder_contract import resolve_hdr_10bit_conversion

    vf: str | None = r"pad=iw+mod(iw\,2):ih+mod(ih\,2)"
    extra = ["-map", "0:v?", "-map", "0:a?", "-pix_fmt", "yuv420p"]
    codec = "libx264"
    if input_path:
        vf, extra, codec_override = resolve_hdr_10bit_conversion((input_path,), codec, vf, extra)
        if codec_override is not None:
            codec = codec_override
    return _build_ffmpeg_cmd(output_path=staged, video_codec=codec, video_filter=vf, extra=extra)


def trim(
    input_path: str,
    start: str | float = 0,
    duration: str | float | None = None,
    end: str | float | None = None,
    output_path: str | None = None,
    accurate: bool = False,
    on_progress: Callable[[float], None] | None = None,
    *,
    stream_copy: bool = False,
    bpm: float | None = None,
    fps: float = 30.0,
    offset_s: float = 0.0,
    steps_per_bar: int = 64,
) -> EditResult:
    """Trim by duration or absolute end. BPM enables musical positions and residuals.

    Re-encodes regardless of the legacy accurate flag unless stream_copy is set.
    Stream copy can shift boundaries to keyframes. Progress ranges from 0 to 100.
    """
    if not isinstance(stream_copy, bool):
        raise MCPVideoError("stream_copy must be a boolean", error_type="validation_error", code="invalid_parameter")
    input_path = _validate_input_path(input_path)
    output = output_path or _auto_output(input_path, "trimmed")
    _validate_output_path(output)

    messages = []
    if bpm is not None:
        start, duration, end, messages = _grid_trim_times(start, duration, end, bpm, fps, offset_s, steps_per_bar)
    start_sec = _validate_trim_times(start, duration, end)
    prefix, clip_seconds = _build_trim_prefix(
        input_path, start_sec, duration, end, needs_clip_seconds=on_progress is not None
    )

    def render(staged: str) -> None:
        encode = _build_trim_encode_args(staged, stream_copy=stream_copy, input_path=input_path)
        try:
            if on_progress is None:
                _run_ffmpeg(prefix + encode)
            else:
                _run_ffmpeg_with_progress(prefix + encode, clip_seconds, on_progress)
        except (CodecError, ProcessingError) as exc:
            if not stream_copy or (isinstance(exc, ProcessingError) and exc.returncode == -1):
                raise
            raise MCPVideoError(
                "Trim stream copy failed. Use a container compatible with the source codecs, "
                "or retry with stream_copy=False to re-encode.",
                error_type="processing_error",
                code="trim_stream_copy_failed",
            ) from None

    result = _transactional_edit(
        output, "trim", render, build_result=lambda staged: _build_edit_result(staged, "trim", {"elapsed_ms": None})
    )
    if stream_copy:
        messages.append(
            "Stream copy can snap cuts to nearby keyframes; the output may not match the requested boundaries."
        )
    return result.model_copy(update={"warnings": [*result.warnings, *messages]}) if messages else result


def _frame_count(value: Any, name: str, *, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise MCPVideoError(
            f"{name} must be an integer >= {minimum}",
            error_type="validation_error",
            code="invalid_parameter",
        )
    return value


def _frame_seconds(numerator_units: int, fps_num: int, fps_den: int, *, scale: int = 1) -> str:
    """Exact decimal seconds for ``numerator_units / scale`` source frames at ``fps_num/fps_den``.

    Everything stays in integer microseconds (FFmpeg's own duration resolution), so no float
    formatting can move a boundary (F-V01-4): a frame is 20 ms wide at 24 fps, a microsecond is not.
    """
    total = numerator_units * 1_000_000 * fps_den
    divisor = fps_num * scale
    return _micros_text(max((total + divisor // 2) // divisor, 0))


def _validate_frame_keep(keep: Any, frame_count: int | None) -> list[tuple[int, int]]:
    if not isinstance(keep, (list, tuple)) or not keep:
        raise MCPVideoError(
            "keep must be a non-empty list of [start_frame, end_frame] ranges",
            error_type="validation_error",
            code="invalid_parameter",
        )
    limit = frame_count if frame_count is not None else None
    ranges: list[tuple[int, int]] = []
    for index, entry in enumerate(keep):
        if not isinstance(entry, (list, tuple)) or len(entry) != 2:
            raise MCPVideoError(
                f"keep[{index}] must be a [start_frame, end_frame] pair",
                error_type="validation_error",
                code="invalid_parameter",
            )
        start = _frame_count(entry[0], f"keep[{index}] start_frame", minimum=0)
        end = _frame_count(entry[1], f"keep[{index}] end_frame", minimum=1)
        if end <= start or (limit is not None and end > limit):
            raise MCPVideoError(
                f"keep[{index}] must satisfy 0 <= start_frame < end_frame <= frame_count",
                error_type="validation_error",
                code="invalid_parameter",
            )
        if ranges and start < ranges[-1][1]:
            raise MCPVideoError(
                "keep ranges must be ordered and non-overlapping",
                error_type="validation_error",
                code="invalid_parameter",
            )
        ranges.append((start, end))
    return ranges


class _RestampClock(NamedTuple):
    """The clock the frame cut's restamp writes its frame times in."""

    tick: int  # one stream tick, in half-frames of the cut's rate
    whole: int  # the stream's tick count of the expression's denominator
    finer: int  # how many ticks of the restamp's clock one stream tick is; one when the stream's clock is kept
    period: int  # one frame of the cut's rate, whole ticks of the restamp's clock


def _restamp_clock(last_tick: int, fps_num: int, fps_den: int, time_base: tuple[int, int]) -> _RestampClock:
    """The clock each kept frame is stamped in: one where a frame of the cut's rate is a whole number of ticks.

    The stream's own clock serves when it divides the cut's frame period; otherwise the clock
    is divided by ``finer`` -- one stream tick is ``finer`` ticks of it, so every stamp passes
    into it exactly -- and the period is whole ticks there. In a 25 fps AVI, one tick is a
    frame of the source and a frame of a 29.97 fps cut is 0.83 of one; rounded to the stream's
    ticks, a kept frame three output slots in landed on the fourth, and the cap took the last
    kept frame for it. The slot expressions multiply the tick count by the rate and the clock
    before they divide; past a double's exact range that product rounds, so a clock this fine
    that the leading ``trim`` reaches too far makes the cut refuse.
    """
    tb_num, tb_den = time_base
    fps_g = math.gcd(fps_num, fps_den)
    fps_num, fps_den = fps_num // fps_g, fps_den // fps_g
    common = math.gcd(fps_num * tb_num, fps_den * tb_den)
    finer, period = fps_num * tb_num // common, fps_den * tb_den // common
    if not (2 * last_tick * fps_num * tb_num + fps_den * tb_den) * finer < _EXACT_DOUBLE or tb_den * finer > 2**31 - 1:
        raise MCPVideoError(
            "The source's clock is too fine for the cut's frame slots to be counted exactly; "
            "a cut by frame index refuses a source it cannot measure",
            error_type="processing_error",
            code="frame_cut_slots_unmeasured",
        )
    return _RestampClock(fps_num * tb_num, fps_den * tb_den, finer, period)


def _frame_cut_video_filter(
    keep: list[tuple[int, int]], fps_num: int, fps_den: int, time_base: tuple[int, int], frames: int | None = None
) -> str:
    """Video half of the frame-cut graph: the kept ranges selected on one timeline, the gaps removed.

    The clock starts at the first frame, whatever its timestamp: ``setpts`` takes the first
    frame's pts off before anything reads a time. ``select`` keeps the frames whose slot --
    ``floor(t * fps + 1/2)``, source frame ``k..m-1`` for a range ``[k, m)`` -- lies in the
    kept ranges, counted in whole stream ticks inside the expression, the same whole numbers
    ``frame_slots._slot_of`` counts the source's packets with: in floats ``t * fps`` fell a hair
    under a half-frame boundary at some rates and put the frame in the earlier slot, where the
    measurement never looked for the collision it was part of. The tick products stay inside a
    double's exact range as far as the leading ``trim`` reaches, or the cut refuses, and
    ``select`` keeps nothing when the graph's clock is not the stream's own. The ranges are not
    concatenated: ``concat`` advances its clock by a range's first-to-last pts span, a one-frame
    range has none, and its frame landed on the next range's first frame (F-V01-2). After
    ``select`` each kept frame is stamped at its own slot, less the keep's first slot and the
    slots of the gaps before it, so the cut starts at pts 0 (F-V01-1) and runs for the time the
    named frames take. Nothing is taken off a frame's own stamp: a millisecond clock at 30 fps
    lands a hair off a slot boundary the moment a time is subtracted, and ``fps`` rounded such
    a frame into the slot before, over that slot's picture. The stamps are whole ticks of the
    clock ``_restamp_clock`` picks, and ``settb`` moves the stream into it first when it is not
    the stream's own. The last ``setpts`` moves no frame: ``fps`` writes a frame once a later
    frame or the stream's end arrives past it, so the end is put one frame past whatever came
    last -- a source whose frames carry no duration otherwise ended on its last kept frame and
    lost it. ``fps`` then makes the output constant-rate at the cut's rate, repeating a frame
    where a variable-rate source holds none in a slot, and stamps every frame's duration, which
    FFmpeg 7.1 leaves off the last one. Its clock starts at zero, the keep's first slot: left to
    start at the first frame that comes, a source with no picture in the keep's first slots
    showed that picture while the sound of the empty slots was still to come. The leading
    ``trim`` ends the stream a full frame past the last kept one, so ``fps`` has nothing to fill
    beyond it and a coarse source time base cannot round the endpoint below the last kept frame.
    A trailing ``trim`` caps ``fps`` at the keep's own length -- every kept frame is re-based to
    zero, so the output ends there and not at the last frame index's time -- because at EOF
    ``fps`` pushes one more frame past the last input frame. Where the source ends inside the
    keep, the cap is ``frames``, the pictures it holds there: a file whose frames carry no
    duration ends, as far as ``fps`` is told, one last gap after its last picture, and the cut
    answered a frame past it. The graph carries no audio: frame_cut renders it alone.
    """
    last_end = _frame_seconds(keep[-1][1], fps_num, fps_den)
    tb_num, tb_den = time_base
    # Smallest stream tick strictly past every kept slot so coarse time bases never round trim=end below a kept frame.
    max_kept_num = (2 * keep[-1][1] - 1) * fps_den * tb_den
    end_tick = (max_kept_num - 1) // (2 * fps_num * tb_num) + 1
    min_end_micros = (end_tick * tb_num * 1_000_000 + tb_den - 1) // tb_den
    last_end = _micros_text(max(int(last_end.replace(".", "")), min_end_micros))
    last_tick = max(int(last_end.replace(".", "")) * tb_den // (tb_num * 1_000_000) + 2, end_tick + 1)
    clock = _restamp_clock(last_tick, fps_num, fps_den, time_base)

    def slot(stamps: str, ticks: int) -> str:  # ``select`` names a frame's stamp ``pts``; ``setpts`` names it ``PTS``
        return f"floor((2*{stamps}*{clock.tick}+{ticks})/{2 * ticks})"

    windows = [
        f"gte({slot('pts', clock.whole)}\\,{start})*lt({slot('pts', clock.whole)}\\,{end})" for start, end in keep
    ]
    gaps = [
        f"{next_start - end}*gte({slot('PTS', clock.whole * clock.finer)}\\,{next_start})"
        for (_, end), (next_start, _) in pairwise(keep)
        if next_start > end
    ]
    # the output slot of a kept frame: its own, less the keep's first and the slots of the gaps before it
    compact = f"{slot('PTS', clock.whole * clock.finer)}-{keep[0][0]}" + "".join(f"-{gap}" for gap in gaps)
    retune = f"settb=expr={tb_num}/{tb_den * clock.finer}," if clock.finer > 1 else ""
    graph = (
        f"[0:v]setpts=PTS-STARTPTS,trim=end={last_end},select=eq(TB\\,{tb_num}/{tb_den})*({'+'.join(windows)}),"
        f"{retune}setpts=({compact})*{clock.period},"
        # the stream's end never sits on the last kept frame: the end is evaluated with PTS equal to or past
        # the frame before it, where a frame's PTS is past the frame before it
        f"setpts=if(lte(PTS\\,PREV_OUTPTS)\\,PREV_OUTPTS+{clock.period}\\,PTS)"
    )
    named = sum(end - start for start, end in keep)
    cap = _micros_text((frames if frames is not None else named) * 1_000_000 * fps_den // fps_num)
    return f"{graph},fps={fps_num}/{fps_den}:start_time=0,trim=end={cap}[vout]"


def _frame_cut_audio_filter(
    keep: list[tuple[int, int]],
    fps_num: int,
    fps_den: int,
    input_index: int,
    video_seconds: float | None = None,
    clock: tuple[int, int, int | None] = (0, 0, None),
) -> str:
    """Audio half of the frame-cut graph: each range cut at its exact frame times and made exactly as
    long as its frames, the ranges then joined and the result ended where the video ends.

    ``clock`` is what ``_audio_clock`` read from the source: the first video frame's time on the
    render's clock and the audio track's start after it. The graph puts the track on its own clock
    before the ranges split from it, and passes each range as times from the first video frame: the
    second pass reads the source's audio alone, and FFmpeg then starts that input at the audio
    stream's start, so only the track's own clock says where a range's sound is. A range that
    begins before the track does opens with silence as long as the gap and every sound stays with
    its frame. A range's audio may also stop early in the source. Padded, every range occupies
    exactly its frame times (F-V01-3). The pad FFmpeg adds after an empty range carries wrong
    timestamps, so each range is re-stamped from its sample count. A range reaching past the last
    frame is cut back to the video.
    """
    _, lead, rate = clock
    count = len(keep)
    parts: list[str] = []

    def micros(frames: int) -> int:
        return (frames * 1_000_000 * fps_den + fps_num // 2) // fps_num

    if count > 1:
        outs = "".join(f"[ai{i}]" for i in range(count))
        parts.append(f"[{input_index}:a]asetpts=PTS-STARTPTS,asplit={count}{outs}")
    for index, (start, end) in enumerate(keep):
        asrc = f"ai{index}" if count > 1 else f"{input_index}:a"
        head = "" if count > 1 else "asetpts=PTS-STARTPTS,"
        parts.append(f"[{asrc}]{head}{_audio_range_filter(micros(start), micros(end), lead, rate)}[a{index}]")
    if count > 1:
        joined = "".join(f"[a{i}]" for i in range(count))
        parts.append(f"{joined}concat=n={count}:v=0:a=1[ajoined]")
    else:
        parts[-1] = parts[-1].replace("[a0]", "[ajoined]")
    if video_seconds is None:
        return ";".join(parts).replace("[ajoined]", "[aout]")
    return f"{';'.join(parts)};[ajoined]atrim=end={video_seconds:.6f}[aout]"


def _frame_cut_video_cmd(input_path: str, output_path: str, graph: str) -> list[str]:
    """Encode the trimmed video alone, with no audio stream in the render."""
    return _build_ffmpeg_cmd(
        input_path,
        output_path=output_path,
        crf=DEFAULT_CRF,
        preset=DEFAULT_PRESET,
        extra=["-filter_complex", graph, "-map", "[vout]", "-an", "-pix_fmt", "yuv420p"],
        audio_codec=None,
    )


def _frame_cut_audio_cmd(video_path: str, input_path: str, output_path: str, graph: str) -> list[str]:
    """Remux the encoded video (stream copy) with the trimmed audio re-encoded."""
    return _build_ffmpeg_cmd(
        video_path,
        input_path,
        output_path=output_path,
        video_codec="copy",
        audio_codec="aac",
        extra=["-filter_complex", graph, "-map", "0:v:0", "-map", "[aout]"],
    )


def _decoded_video_duration(path: str, frame_time: float) -> float | None:
    """A stream's duration from its decoded frames, for containers that report no stream duration.

    Matroska carries none; the span from the first to the last decoded frame plus one frame period
    is the stream's length. The frames are read as JSON, so side data (an H.264 SEI prints beside
    the first frame's time) cannot break the read.
    """
    cmd = [
        "ffprobe",
        "-v",
        "quiet",
        "-select_streams",
        "V:0",
        "-show_frames",
        "-show_entries",
        "frame=best_effort_timestamp_time",
        "-of",
        "json",
        path,
    ]
    try:
        data = json.loads(_run_command(cmd, timeout=FFPROBE_EXACT_TIMEOUT).stdout)
        entries = data.get("frames") if isinstance(data, dict) else None
        times = [
            float(frame["best_effort_timestamp_time"])
            for frame in entries or []
            if "best_effort_timestamp_time" in frame
        ]
    except (MCPVideoError, ValueError) as exc:
        reraise_if_fatal(exc)
        return None
    if not times:
        return None
    return max(times) - min(times) + frame_time


def _decoded_audio_duration(path: str, rate: float) -> float | None:
    """A stream's duration from its decoded samples, for containers that report no stream duration.

    The sample counts of the decoded frames sum to the stream's length at ``rate``. The stream is
    named in FFmpeg's own lowercase form: Matroska rejects the uppercase kind.
    """
    cmd = [
        "ffprobe",
        "-v",
        "quiet",
        "-select_streams",
        "a:0",
        "-show_frames",
        "-show_entries",
        "frame=nb_samples",
        "-of",
        "json",
        path,
    ]
    try:
        data = json.loads(_run_command(cmd, timeout=FFPROBE_EXACT_TIMEOUT).stdout)
        entries = data.get("frames") if isinstance(data, dict) else None
        samples = sum(int(float(frame["nb_samples"])) for frame in entries or [] if "nb_samples" in frame)
    except (MCPVideoError, ValueError) as exc:
        reraise_if_fatal(exc)
        return None
    return samples / rate if samples else None


def _measured_durations(
    staged: str, frame_time: float, video: dict, audio: dict | None, decoded_frames: int | None = None
) -> tuple[float | None, float | None, bool]:
    """The output's stream durations, each measured from its decoded frames when ffprobe reports none.

    A container can report a stream longer than the frames it holds (a Matroska cluster head
    writes one past the last frame), so a reported video duration that disagrees with
    ``decoded_frames`` by more than a frame is remeasured from them, as audio already is from its
    samples. The third value says whether the audio's length was counted from its samples.
    """
    video_duration = _parse_probe_duration(video.get("duration"))
    if video_duration is None:
        video_duration = _decoded_video_duration(staged, frame_time)
    elif decoded_frames is not None and abs(video_duration - decoded_frames * frame_time) > frame_time:
        video_duration = _decoded_video_duration(staged, frame_time) or video_duration
    rate = _parse_probe_duration(audio.get("sample_rate")) if audio else None
    audio_duration = _parse_probe_duration(audio.get("duration")) if audio else None
    counted = False
    if audio is not None and audio_duration is None and rate:
        audio_duration = _decoded_audio_duration(staged, rate)
        counted = True
    return video_duration, audio_duration, counted


def _slot_collision_error(collision: tuple[int, int, int], fps_num: int, fps_den: int) -> MCPVideoError:
    """The refusal for two source pictures in one slot of the cut's rate, naming the slot and both times."""
    slot, first, second = collision
    return MCPVideoError(
        f"The source holds two pictures in frame slot {slot} of {fps_num}/{fps_den}, at "
        f"{first / 1_000_000:.6f} s and {second / 1_000_000:.6f} s after its first frame; "
        "a source that puts two frames in one slot cannot be cut by frame index",
        error_type="processing_error",
        code="frame_cut_slot_collision",
    )


def _measure_frame_cut(input_path: str, keep: list[tuple[int, int]], fps_num: int, fps_den: int) -> _FrameSlots:
    """Measure the source before anything is rendered, and refuse what cannot be cut.

    The count is how many frames the cut may output. Two pictures in one slot refuse here,
    before the render spends its pass, and so does a keep the source holds no picture in:
    rendered, such a keep answered "FFmpeg processing failed" and nothing about why.
    """
    measured = _source_frame_slots(input_path, keep, fps_num, fps_den)  # refuses a source it cannot measure
    if measured.collision is not None:
        raise _slot_collision_error(measured.collision, fps_num, fps_den)
    if not measured.slots:
        raise MCPVideoError(
            "The source holds no picture in the kept ranges, so a cut by frame index has nothing to keep",
            error_type="validation_error",
            code="frame_cut_nothing_kept",
        )
    return measured


def _assert_frame_cut_output(
    staged: str,
    input_path: str,
    keep: list[tuple[int, int]],
    *,
    fps_num: int,
    fps_den: int,
    has_audio: bool,
    measured: _FrameSlots | None = None,
) -> None:
    """Fail closed when the output holds fewer frames than the source holds inside the kept ranges
    (F-V01-2).

    A range may reach past the last frame or past the end of a shorter or later audio track; the
    output then holds what is there, as it always has. Every frame the source does hold must be
    present, at a constant rate, and the audio must cover the same time. Only measured numbers are
    reported. The kept ranges' packet times are read -- before the render by ``frame_cut``, or
    here when none is handed over -- and a source that puts two frames in one
    slot of the cut's rate — or one whose packet times cannot be read — is refused outright:
    the constant-rate render can keep only one of two frames sharing a slot and fills the slot
    with the other, so the count comes out exact; nothing but the measurement can tell that
    cut from an honest one. A source that cannot be measured refuses the same way, an exact
    count included: a kept window whose listing cannot be read whole, or a picture the render
    cannot say when it presents. A duration ffprobe does not report, or one that disagrees
    with the decoded frames, is measured from them (Matroska reports none; a cluster head can
    write a stream longer than its frames). An audio duration that disagrees with the picture is
    counted from the decoded samples before the cut is refused, and the audio tolerance carries
    the codec's priming and trailing pad, which containers without trim metadata count as sound.
    """
    frame_time = fps_den / fps_num
    requested = sum(end - start for start, end in keep)
    data = _run_ffprobe_json(staged, count_frames=True, timeout=FFPROBE_EXACT_TIMEOUT)
    video = _get_video_stream(data) or {}
    audio = _get_audio_stream(data)
    raw_frames = video.get("nb_read_frames")
    try:
        frames = int(raw_frames) if isinstance(raw_frames, (str, int)) and not isinstance(raw_frames, bool) else None
    except ValueError:
        frames = None
    video_duration, audio_duration, counted = _measured_durations(staged, frame_time, video, audio, frames)
    defects: list[str] = []
    if measured is None:
        measured = _source_frame_slots(input_path, keep, fps_num, fps_den)  # refuses a source it cannot measure
    if measured.collision is not None:
        raise _slot_collision_error(measured.collision, fps_num, fps_den)
    if frames is None:
        defects.append("the video frame count could not be measured")
    elif frames != measured.slots:
        defects.append(
            f"the video stream decoded to {frames} frames of the {requested} kept, "
            f"the {measured.slots} their slots hold in their ranges"
        )
    elif video_duration is None:
        defects.append("the video stream duration could not be measured")
    elif abs(video_duration - frames * frame_time) > frame_time:
        defects.append(f"the video stream runs {video_duration:.6f}s, expected {frames * frame_time:.6f}s")
    if has_audio:
        if audio is None:
            defects.append("the audio stream is missing from the output")
        elif audio_duration is None:
            defects.append("the audio stream duration could not be measured")
        else:
            expected = requested * frame_time
            if video_duration is not None:
                expected = min(expected, video_duration)
            rate = _parse_probe_duration(audio.get("sample_rate"))
            tolerance = frame_time + (2048 / rate if rate else frame_time)
            if abs(audio_duration - expected) > tolerance and not counted and rate:
                samples = _decoded_audio_duration(staged, rate)
                if samples is not None:
                    audio_duration = samples
            if abs(audio_duration - expected) > tolerance:
                defects.append(f"the audio stream runs {audio_duration:.6f}s for {expected:.6f}s of video")
    if defects:
        raise MCPVideoError(
            "The frame-cut output failed its exactness check: " + "; ".join(defects),
            error_type="processing_error",
            code="frame_cut_output_mismatch",
        )


def _render_frame_cut_audio(
    staged: str,
    input_path: str,
    video_graph: str,
    keep: list[tuple[int, int]],
    fps_num: int,
    fps_den: int,
    seconds: float,
    on_progress: Callable[[float], None] | None,
) -> None:
    """Render a frame cut that keeps its sound: the video alone, then the audio beside it.

    The cut video is encoded alone to a temporary file, then the audio, cut at the same frame
    times, is muxed in beside the stream-copied video. Encoding both from one filtergraph was
    exact on FFmpeg 6 and 8/9, but on FFmpeg 7.1 the CLI's filtergraph teardown could silently
    drop the final video frame when an audio branch finished the graph (found by running the
    whole suite against pinned FFmpeg 6/7/8); alone, the identical video graph is exact on
    every pinned version.
    """
    progress = StagedProgress(on_progress, 9, 1, names=("filtergraph", "encode"))
    workdir = tempfile.mkdtemp(prefix="kinocut_frame_cut_")
    try:
        video_only = os.path.join(workdir, "video.mp4")
        _run_ffmpeg_with_progress(_frame_cut_video_cmd(input_path, video_only, video_graph), seconds, progress.stage(0))
        rendered = _get_video_stream(_run_ffprobe_json(video_only)) or {}
        video_seconds = _parse_probe_duration(rendered.get("duration"))
        audio_graph = _frame_cut_audio_filter(
            keep, fps_num, fps_den, 1, video_seconds, _audio_clock(_run_ffprobe_json(input_path))
        )
        _run_ffmpeg_with_progress(
            _frame_cut_audio_cmd(video_only, input_path, staged, audio_graph), seconds, progress.stage(1)
        )
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def frame_cut(
    input_path: str,
    keep: list[list[int]],
    fps_num: int,
    fps_den: int,
    frame_count: int | None = None,
    output_path: str | None = None,
    on_progress: Callable[[float], None] | None = None,
) -> EditResult:
    """Keep only the listed half-open source frame ranges and join them into one output.

    Frame-indexed (V01 contract D1): ``keep`` is ``[[start_frame, end_frame), ...]`` in source
    frame indices at ``fps_num/fps_den``; engine times are derived inside, never authored. The
    kept frames lose the gaps before them and keep their own timing, which starts the joined
    timeline at pts 0 (F-V01-1) and holds every frame of a one-frame range (F-V01-2).
    ``frame_count``, when given, is checked against the decoded source frame count so a
    descriptor compiled against other bytes fails closed instead of cutting the wrong frames.
    The first video frame is frame 0 whatever its timestamp, and a track that starts later keeps
    its silence in front of the ranges it precedes.

    With audio the render is two passes (``_render_frame_cut_audio``). The source is measured
    before anything is rendered -- a keep it holds no picture for, or two pictures in one slot,
    refuses there -- and the output is capped at the frames the source holds inside the ranges.
    The staged output is decoded back once and fails closed unless it holds every one of them
    and the audio covers the same time.
    """
    from .engine_probe import probe, probe_exact

    fps_num = _frame_count(fps_num, "fps_num", minimum=1)
    fps_den = _frame_count(fps_den, "fps_den", minimum=1)
    if frame_count is not None:
        frame_count = _frame_count(frame_count, "frame_count", minimum=1)
    keep_ranges = _validate_frame_keep(keep, frame_count)
    input_path = _validate_input_path(input_path)
    output = output_path or _auto_output(input_path, "frame_cut")
    _validate_output_path(output)
    if frame_count is not None:
        exact = probe_exact(input_path)
        if exact.frame_count is not None and exact.frame_count != frame_count:
            raise MCPVideoError(
                f"source decodes to {exact.frame_count} frames, not the declared {frame_count}",
                error_type="validation_error",
                code="frame_count_mismatch",
            )
    has_audio = probe(input_path).audio_codec is not None
    time_base = _video_time_base(input_path)  # the unit the render's select and the measurement both count in
    if time_base is None:
        raise _unmeasurable()
    measured = _measure_frame_cut(input_path, keep_ranges, fps_num, fps_den)
    video_graph = _frame_cut_video_filter(keep_ranges, fps_num, fps_den, time_base, frames=measured.slots)
    total_frames = sum(end - start for start, end in keep_ranges)
    seconds = total_frames * fps_den / fps_num

    def render(staged: str) -> None:
        if has_audio:
            _render_frame_cut_audio(
                staged, input_path, video_graph, keep_ranges, fps_num, fps_den, seconds, on_progress
            )
        else:
            _run_ffmpeg_with_progress(_frame_cut_video_cmd(input_path, staged, video_graph), seconds, on_progress)
        _assert_frame_cut_output(
            staged, input_path, keep_ranges, fps_num=fps_num, fps_den=fps_den, has_audio=has_audio, measured=measured
        )

    return _transactional_edit(output, "frame_cut", render)
