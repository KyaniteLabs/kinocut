"""Video transition effects using FFmpeg."""

from .ffmpeg_helpers import (
    _validate_input_path,
    _run_command,
    _get_video_duration,
    _escape_ffmpeg_filter_value,
    _atomic_output,
)
from .engine_probe import probe
from .errors import MCPVideoError


def _assert_matching_dimensions(clip1: str, clip2: str) -> None:
    """Fail fast before xfade when two transition clips differ in resolution."""
    info1 = probe(clip1)
    info2 = probe(clip2)
    if (info1.width, info1.height) != (info2.width, info2.height):
        raise MCPVideoError(
            f"Transition clips must have matching dimensions; got {info1.width}x{info1.height} and "
            f"{info2.width}x{info2.height}. Resize one clip first.",
            error_type="validation_error",
            code="resolution_mismatch",
        )


def transition_glitch(
    clip1: str,
    clip2: str,
    output: str,
    duration: float = 0.5,
    intensity: float = 0.3,
) -> str:
    """Glitch transition using RGB shift and noise.

    Args:
        clip1: First video clip path
        clip2: Second video clip path
        output: Output video path
        duration: Transition duration in seconds
        intensity: Glitch intensity 0-1

    Returns:
        Path to output video
    """
    clip1 = _validate_input_path(clip1)
    clip2 = _validate_input_path(clip2)

    if duration <= 0:
        raise MCPVideoError("duration must be positive", error_type="validation_error", code="invalid_parameter")
    if not (0.0 <= intensity <= 1.0):
        raise MCPVideoError("intensity must be 0-1", error_type="validation_error", code="invalid_parameter")
    _assert_matching_dimensions(clip1, clip2)

    # Get duration of first clip to calculate offset
    clip1_duration = _get_video_duration(clip1)
    offset = clip1_duration - duration

    # Ensure offset is not negative
    if offset < 0:
        offset = 0

    # Calculate intensity-based parameters
    # Intensity 0-1 maps to RGB shift of 0-20 pixels
    rgb_shift = int(intensity * 20)
    noise_amount = int(intensity * 10)

    filter_complex = _glitch_transition_filter(offset, duration, rgb_shift, noise_amount)

    with _atomic_output(output) as staged:
        cmd = [
            "ffmpeg",
            "-y",
            "-i",
            clip1,
            "-i",
            clip2,
            "-filter_complex",
            filter_complex,
            "-map",
            "[glitched]",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            staged,
        ]

        _run_command(cmd)

    return output


def _glitch_transition_filter(offset: float, duration: float, rgb_shift: int, noise_amount: int) -> str:
    """Build the glitch transition filter_complex string.

    Uses rgbashift for RGB channel shifting — more reliable than geq which has
    complex escaping requirements. Both stages are timeline-gated with
    enable=between(t,offset,end) so the glitch only appears during the
    transition window — without this the RGB-shift/noise bleed across the
    entire merged clip.
    """
    safe_duration = _escape_ffmpeg_filter_value(str(duration))
    safe_offset = _escape_ffmpeg_filter_value(str(offset))
    safe_rgb_shift = _escape_ffmpeg_filter_value(str(rgb_shift))
    safe_noise_amount = _escape_ffmpeg_filter_value(str(noise_amount))
    end = offset + duration
    gate = f"enable='between(t,{offset:.4f},{end:.4f})'"
    return (
        f"[0:v][1:v]xfade=transition=fade:duration={safe_duration}:offset={safe_offset}[faded];"
        f"[faded]rgbashift=rh={safe_rgb_shift}:gh=0:bh=-{safe_rgb_shift}:ah=0:{gate}[rgbshift];"
        f"[rgbshift]noise=alls={safe_noise_amount}:allf=t+u:{gate}[glitched]"
    )


