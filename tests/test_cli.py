"""Tests for CLI commands via subprocess — needs FFmpeg."""

import contextlib
import json
import os
import signal
import subprocess
import sys
from types import SimpleNamespace

import pytest

from mcp_video import __version__


def _descendants(pid: int) -> list[int]:
    """Every live descendant of a process.

    The CLI runs each command in its own session, so a timed-out command's
    encoder is in neither the test's group nor the CLI's. Without this the
    killed CLI leaves the encoder running at full speed, and the next run
    competes with it.
    """
    children = _process_children()
    found: list[int] = []
    queue = [pid]
    while queue:
        for child in children.get(queue.pop(), ()):
            found.append(child)
            queue.append(child)
    return found


def _process_children() -> dict[int, list[int]]:
    """The parent of every live process, read from the platform."""
    if os.path.isdir("/proc"):
        return _children_from_proc()
    if os.name == "posix":
        # macOS and the BSDs have no /proc; ps knows the tree.
        return _children_from_ps()
    # Windows terminates the tree with taskkill instead.
    return {}


def _children_from_proc() -> dict[int, list[int]]:
    children: dict[int, list[int]] = {}
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/stat", "rb") as handle:
                # The command name may contain spaces or parentheses, so the
                # fields after the final ")" are the ones that matter.
                fields = handle.read().rsplit(b")", 1)[-1].split()
            parent = int(fields[1])
        except (OSError, IndexError, ValueError):
            continue
        children.setdefault(parent, []).append(int(entry))
    return children


def _children_from_ps() -> dict[int, list[int]]:
    """The parent of every live process, read from ps."""
    children: dict[int, list[int]] = {}
    listing = subprocess.run(
        ["ps", "-A", "-o", "pid=,ppid="],
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    for line in listing.splitlines():
        parts = line.split()
        if len(parts) != 2:
            continue
        try:
            child, parent = int(parts[0]), int(parts[1])
        except ValueError:
            continue
        children.setdefault(parent, []).append(child)
    return children


def _kill_tree(process: subprocess.Popen) -> None:
    """Kill a timed-out command and everything it started.

    The command runs in its own session, so its encoder can be in yet
    another one: the tree is walked by parentage and the group is killed
    as well.
    """
    if os.name == "posix":
        for descendant in _descendants(process.pid):
            with contextlib.suppress(OSError):
                os.kill(descendant, signal.SIGKILL)
        with contextlib.suppress(OSError):
            os.killpg(os.getpgid(process.pid), signal.SIGKILL)
    elif os.name == "nt":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(process.pid)],
            capture_output=True,
            check=False,
        )
    with contextlib.suppress(subprocess.TimeoutExpired, OSError):
        process.kill()


def run_cli(*args: str, expect_fail: bool = False) -> subprocess.CompletedProcess:
    """Run the mcp-video compatibility CLI (python -m mcp_video) and return result."""
    cmd = [sys.executable, "-m", "mcp_video", *list(args)]
    process = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        # The CLI forces UTF-8 on its own streams (see __main__), so decode as
        # UTF-8 rather than the locale default -- cp1252 on Windows raises in
        # the subprocess reader thread and silently leaves stdout as None.
        encoding="utf-8",
        errors="replace",
        # Its own session, so a timeout can kill the whole group without
        # touching the test runner.
        start_new_session=(os.name == "posix"),
    )
    try:
        stdout, stderr = process.communicate(timeout=60)
    except subprocess.TimeoutExpired:
        _kill_tree(process)
        stdout, stderr = process.communicate()
        raise subprocess.TimeoutExpired(cmd, 60, output=stdout, stderr=stderr) from None
    result = subprocess.CompletedProcess(cmd, process.returncode, stdout, stderr)
    if not expect_fail and result.returncode != 0:
        pytest.fail(f"CLI failed: {result.stderr}")
    return result


def run_cli_json(*args: str, expect_fail: bool = False) -> subprocess.CompletedProcess:
    """Run the mcp-video compatibility CLI with --format json and return result."""
    return run_cli("--format", "json", *args, expect_fail=expect_fail)


class TestCLIVersion:
    def test_version_flag(self):
        result = run_cli("--version")
        assert __version__ in result.stdout


