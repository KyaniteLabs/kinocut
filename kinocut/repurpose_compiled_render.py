"""Single-pass FFmpeg render, loudnorm, and variant step execution for compiled repurpose."""

from __future__ import annotations

import contextlib
import logging
import os
import tempfile
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any

from .defaults import DEFAULT_AUDIO_NORMALIZE_BITRATE, DEFAULT_AUDIO_NORMALIZE_TRUE_PEAK_DBTP
from .encoder_contract import run_with_encoder_contract
from .engine_audio_normalize import (
    _build_loudnorm_render_filter,
    _normalization_probe,
    _resample_filter,
)
from .engine_audio_validation import _run_audio_ffmpeg
from .engine_resize import VALID_FIT_MODES
from .engine_runtime_utils import (
    _build_edit_result,
    _get_audio_stream,
    _has_audio,
    _require_filter,
    _run_video_only,
    _timed_operation,
)
from .errors import MCPVideoError
from .ffmpeg_helpers import (
    _atomic_artifact,
    _atomic_output,
    _build_ffmpeg_cmd,
    _escape_ffmpeg_filter_path,
    _escape_ffmpeg_filter_value,
    _format_ffmpeg_number,
    _open_staged_writer,
    _run_ffmpeg,
    _run_ffmpeg_with_progress,
    _sanitize_ffmpeg_number,
)
from .models import EditResult, QualityLevel, QUALITY_PRESETS
from .repurpose_compiled_analysis import (
    VALID_CLIP_MODES,
    ClipMode,
    SourceAnalysis,
    _save_analysis_cache,
    format_srt_cues,
)
from .subtitles_common import filter_safe_ass_workdir

if TYPE_CHECKING:
    from .repurpose_compiled import CompiledVariantPlan


def validate_repurpose_modes(fit_mode: str, clip_mode: str) -> None:
    """Validate shared ``fit_mode`` and ``clip_mode`` repurpose arguments."""
    if fit_mode not in VALID_FIT_MODES:
        raise MCPVideoError(
            "fit_mode must be crop, blur, reframe, or pad",
            error_type="validation_error",
            code="invalid_parameter",
        )
    if clip_mode not in VALID_CLIP_MODES:
        raise MCPVideoError(
            "clip_mode must be auto, highlight, or full",
            error_type="validation_error",
            code="invalid_parameter",
        )


def source_info_view(analysis: SourceAnalysis) -> Any:
    """Build the minimal probe-like view consumed by ``engine_repurpose._build_manifest``."""
    return type(
        "_SourceInfo",
        (),
        {
            "duration": analysis.duration,
            "display_resolution": analysis.display_resolution,
            "aspect_ratio": analysis.aspect_ratio,
            "audio_codec": analysis.audio_codec,
        },
    )()


def run_repurpose_variants(
    analysis: SourceAnalysis,
    manifest: dict[str, Any],
    package_dir: str,
    created_dirs: list[str],
    *,
    fit_mode: str,
    clip_mode: ClipMode,
    target_duration: float | None,
    captions_srt: str | None,
    captions_enabled: bool,
    include_release_checkpoint: bool,
    min_score: float,
    profile: str | None,
    profile_reason: str | None,
    legacy_captions: bool,
    logger: logging.Logger,
) -> None:
    """Render every manifest variant and record or discard package artifacts on failure."""
    from . import engine_repurpose as _er

    produced: list[str] = []
    platform: str | None = None
    try:
        for variant in manifest["variants"]:
            platform = str(variant["platform"])
            platform_dir = os.path.join(package_dir, platform)
            if not os.path.isdir(platform_dir):
                created_dirs.append(platform_dir)
            os.makedirs(platform_dir, exist_ok=True)
            _er._render_variant(
                analysis,
                platform_dir,
                variant,
                fit_mode=fit_mode,
                clip_mode=clip_mode,
                target_duration=target_duration,
                captions_srt=captions_srt,
                captions_enabled=captions_enabled,
                include_release_checkpoint=include_release_checkpoint,
                min_score=min_score,
                profile=profile,
                profile_reason=profile_reason,
                produced=produced,
                legacy_captions=legacy_captions,
            )
        manifest["manifest_path"] = _er._write_manifest(
            manifest, package_dir, _er.RENDER_MANIFEST, allow_replace_owned=True
        )
    except Exception as exc:
        removed, kept = _er._discard_failed_render(produced, created_dirs, package_dir=package_dir)
        logger.warning("Repurpose failed: removed %d rendered path(s), kept %d", removed, kept)
        failed_gates = _er._gate_failures(exc, platform=platform)
        if failed_gates is not None:
            _er._write_failure_record(manifest, package_dir, failed_gates, exc)
        raise


