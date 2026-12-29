"""The origin where the packets misplace a file's first pictures: unstamped heads and open-GOP orphans.

The eleventh audit (agy neon) found two silent wrong outputs that shared one cause. The origin was
the earliest presentation time over the head listing's shown packets, and that is not always the
time of the first picture the render shows.

- An AVI written with B-pictures (``mpeg4``, ``mpeg2video``) stamps its reference pictures with
  ``dts`` only: their ``pts`` is ``N/A``, and the first shown packet that carries a ``pts`` is a
  B-picture one or more pictures later. The origin came one picture late: a cut of the whole file
  answered one frame short, a keep of the last three pictures kept two, and a half-rate cut of slot
  0 refused a collision at ``-0.04 s`` that the file does not have. 2.5.0 mis-cut the file as well.
- A stream-copied trim of an open-GOP MPEG-2 program or transport stream opens on two B-pictures
  that present before its first keyframe, carry no discard mark, and cannot decode: the decoder
  drops them and the render's clock starts at the keyframe. The listing counted them, so the
  origin came two pictures early: a keep reaching past the file's end refused
  ``frame_cut_output_mismatch``, in the program stream a one-frame keep at the start refused
  ``frame_cut_nothing_kept``, and the program stream's second slot at half the rate let a real
  collision by. 2.5.0 cut the first two of those right on FFmpeg 9.1 and 6.1.1, and lost frames on
  7.1.6.
- A file read by its decode clock, with B-pictures (H.264 in ASF), measures a keep whose packets
  are read from a seek by decoding, because the second packet of a seeked ASF read carries no
  time. The decoder's times begin a reorder after the decode clock does; read against the decode
  clock's origin, every picture of the window landed two slots late: the second slot at half the
  rate was written with one of its two pictures, a single frame inside the file kept nothing, and
  a keep reaching past the end was refused as a mismatch. 2.5.0 wrote wrong pictures there. The
  twelfth re-check (agy neon) found it.

Where the head listing shows either shape, the origin is read from the decoder now: the time of
the first picture it outputs from the file's start, the frame whose ``pts`` the render's ``setpts``
takes off, and a listed packet that presents before it is a picture the decoder dropped and is
counted nowhere. A window holding an unstamped picture is measured by decoding it, as before; a
window whose pictures are all stamped stays on the packets. On a file read by its decode clock
such a window is read against the time of the first picture the decoder outputs, the clock the
render starts on.

Every cut here is checked by decoded picture identities, against the source's own decoded
pictures.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

import kinocut.frame_slots as frame_slots
from kinocut.engine_edit import _FrameSlots, _source_frame_slots, frame_cut
from kinocut.engine_runtime_utils import _ffmpeg, _ffprobe
from kinocut.errors import MCPVideoError

WIDTH, HEIGHT = 64, 48
Y_BYTES = WIDTH * HEIGHT
FRAME_BYTES = WIDTH * HEIGHT * 3 // 2

AVI_OPTIONS = {
    "mpeg4": ["-c:v", "mpeg4", "-g", "50", "-bf", "2"],
    "mpeg2video": ["-c:v", "mpeg2video", "-g", "50", "-bf", "2", "-b:v", "200k"],
}
OPEN_GOP_BASE = ["-c:v", "mpeg2video", "-g", "100", "-bf", "2", "-sc_threshold", "1000000000", "-b:v", "100k"]
TRIMS = {
    "program": ("mpeg", ".mpg", "3.1", 25),
    "transport": ("mpegts", ".ts", "4.5", 30),
}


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
    """Every video packet's ``(pts, flags)`` from ffprobe, used to verify a source's shape without decoding."""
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
        # a transport stream's packet carries side data after its flags ("MPEGTS Stream ID")
        rows.append((None if pts_text == "N/A" else int(pts_text), flags.split(",")[0]))
    return rows


def _pictures(path: str | Path) -> list[int]:
    """Decoded picture ids ``(N mod 32)`` from each frame's raw Y-plane mean luma."""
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


