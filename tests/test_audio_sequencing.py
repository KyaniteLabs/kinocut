"""Tests for audio sequencing, composition, and effects."""

import math
import struct
import subprocess
import wave
from pathlib import Path

import pytest

from mcp_video.audio_engine.sequencing import audio_compose, audio_effects, audio_sequence
from mcp_video.errors import MCPVideoError
from mcp_video.audio_engine.synthesis import audio_synthesize


def _make_wav(path: str, duration: float = 0.1, freq: float = 440) -> str:
    """Generate a simple test WAV file."""
    audio_synthesize(output=path, duration=duration, frequency=freq, volume=0.1)
    return path


class TestAudioSequence:
    def test_tone_sequence(self, tmp_path):
        output = str(tmp_path / "out.wav")
        seq = [
            {"type": "tone", "at": 0.0, "duration": 0.05, "freq": 440, "waveform": "sine"},
            {"type": "tone", "at": 0.05, "duration": 0.05, "freq": 880, "waveform": "square"},
            {"type": "tone", "at": 0.1, "duration": 0.05, "freq": 220, "waveform": "sawtooth"},
            {"type": "tone", "at": 0.15, "duration": 0.05, "freq": 330, "waveform": "triangle"},
        ]
        result = audio_sequence(seq, output, sample_rate=8000)
        assert Path(result).exists()

    def test_unknown_event_type_rejected(self, tmp_path):
        output = str(tmp_path / "out.wav")
        seq = [
            {"type": "unknown", "at": 0.0, "duration": 0.05},
            {"type": "tone", "at": 0.0, "duration": 0.05, "freq": 440},
        ]
        with pytest.raises(MCPVideoError, match="type"):
            audio_sequence(seq, output, sample_rate=8000)
        assert not Path(output).exists()

    def test_unknown_tone_waveform_rejected(self, tmp_path):
        output = str(tmp_path / "out.wav")
        seq = [{"type": "tone", "at": 0.0, "duration": 0.05, "freq": 440, "waveform": "alien_wave"}]
        with pytest.raises(MCPVideoError, match="waveform"):
            audio_sequence(seq, output, sample_rate=8000)
        assert not Path(output).exists()

    def test_empty_sequence_raises(self, tmp_path):
        from mcp_video.errors import MCPVideoError

        output = str(tmp_path / "out.wav")
        with pytest.raises(MCPVideoError, match="empty"):
            audio_sequence([], output, sample_rate=8000)


class TestAudioCompose:
    def test_compose_missing_file_rejected(self, tmp_path):
        output = str(tmp_path / "out.wav")
        with pytest.raises(MCPVideoError, match="not found"):
            audio_compose(
                [{"file": "/nonexistent.wav", "volume": 0.5}],
                duration=0.1,
                output=output,
                sample_rate=8000,
            )
        assert not Path(output).exists()

    def test_compose_24_bit_pcm_wav_does_not_bleed_past_frame_count(self, tmp_path):
        src = tmp_path / "src-24bit.wav"
        output = tmp_path / "out.wav"
        sample_rate = 48000
        input_frames = 2400

        frames = bytearray()
        for i in range(input_frames):
            sample = int(0.4 * 8388607 * math.sin(2 * math.pi * 440 * i / sample_rate))
            frames.extend(sample.to_bytes(3, "little", signed=True))

        with wave.open(str(src), "wb") as wav_file:
            wav_file.setnchannels(1)
            wav_file.setsampwidth(3)
            wav_file.setframerate(sample_rate)
            wav_file.writeframes(bytes(frames))

        result = audio_compose(
            [{"file": str(src), "volume": 1.0, "start": 0.0, "loop": False}],
            duration=0.08,
            output=str(output),
            sample_rate=sample_rate,
        )

        with wave.open(result, "rb") as wav_file:
            pcm = wav_file.readframes(wav_file.getnframes())
        samples = struct.unpack("<" + "h" * (len(pcm) // 2), pcm)

        assert max(abs(sample) for sample in samples[input_frames:3600]) == 0

    def test_compose_decodes_wave_format_extensible_on_python_311(self, tmp_path, monkeypatch):
        source = tmp_path / "extensible.wav"
        output = tmp_path / "out.wav"
        subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=0.1",
                "-ac",
                "4",
                "-c:a",
                "pcm_s16le",
                str(source),
            ],
            check=True,
            timeout=30,
        )
        real_wave_open = wave.open

        def python_311_wave_open(path, mode="rb"):
            if not isinstance(path, (str, bytes, Path)):
                return real_wave_open(path, mode)
            candidate = Path(path)
            if mode == "rb" and candidate == source:
                data = candidate.read_bytes()
                fmt = data.index(b"fmt ")
                if int.from_bytes(data[fmt + 8 : fmt + 10], "little") == 0xFFFE:
                    raise wave.Error("unknown format: 65534")
            return real_wave_open(path, mode)

        monkeypatch.setattr(wave, "open", python_311_wave_open)

        result = audio_compose(
            [{"file": str(source), "volume": 1.0, "start": 0.0}],
            duration=0.1,
            output=str(output),
            sample_rate=8000,
        )

        assert result == str(output)
        assert output.is_file()

    def test_compose_rejects_corrupt_wav_without_output(self, tmp_path):
        source = tmp_path / "corrupt.wav"
        output = tmp_path / "out.wav"
        source.write_bytes(b"not a wav file")

        with pytest.raises(MCPVideoError):
            audio_compose(
                [{"file": str(source), "volume": 1.0, "start": 0.0}],
                duration=0.1,
                output=str(output),
                sample_rate=8000,
            )

        assert not output.exists()


class TestAudioEffects:
    def test_unknown_effect_rejected(self, tmp_path):
        src = _make_wav(str(tmp_path / "src.wav"))
        output = str(tmp_path / "out.wav")
        with pytest.raises(MCPVideoError, match="type"):
            audio_effects(src, output, [{"type": "bitcrush"}])
        assert not Path(output).exists()

    def test_24_bit_pcm_wav_preserves_frame_count(self, tmp_path):
        src = tmp_path / "src-24bit.wav"
        output = tmp_path / "out.wav"
        sample_rate = 48000
        input_frames = 2400

        frames = bytearray()
        for i in range(input_frames):
            sample = int(0.2 * 8388607 * math.sin(2 * math.pi * 440 * i / sample_rate))
            frames.extend(sample.to_bytes(3, "little", signed=True))

        with wave.open(str(src), "wb") as wav_file:
            wav_file.setnchannels(1)
            wav_file.setsampwidth(3)
            wav_file.setframerate(sample_rate)
            wav_file.writeframes(bytes(frames))

        result = audio_effects(str(src), str(output), [{"type": "normalize"}])

        assert Path(result).exists()
        with wave.open(result, "rb") as wav_file:
            assert wav_file.getframerate() == sample_rate
            assert wav_file.getnframes() == input_frames
