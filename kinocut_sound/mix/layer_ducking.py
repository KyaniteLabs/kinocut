"""Linked ambient-layer envelopes with exact frame endpoints and recovery evidence."""

from array import array
from math import ceil
import sys

from kinocut_sound.defaults import DEFAULT_MIX_DUCK_THRESHOLD
from kinocut_sound.mix._errors import MIX_DUCKING_INVALID, mix_error
from kinocut_sound.mix.pcm_ops import _scale_sample
from kinocut_sound.validation import PCM_MIX_CHANNEL_COUNTS
from kinocut_sound.world.layers import DuckingContract

try:
    import numpy as _np
except ImportError:  # pragma: no cover
    _np = None


def _checked_contract(contract):
    try:
        return DuckingContract.model_validate(contract.model_dump(mode="python"))
    except (AttributeError, ValueError, TypeError) as exc:
        raise mix_error("invalid layer ducking contract", MIX_DUCKING_INVALID) from exc


def ducking_parameters(contract, sample_rate_hz):
    if type(sample_rate_hz) is not int or sample_rate_hz < 1:
        raise mix_error("ducking requires a positive sample rate", MIX_DUCKING_INVALID)
    checked = _checked_contract(contract)
    return {
        "algorithm": "linked_layer_ducking_v1",
        "contract": checked.model_dump(mode="json"),
        "detector_threshold": DEFAULT_MIX_DUCK_THRESHOLD,
        "source_position": "after_clips_before_bus_gain",
        "target_scope": "explicit_layers_only",
        "attack_frames": max(1, ceil(checked.attack_ms * sample_rate_hz / 1000)),
        "release_frames": max(1, ceil(checked.release_ms * sample_rate_hz / 1000)),
        "recovery_frames": max(1, ceil(checked.recovery_ms * sample_rate_hz / 1000)),
    }


class _Envelope:
    def __init__(self, parameters):
        self.parameters = parameters
        self.target = 10 ** (-parameters["contract"]["attenuation_db"] / 20)
        self.gain = self.minimum = self.start = 1.0
        self.active = self.ramping = False
        self.elapsed = self.active_frames = self.runs = self.releases = self.max_release = 0

    def step(self, active):
        self.active_frames += int(active)
        if active != self.active:
            self.runs += int(active)
            self.start, self.elapsed, self.ramping = self.gain, 0, True
            self.active = active
        if self.ramping:
            self.elapsed += 1
            frames = self.parameters["attack_frames" if active else "release_frames"]
            destination = self.target if active else 1.0
            if self.elapsed >= frames:
                self.gain, self.ramping = destination, False
                if not active:
                    self.releases += 1
                    self.max_release = max(self.max_release, self.elapsed)
            else:
                self.gain = self.start + (destination - self.start) * self.elapsed / frames
                self.gain = max(self.target, min(1.0, self.gain))
        self.minimum = min(self.minimum, self.gain)
        return self.gain

    def summary(self):
        truncated = self.elapsed if self.ramping and not self.active else 0
        return {
            "active_frames": self.active_frames,
            "activity_runs": self.runs,
            "minimum_gain": self.minimum,
            "final_gain": self.gain,
            "completed_releases": self.releases,
            "max_release_frames": self.max_release,
            "truncated_release_frames": truncated,
            "truncated_recovery": bool(truncated),
            "final_detector_active": self.active,
            "recovery_status": "pass" if self.releases else "not_exercised",
        }


def duck_layer_in_place(samples, detector, channels, sample_rate_hz, contract):
    """Apply a linked envelope; samples=None measures an all-inactive stack."""
    return duck_pcm_in_place(samples, detector, channels, sample_rate_hz, contract)