def _cut(source: str, keep: list[list[int]], fps_num: int, fps_den: int, output: Path) -> list[int]:
    """Render a keep through ``frame_cut`` and answer the pictures the output holds."""
    frame_cut(source, keep, fps_num, fps_den, None, output_path=str(output))
    return _pictures(output)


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
def b_picture_avis(tmp_path_factory: pytest.TempPathFactory) -> dict[str, tuple[str, list[int]]]:
    """Two 100-picture AVIs whose reference pictures carry no ``pts``, each with its decoded pictures."""
    directory = tmp_path_factory.mktemp("b-picture-avis")
    made: dict[str, tuple[str, list[int]]] = {}
    for codec, options in AVI_OPTIONS.items():
        source = _encode_numbered_video(directory / f"{codec}-bf2.avi", rate=25, frames=100, options=options)
        shown = [(pts, flags) for pts, flags in _packet_rows(source) if "D" not in flags]
        assert len(shown) == 100, (codec, len(shown))
        assert shown[0][0] is None and any(pts is not None for pts, _ in shown), (codec, shown[:5])
        truth = _pictures(source)
        assert len(truth) == 100, (codec, len(truth))
        made[codec] = (source, truth)
    return made


@pytest.fixture(scope="module")
def open_gop_trims(tmp_path_factory: pytest.TempPathFactory) -> dict[str, tuple[str, list[int]]]:
    """Stream-copied trims of open-GOP MPEG-2 program and transport streams, each with its decoded pictures.

    Each trim opens on B-pictures that present before its first keyframe and carry no discard mark,
    and the decoder drops them: it holds two fewer pictures than it lists.
    """
    directory = tmp_path_factory.mktemp("open-gop-trims")
    made: dict[str, tuple[str, list[int]]] = {}
    for name, (muxer, suffix, seek, rate) in TRIMS.items():
        base = directory / f"base{suffix}"
        _encode_numbered_video(base, rate=rate, frames=300, options=[*OPEN_GOP_BASE, "-f", muxer])
        trim = directory / f"trim{suffix}"
        subprocess.run(
            [_ffmpeg(), "-v", "error", "-y", "-ss", seek, "-i", base, "-c", "copy", "-f", muxer, str(trim)], check=True
        )
        shown = [(pts, flags) for pts, flags in _packet_rows(trim) if "D" not in flags]
        first_key = next(index for index, (_, flags) in enumerate(shown) if "K" in flags)
        assert all(pts is not None for pts, _ in shown[: first_key + 3]), (name, shown[:6])
        key_pts = shown[first_key][0]
        assert key_pts is not None, (name, shown[:6])
        assert any(pts is not None and pts < key_pts for pts, _ in shown[first_key + 1 :]), (name, shown[:6])
        truth = _pictures(trim)
        assert 0 < len(truth) < len(shown), (name, len(truth), len(shown))
        made[name] = (str(trim), truth)
    return made


# ---------------------------------------------------------------- AVIs whose reference pictures carry no pts


@pytest.mark.parametrize("codec", sorted(AVI_OPTIONS))
def test_an_avi_whose_reference_pictures_carry_no_pts_is_cut_whole(
    b_picture_avis: dict[str, tuple[str, list[int]]], tmp_path: Path, codec: str
) -> None:
    """The origin is the first picture the decoder outputs, one tick after the packets' earliest ``pts``."""
    source, truth = b_picture_avis[codec]
    assert _cut(source, [[0, 100]], 25, 1, tmp_path / f"{codec}-whole.mp4") == truth


@pytest.mark.parametrize("codec", sorted(AVI_OPTIONS))
def test_the_last_three_pictures_of_such_an_avi_are_all_kept(
    b_picture_avis: dict[str, tuple[str, list[int]]], tmp_path: Path, codec: str
) -> None:
    """A keep at the file's end is where a late origin shows: the last picture fell past the keep."""
    source, truth = b_picture_avis[codec]
    assert _cut(source, [[97, 100]], 25, 1, tmp_path / f"{codec}-last-three.mp4") == truth[97:]


