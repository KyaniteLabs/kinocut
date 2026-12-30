"""Merge operations for the FFmpeg engine."""

from __future__ import annotations

import logging
import math
import os
import shutil
import tempfile
import warnings as _warnings
from collections.abc import Callable
from fractions import Fraction

from .defaults import (
    DEFAULT_AUDIO_CHANNELS,
    DEFAULT_CRF,
    DEFAULT_FPS,
    DEFAULT_MERGE_CLOCK_TOLERANCE_SECONDS,
    DEFAULT_PRESET,
    DEFAULT_SAMPLE_RATE,
)
from .engine_probe import get_duration, probe, probe_many
from .stream_clock import _GAP_REPAIR, _audio_clock, _audio_range_filter
from .engine_runtime_utils import (
    _build_edit_result,
    _get_audio_stream,
    _has_audio,
    _movflags_args,
    _quality_args,
    _timed_operation,
)
from .paths import _auto_output
from .ffmpeg_helpers import _atomic_output, _build_ffmpeg_cmd, _open_staged_writer, _run_ffmpeg
from .ffmpeg_helpers import _run_command, _run_ffprobe_json
from .ffmpeg_helpers import _run_ffmpeg_with_progress
from .errors import InputFileError, MCPVideoError
from .ffmpeg_helpers import _escape_ffmpeg_filter_value, _validate_input_path, _validate_output_path
from .limits import FFPROBE_TIMEOUT, MAX_PICTURE_RATE_FPS, MIN_PICTURE_RATE_FPS
from .merge_guardrails import validate_merge_compatibility
from .models import EditResult
from .validation_errors import rejected_value
from .validation import VALID_XFADE_TRANSITIONS

logger = logging.getLogger(__name__)

Progress = Callable[[float], None]


def _render(args: list[str], seconds: float, on_progress: Progress | None) -> None:
    """Run one FFmpeg render, reporting its percent complete when asked."""
    if on_progress is None:
        _run_ffmpeg(args)
    else:
        _run_ffmpeg_with_progress(args, seconds, on_progress)


def _stage(
    on_progress: Progress | None, done: float, span: float, total: float, stage: str | None = None
) -> Progress | None:
    """Map one render's 0-100 onto its weighted slice of the whole merge."""
    if on_progress is None or total <= 0:
        return None
    send_stage = bool(stage and getattr(on_progress, "_kinocut_accepts_message", False))

    def report(percent: float) -> None:
        mapped = min(100.0, (done + span * percent / 100.0) / total * 100.0)
        on_progress(mapped, stage) if send_stage else on_progress(mapped)  # type: ignore[call-arg]

    return report


_MP4_COPY_VIDEO_CODECS = frozenset({"h264", "hevc", "mpeg4"})


def _even_dim(value: int) -> int:
    """Round up to a positive even dimension for yuv420p/libx264."""
    return max(2, value + (value % 2))


