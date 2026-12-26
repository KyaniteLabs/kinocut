"""Ordered PCM16 ambient layers with explicit, frame-based fill."""

from array import array
from dataclasses import dataclass
import sys

from kinocut_sound.limits import MAX_AMBIENT_EXTRA_REPEATS
from kinocut_sound.mix._errors import MIX_INPUT_INVALID, MIX_OVER_LIMIT, mix_error
from kinocut_sound.mix._wav import decode_pcm_wav
from kinocut_sound.mix.pcm_ops import _clamp_pcm16, _overlay, _overlay_scaled, _scale_in_place
from kinocut_sound.mix.layer_ducking import duck_layer_in_place, _checked_contract
from kinocut_sound.validation import PCM_MIX_CHANNEL_COUNTS
from kinocut_sound.world.layers import AmbientLayer, LayerStack

try:
    import numpy as _np
except ImportError:  # pragma: no cover
    _np = None


@dataclass(frozen=True)
class MixLayer:
    layer: AmbientLayer
    wav_bytes: bytes
    fill_mode: str
    crossfade_frames: int | None


def fill_plan(source_frames, target_frames, mode, crossfade_frames):
    if any(type(n) is not int or n < 1 for n in (source_frames, target_frames)):
        raise mix_error("layer source and target require positive frame counts", MIX_INPUT_INVALID)
    extra, step = 0, None
    if mode == "pad":
        if crossfade_frames is not None:
            raise mix_error("padded layers cannot declare loop crossfades", MIX_INPUT_INVALID)
    elif mode == "loop":
        if type(crossfade_frames) is not int or not 1 <= crossfade_frames < source_frames:
            raise mix_error("loop crossfade must be positive and shorter than source", MIX_INPUT_INVALID)
        step = source_frames - crossfade_frames
        extra = max(0, (target_frames - source_frames + step - 1) // step)
        if extra > MAX_AMBIENT_EXTRA_REPEATS:
            raise mix_error("layer repeat count exceeds limit", MIX_OVER_LIMIT)
    else:
        raise mix_error("unknown layer fill mode", MIX_INPUT_INVALID)
    return {
        "source_frames": source_frames,
        "target_frames": target_frames,
        "crossfade_frames": crossfade_frames,
        "step_frames": step,
        "copies": extra + 1,
        "last_seam_start_frame": extra * step if extra else None,
        "last_seam_end_frame": extra * step + crossfade_frames if extra else None,
    }


def _fill_layer_np(
    samples: array,
    channels: int,
    source_frames: int,
    target_frames: int,
    plan: dict,
    crossfade_frames: int | None,
) -> array:
    src = _np.frombuffer(samples, dtype="<i2").reshape(source_frames, channels)
    copies = plan["copies"]
    step = plan["step_frames"]
    if copies == 1 or step is None or crossfade_frames is None:
        out = _np.zeros((target_frames, channels), dtype="<i2")
        copy_len = min(source_frames, target_frames)
        out[:copy_len] = src[:copy_len]
    elif step >= crossfade_frames:
        alpha = (_np.arange(1, crossfade_frames + 1, dtype=_np.float64) / crossfade_frames)[:, None]
        seam = _np.clip(
            _np.rint(
                src[step:].astype(_np.float64) * (1.0 - alpha) + src[:crossfade_frames].astype(_np.float64) * alpha
            ),
            -32768,
            32767,
        ).astype("<i2")
        if crossfade_frames:
            seam[-1] = src[crossfade_frames - 1]
        tile = _np.concatenate((seam, src[crossfade_frames:step]), axis=0) if crossfade_frames < step else seam
        parts = [src[:step], _np.tile(tile, (copies - 1, 1)), src[step:]]
        out = _np.concatenate(parts, axis=0)[:target_frames]
    else:
        out = _np.zeros((target_frames, channels), dtype="<i2")
        copy_len = min(source_frames, target_frames)
        out[:copy_len] = src[:copy_len]
        alpha = (_np.arange(1, crossfade_frames + 1, dtype=_np.float64) / crossfade_frames)[:, None]
        for repeat in range(1, copies):
            start = repeat * step
            span = min(source_frames, target_frames - start)
            fade_len = min(crossfade_frames, span)
            if fade_len:
                blended = _np.clip(
                    _np.rint(
                        out[start : start + fade_len].astype(_np.float64) * (1.0 - alpha[:fade_len])
                        + src[:fade_len].astype(_np.float64) * alpha[:fade_len]
                    ),
                    -32768,
                    32767,
                ).astype("<i2")
                if fade_len == crossfade_frames:
                    blended[-1] = src[fade_len - 1]
                out[start : start + fade_len] = blended
            if span > fade_len:
                out[start + fade_len : start + span] = src[fade_len:span]
    canvas = array("h")
    canvas.frombytes(out.tobytes())
    return canvas


def fill_layer(samples, channels, target_frames, mode, crossfade_frames):
    if type(channels) is not int or channels not in PCM_MIX_CHANNEL_COUNTS or len(samples) % channels:
        raise mix_error("layer PCM requires complete mono/stereo frames", MIX_INPUT_INVALID)
    source_frames = len(samples) // channels
    plan = fill_plan(source_frames, target_frames, mode, crossfade_frames)
    if _np is not None and sys.byteorder == "little" and isinstance(samples, array) and samples.typecode == "h":
        return _fill_layer_np(samples, channels, source_frames, target_frames, plan, crossfade_frames)
    canvas = array("h", [0]) * (target_frames * channels)
    count = min(len(samples), len(canvas))
    canvas[:count] = samples[:count]
    for repeat in range(1, plan["copies"]):
        start = repeat * plan["step_frames"]
        for frame in range(min(source_frames, target_frames - start)):
            alpha = (frame + 1) / crossfade_frames if frame < crossfade_frames else 1
            for channel in range(channels):
                index = (start + frame) * channels + channel
                value = samples[frame * channels + channel]
                if alpha != 1:
                    value = round(canvas[index] * (1 - alpha) + value * alpha)
                canvas[index] = max(-32768, min(32767, value))
    return canvas


def _decode_layer(item, sample_rate_hz, channels, target_frames):
    samples, rate, actual_channels = decode_pcm_wav(item.wav_bytes)
    if rate != sample_rate_hz or actual_channels != channels:
        raise mix_error("layer source format mismatch", MIX_INPUT_INVALID)
    fill_plan(len(samples) // channels, target_frames, item.fill_mode, item.crossfade_frames)
    return samples


def apply_layers(canvases, layers, sample_rate_hz, channels, ducking=None):
    """Validate every source, add one layer scratch at a time, return shapes."""
    if not layers:
        if ducking is not None:
            raise mix_error("layer ducking requires explicit layers", MIX_INPUT_INVALID)
        return (), None
    if "ambience" not in canvases:
        raise mix_error("layers require an ambience stem", MIX_INPUT_INVALID)
    ducking = _checked_contract(ducking) if ducking is not None else None
    stack = LayerStack(tuple(item.layer for item in layers), ducking=ducking)
    if ducking is not None and (
        ducking.target_bus_id != "ambience"
        or ducking.source_bus_id == "ambience"
        or ducking.source_bus_id not in canvases
    ):
        raise mix_error("layer ducking requires a distinct declared source bus", MIX_INPUT_INVALID)
    detector = canvases[ducking.source_bus_id] if ducking is not None else None
    summary = None
    ambience = canvases["ambience"]
    target_frames = len(ambience) // channels
    wide_ambience = ambience if isinstance(ambience, array) and ambience.typecode == "d" else array("d", ambience)
    source_frames = []
    for item, state in zip(layers, stack.mix(), strict=True):
        samples = _decode_layer(item, sample_rate_hz, channels, target_frames)
        frames = len(samples) // channels
        source_frames.append(frames)
        if state.audible:
            gain = 10 ** (state.effective_gain_db / 20)
            peak = max((abs(sample) for sample in samples), default=0)
            if peak * gain <= 32767:
                _scale_in_place(samples, (gain,) * channels)
                filled = fill_layer(samples, channels, target_frames, item.fill_mode, item.crossfade_frames)
                if detector is not None:
                    summary = duck_layer_in_place(filled, detector, channels, sample_rate_hz, stack.ducking)
                _overlay(wide_ambience, filled, 0)
            else:
                filled = fill_layer(samples, channels, target_frames, item.fill_mode, item.crossfade_frames)
                if detector is not None:
                    summary = duck_layer_in_place(filled, detector, channels, sample_rate_hz, stack.ducking)
                _overlay_scaled(wide_ambience, filled, gain)
            del filled
    if wide_ambience is not ambience:
        for index, value in enumerate(wide_ambience):
            ambience[index] = _clamp_pcm16(value)
    if detector is not None and summary is None:
        summary = duck_layer_in_place(None, detector, channels, sample_rate_hz, stack.ducking)
    return tuple(source_frames), summary
