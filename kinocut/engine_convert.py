"""Format conversion operation for the FFmpeg engine."""

from __future__ import annotations

import math
import os
import shutil
import tempfile
from collections.abc import Callable
from typing import Literal

from .defaults import DEFAULT_AUDIO_BITRATE
from .engine_probe import probe
from .engine_runtime_utils import (
    StagedProgress,
    _generate_thumbnail_base64,
    _movflags_args,
    _transactional_edit,
)
from .paths import (
    _auto_output,
)
from .ffmpeg_helpers import (
    _run_ffmpeg,
    _run_ffmpeg_with_progress,
    _sanitize_ffmpeg_number,
)
from .ffmpeg_helpers import _validate_input_path, _validate_output_path
from .errors import MCPVideoError
from .validation_errors import rejected_value
from .models import QUALITY_PRESETS, EditResult, ExportFormat, QualityLevel
from .validation import VALID_FORMATS


AudioDisposition = Literal["preserve", "mute", "remove"]
VALID_AUDIO_DISPOSITIONS: tuple[str, ...] = ("preserve", "mute", "remove")
MAX_CONVERT_FPS = 240.0


def convert(
    input_path: str,
    format: ExportFormat = "mp4",
    quality: QualityLevel = "high",
    output_path: str | None = None,
    on_progress: Callable[[float], None] | None = None,
    two_pass: bool = False,
    target_bitrate: int | None = None,
    fps: float | None = None,
    audio_disposition: AudioDisposition = "preserve",
) -> EditResult:
    """Convert a video to a different format (e.g. mp4 → webm, mp4 → gif).

    Use this when you need to change the container or codec.  For final
    delivery with quality tuning, prefer :func:`export_video`.
    """
    input_path = _validate_input_path(input_path)
    _validate_convert_options(format, quality, two_pass, target_bitrate, fps=fps, audio_disposition=audio_disposition)
    preset = QUALITY_PRESETS[quality]
    ext_map = {"hevc": ".mp4", "av1": ".webm", "prores": ".mov"}
    ext = ext_map.get(format, f".{format}") if not format.startswith(".") else format
    output = output_path or _auto_output(input_path, format, ext=ext)
    _validate_output_path(output)
    input_info = probe(input_path)
    has_audio = bool(input_info.audio_stream_count > 0 or input_info.audio_codec)

    def render(staged: str) -> None:
        if two_pass and target_bitrate is not None:
            _convert_two_pass(
                input_path,
                staged,
                target_bitrate,
                preset["preset"],
                fps=fps,
                audio_disposition=audio_disposition,
                has_audio=has_audio,
                duration=input_info.duration,
            )
        elif format == "mp4":
            _convert_mp4(
                input_path,
                staged,
                preset,
                input_info.duration,
                on_progress,
                target_bitrate,
                fps=fps,
                audio_disposition=audio_disposition,
                has_audio=has_audio,
            )
        elif format == "webm":
            _convert_webm(
                input_path,
                staged,
                preset,
                input_info.duration,
                on_progress,
                target_bitrate,
                fps=fps,
                audio_disposition=audio_disposition,
                has_audio=has_audio,
            )
        elif format == "mov":
            _convert_mov(
                input_path,
                staged,
                preset,
                input_info.duration,
                on_progress,
                target_bitrate,
                fps=fps,
                audio_disposition=audio_disposition,
                has_audio=has_audio,
            )
        elif format == "gif":
            _convert_gif(input_path, staged, quality, input_info.duration, on_progress, fps=fps)
        elif format == "hevc":
            _convert_hevc(
                input_path,
                staged,
                preset,
                input_info.duration,
                on_progress,
                target_bitrate,
                fps=fps,
                audio_disposition=audio_disposition,
                has_audio=has_audio,
            )
        elif format == "av1":
            _convert_av1(
                input_path,
                staged,
                preset,
                input_info.duration,
                on_progress,
                target_bitrate,
                fps=fps,
                audio_disposition=audio_disposition,
                has_audio=has_audio,
            )
        elif format == "prores":
            _convert_prores(
                input_path,
                staged,
                preset,
                input_info.duration,
                on_progress,
                fps=fps,
                audio_disposition=audio_disposition,
                has_audio=has_audio,
            )

    return _transactional_edit(
        output,
        "convert",
        render,
        build_result=lambda staged: _convert_result(staged, format, encoder_metadata=_format_encoder_metadata(format)),
    )