def _duck_pcm_np(samples, detector, channels: int, params: dict, threshold: float) -> dict:
    """Vectorized run-segmented ducking envelope matching ``_Envelope`` bit-for-bit."""
    n_frames = len(detector) // channels
    target = 10 ** (-params["contract"]["attenuation_db"] / 20)
    attack_frames = params["attack_frames"]
    release_frames = params["release_frames"]
    gain = minimum = start_gain = 1.0
    prev_active = ramping = False
    elapsed = active_frames = runs = releases = max_release = 0

    if n_frames > 0:
        det = _np.frombuffer(detector, dtype="<i2").reshape(n_frames, channels).astype(_np.int32)
        active = (_np.abs(det).max(axis=1) / 32768.0) > threshold
        active_frames = int(active.sum())
        changes = _np.flatnonzero(active[1:] != active[:-1]) + 1
        starts = _np.concatenate((_np.array([0], dtype=changes.dtype), changes))
        ends = _np.concatenate((changes, _np.array([n_frames], dtype=changes.dtype)))
        gains = _np.empty(n_frames, dtype=_np.float64) if samples is not None else None
        for s_raw, e_raw in zip(starts.tolist(), ends.tolist(), strict=True):
            is_active = bool(active[s_raw])
            length = e_raw - s_raw
            if is_active != prev_active:
                runs += int(is_active)
                start_gain, elapsed, ramping = gain, 0, True
                prev_active = is_active
            if ramping:
                ramp_frames = attack_frames if is_active else release_frames
                dest = target if is_active else 1.0
                ramp_len = min(length, ramp_frames)
                steps = _np.arange(1, ramp_len + 1, dtype=_np.float64)
                seg = _np.clip(start_gain + (dest - start_gain) * steps / ramp_frames, target, 1.0)
                if length >= ramp_frames:
                    seg[-1] = dest
                    gain, ramping, elapsed = dest, False, ramp_frames
                    if not is_active:
                        releases += 1
                        max_release = max(max_release, ramp_frames)
                else:
                    gain, elapsed = float(seg[-1]), length
                minimum = min(minimum, float(seg.min()))
                if gains is not None:
                    gains[s_raw : s_raw + ramp_len] = seg
                    if length > ramp_frames:
                        gains[s_raw + ramp_len : e_raw] = dest
            else:
                minimum = min(minimum, gain)
                if gains is not None:
                    gains[s_raw:e_raw] = gain
        if samples is not None and gains is not None:
            tgt = _np.frombuffer(samples, dtype="<i2").reshape(n_frames, channels)
            tgt[:] = _np.clip(_np.rint(tgt.astype(_np.float64) * gains[:, None]), -32768, 32767).astype("<i2")

    truncated = elapsed if ramping and not prev_active else 0
    return {
        "active_frames": active_frames,
        "activity_runs": runs,
        "minimum_gain": minimum,
        "final_gain": gain,
        "completed_releases": releases,
        "max_release_frames": max_release,
        "truncated_release_frames": truncated,
        "truncated_recovery": bool(truncated),
        "final_detector_active": prev_active,
        "recovery_status": "pass" if releases else "not_exercised",
    }


def duck_pcm_in_place(samples, detector, channels, sample_rate_hz, contract):
    """Shared PCM envelope kernel; callers provide their own detector-scope evidence."""
    if (
        type(channels) is not int
        or channels not in PCM_MIX_CHANNEL_COUNTS
        or len(detector) % channels
        or (samples is not None and len(samples) != len(detector))
    ):
        raise mix_error("layer detector and target require matching complete frames", MIX_DUCKING_INVALID)
    params = ducking_parameters(contract, sample_rate_hz)
    threshold = DEFAULT_MIX_DUCK_THRESHOLD
    if (
        _np is not None
        and sys.byteorder == "little"
        and isinstance(detector, array)
        and detector.typecode == "h"
        and (samples is None or (isinstance(samples, array) and samples.typecode == "h"))
    ):
        return _duck_pcm_np(samples, detector, channels, params, threshold)
    envelope = _Envelope(params)
    for index in range(0, len(detector), channels):
        level = max(abs(detector[index + channel]) for channel in range(channels)) / 32768.0
        gain = envelope.step(level > threshold)
        if samples is not None:
            for channel in range(channels):
                samples[index + channel] = _scale_sample(samples[index + channel], gain)
    return envelope.summary()
