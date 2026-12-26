"""Public MCP, Python, and CLI parity for the audio-bed facade."""

from __future__ import annotations

import argparse

APPROVED = (
    "loop",
    "loop_crossfade",
    "fade_in",
    "fade_out",
    "target_lufs",
    "duck_threshold",
    "duck_ratio",
    "duck_attack",
    "duck_release",
    "music_volume",
    "save_receipt",
)
FORBIDDEN = {"duration_policy", "duration_tolerance", "project_dir", "authorization_decision_ids"}
CUSTOM = dict(
    loop=False,
    loop_crossfade=0.5,
    fade_in=0.25,
    fade_out=1.5,
    target_lufs=-18.0,
    duck_threshold=0.05,
    duck_ratio=4.0,
    duck_attack=30.0,
    duck_release=400.0,
    music_volume=0.7,
    save_receipt="r.json",
)


def _fake(captured):
    def run(*args, **kwargs):
        captured["args"] = args
        captured.update(kwargs)
        return {"output_path": args[2], "receipt": {"operation": "audio_bed"}}

    return run


def _parse(*extra):
    from kinocut.cli.parser.audio import add_parsers

    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers()
    add_parsers(sub)
    return parser.parse_args(["audio-bed", "v.mp4", "m.wav", "-o", "o.mp4", *extra]), sub


def test_mcp_missing_inputs_fail_closed():
    from kinocut.server_tools_audio import video_audio_bed

    result = video_audio_bed("missing-voice.mp4", "missing-bed.wav", "out.mp4")
    assert result["success"] is False
    assert result["error"]["code"]
