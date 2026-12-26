"""Audio synthesis and sound design engine.

NumPy-based professional DSP with band-limited waveforms, high-quality effects,
and stereo support. Falls back to pure-Python legacy implementation if numpy
is not available.
"""

from __future__ import annotations

import math

from kinocut.errors import MCPVideoError
from kinocut.validation_errors import rejected_value

from ._legacy_core import (
    DEFAULT_CHANNELS,
    DEFAULT_SAMPLE_RATE,
    DEFAULT_SAMPLE_WIDTH,
    _require_positive_frequency,
    write_wav,
)

try:
    import numpy as np  # type: ignore[import-not-found]

    _HAS_NUMPY = True
except ImportError:  # pragma: no cover
    _HAS_NUMPY = False

if not _HAS_NUMPY:
    from ._legacy_core import (  # type: ignore[no-redef]
        _float_to_pcm,
        _pcm_to_float,
        apply_chorus,
        apply_compressor,
        apply_delay,
        apply_distortion,
        apply_envelope,
        apply_eq,
        apply_fade,
        apply_flanger,
        apply_highpass,
        apply_lowpass,
        apply_pan,
        apply_reverb,
        apply_tremolo,
        apply_vibrato,
        apply_width,
        generate_colored_noise,
        generate_fm,
        generate_noise,
        generate_pluck,
        generate_pulse,
        generate_sawtooth,
        generate_sine,
        generate_square,
        generate_supersaw,
        generate_triangle,
    )
