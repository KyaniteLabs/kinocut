"""The concat demuxer advances each entry by the container's duration, so a clip whose
container outlasts its picture — a second audio track, or a Matroska track whose duration
the header does not report — merged on the wrong clock: sound and picture ran long or short
by the difference. Such clips now leave the picture clock and normalize, while matched clips
still pass through without a render.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from kinocut.engine_merge import _leaves_the_picture_clock, merge

from tests.conftest import has_ffmpeg

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="ffmpeg not available")

DURATION_TOLERANCE = 0.1  # one AAC frame of priming (~23 ms) rides on the merged audio


def _run(*args: str) -> None:
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=300,
    )


def _picture(path: Path, *, container: str = "mp4", seconds: float = 2.0) -> Path:
    _run(
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=s=128x80:r=25:d={seconds}",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        str(path.with_suffix(f".{container}")),
    )
    return path.with_suffix(f".{container}")


def _track(path: Path, seconds: float) -> Path:
    _run("-f", "lavfi", "-i", f"sine=r=48000:d={seconds}", "-c:a", "aac", str(path.with_suffix(".m4a")))
    return path.with_suffix(".m4a")


def _clip(path: Path, picture: Path, tracks: list[Path], *, container: str = "mp4") -> Path:
    command: list[str] = ["-i", str(picture)]
    for track in tracks:
        command += ["-i", str(track)]
    command += ["-map", "0:v", "-map", "1:a"]
    if len(tracks) > 1:
        command += ["-map", "2:a"]
    command += ["-c:v", "copy", "-c:a", "pcm_s16le" if container == "mkv" else "aac"]
    _run(*command, str(path))
    return path


def _probe(path: Path) -> dict:
    return json.loads(
        subprocess.run(
            ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
            check=True,
            capture_output=True,
            text=True,
            timeout=120,
        ).stdout
    )


def _stream_durations(path: Path) -> dict[str, float]:
    found = {}
    for stream in _probe(path)["streams"]:
        if stream.get("duration") is not None:
            found[stream["codec_type"]] = float(stream["duration"])
    if not found:
        found["format"] = float(_probe(path)["format"]["duration"])
    return found


def _merge_two_copies(clip: Path, tmp_path: Path, name: str) -> Path:
    output = tmp_path / f"{name}-joined{clip.suffix}"
    merge([str(clip), str(clip)], output_path=str(output))
    return output


def _assert_four_seconds(output: Path, name: str) -> None:
    found = _stream_durations(output)
    for kind, duration in found.items():
        assert abs(duration - 4.0) <= DURATION_TOLERANCE, f"{name}: {kind} must hold four seconds, got {duration}"


def _assert_stream_copy(output: Path, name: str) -> None:
    audio = next(stream for stream in _probe(output)["streams"] if stream["codec_type"] == "audio")
    assert audio["codec_name"] == "pcm_s16le", f"{name}: the join must be a stream copy, not a re-render"


def test_a_second_audio_track_that_outlasts_the_picture_normalizes(tmp_path: Path) -> None:
    """Two seconds of picture with a 2 s first audio and a 4 s second audio, merged twice.

    The container reports four seconds, so each copy advanced the clock four seconds and the
    merge ran 6 s long with sound spanning the picture-less middle.
    """
    clip = _clip(
        tmp_path / "multi.mp4",
        _picture(tmp_path / "multi-picture"),
        [_track(tmp_path / "a1", 2.0), _track(tmp_path / "a2", 4.0)],
    )
    assert _leaves_the_picture_clock(str(clip)), "a container past the picture's end must leave the picture clock"
    _assert_four_seconds(_merge_two_copies(clip, tmp_path, "multi-audio"), "multi-audio")


def test_a_matroska_track_that_outlasts_the_picture_normalizes(tmp_path: Path) -> None:
    """A two-second Matroska picture with a three-second audio track, merged twice.

    Matroska reports no audio stream duration, so the mismatch was invisible and the merge
    ran five seconds of picture.
    """
    clip = _clip(
        tmp_path / "long.mkv",
        _picture(tmp_path / "long-picture", container="mkv"),
        [_track(tmp_path / "long", 3.0)],
        container="mkv",
    )
    assert _leaves_the_picture_clock(str(clip)), "a track that outlasts the picture must leave the picture clock"
    _assert_four_seconds(_merge_two_copies(clip, tmp_path, "long-audio"), "long-audio")


def test_a_matroska_track_that_ends_before_the_picture_normalizes(tmp_path: Path) -> None:
    """A two-second Matroska picture with a one-second audio track, merged twice.

    The merge kept four seconds of picture but only two of sound, one silent clip.
    """
    clip = _clip(
        tmp_path / "short.mkv",
        _picture(tmp_path / "short-picture", container="mkv"),
        [_track(tmp_path / "short", 1.0)],
        container="mkv",
    )
    assert _leaves_the_picture_clock(str(clip)), "a track that ends early must leave the picture clock"
    _assert_four_seconds(_merge_two_copies(clip, tmp_path, "short-audio"), "short-audio")


def test_a_matched_matroska_clip_still_passes_through_without_a_render(tmp_path: Path) -> None:
    """A Matroska clip whose audio ends with the picture stays on the pass-through path.

    The bounded read around the picture's end must answer "ends with the picture" here, not
    normalize a matched clip.
    """
    clip = _clip(
        tmp_path / "matched.mkv",
        _picture(tmp_path / "matched-picture", container="mkv"),
        [_track(tmp_path / "matched", 2.0)],
        container="mkv",
    )
    assert not _leaves_the_picture_clock(str(clip)), "a matched clip sits on one clock"
    output = _merge_two_copies(clip, tmp_path, "matched-mkv")
    _assert_stream_copy(output, "matched-mkv")
    _assert_four_seconds(output, "matched-mkv")


def test_a_matched_mov_pair_still_passes_through_without_a_render(tmp_path: Path) -> None:
    """Clips with known, matching durations in the MOV family keep today's stream-copy join."""
    clip = tmp_path / "matched.mov"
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
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "pcm_s16le",
        str(clip),
    )
    assert not _leaves_the_picture_clock(str(clip)), "a matched clip sits on one clock"
    output = _merge_two_copies(clip, tmp_path, "matched-mov")
    _assert_stream_copy(output, "matched-mov")
    video = next(stream for stream in _probe(output)["streams"] if stream["codec_type"] == "video")
    assert int(video["nb_frames"]) == 100, "two 25 fps seconds per clip, frame counts kept"
    _assert_four_seconds(output, "matched-mov")
