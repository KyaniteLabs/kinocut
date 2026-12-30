"""Transition-graph construction and rendering helpers for video merges."""

from __future__ import annotations

from collections.abc import Callable

from .defaults import DEFAULT_CRF, DEFAULT_FPS, DEFAULT_PRESET
from .engine_probe import get_duration, probe, probe_many
from .errors import MCPVideoError
from .ffmpeg_helpers import _build_ffmpeg_cmd, _escape_ffmpeg_filter_value, _run_ffmpeg, _run_ffmpeg_with_progress
from .validation import VALID_XFADE_TRANSITIONS
from .validation_errors import rejected_value

Progress = Callable[..., None]


def _render_transition(args: list[str], seconds: float, on_progress: Progress | None) -> None:
    if on_progress is None:
        _run_ffmpeg(args)
    else:
        _run_ffmpeg_with_progress(args, seconds, on_progress)


def _compute_xfade_offsets(
    clips: list[str],
    pairs: int,
    transition_duration: float,
    *,
    video_stream_duration_fn: Callable[[str], float | None],
) -> list[float]:
    """Compute cumulative xfade offset for each clip pair."""
    offsets: list[float] = []
    cumulative = 0.0
    for i in range(pairs):
        clip_dur = video_stream_duration_fn(clips[i]) or get_duration(clips[i])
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
    extra = ["-filter_complex", filter_complex, *map_args, "-pix_fmt", "yuv420p"]
    if has_audio:
        _render_transition(
            _build_ffmpeg_cmd(*clips, output_path=output, crf=DEFAULT_CRF, preset=DEFAULT_PRESET, extra=extra),
            seconds,
            on_progress,
        )
    else:
        _render_transition(
            _build_ffmpeg_cmd(
                *clips,
                output_path=output,
                audio_codec=None,
                crf=DEFAULT_CRF,
                preset=DEFAULT_PRESET,
                extra=["-an", *extra],
            ),
            seconds,
            on_progress,
        )


def merge_with_transitions(
    clips: list[str],
    output: str,
    transition_types: list[str],
    transition_duration: float,
    on_progress: Progress | None = None,
    seconds: float = 0.0,
    *,
    video_stream_duration_fn: Callable[[str], float | None],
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

    pairs = n - 1
    if len(transition_types) < pairs:
        last = transition_types[-1] if transition_types else "fade"
        transition_types = transition_types + [last] * (pairs - len(transition_types))

    offsets = _compute_xfade_offsets(
        clips, pairs, transition_duration, video_stream_duration_fn=video_stream_duration_fn
    )
    clip_infos = probe_many(clips, probe_fn=probe)
    target_fps = clip_infos[0].fps if clip_infos and clip_infos[0].fps > 0 else float(DEFAULT_FPS)
    filter_str = _build_xfade_video_filter(n, pairs, transition_types, offsets, transition_duration, fps=target_fps)

    has_audio = any(info.audio_codec is not None for info in clip_infos)
    if has_audio:
        audio_filter = _build_acrossfade_audio_filter(n, pairs, transition_duration)
        filter_complex = f"{filter_str};{audio_filter}"
        map_args = ["-map", "[vout]", "-map", "[aout]"]
    else:
        filter_complex = filter_str
        map_args = ["-map", "[vout]"]

    _run_transition_merge(clips, output, filter_complex, map_args, has_audio, on_progress, seconds)
