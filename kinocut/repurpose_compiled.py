"""Unified single-pass compiled repurpose pipeline (`analyze_source -> compile_variant -> render_variant`).

Shared by synchronous CLI/Python repurposing, durable projectstore
``repurpose_variant`` execution, ``shorts_render``, and fused ``video_shorts``.
"""

from __future__ import annotations

import contextlib
import os
import tempfile
from collections.abc import Iterator, Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from .defaults import DEFAULT_AUDIO_NORMALIZE_TRUE_PEAK_DBTP, DEFAULT_SUBTITLE_STYLE
from .engine_resize import (
    VALID_FIT_MODES,
    blur_framing_filter,
    crop_framing_filter,
    pad_framing_filter,
    reframe_framing_filter,
)
from .errors import MCPVideoError
from .models import QualityLevel
from .repurpose_compiled_analysis import (
    VALID_CLIP_MODES,
    ClipMode,
    SourceAnalysis,
    SourceRange,
    _analysis_cache_path,
    _extract_transcript_words,
    _file_sha256,
    _format_srt_ts,
    _parse_srt_or_segments,
    _save_analysis_cache,
    _shift_cues_to_range,
    _shift_words_to_range,
    analyze_source,
    format_srt_cues,
    resolve_clip_window,
)
from .repurpose_compiled_render import (
    _write_temp_ass,
    build_loudnorm_audio_filter,
    populate_variant_metadata,
    render_single_pass,
    render_variant,
    repurpose_variant_step,
)
from .repurpose_end_card import measure_end_card_layout, schedule_overlay_blocks
from .subtitle_layout import platform_profile_for
from .subtitles_common import (
    _convert_to_dimensioned_ass,
    _record_burn_style,
    filter_safe_ass_workdir,
    parse_force_style,
)

__all__ = [
    "VALID_CLIP_MODES",
    "AudioNormalizePlan",
    "ClipMode",
    "CompiledVariantPlan",
    "OverlayInterval",
    "SourceAnalysis",
    "SourceRange",
    "SpatialTransform",
    "_analysis_cache_path",
    "_extract_transcript_words",
    "_file_sha256",
    "_format_srt_ts",
    "_parse_srt_or_segments",
    "_save_analysis_cache",
    "_shift_cues_to_range",
    "_shift_words_to_range",
    "_write_temp_ass",
    "analyze_source",
    "bind_durable_selection_spans",
    "build_loudnorm_audio_filter",
    "compile_variant",
    "format_srt_cues",
    "get_bound_selection_spans",
    "populate_variant_metadata",
    "render_single_pass",
    "render_variant",
    "repurpose_variant_step",
    "resolve_clip_window",
]

_DURABLE_SELECTION_SPANS: ContextVar[dict[str, list[list[float]]] | None] = ContextVar(
    "durable_selection_spans", default=None
)


@contextlib.contextmanager
def bind_durable_selection_spans(spans_by_record: Mapping[str, Sequence[Sequence[float]]] | None) -> Iterator[None]:
    """Bind lazily resolved MomentSelectionRecord spans for the active Render runner."""
    normalized = (
        {
            record_id: [[float(span[0]), float(span[1])] for span in spans]
            for record_id, spans in spans_by_record.items()
        }
        if spans_by_record
        else None
    )
    token = _DURABLE_SELECTION_SPANS.set(normalized)
    try:
        yield
    finally:
        _DURABLE_SELECTION_SPANS.reset(token)


def get_bound_selection_spans(record_id: str) -> list[list[float]] | None:
    """Return bound spans for *record_id*, or None if not bound in the current runner."""
    bound = _DURABLE_SELECTION_SPANS.get()
    if bound is None:
        return None
    return bound.get(record_id)


@dataclass(frozen=True)
class SpatialTransform:
    """Target spatial framing transform for a compiled variant."""

    fit_mode: str
    target_width: int
    target_height: int
    video_filter: str
    focus_x: float | None = None
    focus_y: float | None = None


@dataclass(frozen=True)
class AudioNormalizePlan:
    """Audio normalization and stream disposition plan."""

    enabled: bool
    target_lufs: float
    lra: float = 11.0
    true_peak_dbtp: float = DEFAULT_AUDIO_NORMALIZE_TRUE_PEAK_DBTP
    fade_seconds: float = 0.01
    disposition: Literal["preserve", "mute", "remove"] = "preserve"
    audio_filter: str | None = None
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class OverlayInterval:
    """One scheduled end-card overlay interval."""

    block: str
    label: str
    start: float
    end: float


