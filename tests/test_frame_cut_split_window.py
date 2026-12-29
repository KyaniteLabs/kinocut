"""Pulled-back seek carry across a split decoded window.

The tenth audit found that when a window over a program stream with unstamped pictures had to
pull its seek back to find a proving keyframe and then split because decoding it exceeded
``WINDOW_DECODED_PACKETS``, ``_WindowTooLong`` carried only the parent's packet listing and not
the seek it was read from. The left child reused that listing as though it had been read from
``window.begin``, saw the parent's proving keyframe inside it, and then called ``_frame_stamps``
from ``window.begin`` instead of the pulled-back seek. Every picture between ``window.begin``
and the next keyframe was dropped from the measurement.

Output frame counts cannot see this defect: the render decodes the whole stream and outputs
the exact frame count on both c74fd574 and the fixed code, while any collision inside the
unmeasured span passes the exactness check (which reuses the measurement) and drops a picture
silently. The real-media tests here therefore check what ``_covered`` measures on every split
part and verify through ``_source_frame_slots`` that a collision at the opening slot of the
split window is reported at slot 37, never skipped to slot 52. A third test pins at default
constants that a split left part whose parent read reached EOF does not carry a stale
``ended=True`` past its own tail and silently truncate the whole keep.
"""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

import kinocut.engine_edit as engine_edit
import kinocut.frame_slots as frame_slots
from kinocut.engine_edit import _FrameSlots
from kinocut.engine_runtime_utils import _ffmpeg

WIDTH, HEIGHT = 64, 48
Y_BYTES = WIDTH * HEIGHT
PROGRAM_SECONDS = 400
PROGRAM_FPS = 25


