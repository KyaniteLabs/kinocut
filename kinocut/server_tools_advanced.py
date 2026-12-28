"""Advanced MCP video tool registrations."""

from __future__ import annotations

from .validation_errors import reason
from collections import Counter
import os
import re
from enum import StrEnum
from typing import Any

from mcp.server.mcpserver import Context
from pydantic import StrictFloat, StrictInt, StrictStr

from .engine import (
    _validate_chroma_color,
    apply_filter,
    apply_mask,
    audio_waveform,
    chroma_key,
    compare_quality,
    create_from_images,
    detect_scenes,
    export_frames,
    generate_subtitles,
    hls_segment,
    luma_key,
    normalize_audio,
    overlay_video,
    read_metadata,
    reverse,
    shape_mask,
    split_screen,
    stabilize,
    write_metadata,
)
from .engine import video_batch as _video_batch
from .engine_batch import VALID_BATCH_OPERATIONS
from .engine_composite_layers import composite_layers
from .engine_images import _parse_fps
from .errors import MCPVideoError
from .validation_errors import exception_kind
from .defaults import DEFAULT_LRA_TARGET
from .models import _validate_position
from .limits import MAX_BATCH_SIZE, MAX_EXPORT_FRAMES_FPS, MAX_IMAGE_SEQUENCE_FRAMES
from .server_app import _result, _safe_tool, _validation_error, mcp
from .validation import VALID_LAYOUTS, VALID_PRESETS

from .ffmpeg_helpers import _validate_artifact_location, _validate_input_path
from .output_ledger import owns as owns_output
from .validation_errors import rejected_value

VALID_HLS_QUALITIES = {"low", "medium", "high", "ultra"}
VALID_QUALITY_METRICS = {"psnr", "ssim"}


class CleanupOutcome(StrEnum):
    """What video_cleanup did with one requested path."""

    KEPT = "kept"
    REMOVED = "removed"
    FAILED = "failed"


def _same_file(a: str, b: str) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


_CLEANUP_MANAGED_SUFFIXES = (
    "_trimmed",
    "_resized",
    "_converted",
    "_merged",
    "_filtered",
    "_watermark",
    "_watermarked",
    "_overlay",
    "_preview",
    "_thumbnail",
    "_storyboard",
    "_normalized",
    "_stabilized",
    "_reversed",
    "_cropped",
    "_rotated",
    "_speed",
    "_fade",
    "_export",
)


@mcp.tool()
@_safe_tool
def video_filter(
    input_path: str,
    filter_type: str,
    params: dict[str, Any] | None = None,
    output_path: str | None = None,
    crf: int | None = None,
    preset: str | None = None,
    ctx: Context | None = None,
) -> dict[str, Any]:
    """Apply a visual filter to a video.

    Common presets:
        - blur: params={"radius": 5, "strength": 1}
        - color_preset: params={"preset": "warm"} (warm, cool, vintage, cinematic, noir)

    Args:
        input_path: Absolute path to the input video.
        filter_type: Filter type (blur, sharpen, brightness, contrast, saturation,"
                     " grayscale, sepia, invert, vignette, color_preset, denoise,"
                     " deinterlace, ken_burns, reverb, compressor, pitch_shift,"
                     " noise_reduction).
        params: Optional filter parameters (e.g. radius for blur, preset for color_preset).
        output_path: Where to save the output. Auto-generated if omitted.
        crf: Override CRF value (0-51, lower = better quality). Default 23.
        preset: Override FFmpeg encoding preset (ultrafast, fast, medium, slow, veryslow).
    """
    if crf is not None and not (0 <= crf <= 51):
        return _validation_error(f"crf must be 0-51, got {crf}")
    if preset is not None and preset not in VALID_PRESETS:
        return _validation_error(f"Invalid preset: {rejected_value(preset)}")
    input_path = _validate_input_path(input_path)
    return _result(
        apply_filter(
            input_path,
            filter_type=filter_type,
            params=params,
            output_path=output_path,
            crf=crf,
            preset=preset,
        )
    )


@mcp.tool()
@_safe_tool
def video_luma_key(
    input_path: str,
    threshold: float = 0.5,
    output_path: str | None = None,
    ctx: Context | None = None,
) -> dict[str, Any]:
    """Mask out dark regions based on luminance (brightness).

    Args:
        input_path: Absolute path to the input video.
        threshold: Luminance threshold (0.0-1.0). Pixels darker than this
            become transparent.
        output_path: Where to save the output. Auto-generated if omitted.
    """
    input_path = _validate_input_path(input_path)
    return _result(luma_key(input_path, threshold=threshold, output_path=output_path))