class TestCLIInfo:
    def test_info_outputs_json(self, sample_video):
        result = run_cli_json("info", sample_video)
        data = json.loads(result.stdout)
        assert data["success"] is True
        info = data["data"]
        assert info["width"] == 640
        assert info["height"] == 480
        assert info["duration"] > 0

    def test_info_outputs_text(self, sample_video):
        result = run_cli("info", sample_video)
        assert "Video Info" in result.stdout
        assert "640" in result.stdout
        assert "480" in result.stdout


class TestCLIPreview:
    def test_preview_outputs_json(self, sample_video):
        result = run_cli_json("preview", sample_video)
        data = json.loads(result.stdout)
        assert data["success"] is True
        assert data["operation"] == "preview"


class TestCLIStoryboard:
    def test_storyboard_outputs_json(self, sample_video):
        result = run_cli_json("storyboard", sample_video, "-n", "4")
        data = json.loads(result.stdout)
        assert data["count"] == 4


class TestCLITrim:
    def test_trim_outputs_json(self, sample_video):
        result = run_cli_json("trim", sample_video, "-s", "0", "-d", "1")
        data = json.loads(result.stdout)
        assert data["success"] is True
        assert data["operation"] == "trim"

    def test_trim_outputs_text(self, sample_video):
        result = run_cli("trim", sample_video, "-s", "0", "-d", "1")
        assert "Done" in result.stdout


class TestCLIConvert:
    def test_convert_outputs_json(self, sample_video):
        result = run_cli_json("convert", sample_video, "-f", "webm")
        data = json.loads(result.stdout)
        assert data["success"] is True
        assert data["format"] == "webm"


class TestCLIError:
    def test_invalid_file_outputs_json_error(self):
        result = run_cli_json("info", "/nonexistent/video.mp4", expect_fail=True)
        assert result.returncode != 0
        data = json.loads(result.stderr)
        assert data["success"] is False
        assert "error" in data

    def test_invalid_file_outputs_text_error(self):
        result = run_cli("info", "/nonexistent/video.mp4", expect_fail=True)
        assert result.returncode != 0
        assert "Error" in result.stderr


class TestCLIFilter:
    def test_filter_blur_outputs_json(self, sample_video):
        result = run_cli_json("filter", sample_video, "-t", "blur")
        data = json.loads(result.stdout)
        assert data["success"] is True
        assert data["operation"] == "filter_blur"

    def test_filter_color_preset_outputs_json(self, sample_video):
        result = run_cli_json("filter", sample_video, "-t", "color_preset", "--params", '{"preset": "warm"}')
        data = json.loads(result.stdout)
        assert data["success"] is True


class TestCLINormalizeAudio:
    def test_normalize_audio_outputs_json(self, sample_video):
        result = run_cli_json("normalize-audio", sample_video)
        data = json.loads(result.stdout)
        assert data["success"] is True
        assert data["operation"] == "normalize_audio"

    def test_normalize_audio_accepts_audio_only_wav(self, tmp_path):
        source = tmp_path / "voice.wav"
        output = tmp_path / "normalized.wav"
        subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=0.2",
                "-c:a",
                "pcm_s16le",
                str(source),
            ],
            check=True,
            timeout=30,
        )

        result = run_cli_json("normalize-audio", str(source), "-o", str(output))

        data = json.loads(result.stdout)
        assert data["success"] is True
        assert data["operation"] == "normalize_audio"
        assert data["resolution"] is None
        assert data["format"] == "wav"
        assert output.is_file()


class TestCLIOverlayVideo:
    def test_overlay_video_outputs_json(self, sample_video, sample_video_2):
        result = run_cli_json("overlay-video", sample_video, sample_video_2)
        data = json.loads(result.stdout)
        assert data["success"] is True
        assert data["operation"] == "overlay_video"


class TestCLISplitScreen:
    def test_split_screen_outputs_json(self, sample_video, sample_video_2):
        result = run_cli_json("split-screen", sample_video, sample_video_2)
        data = json.loads(result.stdout)
        assert data["success"] is True
        assert "split_screen" in data["operation"]


