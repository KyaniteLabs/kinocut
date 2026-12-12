"""Tests for content repurposing planning and package generation."""

import json
import os

import pytest

from mcp_video.engine_repurpose import repurpose, repurpose_plan


def test_repurpose_plan_default_package_manifest(sample_video, tmp_path, monkeypatch):
    from kinocut import engine_repurpose

    monkeypatch.setattr(engine_repurpose, "_captions_ready", lambda captions_srt=None: True)
    result = repurpose_plan(sample_video, output_dir=str(tmp_path / "package"))

    assert result["success"] is True
    assert result["source"]["path"] == sample_video
    assert result["manifest_path"].endswith("repurpose_plan.json")
    assert os.path.isfile(result["manifest_path"])

    platform_names = {variant["platform"] for variant in result["variants"]}
    assert {"youtube", "youtube-shorts", "tiktok", "instagram-reel", "instagram-post"} <= platform_names

    aspect_ratios = {variant["aspect_ratio"] for variant in result["variants"]}
    assert {"16:9", "9:16", "1:1"} <= aspect_ratios

    vertical = next(variant for variant in result["variants"] if variant["platform"] == "youtube-shorts")
    assert vertical["hyperframes_blocks"] == ["captions-slam", "yt-lower-third"]
    assert "burn_captions" in vertical["planned_ops"]
    assert "render_overlays" in vertical["planned_ops"]
    assert vertical["render"] is False

    with open(result["manifest_path"], encoding="utf-8") as handle:
        manifest = json.load(handle)
    assert manifest["variants"] == result["variants"]


def test_repurpose_plan_omits_caption_blocks_when_whisper_unavailable(sample_video, tmp_path, monkeypatch):
    from kinocut import engine_repurpose
    from kinocut._install_hints import pip_install_hint

    monkeypatch.setattr(engine_repurpose, "_captions_ready", lambda captions_srt=None: False)
    result = repurpose_plan(sample_video, output_dir=str(tmp_path / "no-whisper"), platforms=["tiktok"])
    tiktok = result["variants"][0]
    assert tiktok["hyperframes_blocks"] == ["tiktok-follow"]
    assert "burn_captions" not in tiktok["planned_ops"]
    assert tiktok["omitted_blocks"] == [
        {"block": "captions-bounce", "reason": f"requires whisper ({pip_install_hint('transcribe')})"}
    ]


def test_repurpose_plan_filters_platforms(sample_video, tmp_path):
    result = repurpose_plan(sample_video, output_dir=str(tmp_path), platforms=["youtube", "tiktok"])

    assert [variant["platform"] for variant in result["variants"]] == ["youtube", "tiktok"]


def test_repurpose_renders_vertical_and_horizontal_with_review_artifacts(sample_video, tmp_path):
    result = repurpose(
        sample_video,
        output_dir=str(tmp_path / "rendered"),
        platforms=["youtube", "youtube-shorts"],
        include_release_checkpoint=True,
        min_score=0,
    )

    assert result["success"] is True
    assert os.path.isfile(result["manifest_path"])
    assert {variant["aspect_ratio"] for variant in result["variants"]} == {"16:9", "9:16"}
    for variant in result["variants"]:
        assert variant["render"] is True
        assert os.path.isfile(variant["output_path"])
        assert variant["release_checkpoint"]["thumbnail"]
        assert os.path.isfile(variant["release_checkpoint"]["thumbnail"])


def test_render_after_plan_in_the_same_folder(sample_video, tmp_path):
    """The documented recipe: plan into a folder, then render into the same folder."""
    package = str(tmp_path / "package")
    plan = repurpose_plan(sample_video, output_dir=package, platforms=["youtube"])

    rendered = repurpose(
        sample_video,
        output_dir=package,
        platforms=["youtube"],
        include_release_checkpoint=False,
        min_score=0,
    )

    assert rendered["success"] is True
    assert os.path.isfile(plan["manifest_path"])
    assert rendered["manifest_path"].endswith("repurpose_manifest.json")
    assert rendered["manifest_path"] != plan["manifest_path"]


def test_failed_render_removes_unmanifested_outputs_but_keeps_preexisting_files(sample_video, tmp_path, monkeypatch):
    from types import SimpleNamespace

    from kinocut import engine_repurpose as engine

    package = tmp_path / "package"
    package.mkdir()
    sentinel = package / "keep.txt"
    sentinel.write_text("caller-owned", encoding="utf-8")

    def write_result(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as handle:
            handle.write(b"rendered")
        return SimpleNamespace(output_path=path, encoder_metadata=None)

    from kinocut.repurpose_compiled import AudioNormalizePlan, CompiledVariantPlan, SourceRange, SpatialTransform

    def fake_compile(analysis, *, platform, preset, output_path, **_kwargs):
        return CompiledVariantPlan(
            platform=platform,
            aspect_ratio=preset["aspect_ratio"],
            source_path=analysis.source_path,
            output_path=output_path,
            source_range=SourceRange(0.0, analysis.duration),
            fps=30.0,
            sample_rate=48000,
            has_audio=True,
            spatial=SpatialTransform("crop", preset["width"], preset["height"], "null"),
            audio=AudioNormalizePlan(enabled=True, target_lufs=float(preset["target_lufs"])),
            blocks=tuple(preset["hyperframes_blocks"]),
            omitted_blocks=(),
        )

    monkeypatch.setattr(engine, "compile_variant", fake_compile)
    monkeypatch.setattr(engine, "render_variant", lambda plan, **_kwargs: write_result(plan.output_path))
    monkeypatch.setattr(engine, "thumbnail", lambda _source, *, output_path: write_result(output_path))
    monkeypatch.setattr(engine, "storyboard", lambda *_args, **_kwargs: SimpleNamespace(model_dump=lambda: {}))
    monkeypatch.setattr(
        engine,
        "_release_checkpoint",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("quality_gate_failed")),
    )

    with pytest.raises(RuntimeError, match="quality_gate_failed"):
        engine.repurpose(sample_video, output_dir=str(package), platforms=["youtube"], include_release_checkpoint=True)

    assert sentinel.read_text(encoding="utf-8") == "caller-owned"
    assert list(package.iterdir()) == [sentinel]
    assert not (package / "youtube" / "youtube.mp4").exists()


def test_repurpose_plan_can_replace_its_own_manifest_with_overwrite(sample_video, tmp_path, monkeypatch):
    import asyncio

    from kinocut.server import mcp

    package = str(tmp_path / "package")
    args = {"input_path": sample_video, "output_dir": package, "platforms": ["youtube"]}
    first = asyncio.run(mcp.call_tool("video_repurpose_plan", args))
    first_payload = first[1] if isinstance(first, tuple) else first.structuredContent
    assert first_payload["success"] is True

    refused = asyncio.run(mcp.call_tool("video_repurpose_plan", args))
    refused_payload = refused[1] if isinstance(refused, tuple) else refused.structuredContent
    assert refused_payload["success"] is False
    assert "overwrite=true" in refused_payload["error"]["message"]
    assert "new output_path" not in refused_payload["error"]["message"]

    second = asyncio.run(mcp.call_tool("video_repurpose_plan", {**args, "overwrite": True}))
    second_payload = second[1] if isinstance(second, tuple) else second.structuredContent

    assert second_payload["success"] is True
    assert second_payload["manifest_path"] == first_payload["manifest_path"]
