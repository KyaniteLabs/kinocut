"""Basic MCP video tool registrations."""

from __future__ import annotations

from pathlib import PurePath
from typing import Annotated, Any, Literal

from mcp.types import ToolAnnotations
from pydantic import Field

import functools

import anyio
from mcp.server.mcpserver import Context

from .limits import MAX_RESOLUTION, MAX_SPEED_FACTOR, MIN_SPEED_FACTOR, MIN_CRF, MAX_CRF
from .output_policy import read_only
from .server_app import _mcp_progress_reporter, _result, _safe_tool, _validation_error, mcp
from .validation import DURATION_POLICIES, VALID_FORMATS, VALID_PRESETS, VALID_XFADE_TRANSITIONS
from .models import QUALITY_PRESETS
from .ffmpeg_helpers import _validate_input_path
from .review_card import attach_review_card
from .validation_errors import rejected_value


def probe(*args: Any, **kwargs: Any) -> Any:
    from .engine_probe import probe as run_probe

    return run_probe(*args, **kwargs)


def probe_exact(*args: Any, **kwargs: Any) -> Any:
    from .engine_probe import probe_exact as run_probe_exact

    return run_probe_exact(*args, **kwargs)


def trim(*args: Any, **kwargs: Any) -> Any:
    from .engine_edit import trim as run_trim

    return run_trim(*args, **kwargs)


def merge(*args: Any, **kwargs: Any) -> Any:
    from .engine_merge import merge as run_merge

    return run_merge(*args, **kwargs)


def add_text(*args: Any, **kwargs: Any) -> Any:
    from .engine_text import add_text as run_add_text

    return run_add_text(*args, **kwargs)


def add_texts(*args: Any, **kwargs: Any) -> Any:
    from .engine_text import add_texts as run_add_texts

    return run_add_texts(*args, **kwargs)


def add_audio(*args: Any, **kwargs: Any) -> Any:
    from .engine_audio_ops import add_audio as run_add_audio

    return run_add_audio(*args, **kwargs)


def resize(*args: Any, **kwargs: Any) -> Any:
    from .engine_resize import resize as run_resize

    return run_resize(*args, **kwargs)


def convert(*args: Any, **kwargs: Any) -> Any:
    from .engine_convert import convert as run_convert

    return run_convert(*args, **kwargs)


def speed(*args: Any, **kwargs: Any) -> Any:
    from .engine_speed import speed as run_speed

    return run_speed(*args, **kwargs)


ExistingVideoPath = Annotated[
    str,
    Field(description="Absolute path to an existing local video file. The input file is read only."),
]
ExistingAudioPath = Annotated[
    str,
    Field(description="Absolute path to an existing local audio file such as MP3, WAV, M4A, or AAC."),
]
OptionalOutputVideoPath = Annotated[
    str | None,
    Field(
        description="Destination video path. Auto-generated when omitted; an existing supplied path may be overwritten."
    ),
]


@mcp.tool(
    annotations=ToolAnnotations(
        read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False
    )
)
@_safe_tool
@read_only
def video_info(input_path: str, exact: bool = False) -> dict[str, Any]:
    """Probe a video file for metadata. Returns JSON {success, info:{duration, resolution, codec, fps, size, ...}}. Use before any edit to learn the source's dimensions and length.

    Args:
        input_path: Absolute path to the video file.
        exact: Also report decoded frame_count, frame_count_source, r_frame_rate and avg_frame_rate (null when not measurable). Slower: decodes the whole stream.
    """
    input_path = _validate_input_path(input_path)
    info = probe_exact(input_path) if exact else probe(input_path)
    data = info.model_dump()
    data["display_width"] = info.display_width
    data["display_height"] = info.display_height
    data["display_resolution"] = info.display_resolution
    data["aspect_ratio"] = info.aspect_ratio
    return {"success": True, "info": data}


