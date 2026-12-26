"""Regression tests for audio DSP, AAC TNS, CLI schema, and process comorbidity fixes."""

from __future__ import annotations

import json
import math
import os
import re
import struct
import sys
import wave
from pathlib import Path

import numpy as np
import pytest

from kinocut import engine_audio_bed
from kinocut.audio_engine import _legacy_core as legacy_core
from kinocut.audio_engine import core as dsp_core
from kinocut.audio_engine import sequencing, synthesis
from kinocut.audio_engine.sequencing import audio_effects, audio_sequence
from kinocut.cli.parser import build_parser
from kinocut.engine_audio_normalize import _loudnorm_summaries
from kinocut.errors import MCPVideoError, ProcessingError
from kinocut.ffmpeg_helpers import _build_ffmpeg_cmd, _run_ffmpeg
from kinocut.process_tree import ProcessTree
from kinocut.quality_guardrails import quality_check
from kinocut.repurpose_compiled_render import build_loudnorm_audio_filter
from kinocut.validation import VALID_WAVEFORMS


def _write_tone_wav(path: Path, *, sample_rate: int = 22050, duration: float = 0.2, freq: float = 440.0) -> Path:
    n = int(sample_rate * duration)
    pcm = struct.pack(
        f"<{n}h",
        *[int(0.5 * math.sin(2.0 * math.pi * freq * i / sample_rate) * 32767) for i in range(n)],
    )
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm)
    return path


def _read_wav_floats(path: Path) -> list[float]:
    with wave.open(str(path), "rb") as wf:
        raw = wf.readframes(wf.getnframes())
    count = len(raw) // 2
    return [sample / 32768.0 for sample in struct.unpack(f"<{count}h", raw)]


def test_audio_effects_distortion_default_and_modes_and_invalid_mode(tmp_path: Path) -> None:
    src = _write_tone_wav(tmp_path / "src.wav")
    raw_samples = _read_wav_floats(src)

    out_default = tmp_path / "dist_default.wav"
    audio_effects(str(src), str(out_default), [{"type": "distortion", "drive": 0.4}])
    assert out_default.exists() and len(_read_wav_floats(out_default)) == len(raw_samples)

    out_soft = tmp_path / "dist_soft.wav"
    audio_effects(str(src), str(out_soft), [{"type": "distortion", "drive": 0.4, "mode": "soft"}])
    assert _read_wav_floats(out_default) == _read_wav_floats(out_soft)

    out_tube = tmp_path / "dist_tube.wav"
    out_bit = tmp_path / "dist_bit.wav"
    audio_effects(str(src), str(out_tube), [{"type": "distortion", "drive": 0.4, "mode": "tube"}])
    audio_effects(str(src), str(out_bit), [{"type": "distortion", "drive": 0.4, "mode": "bit"}])
    assert _read_wav_floats(out_tube) != _read_wav_floats(out_bit)

    with pytest.raises(MCPVideoError):
        audio_effects(str(src), str(tmp_path / "dist_bad.wav"), [{"type": "distortion", "drive": 0.4, "mode": "bogus"}])


def test_audio_effects_lowpass_sweep_modes_and_legacy_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src = _write_tone_wav(tmp_path / "sweep_src.wav", sample_rate=22050, duration=0.25, freq=1200.0)
    out_np = tmp_path / "sweep_np.wav"
    out_static = tmp_path / "static_lp.wav"
    audio_effects(str(src), str(out_np), [{"type": "lowpass", "frequency": 3000, "mode": "sweep_down", "to": 300}])
    audio_effects(str(src), str(out_static), [{"type": "lowpass", "frequency": 3000}])
    np_samples = _read_wav_floats(out_np)
    assert len(np_samples) == len(_read_wav_floats(out_static))
    assert np_samples != _read_wav_floats(out_static)

    monkeypatch.setitem(sys.modules, "numpy", None)
    py_out = synthesis._apply_lowpass_sweep(
        [0.4 * math.sin(2.0 * math.pi * 1200.0 * i / 22050) for i in range(512)],
        3000.0,
        300.0,
        22050,
    )
    assert isinstance(py_out, list) and len(py_out) == 512
    assert all(math.isfinite(x) for x in py_out)


