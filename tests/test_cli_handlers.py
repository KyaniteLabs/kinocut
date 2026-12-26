"""Tests for CLI handler registration and dispatch.

These tests verify that each handler module registers the expected commands
and that dispatch routes to the correct handler.
"""

import json
import importlib
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest


class FakeCommandRunner:
    """Records command registrations and simulates dispatch."""

    def __init__(self, args, use_json):
        self.args = args
        self.use_json = use_json
        self.handlers = {}

    def register(self, command, handler):
        self.handlers[command] = handler

    def dispatch(self):
        handler = self.handlers.get(self.args.command)
        if handler:
            handler(self.args, self.use_json)
            return True
        return False


def _make_args(**kwargs):
    """Build a SimpleNamespace with defaults for common args."""
    defaults = {
        "command": "info",
        "input": "test.mp4",
        "output": "out.mp4",
        "json": False,
        "start": None,
        "end": None,
        "duration": None,
        "accurate": False,
        "width": None,
        "video_bitrate": None,
        "docker": False,
        "hdr": False,
        "sdr": False,
        "gpu": False,
        "browser_gpu": False,
        "no_browser_gpu": False,
        "quiet": False,
        "strict_all": False,
        "max_concurrent_renders": None,
        "strict_variables": False,
        "height": None,
        "scale": None,
        "factor": None,
        "fmt": None,
        "quality": None,
        "two_pass": False,
        "target_bitrate": None,
        "timestamp": None,
        "frames": None,
        "output_dir": None,
        "subtitle": None,
        "style": None,
        "image": None,
        "position": None,
        "opacity": None,
        "margin": None,
        "crf": None,
        "preset": None,
        "angle": None,
        "flip_h": False,
        "flip_v": False,
        "fade_in": None,
        "fade_out": None,
        "audio_format": None,
        "text": None,
        "font": None,
        "size": None,
        "color": None,
        "no_shadow": False,
        "start_time": None,
        "volume": None,
        "mix": False,
        "transition": None,
        "transitions": None,
        "transition_duration": None,
        "aspect_ratio": None,
        "filter_type": None,
        "params": None,
        "radius": None,
        "strength": None,
        "similarity": None,
        "blend": None,
        "color_key": None,
        "mask_path": None,
        "mask": None,
        "feather": None,
        "speed": None,
        "intensity": None,
        "mode": None,
        "animated": False,
        "preset_name": None,
        "pitch": None,
        "waveform": None,
        "frequency": None,
        "effects": None,
        "sequence": None,
        "tracks": None,
        "audio_config": None,
        "positions": None,
        "method": None,
        "background": None,
        "overlay": None,
        "pip": None,
        "main": None,
        "clips": None,
        "layout": None,
        "gap": None,
        "padding": None,
        "border": None,
        "border_color": None,
        "border_width": None,
        "rounded_corners": None,
        "size_pct": None,
        "margin_px": None,
        "left": None,
        "right": None,
        "top": None,
        "bottom": None,
        "left_path": None,
        "right_path": None,
        "clip1": None,
        "clip2": None,
        "duration1": None,
        "duration2": None,
        "pixel_size": None,
        "mesh_size": None,
        "template": None,
        "data": None,
        "metadata": None,
        "image_path": None,
        "subtitles_path": None,
        "burn": False,
        "entries": None,
        "original_path": None,
        "distorted_path": None,
        "operation": None,
        "inputs": None,
        "model": None,
        "language": None,
        "whisper_model": None,
        "include_transcript": True,
        "include_scenes": True,
        "include_audio": True,
        "include_quality": True,
        "include_chapters": True,
        "include_colors": True,
        "scene_threshold": None,
        "output_srt": None,
        "output_txt": None,
        "output_md": None,
        "output_json": None,
        "reference_path": None,
        "style_preset": None,
        "auto_fix": False,
        "strict": False,
        "project_path": None,
        "composition_id": None,
        "slug": None,
        "spec": None,
        "props": None,
        "frames_arg": None,
        "image_format": None,
        "fps": None,
        "bpm": None,
        "offset": 0.0,
        "start_frame": None,
        "end_frame": None,
        "zoom": None,
        "zooming": None,
        "smoothing": None,
        "target_lufs": None,
        "lufs": None,
        "stems": None,
        "threshold": None,
        "min_scene_duration": None,
        "use_ai": False,
        "n_colors": None,
        "harmony": None,
        "use_ai_analysis": False,
        "analysis": None,
        "loop": False,
        "track": None,
        "render_scale": None,
        "codec": None,
        "post_process": None,
        "remove_silence": False,
        "keep_margin": None,
        "min_silence_duration": None,
        "silence_threshold": None,
        "audio_path": None,
        "video": None,
        "audio": None,
        "tone": None,
        "at": None,
        "freq": None,
        "track_volume": None,
        "tracks_list": None,
        "original": None,
        "tags": None,
        "no_transcript": False,
        "no_scenes": False,
        "no_audio": False,
        "no_quality": False,
        "no_chapters": False,
        "no_colors": False,
        "smoothness": None,
        "static": False,
        "flicker": None,
        "line_height": None,
        "animation": None,
        "track_color": None,
        "timeline": None,
        "fail_on_warning": False,
        "reference": None,
        "block_name": None,
        "port": None,
        "workers": None,
        "output_format": "mp4",
        "caption": None,
        "lra": None,
        "true_peak_dbtp": None,
        "fade_seconds": None,
        "require_audio": True,
        "metrics": None,
        "music": None,
        "outro": None,
        "title": None,
        "clip": None,
        "distorted": None,
    }
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


