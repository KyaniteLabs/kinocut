"""Legacy pure-Python audio synthesis fallback.

This compatibility-focused engine intentionally avoids NumPy and external
dependencies. It trades performance for availability when the professional DSP
backend cannot be imported.
"""

from __future__ import annotations

import math
import random
import sys
import wave
from array import array
from itertools import accumulate, chain

from kinocut.errors import MCPVideoError
from kinocut.ffmpeg_helpers import _atomic_output, _open_staged_writer
from kinocut.validation_errors import rejected_value

DEFAULT_SAMPLE_RATE = 44100
DEFAULT_CHANNELS = 1
DEFAULT_SAMPLE_WIDTH = 2  # 16-bit


def _require_positive_frequency(frequency: float) -> None:
    if (
        isinstance(frequency, bool)
        or not isinstance(frequency, (int, float))
        or not math.isfinite(frequency)
        or frequency <= 0
    ):
        raise MCPVideoError(
            "frequency must be greater than 0",
            error_type="validation_error",
            code="invalid_frequency",
        )


def _require_cutoff(cutoff: object, sample_rate: int) -> float:
    """A filter cutoff must be a real frequency below Nyquist."""
    try:
        value = math.nan if isinstance(cutoff, bool) else float(cutoff)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        value = math.nan
    nyquist = sample_rate / 2.0
    if not (0.0 < value < nyquist):
        raise MCPVideoError(
            f"Filter cutoff must be greater than 0 and below the Nyquist frequency ({nyquist:g} Hz), "
            f"got {rejected_value(cutoff)}",
            error_type="validation_error",
            code="invalid_parameter",
        )
    return value


def _float_to_pcm(samples: list[float] | list[list[float]]) -> bytes:
    """Convert float samples (-1 to 1) to 16-bit PCM bytes."""
    flat = chain.from_iterable(samples) if samples and isinstance(samples[0], list) else samples
    pcm = array("h", (int(max(-1.0, min(1.0, v)) * 32767) for v in flat))
    if sys.byteorder == "big":
        pcm.byteswap()
    return pcm.tobytes()


def _pcm_to_float(
    pcm_bytes: bytes, sample_width: int = DEFAULT_SAMPLE_WIDTH, channels: int = DEFAULT_CHANNELS
) -> list[float]:
    """Convert PCM bytes to mono float samples."""
    if sample_width not in {1, 2, 3, 4}:
        raise MCPVideoError(
            f"Unsupported PCM sample width: {sample_width}",
            error_type="validation_error",
            code="invalid_sample_width",
        )
    frame_width = sample_width * channels
    n_frames = len(pcm_bytes) // frame_width
    usable = pcm_bytes[: n_frames * frame_width]
    if sample_width == 1:
        raw: list[int] | array | bytes = usable
        offset, inv = -128, 1.0 / 128.0
    elif sample_width == 3:
        raw = [int.from_bytes(usable[i : i + 3], "little", signed=True) for i in range(0, len(usable), 3)]
        offset, inv = 0, 1.0 / 8388607.0
    else:
        arr = array("h" if sample_width == 2 else "i")
        arr.frombytes(usable)
        if sys.byteorder == "big":
            arr.byteswap()
        raw = arr
        offset, inv = 0, 1.0 / (32767.0 if sample_width == 2 else 2147483647.0)
    if channels == 1:
        return [(v + offset) * inv for v in raw] if offset else [v * inv for v in raw]
    scale = inv / channels
    grouped = zip(*([iter(raw)] * channels), strict=False)
    if offset:
        return [(sum(frame) + offset * channels) * scale for frame in grouped]
    return [sum(frame) * scale for frame in grouped]


def _normalize_samples(samples: list[float], amplitude: float) -> list[float]:
    max_value = max((abs(s) for s in samples), default=0.0)
    if max_value == 0:
        return samples
    scale = amplitude / max_value
    return [s * scale for s in samples]