else:
    from .filters import (
        _one_pole_scan,
        apply_delay,
        apply_highpass,
        apply_lowpass,
        apply_reverb,
        apply_tone,
    )

    # -----------------------------------------------------------------------
    # Waveform Generation
    # -----------------------------------------------------------------------

    def _polyblep(t: np.ndarray, dt: float) -> np.ndarray:
        """Polynomial band-limited step (polyBLEP) for anti-aliasing."""
        result = np.zeros_like(t)
        mask1 = (t < dt) & (t > -dt)
        x1 = t[mask1] / dt
        result[mask1] = x1 * x1 + x1 * 2.0 + 1.0
        mask2 = (t < 1.0 + dt) & (t > 1.0 - dt)
        x2 = (t[mask2] - 1.0) / dt
        result[mask2] = -x2 * x2 + x2 * 2.0 - 1.0
        return result

    def _phase(frequency: float, duration: float, sample_rate: int) -> tuple[np.ndarray, float]:
        _require_positive_frequency(frequency)
        n = int(sample_rate * duration)
        return (np.arange(n) * (frequency / sample_rate)) % 1.0, frequency / sample_rate

    def generate_sine(
        frequency: float,
        duration: float,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
        amplitude: float = 0.5,
    ) -> bytes:
        """Generate a sine wave."""
        _require_positive_frequency(frequency)
        t = np.arange(int(sample_rate * duration)) / sample_rate
        return _float_to_pcm(amplitude * np.sin(2.0 * np.pi * frequency * t))

    def generate_square(
        frequency: float,
        duration: float,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
        amplitude: float = 0.5,
    ) -> bytes:
        """Generate a band-limited square wave using polyBLEP."""
        phase, dt = _phase(frequency, duration, sample_rate)
        samples = np.where(phase < 0.5, 1.0, -1.0).astype(np.float64)
        samples += _polyblep(phase, dt) - _polyblep((phase + 0.5) % 1.0, dt)
        return _float_to_pcm(samples * amplitude)

    def generate_pulse(
        frequency: float,
        duration: float,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
        amplitude: float = 0.5,
        width: float = 0.25,
    ) -> bytes:
        """Generate a band-limited pulse wave using polyBLEP."""
        phase, dt = _phase(frequency, duration, sample_rate)
        samples = np.where(phase < width, 1.0, -1.0).astype(np.float64)
        samples += _polyblep(phase, dt) - _polyblep((phase + width) % 1.0, dt)
        return _float_to_pcm(samples * amplitude)

    def generate_sawtooth(
        frequency: float,
        duration: float,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
        amplitude: float = 0.5,
    ) -> bytes:
        """Generate a band-limited sawtooth wave using polyBLEP."""
        phase, dt = _phase(frequency, duration, sample_rate)
        return _float_to_pcm((2.0 * phase - 1.0 - _polyblep(phase, dt)) * amplitude)

    def generate_triangle(
        frequency: float,
        duration: float,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
        amplitude: float = 0.5,
    ) -> bytes:
        """Generate a band-limited triangle wave (integrated square)."""
        square_float = np.asarray(
            _pcm_to_float(generate_square(frequency, duration, sample_rate, 1.0)), dtype=np.float64
        )
        leak = 0.995
        if square_float.size > 1:
            try:
                from scipy import signal

                triangle = signal.lfilter([1.0], [1.0, -leak], square_float)
            except ImportError:
                triangle = _one_pole_scan(square_float, leak)
        else:
            triangle = square_float.copy()
        if triangle.size > 0:
            triangle -= np.mean(triangle)
            max_val = float(np.max(np.abs(triangle)))
            if max_val > 0:
                triangle /= max_val
        return _float_to_pcm(triangle * amplitude)

    def generate_supersaw(
        frequency: float,
        duration: float,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
        amplitude: float = 0.5,
        detune: float = 0.02,
        voices: int = 7,
    ) -> bytes:
        """Generate a supersaw — detuned sawtooth voices with stereo spread."""
        _require_positive_frequency(frequency)
        voices = max(1, int(voices))
        n_samples = int(sample_rate * duration)
        t = np.arange(n_samples) / sample_rate
        samples = np.zeros(n_samples, dtype=np.float64)
        for i in range(voices):
            spread = (i - (voices - 1) / 2.0) / ((voices - 1) / 2.0) if voices > 1 else 0.0
            freq = frequency * (1.0 + spread * detune)
            if freq <= 0:
                raise MCPVideoError(
                    "detune produces a non-positive voice frequency",
                    error_type="validation_error",
                    code="invalid_detune",
                )
            phase = (t * freq) % 1.0
            saw = 2.0 * phase - 1.0 - _polyblep(phase, freq / sample_rate)
            samples += saw * (1.0 - abs(spread) * 0.3)
        max_val = float(np.max(np.abs(samples))) if samples.size else 0.0
        if max_val > 0:
            samples /= max_val
        return _float_to_pcm(samples * amplitude)

    def generate_colored_noise(
        duration: float,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
        amplitude: float = 0.3,
        color: str = "white",
    ) -> bytes:
        """Generate colored noise: white, pink, brown, blue."""
        n_samples = int(sample_rate * duration)
        if n_samples == 0:
            return b""
        white = np.random.uniform(-1.0, 1.0, n_samples)
        if color == "pink":
            spectrum = np.fft.rfft(white)
            freqs = np.fft.rfftfreq(n_samples, 1.0 / sample_rate)
            scale = np.ones_like(freqs)
            scale[1:] = 1.0 / np.sqrt(freqs[1:])
            scale[0] = 0.0
            samples = np.fft.irfft(spectrum * scale, n=n_samples)
            std = float(np.std(samples))
            if std > 0:
                samples /= std
        elif color == "brown":
            samples = np.cumsum(white)
            samples -= np.mean(samples)
            max_val = float(np.max(np.abs(samples)))
            if max_val > 0:
                samples /= max_val
        elif color == "blue":
            samples = np.diff(white, prepend=white[0])
            max_val = float(np.max(np.abs(samples)))
            if max_val > 0:
                samples /= max_val
        else:
            samples = white
        return _float_to_pcm(samples * amplitude)

    def generate_noise(
        duration: float,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
        amplitude: float = 0.3,
    ) -> bytes:
        """Generate white noise (backward compatible)."""
        return generate_colored_noise(duration, sample_rate, amplitude, color="white")

    def generate_pluck(
        frequency: float,
        duration: float,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
        amplitude: float = 0.5,
        decay: float = 0.995,
    ) -> bytes:
        """Karplus-Strong string synthesis (block-vectorized over delay period)."""
        _require_positive_frequency(frequency)
        n_samples = int(sample_rate * duration)
        if n_samples == 0:
            return b""
        delay_len = max(1, int(sample_rate / frequency))
        buf = np.random.uniform(-1.0, 1.0, delay_len)
        samples = np.empty(n_samples, dtype=np.float64)
        coef = decay * 0.5
        pos = 0
        while pos < n_samples:
            take = min(delay_len, n_samples - pos)
            samples[pos : pos + take] = buf[:take]
            pos += take
            if pos >= n_samples:
                break
            if delay_len == 1:
                buf[0] = coef * 2.0 * buf[0]
            else:
                new0 = coef * (buf[0] + buf[1])
                buf[:-1] = coef * (buf[:-1] + buf[1:])
                buf[-1] = coef * (buf[-1] + new0)
        max_val = float(np.max(np.abs(samples)))
        if max_val > 0:
            samples /= max_val
        return _float_to_pcm(samples * amplitude)

    def generate_fm(
        frequency: float,
        duration: float,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
        amplitude: float = 0.5,
        ratio: float = 2.0,
        index: float = 5.0,
    ) -> bytes:
        """2-operator FM synthesis."""
        _require_positive_frequency(frequency)
        t = np.arange(int(sample_rate * duration)) / sample_rate
        carrier = 2.0 * np.pi * frequency * t
        modulator = index * np.sin(2.0 * np.pi * frequency * ratio * t)
        return _float_to_pcm(np.sin(carrier + modulator) * amplitude)

    # -----------------------------------------------------------------------
    # Effects
    # -----------------------------------------------------------------------

    def _modulated_delay(
        buffer: np.ndarray,
        n: int,
        max_delay: int,
        rate: float,
        depth: float,
        sample_rate: int,
        angles: np.ndarray | None = None,
        phase_offset: float = 0.0,
        fallback: np.ndarray | None = None,
    ) -> np.ndarray:
        """Vectorized fractional delay-line lookup matching the scalar loop."""
        if n == 0:
            return np.zeros(0, dtype=np.float64)
        if angles is None:
            angles = (2.0 * math.pi * rate / sample_rate) * np.arange(n, dtype=np.float64)
        lfo = depth * sample_rate * 0.5 * (1.0 + np.sin(angles + phase_offset))
        k = np.floor(lfo).astype(np.intp)
        frac = lfo - k
        i0 = max_delay + np.arange(n, dtype=np.intp) - k
        valid = (i0 >= 0) & (i0 < buffer.size - 1)
        safe = np.clip(i0, 0, max(buffer.size - 2, 0))
        interp = buffer[safe] * (1.0 - frac) + buffer[safe + 1] * frac
        default = np.zeros(n, dtype=np.float64) if fallback is None else fallback
        return np.where(valid, interp, default)

    def apply_envelope(
        samples: np.ndarray,
        attack: float,
        decay: float,
        sustain: float,
        release: float,
        duration: float,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
    ) -> np.ndarray:
        """Apply ADSR envelope with exponential curves that reach 0 cleanly."""
        del duration
        n = len(samples)
        if n == 0:
            return samples
        env = np.ones(n, dtype=np.float64)
        budget = max(n - 1, 0)
        wanted = np.array([max(attack, 0.0), max(decay, 0.0), max(release, 0.0)]) * sample_rate
        stage_total = float(wanted.sum())
        if stage_total > budget:
            wanted = wanted * (budget / stage_total)
        a_samp, d_samp, r_samp = (int(value) for value in wanted)
        d_end = a_samp + d_samp
        s_end = max(n - r_samp, d_end)
        if a_samp > 0:
            env[:a_samp] = 1.0 - np.exp(-5.0 * np.arange(a_samp) / a_samp)
        if d_samp > 0:
            env[a_samp:d_end] = 1.0 - (1.0 - sustain) * (1.0 - np.exp(-5.0 * np.arange(d_samp) / d_samp))
        env[d_end:s_end] = sustain
        if s_end < n:
            k = np.arange(n - s_end)
            env[s_end:] = sustain * (np.exp(-5.0 * k / k[-1]) - np.exp(-5.0)) / (1.0 - np.exp(-5.0))
        return samples * env

    def apply_fade(
        samples: np.ndarray,
        fade_in: float,
        fade_out: float,
        duration: float,
        sample_rate: int,
    ) -> np.ndarray:
        """Apply fade in/out with exponential curves that reach 1 and 0 exactly."""
        del duration
        n = len(samples)
        if n == 0:
            return samples
        envelope = np.ones(n, dtype=np.float64)
        fi_samp = min(max(int(fade_in * sample_rate), 0), n)
        fo_samp = min(max(int(fade_out * sample_rate), 0), n)
        norm = 1.0 - math.exp(-5.0)
        if fi_samp > 0:
            k = np.arange(fi_samp)
            envelope[:fi_samp] = (1.0 - np.exp(-5.0 * k / max(fi_samp - 1, 1))) / norm
        if fo_samp > 0:
            k = np.arange(fo_samp)
            envelope[-fo_samp:] *= (np.exp(-5.0 * k / max(fo_samp - 1, 1)) - math.exp(-5.0)) / norm
        return samples * envelope

    def apply_chorus(
        samples: np.ndarray,
        rate: float = 1.5,
        depth: float = 0.002,
        voices: int = 3,
        mix: float = 0.5,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
    ) -> np.ndarray:
        """Chorus effect using modulated delay lines."""
        voices = max(1, int(voices))
        n = len(samples)
        if n == 0:
            return samples
        max_delay = int((depth + 0.005) * sample_rate)
        buffer = np.zeros(n + max_delay, dtype=np.float64)
        buffer[max_delay : max_delay + n] = samples
        angles = (2.0 * math.pi * rate / sample_rate) * np.arange(n, dtype=np.float64)
        wet = np.zeros(n, dtype=np.float64)
        for v in range(voices):
            wet += _modulated_delay(buffer, n, max_delay, rate, depth, sample_rate, angles, v * (math.tau / voices))
        return samples * (1.0 - mix) + (wet / voices) * mix

    def apply_flanger(
        samples: np.ndarray,
        rate: float = 0.5,
        depth: float = 0.003,
        feedback: float = 0.5,
        mix: float = 0.5,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
    ) -> np.ndarray:
        """Flanger effect using modulated delay with feedback."""
        x = np.asarray(samples, dtype=np.float64)
        n = x.size
        if n == 0:
            return x.copy()
        max_delay = int((depth + 0.002) * sample_rate)
        buf_len = n + max_delay * 2
        if feedback == 0.0:
            buffer = np.zeros(buf_len, dtype=np.float64)
            buffer[max_delay : max_delay + n] = x
            return x + _modulated_delay(buffer, n, max_delay, rate, depth, sample_rate) * mix
        idx = np.arange(n, dtype=np.intp)
        lfo = depth * sample_rate * 0.5 * (1.0 + np.sin((math.tau * rate / sample_rate) * idx))
        k = np.floor(lfo).astype(np.intp)
        frac = lfo - k
        omf = 1.0 - frac
        i0 = max_delay + idx - k
        buf = [0.0] * buf_len
        out = [0.0] * n
        in_bounds = bool(i0.min() >= 0 and i0.max() < buf_len - 1)
        if in_bounds:
            for pos, (s, ii, f, o) in enumerate(
                zip(x.tolist(), i0.tolist(), frac.tolist(), omf.tolist(), strict=False)
            ):
                delayed = buf[ii] * o + buf[ii + 1] * f
                out[pos] = s + delayed * mix
                buf[max_delay + pos] = s + delayed * feedback
        else:
            limit = buf_len - 1
            for pos, (s, ii, f, o) in enumerate(
                zip(x.tolist(), i0.tolist(), frac.tolist(), omf.tolist(), strict=False)
            ):
                delayed = buf[ii] * o + buf[ii + 1] * f if 0 <= ii < limit else 0.0
                out[pos] = s + delayed * mix
                buf[max_delay + pos] = s + delayed * feedback
        return np.asarray(out, dtype=np.float64)

    def apply_distortion(
        samples: np.ndarray,
        drive: float = 0.5,
        tone: float = 0.5,
        type_: str = "soft",
        sample_rate: int = DEFAULT_SAMPLE_RATE,
    ) -> np.ndarray:
        """Distortion: soft clip, tube, or bit-crush, followed by the ``tone`` tilt."""
        samples = np.asarray(samples, dtype=np.float64)
        if type_ == "soft":
            shaped = np.tanh(samples * (1.0 + drive * 10.0))
        elif type_ == "tube":
            s = samples * (1.0 + drive * 5.0)
            shaped = np.where(s >= 0, np.tanh(s), np.tanh(s * 1.5) / 1.5)
        elif type_ == "bit":
            bits = max(1, int(16 * (1.0 - drive)))
            max_val = 2.0 ** (bits - 1)
            shaped = np.round(samples * max_val) / max_val
        else:
            raise MCPVideoError(
                f"distortion type must be one of ['bit', 'soft', 'tube'], got {rejected_value(type_)}",
                error_type="validation_error",
                code="invalid_parameter",
            )
        return apply_tone(shaped, tone, sample_rate)

    def apply_compressor(
        samples: np.ndarray,
        threshold: float = 0.5,
        ratio: float = 4.0,
        attack: float = 0.01,
        release: float = 0.1,
        makeup: float = 1.0,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
    ) -> np.ndarray:
        """RMS compressor with attack/release envelope."""
        n = len(samples)
        if n == 0:
            return samples
        attack_coef = math.exp(-1.0 / (max(float(attack), 1.0 / sample_rate) * sample_rate))
        release_coef = math.exp(-1.0 / (max(float(release), 1.0 / sample_rate) * sample_rate))
        one_minus_a = 1.0 - attack_coef
        one_minus_r = 1.0 - release_coef
        window = max(1, int(0.01 * sample_rate))
        samples_f64 = np.asarray(samples, dtype=np.float64)
        from array import array as _array

        envelope = np.empty(n, dtype=np.float64)
        env_mv = memoryview(envelope)
        previous = 0.0
        chunk_size = 65_536
        # Carry exact trailing squared-sample overlap of length <= window across blocks
        prev_tail = np.empty(0, dtype=np.float64)
        for block_start in range(0, n, chunk_size):
            block_end = min(n, block_start + chunk_size)
            sq = samples_f64[block_start:block_end] ** 2
            ext = np.concatenate((prev_tail, sq)) if prev_tail.size else sq
            prefix = np.empty(ext.size + 1, dtype=np.float64)
            prefix[0] = 0.0
            np.cumsum(ext, out=prefix[1:])
            offset = prev_tail.size
            idx = np.arange(offset, offset + (block_end - block_start))
            starts = np.maximum(0, idx - window)
            rms_arr = np.sqrt((prefix[idx + 1] - prefix[starts]) / (idx - starts + 1))
            # Tight array('d') envelope tracking avoids boxing n Python floats
            rms_d = _array("d")
            rms_d.frombytes(rms_arr.tobytes())
            block_env = _array("d", bytes(rms_arr.size * 8))
            for i in range(len(rms_d)):
                level = rms_d[i]
                if level > previous:
                    previous = attack_coef * previous + one_minus_a * level
                else:
                    previous = release_coef * previous + one_minus_r * level
                block_env[i] = previous
            env_mv[block_start:block_end] = np.frombuffer(block_env, dtype=np.float64)
            keep = min(window, ext.size)
            prev_tail = ext[-keep:]
        exponent = -(1.0 - 1.0 / ratio)
        safe_env = np.where(envelope > threshold, envelope / threshold, 1.0)
        gain = np.where(envelope > threshold, np.power(safe_env, exponent), 1.0)
        return samples * gain * makeup

    def apply_eq(
        samples: np.ndarray,
        low_gain: float = 0.0,
        mid_gain: float = 0.0,
        high_gain: float = 0.0,
        low_freq: float = 200.0,
        high_freq: float = 4000.0,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
    ) -> np.ndarray:
        """3-band parametric EQ: low/high shelves and a mid peak one octave-band wide."""
        try:
            from scipy import signal
        except ImportError as exc:
            from .._install_hints import pip_install_hint

            raise MCPVideoError(
                f"The eq effect needs scipy. Install with: {pip_install_hint('audio-enhanced')}",
                error_type="dependency_error",
                code="missing_scipy",
                suggested_action={"auto_fix": False, "description": "Install the audio-enhanced extra."},
            ) from exc

        if not 0.0 < low_freq < high_freq < sample_rate / 2.0:
            raise MCPVideoError(
                f"low_freq and high_freq must satisfy 0 < low_freq < high_freq < {sample_rate / 2.0:g} Hz, "
                f"got {rejected_value(low_freq)} and {rejected_value(high_freq)}",
                error_type="validation_error",
                code="invalid_parameter",
            )

        result = samples.copy()
        if low_gain != 0.0:
            sos = signal.butter(1, low_freq, btype="low", fs=sample_rate, output="sos")
            result += signal.sosfiltfilt(sos, samples) * (10.0 ** (low_gain / 20.0) - 1.0)
        if high_gain != 0.0:
            sos = signal.butter(1, high_freq, btype="high", fs=sample_rate, output="sos")
            result += signal.sosfiltfilt(sos, samples) * (10.0 ** (high_gain / 20.0) - 1.0)
        if mid_gain != 0.0:
            mid_freq = (low_freq * high_freq) ** 0.5
            octaves = np.log2(high_freq / low_freq)
            bandwidth_hz = mid_freq * (2.0 ** (octaves / 2.0) - 2.0 ** (-octaves / 2.0))
            b, a = signal.iirpeak(mid_freq, mid_freq / bandwidth_hz, fs=sample_rate)
            result += signal.filtfilt(b, a, samples) * (10.0 ** (mid_gain / 20.0) - 1.0)
        return result

    def apply_pan(samples: np.ndarray, pan: float = 0.0) -> np.ndarray:
        """Convert mono to stereo with constant-power panning."""
        angle = (pan + 1.0) * math.pi / 4.0
        return np.stack([samples * math.cos(angle), samples * math.sin(angle)], axis=1)

    def apply_width(samples: np.ndarray, width: float = 1.0) -> np.ndarray:
        """Mid-side stereo width control."""
        if samples.ndim != 2 or samples.shape[1] != 2:
            return samples
        mid = (samples[:, 0] + samples[:, 1]) * 0.5
        new_side = (samples[:, 1] - samples[:, 0]) * 0.5 * width
        return np.stack([mid - new_side, mid + new_side], axis=1)

    def apply_tremolo(
        samples: np.ndarray,
        rate: float = 5.0,
        depth: float = 0.5,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
    ) -> np.ndarray:
        """Amplitude modulation (tremolo)."""
        t = np.arange(len(samples)) / sample_rate
        return samples * (1.0 - depth + depth * np.sin(2.0 * math.pi * rate * t))

    def apply_vibrato(
        samples: np.ndarray,
        rate: float = 5.0,
        depth: float = 0.003,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
    ) -> np.ndarray:
        """Pitch vibrato via modulated delay line."""
        n = len(samples)
        if n == 0:
            return samples
        max_delay = int((depth + 0.002) * sample_rate)
        buffer = np.zeros(n + max_delay * 2, dtype=np.float64)
        buffer[max_delay : max_delay + n] = samples
        return _modulated_delay(buffer, n, max_delay, rate, depth, sample_rate, fallback=samples)

    # -----------------------------------------------------------------------
    # Utility
    # -----------------------------------------------------------------------

    def _float_to_pcm(samples: np.ndarray) -> bytes:
        """Convert float samples (-1 to 1) to 16-bit PCM bytes."""
        finite = np.nan_to_num(np.asarray(samples, dtype=np.float64), nan=0.0, posinf=1.0, neginf=-1.0)
        return np.round(np.clip(finite, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()

    def _pcm_to_float(
        pcm_bytes: bytes,
        sample_width: int = DEFAULT_SAMPLE_WIDTH,
        channels: int = DEFAULT_CHANNELS,
    ) -> list[float] | np.ndarray:
        """Convert PCM bytes to mono float samples."""
        if sample_width == 3:
            octets = np.frombuffer(pcm_bytes, dtype=np.uint8, count=len(pcm_bytes) // 3 * 3).reshape(-1, 3)
            high = octets[:, 2].view(np.int8).astype(np.int32)
            raw = ((high << 16) | (octets[:, 1].astype(np.int32) << 8) | octets[:, 0]).astype(np.float64)
            mono = raw.reshape(-1, channels).mean(axis=1) if channels > 1 else raw
            return mono / 8388607.0
        dtypes = {1: np.uint8, 2: "<i2", 4: "<i4"}
        if sample_width not in dtypes:
            raise MCPVideoError(
                f"Unsupported PCM sample width: {sample_width}",
                error_type="validation_error",
                code="invalid_sample_width",
            )
        raw = np.frombuffer(pcm_bytes, dtype=dtypes[sample_width]).astype(np.float64)
        if channels > 1:
            raw = raw.reshape(-1, channels).mean(axis=1)
        if sample_width == 1:
            return (raw - 128.0) / 128.0
        return raw / (32767.0 if sample_width == 2 else 2147483647.0)


__all__ = [
    "DEFAULT_CHANNELS",
    "DEFAULT_SAMPLE_RATE",
    "DEFAULT_SAMPLE_WIDTH",
    "_float_to_pcm",
    "_pcm_to_float",
    "apply_chorus",
    "apply_compressor",
    "apply_delay",
    "apply_distortion",
    "apply_envelope",
    "apply_eq",
    "apply_fade",
    "apply_flanger",
    "apply_highpass",
    "apply_lowpass",
    "apply_pan",
    "apply_reverb",
    "apply_tremolo",
    "apply_vibrato",
    "apply_width",
    "generate_colored_noise",
    "generate_fm",
    "generate_noise",
    "generate_pluck",
    "generate_pulse",
    "generate_sawtooth",
    "generate_sine",
    "generate_square",
    "generate_supersaw",
    "generate_triangle",
    "write_wav",
]
