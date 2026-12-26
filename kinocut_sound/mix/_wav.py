"""Strict mono/stereo PCM16 decoding with a mono-only compatibility wrapper."""

from __future__ import annotations

import math
import struct
import sys
from array import array

from kinocut_sound.mix._errors import MIX_INPUT_INVALID, mix_error
from kinocut_sound.defaults import DEFAULT_MIX_SAMPLE_RATE_HZ, DEFAULT_MIX_CHANNEL_COUNT
from kinocut_sound.validation import PCM_MIX_CHANNEL_COUNTS

try:
    import numpy as _np  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    _np = None

DEFAULT_SAMPLE_RATE_HZ = DEFAULT_MIX_SAMPLE_RATE_HZ


def synthesize_tone(
    *,
    duration_seconds: float,
    sample_rate_hz: int = DEFAULT_SAMPLE_RATE_HZ,
    frequency_hz: float = 440.0,
    amplitude: float = 0.25,
    seed: int = 0,
) -> bytes:
    """Return a mono PCM WAV of a pure tone (deterministic)."""

    if duration_seconds <= 0 or sample_rate_hz <= 0:
        raise mix_error("duration and sample rate must be positive", MIX_INPUT_INVALID)
    n = max(1, round(duration_seconds * sample_rate_hz))
    phase0 = (seed % 1000) * 0.001
    if _np is not None:
        t = _np.arange(n, dtype=_np.float64) / sample_rate_hz
        samples = amplitude * _np.sin(math.tau * frequency_hz * t + phase0)
        pcm_bytes = (_np.clip(samples, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
        return wav_from_pcm(pcm_bytes, sample_rate_hz=sample_rate_hz)
    w = math.tau * frequency_hz / sample_rate_hz
    pcm = array("h", (int(max(-1.0, min(1.0, amplitude * math.sin(w * i + phase0))) * 32767.0) for i in range(n)))
    if sys.byteorder != "little":  # pragma: no cover - big-endian hosts
        pcm.byteswap()
    return wav_from_pcm(pcm.tobytes(), sample_rate_hz=sample_rate_hz)


def silence_wav(
    *,
    duration_seconds: float,
    sample_rate_hz: int = DEFAULT_SAMPLE_RATE_HZ,
) -> bytes:
    if duration_seconds <= 0:
        raise mix_error("silence duration must be positive", MIX_INPUT_INVALID)
    n = max(1, round(duration_seconds * sample_rate_hz))
    return wav_from_pcm(bytes(n * 2), sample_rate_hz=sample_rate_hz)


def _pack_wav_header(buf: bytearray, data_size: int, *, sample_rate_hz: int, channel_count: int) -> None:
    struct.pack_into(
        "<4sI4s4sIHHIIHH4sI",
        buf,
        0,
        b"RIFF",
        36 + data_size,
        b"WAVE",
        b"fmt ",
        16,
        1,
        channel_count,
        sample_rate_hz,
        sample_rate_hz * channel_count * 2,
        channel_count * 2,
        16,
        b"data",
        data_size,
    )


def alloc_pcm_wav_buffer(
    sample_count: int, *, sample_rate_hz: int, channel_count: int = DEFAULT_MIX_CHANNEL_COUNT
) -> bytearray:
    """Allocate a single RIFF/WAVE PCM16 buffer with its 44-byte header populated."""
    if type(channel_count) is not int or channel_count not in PCM_MIX_CHANNEL_COUNTS:
        raise mix_error("only mono or stereo WAV supported", MIX_INPUT_INVALID)
    if sample_count < 0 or sample_count % channel_count:
        raise mix_error("PCM bytes must contain complete frames", MIX_INPUT_INVALID)
    data_size = sample_count * 2
    buf = bytearray(44 + data_size)
    _pack_wav_header(buf, data_size, sample_rate_hz=sample_rate_hz, channel_count=channel_count)
    return buf


def wav_from_pcm(pcm: bytes, *, sample_rate_hz: int, channel_count: int = DEFAULT_MIX_CHANNEL_COUNT) -> bytes:
    if type(channel_count) is not int or channel_count not in PCM_MIX_CHANNEL_COUNTS:
        raise mix_error("only mono or stereo WAV supported", MIX_INPUT_INVALID)
    data_size = len(pcm)
    if data_size % (2 * channel_count):
        raise mix_error("PCM bytes must contain complete frames", MIX_INPUT_INVALID)
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + data_size,
        b"WAVE",
        b"fmt ",
        16,
        1,
        channel_count,
        sample_rate_hz,
        sample_rate_hz * channel_count * 2,
        channel_count * 2,
        16,
        b"data",
        data_size,
    )
    return header + pcm


def parse_wav(wav_bytes: bytes) -> tuple[array, int]:
    """Preserve the strict mono-only contract used by ASR and mastering."""
    samples, rate, channels = decode_pcm_wav(wav_bytes)
    if channels != DEFAULT_MIX_CHANNEL_COUNT:
        raise mix_error("WAV must be mono 16-bit PCM", MIX_INPUT_INVALID)
    return samples, rate


def pcm_wav_data_span(wav_bytes: bytes) -> tuple[int, int, int, int]:
    """Validate WAV container and return ``(data_start, data_size, rate, channels)``."""
    if not isinstance(wav_bytes, bytes) or len(wav_bytes) < 44:
        raise mix_error("invalid WAV container", MIX_INPUT_INVALID)
    if wav_bytes[:4] != b"RIFF" or wav_bytes[8:12] != b"WAVE":
        raise mix_error("invalid WAV container", MIX_INPUT_INVALID)
    if struct.unpack_from("<I", wav_bytes, 4)[0] + 8 != len(wav_bytes):
        raise mix_error("WAV container length mismatch", MIX_INPUT_INVALID)
    chunks = {}
    offset = 12
    while offset < len(wav_bytes):
        if offset + 8 > len(wav_bytes):
            raise mix_error("truncated WAV chunk", MIX_INPUT_INVALID)
        kind, size = struct.unpack_from("<4sI", wav_bytes, offset)
        start = offset + 8
        end = start + size
        offset = end + (size % 2)
        if offset > len(wav_bytes):
            raise mix_error("truncated WAV chunk", MIX_INPUT_INVALID)
        if kind in (b"fmt ", b"data"):
            if kind in chunks:
                raise mix_error("duplicate WAV chunk", MIX_INPUT_INVALID)
            chunks[kind] = (start, size)
    if b"fmt " not in chunks or b"data" not in chunks or chunks[b"fmt "][1] < 16:
        raise mix_error("WAV requires format and data chunks", MIX_INPUT_INVALID)
    tag, channels, rate, byte_rate, align, bits = struct.unpack_from("<HHIIHH", wav_bytes, chunks[b"fmt "][0])
    if (
        channels not in PCM_MIX_CHANNEL_COUNTS
        or (tag, bits, align) != (1, 16, 2 * channels)
        or rate <= 0
        or byte_rate != rate * align
    ):
        raise mix_error("WAV must be mono or stereo 16-bit PCM", MIX_INPUT_INVALID)
    start, size = chunks[b"data"]
    if size % align:
        raise mix_error("WAV sample alignment mismatch", MIX_INPUT_INVALID)
    return start, size, rate, channels


def decode_pcm_wav(wav_bytes: bytes) -> tuple[array, int, int]:
    """Decode interleaved PCM16 and expose the actual channel count."""
    start, size, rate, channels = pcm_wav_data_span(wav_bytes)
    samples = array("h")
    samples.frombytes(wav_bytes[start : start + size])
    if sys.byteorder != "little":  # pragma: no cover - big-endian hosts
        samples.byteswap()
    return samples, rate, channels


def duration_seconds(wav_bytes: bytes) -> float:
    samples, rate = parse_wav(wav_bytes)
    return len(samples) / float(rate)


def pcm_to_wav(samples: array, *, sample_rate_hz: int, channel_count: int = DEFAULT_MIX_CHANNEL_COUNT) -> bytes:
    if sys.byteorder != "little":  # pragma: no cover - big-endian hosts
        samples = array("h", samples)
        samples.byteswap()
    return wav_from_pcm(samples.tobytes(), sample_rate_hz=sample_rate_hz, channel_count=channel_count)
