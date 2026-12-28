"""Edges of the stream clock: missing starts, adjacent ranges, internal gaps, discarded preroll.

A stream the probe reports no start for must begin with the file, fifty adjacent one-frame ranges
must hold the same samples as the span they cover, a track with an internal gap must not have that
gap silently closed, and the picture's extent must count presented frames only. Every fixture is
built at test time and judged on sample or packet content.
"""

from __future__ import annotations

import array
import json
import subprocess
from pathlib import Path

import pytest

from kinocut.ai_engine.silence import ai_remove_silence
from kinocut.defaults import DEFAULT_FFMPEG_TIMEOUT
from kinocut.engine_edit import _frame_cut_audio_filter, frame_cut
from kinocut.engine_media_timeline import _picture_extent
from kinocut.stream_clock import _audio_clock, _audio_range_filter


def _run(command: list[str]) -> None:
    subprocess.run(command, check=True, capture_output=True, text=True, timeout=DEFAULT_FFMPEG_TIMEOUT)


def _probe(path: Path, count_frames: bool = False) -> dict:
    raw = subprocess.run(
        [
            "ffprobe",
            "-v",
            "quiet",
            *(("-count_frames",) if count_frames else ()),
            "-show_streams",
            "-show_format",
            "-print_format",
            "json",
            str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=DEFAULT_FFMPEG_TIMEOUT,
    ).stdout
    return json.loads(raw)


def _samples(path: Path, graph: str | None = None) -> array.array:
    command = ["ffmpeg", "-v", "error", "-i", str(path)]
    command += ["-filter_complex", graph, "-map", "[aout]"] if graph else ["-map", "0:a:0"]
    command += ["-ac", "1", "-f", "s16le", "-"]
    raw = subprocess.run(command, check=True, capture_output=True, timeout=DEFAULT_FFMPEG_TIMEOUT).stdout
    samples = array.array("h")
    samples.frombytes(raw)
    return samples


def _audible_edges(path: Path) -> list[tuple[float, bool]]:
    """Where the audio's loudness flips, in hundredths of a second on a 48 kHz mono decode."""
    samples = _samples(path)
    window = 480  # ten milliseconds
    loud = [max(map(abs, samples[i : i + window])) > 300 for i in range(0, len(samples), window)]
    return [(i / 100, quiet_now) for i, quiet_now in enumerate(loud) if quiet_now != (loud[i - 1] if i else False)]


def _offset_source(path: Path, suffix: str, rate: int, lead: float) -> Path:
    """A 29.97 fps picture beside a mono track that starts ``lead`` seconds after the first frame."""
    _run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-itsoffset",
            str(max(0, -lead)),
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=64x64:r=30000/1001:d=2.1",
            "-itsoffset",
            str(max(0, lead)),
            "-f",
            "lavfi",
            "-i",
            f"sine=f=780:r={rate}:d=2.5",
            "-af",
            "volume=0:enable='lt(t,0.4)'",
            *(
                ("-c:v", "ffv1", "-c:a", "pcm_s16le")
                if suffix == "mkv"
                else ("-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac")
            ),
            "-ac",
            "1",
            "-fps_mode",
            "passthrough",
            str(path),
        ]
    )
    return path


def _gapped_source(path: Path, video_codec: str, audio_codec: str) -> Path:
    """A two-second picture beside a three-second tone whose samples between 0.4 and 0.9 s are gone."""
    _run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=64x64:r=25:d=2",
            "-f",
            "lavfi",
            "-i",
            "sine=f=550:r=48000:d=3",
            "-af",
            "aselect='not(between(t,0.4,0.9))'",
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-c:v",
            video_codec,
            "-c:a",
            audio_codec,
            str(path),
        ]
    )
    return path


def _preroll_source(path: Path) -> Path:
    """A MOV whose first packets are discard-marked preroll at negative timestamps."""
    _run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=64x64:r=25:d=2",
            "-f",
            "lavfi",
            "-i",
            "sine=f=550:r=48000:d=3",
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-c:v",
            "libx264",
            "-c:a",
            "pcm_s16le",
            "-vf",
            "setpts=PTS-5",
            "-avoid_negative_ts",
            "disabled",
            "-fps_mode",
            "passthrough",
            str(path),
        ]
    )
    return path