# ---------------------------------------------------------------------------
# Registration tests — calling with a non-matching command exercises all
# runner.register() calls without invoking any handler closures.
# ---------------------------------------------------------------------------


class TestHandlersHyperframes:
    def test_render_json_uses_output_format_without_clobbering_global_format(self, monkeypatch, capsys):
        from mcp_video.cli.handlers_hyperframes import handle_hyperframes_commands

        captured = {}

        def fake_render(project_path, **kwargs):
            captured["project_path"] = project_path
            captured["kwargs"] = kwargs
            return {"success": True, "output_path": "/tmp/render.webm"}

        monkeypatch.setattr("mcp_video.hyperframes_engine.render", fake_render)
        monkeypatch.setattr(
            "mcp_video.cli.handlers_hyperframes._with_spinner",
            lambda _label, fn, *args, **kwargs: fn(*args, **kwargs),
        )
        args = _make_args(
            command="hyperframes-render",
            project_path="/tmp/project",
            output="/tmp/render.webm",
            output_format="webm",
        )

        result = handle_hyperframes_commands(args, use_json=True)
        data = json.loads(capsys.readouterr().out)

        assert result is True
        assert data["success"] is True
        assert captured["project_path"] == "/tmp/project"
        assert captured["kwargs"]["format"] == "webm"

    def test_render_json_forwards_runtime_variables(self, monkeypatch, capsys):
        from mcp_video.cli.handlers_hyperframes import handle_hyperframes_commands

        captured = {}

        def fake_render(project_path, **kwargs):
            captured["project_path"] = project_path
            captured["kwargs"] = kwargs
            return {"success": True, "output_path": "/tmp/render.mp4"}

        monkeypatch.setattr("mcp_video.hyperframes_engine.render", fake_render)
        monkeypatch.setattr(
            "mcp_video.cli.handlers_hyperframes._with_spinner",
            lambda _label, fn, *args, **kwargs: fn(*args, **kwargs),
        )
        args = _make_args(
            command="hyperframes-render",
            project_path="/tmp/project",
            variables='{"title":"Launch"}',
            variables_file="/tmp/render-vars.json",
            output_format="mp4",
        )

        result = handle_hyperframes_commands(args, use_json=True)
        data = json.loads(capsys.readouterr().out)

        assert result is True
        assert data["success"] is True
        assert captured["kwargs"]["variables"] == {"title": "Launch"}
        assert captured["kwargs"]["variables_file"] == "/tmp/render-vars.json"

    def test_snapshot_json_forwards_runtime_variables(self, monkeypatch, capsys):
        from mcp_video.cli.handlers_hyperframes import handle_hyperframes_commands

        captured = {}

        def fake_snapshot(project_path, **kwargs):
            captured["project_path"] = project_path
            captured["kwargs"] = kwargs
            return {"frame_paths": ["/tmp/snap.png"]}

        monkeypatch.setattr("mcp_video.hyperframes_engine.snapshot", fake_snapshot)
        monkeypatch.setattr(
            "mcp_video.cli.handlers_hyperframes._with_spinner",
            lambda _label, fn, *args, **kwargs: fn(*args, **kwargs),
        )
        args = _make_args(
            command="hyperframes-snapshot",
            project_path="/tmp/project",
            frames=1,
            at=None,
            variables='{"title":"Snapshot"}',
            variables_file="/tmp/snapshot-vars.json",
        )

        result = handle_hyperframes_commands(args, use_json=True)
        data = json.loads(capsys.readouterr().out)

        assert result is True
        assert data["frame_paths"] == ["/tmp/snap.png"]
        assert captured["kwargs"]["variables"] == {"title": "Snapshot"}
        assert captured["kwargs"]["variables_file"] == "/tmp/snapshot-vars.json"