@mcp.tool(
    annotations=ToolAnnotations(
        read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False
    )
)
@_safe_tool
async def video_trim(
    input_path: str,
    start: str | Annotated[float, Field(strict=True)] = "0",
    duration: str | Annotated[float, Field(strict=True)] | None = None,
    end: str | Annotated[float, Field(strict=True)] | None = None,
    output_path: str | None = None,
    accurate: bool = False,
    review: bool = True,
    ctx: Context | None = None,
) -> dict[str, Any]:
    """Cut a segment out of a video by start time and duration or end. Returns JSON {success, output_path} pointing at the rendered clip.

    Args:
        input_path: Absolute path to the input video.
        start: Start timestamp (e.g. '00:02:15') or numeric seconds (e.g. 10.5).
        duration: Duration to keep (e.g. '00:00:30' or '30'). Exclusive with end.
        end: End timestamp. Exclusive with duration.
        output_path: Where to save the trimmed video. Auto-generated if omitted.
        accurate: Ignored: trims re-encode, so they are always frame-accurate.
        review: Also write a review card for the result (default). Reply with the
            returned preview_directive alone on its own line so Hermes Desktop shows it.
    """
    if any(isinstance(value, bool) for value in (start, duration, end)):
        return _validation_error("Trim times must be timestamps or numeric seconds, not booleans")
    input_path = _validate_input_path(input_path)
    run_trim = functools.partial(
        trim,
        input_path,
        start=start,
        duration=duration,
        end=end,
        output_path=output_path,
        accurate=accurate,
        on_progress=_mcp_progress_reporter(ctx),
    )
    result = _result(await anyio.to_thread.run_sync(run_trim))
    return await anyio.to_thread.run_sync(attach_review_card, result, review)


@mcp.tool(
    title="Merge video clips",
    description=(
        "Concatenate two or more video clips, in order, into one rendered file. Returns JSON {success, output_path}."
    ),
    annotations=ToolAnnotations(
        title="Merge video clips",
        read_only_hint=False,
        destructive_hint=True,
        idempotent_hint=False,
        open_world_hint=False,
    ),
)
@_safe_tool
async def video_merge(
    clips: Annotated[
        list[str],
        Field(
            description=(
                "Ordered absolute paths to existing video clips. Provide at least two clips; "
                "inputs are validated and never modified."
            )
        ),
    ],
    output_path: OptionalOutputVideoPath = None,
    transition: Annotated[
        str | None,
        Field(description=("xfade transition for every clip boundary, e.g. fade, dissolve, wipeleft, slideright.")),
    ] = None,
    transitions: Annotated[
        list[str] | None,
        Field(description="Optional per-boundary xfade transitions. Overrides transition when provided."),
    ] = None,
    transition_duration: Annotated[
        float,
        Field(description="Duration in seconds for each transition; must fit inside neighboring clips."),
    ] = 1.0,
    review: bool = True,
    ctx: Context | None = None,
) -> dict[str, Any]:
    """Merge multiple video clips into one rendered output file.

    Merges that re-render (transitions, or clips that need normalizing) stream
    MCP progress notifications so clients can show a live percentage.

    Args:
        clips: Ordered list of absolute paths to existing video clips. Requires at least
            two clips for a meaningful merge; each input path is validated and never modified.
        output_path: Destination for the merged render. Auto-generated if omitted; may be
            overwritten if an existing path is supplied.
        transition: Optional single xfade transition for every clip pair, such as fade,
            dissolve, wipeleft, wiperight, slideleft, or slideright.
        transitions: Optional per-pair transition list. Overrides transition when both
            are provided and should have one entry per gap between clips.
        transition_duration: Duration of each transition in seconds. Must fit inside the
            shortest neighboring clip.
        review: Also write a review card for the result (default). Reply with the
            returned preview_directive alone on its own line so Hermes Desktop shows it.
    """
    if transition is not None and transition not in VALID_XFADE_TRANSITIONS:
        return _validation_error(f"Invalid transition. Must be one of: {', '.join(sorted(VALID_XFADE_TRANSITIONS))}")
    if transitions is not None:
        invalid = sum(1 for t in transitions if not isinstance(t, str) or t not in VALID_XFADE_TRANSITIONS)
        if invalid:
            return _validation_error(
                f"Invalid transition(s): {invalid} of {len(transitions)} are not supported. "
                f"Must be one of: {', '.join(sorted(VALID_XFADE_TRANSITIONS))}"
            )
    for _p in clips:
        _validate_input_path(_p)
    run_merge = functools.partial(
        merge,
        clips,
        output_path=output_path,
        transition=transition,
        transitions=transitions,
        transition_duration=transition_duration,
        on_progress=_mcp_progress_reporter(ctx),
    )
    result = _result(await anyio.to_thread.run_sync(run_merge))
    return await anyio.to_thread.run_sync(attach_review_card, result, review)