def _presented_packets(path: Path) -> list[tuple[float, float]]:
    """The video packets a decoder presents: the ones without the discard flag."""
    raw = subprocess.run(
        [
            "ffprobe",
            "-v",
            "quiet",
            "-select_streams",
            "v:0",
            "-show_packets",
            "-show_entries",
            "packet=pts_time,duration_time,flags",
            "-of",
            "compact=p=0",
            str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
        timeout=DEFAULT_FFMPEG_TIMEOUT,
    ).stdout
    presented = []
    for line in raw.splitlines():
        fields = dict(part.split("=", 1) for part in line.strip().split("|") if "=" in part)
        if "D" not in fields.get("flags", ""):
            presented.append((float(fields["pts_time"]), float(fields["duration_time"])))
    return presented


# --- finding: a missing stream start counts as zero, not as the file's start ----------------------


@pytest.mark.parametrize(
    ("metadata", "expected"),
    [
        (
            {
                "format": {"start_time": "1.4"},
                "streams": [
                    {"codec_type": "video", "start_time": None},
                    {"codec_type": "audio", "start_time": "1.7", "sample_rate": 44100},
                ],
            },
            (0, 300000, 44100),
        ),
        (
            {
                "format": {"start_time": "1.4"},
                "streams": [
                    {"codec_type": "video", "start_time": "1.7"},
                    {"codec_type": "audio", "start_time": None, "sample_rate": 44100},
                ],
            },
            (300000, -300000, 44100),
        ),
        (
            {
                "format": {"start_time": "1.4"},
                "streams": [
                    {"codec_type": "video", "start_time": None},
                    {"codec_type": "audio", "start_time": None, "sample_rate": 44100},
                ],
            },
            (0, 0, 44100),
        ),
    ],
    ids=["audio-reported", "video-reported", "neither-reported"],
)
def test_a_stream_without_a_reported_start_starts_with_the_file(metadata: dict, expected: tuple) -> None:
    assert _audio_clock(metadata) == expected


# --- finding: fifty adjacent one-frame ranges are not the same audio as one span ------------------


@pytest.mark.parametrize(
    ("suffix", "rate", "lead"),
    [("mp4", 44100, 0.303), ("mkv", 44100, 0.303), ("mkv", 44100, 0.305), ("mp4", 44100, -0.3)],
    ids=["mp4-late", "mkv-late", "mkv-later", "mp4-early"],
)
def test_fifty_one_frame_ranges_hold_the_spans_samples(tmp_path: Path, suffix: str, rate: int, lead: float) -> None:
    source = _offset_source(tmp_path / f"late.{suffix}", suffix, rate, lead)
    clock = _audio_clock(_probe(source))
    span = _samples(source, _frame_cut_audio_filter([[0, 50]], 30000, 1001, 0, None, clock))
    parts = _samples(source, _frame_cut_audio_filter([[i, i + 1] for i in range(50)], 30000, 1001, 0, None, clock))
    assert len(parts) == len(span)
    differing = sum(value != span_value for value, span_value in zip(parts, span, strict=True))
    if suffix == "mkv":
        assert differing == 0, f"{differing} of {len(span)} sample values differ from the span they cover"
    else:
        # FFmpeg's float AAC decoder rounds the half-way sample at a concat seam differently on
        # each pinned version; the audit measured one such value on untouched code as well.
        assert differing <= 2 and all(
            abs(value - span_value) <= 1 for value, span_value in zip(parts, span, strict=True)
        ), f"{differing} of {len(span)} sample values differ from the span they cover"


# --- finding: an internal gap in the audio track is closed by the render --------------------------


def _assert_gap_kept(edges: list[tuple[float, bool]]) -> None:
    """The tone plays to 0.4 s, stays silent to 0.9 s, and holds to the picture's end at 2.0 s.

    FFmpeg 6.1 and 7.1 hand back the AAC encoder's padded priming frame, so a cut may end with one
    quiet ten-millisecond window at 2.0 s; nothing else may follow.
    """
    assert edges[0] == (0.0, True), edges
    assert edges[1][1] is False and 0.35 <= edges[1][0] <= 0.45, f"the tone must keep playing to 0.4 s: {edges}"
    assert edges[2][1] is True and 0.85 <= edges[2][0] <= 0.95, f"the tone must resume at 0.9 s: {edges}"
    assert edges[3:] in ([], [(2.0, False)]), f"nothing but the picture's end may follow the tone: {edges}"


@pytest.mark.parametrize(
    ("video_codec", "audio_codec"),
    [("ffv1", "pcm_s16le"), ("libx264", "aac")],
    ids=["pcm-matroska", "aac-mp4"],
)
def test_a_frame_cut_keeps_an_internal_gap_and_later_sound_keeps_its_place(
    tmp_path: Path, video_codec: str, audio_codec: str
) -> None:
    source = _gapped_source(tmp_path / "gap.mkv", video_codec, audio_codec)
    output = tmp_path / "gapcut.mp4"
    frame_cut(str(source), [[0, 50]], 25, 1, None, output_path=str(output))
    _assert_gap_kept(_audible_edges(output))


@pytest.mark.parametrize(
    ("video_codec", "audio_codec"),
    [("ffv1", "pcm_s16le"), ("libx264", "aac")],
    ids=["pcm-matroska", "aac-mp4"],
)
def test_the_silence_cut_keeps_an_internal_gap_and_later_sound_keeps_its_place(
    tmp_path: Path, video_codec: str, audio_codec: str
) -> None:
    source = _gapped_source(tmp_path / "gap.mkv", video_codec, audio_codec)
    output = tmp_path / "gapsil.mp4"
    ai_remove_silence(str(source), str(output), silence_threshold=-50, min_silence_duration=0.6, keep_margin=0)
    _assert_gap_kept(_audible_edges(output))


def test_a_continuous_track_passes_through_the_range_filter_unchanged(tmp_path: Path) -> None:
    """The gap repair must leave a continuous track sample-for-sample identical."""
    source = tmp_path / "cont.mkv"
    _run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=64x64:r=25:d=2",
            "-f",
            "lavfi",
            "-i",
            "sine=f=550:r=48000:d=3",
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-c:v",
            "ffv1",
            "-c:a",
            "pcm_s16le",
            str(source),
        ]
    )
    clock = _audio_clock(_probe(source))
    raw = _samples(source)
    through = _samples(source, _frame_cut_audio_filter([[0, 50]], 25, 1, 0, None, clock))
    assert len(through) == 96000
    assert through == raw[: len(through)]


