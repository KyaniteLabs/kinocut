"""Explicit FFmpeg encoder probing, failure classification, and fallback contract."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass
import re
import subprocess
from typing import Any

from .bounded_process import run_bounded
from .engine_runtime_utils import _ffmpeg
from .errors import MCPVideoError, ProcessingError
from .limits import resolve_ffmpeg_timeout
from .validation_errors import rejected_value

# Precedence: specific corrupt/invalid media > specific filtergraph syntax/missing-filter >
# encoder/device init failures > generic invalid-argument fallback.
_INVALID_MEDIA_RE = re.compile(
    r"(invalid data found when processing input|moov atom not found|could not find codec parameters|"
    r"error reading header|corrupt)",
    re.IGNORECASE,
)
_SPECIFIC_FILTERGRAPH_ERROR_RE = re.compile(
    r"(no such filter|unable to parse option|error initializing complex filters|"
    r"cannot find a matching stream|unconnected outputs|filter.*not found)",
    re.IGNORECASE,
)
_ENCODER_INIT_ERROR_RE = re.compile(
    r"(unknown encoder|encoder .* not found|cannot load|device .* failed|"
    r"initialization failed|not capable|hwupload|no capable devices found|unsupported device)",
    re.IGNORECASE,
)
_GENERIC_FILTERGRAPH_ERROR_RE = re.compile(r"(invalid argument)", re.IGNORECASE)

_PROCESS_OWNERSHIP_CODES = frozenset({"process_ownership_unavailable", "process_cleanup_failed"})
_ENCODER_LIST_CACHE: dict[str, frozenset[str]] = {}
_SMOKE_PROBE_CACHE: dict[tuple[str, str, str], bool] = {}


@dataclass(frozen=True)
class EncoderSelection:
    """Audit record describing requested vs. active video encoder and any fallback."""

    requested_encoder: str
    actual_encoder: str
    fallback_reason: str | None = None

    def to_metadata(self) -> dict[str, str | None]:
        return asdict(self)


def clear_encoder_probe_cache() -> None:
    """Clear cached encoder capability and smoke-probe results."""
    _ENCODER_LIST_CACHE.clear()
    _SMOKE_PROBE_CACHE.clear()


def default_fallback_for_encoder(requested_encoder: str) -> tuple[str, bool]:
    """Return ``(fallback_encoder, allow_fallback)`` appropriate for *requested_encoder*."""
    if requested_encoder.startswith("h264_") or requested_encoder == "libopenh264":
        return "libx264", True
    if requested_encoder.startswith("hevc_"):
        return "libx265", True
    return requested_encoder, False


def _available_encoders_for_binary(ffmpeg_bin: str) -> frozenset[str] | None:
    """Return advertised encoders for *ffmpeg_bin*, or None on transient failure (never cached)."""
    cached = _ENCODER_LIST_CACHE.get(ffmpeg_bin)
    if cached is not None:
        return cached
    timeout = resolve_ffmpeg_timeout(default=10)
    try:
        proc = run_bounded([ffmpeg_bin, "-encoders"], timeout=timeout)
    except MCPVideoError as exc:
        if exc.code in _PROCESS_OWNERSHIP_CODES:
            raise
        return None
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    found: set[str] = set()
    for line in proc.stdout.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and len(parts[0]) == 6 and parts[0][0] in {"V", "A", "S"}:
            found.add(parts[1])
    if not found:
        return None
    result = frozenset(found)
    _ENCODER_LIST_CACHE[ffmpeg_bin] = result
    return result


def probe_encoder_available(encoder: str, *, device: str | None = None, smoke: bool = True) -> bool:
    """Return True when *encoder* passes a bounded smoke-initialization probe on *ffmpeg*."""
    if not encoder or encoder == "copy":
        return True
    try:
        ffmpeg_bin = _ffmpeg()
    except MCPVideoError:
        return False
    cache_key = (ffmpeg_bin, encoder, device or "")
    if smoke and cache_key in _SMOKE_PROBE_CACHE:
        return _SMOKE_PROBE_CACHE[cache_key]

    advertised = _available_encoders_for_binary(ffmpeg_bin)
    if advertised is None:
        return False
    if encoder not in advertised:
        if smoke:
            _SMOKE_PROBE_CACHE[cache_key] = False
        return False
    if not smoke:
        return True

    timeout = resolve_ffmpeg_timeout(default=10)
    cmd = [
        ffmpeg_bin,
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=c=black:s=128x128:d=0.04:r=25",
        "-frames:v",
        "1",
    ]
    if device:
        cmd.extend(["-init_hw_device", device])
    cmd.extend(["-c:v", encoder, "-f", "null", "-"])
    try:
        proc = run_bounded(cmd, timeout=timeout, discard_stdout=True)
    except MCPVideoError as exc:
        if exc.code in _PROCESS_OWNERSHIP_CODES:
            raise
        return False
    except (OSError, subprocess.SubprocessError):
        return False

    if proc.returncode == 0:
        _SMOKE_PROBE_CACHE[cache_key] = True
        return True
    if classify_ffmpeg_failure(proc.stderr) == "encoder_unavailable":
        _SMOKE_PROBE_CACHE[cache_key] = False
    return False


def classify_ffmpeg_failure(stderr: str) -> str:
    """Classify FFmpeg failure stderr into deterministic non-retryable/fallback categories."""
    text = stderr or ""
    if _INVALID_MEDIA_RE.search(text):
        return "invalid_media"
    if _SPECIFIC_FILTERGRAPH_ERROR_RE.search(text):
        return "invalid_filtergraph"
    if _ENCODER_INIT_ERROR_RE.search(text):
        return "encoder_unavailable"
    if _GENERIC_FILTERGRAPH_ERROR_RE.search(text):
        return "invalid_filtergraph"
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
        if not allow_fallback or requested_encoder == fallback_encoder or not probe(fallback_encoder):
            raise MCPVideoError(
                f"Requested encoder ({rejected_value(requested_encoder)}) failed to initialize",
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
            f"Requested encoder ({rejected_value(requested_encoder)}) is unavailable",
            error_type="dependency_error",
            code="encoder_unavailable",
        )
    return EncoderSelection(
        requested_encoder=requested_encoder,
        actual_encoder=fallback_encoder,
        fallback_reason="requested_encoder_unavailable",
    )


def run_with_encoder_contract(
    requested_encoder: str,
    *,
    build_cmd: Callable[[str], list[str]],
    run_fn: Callable[[list[str]], Any],
    fallback_encoder: str | None = None,
    allow_fallback: bool | None = None,
    probe_fn: Callable[[str], bool] | None = None,
) -> tuple[Any, EncoderSelection]:
    """Execute *run_fn(build_cmd(encoder))* with verified preflight and runtime fallback."""
    default_fb, default_allow = default_fallback_for_encoder(requested_encoder)
    fb = fallback_encoder if fallback_encoder is not None else default_fb
    allow = allow_fallback if allow_fallback is not None else default_allow
    selection = resolve_encoder_with_fallback(
        requested_encoder,
        fallback_encoder=fb,
        allow_fallback=allow,
        probe_fn=probe_fn,
    )
    args = build_cmd(selection.actual_encoder)
    try:
        return run_fn(args), selection
    except ProcessingError as exc:
        can_retry = allow and selection.actual_encoder == requested_encoder and requested_encoder != fb
        fallback_sel = resolve_encoder_with_fallback(
            selection.actual_encoder,
            fallback_encoder=fb,
            allow_fallback=can_retry,
            probe_fn=probe_fn,
            error_stderr=exc.full_stderr,
        )
        retry_args = build_cmd(fallback_sel.actual_encoder)
        final_sel = EncoderSelection(
            requested_encoder=requested_encoder,
            actual_encoder=fallback_sel.actual_encoder,
            fallback_reason=fallback_sel.fallback_reason,
        )
        return run_fn(retry_args), final_sel