def _validate_convert_options(
    format: str,
    quality: str,
    two_pass: bool,
    target_bitrate: int | None,
    *,
    fps: float | None = None,
    audio_disposition: str = "preserve",
) -> None:
    if format not in VALID_FORMATS:
        raise MCPVideoError(
            f"format must be one of {sorted(VALID_FORMATS)}, got {rejected_value(format)}",
            error_type="validation_error",
            code="invalid_parameter",
        )
    if quality not in QUALITY_PRESETS:
        raise MCPVideoError(
            f"quality must be one of {sorted(QUALITY_PRESETS)}, got {rejected_value(quality)}",
            error_type="validation_error",
            code="invalid_parameter",
        )

    if not isinstance(two_pass, bool):
        raise MCPVideoError("two_pass must be a boolean", error_type="validation_error", code="invalid_parameter")
    if target_bitrate is not None:
        _sanitize_ffmpeg_number(target_bitrate, "target_bitrate")
        if not isinstance(target_bitrate, int) or target_bitrate <= 0:
            raise MCPVideoError(
                "target_bitrate must be a positive integer in kbps",
                error_type="validation_error",
                code="invalid_parameter",
            )
        if format in ("gif", "prores"):
            raise MCPVideoError(
                "target_bitrate is unsupported for GIF and ProRes",
                error_type="validation_error",
                code="target_bitrate_unsupported_format",
            )
    if two_pass and format not in ("mp4", "mov"):
        raise MCPVideoError(
            f"Two-pass encoding is only supported for mp4 and mov formats, got {rejected_value(format)}",
            error_type="validation_error",
            code="two_pass_unsupported_format",
        )
    if two_pass and target_bitrate is None:
        raise MCPVideoError(
            "Two-pass encoding requires target_bitrate to be set",
            error_type="validation_error",
            code="two_pass_needs_bitrate",
        )
    if fps is not None:
        if isinstance(fps, bool) or not isinstance(fps, (int, float)) or not math.isfinite(float(fps)):
            raise MCPVideoError(
                "fps must be a finite positive number",
                error_type="validation_error",
                code="invalid_parameter",
            )
        _sanitize_ffmpeg_number(fps, "fps")
        if not 0 < float(fps) <= MAX_CONVERT_FPS:
            raise MCPVideoError(
                f"fps must be between 0 (exclusive) and {MAX_CONVERT_FPS}",
                error_type="validation_error",
                code="invalid_parameter",
            )
    if audio_disposition not in VALID_AUDIO_DISPOSITIONS:
        raise MCPVideoError(
            f"audio_disposition must be one of {list(VALID_AUDIO_DISPOSITIONS)}, got {rejected_value(audio_disposition)}",
            error_type="validation_error",
            code="invalid_parameter",
        )
    if format == "gif" and audio_disposition == "mute":
        raise MCPVideoError(
            "GIF format cannot retain a muted audio stream; use audio_disposition='remove' or 'preserve'",
            error_type="validation_error",
            code="invalid_parameter",
        )


def _video_fps_args(fps: float | None) -> list[str]:
    if fps is None:
        return []
    return ["-vf", f"fps={float(fps):g}"]


def _audio_input_and_args(
    audio_disposition: str,
    *,
    audio_codec: str,
    bitrate: str | None = None,
    has_audio: bool = True,
    duration: float = 1.0,
) -> tuple[list[str], list[str]]:
    if audio_disposition == "remove":
        return [], ["-an"]
    codec_args = ["-c:a", audio_codec, *(["-b:a", bitrate] if bitrate else [])]
    if audio_disposition == "mute":
        if has_audio:
            return [], ["-af", "volume=0", *codec_args]
        safe_dur = max(float(duration) if duration and math.isfinite(float(duration)) else 1.0, 0.1)
        return (
            ["-f", "lavfi", "-t", f"{safe_dur:.6f}", "-i", "anullsrc=r=44100:cl=stereo"],
            ["-map", "0:v:0", "-map", "1:a:0", *codec_args, "-shortest"],
        )
    return [], codec_args


def _rate_control_args(preset: dict, target_bitrate: int | None, *, webm: bool = False) -> list[str]:
    if target_bitrate is not None:
        return ["-b:v", f"{target_bitrate}k"]
    return ["-crf", str(preset["crf"]), *(["-b:v", "0"] if webm else [])]


def _convert_two_pass(
    input_path: str,
    output: str,
    target_bitrate: int,
    preset: str,
    *,
    fps: float | None = None,
    audio_disposition: str = "preserve",
    has_audio: bool = True,
    duration: float = 1.0,
) -> None:
    passlogdir = tempfile.mkdtemp(prefix="mcp_video_2pass_")
    fps_args = _video_fps_args(fps)
    extra_inputs, audio_args = _audio_input_and_args(
        audio_disposition,
        audio_codec="aac",
        bitrate=DEFAULT_AUDIO_BITRATE,
        has_audio=has_audio,
        duration=duration,
    )
    try:
        passlogfile = os.path.join(passlogdir, "pass")
        _run_ffmpeg(
            [
                "-i",
                input_path,
                *fps_args,
                "-c:v",
                "libx264",
                "-b:v",
                f"{target_bitrate}k",
                "-pass",
                "1",
                "-passlogfile",
                passlogfile,
                "-an",
                "-f",
                "null",
                os.devnull,
            ]
        )
        _run_ffmpeg(
            [
                "-i",
                input_path,
                *extra_inputs,
                *fps_args,
                "-c:v",
                "libx264",
                "-b:v",
                f"{target_bitrate}k",
                "-pass",
                "2",
                "-passlogfile",
                passlogfile,
                "-preset",
                preset,
                *audio_args,
                *_movflags_args(output),
                output,
            ]
        )
    finally:
        shutil.rmtree(passlogdir, ignore_errors=True)