# ---------------------------------------------------------------------------
# Dispatch tests — exercise the actual handler closures.
# We reload the handler module inside an active patch context so that
# locally-imported formatters / _out / _with_spinner resolve to mocks.
# ---------------------------------------------------------------------------


def _reload_and_dispatch(handler_module_name, command, args, monkeypatch):
    """Reload a handler module under mock patches and dispatch a command."""
    formatters = [
        "_format_edit_text",
        "_format_info_text",
        "_format_thumbnail_text",
        "_format_storyboard_text",
        "_format_extract_audio_text",
        "_format_doctor_text",
        "_format_detect_scenes",
        "_format_export_frames",
        "_format_read_metadata",
        "_format_compare_quality",
        "_format_batch_text",
        "_format_generate_subtitles",
        "_format_templates",
        "_format_audio_waveform",
        "_format_video_analyze",
        "_format_extract_colors",
        "_format_generate_palette",
        "_format_analyze_product",
        "_format_path_panel",
        "_format_auto_chapters",
        "_format_design_quality",
        "_format_fix_design_issues",
        "_format_ai_transcribe",
        "_format_ai_upscale",
        "_format_video_info_detailed",
        "_format_quality_check",
        "_format_ai_stem_separation",
        "_format_ai_scene_detect",
        "_format_ai_color_grade",
        "_format_ai_remove_silence",
        "_format_hyperframes_render",
        "_format_hyperframes_compositions",
        "_format_hyperframes_preview",
        "_format_hyperframes_still",
        "_format_hyperframes_init",
        "_format_hyperframes_add_block",
        "_format_hyperframes_validate",
        "_format_hyperframes_pipeline",
    ]
    try:
        with (
            patch("mcp_video.cli.runner._resolve_engine", return_value=lambda *a, **k: "ok"),
            patch("mcp_video.cli.common._with_spinner", return_value="ok"),
            patch("mcp_video.cli.runner._out"),
            patch.multiple("mcp_video.cli.formatting", **{name: MagicMock() for name in formatters}),
        ):
            mod = importlib.import_module(handler_module_name)
            importlib.reload(mod)
            monkeypatch.setattr(mod, "CommandRunner", FakeCommandRunner)
            fn_name = next(n for n in dir(mod) if n.startswith("handle_") and callable(getattr(mod, n)))
            return getattr(mod, fn_name)(args, use_json=False)
    finally:
        # The reload above rebinds this module's _with_spinner/_out/formatter
        # globals to the active mocks; reload again OUTSIDE the patch context so
        # they are restored to the real functions and never leak into sibling
        # tests. Runs even if dispatch raised.
        importlib.reload(importlib.import_module(handler_module_name))


