"""Drum-stem onset detection and confidence-gated pocket locking."""

from __future__ import annotations

import math
import sys
import wave
from array import array
from bisect import bisect_left
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from pathlib import Path

from ..bounded_process import run_bounded
from ..engine_runtime_utils import _ffmpeg
from ..errors import MCPVideoError
from ..offline import offline_media_command
from ..publication import record_operation_input

try:
    import numpy as _np
except ImportError:  # pragma: no cover
    _np = None

_BANDS = {"kick": (40, 150), "snare": (180, 2000), "hat": (5000, 14000)}
_PCM_BYTE_LIMIT = 256 * 1024 * 1024
_BIQUAD_BLOCK = 256


@dataclass(frozen=True, slots=True)
class Onset:
    time_s: float
    band: str
    strength: float
    confidence: float


def _pcm_frames(raw: bytes, width: int, channels: int) -> array:
    if width not in (1, 2, 3, 4):
        raise ValueError(f"Unsupported PCM sample width: {width}")
    if _np is not None and raw:
        frame_width = width * channels
        n_frames = len(raw) // frame_width
        if n_frames == 0:
            return array("f")
        usable = n_frames * frame_width
        if width == 3:
            octets = _np.frombuffer(raw, dtype=_np.uint8, count=usable).reshape(-1, 3)
            signed = (
                octets[:, 0].astype(_np.int32)
                | (octets[:, 1].astype(_np.int32) << 8)
                | (octets[:, 2].view(_np.int8).astype(_np.int32) << 16)
            )
            data = signed.astype(_np.float32)
        else:
            dtype = {1: _np.uint8, 2: "<i2", 4: "<i4"}[width]
            data = _np.frombuffer(raw, dtype=dtype, count=n_frames * channels).astype(_np.float32)
            if width == 1:
                data -= _np.float32(128.0)
        if channels > 1:
            data = data.reshape(n_frames, channels).mean(axis=1)
        data /= _np.float32(1 << (8 * width - 1))
        result = array("f")
        result.frombytes(memoryview(data).cast("B"))
        return result
    if width == 1:
        values = (value - 128 for value in raw)
    elif width == 3:
        values = (int.from_bytes(raw[start : start + 3], "little", signed=True) for start in range(0, len(raw), 3))
    else:
        values = array({2: "h", 4: "i"}[width])
        values.frombytes(raw)
        if sys.byteorder == "big":
            values.byteswap()
    divisor = channels * (1 << (8 * width - 1))
    if channels == 1:
        return array("f", (value / divisor for value in values))
    iterator = iter(values)
    return array("f", (sum(frame) / divisor for frame in zip(*([iterator] * channels), strict=False)))


def _read_wav(path: Path, rate: int) -> array | None:
    try:
        with wave.open(str(path), "rb") as stream:
            if stream.getframerate() != rate:
                return None
            channels, width = stream.getnchannels(), stream.getsampwidth()
            if stream.getnframes() * channels * width > _PCM_BYTE_LIMIT:
                raise MCPVideoError("WAV exceeds the audio sync decode limit", code="audio_decode_limit")
            return _pcm_frames(stream.readframes(stream.getnframes()), width, channels)
    except (EOFError, wave.Error):
        return None


def _read_mono(path: str | Path, rate: int) -> array:
    source = Path(path).absolute()
    record_operation_input(str(source))
    if source.suffix.lower() == ".wav" and (pcm := _read_wav(source, rate)) is not None:
        return pcm
    proc = run_bounded(
        offline_media_command(
            [
                _ffmpeg(),
                "-nostdin",
                "-v",
                "error",
                "-i",
                str(source),
                "-map",
                "0:a:0",
                "-ac",
                "1",
                "-ar",
                str(rate),
                "-f",
                "f32le",
                "-",
            ],
            probe=False,
        ),
        timeout=120,
        text=False,
        stdout_limit=_PCM_BYTE_LIMIT,
    )
    if proc.returncode:
        raise MCPVideoError("FFmpeg could not decode the audio input", code="audio_decode_failed")
    pcm = array("f")
    pcm.frombytes(proc.stdout)
    if sys.byteorder == "big":
        pcm.byteswap()
    return pcm


def _biquad_coeffs(rate: int, cutoff: float, highpass: bool = False) -> tuple[float, float, float, float, float]:
    angle = math.tau * cutoff / rate
    cosine, alpha = math.cos(angle), math.sin(angle) / math.sqrt(2)
    factor = 1 / (1 + alpha)
    edge = (1 + cosine if highpass else 1 - cosine) * factor / 2
    middle = (-2 if highpass else 2) * edge
    return edge, middle, edge, -2 * cosine * factor, (1 - alpha) * factor