def test_audio_sequence_rejects_zero_freq_and_scales_list_preset_volume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(MCPVideoError):
        audio_sequence([{"type": "tone", "at": 0, "duration": 0.1, "freq": 0}], str(tmp_path / "zero.wav"))
    with pytest.raises(MCPVideoError):
        audio_sequence([{"type": "tone", "at": 0, "duration": 0.1, "frequency": 0}], str(tmp_path / "zero2.wav"))

    null_freq_out = tmp_path / "null_freq.wav"
    audio_sequence(
        [{"type": "tone", "at": 0, "duration": 0.05, "freq": None, "frequency": None}],
        str(null_freq_out),
    )
    assert null_freq_out.exists() and len(_read_wav_floats(null_freq_out)) > 0

    def fake_preset(*, preset: str, output: str, pitch: str, duration: float | None, intensity: float) -> str:
        _write_tone_wav(Path(output), sample_rate=44100, duration=0.05)
        return output

    monkeypatch.setattr(sequencing, "audio_preset", fake_preset)
    monkeypatch.setattr(sequencing, "_pcm_to_float", lambda _frames, **_kw: [0.25, -0.5, 0.0])
    monkeypatch.setattr(sequencing, "_resample", lambda samples, _src, _dst: samples)
    scaled = sequencing._render_preset_event({"name": "ui-blip", "volume": 0.5}, 44100)
    assert scaled == [0.125, -0.25, 0.0]


def test_cli_audio_parsers_accept_all_waveforms_and_documented_effects_json() -> None:
    parser = build_parser()
    for waveform in sorted(VALID_WAVEFORMS):
        ns = parser.parse_args(["audio-synthesize", "-o", "out.wav", "-w", waveform])
        assert ns.waveform == waveform

    effects_parser = next(
        action.choices["audio-effects"]
        for action in parser._actions
        if getattr(action, "choices", None) and "audio-effects" in action.choices
    )
    effects_action = next(act for act in effects_parser._actions if "--effects" in act.option_strings)
    match = re.search(r"(\[\{.*\}\])", effects_action.help or "")
    assert match is not None
    parsed = json.loads(match.group(1))
    synthesis.validate_effect_items(parsed, 44100)


def test_core_and_legacy_core_oscillator_and_filter_validation_parity() -> None:
    oscillators = (
        "generate_sine",
        "generate_square",
        "generate_pulse",
        "generate_sawtooth",
        "generate_triangle",
        "generate_supersaw",
        "generate_pluck",
        "generate_fm",
    )
    for mod in (dsp_core, legacy_core):
        for name in oscillators:
            fn = getattr(mod, name)
            with pytest.raises(MCPVideoError) as err:
                fn(0, 0.05)
            assert err.value.code == "invalid_frequency"
            with pytest.raises(MCPVideoError) as err_neg:
                fn(-220, 0.05)
            assert err_neg.value.code == "invalid_frequency"
        with pytest.raises(MCPVideoError) as detune_err:
            mod.generate_supersaw(440, 0.05, detune=2.5, voices=7)
        assert detune_err.value.code == "invalid_detune"

    # Short & empty filter inputs never crash in numpy/scipy or legacy paths
    short = [0.1, -0.2, 0.3, -0.1, 0.2]
    assert len(dsp_core.apply_lowpass(np.array([], dtype=np.float64), 1000)) == 0
    assert len(dsp_core.apply_highpass(np.array([], dtype=np.float64), 1000)) == 0
    assert len(dsp_core.apply_lowpass(np.array(short, dtype=np.float64), 1000)) == len(short)
    assert len(dsp_core.apply_highpass(np.array(short, dtype=np.float64), 1000)) == len(short)
    assert legacy_core.apply_lowpass([], 1000) == []
    assert legacy_core.apply_highpass([], 1000) == []

    for bad_cutoff in (0, -50, 22050, 30000):
        with pytest.raises(MCPVideoError):
            legacy_core.apply_lowpass(short, bad_cutoff, 44100)
        with pytest.raises(MCPVideoError):
            legacy_core.apply_highpass(short, bad_cutoff, 44100)

    chorused = dsp_core.apply_chorus(np.array(short, dtype=np.float64), voices=0)
    assert np.all(np.isfinite(chorused))

    shaped_list = dsp_core.apply_distortion([0.2, -0.4, 0.6], drive=0.4)
    assert len(shaped_list) == 3 and np.all(np.isfinite(shaped_list))

    with pytest.raises(MCPVideoError):
        legacy_core.apply_distortion([0.2, -0.2], type_="invalid")


