"""CLI handlers for AI-powered video commands."""

from __future__ import annotations

from typing import Any

from ._dispatch import output_path_payload, run_with_output
from .common import _with_spinner as _with_spinner
from .formatting import (
    _format_ai_color_grade,
    _format_ai_remove_silence,
    _format_ai_scene_detect,
    _format_ai_stem_separation,
    _format_ai_transcribe,
    _format_ai_upscale,
    _format_video_analyze,
)
from .runner import CommandRunner, _out as _out


def _register_analysis_commands(runner: CommandRunner) -> None:
    """Register AI transcription and video analysis commands."""

    def _transcribe(a, j):
        from ..ai_engine import ai_transcribe

        run_with_output(
            "Transcribing...",
            ai_transcribe,
            j,
            a.input,
            output_srt=a.output,
            model=a.model,
            language=a.language,
            formatter=lambda res: _format_ai_transcribe(res, a.output),
        )

    def _analyze(a, j):
        from ..ai_engine import analyze_video

        run_with_output(
            "Analysing video...",
            analyze_video,
            j,
            a.input,
            whisper_model=a.model,
            language=a.language,
            scene_threshold=a.scene_threshold,
            include_transcript=not a.no_transcript,
            include_scenes=not a.no_scenes,
            include_audio=not a.no_audio,
            include_quality=not a.no_quality,
            include_chapters=not a.no_chapters,
            include_colors=not a.no_colors,
            output_srt=a.output_srt,
            output_txt=a.output_txt,
            output_md=a.output_md,
            output_json=a.output_json,
            formatter=lambda res: _format_video_analyze(res, a.no_transcript),
        )

    runner.register("video-ai-transcribe", _transcribe)
    runner.register("video-analyze", _analyze)


def _register_enhancement_commands(runner: CommandRunner) -> None:
    """Register AI upscaling, stem separation, scene detection, grading, and silence removal."""
    runner.register("video-ai-upscale", _ai_upscale)
    runner.register("video-ai-stem-separation", _ai_stem_sep)
    runner.register("video-ai-scene-detect", _ai_scene_detect)
    runner.register("video-ai-color-grade", _ai_color_grade)
    runner.register("video-ai-remove-silence", _ai_remove_silence)


def _ai_upscale(a: Any, j: bool) -> None:
    from ..ai_engine import ai_upscale

    run_with_output(
        "Upscaling...",
        ai_upscale,
        j,
        a.input,
        a.output,
        scale=a.scale,
        model=a.model,
        formatter=lambda res: _format_ai_upscale(res, a.scale),
        json_transform=output_path_payload,
    )


def _ai_stem_sep(a: Any, j: bool) -> None:
    from ..ai_engine import ai_stem_separation

    run_with_output(
        "Separating stems...",
        ai_stem_separation,
        j,
        a.input,
        a.output_dir,
        stems=a.stems,
        model=a.model,
        formatter=_format_ai_stem_separation,
        json_transform=lambda r: r if isinstance(r, dict) else {"stems": r},
    )


def _ai_scene_detect(a: Any, j: bool) -> None:
    from ..ai_engine import ai_scene_detect

    run_with_output(
        "Detecting scenes (AI)...",
        ai_scene_detect,
        j,
        a.input,
        threshold=a.threshold,
        use_ai=a.use_ai,
        formatter=_format_ai_scene_detect,
        json_transform=lambda r: r if isinstance(r, dict) else {"scenes": r},
    )


def _ai_color_grade(a: Any, j: bool) -> None:
    from ..ai_engine import ai_color_grade

    run_with_output(
        "Color grading...",
        ai_color_grade,
        j,
        a.input,
        a.output,
        reference=a.reference,
        style=a.style,
        formatter=lambda res: _format_ai_color_grade(res, a.style),
        json_transform=output_path_payload,
    )


def _ai_remove_silence(a: Any, j: bool) -> None:
    from ..ai_engine import ai_remove_silence

    run_with_output(
        "Removing silence...",
        ai_remove_silence,
        j,
        a.input,
        a.output,
        silence_threshold=a.silence_threshold,
        min_silence_duration=a.min_silence_duration,
        keep_margin=a.keep_margin,
        formatter=_format_ai_remove_silence,
        json_transform=output_path_payload,
    )


def handle_ai_commands(args: Any, *, use_json: bool) -> bool:
    """Handle AI video commands extracted from the main dispatcher."""
    runner = CommandRunner(args, use_json)
    _register_analysis_commands(runner)
    _register_enhancement_commands(runner)
    return runner.dispatch()