def _normalize_clips(
    clips: list[str],
    infos: list,
    target_w: int,
    target_h: int,
    tmpdir: str,
    on_progress: Progress | None = None,
    done: float = 0.0,
    total: float = 0.0,
) -> list[str]:
    """Normalize clips to common resolution, codec, fps, SAR, rotation, and audio rate.

    Relies uniformly on FFmpeg autorotate (never double-rotates via manual transpose).
    Each clip is laid out from its first video frame, and its audio is read from that frame on the
    clock the render uses, so a track that starts after the picture keeps its silence in front
    instead of running early by its delay, and one that starts before it is cut to the frame. The
    render maps the first video and audio streams, the ones that clock was measured from, rather
    than letting FFmpeg choose by channels or bitrate.
    Returns list of normalized clip paths inside *tmpdir*.
    """
    target_w = _even_dim(target_w)
    target_h = _even_dim(target_h)
    working: list[str] = []
    for i, clip in enumerate(clips):
        norm_path = os.path.join(tmpdir, f"clip_{i:04d}.mp4")
        info = infos[i]
        # FFmpeg autorotates display-matrix clips (+90, -90, 180, 270) on decode;
        # normalize SAR to square pixels first, then aspect-fit into even target bounds.
        vf_parts = [
            "scale=trunc(iw*sar/2)*2:trunc(ih/2)*2",
            "setsar=1",
            f"scale={target_w}:{target_h}:force_original_aspect_ratio=decrease",
            f"pad={target_w}:{target_h}:(ow-iw)/2:(oh-ih)/2",
            "setsar=1",
            "setpts=PTS-STARTPTS",
        ]
        seconds = info.duration if on_progress is not None else 0.0
        audio_filter = None
        maps = ["-map", "0:v:0"]
        data = _run_ffprobe_json(clip)
        if _has_audio(data):
            maps += ["-map", "0:a:0"]
            if getattr(info, "audio_codec", None) is not None:
                vdur = _video_stream_duration(clip) or (
                    float(info.duration) if getattr(info, "duration", None) else None
                )
                if vdur is not None and vdur > 0:
                    vdur_us = round(vdur * 1_000_000)
                    _, lead, rate = _audio_clock(data)
                    audio_filter = f"asetpts=PTS-STARTPTS,{_audio_range_filter(0, vdur_us, lead, rate)}"
        _render(
            _build_ffmpeg_cmd(
                clip,
                output_path=norm_path,
                video_filter=",".join(vf_parts),
                audio_filter=audio_filter,
                crf=DEFAULT_CRF,
                preset=DEFAULT_PRESET,
                extra=[
                    *maps,
                    "-pix_fmt",
                    "yuv420p",
                    "-r",
                    str(DEFAULT_FPS),
                    "-ar",
                    str(DEFAULT_SAMPLE_RATE),
                    "-ac",
                    str(DEFAULT_AUDIO_CHANNELS),
                ],
                movflags=False,
            ),
            seconds,
            _stage(on_progress, done, seconds, total, "normalize"),
        )
        done += seconds
        working.append(norm_path)
    return working


def _merge_single_clip(clip: str, output_path: str | None) -> EditResult:
    """Fast path for single-clip merge: copy or remux to output."""
    output = output_path or _auto_output(clip, "merged")
    _validate_output_path(output)
    input_ext = os.path.splitext(clip)[1].lower()
    output_ext = os.path.splitext(output)[1].lower()
    with _atomic_output(output) as staged:
        if output_path is not None and input_ext != output_ext:
            _run_ffmpeg(["-i", clip, "-c", "copy", *_movflags_args(staged), staged])
        else:
            with open(clip, "rb") as source, _open_staged_writer(staged) as destination:
                shutil.copyfileobj(source, destination)
        result = _build_edit_result(staged, "merge", {"elapsed_ms": 0.0})
    return result.model_copy(update={"output_path": output})


def _video_stream_duration(clip: str) -> float | None:
    from .engine_media_timeline import _picture_extent
    from .ffmpeg_helpers import _run_ffprobe_json

    try:
        return _picture_extent(clip, _run_ffprobe_json(clip))[1]
    except MCPVideoError:
        return None


def _fill_missing_duration(clip: str, info):
    """Populate missing container duration from video tags/packets (e.g. live Matroska)."""
    if (getattr(info, "duration", 0.0) or 0.0) > 0:
        return info
    measured = _video_stream_duration(clip)
    if measured is not None and measured > 0 and hasattr(info, "model_copy"):
        return info.model_copy(update={"duration": measured})
    return info


def _resolve_merge_infos(clips: list[str], infos: list | None) -> list:
    raw_infos = probe_many(clips, probe_fn=probe) if (infos is None or len(infos) != len(clips)) else infos
    return [_fill_missing_duration(c, info) for c, info in zip(clips, raw_infos, strict=True)]


def _stream_float(value: object) -> float | None:
    if not isinstance(value, (int, float, str)) or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except ValueError:
        return None
    return parsed if math.isfinite(parsed) else None


