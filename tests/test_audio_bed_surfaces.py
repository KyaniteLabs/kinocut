"""Public MCP, Python, and CLI parity for the audio-bed facade."""

from __future__ import annotations


def test_mcp_missing_inputs_fail_closed():
    from kinocut.server_tools_audio import video_audio_bed

    result = video_audio_bed("missing-voice.mp4", "missing-bed.wav", "out.mp4")
    assert result["success"] is False
    assert result["error"]["code"]