@pytest.mark.parametrize("codec", sorted(AVI_OPTIONS))
def test_slot_zero_of_such_an_avi_at_half_rate_holds_its_first_picture(
    b_picture_avis: dict[str, tuple[str, list[int]]], tmp_path: Path, codec: str
) -> None:
    """Slot 0 at half the rate holds the first picture alone; a late origin read a second one into it."""
    source, truth = b_picture_avis[codec]
    assert _cut(source, [[0, 1]], 25, 2, tmp_path / f"{codec}-slot-zero.mp4") == truth[:1]


# ---------------------------------------------------------------- trims that open on open-GOP orphans


@pytest.mark.parametrize("name", sorted(TRIMS))
def test_a_trim_that_opens_on_orphans_is_cut_from_its_first_picture(
    open_gop_trims: dict[str, tuple[str, list[int]]], tmp_path: Path, name: str
) -> None:
    """The render's clock starts at the keyframe the decoder outputs first, not at the orphans it drops."""
    source, truth = open_gop_trims[name]
    assert _cut(source, [[0, 1]], TRIMS[name][3], 1, tmp_path / f"{name}-first.mp4") == truth[:1]


@pytest.mark.parametrize("name", sorted(TRIMS))
def test_a_keep_reaching_past_the_end_of_such_a_trim_holds_the_pictures_the_decoder_outputs(
    open_gop_trims: dict[str, tuple[str, list[int]]], tmp_path: Path, name: str
) -> None:
    """Two dropped orphans are not two slots: the keep ends at the trim's last decoded picture."""
    source, truth = open_gop_trims[name]
    output = tmp_path / f"{name}-past-the-end.mp4"
    assert _cut(source, [[0, len(truth) + 5]], TRIMS[name][3], 1, output) == truth


def test_slot_zero_of_such_a_trim_at_half_rate_holds_its_first_picture(
    open_gop_trims: dict[str, tuple[str, list[int]]], tmp_path: Path
) -> None:
    """At half the rate slot 0 holds the first picture alone; an origin two pictures early left no
    picture in it."""
    source, truth = open_gop_trims["program"]
    assert _cut(source, [[0, 1]], 25, 2, tmp_path / "half-rate-slot-zero.mp4") == truth[:1]


def test_slot_zero_of_a_transport_stream_trim_at_half_rate_holds_its_first_picture(
    open_gop_trims: dict[str, tuple[str, list[int]]], tmp_path: Path
) -> None:
    """The transport stream trim is measured from its packets, and its two dropped B-pictures present
    one and two pictures before the first decoded one. At half the rate the first slot's window reaches
    one picture back, and the nearer of the two sat on its edge and read as a second picture in the
    slot. Red on the first draft of the fix, which refused the collision."""
    source, truth = open_gop_trims["transport"]
    assert _cut(source, [[0, 1]], 30, 2, tmp_path / "transport-half-rate-slot-zero.mp4") == truth[:1]


def test_a_half_rate_keep_in_such_a_trim_meets_the_collision_it_has(
    open_gop_trims: dict[str, tuple[str, list[int]]], tmp_path: Path
) -> None:
    """At half the rate slot 1 holds the second and third pictures: the cut refuses the collision. An
    origin two pictures early read the first of them into slot 0 and let the collision by."""
    source, _ = open_gop_trims["program"]
    output = tmp_path / "half-rate-slot-one.mp4"
    with pytest.raises(MCPVideoError) as raised:
        frame_cut(source, [[1, 2]], 25, 2, None, output_path=str(output))
    assert raised.value.code == "frame_cut_slot_collision"
    assert not output.exists()


# ---------------------------------------------------------------- when the head is decoded, and when it is not


