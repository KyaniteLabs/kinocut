"""Regressions for the generative surface (roast audit D-04, D-05, D-06, D-07, D-08, D-09, D-10, D-12, D-18).

Hyperframes overwrote a non-empty project directory after printing a warning to
stdout (which also corrupts the MCP stdio stream), fell back to stale snapshot
frames when it wrote none, defaulted render output to ``./out`` in the server's
working directory, raised on a failing ``doctor`` before the result could be
reported, and ignored ``render_and_post``'s ``output_path``. Stem separation
returned a partial dict as success, and object-matte decoded autorotated frames
into unrotated dimensions.
"""

from __future__ import annotations

import ast
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from kinocut.ai_engine.stem import _run_demucs_separation
from kinocut.errors import MCPVideoError, ProcessingError
from kinocut.hyperframes import ops, pipeline
from kinocut.hyperframes_engine import HyperframesRenderError
from kinocut.object_matte.media import decode_video_argv

# --- D-06 / D-07: create_project must not overwrite -------------------------------


def test_create_project_refuses_a_non_empty_directory(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ops, "_require_hyperframes_deps", lambda **kwargs: None)
    ran = []
    monkeypatch.setattr(ops, "_hyperframes_op", lambda *args, **kwargs: ran.append(args))
    (tmp_path / "existing").mkdir()
    (tmp_path / "existing" / "composition.html").write_text("<html>user work</html>")

    with pytest.raises(MCPVideoError) as refused:
        ops.create_project("existing", output_dir=str(tmp_path))
    assert refused.value.code == "output_exists"
    assert not ran
    assert (tmp_path / "existing" / "composition.html").read_text() == "<html>user work</html>"
    assert capsys.readouterr().out == ""


# --- D-04: snapshots are only what this call wrote --------------------------------


def _patch_snapshot_plumbing(monkeypatch, project: Path, writer):
    monkeypatch.setattr(ops, "_require_node", lambda: None)
    monkeypatch.setattr(ops, "_validate_project", lambda _path: (project, project / "index.html"))

    def fake_op(*args, **kwargs):
        writer()
        return SimpleNamespace(returncode=0, stdout="", stderr=""), project

    monkeypatch.setattr(ops, "_hyperframes_op", fake_op)


def test_snapshot_never_passes_stale_frames_off_as_new(tmp_path, monkeypatch):
    project = tmp_path / "proj"
    (project / "snapshots").mkdir(parents=True)
    (project / "snapshots" / "old.png").write_bytes(b"stale")
    _patch_snapshot_plumbing(monkeypatch, project, lambda: None)

    with pytest.raises(HyperframesRenderError, match="no new snapshot frames"):
        ops.snapshot(str(project))


def test_snapshot_returns_only_the_frames_it_wrote(tmp_path, monkeypatch):
    project = tmp_path / "proj"
    (project / "snapshots").mkdir(parents=True)
    (project / "snapshots" / "old.png").write_bytes(b"stale")

    def write_new():
        (project / "snapshots" / "new.png").write_bytes(b"fresh")

    _patch_snapshot_plumbing(monkeypatch, project, write_new)

    result = ops.snapshot(str(project))
    assert [Path(path).name for path in result.frame_paths] == ["new.png"]


# --- D-09: default render output is namespaced by project ------------------------


# --- D-10: doctor reports instead of raising --------------------------------------


# --- D-18: render_and_post honours output_path ------------------------------------


def test_render_and_post_keeps_the_intermediate_off_the_final_path(tmp_path, monkeypatch):
    calls = []

    def fake_render(project_path, output_path=None, **kwargs):
        calls.append(("render", output_path))
        return SimpleNamespace(success=True, output_path=str(tmp_path / "default.mp4"))

    def fake_op(current_input, output_path=None, **params):
        calls.append(("post", current_input, output_path))
        return SimpleNamespace(output_path=output_path)

    monkeypatch.setattr(pipeline, "render", fake_render)
    monkeypatch.setattr(pipeline, "_post_process_ops", lambda: {"resize": fake_op})
    target = str(tmp_path / "requested.mp4")

    result = pipeline.render_and_post(
        str(tmp_path / "proj"), [{"op": "resize", "params": {"width": 100}}], output_path=target
    )

    # output_path is the final artifact: the render must not write to the same name the post step then overwrites.
    assert calls == [("render", None), ("post", str(tmp_path / "default.mp4"), target)]
    assert result.final_output == target