def _pixelate_filter_complex(offset: float, duration: float, pixel_size: int) -> str:
    """Build the pixelate transition filter_complex string.

    Two stacked ``pixelize`` passes — a base block across the whole
    transition window and a larger block over the inner window centred on the
    midpoint — give a "grow to peak" pixelation feel without per-frame eval.
    """
    mid = offset + duration / 2
    safe_duration = _escape_ffmpeg_filter_value(str(duration))
    safe_offset = _escape_ffmpeg_filter_value(str(offset))

    end = offset + duration
    inner_half = duration * 0.2
    inner_start = max(offset, mid - inner_half)
    inner_end = min(end, mid + inner_half)
    # pixelize block size in pixels; pixel_size is the peak. Keep >= 2 and within
    # a sane upper bound so the block never swallows the whole frame.
    peak_block = max(2, min(int(pixel_size), 256))
    base_block = max(2, peak_block // 3)

    def _t(value: float) -> str:
        return f"{value:.4f}"

    return (
        f"[0:v][1:v]xfade=transition=fade:duration={safe_duration}:offset={safe_offset}[faded];"
        f"[faded]pixelize=w={base_block}:h={base_block}:enable='between(t,{_t(offset)},{_t(end)})',"
        f"pixelize=w={peak_block}:h={peak_block}:enable='between(t,{_t(inner_start)},{_t(inner_end)})'[output]"
    )


def transition_pixelate(
    clip1: str,
    clip2: str,
    output: str,
    duration: float = 0.4,
    pixel_size: int = 50,
) -> str:
    """Pixel dissolve transition using scale filter.

    Creates a transition where the video pixelates during the crossfade,
    with the pixelation peaking at the middle of the transition.

    Args:
        clip1: First video clip path
        clip2: Second video clip path
        output: Output video path
        duration: Transition duration in seconds
        pixel_size: Maximum pixel size during transition

    Returns:
        Path to output video
    """
    clip1 = _validate_input_path(clip1)
    clip2 = _validate_input_path(clip2)

    if pixel_size < 2:
        raise MCPVideoError("pixel_size must be at least 2", error_type="validation_error", code="invalid_parameter")
    if duration <= 0:
        raise MCPVideoError("duration must be positive", error_type="validation_error", code="invalid_parameter")
    _assert_matching_dimensions(clip1, clip2)

    # Get duration of first clip to calculate offset
    clip1_duration = _get_video_duration(clip1)
    offset = clip1_duration - duration

    # Ensure offset is not negative
    if offset < 0:
        offset = 0

    # Pixelation effect via the dedicated `pixelize` filter, timeline-gated to the
    # transition window with `enable=between(t,...)`.
    filter_complex = _pixelate_filter_complex(offset, duration, pixel_size)

    with _atomic_output(output) as staged:
        cmd = [
            "ffmpeg",
            "-y",
            "-i",
            clip1,
            "-i",
            clip2,
            "-filter_complex",
            filter_complex,
            "-map",
            "[output]",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            staged,
        ]

        _run_command(cmd)

    return output


def transition_morph(
    clip1: str,
    clip2: str,
    output: str,
    duration: float = 0.6,
    mesh_size: int = 10,
) -> str:
    """Mesh warp morph transition using pixelization effect.

    Creates a morph-like transition using FFmpeg's pixelize transition.
    The mesh_size parameter controls the intensity of the warp effect.

    Args:
        clip1: First video clip path
        clip2: Second video clip path
        output: Output video path
        duration: Transition duration in seconds
        mesh_size: Grid subdivisions (reserved for future warp intensity control)

    Returns:
        Path to output video
    """
    clip1 = _validate_input_path(clip1)
    clip2 = _validate_input_path(clip2)

    if duration <= 0:
        raise MCPVideoError("duration must be positive", error_type="validation_error", code="invalid_parameter")
    if mesh_size < 2:
        raise MCPVideoError("mesh_size must be at least 2", error_type="validation_error", code="invalid_parameter")
    _assert_matching_dimensions(clip1, clip2)

    # Get duration of first clip to calculate offset
    clip1_duration = _get_video_duration(clip1)
    offset = clip1_duration - duration

    # Ensure offset is not negative
    if offset < 0:
        offset = 0

    # Use xfade with pixelize transition for morph-like effect
    # pixelize creates a blocky dissolve that simulates mesh morphing
    safe_duration = _escape_ffmpeg_filter_value(str(duration))
    safe_offset = _escape_ffmpeg_filter_value(str(offset))
    filter_complex = f"[0:v][1:v]xfade=transition=pixelize:duration={safe_duration}:offset={safe_offset}[output]"

    with _atomic_output(output) as staged:
        cmd = [
            "ffmpeg",
            "-y",
            "-i",
            clip1,
            "-i",
            clip2,
            "-filter_complex",
            filter_complex,
            "-map",
            "[output]",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            staged,
        ]

        _run_command(cmd)

    return output