def _answer(
    monkeypatch: pytest.MonkeyPatch,
    times: list[int],
    *,
    orphans: list[int],
    unstamped: int,
    first_picture: int | None,
    undecodable: list[int],
) -> list[str]:
    """A source whose decoder outputs a picture at each time of *times*, in that order.

    Its packets are listed in decode order: one packet for each time in *undecodable* (pictures
    no keyframe proves, which the decoder never outputs), the keyframe at ``times[0]``, one packet
    for each time in *orphans* (pictures that present before the keyframe and are dropped by the
    decoder), then one packet per other picture; the first *unstamped* packets carry no ``pts``.
    Every ``_packet_times`` read is answered with that listing. ``_frame_stamps`` answers each read
    with the pictures the read's packets decode to, its first at *first_picture*, and with nothing
    at all when that is ``None``. Returns the specs that were decoded.
    """
    decoded: list[str] = []
    rows = [(time, "___") for time in undecodable]
    key_index = len(rows)
    rows += [(times[0], "K__"), *[(time, "___") for time in orphans], *[(time, "___") for time in times[1:]]]
    rows = [(None if index < unstamped else stamp, flags) for index, (stamp, flags) in enumerate(rows)]
    outputs = {index: time for index, time in enumerate([*undecodable, *times]) if index >= key_index}
    for offset in range(len(orphans)):
        del outputs[key_index + 1 + offset]

    def read(_path, _spec, decode_clock=False):
        assert not decode_clock, _spec
        return list(rows)

    def frames(_path, spec):
        decoded.append(spec)
        count = int(spec.partition("%+#")[2])
        if first_picture is None or key_index >= count:
            return []
        shift = first_picture - times[0]
        return [
            (outputs[index] + (shift if index == key_index else 0), 512) for index in sorted(outputs) if index < count
        ]

    monkeypatch.setattr(frame_slots, "_packet_times", read)
    monkeypatch.setattr(frame_slots, "_video_time_base", lambda _path: (1, 15360))
    monkeypatch.setattr(frame_slots, "_frame_stamps", frames)
    return decoded


def test_a_head_with_an_unstamped_picture_takes_its_origin_from_the_decoder(monkeypatch: pytest.MonkeyPatch) -> None:
    """The first shown packets carry no time and later ones do, as in an AVI written with B-pictures:
    the packets' earliest ``pts`` is not where the render's clock starts. The head is decoded, and
    its first picture's time is the origin."""
    tick = 512
    decoded = _answer(
        monkeypatch,
        [(index + 1) * tick for index in range(40)],
        orphans=[],
        unstamped=3,
        first_picture=tick,
        undecodable=[],
    )
    assert _source_frame_slots("unstamped-head.avi", [(0, 40)], 30, 1) == _FrameSlots(40, None)
    assert decoded and decoded[0].startswith("%+#"), decoded


def test_a_head_that_opens_on_a_picture_presenting_before_its_keyframe_takes_its_origin_from_the_decoder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A keyframe is listed first and two pictures that present before it follow, as in a stream-copied
    trim of an open-GOP stream: the decoder drops those two and outputs the keyframe first. The
    packets' earliest ``pts`` is two pictures early."""
    tick = 512
    decoded = _answer(
        monkeypatch,
        [(index + 4) * tick for index in range(40)],
        orphans=[0, 2 * tick],
        unstamped=0,
        first_picture=4 * tick,
        undecodable=[],
    )
    assert _source_frame_slots("open-gop-trim.ts", [(0, 40)], 30, 1) == _FrameSlots(40, None)
    assert decoded and decoded[0].startswith("%+#"), decoded