def _base_frame_rate(stream: dict) -> Fraction | None:
    """A stream's declared base rate as an exact fraction, or None when it is not a sane rate."""
    try:
        rate = Fraction(str(stream.get("r_frame_rate")))
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    if not (MIN_PICTURE_RATE_FPS <= float(rate) <= MAX_PICTURE_RATE_FPS):
        return None
    return rate


def _concat_needs_restamp(clips: list[str], *, use_video_duration: bool) -> tuple[bool, bool | None, Fraction | None]:
    """Return ``(needs_restamp, has_audio, base_rate)`` for clips about to be concatenated.

    ``needs_restamp`` when clips carry non-zero start_time or AAC priming; ``base_rate`` is the
    one base frame rate every clip declares (None when they differ or it is not sane), for the
    restamp render to stamp the joined picture at. ``has_audio`` is None when a probe failed or
    came back malformed: the audio topology is unknown, and the caller must not treat that as
    video-only — it falls back to FFmpeg's default stream selection.
    """
    from .ffmpeg_helpers import _run_ffprobe_json

    if not clips or not all(os.path.isfile(clip) for clip in clips):
        return False, False, None
    needs_restamp = False
    has_audio: bool | None = False
    aac_clips = 0
    video_rates: set[Fraction] = set()
    for clip in clips:
        try:
            data = _run_ffprobe_json(clip)
        except MCPVideoError as exc:
            if exc.code in {"process_ownership_unavailable", "process_cleanup_failed"}:
                raise
            return False, None, None
        except Exception:
            return False, None, None
        streams = data.get("streams") if isinstance(data, dict) else None
        if not isinstance(streams, list):
            return False, None, None
        fmt = data.get("format") if isinstance(data, dict) else None
        if isinstance(fmt, dict):
            fmt_start = _stream_float(fmt.get("start_time"))
            if fmt_start is not None and abs(fmt_start) > 1e-4:
                needs_restamp = True
        video_dur: float | None = None
        clip_audio: list[dict] = []
        for stream in streams:
            if not isinstance(stream, dict):
                continue
            stype = stream.get("codec_type")
            if stype not in {"video", "audio"}:
                continue
            start_val = _stream_float(stream.get("start_time"))
            if start_val is not None and abs(start_val) > 1e-4:
                needs_restamp = True
            if stype == "video" and video_dur is None:
                video_dur = _stream_float(stream.get("duration"))
                rate = _base_frame_rate(stream)
                if rate is not None:
                    video_rates.add(rate)
            elif stype == "audio":
                has_audio = True
                clip_audio.append(stream)
        if any(a_stream.get("codec_name") == "aac" for a_stream in clip_audio):
            aac_clips += 1
        if not use_video_duration and video_dur is not None:
            for a_stream in clip_audio:
                if a_stream.get("codec_name") == "aac":
                    a_dur = _stream_float(a_stream.get("duration"))
                    if a_dur is not None and abs(a_dur - video_dur) > 1e-4:
                        needs_restamp = True
    # FFmpeg's concat demuxer injects a 1024-sample AAC priming offset (~21.3 ms
    # at 48 kHz) into MP4 edit lists even when each trimmed AAC input starts at 0.
    if len(clips) >= 2 and aac_clips >= 2:
        needs_restamp = True
    return needs_restamp, has_audio, next(iter(video_rates)) if len(video_rates) == 1 else None


