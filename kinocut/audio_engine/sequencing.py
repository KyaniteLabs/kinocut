"""Audio sequencing, composition, and effects engine.

NumPy-aware mixing with stereo support.
"""

from __future__ import annotations

import math
import tempfile
import wave
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from ..errors import MCPVideoError
from ..ffmpeg_helpers import _run_ffmpeg
from ..limits import MAX_AUDIO_DURATION
from ..validation import VALID_AUDIO_EFFECT_TYPES, VALID_AUDIO_SEQUENCE_TYPES, VALID_WAVEFORMS
from ..validation_errors import rejected_value
from .core import (
    DEFAULT_CHANNELS,
    DEFAULT_SAMPLE_RATE,
    DEFAULT_SAMPLE_WIDTH,
    _float_to_pcm,
    _pcm_to_float,
    apply_chorus,
    apply_compressor,
    apply_delay,
    apply_distortion,
    apply_eq,
    apply_fade,
    apply_flanger,
    apply_highpass,
    apply_lowpass,
    apply_reverb,
    apply_tremolo,
    apply_vibrato,
    generate_fm,
    generate_noise,
    generate_pluck,
    generate_pulse,
    generate_sawtooth,
    generate_sine,
    generate_square,
    generate_supersaw,
    generate_triangle,
    write_wav,
)
from .presets import get_preset_config
from .synthesis import _SWEEP_DEFAULT_TO, _apply_lowpass_sweep, audio_preset, validate_effect_items

try:
    import numpy as _np
except ImportError:  # pragma: no cover
    _np = None

_WAVEFORM_GENERATORS = {
    "sine": generate_sine,
    "square": generate_square,
    "sawtooth": generate_sawtooth,
    "triangle": generate_triangle,
    "pulse": generate_pulse,
    "supersaw": generate_supersaw,
    "pluck": generate_pluck,
    "fm": generate_fm,
}


def _wav_format_tag(path: str) -> int | None:
    """Read the RIFF fmt tag without asking Python's version-specific WAV decoder."""
    with Path(path).open("rb") as source:
        header = source.read(12)
        if len(header) != 12 or header[:4] not in {b"RIFF", b"RF64"} or header[8:] != b"WAVE":
            return None
        while chunk := source.read(8):
            if len(chunk) != 8:
                return None
            chunk_id = chunk[:4]
            chunk_size = int.from_bytes(chunk[4:], "little")
            if chunk_id == b"fmt ":
                format_tag = source.read(2)
                return int.from_bytes(format_tag, "little") if len(format_tag) == 2 else None
            source.seek(chunk_size + (chunk_size % 2), 1)
    return None


def _is_plain_pcm_at_rate(path: str, sample_rate: int) -> bool:
    """True when the stdlib reader can take this WAV as is, at the mix rate."""
    if _wav_format_tag(path) != 0x0001:
        return False
    try:
        with wave.open(path, "rb") as wav_file:
            return wav_file.getframerate() == sample_rate
    except (wave.Error, OSError):
        return False


@contextmanager
def _canonical_wav_input(path: str, sample_rate: int) -> Iterator[str]:
    """Decode to mono PCM16 at ``sample_rate`` unless the WAV already is exactly that."""
    if _is_plain_pcm_at_rate(path, sample_rate):
        yield path
        return
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        canonical_path = tmp.name
    try:
        _run_ffmpeg(
            ["-i", path, "-map", "0:a:0", "-ac", "1", "-ar", str(sample_rate), "-c:a", "pcm_s16le", canonical_path]
        )
        yield canonical_path
    finally:
        Path(canonical_path).unlink(missing_ok=True)


def _scale_peak(samples: Any, *, target: float = 0.95, only_above: float = 0.0) -> Any:
    if _np is not None and isinstance(samples, _np.ndarray):
        max_val = float(_np.max(_np.abs(samples))) if samples.size else 0.0
        if max_val > only_above and max_val > 0.0:
            return samples * (target / max_val)
        return samples
    max_val = max((abs(s) for s in samples), default=0.0) if samples else 0.0
    if max_val > only_above and max_val > 0.0:
        scale = target / max_val
        return [s * scale for s in samples]
    return samples


def _normalize_mix(mix_buffer: Any) -> Any:
    """Normalize mixed audio to prevent clipping."""
    return _scale_peak(mix_buffer, target=0.95, only_above=1.0)


