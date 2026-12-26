"""CLI handlers for Hyperframes commands."""

from __future__ import annotations

from typing import Any

from ..defaults import DEFAULT_REMOVE_BACKGROUND_MASK_INTERVAL
from ._dispatch import model_dict, run_with_output
from .common import _parse_json_arg, _with_spinner
from .formatting import (
    _format_hyperframes_add_block,
    _format_hyperframes_compositions,
    _format_hyperframes_doctor,
    _format_hyperframes_init,
    _format_hyperframes_pipeline,
    _format_hyperframes_preview,
    _format_hyperframes_render,
    _format_hyperframes_still,
    _format_hyperframes_validate,
)
from .runner import CommandRunner, _out


def _variables(a: Any, json_mode: bool) -> Any | None:
    value = getattr(a, "variables", None)
    return None if value is None else _parse_json_arg(value, "variables", json_mode)


def _render(a, j):
    from ..hyperframes_engine import render

    run_with_output(
        f"Rendering {a.project_path}...",
        render,
        j,
        a.project_path,
        output_path=a.output,
        fps=a.fps,
        width=a.width,
        height=a.height,
        composition=getattr(a, "composition", None),
        quality=a.quality,
        format=a.output_format,
        resolution=getattr(a, "resolution", None),
        workers=a.workers,
        crf=a.crf,
        video_bitrate=a.video_bitrate,
        variables=_variables(a, j),
        variables_file=getattr(a, "variables_file", None),
        docker=a.docker,
        hdr=a.hdr,
        sdr=a.sdr,
        gpu=a.gpu,
        browser_gpu=a.browser_gpu,
        no_browser_gpu=a.no_browser_gpu,
        quiet=a.quiet,
        strict=a.strict,
        strict_all=a.strict_all,
        max_concurrent_renders=a.max_concurrent_renders,
        strict_variables=a.strict_variables,
        formatter=lambda res: _format_hyperframes_render(res, a.project_path),
        exit_on_fail=lambda r: not (r.get("success", True) if isinstance(r, dict) else r.success),
    )


def _register_render_commands(runner: CommandRunner) -> None:
    """Register render-output producing commands."""

    def _still(a, j):
        from ..hyperframes_engine import still

        run_with_output(
            f"Rendering still frame {a.frame}...",
            still,
            j,
            a.project_path,
            output_path=a.output,
            frame=a.frame,
            variables=_variables(a, j),
            variables_file=getattr(a, "variables_file", None),
            formatter=lambda res: _format_hyperframes_still(res, a.project_path),
        )

    def _snapshot(a, j):
        from ..hyperframes_engine import snapshot

        run_with_output(
            "Capturing Hyperframes snapshots...",
            snapshot,
            j,
            a.project_path,
            frames=a.frames,
            at=a.at,
            variables=_variables(a, j),
            variables_file=getattr(a, "variables_file", None),
            formatter=print,
            json_transform=model_dict,
        )

    def _pipeline(a, j):
        from ..hyperframes_engine import render_and_post

        run_with_output(
            f"Running pipeline for {a.project_path}...",
            render_and_post,
            j,
            a.project_path,
            post_process=_parse_json_arg(a.post_process, "post-process", json_mode=j),
            output_path=a.output,
            formatter=lambda res: _format_hyperframes_pipeline(res, a.project_path),
        )

    runner.register("hyperframes-render", _render)
    runner.register("hyperframes-still", _still)
    runner.register("hyperframes-snapshot", _snapshot)
    runner.register("hyperframes-pipeline", _pipeline)


def _register_inspection_commands(runner: CommandRunner) -> None:
    """Register read-only listing and inspection commands."""

    def _compositions(a, j):
        from ..hyperframes_engine import compositions

        run_with_output(
            "Listing compositions...",
            compositions,
            j,
            a.project_path,
            formatter=lambda res: _format_hyperframes_compositions(res, a.project_path),
            json_transform=model_dict,
        )

    def _preview(a, j):
        from ..hyperframes_engine import preview, release_preview

        r = _with_spinner("Launching Hyperframes preview...", preview, a.project_path, port=a.port)
        _out(r, j, _format_hyperframes_preview, json_transform=model_dict)
        release_preview(r.port, r.pid)

    def _inspect(a, j):
        from ..hyperframes_engine import inspect

        run_with_output(
            "Inspecting Hyperframes layout...",
            inspect,
            j,
            a.project_path,
            samples=a.samples,
            at=a.at,
            tolerance=a.tolerance,
            timeout_ms=a.timeout_ms,
            max_issues=a.max_issues,
            strict=a.strict,
            formatter=print,
            json_transform=model_dict,
        )

    def _info(a, j):
        from ..hyperframes_engine import info

        run_with_output(
            "Reading Hyperframes project info...",
            info,
            j,
            a.project_path,
            formatter=print,
            json_transform=model_dict,
        )

    def _catalog(a, j):
        from ..hyperframes_engine import catalog

        run_with_output(
            "Reading Hyperframes catalog...",
            catalog,
            j,
            item_type=a.item_type,
            tag=a.tag,
            formatter=print,
            json_transform=model_dict,
        )

    runner.register("hyperframes-compositions", _compositions)
    runner.register("hyperframes-preview", _preview)
    runner.register("hyperframes-inspect", _inspect)
    runner.register("hyperframes-info", _info)
    runner.register("hyperframes-catalog", _catalog)