@dataclass(frozen=True)
class CompiledVariantPlan:
    """Transport-independent compiled plan for rendering one platform variant."""

    platform: str
    aspect_ratio: str
    source_path: str
    output_path: str
    source_range: SourceRange
    fps: float
    sample_rate: int
    has_audio: bool
    spatial: SpatialTransform
    audio: AudioNormalizePlan
    blocks: tuple[str, ...]
    omitted_blocks: tuple[dict[str, str], ...]
    caption_block: str | None = None
    caption_layout_name: str | None = None
    caption_profile: str | None = None
    caption_cues: tuple[dict[str, Any], ...] = ()
    caption_ass_content: str | None = None
    caption_force_style: str | None = None
    caption_qa: dict[str, Any] | None = None
    caption_reason: str | None = None
    caption_style_requested: str | None = None
    caption_style_applied: str | None = None
    caption_word_alignment: str | None = None
    caption_degraded_from: str | None = None
    caption_srt_path: str | None = None
    write_caption_srt: bool = False
    overlay_intervals: tuple[OverlayInterval, ...] = ()
    overlay_ass_content: str | None = None
    overlay_margin_v: int | None = None
    encoder_profile: str = "libx264"
    quality: QualityLevel = "high"
    allow_encoder_fallback: bool = True


def _build_spatial_transform(
    analysis: SourceAnalysis,
    *,
    fit_mode: str,
    width: int,
    height: int,
    source_range: SourceRange | None = None,
) -> SpatialTransform:
    if fit_mode not in VALID_FIT_MODES:
        raise MCPVideoError(
            "fit_mode must be crop, blur, reframe, or pad",
            error_type="validation_error",
            code="invalid_parameter",
        )
    focus_x = focus_y = None
    if fit_mode == "crop":
        vf = crop_framing_filter(width, height)
    elif fit_mode == "blur":
        vf = blur_framing_filter(width, height)
    elif fit_mode == "pad":
        vf = pad_framing_filter(width, height)
    else:
        if analysis.reframe_focus is not None:
            focus_x, focus_y = analysis.reframe_focus
        info_stub = type(
            "_Info",
            (),
            {
                "width": analysis.width or width,
                "height": analysis.height or height,
                "display_width": analysis.display_width or width,
                "display_height": analysis.display_height or height,
                "duration": analysis.duration,
                "fps": analysis.fps,
            },
        )()
        vf = reframe_framing_filter(
            analysis.source_path,
            info_stub,
            width,
            height,
            focus_x=focus_x,
            focus_y=focus_y,
            subject_analysis=analysis.reframe_analysis,
            shot_cuts=analysis.reframe_shot_cuts,
            skip_tracking=bool(analysis.reframe_attempted and analysis.reframe_analysis is None),
            source_start=source_range.start if source_range is not None else 0.0,
            source_end=source_range.end if source_range is not None else None,
        )
    return SpatialTransform(
        fit_mode=fit_mode,
        target_width=width,
        target_height=height,
        video_filter=vf,
        focus_x=focus_x,
        focus_y=focus_y,
    )


