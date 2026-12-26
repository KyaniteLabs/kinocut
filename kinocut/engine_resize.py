"""Resize operations for the FFmpeg engine."""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Sequence
from typing import Any

from .bounded_process import run_bounded
from .engine_probe import probe
from .engine_runtime_utils import _build_edit_result, _ffmpeg, _run_video_only, _timed_operation
from .errors import MCPVideoError
from .ffmpeg_helpers import (
    _atomic_output,
    _build_ffmpeg_cmd,
    _run_ffmpeg,
    _run_ffmpeg_with_progress,
    _validate_input_path,
    _validate_output_path,
)
from .models import ASPECT_RATIOS, QUALITY_PRESETS, EditResult, QualityLevel
from .paths import _auto_output
from .validation import _validate_pixel_integer
from .validation_errors import rejected_value

VALID_FIT_MODES = ("crop", "blur", "reframe", "pad")
_REFRAME_SAMPLE_W = 96
_REFRAME_SAMPLE_H = 54
_REFRAME_MAX_FRAMES = 8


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
    """Center the full frame over a scaled, Gaussian-blurred background copy."""
    return (
        "scale='max(2,trunc(iw*sar/2)*2)':ih,setsar=1,"
        "split=2[bg][fg];"
        f"[bg]scale={width}:{height}:force_original_aspect_ratio=increase:force_divisible_by=2,"
        f"crop={width}:{height},gblur=sigma=20,setsar=1[bg_out];"
        f"[fg]scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
        "setsar=1[fg_out];"
        "[bg_out][fg_out]overlay=(W-w)/2:(H-h)/2,setsar=1"
    )


def pad_framing_filter(width: int, height: int) -> str:
    """Fit inside target dimensions with black padding in square-pixel display coordinates."""
    return (
        "scale='max(2,trunc(iw*sar/2)*2)':ih,setsar=1,"
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black,setsar=1"
    )


def _sample_gray_frames(input_path: str, duration: float) -> list[bytes]:
    """Sample small grayscale frames across the clip for content-aware reframe focus."""
    fps_expr = f"{_REFRAME_MAX_FRAMES / max(duration, 0.5):.4f}" if duration > 0 else "2"
    cmd = [
        _ffmpeg(),
        "-v",
        "error",
        "-i",
        input_path,
        "-vf",
        f"fps={fps_expr},scale={_REFRAME_SAMPLE_W}:{_REFRAME_SAMPLE_H},format=gray",
        "-frames:v",
        str(_REFRAME_MAX_FRAMES),
        "-f",
        "rawvideo",
        "pipe:1",
    ]
    proc = run_bounded(cmd, timeout=15, text=False)
    if proc.returncode != 0 or not proc.stdout:
        return []
    frame_bytes = _REFRAME_SAMPLE_W * _REFRAME_SAMPLE_H
    return [proc.stdout[i : i + frame_bytes] for i in range(0, len(proc.stdout) - frame_bytes + 1, frame_bytes)]


def _best_axis_window(scores: list[float], window: int) -> int:
    """Pick the starting offset of the highest-energy window with a gentle center prior."""
    span = len(scores)
    if window >= span or window <= 0:
        return 0
    total = sum(scores)
    if total <= 0:
        return (span - window) // 2
    center = (span - window) / 2.0
    best_idx = int(center)
    best_val = -1.0
    cur = sum(scores[:window])
    for start in range(span - window + 1):
        if start > 0:
            cur += scores[start + window - 1] - scores[start - 1]
        prior = 1.0 - 0.15 * abs(start - center) / max(center, 1.0)
        weighted = cur * prior
        if weighted > best_val:
            best_val = weighted
            best_idx = start
    return best_idx


def _axis_energies(frames: list[bytes], w: int, h: int) -> tuple[list[float], list[float]]:
    """Compute per-column and per-row edge/motion energy with optional NumPy acceleration."""
    try:
        import numpy as np
    except ImportError:
        np = None
    if np is not None:
        arr = np.frombuffer(b"".join(frames), dtype=np.uint8).reshape(len(frames), h, w).astype(np.int32)
        energy = np.zeros_like(arr)
        energy[:, :, 1:] += np.abs(arr[:, :, 1:] - arr[:, :, :-1])
        energy[:, 1:, :] += np.abs(arr[:, 1:, :] - arr[:, :-1, :])
        if len(frames) > 1:
            energy[1:] += 2 * np.abs(arr[1:] - arr[:-1])
        return (
            energy.sum(axis=(0, 1), dtype=np.int64).astype(float).tolist(),
            energy.sum(axis=(0, 2), dtype=np.int64).astype(float).tolist(),
        )
    col_energy = [0.0] * w
    row_energy = [0.0] * h
    for idx, frame in enumerate(frames):
        prev = frames[idx - 1] if idx > 0 else None
        for y in range(h):
            row_off = y * w
            for x in range(w):
                px = frame[row_off + x]
                edge = abs(px - frame[row_off + x - 1]) if x > 0 else 0
                if y > 0:
                    edge += abs(px - frame[row_off - w + x])
                motion = abs(px - prev[row_off + x]) * 2 if prev is not None else 0
                val = float(edge + motion)
                col_energy[x] += val
                row_energy[y] += val
    return col_energy, row_energy