class TestCLIBatch:
    def test_batch_outputs_json(self, sample_video):
        result = run_cli_json(
            "batch", sample_video, "--operation", "trim", "--params", '{"start": "0", "duration": "1"}'
        )
        data = json.loads(result.stdout)
        assert data["success"] is True
        assert data["succeeded"] == 1


class TestCLITemplate:
    def test_templates_list(self):
        result = run_cli("templates")
        assert "tiktok" in result.stdout
        assert "youtube" in result.stdout
        assert "instagram" in result.stdout

    def test_template_tiktok_outputs_json(self, sample_video):
        result = run_cli_json("template", "tiktok", sample_video, "--caption", "Test")
        data = json.loads(result.stdout)
        assert data["success"] is True


class TestCLIDetectScenes:
    def test_detect_scenes_outputs_json(self, sample_video):
        result = run_cli_json("detect-scenes", sample_video)
        data = json.loads(result.stdout)
        assert data["success"] is True
        assert "scenes" in data


class TestCLIExportFrames:
    def test_export_frames_outputs_text(self, sample_video):
        result = run_cli("export-frames", sample_video)
        assert "Frames Exported" in result.stdout or "Frame" in result.stdout


class TestCLICompareQuality:
    def test_compare_quality_outputs_json(self, sample_video):
        result = run_cli_json("compare-quality", sample_video, sample_video)
        data = json.loads(result.stdout)
        assert data["success"] is True
        assert "metrics" in data


class TestCLIReadMetadata:
    def test_read_metadata_outputs_json(self, sample_video):
        result = run_cli_json("read-metadata", sample_video)
        data = json.loads(result.stdout)
        assert data["success"] is True
        assert "tags" in data


class TestCLIWriteMetadata:
    def test_write_metadata_outputs_json(self, sample_video):
        result = run_cli_json("write-metadata", sample_video, "--tags", '{"title": "Test"}')
        data = json.loads(result.stdout)
        assert data["success"] is True


class TestCLIApplyMask:
    def test_apply_mask_outputs_json(self, sample_video, sample_watermark_png):
        result = run_cli_json("apply-mask", sample_video, sample_watermark_png)
        data = json.loads(result.stdout)
        assert data["success"] is True


class TestCLIMerge:
    def test_merge_outputs_json(self, sample_video):
        result = run_cli_json("merge", sample_video, sample_video)
        data = json.loads(result.stdout)
        assert data["success"] is True
        assert data["operation"] == "merge"


class TestCLIAddText:
    def test_add_text_outputs_json(self, sample_video):
        result = run_cli_json("add-text", sample_video, "Hello World")
        data = json.loads(result.stdout)
        assert data["success"] is True
        assert data["operation"] == "add_text"


class TestCLIAddAudio:
    def test_add_audio_outputs_json(self, sample_video, sample_audio):
        result = run_cli_json("add-audio", sample_video, sample_audio)
        data = json.loads(result.stdout)
        assert data["success"] is True
        assert data["operation"] == "add_audio"


class TestCLISubtitles:
    def test_subtitles_outputs_json(self, sample_video, sample_srt):
        result = run_cli_json("subtitles", sample_video, sample_srt)
        data = json.loads(result.stdout)
        assert data["success"] is True
        assert data["operation"] == "subtitles"


class TestCLIWatermark:
    def test_watermark_outputs_json(self, sample_video, sample_watermark_png):
        result = run_cli_json("watermark", sample_video, sample_watermark_png)
        data = json.loads(result.stdout)
        assert data["success"] is True
        assert data["operation"] == "watermark"


class TestCLIExport:
    def test_export_outputs_json(self, sample_video):
        result = run_cli_json("export", sample_video)
        data = json.loads(result.stdout)
        assert data["success"] is True
        assert data["operation"] == "export"


class TestCLIExtractAudio:
    def test_extract_audio_outputs_json(self, sample_video):
        result = run_cli_json("extract-audio", sample_video)
        data = json.loads(result.stdout)
        assert data["success"] is True
        assert "output_path" in data


class TestCLIEdit:
    def test_edit_outputs_json(self, sample_video, tmp_path):
        # Create a timeline JSON file
        timeline = {"tracks": [{"type": "video", "clips": [{"source": sample_video, "start": 0, "end": 1}]}]}
        timeline_path = tmp_path / "timeline.json"
        timeline_path.write_text(json.dumps(timeline))

        result = run_cli_json("edit", str(timeline_path))
        data = json.loads(result.stdout)
        assert data["success"] is True


