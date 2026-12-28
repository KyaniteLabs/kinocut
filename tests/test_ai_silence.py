"""Focused correctness and artifact-validity tests for silence removal."""

from __future__ import annotations

import array
import hashlib
import json
import os
import subprocess
import wave
from itertools import pairwise
from pathlib import Path

import pytest

from kinocut.ai_engine import silence
from kinocut.defaults import DEFAULT_FFMPEG_TIMEOUT, DEFAULT_SILENCE_DURATION_TOLERANCE_SECONDS
from kinocut.errors import MCPVideoError, ProcessingError
from kinocut.output_policy import output_operation


def _run_media(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        check=True,
        capture_output=True,
        text=True,
        timeout=DEFAULT_FFMPEG_TIMEOUT,
    )


def _audio_source(kind: str, duration: float, frequency: int) -> str:
    if kind == "silence":
        return f"anullsrc=r=48000:cl=mono:d={duration}"
    return f"sine=frequency={frequency}:sample_rate=48000:duration={duration}"


def _make_fixture(
    output: Path,
    audio_parts: tuple[tuple[str, float], ...],
    codec_family: str,
    *,
    frame_rate: int = 10,
) -> Path:
    duration = sum(part_duration for _, part_duration in audio_parts)
    command = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=size=160x90:rate={frame_rate}:duration={duration}",
    ]
    for index, (kind, part_duration) in enumerate(audio_parts):
        command.extend(["-f", "lavfi", "-i", _audio_source(kind, part_duration, 440 + index * 110)])
    audio_inputs = "".join(f"[{index}:a]" for index in range(1, len(audio_parts) + 1))
    command.extend(
        ["-filter_complex", f"{audio_inputs}concat=n={len(audio_parts)}:v=0:a=1[a]", "-map", "0:v:0", "-map", "[a]"]
    )
    if codec_family == "av1-opus":
        command.extend(
            ["-c:v", "libaom-av1", "-cpu-used", "8", "-crf", "40", "-b:v", "0", "-c:a", "libopus", "-b:a", "64k"]
        )
    else:
        command.extend(
            [
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-crf",
                "30",
                "-sc_threshold",
                "0",
                "-c:a",
                "aac",
                "-b:a",
                "64k",
            ]
        )
    command.extend(["-g", "50", "-keyint_min", "50", "-shortest", str(output)])
    _run_media(command)
    return output


def _probe(path: Path) -> dict:
    result = _run_media(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)])
    return json.loads(result.stdout)


def _assert_decodes(path: Path) -> None:
    _run_media(["ffmpeg", "-v", "error", "-xerror", "-i", str(path), "-map", "0", "-f", "null", "-"])


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _assert_media(path: Path, expected_duration: float, suffix: str) -> None:
    info = _probe(path)
    streams = info["streams"]
    videos = [stream for stream in streams if stream.get("codec_type") == "video"]
    audios = [stream for stream in streams if stream.get("codec_type") == "audio"]
    assert len(videos) == len(audios) == 1
    assert abs(float(info["format"]["duration"]) - expected_duration) <= DEFAULT_SILENCE_DURATION_TOLERANCE_SECONDS
    if suffix in {".mp4", ".mov", ".m4v"}:
        assert videos[0]["codec_name"] == "h264"
        assert audios[0]["codec_name"] == "aac"
        assert {"mov", "mp4"} & set(info["format"]["format_name"].split(","))
    elif suffix == ".webm":
        assert "webm" in info["format"]["format_name"].split(",")
    elif suffix == ".mkv":
        assert "matroska" in info["format"]["format_name"].split(",")
    _assert_decodes(path)


@pytest.mark.parametrize(
    ("regions", "duration", "margin", "expected"),
    [
        ([(1.0, 2.0)], 3.0, 0.1, [(0.0, 1.1), (1.9, 3.0)]),
        ([(2.0, 2.1)], 5.0, 0.1, [(0.0, 5.0)]),
        ([(0.5, 1.5), (1.25, 2.0), (2.5, 3.0)], 4.0, 0.0, [(0.0, 0.5), (2.0, 2.5), (3.0, 4.0)]),
    ],
)
def test_build_keep_segments_preserves_both_margins(regions, duration, margin, expected) -> None:
    assert silence._build_keep_segments(regions, duration, margin) == expected


