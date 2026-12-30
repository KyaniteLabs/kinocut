"""CLI handlers for media processing commands."""

from __future__ import annotations

import json as _json
import sys
from typing import Any

from .common import _parse_json_arg, _with_spinner
from .formatting import (
    _format_audio_waveform,
    _format_batch_text,
    _format_compare_quality,
    _format_detect_scenes,
    _format_edit_text,
    _format_export_frames,
    _format_generate_subtitles,
    _format_read_metadata,
    _format_templates,
    console,
)
from .runner import CommandRunner, _out, engine_cmd, plain_cmd


def _register_filter_commands(runner: CommandRunner) -> None:
    from ..engine import apply_filter

    def _filter(a, j):
        _out(
            _with_spinner(
                "Applying filter...",
                apply_filter,
                a.input,
                filter_type=a.filter_type,
                params=_parse_json_arg(a.params, "params", json_mode=j) if a.params else {},
                output_path=a.output,
                crf=a.crf,
                preset=a.preset,
            ),
            j,
            _format_edit_text,
        )

    runner.register("filter", _filter)

    def _blur(a, j):
        _out(
            _with_spinner(
                "Applying blur...",
                apply_filter,
                a.input,
                filter_type="blur",
                params={"radius": a.radius, "strength": a.strength},
                output_path=a.output,
            ),
            j,
            _format_edit_text,
        )

    runner.register("blur", _blur)
    runner.register(
        "reverse",
        engine_cmd(
            "mcp_video.engine:reverse", "Reversing...", "input", formatter=_format_edit_text, output_path="output"
        ),
    )
    runner.register(
        "chroma-key",
        engine_cmd(
            "mcp_video.engine:chroma_key",
            "Removing green screen...",
            "input",
            formatter=_format_edit_text,
            color="color",
            similarity="similarity",
            blend="blend",
            output_path="output",
        ),
    )

    def _color_grade(a, j):
        _out(
            _with_spinner(
                "Applying color grade...",
                apply_filter,
                a.input,
                filter_type="color_preset",
                params={"preset": a.preset},
                output_path=a.output,
            ),
            j,
            _format_edit_text,
        )

    runner.register("color-grade", _color_grade)


def _register_audio_commands(runner: CommandRunner) -> None:
    from ..engine import generate_subtitles, normalize_audio

    def _normalize(a, j):
        _out(
            _with_spinner(
                "Normalizing audio...",
                normalize_audio,
                a.input,
                target_lufs=a.lufs,
                output_path=a.output,
                **({"lra": a.lra} if a.lra is not None else {}),
                **({"true_peak_dbtp": a.true_peak_dbtp} if a.true_peak_dbtp is not None else {}),
                **({"fade_seconds": a.fade_seconds} if a.fade_seconds is not None else {}),
            ),
            j,
            _format_edit_text,
        )

    runner.register("normalize-audio", _normalize)

    def _audio_waveform(a, j):
        from ..engine import audio_waveform
        from ..ffmpeg_helpers import _atomic_artifact, _open_staged_writer

        res = _with_spinner("Extracting waveform...", audio_waveform, a.input, bins=a.bins)
        if a.output:
            payload = res.model_dump(mode="json") if hasattr(res, "model_dump") else res
            encoded = (_json.dumps(payload, indent=2) + "\n").encode("utf-8")
            with _atomic_artifact(a.output) as staged, _open_staged_writer(staged) as stream:
                stream.write(encoded)
        _out(res, j, _format_audio_waveform)

    runner.register("audio-waveform", _audio_waveform)

    def _gen_subs(a, j):
        _out(
            _with_spinner(
                "Generating subtitles...",
                generate_subtitles,
                _parse_json_arg(a.entries, "entries", json_mode=j),
                a.input,
                burn=a.burn,
                output_path=a.output,
            ),
            j,
            _format_generate_subtitles,
        )

    runner.register("generate-subtitles", _gen_subs)


def _register_composition_commands(runner: CommandRunner) -> None:
    runner.register(
        "overlay-video",
        engine_cmd(
            "mcp_video.engine:overlay_video",
            "Compositing overlay...",
            "background",
            formatter=_format_edit_text,
            overlay_path="overlay",
            position="position",
            width="width",
            height="height",
            opacity="opacity",
            start_time="start_time",
            duration="duration",
            output_path="output",
            crf="crf",
            preset="preset",
        ),
    )
    runner.register(
        "split-screen",
        engine_cmd(
            "mcp_video.engine:split_screen",
            "Creating split screen...",
            "left",
            formatter=_format_edit_text,
            right_path="right",
            layout="layout",
            output_path="output",
        ),
    )


def _cmd_create_from_images(a, j) -> None:
    """Run ``create-from-images`` from positional paths or ``--list``, never both."""
    from ..engine_images import create_from_images
    from ..errors import MCPVideoError

    inputs = a.inputs or None
    if inputs and a.list_file:
        raise MCPVideoError(
            "Provide either input image paths or --list, not both",
            error_type="validation_error",
            code="conflicting_inputs",
        )
    if not inputs and not a.list_file:
        raise MCPVideoError(
            "No images provided",
            error_type="validation_error",
            code="empty_images",
        )
    _out(
        _with_spinner(
            "Creating video from images...",
            create_from_images,
            inputs,
            output_path=a.output,
            fps=a.fps,
            list_file=a.list_file,
        ),
        j,
        _format_edit_text,
    )


