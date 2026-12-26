"""Deterministic full-duration motion-strip contracts (Task 7)."""

from __future__ import annotations

import hashlib

import pytest

from kinocut.aivideo.inspection.motion_strip import build_motion_strip
from kinocut.aivideo.inspection.samplers import (
    extract_sampled_frames,
    sample_decoded_timestamps,
)
from kinocut.ffmpeg_helpers import _run_ffprobe_json
from kinocut.errors import MCPVideoError
from kinocut.projectstore import open_project


def test_motion_strip_uses_all_truthful_samples_and_persists_one_tiled_image(tmp_path, sample_video):
    project = open_project(tmp_path / "project")
    samples = sample_decoded_timestamps(sample_video)
    frames = extract_sampled_frames(project, sample_video, samples)

    strip = build_motion_strip(project, frames)

    assert strip.sample_timestamps == tuple(frame.timestamp for frame in frames)
    assert strip.sample_timestamps[-1] == samples[-1].timestamp
    assert strip.artifact.kind == "motion_strip"
    output = project.root / strip.artifact.location
    assert output.is_file()
    assert output.stat().st_size > 0
    assert strip.artifact.artifact_id == "sha256:" + hashlib.sha256(output.read_bytes()).hexdigest()
    video = next(stream for stream in _run_ffprobe_json(str(output))["streams"] if stream["codec_type"] == "video")
    assert int(video["width"]) > int(video["height"])


def test_motion_strip_supports_a_single_decodable_sample(tmp_path, sample_video):
    project = open_project(tmp_path / "project")
    samples = sample_decoded_timestamps(sample_video)[:1]
    frames = extract_sampled_frames(project, sample_video, samples)

    strip = build_motion_strip(project, frames)

    assert strip.sample_timestamps == (samples[0].timestamp,)
    assert (project.root / strip.artifact.location).is_file()


def test_motion_strip_rejects_unordered_samples_before_rendering(tmp_path, sample_video):
    project = open_project(tmp_path / "project")
    frames = extract_sampled_frames(project, sample_video, sample_decoded_timestamps(sample_video))
    before = set((project.root / ".kinocut" / "artifacts").rglob("motion_strip.jpg"))

    with pytest.raises(MCPVideoError) as exc:
        build_motion_strip(project, tuple(reversed(frames)))

    after = set((project.root / ".kinocut" / "artifacts").rglob("motion_strip.jpg"))
    assert exc.value.code == "motion_strip_order"
    assert after == before