def test_filter_graph_reads_each_stream_from_its_first_frame() -> None:
    graph = silence._build_silence_filter_graph([(0.0, 1.25), (2.5, 3.75)])
    assert "[0:v:0]setpts=PTS-STARTPTS,trim=start=0:end=1.25,setpts=PTS-STARTPTS[v0]" in graph
    assert "[0:v:0]setpts=PTS-STARTPTS,trim=start=2.5:end=3.75,setpts=PTS-STARTPTS[v1]" in graph
    assert (
        "[0:a:0]asetpts=PTS-STARTPTS,aresample=async=1:first_pts=0:min_hard_comp=0.01:max_soft_comp=0,"
        "atrim=start=2.500000:end=3.750000,asetpts=PTS-STARTPTS,"
        "apad=whole_dur=1.250000,atrim=end=1.250000,asetpts=N/SR/TB[a1]" in graph
    )
    assert graph.endswith("[v0][a0][v1][a1]concat=n=2:v=1:a=1[vout][aout]")
    # The track starts 0.3 s after the first frame: the first segment opens with that much
    # silence, both windows are cut at rounded sample indexes from one origin (14400 samples of
    # lead) so adjacent ranges tile the source as one span, and their lengths are counted in
    # samples so no range loses the tail of its frames.
    late = silence._build_silence_filter_graph([(0.0, 1.25), (2.5, 3.75)], 0.3, 48000)
    assert (
        "atrim=start_sample=0:end_sample=45600,asetpts=PTS-STARTPTS,adelay=14400S:all=1,"
        "asetpts=N/SR/TB,apad=whole_len=60000,atrim=end_sample=60000" in late
    )
    assert (
        "atrim=start_sample=105600:end_sample=165600,asetpts=PTS-STARTPTS,apad=whole_len=60000,atrim=end_sample=60000"
        in late
    )


SYNC_TOLERANCE = 0.05  # fifty milliseconds: FFmpeg 6's AAC encoder leaves a 21 ms frame of priming on every
# generation. The defect is 300.


def _offset_fixture(
    path: Path, audio_parts: tuple[tuple[str, float], ...], *, audio_start: float = 0.0, video_start: float = 0.0
) -> Path:
    """A two-second clip whose picture and sound are made apart and copied together.

    Either may start late, which one FFmpeg command does not lay out the same way on every version.
    The picture is black for its first 15 frames and white after; the sound is the parts in order,
    each tone 110 Hz above the one before it.
    """
    video = path.with_name(path.name + ".video.mp4")
    _run_media(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=black:size=64x64:rate=30:duration=0.5",
            "-f",
            "lavfi",
            "-i",
            "color=white:size=64x64:rate=30:duration=1.5",
            "-filter_complex",
            "[0:v][1:v]concat=n=2:v=1:a=0[v]",
            "-map",
            "[v]",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "30",
            "-pix_fmt",
            "yuv420p",
            str(video),
        ]
    )
    audio = path.with_name(path.name + ".audio.m4a")
    command: list[str] = []
    for index, (kind, part_duration) in enumerate(audio_parts):
        command.extend(["-f", "lavfi", "-i", _audio_source(kind, part_duration, 440 + index * 110)])
    inputs = "".join(f"[{index}:a]" for index in range(len(audio_parts)))
    _run_media(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            *command,
            "-filter_complex",
            f"{inputs}concat=n={len(audio_parts)}:v=0:a=1[a]",
            "-map",
            "[a]",
            "-c:a",
            "aac",
            str(audio),
        ]
    )
    command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
    if video_start:
        command.extend(["-itsoffset", str(video_start)])
    command.extend(["-i", str(video)])
    if audio_start:
        command.extend(["-itsoffset", str(audio_start)])
    _run_media([*command, "-i", str(audio), "-map", "0:v", "-map", "1:a", "-c", "copy", str(path)])
    video.unlink()
    audio.unlink()
    return path