def _smooth_samples(samples: list[float], window: int) -> list[float]:
    n = len(samples)
    if n == 0:
        return []
    prefix = [0.0, *accumulate(samples)]
    if 2 * window >= n:
        return [
            (prefix[min(n, i + window + 1)] - prefix[max(0, i - window)])
            / (min(n, i + window + 1) - max(0, i - window))
            for i in range(n)
        ]
    left = [prefix[i + window + 1] / (i + window + 1) for i in range(window)]
    inv = 1.0 / (2 * window + 1)
    mid = [(prefix[i + window + 1] - prefix[i - window]) * inv for i in range(window, n - window)]
    right = [(prefix[n] - prefix[i - window]) / (n - i + window) for i in range(n - window, n)]
    return left + mid + right


def _limit_samples(samples: list[float]) -> list[float]:
    return [max(-1.0, min(1.0, s)) for s in samples]


# ---------------------------------------------------------------------------
# Waveform Generation
# ---------------------------------------------------------------------------


def generate_sine(
    frequency: float, duration: float, sample_rate: int = DEFAULT_SAMPLE_RATE, amplitude: float = 0.5
) -> bytes:
    """Generate a sine wave."""
    _require_positive_frequency(frequency)
    w = math.tau * frequency / sample_rate
    return _float_to_pcm([amplitude * math.sin(w * i) for i in range(int(sample_rate * duration))])


def generate_square(
    frequency: float, duration: float, sample_rate: int = DEFAULT_SAMPLE_RATE, amplitude: float = 0.5
) -> bytes:
    """Generate a square wave."""
    _require_positive_frequency(frequency)
    w = math.tau * frequency / sample_rate
    return _float_to_pcm([amplitude * (1 if math.sin(w * i) >= 0 else -1) for i in range(int(sample_rate * duration))])


def generate_sawtooth(
    frequency: float, duration: float, sample_rate: int = DEFAULT_SAMPLE_RATE, amplitude: float = 0.5
) -> bytes:
    """Generate a sawtooth wave."""
    _require_positive_frequency(frequency)
    period = sample_rate / frequency
    return _float_to_pcm([amplitude * (2 * ((i % period) / period) - 1) for i in range(int(sample_rate * duration))])


def generate_triangle(
    frequency: float, duration: float, sample_rate: int = DEFAULT_SAMPLE_RATE, amplitude: float = 0.5
) -> bytes:
    """Generate a triangle wave."""
    _require_positive_frequency(frequency)
    period = sample_rate / frequency
    n = int(sample_rate * duration)
    out = []
    for i in range(n):
        phase = (i % period) / period
        val = 4 * phase if phase < 0.25 else (2 - 4 * phase if phase < 0.75 else 4 * phase - 4)
        out.append(amplitude * val)
    return _float_to_pcm(out)


def generate_noise(duration: float, sample_rate: int = DEFAULT_SAMPLE_RATE, amplitude: float = 0.3) -> bytes:
    """Generate white noise."""
    return _float_to_pcm([amplitude * (random.random() * 2 - 1) for _ in range(int(sample_rate * duration))])


def generate_pulse(
    frequency: float,
    duration: float,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    amplitude: float = 0.5,
    width: float = 0.25,
) -> bytes:
    """Generate a pulse wave."""
    _require_positive_frequency(frequency)
    width = max(0.01, min(0.99, width))
    period = sample_rate / frequency
    return _float_to_pcm(
        [amplitude * (1.0 if (i % period) / period < width else -1.0) for i in range(int(sample_rate * duration))]
    )


def generate_supersaw(
    frequency: float,
    duration: float,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    amplitude: float = 0.5,
    detune: float = 0.02,
    voices: int = 7,
) -> bytes:
    """Generate detuned sawtooth voices."""
    _require_positive_frequency(frequency)
    voices = max(1, int(voices))
    periods = []
    for voice in range(voices):
        spread = (voice - (voices - 1) / 2) / ((voices - 1) / 2) if voices > 1 else 0.0
        detuned_frequency = frequency * (1.0 + spread * detune)
        if detuned_frequency <= 0:
            raise MCPVideoError(
                "detune produces a non-positive voice frequency",
                error_type="validation_error",
                code="invalid_detune",
            )
        periods.append(sample_rate / detuned_frequency)
    scale = amplitude / voices
    return _float_to_pcm(
        [scale * sum(2 * ((i % p) / p) - 1 for p in periods) for i in range(int(sample_rate * duration))]
    )