@mcp.tool(
    annotations=ToolAnnotations(
        read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False
    )
)
@_safe_tool
def video_add_text(
    input_path: str,
    text: str,
    position: str | dict = "top-center",
    font: str | None = None,
    size: int = 48,
    color: str = "white",
    shadow: bool = True,
    start_time: float | None = None,
    duration: float | None = None,
    output_path: str | None = None,
    crf: int | None = None,
    preset: str | None = None,
    ctx: Context | None = None,
) -> dict[str, Any]:
    """Burn one text element (title, caption, watermark) into a video. Returns JSON {success, output_path}.

    Args:
        input_path: Absolute path to the input video.
        text: Text to overlay.
        position: Named (top-left, top-center, ...), pixels {"x": 100, "y": 50},
            or fractions {"x_pct": 0.5, "y_pct": 0.5}.
        font: Path to font file. Uses system default if omitted.
        size: Font size in pixels.
        color: Text color (CSS color name or hex).
        shadow: Add text shadow for readability.
        start_time: When the text appears (seconds). Null = always visible.
        duration: How long text is visible (seconds). Requires start_time.
        output_path: Where to save the output. Auto-generated if omitted.
        crf: Override CRF value (0-51, lower = better quality). Default 23.
        preset: Override FFmpeg encoding preset (ultrafast, fast, medium, slow, veryslow).
    """
    if crf is not None and not (MIN_CRF <= crf <= MAX_CRF):
        return _validation_error(f"crf must be {MIN_CRF}-{MAX_CRF}, got {crf}")
    if preset is not None and preset not in VALID_PRESETS:
        return _validation_error(f"Invalid preset: {rejected_value(preset)}")
    input_path = _validate_input_path(input_path)
    if size < 8 or size > 500:
        return _validation_error(f"Font size must be between 8 and 500, got {size}")
    return _result(
        add_text(
            input_path,
            text=text,
            position=position,
            font=font,
            size=size,
            color=color,
            shadow=shadow,
            start_time=start_time,
            duration=duration,
            output_path=output_path,
            crf=crf,
            preset=preset,
        )
    )


@mcp.tool()
@_safe_tool
def video_add_texts(
    input_path: str,
    texts: list[dict],
    output_path: str | None = None,
    crf: int | None = None,
    preset: str | None = None,
    auto_layout: bool = True,
    ctx: Context | None = None,
) -> dict[str, Any]:
    """Overlay multiple text elements on a video in a single FFmpeg pass.

    Returns JSON {success, output_path}. Use when one video needs several captions at once.
    Pass input_path as the source video and texts as a list of overlay dicts (text plus optional position/size/color/timing).

    Args:
        input_path: Absolute path to the input video.
        texts: List of text overlay dicts. Each dict may contain:
            - text (str, required)
            - position (str|dict, default "center")
            - font (str, optional)
            - size (int, default 48)
            - color (str, default "white")
            - shadow (bool, default True)
            - start_time (float, optional)
            - duration (float, optional)
        output_path: Where to save the output. Auto-generated if omitted.
        crf: Override CRF value (0-51, lower = better quality). Default 23.
        preset: Override FFmpeg encoding preset (ultrafast, fast, medium, slow, veryslow).
        auto_layout: Automatically distribute vertically stacked texts at the
            same named position. Default True.
    """
    if crf is not None and not (MIN_CRF <= crf <= MAX_CRF):
        return _validation_error(f"crf must be {MIN_CRF}-{MAX_CRF}, got {crf}")
    if preset is not None and preset not in VALID_PRESETS:
        return _validation_error(f"Invalid preset: {rejected_value(preset)}")
    input_path = _validate_input_path(input_path)
    if not texts:
        return _validation_error("texts list cannot be empty")
    for i, t in enumerate(texts):
        size = t.get("size", 48)
        if size < 8 or size > 500:
            return _validation_error(f"Font size must be between 8 and 500, got {size} at index {i}")
    return _result(
        add_texts(
            input_path,
            texts=texts,
            output_path=output_path,
            crf=crf,
            preset=preset,
            auto_layout=auto_layout,
        )
    )


