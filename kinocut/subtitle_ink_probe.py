"""FFmpeg/libass ink probing for rendered ASS caption scripts."""

from __future__ import annotations

import contextlib
import math
import os
import re
import tempfile
from collections.abc import Callable, Sequence

from .errors import MCPVideoError
from .ffmpeg_helpers import _escape_ffmpeg_filter_path, _run_ffmpeg_bytes, _run_ffmpeg_sink
from .limits import MAX_FFMPEG_PIPE_BYTES

try:
    import numpy as _np  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    _np = None

_REAL_RUN_FFMPEG_BYTES = _run_ffmpeg_bytes

# Ink-measurement protocol, not tunable defaults. Each burned event gets one frame of a probe
# clip whose events are re-timed 1/_PROBE_FPS seconds apart on a flat gray field. A pixel is ink
# when it differs from that field by more than _PROBE_INK_DELTA luma levels, so the black outline
# and shadow count as ink exactly as they do over a real picture.
_PROBE_FPS = 10
_ANIM_PROBE_FPS = 50
_PROBE_FRAME_GAP_SECONDS = 0.02
_PROBE_BACKGROUND = "0x808080"
_PROBE_INK_DELTA = 24

_ASS_DIALOGUE = re.compile(r"(?i)^\s*Dialogue\s*:")
_ASS_TIME_RE = re.compile(r"^\s*(\d+):(\d{2}):(\d{2})\.(\d{2})\s*$")
_TRANSFORM_TAG_RE = re.compile(r"\\t\(\s*(\d+)\s*,\s*(\d+)\s*,")
_KARAOKE_TAG_RE = re.compile(r"\\(?:kf|ko|k|K)(\d+)")
_MOVE_TAG_RE = re.compile(r"\\move\(")


def count_ass_events(script: str) -> int:
    """Number of Dialogue events in an ASS document."""
    return sum(1 for line in script.splitlines() if _ASS_DIALOGUE.match(line))


def _ink_error(reason: str) -> MCPVideoError:
    return MCPVideoError(
        f"caption ink could not be measured: {reason}",
        error_type="processing_error",
        code="caption_ink_unavailable",
    )


def _split_events(script: str) -> tuple[list[str], list[list[str]]]:
    header: list[str] = []
    events: list[list[str]] = []
    for line in script.splitlines():
        if not _ASS_DIALOGUE.match(line):
            header.append(line)
            continue
        fields = line.split(":", 1)[1].split(",", 9)
        if len(fields) != 10:
            raise _ink_error("a caption event is malformed")
        events.append(fields)
    if not events:
        raise MCPVideoError(
            "subtitle file contains no renderable cues", error_type="validation_error", code="subtitle_no_cues"
        )
    return header, events


def _probe_script(header: list[str], events: list[list[str]], first: int, count: int) -> str:
    """Copy of the burned script with events ``first .. first + count`` one frame apart."""
    from .subtitle_layout import ass_timestamp

    lines = list(header)
    for slot in range(count):
        fields = events[first + slot]
        start = ass_timestamp(slot / _PROBE_FPS)
        end = ass_timestamp((slot + 1) / _PROBE_FPS - _PROBE_FRAME_GAP_SECONDS)
        lines.append("Dialogue:" + ",".join([fields[0], start, end, *fields[3:]]))
    return "\n".join(lines) + "\n"