@lru_cache(maxsize=64)
def _biquad_tables(rate: int, cutoff: float, highpass: bool, block: int = _BIQUAD_BLOCK):
    b0, b1, b2, a1, a2 = _biquad_coeffs(rate, cutoff, highpass)
    F = _np.array([[-a1, 1.0], [-a2, 0.0]], dtype=_np.float64)
    g = _np.array([b1 - a1 * b0, b2 - a2 * b0], dtype=_np.float64)
    U = _np.empty((block, 2), dtype=_np.float64)
    v = _np.array([1.0, 0.0], dtype=_np.float64)
    for m in range(block):
        U[m] = v
        v = v @ F
    M = _np.linalg.matrix_power(F, block)
    h = _np.empty(block, dtype=_np.float64)
    h[0] = b0
    h[1:] = U[:-1] @ g
    W = _np.empty((block, 2), dtype=_np.float64)
    s = g.copy()
    for j in range(block - 1, -1, -1):
        W[j] = s
        s = F @ s
    idx = _np.arange(block)
    diff = idx[None, :] - idx[:, None]
    H = _np.where(diff >= 0, h[_np.maximum(diff, 0)], 0.0)
    return H, W, U, M


def _biquad_np(x, rate: int, cutoff: float, *, highpass: bool = False):
    n = x.size
    if n == 0:
        return _np.empty(0, dtype=_np.float64)
    block = _BIQUAD_BLOCK
    k = (n + block - 1) // block
    pad = k * block - n
    xp = _np.pad(x, (0, pad)) if pad else x
    X = xp.reshape(k, block)
    H, W, U, M = _biquad_tables(rate, cutoff, highpass, block)
    Y = X @ H
    if k > 1:
        C = (X @ W).copy()
        A = _np.broadcast_to(M, (k, 2, 2)).copy()
        step = 1
        while step < k:
            a00, a01 = A[step:, 0, 0], A[step:, 0, 1]
            a10, a11 = A[step:, 1, 0], A[step:, 1, 1]
            b00, b01 = A[:-step, 0, 0].copy(), A[:-step, 0, 1].copy()
            b10, b11 = A[:-step, 1, 0].copy(), A[:-step, 1, 1].copy()
            cp0, cp1 = C[:-step, 0].copy(), C[:-step, 1].copy()
            c0 = a00 * cp0 + a01 * cp1 + C[step:, 0]
            c1 = a10 * cp0 + a11 * cp1 + C[step:, 1]
            na00 = a00 * b00 + a01 * b10
            na01 = a00 * b01 + a01 * b11
            na10 = a10 * b00 + a11 * b10
            na11 = a10 * b01 + a11 * b11
            C[step:, 0], C[step:, 1] = c0, c1
            A[step:, 0, 0], A[step:, 0, 1] = na00, na01
            A[step:, 1, 0], A[step:, 1, 1] = na10, na11
            step <<= 1
        Y[1:] += C[:-1] @ U.T
    return Y.ravel()[:n]


def _biquad(samples, rate: int, cutoff: float, *, highpass: bool = False) -> array:
    if _np is not None:
        arr = (
            _np.frombuffer(samples, dtype=samples.typecode).astype(_np.float64)
            if isinstance(samples, array)
            else _np.asarray(samples, dtype=_np.float64)
        )
        filtered = _biquad_np(arr, rate, cutoff, highpass=highpass).astype(_np.float32)
        result = array("f")
        result.frombytes(memoryview(filtered).cast("B"))
        return result
    edge, middle, _, feedback1, feedback2 = _biquad_coeffs(rate, cutoff, highpass)
    state1 = state2 = 0.0
    result = array("f")
    for sample in samples:
        filtered = edge * sample + state1
        state1 = middle * sample - feedback1 * filtered + state2
        state2 = edge * sample - feedback2 * filtered
        result.append(filtered)
    return result


def _envelope(pcm: array, low: int, high: int, rate: int, hop: int) -> list[float]:
    if _np is not None:
        if not pcm:
            return []
        x = (
            _np.frombuffer(pcm, dtype=pcm.typecode).astype(_np.float64)
            if isinstance(pcm, array)
            else _np.asarray(pcm, dtype=_np.float64)
        )
        try:
            from scipy import signal

            b1, m1, e1, a11, a12 = _biquad_coeffs(rate, low, highpass=True)
            b2, m2, e2, a21, a22 = _biquad_coeffs(rate, high, highpass=False)
            sos = _np.array(
                [
                    [b1, m1, e1, 1.0, a11, a12],
                    [b2, m2, e2, 1.0, a21, a22],
                    [b1, m1, e1, 1.0, a11, a12],
                    [b2, m2, e2, 1.0, a21, a22],
                ],
                dtype=_np.float64,
            )
            filtered = signal.sosfilt(sos, x)
        except ImportError:
            filtered = x
            for _ in range(2):
                filtered = _biquad_np(_biquad_np(filtered, rate, low, highpass=True), rate, high)
        n = filtered.size
        full = n // hop
        levels = _np.sqrt((filtered[: full * hop].reshape(full, hop) ** 2).mean(axis=1)).tolist() if full else []
        rem = n - full * hop
        if rem:
            tail = filtered[full * hop :]
            levels.append(math.sqrt(float((tail * tail).sum()) / hop))
        return levels
    for _ in range(2):
        pcm = _biquad(_biquad(pcm, rate, low, highpass=True), rate, high)
    return [
        math.sqrt(sum(value * value for value in pcm[start : start + hop]) / hop) for start in range(0, len(pcm), hop)
    ]