def _concat_clips(clips: list[str], output: str, tmpdir: str, *, use_video_duration: bool = False) -> None:
    """Concatenate clips using FFmpeg concat demuxer, re-stamping non-zero start_time.

    Both renders map the streams the clip clock is measured from — the joined input's first
    video and audio, as ``_normalize_clips`` does — instead of letting FFmpeg choose a track
    by its channel count and keep the rest beside it. When the pre-join probe cannot say
    whether the clips carry audio, the topology is unknown, not video-only: the render passes
    no explicit maps and FFmpeg's default stream selection chooses, as it did before the
    explicit maps existed.
    """
    concat_file = os.path.join(tmpdir, "concat.txt")
    with open(concat_file, "w") as f:
        for clip in clips:
            abs_path = os.path.abspath(clip).replace("\\", "\\\\").replace("'", "'\\''")
            f.write(f"file '{abs_path}'\n")
            if use_video_duration:
                vdur = _video_stream_duration(clip)
                if vdur is not None:
                    f.write(f"duration {vdur:.6f}\n")
    needs_restamp, has_audio, base_rate = _concat_needs_restamp(clips, use_video_duration=use_video_duration)
    maps = ["-map", "0:v:0"]
    if has_audio is None:
        maps = []
    elif has_audio:
        maps += ["-map", "0:a:0"]
    if needs_restamp:
        video_filter = "setpts=PTS-STARTPTS"
        if base_rate is not None:
            # FFmpeg 7.1 hands the muxer re-stamped frames with no duration and its MP4 muxer
            # then drops the last sample; stamping the clips' shared base rate keeps every frame.
            video_filter += f",fps={base_rate.numerator}/{base_rate.denominator}"
        args = [
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            concat_file,
            *maps,
            "-vf",
            video_filter,
        ]
        if has_audio:
            args.extend(["-af", _GAP_REPAIR])
        args.extend(["-c:v", "libx264", "-preset", "veryfast", "-crf", str(DEFAULT_CRF), "-pix_fmt", "yuv420p"])
        if has_audio:
            args.extend(["-c:a", "aac", "-aac_tns", "0"])
        args.extend([*_movflags_args(output), output])
        _run_ffmpeg(args)
        return
    _run_ffmpeg(["-f", "concat", "-safe", "0", "-i", concat_file, *maps, "-c", "copy", *_movflags_args(output), output])


def _emit_merge_guardrails(infos: list, transition_duration: float, has_transitions: bool) -> None:
    """Emit pre-merge compatibility guardrail warnings."""
    try:
        merge_warnings = validate_merge_compatibility(
            infos,
            transition_duration=transition_duration if has_transitions else 0.0,
        )
        for w in merge_warnings:
            _warnings.warn(f"[MERGE GUARDRAIL] {w}", stacklevel=2)
    except MCPVideoError:
        raise
    except Exception as e:
        message = f"[MERGE GUARDRAIL] Could not validate merge compatibility: {e}"
        logger.warning(message, exc_info=True)
        _warnings.warn(message, stacklevel=2)


def _first_audio_leaves_the_picture_end(clip: str, picture_end: float) -> bool:
    """Whether the first audio track ends with the picture, when no duration is reported.

    One bounded packet read around the picture's end, never the whole packet list: a
    three-hour recording's audio packets are megabytes. Each packet is judged by its
    end (timestamp plus duration), never by its start: a Matroska PCM block can open
    a tenth of a second before the read window and still close at the picture's end.
    Sound that stops, or keeps going, more than DEFAULT_MERGE_CLOCK_TOLERANCE_SECONDS
    from the picture's end leaves the picture clock; a read that cannot say keeps
    today's pass-through.
    """
    tolerance = DEFAULT_MERGE_CLOCK_TOLERANCE_SECONDS
    probe_span = max(2 * tolerance, 1.0)
    window = f"{max(picture_end - probe_span, 0.0):.6f}%{picture_end + probe_span:.6f}"
    try:
        result = _run_command(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "a:0",
                "-read_intervals",
                window,
                "-show_entries",
                "packet=pts_time,duration_time,flags",
                "-of",
                "csv=p=0",
                clip,
            ],
            timeout=FFPROBE_TIMEOUT,
        )
    except Exception:
        return False
    ends: list[float] = []
    for line in (result.stdout or "").splitlines():
        fields = line.split(",")
        if len(fields) < 3 or "D" in fields[2]:
            continue
        stamp, span = _stream_float(fields[0]), _stream_float(fields[1])
        if stamp is not None:
            ends.append(stamp + (span if span is not None else 0.0))
    if not ends:
        return True
    latest = max(ends)
    return latest >= picture_end + tolerance or latest < picture_end - tolerance


