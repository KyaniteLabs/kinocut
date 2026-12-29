"""Bound-edge sweeps for ``kinocut/frame_slots.py`` and upfront ``frame_cut`` refusal guards.

Rounds 4-10 repeatedly broke the exact edges of constants in ``frame_slots.py``:
- ``HEAD_PACKETS`` (512) and ``HEAD_PACKETS_PAST_PREROLL`` (8,192): a stream-copied trim
  whose discard preroll ends 1-8 packets before a bound cuts off mid-reorder, shifting
  ``origin`` late and silently dropping trailing frames (round 9 Finding 1 & audit 10 W1).
- ``WINDOW_DECODED_PACKETS`` (16,384): splitting a pulled-back MPEG-PS window dropped the
  pulled-back ``seek``, leaving the leading span unmeasured so collisions there passed
  silently (round 9 Finding 2).
- ``WINDOW_TAIL_PICTURES`` (32) and ``WINDOW_PACKETS`` (131,072): deep B-frame reorders
  and multi-part splits.
- ``frame_cut_nothing_kept`` and upfront ``_measure_frame_cut`` refusal before FFmpeg
  runs had zero test coverage (round 9 Test Gap 1).

Fast synthetic sweeps test the exact boundary math in milliseconds; the single real-FFmpeg
64x64 511-discard test verifies end-to-end decoder agreement in <1s.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

import kinocut.engine_edit as engine_edit
import kinocut.frame_slots as frame_slots
from kinocut.errors import MCPVideoError


def _make_reordered_preroll_rows(
    discards: int, shown_count: int = 29, bframes: int = 8
) -> list[tuple[int | None, str]]:
    """Simulate a 30 fps 1/15360-tb libx264 stream-copied trim with B-frame reorder right after discards.

    Matches real FFmpeg packet order: ``discards`` discard-marked packets, then a reference
    frame presenting 2 frames later (pts=1024), followed by earlier-presenting B-frames
    (pts=0, 512), then remaining frames at step 512 ticks.
    """
    rows: list[tuple[int | None, str]] = [(-512 * (discards - i), "K_D" if i == 0 else "__D") for i in range(discards)]
    # Reference picture decodes first with a later PTS (pts = bframes_lead * 512),
    # followed by the earliest-presenting B-frames starting at pts = 0.
    lead = min(2, bframes)
    if shown_count >= lead + 1:
        rows.append((512 * lead, "K__"))
        for i in range(lead):
            rows.append((512 * i, "___"))
        for i in range(lead + 1, shown_count):
            rows.append((512 * i, "K__" if i % 600 == 0 else "___"))
    else:
        for i in range(shown_count):
            rows.append((512 * i, "K__" if i == 0 else "___"))
    return rows


@pytest.mark.parametrize(
    "discards",
    [503, 504, 510, 511, 512, 513, 8183, 8190, 8191, 8192, 8701],
    ids=lambda n: f"discards={n}",
)
def test_head_read_bound_sweep_finds_true_origin_through_preroll_reorder(monkeypatch, discards: int) -> None:
    """Sweeping discard counts across 512 and 8,192 never shifts origin late or fabricates collisions.

    Tests BOTH full-file keep ``[0, N)@30`` (which catches a late origin via short slot count)
    AND first-slot half-rate keep ``[0, 1)@15`` (which catches a late origin via bogus
    negative-timestamp collision). A mid-file keep like ``[2, 7)`` is blind to this bug.
    """
    shown_count = 40
    all_rows = _make_reordered_preroll_rows(discards=discards, shown_count=shown_count)

    def fake_packet_times(_path: str, read_intervals: str, decode_clock: bool = False):
        assert not decode_clock
        start_part, _, count_part = read_intervals.partition("%+#")
        limit = int(count_part)
        if not start_part:
            return all_rows[:limit]
        # Seeking into a single-GOP stream lands back at packet 0.
        return all_rows[:limit]

    monkeypatch.setattr(frame_slots, "_video_time_base", lambda _p: (1, 15360))
    monkeypatch.setattr(frame_slots, "_packet_times", fake_packet_times)

    full = frame_slots._source_frame_slots("trim.mp4", [(0, shown_count)], 30, 1)
    assert full == frame_slots._FrameSlots(shown_count, None), (
        f"discards={discards}: expected {shown_count} slots with no collision, got {full}"
    )

    first_half = frame_slots._source_frame_slots("trim.mp4", [(0, 1)], 15, 1)
    assert first_half == frame_slots._FrameSlots(1, None), (
        f"discards={discards}: bogus collision or miscount on [0,1)@15: {first_half}"
    )


def test_pulled_back_split_decoded_window_preserves_seek_and_catches_leading_collision(monkeypatch) -> None:
    """Reproduces round 9 Finding 2 in milliseconds without a 12-minute encode.

    An MPEG-PS-like stream has a keyframe at packet 0, then unstamped packets, then the keep
    starts mid-GOP at slot 75 (packet 75, next keyframe at packet 101). ``_window_listing``
    pulls ``seek`` back to reach packet 0, then hits ``WINDOW_DECODED_PACKETS`` and splits.
    If ``_WindowTooLong`` drops ``seek``, the left child decodes from packet 75 (mid-GOP) and
    misses the slot-75 collision placed between packet 75 and the next keyframe at packet 101.
    """
    tb = (1, 90000)
    tick = 3600  # 25 fps on 90 kHz clock
    total = 800
    # Packet stream: keyframes every 100 packets; some B-frames have pts=None (triggers _decoded_window).
    packets: list[tuple[int | None, str]] = []
    decoded_frames: list[tuple[int | None, int]] = []
    for i in range(total):
        pts = i * tick
        flags = "K__" if i % 100 == 0 else "___"
        pkt_pts = None if (i % 3 == 2 and i > 10) else pts
        packets.append((pkt_pts, flags))
        decoded_frames.append((pts, tick))

    def _start_index(read_intervals: str) -> tuple[int, int]:
        start_part, _, count_part = read_intervals.partition("%+#")
        limit = int(count_part)
        if not start_part:
            return 0, limit
        sec = float(start_part)
        idx = max(0, min(total, int(sec * 25)))
        return idx, limit

    def fake_packet_times(_path: str, read_intervals: str, decode_clock: bool = False):
        idx, limit = _start_index(read_intervals)
        return packets[idx : idx + limit]

    def fake_frame_stamps(_path: str, read_intervals: str):
        # A real decoder started mid-GOP drops frames until the next keyframe (multiple of 100)!
        idx, limit = _start_index(read_intervals)
        window_slice = list(range(idx, min(total, idx + limit)))
        first_kf = next((i for i in window_slice if i % 100 == 0), None)
        if first_kf is None:
            return []
        return [decoded_frames[i] for i in window_slice if i >= first_kf]

    monkeypatch.setattr(frame_slots, "_video_time_base", lambda _p: tb)
    monkeypatch.setattr(frame_slots, "_packet_times", fake_packet_times)
    monkeypatch.setattr(frame_slots, "_frame_stamps", fake_frame_stamps)
    monkeypatch.setattr(frame_slots, "WINDOW_DECODED_PACKETS", 220)
    monkeypatch.setattr(frame_slots, "WINDOW_PACKETS_FIRST", 400)

    # At 25/2 fps (12.5 fps), frames 75..99 collide in pairs; slot 38 (frames 76 & 77) lies
    # inside the leading mid-GOP span [75, 100). If the pulled-back seek is dropped on split,
    # the left child decodes from packet 75 (mid-GOP) and reports collision only at slot 50+.
    short_result = frame_slots._source_frame_slots("long.mpg", [(38, 45)], 25, 2)
    long_result = frame_slots._source_frame_slots("long.mpg", [(38, 130)], 25, 2)
    assert short_result.collision is not None
    assert long_result.collision == short_result.collision, (
        f"split pulled-back window missed leading collision: short={short_result.collision}, long={long_result.collision}"
    )


def test_empty_keep_refuses_frame_cut_nothing_kept_before_invoking_ffmpeg(monkeypatch, tmp_path: Path) -> None:
    """Closes round 9 Test Gap 1: empty keep refuses ``frame_cut_nothing_kept`` upfront."""
    import kinocut.engine_probe as engine_probe

    src = tmp_path / "src.mp4"
    src.write_bytes(b"placeholder")
    ffmpeg_calls: list[list[str]] = []
    monkeypatch.setattr(engine_edit, "_run_ffmpeg_with_progress", lambda cmd, *a, **kw: ffmpeg_calls.append(cmd))
    monkeypatch.setattr(engine_edit, "_video_time_base", lambda _p: (1, 15360))
    monkeypatch.setattr(engine_probe, "probe", lambda _p: SimpleNamespace(audio_codec=None))
    monkeypatch.setattr(frame_slots, "_video_time_base", lambda _p: (1, 15360))
    monkeypatch.setattr(
        frame_slots,
        "_packet_times",
        lambda _p, _iv, decode_clock=False: [(i * 512, "K__" if i == 0 else "___") for i in range(10)],
    )

    out = tmp_path / "out.mp4"
    with pytest.raises(MCPVideoError) as refused:
        engine_edit.frame_cut(str(src), [(50, 60)], 30, 1, output_path=str(out))
    assert refused.value.code == "frame_cut_nothing_kept"
    assert ffmpeg_calls == [], "upfront measurement must refuse before spawning ffmpeg"


def test_slot_collision_refuses_upfront_before_invoking_ffmpeg(monkeypatch, tmp_path: Path) -> None:
    """Closes round 9 Test Gap 1: ``_measure_frame_cut`` refuses collision before FFmpeg runs."""
    import kinocut.engine_probe as engine_probe

    src = tmp_path / "src.mp4"
    src.write_bytes(b"placeholder")
    ffmpeg_calls: list[list[str]] = []
    monkeypatch.setattr(engine_edit, "_run_ffmpeg_with_progress", lambda cmd, *a, **kw: ffmpeg_calls.append(cmd))
    monkeypatch.setattr(engine_edit, "_video_time_base", lambda _p: (1, 15360))
    monkeypatch.setattr(engine_probe, "probe", lambda _p: SimpleNamespace(audio_codec=None))
    monkeypatch.setattr(frame_slots, "_video_time_base", lambda _p: (1, 15360))
    monkeypatch.setattr(
        frame_slots,
        "_packet_times",
        lambda _p, _iv, decode_clock=False: [(i * 512, "K__" if i == 0 else "___") for i in range(30)],
    )

    out = tmp_path / "out.mp4"
    with pytest.raises(MCPVideoError) as refused:
        engine_edit.frame_cut(str(src), [(1, 2)], 15, 1, output_path=str(out))
    assert refused.value.code == "frame_cut_slot_collision"
    assert ffmpeg_calls == [], "upfront collision refusal must never invoke ffmpeg"


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg required")
def test_real_stream_copied_511_discard_preroll_trim_keeps_every_frame(tmp_path: Path) -> None:
    """Real FFmpeg 64x64 proof of Finding 1 (<1s): 511 discard packets + B-frame reorder."""
    base = tmp_path / "base.mp4"
    trim = tmp_path / "trim.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=64x64:rate=30",
            "-t",
            "18",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-g",
            "600",
            "-keyint_min",
            "600",
            "-sc_threshold",
            "0",
            "-bf",
            "8",
            "-b_strategy",
            "0",
            "-pix_fmt",
            "yuv420p",
            str(base),
        ],
        check=True,
    )
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-ss", "17.03", "-i", str(base), "-c", "copy", str(trim)],
        check=True,
    )
    total = int(
        subprocess.run(
            [
                "ffprobe",
                "-v",
                "quiet",
                "-select_streams",
                "v:0",
                "-count_frames",
                "-show_entries",
                "stream=nb_read_frames",
                "-of",
                "csv=p=0",
                str(trim),
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        .stdout.strip()
        .split(",")[0]
    )
    out_full = tmp_path / "out_full.mp4"
    engine_edit.frame_cut(str(trim), [(0, total)], 30, 1, output_path=str(out_full))
    got_full = int(
        subprocess.run(
            [
                "ffprobe",
                "-v",
                "quiet",
                "-select_streams",
                "v:0",
                "-count_frames",
                "-show_entries",
                "stream=nb_read_frames",
                "-of",
                "csv=p=0",
                str(out_full),
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        .stdout.strip()
        .split(",")[0]
    )
    assert got_full == total, f"expected all {total} frames, got {got_full}"

    out_first = tmp_path / "out_first.mp4"
    engine_edit.frame_cut(str(trim), [(0, 1)], 15, 1, output_path=str(out_first))
    got_first = int(
        subprocess.run(
            [
                "ffprobe",
                "-v",
                "quiet",
                "-select_streams",
                "v:0",
                "-count_frames",
                "-show_entries",
                "stream=nb_read_frames",
                "-of",
                "csv=p=0",
                str(out_first),
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        .stdout.strip()
        .split(",")[0]
    )
    assert got_first == 1
