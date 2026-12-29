"""Origin measurement for stream-copied preroll trims: growing head reads and upfront refusals.

The tenth audit found that a stream-copied trim whose discard-marked preroll ends just short
of a head-read bound (512 or 8,192 packets) returned a listing with one shown picture sitting
inside a B-frame reorder. The origin is the minimum presentation time over the head listing,
so a read cut mid-reorder put the origin behind the first picture the render shows. Cutting
the trim whole then capped the output short by the reorder lag and passed the exactness check
(which reuses the same measurement), while a half-rate cut of slot 0 refused a false collision
between the real first pictures at negative time and slot 0. A preroll past 8,192 packets
refused as unmeasured where 2.5.0 cut it.

The head listing now starts at 512 packets, steps to ``HEAD_PACKETS_PAST_PREROLL`` (8,192),
and grows eightfold to ``WINDOW_PACKETS`` (131,072) until either the file ends inside the read
or the read holds ``WINDOW_TAIL_PICTURES`` (32) shown, stamped pictures; a head still short at
the largest bound refuses as unmeasured rather than trusting a late origin.

Every origin-sensitive test here keeps through the file's end or keeps slot 0 at half rate and
checks decoded picture identities by raw Y-plane luma: a frame count taken in the middle of a
long file is blind to a late origin, as the older 540-preroll test was.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace

import pytest

import kinocut.engine_edit as engine_edit
import kinocut.frame_slots as frame_slots
from kinocut.engine_edit import _FrameSlots, _measure_frame_cut, _source_frame_slots, frame_cut
from kinocut.engine_runtime_utils import _ffmpeg, _ffprobe
from kinocut.errors import MCPVideoError

WIDTH, HEIGHT = 64, 48
Y_BYTES = WIDTH * HEIGHT
FRAME_BYTES = WIDTH * HEIGHT * 3 // 2
BASE_FRAMES = 8760
TIME_BASE = "1/60000"


def _flat_palette() -> list[bytes]:
    """Thirty-two flat YUV420p frames at luma ``20 + 7k``: each picture is told from its neighbours by Y alone."""
    uv = bytes([128]) * (Y_BYTES // 2)
    return [bytes([20 + 7 * index]) * Y_BYTES + uv for index in range(32)]


def _encode_numbered_video(path: Path, *, rate: int, frames: int, options: list[str]) -> str:
    """Write ``frames`` flat-luma numbered pictures at ``rate`` fps by piping raw YUV420p into FFmpeg."""
    palette = _flat_palette()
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
        str(rate),
        "-i",
        "pipe:0",
        *options,
        "-pix_fmt",
        "yuv420p",
        str(path),
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdin is not None
    try:
        for index in range(frames):
            proc.stdin.write(palette[index & 31])
    finally:
        proc.stdin.close()
    stderr = proc.stderr.read().decode(errors="replace") if proc.stderr is not None else ""
    if proc.wait() != 0:
        raise AssertionError(f"FFmpeg failed encoding {path.name}: {stderr.strip()}")
    return str(path)


def _packet_rows(path: str | Path) -> list[tuple[int | None, str]]:
    """Every video packet's ``(pts, flags)`` from ffprobe, used to verify trim preconditions without decoding."""
    result = subprocess.run(
        [
            _ffprobe(),
            "-v",
            "quiet",
            "-select_streams",
            "v:0",
            "-show_packets",
            "-show_entries",
            "packet=pts,flags",
            "-of",
            "csv=p=0",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    rows: list[tuple[int | None, str]] = []
    for line in result.stdout.splitlines():
        if not line:
            continue
        pts_text, flags = line.split(",", 1)
        pts = None if pts_text == "N/A" else int(pts_text)
        rows.append((pts, flags))
    return rows


def _pictures(path: str | Path) -> list[int]:
    """Decoded picture ids ``(N mod 32)`` from each frame's raw Y-plane mean luma.

    Raw YUV420p avoids ``format=gray``, which expands limited-range luma and shifts the id scale.
    """
    raw = subprocess.run(
        [
            _ffmpeg(),
            "-v",
            "error",
            "-i",
            str(path),
            "-fps_mode",
            "passthrough",
            "-pix_fmt",
            "yuv420p",
            "-f",
            "rawvideo",
            "pipe:1",
        ],
        capture_output=True,
        check=True,
    ).stdout
    assert len(raw) % FRAME_BYTES == 0, f"truncated rawvideo output: {len(raw)} bytes"
    return [
        round((sum(raw[offset : offset + Y_BYTES]) / Y_BYTES - 20) / 7) for offset in range(0, len(raw), FRAME_BYTES)
    ]


@dataclass
class _PrerollTrims:
    """Shared 8,760-picture long-GOP base and a cached maker for exact-preroll stream-copied trims."""

    directory: Path
    base: str
    closed_prefixes: list[bool]
    _cache: dict[tuple[int, int | None], tuple[str, int]]

    def trim(self, preroll: int, shown: int | None = None) -> tuple[str, int]:
        """Return ``(trim_path, shown_count)`` with exactly ``preroll`` discard-marked packets.

        When ``shown`` is ``None``, the trim runs to the base's end (``-ss`` only). Otherwise it
        uses ``-frames:v M`` for the shortest closed decode-order prefix ``M >= preroll + shown``
        so no trailing B-frame is lost and the decoded trim is contiguous.
        """
        key = (preroll, shown)
        if key in self._cache:
            return self._cache[key]
        ss = f"{(preroll - 0.5) / 30:.6f}"
        if shown is None:
            path = self.directory / f"trim-{preroll}-full.mp4"
            cmd = [_ffmpeg(), "-v", "error", "-y", "-ss", ss, "-i", self.base, "-c", "copy", str(path)]
            expected_shown = BASE_FRAMES - preroll
        else:
            prefix = next(
                m for m in range(preroll + shown, len(self.closed_prefixes) + 1) if self.closed_prefixes[m - 1]
            )
            path = self.directory / f"trim-{preroll}-short-{shown}.mp4"
            cmd = [
                _ffmpeg(),
                "-v",
                "error",
                "-y",
                "-ss",
                ss,
                "-i",
                self.base,
                "-frames:v",
                str(prefix),
                "-c",
                "copy",
                str(path),
            ]
            expected_shown = prefix - preroll
        subprocess.run(cmd, check=True)
        rows = _packet_rows(path)
        discards = sum(1 for _, flags in rows if "D" in flags)
        shown_pts = sorted(pts for pts, flags in rows if pts is not None and "D" not in flags)
        assert discards == preroll, f"expected {preroll} discard packets, got {discards}"
        assert len(shown_pts) == expected_shown, f"expected {expected_shown} shown packets, got {len(shown_pts)}"
        assert all(b - a == 512 for a, b in pairwise(shown_pts)), (
            f"trim {path.name} has non-contiguous shown timestamps"
        )
        self._cache[key] = (str(path), expected_shown)
        return self._cache[key]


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
def preroll_trims(tmp_path_factory: pytest.TempPathFactory) -> _PrerollTrims:
    """One 8,760-picture 30 fps long-GOP base with eight B-frames per reference, shared across tests."""
    directory = tmp_path_factory.mktemp("preroll-trims")
    base = _encode_numbered_video(
        directory / "base.mp4",
        rate=30,
        frames=BASE_FRAMES,
        options=[
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-g",
            "20000",
            "-keyint_min",
            "20000",
            "-bf",
            "8",
            "-x264-params",
            "b-adapt=0:scenecut=0",
        ],
    )
    rows = _packet_rows(base)
    pts = [stamp for stamp, _ in rows if stamp is not None]
    assert len(pts) == BASE_FRAMES, len(pts)
    rank = {stamp: index for index, stamp in enumerate(sorted(pts))}
    highest = -1
    closed: list[bool] = []
    for index, stamp in enumerate(pts):
        highest = max(highest, rank[stamp])
        closed.append(highest == index)
    return _PrerollTrims(directory=directory, base=base, closed_prefixes=closed, _cache={})


def _preroll_fake(preroll: int, pictures: int, served: list[tuple[str, int]]):
    """A compact packet-probe stand-in with ``preroll`` discard packets and 3-frame reordered pictures.

    Shown pictures arrive in decode-order triples presenting at ``(3g+2, 3g, 3g+1) * 1000`` on a
    ``1/60000`` clock, with ``K__`` on the first shown packet (at ``pts=2000``) and ``KD_`` on the
    first preroll packet (at negative ``pts``). A head read that stops after one shown picture
    therefore places the origin two frames late (at ``2000`` instead of ``0``), reproducing finding
    1 in miniature. Every ``-read_intervals`` spec and answered line count is recorded in ``served``.
    """
    assert pictures % 3 == 0, "pictures must form complete three-frame reorder groups"
    total = preroll + pictures
    first_shown_time = 2000 / 60000

    def line_at(index: int) -> str:
        if index < preroll:
            stamp = (-preroll + index) * 1000
            flags = "KD_" if index == 0 else "_D_"
            return f"{stamp},{stamp},{48 + 8 * index},{flags}"
        shown_index = index - preroll
        group, offset = divmod(shown_index, 3)
        pts = (3 * group + (2 if offset == 0 else offset - 1)) * 1000
        dts = shown_index * 1000
        flags = "K__" if shown_index == 0 else "___"
        return f"{pts},{dts},{48 + 8 * index},{flags}"

    def fake(cmd, timeout=None, **kwargs):
        if "-show_packets" not in cmd:
            return SimpleNamespace(stdout=TIME_BASE + "\n")
        spec = cmd[cmd.index("-read_intervals") + 1]
        start_text, _, end_text = spec.partition("%")
        assert end_text.startswith("+#"), f"unexpected interval spec: {spec}"
        count = int(end_text[2:])
        if not start_text:
            begin = 0
        else:
            start = float(start_text)
            begin = preroll if first_shown_time <= start else 0
        stop = min(total, begin + count)
        answer = [line_at(index) for index in range(begin, stop)]
        served.append((spec, len(answer)))
        return SimpleNamespace(stdout="\n".join(answer) + ("\n" if answer else ""))

    return fake


def _patch_reader(monkeypatch: pytest.MonkeyPatch, fake) -> None:
    """Patch the packet reader's command runner wherever the runtime keeps it."""
    monkeypatch.setattr(engine_edit, "_run_command", fake)
    monkeypatch.setattr(frame_slots, "_run_command", fake)


def _block_renders(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Fail immediately if ``frame_cut`` reaches any rendering entry point."""
    invoked: list[str] = []

    def fail(name: str):
        def stub(*args, **kwargs):
            invoked.append(name)
            raise AssertionError(f"render invoked: {name}")

        return stub

    monkeypatch.setattr(engine_edit, "_transactional_edit", fail("_transactional_edit"))
    monkeypatch.setattr(engine_edit, "_run_ffmpeg_with_progress", fail("_run_ffmpeg_with_progress"))
    monkeypatch.setattr(engine_edit, "_render_frame_cut_audio", fail("_render_frame_cut_audio"))
    return invoked


# ---------------------------------------------------------------- real-media preroll bounds


@pytest.mark.parametrize("preroll", [511, 512, 8191, 8192, 8193, 8701])
def test_a_trim_whose_preroll_ends_near_a_head_bound_is_cut_whole_from_its_first_picture(
    preroll_trims: _PrerollTrims, tmp_path: Path, preroll: int
) -> None:
    """A stream-copied trim crossing the 512 or 8,192 head bound is cut whole at picture level.

    On c74fd574, preroll 511 and 512 stop the 512-packet read with one shown packet inside the
    8-B-frame reorder (putting the origin 2 or 1 frames late), and preroll 8,191-8,193 stop the
    8,192-packet read the same way (8, 7 or 6 frames late): each silently drops its trailing
    pictures and passes the exactness check. Preroll 8,701 refuses as unmeasured where 2.5.0 cut.
    """
    trim, count = preroll_trims.trim(preroll, shown=36)
    output = tmp_path / f"whole-{preroll}.mp4"
    frame_cut(trim, [[0, count]], 30, 1, None, output_path=str(output))
    assert _pictures(output) == [(preroll + index) % 32 for index in range(count)]


@pytest.mark.parametrize("preroll", [*range(503, 511), *range(8183, 8191)])
def test_every_offset_before_a_head_bound_measures_every_picture(preroll_trims: _PrerollTrims, preroll: int) -> None:
    """Every offset of the 9-frame reorder cycle before 512 and 8,192 measures every shown picture.

    Coverage-only on c74fd574 (where these offsets happened to place the earliest-presenting
    picture inside the read); a late origin drops the trailing slots from ``_source_frame_slots``.
    """
    trim, count = preroll_trims.trim(preroll, shown=36)
    assert _source_frame_slots(trim, [(0, count)], 30, 1) == _FrameSlots(count, None)


@pytest.mark.parametrize("preroll", [511, 8191, 8701])
def test_a_trim_past_a_head_bound_keeps_its_first_picture_at_half_rate(
    preroll_trims: _PrerollTrims, tmp_path: Path, preroll: int
) -> None:
    """Full-length trims past each bound keep slot 0 at 15 fps (and [0,29) at 30 fps on 511).

    The full-length 511 trim holds 8,249 shown pictures, so the growing head read stops on 32
    shown pictures rather than on EOF. Any late origin places pictures at ``-1/30 s`` and ``0 s``
    both inside slot 0 of 15 fps and turns ``[0,1)@15`` into a false ``frame_cut_slot_collision``.
    """
    trim, _ = preroll_trims.trim(preroll, shown=None)
    first_out = tmp_path / f"first-{preroll}.mp4"
    frame_cut(trim, [[0, 1]], 15, 1, None, output_path=str(first_out))
    assert _pictures(first_out) == [preroll % 32]
    if preroll == 511:
        head_out = tmp_path / "head-511-29.mp4"
        frame_cut(trim, [[0, 29]], 30, 1, None, output_path=str(head_out))
        assert _pictures(head_out) == [(511 + index) % 32 for index in range(29)]


def test_a_trim_that_ends_inside_the_grown_read_with_fewer_than_32_pictures_is_cut(
    preroll_trims: _PrerollTrims, tmp_path: Path
) -> None:
    """A short trim that ends inside a grown head read with fewer than 32 pictures is cut whole, never refused.

    EOF inside the read guarantees no later-decoded picture can present earlier; refusing whenever
    ``shown < WINDOW_TAIL_PICTURES`` would wrongly break short trims.
    """
    trim, count = preroll_trims.trim(511, shown=12)
    assert count < frame_slots.WINDOW_TAIL_PICTURES, count
    output = tmp_path / "short-511.mp4"
    frame_cut(trim, [[0, count]], 30, 1, None, output_path=str(output))
    assert _pictures(output) == [(511 + index) % 32 for index in range(count)]


# ---------------------------------------------------------------- head-read growth schedule and cap


@pytest.mark.parametrize(
    "preroll, pictures, expected_head_reads",
    [
        pytest.param(480, 120, [512], id="32-shown-in-first-read-stops"),
        pytest.param(481, 120, [512, 8192], id="31-shown-in-first-read-grows"),
        pytest.param(511, 120, [512, 8192], id="1-shown-at-512-grows"),
        pytest.param(600, 120, [512, 8192], id="all-preroll-first-read-grows"),
        pytest.param(8160, 120, [512, 8192], id="32-shown-at-8192-stops"),
        pytest.param(8161, 120, [512, 8192, 65536], id="31-shown-at-8192-grows"),
        pytest.param(8191, 120, [512, 8192, 65536], id="1-shown-at-8192-grows"),
        pytest.param(65504, 120, [512, 8192, 65536], id="32-shown-at-65536-stops"),
        pytest.param(65505, 120, [512, 8192, 65536, 131072], id="31-shown-at-65536-reaches-cap"),
        pytest.param(131040, 120, [512, 8192, 65536, 131072], id="32-shown-at-cap-measured"),
        pytest.param(10000, 12, [512, 8192, 65536], id="short-file-ends-inside-grown-read"),
    ],
)
def test_the_head_read_grows_until_it_holds_32_pictures_or_the_files_end(
    monkeypatch: pytest.MonkeyPatch, preroll: int, pictures: int, expected_head_reads: list[int]
) -> None:
    """Head reads grow 512 -> 8,192 -> 65,536 -> 131,072 until 32 shown pictures or EOF, and find the true origin.

    The keep starts at slot 10 so every window read carries a seek and head reads are identified
    strictly as ``%+#N`` intervals; a two-frame-late origin drops ``pictures - 10`` to
    ``pictures - 12``.
    """
    served: list[tuple[str, int]] = []
    _patch_reader(monkeypatch, _preroll_fake(preroll, pictures, served))
    measured = _source_frame_slots("source", [(10, 200)], 60, 1)
    assert measured == _FrameSlots(pictures - 10, None)
    head_reads = [int(spec[3:]) for spec, _ in served if spec.startswith("%+#")]
    window_reads = [spec for spec, _ in served if not spec.startswith("%+#")]
    assert head_reads == expected_head_reads, served
    assert window_reads, served


def test_a_head_read_cut_by_its_largest_limit_short_of_32_pictures_refuses(monkeypatch: pytest.MonkeyPatch) -> None:
    """A source with only 31 shown pictures in the 131,072-packet cap refuses before any window read."""
    served: list[tuple[str, int]] = []
    _patch_reader(monkeypatch, _preroll_fake(131041, 120, served))
    with pytest.raises(MCPVideoError) as raised:
        _source_frame_slots("source", [(10, 200)], 60, 1)
    assert raised.value.code == "frame_cut_slots_unmeasured"
    head_reads = [int(spec[3:]) for spec, _ in served if spec.startswith("%+#")]
    window_reads = [spec for spec, _ in served if not spec.startswith("%+#")]
    assert head_reads == [512, 8192, 65536, 131072], served
    assert window_reads == [], served


# ---------------------------------------------------------------- upfront refusals and strengthened 540-preroll guard


def test_a_keep_the_source_holds_no_picture_in_refuses_before_any_render(
    preroll_trims: _PrerollTrims, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A keep past the source's last picture refuses ``frame_cut_nothing_kept`` before any render starts.

    Coverage-only on c74fd574. Also checks that the source's final picture slot is kept, so a late
    origin turns this test red too.
    """
    trim, count = preroll_trims.trim(503, shown=12)
    assert count < frame_slots.WINDOW_TAIL_PICTURES, count
    assert _measure_frame_cut(trim, [(count - 1, count)], 30, 1) == _FrameSlots(1, None)
    invoked = _block_renders(monkeypatch)
    output = tmp_path / "nothing-kept.mp4"
    with pytest.raises(MCPVideoError) as raised:
        frame_cut(trim, [[count, count + 10]], 30, 1, None, output_path=str(output))
    assert raised.value.code == "frame_cut_nothing_kept"
    assert invoked == []
    assert not output.exists()


def test_two_pictures_in_one_slot_refuse_before_any_render(
    preroll_trims: _PrerollTrims, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two pictures in one slot refuse ``frame_cut_slot_collision`` before any render starts.

    Coverage-only on c74fd574. Also verifies slot 0 alone holds picture 0 without colliding, which
    a late origin turns into a collision at slot 0.
    """
    assert _source_frame_slots(preroll_trims.base, [(0, 1)], 15, 1) == _FrameSlots(1, None)
    invoked = _block_renders(monkeypatch)
    output = tmp_path / "collision.mp4"
    with pytest.raises(MCPVideoError) as raised:
        frame_cut(preroll_trims.base, [[1, 2]], 15, 1, None, output_path=str(output))
    assert raised.value.code == "frame_cut_slot_collision"
    assert "two pictures in frame slot 1 of 15/1" in str(raised.value)
    assert invoked == []
    assert not output.exists()


def test_a_trim_with_more_discard_preroll_than_one_head_read_holds_is_cut_whole_from_its_first_picture(
    tmp_path: Path,
) -> None:
    """Strengthened guard for the 540-preroll MOV: cuts whole at picture level and keeps slot 0 at half rate.

    Replaces the mid-file ``[2,7)`` count check in ``test_frame_cut_bounded_probe.py`` (line 1041),
    which passed even when the measured origin was sabotaged two frames late. Coverage-only on
    c74fd574; fails on a late-origin tree on both assertions.
    """
    base = tmp_path / "long-gop.mov"
    _encode_numbered_video(
        base,
        rate=60,
        frames=720,
        options=[
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-g",
            "720",
            "-bf",
            "2",
            "-x264-params",
            "b-adapt=0:scenecut=0",
        ],
    )
    trimmed = tmp_path / "trimmed.mov"
    subprocess.run(
        [_ffmpeg(), "-v", "error", "-y", "-ss", "9", "-i", str(base), "-c", "copy", str(trimmed)], check=True
    )
    rows = _packet_rows(trimmed)
    preroll = sum(1 for _, flags in rows if "D" in flags)
    shown = sum(1 for _, flags in rows if "D" not in flags)
    assert 512 <= preroll <= 600, preroll
    assert preroll == 540 and shown == 180, (preroll, shown)

    whole = tmp_path / "whole.mp4"
    frame_cut(str(trimmed), [[0, shown]], 60, 1, None, output_path=str(whole))
    assert _pictures(whole) == [(preroll + index) % 32 for index in range(shown)]

    first = tmp_path / "first.mp4"
    frame_cut(str(trimmed), [[0, 1]], 30, 1, None, output_path=str(first))
    assert _pictures(first) == [preroll % 32]
