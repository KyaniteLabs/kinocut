"""Behavioral tests for CLI handlers, intent MCP tools, sound join tools, and Rich formatters."""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from io import StringIO
from pathlib import Path

import pytest
from PIL import Image
from rich.console import Console

from kinocut import server_tools_intent, server_tools_sound
from kinocut.__main__ import _dispatch_cli, _rewrite_namespaced_argv
from kinocut.cli import formatting
from kinocut.cli.parser import build_parser

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg not installed")


@pytest.fixture(scope="module")
def assets(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    root = tmp_path_factory.mktemp("cli_intent_beh")
    clip = root / "clip.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=red:s=64x64:r=10:d=0.5",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=44100:duration=0.5",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(clip),
        ],
        check=True,
        timeout=60,
    )
    hero = root / "hero.png"
    beat = root / "beat.png"
    Image.new("RGB", (32, 32), color=(200, 60, 40)).save(hero)
    Image.new("RGB", (32, 32), color=(40, 120, 200)).save(beat)
    srt = root / "caps.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:00,400\nHello world\n", encoding="utf-8")
    return {"root": root, "clip": clip, "hero": hero, "beat": beat, "srt": srt}


def _run_cli(argv: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> tuple[bool, str]:
    buf = StringIO()
    test_console = Console(file=buf, force_terminal=False, width=120, color_system=None)
    monkeypatch.setattr(formatting, "console", test_console)
    parser = build_parser()
    args = parser.parse_args(_rewrite_namespaced_argv(argv))
    use_json = getattr(args, "format", "text") == "json"
    handled = _dispatch_cli(args, use_json=use_json)
    return handled, buf.getvalue() + capsys.readouterr().out


def test_audio_and_image_cli_handlers_render_text_panels(
    assets: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    synth = tmp_path / "synth.wav"
    handled, out = _run_cli(
        ["audio-synthesize", "--waveform", "sine", "--frequency", "440", "--duration", "0.1", "-o", str(synth)],
        monkeypatch,
        capsys,
    )
    assert handled and synth.is_file() and "Audio synthesized" in out

    preset = tmp_path / "preset.wav"
    handled, out = _run_cli(["audio-preset", "ui-click", "--duration", "0.08", "-o", str(preset)], monkeypatch, capsys)
    assert handled and preset.is_file() and "Preset" in out

    seq = tmp_path / "seq.wav"
    seq_json = json.dumps([{"type": "tone", "waveform": "sine", "frequency": 440, "at": 0.0, "duration": 0.05}])
    handled, out = _run_cli(["audio-sequence", "--sequence", seq_json, "-o", str(seq)], monkeypatch, capsys)
    assert handled and seq.is_file() and "Audio sequence" in out

    comp = tmp_path / "comp.wav"
    tracks_json = json.dumps([{"file": str(synth), "start": 0.0, "volume": 0.5}])
    handled, out = _run_cli(
        ["audio-compose", "--tracks", tracks_json, "--duration", "0.15", "-o", str(comp)], monkeypatch, capsys
    )
    assert handled and comp.is_file() and "Audio composed" in out

    fx = tmp_path / "fx.wav"
    fx_json = json.dumps([{"type": "fade", "fade_in": 0.01, "fade_out": 0.01}])
    handled, out = _run_cli(["audio-effects", str(synth), "-o", str(fx), "--effects", fx_json], monkeypatch, capsys)
    assert handled and fx.is_file() and "Audio effects" in out

    hero = str(assets["hero"])
    beat = str(assets["beat"])
    handled, out = _run_cli(["image-extract-colors", hero, "--n-colors", "3"], monkeypatch, capsys)
    assert handled and out.strip()
    handled, out = _run_cli(["image-generate-palette", hero, "--harmony", "complementary"], monkeypatch, capsys)
    assert handled and out.strip()
    handled, out = _run_cli(["image-analyze-product", hero, "--n-colors", "3"], monkeypatch, capsys)
    assert handled and out.strip()
    handled, out = _run_cli(
        ["still-match", "--hero", hero, "--inputs", beat, "--output-dir", str(tmp_path / "sm")], monkeypatch, capsys
    )
    assert handled and "still-match" in out
    handled, out = _run_cli(
        ["still-grade", "--inputs", beat, "--output-dir", str(tmp_path / "sg")], monkeypatch, capsys
    )
    assert handled and "still-grade" in out
    handled, out = _run_cli(
        [
            "image-edit",
            "--source",
            beat,
            "--reference",
            hero,
            "--intent",
            "match lighting",
            "--output-dir",
            str(tmp_path / "ie"),
            "--dry-run",
        ],
        monkeypatch,
        capsys,
    )
    assert handled and "image-edit" in out
    handled, out = _run_cli(
        ["still-package", "--establish", hero, "--beats", beat, "--output-dir", str(tmp_path / "sp"), "--dry-run"],
        monkeypatch,
        capsys,
    )
    assert handled and "still-package" in out


def test_sound_cli_and_mcp_tools_execute_end_to_end(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    caps = server_tools_sound.sound_capabilities()
    assert caps["success"] is True
    plan_res = server_tools_sound.sound_plan_validate()
    assert plan_res["success"] is True
    voice_res = asyncio.run(server_tools_sound.sound_voice_batch())
    assert voice_res["success"] is True
    mix_res = asyncio.run(server_tools_sound.sound_mix_render())
    assert mix_res["success"] is True
    loud_res = asyncio.run(server_tools_sound.sound_qa_loudness())
    assert loud_res["success"] is True

    for argv in (
        ["--format", "json", "sound-capabilities"],
        ["--format", "json", "sound-plan-validate"],
        ["--format", "json", "sound-voice-batch"],
        ["--format", "json", "sound-mix-render"],
        ["--format", "json", "sound-qa-loudness"],
    ):
        handled, out = _run_cli(argv, monkeypatch, capsys)
        payload = json.loads(out)
        assert handled and isinstance(payload, dict) and payload


def test_intent_mcp_tools_and_cli_handlers(
    assets: dict[str, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    catalog = server_tools_intent.video_intent("", list_verbs=True)
    assert catalog["success"] is True and len(catalog["verbs"]) > 0
    first_verb = catalog["verbs"][0]["verb"]
    routed = server_tools_intent.video_intent(verb=first_verb, params={})
    assert routed["success"] is True

    assert server_tools_intent.video_language_coverage()["success"] is True
    assert server_tools_intent.video_estimate_operation("trim", duration_seconds=10.0)["success"] is True
    assert (
        server_tools_intent.video_propose_broll([{"text": "mountains at sunset", "start": 0.0, "end": 2.0}])["success"]
        is True
    )
    assert (
        server_tools_intent.video_propose_mutations([{"code": "black_frames", "severity": "warn", "message": "dim"}])[
            "success"
        ]
        is True
    )
    assert server_tools_intent.video_hook_candidates("editing", count=2)["success"] is True
    assert server_tools_intent.video_punch_zoom_plan([1.0, 2.0], zoom=1.15, duration_seconds=5.0)["success"] is True
    assert server_tools_intent.video_seek_frame(frame=12, fps=24.0)["success"] is True
    assert server_tools_intent.video_dub_plan(str(assets["srt"]), target_lang="es")["success"] is True

    pub = server_tools_intent.video_publish_validate(
        platform="youtube-shorts", duration_seconds=30.0, width=1080, height=1920, container="mp4"
    )
    assert pub["success"] is True

    proj_dir = tmp_path / "proj"
    assert server_tools_intent.video_init_project(str(proj_dir), name="demo", with_cutfile=True)["success"] is True
    cutfile = proj_dir / "cutfile.yaml"
    if not cutfile.is_file():
        cutfile = next(proj_dir.glob("*cutfile*"))
    assert server_tools_intent.video_cutfile_validate(str(cutfile))["success"] is True

    kit_path = tmp_path / "brand.json"
    assert (
        server_tools_intent.video_brand_kit(
            "save", str(kit_path), {"name": "demo", "primary_color": "#112233", "accent_color": "#ccff00"}
        )["success"]
        is True
    )
    assert server_tools_intent.video_brand_kit("load", str(kit_path))["success"] is True

    session_dir = tmp_path / "session_dir"
    opened = server_tools_intent.video_edit_session("open", str(session_dir), goal="tighten intro")
    assert opened["success"] is True
    session_file = opened["path"]
    assert (
        server_tools_intent.video_edit_session("step", session_file, step_action="trim", score=0.8)["success"] is True
    )
    assert server_tools_intent.video_edit_session("close", session_file)["success"] is True

    handled, out = _run_cli(["intent", "--list"], monkeypatch, capsys)
    assert handled and first_verb in out
    handled, out = _run_cli(["language-coverage"], monkeypatch, capsys)
    assert handled and out.strip()
    handled, out = _run_cli(["estimate", "trim", "--duration", "10"], monkeypatch, capsys)
    assert handled and "trim" in out
    handled, out = _run_cli(["hook-candidates", "editing", "--count", "2"], monkeypatch, capsys)
    assert handled and "hook" in out
    handled, out = _run_cli(["seek-frame", "--frame", "12", "--fps", "24"], monkeypatch, capsys)
    assert handled and "frame=12" in out
    handled, out = _run_cli(["brand-kit", "load", str(kit_path)], monkeypatch, capsys)
    assert handled and "demo" in out
    handled, out = _run_cli(["cutfile-validate", str(cutfile)], monkeypatch, capsys)
    assert handled and "cutfile ok" in out
    handled, out = _run_cli(["review-ui", str(tmp_path / "ui")], monkeypatch, capsys)
    assert handled and "review ui" in out


def test_rich_cli_formatters_render_structured_domain_output(monkeypatch: pytest.MonkeyPatch) -> None:
    buf = StringIO()
    test_console = Console(file=buf, force_terminal=False, width=120, color_system=None)
    monkeypatch.setattr(formatting, "console", test_console)

    formatting._format_workflow_validation({"name": "wf", "valid": True, "steps": [{}], "ops": ["trim"]})
    formatting._format_workflow_plan(
        {
            "workflow": {"name": "wf"},
            "steps": [{"op": "trim"}],
            "sources": ["a.mp4"],
            "outputs": ["b.mp4"],
            "variants": [],
            "warnings": [{"message": "headroom"}],
        }
    )
    formatting._format_workflow_render(
        {
            "workflow": {"name": "wf", "variant": "v1"},
            "status": "completed",
            "steps": [{"status": "completed"}],
            "outputs": [{"path": "out.mp4"}],
            "cleanup_manifest": {"cleaned": True},
        }
    )
    formatting._format_workflow_batch(
        {
            "workflow": {"name": "wf"},
            "status": "completed",
            "count": 1,
            "variants": [{"workflow": {"variant": "v1"}, "outputs": [{"path": "out.mp4"}]}],
        }
    )
    formatting._format_workflow_inspect(
        {
            "workflow": {"name": "wf"},
            "status": {"overall": "ok"},
            "valid": True,
            "outputs": [{"path": "out.mp4", "exists": True}],
        }
    )
    formatting._format_info_text(
        {
            "duration": 12.5,
            "resolution": "1920x1080",
            "fps": 30.0,
            "video_codec": "h264",
            "audio_codec": "aac",
            "size_mb": 4.2,
            "format": "mp4",
        }
    )
    formatting._format_batch_text(
        {
            "total": 2,
            "succeeded": 1,
            "failed": 1,
            "results": [{"input": "a.mp4", "success": True}, {"input": "b.mp4", "success": False, "error": "boom"}],
        }
    )
    formatting._format_workload_doctor_text(
        {
            "workload": "repurpose",
            "ready": False,
            "required": [{"name": "ffmpeg", "ok": True, "detail": "ok"}],
            "optional_enhancements": [{"name": "whisper", "ok": False, "detail": "missing"}],
            "encoders": {"usable": ["libx264"], "hardware_usable": [], "unavailable": []},
        }
    )
    formatting._format_detect_scenes(
        {"scene_count": 1, "duration": 1.0, "scenes": [{"start": 0.0, "end": 1.0, "start_frame": 0, "end_frame": 10}]}
    )
    formatting._format_export_frames({"output_dir": "frames", "frame_count": 2, "frames": ["f1.png", "f2.png"]}, "png")
    formatting._format_compare_quality({"ssim": 0.99, "psnr": 42.1, "vmaf": 96.0})
    formatting._format_read_metadata({"format": {"format_name": "mp4"}, "tags": {"title": "demo"}})
    formatting._format_audio_waveform({"output_path": "wave.png", "duration": 3.0})
    formatting._format_generate_subtitles({"output_path": "out.srt", "segment_count": 2, "language": "en"})
    formatting._format_templates(None)
    formatting._format_auto_chapters([{"timestamp": 0.0, "description": "Intro"}, (5.0, "Outro")])
    formatting._format_video_info_detailed(
        {"resolution": "1920x1080", "duration": 10.0, "fps": 30.0, "video_codec": "h264", "audio_codec": "aac"}
    )
    formatting._format_quality_check(
        {
            "profile": {"name": "default"},
            "overall_score": 92.0,
            "min_score": 80.0,
            "gate_passed": True,
            "checks": [{"name": "audio", "passed": True, "score": 95.0, "message": "ok"}],
        }
    )
    formatting._format_release_checkpoint_text(
        {
            "quality": {"overall_score": 90.0, "gate_passed": True},
            "thumbnail": "t.png",
            "storyboard": {"output_path": "s.png", "count": 4},
            "review_required": True,
            "instructions": "Inspect",
        }
    )
    formatting._format_design_quality({"overall_score": 88.0, "issues": ["contrast"], "warnings": ["margin"]})
    formatting._format_analyze_transcript(
        {"summary": "concise", "topics": ["video"], "highlights": [{"start": 0.0, "text": "hook"}]}, False
    )
    formatting._format_video_analyze(
        {
            "duration": 5.0,
            "resolution": "1280x720",
            "scenes": [{"start": 0.0, "end": 5.0}],
            "transcript": {"text": "hello"},
            "analysis": {"summary": "ok"},
        },
        False,
    )
    formatting._format_ai_scene_detect({"scenes": [{"start": 0.0, "end": 2.0, "score": 0.8}], "scene_count": 1})
    formatting._format_hyperframes_render(
        {"output_path": "hf.mp4", "resolution": "1920x1080", "codec": "h264", "size_mb": 1.2, "render_time": 2.3},
        "proj",
    )
    formatting._format_hyperframes_compositions(
        {"compositions": [{"id": "main", "width": 1920, "height": 1080, "fps": 30, "duration_in_frames": 90}]}, "proj"
    )
    formatting._format_hyperframes_still({"frame": 5, "output_path": "f.png", "resolution": "1920x1080"}, "proj")
    formatting._format_hyperframes_init({"project_path": "proj", "template": "minimal", "files": ["index.html"]})
    formatting._format_hyperframes_add_block({"project_path": "proj", "block_name": "title", "files_added": ["t.html"]})
    formatting._format_hyperframes_validate(
        {"project_path": "proj", "valid": False, "issues": ["missing font"], "warnings": ["slow"]}
    )
    formatting._format_hyperframes_doctor(
        {
            "success": True,
            "data": {
                "checks": [
                    {"name": "node", "ok": True, "detail": "v22"},
                    {"name": "chrome", "ok": False, "optional": True, "detail": "missing", "hint": "install"},
                ]
            },
        }
    )
    formatting._format_hyperframes_pipeline(
        {"hyperframes_output": "raw.mp4", "final_output": "final.mp4", "operations": ["normalize"]}, "proj"
    )

    rendered = buf.getvalue()
    for token in (
        "Workflow Validation",
        "Workflow Plan",
        "Workflow Render",
        "Quality Check",
        "Release Checkpoint",
        "Design Quality",
        "Hyperframes Render",
        "Hyperframes Validate",
        "Hyperframes Doctor",
        "Hyperframes Pipeline",
    ):
        assert token in rendered
