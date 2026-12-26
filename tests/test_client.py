"""Tests for the Python client — needs FFmpeg."""

import os
import inspect

import pytest

from mcp_video import Client
from mcp_video.client.contracts import CLIENT_METHOD_CONTRACTS
from mcp_video.engine import _check_filter_available
from mcp_video.errors import MCPVideoError
from mcp_video.models import EditResult, StoryboardResult, ThumbnailResult, VideoInfo


def requires_filter(name: str, feature: str):
    return pytest.mark.skipif(
        not _check_filter_available(name),
        reason=f"FFmpeg filter '{name}' not available ({feature} requires it)",
    )


@pytest.fixture
def editor():
    return Client()


class TestClientInfo:
    def test_info_returns_video_info(self, editor, sample_video):
        info = editor.info(sample_video)
        assert isinstance(info, VideoInfo)
        assert info.duration > 0
        assert info.width == 640
        assert info.height == 480

    def test_info_nonexistent_file(self, editor):
        from mcp_video.errors import InputFileError

        with pytest.raises(InputFileError):
            editor.info("/nonexistent/video.mp4")


class TestClientTrim:
    def test_trim_returns_edit_result(self, editor, sample_video):
        result = editor.trim(sample_video, start="0", duration="1")
        assert isinstance(result, EditResult)
        assert os.path.isfile(result.output_path)
        assert result.operation == "trim"


class TestClientMerge:
    def test_merge_returns_edit_result(self, editor, sample_video):
        result = editor.merge([sample_video, sample_video])
        assert isinstance(result, EditResult)
        assert os.path.isfile(result.output_path)
        assert result.operation == "merge"


class TestClientAddText:
    def test_add_text_rejects_empty_text(self, editor):
        with pytest.raises(MCPVideoError, match=r"[Tt]ext"):
            editor.add_text("/tmp/nonexistent.mp4", text="   ")

    @requires_filter("drawtext", "Text overlay")
    def test_add_text_returns_edit_result(self, editor, sample_video):
        result = editor.add_text(sample_video, text="Hello")
        assert isinstance(result, EditResult)
        assert os.path.isfile(result.output_path)


class TestClientAddAudio:
    def test_add_audio_returns_edit_result(self, editor, sample_video, sample_audio):
        result = editor.add_audio(sample_video, sample_audio)
        assert isinstance(result, EditResult)
        assert os.path.isfile(result.output_path)

    def test_add_audio_replacement_warns_when_source_has_audio(self, editor, sample_video, sample_audio):
        result = editor.add_audio(sample_video, sample_audio, mix=False)

        assert any("replace existing audio" in warning.lower() for warning in result.warnings)


class TestClientResize:
    def test_resize_returns_edit_result(self, editor, sample_video):
        result = editor.resize(sample_video, width=320, height=240)
        assert isinstance(result, EditResult)
        assert os.path.isfile(result.output_path)

    def test_resize_by_aspect_ratio(self, editor, sample_video):
        result = editor.resize(sample_video, aspect_ratio="1:1")
        assert isinstance(result, EditResult)
        assert os.path.isfile(result.output_path)


class TestClientConvert:
    def test_convert_returns_edit_result(self, editor, sample_video):
        result = editor.convert(sample_video, format="webm")
        assert isinstance(result, EditResult)
        assert result.format == "webm"


class TestClientSpeed:
    def test_speed_returns_edit_result(self, editor, sample_video):
        result = editor.speed(sample_video, factor=2.0)
        assert isinstance(result, EditResult)
        assert os.path.isfile(result.output_path)


class TestClientThumbnail:
    def test_thumbnail_returns_thumbnail_result(self, editor, sample_video):
        result = editor.thumbnail(sample_video, timestamp=1.0)
        assert isinstance(result, ThumbnailResult)
        assert os.path.isfile(result.frame_path)
        assert result.timestamp == 1.0


class TestClientPreview:
    def test_preview_returns_edit_result(self, editor, sample_video):
        result = editor.preview(sample_video)
        assert isinstance(result, EditResult)
        assert os.path.isfile(result.output_path)
        assert result.operation == "preview"


class TestClientStoryboard:
    def test_storyboard_returns_storyboard_result(self, editor, sample_video):
        result = editor.storyboard(sample_video, frame_count=4)
        assert isinstance(result, StoryboardResult)
        assert result.count == 4
        for frame in result.frames:
            assert os.path.isfile(frame)


class TestClientSubtitles:
    @requires_filter("subtitles", "Subtitle burn-in")
    def test_subtitles_returns_edit_result(self, editor, sample_video, sample_srt):
        result = editor.subtitles(sample_video, sample_srt)
        assert isinstance(result, EditResult)
        assert os.path.isfile(result.output_path)


