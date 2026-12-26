"""Tests for Pydantic models — no FFmpeg needed."""

import pytest

from mcp_video.models import (
    QUALITY_PRESETS,
    VideoInfo,
    _position_coords,
    _resolve_position,
)


class TestVideoInfo:
    def test_creation_and_properties(self):
        info = VideoInfo(
            path="/tmp/video.mp4",
            duration=10.5,
            width=1920,
            height=1080,
            fps=30.0,
            codec="h264",
            audio_codec="aac",
            audio_sample_rate=44100,
            bitrate=5000000,
            size_bytes=10485760,
            format="mp4",
        )
        assert info.path == "/tmp/video.mp4"
        assert info.duration == 10.5
        assert info.resolution == "1920x1080"
        assert info.aspect_ratio == "16:9"
        assert info.size_mb == 10.0
        assert info.model_dump()["path"] == "/tmp/video.mp4"

    @pytest.mark.parametrize(
        "width,height,expected_ratio",
        [(640, 480, "4:3"), (100, 100, "1:1")],
    )
    def test_aspect_ratios(self, width, height, expected_ratio):
        info = VideoInfo(path="/tmp/v.mp4", duration=1.0, width=width, height=height, fps=30.0, codec="h264")
        assert info.aspect_ratio == expected_ratio

    def test_size_mb_rounding(self):
        info = VideoInfo(
            path="/tmp/v.mp4",
            duration=1.0,
            width=100,
            height=100,
            fps=30.0,
            codec="h264",
            size_bytes=1500000,
        )
        assert info.size_mb == 1.43


class TestPresetConstants:
    def test_quality_presets(self):
        for _level, preset in QUALITY_PRESETS.items():
            assert "crf" in preset
            assert "preset" in preset
            assert "max_height" in preset
            assert isinstance(preset["crf"], int)
            assert isinstance(preset["max_height"], int)

        crfs = [QUALITY_PRESETS[k]["crf"] for k in ["low", "medium", "high", "ultra"]]
        assert crfs == sorted(crfs, reverse=True)


class TestValidation:
    def test_position_helpers_reject_unknown_named_position(self):
        position_map = {"center": "center", "bottom-right": "bottom-right"}

        with pytest.raises(Exception, match="position must be one of"):
            _position_coords("middle-ish")

        with pytest.raises(Exception, match="position must be one of"):
            _resolve_position("middle-ish", position_map, "bottom-right")
