"""Bed ducking under speech."""

from __future__ import annotations

import math
import sys
from array import array

from kinocut_sound.defaults import (
    DEFAULT_MIX_DUCK_ATTACK_MS,
    DEFAULT_MIX_DUCK_ATTENUATION_DB,
    DEFAULT_MIX_DUCK_RELEASE_MS,
    DEFAULT_MIX_DUCK_THRESHOLD,
)
from kinocut_sound.limits import (
    MAX_DUCKING_ATTACK_MS,
    MAX_DUCKING_ATTENUATION_DB,
    MAX_DUCKING_RELEASE_MS,
    MIN_DUCKING_ATTENUATION_DB,
    MIN_DUCKING_TIME_MS,
)
from kinocut_sound.mix._errors import MIX_DUCKING_INVALID, mix_error
from kinocut_sound.mix._wav import alloc_pcm_wav_buffer, decode_pcm_wav, pcm_to_wav, pcm_wav_data_span

try:
    import numpy as _np  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    _np = None

_CHUNK_FRAMES = 16_384
_THRESH_INT16 = math.floor(DEFAULT_MIX_DUCK_THRESHOLD * 32768.0)


def _fill_duck_gains(
    gains: object,
    active: object,
    n_frames: int,
    gain: float,
    target: float,
    step_down: float,
    step_up: float,
    steps_cache: object,
    np_mod: object,
) -> float:
    """Fill one chunk's linear ducking gain envelope without per-sample Python loops."""
    g_arr: object = gains
    a_arr: object = active
    s_cache: object = steps_cache
    changes = np_mod.flatnonzero(a_arr[1:] != a_arr[:-1]) + 1  # type: ignore[attr-defined,index]
    starts = np_mod.concatenate((np_mod.array([0], dtype=changes.dtype), changes))  # type: ignore[attr-defined]
    ends = np_mod.concatenate((changes, np_mod.array([n_frames], dtype=changes.dtype)))  # type: ignore[attr-defined]
    for s_i, e_i in zip(starts.tolist(), ends.tolist(), strict=True):
        length = e_i - s_i
        if bool(a_arr[s_i]):  # type: ignore[index]
            if gain <= target:
                g_arr[s_i:e_i] = target  # type: ignore[index]
            else:
                ramp_len = min(length, max(1, math.ceil((gain - target) / step_down)))
                g_arr[s_i : s_i + ramp_len] = np_mod.maximum(target, gain - s_cache[:ramp_len] * step_down)  # type: ignore[attr-defined,index]
                gain = float(g_arr[s_i + ramp_len - 1])  # type: ignore[index]
                if ramp_len < length:
                    g_arr[s_i + ramp_len : e_i] = target  # type: ignore[index]
        elif gain >= 1.0:
            g_arr[s_i:e_i] = 1.0  # type: ignore[index]
        else:
            ramp_len = min(length, max(1, math.ceil((1.0 - gain) / step_up)))
            g_arr[s_i : s_i + ramp_len] = np_mod.minimum(1.0, gain + s_cache[:ramp_len] * step_up)  # type: ignore[attr-defined,index]
            gain = float(g_arr[s_i + ramp_len - 1])  # type: ignore[index]
            if ramp_len < length:
                g_arr[s_i + ramp_len : e_i] = 1.0  # type: ignore[index]
    return gain


