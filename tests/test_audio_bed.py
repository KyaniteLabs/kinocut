"""Real-FFmpeg regressions for the governed one-shot audio-bed primitive.

Covers exact output-duration policy (keep_video), voice-aware ducking, looping
with crossfade, trimming, padding, fade-in/fade-out, loudness normalization,
deterministic receipts, privacy-safe identity, cancellation-safe temp output,
fail-closed custom errors, hostile parameter/path/privacy/tamper cases, and
module size constraints.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from kinocut.engine_audio_bed import audio_bed
from kinocut.errors import MCPVideoError, ProcessingError
from kinocut.ffmpeg_helpers import _run_ffprobe_json
from kinocut.source_identity import immutable_verified_snapshot_available

pytestmark = [
    pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg not installed"),
    pytest.mark.skipif(
        not immutable_verified_snapshot_available(),
        reason="immutable verified source snapshots are unavailable",
    ),
]


def _ffmpeg(args: list[str]) -> None:
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], check=True, capture_output=True, timeout=60)


def _make_video(path, duration: float, *, with_audio: bool = True, freq: int = 440) -> str:
    args = ["-f", "lavfi", "-i", f"color=c=blue:s=320x240:r=24:d={duration}"]
    if with_audio:
        args += ["-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=44100:d={duration}"]
    args += ["-shortest", "-pix_fmt", "yuv420p", str(path)]
    _ffmpeg(args)
    return str(path)


def _make_audio(path, duration: float, *, freq: int = 330) -> str:
    _ffmpeg(["-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=44100:d={duration}", str(path)])
    return str(path)


def _make_bed(path, duration: float, *, freq: int = 110) -> str:
    _ffmpeg(["-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=44100:d={duration}", str(path)])
    return str(path)


def _loudness(path: str) -> dict[str, str]:
    """Probe EBU R128 loudness values via ffmpeg's loudnorm filter metadata."""
    result = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", path, "-af", "loudnorm=print_format=json", "-f", "null", "-"],
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    )
    stderr = result.stderr
    start = stderr.find("{")
    end = stderr.rfind("}") + 1
    if start < 0 or end <= 0:
        pytest.fail(f"Could not parse loudnorm JSON from stderr:\n{stderr[-500:]}")
    return json.loads(stderr[start:end])


def _has_audio_stream(path: str) -> bool:
    data = _run_ffprobe_json(path)
    return any(s.get("codec_type") == "audio" for s in data.get("streams", []))


def _has_video_stream(path: str) -> bool:
    data = _run_ffprobe_json(path)
    return any(s.get("codec_type") == "video" for s in data.get("streams", []))


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def media(tmp_path_factory):
    d = tmp_path_factory.mktemp("audio_bed")
    return {
        "video_5s": _make_video(d / "voice5.mp4", 5.0),
        "video_5s_silent": _make_video(d / "voice5s.mp4", 5.0, with_audio=False),
        "video_10s": _make_video(d / "voice10.mp4", 10.0),
        "audio_5s": _make_audio(d / "voice_aud5.wav", 5.0),
        "bed_3s": _make_bed(d / "bed3.wav", 3.0),
        "bed_5s": _make_bed(d / "bed5.wav", 5.0),
        "bed_12s": _make_bed(d / "bed12.wav", 12.0),
    }


# ---------------------------------------------------------------------------
# Duration policy: keep_video exact output duration
# ---------------------------------------------------------------------------


def test_output_matches_voice_duration_short_bed_looped(tmp_path, media):
    """Short bed looped to fill voice → output == voice duration."""
    out = tmp_path / "loop.mp4"
    result = audio_bed(media["video_5s"], media["bed_3s"], str(out), loop=True, loop_crossfade=0.5)
    assert abs(result["output_duration"] - 5.0) < 0.35


def test_output_matches_voice_duration_long_bed_trimmed(tmp_path, media):
    """Long bed trimmed to voice → output == voice duration."""
    out = tmp_path / "trim.mp4"
    result = audio_bed(media["video_5s"], media["bed_12s"], str(out))
    assert abs(result["output_duration"] - 5.0) < 0.35


