"""Explicit FFmpeg encoder probing, failure classification, and fallback contract."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass
from functools import lru_cache
import re
import subprocess

from .bounded_process import run_bounded
from .engine_runtime_utils import _ffmpeg
from .errors import MCPVideoError
from .limits import resolve_ffmpeg_timeout

_FILTERGRAPH_ERROR_RE = re.compile(
    r"(no such filter|unable to parse option|invalid argument|error initializing complex filters|"
    r"cannot find a matching stream|unconnected outputs|filter.*not found)",
    re.IGNORECASE,
)
_INVALID_MEDIA_RE = re.compile(
    r"(invalid data found when processing input|moov atom not found|could not find codec parameters|"
    r"error reading header|corrupt)",
    re.IGNORECASE,
)
_ENCODER_INIT_ERROR_RE = re.compile(
    r"(unknown encoder|encoder .* not found|cannot load|device .* failed|"
    r"initialization failed|not capable|hwupload|no capable devices found|unsupported device)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class EncoderSelection:
    """Audit record describing requested vs. active video encoder and any fallback."""

    requested_encoder: str
    actual_encoder: str
    fallback_reason: str | None = None

    def to_metadata(self) -> dict[str, str | None]:
        return asdict(self)


@lru_cache(maxsize=1)
def _available_encoders_cached(ffmpeg_bin: str) -> frozenset[str]:
    timeout = resolve_ffmpeg_timeout(default=10)
    try:
        proc = run_bounded([ffmpeg_bin, "-encoders"], timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return frozenset()
    if proc.returncode != 0:
        return frozenset()
    found: set[str] = set()
    for line in proc.stdout.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and len(parts[0]) == 6 and parts[0][0] in {"V", "A", "S"}:
            found.add(parts[1])
    return frozenset(found)


def probe_encoder_available(encoder: str) -> bool:
    """Return True when the local FFmpeg build advertises *encoder*."""
    if not encoder or encoder == "copy":
        return True
    try:
        ffmpeg_bin = _ffmpeg()
    except MCPVideoError:
        return False
    return encoder in _available_encoders_cached(ffmpeg_bin)


def classify_ffmpeg_failure(stderr: str) -> str:
    """Classify FFmpeg failure stderr into deterministic non-retryable/fallback categories."""
    text = stderr or ""
    if _FILTERGRAPH_ERROR_RE.search(text):
        return "invalid_filtergraph"
    if _INVALID_MEDIA_RE.search(text):
        return "invalid_media"
    if _ENCODER_INIT_ERROR_RE.search(text):
        return "encoder_unavailable"
    return "processing_error"


def resolve_encoder_with_fallback(
    requested_encoder: str,
    *,
    fallback_encoder: str = "libx264",
    allow_fallback: bool = True,
    probe_fn: Callable[[str], bool] | None = None,
    error_stderr: str | None = None,
) -> EncoderSelection:
    """Resolve an encoder while refusing blind fallback on bad media or filtergraphs."""
    probe = probe_encoder_available if probe_fn is None else probe_fn
    if error_stderr is not None:
        kind = classify_ffmpeg_failure(error_stderr)
        if kind == "invalid_filtergraph":
            raise MCPVideoError(
                "FFmpeg filtergraph failed validation; refusing encoder fallback",
                error_type="validation_error",
                code="invalid_filtergraph",
            )
        if kind == "invalid_media":
            raise MCPVideoError(
                "Input media is invalid or corrupt; refusing encoder fallback",
                error_type="validation_error",
                code="invalid_media",
            )
        if kind != "encoder_unavailable":
            raise MCPVideoError(
                "Video encode failed outside encoder initialization",
                error_type="processing_error",
                code=kind,
            )
        if not allow_fallback or requested_encoder == fallback_encoder:
            raise MCPVideoError(
                f"Requested encoder '{requested_encoder}' failed to initialize",
                error_type="dependency_error",
                code="encoder_unavailable",
            )
        return EncoderSelection(
            requested_encoder=requested_encoder,
            actual_encoder=fallback_encoder,
            fallback_reason="hardware_encoder_init_failed",
        )

    if probe(requested_encoder):
        return EncoderSelection(requested_encoder=requested_encoder, actual_encoder=requested_encoder)
    if not allow_fallback or requested_encoder == fallback_encoder or not probe(fallback_encoder):
        raise MCPVideoError(
            f"Requested encoder '{requested_encoder}' is unavailable",
            error_type="dependency_error",
            code="encoder_unavailable",
        )
    return EncoderSelection(
        requested_encoder=requested_encoder,
        actual_encoder=fallback_encoder,
        fallback_reason="requested_encoder_unavailable",
    )