def _estimate_reframe_focus(
    input_path: str,
    duration: float,
    src_w: int,
    src_h: int,
    crop_w: int,
    crop_h: int,
) -> tuple[int, int]:
    """Estimate (crop_x, crop_y) in source pixels by finding peak motion/edge activity."""
    default_x = max(0, (src_w - crop_w) // 2) & ~1
    default_y = max(0, (src_h - crop_h) // 2) & ~1
    try:
        frames = _sample_gray_frames(input_path, duration)
    except MCPVideoError as exc:
        if exc.code in {"process_ownership_unavailable", "process_cleanup_failed"}:
            raise
        return default_x, default_y
    except (OSError, subprocess.SubprocessError):
        return default_x, default_y
    if not frames:
        return default_x, default_y

    w, h = _REFRAME_SAMPLE_W, _REFRAME_SAMPLE_H
    col_energy, row_energy = _axis_energies(frames, w, h)

    if crop_w < src_w:
        win_w = max(1, min(w, round(w * crop_w / src_w)))
        best_col = _best_axis_window(col_energy, win_w)
        crop_x = min(src_w - crop_w, max(0, round(best_col * src_w / w))) & ~1
    else:
        crop_x = default_x
    if crop_h < src_h:
        win_h = max(1, min(h, round(h * crop_h / src_h)))
        best_row = _best_axis_window(row_energy, win_h)
        crop_y = min(src_h - crop_h, max(0, round(best_row * src_h / h))) & ~1
    else:
        crop_y = default_y
    return crop_x, crop_y


def _slice_reframe_for_range(
    plan: Any,
    variant: Any,
    source_start: float,
    source_end: float | None,
) -> tuple[Any, Any, float]:
    """Slice and shift a ReframePlan crop track into clip-relative ``[0, dur]`` when trimmed."""
    if source_start <= 0.0 and source_end is None:
        return plan, variant, 0.0
    end_limit = float("inf") if source_end is None else float(source_end)
    track = variant.crop_track
    in_range = [s for s in track if source_start - 1e-6 <= s.timestamp_seconds <= end_limit + 1e-6]
    if not in_range:
        nearest = min(track, key=lambda s: abs(s.timestamp_seconds - source_start))
        in_range = [nearest]
    shifted = []
    for s in in_range:
        rel_ts = round(max(0.0, s.timestamp_seconds - source_start), 4)
        if shifted and rel_ts <= shifted[-1].timestamp_seconds:
            rel_ts = round(shifted[-1].timestamp_seconds + 1e-3, 4)
        shifted.append(s.model_copy(update={"timestamp_seconds": rel_ts}))
    shifted_cuts = tuple(
        round(cut - source_start, 4) for cut in plan.shot_cuts if source_start < cut <= end_limit + 1e-6
    )
    return (
        plan.model_copy(update={"shot_cuts": shifted_cuts}),
        variant.model_copy(update={"crop_track": tuple(shifted)}),
        0.0,
    )


def _subject_reframe_filter(
    input_path: str,
    info: Any,
    width: int,
    height: int,
    *,
    subject_analysis: Any,
    shot_cuts: Sequence[float],
    source_start: float,
    source_end: float | None,
) -> str | None:
    """Plan and render subject-aware reframe filter graph, returning ``None`` on abstention."""
    try:
        from .visual_intelligence.analysis import analyze_local_subjects
        from .visual_intelligence.models import CropBudget, CropTarget, VisualAnalysisPlan
        from .visual_intelligence.reframe import plan_subject_aware_reframe
        from .visual_intelligence.reframe_render import _build_reframe_filter_graph, _source_start_time

        if subject_analysis is not None:
            vis_plan = VisualAnalysisPlan.model_validate(subject_analysis)
            cuts = tuple(shot_cuts)
        else:
            vis_plan, tracking = analyze_local_subjects(input_path)
            cuts = tracking.shot_cuts

        reframe_plan = plan_subject_aware_reframe(
            analysis=vis_plan,
            targets=(
                CropTarget(
                    target_id="reframe",
                    aspect_width=width,
                    aspect_height=height,
                    output_width=width,
                    output_height=height,
                ),
            ),
            crop_budget=CropBudget(max_subject_loss=0.35, max_source_crop_fraction=0.85),
            min_tracking_confidence=0.45,
            max_center_step=0.25,
            max_pan_velocity=0.5,
            damping=0.6,
            shot_cuts=cuts,
        )
        variant = reframe_plan.variants[0]
        if variant.status == "ready" and variant.crop_track:
            if source_start > 0.0 or source_end is not None:
                reframe_plan, variant, start_time = _slice_reframe_for_range(
                    reframe_plan, variant, source_start, source_end
                )
            else:
                start_time = _source_start_time(input_path)
            return _build_reframe_filter_graph(reframe_plan, variant, info, start_time)
    except MCPVideoError as exc:
        if exc.code in {"process_ownership_unavailable", "process_cleanup_failed"}:
            raise
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    return None


def reframe_framing_filter(
    input_path: str,
    info,
    width: int,
    height: int,
    *,
    focus_x: float | None = None,
    focus_y: float | None = None,
    subject_analysis: Any = None,
    shot_cuts: Sequence[float] = (),
    skip_tracking: bool = False,
    source_start: float = 0.0,
    source_end: float | None = None,
) -> str:
    """Build a subject/activity-focused crop filter filling the target dimensions."""
    src_w = _even_dimension(getattr(info, "display_width", info.width) or info.width)
    src_h = _even_dimension(getattr(info, "display_height", info.height) or info.height)
    if width / height <= src_w / src_h:
        crop_h = src_h
        crop_w = min(src_w, _even_dimension(src_h * width / height))
    else:
        crop_w = src_w
        crop_h = min(src_h, _even_dimension(src_w * height / width))
    if crop_w >= src_w and crop_h >= src_h:
        return crop_framing_filter(width, height)

    if focus_x is not None or focus_y is not None:
        fx = 0.5 if focus_x is None else min(1.0, max(0.0, float(focus_x)))
        fy = 0.5 if focus_y is None else min(1.0, max(0.0, float(focus_y)))
        crop_x = min(src_w - crop_w, max(0, round(fx * src_w - crop_w / 2))) & ~1
        crop_y = min(src_h - crop_h, max(0, round(fy * src_h - crop_h / 2))) & ~1
    else:
        if not skip_tracking:
            tracked = _subject_reframe_filter(
                input_path,
                info,
                width,
                height,
                subject_analysis=subject_analysis,
                shot_cuts=shot_cuts,
                source_start=source_start,
                source_end=source_end,
            )
            if tracked is not None:
                return tracked
        # Fall back to static center ONLY on non-guardian tracking abstention or failure.
        crop_x = max(0, (src_w - crop_w) // 2) & ~1
        crop_y = max(0, (src_h - crop_h) // 2) & ~1
    return (
        "scale='max(2,trunc(iw*sar/2)*2)':ih,setsar=1,"
        f"crop={crop_w}:{crop_h}:{crop_x}:{crop_y},"
        f"scale={width}:{height},setsar=1"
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
    encoder_out: dict[str, str | None] = {}
    with _timed_operation() as timing, _atomic_output(output) as staged:
        args = _build_ffmpeg_cmd(
            input_path,
            output_path=staged,
            video_filter=video_filter,
            audio_codec="copy",
            crf=preset["crf"],
            preset=preset["preset"],
            encoder_out=encoder_out,
        )
        if on_progress is None:
            _run_video_only(_run_ffmpeg, args)
        else:
            _run_video_only(_run_ffmpeg_with_progress, args, duration, on_progress)
        result = _build_edit_result(staged, "resize", timing)
    result.output_path = output
    result.elapsed_ms = timing["elapsed_ms"]
    if encoder_out:
        result.encoder_metadata = encoder_out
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
    focus_x: float | None = None,
    focus_y: float | None = None,
) -> EditResult:
    """Resize a video. Use aspect_ratio for preset sizes (e.g. '9:16').

    When ``fit_mode`` is omitted, vertical targets (``height > width``) default
    to ``"crop"`` so vertical conversions fill the frame without black padding,
    while horizontal/square targets keep ``"pad"``. Supports ``"crop"``,
    ``"blur"`` (original centered over a blurred scaled copy), ``"reframe"``
    (activity-focused crop), and ``"pad"``. ``on_progress`` receives 0-100.
    """
    if fit_mode is not None and fit_mode not in VALID_FIT_MODES:
        raise MCPVideoError(
            "fit_mode must be crop, blur, reframe, or pad",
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

    resolved_fit = fit_mode if fit_mode is not None else ("crop" if h > w else "pad")
    if resolved_fit == "crop":
        vf = crop_framing_filter(w, h)
    elif resolved_fit == "blur":
        vf = blur_framing_filter(w, h)
    elif resolved_fit == "reframe":
        vf = reframe_framing_filter(input_path, info, w, h, focus_x=focus_x, focus_y=focus_y)
    else:
        vf = pad_framing_filter(w, h)

    return render_resize(input_path, output, vf, quality, info.duration, on_progress)
