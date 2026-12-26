"""FFmpeg engine — lazy compatibility facade for all video processing operations."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .engine_exports import __all__ as __all__
from .engine_exports import __dir__ as __dir__
from .engine_exports import __getattr__ as __getattr__

if TYPE_CHECKING:
    from .engine_advanced_mask import luma_key as luma_key, shape_mask as shape_mask
    from .engine_audio_mix import mix_audio as mix_audio
    from .engine_audio_normalize import normalize_audio as normalize_audio
    from .engine_audio_ops import add_audio as add_audio
    from .engine_audio_waveform import audio_waveform as audio_waveform
    from .engine_batch import video_batch as _video_batch  # noqa: F401
    from .engine_batch import video_batch as video_batch
    from .engine_chroma_key import chroma_key as chroma_key
    from .engine_compare_quality import compare_quality as compare_quality
    from .engine_composite_layers import composite_layers as composite_layers
    from .engine_convert import convert as convert
    from .engine_crop import crop as crop
    from .engine_detect_scenes import detect_scenes as detect_scenes
    from .engine_edit import trim as trim
    from .engine_export import export_video as export_video
    from .engine_extract_audio import extract_audio as extract_audio
    from .engine_fade import fade as fade
    from .engine_filters import (
        _build_pitch_shift_filter as _build_pitch_shift_filter,
        _get_color_preset_filter as _get_color_preset_filter,
        apply_filter as _apply_filter,  # noqa: F401
        apply_filter as apply_filter,
    )
    from .engine_frames import export_frames as export_frames
    from .engine_glitch import (
        glitch_cmyk_split as glitch_cmyk_split,
        glitch_datamoshing as glitch_datamoshing,
        glitch_macroblocking as glitch_macroblocking,
        glitch_rgb_shift as glitch_rgb_shift,
        glitch_scanline_jitter as glitch_scanline_jitter,
        glitch_screen_tearing as glitch_screen_tearing,
        glitch_turbulent_displacement as glitch_turbulent_displacement,
        glitch_vhs_tracking as glitch_vhs_tracking,
    )
    from .engine_glitch_shader import (
        glitch_depth_splatting as glitch_depth_splatting,
        glitch_digital_feedback as glitch_digital_feedback,
        glitch_point_cloud as glitch_point_cloud,
        glitch_slit_scan as glitch_slit_scan,
    )
    from .engine_hls import hls_segment as hls_segment
    from .engine_images import create_from_images as create_from_images
    from .engine_mask import apply_mask as _apply_mask  # noqa: F401
    from .engine_mask import apply_mask as apply_mask
    from .engine_merge import merge as merge
    from .engine_metadata import read_metadata as read_metadata, write_metadata as write_metadata
    from .engine_overlay import overlay_video as _overlay_video  # noqa: F401
    from .engine_overlay import overlay_video as overlay_video
    from .engine_preview import preview as preview
    from .engine_probe import (
        get_duration as get_duration,
        probe as probe,
        probe_audio_input as probe_audio_input,
        probe_exact as probe_exact,
    )
    from .engine_repurpose import repurpose as repurpose, repurpose_plan as repurpose_plan
    from .engine_resize import resize as resize
    from .engine_reverse import reverse as reverse
    from .engine_rotate import rotate as rotate
    from .engine_runtime_utils import (
        _check_filter_available as _check_filter_available,
        _default_font as _default_font,
        _ffmpeg as _ffmpeg,
        _ffprobe as _ffprobe,
        _generate_thumbnail_base64 as _generate_thumbnail_base64,
        _get_audio_stream as _get_audio_stream,
        _get_video_stream as _get_video_stream,
        _has_audio as _has_audio,
        _movflags_args as _movflags_args,
        _quality_args as _quality_args,
        _require_filter as _require_filter,
    )
    from .engine_speed import speed as speed
    from .engine_split_screen import split_screen as _split_screen  # noqa: F401
    from .engine_split_screen import split_screen as split_screen
    from .engine_stabilize import stabilize as stabilize
    from .engine_storyboard import storyboard as storyboard
    from .engine_subtitle_generate import generate_subtitles as generate_subtitles
    from .engine_subtitles import subtitles as subtitles
    from .engine_text import add_text as add_text, add_texts as add_texts
    from .engine_thumbnail import thumbnail as thumbnail
    from .engine_timeline import (
        _apply_composite_overlays as _apply_composite_overlays,
        edit_timeline as edit_timeline,
    )
    from .engine_transcode import normalize as normalize
    from .engine_watermark import watermark as watermark
    from .ffmpeg_helpers import (
        _escape_ffmpeg_filter_value as _escape_ffmpeg_filter_value,
        _parse_ffmpeg_time as _parse_ffmpeg_time,
        _run_ffmpeg as _run_ffmpeg,
        _run_ffmpeg_with_progress as _run_ffmpeg_with_progress,
        _sanitize_ffmpeg_number as _sanitize_ffmpeg_number,
    )
    from .models import (
        _position_coords as _position_coords,
        _resolve_position as _resolve_position,
        _validate_position as _validate_position,
    )
    from .paths import _auto_output as _auto_output, _auto_output_dir as _auto_output_dir
    from .validation import _validate_chroma_color as _validate_chroma_color, _validate_color as _validate_color
