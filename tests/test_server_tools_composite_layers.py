"""Tests for the composite-layers MCP tool wrapper."""

from __future__ import annotations

import json

from mcp_video.server_tools_advanced import video_composite_layers


def test_video_composite_layers_returns_structured_error_for_missing_spec():
    result = video_composite_layers("/definitely/missing/layers.json")

    assert result["success"] is False
    assert result["error"]["code"] == "invalid_input"


def test_video_composite_layers_surfaces_blend_geometry_error(tmp_path):
    spec = {
        "canvas": {"width": 64, "height": 64, "background": "#000000", "fps": 5, "duration": 0.5},
        "layers": [
            {"id": "base", "type": "solid", "color": "#204060"},
            {"id": "tint", "type": "solid", "color": "#a0c0e0", "blend": "multiply", "position": {"x": 8, "y": 8}},
        ],
    }
    spec_path = tmp_path / "layers.json"
    spec_path.write_text(json.dumps(spec), encoding="utf-8")

    result = video_composite_layers(str(spec_path), output_path=str(tmp_path / "out.mp4"))

    assert result["success"] is False
    assert result["error"]["code"] == "unsupported_blend_geometry"