class TestCLIReverse:
    def test_reverse_outputs_json(self, sample_video):
        result = run_cli_json("reverse", sample_video)
        data = json.loads(result.stdout)
        assert data["success"] is True
        assert data["operation"] == "reverse"


class TestCLIChromaKey:
    def test_chroma_key_outputs_json(self, sample_video):
        result = run_cli_json("chroma-key", sample_video)
        data = json.loads(result.stdout)
        assert data["success"] is True
        assert data["operation"] == "chroma_key"


class TestCLIAudioWaveform:
    def test_audio_waveform_outputs_json(self, sample_video):
        result = run_cli_json("audio-waveform", sample_video)
        data = json.loads(result.stdout)
        assert data["success"] is True
        assert "duration" in data and "mean_level" in data


class TestCLIGenerateSubtitles:
    def test_generate_subtitles_outputs_json(self, sample_video):
        result = run_cli_json(
            "generate-subtitles", sample_video, "--entries", '[{"start": 0, "end": 1, "text": "Hello"}]'
        )
        data = json.loads(result.stdout)
        assert data["success"] is True
        assert "srt_path" in data or "entry_count" in data


class TestCLIResize:
    def test_resize_outputs_json(self, sample_video):
        result = run_cli_json("resize", sample_video, "-w", "320")
        data = json.loads(result.stdout)
        assert data["success"] is True
        assert data["operation"] == "resize"


class TestCLISpeed:
    def test_speed_outputs_json(self, sample_video):
        result = run_cli_json("speed", sample_video, "-f", "2.0")
        data = json.loads(result.stdout)
        assert data["success"] is True
        assert data["operation"] == "speed"


class TestCLIThumbnail:
    def test_thumbnail_outputs_json(self, sample_video):
        result = run_cli_json("thumbnail", sample_video)
        data = json.loads(result.stdout)
        assert data["success"] is True
        assert "frame_path" in data


class TestCLICrop:
    def test_crop_outputs_json(self, sample_video):
        result = run_cli_json("crop", sample_video, "-w", "320", "--height", "240")
        data = json.loads(result.stdout)
        assert data["success"] is True
        assert data["operation"] == "crop"


class TestCLIRotate:
    def test_rotate_outputs_json(self, sample_video):
        result = run_cli_json("rotate", sample_video, "-a", "90")
        data = json.loads(result.stdout)
        assert data["success"] is True
        assert data["operation"] == "rotate"


class TestCLIFade:
    def test_fade_outputs_json(self, sample_video):
        result = run_cli_json("fade", sample_video, "--fade-in", "0.5", "--fade-out", "0.5")
        data = json.loads(result.stdout)
        assert data["success"] is True
        assert data["operation"] == "fade"


class TestCLIVisualEffects:
    @pytest.mark.parametrize(
        ("command", "output_name", "label", "extra_args"),
        [
            ("effect-vignette", "vignette.mp4", "Vignette", {"intensity": 0.5, "radius": 0.8, "smoothness": 0.5}),
            ("effect-chromatic-aberration", "chromatic.mp4", "Chromatic aberration", {"intensity": 2.0, "angle": 0}),
        ],
    )
    def test_effect_handler_outputs_json(
        self, command, output_name, label, extra_args, sample_video, tmp_path, monkeypatch, capsys
    ):
        output = tmp_path / output_name
        from mcp_video.cli import handlers_effects

        output.write_bytes(b"fake video")
        monkeypatch.setattr(handlers_effects, "_with_spinner", lambda *args, **kwargs: str(output))
        args = SimpleNamespace(command=command, input=sample_video, output=str(output), **extra_args)

        handled = handlers_effects.handle_effect_command(args, use_json=True)
        data = json.loads(capsys.readouterr().out)

        assert handled is True
        assert data["success"] is True
        assert data["output_path"] == str(output)

    def test_effect_handler_outputs_text(self, sample_video, tmp_path, monkeypatch, capsys):
        output = tmp_path / "vignette.mp4"
        from mcp_video.cli import handlers_effects

        monkeypatch.setattr(handlers_effects, "_with_spinner", lambda *args, **kwargs: str(output))
        args = SimpleNamespace(
            command="effect-vignette",
            input=sample_video,
            output=str(output),
            intensity=0.5,
            radius=0.8,
            smoothness=0.5,
        )

        handled = handlers_effects.handle_effect_command(args, use_json=False)
        stdout = capsys.readouterr().out

        assert handled is True
        assert "Vignette applied" in stdout
        assert output.name in stdout


