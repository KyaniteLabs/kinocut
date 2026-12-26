"""Behavioral tests for the pure-Python legacy DSP fallback and package init."""

from __future__ import annotations

import math
import struct
import wave
from pathlib import Path

import pytest

import kinocut.audio_engine._legacy_core as legacy
import kinocut.audio_engine.integrations as integrations
from kinocut.errors import MCPVideoError

SR = 8000
DUR = 0.08
EXPECTED_N = int(SR * DUR)


def _rms(samples: list[float]) -> float:
    return math.sqrt(sum(s * s for s in samples) / len(samples)) if samples else 0.0


def test_integrations_package_importable() -> None:
    assert integrations.__name__ == "kinocut.audio_engine.integrations"


@pytest.mark.parametrize(
    "fn,kwargs",
    [
        (legacy.generate_sine, {"frequency": 440.0}),
        (legacy.generate_square, {"frequency": 440.0}),
        (legacy.generate_sawtooth, {"frequency": 440.0}),
        (legacy.generate_triangle, {"frequency": 440.0}),
        (legacy.generate_noise, {}),
        (legacy.generate_pulse, {"frequency": 440.0, "width": 0.25}),
        (legacy.generate_supersaw, {"frequency": 220.0, "detune": 0.02, "voices": 3}),
        (legacy.generate_pluck, {"frequency": 330.0, "decay": 0.99}),
        (legacy.generate_fm, {"frequency": 440.0, "ratio": 2.0, "index": 3.0}),
    ],
)
def test_oscillators_emit_bounded_non_silent_pcm(fn, kwargs: dict) -> None:
    pcm = fn(duration=DUR, sample_rate=SR, amplitude=0.5, **kwargs)
    samples = legacy._pcm_to_float(pcm, sample_width=2, channels=1)
    assert len(samples) == EXPECTED_N
    assert all(math.isfinite(s) and -1.0 <= s <= 1.0 for s in samples)
    assert max(abs(s) for s in samples) > 0.05


@pytest.mark.parametrize("color", ["white", "pink", "brown", "blue"])
def test_colored_noise_variants_and_invalid_frequency(color: str) -> None:
    pcm = legacy.generate_colored_noise(DUR, sample_rate=SR, amplitude=0.4, color=color)
    samples = legacy._pcm_to_float(pcm, sample_width=2, channels=1)
    assert len(samples) == EXPECTED_N
    assert max(abs(s) for s in samples) == pytest.approx(0.4, abs=0.05)

    for fn in (
        legacy.generate_sawtooth,
        legacy.generate_triangle,
        legacy.generate_pulse,
        legacy.generate_supersaw,
        legacy.generate_pluck,
        legacy.generate_fm,
    ):
        with pytest.raises(MCPVideoError):
            fn(0.0, DUR, sample_rate=SR)


def test_filters_and_time_effects_behave_physically() -> None:
    low = legacy._pcm_to_float(legacy.generate_sine(200.0, DUR, sample_rate=SR, amplitude=0.8))
    high = legacy._pcm_to_float(legacy.generate_sine(3000.0, DUR, sample_rate=SR, amplitude=0.8))
    assert _rms(legacy.apply_lowpass(low, 400.0, SR)) > _rms(legacy.apply_lowpass(high, 400.0, SR))
    assert _rms(legacy.apply_highpass(high, 1500.0, SR)) > _rms(legacy.apply_highpass(low, 1500.0, SR))

    env = legacy.apply_envelope(low, 0.02, 0.02, 0.5, 0.02, DUR, SR)
    assert abs(env[0]) < 1e-6 and len(env) == len(low)

    faded = legacy.apply_fade(low, 0.02, 0.02, DUR, SR)
    assert abs(faded[0]) < 1e-6 and abs(faded[-1]) < max(abs(s) for s in low)

    for processed in (
        legacy.apply_reverb(low, room_size=0.4, damping=0.4, wet_level=0.3, sample_rate=SR),
        legacy.apply_delay(low, delay_time=0.01, feedback=0.3, mix=0.4, sample_rate=SR),
        legacy.apply_chorus(low, rate=1.5, depth=0.002, voices=2, mix=0.5, sample_rate=SR),
        legacy.apply_flanger(low, rate=0.5, depth=0.002, feedback=0.4, mix=0.4, sample_rate=SR),
        legacy.apply_distortion(low, drive=0.6, tone=0.5, type_="soft", sample_rate=SR),
        legacy.apply_distortion(low, drive=0.6, tone=0.5, type_="tube", sample_rate=SR),
        legacy.apply_distortion(low, drive=0.6, tone=0.5, type_="bit", sample_rate=SR),
        legacy.apply_compressor(low, threshold=0.3, ratio=4.0, attack=0.01, release=0.05, makeup=1.1, sample_rate=SR),
        legacy.apply_eq(
            low, low_gain=3.0, mid_gain=0.0, high_gain=-3.0, low_freq=300.0, high_freq=2000.0, sample_rate=SR
        ),
        legacy.apply_tremolo(low, rate=10.0, depth=0.5, sample_rate=SR),
        legacy.apply_vibrato(low, rate=8.0, depth=0.002, sample_rate=SR),
    ):
        assert len(processed) == len(low)
        assert all(math.isfinite(s) and -1.0 <= s <= 1.0 for s in processed)


def test_pan_width_pcm_widths_and_wav_roundtrip(tmp_path: Path) -> None:
    mono = legacy._pcm_to_float(legacy.generate_sine(440.0, DUR, sample_rate=SR, amplitude=0.5))
    left_stereo = legacy.apply_pan(mono, pan=-1.0)
    assert len(left_stereo) == len(mono)
    assert _rms([pair[0] for pair in left_stereo]) > _rms([pair[1] for pair in left_stereo])

    widened = legacy.apply_width(legacy.apply_pan(mono, pan=0.25), width=1.5)
    assert len(widened) == len(mono)
    assert legacy.apply_width(mono, width=1.5) == mono

    raw_1 = bytes([0, 128, 255])
    raw_2 = struct.pack("<hh", -16384, 16384)
    raw_3 = (1000).to_bytes(3, "little", signed=True) + (-1000).to_bytes(3, "little", signed=True)
    raw_4 = struct.pack("<ii", -1000000, 1000000)
    for width, payload in ((1, raw_1), (2, raw_2), (3, raw_3), (4, raw_4)):
        decoded = legacy._pcm_to_float(payload, sample_width=width, channels=1)
        assert len(decoded) == len(payload) // width
    stereo_decoded = legacy._pcm_to_float(raw_2, sample_width=2, channels=2)
    assert len(stereo_decoded) == 1 and abs(stereo_decoded[0]) < 1e-4

    with pytest.raises(MCPVideoError):
        legacy._pcm_to_float(b"\x00", sample_width=5, channels=1)

    pcm_bytes = legacy._float_to_pcm(mono)
    wav_path = tmp_path / "tone.wav"
    assert legacy.write_wav(pcm_bytes, str(wav_path), sample_rate=SR, channels=1) == str(wav_path)
    with wave.open(str(wav_path), "rb") as handle:
        assert handle.getnchannels() == 1
        assert handle.getsampwidth() == 2
        assert handle.getframerate() == SR
        assert handle.getnframes() == len(mono)
