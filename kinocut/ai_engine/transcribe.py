"""AI-powered video processing using machine learning models.

Optional dependencies:
    - openai-whisper: For speech-to-text transcription
    - imagehash: For AI-enhanced scene detection
    - Pillow: For image processing in scene detection
"""

from __future__ import annotations

import http.client
import logging
import math
import os
import socket
import tempfile
import urllib.error
from pathlib import Path
from typing import Any

from .._install_hints import pip_install_hint
from ..defaults import DEFAULT_LONGFORM_TRANSCRIBE_SECONDS
from ..errors import InputFileError, MCPVideoError
from ..ffmpeg_helpers import (
    _atomic_artifact,
    _get_video_duration,
    _open_staged_writer,
    _run_command,
    _seconds_to_srt_time,
    _validate_artifact_path,
    _validate_output_path as _validate_output_path,
)
from ..host_probes import whisper_model_path
from ..limits import DEFAULT_FFMPEG_TIMEOUT, MAX_AI_TRANSCRIBE_DURATION
from ..offline import is_offline_mode, require_offline_local_artifact
from ..validation import VALID_WHISPER_MODELS
from ..validation_errors import exception_kind, rejected_value

logger = logging.getLogger(__name__)


def _validate_whisper_model(model: str) -> None:
    if model not in VALID_WHISPER_MODELS:
        raise MCPVideoError(
            f"Invalid model: must be one of {sorted(VALID_WHISPER_MODELS)}, got {rejected_value(model)!r}",
            error_type="validation_error",
            code="invalid_parameter",
        )


def _validate_transcribe_duration(video_path: str) -> float:
    duration = _get_video_duration(video_path)
    if duration > MAX_AI_TRANSCRIBE_DURATION:
        raise MCPVideoError(
            f"Video duration ({duration:.0f}s) exceeds transcription maximum of {MAX_AI_TRANSCRIBE_DURATION}s",
            error_type="validation_error",
            code="duration_too_long",
        )
    return duration


def _extract_audio_segment(
    video_path: str,
    start: float,
    duration: float,
    *,
    sample_rate: int = 16000,
    output_dir: str | None = None,
) -> str:
    """Extract a fixed-duration audio segment to a temp WAV file.

    Used by the long-form transcription workflow to slice media up to
    MAX_VIDEO_DURATION into per-chunk WAV files for Whisper.  Output is
    Whisper-optimal 16-bit mono PCM at the requested sample rate.

    Returns the path of the generated WAV file.  The caller is responsible
    for cleanup (long-form paths use a single temp dir per run).
    """
    if isinstance(start, bool) or not isinstance(start, (int, float)) or not math.isfinite(start) or start < 0:
        raise MCPVideoError(
            f"start must be a non-negative number, got {start!r}",
            error_type="validation_error",
            code="invalid_parameter",
        )
    if (
        isinstance(duration, bool)
        or not isinstance(duration, (int, float))
        or not math.isfinite(duration)
        or duration <= 0
    ):
        raise MCPVideoError(
            f"duration must be a positive number, got {duration!r}",
            error_type="validation_error",
            code="invalid_parameter",
        )
    if isinstance(sample_rate, bool) or not isinstance(sample_rate, int) or sample_rate <= 0:
        raise MCPVideoError(
            f"sample_rate must be a positive int, got {sample_rate!r}",
            error_type="validation_error",
            code="invalid_parameter",
        )
    out_fd, out_path = tempfile.mkstemp(suffix=".wav", prefix="kc_longform_", dir=output_dir)
    os.close(out_fd)

    try:
        _run_command(
            [
                "ffmpeg",
                "-y",
                "-ss",
                f"{float(start):.6f}",
                "-i",
                str(video_path),
                "-t",
                f"{float(duration):.6f}",
                "-vn",
                "-acodec",
                "pcm_s16le",
                "-ar",
                str(sample_rate),
                "-ac",
                "1",
                out_path,
            ],
            timeout=DEFAULT_FFMPEG_TIMEOUT,
        )
    except Exception:
        Path(out_path).unlink(missing_ok=True)
        raise
    return out_path