def generate_colored_noise(
    duration: float,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    amplitude: float = 0.3,
    color: str = "white",
) -> bytes:
    """Generate white, pink-ish, brown, or blue noise."""
    white = [random.random() * 2 - 1 for _ in range(int(sample_rate * duration))]
    if color == "brown":
        acc = 0.0
        samples = [acc := max(-1.0, min(1.0, acc + s * 0.02)) for s in white]
    elif color == "blue":
        prev = white[0] if white else 0.0
        samples = []
        for s in white:
            samples.append(s - prev)
            prev = s
    elif color == "pink":
        samples = _smooth_samples(white, window=8)
    else:
        samples = white
    return _float_to_pcm(_normalize_samples(samples, amplitude))


def generate_pluck(
    frequency: float,
    duration: float,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    amplitude: float = 0.5,
    decay: float = 0.995,
) -> bytes:
    """Generate a simple Karplus-Strong pluck."""
    _require_positive_frequency(frequency)
    delay = max(1, int(sample_rate / frequency))
    buffer = [random.random() * 2 - 1 for _ in range(delay)]
    samples = []
    index = 0
    for _ in range(int(sample_rate * duration)):
        sample = buffer[index]
        next_index = (index + 1) % delay
        buffer[index] = decay * 0.5 * (sample + buffer[next_index])
        samples.append(sample)
        index = next_index
    return _float_to_pcm(_normalize_samples(samples, amplitude))


def generate_fm(
    frequency: float,
    duration: float,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    amplitude: float = 0.5,
    ratio: float = 2.0,
    index: float = 5.0,
) -> bytes:
    """Generate a two-operator FM tone."""
    _require_positive_frequency(frequency)
    wc = math.tau * frequency / sample_rate
    wm = wc * ratio
    return _float_to_pcm(
        [amplitude * math.sin(wc * i + index * math.sin(wm * i)) for i in range(int(sample_rate * duration))]
    )


# ---------------------------------------------------------------------------
# Effects
# ---------------------------------------------------------------------------


def apply_envelope(
    samples: list[float],
    attack: float,
    decay: float,
    sustain: float,
    release: float,
    duration: float,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
) -> list[float]:
    """Apply ADSR envelope to samples."""
    del duration
    a_n, d_n, r_n = int(attack * sample_rate), int(decay * sample_rate), int(release * sample_rate)
    s_n = len(samples) - a_n - d_n - r_n
    ad_n, ads_n = a_n + d_n, a_n + d_n + max(0, s_n)
    result = []
    for i, sample in enumerate(samples):
        if i < a_n and a_n > 0:
            env = i / a_n
        elif i < ad_n and d_n > 0:
            env = 1 - (1 - sustain) * ((i - a_n) / d_n)
        elif i < ads_n:
            env = sustain
        elif r_n > 0:
            env = sustain * (1 - (i - a_n - d_n - s_n) / r_n)
        else:
            env = 0
        result.append(sample * env)
    return result


def apply_fade(samples: list[float], fade_in: float, fade_out: float, duration: float, sample_rate: int) -> list[float]:
    """Apply fade in/out to samples."""
    del duration
    n = len(samples)
    fi_n, fo_n = int(fade_in * sample_rate), int(fade_out * sample_rate)
    result = []
    for i, sample in enumerate(samples):
        env = 1.0
        if fi_n > 0 and i < fi_n:
            env = i / fi_n
        if fo_n > 0 and i >= n - fo_n:
            env = (n - i) / fo_n
        result.append(sample * env)
    return result


def apply_lowpass(samples: list[float], cutoff: float, sample_rate: int = DEFAULT_SAMPLE_RATE) -> list[float]:
    """Simple lowpass filter."""
    cutoff = _require_cutoff(cutoff, sample_rate)
    if not samples:
        return []
    rc = 1.0 / (math.tau * cutoff)
    dt = 1.0 / sample_rate
    alpha = dt / (rc + dt)
    prev = samples[0]
    result = [prev]
    for s in samples[1:]:
        prev = prev + alpha * (s - prev)
        result.append(prev)
    return result