@mcp.tool(
    title="Add or mix video audio",
    description=(
        "Add, replace, or mix an audio track into a video and render a new file; the sources are only read. "
        "Returns JSON {success, output_path}."
    ),
    annotations=ToolAnnotations(
        title="Add or mix video audio",
        read_only_hint=False,
        destructive_hint=True,
        idempotent_hint=False,
        open_world_hint=False,
    ),
)
@_safe_tool
def video_add_audio(
    video_path: ExistingVideoPath,
    audio_path: ExistingAudioPath,
    volume: Annotated[
        float,
        Field(description="Audio gain from 0.0 to 2.0, where 1.0 preserves original loudness."),
    ] = 1.0,
    fade_in: Annotated[
        float,
        Field(description="Non-negative fade-in duration in seconds applied to the inserted audio."),
    ] = 0.0,
    fade_out: Annotated[
        float,
        Field(description="Non-negative fade-out duration in seconds applied near the inserted audio end."),
    ] = 0.0,
    mix: Annotated[
        bool,
        Field(
            description="True mixes the new audio with existing video audio; false replaces the original audio track."
        ),
    ] = False,
    start_time: Annotated[
        float | None,
        Field(description="Optional start offset in seconds where the inserted audio begins."),
    ] = None,
    output_path: OptionalOutputVideoPath = None,
    duration_policy: Annotated[
        str,
        Field(
            description="How to reconcile audio and video length: keep_video (default, preserves the "
            "full video/outro), pad_audio, loop_audio, trim_audio, or shortest (may trim the outro)."
        ),
    ] = "keep_video",
    ctx: Context | None = None,
) -> dict[str, Any]:
    """Add, replace, or mix an audio track into a video.

    Args:
        video_path: Absolute path to the existing video file. The input file is read only.
        audio_path: Absolute path to the existing audio file, such as MP3, WAV, M4A, or AAC.
        volume: Audio gain from 0.0 to 2.0, where 1.0 keeps original loudness.
        fade_in: Non-negative fade-in duration in seconds applied to the inserted audio.
        fade_out: Non-negative fade-out duration in seconds applied near the inserted audio end.
        mix: True mixes the new audio with existing video audio; False replaces the
            video's original audio track.
        start_time: Optional start offset in seconds for the inserted audio.
        output_path: Destination video path. Auto-generated if omitted; may be overwritten
            if an existing path is supplied.
    """
    video_path = _validate_input_path(video_path)
    audio_path = _validate_input_path(audio_path)
    if not 0 <= volume <= 2.0:
        return _validation_error(f"volume must be between 0.0 and 2.0, got {volume}")
    if fade_in is not None and fade_in < 0:
        return _validation_error(f"fade_in must be non-negative, got {fade_in}")
    if fade_out is not None and fade_out < 0:
        return _validation_error(f"fade_out must be non-negative, got {fade_out}")
    if duration_policy not in DURATION_POLICIES:
        # Never echo the raw (possibly hostile) value back into a public error.
        return _validation_error(f"duration_policy must be one of {DURATION_POLICIES}", code="invalid_duration_policy")
    result = _result(
        add_audio(
            video_path,
            audio_path=audio_path,
            volume=volume,
            fade_in=fade_in,
            fade_out=fade_out,
            mix=mix,
            start_time=start_time,
            output_path=output_path,
            duration_policy=duration_policy,
        )
    )
    from .receipts_ai_video import attach_add_audio_receipt

    return attach_add_audio_receipt(result, duration_policy)