@mcp.tool()
@_safe_tool
def video_shape_mask(
    input_path: str,
    shape: str = "circle",
    output_path: str | None = None,
    feather: int = 0,
    ctx: Context | None = None,
) -> dict[str, Any]:
    """Apply a geometric shape mask to a video.

    Args:
        input_path: Absolute path to the input video.
        shape: Shape to use — "circle", "rounded_rect", or "oval".
        output_path: Where to save the output. Auto-generated if omitted.
        feather: Feather radius in pixels (0 = sharp edges).
    """
    input_path = _validate_input_path(input_path)
    return _result(shape_mask(input_path, shape=shape, output_path=output_path, feather=feather))


@mcp.tool()
@_safe_tool
def video_hls_segment(
    input_path: str,
    output_dir: str | None = None,
    segment_duration: int = 4,
    playlist_name: str = "playlist.m3u8",
    qualities: list[str] | None = None,
    ctx: Context | None = None,
) -> dict[str, Any]:
    """Segment a video into HLS (HTTP Live Streaming) format.

    Args:
        input_path: Absolute path to the input video.
        output_dir: Directory to save segments. Auto-generated if omitted.
        segment_duration: Target segment duration in seconds (default 4).
        playlist_name: Name of the master playlist file.
        qualities: List of quality levels (e.g. ["low", "medium", "high"]).
    """
    if segment_duration <= 0:
        return _validation_error(f"segment_duration must be positive, got {segment_duration}")
    invalid_qualities = [quality for quality in qualities or [] if quality not in VALID_HLS_QUALITIES]
    if invalid_qualities:
        return _validation_error(
            f"qualities must be one of {sorted(VALID_HLS_QUALITIES)}; "
            f"{len(invalid_qualities)} submitted value(s) were not accepted"
        )
    input_path = _validate_input_path(input_path)
    return _result(
        hls_segment(
            input_path,
            output_dir=output_dir,
            segment_duration=segment_duration,
            playlist_name=playlist_name,
            qualities=qualities,
        )
    )


@mcp.tool()
@_safe_tool
def video_reverse(
    input_path: str,
    output_path: str | None = None,
    ctx: Context | None = None,
) -> dict[str, Any]:
    """Reverse video and audio playback so it plays backwards.

    Args:
        input_path: Absolute path to the input video.
        output_path: Where to save the output. Auto-generated if omitted.
    """
    input_path = _validate_input_path(input_path)
    return _result(reverse(input_path, output_path=output_path))


@mcp.tool()
@_safe_tool
def video_chroma_key(
    input_path: str,
    color: str = "0x00FF00",
    similarity: float = 0.01,
    blend: float = 0.0,
    output_path: str | None = None,
    ctx: Context | None = None,
) -> dict[str, Any]:
    """Remove a solid color background (green screen / chroma key).

    Args:
        input_path: Absolute path to the input video.
        color: Color to make transparent in hex format (default green: 0x00FF00).
        similarity: How similar colors need to be to be keyed out (0.0-1.0, default 0.01).
        blend: How much to blend the keyed color (default 0.0).
        output_path: Where to save the output. Auto-generated if omitted.
    """
    input_path = _validate_input_path(input_path)
    _validate_chroma_color(color)
    if not 0 <= similarity <= 1:
        return _validation_error(f"similarity must be between 0 and 1, got {similarity}")
    if not 0 <= blend <= 1:
        return _validation_error(f"blend must be between 0 and 1, got {blend}")
    return _result(chroma_key(input_path, color=color, similarity=similarity, blend=blend, output_path=output_path))