def _normalize_samples(samples: Any) -> Any:
    """Normalize samples to peak at 0.95 amplitude (NumPy-aware)."""
    return _scale_peak(samples, target=0.95, only_above=0.0)


def _make_mix_buffer(total_samples: int, channels: int = 1) -> Any:
    """Create a silent mix buffer (numpy array if available)."""
    if _np is not None:
        shape = (total_samples, channels) if channels > 1 else total_samples
        return _np.zeros(shape, dtype=_np.float64)
    if channels > 1:
        return [[0.0] * channels for _ in range(total_samples)]
    return [0.0] * total_samples


def _mix_into_buffer(mix_buffer: Any, samples: Any, start_sample: int, volume: float = 1.0) -> Any:
    """Add samples into mix buffer at start_sample with volume scaling."""
    if _np is not None and isinstance(mix_buffer, _np.ndarray):
        arr = samples if isinstance(samples, _np.ndarray) else _np.asarray(samples, dtype=_np.float64)
        end = min(start_sample + arr.shape[0], mix_buffer.shape[0])
        slice_len = end - start_sample
        if slice_len <= 0:
            return mix_buffer
        scaled = arr[:slice_len] * volume if volume != 1.0 else arr[:slice_len]
        if mix_buffer.ndim == arr.ndim:
            mix_buffer[start_sample:end] += scaled
        elif mix_buffer.ndim == 2 and arr.ndim == 1:
            mix_buffer[start_sample:end, 0] += scaled
            mix_buffer[start_sample:end, 1] += scaled
        return mix_buffer
    limit = min(len(samples), len(mix_buffer) - start_sample)
    if limit <= 0:
        return mix_buffer
    if isinstance(mix_buffer[0], list):
        for i in range(limit):
            val = samples[i] * volume
            frame = mix_buffer[start_sample + i]
            frame[0] += val
            frame[1] += val
    else:
        for i in range(limit):
            mix_buffer[start_sample + i] += samples[i] * volume
    return mix_buffer


