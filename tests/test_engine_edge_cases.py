"""Tests for engine edge cases that raise errors or handle special inputs."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from mcp_video.errors import MCPVideoError


class TestEngineResizeEdgeCases:
    def test_zero_dimensions_raises(self, tmp_path):
        from mcp_video.engine_resize import resize

        mock_info = SimpleNamespace(width=0, height=0, duration=1.0, resolution="0x0")
        with (
            patch("mcp_video.engine_resize.probe", return_value=mock_info),
            patch("mcp_video.engine_resize._validate_input_path", return_value=str(tmp_path / "v.mp4")),
            pytest.raises(MCPVideoError, match="zero dimensions"),
        ):
            resize(str(tmp_path / "v.mp4"))

    def test_unknown_aspect_ratio_raises(self, tmp_path):
        from mcp_video.engine_resize import resize

        mock_info = SimpleNamespace(
            width=640, height=480, duration=1.0, resolution="640x480", size_mb=1.0, format="mp4"
        )
        with (
            patch("mcp_video.engine_resize.probe", return_value=mock_info),
            patch("mcp_video.engine_resize._validate_input_path", return_value=str(tmp_path / "v.mp4")),
            pytest.raises(MCPVideoError, match="Unknown aspect ratio"),
        ):
            resize(str(tmp_path / "v.mp4"), aspect_ratio="99:1")


class TestEnginePreviewScale:
    def test_scale_factor_too_small(self, tmp_path):
        from mcp_video.engine_preview import preview

        with (
            patch("mcp_video.engine_preview._validate_input_path", return_value=str(tmp_path / "v.mp4")),
            pytest.raises(MCPVideoError, match="scale_factor"),
        ):
            preview(str(tmp_path / "v.mp4"), scale_factor=0)