class TestDispatchCustomLambdas:
    """Dispatch tests for custom lambda handlers."""

    @pytest.mark.parametrize(("offline_env", "expects_request"), [("", True), ("1", False)])
    def test_doctor_release_check_follows_offline_mode(self, monkeypatch, offline_env, expects_request):
        """`kino doctor` asks PyPI for a newer release unless --offline or KINOCUT_OFFLINE=1."""
        from kinocut import doctor

        requests = []
        monkeypatch.setattr(doctor, "_newer_release", lambda installed: requests.append(installed))
        if offline_env:
            monkeypatch.setenv("KINOCUT_OFFLINE", offline_env)
        else:
            monkeypatch.delenv("KINOCUT_OFFLINE", raising=False)
        args = _make_args(command="doctor")
        result = _reload_and_dispatch("mcp_video.cli.handlers_core", "doctor", args, monkeypatch)
        assert result is True
        assert bool(requests) is expects_request

    def test_quality_check_fail_on_warning_exits_nonzero_after_output(self, monkeypatch, capsys):
        from mcp_video.cli import handlers_advanced
        from mcp_video.cli.common import output_json

        args = _make_args(command="video-quality-check", input="test.mp4", fail_on_warning=True, profile="default")
        report = {"overall_score": 20.0, "all_passed": False, "checks": [], "recommendations": []}
        monkeypatch.setattr("mcp_video.quality_guardrails.quality_check", lambda *_args, **_kwargs: report)
        monkeypatch.setattr(handlers_advanced, "_with_spinner", lambda _label, fn, *a, **kw: fn(*a, **kw))
        monkeypatch.setattr(handlers_advanced, "_out", lambda result, *_args, **_kwargs: output_json(result))

        with pytest.raises(SystemExit) as exc_info:
            handlers_advanced.handle_advanced_commands(args, use_json=True)

        assert exc_info.value.code == 1
        assert json.loads(capsys.readouterr().out)["all_passed"] is False

    def test_quality_check_fail_on_warning_keeps_zero_exit_for_passing_report(self, monkeypatch, capsys):
        from mcp_video.cli import handlers_advanced
        from mcp_video.cli.common import output_json

        args = _make_args(command="video-quality-check", input="test.mp4", fail_on_warning=True, profile="default")
        report = {"overall_score": 95.0, "all_passed": True, "checks": [], "recommendations": []}
        monkeypatch.setattr("mcp_video.quality_guardrails.quality_check", lambda *_args, **_kwargs: report)
        monkeypatch.setattr(handlers_advanced, "_with_spinner", lambda _label, fn, *a, **kw: fn(*a, **kw))
        monkeypatch.setattr(handlers_advanced, "_out", lambda result, *_args, **_kwargs: output_json(result))

        assert handlers_advanced.handle_advanced_commands(args, use_json=True) is True
        assert json.loads(capsys.readouterr().out)["all_passed"] is True


class TestReleaseCheckpointPassthrough:
    """``kino release-checkpoint`` must be a pure passthrough of the MCP tool."""

    def _args(self, **overrides) -> SimpleNamespace:
        defaults = {
            "command": "release-checkpoint",
            "input": "clip.mp4",
            "output_dir": None,
            "min_score": 80.0,
            "frame_count": 6,
            "require_audio": True,
            "profile": "default",
            "profile_reason": None,
        }
        defaults.update(overrides)
        return SimpleNamespace(**defaults)

    def test_handler_delegates_to_the_mcp_implementation(self, monkeypatch, capsys):
        import kinocut.server_tools_ai as server_tools_ai
        from kinocut.cli.handlers_advanced import handle_advanced_commands

        calls = {}

        def fake_release_checkpoint(*args, **kwargs):
            calls["positional"] = args
            calls["keyword"] = kwargs
            return {"success": True, "video": args[0], "review_required": True}

        monkeypatch.setattr(server_tools_ai, "video_release_checkpoint", fake_release_checkpoint)

        handled = handle_advanced_commands(
            self._args(
                output_dir="review",
                min_score=70.0,
                frame_count=4,
                profile="ui-capture-dark",
                profile_reason="screen recording",
            ),
            use_json=True,
        )

        assert handled is True
        assert calls["positional"] == ("clip.mp4",)
        assert calls["keyword"] == {
            "output_dir": "review",
            "min_score": 70.0,
            "frame_count": 4,
            "require_audio": True,
            "profile": "ui-capture-dark",
            "profile_reason": "screen recording",
        }
        payload = json.loads(capsys.readouterr().out)
        assert payload["success"] is True
        assert payload["review_required"] is True

    def test_handler_fails_closed_on_tool_error_result(self, monkeypatch):
        import kinocut.server_tools_ai as server_tools_ai
        from kinocut.cli.handlers_advanced import handle_advanced_commands

        def failing_release_checkpoint(*args, **kwargs):
            return {
                "success": False,
                "error": {"type": "quality_error", "code": "quality_gate_failed", "message": "Quality gate failed"},
            }

        monkeypatch.setattr(server_tools_ai, "video_release_checkpoint", failing_release_checkpoint)

        with pytest.raises(SystemExit) as excinfo:
            handle_advanced_commands(self._args(), use_json=True)
        assert excinfo.value.code == 1

    def test_bad_min_score_rejected_by_the_shared_mcp_semantics(self):
        # The CLI calls the same tool function, so its fail-closed validation
        # (min_score 0-100, before any file access) applies unchanged.
        from kinocut.server_tools_ai import video_release_checkpoint

        result = video_release_checkpoint("clip.mp4", min_score=150)
        assert result["success"] is False
        assert result["error"]["type"] == "validation_error"