def _build_loudnorm_fade_filter(
    probe_data: Mapping[str, Any],
    *,
    duration: float | None,
    fade_seconds: float,
) -> str:
    audio_stream = _get_audio_stream(dict(probe_data)) or {}
    stream_dur = float(audio_stream.get("duration") or 0.0)
    eff_dur = duration if duration is not None and duration > 0 else stream_dur
    if eff_dur <= 0:
        return ""
    boundary = min(fade_seconds, eff_dur / 2.0)
    if boundary <= 0:
        return ""
    b_s = _escape_ffmpeg_filter_value(str(_sanitize_ffmpeg_number(boundary, "fade_seconds")))
    out_s = _escape_ffmpeg_filter_value(str(_sanitize_ffmpeg_number(max(0.0, eff_dur - boundary), "fade_out")))
    return f"afade=t=in:st=0:d={b_s},afade=t=out:st={out_s}:d={b_s},"


def _measure_loudnorm_pass1(
    input_path: str,
    *,
    fade_filter: str,
    target_s: str,
    lra_s: str,
    peak_s: str,
    start: float,
    duration: float | None,
) -> str:
    pass1_cmd: list[str] = ["-xerror"]
    if start > 0:
        pass1_cmd.extend(["-ss", _format_ffmpeg_number(start)])
    pass1_cmd.extend(["-i", input_path])
    if duration is not None and duration > 0:
        pass1_cmd.extend(["-t", _format_ffmpeg_number(duration)])
    pass1_cmd.extend(
        [
            "-vn",
            "-map",
            "0:a:0",
            "-af",
            f"{fade_filter}loudnorm=I={target_s}:LRA={lra_s}:TP={peak_s}:print_format=json",
            "-f",
            "null",
            "-",
        ]
    )
    return _run_audio_ffmpeg(pass1_cmd, runner=_run_ffmpeg).stderr


def build_loudnorm_audio_filter(
    input_path: str,
    *,
    target_lufs: float,
    lra: float = 11.0,
    true_peak_dbtp: float = DEFAULT_AUDIO_NORMALIZE_TRUE_PEAK_DBTP,
    fade_seconds: float = 0.01,
    start: float = 0.0,
    duration: float | None = None,
    analysis: SourceAnalysis | None = None,
) -> tuple[str | None, tuple[str, ...]]:
    """Measure loudnorm pass-1 (cached on *analysis*) and return the pass-2 ``-af`` string."""
    _require_filter("loudnorm", "Audio normalization")
    cache_key = f"{start:.3f}:{(duration or 0.0):.3f}:{target_lufs:.2f}:{lra:.2f}:{true_peak_dbtp:.2f}"
    if analysis is not None and cache_key in analysis.loudnorm_measurements:
        cached = analysis.loudnorm_measurements[cache_key]
        return cached.get("audio_filter"), tuple(cached.get("warnings") or ())

    probe_data = _normalization_probe(input_path)
    if not _has_audio(probe_data):
        return None, ("input_has_no_audio_stream: nothing was normalized.",)

    target_s = _escape_ffmpeg_filter_value(str(_sanitize_ffmpeg_number(target_lufs, "target_lufs")))
    lra_s = _escape_ffmpeg_filter_value(str(_sanitize_ffmpeg_number(lra, "lra")))
    peak_s = _escape_ffmpeg_filter_value(str(_sanitize_ffmpeg_number(true_peak_dbtp, "true_peak_dbtp")))
    fade_filter = _build_loudnorm_fade_filter(probe_data, duration=duration, fade_seconds=fade_seconds)
    stderr = _measure_loudnorm_pass1(
        input_path,
        fade_filter=fade_filter,
        target_s=target_s,
        lra_s=lra_s,
        peak_s=peak_s,
        start=start,
        duration=duration,
    )
    render_filter, warnings, _measured = _build_loudnorm_render_filter(
        fade_filter, target_s, lra_s, peak_s, stderr, _resample_filter(probe_data)
    )
    if analysis is not None:
        analysis.loudnorm_measurements[cache_key] = {"audio_filter": render_filter, "warnings": list(warnings)}
        _save_analysis_cache(analysis)
    return render_filter, tuple(warnings)