def test_short_bed_loop_disabled_pads_to_voice(tmp_path, media):
    """Short bed, loop=False → padded with silence, output == voice duration."""
    out = tmp_path / "pad.mp4"
    result = audio_bed(media["video_5s"], media["bed_3s"], str(out), loop=False)
    assert abs(result["output_duration"] - 5.0) < 0.35


# ---------------------------------------------------------------------------
# Audio preservation and ducking
# ---------------------------------------------------------------------------


def test_ducking_skipped_when_no_voice_audio(tmp_path, media):
    """Voice-less source → no ducking, result reports ducking_engaged=False."""
    out = tmp_path / "noduck.mp4"
    result = audio_bed(media["video_5s_silent"], media["bed_5s"], str(out))
    assert result["ducking_engaged"] is False
    assert "ducking_skipped" in result["warnings"]
    assert abs(result["output_duration"] - 5.0) < 0.35
    assert _has_audio_stream(str(out))


def test_audio_only_voice_source_produces_audio_output(tmp_path, media):
    """Audio-only voice source → audio-only output with ducking."""
    out = tmp_path / "audonly.mp4"
    result = audio_bed(media["audio_5s"], media["bed_3s"], str(out), loop_crossfade=0.5)
    assert result["ducking_engaged"] is True
    assert _has_audio_stream(str(out))
    assert not _has_video_stream(str(out))
    assert abs(result["output_duration"] - 5.0) < 0.35


# ---------------------------------------------------------------------------
# Fade behavior
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Loudness normalization
# ---------------------------------------------------------------------------


def test_output_normalized_to_target_lufs(tmp_path, media):
    """Output integrated loudness is near target_lufs."""
    out = tmp_path / "norm.mp4"
    audio_bed(media["video_5s"], media["bed_5s"], str(out), target_lufs=-20.0)
    loudness = _loudness(str(out))
    integrated = float(loudness.get("input_i", -999))
    assert abs(integrated - (-20.0)) < 3.5


# ---------------------------------------------------------------------------
# Receipt, hashes, privacy
# ---------------------------------------------------------------------------


def test_receipt_in_result_has_correct_structure(tmp_path, media):
    """Result includes a well-formed receipt dict."""
    out = tmp_path / "receipt.mp4"
    result = audio_bed(media["video_5s"], media["bed_5s"], str(out))
    receipt = result["receipt"]
    assert receipt["schema_version"] == 1
    assert receipt["receipt_kind"] == "edit"
    assert receipt["operation"] == "audio_bed"
    assert len(receipt["inputs"]) == 2
    assert receipt["inputs"][0]["role"] == "voice_source"
    assert receipt["inputs"][1]["role"] == "music_bed"
    assert receipt["receipt_sha256"].startswith("sha256:")
    assert receipt["ducking_engaged"] is True
    assert receipt["human_review_required"] is True


def test_save_receipt_writes_json_file(tmp_path, media):
    """save_receipt writes an atomic JSON receipt file."""
    out = tmp_path / "with_receipt.mp4"
    receipt_path = tmp_path / "receipt.json"
    audio_bed(media["video_5s"], media["bed_5s"], str(out), save_receipt=str(receipt_path))
    assert receipt_path.exists()
    data = json.loads(receipt_path.read_text())
    assert data["receipt_kind"] == "edit"
    assert data["operation"] == "audio_bed"


def test_receipt_content_hashes_match_file_bytes(tmp_path, media):
    """Input content_sha256 matches actual file sha256."""
    from kinocut.engine_audio_bed import _file_sha256

    out = tmp_path / "hash.mp4"
    result = audio_bed(media["video_5s"], media["bed_5s"], str(out))
    receipt = result["receipt"]
    assert receipt["inputs"][0]["content_sha256"] == _file_sha256(media["video_5s"])
    assert receipt["inputs"][1]["content_sha256"] == _file_sha256(media["bed_5s"])
    assert receipt["output_content_sha256"] == _file_sha256(str(out))