def test_ffmpeg_cmd_and_audio_bed_disable_aac_tns_and_clear_true_peak_gate(tmp_path: Path) -> None:
    cmd = _build_ffmpeg_cmd("in.mp4", output_path="out.mp4", video_codec="copy", audio_codec="aac")
    assert "-aac_tns" in cmd and cmd[cmd.index("-aac_tns") + 1] == "0"

    explicit_cmd = _build_ffmpeg_cmd(
        "in.mp4",
        output_path="out.mp4",
        video_codec="copy",
        audio_codec="aac",
        extra=["-aac_tns", "1"],
    )
    assert explicit_cmd.count("-aac_tns") == 1 and explicit_cmd[explicit_cmd.index("-aac_tns") + 1] == "1"

    bed_cmd = engine_audio_bed._render_args(
        "voice.mp4",
        "bed.wav",
        "out.mp4",
        voice_has_audio=True,
        voice_has_video=True,
        target_duration=2.0,
        filter_complex="[0:a][1:a]amix=inputs=2[aout]",
        map_video=True,
    )
    assert "-aac_tns" in bed_cmd and bed_cmd[bed_cmd.index("-aac_tns") + 1] == "0"

    source = tmp_path / "paired-input.mp4"
    output = tmp_path / "normalized.mp4"
    tone = "aevalsrc=0.95*sin(2*PI*997*t)*between(mod(t\\,1.0)\\,0\\,0.05):s=48000:d=6"
    _run_ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=320x180:rate=24:duration=6",
            "-f",
            "lavfi",
            "-i",
            tone,
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-ar",
            "48000",
            "-ac",
            "1",
            "-shortest",
            str(source),
        ]
    )
    audio_filter, _warnings = build_loudnorm_audio_filter(
        str(source),
        start=0.0,
        duration=6.0,
        target_lufs=-14.0,
    )
    assert audio_filter is not None
    _run_ffmpeg(
        _build_ffmpeg_cmd(
            str(source),
            output_path=str(output),
            video_codec="copy",
            audio_codec="aac",
            audio_filter=audio_filter,
        )
    )
    probe = _run_ffmpeg(
        ["-i", str(output), "-vn", "-af", "loudnorm=I=-14:TP=-1:LRA=11:print_format=json", "-f", "null", "-"]
    )
    measured_tp = float(list(_loudnorm_summaries(probe.stderr))[-1]["input_tp"])
    assert measured_tp <= -1.0
    report = quality_check(str(output))
    audio_row = next(row for row in report["checks"] if row["name"] == "audio_levels")
    assert audio_row["passed"] is True


@pytest.mark.skipif(os.name != "posix", reason="POSIX fd table required")
@pytest.mark.parametrize("executable", ["missing-private-token", "nonexecutable-private-token"])
def test_process_tree_failed_launch_leaks_zero_fds_on_procfs_or_devfd(tmp_path: Path, executable: str) -> None:
    fd_dir = next((p for p in ("/proc/self/fd", "/dev/fd") if os.path.isdir(p)), None)
    assert fd_dir is not None
    target = tmp_path / executable
    if executable.startswith("nonexecutable"):
        target.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        target.chmod(0o600)
    before = len(os.listdir(fd_dir))
    with pytest.raises(ProcessingError) as error:
        ProcessTree([str(target), "secret-argument"])
    assert error.value.code == "ffmpeg_exit_-1"
    assert len(os.listdir(fd_dir)) == before
