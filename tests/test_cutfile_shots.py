"""End-to-end behavioral tests for kinocut.te.cutfile_shots."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from kinocut.errors import MCPVideoError
from kinocut.te.cutfile import Cutfile
from kinocut.te.cutfile_shots import render_cached_cutfile

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg not installed")


@pytest.fixture(scope="module")
def source_clip(tmp_path_factory: pytest.TempPathFactory) -> Path:
    clip = tmp_path_factory.mktemp("cutfile_shots") / "src.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=green:s=64x64:r=12:d=0.5",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(clip),
        ],
        check=True,
        timeout=60,
    )
    return clip


def _make_workspace(tmp_path: Path, source_clip: Path) -> tuple[Path, Cutfile]:
    local_src = tmp_path / "input.mp4"
    shutil.copy2(source_clip, local_src)
    cf = Cutfile(
        name="cached-demo",
        version=1,
        sources=[{"id": "clip", "path": "input.mp4"}],
        ops=[
            {
                "op": "cached_shots",
                "cache_dir": "shot-cache",
                "shots": [
                    {
                        "shot_id": "s1",
                        "src": "clip",
                        "start_frame": 0,
                        "frame_count": 4,
                        "dependencies": [],
                    }
                ],
            }
        ],
    )
    return tmp_path / "demo.cutfile.json", cf


def test_render_cached_cutfile_builds_then_reuses_shot_and_writes_receipt(source_clip: Path, tmp_path: Path) -> None:
    cutfile_path, cf = _make_workspace(tmp_path, source_clip)
    first = render_cached_cutfile(cf, cutfile_path, "out.mp4", None, False)
    assert first["artifact_kind"] == "cutfile_render"
    assert first["shot_plan"]["rebuilt"] == ["s1"]
    assert first["shot_plan"]["reused"] == []
    assert Path(first["output_path"]).is_file()
    receipt = json.loads(Path(first["receipt_path"]).read_text(encoding="utf-8"))
    assert receipt["shot_plan"]["rebuilt"] == ["s1"]

    second = render_cached_cutfile(cf, cutfile_path, "out2.mp4", str(tmp_path / "receipt2.json"), False)
    assert second["shot_plan"]["rebuilt"] == []
    assert second["shot_plan"]["reused"] == ["s1"]


def test_render_cached_cutfile_rejects_invalid_or_untrusted_plans(source_clip: Path, tmp_path: Path) -> None:
    cutfile_path, cf = _make_workspace(tmp_path, source_clip)

    multi = Cutfile(name="m", ops=[cf.ops[0], cf.ops[0]])
    with pytest.raises(MCPVideoError, match="sole Cutfile op"):
        render_cached_cutfile(multi, cutfile_path, "out.mp4", None, False)

    empty = Cutfile(name="e", ops=[{"op": "cached_shots", "shots": []}])
    with pytest.raises(MCPVideoError, match="Invalid cached shot plan"):
        render_cached_cutfile(empty, cutfile_path, "out.mp4", None, False)

    raw_src = Cutfile(
        name="r",
        sources=cf.sources,
        ops=[{"op": "cached_shots", "shots": [{"shot_id": "s1", "source_path": "input.mp4"}]}],
    )
    with pytest.raises(MCPVideoError, match="Invalid cached shot plan"):
        render_cached_cutfile(raw_src, cutfile_path, "out.mp4", None, False)

    unknown_src = Cutfile(
        name="u",
        sources=cf.sources,
        ops=[{"op": "cached_shots", "shots": [{"shot_id": "s1", "src": "missing"}]}],
    )
    with pytest.raises(MCPVideoError, match="Invalid cached shot plan"):
        render_cached_cutfile(unknown_src, cutfile_path, "out.mp4", None, False)

    with pytest.raises(MCPVideoError, match="Invalid cached shot plan"):
        render_cached_cutfile(cf, cutfile_path, "../escape.mp4", None, False)

    untrusted = Cutfile(
        name="t",
        ops=[{"op": "cached_shots", "shots": [{"shot_id": "s1", "command": ["echo", "hi"]}]}],
    )
    with pytest.raises(MCPVideoError, match="allow-external-producers"):
        render_cached_cutfile(untrusted, cutfile_path, "out.mp4", None, False)