def _heard(path: Path) -> list[int]:
    """Each 10 ms of a file's mono audio as the frequency its zero crossings imply; 0 is silence."""
    pcm = path.with_name(path.name + ".mono.wav")
    _run_media(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(path),
            "-vn",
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
    heard = []
    for begin in range(0, len(samples) - 480, 480):
        block = samples[begin : begin + 480]
        if max(abs(value) for value in block) < 983:
            heard.append(0)
            continue
        crossings = sum(1 for a, b in pairwise(block) if (a < 0) != (b < 0))
        heard.append(crossings * 50)
    return heard


def _tone_span(path: Path, frequency: int) -> tuple[float, float]:
    """When the tone nearest ``frequency`` is first and last heard, to the window.

    A tone counts where it holds for three windows in a row: the first window of a tone's attack
    can read as another frequency.
    """
    heard = _heard(path)
    matching = [abs(hz - frequency) <= frequency * 0.12 for hz in heard]
    runs = []
    for index, matches in enumerate(matching):
        if matches and index >= 2 and matching[index - 2] and matching[index - 1]:
            if runs and runs[-1][1] == index - 1:
                runs[-1][1] = index
            else:
                runs.append([index - 2, index])
    assert runs, f"no {frequency} Hz tone heard; the first sounds were {[hz for hz in heard if hz][:12]}"
    return runs[0][0] / 100, (runs[-1][1] + 1) / 100


def _first_sound(path: Path) -> float:
    return next(index / 100 for index, hz in enumerate(_heard(path)) if hz)


def _picture(path: Path) -> list[int]:
    """The mean luma of every frame, from a decode to 8 by 8 gray."""
    raw = path.with_name(path.name + ".gray")
    _run_media(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(path),
            "-an",
            "-vf",
            "scale=8:8",
            "-pix_fmt",
            "gray",
            "-f",
            "rawvideo",
            str(raw),
        ]
    )
    data = raw.read_bytes()
    raw.unlink()
    return [sum(data[index : index + 64]) // 64 for index in range(0, len(data), 64)]


def test_a_track_that_starts_late_keeps_its_silence_and_its_place(tmp_path) -> None:
    """The audio starts 0.3 s after the first frame: 440 Hz, a silent gap, 660 Hz.

    Each kept segment used to restart the track at its first sample, so the cut's sound began on
    the first frame and everything after the gap ran early by the delay. The gap is removed with
    0.1 s kept on each side.
    """
    parts = (("tone", 0.7), ("silence", 0.4), ("tone", 0.6))
    source = _offset_fixture(tmp_path / "late-track.mp4", parts, audio_start=0.3)
    output = tmp_path / "late-track-cut.mp4"
    silence.ai_remove_silence(str(source), str(output), min_silence_duration=0.3, keep_margin=0.1)
    assert _first_sound(output) == pytest.approx(0.3, abs=SYNC_TOLERANCE)
    assert _tone_span(output, 440)[1] == pytest.approx(1.0, abs=SYNC_TOLERANCE)
    assert _tone_span(output, 660)[0] == pytest.approx(1.2, abs=SYNC_TOLERANCE)


def test_a_source_whose_video_starts_after_its_audio_keeps_its_sound_with_its_frames(tmp_path) -> None:
    """The first frame sits a second after the audio starts; the audio runs three seconds.

    On the file's clock the sound is 440 Hz to 1.5 s, silence to 1.9 s and 660 Hz to the end, so
    the gap lies beside frames 15 to 26. The cut is read from the first frame: it keeps frames 0
    to 17 and 24 onward, the 440 Hz ends half a second in and the 660 Hz starts 0.7 s in.
    """
    parts = (("tone", 1.5), ("silence", 0.4), ("tone", 1.1))
    source = _offset_fixture(tmp_path / "late-video.mp4", parts, video_start=1.0)
    output = tmp_path / "late-video-cut.mp4"
    silence.ai_remove_silence(str(source), str(output), min_silence_duration=0.3, keep_margin=0.1)
    frames = _picture(output)
    assert len(frames) == pytest.approx(54, abs=1), len(frames)
    assert all(value < 50 for value in frames[:14]), frames[:16]
    assert all(value > 200 for value in frames[17:]), frames[14:20]
    assert _tone_span(output, 440)[1] == pytest.approx(0.5, abs=SYNC_TOLERANCE)
    assert _tone_span(output, 660)[0] == pytest.approx(0.7, abs=SYNC_TOLERANCE)


def _two_track_source(path: Path) -> Path:
    """A two-second clip whose first audio track is loud mono and starts 0.3 s late.

    Its second track is stereo silence: the one FFmpeg's automatic choice (most channels first)
    would measure.
    """
    video = path.with_name(path.name + ".video.mp4")
    _run_media(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=160x90:rate=10:duration=2",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "30",
            str(video),
        ]
    )
    loud = path.with_name(path.name + ".loud.m4a")
    _run_media(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1.7:sample_rate=48000",
            "-c:a",
            "aac",
            "-b:a",
            "64k",
            str(loud),
        ]
    )
    quiet = path.with_name(path.name + ".quiet.m4a")
    _run_media(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=48000:cl=stereo:d=2",
            "-c:a",
            "aac",
            "-b:a",
            "96k",
            str(quiet),
        ]
    )
    _run_media(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(video),
            "-itsoffset",
            "0.3",
            "-i",
            str(loud),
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
            str(path),
        ]
    )
    video.unlink()
    loud.unlink()
    quiet.unlink()
    return path