def _encode_program_stream(path: Path) -> str:
    """Encode a 400-second 25 fps MPEG-2 program stream with fixed 100-frame GOPs and two B-pictures."""
    uv = bytes([128]) * (Y_BYTES // 2)
    palette = [bytes([20 + 7 * index]) * Y_BYTES + uv for index in range(32)]
    cmd = [
        _ffmpeg(),
        "-v",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "yuv420p",
        "-s",
        f"{WIDTH}x{HEIGHT}",
        "-r",
        str(PROGRAM_FPS),
        "-i",
        "pipe:0",
        "-c:v",
        "mpeg2video",
        "-g",
        "100",
        "-bf",
        "2",
        "-sc_threshold",
        "1000000000",
        "-b:v",
        "100k",
        "-f",
        "mpeg",
        str(path),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdin is not None
    try:
        for index in range(PROGRAM_SECONDS * PROGRAM_FPS):
            proc.stdin.write(palette[index & 31])
    finally:
        proc.stdin.close()
    stderr = proc.stderr.read().decode(errors="replace") if proc.stderr is not None else ""
    if proc.wait() != 0:
        raise AssertionError(f"FFmpeg failed encoding {path.name}: {stderr.strip()}")
    return str(path)


@pytest.fixture(autouse=True, scope="module")
def _isolated_kinocut_dirs(tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    """Keep Kinocut's ledger and data cache out of the user's home when run standalone."""
    state_dir = tmp_path_factory.mktemp("kinocut-state")
    set_keys: list[str] = []
    for key in ("KINOCUT_STATE_DIR", "KINOCUT_DATA_DIR"):
        if not os.environ.get(key):
            os.environ[key] = str(state_dir)
            set_keys.append(key)
    try:
        yield
    finally:
        for key in set_keys:
            os.environ.pop(key, None)


@pytest.fixture(scope="module")
def long_program_stream(tmp_path_factory: pytest.TempPathFactory) -> str:
    """A 400 s MPEG-2 program stream whose small pictures share packets and drop PTS stamps.

    Preconditions verified once per module: some shown packets carry no ``pts`` (forcing windows
    through ``_decoded_window``), and no two stamped packets share a ``pts``.
    """
    directory = tmp_path_factory.mktemp("split-window-ps")
    source = _encode_program_stream(directory / "program.mpg")
    sample = frame_slots._packet_times(source, "%+#200")
    shown = [stamp for stamp, flags in sample if frame_slots._shown(flags)]
    stamped = [stamp for stamp in shown if stamp is not None]
    assert any(stamp is None for stamp in shown), "fixture must hold unstamped pictures to exercise decoded windows"
    assert len(stamped) == len(set(stamped)), "fixture packets must not share presentation timestamps"
    return source


def test_every_part_of_a_split_window_is_measured_on_every_picture_it_holds(
    long_program_stream: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every split part of a pulled-back decoded window measures all pictures inside its slot span.

    Only ``WINDOW_DECODED_PACKETS`` is lowered (to 9,000), leaving all packet-listing bounds at
    their defaults. Keep ``[75,9200)@25`` requires more than 9,000 decoded packets through its
    tail so it splits whether or not an EOF read trims to the tail. Output frame counts are
    deliberately not used here: the render decodes the whole file and produces the same frame
    count with or without the seek carry, whereas on c74fd574 ``_covered`` drops 27 pictures from
    the opening split part (measuring 2,254 of 2,281).
    """
    monkeypatch.setattr(frame_slots, "WINDOW_DECODED_PACKETS", 9000)
    time_base = frame_slots._video_time_base(long_program_stream)
    assert time_base is not None
    head, decode_clock = frame_slots._head_listing(long_program_stream)
    origin = min(stamp for stamp, flags in head if stamp is not None and frame_slots._shown(flags))
    window = frame_slots._window_specs([(75, 9200)], 25, 1, origin, time_base)[0]

    parts = frame_slots._covered(long_program_stream, window, origin, 25, 1, time_base, decode_clock)
    assert len(parts) > 1, "keep must split across more than one decoded part"

    scale = time_base[0] * 1_000_000
    for part, listing, _ended in sorted(parts, key=lambda entry: entry[0].first):
        measured = sum(
            1
            for stamp, flags in listing
            if stamp is not None
            and frame_slots._shown(flags)
            and part.low <= (stamp - origin) * scale * 2 * 25 < part.high
        )
        expected = part.last - part.first
        assert measured == expected, f"part [{part.first},{part.last}) measured {measured} of {expected} pictures"


def test_a_collision_at_the_start_of_a_split_window_is_reported_at_its_own_slot(
    long_program_stream: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """At half rate (25/2 fps), the first collision of ``[37,4600)`` is slot 37, never skipped to slot 52.

    Every slot at 25/2 fps holds two 25 fps pictures, so slot 37 (at 2.92 s and 2.96 s after the
    origin) is the true first collision, and the keep holds more than 9,000 pictures so it splits
    under ``WINDOW_DECODED_PACKETS = 9000``. Without carrying the pulled-back seek into the left
    split part, c74fd574 drops the pictures from slots 37 through 51 and reports slot 52 instead.
    """
    monkeypatch.setattr(frame_slots, "WINDOW_DECODED_PACKETS", 9000)
    measured = frame_slots._source_frame_slots(long_program_stream, [(37, 4600)], 25, 2)
    assert measured.collision == (37, 2_920_000, 2_960_000), measured


def test_a_split_decoded_window_whose_first_read_reached_eof_does_not_truncate_the_keep(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """At default constants, a split left part whose parent read hit EOF neither drops its opening GOP nor truncates the keep.

    A 70,000-frame 25 fps program stream with keyframes every 100 frames and unstamped pictures
    every 10 frames. Keep ``[75,18000)`` starts mid-GOP (pulling back to file start), its first
    read asks for 71,732 packets and hits EOF, and decoding exceeds ``WINDOW_DECODED_PACKETS``
    (16,384) so it splits into ``[75,9037)`` and ``[9037,18000)``. Dropping the pulled-back seek
    loses frames 75..99 in the left part; propagating the parent's ``ended=True`` past a
    tail-bounded decode of the left part makes ``_source_frame_slots`` cap the whole 17,925-slot
    keep at ~9,000 slots because the right part's read does not reach EOF.
    """
    total = 70_000

    def fake(cmd, timeout=None, **kwargs):
        if "-show_frames" in cmd:
            spec = cmd[cmd.index("-read_intervals") + 1]
            start_text, _, end_text = spec.partition("%")
            count = int(end_text[2:])
            start_index = 0 if not start_text else max(0, int(float(start_text) * 25))
            # A decoder fed from mid-GOP outputs nothing until the next keyframe.
            first_decodable = ((start_index + 99) // 100) * 100
            stop_index = min(total, start_index + count)
            frames = [
                {"best_effort_timestamp": index * 1000, "duration": 1000}
                for index in range(first_decodable, stop_index)
            ]
            return SimpleNamespace(stdout=json.dumps({"frames": frames}))
        if "-show_packets" not in cmd:
            return SimpleNamespace(stdout="1/25000\n")
        spec = cmd[cmd.index("-read_intervals") + 1]
        start_text, _, end_text = spec.partition("%")
        count = int(end_text[2:])
        start_index = 0 if not start_text else max(0, int(float(start_text) * 25))
        stop_index = min(total, start_index + count)
        lines = [
            f"{'N/A' if (index % 10 == 5 and index % 100 != 0) else index * 1000},{index * 1000},{48 + index * 8},"
            f"{'K__' if index % 100 == 0 else '___'}"
            for index in range(start_index, stop_index)
        ]
        return SimpleNamespace(stdout="\n".join(lines) + ("\n" if lines else ""))

    monkeypatch.setattr(engine_edit, "_run_command", fake)
    monkeypatch.setattr(frame_slots, "_run_command", fake)

    measured = frame_slots._source_frame_slots("program.mpg", [(75, 18000)], 25, 1)
    assert measured == _FrameSlots(17925, None), measured

    time_base = (1, 25000)
    window = frame_slots._window_specs([(75, 18000)], 25, 1, 0, time_base)[0]
    parts = frame_slots._covered("program.mpg", window, 0, 25, 1, time_base, False)
    assert len(parts) > 1
    scale = time_base[0] * 1_000_000
    for part, listing, _ended in sorted(parts, key=lambda entry: entry[0].first):
        inside = sum(
            1
            for stamp, flags in listing
            if stamp is not None and frame_slots._shown(flags) and part.low <= stamp * scale * 2 * 25 < part.high
        )
        assert inside == part.last - part.first, f"part [{part.first},{part.last}) measured {inside}"
