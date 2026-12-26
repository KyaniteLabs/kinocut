"""Typed stem export and recombination."""

from __future__ import annotations

import sys
from array import array
from dataclasses import dataclass

from kinocut_sound.defaults import DEFAULT_MIX_CHANNEL_COUNT
from kinocut_sound.delivery import StemLayout, StemRecombinationPolicy
from kinocut_sound.mix._errors import MIX_INPUT_INVALID, MIX_STEM_RECOMBINE_FAILED, mix_error
from kinocut_sound.mix._wav import alloc_pcm_wav_buffer, decode_pcm_wav, pcm_to_wav, pcm_wav_data_span

try:
    import numpy as _np  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    _np = None

_CHUNK_SAMPLES = 65_536


@dataclass(frozen=True)
class StemBundle:
    """Named stem WAVs plus layout metadata."""

    layout: StemLayout
    stems: dict[str, bytes]
    sample_rate_hz: int
    channel_count: int = DEFAULT_MIX_CHANNEL_COUNT


def _validate_stem_spans(layout: StemLayout, stems: dict[str, bytes]) -> tuple[dict[str, tuple[int, int]], int, int]:
    if (
        not isinstance(layout, StemLayout)
        or not isinstance(stems, dict)
        or set(stems) != set(layout.stem_ids)
        or not stems
    ):
        raise mix_error("stems must match a nonempty declared layout", MIX_INPUT_INVALID)
    spans = {name: pcm_wav_data_span(data) for name, data in stems.items()}
    _start, first_size, rate, channels = next(iter(spans.values()))
    if any(r != rate or c != channels for _, _, r, c in spans.values()):
        raise mix_error("all stems must share rate and channels", MIX_INPUT_INVALID)
    if any(size != first_size for _, size, _, _ in spans.values()):
        raise mix_error("all stems must share frame count", MIX_INPUT_INVALID)
    return {name: (start, size) for name, (start, size, _, _) in spans.items()}, rate, channels


def _decode_stems(layout: StemLayout, stems: dict[str, bytes]) -> tuple[dict[str, array], int, int]:
    spans, rate, channels = _validate_stem_spans(layout, stems)
    decoded: dict[str, array] = {}
    for name, (start, size) in spans.items():
        if name in stems:
            arr = array("h")
            arr.frombytes(stems[name][start : start + size])
            if sys.byteorder != "little":  # pragma: no cover - big-endian hosts
                arr.byteswap()
            decoded[name] = arr
    return decoded, rate, channels


def build_stem_bundle(
    *,
    layout: StemLayout,
    stem_wavs: dict[str, bytes],
) -> StemBundle:
    _spans, rate, channels = _validate_stem_spans(layout, stem_wavs)
    return StemBundle(layout=layout, stems=dict(stem_wavs), sample_rate_hz=rate, channel_count=channels)


def _recombine_np(
    stems: dict[str, bytes],
    spans: dict[str, tuple[int, int]],
    sample_rate_hz: int,
    channels: int,
    np_mod: object,
) -> bytes:
    views = [
        np_mod.frombuffer(stems[name], dtype="<i2", offset=start, count=size // 2)  # type: ignore[attr-defined]
        for name, (start, size) in spans.items()
    ]
    length = int(views[0].size) if views else 0
    buf = alloc_pcm_wav_buffer(length, sample_rate_hz=sample_rate_hz, channel_count=channels)
    if length > 0:
        out = np_mod.frombuffer(memoryview(buf)[44:], dtype="<i2")  # type: ignore[attr-defined]
        acc = np_mod.empty(min(length, _CHUNK_SAMPLES), dtype=np_mod.int64)  # type: ignore[attr-defined]
        for offset in range(0, length, _CHUNK_SAMPLES):
            end = min(length, offset + _CHUNK_SAMPLES)
            sl = acc[: end - offset]
            sl[:] = views[0][offset:end]
            for view in views[1:]:
                sl += view[offset:end]
            np_mod.clip(sl, -32768, 32767, out=sl)  # type: ignore[attr-defined]
            out[offset:end] = sl.astype("<i2")
    return bytes(buf)


def recombine_stems(
    bundle: StemBundle,
    *,
    policy: StemRecombinationPolicy | None = None,
) -> bytes:
    """Sum matching PCM stems in int64, clamping once at final PCM16 output."""

    policy = policy or StemRecombinationPolicy()
    if not bundle.stems:
        raise mix_error("stem bundle is empty", MIX_STEM_RECOMBINE_FAILED)
    spans, rate, channels = _validate_stem_spans(bundle.layout, bundle.stems)
    if type(bundle.channel_count) is not int or bundle.channel_count != channels or bundle.sample_rate_hz != rate:
        raise mix_error("stem bundle metadata does not match audio", MIX_STEM_RECOMBINE_FAILED)
    _ = getattr(policy, "tolerance_lsb_at_24bit", 1)
    if _np is not None and sys.byteorder == "little":
        return _recombine_np(bundle.stems, spans, bundle.sample_rate_hz, channels, _np)
    parsed, _rate, _channels = _decode_stems(bundle.layout, bundle.stems)
    length = max(len(s) for s in parsed.values())
    acc = array("q", [0]) * length
    for samples in parsed.values():
        for i, v in enumerate(samples):
            acc[i] += v
    out = array("h", (max(-32768, min(32767, v)) for v in acc))
    return pcm_to_wav(out, sample_rate_hz=bundle.sample_rate_hz, channel_count=channels)


__all__ = ["StemBundle", "build_stem_bundle", "decode_pcm_wav", "recombine_stems"]