def test_a_silent_second_track_is_not_the_one_measured(tmp_path) -> None:
    """The first track is loud mono and starts 0.3 s late; the second is stereo silence.

    silencedetect ran with no ``-map``, so FFmpeg measured the track with more channels: the whole
    clip read as silence and the cut removed every audible second of the first track.
    """
    source = _two_track_source(tmp_path / "two-tracks.mp4")
    output = tmp_path / "two-tracks-cut.mp4"
    silence.ai_remove_silence(str(source), str(output), min_silence_duration=0.5, keep_margin=0.1)
    assert float(_probe(output)["format"]["duration"]) == pytest.approx(
        2.0, abs=DEFAULT_SILENCE_DURATION_TOLERANCE_SECONDS
    )
    assert _tone_span(output, 440) == pytest.approx((0.3, 2.0), abs=SYNC_TOLERANCE)


@pytest.mark.parametrize("codec_family", ["av1-opus", "h264-aac"])
@pytest.mark.parametrize(
    ("case", "parts", "expected_duration"),
    [
        ("zero", (("tone", 3.0),), 3.0),
        ("multiple", (("tone", 1.0), ("silence", 1.0), ("tone", 1.0), ("silence", 1.0), ("tone", 1.0)), 3.4),
    ],
)
def test_real_media_matrix_keeps_streams_and_source(tmp_path, codec_family, case, parts, expected_duration) -> None:
    input_suffix = ".webm" if codec_family == "av1-opus" else ".mp4"
    source = _make_fixture(tmp_path / f"{codec_family}-{case}{input_suffix}", parts, codec_family)
    output = tmp_path / f"{codec_family}-{case}-output.mp4"
    before = _sha256(source)
    result = silence.ai_remove_silence(str(source), str(output), keep_margin=0.1)
    assert result == str(output)
    _assert_media(output, expected_duration, ".mp4")
    assert _sha256(source) == before


