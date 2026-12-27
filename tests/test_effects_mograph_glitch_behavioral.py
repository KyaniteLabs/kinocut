"""Real-media behavioral tests for effects, mograph, text, glitch, and audio sequencing."""

from __future__ import annotations

import shutil
import subprocess
import wave
from pathlib import Path

import pytest

from kinocut import engine_glitch, server_tools_audio, server_tools_effects
from kinocut.ffmpeg_helpers import _get_video_duration

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg not installed")


@pytest.fixture(scope="module")
def media(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    root = tmp_path_factory.mktemp("effects_beh")
    clip1 = root / "clip1.mp4"
    clip2 = root / "clip2.mp4"
    music = root / "music.wav"
    srt = root / "subs.srt"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=64x64:rate=10:duration=0.5",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=44100:duration=0.5",
            "-ac",
            "2",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(clip1),
        ],
        check=True,
        timeout=60,
    )
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=64x64:r=10:d=0.5",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            str(clip2),
        ],
        check=True,
        timeout=60,
    )
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=220:sample_rate=44100:duration=0.5",
            str(music),
        ],
        check=True,
        timeout=60,
    )
    srt.write_text("1\n00:00:00,000 --> 00:00:00,400\nHello world\n", encoding="utf-8")
    return {"clip1": clip1, "clip2": clip2, "music": music, "srt": srt}


def test_mograph_count_and_progress_styles_render_video(tmp_path: Path) -> None:
    count_out = tmp_path / "count.mp4"
    res = server_tools_effects.video_mograph_count(
        start=1, end=5, duration=0.5, output_path=str(count_out), style={"size": 32, "glow": True}, fps=4
    )
    assert res["success"] is True and count_out.is_file() and _get_video_duration(str(count_out)) > 0.0

    for style in ("bar", "circle", "dots"):
        out = tmp_path / f"prog_{style}.mp4"
        prog = server_tools_effects.video_mograph_progress(duration=0.5, output_path=str(out), style=style, fps=4)
        assert prog["success"] is True and out.is_file() and _get_video_duration(str(out)) > 0.0

    bad = server_tools_effects.video_mograph_progress(
        duration=0.5, output_path=str(tmp_path / "bad.mp4"), style="invalid", fps=4
    )
    assert bad["success"] is False


def test_effects_text_subtitles_and_transition_tools(media: dict[str, Path], tmp_path: Path) -> None:
    c1, c2, srt = str(media["clip1"]), str(media["clip2"]), str(media["srt"])
    for fn, args in (
        (server_tools_effects.effect_vignette, (c1, str(tmp_path / "vig.mp4"))),
        (server_tools_effects.effect_scanlines, (c1, str(tmp_path / "scan.mp4"), 2, 0.2, 0.1)),
        (server_tools_effects.effect_glow, (c1, str(tmp_path / "glow.mp4"))),
        (server_tools_effects.video_layout_pip, (c1, c2, str(tmp_path / "pip.mp4"))),
        (server_tools_effects.video_subtitles_styled, (c1, srt, str(tmp_path / "subs.mp4"))),
        (server_tools_effects.transition_glitch, (c1, c2, str(tmp_path / "t_glitch.mp4"), 0.2, 0.3)),
        (server_tools_effects.transition_pixelate, (c1, c2, str(tmp_path / "t_pix.mp4"), 0.2, 8)),
        (server_tools_effects.transition_morph, (c1, c2, str(tmp_path / "t_morph.mp4"), 0.2, 4)),
    ):
        res = fn(*args)
        assert res["success"] is True, res
        assert Path(
            args[1]
            if fn is not server_tools_effects.video_layout_pip
            and fn is not server_tools_effects.transition_glitch
            and fn is not server_tools_effects.transition_pixelate
            and fn is not server_tools_effects.transition_morph
            else args[2]
        ).is_file()

    for anim in ("fade", "slide-up", "glitch"):
        out = tmp_path / f"txt_{anim}.mp4"
        res = server_tools_effects.video_text_animated(
            c1, "Hi", str(out), animation=anim, font="Arial", size=18, start=0.0, duration=0.4
        )
        assert res["success"] is True and out.is_file() and _get_video_duration(str(out)) > 0.0


