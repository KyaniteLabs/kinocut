"""Finish-campaign coverage: P3/P4/TE remaining surfaces."""

from __future__ import annotations

from pathlib import Path

import pytest

from kinocut.te import (
    frame_to_timestamp,
    generate_hook_candidates,
    plan_audiogram,
    plan_punch_zooms,
    session_open,
    session_step,
    validate_publish_spec,
)


def _minimal_ir() -> dict:
    return {
        "ir_schema_version": 1,
        "name": "demo",
        "timebase": {"numerator": 1, "denominator": 30},
        "sources": {"s1": {"path": "media/in.mp4"}},
        "nodes": [
            {
                "id": "c1",
                "kind": "clip",
                "depends_on": [],
                "inputs": {"src": "@sources.s1"},
                "params": {
                    "start": {"numerator": 0, "denominator": 1},
                    "duration": {"numerator": 30, "denominator": 1},
                },
                "output": "@outputs.final",
            }
        ],
        "outputs": {"final": {"path": "out/final.mp4"}},
    }


def test_publish_validate() -> None:
    ok = validate_publish_spec("youtube_shorts", duration_seconds=30, height=1920, width=1080)
    assert ok["verdict"] == "pass"
    bad = validate_publish_spec("youtube_shorts", duration_seconds=120, height=480, width=480)
    assert bad["blocked"] is True


def test_hooks_punch_seek_session(tmp_path: Path) -> None:
    hooks = generate_hook_candidates("agents", count=3, language="en")
    assert len(hooks["titles"]) == 3
    punch = plan_punch_zooms([1.0, 2.0])
    assert punch["event_count"] == 2
    seek = frame_to_timestamp(90, 30.0)
    assert abs(seek["seconds"] - 3.0) < 1e-6
    audio = plan_audiogram("/tmp/a.wav", chapter_marks=[0.0, 10.0])
    assert len(audio["chapters"]) == 2
    sess_dir = tmp_path / "sess"
    opened = session_open(str(sess_dir), "improve clarity")
    session_step(opened["path"], action="trim_silence", score=0.4)
    stepped2 = session_step(opened["path"], action="reframe", score=0.7)
    assert stepped2["measured_improvement"] == pytest.approx(0.3)