def _require_finite_number(value: Any, label: str, *, minimum: float | None = None, exclusive: bool = False) -> float:
    """NaN, infinities, booleans and negatives are rejected before any buffer is sized."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise MCPVideoError(f"{label} must be a finite number", error_type="validation_error", code="invalid_parameter")
    if minimum is not None and (value <= minimum if exclusive else value < minimum):
        word = "greater than" if exclusive else "at least"
        raise MCPVideoError(
            f"{label} must be {word} {minimum}", error_type="validation_error", code="invalid_parameter"
        )
    return float(value)


def _resample(samples: Any, source_rate: int, target_rate: int) -> Any:
    """Linear resampling: enough to layer a rendered preset into a sequence."""
    if source_rate == target_rate or len(samples) == 0:
        return samples
    ratio = source_rate / target_rate
    count = int(len(samples) / ratio)
    if _np is not None and isinstance(samples, _np.ndarray):
        positions = _np.arange(count) * ratio
        left = _np.floor(positions).astype(int)
        right = _np.minimum(left + 1, len(samples) - 1)
        fraction = positions - left
        return samples[left] * (1.0 - fraction) + samples[right] * fraction
    last = len(samples) - 1
    return [samples[min(int(index * ratio), last)] for index in range(count)]


def _validate_audio_sequence(sequence: list[dict[str, Any]]) -> None:
    """Validate sequence events before generating any output file."""
    if not isinstance(sequence, list) or not sequence:
        raise MCPVideoError("Sequence cannot be empty", error_type="validation_error", code="invalid_parameter")
    for i, event in enumerate(sequence):
        if not isinstance(event, dict):
            raise MCPVideoError(
                f"sequence[{i}] must be a dict", error_type="validation_error", code="invalid_parameter"
            )
        event_type = event.get("type")
        if event_type not in VALID_AUDIO_SEQUENCE_TYPES:
            raise MCPVideoError(
                f"sequence[{i}].type must be one of {sorted(VALID_AUDIO_SEQUENCE_TYPES)}, got {rejected_value(event_type)}",
                error_type="validation_error",
                code="invalid_parameter",
            )
        _require_finite_number(event.get("at"), f"sequence[{i}].at", minimum=0)
        _require_finite_number(event.get("duration", 1.0), f"sequence[{i}].duration", minimum=0, exclusive=True)
        if event_type == "tone":
            waveform = event.get("waveform", "sine")
            if waveform not in VALID_WAVEFORMS:
                raise MCPVideoError(
                    f"sequence[{i}].waveform must be one of {sorted(VALID_WAVEFORMS)}, got {rejected_value(waveform)}",
                    error_type="validation_error",
                    code="invalid_parameter",
                )
            if event.get("freq") is not None:
                _require_finite_number(event["freq"], f"sequence[{i}].freq", minimum=0, exclusive=True)
            elif event.get("frequency") is not None:
                _require_finite_number(event["frequency"], f"sequence[{i}].frequency", minimum=0, exclusive=True)
    span = max(float(event.get("at", 0)) + float(event.get("duration", 1.0)) for event in sequence)
    if span > MAX_AUDIO_DURATION:
        raise MCPVideoError(
            f"Sequence spans {span:.1f} seconds; the maximum is {MAX_AUDIO_DURATION} seconds",
            error_type="validation_error",
            code="sequence_too_long",
        )


def _generate_waveform(waveform: str, frequency: float, duration: float, sample_rate: int, volume: float) -> bytes:
    """Generate raw PCM bytes for a waveform."""
    if waveform == "noise":
        return generate_noise(duration, sample_rate, volume)
    gen = _WAVEFORM_GENERATORS.get(waveform)
    if gen is None:
        raise MCPVideoError(
            f"Unknown waveform: {rejected_value(waveform)}",
            error_type="validation_error",
            code="invalid_parameter",
        )
    return gen(frequency, duration, sample_rate, volume)


def _read_audio_input(input_path: str) -> tuple[Any, int]:
    """Read input WAV and return float samples with sample rate."""
    with wave.open(input_path, "rb") as wav_file:
        sample_rate = wav_file.getframerate()
        sample_width = wav_file.getsampwidth()
        channels = wav_file.getnchannels()
        frames = wav_file.readframes(wav_file.getnframes())
    return _pcm_to_float(frames, sample_width=sample_width, channels=channels), sample_rate


def _render_preset_event(event: dict[str, Any], sample_rate: int) -> Any:
    """Render one ``preset`` sequence event at the sequence's sample rate."""
    with tempfile.TemporaryDirectory(prefix="kinocut-preset-") as directory:
        tmp_path = str(Path(directory) / "preset.wav")
        audio_preset(
            preset=event.get("name", "ui-blip"),
            output=tmp_path,
            pitch=event.get("pitch", "mid"),
            duration=event.get("duration"),
            intensity=event.get("intensity", 0.5),
        )
        samples, preset_rate = _read_audio_input(tmp_path)
    samples = _resample(samples, preset_rate, sample_rate)
    volume = event.get("volume")
    if volume is not None:
        _require_finite_number(volume, "preset event volume", minimum=0)
        samples = (
            samples * volume if _np is not None and isinstance(samples, _np.ndarray) else [s * volume for s in samples]
        )
    return samples


def _event_duration(event: dict[str, Any]) -> float:
    if "duration" in event:
        return float(event["duration"])
    if event.get("type") == "preset":
        return float(get_preset_config(event.get("name", "ui-blip"))["duration"])
    return 1.0


def audio_sequence(
    sequence: list[dict[str, Any]],
    output: str,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    stereo: bool = False,
) -> str:
    """Compose multiple audio events into a timed sequence."""
    _validate_audio_sequence(sequence)
    max_end = max(event.get("at", 0) + _event_duration(event) for event in sequence)
    channels = 2 if stereo else 1
    mix_buffer = _make_mix_buffer(int(max_end * sample_rate), channels)
    for event in sequence:
        duration = _event_duration(event)
        event_type = event.get("type", "tone")
        start_sample = int(event.get("at", 0) * sample_rate)
        if event_type == "tone":
            raw_freq = (
                event["freq"]
                if event.get("freq") is not None
                else (event["frequency"] if event.get("frequency") is not None else 440)
            )
            freq = float(raw_freq)
            samples = _pcm_to_float(
                _generate_waveform(event.get("waveform", "sine"), freq, duration, sample_rate, event.get("volume", 0.3))
            )
        elif event_type == "preset":
            samples = _render_preset_event(event, sample_rate)
        else:
            samples = apply_lowpass(
                _pcm_to_float(generate_noise(duration, sample_rate, event.get("volume", 0.3))), 2000, sample_rate
            )
        _mix_into_buffer(mix_buffer, samples, start_sample)
    return write_wav(_float_to_pcm(_normalize_mix(mix_buffer)), output, sample_rate, channels=channels)


