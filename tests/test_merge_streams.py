"""A merge that passes matching clips through still joins the streams its clock was measured from."""

from __future__ import annotations

import array
import json
import subprocess
import wave
from pathlib import Path

import pytest

from kinocut.engine_merge import merge
from tests.test_merge_stream_clock import (
    RATE,
    SYNC_TOLERANCE,
    _burst_position,
    _burst_track,
    _clip,
    _picture,
    _quiet_stereo_track,
    _run,
)

FRAME_TOLERANCE = 0.04  # one frame at 25 fps; the defect loses exactly the last one
TAIL_TOLERANCE = 0.08  # the restamp render's AAC tail runs at most ~63 ms past the picture, measured


def _streams(path: Path, codec_type: str) -> list[dict]:
    data = json.loads(
        subprocess.run(
            ["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)],
            capture_output=True,
            text=True,
            check=True,
            timeout=300,
        ).stdout
    )
    return [s for s in data["streams"] if s["codec_type"] == codec_type]


def _rate_clip(path: Path, frames: int) -> Path:
    """A 25 fps H.264/AAC MP4 clip of exactly *frames* frames."""
    _run(
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=160x120:rate=25",
        "-f",
        "lavfi",
        "-i",
        "anullsrc=r=48000:cl=stereo",
        "-frames:v",
        str(frames),
        "-shortest",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-c:a",
        "aac",
        str(path),
    )
    return path


def _decodable_picture(path: Path) -> tuple[int, float]:
    """Frames a player actually gets from the video stream, and its duration."""
    data = json.loads(
        subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-count_frames",
                "-show_entries",
                "stream=nb_read_frames,duration",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=300,
        ).stdout
    )
    video = data["streams"][0]
    return int(video["nb_read_frames"]), float(video["duration"])


def _loud_between(path: Path, start: float, end: float) -> bool:
    """Whether any loud sample sounds between *start* and *end* seconds of the file's audio."""
    pcm = path.with_name(path.name + ".loud.wav")
    _run("-i", str(path), "-vn", "-ac", "1", "-ar", str(RATE), "-c:a", "pcm_s16le", str(pcm))
    try:
        with wave.open(str(pcm)) as handle:
            samples = array.array("h")
            samples.frombytes(handle.readframes(handle.getnframes()))
    finally:
        pcm.unlink()
    window = samples[round(start * RATE) : round(end * RATE)]
    return any(abs(value) > 983 for value in window)


def test_a_merge_keeps_the_measured_audio_of_a_two_track_clip(tmp_path: Path) -> None:
    """A clip whose first audio track carries the burst and second a stereo silence, merged with itself.

    The concat commands named no streams, so FFmpeg chose the stereo track by its channel
    count: the merged default stream was silence where the dialogue is.
    """
    track = _burst_track(tmp_path / "burst.m4a")
    quiet = _quiet_stereo_track(tmp_path / "quiet.m4a")
    small = _picture(tmp_path / "small.mp4", "160x120")
    two_tracks = tmp_path / "two-tracks.mp4"
    _run(
        "-i",
        str(small),
        "-i",
        str(track),
        "-i",
        str(quiet),
        "-map",
        "0:v",
        "-map",
        "1:a",
        "-map",
        "2:a",
        "-c:v",
        "copy",
        "-c:a",
        "aac",
        str(two_tracks),
    )
    output = tmp_path / "merged-two-tracks.mp4"
    merge([str(two_tracks)] * 2, output_path=str(output))
    audio = _streams(output, "audio")
    assert len(audio) == 1, audio
    found = _burst_position(output)
    assert found is not None and abs(found - 0.5) <= SYNC_TOLERANCE, found


@pytest.mark.parametrize("video_start", [1.0, 0.6])
def test_a_merge_keeps_a_clip_whose_picture_starts_late_at_its_picture_length(
    tmp_path: Path, video_start: float
) -> None:
    """A clip whose picture starts deep inside a 3.0 s track, merged with itself.

    Passing it through the concat demuxer came out as 5.0 s of video beside 6.02 s of
    audio, with the pre-picture burst sounding at 0.533 s. Normalizing lays each copy out
    from its first frame with exactly that much sound beside it: 4.0 s of both, and the
    burst gone — at most a frame's tail of it survives the trim and the merge's own ~20 ms
    AAC lateness, well inside the first tenth of a second.
    """
    track = _burst_track(tmp_path / f"burst-{video_start}.m4a", 3.0)
    small = _picture(tmp_path / f"small-{video_start}.mp4", "160x120")
    late = _clip(small, track, tmp_path / f"late-{video_start}.mp4", video_start=video_start)
    output = tmp_path / f"merged-late-{video_start}.mp4"
    merge([str(late)] * 2, output_path=str(output))
    video, audio = _streams(output, "video")[0], _streams(output, "audio")[0]
    assert abs(float(video["duration"]) - 4.0) <= SYNC_TOLERANCE, video["duration"]
    assert abs(float(audio["duration"]) - float(video["duration"])) <= TAIL_TOLERANCE, audio["duration"]
    assert not _loud_between(output, 0.1, 1.9), "the pre-picture burst sounds inside the clip's picture"


def test_a_merge_of_constant_rate_clips_keeps_the_last_frame(tmp_path: Path) -> None:
    """Two 25 fps H.264/AAC clips (30 and 40 frames) merge to every one of their 70 frames.

    On FFmpeg 7.1 the restamp render handed the muxer frames with no duration and the MP4
    muxer dropped the final sample: 69 decodable frames beside a 2.76 s picture.
    """
    first = _rate_clip(tmp_path / "a.mp4", 30)
    second = _rate_clip(tmp_path / "b.mp4", 40)
    output = tmp_path / "merged-25fps.mp4"
    merge([str(first), str(second)], output_path=str(output))
    frames, duration = _decodable_picture(output)
    assert frames == 70, frames
    assert abs(duration - 2.8) <= FRAME_TOLERANCE, duration
