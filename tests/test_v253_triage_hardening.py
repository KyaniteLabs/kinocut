"""Regression tests for the post-2.5.2 valuable-triage fixes."""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from kinocut.creation_engine import read_style_pack
from kinocut.errors import MCPVideoError
from kinocut.frame_slots import _head_decode_packets
from kinocut.intent.caption_translate import translate_caption_file
from kinocut.multipliers.otio_io import import_otio_json
from kinocut.product.shorts_plan import load_shorts_plan
from kinocut.server_tools_media import video_edit
from kinocut.server_tools_sound import sound_voice_batch
from kinocut.te.init_project import init_project
from kinocut.transitions_engine import transition_glitch, transition_morph, transition_pixelate
from kinocut.workflow.executor import render_workflow
from kinocut.workflow.validator import validate_workflow_spec


def _make_clip(path: Path, size: str = "64x64", duration: float = 0.6, with_audio: bool = False) -> Path:
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"color=c=red:s={size}:r=12:d={duration}"]
    if with_audio:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}", "-c:a", "aac", "-shortest"]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)]
    subprocess.run(cmd, check=True, timeout=60)
    return path


def test_video_edit_rejects_non_json_and_oversized_timeline_files(tmp_path: Path) -> None:
    secret = tmp_path / "notes.txt"
    secret.write_text('{"clips": []}', encoding="utf-8")
    res_txt = video_edit(str(secret))
    assert res_txt["success"] is False
    assert res_txt["error"]["code"] == "invalid_json"

    huge = tmp_path / "huge.json"
    huge.write_text(" " * (2 * 1024 * 1024 + 16), encoding="utf-8")
    res_huge = video_edit(str(huge))
    assert res_huge["success"] is False
    assert res_huge["error"]["code"] == "invalid_json"
    assert "2 MiB" in res_huge["error"]["message"]

    bad_utf8 = tmp_path / "bad.json"
    bad_utf8.write_bytes(b"\xff\xfe\x00\x00")
    res_bad = video_edit(str(bad_utf8))
    assert res_bad["success"] is False
    assert res_bad["error"]["code"] == "invalid_json"

    valid = tmp_path / "timeline.json"
    valid.write_text(json.dumps({"clips": []}), encoding="utf-8")
    res_valid = video_edit(str(valid))
    assert res_valid["success"] is False
    assert res_valid["error"]["code"] != "invalid_json"


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg not installed")
def test_audio_waveform_cli_writes_output_file(tmp_path: Path) -> None:
    clip = _make_clip(tmp_path / "audio.mp4", with_audio=True)
    out = tmp_path / "waveform.json"
    proc = subprocess.run(
        [sys.executable, "-m", "kinocut", "audio-waveform", str(clip), "-b", "4", "-o", str(out)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert out.is_file()
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)

    # Without --overwrite, existing output is refused.
    refusal = subprocess.run(
        [sys.executable, "-m", "kinocut", "audio-waveform", str(clip), "-b", "4", "-o", str(out)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert refusal.returncode != 0


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg not installed")
@pytest.mark.parametrize("fn", [transition_glitch, transition_pixelate, transition_morph])
def test_transitions_preflight_mismatched_dimensions(tmp_path: Path, fn) -> None:
    c1 = _make_clip(tmp_path / "c64.mp4", size="64x64")
    c2 = _make_clip(tmp_path / "c96.mp4", size="96x64")
    out = tmp_path / f"{fn.__name__}_out.mp4"
    with pytest.raises(MCPVideoError) as exc_info:
        fn(str(c1), str(c2), str(out), duration=0.2)
    assert exc_info.value.code == "resolution_mismatch"
    assert not out.exists()


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg not installed")
def test_workflow_renders_extensionless_work_output(tmp_path: Path) -> None:
    src = _make_clip(tmp_path / "src.mp4", size="64x64", duration=0.8)
    spec = {
        "schema_version": 1,
        "name": "extensionless-work",
        "sources": {"s": {"path": src.name}},
        "steps": [
            {
                "id": "step1",
                "op": "trim",
                "inputs": {"src": "@sources.s"},
                "params": {"start": 0.0, "duration": 0.5},
                "output": "@work/trimmed",
            },
            {
                "id": "step2",
                "op": "resize",
                "inputs": {"src": "@work/trimmed"},
                "params": {"width": 64, "height": 64},
                "output": "@outputs.final",
            },
        ],
        "outputs": {"final": {"path": "out.mp4"}},
    }
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    verdict = validate_workflow_spec(str(spec_path))
    assert verdict["valid"] is True
    render_workflow(str(spec_path))
    final_out = tmp_path / "out.mp4"
    assert final_out.is_file() and final_out.stat().st_size > 0


@pytest.mark.parametrize(
    "case",
    [
        "style_empty",
        "style_binary",
        "otio_tracks",
        "otio_ir",
        "init_empty",
        "init_file",
        "srt_lang",
        "srt_binary",
        "shorts_empty",
        "shorts_binary",
        "voice_partial",
        "voice_bad_plan",
    ],
)
def test_malformed_inputs_return_typed_validation_errors(tmp_path: Path, case: str) -> None:
    binary = tmp_path / "bad.bin"
    binary.write_bytes(b"\xff\xfe\x00\x80")

    if case == "style_empty":
        with pytest.raises(MCPVideoError) as exc:
            read_style_pack("")
        assert exc.value.code == "invalid_input"
    elif case == "style_binary":
        with pytest.raises(MCPVideoError) as exc:
            read_style_pack(str(binary))
        assert exc.value.code == "invalid_input"
    elif case == "otio_tracks":
        bad_otio = tmp_path / "bad.otio"
        bad_otio.write_text(json.dumps({"tracks": "not-a-list"}), encoding="utf-8")
        with pytest.raises(MCPVideoError) as exc:
            import_otio_json(str(bad_otio))
        assert exc.value.code == "invalid_otio"
    elif case == "otio_ir":
        bad_otio_ir = tmp_path / "bad_ir.otio"
        bad_otio_ir.write_text(json.dumps({"metadata": {"kinocut_ir": {"bad": True}}}), encoding="utf-8")
        with pytest.raises(MCPVideoError) as exc:
            import_otio_json(str(bad_otio_ir))
        assert exc.value.code == "invalid_otio"
    elif case == "init_empty":
        with pytest.raises(MCPVideoError) as exc:
            init_project("   ")
        assert exc.value.code == "invalid_path"
    elif case == "init_file":
        existing_file = tmp_path / "not_a_dir"
        existing_file.write_text("x", encoding="utf-8")
        with pytest.raises(MCPVideoError) as exc:
            init_project(str(existing_file))
        assert exc.value.code in {"invalid_path", "unsafe_path"}
    elif case == "srt_lang":
        with pytest.raises(MCPVideoError) as exc:
            translate_caption_file(str(binary), source_lang="", target_lang="es")
        assert exc.value.code == "invalid_parameter"
    elif case == "srt_binary":
        with pytest.raises(MCPVideoError) as exc:
            translate_caption_file(str(binary), source_lang="en", target_lang="es")
        assert exc.value.code == "invalid_srt"
    elif case == "shorts_empty":
        with pytest.raises(MCPVideoError) as exc:
            load_shorts_plan("")
        assert exc.value.code == "shorts_plan_malformed"
    elif case == "shorts_binary":
        with pytest.raises(MCPVideoError) as exc:
            load_shorts_plan(str(binary))
        assert exc.value.code == "shorts_plan_malformed"
    elif case == "voice_partial":
        res = asyncio.run(sound_voice_batch(request={"schema_version": 1}, project_root=None))
        assert res["success"] is False
        assert res["error"]["code"] == "invalid_parameter"
    elif case == "voice_bad_plan":
        res = asyncio.run(sound_voice_batch(plan={"not": "a plan"}))
        assert res["success"] is False
        assert res["error"]["type"] == "validation_error"


def test_head_decode_packets_refuses_head_without_shown_packets() -> None:
    with pytest.raises(MCPVideoError) as exc_info:
        _head_decode_packets([])
    assert exc_info.value.code == "frame_cut_slots_unmeasured"