def _convert_mp4(
    input_path: str,
    output: str,
    preset: dict,
    duration: float,
    on_progress: Callable[[float], None] | None,
    target_bitrate: int | None = None,
    *,
    fps: float | None = None,
    audio_disposition: str = "preserve",
    has_audio: bool = True,
) -> None:
    extra_inputs, audio_args = _audio_input_and_args(
        audio_disposition,
        audio_codec="aac",
        bitrate=DEFAULT_AUDIO_BITRATE,
        has_audio=has_audio,
        duration=duration,
    )
    _run_ffmpeg_with_progress(
        [
            "-i",
            input_path,
            *extra_inputs,
            *_video_fps_args(fps),
            "-c:v",
            "libx264",
            *_rate_control_args(preset, target_bitrate),
            "-preset",
            preset["preset"],
            "-pix_fmt",
            "yuv420p",
            *audio_args,
            "-movflags",
            "+faststart",
            output,
        ],
        estimated_duration=duration,
        on_progress=on_progress,
    )


def _convert_webm(
    input_path: str,
    output: str,
    preset: dict,
    duration: float,
    on_progress: Callable[[float], None] | None,
    target_bitrate: int | None = None,
    *,
    fps: float | None = None,
    audio_disposition: str = "preserve",
    has_audio: bool = True,
) -> None:
    extra_inputs, audio_args = _audio_input_and_args(
        audio_disposition,
        audio_codec="libopus",
        has_audio=has_audio,
        duration=duration,
    )
    _run_ffmpeg_with_progress(
        [
            "-i",
            input_path,
            *extra_inputs,
            *_video_fps_args(fps),
            "-c:v",
            "libvpx-vp9",
            *_rate_control_args(preset, target_bitrate, webm=True),
            *audio_args,
            output,
        ],
        estimated_duration=duration,
        on_progress=on_progress,
    )


def _convert_mov(
    input_path: str,
    output: str,
    preset: dict,
    duration: float,
    on_progress: Callable[[float], None] | None,
    target_bitrate: int | None = None,
    *,
    fps: float | None = None,
    audio_disposition: str = "preserve",
    has_audio: bool = True,
) -> None:
    extra_inputs, audio_args = _audio_input_and_args(
        audio_disposition,
        audio_codec="pcm_s16le",
        has_audio=has_audio,
        duration=duration,
    )
    _run_ffmpeg_with_progress(
        [
            "-i",
            input_path,
            *extra_inputs,
            *_video_fps_args(fps),
            "-c:v",
            "libx264",
            *_rate_control_args(preset, target_bitrate),
            "-preset",
            preset["preset"],
            *audio_args,
            output,
        ],
        estimated_duration=duration,
        on_progress=on_progress,
    )


def _convert_gif(
    input_path: str,
    output: str,
    quality: QualityLevel,
    duration: float,
    on_progress: Callable[[float], None] | None,
    *,
    fps: float | None = None,
) -> None:
    gif_scale = {"low": 320, "medium": 480, "high": 640, "ultra": 800}
    gif_fps = {"low": 10, "medium": 12, "high": 15, "ultra": 20}
    width = gif_scale.get(quality, 480)
    target_fps = f"{float(fps):g}" if fps is not None else str(gif_fps.get(quality, 15))
    progress = StagedProgress(on_progress, 1, 3)
    tmpdir = tempfile.mkdtemp(prefix="mcp_video_gif_")
    try:
        palette = os.path.join(tmpdir, "palette.png")
        _run_ffmpeg_with_progress(
            [
                "-i",
                input_path,
                "-vf",
                f"fps={target_fps},scale={width}:-1:flags=lanczos,palettegen=max_colors=128",
                "-y",
                palette,
            ],
            estimated_duration=duration,
            on_progress=progress.stage(0),
        )
        _run_ffmpeg_with_progress(
            [
                "-i",
                input_path,
                "-i",
                palette,
                "-lavfi",
                f"fps={target_fps},scale={width}:-1:flags=lanczos [x]; [x][1:v] paletteuse=dither=bayer",
                "-y",
                output,
            ],
            estimated_duration=duration,
            on_progress=progress.stage(1),
        )
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def _convert_hevc(
    input_path: str,
    output: str,
    preset: dict,
    duration: float,
    on_progress: Callable[[float], None] | None,
    target_bitrate: int | None = None,
    *,
    fps: float | None = None,
    audio_disposition: str = "preserve",
    has_audio: bool = True,
) -> None:
    extra_inputs, audio_args = _audio_input_and_args(
        audio_disposition,
        audio_codec="aac",
        bitrate=DEFAULT_AUDIO_BITRATE,
        has_audio=has_audio,
        duration=duration,
    )
    _run_ffmpeg_with_progress(
        [
            "-i",
            input_path,
            *extra_inputs,
            *_video_fps_args(fps),
            "-c:v",
            "libx265",
            *_rate_control_args(preset, target_bitrate),
            "-preset",
            preset["preset"],
            *audio_args,
            "-tag:v",
            "hvc1",
            "-movflags",
            "+faststart",
            output,
        ],
        estimated_duration=duration,
        on_progress=on_progress,
    )


