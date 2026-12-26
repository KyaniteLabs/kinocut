"""Tests for mcp_video/server_tools_media.py — thumbnail, preview, crop, and related tools."""

from __future__ import annotations

import os

import pytest

from kinocut.errors import FFprobeNotFoundError
from mcp_video.server_tools_media import (
    video_crop,
    video_edit,
    video_export,
    video_extract_audio,
    video_fade,
    video_preview,
    video_rotate,
    video_storyboard,
    video_subtitles,
    video_template_preview,
    video_watermark,
)


# ---------------------------------------------------------------------------
# video_thumbnail
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# video_preview
# ---------------------------------------------------------------------------


class TestVideoPreview:
    def test_rejects_scale_factor_one(self, sample_video):
        result = video_preview(sample_video, scale_factor=1)
        assert result["success"] is False

    def test_rejects_scale_factor_above_max(self, sample_video):
        result = video_preview(sample_video, scale_factor=17)
        assert result["success"] is False

    @pytest.mark.slow
    def test_preview_is_lower_resolution(self, sample_video, tmp_path):
        from mcp_video.engine_probe import probe

        out = str(tmp_path / "preview_res.mp4")
        result = video_preview(sample_video, output_path=out, scale_factor=4)
        assert result["success"] is True
        info = probe(result["output_path"])
        # The engine clamps previews to a 320x240 floor: 640/4=160 -> 320.
        assert info.width == 320
        assert info.height == 240


# ---------------------------------------------------------------------------
# video_storyboard
# ---------------------------------------------------------------------------


class TestVideoStoryboard:
    def test_rejects_frame_count_zero(self, sample_video):
        result = video_storyboard(sample_video, frame_count=0)
        assert result["success"] is False


# ---------------------------------------------------------------------------
# video_subtitles
# ---------------------------------------------------------------------------


class TestVideoSubtitles:
    def test_rejects_nonexistent_subtitle(self, sample_video):
        result = video_subtitles(sample_video, subtitle_path="/nonexistent/subs.srt")
        assert result["success"] is False

    @pytest.mark.slow
    def test_burns_srt_subtitles(self, sample_video, sample_srt, tmp_path):
        out = str(tmp_path / "subbed.mp4")
        result = video_subtitles(sample_video, subtitle_path=sample_srt, output_path=out)
        assert result["success"] is True
        assert os.path.isfile(result["output_path"])


# ---------------------------------------------------------------------------
# video_watermark
# ---------------------------------------------------------------------------


class TestVideoWatermark:
    def test_rejects_nonexistent_image(self, sample_video):
        result = video_watermark(sample_video, image_path="/nonexistent/logo.png")
        assert result["success"] is False

    def test_rejects_opacity_above_one(self, sample_video, sample_watermark_png):
        result = video_watermark(sample_video, image_path=sample_watermark_png, opacity=1.5)
        assert result["success"] is False

    def test_rejects_negative_margin(self, sample_video, sample_watermark_png):
        result = video_watermark(sample_video, image_path=sample_watermark_png, margin=-1)
        assert result["success"] is False

    @pytest.mark.slow
    def test_success(self, sample_video, sample_watermark_png, tmp_path):
        out = str(tmp_path / "watermarked.mp4")
        result = video_watermark(sample_video, image_path=sample_watermark_png, output_path=out)
        assert result["success"] is True
        assert os.path.isfile(result["output_path"])


# ---------------------------------------------------------------------------
# video_export
# ---------------------------------------------------------------------------


class TestVideoExport:
    def test_rejects_invalid_format(self, sample_video):
        result = video_export(sample_video, format="avi")
        assert result["success"] is False


# ---------------------------------------------------------------------------
# video_crop
# ---------------------------------------------------------------------------