def _register_batch_commands(runner: CommandRunner) -> None:
    from ..engine import compare_quality, export_frames, video_batch

    def _batch(a, j):
        result = video_batch(
            a.inputs,
            operation=a.operation,
            params=_parse_json_arg(a.params, "params", json_mode=j) if a.params else {},
            output_dir=a.output_dir,
        )
        _out(result, j, _format_batch_text)
        if isinstance(result, dict) and result.get("success") is False:
            sys.exit(1)

    runner.register("batch", _batch)
    runner.register(
        "detect-scenes",
        engine_cmd(
            "mcp_video.engine:detect_scenes",
            "Detecting scenes...",
            "input",
            formatter=_format_detect_scenes,
            threshold="threshold",
            min_scene_duration="min_duration",
        ),
    )

    runner.register("create-from-images", _cmd_create_from_images)

    def _export_frames(a, j):
        _out(
            _with_spinner(
                "Exporting frames...",
                export_frames,
                a.input,
                output_dir=a.output_dir,
                fps=a.fps,
                format="mjpeg" if a.image_format == "jpg" else a.image_format,
            ),
            j,
            lambda res: _format_export_frames(res, a.image_format),
        )

    runner.register("export-frames", _export_frames)

    def _compare(a, j):
        _out(
            _with_spinner(
                "Comparing quality...",
                compare_quality,
                a.original,
                a.distorted,
                metrics=a.metrics if a.metrics else None,
            ),
            j,
            _format_compare_quality,
        )

    runner.register("compare-quality", _compare)


def _register_metadata_commands(runner: CommandRunner) -> None:
    from ..engine import write_metadata

    runner.register(
        "read-metadata", plain_cmd("mcp_video.engine:read_metadata", "input", formatter=_format_read_metadata)
    )

    def _write_meta(a, j):
        try:
            tags = _json.loads(a.tags)
        except _json.JSONDecodeError as e:
            console.print(f"[bold red]Invalid JSON in --tags: {e}[/bold red]")
            raise SystemExit(1) from None
        _out(
            _with_spinner("Writing metadata...", write_metadata, a.input, metadata=tags, output_path=a.output),
            j,
            _format_edit_text,
        )

    runner.register("write-metadata", _write_meta)
    runner.register(
        "stabilize",
        engine_cmd(
            "mcp_video.engine:stabilize",
            "Stabilizing...",
            "input",
            formatter=_format_edit_text,
            smoothing="smoothing",
            zooming="zooming",
            output_path="output",
        ),
    )
    runner.register(
        "apply-mask",
        engine_cmd(
            "mcp_video.engine:apply_mask",
            "Applying mask...",
            "input",
            formatter=_format_edit_text,
            mask_path="mask",
            feather="feather",
            output_path="output",
        ),
    )


def _register_template_commands(runner: CommandRunner) -> None:
    def _templates(a, j):
        from ..templates import TEMPLATES

        _out(
            {
                "success": True,
                "templates": {
                    name: {
                        "tiktok": "TikTok (9:16, 1080x1920) — vertical video with optional caption and music",
                        "youtube-shorts": "YouTube Shorts (9:16) — title at top, vertical video",
                        "instagram-reel": "Instagram Reel (9:16) — caption at bottom, vertical video",
                        "youtube": "YouTube (16:9, 1920x1080) — horizontal video with title card and outro",
                        "instagram-post": "Instagram Post (1:1, 1080x1080) — square video with caption",
                    }.get(name, "")
                    for name in TEMPLATES
                },
            },
            j,
            _format_templates,
        )

    runner.register("templates", _templates)

    def _template(a, j):
        from ..engine import edit_timeline
        from ..templates import TEMPLATES

        kwargs = {"video_path": a.input, "output_path": a.output}
        for attr, key in [(a.caption, "caption"), (a.title, "title"), (a.music, "music_path"), (a.outro, "outro_path")]:
            if attr:
                kwargs[key] = attr
        _out(
            _with_spinner(
                f"Applying {a.name} template...", edit_timeline, TEMPLATES[a.name](**kwargs), output_path=a.output
            ),
            j,
            _format_edit_text,
        )

    runner.register("template", _template)

    def _repurpose_plan(a, j):
        from ..engine_repurpose import repurpose_plan

        _out(
            repurpose_plan(a.input, output_dir=a.output_dir, platforms=a.platforms),
            j,
            print,
        )

    runner.register("repurpose-plan", _repurpose_plan)

    def _repurpose(a, j):
        from ..engine_repurpose import repurpose

        _out(
            _with_spinner(
                "Rendering repurposing package...",
                repurpose,
                a.input,
                output_dir=a.output_dir,
                platforms=a.platforms,
                include_release_checkpoint=not a.skip_release_checkpoint,
                min_score=a.min_score,
                fit_mode=a.fit_mode,
                clip_mode=getattr(a, "clip_mode", "auto"),
                target_duration=getattr(a, "target_duration", None),
                legacy_captions=getattr(a, "legacy_captions", False),
            ),
            j,
            print,
        )

    runner.register("repurpose", _repurpose)


def _register_hls_commands(runner: CommandRunner) -> None:
    def _hls(a, j):
        from ..engine import hls_segment

        controls = {
            name: value
            for name in ("segment_duration", "playlist_name", "qualities")
            if (value := getattr(a, name)) is not None
        }
        _out(
            _with_spinner("Creating HLS package...", hls_segment, a.input, output_dir=a.output_dir, **controls),
            j,
            _format_edit_text,
        )

    runner.register("hls-segment", _hls)


def handle_media_commands(args: Any, *, use_json: bool) -> bool:
    runner = CommandRunner(args, use_json)
    _register_filter_commands(runner)
    _register_audio_commands(runner)
    _register_composition_commands(runner)
    _register_batch_commands(runner)
    _register_metadata_commands(runner)
    _register_template_commands(runner)
    _register_hls_commands(runner)
    return runner.dispatch()