class TestClientWatermark:
    def test_watermark_returns_edit_result(self, editor, sample_video, sample_watermark_png):
        result = editor.watermark(sample_video, sample_watermark_png)
        assert isinstance(result, EditResult)
        assert os.path.isfile(result.output_path)


class TestClientExport:
    def test_export_returns_edit_result(self, editor, sample_video):
        result = editor.export(sample_video)
        assert isinstance(result, EditResult)
        assert os.path.isfile(result.output_path)


class TestClientEdit:
    @requires_filter("drawtext", "Text overlay")
    def test_edit_validates_timeline(self, editor, sample_video):
        timeline = {
            "width": 640,
            "height": 480,
            "tracks": [
                {
                    "type": "video",
                    "clips": [{"source": sample_video, "start": 0}],
                }
            ],
            "export": {"format": "mp4", "quality": "medium"},
        }
        result = editor.edit(timeline)
        assert isinstance(result, EditResult)

    def test_edit_rejects_invalid_image_position_before_input_validation(self, editor):
        timeline = {
            "tracks": [
                {"type": "video", "clips": [{"source": "/tmp/missing.mp4"}]},
                {"type": "image", "images": [{"source": "/tmp/logo.png", "position": {"x_pct": 0.5}}]},
            ]
        }

        with pytest.raises(MCPVideoError, match="Position dict"):
            editor.edit(timeline)


class TestClientExtractAudio:
    def test_extract_audio_returns_edit_result(self, editor, sample_video):
        result = editor.extract_audio(sample_video)
        assert isinstance(result, EditResult)
        assert result.operation == "extract_audio"
        assert os.path.isfile(result.output_path)


class TestClientCrop:
    def test_crop_returns_edit_result(self, editor, sample_video):
        result = editor.crop(sample_video, width=320, height=240)
        assert isinstance(result, EditResult)
        assert result.operation == "crop"
        assert os.path.isfile(result.output_path)


class TestClientRotate:
    def test_rotate_returns_edit_result(self, editor, sample_video):
        result = editor.rotate(sample_video, angle=90)
        assert isinstance(result, EditResult)
        assert result.operation == "rotate"
        assert os.path.isfile(result.output_path)


class TestClientFade:
    def test_fade_returns_edit_result(self, editor, sample_video):
        result = editor.fade(sample_video, fade_in=0.5, fade_out=0.5)
        assert isinstance(result, EditResult)
        assert result.operation == "fade"
        assert os.path.isfile(result.output_path)


class TestClientFilter:
    @requires_filter("eq", "Color preset filter")
    def test_color_preset_returns_edit_result(self, editor, sample_video):
        result = editor.filter(sample_video, filter_type="color_preset", params={"preset": "warm"})
        assert isinstance(result, EditResult)
        assert os.path.isfile(result.output_path)


class TestClientBlur:
    @requires_filter("boxblur", "Blur filter")
    def test_blur_returns_edit_result(self, editor, sample_video):
        result = editor.blur(sample_video)
        assert isinstance(result, EditResult)
        assert os.path.isfile(result.output_path)


class TestClientNormalizeAudio:
    @requires_filter("loudnorm", "Audio normalization")
    def test_normalize_audio_returns_edit_result(self, editor, sample_video):
        result = editor.normalize_audio(sample_video)
        assert isinstance(result, EditResult)
        assert result.operation == "normalize_audio"
        assert os.path.isfile(result.output_path)


class TestClientOverlayVideo:
    def test_overlay_returns_edit_result(self, editor, sample_video, sample_video_2):
        result = editor.overlay_video(sample_video, sample_video_2)
        assert isinstance(result, EditResult)
        assert os.path.isfile(result.output_path)


class TestClientSplitScreen:
    def test_split_screen_returns_edit_result(self, editor, sample_video, sample_video_2):
        result = editor.split_screen(sample_video, sample_video_2)
        assert isinstance(result, EditResult)
        assert os.path.isfile(result.output_path)


class TestClientBatch:
    def test_batch_returns_dict(self, editor, sample_video):
        result = editor.batch([sample_video], operation="trim", params={"start": "0", "duration": "1"})
        assert isinstance(result, dict)
        assert result["success"] is True
        assert result["succeeded"] == 1

    def test_batch_unknown_operation_rejected_before_input_validation(self, editor):
        with pytest.raises(MCPVideoError, match="Unknown operation"):
            editor.batch(["/tmp/missing.mp4"], operation="nonexistent")