@mcp.tool()
@_safe_tool
def video_resize(
    input_path: str,
    width: int | None = None,
    height: int | None = None,
    aspect_ratio: str | None = None,
    quality: str = "high",
    output_path: str | None = None,
    ctx: Context | None = None,
) -> dict[str, Any]:
    """Resize a video or change its aspect ratio. Returns JSON {success, output_path}. Use to fit a video to target dimensions or a preset ratio. Pass input_path as the source video (e.g. from video_info) and either width/height or aspect_ratio to define the target.

    Args:
        input_path: Absolute path to the input video.
        width: Target width in pixels. Use with height.
        height: Target height in pixels. Use with width.
        aspect_ratio: Preset aspect ratio (16:9, 9:16, 1:1, 4:3, 4:5, 21:9). Overrides width/height.
        quality: Quality preset (low, medium, high, ultra).
        output_path: Where to save the output. Auto-generated if omitted.
    """
    if width is not None and width > MAX_RESOLUTION:
        return _validation_error(
            f"Width {width} exceeds maximum resolution of {MAX_RESOLUTION}", code="resolution_too_high"
        )
    if width is not None and width <= 0:
        return _validation_error(f"Width must be positive, got {width}")
    if height is not None and height > MAX_RESOLUTION:
        return _validation_error(
            f"Height {height} exceeds maximum resolution of {MAX_RESOLUTION}", code="resolution_too_high"
        )
    if height is not None and height <= 0:
        return _validation_error(f"Height must be positive, got {height}")
    input_path = _validate_input_path(input_path)
    return _result(
        resize(
            input_path,
            width=width,
            height=height,
            aspect_ratio=aspect_ratio,
            quality=quality,
            output_path=output_path,
            on_progress=_mcp_progress_reporter(ctx),
        )
    )


@mcp.tool(
    title="Convert video format",
    description=(
        "Transcode a video into a different container or codec (mp4, webm, gif, mov, ...). "
        "Returns JSON {success, output_path}. Use for format conversion; prefer video_export for delivery presets. "
        "Set format or provide a destination ending in .mp4, .webm, .gif, or .mov. "
        "Long renders stream MCP progress."
    ),
    annotations=ToolAnnotations(
        title="Convert video format",
        read_only_hint=False,
        destructive_hint=True,
        idempotent_hint=False,
        open_world_hint=False,
    ),
)
@_safe_tool
async def video_convert(
    input_path: ExistingVideoPath,
    format: Annotated[
        str | None,
        Field(description="Target format: mp4, webm, gif, mov, hevc, av1, or prores. Defaults based on output_path."),
    ] = None,
    quality: Annotated[
        str,
        Field(description="Encoding quality preset: low, medium, high, or ultra."),
    ] = "high",
    output_path: OptionalOutputVideoPath = None,
    ctx: Context | None = None,
    two_pass: bool = False,
    target_bitrate: int | None = None,
    fps: Annotated[
        float | None,
        Field(description="Optional target frame rate in fps (e.g. 24, 29.97, 30, 60)."),
    ] = None,
    audio_disposition: Annotated[
        Literal["preserve", "mute", "remove"],
        Field(
            description="Audio track handling: preserve (keep audio), mute (silence audio stream), or remove (strip audio)."
        ),
    ] = "preserve",
) -> dict[str, Any]:
    """Convert a video to a different format, codec, frame rate, or audio disposition.

    Use ``video_convert`` when you need to change the container, codec, frame rate
    (``fps``), or audio stream handling (``audio_disposition``: ``preserve``, ``mute``,
    or ``remove``). For final delivery with quality tuning, prefer :func:`video_export`.
    Long renders stream MCP progress notifications so clients can show a live percentage.

    Args:
        input_path: Absolute path to the existing input video. The source is read only.
        format: Target output format. Choose mp4, webm, gif, mov, hevc, av1, or
            prores. If omitted, infer mp4, webm, gif, or mov from the output
            extension and use mp4 when there is no matching extension.
        quality: Encoding quality preset. Supported values come from QUALITY_PRESETS:
            low, medium, high, and ultra.
        output_path: Destination video path. Auto-generated if omitted; may be overwritten
            if an existing path is supplied.
        two_pass: Encode in two passes (mp4 or mov); requires target_bitrate.
        target_bitrate: Target video bitrate in kbps for two-pass encoding.
        fps: Optional target frame rate in frames per second (0 < fps <= 240).
        audio_disposition: How to handle the audio stream: preserve (default),
            mute (retain a silent audio stream), or remove (strip audio).
    """
    if format is None:
        extension = PurePath(output_path or "").suffix.lower().removeprefix(".")
        format = extension if extension in {"mp4", "webm", "gif", "mov"} else "mp4"
    if format not in VALID_FORMATS:
        return _validation_error(f"Invalid format: {rejected_value(format)}. Must be one of {sorted(VALID_FORMATS)}")
    if quality not in QUALITY_PRESETS:
        return _validation_error(
            f"Invalid quality: {rejected_value(quality)}. Must be one of {sorted(QUALITY_PRESETS)}"
        )
    from .engine_convert import VALID_AUDIO_DISPOSITIONS, _validate_convert_options

    _validate_convert_options(format, quality, two_pass, target_bitrate, fps=fps, audio_disposition=audio_disposition)
    if audio_disposition not in VALID_AUDIO_DISPOSITIONS:
        return _validation_error(
            f"Invalid audio_disposition: {rejected_value(audio_disposition)}. Must be one of {list(VALID_AUDIO_DISPOSITIONS)}"
        )
    input_path = _validate_input_path(input_path)
    run_convert = functools.partial(
        convert,
        input_path,
        format=format,
        quality=quality,
        output_path=output_path,
        on_progress=_mcp_progress_reporter(ctx),
        two_pass=two_pass,
        target_bitrate=target_bitrate,
        fps=fps,
        audio_disposition=audio_disposition,
    )
    return _result(await anyio.to_thread.run_sync(run_convert))


