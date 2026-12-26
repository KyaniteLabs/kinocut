"""Apply absolute track parameter envelopes before placement and crossfades."""

from __future__ import annotations

import sys
from typing import Any

from kinocut_sound.limits import MAX_MIX_AUTOMATION_WORK_UNITS
from kinocut_sound.mix._errors import MIX_INPUT_INVALID, MIX_OVER_LIMIT, mix_error
from kinocut_sound.mix._wav import decode_pcm_wav, pcm_to_wav, pcm_wav_data_span
from kinocut_sound.mix.automation import CompiledAutomation
from kinocut_sound.mix.pcm_ops import _scale_in_place, _scale_sample
from kinocut_sound.mix.static_routing import StaticRouting, _pan_scales_at, _validated_routing
from kinocut_sound.routing import PanLaw

try:
    import numpy as _np  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    _np = None

_CHUNK_FRAMES = 16_384


def _pan_scale_matrix(pan: Any, law: PanLaw, channels: int, np_mod: Any) -> Any:
    if channels == 1:
        return np_mod.ones((pan.size, 1), dtype=np_mod.float64)
    if law == PanLaw.LINEAR:
        return np_mod.stack(((1.0 - pan) / 2.0, (1.0 + pan) / 2.0), axis=1)
    if law == PanLaw.CONSTANT_POWER:
        angle = (pan + 1.0) * np_mod.pi / 4.0
        return np_mod.stack((np_mod.cos(angle), np_mod.sin(angle)), axis=1)
    return np_mod.stack((np_mod.minimum(1.0, 1.0 - pan), np_mod.minimum(1.0, 1.0 + pan)), axis=1)


class AutomatedRouting(StaticRouting):
    def __init__(self, routing, cue_tracks, channels, stem_ids, cue_ids, *, sample_rate_hz, output_frames, cue_starts):
        checked = _validated_routing(routing)
        super().__init__(checked.model_copy(update={"envelopes": ()}), cue_tracks, channels, stem_ids, cue_ids)
        self.routing = checked
        self.sample_rate_hz = sample_rate_hz
        self.automation = CompiledAutomation(checked.envelopes, sample_rate_hz, output_frames, channels)
        self.cue_starts = dict(cue_starts)
        if set(self.cue_starts) != set(self.bindings) or any(
            type(frame) is not int or frame < 0 for frame in self.cue_starts.values()
        ):
            raise mix_error("automation requires every cue's global start frame", MIX_INPUT_INVALID)

    def check_work(self, source_frames):
        work = self.automation.work_units(source_frames, self.bindings, self.channels)
        if work > MAX_MIX_AUTOMATION_WORK_UNITS:
            raise mix_error("automation exceeds structural work budget", MIX_OVER_LIMIT)
        return work

    def _decode(self, data, rate):
        samples, actual_rate, channels = decode_pcm_wav(data)
        if rate != self.sample_rate_hz or actual_rate != rate or channels != self.channels:
            raise mix_error("automated source format mismatch", MIX_INPUT_INVALID)
        return samples

    def _count_frames(self, data, rate):
        _start, size, actual_rate, channels = pcm_wav_data_span(data)
        if rate != self.sample_rate_hz or actual_rate != rate or channels != self.channels:
            raise mix_error("automated source format mismatch", MIX_INPUT_INVALID)
        return (size // 2) // channels

    def process_sources(self, sources, sample_rate_hz):
        if set(sources) != set(self.bindings):
            raise mix_error("automation source bindings mismatch", MIX_INPUT_INVALID)
        frames = {}
        for cue, data in sources.items():
            count = self._count_frames(data, sample_rate_hz)
            if self.bindings[cue] in self.automation.by_track:
                frames[cue] = count
        self.check_work(frames)
        result = {}
        for cue, data in sources.items():
            samples = self._decode(data, sample_rate_hz)
            self._process(cue, samples)
            result[cue] = pcm_to_wav(samples, sample_rate_hz=sample_rate_hz, channel_count=self.channels)
        return result

    def _process_np(self, samples, track, curves, start: int, np_mod: Any) -> None:
        n_frames = len(samples) // self.channels
        view = np_mod.frombuffer(samples, dtype="<i2").reshape(n_frames, self.channels)
        gain_curve = curves.get("gain_db")
        pan_curve = curves.get("pan_position")
        for offset in range(0, n_frames, _CHUNK_FRAMES):
            end = min(n_frames, offset + _CHUNK_FRAMES)
            f_idx = np_mod.arange(start + offset, start + end, dtype=np_mod.float64)
            if gain_curve is not None:
                gain_db = np_mod.interp(f_idx, gain_curve.frames, gain_curve.values)
                gain = np_mod.power(10.0, gain_db / 20.0)[:, None]
            else:
                gain = 10.0 ** (track.gain_db / 20.0)
            if pan_curve is not None:
                pan = np_mod.interp(f_idx, pan_curve.frames, pan_curve.values)
                scales = _pan_scale_matrix(pan, track.pan_law, self.channels, np_mod)
            else:
                scales = np_mod.array(
                    _pan_scales_at(track.pan_position, track.pan_law, self.channels), dtype=np_mod.float64
                )
            blk = view[offset:end]
            scaled = np_mod.rint(blk.astype(np_mod.float64) * (gain * scales))
            blk[:] = np_mod.clip(scaled, -32768, 32767).astype("<i2")

    def _process(self, cue, samples):
        track_id = self.bindings[cue]
        track, factors, audible = self.tracks[track_id]
        curves = self.automation.by_track.get(track_id)
        if not curves or not audible:
            _scale_in_place(samples, factors)
            return
        start = self.cue_starts[cue]
        if _np is not None and sys.byteorder == "little":
            self._process_np(samples, track, curves, start, _np)
            return
        gain_curve = curves["gain_db"].cursor(start) if "gain_db" in curves else None
        pan_curve = curves["pan_position"].cursor(start) if "pan_position" in curves else None
        for frame in range(len(samples) // self.channels):
            gain_db = gain_curve.value(start + frame) if gain_curve else track.gain_db
            pan = pan_curve.value(start + frame) if pan_curve else track.pan_position
            gain = 10 ** (gain_db / 20)
            scales = _pan_scales_at(pan, track.pan_law, self.channels)
            for channel in range(self.channels):
                index = frame * self.channels + channel
                samples[index] = _scale_sample(samples[index], gain * scales[channel])

    def receipt(self):
        receipt = super().receipt()
        receipt["algorithm"] = "automated_pcm16_ties_even_v1"
        receipt["automation"] = self.automation.receipt()
        for binding in receipt["cue_tracks"]:
            binding["start_frame"] = self.cue_starts[binding["cue_id"]]
        for track in receipt["tracks"]:
            curves = self.automation.by_track.get(track["track_id"])
            if curves:
                del track["channel_factors"]
                track["parameter_sources"] = {
                    parameter: "envelope" if parameter in curves else "track"
                    for parameter in ("gain_db", "pan_position")
                }
        return receipt
