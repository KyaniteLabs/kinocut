"""Short internal gaps and backward timestamp jumps on the track's own clock.

The gap repair treated any timestamp jump below aresample's default ``min_hard_comp``
(0.1 s) as jitter and closed it, so a 64 ms gap moved to the end of the track and later
sound played early. The repair now sets ``min_hard_comp=0.01``: above real timestamp jitter,
below one audio frame. A backward jump the repair cannot linearize keeps its measured
behaviour: the span the stamps declare already played is discarded, later sound keeps its
stamped place, and nothing repeats.
"""

from __future__ import annotations

import array
import json
import subprocess
import wave
from pathlib import Path

import pytest

from kinocut.ai_engine.silence import ai_remove_silence
from kinocut.defaults import DEFAULT_FFMPEG_TIMEOUT
from kinocut.engine_edit import frame_cut
from kinocut.stream_clock import _GAP_REPAIR, _audio_clock, _audio_range_filter

from tests.conftest import has_ffmpeg

pytestmark = pytest.mark.skipif(not has_ffmpeg(), reason="ffmpeg not available")

RATE = 48000


def _run(*args: str) -> None:
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=DEFAULT_FFMPEG_TIMEOUT,
    )


def _probe(path: Path) -> dict:
    return json.loads(
        subprocess.run(
            ["ffprobe", "-v", "quiet", "-show_streams", "-show_format", "-print_format", "json", str(path)],
            check=True,
            capture_output=True,
            text=True,
            timeout=DEFAULT_FFMPEG_TIMEOUT,
        ).stdout
    )


def _decoded_buckets(path: Path) -> tuple[int, list[int]]:
    """Ten-millisecond buckets of the first audio track: how many, and which stay quiet."""
    pcm = path.with_name(path.name + ".mono.wav")
    _run("-i", str(path), "-vn", "-map", "0:a:0", "-ac", "1", "-ar", str(RATE), "-c:a", "pcm_s16le", str(pcm))
    with wave.open(str(pcm)) as handle:
        samples = array.array("h")
        samples.frombytes(handle.readframes(handle.getnframes()))
    pcm.unlink()
    buckets = range(0, len(samples), 480)
    quiet = [i // 480 for i in buckets if max(map(abs, samples[i : i + 480])) < 200]
    return len(list(buckets)), quiet


def _forward_source(path: Path) -> Path:
    """A two-second Matroska clip with a continuous 48 kHz track."""
    _run(
        "-f",
        "lavfi",
        "-i",
        "testsrc2=s=64x64:r=25:d=2",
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
        "pcm_s16le",
        str(path),
    )
    return path


def _short_gap_source(path: Path) -> Path:
    """A two-second Matroska clip whose audio misses three frames: a 64 ms gap at ~0.43 s."""
    _run(
        "-f",
        "lavfi",
        "-i",
        "testsrc2=s=64x64:r=25:d=2",
        "-f",
        "lavfi",
        "-i",
        "sine=r=48000:d=2",
        "-af",
        "aselect='not(between(n,20,22))'",
        "-map",
        "0:v",
        "-map",
        "1:a",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-c:a",
        "pcm_s16le",
        str(path),
    )
    return path


@pytest.mark.parametrize("engine", ["frame-cut", "silence-cut"])
def test_a_64ms_gap_keeps_its_place_in_both_cut_engines(tmp_path: Path, engine: str) -> None:
    """The 64 ms gap must stay at ~0.43 s, not move to the end of the track.

    With the default hard-compensation threshold the repair closed the jump and every later
    sample played 64 ms early, leaving the silence at the track's end.
    """
    source = _short_gap_source(tmp_path / "gap.mkv")
    output = tmp_path / ("gapcut.mp4" if engine == "frame-cut" else "gapsil.mp4")
    if engine == "frame-cut":
        frame_cut(str(source), [[0, 50]], 25, 1, None, output_path=str(output))
    else:
        ai_remove_silence(str(source), str(output), silence_threshold=-50, min_silence_duration=0.2, keep_margin=0)
    buckets = _decoded_buckets(output)[1]
    assert buckets == [43, 44, 45, 46, 47, 48], f"the 64 ms gap must sit at 0.43 s, got quiet buckets {buckets}"


def test_the_range_filter_materializes_a_64ms_gap_on_the_tracks_own_clock(tmp_path: Path) -> None:
    """The repair filter itself must present the gap as silence at its timestamp."""
    source = _short_gap_source(tmp_path / "gap.mkv")
    _, lead, rate = _audio_clock(_probe(source))
    window = f"asetpts=PTS-STARTPTS,{_audio_range_filter(0, 2_000_000, lead, rate)}"
    rendered = tmp_path / "window.wav"
    _run("-i", str(source), "-map", "0:a:0", "-af", window, "-c:a", "pcm_s16le", str(rendered))
    buckets = _decoded_buckets(rendered)[1]
    assert buckets == [43, 44, 45, 46, 47, 48], f"the repair must materialize the gap at 0.43 s, got {buckets}"


def test_the_gap_repair_sets_an_explicit_hard_compensation_threshold() -> None:
    """A jump below the aresample default of 0.1 s must not be treated as jitter."""
    assert "min_hard_comp=0.01" in _GAP_REPAIR, f"the repair must pin min_hard_comp: {_GAP_REPAIR}"


# --- backward timestamp jumps: what happens is written down and pinned -----------------------------


def _backward_stamp_source(path: Path) -> Path:
    """A clip whose audio stamps step back 0.3 s at sample 24576; the muxer clamps them."""
    _run(
        "-f",
        "lavfi",
        "-i",
        "testsrc2=s=64x64:r=25:d=2",
        "-f",
        "lavfi",
        "-i",
        "sine=r=48000:d=2",
        "-af",
        "asetpts=PTS-if(gte(N\\,24576)\\,0.3/TB\\,0)",
        "-map",
        "0:v",
        "-map",
        "1:a",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-c:a",
        "pcm_s16le",
        str(path),
    )
    return path


def _backward_packet_source(path: Path) -> Path:
    """A Matroska whose audio packets from the 24th carry timestamps 300 ms earlier."""
    forward = _forward_source(path.with_name("forward.mkv"))
    raw = bytearray(forward.read_bytes())
    packets = json.loads(
        subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "a", "-show_packets", "-of", "json", str(forward)],
            check=True,
            capture_output=True,
            text=True,
            timeout=DEFAULT_FFMPEG_TIMEOUT,
        ).stdout
    )["packets"]
    for packet in packets[24:]:
        position = int(packet["pos"])
        assert raw[position] == 130
        stamp = int.from_bytes(raw[position + 1 : position + 3], "big", signed=True)
        raw[position + 1 : position + 3] = (stamp - 300).to_bytes(2, "big", signed=True)
    path.write_bytes(raw)
    return path


