"""Shared PCM16 saturation and wide-accumulator gain arithmetic for mixing."""

from __future__ import annotations

import sys
from array import array
from typing import Any

try:
    import numpy as _np  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    _np = None

_CHUNK_SAMPLES = 65_536


def _clamp_pcm16(value: float | int) -> int:
    return max(-32768, min(32767, round(value)))


def _is_pcm16_array(samples: Any) -> bool:
    return isinstance(samples, array) and samples.typecode == "h"


def _buffer_view(buf: Any) -> Any | None:
    if _np is None or sys.byteorder != "little":
        return None
    if isinstance(buf, array) and buf.typecode in {"h", "d"}:
        return _np.frombuffer(buf, dtype="<i2" if buf.typecode == "h" else "<f8")
    if isinstance(buf, memoryview) and buf.ndim == 1 and buf.c_contiguous and buf.format in {"h", "d"}:
        return _np.frombuffer(buf, dtype="<i2" if buf.format == "h" else "<f8")
    return None


def _reject_non_finite(values: Any) -> None:
    """Fail the way the pure-Python path fails when a value cannot be rounded to an integer."""
    if values.dtype.kind != "f":
        return
    bad = ~_np.isfinite(values)
    if not bad.any():
        return
    if _np.isnan(values[bad]).any():
        raise ValueError("cannot convert float NaN to integer")
    raise OverflowError("cannot convert float infinity to integer")


def _quantize_into_pcm16(target: array, samples: Any) -> None:
    """Quantize ``samples`` into existing PCM16 ``target`` array using ties-to-even."""
    t_view = _buffer_view(target)
    s_view = _buffer_view(samples)
    if _np is not None and t_view is not None and s_view is not None:
        if s_view.size > t_view.size:
            raise IndexError("quantize target is shorter than the sample buffer")
        n = min(t_view.size, s_view.size)
        for start in range(0, n, _CHUNK_SAMPLES):
            end = min(n, start + _CHUNK_SAMPLES)
            block = s_view[start:end]
            _reject_non_finite(block)
            t_view[start:end] = _np.clip(_np.rint(block), -32768, 32767).astype("<i2")
        return
    for index, sample in enumerate(samples):
        target[index] = _clamp_pcm16(sample)


def _quantize_pcm16(samples: Any) -> array:
    if _is_pcm16_array(samples):
        return samples
    s_view = _buffer_view(samples)
    if _np is not None and s_view is not None:
        out = array("h", [0]) * s_view.size
        _quantize_into_pcm16(out, samples)
        return out
    return array("h", (_clamp_pcm16(sample) for sample in samples))


def _add_sample(base: Any, value: Any) -> int:
    return max(-32768, min(32767, base + value))


def _overlay(canvas: Any, clip: Any, start: int) -> None:
    c_view = _buffer_view(canvas)
    s_view = _buffer_view(clip)
    if _np is not None and c_view is not None and s_view is not None:
        src_start = max(0, -start)
        dst_start = max(0, start)
        count = min(s_view.size - src_start, c_view.size - dst_start)
        if count <= 0:
            return
        clamped = _is_pcm16_array(canvas)
        if clamped and not _np.issubdtype(s_view.dtype, _np.integer):
            raise TypeError(f"PCM16 overlay requires integer samples, got {s_view.dtype}")
        for offset in range(0, count, _CHUNK_SAMPLES):
            span = min(_CHUNK_SAMPLES, count - offset)
            dst = c_view[dst_start + offset : dst_start + offset + span]
            src = s_view[src_start + offset : src_start + offset + span]
            if clamped:
                summed = dst.astype(_np.int32) + src.astype(_np.int32)
                dst[:] = _np.clip(summed, -32768, 32767).astype("<i2")
            else:
                dst += src
        return
    clamped = _is_pcm16_array(canvas)
    limit = len(canvas)
    for i, value in enumerate(clip):
        index = start + i
        if 0 <= index < limit:
            canvas[index] = _add_sample(canvas[index], value) if clamped else canvas[index] + value


def _scale_sample(sample: Any, factor: float) -> int:
    return max(-32768, min(32767, round(sample * factor)))


def _scale_in_place(samples: Any, factors: tuple[float, ...]) -> None:
    if all(factor == 1 for factor in factors):
        return
    channels = len(factors)
    s_view = _buffer_view(samples)
    if _np is not None and s_view is not None and s_view.size % channels == 0:
        f_arr = _np.array(factors, dtype=_np.float64)
        chunk_elems = (_CHUNK_SAMPLES // channels) * channels
        clamped = _is_pcm16_array(samples)
        for start in range(0, s_view.size, chunk_elems):
            end = min(s_view.size, start + chunk_elems)
            blk = s_view[start:end].reshape(-1, channels)
            if clamped:
                scaled = _np.rint(blk.astype(_np.float64) * f_arr)
                _reject_non_finite(scaled)
                blk[:] = _np.clip(scaled, -32768, 32767).astype("<i2")
            else:
                blk *= f_arr
        return
    if _is_pcm16_array(samples):
        for i, sample in enumerate(samples):
            samples[i] = _scale_sample(sample, factors[i % channels])
    else:
        for i, sample in enumerate(samples):
            samples[i] = sample * factors[i % channels]


def _overlay_scaled(canvas: Any, source: Any, factor: float) -> None:
    c_view = _buffer_view(canvas)
    s_view = _buffer_view(source)
    if _np is not None and c_view is not None and s_view is not None:
        if s_view.size > c_view.size:
            raise IndexError("overlay source is longer than the canvas")
        count = min(c_view.size, s_view.size)
        clamped = _is_pcm16_array(canvas)
        for start in range(0, count, _CHUNK_SAMPLES):
            end = min(count, start + _CHUNK_SAMPLES)
            dst = c_view[start:end]
            src_scaled = _np.rint(s_view[start:end].astype(_np.float64) * factor)
            _reject_non_finite(src_scaled)
            if clamped:
                summed = dst.astype(_np.int64) + _np.clip(src_scaled, -32768, 32767).astype(_np.int64)
                dst[:] = _np.clip(summed, -32768, 32767).astype("<i2")
            else:
                dst += src_scaled
        return
    if _is_pcm16_array(canvas):
        for index, sample in enumerate(source):
            canvas[index] = _add_sample(canvas[index], _scale_sample(sample, factor))
    else:
        for index, sample in enumerate(source):
            canvas[index] = canvas[index] + round(sample * factor)