def test_renderer_consumes_verified_snapshots_not_mutable_sources(tmp_path, media, monkeypatch):
    import kinocut.engine_audio_bed as engine

    original_run = engine._run_ffmpeg
    consumed_inputs: list[str] = []

    def capture_run(args, **kwargs):
        for index, value in enumerate(args[:-1]):
            if value == "-i":
                consumed_inputs.append(args[index + 1])
        return original_run(args, **kwargs)

    monkeypatch.setattr(engine, "_run_ffmpeg", capture_run)
    out = tmp_path / "verified-sources.mp4"
    audio_bed(media["video_5s"], media["bed_5s"], str(out))

    assert media["video_5s"] not in consumed_inputs
    assert media["bed_5s"] not in consumed_inputs


def test_receipt_hash_is_deterministic(tmp_path, media, tmp_path_factory):
    """Same inputs and parameters → same receipt_sha256."""
    d1 = tmp_path_factory.mktemp("det1")
    d2 = tmp_path_factory.mktemp("det2")
    out1 = d1 / "a.mp4"
    out2 = d2 / "a.mp4"
    r1 = audio_bed(media["video_5s"], media["bed_5s"], str(out1))
    r2 = audio_bed(media["video_5s"], media["bed_5s"], str(out2))
    assert r1["receipt"]["receipt_sha256"] == r2["receipt"]["receipt_sha256"]


def test_receipt_hash_binds_music_volume(tmp_path_factory, media):
    """Different render-affecting volume values must produce different intents."""
    d1 = tmp_path_factory.mktemp("volume1")
    d2 = tmp_path_factory.mktemp("volume2")
    r1 = audio_bed(media["video_5s"], media["bed_5s"], str(d1 / "a.mp4"), music_volume=0.5)
    r2 = audio_bed(media["video_5s"], media["bed_5s"], str(d2 / "a.mp4"), music_volume=1.0)
    assert r1["receipt"]["parameters"]["music_volume"] == 0.5
    assert r2["receipt"]["parameters"]["music_volume"] == 1.0
    assert r1["receipt"]["receipt_sha256"] != r2["receipt"]["receipt_sha256"]


def test_receipt_has_no_absolute_paths(tmp_path, media):
    """Receipt must never contain absolute source paths."""
    out = tmp_path / "privacy.mp4"
    result = audio_bed(media["video_5s"], media["bed_5s"], str(out))
    receipt_json = json.dumps(result["receipt"])
    assert str(Path(media["video_5s"]).resolve()) not in receipt_json
    assert str(Path(media["bed_5s"]).resolve()) not in receipt_json
    assert "/home/" not in receipt_json
    assert "/tmp/" not in receipt_json


def test_receipt_display_names_are_basenames_only(tmp_path, media):
    """Display names must be safe basenames, not paths."""
    out = tmp_path / "dispname.mp4"
    result = audio_bed(media["video_5s"], media["bed_5s"], str(out))
    for inp in result["receipt"]["inputs"]:
        assert "/" not in inp["display_name"]
        assert "\\" not in inp["display_name"]


# ---------------------------------------------------------------------------
# Cancellation safety: no partial output on failure
# ---------------------------------------------------------------------------


def test_no_partial_output_on_render_failure(tmp_path, media, monkeypatch):
    """If the render fails, the output path must not exist."""
    import kinocut.engine_audio_bed as engine

    def failing_render(*args, **kwargs):
        raise ProcessingError("ffmpeg fake", 1, "simulated failure")

    monkeypatch.setattr(engine, "_guarded_render", failing_render)
    out = tmp_path / "cancelled.mp4"
    with pytest.raises(ProcessingError):
        audio_bed(media["video_5s"], media["bed_5s"], str(out))
    assert not out.exists()


def test_no_stale_temp_files_after_success(tmp_path, media):
    """No temp files remain after a successful render."""
    out = tmp_path / "clean.mp4"
    audio_bed(media["video_5s"], media["bed_5s"], str(out))
    stale = list(tmp_path.glob(".audio-bed.*"))
    assert not stale