def _validate_audio_compose_tracks(tracks: list[dict[str, Any]], duration: float) -> None:
    """Validate compose tracks before allocating or writing output."""
    if not isinstance(tracks, list) or not tracks:
        raise MCPVideoError("tracks cannot be empty", error_type="validation_error", code="invalid_parameter")
    if not 0 < duration <= MAX_AUDIO_DURATION:
        raise MCPVideoError(
            f"duration must be greater than 0 and at most {MAX_AUDIO_DURATION} seconds, got {rejected_value(duration)}",
            error_type="validation_error",
            code="invalid_parameter",
        )
    for i, track in enumerate(tracks):
        if not isinstance(track, dict):
            raise MCPVideoError(f"tracks[{i}] must be a dict", error_type="validation_error", code="invalid_parameter")
        volume = track.get("volume", 1.0)
        if not isinstance(volume, (int, float)) or isinstance(volume, bool) or not (0 <= volume <= 1):
            raise MCPVideoError(
                f"tracks[{i}].volume must be between 0 and 1, got {rejected_value(volume)}",
                error_type="validation_error",
                code="invalid_parameter",
            )
        _require_finite_number(track.get("start", 0), f"tracks[{i}].start", minimum=0)


def _mix_track_samples(
    mix_buffer: Any,
    track_samples: Any,
    start_sample: int,
    total_samples: int,
    volume: float,
    loop: bool,
) -> None:
    """Mix track samples into the buffer (vectorized when numpy is available)."""
    n_track = len(track_samples)
    if n_track == 0 or start_sample >= total_samples:
        return
    if not loop:
        _mix_into_buffer(mix_buffer, track_samples, start_sample, volume)
        return
    available = total_samples - start_sample
    if _np is not None and isinstance(track_samples, _np.ndarray):
        reps = (available + n_track - 1) // n_track
        _mix_into_buffer(mix_buffer, _np.tile(track_samples, reps)[:available], start_sample, volume)
        return
    reps = (available + n_track - 1) // n_track
    _mix_into_buffer(mix_buffer, (track_samples * reps)[:available], start_sample, volume)


def audio_compose(
    tracks: list[dict[str, Any]],
    duration: float,
    output: str,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
) -> str:
    """Layer multiple audio tracks with mixing."""
    _validate_audio_compose_tracks(tracks, duration)
    total_samples = int(duration * sample_rate)
    mix_buffer = _make_mix_buffer(total_samples, channels=1)
    for track in tracks:
        file_path = track.get("file")
        if not file_path or not isinstance(file_path, str):
            raise MCPVideoError(
                "tracks must contain 'file' key with a non-empty path string",
                error_type="validation_error",
                code="invalid_parameter",
            )
        if not Path(file_path).exists():
            raise MCPVideoError(
                f"Audio track file not found: {rejected_value(file_path)}",
                error_type="input_error",
                code="invalid_input",
            )
        with _canonical_wav_input(file_path, sample_rate) as readable_path:
            track_samples, _ = _read_audio_input(readable_path)
        _mix_track_samples(
            mix_buffer,
            track_samples,
            int(track.get("start", 0) * sample_rate),
            total_samples,
            track.get("volume", 1.0),
            track.get("loop", False),
        )
    return write_wav(_float_to_pcm(_normalize_mix(mix_buffer)), output, sample_rate)


def _validate_audio_effects(effects: list[dict[str, Any]]) -> None:
    """Validate effects before reading or writing media."""
    if not isinstance(effects, list):
        raise MCPVideoError("effects must be a list", error_type="validation_error", code="invalid_parameter")
    for i, effect in enumerate(effects):
        if not isinstance(effect, dict):
            raise MCPVideoError(f"effects[{i}] must be a dict", error_type="validation_error", code="invalid_parameter")
        effect_type = effect.get("type")
        if effect_type not in VALID_AUDIO_EFFECT_TYPES:
            raise MCPVideoError(
                f"effects[{i}].type must be one of {sorted(VALID_AUDIO_EFFECT_TYPES)}, got {rejected_value(effect_type)}",
                error_type="validation_error",
                code="invalid_parameter",
            )