@mcp.tool()
@_safe_tool
def video_normalize_audio(
    input_path: str,
    target_lufs: float = -16.0,
    output_path: str | None = None,
    *,
    lra: float = DEFAULT_LRA_TARGET,
    true_peak_dbtp: float | None = None,
    fade_seconds: float | None = None,
    ctx: Context | None = None,
) -> dict[str, Any]:
    """Normalize audio loudness to a target LUFS level.

    Common presets: -16 (YouTube), -23 (EBU R128/broadcast), -14 (Apple/Spotify).

    Args:
        input_path: Absolute path to the input video.
        target_lufs: Target integrated loudness in LUFS (default -16 for YouTube).
        output_path: Where to save the output. Auto-generated if omitted.
        lra: Target loudness range in LU.
        true_peak_dbtp: Maximum true peak in dBTP; omitted uses the engine default.
        fade_seconds: Boundary fade duration; omitted uses the engine default.
    """
    input_path = _validate_input_path(input_path)
    if not -70 <= target_lufs <= -5:
        return _validation_error(f"target_lufs must be between -70 and -5, got {target_lufs}")
    controls = {}
    if true_peak_dbtp is not None:
        controls["true_peak_dbtp"] = true_peak_dbtp
    if fade_seconds is not None:
        controls["fade_seconds"] = fade_seconds
    return _result(normalize_audio(input_path, target_lufs=target_lufs, lra=lra, output_path=output_path, **controls))


@mcp.tool()
@_safe_tool
def video_overlay(
    background_path: str,
    overlay_path: str,
    position: str | dict = "top-right",
    width: int | None = None,
    height: int | None = None,
    opacity: float = 0.8,
    start_time: float | None = None,
    duration: float | None = None,
    output_path: str | None = None,
    crf: int | None = None,
    preset: str | None = None,
    ctx: Context | None = None,
) -> dict[str, Any]:
    """Picture-in-picture: overlay a video on top of another.

    Args:
        background_path: Absolute path to the background video.
        overlay_path: Absolute path to the overlay video.
        position: Named (top-left, ...), pixels {"x": 100, "y": 50},
            or fractions {"x_pct": 0.5, "y_pct": 0.5}.
        width: Width to scale the overlay to (pixels).
        height: Height to scale the overlay to (pixels).
        opacity: Overlay opacity (0.0 to 1.0).
        start_time: When the overlay appears (seconds).
        duration: How long the overlay is visible (seconds).
        output_path: Where to save the output. Auto-generated if omitted.
        crf: Override CRF value (0-51, lower = better quality). Default 23.
        preset: Override FFmpeg encoding preset (ultrafast, fast, medium, slow, veryslow).
    """
    try:
        _validate_position(position)
    except MCPVideoError as exc:
        return _validation_error(reason(exc))
    if width is not None and width <= 0:
        return _validation_error(f"width must be positive, got {width}")
    if height is not None and height <= 0:
        return _validation_error(f"height must be positive, got {height}")
    if crf is not None and not (0 <= crf <= 51):
        return _validation_error(f"crf must be 0-51, got {crf}")
    if preset is not None and preset not in VALID_PRESETS:
        return _validation_error(f"Invalid preset: {rejected_value(preset)}")
    background_path = _validate_input_path(background_path)
    overlay_path = _validate_input_path(overlay_path)
    if not 0 <= opacity <= 1:
        return _validation_error(f"opacity must be between 0 and 1, got {opacity}")
    return _result(
        overlay_video(
            background_path,
            overlay_path=overlay_path,
            position=position,
            width=width,
            height=height,
            opacity=opacity,
            start_time=start_time,
            duration=duration,
            output_path=output_path,
            crf=crf,
            preset=preset,
        )
    )


@mcp.tool()
@_safe_tool
def video_split_screen(
    left_path: str,
    right_path: str,
    layout: str = "side-by-side",
    output_path: str | None = None,
    ctx: Context | None = None,
) -> dict[str, Any]:
    """Place two videos side by side or top/bottom.

    Args:
        left_path: Absolute path to the first video.
        right_path: Absolute path to the second video.
        layout: Layout type (side-by-side or top-bottom).
        output_path: Where to save the output. Auto-generated if omitted.
    """
    if layout not in VALID_LAYOUTS:
        return _validation_error(
            f"Invalid layout: must be one of {sorted(VALID_LAYOUTS)}, got '{rejected_value(layout)}'"
        )
    left_path = _validate_input_path(left_path)
    right_path = _validate_input_path(right_path)
    return _result(split_screen(left_path, right_path=right_path, layout=layout, output_path=output_path))