def _leaves_the_picture_clock(clip: str) -> bool:
    """True when a clip's audio does not start with its picture or end with it, on the file's clock.

    Copying such a clip into a merge keeps sound that plays before its first frame or runs
    past the picture's end, so it must be normalized like any other clip instead. A stream
    the probe cannot place keeps today's pass-through, and an AAC frame of priming
    (DEFAULT_MERGE_CLOCK_TOLERANCE_SECONDS) is not an offset. A container that outlasts the
    picture's end means some stream does — a second audio track, a track whose duration the
    header does not report, or, with no audio at all, subtitles that run long — so the
    container is judged before any clip without audio, or without a reported audio
    duration, takes its return; a track with no reported duration is measured around the
    picture's end with one bounded packet read, never the whole packet list.
    """
    from .engine_media_timeline import _picture_extent
    from .ffmpeg_helpers import _run_ffprobe_json

    try:
        data = _run_ffprobe_json(clip)
    except MCPVideoError:
        return False
    if _has_audio(data):
        _, lead, _ = _audio_clock(data)
        if abs(lead) > DEFAULT_MERGE_CLOCK_TOLERANCE_SECONDS * 1_000_000:
            return True
    try:
        picture_start, picture_extent = _picture_extent(clip, data)
    except MCPVideoError:
        return False
    picture_end = picture_start + picture_extent
    fmt = data.get("format") if isinstance(data.get("format"), dict) else {}
    fmt_start = _stream_float(fmt.get("start_time"))
    fmt_duration = _stream_float(fmt.get("duration"))
    if fmt_duration is not None:
        container_end = (fmt_start if fmt_start is not None else 0.0) + fmt_duration
        if container_end - picture_end > DEFAULT_MERGE_CLOCK_TOLERANCE_SECONDS:
            return True
    if not _has_audio(data):
        return False
    audio = _get_audio_stream(data) or {}
    audio_start, audio_extent = _stream_float(audio.get("start_time")), _stream_float(audio.get("duration"))
    if audio_start is None or audio_extent is None:
        return _first_audio_leaves_the_picture_end(clip, picture_end)
    return abs(audio_start + audio_extent - picture_end) > DEFAULT_MERGE_CLOCK_TOLERANCE_SECONDS


def _normalize_needs(infos: list) -> tuple[bool, bool]:
    """Return (needs_normalize, mixed_audio) for clips about to be merged."""
    audio_flags = [i.audio_codec is not None for i in infos]
    # Mixed audio presence breaks both the concat demuxer and the xfade audio
    # graph (it would reference an [i:a] pad that does not exist).
    mixed_audio = any(audio_flags) and not all(audio_flags)
    rotations = {getattr(i, "normalized_rotation", (getattr(i, "rotation", 0) or 0) % 360) for i in infos}
    sars = {getattr(i, "sar_ratio", Fraction(1, 1)) for i in infos}
    audio_channels = {getattr(i, "audio_channels", None) for i in infos if getattr(i, "audio_channels", None)}
    pix_fmts = {getattr(i, "pix_fmt", None) for i in infos if getattr(i, "pix_fmt", None)}
    has_vfr = any(bool(getattr(i, "is_vfr", False)) for i in infos)
    has_non_square_sar = any(sar != 1 for sar in sars)
    has_odd_dims = any(
        (
            getattr(i, "display_width", getattr(i, "width", 0)) % 2 != 0
            or getattr(i, "display_height", getattr(i, "height", 0)) % 2 != 0
        )
        for i in infos
    )
    differs = (
        len({i.display_resolution for i in infos}) > 1
        or len({i.codec for i in infos}) > 1
        or len({round(i.fps, 2) for i in infos}) > 1
        or len({i.audio_codec for i in infos if i.audio_codec}) > 1
        or len({i.audio_sample_rate for i in infos if i.audio_sample_rate}) > 1
        or len(rotations) > 1
        or has_non_square_sar
        or len(audio_channels) > 1
        or len(pix_fmts) > 1
        or has_vfr
        or has_odd_dims
    )
    return differs or mixed_audio, mixed_audio