def _assert_discarded_overlap(output: Path, padded: bool, context: str) -> None:
    """Sound runs unbroken to the ~1.7 s discard and nothing sounds after it.

    A backward delta past the hard-compensation threshold can only resynchronize by
    discarding the span the stamps declare already played; ``min_hard_comp`` does not change
    that. The frame-indexed cut pads its two-second window with silence; the silence cut
    drops the silent tail and ends at the discard.
    """
    total, quiet = _decoded_buckets(output)
    loud_end = quiet[0] if quiet else total
    assert 165 <= loud_end <= 180, f"{context}: sound must run unbroken to the ~1.7 s discard, quiet from {loud_end}"
    assert quiet == list(range(loud_end, total)), f"{context}: nothing may sound again after the discard: {quiet}"
    if padded:
        assert total >= 199, f"{context}: the two-second window must keep its pad, got {total} buckets"


@pytest.mark.parametrize(
    ("fixture", "engine"),
    [
        ("backward-packets", "frame-cut"),
        ("backward-packets", "silence-cut"),
        ("backward-stamps", "frame-cut"),
        ("backward-stamps", "silence-cut"),
    ],
)
def test_a_backward_jump_discards_the_overlapped_span_and_keeps_later_sound_in_place(
    tmp_path: Path, fixture: str, engine: str
) -> None:
    """Backward timestamp jumps: measured on FFmpeg 9.1, 7.1.6 and 6.1.1, and pinned.

    Packet stamps 300 ms earlier (backward-packets) and muxer-clamped stale stamps
    (backward-stamps) both come out with the overlapped span discarded, later sound in its
    stamped place, and no repeat.
    """
    if fixture == "backward-packets":
        source = _backward_packet_source(tmp_path / "back.mkv")
    else:
        source = _backward_stamp_source(tmp_path / "back-stamps.mkv")
    output = tmp_path / ("backcut.mp4" if engine == "frame-cut" else "backsil.mp4")
    if engine == "frame-cut":
        frame_cut(str(source), [[0, 50]], 25, 1, None, output_path=str(output))
    else:
        ai_remove_silence(str(source), str(output), silence_threshold=-50, min_silence_duration=0.2, keep_margin=0)
    _assert_discarded_overlap(output, padded=engine == "frame-cut", context=fixture)