def _extract_transcription_audio(video_path: Path, audio_path: str) -> None:
    """Extract audio from video to 16kHz mono 16-bit PCM WAV for Whisper."""
    _run_command(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(video_path),
            "-vn",  # No video
            "-acodec",
            "pcm_s16le",  # 16-bit PCM
            "-ar",
            "16000",  # 16kHz (Whisper expects this)
            "-ac",
            "1",  # Mono
            audio_path,
        ],
        timeout=DEFAULT_FFMPEG_TIMEOUT,
    )


def _build_transcription_result(result_data: dict[str, Any]) -> dict[str, Any]:
    """Build the transcription result dict from Whisper output, preserving word timings."""
    raw_segments = result_data.get("segments", [])
    segments: list[Any] = []
    for seg in raw_segments:
        if isinstance(seg, dict):
            normalized = dict(seg)
            if "words" in seg:
                normalized["words"] = list(seg.get("words") or ())
            segments.append(normalized)
        else:
            segments.append(seg)
    return {
        "transcript": result_data.get("text", "").strip(),
        "segments": segments,
        "language": result_data.get("language", "unknown"),
    }


def ai_transcribe(
    video: str,
    output_srt: str | None = None,
    model: str = "base",
    language: str | None = None,
    *,
    chunk_longform: bool | None = None,
    backend: str | None = None,
) -> dict[str, Any]:
    """Transcribe with Whisper or the optional local LFM3-Audio backend."""
    selected = (backend or os.environ.get("KINOCUT_ASR_BACKEND") or "whisper").strip().lower()
    if selected not in {"whisper", "lfm3-audio"}:
        raise MCPVideoError("ASR backend must be whisper or lfm3-audio", code="invalid_parameter")
    if "\x00" in video:
        raise InputFileError(video, "Invalid path: contains null bytes")
    whisper = _import_whisper(model) if selected == "whisper" else None
    video_path = Path(video)
    if not video_path.exists():
        raise InputFileError(video)
    if output_srt:
        _validate_artifact_path(output_srt, allow_recorded=True)
    duration = _validate_transcribe_duration(str(video_path))
    if selected == "lfm3-audio":
        from .lfm3_audio import transcribe_video

        result = transcribe_video(video_path, duration, language)
    elif chunk_longform is True or (chunk_longform is None and duration > DEFAULT_LONGFORM_TRANSCRIBE_SECONDS):
        from .transcribe_longform import transcribe_longform

        raw_segments: list[dict[str, Any]] = []
        merged = transcribe_longform(
            str(video_path),
            model=model,
            language=language,
            scene_aware=False,
            deduplicate_segments=True,
            _raw_segments_out=raw_segments,
        )
        result = {"transcript": merged.transcript, "segments": raw_segments, "language": merged.language}
    else:
        result = _single_pass(video_path, whisper, model, language)
    if output_srt:
        with _atomic_artifact(output_srt, allow_recorded=True) as staged, _open_staged_writer(staged) as stream:
            stream.write(_format_srt(result["segments"]).encode("utf-8"))
    return result


def _offline_whisper_path(model: str) -> Path:
    return require_offline_local_artifact(
        whisper_model_path(model), feature="Whisper", env_hint="Stage Whisper weights under the local cache."
    )


def _import_whisper(model: str) -> Any:
    _validate_whisper_model(model)
    if is_offline_mode():
        _offline_whisper_path(model)
    try:
        import whisper
    except ImportError:
        # The hint must name the version that is actually running, not the
        # release this message was written against (audit row 78).
        hint = pip_install_hint("transcribe")
        raise MCPVideoError(
            f"Whisper not installed. Install with: {hint}",
            error_type="dependency_error",
            code="missing_whisper",
            suggested_action={
                "auto_fix": False,
                "description": f"Run: {hint} to enable transcription",
            },
        ) from None

    return whisper


_NETWORK_ERRNOS = frozenset({-3, -2, 101, 110, 111, 113})
_DEFAULT_WHISPER_HOST = "openaipublic.azureedge.net"