class TestVideoCrop:
    @pytest.mark.slow
    def test_crop_by_dimensions(self, sample_video, tmp_path):
        from mcp_video.engine_probe import probe

        out = str(tmp_path / "cropped.mp4")
        result = video_crop(sample_video, width=320, height=240, output_path=out)
        assert result["success"] is True
        assert os.path.isfile(result["output_path"])
        info = probe(result["output_path"])
        assert info.width == 320
        assert info.height == 240

    @pytest.mark.slow
    def test_crop_by_percent(self, sample_video, tmp_path):
        from mcp_video.engine_probe import probe

        out = str(tmp_path / "cropped_pct.mp4")
        result = video_crop(sample_video, crop_percent=50, output_path=out)
        assert result["success"] is True
        assert os.path.isfile(result["output_path"])
        info = probe(result["output_path"])
        assert info.width == 320
        assert info.height == 240


# ---------------------------------------------------------------------------
# video_rotate
# ---------------------------------------------------------------------------


class TestVideoRotate:
    @pytest.mark.slow
    def test_rotate_90(self, sample_video, tmp_path):
        from mcp_video.engine_probe import probe

        out = str(tmp_path / "rotated.mp4")
        result = video_rotate(sample_video, angle=90, output_path=out)
        assert result["success"] is True
        assert os.path.isfile(result["output_path"])
        info = probe(result["output_path"])
        # After 90-degree rotation: width and height are swapped
        assert info.width == 480
        assert info.height == 640

    @pytest.mark.slow
    def test_flip_horizontal(self, sample_video, tmp_path):
        out = str(tmp_path / "flipped.mp4")
        result = video_rotate(sample_video, angle=0, flip_horizontal=True, output_path=out)
        assert result["success"] is True
        assert os.path.isfile(result["output_path"])


# ---------------------------------------------------------------------------
# video_fade
# ---------------------------------------------------------------------------


class TestVideoFade:
    def test_rejects_negative_fade_in(self, sample_video):
        result = video_fade(sample_video, fade_in=-0.5)
        assert result["success"] is False

    @pytest.mark.slow
    def test_fade_in_and_out(self, sample_video, tmp_path):
        out = str(tmp_path / "faded.mp4")
        result = video_fade(sample_video, fade_in=0.5, fade_out=0.5, output_path=out)
        assert result["success"] is True
        assert os.path.isfile(result["output_path"])


# ---------------------------------------------------------------------------
# video_edit (timeline)
# ---------------------------------------------------------------------------


class TestVideoEdit:
    def test_rejects_invalid_type(self):
        result = video_edit(42)  # not a dict or str
        assert result["success"] is False

    def test_rejects_invalid_json_string(self):
        result = video_edit("{not valid json}")
        assert result["success"] is False


# ---------------------------------------------------------------------------
# video_template_preview
# ---------------------------------------------------------------------------


class TestVideoTemplatePreview:
    @pytest.mark.parametrize(
        ("duration", "probe_duration", "expected", "source", "probe_calls"),
        [(None, None, 10.0, "default_after_probe_failure", 1), (4.0, None, 4.0, "override", 0)],
    )
    def test_reports_duration_source(
        self, tmp_path, monkeypatch, duration, probe_duration, expected, source, probe_calls
    ):
        input_path = tmp_path / "video.mp4"
        input_path.touch()
        calls = []

        def probe(path):
            calls.append(path)
            if probe_duration is None:
                raise FFprobeNotFoundError()
            return probe_duration

        monkeypatch.setattr("kinocut.server_tools_media._get_video_duration", probe)

        result = video_template_preview("tiktok", input_path=str(input_path), duration=duration)

        assert result["success"] is True
        assert result["estimated_duration"] == expected
        assert result["duration_source"] == source
        assert len(calls) == probe_calls


# ---------------------------------------------------------------------------
# video_extract_audio
# ---------------------------------------------------------------------------


class TestVideoExtractAudio:
    def test_rejects_invalid_format(self, sample_video):
        result = video_extract_audio(sample_video, format="xyz")
        assert result["success"] is False