def test_glitch_engine_effects_render_valid_video(media: dict[str, Path], tmp_path: Path) -> None:
    c1 = str(media["clip1"])
    for name, fn, kwargs in (
        ("rgb", engine_glitch.glitch_rgb_shift, {"amount": 4, "angle": 45.0, "noise": 2}),
        (
            "jitter",
            engine_glitch.glitch_scanline_jitter,
            {"jitter_amount": 3, "frequency": 2.0, "speed": 1.0, "row_height": 4},
        ),
        (
            "vhs",
            engine_glitch.glitch_vhs_tracking,
            {"tracking": 0.4, "noise_amount": 0.1, "color_bleed": 2, "roll_speed": 1.0},
        ),
        ("datamosh", engine_glitch.glitch_datamoshing, {"drift": 0.3, "iframe_interval": 3}),
        ("cmyk", engine_glitch.glitch_cmyk_split, {"amount": 3, "angle": 30.0, "noise": 2}),
    ):
        out = tmp_path / f"glitch_{name}.mp4"
        res = fn(c1, str(out), **kwargs)
        assert out.is_file() and _get_video_duration(str(out)) > 0.0
        assert res.output_path == str(out)


def test_audio_server_tools_synthesize_sequence_compose_effects_and_duck(
    media: dict[str, Path], tmp_path: Path
) -> None:
    synth_out = tmp_path / "synth.wav"
    res = server_tools_audio.audio_synthesize(str(synth_out), waveform="sine", frequency=440.0, duration=0.15)
    assert res["success"] is True and synth_out.is_file()

    preset_out = tmp_path / "preset.wav"
    res = server_tools_audio.audio_preset("ui-whoosh-up", str(preset_out), duration=0.15)
    assert res["success"] is True and preset_out.is_file()

    seq_out = tmp_path / "seq.wav"
    sequence = [
        {"type": "tone", "waveform": "sine", "frequency": 440, "at": 0.0, "duration": 0.08, "volume": 0.5},
        {"type": "tone", "waveform": "square", "frequency": 330, "at": 0.04, "duration": 0.08, "volume": 0.4},
        {"type": "tone", "waveform": "sawtooth", "frequency": 220, "at": 0.08, "duration": 0.08, "volume": 0.4},
        {"type": "tone", "waveform": "triangle", "frequency": 550, "at": 0.12, "duration": 0.08, "volume": 0.4},
        {"type": "tone", "waveform": "noise", "at": 0.0, "duration": 0.05, "volume": 0.2},
        {"type": "preset", "name": "ui-click", "at": 0.05, "duration": 0.05, "volume": 0.5},
    ]
    res = server_tools_audio.audio_sequence(sequence, str(seq_out))
    assert res["success"] is True and seq_out.is_file()
    with wave.open(str(seq_out), "rb") as handle:
        assert handle.getnframes() > 0

    comp_out = tmp_path / "comp.wav"
    tracks = [
        {"file": str(synth_out), "start": 0.0, "volume": 0.5, "loop": True},
        {"file": str(preset_out), "start": 0.05, "volume": 0.4},
    ]
    res = server_tools_audio.audio_compose(tracks, 0.3, str(comp_out))
    assert res["success"] is True and comp_out.is_file()

    fx_out = tmp_path / "fx.wav"
    effects = [
        {"type": "lowpass", "frequency": 2000},
        {"type": "highpass", "frequency": 100},
        {"type": "normalize"},
        {"type": "reverb", "room_size": 0.3, "wet_level": 0.2},
        {"type": "delay", "delay_time": 0.02, "feedback": 0.2, "mix": 0.2},
        {"type": "compressor", "threshold": 0.4, "ratio": 2.0},
        {"type": "eq", "low_gain": 1.0, "mid_gain": 0.0, "high_gain": -1.0},
        {"type": "chorus", "rate": 1.0, "mix": 0.3},
        {"type": "flanger", "rate": 0.5, "mix": 0.3},
        {"type": "tremolo", "rate": 5.0, "depth": 0.3},
        {"type": "vibrato", "rate": 5.0, "depth": 0.002},
        {"type": "fade", "fade_in": 0.01, "fade_out": 0.01},
    ]
    res = server_tools_audio.audio_effects(str(synth_out), str(fx_out), effects)
    assert res["success"] is True and fx_out.is_file()

    duck_out = tmp_path / "ducked.mp4"
    res = server_tools_audio.video_duck_audio(str(media["clip1"]), str(media["music"]), str(duck_out))
    assert res["success"] is True and duck_out.is_file()

    assert server_tools_audio.audio_sequence([], str(tmp_path / "empty_seq.wav"))["success"] is False