_SVT_AV1_PRESET_MAP = {
    "ultrafast": "12",
    "superfast": "11",
    "veryfast": "10",
    "faster": "9",
    "fast": "8",
    "medium": "6",
    "slow": "5",
    "slower": "4",
    "veryslow": "3",
}


def _svt_av1_preset(preset_value: str) -> str:
    """Map x264 string preset names to valid numeric libsvtav1 presets (0-13)."""
    text = str(preset_value).strip().lower()
    if text.isdigit():
        return text
    return _SVT_AV1_PRESET_MAP.get(text, "6")


def _convert_av1(
    input_path: str,
    output: str,
    preset: dict,
    duration: float,
    on_progress: Callable[[float], None] | None,
    target_bitrate: int | None = None,
    *,
    fps: float | None = None,
    audio_disposition: str = "preserve",
    has_audio: bool = True,
) -> None:
    extra_inputs, audio_args = _audio_input_and_args(
        audio_disposition,
        audio_codec="libopus",
        has_audio=has_audio,
        duration=duration,
    )
    _run_ffmpeg_with_progress(
        [
            "-i",
            input_path,
            *extra_inputs,
            *_video_fps_args(fps),
            "-c:v",
            "libsvtav1",
            *_rate_control_args(preset, target_bitrate),
            "-preset",
            _svt_av1_preset(preset["preset"]),
            *audio_args,
            output,
        ],
        estimated_duration=duration,
        on_progress=on_progress,
    )


def _convert_prores(
    input_path: str,
    output: str,
    preset: dict,
    duration: float,
    on_progress: Callable[[float], None] | None,
    *,
    fps: float | None = None,
    audio_disposition: str = "preserve",
    has_audio: bool = True,
) -> None:
    extra_inputs, audio_args = _audio_input_and_args(
        audio_disposition,
        audio_codec="pcm_s16le",
        has_audio=has_audio,
        duration=duration,
    )
    _run_ffmpeg_with_progress(
        [
            "-i",
            input_path,
            *extra_inputs,
            *_video_fps_args(fps),
            "-c:v",
            "prores_ks",
            "-profile:v",
            "2",
            *audio_args,
            output,
        ],
        estimated_duration=duration,
        on_progress=on_progress,
    )


def _format_encoder_metadata(format: ExportFormat) -> dict[str, str | None]:
    codec_map = {
        "mp4": "libx264",
        "mov": "libx264",
        "webm": "libvpx-vp9",
        "hevc": "libx265",
        "av1": "libsvtav1",
        "prores": "prores_ks",
        "gif": "gif",
    }
    requested = codec_map.get(format, "libx264")
    return {
        "requested_encoder": requested,
        "actual_encoder": requested,
        "fallback_reason": None,
    }


def _convert_result(
    output: str, format: ExportFormat, *, encoder_metadata: dict[str, str | None] | None = None
) -> EditResult:
    info = probe(output)
    thumb_b64 = _generate_thumbnail_base64(output) if format != "gif" else None
    if os.path.isfile(output):
        size_mb = os.path.getsize(output) / (1024 * 1024)
        if format != "gif":
            return EditResult(
                output_path=output,
                duration=info.duration,
                resolution=info.resolution,
                size_mb=round(size_mb, 2),
                format=format,
                operation="convert",
                progress=100.0,
                thumbnail_base64=thumb_b64,
                encoder_metadata=encoder_metadata,
            )
    else:
        size_mb = None

    return EditResult(
        output_path=output,
        size_mb=round(size_mb, 2) if size_mb else None,
        format=format,
        operation="convert",
        progress=100.0,
        thumbnail_base64=thumb_b64,
        encoder_metadata=encoder_metadata,
    )