def apply_highpass(samples: list[float], cutoff: float, sample_rate: int = DEFAULT_SAMPLE_RATE) -> list[float]:
    """Simple highpass filter."""
    cutoff = _require_cutoff(cutoff, sample_rate)
    if not samples:
        return []
    rc = 1.0 / (math.tau * cutoff)
    dt = 1.0 / sample_rate
    alpha = rc / (rc + dt)
    prev_out = prev_in = samples[0]
    result = [prev_out]
    for s in samples[1:]:
        prev_out = alpha * (prev_out + s - prev_in)
        prev_in = s
        result.append(prev_out)
    return result


def _comb_filter(samples: list[float], delay: int, feedback: float, damping: float) -> list[float]:
    """Simple comb filter for reverb using a circular buffer."""
    buffer = [0.0] * delay
    ptr = 0
    keep = 1.0 - damping
    result = []
    for sample in samples:
        output = sample + buffer[ptr] * feedback
        buffer[ptr] = output * keep
        ptr = (ptr + 1) % delay
        result.append(output)
    return result


def apply_reverb(
    samples: list[float],
    room_size: float = 0.5,
    damping: float = 0.5,
    wet_level: float = 0.2,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
) -> list[float]:
    """Simple comb filter reverb accumulating into one buffer."""
    n = len(samples)
    base = max(1, int(0.03 * sample_rate * max(0.0, room_size)))
    wet_acc = array("d", [0.0]) * n
    for s, g in ((1.0, 0.805), (0.97, 0.827), (0.94, 0.783), (0.91, 0.812)):
        comb = _comb_filter(samples, max(1, int(base * s)), g, damping)
        for i in range(n):
            wet_acc[i] += comb[i]
    dry_level = 1.0 - wet_level
    wet_scale = 0.25 * wet_level
    return [samples[i] * dry_level + wet_acc[i] * wet_scale for i in range(n)]


def apply_delay(
    samples: list[float],
    delay_time: float = 0.3,
    feedback: float = 0.4,
    mix: float = 0.3,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
) -> list[float]:
    """Apply a basic feedback delay."""
    delay = max(1, int(delay_time * sample_rate))
    buffer = [0.0] * delay
    index = 0
    dry_mix = 1.0 - mix
    result = []
    for sample in samples:
        delayed = buffer[index]
        buffer[index] = sample + delayed * feedback
        index = (index + 1) % delay
        result.append(sample * dry_mix + delayed * mix)
    return result


def _modulated_wet(
    samples: list[float], rate: float, depth: float, voices: int, sample_rate: int, extra: float
) -> list[float]:
    max_delay = max(1, int((depth + extra) * sample_rate))
    padded = [0.0] * max_delay + samples
    w = math.tau * rate / sample_rate
    scale = depth * sample_rate * 0.5
    phases = [v * (math.tau / voices) for v in range(voices)]
    return [
        sum(padded[max_delay + i - min(max_delay, int(scale * (1.0 + math.sin(w * i + p))))] for p in phases) / voices
        for i in range(len(samples))
    ]


def apply_chorus(
    samples: list[float],
    rate: float = 1.5,
    depth: float = 0.002,
    voices: int = 3,
    mix: float = 0.5,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
) -> list[float]:
    """Apply a lightweight modulated multi-voice delay."""
    wet = _modulated_wet(samples, rate, depth, max(1, int(voices)), sample_rate, 0.005)
    dry_mix = 1.0 - mix
    return [s * dry_mix + w * mix for s, w in zip(samples, wet, strict=False)]


def apply_flanger(
    samples: list[float],
    rate: float = 0.5,
    depth: float = 0.003,
    feedback: float = 0.5,
    mix: float = 0.5,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
) -> list[float]:
    """Apply a lightweight flanger."""
    max_delay = max(1, int((depth + 0.002) * sample_rate))
    buffer = [0.0] * max_delay
    write_index = 0
    w = math.tau * rate / sample_rate
    scale = depth * sample_rate * 0.5
    result = []
    for i, sample in enumerate(samples):
        delay = min(max_delay - 1, int(scale * (1.0 + math.sin(w * i))))
        delayed = buffer[(write_index + (max_delay - 1 - delay)) % max_delay]
        result.append(sample + delayed * mix)
        buffer[write_index] = sample + delayed * feedback
        write_index = (write_index + 1) % max_delay
    return _limit_samples(result)


