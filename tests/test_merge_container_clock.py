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

from kinocut.engine_media_timeline import _picture_extent
from kinocut.engine_merge import _first_audio_leaves_the_picture_end, _leaves_the_picture_clock, merge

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


def _pcm_matroska_clip(path: Path, *, seconds: float = 2.0, block_seconds: float = 0.1) -> Path:
    """A Matroska clip whose picture and PCM track end together, in long blocks.

    ``aevalsrc``'s ``n`` makes the muxer write one whole block per packet — a tenth of a
    second here — so the track's last packet opens before the bounded read window around
    the picture's end, and only its duration can place where the sound really stops.
    """
    samples = int(block_seconds * 48000)
    _run(
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=s=128x80:r=25:d={seconds:g}",
        "-f",
        "lavfi",
        "-i",
        f"aevalsrc=0.5:s=48000:n={samples}:d={seconds:g}",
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
        str(path),
    )
    return path


def _assert_four_seconds(output: Path, name: str) -> None:
    found = _stream_durations(output)
    for kind, duration in found.items():
        assert abs(duration - 4.0) <= DURATION_TOLERANCE, f"{name}: {kind} must hold four seconds, got {duration}"


def _subtitle_track(path: Path, seconds: float) -> Path:
    """An SRT whose single cue closes *seconds* in, so a Matroska container reports that extent."""
    hours, rest = divmod(seconds, 3600.0)
    minutes, secs = divmod(rest, 60.0)
    path.write_text(
        f"1\n00:00:00,000 --> {int(hours):02d}:{int(minutes):02d}:{int(secs):02d},000\nhello\n\n",
        encoding="utf-8",
    )
    return path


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


def test_a_video_only_container_that_outlasts_the_picture_normalizes(tmp_path: Path) -> None:
    """Two seconds of picture with subtitles that run four seconds, merged twice.

    There is no audio stream, so the container check never ran and each copy advanced the
    join's clock by the container's four seconds: the merged picture ran six seconds with
    a two-second hole in the middle, where the same clip with audio merged to four.
    """
    clip = tmp_path / "silent-sub.mkv"
    _run(
        "-i",
        str(_picture(tmp_path / "silent-picture")),
        "-i",
        str(_subtitle_track(tmp_path / "silent.srt", 4.0)),
        "-map",
        "0:v",
        "-map",
        "1:s",
        "-c:v",
        "copy",
        "-c:s",
        "srt",
        str(clip),
    )
    assert _leaves_the_picture_clock(str(clip)), (
        "a container past the picture's end must leave the picture clock even without audio"
    )
    output = _merge_two_copies(clip, tmp_path, "silent-sub")
    _assert_four_seconds(output, "silent-sub")


def test_a_matched_pcm_matroska_clip_still_passes_through_without_a_render(tmp_path: Path) -> None:
    """A Matroska clip whose PCM track ends with the picture, one tenth-second block at a time.

    The track's last packet opens at 1.900 s — before the bounded read window at 1.950 s —
    and closes at the picture's 2.000 s. Judged by its start the clip normalized to a
    re-render; judged by its end it stays a stream copy with the input's codec and rate.
    """
    clip = _pcm_matroska_clip(tmp_path / "matched-pcm.mkv")
    assert not _leaves_the_picture_clock(str(clip)), "a matched clip sits on one clock"
    output = _merge_two_copies(clip, tmp_path, "matched-pcm-mkv")
    streams = _probe(output)["streams"]
    video = next(stream for stream in streams if stream["codec_type"] == "video")
    audio = next(stream for stream in streams if stream["codec_type"] == "audio")
    assert video["codec_name"] == "h264" and video["r_frame_rate"] == "25/1", (
        f"the join must keep the input's picture codec and rate, got {video['codec_name']} {video['r_frame_rate']}"
    )
    assert audio["codec_name"] == "pcm_s16le" and audio["sample_rate"] == "48000", (
        f"the join must keep the input's sound codec and rate, got {audio['codec_name']} {audio['sample_rate']}"
    )
    _assert_four_seconds(output, "matched-pcm-mkv")


def test_a_packet_that_ends_after_the_picture_is_judged_by_its_end(tmp_path: Path) -> None:
    """The bounded read judges the last packet by where it closes, never by where it opens."""
    clip = _pcm_matroska_clip(tmp_path / "blocky.mkv")
    picture_start, picture_extent = _picture_extent(str(clip), _probe(clip))
    assert not _first_audio_leaves_the_picture_end(str(clip), picture_start + picture_extent), (
        "sound that closes at the picture's end stays on the picture clock"
    )
    assert _first_audio_leaves_the_picture_end(str(clip), picture_start + picture_extent - 0.2), (
        "sound that keeps going past the picture's end still leaves the picture clock"
    )