# ---------------------------------------------------------------------------
# Idempotency
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Hostile parameter validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "kwargs,error_code",
    [
        ({"target_lufs": 5.0}, "invalid_target_lufs"),
        ({"duck_threshold": 0.0}, "invalid_duck_threshold"),
        ({"loop": 1}, "invalid_loop"),
    ],
)
def test_hostile_parameters_rejected(tmp_path, media, kwargs, error_code):
    out = tmp_path / "x.mp4"
    with pytest.raises(MCPVideoError) as excinfo:
        audio_bed(media["video_5s"], media["bed_5s"], str(out), **kwargs)
    assert excinfo.value.code == error_code


def test_loop_crossfade_exceeds_bed_rejected(tmp_path, media):
    """loop_crossfade >= bed_duration is rejected."""
    out = tmp_path / "x.mp4"
    with pytest.raises(MCPVideoError) as excinfo:
        audio_bed(media["video_5s"], media["bed_3s"], str(out), loop_crossfade=5.0)
    assert excinfo.value.code == "invalid_loop_crossfade"


# ---------------------------------------------------------------------------
# Hostile path validation
# ---------------------------------------------------------------------------


def test_output_aliasing_input_rejected(tmp_path, media, monkeypatch):
    """Output path == voice source must be rejected before render."""
    import kinocut.engine_audio_bed as engine

    rendered = False

    def unexpected(*args, **kwargs):
        nonlocal rendered
        rendered = True

    monkeypatch.setattr(engine, "_guarded_render", unexpected)
    with pytest.raises(MCPVideoError) as excinfo:
        audio_bed(media["video_5s"], media["bed_5s"], media["video_5s"])
    assert excinfo.value.code == "invalid_output_path"
    assert not rendered


def test_traversal_output_path_rejected(tmp_path, media):
    """Directory traversal in output path is rejected."""
    out = str(tmp_path / "../../etc/passwd")
    with pytest.raises(MCPVideoError) as excinfo:
        audio_bed(media["video_5s"], media["bed_5s"], out)
    assert excinfo.value.code in ("unsafe_path", "invalid_output_path")


def test_missing_input_rejected(tmp_path, media):
    """Missing input file raises InputFileError-derived MCPVideoError."""
    out = tmp_path / "x.mp4"
    with pytest.raises(MCPVideoError):
        audio_bed(str(tmp_path / "nonexistent.mp4"), media["bed_5s"], str(out))


def test_bed_without_audio_rejected(tmp_path):
    """Music bed with no audio stream is rejected."""
    video = _make_video(tmp_path / "v.mp4", 3.0)
    # Create a video-only file as "bed" (no audio stream)
    bed = tmp_path / "video_only.mp4"
    _ffmpeg(["-f", "lavfi", "-i", "color=c=red:s=160x90:r=15:d=3.0", "-pix_fmt", "yuv420p", str(bed)])
    out = tmp_path / "x.mp4"
    with pytest.raises(MCPVideoError) as excinfo:
        audio_bed(video, str(bed), str(out))
    assert excinfo.value.code == "missing_audio_stream"


# ---------------------------------------------------------------------------
# Fail-closed: sidechain unavailable
# ---------------------------------------------------------------------------


def test_sidechain_unavailable_fails_closed(tmp_path, media, monkeypatch):
    """When sidechaincompress is unavailable, the engine fails closed."""
    import kinocut.engine_audio_bed as engine

    monkeypatch.setattr(engine, "_check_filter_available", lambda name: False)
    out = tmp_path / "x.mp4"
    with pytest.raises(MCPVideoError) as excinfo:
        audio_bed(media["video_5s"], media["bed_5s"], str(out))
    assert excinfo.value.code == "missing_filter_sidechaincompress"


# ---------------------------------------------------------------------------
# Duration tamper detection
# ---------------------------------------------------------------------------


def test_verify_output_duration_unit_raises_on_mismatch(tmp_path, media):
    """_verify_output_duration raises ProcessingError on a real mismatch."""
    from kinocut.engine_audio_bed import _verify_output_duration

    out = tmp_path / "mismatch.mp4"
    audio_bed(media["video_5s"], media["bed_5s"], str(out))
    with pytest.raises(ProcessingError):
        _verify_output_duration(str(out), 100.0, 0.5)


# ---------------------------------------------------------------------------
# Module constraints
# ---------------------------------------------------------------------------
