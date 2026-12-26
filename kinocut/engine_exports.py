"""Lazy re-export machinery for the Kinocut engine facade.

``kinocut/engine.py`` must stay a pure re-export facade (no function/class
definitions and no unexpected top-level assignments per
``tests/test_architecture_guardrails.py``).  Mapping symbols here lets
callers keep ``from kinocut import engine; engine.trim(...)`` without
eagerly importing all ~45 ``engine_*`` modules (and transitive numpy /
pydantic / product imports) on cold CLI or client startup.
"""

from __future__ import annotations

import importlib
from typing import Any

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "_escape_ffmpeg_filter_value": ("ffmpeg_helpers", "_escape_ffmpeg_filter_value"),
    "audio_waveform": ("engine_audio_waveform", "audio_waveform"),
    "add_audio": ("engine_audio_ops", "add_audio"),
    "mix_audio": ("engine_audio_mix", "mix_audio"),
    "normalize_audio": ("engine_audio_normalize", "normalize_audio"),
    "_video_batch": ("engine_batch", "video_batch"),
    "video_batch": ("engine_batch", "video_batch"),
    "chroma_key": ("engine_chroma_key", "chroma_key"),
    "compare_quality": ("engine_compare_quality", "compare_quality"),
    "composite_layers": ("engine_composite_layers", "composite_layers"),
    "convert": ("engine_convert", "convert"),
    "crop": ("engine_crop", "crop"),
    "detect_scenes": ("engine_detect_scenes", "detect_scenes"),
    "trim": ("engine_edit", "trim"),
    "export_video": ("engine_export", "export_video"),
    "extract_audio": ("engine_extract_audio", "extract_audio"),
    "export_frames": ("engine_frames", "export_frames"),
    "hls_segment": ("engine_hls", "hls_segment"),
    "luma_key": ("engine_advanced_mask", "luma_key"),
    "shape_mask": ("engine_advanced_mask", "shape_mask"),
    "_build_pitch_shift_filter": ("engine_filters", "_build_pitch_shift_filter"),
    "_get_color_preset_filter": ("engine_filters", "_get_color_preset_filter"),
    "_apply_filter": ("engine_filters", "apply_filter"),
    "apply_filter": ("engine_filters", "apply_filter"),
    "create_from_images": ("engine_images", "create_from_images"),
    "_apply_mask": ("engine_mask", "apply_mask"),
    "apply_mask": ("engine_mask", "apply_mask"),
    "merge": ("engine_merge", "merge"),
    "read_metadata": ("engine_metadata", "read_metadata"),
    "write_metadata": ("engine_metadata", "write_metadata"),
    "_overlay_video": ("engine_overlay", "overlay_video"),
    "overlay_video": ("engine_overlay", "overlay_video"),
    "preview": ("engine_preview", "preview"),
    "repurpose": ("engine_repurpose", "repurpose"),
    "repurpose_plan": ("engine_repurpose", "repurpose_plan"),
    "get_duration": ("engine_probe", "get_duration"),
    "probe": ("engine_probe", "probe"),
    "probe_exact": ("engine_probe", "probe_exact"),
    "probe_audio_input": ("engine_probe", "probe_audio_input"),
    "resize": ("engine_resize", "resize"),
    "rotate": ("engine_rotate", "rotate"),
    "reverse": ("engine_reverse", "reverse"),
    "fade": ("engine_fade", "fade"),
    "_check_filter_available": ("engine_runtime_utils", "_check_filter_available"),
    "_default_font": ("engine_runtime_utils", "_default_font"),
    "_ffmpeg": ("engine_runtime_utils", "_ffmpeg"),
    "_ffprobe": ("engine_runtime_utils", "_ffprobe"),
    "_generate_thumbnail_base64": ("engine_runtime_utils", "_generate_thumbnail_base64"),
    "_get_audio_stream": ("engine_runtime_utils", "_get_audio_stream"),
    "_get_video_stream": ("engine_runtime_utils", "_get_video_stream"),
    "_has_audio": ("engine_runtime_utils", "_has_audio"),
    "_movflags_args": ("engine_runtime_utils", "_movflags_args"),
    "_quality_args": ("engine_runtime_utils", "_quality_args"),
    "_require_filter": ("engine_runtime_utils", "_require_filter"),
    "_parse_ffmpeg_time": ("ffmpeg_helpers", "_parse_ffmpeg_time"),
    "_run_ffmpeg": ("ffmpeg_helpers", "_run_ffmpeg"),
    "_run_ffmpeg_with_progress": ("ffmpeg_helpers", "_run_ffmpeg_with_progress"),
    "_sanitize_ffmpeg_number": ("ffmpeg_helpers", "_sanitize_ffmpeg_number"),
    "_position_coords": ("models", "_position_coords"),
    "_resolve_position": ("models", "_resolve_position"),
    "_validate_position": ("models", "_validate_position"),
    "_auto_output": ("paths", "_auto_output"),
    "_auto_output_dir": ("paths", "_auto_output_dir"),
    "_validate_chroma_color": ("validation", "_validate_chroma_color"),
    "_validate_color": ("validation", "_validate_color"),
    "speed": ("engine_speed", "speed"),
    "stabilize": ("engine_stabilize", "stabilize"),
    "storyboard": ("engine_storyboard", "storyboard"),
    "_split_screen": ("engine_split_screen", "split_screen"),
    "split_screen": ("engine_split_screen", "split_screen"),
    "generate_subtitles": ("engine_subtitle_generate", "generate_subtitles"),
    "subtitles": ("engine_subtitles", "subtitles"),
    "add_text": ("engine_text", "add_text"),
    "add_texts": ("engine_text", "add_texts"),
    "thumbnail": ("engine_thumbnail", "thumbnail"),
    "_apply_composite_overlays": ("engine_timeline", "_apply_composite_overlays"),
    "edit_timeline": ("engine_timeline", "edit_timeline"),
    "normalize": ("engine_transcode", "normalize"),
    "watermark": ("engine_watermark", "watermark"),
    "glitch_rgb_shift": ("engine_glitch", "glitch_rgb_shift"),
    "glitch_scanline_jitter": ("engine_glitch", "glitch_scanline_jitter"),
    "glitch_screen_tearing": ("engine_glitch", "glitch_screen_tearing"),
    "glitch_vhs_tracking": ("engine_glitch", "glitch_vhs_tracking"),
    "glitch_macroblocking": ("engine_glitch", "glitch_macroblocking"),
    "glitch_datamoshing": ("engine_glitch", "glitch_datamoshing"),
    "glitch_cmyk_split": ("engine_glitch", "glitch_cmyk_split"),
    "glitch_turbulent_displacement": ("engine_glitch", "glitch_turbulent_displacement"),
    "glitch_digital_feedback": ("engine_glitch_shader", "glitch_digital_feedback"),
    "glitch_slit_scan": ("engine_glitch_shader", "glitch_slit_scan"),
    "glitch_depth_splatting": ("engine_glitch_shader", "glitch_depth_splatting"),
    "glitch_point_cloud": ("engine_glitch_shader", "glitch_point_cloud"),
}

__all__ = list(_LAZY_EXPORTS)


def __getattr__(name: str) -> Any:
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module 'kinocut.engine' has no attribute {name!r}")
    module_name, attr_name = target
    return getattr(importlib.import_module(f".{module_name}", __package__), attr_name)


def __dir__() -> list[str]:
    return sorted(__all__)