def apply_distortion(
    samples: list[float],
    drive: float = 0.5,
    tone: float = 0.5,
    type_: str = "soft",
    sample_rate: int = DEFAULT_SAMPLE_RATE,
) -> list[float]:
    """Apply soft, tube-like, or bit-crush distortion."""
    del tone, sample_rate
    if type_ not in {"soft", "tube", "bit"}:
        raise MCPVideoError(
            f"distortion type must be one of ['bit', 'soft', 'tube'], got {rejected_value(type_)}",
            error_type="validation_error",
            code="invalid_parameter",
        )
    if type_ == "bit":
        steps = max(2, int(256 * (1.0 - min(0.95, drive))))
        return [round(s * steps) / steps for s in samples]
    amount = 1.0 + drive * (5.0 if type_ == "tube" else 10.0)
    return [math.tanh(s * amount) for s in samples]


def apply_compressor(
    samples: list[float],
    threshold: float = 0.5,
    ratio: float = 4.0,
    attack: float = 0.01,
    release: float = 0.1,
    makeup: float = 1.0,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
) -> list[float]:
    """Apply simple peak compression."""
    del attack, release, sample_rate
    inv_ratio = 1.0 / max(1.0, ratio)
    return _limit_samples(
        [
            (math.copysign(threshold + (abs(s) - threshold) * inv_ratio, s) if abs(s) > threshold else s) * makeup
            for s in samples
        ]
    )


def apply_eq(
    samples: list[float],
    low_gain: float = 0.0,
    mid_gain: float = 0.0,
    high_gain: float = 0.0,
    low_freq: float = 200.0,
    high_freq: float = 4000.0,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
) -> list[float]:
    """Apply a simple three-band gain approximation."""
    low = apply_lowpass(samples, low_freq, sample_rate)
    high = apply_highpass(samples, high_freq, sample_rate)
    lm, mm, hm = 10 ** (low_gain / 20), 10 ** (mid_gain / 20), 10 ** (high_gain / 20)
    return _limit_samples(
        [lo * lm + (s - lo - hi) * mm + hi * hm for s, lo, hi in zip(samples, low, high, strict=False)]
    )


def apply_pan(samples: list[float], pan: float = 0.0) -> list[list[float]]:
    """Convert mono samples to constant-power stereo."""
    angle = (max(-1.0, min(1.0, pan)) + 1.0) * math.pi / 4.0
    lg, rg = math.cos(angle), math.sin(angle)
    return [[s * lg, s * rg] for s in samples]


def apply_width(samples: list[float] | list[list[float]], width: float = 1.0) -> list[float] | list[list[float]]:
    """Apply mid-side stereo width to stereo samples."""
    if not samples or not isinstance(samples[0], list):
        return samples
    half_w = 0.5 * width
    return [[(lt + rt) * 0.5 - (rt - lt) * half_w, (lt + rt) * 0.5 + (rt - lt) * half_w] for lt, rt in samples]  # type: ignore[misc]


def apply_tremolo(
    samples: list[float], rate: float = 5.0, depth: float = 0.5, sample_rate: int = DEFAULT_SAMPLE_RATE
) -> list[float]:
    """Apply amplitude modulation."""
    w = math.tau * rate / sample_rate
    return [s * (1.0 - depth + depth * math.sin(w * i)) for i, s in enumerate(samples)]


def apply_vibrato(
    samples: list[float], rate: float = 5.0, depth: float = 0.003, sample_rate: int = DEFAULT_SAMPLE_RATE
) -> list[float]:
    """Apply pitch vibrato using a modulated delay."""
    return _modulated_wet(samples, rate, depth, 1, sample_rate, 0.002)


def write_wav(
    pcm_data: bytes,
    output_path: str,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    channels: int = DEFAULT_CHANNELS,
) -> str:
    """Write PCM data to a WAV file."""
    with (
        _atomic_output(output_path) as staged,
        _open_staged_writer(staged) as stream,
        wave.open(stream, "wb") as wav_file,
    ):
        wav_file.setnchannels(channels)
        wav_file.setsampwidth(DEFAULT_SAMPLE_WIDTH)
        wav_file.setframerate(sample_rate)
        wav_file.writeframes(pcm_data)
    return output_path