def _transition_types(transition: str | None, transitions: list[str] | None, n_clips: int) -> list[str] | None:
    if transitions:
        return list(transitions)
    if transition:
        return [transition] * (n_clips - 1)
    return None


def _render_seconds(
    infos: list, needs_normalize: bool, has_transitions: bool, transition_duration: float, on_progress: Progress | None
) -> tuple[float, float]:
    """Seconds each render stage covers, to weight progress by seconds rendered.

    Each normalized clip counts its full length; the transition render's output
    is shorter by the overlaps. Both are 0 when nobody listens for progress.
    """
    clip_seconds = sum(i.duration for i in infos) if on_progress is not None else 0.0
    normalize_seconds = clip_seconds if needs_normalize else 0.0
    transition_seconds = max(clip_seconds - (len(infos) - 1) * transition_duration, 0.0) if has_transitions else 0.0
    return normalize_seconds, transition_seconds


def merge(
    clips: list[str],
    output_path: str | None = None,
    transition: str | None = None,
    transitions: list[str] | None = None,
    transition_duration: float = 1.0,
    infos: list | None = None,
    on_progress: Progress | None = None,
) -> EditResult:
    """Merge multiple clips into one video. Auto-normalizes if needed.

    Args:
        clips: List of video file paths.
        output_path: Output file path.
        transition: Single transition type for all clip pairs (backward compat).
        transitions: Per-pair transition types (one per boundary; if shorter, the last repeats).
        transition_duration: Duration of each transition in seconds.
        infos: Optional pre-probed clip metadata. When omitted, each clip is probed.
        on_progress: Called with the whole merge's percent complete (0-100). Only renders
            report: a stream-copy join finishes too fast to need it.
    """
    if not clips:
        raise InputFileError("", "No clips provided for merge")
    if len(clips) == 1:
        return _merge_single_clip(_validate_input_path(clips[0]), output_path)

    clips = [_validate_input_path(c) for c in clips]
    infos = _resolve_merge_infos(clips, infos)

    # --- Guardrails: pre-merge compatibility ---
    has_transitions = bool(transition or transitions)
    _emit_merge_guardrails(infos, transition_duration, has_transitions)
    # --- End guardrails ---

    needs_normalize, mixed_audio = _normalize_needs(infos)
    if not needs_normalize:
        needs_normalize = any(_leaves_the_picture_clock(clip) for clip in clips)
    target_w = _even_dim(max(i.display_width for i in infos))
    target_h = _even_dim(max(i.display_height for i in infos))

    with _timed_operation() as timing:
        tmpdir = tempfile.mkdtemp(prefix="mcp_video_")
        try:
            source_clips = _add_silent_audio(clips, infos, tmpdir) if mixed_audio else list(clips)

            transition_types = _transition_types(transition, transitions, len(clips))
            normalize_seconds, transition_seconds = _render_seconds(
                infos, needs_normalize, bool(transition_types), transition_duration, on_progress
            )
            total_seconds = normalize_seconds + transition_seconds

            if needs_normalize:
                working_clips = _normalize_clips(
                    source_clips, infos, target_w, target_h, tmpdir, on_progress, 0.0, total_seconds
                )
            else:
                working_clips = source_clips

            output = output_path or _auto_output(clips[0], "merged")
            _validate_output_path(output)

            with _atomic_output(output) as staged:
                if transition_types:
                    _merge_with_transitions(
                        working_clips,
                        staged,
                        transition_types,
                        transition_duration,
                        _stage(on_progress, normalize_seconds, transition_seconds, total_seconds, "filtergraph"),
                        transition_seconds,
                    )
                else:
                    _concat_clips(working_clips, staged, tmpdir, use_video_duration=needs_normalize)
                result = _build_edit_result(staged, "merge", timing)
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)

    result.output_path = output
    result.elapsed_ms = timing["elapsed_ms"]
    return result


