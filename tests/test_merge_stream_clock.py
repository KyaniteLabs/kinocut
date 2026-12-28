"""A merge that must normalize its clips keeps each clip's sound with its frames, however its streams start."""

from __future__ import annotations

import array
import subprocess
import wave
from pathlib import Path

import pytest

from kinocut.engine_merge import merge

RATE = 48000
SYNC_TOLERANCE = 0.06  # a merge lands its first clip's sound some 20 ms late on FFmpeg 9 and 40 ms on 6,
# as it did before; the defect guarded against is 280


def _run(*args: str) -> None:
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=300,
    )


def _picture(path: Path, size: str) -> Path:
    _run(
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=size={size}:duration=2:rate=30",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        str(path),
    )
    return path


def _burst_track(path: Path, seconds: float = 2.0) -> Path:
    _run(
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=1000:duration={seconds}:sample_rate={RATE}",
        "-af",
        "volume=0:enable='not(between(t,0.5,0.6))'",
        "-c:a",
        "aac",
        str(path),
    )
    return path


def _clip(picture: Path, track: Path, path: Path, *, audio_start: float = 0.0, video_start: float = 0.0) -> Path:
    """Copy a picture and a track into one file; either may start late."""
    command: list[str] = []
    if video_start:
        command += ["-itsoffset", str(video_start)]
    command += ["-i", str(picture)]
    if audio_start:
        command += ["-itsoffset", str(audio_start)]
    _run(*command, "-i", str(track), "-map", "0:v", "-map", "1:a", "-c", "copy", str(path))
    return path


def _burst_position(path: Path) -> float | None:
    """Where the 1 kHz burst begins, counted from the file's first audio sample."""
    pcm = path.with_name(path.name + ".mono.wav")
    _run("-i", str(path), "-vn", "-ac", "1", "-ar", str(RATE), "-c:a", "pcm_s16le", str(pcm))
    with wave.open(str(pcm)) as handle:
        samples = array.array("h")
        samples.frombytes(handle.readframes(handle.getnframes()))
    pcm.unlink()
    return next((index / RATE for index, value in enumerate(samples) if abs(value) > 983), None)


@pytest.fixture
def clips(tmp_path: Path) -> dict[str, Path]:
    """A clip of another size, so the merge normalizes; and clips whose track or picture starts late."""
    small, large = _picture(tmp_path / "small.mp4", "160x120"), _picture(tmp_path / "large.mp4", "320x240")
    track = _burst_track(tmp_path / "burst.m4a")
    return {
        "other": large,
        "late track": _clip(small, track, tmp_path / "late-track.mp4", audio_start=0.3),
        "late picture": _clip(
            small, _burst_track(tmp_path / "burst3.m4a", 3.0), tmp_path / "late-picture.mp4", video_start=1.0
        ),
    }


def test_a_clip_whose_track_starts_late_keeps_its_place_in_a_merge(clips: dict[str, Path], tmp_path: Path) -> None:
    """The track starts 0.3 s after the first frame and carries a burst 0.512 s in, at 0.812 s on the file.

    Normalizing a clip used to restart its track at the first sample, so the burst came 0.28 s early,
    first or second in the merge.
    """
    for name, order, expected in (
        ("second", ("other", "late track"), 2.812),
        ("first", ("late track", "other"), 0.812),
    ):
        output = tmp_path / f"merged-late-track-{name}.mp4"
        merge([str(clips[clip]) for clip in order], output_path=str(output))
        found = _burst_position(output)
        assert found is not None and abs(found - expected) <= SYNC_TOLERANCE, (name, found, expected)


def test_sound_before_a_clips_first_frame_is_not_moved_onto_it(clips: dict[str, Path], tmp_path: Path) -> None:
    """The first frame sits a second after the audio starts; the burst sounds 0.49 s before that frame.

    Normalizing used to restart the track on the first frame, so the burst played over the clip's
    opening. The clip is laid out from its first frame now, and its sound is read from there.
    """
    output = tmp_path / "merged-late-picture.mp4"
    merge([str(clips["other"]), str(clips["late picture"])], output_path=str(output))
    assert _burst_position(output) is None


def _quiet_stereo_track(path: Path, seconds: float = 2.0) -> Path:
    _run(
        "-f",
        "lavfi",
        "-i",
        f"anullsrc=r={RATE}:cl=stereo:d={seconds}",
        "-c:a",
        "aac",
        "-b:a",
        "96k",
        str(path),
    )
    return path


def test_a_clip_with_two_audio_tracks_normalizes_the_measured_one(clips: dict[str, Path], tmp_path: Path) -> None:
    """A second clip whose audio 1 is stereo silence while audio 0 carries the burst, 0.3 s late.

    The normalize render let FFmpeg choose the track with more channels while the clock was
    measured from the first one, so the merged sound was the silent track and the burst vanished.
    """
    track = _burst_track(tmp_path / "burst2.m4a")
    quiet = _quiet_stereo_track(tmp_path / "quiet2.m4a")
    small = _picture(tmp_path / "small2.mp4", "160x120")
    two_tracks = tmp_path / "two-tracks.mp4"
    _run(
        "-i",
        str(small),
        "-itsoffset",
        "0.3",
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
    for name, first, expected in (
        ("second", clips["other"], 2.812),
        ("first", None, 0.812),
    ):
        order = [str(first), str(two_tracks)] if first is not None else [str(two_tracks), str(clips["other"])]
        output = tmp_path / f"merged-two-tracks-{name}.mp4"
        merge(order, output_path=str(output))
        found = _burst_position(output)
        assert found is not None and abs(found - expected) <= SYNC_TOLERANCE, (name, found, expected)