def _tts(a, j):
    from ..hyperframes_engine import tts

    run_with_output(
        "Listing voices..." if a.list_voices else "Generating speech...",
        tts,
        j,
        a.text_or_file,
        output_path=a.output,
        voice=a.voice,
        speed=a.speed,
        language=a.language,
        list_voices=a.list_voices,
        formatter=print,
        json_transform=model_dict,
    )


def _register_media_commands(runner: CommandRunner) -> None:
    """Register media capture and processing commands."""

    def _capture(a, j):
        from ..hyperframes_engine import capture

        run_with_output(
            "Capturing website...",
            capture,
            j,
            a.url,
            output=a.output,
            skip_assets=a.skip_assets,
            formatter=print,
            json_transform=model_dict,
        )

    def _transcribe(a, j):
        from ..hyperframes_engine import transcribe

        run_with_output(
            "Transcribing media...",
            transcribe,
            j,
            a.input_path,
            project_path=a.project_path,
            model=getattr(a, "model", None),
            language=getattr(a, "language", None),
            formatter=print,
            json_transform=model_dict,
        )

    def _remove_background(a, j):
        from ..hyperframes_engine import remove_background

        info = bool(getattr(a, "info", False))
        message = (
            "Listing people vs product cutout models..." if info else "Cutting person or product from background..."
        )
        run_with_output(
            message,
            remove_background,
            j,
            a.input_path,
            output_path=a.output,
            background_output_path=a.background_output,
            device=a.device,
            quality=a.quality,
            info=info,
            model=getattr(a, "model", None),
            mask_interval=getattr(a, "mask_interval", DEFAULT_REMOVE_BACKGROUND_MASK_INTERVAL),
            equipment_overlay=getattr(a, "equipment_overlay", None),
            fail_if_equipment_on_subject=bool(getattr(a, "fail_if_equipment_on_subject", False)),
            formatter=print,
            json_transform=model_dict,
        )

    def _benchmark(a, j):
        from ..hyperframes_engine import benchmark

        run_with_output(
            "Benchmarking Hyperframes render...",
            benchmark,
            j,
            a.project_path,
            output_path=a.output,
            runs=getattr(a, "runs", None),
            formatter=print,
            json_transform=model_dict,
        )

    runner.register("hyperframes-capture", _capture)
    runner.register("hyperframes-tts", _tts)
    runner.register("hyperframes-transcribe", _transcribe)
    runner.register("hyperframes-remove-background", _remove_background)
    runner.register("hyperframes-benchmark", _benchmark)


def _register_project_commands(runner: CommandRunner) -> None:
    """Register project lifecycle and validation commands."""

    def _init(a, j):
        from ..hyperframes_engine import create_project

        run_with_output(
            f"Creating project '{a.name}'...",
            create_project,
            j,
            a.name,
            output_dir=a.output_dir,
            template=a.template,
            video=getattr(a, "video", None),
            audio=getattr(a, "audio", None),
            skip_transcribe=getattr(a, "skip_transcribe", False),
            model=getattr(a, "model", None),
            language=getattr(a, "language", None),
            tailwind=getattr(a, "tailwind", False),
            resolution=getattr(a, "resolution", None),
            formatter=_format_hyperframes_init,
        )

    def _add_block(a, j):
        from ..hyperframes_engine import add_block

        run_with_output(
            f"Adding block '{a.block_name}'...",
            add_block,
            j,
            a.project_path,
            a.block_name,
            no_clipboard=getattr(a, "no_clipboard", False),
            formatter=_format_hyperframes_add_block,
        )

    def _validate(a, j):
        from ..hyperframes_engine import validate

        run_with_output("Validating project...", validate, j, a.project_path, formatter=_format_hyperframes_validate)

    def _doctor(a, j):
        from ..hyperframes_engine import doctor

        run_with_output(
            "Checking Hyperframes environment...",
            doctor,
            j,
            formatter=_format_hyperframes_doctor,
            json_transform=model_dict,
            exit_on_fail=lambda r: not getattr(r, "success", True),
        )

    runner.register("hyperframes-init", _init)
    runner.register("hyperframes-add-block", _add_block)
    runner.register("hyperframes-validate", _validate)
    runner.register("hyperframes-doctor", _doctor)


def handle_hyperframes_commands(args: Any, *, use_json: bool) -> bool:
    """Handle Hyperframes commands extracted from the main dispatcher."""
    runner = CommandRunner(args, use_json)
    _register_render_commands(runner)
    _register_inspection_commands(runner)
    _register_media_commands(runner)
    _register_project_commands(runner)
    return runner.dispatch()