@mcp.tool()
@_safe_tool
def video_detect_scenes(
    input_path: str,
    threshold: float = 0.3,
    min_scene_duration: float = 1.0,
) -> dict[str, Any]:
    """Detect scene changes in a video.

    Args:
        input_path: Absolute path to the input video.
        threshold: Scene detection sensitivity (0.0-1.0, lower = more sensitive, default 0.3).
        min_scene_duration: Minimum scene duration in seconds (default 1.0).
    """
    input_path = _validate_input_path(input_path)
    if not 0 <= threshold <= 1:
        return _validation_error(f"threshold must be between 0 and 1, got {threshold}")
    if min_scene_duration <= 0:
        return _validation_error(f"min_scene_duration must be positive, got {min_scene_duration}")
    return _result(detect_scenes(input_path, threshold=threshold, min_scene_duration=min_scene_duration))


@mcp.tool()
@_safe_tool
def video_create_from_images(
    images: list[str] | None = None,
    output_path: str | None = None,
    # Strict members keep JSON true/false from being coerced to 1.0/0.0 before validation.
    fps: StrictInt | StrictFloat | StrictStr = 30.0,
    list_file: str | None = None,
    ctx: Context | None = None,
) -> dict[str, Any]:
    """Create a frame-exact video from a sequence of images.

    Args:
        images: List of absolute paths to image files (in order), at most
            18,000.
        output_path: Where to save the output video. Auto-generated if omitted.
        fps: Frames per second (default 30.0), greater than 0 and at most 60.
             Accepts a positive integer, a decimal, or a rational string such
             as "30000/1001".
        list_file: UTF-8 file with one image path per line (absolute paths
            recommended; relative paths resolve against the server's working
            directory), at most 18,000 entries and 18,432,000 bytes. Mutually
            exclusive with ``images``.
    """
    if images and len(images) > MAX_IMAGE_SEQUENCE_FRAMES:
        return _validation_error(
            f"images accepts at most {MAX_IMAGE_SEQUENCE_FRAMES} paths, got {len(images)}",
            code="too_many_images",
        )
    for _p in images or []:
        _validate_input_path(_p)
    if list_file is not None:
        _validate_input_path(list_file)
    fps_value, _ = _parse_fps(fps)
    if fps_value > MAX_EXPORT_FRAMES_FPS:
        return _validation_error(f"fps must be greater than 0 and at most {MAX_EXPORT_FRAMES_FPS}, got {fps_value}")
    return _result(create_from_images(images, output_path=output_path, fps=fps, list_file=list_file))


@mcp.tool()
@_safe_tool
def video_export_frames(
    input_path: str,
    output_dir: str | None = None,
    fps: float = 1.0,
    format: str = "jpg",
) -> dict[str, Any]:
    """Export frames from a video as individual images.

    Args:
        input_path: Absolute path to the input video.
        output_dir: Directory for extracted frames. Auto-generated if omitted.
        fps: Frames per second to extract (1.0 = 1 frame per second, default 1.0).
        format: Output image format (jpg or png, default jpg).
    """
    if fps <= 0:
        return _validation_error(f"fps must be positive, got {fps}")
    if fps > MAX_EXPORT_FRAMES_FPS:
        return _validation_error(f"FPS {fps} exceeds maximum of {MAX_EXPORT_FRAMES_FPS}", code="fps_too_high")
    input_path = _validate_input_path(input_path)
    return _result(export_frames(input_path, output_dir=output_dir, fps=fps, format=format))


@mcp.tool()
@_safe_tool
def video_generate_subtitles(
    entries: list[dict],
    input_path: str,
    burn: bool = False,
) -> dict[str, Any]:
    """Generate SRT subtitles from text entries and optionally burn into video.

    Args:
        entries: List of subtitle entries with keys: start (float), end (float), text (str).
        input_path: Absolute path to the input video.
        burn: If True, burn subtitles into the video (default False).
    """
    try:
        from .engine_subtitle_generate import _validate_entries

        _validate_entries(entries)
    except MCPVideoError as exc:
        return _validation_error(reason(exc))
    input_path = _validate_input_path(input_path)
    return _result(generate_subtitles(entries, input_path, burn=burn))