@mcp.tool(
    title="Change video speed",
    description=(
        "Render a new video with playback speed changed; the source video is left unchanged. "
        "Returns JSON {success, output_path}. Use for slow-motion or fast-forward effects. "
        "Pass input_path as the source video and factor as the multiplier (below 1.0 slows, above 1.0 speeds up)."
    ),
    annotations=ToolAnnotations(
        title="Change video speed",
        read_only_hint=False,
        destructive_hint=True,
        idempotent_hint=False,
        open_world_hint=False,
    ),
)
@_safe_tool
def video_speed(
    input_path: ExistingVideoPath,
    factor: Annotated[
        float,
        Field(description="Playback speed multiplier. 2.0 is double speed, 0.5 is half speed, and 1.0 is unchanged."),
    ] = 1.0,
    output_path: OptionalOutputVideoPath = None,
    ctx: Context | None = None,
) -> dict[str, Any]:
    """Change video playback speed and render a new output file.

    Args:
        input_path: Absolute path to the existing input video. The source is read only.
        factor: Speed multiplier within the configured allowed range. 2.0 is 2x
            faster, 0.5 is half-speed slow motion, and 1.0 means no speed change.
        output_path: Destination video path. Auto-generated if omitted; may be overwritten
            if an existing path is supplied.
    """
    if not (MIN_SPEED_FACTOR <= factor <= MAX_SPEED_FACTOR):
        return _validation_error(
            f"Speed factor {factor} out of range [{MIN_SPEED_FACTOR}, {MAX_SPEED_FACTOR}]", code="speed_out_of_range"
        )
    input_path = _validate_input_path(input_path)
    return _result(speed(input_path, factor=factor, output_path=output_path))


@mcp.tool()
@_safe_tool
@read_only
def search_tools(query: str) -> dict[str, Any]:
    """Find registered MCP tools by name, keyword, or a supported task phrase.

    Returns JSON {success, query, count, tools:[{name, description, required_params}]}.
    Use to find the right tool for a task without reading every description. Pass query
    with a term such as blur, resize, subtitle, audio, or trim, or a task such as
    "remove filler words", "resume render", or "keep face in frame". Exact names
    rank first. Discovery describes contracts, not installed backend availability.

    Args:
        query: Search term — e.g. "blur", "resize", "subtitle", "audio", "trim".
    """
    from .tool_discovery import discover_tools
    from .tool_registry import discovery_catalog

    # Discovery is deliberately the opt-in expansion path.  It may import
    # hidden tool families to read their existing schemas, then restores the
    # active MCP surface before returning the result.
    return discover_tools(query, discovery_catalog())