def _write_temp_ass(content: str, workdir: str) -> str:
    fd, path = tempfile.mkstemp(suffix=".ass", dir=workdir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            fd = -1
            handle.write(content)
    finally:
        if fd >= 0:
            with contextlib.suppress(OSError):
                os.close(fd)
    return path


def _stage_burn_filters(
    video_filter: str,
    workdir: str,
    caption_ass_content: str | None,
    caption_force_style: str | None,
    overlay_ass_content: str | None,
    temp_ass_files: list[str],
) -> str:
    full_vf = video_filter
    if caption_ass_content is not None:
        cap_ass_path = _write_temp_ass(caption_ass_content, workdir)
        temp_ass_files.append(cap_ass_path)
        sub_filter = f"subtitles={_escape_ffmpeg_filter_path(cap_ass_path)}"
        if caption_force_style is not None:
            sub_filter += f":force_style='{caption_force_style}'"
        full_vf = f"{full_vf},{sub_filter}"
    if overlay_ass_content is not None:
        ov_ass_path = _write_temp_ass(overlay_ass_content, workdir)
        temp_ass_files.append(ov_ass_path)
        full_vf = f"{full_vf},subtitles={_escape_ffmpeg_filter_path(ov_ass_path)}"
    return full_vf


def _build_single_pass_io(
    input_path: str,
    *,
    start: float | None,
    duration: float | None,
    audio_filter: str | None,
    has_audio: bool,
    audio_codec: str | None,
    extra: list[str] | None,
) -> tuple[list[str], list[str], str | None, str | None]:
    trim_prefix: list[str] = []
    if start is not None and start > 0:
        trim_prefix.extend(["-ss", _format_ffmpeg_number(start)])
    trim_prefix.extend(["-i", input_path])

    out_extra: list[str] = ["-pix_fmt", "yuv420p", "-map", "0:v:0"]
    eff_audio_codec: str | None = None
    eff_audio_filter: str | None = None
    if has_audio and audio_codec is not None:
        out_extra.extend(["-map", "0:a:0?"])
        eff_audio_codec = audio_codec
        eff_audio_filter = audio_filter
    if duration is not None and duration > 0:
        out_extra.extend(["-t", _format_ffmpeg_number(duration)])
    if extra:
        out_extra.extend(extra)
    return trim_prefix, out_extra, eff_audio_codec, eff_audio_filter


def _execute_single_pass_encode(
    output_path: str,
    *,
    full_vf: str,
    trim_prefix: list[str],
    out_extra: list[str],
    eff_audio_codec: str | None,
    eff_audio_filter: str | None,
    audio_bitrate: str | None,
    preset: Mapping[str, Any],
    requested_encoder: str,
    allow_encoder_fallback: bool,
    est_duration: float | None,
    on_progress: Callable[[float], None] | None,
) -> EditResult:
    with _timed_operation() as timing, _atomic_output(output_path) as staged:

        def _build_cmd(encoder: str) -> list[str]:
            cmd = _build_ffmpeg_cmd(
                output_path=staged,
                video_codec=encoder,
                video_filter=full_vf,
                audio_codec=eff_audio_codec,
                audio_filter=eff_audio_filter,
                audio_bitrate=audio_bitrate,
                crf=preset["crf"],
                preset=preset["preset"],
                extra=out_extra,
                allow_encoder_fallback=False,
            )
            return [*trim_prefix, *cmd]

        def _run_fn(args: list[str]) -> Any:
            if on_progress is None:
                return _run_video_only(_run_ffmpeg, args) if eff_audio_codec == "copy" else _run_ffmpeg(args)
            if eff_audio_codec == "copy":
                return _run_video_only(_run_ffmpeg_with_progress, args, est_duration, on_progress)
            return _run_ffmpeg_with_progress(args, est_duration, on_progress)

        _, selection = run_with_encoder_contract(
            requested_encoder,
            build_cmd=_build_cmd,
            run_fn=_run_fn,
            allow_fallback=allow_encoder_fallback,
        )
        result = _build_edit_result(staged, "repurpose", timing)
    result.output_path = output_path
    result.elapsed_ms = timing["elapsed_ms"]
    result.encoder_metadata = selection.to_metadata()
    return result


def render_single_pass(
    input_path: str,
    output_path: str,
    *,
    video_filter: str,
    audio_filter: str | None = None,
    has_audio: bool = True,
    audio_codec: str | None = "aac",
    audio_bitrate: str | None = None,
    start: float | None = None,
    duration: float | None = None,
    quality: QualityLevel = "high",
    requested_encoder: str = "libx264",
    allow_encoder_fallback: bool = True,
    caption_ass_content: str | None = None,
    caption_force_style: str | None = None,
    overlay_ass_content: str | None = None,
    on_progress: Callable[[float], None] | None = None,
    estimated_duration: float | None = None,
    extra: list[str] | None = None,
) -> EditResult:
    """Shared single-pass FFmpeg render kernel with staged ASS burn-ins and encoder contract."""
    if caption_ass_content is not None or overlay_ass_content is not None:
        _require_filter("subtitles", "Subtitle burn-in")

    preset = QUALITY_PRESETS[quality]
    workdir = filter_safe_ass_workdir(os.path.dirname(os.path.abspath(output_path)))
    temp_ass_files: list[str] = []
    try:
        full_vf = _stage_burn_filters(
            video_filter, workdir, caption_ass_content, caption_force_style, overlay_ass_content, temp_ass_files
        )
        trim_prefix, out_extra, eff_audio_codec, eff_audio_filter = _build_single_pass_io(
            input_path,
            start=start,
            duration=duration,
            audio_filter=audio_filter,
            has_audio=has_audio,
            audio_codec=audio_codec,
            extra=extra,
        )
        return _execute_single_pass_encode(
            output_path,
            full_vf=full_vf,
            trim_prefix=trim_prefix,
            out_extra=out_extra,
            eff_audio_codec=eff_audio_codec,
            eff_audio_filter=eff_audio_filter,
            audio_bitrate=audio_bitrate,
            preset=preset,
            requested_encoder=requested_encoder,
            allow_encoder_fallback=allow_encoder_fallback,
            est_duration=estimated_duration or duration,
            on_progress=on_progress,
        )
    finally:
        for temp_path in temp_ass_files:
            with contextlib.suppress(OSError):
                os.unlink(temp_path)


def render_variant(
    plan: CompiledVariantPlan,
    *,
    analysis: SourceAnalysis | None = None,
    on_progress: Callable[[float], None] | None = None,
) -> EditResult:
    """Execute one ``CompiledVariantPlan`` in a single FFmpeg video encode."""
    audio_filter = plan.audio.audio_filter
    if plan.audio.enabled and audio_filter is None:
        audio_filter, _warnings = build_loudnorm_audio_filter(
            plan.source_path,
            target_lufs=plan.audio.target_lufs,
            lra=plan.audio.lra,
            true_peak_dbtp=plan.audio.true_peak_dbtp,
            fade_seconds=plan.audio.fade_seconds,
            start=plan.source_range.start,
            duration=plan.source_range.duration if plan.source_range.duration > 0 else None,
            analysis=analysis,
        )

    if plan.write_caption_srt and plan.caption_srt_path and plan.caption_cues:
        os.makedirs(os.path.dirname(plan.caption_srt_path), exist_ok=True)
        srt_bytes = format_srt_cues(plan.caption_cues).encode("utf-8")
        with (
            _atomic_artifact(plan.caption_srt_path, allow_recorded=True) as staged_srt,
            _open_staged_writer(staged_srt) as stream,
        ):
            stream.write(srt_bytes)

    is_trimmed = plan.source_range.start > 0 or (
        analysis is not None and analysis.duration > 0 and plan.source_range.end < analysis.duration - 1e-3
    )
    return render_single_pass(
        plan.source_path,
        plan.output_path,
        video_filter=plan.spatial.video_filter,
        audio_filter=audio_filter,
        has_audio=plan.has_audio and plan.audio.disposition != "remove",
        audio_codec="aac" if plan.has_audio and plan.audio.disposition != "remove" else None,
        audio_bitrate=DEFAULT_AUDIO_NORMALIZE_BITRATE if audio_filter else None,
        start=plan.source_range.start if is_trimmed else None,
        duration=plan.source_range.duration if is_trimmed else None,
        quality=plan.quality,
        requested_encoder=plan.encoder_profile,
        allow_encoder_fallback=plan.allow_encoder_fallback,
        caption_ass_content=plan.caption_ass_content,
        caption_force_style=plan.caption_force_style,
        overlay_ass_content=plan.overlay_ass_content,
        on_progress=on_progress,
        estimated_duration=plan.source_range.duration,
    )


def populate_variant_metadata(
    variant: dict[str, Any],
    compiled: CompiledVariantPlan,
    *,
    clip_mode: str,
) -> None:
    """Populate compiled source-range, fit-mode, and caption fields on a variant dict."""
    variant["fit_mode"] = compiled.spatial.fit_mode
    variant["clip_mode"] = clip_mode
    variant["source_range"] = {"start": compiled.source_range.start, "end": compiled.source_range.end}
    if compiled.caption_block is not None:
        if compiled.caption_ass_content is not None:
            captions_meta: dict[str, Any] = {
                "block": compiled.caption_block,
                "rendered": True,
                "qa": compiled.caption_qa,
                "layout": compiled.caption_layout_name,
            }
            if compiled.caption_style_requested is not None:
                captions_meta["style_requested"] = compiled.caption_style_requested
            if compiled.caption_style_applied is not None:
                captions_meta["style_applied"] = compiled.caption_style_applied
            if compiled.caption_word_alignment is not None:
                captions_meta["word_alignment"] = compiled.caption_word_alignment
            if compiled.caption_degraded_from is not None:
                captions_meta["degraded_from"] = compiled.caption_degraded_from
            if compiled.caption_srt_path:
                captions_meta["srt_path"] = compiled.caption_srt_path
            variant["captions"] = captions_meta
        else:
            variant["captions"] = {
                "block": compiled.caption_block,
                "rendered": False,
                "reason": compiled.caption_reason or "no_speech",
            }


def _validate_variant_step_args(
    platform: str,
    fit_mode: str,
    clip_mode: ClipMode,
    moment_selection_record_id: str | None,
    get_spans_fn: Callable[[str], list[list[float]] | None],
    platform_presets: Mapping[str, dict[str, Any]],
) -> tuple[dict[str, Any], list[list[float]] | None]:
    if platform not in platform_presets:
        raise MCPVideoError(
            f"Unknown repurpose platform: {platform!r}",
            error_type="validation_error",
            code="invalid_platform",
        )
    validate_repurpose_modes(fit_mode, clip_mode)
    selection_spans: list[list[float]] | None = None
    if moment_selection_record_id is not None:
        selection_spans = get_spans_fn(moment_selection_record_id)
        if not selection_spans:
            raise MCPVideoError(
                "Bound moment selection spans could not be resolved",
                error_type="validation_error",
                code="moment_selection_unresolved",
            )
    return platform_presets[platform], selection_spans


def repurpose_variant_step(
    input_path: str,
    output_path: str,
    *,
    platform: str,
    fit_mode: str = "crop",
    clip_mode: ClipMode = "auto",
    target_duration: float | None = None,
    legacy_captions: bool = False,
    moment_selection_record_id: str | None = None,
    analysis_cache_dir: str | None = None,
) -> dict[str, Any]:
    """Internal workflow adapter executing one compiled repurpose variant in a single pass."""
    from . import repurpose_compiled as _rc
    from .engine_repurpose import (
        PLATFORM_PRESETS,
        _CAPTION_BLOCKS,
        _assert_caption_qa,
        _captions_ready,
        probe as repurpose_probe,
    )

    preset, selection_spans = _validate_variant_step_args(
        platform, fit_mode, clip_mode, moment_selection_record_id, _rc.get_bound_selection_spans, PLATFORM_PRESETS
    )
    captions_ok = _captions_ready()
    has_cap_block = any(b in _CAPTION_BLOCKS for b in preset["hyperframes_blocks"])
    need_transcript = captions_ok and (has_cap_block or (clip_mode != "full" and selection_spans is None))
    analysis = _rc.analyze_source(
        input_path,
        need_transcript=need_transcript,
        need_reframe_focus=(fit_mode == "reframe"),
        cache_dir=analysis_cache_dir,
        probe_fn=repurpose_probe,
    )
    compiled = _rc.compile_variant(
        analysis,
        platform=platform,
        preset=preset,
        output_path=output_path,
        fit_mode=fit_mode,
        clip_mode=clip_mode,
        target_duration=target_duration,
        selection_spans=selection_spans,
        legacy_captions=legacy_captions,
        captions_enabled=captions_ok,
    )
    variant_meta: dict[str, Any] = {"platform": platform, "aspect_ratio": preset["aspect_ratio"]}
    _rc.populate_variant_metadata(variant_meta, compiled, clip_mode=clip_mode)
    _assert_caption_qa(variant_meta)
    rendered_edit = _rc.render_variant(compiled, analysis=analysis)
    return {
        "platform": platform,
        "output_path": rendered_edit.output_path,
        "source_range": {"start": compiled.source_range.start, "end": compiled.source_range.end},
        "encoder_metadata": rendered_edit.encoder_metadata,
    }
