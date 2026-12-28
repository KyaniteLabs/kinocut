"""The time-based silence cut runs as long as its picture, not as long as its container."""

from __future__ import annotations

import array
import subprocess
import wave
from pathlib import Path

import pytest

from kinocut.ai_engine import silence
from kinocut.defaults import DEFAULT_FFMPEG_TIMEOUT

AUDIO_TOLERANCE = 0.1  # seconds: an AAC frame is 21 ms and the cut ends on the picture's last frame


def _run(command: list[str]) -> None:
    subprocess.run(command, check=True, capture_output=True, text=True, timeout=DEFAULT_FFMPEG_TIMEOUT)


def _clip(path: Path, *, picture: float, sound: float, variable_rate: bool = False) -> Path:
    """A clip with ``picture`` seconds of picture beside ``sound`` seconds of tone: no silence anywhere."""
    command = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=size=160x90:rate=25:duration={picture}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:sample_rate=48000:duration={sound}",
    ]
    if variable_rate:
        # three frames are dropped, so the average rate no longer equals the nominal one
        command += ["-vf", "select='not(eq(n\\,5)+eq(n\\,6)+eq(n\\,13))'", "-fps_mode", "vfr"]
    command += [
        "-map",
        "0:v",
        "-map",
        "1:a",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        str(path),
    ]
    _run(command)
    return path


def _streams(path: Path) -> tuple[dict, dict]:
    raw = subprocess.run(
        ["ffprobe", "-v", "quiet", "-count_frames", "-print_format", "json", "-show_streams", str(path)],
        check=True,
        capture_output=True,
        text=True,
        timeout=DEFAULT_FFMPEG_TIMEOUT,
    ).stdout
    import json

    streams = json.loads(raw)["streams"]
    video = next(stream for stream in streams if stream["codec_type"] == "video")
    audio = next(stream for stream in streams if stream["codec_type"] == "audio")
    return video, audio


def _peak(path: Path) -> int:
    """The loudest sample of the output's audio, as an int16 magnitude."""
    pcm = path.with_name(path.name + ".wav")
    _run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(path),
            "-map",
            "0:a:0",
            "-ac",
            "1",
            "-ar",
            "48000",
            "-c:a",
            "pcm_s16le",
            str(pcm),
        ]
    )
    with wave.open(str(pcm)) as handle:
        samples = array.array("h")
        samples.frombytes(handle.readframes(handle.getnframes()))
    pcm.unlink()
    return max(abs(sample) for sample in samples)


@pytest.mark.parametrize("variable_rate", [False, True], ids=["constant-rate", "variable-rate"])
def test_sound_that_outlasts_the_picture_ends_with_it(tmp_path: Path, variable_rate: bool) -> None:
    clip = _clip(tmp_path / "clip.mp4", picture=1.0, sound=3.0, variable_rate=variable_rate)
    source_video, source_audio = _streams(clip)
    assert float(source_audio["duration"]) > 2.9, "the fixture must carry sound well past its picture"

    output = tmp_path / "cut.mp4"
    silence.ai_remove_silence(str(clip), str(output), silence_threshold=-50, min_silence_duration=0.3, keep_margin=0.1)

    video, audio = _streams(output)
    if not variable_rate:
        assert int(video["nb_read_frames"]) == int(source_video["nb_read_frames"]), "no frame is removed"
    assert abs(float(video["duration"]) - float(source_video["duration"])) <= AUDIO_TOLERANCE
    assert abs(float(audio["duration"]) - float(video["duration"])) <= AUDIO_TOLERANCE
    assert _peak(output) > 3000, "the cut keeps its sound"
