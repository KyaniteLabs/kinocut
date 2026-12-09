"""Resize operations for the FFmpeg engine."""

from __future__ import annotations

from collections.abc import Callable

from .ffmpeg_helpers import _atomic_output, _build_ffmpeg_cmd
from .ffmpeg_helpers import _validate_input_path, _validate_output_path
from .engine_probe import probe
from .engine_runtime_utils import _build_edit_result, _run_video_only, _timed_operation
from .paths import _auto_output
from .ffmpeg_helpers import _run_ffmpeg, _run_ffmpeg_with_progress
from .errors import MCPVideoError
from .models import ASPECT_RATIOS, QUALITY_PRESETS, EditResult, QualityLevel
from .validation import _validate_pixel_integer
from .validation_errors import rejected_value


def _even_dimension(value: float) -> int:
    """Round to the nearest even integer — yuv420p/libx264 reject odd dimensions."""
    return max(2, round(value / 2) * 2)


def _validate_dimension(value: int | None, name: str) -> None:
    if value is not None:
        _validate_pixel_integer(value, name, minimum=1)


def _resize_dimensions(info, width: int | None, height: int | None, aspect_ratio: str | None) -> tuple[int, int]:
    _validate_dimension(width, "width")
    _validate_dimension(height, "height")
    if aspect_ratio:
        if not isinstance(aspect_ratio, str) or aspect_ratio not in ASPECT_RATIOS:
            raise MCPVideoError(
                f"Unknown aspect ratio: {rejected_value(aspect_ratio)}. Available: {', '.join(ASPECT_RATIOS)}",
                error_type="input_error",
                code="invalid_aspect_ratio",
            )
        w, h = ASPECT_RATIOS[aspect_ratio]
    elif width is not None and height is not None:
        w, h = width, height
        if w % 2 or h % 2:
            raise MCPVideoError(
                "Explicit resize width and height must be even for the video encoder",
                error_type="validation_error",
                code="invalid_parameter",
            )
    elif width is not None:
        display_w, display_h = getattr(info, "display_width", info.width), getattr(info, "display_height", info.height)
        w, h = _even_dimension(width), _even_dimension(width * display_h / display_w)
    elif height is not None:
        display_w, display_h = getattr(info, "display_width", info.width), getattr(info, "display_height", info.height)
        w, h = _even_dimension(height * display_w / display_h), _even_dimension(height)
    else:
        raise MCPVideoError(
            "resize requires width+height, aspect_ratio, or single dimension",
            error_type="validation_error",
            code="invalid_parameter",
        )
    _validate_dimension(w, "resolved width")
    _validate_dimension(h, "resolved height")
    return w, h


def crop_framing_filter(width: int, height: int) -> str:
    """Center crop to the target in square-pixel display coordinates."""
    return (
        "scale='max(2,trunc(iw*sar/2)*2)':ih,setsar=1,"
        f"scale={width}:{height}:force_original_aspect_ratio=increase:force_divisible_by=2,"
        f"crop={width}:{height},setsar=1"
    )


def blur_framing_filter(width: int, height: int) -> str:
    """Fill mismatched frames with a blurred background behind the centered foreground."""
    return (
        "scale='max(2,trunc(iw*sar/2)*2)':ih,setsar=1,split[bg][fg];"
        f"[bg]scale={width}:{height}:force_original_aspect_ratio=increase:force_divisible_by=2,"
        f"crop={width}:{height},boxblur=20:5[bg];"
        f"[fg]scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2[fg];"
        "[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1"
    )


def render_resize(
    input_path: str,
    output: str,
    video_filter: str,
    quality: QualityLevel,
    duration: float,
    on_progress: Callable[[float], None] | None,
) -> EditResult:
    """Encode an already assembled framing filter into a validated output path."""
    preset = QUALITY_PRESETS[quality]
    with _timed_operation() as timing, _atomic_output(output) as staged:
        args = _build_ffmpeg_cmd(
            input_path,
            output_path=staged,
            video_filter=video_filter,
            audio_codec="copy",
            crf=preset["crf"],
            preset=preset["preset"],
        )
        if on_progress is None:
            _run_video_only(_run_ffmpeg, args)
        else:
            _run_video_only(_run_ffmpeg_with_progress, args, duration, on_progress)
        result = _build_edit_result(staged, "resize", timing)
    result.output_path = output
    result.elapsed_ms = timing["elapsed_ms"]
    return result


def resize(
    input_path: str,
    width: int | None = None,
    height: int | None = None,
    aspect_ratio: str | None = None,
    quality: QualityLevel = "high",
    output_path: str | None = None,
    on_progress: Callable[[float], None] | None = None,
    *,
    fit_mode: str | None = None,
    fill_mode: str | None = None,
) -> EditResult:
    """Resize a video. Use aspect_ratio for preset sizes (e.g. '9:16').

    Supports ``fill_mode`` in ``("crop", "blur", "reframe", "pad")`` (and legacy
    ``fit_mode`` in ``("pad", "crop")``). Converting landscape sources into vertical
    portrait targets defaults to ``"crop"`` (full-frame fill, no black letterbox bands)
    unless ``pad`` is explicitly requested.
    """
    if fit_mode is not None and fit_mode not in ("pad", "crop"):
        raise MCPVideoError("fit_mode must be pad or crop", error_type="validation_error", code="invalid_parameter")
    if fill_mode is not None and fill_mode not in ("crop", "blur", "reframe", "pad"):
        raise MCPVideoError(
            "fill_mode must be crop, blur, reframe, or pad",
            error_type="validation_error",
            code="invalid_parameter",
        )
    input_path = _validate_input_path(input_path)

    info = probe(input_path)
    if info.width == 0 or info.height == 0:
        raise MCPVideoError(
            "Cannot resize: video has zero dimensions",
            error_type="processing_error",
            code="invalid_input",
        )

    w, h = _resize_dimensions(info, width, height, aspect_ratio)
    if not isinstance(quality, str) or quality not in QUALITY_PRESETS:
        raise MCPVideoError("Unknown resize quality preset", error_type="validation_error", code="invalid_parameter")
    output = output_path or _auto_output(input_path, f"{w}x{h}")
    _validate_output_path(output)

    src_w = getattr(info, "display_width", info.width)
    src_h = getattr(info, "display_height", info.height)
    effective_mode = fill_mode or fit_mode
    if effective_mode is None:
        # Never black-pad landscape sources into vertical targets by default.
        effective_mode = "crop" if (src_w > src_h and h > w) else "pad"

    if effective_mode in ("crop", "reframe"):
        vf = crop_framing_filter(w, h)
    elif effective_mode == "blur":
        vf = blur_framing_filter(w, h)
    else:
        vf = (
            "scale='max(2,trunc(iw*sar/2)*2)':ih,setsar=1,"
            f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
            f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black,setsar=1"
        )

    return render_resize(input_path, output, vf, quality, info.duration, on_progress)