class TestCLITransitions:
    def test_transition_glitch_outputs_json(self, sample_video, tmp_path):
        output = tmp_path / "glitch.mp4"
        result = run_cli_json("transition-glitch", sample_video, sample_video, "-o", str(output), "-d", "0.2")
        data = json.loads(result.stdout)
        assert data["success"] is True
        assert data["output_path"] == str(output)
        assert output.exists()


class TestCLICompositionHandlers:
    @pytest.mark.parametrize(
        ("command", "output_name", "label", "extra_args"),
        [
            (
                "video-text-animated",
                "text.mp4",
                "Animated text",
                {
                    "input": "in.mp4",
                    "text": "Hello",
                    "animation": "fade",
                    "font": "Arial",
                    "size": 48,
                    "color": "white",
                    "position": "center",
                    "start": 0,
                    "duration": 3.0,
                },
            ),
            (
                "video-layout-pip",
                "pip.mp4",
                "PIP",
                {
                    "main": "main.mp4",
                    "pip": "pip.mp4",
                    "position": "bottom-right",
                    "size": 0.25,
                    "margin": 20,
                    "border": True,
                    "border_color": "#CCFF00",
                    "border_width": 2,
                    "rounded_corners": True,
                },
            ),
        ],
    )
    def test_composition_handler_outputs_json(
        self, command, output_name, label, extra_args, tmp_path, monkeypatch, capsys
    ):
        output = tmp_path / output_name
        from mcp_video.cli import handlers_composition

        monkeypatch.setattr(handlers_composition, "_with_spinner", lambda *args, **kwargs: str(output))
        args = SimpleNamespace(command=command, output=str(output), **extra_args)

        handled = handlers_composition.handle_composition_command(args, use_json=True)
        data = json.loads(capsys.readouterr().out)

        assert handled is True
        assert data["success"] is True
        assert data["output_path"] == str(output)

    @pytest.mark.parametrize("animation", ["typewriter", "slide-up"])
    def test_video_text_animated_handles_font_paths_with_spaces(self, animation, sample_video, tmp_path):
        font = "/System/Library/Fonts/Supplemental/Arial Black.ttf"
        if not os.path.exists(font):
            pytest.skip("macOS Arial Black fixture font not available")

        output = tmp_path / f"{animation}.mp4"
        result = run_cli(
            "video-text-animated",
            sample_video,
            "Dogfood text",
            "-a",
            animation,
            "--font",
            font,
            "--duration",
            "1.0",
            "-o",
            str(output),
        )

        assert "Animated text" in result.stdout
        assert output.exists()

    def test_transition_morph_outputs_text(self, sample_video, tmp_path):
        output = tmp_path / "morph.mp4"
        result = run_cli("transition-morph", sample_video, sample_video, "-o", str(output), "-d", "0.2")
        assert "Morph transition" in result.stdout
        assert output.name in result.stdout
        assert output.exists()


class TestCliPublishValidateExitCode:
    """A failed publish gate must fail the shell command, not just print a report."""

    def test_blocked_validation_exits_nonzero_with_the_report(self):
        result = run_cli_json(
            "publish-validate",
            "youtube_shorts",
            "--duration",
            "999999",
            "--height",
            "1",
            "--width",
            "1",
            expect_fail=True,
        )
        assert result.returncode == 1
        payload = json.loads(result.stdout)
        assert payload["blocked"] is True
        assert payload["verdict"] == "fail"

    def test_passing_validation_exits_zero(self):
        result = run_cli_json(
            "publish-validate", "youtube_shorts", "--duration", "30", "--height", "1920", "--width", "1080"
        )
        assert result.returncode == 0
        assert json.loads(result.stdout)["verdict"] == "pass"