def _apply_dsp_effect(effect_type: str, effect: dict[str, Any], samples: Any, sample_rate: int) -> Any:
    """Apply a parameterized DSP effect (delay, chorus, flanger, etc.)."""
    if effect_type == "delay":
        return apply_delay(
            samples, effect.get("delay_time", 0.3), effect.get("feedback", 0.4), effect.get("mix", 0.3), sample_rate
        )
    if effect_type == "chorus":
        return apply_chorus(
            samples,
            effect.get("rate", 1.5),
            effect.get("depth", 0.002),
            effect.get("voices", 3),
            effect.get("mix", 0.5),
            sample_rate,
        )
    if effect_type == "flanger":
        return apply_flanger(
            samples,
            effect.get("rate", 0.5),
            effect.get("depth", 0.003),
            effect.get("feedback", 0.5),
            effect.get("mix", 0.5),
            sample_rate,
        )
    if effect_type == "distortion":
        return apply_distortion(
            samples, effect.get("drive", 0.5), effect.get("tone", 0.5), effect.get("mode", "soft"), sample_rate
        )
    if effect_type == "compressor":
        return apply_compressor(
            samples,
            effect.get("threshold", 0.5),
            effect.get("ratio", 4.0),
            effect.get("attack", 0.01),
            effect.get("release", 0.1),
            effect.get("makeup", 1.0),
            sample_rate,
        )
    if effect_type == "eq":
        return apply_eq(
            samples,
            effect.get("low_gain", 0.0),
            effect.get("mid_gain", 0.0),
            effect.get("high_gain", 0.0),
            effect.get("low_freq", 200.0),
            effect.get("high_freq", 4000.0),
            sample_rate,
        )
    if effect_type == "tremolo":
        return apply_tremolo(samples, effect.get("rate", 5.0), effect.get("depth", 0.5), sample_rate)
    if effect_type == "vibrato":
        return apply_vibrato(samples, effect.get("rate", 5.0), effect.get("depth", 0.003), sample_rate)
    return samples


def _apply_audio_effect(effect: dict[str, Any], samples: Any, sample_rate: int) -> Any:
    """Dispatch a single effect from the chain to its processor."""
    effect_type = effect.get("type")
    if effect_type == "lowpass":
        cutoff = effect.get("frequency", 2000)
        sweep = effect.get("mode")
        if sweep in _SWEEP_DEFAULT_TO:
            return _apply_lowpass_sweep(samples, cutoff, effect.get("to", _SWEEP_DEFAULT_TO[sweep]), sample_rate)
        return apply_lowpass(samples, cutoff, sample_rate)
    if effect_type == "highpass":
        return apply_highpass(samples, effect.get("frequency", 200), sample_rate)
    if effect_type == "reverb":
        return apply_reverb(
            samples,
            effect.get("room_size", 0.5),
            effect.get("damping", 0.5),
            effect.get("wet_level", 0.2),
            sample_rate,
        )
    if effect_type == "normalize":
        return _normalize_samples(samples)
    if effect_type == "fade":
        return apply_fade(
            samples, effect.get("fade_in", 0), effect.get("fade_out", 0), len(samples) / sample_rate, sample_rate
        )
    return _apply_dsp_effect(effect_type, effect, samples, sample_rate)


def audio_effects(input_path: str, output: str, effects: list[dict[str, Any]]) -> str:
    """Apply audio effects chain.

    Each effect dict accepts ``type`` plus effect-specific parameters:
    ``lowpass``/``highpass`` take ``frequency`` (Hz); ``lowpass`` also accepts
    ``mode`` (``"static" | "sweep_up" | "sweep_down"``) and optional ``to`` Hz;
    ``distortion`` takes ``drive`` (0-1), ``tone`` (0-1), and ``mode``
    (``"soft" | "tube" | "bit"``).
    """
    _validate_audio_effects(effects)
    samples, sample_rate = _read_audio_input(input_path)
    validate_effect_items(effects, sample_rate)
    for effect in effects:
        samples = _apply_audio_effect(effect, samples, sample_rate)
    return write_wav(_float_to_pcm(samples), output, sample_rate)


__all__ = [
    "DEFAULT_CHANNELS",
    "DEFAULT_SAMPLE_RATE",
    "DEFAULT_SAMPLE_WIDTH",
    "audio_compose",
    "audio_effects",
    "audio_sequence",
]