class TestClientAgentApiConsistency:
    def test_every_public_client_method_has_contract(self, editor):
        public_methods = {
            name for name, value in inspect.getmembers(editor, predicate=callable) if not name.startswith("_")
        }

        assert public_methods == set(CLIENT_METHOD_CONTRACTS)

    def test_unexpected_keyword_errors_are_agent_helpful(self, editor):
        with pytest.raises(MCPVideoError, match="Valid parameters"):
            editor.effect_noise(bogus=True)

    def test_scanlines_accepts_intensity_alias_with_warning(self, editor, monkeypatch):
        monkeypatch.setattr("mcp_video.effects_engine.effect_scanlines", lambda **kwargs: kwargs["output"])

        with pytest.warns(DeprecationWarning, match="opacity"):
            result = editor.effect_scanlines(input_path="/tmp/in.mp4", output_path="/tmp/out.mp4", intensity=0.2)

        assert result.output_path == "/tmp/out.mp4"
        assert result.operation == "effect_scanlines"

    def test_pipeline_chains_edit_results(self, editor, monkeypatch):
        calls = []

        def fake_create_from_images(*, images, output_path=None, **kwargs):
            calls.append(("create_from_images", images, output_path))
            return editor._to_edit_result(output_path or "/tmp/scene.mp4", operation="create_from_images")

        def fake_effect_glow(*, input_path, output_path=None, **kwargs):
            calls.append(("effect_glow", input_path, output_path))
            return editor._to_edit_result(output_path or "/tmp/glow.mp4", operation="effect_glow")

        monkeypatch.setattr(editor, "create_from_images", fake_create_from_images)
        monkeypatch.setattr(editor, "effect_glow", fake_effect_glow)

        result = editor.pipeline(
            [
                {"op": "create_from_images", "images": ["a.png"], "output_path": "/tmp/scene.mp4"},
                {"op": "effect_glow", "intensity": 0.2},
            ],
            output_path="/tmp/final.mp4",
        )

        assert result.output_path == "/tmp/final.mp4"
        assert calls == [
            ("create_from_images", ["a.png"], "/tmp/scene.mp4"),
            ("effect_glow", "/tmp/scene.mp4", "/tmp/final.mp4"),
        ]

    def test_pipeline_warns_on_stacked_polish_without_checkpoint(self, editor, monkeypatch):
        monkeypatch.setattr(
            editor,
            "effect_noise",
            lambda **kwargs: editor._to_edit_result(kwargs["output_path"], operation="effect_noise"),
        )
        monkeypatch.setattr(
            editor,
            "effect_glow",
            lambda **kwargs: editor._to_edit_result(kwargs["output_path"], operation="effect_glow"),
        )

        result = editor.pipeline(
            [
                {"op": "effect_noise", "input_path": "/tmp/in.mp4", "output_path": "/tmp/noise.mp4"},
                {"op": "effect_glow", "output_path": "/tmp/glow.mp4"},
            ]
        )

        assert any("Stacked visual polish effects" in warning for warning in result.warnings)
        assert any("release checkpoint" in warning for warning in result.warnings)

    @staticmethod
    def _patch_glow(editor, monkeypatch, produced):
        def fake_effect_glow(*, input_path, output_path=None, **kwargs):
            target = output_path or produced
            return editor._to_edit_result(target, operation="effect_glow")

        monkeypatch.setattr(editor, "effect_glow", fake_effect_glow)

    def test_pipeline_never_hands_the_final_output_to_a_trailing_quality_check(self, editor, monkeypatch):
        seen = {}

        def fake_quality_check(**kwargs):
            seen.update(kwargs)
            return {"all_passed": True, "checks": []}

        self._patch_glow(editor, monkeypatch, "/tmp/glow.mp4")
        monkeypatch.setattr(editor, "quality_check", fake_quality_check)

        result = editor.pipeline(
            [{"op": "effect_glow", "input_path": "/tmp/in.mp4"}, {"op": "quality_check"}],
            output_path="/tmp/final.mp4",
        )

        assert result.output_path == "/tmp/final.mp4"
        assert seen["input_path"] == "/tmp/final.mp4"
        assert "output_path" not in seen
        assert any("release checkpoint" in warning for warning in result.warnings)

    def test_pipeline_reports_a_failed_quality_check(self, editor, monkeypatch):
        self._patch_glow(editor, monkeypatch, "/tmp/final.mp4")
        monkeypatch.setattr(
            editor,
            "quality_check",
            lambda **kwargs: {
                "all_passed": False,
                "checks": [{"name": "black_frames", "passed": False}, {"name": "resolution", "passed": True}],
            },
        )

        result = editor.pipeline([{"op": "effect_glow", "input_path": "/tmp/in.mp4"}, {"op": "quality_check"}])

        assert any("quality_check FAILED" in warning and "black_frames" in warning for warning in result.warnings)
        assert any("release checkpoint" in warning for warning in result.warnings)

    def test_pipeline_hard_gate_counts_only_after_the_last_edit(self, editor, monkeypatch):
        self._patch_glow(editor, monkeypatch, "/tmp/final.mp4")
        monkeypatch.setattr(
            editor,
            "assert_quality",
            lambda input_path, **kwargs: {"video": input_path, "overall_score": 95.0},
        )

        gated_before_edit = editor.pipeline(
            [{"op": "assert_quality", "input_path": "/tmp/in.mp4"}, {"op": "effect_glow"}],
            output_path="/tmp/final.mp4",
        )
        gated_after_edit = editor.pipeline(
            [{"op": "effect_glow", "input_path": "/tmp/in.mp4"}, {"op": "assert_quality"}],
            output_path="/tmp/final.mp4",
        )

        assert any("release checkpoint" in warning for warning in gated_before_edit.warnings)
        assert not any("release checkpoint" in warning for warning in gated_after_edit.warnings)
        assert gated_after_edit.output_path == "/tmp/final.mp4"

    def test_to_edit_result_rejects_a_reported_failure(self, editor):
        with pytest.raises(MCPVideoError) as failed:
            editor._to_edit_result(
                {
                    "success": False,
                    "output_path": "/tmp/half-rendered.mp4",
                    "error": {
                        "type": "processing_error",
                        "code": "render_failed",
                        "message": "decoder threw away a frame",
                    },
                }
            )
        assert failed.value.code == "render_failed"
        assert failed.value.error_type == "processing_error"

    def test_pipeline_cleanup_failure_surfaces_warning(self, editor, monkeypatch, tmp_path):
        intermediate = tmp_path / "scene.mp4"
        final = tmp_path / "final.mp4"

        monkeypatch.setattr(
            editor,
            "create_from_images",
            lambda **kwargs: editor._to_edit_result(str(intermediate), operation="create_from_images"),
        )
        monkeypatch.setattr(
            editor,
            "effect_glow",
            lambda **kwargs: editor._to_edit_result(str(final), operation="effect_glow"),
        )
        monkeypatch.setattr(os.path, "exists", lambda path: path == str(intermediate))

        def fail_remove(path):
            if path == str(intermediate):
                raise OSError("permission denied")
            os.remove(path)

        monkeypatch.setattr(os, "remove", fail_remove)

        result = editor.pipeline(
            [
                {"op": "create_from_images", "images": ["a.png"], "output_path": str(intermediate)},
                {"op": "effect_glow"},
            ],
            output_path=str(final),
            cleanup=True,
        )

        assert result.intermediates == [str(intermediate)]
        assert any("Could not remove pipeline intermediate" in warning for warning in result.warnings)
        assert any("permission denied" in warning for warning in result.warnings)

    def test_release_checkpoint_runs_quality_then_preview_artifacts(self, editor, monkeypatch, tmp_path):
        from kinocut.server_tools_ai import video_release_checkpoint

        video = tmp_path / "video.mp4"
        video.write_bytes(b"placeholder")
        calls = []

        def quality(path, **kwargs):
            calls.append("quality")
            return {"overall_score": 99.0, **kwargs}

        def thumbnail(path, output_path=None, timestamp=None):
            calls.append("thumbnail")
            return ThumbnailResult(frame_path=output_path, timestamp=0)

        def storyboard(path, output_dir, frame_count):
            calls.append("storyboard")
            return StoryboardResult(frames=[output_dir], count=frame_count)

        monkeypatch.setattr("kinocut.quality_guardrails.assert_quality", quality)
        monkeypatch.setattr("kinocut.engine_thumbnail.thumbnail", thumbnail)
        monkeypatch.setattr("kinocut.engine_storyboard.storyboard", storyboard)

        result = editor.release_checkpoint(str(video), output_dir=str(tmp_path / "review"))
        assert video_release_checkpoint(str(video), output_dir=str(tmp_path / "review")) == {**result, "success": True}
        assert calls == ["quality", "thumbnail", "storyboard"] * 2

        assert result["quality"]["overall_score"] == 99.0
        assert result["thumbnail"].endswith("thumbnail.jpg")
        assert result["review_required"] is True

    def test_positional_and_keyword_path_aliases_conflict(self, editor):
        with pytest.raises(MCPVideoError) as exc:
            editor.effect_glow("first.mp4", input_path="second.mp4", output_path="out.mp4")
        assert exc.value.code == "ambiguous_parameter"

    def test_release_checkpoint_respects_subclass_overrides(self, tmp_path):
        from kinocut.client import Client

        video = tmp_path / "video.mp4"
        video.write_bytes(b"placeholder")
        review_dir = tmp_path / "rejected_review"

        class RejectingClient(Client):
            def assert_quality(self, video, **kwargs):
                raise MCPVideoError("quality rejected by subclass", error_type="quality_error", code="quality_failed")

        with pytest.raises(MCPVideoError) as exc:
            RejectingClient().release_checkpoint(str(video), output_dir=str(review_dir))
        assert exc.value.code == "quality_failed"
        assert not review_dir.exists()

        calls = []

        class CustomArtifactClient(Client):
            def assert_quality(self, video, **kwargs):
                calls.append("assert_quality")
                return {"overall_score": 97.0}

            def thumbnail(self, video, timestamp=None, output=None):
                calls.append(("thumbnail", output))
                return self._to_edit_result(output or str(tmp_path / "custom.jpg"), operation="thumbnail")

            def storyboard(self, video, output_dir=None, frame_count=8):
                calls.append(("storyboard", output_dir, frame_count))
                return StoryboardResult(frames=[f"{output_dir}/f1.jpg"], count=frame_count)

        ok_dir = tmp_path / "custom_review"
        result = CustomArtifactClient().release_checkpoint(str(video), output_dir=str(ok_dir), frame_count=4)
        assert calls[0] == "assert_quality"
        assert calls[1][0] == "thumbnail" and calls[1][1].endswith("thumbnail.jpg")
        assert calls[2] == ("storyboard", str(ok_dir / "storyboard"), 4)
        assert result["quality"] == {"overall_score": 97.0}
        assert result["thumbnail"].endswith("thumbnail.jpg")
        assert result["storyboard"]["frames"] == [f"{ok_dir / 'storyboard'}/f1.jpg"]
        assert result["storyboard"]["count"] == 4

    def test_release_checkpoint_thumbnail_path_precedence_client_vs_mcp(self, monkeypatch, tmp_path):
        from kinocut.client import Client
        from kinocut.server_tools_ai import video_release_checkpoint

        video = tmp_path / "video.mp4"
        video.write_bytes(b"placeholder")
        raw_frame = str(tmp_path / "raw-frame.jpg")
        review_thumb = str(tmp_path / "review-thumbnail.jpg")
        dual_thumb = ThumbnailResult(frame_path=raw_frame, output_path=review_thumb, timestamp=0.0)

        class DualPathClient(Client):
            def assert_quality(self, video, **kwargs):
                return {"overall_score": 98.0}

            def thumbnail(self, video, timestamp=None, output=None):
                return dual_thumb

            def storyboard(self, video, output_dir=None, frame_count=8):
                return StoryboardResult(frames=[f"{output_dir}/f1.jpg"], count=frame_count)

        client_result = DualPathClient().release_checkpoint(str(video), output_dir=str(tmp_path / "client_review"))
        assert client_result["thumbnail"] == review_thumb

        monkeypatch.setattr("kinocut.quality_guardrails.assert_quality", lambda *a, **kw: {"overall_score": 98.0})
        monkeypatch.setattr("kinocut.engine_thumbnail.thumbnail", lambda *a, **kw: dual_thumb)
        monkeypatch.setattr(
            "kinocut.engine_storyboard.storyboard",
            lambda *a, **kw: StoryboardResult(frames=[f"{kw['output_dir']}/f1.jpg"], count=kw["frame_count"]),
        )
        mcp_result = video_release_checkpoint(str(video), output_dir=str(tmp_path / "mcp_review"))
        assert mcp_result["thumbnail"] == raw_frame

    def test_validation_precedence_preserved_before_output_alias_conflict(self, editor):
        with pytest.raises(MCPVideoError) as empty_exc:
            editor.pipeline([], output_path="a.mp4", output="b.mp4")
        assert empty_exc.value.code == "empty_pipeline"

        with pytest.raises(MCPVideoError) as wrong_name_exc:
            editor.create_from_images(inputs=["a.png"], output_path="a.mp4", output="b.mp4")
        assert wrong_name_exc.value.code == "wrong_parameter_name"

        with pytest.raises(MCPVideoError) as ambiguous_exc:
            editor.create_from_images(images=["a.png"], output_path="a.mp4", output="b.mp4")
        assert ambiguous_exc.value.code == "ambiguous_parameter"
