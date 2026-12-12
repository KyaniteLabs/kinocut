"""Regression tests for repurpose transaction rollback, review-card isolation, and encoder contract."""

from __future__ import annotations

import json
import os
import pytest

from kinocut import engine_repurpose
from kinocut.encoder_contract import (
    classify_ffmpeg_failure,
    probe_encoder_available,
    resolve_encoder_with_fallback,
)
from kinocut.engine_convert import convert
from kinocut.errors import MCPVideoError
from kinocut.models import EditResult
from kinocut.review_card import attach_review_card


def _stub_repurpose_pipeline(monkeypatch, *, fail_on_variant: int | None = None, fail_qa: bool = False):
    monkeypatch.setattr(
        engine_repurpose,
        "probe",
        lambda path: type(
            "Info",
            (),
            {
                "duration": 8.0,
                "display_resolution": "1920x1080",
                "aspect_ratio": "16:9",
                "audio_codec": "aac",
                "width": 1920,
                "height": 1080,
                "fps": 30.0,
                "codec": "h264",
            },
        )(),
    )
    monkeypatch.setattr(engine_repurpose, "_captions_ready", lambda captions_srt=None: bool(captions_srt))

    from kinocut.repurpose_compiled import AudioNormalizePlan, CompiledVariantPlan, SourceRange, SpatialTransform

    variant_calls = {"count": 0}

    def _fake_compile(analysis, *, platform, preset, output_path, captions_srt=None, **_kwargs):
        cap_block = next((b for b in preset["hyperframes_blocks"] if b in engine_repurpose._CAPTION_BLOCKS), None)
        verdict = (
            {"status": "failed", "passed": False, "cue_count": 3, "findings": {"safe_area": 3}}
            if fail_qa
            else {"status": "passed", "passed": True, "cue_count": 1, "findings": {}}
        )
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
            caption_block=cap_block if captions_srt else None,
            caption_layout_name="safe-area" if (cap_block and captions_srt) else None,
            caption_profile="vertical" if (cap_block and captions_srt) else None,
            caption_ass_content="[Events]\n" if (cap_block and captions_srt) else None,
            caption_qa=verdict if (cap_block and captions_srt) else None,
            caption_srt_path=captions_srt,
        )

    def _fake_render_variant(plan, **_kwargs):
        variant_calls["count"] += 1
        if fail_on_variant is not None and variant_calls["count"] == fail_on_variant:
            raise MCPVideoError("Simulated export failure", error_type="processing_error", code="export_failed")
        with open(plan.output_path, "wb") as f:
            f.write(b"exported")
        return EditResult(output_path=plan.output_path)

    def _fake_thumb(input_path, output_path=None):
        with open(output_path, "wb") as f:
            f.write(b"jpg")
        return EditResult(output_path=output_path)

    def _fake_board(input_path, output_dir=None, frame_count=4):
        os.makedirs(output_dir, exist_ok=True)
        frame = os.path.join(output_dir, "frame_01.jpg")
        with open(frame, "wb") as f:
            f.write(b"frame")
        return type("Board", (), {"model_dump": lambda self: {"frames": [frame]}})()

    monkeypatch.setattr(engine_repurpose, "compile_variant", _fake_compile)
    monkeypatch.setattr(engine_repurpose, "render_variant", _fake_render_variant)
    monkeypatch.setattr(engine_repurpose, "thumbnail", _fake_thumb)
    monkeypatch.setattr(engine_repurpose, "storyboard", _fake_board)


def test_repurpose_second_variant_failure_rolls_back_and_keeps_preexisting_files(tmp_path, monkeypatch) -> None:
    src = tmp_path / "source.mp4"
    src.write_bytes(b"source")
    out_dir = tmp_path / "pkg"
    out_dir.mkdir()
    unrelated = out_dir / "keep_me.txt"
    unrelated.write_text("unrelated user file", encoding="utf-8")

    _stub_repurpose_pipeline(monkeypatch, fail_on_variant=2)

    with pytest.raises(MCPVideoError, match="Simulated export failure"):
        engine_repurpose.repurpose(
            str(src),
            output_dir=str(out_dir),
            platforms=["tiktok", "instagram-reel"],
            include_release_checkpoint=False,
        )

    assert unrelated.read_text(encoding="utf-8") == "unrelated user file"
    assert not (out_dir / "tiktok" / "01_resized.mp4").exists()
    assert not (out_dir / "tiktok.mp4").exists()
    assert not (out_dir / engine_repurpose.RENDER_MANIFEST).exists()