def test_a_head_that_opens_on_pictures_no_keyframe_proves_is_cut_from_its_first_decoded_picture(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stream copied from the middle of a group of pictures lists forty pictures no keyframe proves,
    then its keyframe: the decoder outputs nothing of the forty. The head is decoded through the
    keyframe and thirty-one packets after it, and the origin is the keyframe's time. A keep of eighty
    slots is answered with the forty pictures the file holds; master counted the forty undecodable
    packets as pictures and answered eighty."""
    tick = 512
    decoded = _answer(
        monkeypatch,
        [(index + 40) * tick for index in range(40)],
        orphans=[],
        unstamped=0,
        first_picture=40 * tick,
        undecodable=[index * tick for index in range(40)],
    )
    assert _source_frame_slots("mid-group.ts", [(0, 80)], 30, 1) == _FrameSlots(40, None)
    assert decoded[0] == "%+#72", decoded


def test_a_head_that_decodes_to_nothing_refuses_as_unmeasured(monkeypatch: pytest.MonkeyPatch) -> None:
    """The head is decoded for its origin and the decoder outputs nothing: nothing says where the
    render's clock starts, so the source is unmeasured."""
    tick = 512
    _answer(
        monkeypatch,
        [(index + 4) * tick for index in range(40)],
        orphans=[0, 2 * tick],
        unstamped=0,
        first_picture=None,
        undecodable=[],
    )
    with pytest.raises(MCPVideoError) as raised:
        _source_frame_slots("undecodable.ts", [(0, 40)], 30, 1)
    assert raised.value.code == "frame_cut_slots_unmeasured"


def _place_first_picture(monkeypatch: pytest.MonkeyPatch, rows: list) -> None:
    """``_packet_times`` answered from *rows*, the first read from the file's start and a seeking read
    from where its seconds times the rate land; ``_frame_stamps`` answers nothing, since no decode
    is expected."""

    def refuse(*_args, **_kwargs):
        raise AssertionError("a head whose first picture the packets place was decoded for its origin")

    def read(_path, spec, decode_clock=False):
        start, _, count = spec.partition("%+#")
        begin = 0 if not start else round(float(start) * 30)
        return rows[begin : begin + int(count)]

    monkeypatch.setattr(frame_slots, "_frame_stamps", refuse)
    monkeypatch.setattr(frame_slots, "_packet_times", read)
    monkeypatch.setattr(frame_slots, "_video_time_base", lambda _path: (1, 15360))


def test_a_closed_gop_file_whose_packets_place_its_first_picture_is_not_decoded_for_its_origin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A file whose first shown packet is its stamped keyframe, and whose pictures all present after
    it, keeps the origin it read from the packets: no head is decoded for it."""
    tick = 512
    rows = [(0, "K__"), (2 * tick, "___"), (tick, "___")]
    rows += [(index * tick, "K__" if index % 50 == 0 else "___") for index in range(3, 60)]
    _place_first_picture(monkeypatch, rows)
    assert _source_frame_slots("closed.mp4", [(0, 40)], 30, 1) == _FrameSlots(40, None)


def test_a_marked_preroll_keeps_the_origin_the_packets_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """Behind a discard-marked preroll a picture that presents before its keyframe decodes from the
    preroll's references, as in a stream-copied trim of a long-GOP recording: the earliest time a
    shown packet presents is the origin there, and no head is decoded. Red on the first draft of the
    fix, which decoded every such head."""
    tick = 512
    rows = [(-400 * tick, "K_D"), *[(index * tick, "__D") for index in range(-399, 0)]]
    rows += [(2 * tick, "K__"), (0, "___"), (tick, "___")]
    rows += [(index * tick, "___") for index in range(3, 60)]
    _place_first_picture(monkeypatch, rows)
    assert _source_frame_slots("long-gop-trim.mp4", [(0, 40)], 30, 1) == _FrameSlots(40, None)


def test_a_picture_with_no_time_after_the_opening_keyframe_does_not_decode_the_head(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A program stream stamps a picture in a hundred with no time, past the keyframe it opens on: the
    packets place its first picture, and no head is decoded for it. The keep lies past that picture,
    so its window is not decoded either. Red on the first draft of the fix, which decoded the head
    of every such file."""
    tick = 512
    rows = [(index * tick if index != 210 else None, "K__" if index % 600 == 0 else "___") for index in range(1000)]
    _place_first_picture(monkeypatch, rows)
    assert _source_frame_slots("program-stream.mpg", [(700, 740)], 30, 1) == _FrameSlots(40, None)


def test_a_dropped_picture_one_picture_before_the_first_decoded_one_is_not_counted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stream-copied trim opens on one B-picture that presents a picture before its keyframe and is
    dropped. At half the rate the first slot's window reaches exactly that far back, and the packet
    read as a second picture in slot 0 beside the first picture. Master does not decode the head at
    all; the second draft of this change took the right origin from the decoder and still counted
    the packet, and refused the collision here."""
    tick = 512
    decoded = _answer(
        monkeypatch,
        [(index + 4) * tick for index in range(40)],
        orphans=[3 * tick],
        unstamped=0,
        first_picture=4 * tick,
        undecodable=[],
    )
    assert _source_frame_slots("open-gop-trim.ts", [(0, 1)], 30, 2) == _FrameSlots(1, None)
    assert decoded[0] == "%+#32", decoded


# ------------------------------------------------- a window read by decoding on a file read by its decode clock


@pytest.fixture(scope="module")
def asf_b_frames(tmp_path_factory: pytest.TempPathFactory) -> tuple[str, list[int]]:
    """H.264 with two B-pictures in ASF: every packet carries a decode time and no presentation time."""
    source = _encode_numbered_video(
        tmp_path_factory.mktemp("asf") / "b-pictures.asf",
        rate=25,
        frames=100,
        options=["-c:v", "libx264", "-preset", "ultrafast", "-g", "50", "-bf", "2", "-pix_fmt", "yuv420p", "-f", "asf"],
    )
    packets = _packet_rows(source)
    assert packets and all(pts is None for pts, _ in packets), packets[:4]
    truth = _pictures(source)
    assert len(truth) == 100, len(truth)
    return source, truth


def test_a_whole_decode_clock_file_with_b_pictures_is_cut_whole_and_its_last_pictures_kept(
    asf_b_frames: tuple[str, list[int]], tmp_path: Path
) -> None:
    """Read from the file's start, its packets place every slot. Coverage of the path the next three leave."""
    source, truth = asf_b_frames
    assert _cut(source, [[0, 100]], 25, 1, tmp_path / "asf-whole.mp4") == truth
    assert _cut(source, [[97, 100]], 25, 1, tmp_path / "asf-last-three.mp4") == truth[97:]


def test_a_single_picture_inside_a_decode_clock_file_with_b_pictures_is_kept(
    asf_b_frames: tuple[str, list[int]], tmp_path: Path
) -> None:
    """The keep's packets are read from a seek, and the second packet of a seeked ASF read carries no time, so
    the window is measured by decoding. Red on master, which read the decoded pictures' presentation times
    against the decode clock's origin, two slots early, and refused ``frame_cut_nothing_kept``."""
    source, truth = asf_b_frames
    assert _cut(source, [[1, 2]], 25, 1, tmp_path / "asf-second.mp4") == truth[1:2]


def test_a_keep_reaching_past_the_end_of_a_decode_clock_file_with_b_pictures_keeps_the_pictures_left(
    asf_b_frames: tuple[str, list[int]], tmp_path: Path
) -> None:
    """Red on master, which counted the window's pictures two slots late, measured four where the render keeps
    two, and refused ``frame_cut_output_mismatch``."""
    source, truth = asf_b_frames
    assert _cut(source, [[98, 105]], 25, 1, tmp_path / "asf-past-the-end.mp4") == truth[98:]


def test_the_second_slot_at_half_the_rate_of_a_decode_clock_file_with_b_pictures_refuses_its_collision(
    asf_b_frames: tuple[str, list[int]], tmp_path: Path
) -> None:
    """Slot 1 at half the rate holds the second and third pictures, and the cut refuses the collision. Red on
    master, which wrote the slot with one of them."""
    source, _ = asf_b_frames
    with pytest.raises(MCPVideoError) as raised:
        _cut(source, [[1, 2]], 25, 2, tmp_path / "asf-half-rate-second.mp4")
    assert raised.value.code == "frame_cut_slot_collision"
