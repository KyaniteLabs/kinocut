"""CLI handlers for audio synthesis and audio-video commands."""

from __future__ import annotations

from typing import Any

from ._dispatch import run_path_panel, run_with_output
from .common import _parse_json_arg, _with_spinner as _with_spinner
from .formatting import _format_path_panel as _format_path_panel
from .runner import CommandRunner, _out as _out


def _register_synthesis_commands(runner: CommandRunner) -> None:
    """Register audio-synthesis commands that generate new audio from parameters/JSON."""

    def _synthesize(a, j):
        from ..audio_engine import audio_synthesize

        effects = _parse_json_arg(a.effects, "effects", json_mode=j) if a.effects else None
        run_path_panel(
            "Synthesizing audio...",
            "Audio synthesized",
            audio_synthesize,
            j,
            a.output,
            waveform=a.waveform,
            frequency=a.frequency,
            duration=a.duration,
            volume=a.volume,
            effects=effects,
        )

    def _compose(a, j):
        from ..audio_engine import audio_compose

        tracks = _parse_json_arg(a.tracks, "tracks", json_mode=j)
        run_path_panel("Composing audio...", "Audio composed", audio_compose, j, tracks, a.duration, a.output)

    def _preset(a, j):
        from ..audio_engine import audio_preset

        run_path_panel(
            f"Generating preset '{a.preset}'...",
            f"Preset '{a.preset}'",
            audio_preset,
            j,
            a.preset,
            a.output,
            pitch=a.pitch,
            duration=a.duration,
            intensity=a.intensity,
        )

    def _sequence(a, j):
        from ..audio_engine import audio_sequence

        sequence = _parse_json_arg(a.sequence, "sequence", json_mode=j)
        run_path_panel("Composing audio sequence...", "Audio sequence", audio_sequence, j, sequence, a.output)

    runner.register("audio-synthesize", _synthesize)
    runner.register("audio-compose", _compose)
    runner.register("audio-preset", _preset)
    runner.register("audio-sequence", _sequence)


def _register_application_commands(runner: CommandRunner) -> None:
    """Register commands that apply audio processing to existing input media."""

    def _effects(a, j):
        from ..audio_engine import audio_effects

        effects = _parse_json_arg(a.effects, "effects", json_mode=j)
        run_path_panel(
            "Applying audio effects...", "Audio effects applied", audio_effects, j, a.input, a.output, effects
        )

    def _add_generated(a, j):
        from ..audio_engine import add_generated_audio

        audio_config = _parse_json_arg(a.audio_config, "audio-config", json_mode=j)
        run_path_panel(
            "Adding generated audio...",
            "Generated audio added",
            add_generated_audio,
            j,
            a.input,
            audio_config,
            a.output,
        )

    def _spatial(a, j):
        from ..ai_engine import audio_spatial

        positions = _parse_json_arg(a.positions, "positions", json_mode=j)
        run_path_panel(
            "Applying spatial audio...",
            f"Spatial audio ({a.method})",
            audio_spatial,
            j,
            a.input,
            a.output,
            positions=positions,
            method=a.method,
        )

    runner.register("audio-effects", _effects)
    runner.register("video-add-generated-audio", _add_generated)
    runner.register("video-audio-spatial", _spatial)


def _register_bed_commands(runner: CommandRunner) -> None:
    """Register the audio-bed rendering command."""

    def _audio_bed(a, j):
        from ..engine_audio_bed import audio_bed

        run_with_output(
            "Rendering audio bed...",
            audio_bed,
            j,
            a.voice_source,
            a.music_path,
            a.output,
            loop=a.loop,
            loop_crossfade=a.loop_crossfade,
            fade_in=a.fade_in,
            fade_out=a.fade_out,
            target_lufs=a.target_lufs,
            duck_threshold=a.duck_threshold,
            duck_ratio=a.duck_ratio,
            duck_attack=a.duck_attack,
            duck_release=a.duck_release,
            music_volume=a.music_volume,
            save_receipt=a.save_receipt,
            formatter=lambda res: _format_path_panel("Audio bed rendered", res),
            json_transform=lambda res: {"success": True, **res},
        )

    runner.register("audio-bed", _audio_bed)


def handle_audio_commands(args: Any, *, use_json: bool) -> bool:
    """Handle audio synthesis and spatial commands extracted from the main dispatcher."""
    runner = CommandRunner(args, use_json)
    _register_synthesis_commands(runner)
    _register_application_commands(runner)
    _register_bed_commands(runner)
    return runner.dispatch()
