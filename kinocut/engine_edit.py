"""Basic edit operations for the FFmpeg engine."""

from __future__ import annotations

import os
import shutil
import tempfile
from collections.abc import Callable
from typing import Any

from .ffmpeg_helpers import _build_ffmpeg_cmd, _format_ffmpeg_number, _sanitize_ffmpeg_number
from .ffmpeg_helpers import _validate_input_path, _validate_output_path
from .engine_runtime_utils import _build_edit_result, _movflags_args, _transactional_edit
from .engine_runtime_utils import StagedProgress
from .limits import DEFAULT_CRF, DEFAULT_PRESET
from .paths import _auto_output
from .ffmpeg_helpers import _run_ffmpeg, _run_ffmpeg_with_progress
from .errors import CodecError, MCPVideoError, ProcessingError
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
    micros = (total + divisor // 2) // divisor
    micros = max(micros, 0)
    return f"{micros // 1_000_000}.{micros % 1_000_000:06d}"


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


def _frame_cut_video_filter(keep: list[tuple[int, int]], fps_num: int, fps_den: int) -> str:
    """Video half of the frame-cut graph: every kept range trim-selected, then concatenated.

    ``trim`` keeps frames whose pts lie in ``[(k-1/2)/fps, (m-1/2)/fps)``, i.e. source
    frames ``k..m-1``; each part is re-stamped from zero and joined by ``concat``, so the
    output timeline starts at pts 0 with no repeated or dropped head frame (F-V01-1).
    The graph carries no audio: frame_cut renders it alone (see there).
    """
    count = len(keep)
    parts: list[str] = []
    if count > 1:
        outs = "".join(f"[vi{i}]" for i in range(count))
        parts.append(f"[0:v]split={count}{outs}")
    for index, (start, end) in enumerate(keep):
        vsrc = f"vi{index}" if count > 1 else "0:v"
        vstart = "0" if start == 0 else _frame_seconds(2 * start - 1, fps_num, fps_den, scale=2)
        vend = _frame_seconds(2 * end - 1, fps_num, fps_den, scale=2)
        parts.append(f"[{vsrc}]trim=start={vstart}:end={vend},setpts=PTS-STARTPTS[v{index}]")
    if count > 1:
        joined = "".join(f"[v{i}]" for i in range(count))
        parts.append(f"{joined}concat=n={count}:v=1:a=0[vout]")
    else:
        parts[-1] = parts[-1].replace("[v0]", "[vout]")
    return ";".join(parts)


def _frame_cut_audio_filter(keep: list[tuple[int, int]], fps_num: int, fps_den: int, input_index: int) -> str:
    """Audio half of the frame-cut graph: exact frame-time trim per range, then concatenated."""
    count = len(keep)
    parts: list[str] = []
    if count > 1:
        outs = "".join(f"[ai{i}]" for i in range(count))
        parts.append(f"[{input_index}:a]asplit={count}{outs}")
    for index, (start, end) in enumerate(keep):
        asrc = f"ai{index}" if count > 1 else f"{input_index}:a"
        astart = _frame_seconds(start, fps_num, fps_den)
        aend = _frame_seconds(end, fps_num, fps_den)
        parts.append(f"[{asrc}]atrim=start={astart}:end={aend},asetpts=PTS-STARTPTS[a{index}]")
    if count > 1:
        joined = "".join(f"[a{i}]" for i in range(count))
        parts.append(f"{joined}concat=n={count}:v=0:a=1[aout]")
    else:
        parts[-1] = parts[-1].replace("[a0]", "[aout]")
    return ";".join(parts)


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


def frame_cut(
    input_path: str,
    keep: list[list[int]],
    fps_num: int,
    fps_den: int,
    frame_count: int | None = None,
    output_path: str | None = None,
    on_progress: Callable[[float], None] | None = None,
) -> EditResult:
    """Keep only the listed half-open source frame ranges and join them into one CFR output.

    Frame-indexed (V01 contract D1): ``keep`` is ``[[start_frame, end_frame), ...]`` in source
    frame indices at ``fps_num/fps_den``; engine times are derived inside, never authored. The
    joined timeline is re-stamped from zero through the concat filter, which is the
    timestamp-normalised join that fixes F-V01-1 (the stream-copy concat started video one frame
    late). ``frame_count``, when given, is checked against the decoded source frame count so a
    descriptor compiled against other bytes fails closed instead of cutting the wrong frames.

    With audio, the render is two passes: the trimmed video is encoded alone, then the trimmed
    audio is muxed in beside the stream-copied video. Encoding both from one filtergraph was
    exact on FFmpeg 6 and 8/9, but on FFmpeg 7.1 the CLI's filtergraph teardown could silently
    drop the final video frame when an audio branch finished the graph (found by running the
    whole suite against pinned FFmpeg 6/7/8); alone, the identical video graph is exact on
    every pinned version.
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
    video_graph = _frame_cut_video_filter(keep_ranges, fps_num, fps_den)
    total_frames = sum(end - start for start, end in keep_ranges)
    seconds = total_frames * fps_den / fps_num

    def render(staged: str) -> None:
        if not has_audio:
            _run_ffmpeg_with_progress(_frame_cut_video_cmd(input_path, staged, video_graph), seconds, on_progress)
            return
        progress = StagedProgress(on_progress, 9, 1)
        workdir = tempfile.mkdtemp(prefix="kinocut_frame_cut_")
        try:
            video_only = os.path.join(workdir, "video.mp4")
            _run_ffmpeg_with_progress(
                _frame_cut_video_cmd(input_path, video_only, video_graph), seconds, progress.stage(0)
            )
            audio_graph = _frame_cut_audio_filter(keep_ranges, fps_num, fps_den, 1)
            _run_ffmpeg_with_progress(
                _frame_cut_audio_cmd(video_only, input_path, staged, audio_graph), seconds, progress.stage(1)
            )
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

    return _transactional_edit(output, "frame_cut", render)