def _envelope_onsets(levels: list[float], band: str, step_s: float) -> list[Onset]:
    peak = max(levels, default=0.0)
    gate = max(0.002, peak * 0.08)
    baseline = levels[0] if levels else 0.0
    last = -math.inf
    found = []
    for index, level in enumerate(levels):
        time_s = index * step_s
        if level >= gate and level > 1.5 * baseline and time_s - last >= 0.03:
            strength = max(levels[index : index + 8])
            confidence = min(1.0, strength / max(gate * 4, 2 * baseline))
            found.append(Onset(time_s, band, strength, confidence))
            last = time_s
        baseline = max(level, baseline * 0.9)
    return found


def detect_onsets(stem_path: str | Path) -> list[Onset]:
    """Find attacks on a 1 ms grid in kick, snare, and hat bands of a drum stem."""
    rate = 48000
    pcm = _read_mono(stem_path, rate)
    found = []
    for band, (low, high) in _BANDS.items():
        found.extend(_envelope_onsets(_envelope(pcm, low, high, rate, 48), band, 0.001))
    return sorted(found, key=lambda onset: (onset.time_s, onset.band))


def _nonnegative(value: float, name: str) -> float:
    if not math.isfinite(value) or value < 0:
        raise MCPVideoError(f"{name} must be finite and nonnegative", code="invalid_parameter")
    return value


def _validate_confidence(value: float) -> None:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not 0 <= value <= 1
        or not math.isfinite(value)
    ):
        raise MCPVideoError("Confidence must be a finite number between 0 and 1", code="invalid_parameter")


def _movement_bounds(original: float, budget_ms: float) -> tuple[float, float]:
    """Keep decimal millisecond boundaries inclusive without expanding a zero budget."""
    if not budget_ms:
        return original, original
    start = Decimal(str(float(original)))
    budget = Decimal(str(float(budget_ms))).scaleb(-3)
    return max(0.0, float(start - budget)), float(start + budget)


def _closest_onset(time_s, times, best_at):
    index = bisect_left(times, time_s)
    candidates = times[max(0, index - 1) : index + 1]
    if not candidates:
        return None
    if len(candidates) == 2 and math.isclose(time_s - candidates[0], candidates[1] - time_s, abs_tol=1e-12):
        return best_at[candidates[0]]
    return best_at[min(candidates, key=lambda time: abs(time - time_s))]


def pocket_lock(events, onsets, *, band="hat", max_window_ms=25.0, min_confidence=0.35, fine_grid_step_ms=None):
    """Copy events and return placement decisions; equal-distance matches favor earlier hits."""
    _nonnegative(max_window_ms, "max_window_ms")
    _validate_confidence(min_confidence)
    if fine_grid_step_ms is not None and not _nonnegative(fine_grid_step_ms, "fine_grid_step_ms"):
        raise MCPVideoError("fine_grid_step_ms must be positive", code="invalid_parameter")
    step = None if fine_grid_step_ms is None else fine_grid_step_ms / 1000
    best_at = {}
    for onset in onsets:
        _validate_confidence(onset.confidence)
        if onset.band == band and onset.confidence >= min_confidence:
            previous = best_at.get(onset.time_s)
            if previous is None or (onset.confidence, onset.strength) > (previous.confidence, previous.strength):
                best_at[_nonnegative(onset.time_s, "onset time_s")] = onset
    times = sorted(best_at)
    placed, decisions, unmatched = [], [], []
    for index, event in enumerate(events):
        original = _nonnegative(event["time_s"], "event time_s")
        lower, upper = _movement_bounds(original, max_window_ms)
        onset = _closest_onset(original, times, best_at) if not event.get("fixed", False) else None
        final = original
        if onset is not None and lower <= onset.time_s <= upper:
            final = onset.time_s
            if step:
                grid = Decimal(str(fine_grid_step_ms)).scaleb(-3)
                quantized = float((Decimal(str(final)) / grid).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * grid)
                if lower <= quantized <= upper:
                    final = quantized
        else:
            onset = None
            unmatched.append(index)
        placed.append(dict(event, time_s=final))
        decisions.append(
            {
                "original_time_s": original,
                "final_time_s": final,
                "matched_onset_s": None if onset is None else onset.time_s,
                "confidence": None if onset is None else onset.confidence,
                "moved": final != original,
            }
        )
    return placed, {"events": decisions, "unmatched_events": unmatched}
