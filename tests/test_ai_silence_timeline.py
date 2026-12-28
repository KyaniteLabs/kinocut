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
    """A clip with ``picture`` seconds of picture beside ``sound`` seconds of tone: no silence anywhere.

    The picture's last frame is drawn red so a cut that loses the final frame loses a visible one,
    not a frame that looks like the frame before it.
    """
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
    video_chain = ""
    if variable_rate:
        # three frames are dropped, so the average rate no longer equals the nominal one
        video_chain = "select='not(eq(n\\,5)+eq(n\\,6)+eq(n\\,13))',"
    video_chain += f"drawbox=x=0:y=0:w=iw:h=ih:color=red:t=fill:enable='gte(t,{picture}-1/25)'"
    command += ["-vf", video_chain]
    if variable_rate:
        command += ["-fps_mode", "vfr"]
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


def _last_frame_is_red(path: Path) -> bool:
    """Whether the file's last decoded video frame is the red one the fixture draws last."""
    raw = path.with_name(path.name + ".rgb")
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
            "0:v:0",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            str(raw),
        ]
    )
    data = raw.read_bytes()
    raw.unlink()
    frame = data[-160 * 90 * 3 :]
    red = green = blue = 0
    for index in range(0, len(frame), 3):
        red += frame[index]
        green += frame[index + 1]
        blue += frame[index + 2]
    pixels = len(frame) // 3
    return red / pixels > 150 and green / pixels < 60 and blue / pixels < 60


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
    assert _last_frame_is_red(output), "the cut's last decoded frame is the red one the source ends with"
    assert _peak(output) > 3000, "the cut keeps its sound"