def test_repurpose_manifest_write_failure_rolls_back_all_variants(tmp_path, monkeypatch) -> None:
    src = tmp_path / "source.mp4"
    src.write_bytes(b"source")
    out_dir = tmp_path / "pkg"
    _stub_repurpose_pipeline(monkeypatch)

    monkeypatch.setattr(
        engine_repurpose,
        "_write_manifest",
        lambda *args, **kwargs: (_ for _ in ()).throw(OSError("disk full")),
    )

    with pytest.raises(OSError, match="disk full"):
        engine_repurpose.repurpose(
            str(src),
            output_dir=str(out_dir),
            platforms=["youtube"],
            include_release_checkpoint=False,
        )

    assert not (out_dir / "youtube.mp4").exists()
    assert not (out_dir / engine_repurpose.RENDER_MANIFEST).exists()


def test_repurpose_caption_qa_failure_writes_run_id_failure_record(tmp_path, monkeypatch) -> None:
    src = tmp_path / "source.mp4"
    src.write_bytes(b"source")
    srt = tmp_path / "captions.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nHello world\n", encoding="utf-8")
    out_dir = tmp_path / "pkg"
    _stub_repurpose_pipeline(monkeypatch, fail_qa=True)

    with pytest.raises(MCPVideoError) as refused:
        engine_repurpose.repurpose(
            str(src),
            output_dir=str(out_dir),
            platforms=["tiktok"],
            include_release_checkpoint=False,
            captions_srt=str(srt),
        )
    assert refused.value.code == engine_repurpose.CAPTION_QA_FAILED

    record = json.loads((out_dir / engine_repurpose.RENDER_MANIFEST).read_text(encoding="utf-8"))
    assert record["success"] is False
    assert record["gate_passed"] is False
    assert record["stage"] == "gate_refusal"
    assert record["retryable"] is False
    assert len(record["run_id"]) == 12
    assert record["failed_gates"]
    assert not (out_dir / "tiktok.mp4").exists()


def test_attach_review_card_failure_keeps_success_and_exposes_structured_fields(tmp_path, monkeypatch) -> None:
    from kinocut import review_card

    out = tmp_path / "rendered.mp4"
    out.write_bytes(b"video")

    def _boom(*args, **kwargs):
        raise RuntimeError("/secret/internal/path leaked")

    monkeypatch.setattr(review_card, "write_review_card", _boom)
    res = attach_review_card({"success": True, "output_path": str(out)}, review=True)

    assert res["success"] is True
    assert res["output_path"] == str(out)
    assert res["review_card"]["created"] is False
    assert res["review_card"]["code"] == "review_card_failed"
    assert res["review_card"]["retryable"] is True
    assert "/secret/internal/path" not in json.dumps(res)


def test_encoder_contract_probes_fallback_metadata_and_refusals(sample_video, tmp_path) -> None:
    assert probe_encoder_available("libx264") is True
    assert probe_encoder_available("nonexistent_hw_encoder_xyz") is False

    # Automatic software fallback when requested hardware encoder is absent
    sel = resolve_encoder_with_fallback("h264_nvenc", probe_fn=lambda name: name == "libx264")
    assert sel.to_metadata() == {
        "requested_encoder": "h264_nvenc",
        "actual_encoder": "libx264",
        "fallback_reason": "requested_encoder_unavailable",
    }

    # Explicit hardware request fails cleanly when allow_fallback=False
    with pytest.raises(MCPVideoError) as exc_info:
        resolve_encoder_with_fallback("h264_nvenc", allow_fallback=False, probe_fn=lambda _n: False)
    assert exc_info.value.code == "encoder_unavailable"

    # Never fall back blindly on invalid filtergraph or corrupt media
    assert classify_ffmpeg_failure("No such filter: 'bogus'") == "invalid_filtergraph"
    with pytest.raises(MCPVideoError) as fg_exc:
        resolve_encoder_with_fallback("h264_nvenc", error_stderr="Error initializing complex filters: Invalid argument")
    assert fg_exc.value.code == "invalid_filtergraph"

    assert classify_ffmpeg_failure("moov atom not found") == "invalid_media"
    with pytest.raises(MCPVideoError) as media_exc:
        resolve_encoder_with_fallback("h264_nvenc", error_stderr="Invalid data found when processing input")
    assert media_exc.value.code == "invalid_media"

    # Real convert records explicit encoder metadata cleanly
    out = tmp_path / "converted.mp4"
    result = convert(sample_video, format="mp4", output_path=str(out))
    assert result.encoder_metadata == {
        "requested_encoder": "libx264",
        "actual_encoder": "libx264",
        "fallback_reason": None,
    }