# --- D-05: nothing on an MCP path writes to stdout --------------------------------


def _stdout_print_calls(path: Path) -> list[int]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print"
    ]


@pytest.mark.parametrize(
    "relative",
    ["ai_engine/upscale.py", "hyperframes/runner.py", "server_app.py"],
)
def test_mcp_reachable_modules_never_print_to_stdout(relative):
    package = Path(ops.__file__).parents[1]
    assert _stdout_print_calls(package / relative) == []


# --- D-08: object matte decodes coded frames, not autorotated ones -----------------


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg not installed")
def test_rotated_footage_decodes_to_the_probed_coded_dimensions(tmp_path):
    plain, rotated = tmp_path / "plain.mp4", tmp_path / "rotated.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=64x32:r=5:d=1",
            "-pix_fmt",
            "yuv420p",
            str(plain),
        ],
        check=True,
        timeout=120,
    )
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-display_rotation", "90", "-i", str(plain), "-c", "copy", str(rotated)],
        check=True,
        timeout=120,
    )

    def first_frame(path):
        raw = subprocess.run(decode_video_argv(str(path), 64, 32), check=True, capture_output=True, timeout=120).stdout
        return raw[: 64 * 32 * 3]

    assert first_frame(rotated) == first_frame(plain)


# --- D-12: every requested stem must exist ----------------------------------------


def test_stem_separation_fails_when_a_requested_stem_is_missing(tmp_path, monkeypatch):
    import kinocut.ai_engine.stem as stem_module

    audio = tmp_path / "song.wav"
    audio.write_bytes(b"RIFF")
    output = tmp_path / "demucs"

    def partial_demucs(cmd, **kwargs):
        stem_dir = output / "htdemucs" / "song"
        stem_dir.mkdir(parents=True)
        (stem_dir / "vocals.wav").write_bytes(b"RIFF")
        return SimpleNamespace(returncode=0, stderr="", stdout="")

    monkeypatch.setattr(stem_module.subprocess, "run", partial_demucs)

    with pytest.raises(ProcessingError, match="requested stem file"):
        _run_demucs_separation(str(audio), output, "htdemucs", ["vocals", "drums"])


# --- D-03: a partial frame sequence is not a completed render ---------------------


def _patch_shader_plumbing(monkeypatch, tmp_path: Path, rendered_frame_count: int) -> list:
    import kinocut.engine_glitch_shader as shader
    import kinocut.engine_probe as probe_module

    script = tmp_path / "render_frames.mjs"
    script.write_text("// stub")
    monkeypatch.setattr(shader, "_check_node", lambda: "node")
    monkeypatch.setattr(shader, "_check_shader_dependencies", lambda: None)
    monkeypatch.setattr(shader, "_RENDER_SCRIPT", script)
    monkeypatch.setattr(shader, "_get_fps", lambda path: 30.0)
    monkeypatch.setattr(shader, "_extract_frames", lambda path, directory: {"frame_count": 5})
    monkeypatch.setattr(shader, "_validate_shader_frame_count", lambda count, path: None)
    monkeypatch.setattr(probe_module, "probe", lambda path: SimpleNamespace(audio_codec=None))

    def render(node, params):
        for index in range(rendered_frame_count):
            (Path(params["outputDir"]) / f"frame_{index}.png").write_bytes(b"png")

    monkeypatch.setattr(shader, "_run_node_render", render)
    assembled: list = []
    monkeypatch.setattr(shader, "_assemble_video", lambda *args: assembled.append(args))
    return assembled


def test_shader_render_refuses_a_partial_frame_sequence(tmp_path, monkeypatch):
    import kinocut.engine_glitch_shader as shader

    assembled = _patch_shader_plumbing(monkeypatch, tmp_path, rendered_frame_count=3)
    source = tmp_path / "in.mp4"
    source.write_bytes(b"x")

    with pytest.raises(MCPVideoError) as partial:
        shader._run_shader_effect("digital_feedback", str(source), str(tmp_path / "out.mp4"), {})
    assert partial.value.code == "shader_partial_output"
    assert not assembled