def _load_whisper_model(whisper: Any, model: str) -> Any:
    if is_offline_mode():
        path = _offline_whisper_path(model).absolute()
        return whisper.load_model(str(path), download_root=str(path.parent))
    try:
        return whisper.load_model(model)
    except MCPVideoError:
        raise
    except (
        urllib.error.URLError,
        socket.gaierror,
        ConnectionError,
        TimeoutError,
        http.client.HTTPException,
        OSError,
    ) as exc:
        is_net = (
            isinstance(
                exc, (urllib.error.URLError, socket.gaierror, ConnectionError, TimeoutError, http.client.HTTPException)
            )
            or getattr(exc, "errno", None) in _NETWORK_ERRNOS
        )
        if not is_net:
            raise
        logger.warning("Whisper model download failed (%s): %s", exception_kind(exc), exc)
        raise MCPVideoError(
            f"Failed to download Whisper model weights from {_DEFAULT_WHISPER_HOST} ({exception_kind(exc)}). "
            "Retry once network connectivity is restored or pre-stage Whisper weights in the local cache.",
            error_type="network_error",
            code="whisper_download_failed",
            suggested_action={
                "auto_fix": False,
                "description": f"Check network/DNS access to {_DEFAULT_WHISPER_HOST} and retry once connected.",
            },
        ) from None


def _single_pass(video_path: Path, whisper: Any, model: str, language: str | None) -> dict[str, Any]:
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        audio_path = tmp.name
    try:
        _extract_transcription_audio(video_path, audio_path)
        whisper_model = _load_whisper_model(whisper, model)
        options: dict[str, Any] = {"word_timestamps": True}
        if language:
            options["language"] = language
        return _build_transcription_result(whisper_model.transcribe(audio_path, **options))
    finally:
        Path(audio_path).unlink(missing_ok=True)


def _format_srt(segments: list[dict[str, Any]]) -> str:
    """Convert whisper segments to SRT format.

    SRT Format:
        1
        00:00:00,000 --> 00:00:02,000
        Hello world

        2
        00:00:02,000 --> 00:00:04,000
        Second line
    """
    srt_lines: list[str] = []
    index = 1

    for segment in segments:
        start_time = segment.get("start", 0.0)
        end_time = segment.get("end", 0.0)
        text = segment.get("text", "").strip()

        if not text:
            continue

        # Format: index, time range, text, blank line
        srt_lines.append(str(index))
        srt_lines.append(f"{_seconds_to_srt_time(start_time)} --> {_seconds_to_srt_time(end_time)}")
        srt_lines.append(text)
        srt_lines.append("")  # Blank line between entries
        index += 1

    return "\n".join(srt_lines)


def _format_txt(segments: list[dict[str, Any]]) -> str:
    """Convert Whisper segments to plain text (no timestamps)."""
    lines = []
    for segment in segments:
        text = segment.get("text", "").strip()
        if text:
            lines.append(text)
    return "\n".join(lines)


def _format_md(segments: list[dict[str, Any]]) -> str:
    """Convert Whisper segments to Markdown with inline timestamps.

    Format:
        **[00:00:01]** Hello world.
        **[00:00:03]** Second line.
    """
    lines = []
    for segment in segments:
        text = segment.get("text", "").strip()
        start = segment.get("start", 0.0)
        if text:
            # Reuse SRT formatter but drop milliseconds for readability
            ts = _seconds_to_srt_time(start).split(",")[0]
            lines.append(f"**[{ts}]** {text}")
    return "\n\n".join(lines)


def _format_json_transcript(
    transcript: str,
    segments: list[dict[str, Any]],
    language: str,
) -> dict[str, Any]:
    """Return structured JSON-serializable transcript data with full segment metadata."""
    return {
        "transcript": transcript,
        "language": language,
        "segment_count": len(segments),
        "segments": [
            {
                **{
                    key: value
                    for key, value in seg.items()
                    if key not in {"id", "start", "end", "text", "tokens", "avg_logprob", "no_speech_prob"}
                },
                "id": seg.get("id", i),
                "start": seg.get("start", 0.0),
                "end": seg.get("end", 0.0),
                "text": seg.get("text", "").strip(),
                "tokens": seg.get("tokens", []),
                "avg_logprob": seg.get("avg_logprob"),
                "no_speech_prob": seg.get("no_speech_prob"),
            }
            for i, seg in enumerate(segments)
        ],
    }