def _duck_bed_np(
    speech_wav: bytes,
    bed_wav: bytes,
    sp_span: tuple[int, int],
    bd_span: tuple[int, int],
    rate_s: int,
    channels: int,
    np_mod: object,
    *,
    attenuation_db: float,
    attack_ms: float,
    release_ms: float,
) -> bytes:
    """Chunked run-segmented ducking envelope matching the scalar ramp within < 1e-12 gain."""
    sp = np_mod.frombuffer(speech_wav, dtype="<i2", offset=sp_span[0], count=sp_span[1] // 2)  # type: ignore[attr-defined]
    bd = np_mod.frombuffer(bed_wav, dtype="<i2", offset=bd_span[0], count=bd_span[1] // 2)  # type: ignore[attr-defined]
    n = min(int(sp.size), int(bd.size))
    n_frames = n // channels
    buf = alloc_pcm_wav_buffer(int(bd.size), sample_rate_hz=rate_s, channel_count=channels)
    out = np_mod.frombuffer(memoryview(buf)[44:], dtype="<i2")  # type: ignore[attr-defined]
    if n_frames > 0:
        attack_n = max(1, int(rate_s * attack_ms / 1000.0))
        release_n = max(1, int(rate_s * release_ms / 1000.0))
        target = 10.0 ** (-attenuation_db / 20.0)
        step_down = (1.0 - target) / attack_n
        step_up = (1.0 - target) / release_n
        sp_frames = sp[: n_frames * channels].reshape(n_frames, channels)
        bd_frames = bd[: n_frames * channels].reshape(n_frames, channels)
        out_frames = out[: n_frames * channels].reshape(n_frames, channels)
        chunk_len = min(n_frames, _CHUNK_FRAMES)
        gains_buf = np_mod.empty(chunk_len, dtype=np_mod.float64)  # type: ignore[attr-defined]
        steps_cache = np_mod.arange(1, chunk_len + 1, dtype=np_mod.float64)  # type: ignore[attr-defined]
        gain = 1.0
        for offset in range(0, n_frames, _CHUNK_FRAMES):
            end = min(n_frames, offset + _CHUNK_FRAMES)
            span = end - offset
            blk = sp_frames[offset:end]
            active = ((blk > _THRESH_INT16) | (blk < -_THRESH_INT16)).any(axis=1)
            gains = gains_buf[:span]
            gain = _fill_duck_gains(gains, active, span, gain, target, step_down, step_up, steps_cache, np_mod)
            scaled = np_mod.rint(bd_frames[offset:end].astype(np_mod.float64) * gains[:, None])  # type: ignore[attr-defined]
            out_frames[offset:end] = np_mod.clip(scaled, -32768, 32767).astype("<i2")  # type: ignore[attr-defined]
    if int(bd.size) > n_frames * channels:
        out[n_frames * channels :] = bd[n_frames * channels :]
    return bytes(buf)


def duck_bed_under_speech(
    speech_wav: bytes,
    bed_wav: bytes,
    *,
    attenuation_db: float = DEFAULT_MIX_DUCK_ATTENUATION_DB,
    attack_ms: float = DEFAULT_MIX_DUCK_ATTACK_MS,
    release_ms: float = DEFAULT_MIX_DUCK_RELEASE_MS,
) -> bytes:
    """Return bed audio with gain reduced where speech energy is present."""

    if not (MIN_DUCKING_ATTENUATION_DB < attenuation_db <= MAX_DUCKING_ATTENUATION_DB):
        raise mix_error("attenuation_db out of range", MIX_DUCKING_INVALID)
    if not (MIN_DUCKING_TIME_MS < attack_ms <= MAX_DUCKING_ATTACK_MS):
        raise mix_error("attack_ms out of range", MIX_DUCKING_INVALID)
    if not (MIN_DUCKING_TIME_MS < release_ms <= MAX_DUCKING_RELEASE_MS):
        raise mix_error("release_ms out of range", MIX_DUCKING_INVALID)

    sp_start, sp_size, rate_s, channels = pcm_wav_data_span(speech_wav)
    bd_start, bd_size, rate_b, bed_channels = pcm_wav_data_span(bed_wav)
    if rate_s != rate_b or channels != bed_channels:
        raise mix_error("speech and bed rates and channels must match", MIX_DUCKING_INVALID)

    if _np is not None and sys.byteorder == "little":
        return _duck_bed_np(
            speech_wav,
            bed_wav,
            (sp_start, sp_size),
            (bd_start, bd_size),
            rate_s,
            channels,
            _np,
            attenuation_db=attenuation_db,
            attack_ms=attack_ms,
            release_ms=release_ms,
        )

    speech, rate_s, channels = decode_pcm_wav(speech_wav)
    bed, _rate_b, _bed_channels = decode_pcm_wav(bed_wav)
    n = min(len(speech), len(bed))
    attack_n = max(1, int(rate_s * attack_ms / 1000.0))
    release_n = max(1, int(rate_s * release_ms / 1000.0))
    target = 10.0 ** (-attenuation_db / 20.0)
    gain = 1.0
    out = array("h")
    for i in range(0, n, channels):
        level = max(abs(speech[i + channel]) for channel in range(channels)) / 32768.0
        active = level > DEFAULT_MIX_DUCK_THRESHOLD
        gain = max(target, gain - (1.0 - target) / attack_n) if active else min(1.0, gain + (1.0 - target) / release_n)
        for channel in range(channels):
            sample = round(bed[i + channel] * gain)
            out.append(max(-32768, min(32767, sample)))
    if len(bed) > n:
        out.extend(bed[n:])
    return pcm_to_wav(out, sample_rate_hz=rate_s, channel_count=channels)