def _add_silent_audio(clips: list[str], infos: list, tmpdir: str) -> list[str]:
    """Give audio-less clips a silent track so every clip has the same stream layout."""
    sample_rate = next((i.audio_sample_rate for i in infos if i.audio_sample_rate), DEFAULT_SAMPLE_RATE)
    working: list[str] = []
    for idx, (clip, info) in enumerate(zip(clips, infos, strict=True)):
        if info.audio_codec is not None:
            working.append(clip)
            continue
        silent_path = os.path.join(tmpdir, f"silent_{idx:04d}.mp4")
        can_copy_video = (getattr(info, "codec", "") or "").lower() in _MP4_COPY_VIDEO_CODECS
        video_args = (
            ["-c:v", "copy"]
            if can_copy_video
            else [
                "-vf",
                r"pad=iw+mod(iw\,2):ih+mod(ih\,2)",
                "-c:v",
                "libx264",
                *_quality_args(),
                "-pix_fmt",
                "yuv420p",
            ]
        )
        _run_ffmpeg(
            [
                "-i",
                clip,
                "-f",
                "lavfi",
                "-i",
                f"anullsrc=channel_layout=stereo:sample_rate={sample_rate}",
                "-shortest",
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                *video_args,
                "-c:a",
                "aac",
                silent_path,
            ]
        )
        working.append(silent_path)
    return working


def _compute_xfade_offsets(clips: list[str], pairs: int, transition_duration: float) -> list[float]:
    """Compute cumulative xfade offset for each clip pair."""
    offsets: list[float] = []
    cumulative = 0.0
    for i in range(pairs):
        clip_dur = _video_stream_duration(clips[i]) or get_duration(clips[i])
        if transition_duration >= clip_dur:
            raise MCPVideoError(
                f"Transition duration ({transition_duration}s) must be less than "
                f"clip {i + 1} duration ({clip_dur:.1f}s)",
                code="transition_too_long",
            )
        cumulative += clip_dur - transition_duration
        offsets.append(cumulative)
    return offsets


def _build_xfade_video_filter(
    n: int,
    pairs: int,
    transition_types: list[str],
    offsets: list[float],
    transition_duration: float,
    *,
    fps: float = DEFAULT_FPS,
) -> str:
    """Build the xfade video filter chain string with per-pair transition types."""
    # Normalize PTS origin, timebase, and constant frame rate on every input so
    # xfade never fails on differing stream timebases (e.g. 1/30 vs 1/90000).
    safe_fps = _escape_ffmpeg_filter_value(f"{fps:g}")
    filter_parts: list[str] = [f"[{i}:v]setpts=PTS-STARTPTS,settb=AVTB,fps={safe_fps}[xv{i}]" for i in range(n)]
    labels: list[str] = [f"xv{i}" for i in range(n)]
    for i in range(pairs):
        in1 = labels[i]
        in2 = labels[i + 1]
        out = f"xt{i}" if i < pairs - 1 else "vout"
        xfade_type = transition_types[i].replace("-", "")
        # Validate here too, not only at the MCP tool layer — the Python client
        # and CLI reach this engine directly with unchecked strings.
        if xfade_type not in VALID_XFADE_TRANSITIONS:
            raise MCPVideoError(
                f"Invalid transition: expected one of {', '.join(sorted(VALID_XFADE_TRANSITIONS))}, "
                f"got {rejected_value(transition_types[i])}",
                error_type="validation_error",
                code="invalid_transition",
            )
        safe_xfade = _escape_ffmpeg_filter_value(xfade_type)
        safe_offset = _escape_ffmpeg_filter_value(f"{offsets[i]:.3f}")
        safe_duration = _escape_ffmpeg_filter_value(f"{transition_duration:.3f}")
        filter_parts.append(
            f"[{in1}][{in2}]xfade=transition={safe_xfade}:offset={safe_offset}:duration={safe_duration}[{out}]"
        )
        labels[i + 1] = out
    return ";".join(filter_parts)


