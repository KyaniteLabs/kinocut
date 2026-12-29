"""A failed concat probe leaves the audio topology unknown, not video-only.

``_concat_needs_restamp`` used to answer ``has_audio=False`` when its probe failed, and the
explicit stream maps then wrote a merge with no audio at all. Unknown now falls back to
FFmpeg's default stream selection, the way the join worked before the explicit maps.
"""

from __future__ import annotations

import contextvars
import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from kinocut import engine_merge
from kinocut import ffmpeg_helpers as fh
from kinocut.engine_merge import _concat_needs_restamp, merge
from kinocut.errors import ProcessingError

from tests.conftest import has_ffmpeg

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="ffmpeg not available")


def _run(*args: str) -> None:
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=300,
    )


def _matched_clip(path: Path) -> Path:
    """A two-second clip whose picture and audio end together (so no clock repair is wanted)."""
    _run(
        "-f",
        "lavfi",
        "-i",
        "testsrc2=s=128x80:r=25:d=2",
        "-f",
        "lavfi",
        "-i",
        "sine=r=48000:d=2",
        "-map",
        "0:v",
        "-map",
        "1:a",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-c:a",
        "aac",
        str(path),
    )
    return path


def test_a_failed_concat_probe_reports_unknown_audio(tmp_path: Path) -> None:
    """The probe failure must come back as ``has_audio=None``, never as a confident False."""
    clip = _matched_clip(tmp_path / "match.mp4")
    with patch.object(fh, "_run_ffprobe_json", side_effect=ProcessingError("ffprobe", 1, "read failed")):
        assert _concat_needs_restamp([str(clip)] * 2, use_video_duration=False) == (False, None, None)


def test_the_public_merge_still_writes_an_audio_stream(tmp_path: Path) -> None:
    """A ProcessingError at the concat probe alone must not silence the joined file."""
    clip = _matched_clip(tmp_path / "match.mp4")
    output = tmp_path / "joined.mp4"
    in_concat_probe: contextvars.ContextVar[bool] = contextvars.ContextVar("in_concat_probe", default=False)
    real_probe = fh._run_ffprobe_json
    real_check = engine_merge._concat_needs_restamp

    def faulting_probe(*args, **kwargs):
        if in_concat_probe.get():
            raise ProcessingError("ffprobe", 1, "read failed")
        return real_probe(*args, **kwargs)

    def wrapped_check(*args, **kwargs):
        token = in_concat_probe.set(True)
        try:
            return real_check(*args, **kwargs)
        finally:
            in_concat_probe.reset(token)

    with (
        patch.object(fh, "_run_ffprobe_json", faulting_probe),
        patch.object(engine_merge, "_concat_needs_restamp", wrapped_check),
    ):
        merge([str(clip), str(clip)], output_path=str(output))
    streams = json.loads(
        subprocess.run(
            ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(output)],
            check=True,
            capture_output=True,
            text=True,
            timeout=120,
        ).stdout
    )["streams"]
    kinds = sorted(stream["codec_type"] for stream in streams)
    assert kinds == ["audio", "video"], f"a failed probe must not drop the audio: {kinds}"