@mcp.tool()
@_safe_tool
def video_compare_quality(
    original_path: str,
    distorted_path: str,
    metrics: list[str] | None = None,
) -> dict[str, Any]:
    """Compare video quality between original and processed versions.

    Args:
        original_path: Absolute path to the original/reference video.
        distorted_path: Absolute path to the processed/distorted video.
        metrics: Metrics to compute (default: ['psnr', 'ssim']).
    """
    invalid_metrics = [metric for metric in metrics or [] if metric.lower() not in VALID_QUALITY_METRICS]
    if invalid_metrics:
        return _validation_error(
            f"metrics must be one of {sorted(VALID_QUALITY_METRICS)}; "
            f"{len(invalid_metrics)} submitted value(s) were not accepted"
        )
    original_path = _validate_input_path(original_path)
    distorted_path = _validate_input_path(distorted_path)
    return _result(compare_quality(original_path, distorted_path, metrics=metrics))


@mcp.tool()
@_safe_tool
def video_read_metadata(
    input_path: str,
) -> dict[str, Any]:
    """Read metadata tags from a video/audio file.

    Args:
        input_path: Absolute path to the video or audio file.
    """
    input_path = _validate_input_path(input_path)
    return _result(read_metadata(input_path))


@mcp.tool()
@_safe_tool
def video_write_metadata(
    input_path: str,
    metadata: dict[str, str],
    output_path: str | None = None,
) -> dict[str, Any]:
    """Write metadata tags to a video/audio file.

    Args:
        input_path: Absolute path to the input file.
        metadata: Dict of tag key-value pairs (e.g. {'title': 'My Video', 'artist': 'Me'}).
        output_path: Where to save the output. Auto-generated if omitted.
    """
    input_path = _validate_input_path(input_path)
    return _result(write_metadata(input_path, metadata=metadata, output_path=output_path))


@mcp.tool()
@_safe_tool
def video_stabilize(
    input_path: str,
    smoothing: float = 15,
    zooming: float = 0,
    output_path: str | None = None,
    ctx: Context | None = None,
) -> dict[str, Any]:
    """Stabilize a shaky video using motion vector analysis.

    Args:
        input_path: Absolute path to the input video.
        smoothing: Smoothing strength (default 15, higher = more stable).
        zooming: Zoom percentage to avoid black borders (default 0).
        output_path: Where to save the output. Auto-generated if omitted.
    """
    input_path = _validate_input_path(input_path)
    if smoothing < 0:
        return _validation_error(f"smoothing must be non-negative, got {smoothing}")
    if zooming < 0:
        return _validation_error(f"zooming must be non-negative, got {zooming}")
    return _result(stabilize(input_path, smoothing=smoothing, zooming=zooming, output_path=output_path))


@mcp.tool()
@_safe_tool
def video_apply_mask(
    input_path: str,
    mask_path: str,
    feather: int = 5,
    output_path: str | None = None,
    ctx: Context | None = None,
) -> dict[str, Any]:
    """Apply an image mask to a video with edge feathering.

    Args:
        input_path: Absolute path to the input video.
        mask_path: Absolute path to the mask image (white = visible, black = transparent).
        feather: Feather/blur amount at mask edges in pixels (default 5).
        output_path: Where to save the output. Auto-generated if omitted.
    """
    input_path = _validate_input_path(input_path)
    mask_path = _validate_input_path(mask_path)
    if feather < 0:
        return _validation_error(f"feather must be non-negative, got {feather}")
    return _result(apply_mask(input_path, mask_path=mask_path, feather=feather, output_path=output_path))


@mcp.tool()
@_safe_tool
def video_audio_waveform(
    input_path: str,
    bins: int = 50,
) -> dict[str, Any]:
    """Extract audio waveform data (peaks and silence regions).

    Args:
        input_path: Absolute path to the input video/audio file.
        bins: Number of time segments to analyze (default 50).
    """
    input_path = _validate_input_path(input_path)
    if bins < 1 or bins > 1000:
        return _validation_error(f"bins must be between 1 and 1000, got {bins}")
    return _result(audio_waveform(input_path, bins=bins))


@mcp.tool()
@_safe_tool
def video_batch(
    inputs: list[str],
    operation: str,
    params: dict[str, Any] | None = None,
    output_dir: str | None = None,
    ctx: Context | None = None,
) -> dict[str, Any]:
    """Apply the same operation to multiple video files.

    Args:
        inputs: List of absolute paths to input video files.
        operation: Operation (trim, resize, convert, filter, blur, color_grade,"
                  " watermark, speed, fade, normalize_audio).
        params: Parameters for the operation.
        output_dir: Directory for output files. Auto-generated if omitted.
    """
    if operation not in VALID_BATCH_OPERATIONS:
        return _validation_error(
            f"Unknown operation '{rejected_value(operation)}'. Valid operations: {sorted(VALID_BATCH_OPERATIONS)}",
            code="invalid_operation",
        )
    if len(inputs) > MAX_BATCH_SIZE:
        return _validation_error(
            f"Batch size {len(inputs)} exceeds maximum of {MAX_BATCH_SIZE}", code="batch_too_large"
        )
    return _result(_video_batch(inputs, operation, params, output_dir))


