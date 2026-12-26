"""Deterministic linear crossfades between matching PCM WAV clips."""

from __future__ import annotations

import sys
from array import array

from kinocut_sound.mix._errors import MIX_CROSSFADE_INVALID, mix_error
from kinocut_sound.mix._wav import alloc_pcm_wav_buffer, decode_pcm_wav, pcm_to_wav, pcm_wav_data_span

try:
    import numpy as _np  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    _np = None

_CHUNK_FRAMES = 16_384


def crossfade_pair(
    wav_a: bytes,
    wav_b: bytes,
    *,
    fade_seconds: float,
) -> bytes:
    """Return A then B with a linear, channel-linked crossfade."""

    if fade_seconds <= 0:
        raise mix_error("fade_seconds must be positive", MIX_CROSSFADE_INVALID)
    start_a, size_a, rate_a, channels = pcm_wav_data_span(wav_a)
    start_b, size_b, rate_b, channels_b = pcm_wav_data_span(wav_b)
    if rate_a != rate_b or channels != channels_b:
        raise mix_error("crossfade requires matching rates and channels", MIX_CROSSFADE_INVALID)
    fade_n = round(fade_seconds * rate_a)
    if fade_n <= 0:
        raise mix_error("fade window too short", MIX_CROSSFADE_INVALID)
    fade_samples = fade_n * channels
    n_a = size_a // 2
    n_b = size_b // 2
    if n_a < fade_samples or n_b < fade_samples:
        raise mix_error("clips shorter than fade window", MIX_CROSSFADE_INVALID)

    if _np is not None and sys.byteorder == "little":
        body_a_len = n_a - fade_samples
        total_samples = n_a + n_b - fade_samples
        buf = alloc_pcm_wav_buffer(total_samples, sample_rate_hz=rate_a, channel_count=channels)
        dst_mv = memoryview(buf)
        if body_a_len > 0:
            body_a_bytes = body_a_len * 2
            dst_mv[44 : 44 + body_a_bytes] = memoryview(wav_a)[start_a : start_a + body_a_bytes]
        tail_a = _np.frombuffer(wav_a, dtype="<i2", offset=start_a + body_a_len * 2, count=fade_samples).reshape(
            fade_n, channels
        )
        head_b = _np.frombuffer(wav_b, dtype="<i2", offset=start_b, count=fade_samples).reshape(fade_n, channels)
        blend_out = _np.frombuffer(
            dst_mv[44 + body_a_len * 2 : 44 + (body_a_len + fade_samples) * 2], dtype="<i2"
        ).reshape(fade_n, channels)
        for offset in range(0, fade_n, _CHUNK_FRAMES):
            end = min(fade_n, offset + _CHUNK_FRAMES)
            t = (_np.arange(offset, end, dtype=_np.float64) / float(fade_n))[:, None]
            mixed = _np.trunc(
                (1.0 - t) * tail_a[offset:end].astype(_np.float64) + t * head_b[offset:end].astype(_np.float64)
            )
            blend_out[offset:end] = _np.clip(mixed, -32768, 32767).astype("<i2")
        tail_b_len = n_b - fade_samples
        if tail_b_len > 0:
            dst_start = 44 + (body_a_len + fade_samples) * 2
            src_start = start_b + fade_samples * 2
            dst_mv[dst_start:] = memoryview(wav_b)[src_start : src_start + tail_b_len * 2]
        return bytes(buf)

    samples_a, _rate_a, _channels = decode_pcm_wav(wav_a)
    samples_b, _rate_b, _channels_b = decode_pcm_wav(wav_b)
    out = array("h")
    out.extend(samples_a[: len(samples_a) - fade_samples])
    for i in range(fade_n):
        t = i / float(fade_n)
        for channel in range(channels):
            a = samples_a[len(samples_a) - fade_samples + i * channels + channel]
            b = samples_b[i * channels + channel]
            mixed_val = int((1.0 - t) * a + t * b)
            out.append(max(-32768, min(32767, mixed_val)))
    out.extend(samples_b[fade_samples:])
    return pcm_to_wav(out, sample_rate_hz=rate_a, channel_count=channels)