@pytest.fixture(scope="module")
def hostile_av1_source(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("silence-hostile")
    parts = (("tone", 1.0), ("silence", 1.0), ("tone", 1.0), ("silence", 1.0), ("tone", 1.0))
    return _make_fixture(root / "Ünicode source's \\ sparse.webm", parts, "av1-opus")


@pytest.mark.parametrize("suffix", [".mp4", ".webm"])
def test_real_av1_hostile_path_container_matrix(hostile_av1_source, suffix) -> None:
    output = hostile_av1_source.parent / f"quoted output's \\ artifact{suffix}"
    before = _sha256(hostile_av1_source)
    silence.ai_remove_silence(str(hostile_av1_source), str(output), keep_margin=0.1)
    _assert_media(output, 3.4, suffix)
    assert _sha256(hostile_av1_source) == before


def test_all_silence_keeps_default_edge_margins(tmp_path) -> None:
    source = _make_fixture(tmp_path / "all-silence.mp4", (("silence", 2.0),), "h264-aac")
    output = tmp_path / "edge-margins.mp4"
    silence.ai_remove_silence(str(source), str(output), keep_margin=0.1)
    _assert_media(output, 0.2, ".mp4")


def test_all_silence_explicit_zero_margin_fails_without_output(tmp_path) -> None:
    source = _make_fixture(tmp_path / "all-silence.mp4", (("silence", 2.0),), "h264-aac")
    output = tmp_path / "no-segments.mp4"
    before = _sha256(source)
    with pytest.raises(MCPVideoError, match="No segments to keep"):
        silence.ai_remove_silence(str(source), str(output), keep_margin=0)
    assert not output.exists()
    assert _sha256(source) == before


def test_many_fractional_segments_validate_with_fixed_tolerance(tmp_path) -> None:
    source = _make_fixture(tmp_path / "many-cuts.mp4", (("tone", 5.0),), "h264-aac", frame_rate=30)
    output = tmp_path / "many-cuts-output.mp4"
    segments = [(0.013 + index * 0.45, 0.313 + index * 0.45) for index in range(10)]
    expected_duration = sum(end - start for start, end in segments)
    with silence._atomic_output(str(output)) as staged:
        silence._render_keep_segments(str(source), segments, staged)
        silence._validate_silence_output(staged, expected_duration)
    _assert_media(output, expected_duration, ".mp4")


@pytest.mark.parametrize("existing_destination", [False, True])
def test_invalid_exit_zero_stage_is_never_promoted(tmp_path, monkeypatch, existing_destination) -> None:
    source = _make_fixture(tmp_path / "valid-source.mp4", (("tone", 1.0),), "h264-aac")
    output = tmp_path / "invalid-stage.mp4"
    sentinel = b"existing-destination"
    if existing_destination:
        output.write_bytes(sentinel)
    source_before = _sha256(source)

    def write_invalid(_video: str, _segments: list[tuple[float, float]], staged: str, *_offset: float) -> None:
        Path(staged).write_bytes(b"not media")

    monkeypatch.setattr(silence, "_render_keep_segments", write_invalid)
    with output_operation(overwrite=True), pytest.raises(ProcessingError, match="staged output could not be probed"):
        silence.ai_remove_silence(str(source), str(output))
    if existing_destination:
        assert output.read_bytes() == sentinel
    else:
        assert not output.exists()
    assert _sha256(source) == source_before
    assert not list(tmp_path.glob(".kinocut_tmp_*"))


def test_decode_failure_preserves_existing_destination(tmp_path, monkeypatch) -> None:
    source = tmp_path / "source.mp4"
    source.write_bytes(b"source")
    output = tmp_path / "destination.mp4"
    output.write_bytes(b"sentinel")
    monkeypatch.setattr(
        silence,
        "_run_ffprobe_json",
        lambda _path: {
            "format": {"duration": "1", "format_name": "mov,mp4"},
            "streams": [{"codec_type": "video", "codec_name": "h264"}, {"codec_type": "audio", "codec_name": "aac"}],
        },
    )
    monkeypatch.setattr(silence, "_picture_extent", lambda _path, _info: (0.0, 1.0))
    monkeypatch.setattr(silence, "_detect_silence_regions", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(
        silence, "_render_keep_segments", lambda _video, _segments, staged, *_offset: Path(staged).write_bytes(b"stage")
    )
    monkeypatch.setattr(
        silence, "_run_command", lambda *_args, **_kwargs: (_ for _ in ()).throw(ProcessingError("decode", 1, "failed"))
    )
    with output_operation(overwrite=True), pytest.raises(ProcessingError, match="failed full media decode"):
        silence.ai_remove_silence(str(source), str(output))
    assert output.read_bytes() == b"sentinel"
    assert source.read_bytes() == b"source"


@pytest.mark.parametrize("alias_kind", ["same-path", "hardlink"])
def test_output_may_not_alias_input(tmp_path, monkeypatch, alias_kind) -> None:
    source = _make_fixture(tmp_path / "source.mp4", (("tone", 1.0),), "h264-aac")
    before = _sha256(source)
    if alias_kind == "hardlink":
        output = tmp_path / "hardlink.mp4"
        os.link(source, output)
        video_arg, output_arg = str(source), str(output)
    elif alias_kind == "relative-path":
        monkeypatch.chdir(tmp_path)
        video_arg, output_arg = "source.mp4", str(source)
    else:
        video_arg = output_arg = str(source)
    with pytest.raises(MCPVideoError, match="output path aliases an input"):
        silence.ai_remove_silence(video_arg, output_arg)
    assert _sha256(source) == before