@mcp.tool()
@_safe_tool
def video_cleanup(
    files: list[str],
    keep: list[str] | None = None,
) -> dict[str, Any]:
    """Delete intermediate video files after a workflow.

    Useful for multi-step pipelines that leave temporary outputs.
    Files in ``keep`` are preserved even if listed in ``files``.

    Args:
        files: List of absolute paths to delete.
        keep: List of absolute paths to preserve (optional).
    """
    # Compare resolved paths so "DIR/./a.mp4" and "DIR/a.mp4" are the same file.
    keep_resolved = [os.path.realpath(k) for k in (keep or []) if isinstance(k, str) and "\x00" not in k]
    results: list[dict[str, Any]] = []
    for path in files:
        resolved = os.path.realpath(path) if "\x00" not in path else path
        if any(resolved == k or _same_file(resolved, k) for k in keep_resolved):
            results.append({"path": path, "status": CleanupOutcome.KEPT})
            continue
        try:
            p = _validate_input_path(path)
            # Deletion gets the same protected-location checks as writes.
            _validate_artifact_location(p, "Cleanup target")
            stem = os.path.splitext(os.path.basename(p))[0]
            is_review_card = re.search(r"_review_card(?:_\d+)?$", stem)
            if (
                not stem.startswith("mcp_video_")
                and not stem.endswith(_CLEANUP_MANAGED_SUFFIXES)
                and not is_review_card
            ):
                raise MCPVideoError(
                    "Refusing to delete unmanaged file; only Kinocut-managed intermediate outputs may be cleaned up",
                    error_type="validation_error",
                    code="unsafe_cleanup_path",
                )
            # A Kinocut-looking name is not proof; the file must be one Kinocut wrote.
            if not owns_output(p):
                raise MCPVideoError(
                    "Refusing to delete a file Kinocut did not write; only recorded Kinocut outputs may be cleaned up",
                    error_type="validation_error",
                    code="unsafe_cleanup_path",
                )
            os.remove(p)
            results.append({"path": p, "status": CleanupOutcome.REMOVED})
        except MCPVideoError as e:
            # The error's own serialization is the guarded one: a refusal
            # that names the rule, not the path that was submitted. The
            # message is a string, like every other result in this list.
            results.append({"path": path, "status": CleanupOutcome.FAILED, "error": e.to_dict()["message"]})
        except OSError as e:
            # An OSError's text carries the path it failed on. The kind is
            # what the caller needs; the path is the caller's own anyway.
            results.append({"path": path, "status": CleanupOutcome.FAILED, "error": exception_kind(e)})
    outcomes = Counter(r["status"] for r in results)
    failed = outcomes[CleanupOutcome.FAILED]
    return {
        "success": failed == 0,
        "removed": outcomes[CleanupOutcome.REMOVED],
        "failed": failed,
        "results": results,
    }


@mcp.tool()
@_safe_tool
def video_composite_layers(
    spec_path: str,
    output_path: str | None = None,
    save_layer_plan: str | None = None,
    dry_run: bool = False,
    ctx: Context | None = None,
) -> dict[str, Any]:
    """Composite ordered image/video layers from a JSON spec.

    Supports explicit straight/premultiplied input alpha, opacity, positioning,
    transforms, timing windows, masks/mattes, allowlisted blend modes, rotation,
    and effect-noise routes to named layer/mask/mask-edge streams. Emits a
    deterministic layer-plan receipt; unsupported routes fail closed.
    File sources and masks must resolve inside the spec's directory.

    Args:
        spec_path: Path to a composite-layers JSON spec.
        output_path: Optional destination media path.
        save_layer_plan: Optional JSON path for the resolved layer-plan receipt.
        dry_run: Validate and emit the layer plan without rendering media.
    """
    return _result(
        composite_layers(spec_path, output_path=output_path, save_layer_plan=save_layer_plan, dry_run=dry_run)
    )