def _prepare_captions_for_variant(
    cues: Sequence[Mapping[str, Any]],
    *,
    width: int,
    height: int,
    caption_profile: str | None,
    legacy_captions: bool,
    style: str | None,
    input_path_for_fallback: str,
    caption_block: str | None = None,
    word_timings: Sequence[Any] | None = None,
    style_metadata: dict[str, Any] | None = None,
) -> tuple[str, str | None, dict[str, Any]]:
    """Build ASS script and run ink-measured caption QA without rendering a video file."""
    from .aivideo.subtitle_advisory import subtitle_advisory
    from .aivideo.subtitle_qa import PLATFORM_PROFILES, SubtitleCue
    from .repurpose_captions import compile_styled_captions

    srt_text = format_srt_cues(cues)
    workdir = filter_safe_ass_workdir(os.path.dirname(os.path.abspath(input_path_for_fallback)))
    with tempfile.TemporaryDirectory(prefix="kc_compile_cap_", dir=workdir) as stage:
        srt_file = os.path.join(stage, "captions.srt")
        ass_file = os.path.join(stage, "captions.ass")
        Path(srt_file).write_text(srt_text, encoding="utf-8")
        if caption_profile is not None:
            profile = PLATFORM_PROFILES[caption_profile]
            parsed_cues = [
                SubtitleCue(index=i, start=float(c["start"]), end=float(c["end"]), text=str(c["text"]))
                for i, c in enumerate(cues)
            ]
            styled = compile_styled_captions(
                parsed_cues,
                profile=profile,
                style_block=caption_block or "captions-minimal",
                words=word_timings,
            )
            ass_content = styled.script
            if style_metadata is not None:
                style_metadata.update(styled.metadata())
            Path(ass_file).write_text(ass_content, encoding="utf-8")
            qa = subtitle_advisory(
                input_path_for_fallback,
                srt_file,
                profile=caption_profile,
                burn_ass=ass_file,
                layouts=styled.layouts,
            )
            return ass_content, None, qa

        # Legacy layout path (16:9 / 1:1 with legacy_captions=True): judge against target variant geometry.
        force_style = parse_force_style(style or DEFAULT_SUBTITLE_STYLE)
        fd = os.open(ass_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        _convert_to_dimensioned_ass(srt_file, fd, "srt", (width, height), stage)
        ass_content = Path(ass_file).read_text(encoding="utf-8")
        _record_burn_style(ass_file, force_style)
        qa_profile = platform_profile_for(width, height)
        qa = subtitle_advisory(input_path_for_fallback, srt_file, profile=qa_profile, burn_ass=ass_file)
        return ass_content, force_style, qa


def _resolve_raw_cues_and_signals(
    analysis: SourceAnalysis,
    *,
    captions_srt: str | None,
    has_audio: bool,
    clip_mode: ClipMode,
    target_duration: float | None,
    max_duration: Any,
    selection_spans: Sequence[Sequence[float]] | None,
) -> list[dict[str, Any]]:
    raw_cues: list[dict[str, Any]] = []
    if captions_srt is not None:
        raw_cues = _parse_srt_or_segments(captions_srt)
    elif analysis.transcript_segments:
        raw_cues = [
            {"start": float(s.get("start") or 0.0), "end": float(s.get("end") or 0.0), "text": str(s.get("text") or "")}
            for s in analysis.transcript_segments
            if str(s.get("text") or "").strip()
        ]

    if (
        not raw_cues
        and not analysis.audio_signals
        and has_audio
        and clip_mode != "full"
        and selection_spans is None
        and os.path.isfile(analysis.source_path)
    ):
        from .product.highlight_discovery import extract_audio_energy_signals, resolve_effective_ceiling

        ceiling = resolve_effective_ceiling(
            clip_mode,
            target_duration=target_duration,
            preset_max_duration=max_duration,
        )
        if clip_mode == "highlight" or (ceiling is not None and analysis.duration > ceiling):
            try:
                extracted = extract_audio_energy_signals(analysis.source_path)
                analysis.audio_signals = [s.model_dump(mode="json") for s in extracted]
                _save_analysis_cache(analysis)
            except MCPVideoError as exc:
                if exc.code in {"process_ownership_unavailable", "process_cleanup_failed"}:
                    raise
            except (OSError, ValueError):
                pass
    return raw_cues


def _compile_variant_captions(
    analysis: SourceAnalysis,
    *,
    cap_block: str | None,
    raw_cues: Sequence[Mapping[str, Any]],
    source_range: SourceRange,
    width: int,
    height: int,
    aspect_ratio: str,
    captions_srt: str | None,
    legacy_captions: bool,
) -> dict[str, Any]:
    from .repurpose_captions import caption_layout

    state: dict[str, Any] = {
        "cues": (),
        "ass": None,
        "force_style": None,
        "qa": None,
        "layout_name": None,
        "profile": None,
        "reason": None,
        "style_meta": {},
    }
    if cap_block is None:
        return state
    shifted_cues = _shift_cues_to_range(raw_cues, source_range)
    if not shifted_cues:
        state["reason"] = "no_speech"
        return state
    caption_profile, caption_layout_name = caption_layout(
        {"width": width, "height": height, "aspect_ratio": aspect_ratio},
        legacy_captions=legacy_captions,
    )
    raw_words: Sequence[Mapping[str, Any]] = analysis.transcript_words
    if not raw_words and analysis.transcript_segments and captions_srt is None:
        raw_words = _extract_transcript_words({"segments": analysis.transcript_segments})
    shifted_words = _shift_words_to_range(raw_words, source_range) if raw_words else []
    style_meta: dict[str, Any] = {}
    ass_content, force_style, qa = _prepare_captions_for_variant(
        shifted_cues,
        width=width,
        height=height,
        caption_profile=caption_profile,
        legacy_captions=legacy_captions,
        style=None,
        input_path_for_fallback=analysis.source_path,
        caption_block=cap_block,
        word_timings=shifted_words or None,
        style_metadata=style_meta,
    )
    state.update(
        {
            "cues": tuple(shifted_cues),
            "ass": ass_content,
            "force_style": force_style,
            "qa": qa,
            "layout_name": caption_layout_name,
            "profile": caption_profile,
            "style_meta": style_meta,
        }
    )
    return state


def _compile_variant_overlays(
    analysis: SourceAnalysis,
    *,
    overlay_blocks: list[str],
    source_range: SourceRange,
    width: int,
    height: int,
    caption_cues: Sequence[Mapping[str, Any]],
    caption_qa: dict[str, Any] | None,
) -> dict[str, Any]:
    if not overlay_blocks:
        return {"intervals": (), "ass": None, "margin_v": None, "caption_qa": caption_qa}
    from .engine_repurpose import _OVERLAY_LABELS, _fail_caption_qa
    from .repurpose_end_card import _script as _overlay_script

    clip_dur = source_range.duration if source_range.duration > 0 else max(0.5, analysis.duration)
    scheduled = schedule_overlay_blocks(overlay_blocks, _OVERLAY_LABELS, duration=clip_dur)
    overlay_intervals = tuple(OverlayInterval(block=b, label=lbl, start=s, end=e) for b, lbl, s, e in scheduled)
    caption_ink_boxes: list[list[int]] = []
    caption_times: list[tuple[float, float]] = []
    if isinstance(caption_qa, dict) and isinstance(caption_qa.get("cue_ink_px"), list):
        for idx, box in enumerate(caption_qa["cue_ink_px"]):
            if isinstance(box, (list, tuple)) and len(box) == 4 and idx < len(caption_cues):
                caption_ink_boxes.append([int(v) for v in box])
                caption_times.append((float(caption_cues[idx]["start"]), float(caption_cues[idx]["end"])))
    overlay_margin_v, covered = measure_end_card_layout(
        overlay_blocks,
        _OVERLAY_LABELS,
        width=width,
        height=height,
        duration=clip_dur,
        caption_ink=caption_ink_boxes,
        profile=platform_profile_for(width, height),
        caption_times=caption_times if caption_ink_boxes else None,
    )
    if covered:
        caption_qa = _fail_caption_qa(caption_qa, "overlay_collision", covered)
    overlay_ass = _overlay_script(
        overlay_blocks,
        _OVERLAY_LABELS,
        width=width,
        height=height,
        duration=clip_dur,
        margin_v=overlay_margin_v,
    )
    return {"intervals": overlay_intervals, "ass": overlay_ass, "margin_v": overlay_margin_v, "caption_qa": caption_qa}


def _compile_variant_media(
    analysis: SourceAnalysis,
    *,
    preset: Mapping[str, Any],
    fit_mode: str,
    clip_mode: ClipMode,
    target_duration: float | None,
    selection_spans: Sequence[Sequence[float]] | None,
    captions_srt: str | None,
) -> dict[str, Any]:
    has_audio = analysis.audio_codec is not None
    width, height = int(preset["width"]), int(preset["height"])
    raw_cues = _resolve_raw_cues_and_signals(
        analysis,
        captions_srt=captions_srt,
        has_audio=has_audio,
        clip_mode=clip_mode,
        target_duration=target_duration,
        max_duration=preset.get("max_duration"),
        selection_spans=selection_spans,
    )
    source_range = resolve_clip_window(
        analysis.duration,
        clip_mode=clip_mode,
        target_duration=target_duration,
        max_duration=preset.get("max_duration"),
        selection_spans=selection_spans,
        transcript_segments=raw_cues,
        source_path=analysis.source_path,
        has_audio=has_audio,
        signals=analysis.audio_signals,
    )
    spatial = _build_spatial_transform(
        analysis, fit_mode=fit_mode, width=width, height=height, source_range=source_range
    )
    audio = AudioNormalizePlan(
        enabled=has_audio, target_lufs=float(preset["target_lufs"]), disposition="preserve" if has_audio else "remove"
    )
    return {
        "width": width,
        "height": height,
        "aspect_ratio": str(preset["aspect_ratio"]),
        "source_range": source_range,
        "spatial": spatial,
        "audio": audio,
        "raw_cues": raw_cues,
    }


def _assemble_compiled_plan(
    analysis: SourceAnalysis,
    *,
    platform: str,
    output_path: str,
    media: Mapping[str, Any],
    blocks: list[str],
    omitted: list[dict[str, str]],
    cap_block: str | None,
    cap: Mapping[str, Any],
    ov: Mapping[str, Any],
    captions_srt: str | None,
    caption_srt_output: str | None,
    requested_encoder: str,
    quality: QualityLevel,
) -> CompiledVariantPlan:
    style_meta = cap["style_meta"]
    return CompiledVariantPlan(
        platform=platform,
        aspect_ratio=media["aspect_ratio"],
        source_path=analysis.source_path,
        output_path=output_path,
        source_range=media["source_range"],
        fps=analysis.fps,
        sample_rate=analysis.sample_rate,
        has_audio=analysis.audio_codec is not None,
        spatial=media["spatial"],
        audio=media["audio"],
        blocks=tuple(blocks),
        omitted_blocks=tuple(omitted),
        caption_block=cap_block,
        caption_layout_name=cap["layout_name"],
        caption_profile=cap["profile"],
        caption_cues=cap["cues"],
        caption_ass_content=cap["ass"],
        caption_force_style=cap["force_style"],
        caption_qa=ov["caption_qa"],
        caption_reason=cap["reason"],
        caption_style_requested=style_meta.get("style_requested"),
        caption_style_applied=style_meta.get("style_applied"),
        caption_word_alignment=style_meta.get("word_alignment"),
        caption_degraded_from=style_meta.get("degraded_from"),
        caption_srt_path=(captions_srt or caption_srt_output) if cap["ass"] is not None else None,
        write_caption_srt=(cap["ass"] is not None and captions_srt is None and caption_srt_output is not None),
        overlay_intervals=ov["intervals"],
        overlay_ass_content=ov["ass"],
        overlay_margin_v=ov["margin_v"],
        encoder_profile=requested_encoder,
        quality=quality,
    )


def compile_variant(
    analysis: SourceAnalysis,
    *,
    platform: str,
    preset: Mapping[str, Any],
    output_path: str,
    fit_mode: str = "crop",
    clip_mode: ClipMode = "auto",
    target_duration: float | None = None,
    selection_spans: Sequence[Sequence[float]] | None = None,
    captions_srt: str | None = None,
    legacy_captions: bool = False,
    captions_enabled: bool = True,
    quality: QualityLevel = "high",
    requested_encoder: str = "libx264",
    caption_srt_output: str | None = None,
) -> CompiledVariantPlan:
    """Compile one platform variant into a ``CompiledVariantPlan`` without running a video encode."""
    from .engine_repurpose import _CAPTION_BLOCKS, _OVERLAY_BLOCKS, _resolve_variant_blocks

    blocks, omitted, _ops = _resolve_variant_blocks(
        list(preset["hyperframes_blocks"]),
        has_audio=analysis.audio_codec is not None,
        captions_ready=captions_enabled,
    )
    media = _compile_variant_media(
        analysis,
        preset=preset,
        fit_mode=fit_mode,
        clip_mode=clip_mode,
        target_duration=target_duration,
        selection_spans=selection_spans,
        captions_srt=captions_srt,
    )
    cap_block = next((b for b in blocks if b in _CAPTION_BLOCKS), None)
    cap = _compile_variant_captions(
        analysis,
        cap_block=cap_block,
        raw_cues=media["raw_cues"],
        source_range=media["source_range"],
        width=media["width"],
        height=media["height"],
        aspect_ratio=media["aspect_ratio"],
        captions_srt=captions_srt,
        legacy_captions=legacy_captions,
    )
    ov = _compile_variant_overlays(
        analysis,
        overlay_blocks=[b for b in blocks if b in _OVERLAY_BLOCKS],
        source_range=media["source_range"],
        width=media["width"],
        height=media["height"],
        caption_cues=cap["cues"],
        caption_qa=cap["qa"],
    )
    return _assemble_compiled_plan(
        analysis,
        platform=platform,
        output_path=output_path,
        media=media,
        blocks=blocks,
        omitted=omitted,
        cap_block=cap_block,
        cap=cap,
        ov=ov,
        captions_srt=captions_srt,
        caption_srt_output=caption_srt_output,
        requested_encoder=requested_encoder,
        quality=quality,
    )