def test_the_window_keeps_its_length_when_the_render_writes_another_sample_rate(tmp_path: Path) -> None:
    """The repair must keep the track's rate, or a render writing another one misreads every sample count.

    A merge normalizes its clips to 44.1 kHz. The repair is the first filter that can convert, so
    FFmpeg had it convert a 48 kHz track right there; the window's 96,000 samples then counted at
    44.1 kHz and came out 2.177 s long beside 2.0 s of picture.
    """
    source = tmp_path / "rate.mkv"
    _run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=64x64:r=25:d=2",
            "-f",
            "lavfi",
            "-i",
            "sine=f=550:r=48000:d=3",
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-c:v",
            "ffv1",
            "-c:a",
            "pcm_s16le",
            str(source),
        ]
    )
    _, lead, rate = _audio_clock(_probe(source))
    window = f"asetpts=PTS-STARTPTS,{_audio_range_filter(0, 2_000_000, lead, rate)}"
    rendered = tmp_path / "rate.wav"
    _run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            str(source),
            "-map",
            "0:a:0",
            "-af",
            window,
            "-ar",
            "44100",
            "-c:a",
            "pcm_s16le",
            str(rendered),
        ]
    )
    samples = _samples(rendered)
    assert abs(len(samples) - 88_200) <= 1, f"2.0 s at 44.1 kHz is 88,200 samples, got {len(samples)}"


# --- finding: negative timestamps defeat the picture's length -------------------------------------


def test_the_picture_starts_at_its_first_presented_frame(tmp_path: Path) -> None:
    source = _preroll_source(tmp_path / "preroll.mov")
    presented = _presented_packets(source)
    first = min(pts for pts, _ in presented)
    last_end = max(pts + width for pts, width in presented)
    assert first == 0.0, "the fixture must present its first packet at zero"
    start, duration = _picture_extent(str(source), _probe(source))
    assert (start, duration) == pytest.approx((first, last_end - first), abs=0.01)


def test_a_cut_of_discarded_preroll_ends_with_its_picture(tmp_path: Path) -> None:
    source = _preroll_source(tmp_path / "preroll.mov")
    presented = _presented_packets(source)
    output = tmp_path / "prerollcut.mp4"
    ai_remove_silence(str(source), str(output), silence_threshold=-50, min_silence_duration=0.6, keep_margin=0)
    streams = _probe(output, count_frames=True)["streams"]
    video = next(stream for stream in streams if stream["codec_type"] == "video")
    audio = next(stream for stream in streams if stream["codec_type"] == "audio")
    assert int(video["nb_read_frames"]) == len(presented), "every presented frame is kept, none besides"
    assert abs(float(audio["duration"]) - float(video["duration"])) <= 0.1, "the audio ends with the picture"