def _ink_box_np(
    frame: bytes | bytearray | memoryview, width: int, height: int, np_mod: object
) -> tuple[int, int, int, int] | None:
    """Block-scanned uint64/uint8 SIMD ink bounding box with minimal scratch allocation."""
    arr = np_mod.frombuffer(frame, dtype=np_mod.uint8, count=width * height).reshape(height, width)  # type: ignore[attr-defined]
    bg = int(arr[0, 0])
    use_u64 = (width & 7) == 0
    view = arr.view(np_mod.uint64) if use_u64 else arr  # type: ignore[attr-defined]
    target = np_mod.uint64(bg * 0x0101010101010101) if use_u64 else np_mod.uint8(bg)  # type: ignore[attr-defined]
    step = 64
    y0 = -1
    for b0 in range(0, height, step):
        blk = view[b0 : b0 + step]
        if (blk != target).any():
            nz = np_mod.flatnonzero((blk != target).any(axis=1))  # type: ignore[attr-defined]
            y0 = b0 + int(nz[0])
            break
    if y0 < 0:
        return None
    y1 = y0 + 1
    for b1 in range(((height - 1) // step) * step, -1, -step):
        if b1 + step <= y0:
            break
        lo_r = max(y0, b1)
        blk = view[lo_r : b1 + step]
        if (blk != target).any():
            nz = np_mod.flatnonzero((blk != target).any(axis=1))  # type: ignore[attr-defined]
            y1 = lo_r + int(nz[-1]) + 1
            break
    sub = arr[y0:y1]
    if bg <= _PROBE_INK_DELTA:
        mask = sub > np_mod.uint8(bg + _PROBE_INK_DELTA)  # type: ignore[attr-defined]
    elif bg >= 255 - _PROBE_INK_DELTA:
        mask = sub < np_mod.uint8(bg - _PROBE_INK_DELTA)  # type: ignore[attr-defined]
    else:
        mask = (sub < np_mod.uint8(bg - _PROBE_INK_DELTA)) | (sub > np_mod.uint8(bg + _PROBE_INK_DELTA))  # type: ignore[attr-defined]
    rows = np_mod.flatnonzero(mask.any(axis=1))  # type: ignore[attr-defined]
    if rows.size == 0:
        return None
    r0, r1 = int(rows[0]), int(rows[-1]) + 1
    cols = np_mod.flatnonzero(mask[r0:r1].any(axis=0))  # type: ignore[attr-defined]
    left, right = int(cols[0]), int(cols[-1]) + 1
    return left, y0 + r0, right - left, r1 - r0


def _ink_box(frame: bytes | bytearray | memoryview, width: int, height: int) -> tuple[int, int, int, int] | None:
    """Ink box ``(x, y, w, h)`` of the pixels that differ from the top-left background pixel."""
    if _np is not None and width > 0 and height > 0:
        return _ink_box_np(frame, width, height, _np)
    background = frame[0]
    table = bytes(255 if abs(value - background) > _PROBE_INK_DELTA else 0 for value in range(256))
    blank = bytes((background,)) * width
    top = None
    bottom = left = right = 0
    for y in range(height):
        row = bytes(frame[y * width : (y + 1) * width])
        if row == blank:
            continue
        marked = row.translate(table).rstrip(b"\x00")
        if not marked:
            continue
        if top is None:
            top, left = y, width
        bottom = y + 1
        left = min(left, len(marked) - len(marked.lstrip(b"\x00")))
        right = max(right, len(marked))
    if top is None:
        return None
    return left, top, right - left, bottom - top


class _InkFrameSink:
    """Stream raw gray frames through a single reusable buffer."""

    def __init__(self, width: int, height: int) -> None:
        self._width = width
        self._height = height
        self._frame_bytes = width * height
        self._buf = bytearray(self._frame_bytes)
        self._mv = memoryview(self._buf)
        self._filled = 0
        self.boxes: list[tuple[int, int, int, int] | None] = []

    @property
    def remainder(self) -> int:
        return self._filled

    def write(self, chunk: memoryview) -> int:
        total = len(chunk)
        pos = 0
        frame_bytes = self._frame_bytes
        while pos < total:
            take = min(frame_bytes - self._filled, total - pos)
            self._mv[self._filled : self._filled + take] = chunk[pos : pos + take]
            self._filled += take
            pos += take
            if self._filled == frame_bytes:
                self.boxes.append(_ink_box(self._mv, self._width, self._height))
                self._filled = 0
        return total

    def flush(self) -> None:
        pass


def _stream_probe_boxes(
    script: str,
    *,
    workdir: str,
    build_args: Callable[[str], list[str]],
    expected_frames: int,
    width: int,
    height: int,
) -> list[tuple[int, int, int, int] | None]:
    """Stage ``script`` in ``workdir`` and stream raw gray frames into ink boxes."""
    if _run_ffmpeg_bytes is not _REAL_RUN_FFMPEG_BYTES:
        raw = _run_probe_ffmpeg(
            script,
            workdir=workdir,
            build_args=build_args,
            expected_frames=expected_frames,
            width=width,
            height=height,
        )
        frame_bytes = width * height
        return [
            _ink_box(raw[index * frame_bytes : (index + 1) * frame_bytes], width, height)
            for index in range(expected_frames)
        ]
    sink = _InkFrameSink(width, height)
    fd, path = tempfile.mkstemp(suffix=".ass", dir=workdir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            fd = -1
            handle.write(script)
        _run_ffmpeg_sink(build_args(_escape_ffmpeg_filter_path(path)), sink)
    except OSError as exc:
        raise _ink_error("the probe frame could not be staged") from exc
    finally:
        if fd >= 0:
            with contextlib.suppress(OSError):
                os.close(fd)
        with contextlib.suppress(OSError):
            os.unlink(path)
    if len(sink.boxes) != expected_frames or sink.remainder != 0:
        raise _ink_error(f"the probe returned {len(sink.boxes)} of {expected_frames} frames")
    return sink.boxes


def _run_probe_ffmpeg(
    script: str,
    *,
    workdir: str,
    build_args: Callable[[str], list[str]],
    expected_frames: int,
    width: int,
    height: int,
) -> bytes:
    """Stage ``script`` in ``workdir``, run FFmpeg probe, and verify raw gray frame byte count."""
    fd, path = tempfile.mkstemp(suffix=".ass", dir=workdir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            fd = -1
            handle.write(script)
        raw = _run_ffmpeg_bytes(build_args(_escape_ffmpeg_filter_path(path)))
    except OSError as exc:
        raise _ink_error("the probe frame could not be staged") from exc
    finally:
        if fd >= 0:
            with contextlib.suppress(OSError):
                os.close(fd)
        with contextlib.suppress(OSError):
            os.unlink(path)
    frame_bytes = width * height
    if len(raw) != expected_frames * frame_bytes:
        raise _ink_error(f"the probe returned {len(raw) // frame_bytes} of {expected_frames} frames")
    return raw


def _probe(
    script: str, count: int, *, width: int, height: int, workdir: str, options: str = ""
) -> list[tuple[int, int, int, int] | None]:
    """Render ``count`` one-frame events and return each frame's ink box.

    ``options`` is appended to the ``subtitles`` filter exactly as a burn appended it (its
    ``force_style``), so a styled burn is rendered with the style it was burned with.
    """
    return _stream_probe_boxes(
        script,
        workdir=workdir,
        expected_frames=count,
        width=width,
        height=height,
        build_args=lambda escaped_path: [
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=c={_PROBE_BACKGROUND}:s={width}x{height}:r={_PROBE_FPS}:d={(count + 1) / _PROBE_FPS:.3f}",
            "-vf",
            f"subtitles={escaped_path}{options}",
            "-frames:v",
            str(count),
            "-f",
            "rawvideo",
            "-pix_fmt",
            "gray",
            "pipe:1",
        ],
    )


def _parse_ass_timestamp(value: str) -> float | None:
    match = _ASS_TIME_RE.match(value)
    if not match:
        return None
    hours, minutes, secs, centis = (int(group) for group in match.groups())
    return hours * 3600.0 + minutes * 60.0 + secs + centis / 100.0


def _sample_offsets_for_event(text: str, duration: float) -> tuple[float, ...]:
    """Return relative offsets (seconds) capturing t=0, peak animation extrema, and settled."""
    has_transform = bool(_TRANSFORM_TAG_RE.search(text))
    has_karaoke = bool(_KARAOKE_TAG_RE.search(text))
    has_move = bool(_MOVE_TAG_RE.search(text))
    if not (has_transform or has_karaoke or has_move):
        return (0.0,)

    max_offset = max(0.0, duration - 0.005)
    raw_offsets: list[float] = [0.0]
    for t1_str, t2_str in _TRANSFORM_TAG_RE.findall(text):
        t1 = int(t1_str) / 1000.0
        t2 = int(t2_str) / 1000.0
        raw_offsets.extend((t1, (t1 + t2) / 2.0, t2))
    if has_karaoke:
        cursor = 0.0
        karaoke_mids: list[float] = []
        for cs_str in _KARAOKE_TAG_RE.findall(text):
            step = int(cs_str) / 100.0
            karaoke_mids.append(cursor + step * 0.5)
            cursor += step
        if karaoke_mids:
            raw_offsets.extend((karaoke_mids[0], karaoke_mids[len(karaoke_mids) // 2], karaoke_mids[-1]))
    if has_move:
        raw_offsets.append(max_offset * 0.5)
    settled = max(0.0, duration - 0.02)
    raw_offsets.append(settled)

    clamped = sorted({min(max_offset, max(0.0, round(val, 4))) for val in raw_offsets})
    deduped: list[float] = []
    for val in clamped:
        if not deduped or val - deduped[-1] >= 0.015:
            deduped.append(val)
    return tuple(deduped) if deduped else (0.0,)


def _union_boxes(boxes: Sequence[tuple[int, int, int, int] | None]) -> tuple[int, int, int, int] | None:
    valid = [box for box in boxes if box is not None]
    if not valid:
        return None
    left = min(box[0] for box in valid)
    top = min(box[1] for box in valid)
    right = max(box[0] + box[2] for box in valid)
    bottom = max(box[1] + box[3] for box in valid)
    return left, top, right - left, bottom - top


def _next_animated_batch(
    offsets_per_event: Sequence[tuple[float, ...]],
    start_event: int,
    per_run: int,
) -> tuple[list[int], int]:
    """Group consecutive events whose animation samples fit in one FFmpeg pipe pass."""
    batch_events: list[int] = []
    batch_frame_count = 0
    idx = start_event
    while idx < len(offsets_per_event):
        needed = len(offsets_per_event[idx])
        if batch_events and batch_frame_count + needed > per_run:
            break
        batch_events.append(idx)
        batch_frame_count += needed
        idx += 1
    return batch_events, idx


def _build_animated_batch(
    header: list[str],
    events: list[list[str]],
    batch_events: list[int],
    offsets_per_event: Sequence[tuple[float, ...]],
) -> tuple[str, list[tuple[int, float, int]], float]:
    """Place ``batch_events`` onto a sequential virtual timeline and collect sampled frames."""
    from .subtitle_layout import ass_timestamp

    lines = list(header)
    cursor = 0.0
    selected_indices: list[tuple[int, float, int]] = []
    for ev_idx in batch_events:
        fields = events[ev_idx]
        start_s = _parse_ass_timestamp(fields[1])
        end_s = _parse_ass_timestamp(fields[2])
        dur = max(0.05, (end_s - start_s) if (start_s is not None and end_s is not None) else 0.2)
        base_t = math.ceil(cursor * _ANIM_PROBE_FPS) / _ANIM_PROBE_FPS
        ev_end = base_t + dur
        lines.append("Dialogue:" + ",".join([fields[0], ass_timestamp(base_t), ass_timestamp(ev_end), *fields[3:]]))
        seen_frames: set[int] = set()
        for offset in offsets_per_event[ev_idx]:
            frame_n = max(0, round((base_t + offset) * _ANIM_PROBE_FPS))
            if frame_n in seen_frames:
                continue
            seen_frames.add(frame_n)
            selected_indices.append((ev_idx, offset, frame_n))
        cursor = ev_end + 0.04
    total_virtual_dur = max(0.1, cursor + 0.04)
    return "\n".join(lines) + "\n", selected_indices, total_virtual_dur


def _probe_animated(
    header: list[str],
    events: list[list[str]],
    offsets_per_event: Sequence[tuple[float, ...]],
    *,
    width: int,
    height: int,
    workdir: str,
    options: str = "",
) -> list[list[tuple[float, tuple[int, int, int, int] | None]]]:
    """Render all (event, offset) animation extrema samples via bounded FFmpeg passes."""
    per_run = max(1, MAX_FFMPEG_PIPE_BYTES // (width * height))
    event_samples: list[list[tuple[float, tuple[int, int, int, int] | None]]] = [[] for _ in events]

    batch_start_event = 0
    while batch_start_event < len(events):
        batch_events, batch_start_event = _next_animated_batch(offsets_per_event, batch_start_event, per_run)
        script_text, selected_indices, total_virtual_dur = _build_animated_batch(
            header, events, batch_events, offsets_per_event
        )
        if not selected_indices:
            continue
        select_expr = "+".join(f"eq(n,{frame_n})" for _, _, frame_n in selected_indices)
        boxes = _stream_probe_boxes(
            script_text,
            workdir=workdir,
            expected_frames=len(selected_indices),
            width=width,
            height=height,
            build_args=lambda escaped_path, dur=total_virtual_dur, expr=select_expr: [
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"color=c={_PROBE_BACKGROUND}:s={width}x{height}:r={_ANIM_PROBE_FPS}:d={dur:.3f}",
                "-vf",
                f"subtitles={escaped_path}{options},select='{expr}'",
                "-fps_mode",
                "passthrough",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "gray",
                "pipe:1",
            ],
        )
        for (_ev_idx, offset, _frame_n), box in zip(selected_indices, boxes, strict=True):
            event_samples[_ev_idx].append((offset, box))

    return event_samples


def measure_caption_ink_extrema(
    script: str, *, width: int, height: int, workdir: str, options: str = ""
) -> tuple[tuple[tuple[float, tuple[int, int, int, int] | None], ...], ...]:
    """Sample ``t=0``, peak animation extrema, and settled ink boxes per Dialogue event."""
    header, events = _split_events(script)
    offsets_per_event: list[tuple[float, ...]] = []
    for fields in events:
        start_s = _parse_ass_timestamp(fields[1])
        end_s = _parse_ass_timestamp(fields[2])
        dur = max(0.05, (end_s - start_s) if (start_s is not None and end_s is not None) else 0.1)
        offsets_per_event.append(_sample_offsets_for_event(fields[9], dur))

    if all(offsets == (0.0,) for offsets in offsets_per_event):
        per_run = max(1, MAX_FFMPEG_PIPE_BYTES // (width * height))
        boxes: list[tuple[int, int, int, int] | None] = []
        for first in range(0, len(events), per_run):
            count = min(per_run, len(events) - first)
            boxes.extend(
                _probe(
                    _probe_script(header, events, first, count),
                    count,
                    width=width,
                    height=height,
                    workdir=workdir,
                    options=options,
                )
            )
        return tuple(((0.0, box),) for box in boxes)

    samples = _probe_animated(
        header,
        events,
        offsets_per_event,
        width=width,
        height=height,
        workdir=workdir,
        options=options,
    )
    return tuple(tuple(item) for item in samples)


def measure_caption_ink(
    script: str, *, width: int, height: int, workdir: str, options: str = ""
) -> tuple[tuple[int, int, int, int] | None, ...]:
    """Union ink box across ``t=0``, peak animation extrema, and settled frames per event."""
    extrema = measure_caption_ink_extrema(script, width=width, height=height, workdir=workdir, options=options)
    return tuple(_union_boxes([box for _offset, box in event_samples]) for event_samples in extrema)