def _build_acrossfade_audio_filter(n: int, pairs: int, transition_duration: float) -> str:
    """Build the acrossfade audio filter chain string."""
    # Crossfade audio with acrossfade so it overlaps by the SAME duration the
    # video xfade overlaps. The old code concatenated audio at full length while
    # xfade shortened the video timeline by transition_duration per transition,
    # so audio ran longer than video and A/V drift accumulated with each cut.
    audio_labels = [f"{i}:a" for i in range(n)]
    audio_parts: list[str] = []
    for i in range(pairs):
        a_out = f"at{i}" if i < pairs - 1 else "aout"
        audio_parts.append(f"[{audio_labels[i]}][{audio_labels[i + 1]}]acrossfade=d={transition_duration:.3f}[{a_out}]")
        audio_labels[i + 1] = a_out
    return ";".join(audio_parts)


def _run_transition_merge(
    clips: list[str],
    output: str,
    filter_complex: str,
    map_args: list[str],
    has_audio: bool,
    on_progress: Progress | None = None,
    seconds: float = 0.0,
) -> None:
    """Run the final FFmpeg merge command with or without audio."""
    if has_audio:
        _render(
            _build_ffmpeg_cmd(
                *clips,
                output_path=output,
                crf=DEFAULT_CRF,
                preset=DEFAULT_PRESET,
                extra=[
                    "-filter_complex",
                    filter_complex,
                    *map_args,
                    "-pix_fmt",
                    "yuv420p",
                ],
            ),
            seconds,
            on_progress,
        )
    else:
        _render(
            _build_ffmpeg_cmd(
                *clips,
                output_path=output,
                audio_codec=None,
                crf=DEFAULT_CRF,
                preset=DEFAULT_PRESET,
                extra=[
                    "-an",
                    "-filter_complex",
                    filter_complex,
                    *map_args,
                    "-pix_fmt",
                    "yuv420p",
                ],
            ),
            seconds,
            on_progress,
        )


def _merge_with_transitions(
    clips: list[str],
    output: str,
    transition_types: list[str],
    transition_duration: float,
    on_progress: Progress | None = None,
    seconds: float = 0.0,
) -> None:
    """Merge clips with xfade transitions between them.

    Args:
        transition_types: One transition type per clip pair (len = len(clips)-1).
            If shorter, the last type is repeated.
    """
    n = len(clips)
    if n < 2:
        _run_ffmpeg(["-i", clips[0], "-c", "copy", output])
        return

    # Pad transition_types if shorter than clip pairs
    pairs = n - 1
    if len(transition_types) < pairs:
        last = transition_types[-1] if transition_types else "fade"
        transition_types = transition_types + [last] * (pairs - len(transition_types))

    offsets = _compute_xfade_offsets(clips, pairs, transition_duration)
    clip_infos = probe_many(clips, probe_fn=probe)
    target_fps = clip_infos[0].fps if clip_infos and clip_infos[0].fps > 0 else float(DEFAULT_FPS)
    filter_str = _build_xfade_video_filter(n, pairs, transition_types, offsets, transition_duration, fps=target_fps)

    # Audio: only include if clips have audio streams
    has_audio = any(info.audio_codec is not None for info in clip_infos)
    if has_audio:
        audio_filter = _build_acrossfade_audio_filter(n, pairs, transition_duration)
        filter_complex = f"{filter_str};{audio_filter}"
        map_args = ["-map", "[vout]", "-map", "[aout]"]
    else:
        filter_complex = filter_str
        map_args = ["-map", "[vout]"]

    _run_transition_merge(clips, output, filter_complex, map_args, has_audio, on_progress, seconds)
