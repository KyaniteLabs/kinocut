"""Explicit FFmpeg encoder probing, failure classification, and fallback contract."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
import os
import re
import subprocess
import sys
from typing import Any
import warnings as _warnings

from .bounded_process import run_bounded
from .engine_runtime_utils import (
    _capability_disk_cache_allowed,
    _check_filter_available,
    _clear_runtime_capability_cache,
    _ffmpeg,
    _ffmpeg_binary_fingerprint,
    _load_capability_entry,
    _quality_args,
    _save_capability_entry,
)
from .errors import MCPVideoError, ProcessingError
from .limits import DEFAULT_CRF, VAAPI_PROBE_TIMEOUT, resolve_ffmpeg_timeout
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
_REAL_RUN_BOUNDED = run_bounded

_HDR_TRANSFERS = frozenset({"arib-std-b67", "smpte2084"})
_HDR_COLOR_SPACES = frozenset({"bt2020nc", "bt2020c"})
_HDR_EXISTING_FILTERS = ("tonemap", "zscale", "colorspace")
_ZSCALE_TONEMAP_CHAIN = (
    "zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,"
    "tonemap=tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p"
)
# No fast=1: that option makes FFmpeg skip the primaries and gamma conversion this chain exists for.
_COLORSPACE_SDR_CHAIN = "colorspace=all=bt709:iall=bt2020,format=yuv420p"

_HW_BACKENDS: dict[str, tuple[str, ...]] = {
    "videotoolbox": ("h264_videotoolbox",),
    "nvenc": ("h264_nvenc",),
    "vaapi": ("h264_vaapi",),
    "qsv": ("h264_qsv",),
    "amf": ("h264_amf",),
}
_HW_ENV_ENABLED = frozenset({"auto", "1", *_HW_BACKENDS})
_HW_QP_ENCODERS = frozenset({"h264_vaapi", "h264_qsv", "h264_amf"})


def _encoder_disk_cache_allowed() -> bool:
    return _capability_disk_cache_allowed() and run_bounded is _REAL_RUN_BOUNDED


@dataclass(frozen=True)
class EncoderSelection:
    """Audit record describing requested vs. active video encoder and any fallback."""

    requested_encoder: str
    actual_encoder: str
    fallback_reason: str | None = None

    def to_metadata(self) -> dict[str, str | None]:
        return asdict(self)


def clear_encoder_probe_cache() -> None:
    """Clear cached encoder capability, filter, and smoke-probe results (memory and disk)."""
    _ENCODER_LIST_CACHE.clear()
    _SMOKE_PROBE_CACHE.clear()
    _VAAPI_DEVICE_CACHE.clear()
    _clear_runtime_capability_cache()


_VAAPI_DEVICE_CACHE: dict[str, dict[str, Any]] = {}


def vaapi_render_nodes() -> list[str]:
    import glob

    return sorted(glob.glob("/dev/dri/renderD*"))


def _vaapi_encodes_on(ffmpeg_bin: str, node: str, *, timeout: float) -> bool:
    """Upload one frame to *node* and encode it with ``h264_vaapi``. Nothing else proves the device."""
    cmd = [
        ffmpeg_bin,
        "-hide_banner",
        "-v",
        "error",
        "-init_hw_device",
        f"vaapi=kinocut_probe:{node}",
        "-filter_hw_device",
        "kinocut_probe",
        "-f",
        "lavfi",
        "-i",
        "color=c=black:s=128x128:d=0.04:r=25",
        "-frames:v",
        "1",
        "-vf",
        "format=nv12,hwupload",
        "-c:v",
        "h264_vaapi",
        "-f",
        "null",
        "-",
    ]
    try:
        proc = run_bounded(cmd, timeout=timeout, discard_stdout=True)
    except (MCPVideoError, OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0


def probe_vaapi_device(ffmpeg_bin: str | None = None) -> dict[str, Any]:
    """Find the first render node that really encodes with VA-API.

    That FFmpeg lists ``h264_vaapi`` says nothing about the machine. On Apple Silicon Omarchy the
    render node exists and no hardware encoder sits behind it, so the probe encodes on each node.
    """
    if ffmpeg_bin is None:
        try:
            ffmpeg_bin = _ffmpeg()
        except MCPVideoError:
            ffmpeg_bin = None
    nodes = vaapi_render_nodes()
    if ffmpeg_bin is None or not nodes:
        return {"usable": False, "node": None, "nodes": nodes, "reason": "no render node on this machine"}
    cached = _VAAPI_DEVICE_CACHE.get(ffmpeg_bin)
    if cached is not None:
        return cached
    result: dict[str, Any] = {
        "usable": False,
        "node": None,
        "nodes": nodes,
        "reason": "no render node here can encode with VA-API",
    }
    timeout = resolve_ffmpeg_timeout(VAAPI_PROBE_TIMEOUT, default=VAAPI_PROBE_TIMEOUT)
    for node in nodes:
        if _vaapi_encodes_on(ffmpeg_bin, node, timeout=timeout):
            result = {"usable": True, "node": node, "nodes": nodes, "reason": None}
            break
    _VAAPI_DEVICE_CACHE[ffmpeg_bin] = result
    return result


def default_fallback_for_encoder(requested_encoder: str) -> tuple[str, bool]:
    """Return ``(fallback_encoder, allow_fallback)`` appropriate for *requested_encoder*."""
    if requested_encoder == "auto_hw" or requested_encoder.startswith("h264_") or requested_encoder == "libopenh264":
        return "libx264", True
    if requested_encoder.startswith("hevc_"):
        return "libx265", True
    return requested_encoder, False


def _available_encoders_for_binary(ffmpeg_bin: str) -> frozenset[str] | None:
    """Return advertised encoders for *ffmpeg_bin*, or None on transient failure (never cached)."""
    cached = _ENCODER_LIST_CACHE.get(ffmpeg_bin)
    if cached is not None:
        return cached
    use_disk = _encoder_disk_cache_allowed()
    fingerprint = _ffmpeg_binary_fingerprint(ffmpeg_bin) if use_disk else None
    if use_disk and fingerprint:
        disk_encoders = _load_capability_entry(fingerprint).get("encoders")
        if isinstance(disk_encoders, list) and disk_encoders and all(isinstance(x, str) for x in disk_encoders):
            result = frozenset(disk_encoders)
            _ENCODER_LIST_CACHE[ffmpeg_bin] = result
            return result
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
    if use_disk and fingerprint:
        _save_capability_entry(fingerprint, {"encoders": sorted(result)})
    return result


def _cache_smoke_result(
    cache_key: tuple[str, str, str],
    result: bool,
    *,
    use_disk: bool,
    fingerprint: str | None,
    smoke_key: str,
) -> None:
    _SMOKE_PROBE_CACHE[cache_key] = result
    if use_disk and fingerprint:
        _save_capability_entry(fingerprint, {"smoke": {smoke_key: result}})


def probe_encoder_available(encoder: str, *, device: str | None = None, smoke: bool = True) -> bool:
    """Return True when *encoder* passes a bounded smoke-initialization probe on *ffmpeg*."""
    if not encoder or encoder == "copy":
        return True
    try:
        ffmpeg_bin = _ffmpeg()
    except MCPVideoError:
        return False
    device_key = device or ""
    cache_key = (ffmpeg_bin, encoder, device_key)
    if smoke and cache_key in _SMOKE_PROBE_CACHE:
        return _SMOKE_PROBE_CACHE[cache_key]
    use_disk = _encoder_disk_cache_allowed()
    fingerprint = _ffmpeg_binary_fingerprint(ffmpeg_bin) if (smoke and use_disk) else None
    smoke_key = f"{encoder}|{device_key}"
    if smoke and use_disk and fingerprint:
        smoke_map = _load_capability_entry(fingerprint).get("smoke")
        if isinstance(smoke_map, dict) and isinstance(smoke_map.get(smoke_key), bool):
            cached_smoke = smoke_map[smoke_key]
            _SMOKE_PROBE_CACHE[cache_key] = cached_smoke
            return cached_smoke

    advertised = _available_encoders_for_binary(ffmpeg_bin)
    if advertised is None:
        return False
    if encoder not in advertised:
        if smoke:
            _cache_smoke_result(cache_key, False, use_disk=use_disk, fingerprint=fingerprint, smoke_key=smoke_key)
        return False
    if not smoke:
        return True

    timeout = resolve_ffmpeg_timeout(default=10)
    cmd = [ffmpeg_bin, "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=128x128:d=0.04:r=25", "-frames:v", "1"]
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
        _cache_smoke_result(cache_key, True, use_disk=use_disk, fingerprint=fingerprint, smoke_key=smoke_key)
        return True
    if classify_ffmpeg_failure(proc.stderr) == "encoder_unavailable":
        _cache_smoke_result(cache_key, False, use_disk=use_disk, fingerprint=fingerprint, smoke_key=smoke_key)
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


def _replace_or_append_flag(args: list[str], flag: str, value: str) -> list[str]:
    result = list(args)
    if flag in result:
        idx = result.index(flag)
        if idx + 1 < len(result):
            result[idx + 1] = value
            return result
    result.extend([flag, value])
    return result


def _detect_hdr_10bit_transfer(input_path: str) -> str | None:
    """Return ``'hdr_transfer'``, ``'bt2020_untagged'``, or ``None`` for non-HDR/8-bit inputs."""
    from .ffmpeg_helpers import _run_ffprobe_json

    try:
        data = _run_ffprobe_json(input_path)
    except MCPVideoError as exc:
        if exc.code in _PROCESS_OWNERSHIP_CODES:
            raise
        return None
    except Exception:
        return None
    streams = data.get("streams") if isinstance(data, dict) else None
    if not isinstance(streams, list):
        return None
    video = next((s for s in streams if isinstance(s, dict) and s.get("codec_type") == "video"), None)
    if video is None:
        return None
    pix_fmt = str(video.get("pix_fmt") or "")
    if "10le" not in pix_fmt and "12le" not in pix_fmt:
        return None
    color_transfer = str(video.get("color_transfer") or "").lower()
    color_space = str(video.get("color_space") or "").lower()
    if color_transfer in _HDR_TRANSFERS:
        return "hdr_transfer"
    if color_space in _HDR_COLOR_SPACES:
        return "bt2020_untagged"
    return None


def _is_hdr_10bit_input(input_path: str) -> bool:
    return _detect_hdr_10bit_transfer(input_path) is not None


def _hdr_sdr_tonemap_chain(kind: str = "hdr_transfer") -> str | None:
    """Return the SDR conversion for a 10-bit input, or ``None`` to leave the signal untouched.

    PQ and HLG need a real tone-map. The matrix-only ``colorspace`` chain keeps the
    HDR transfer curve, so it is only for BT.2020 input that carries no HDR transfer.
    """
    try:
        if kind == "hdr_transfer":
            if _check_filter_available("zscale") and _check_filter_available("tonemap"):
                return _ZSCALE_TONEMAP_CHAIN
            return None
        if _check_filter_available("colorspace"):
            return _COLORSPACE_SDR_CHAIN
    except MCPVideoError as exc:
        if exc.code in _PROCESS_OWNERSHIP_CODES:
            raise
    except Exception:
        return None
    return None


def resolve_hdr_10bit_conversion(
    inputs: Sequence[str],
    video_codec: str | None,
    video_filter: str | None,
    extra: Sequence[str] | None,
) -> tuple[str | None, list[str], str | None]:
    """Return ``(video_filter, extra_args, codec_override)`` for 10-bit HDR inputs targeting libx264."""
    extra_list = list(extra) if extra else []
    if video_codec != "libx264" or len(inputs) != 1:
        return video_filter, extra_list, None
    source = inputs[0]
    if not source or not os.path.isfile(source):
        return video_filter, extra_list, None
    vf_lower = (video_filter or "").lower()
    if any(token in vf_lower for token in _HDR_EXISTING_FILTERS):
        return video_filter, extra_list, None
    hdr_kind = _detect_hdr_10bit_transfer(source)
    if hdr_kind is None:
        return video_filter, extra_list, None
    if os.environ.get("KINOCUT_PRESERVE_10BIT") == "1" and probe_encoder_available("libx265", smoke=False):
        updated = _replace_or_append_flag(extra_list, "-pix_fmt", "yuv420p10le")
        if "-tag:v" not in updated:
            updated.extend(["-tag:v", "hvc1"])
        return video_filter, updated, "libx265"
    if "-filter_complex" in extra_list:
        return video_filter, extra_list, None
    chain = _hdr_sdr_tonemap_chain(hdr_kind)
    if chain is None:
        if hdr_kind == "hdr_transfer":
            _warnings.warn(
                "[HDR GUARDRAIL] This FFmpeg build has no zscale or tonemap filter, so the PQ/HLG input "
                "keeps its HDR signal and tags instead of being tone-mapped to BT.709. Install FFmpeg "
                "with libzimg, or set KINOCUT_PRESERVE_10BIT=1 to keep 10-bit HEVC.",
                stacklevel=2,
            )
        return video_filter, extra_list, None
    updated_vf = f"{video_filter},{chain}" if video_filter else chain
    for flag, value in (("-color_primaries", "bt709"), ("-color_trc", "bt709"), ("-colorspace", "bt709")):
        if flag not in extra_list:
            extra_list.extend([flag, value])
    return updated_vf, extra_list, None


def hw_encoder_candidates(video_codec: str) -> tuple[str, ...] | None:
    """Return ordered hardware encoder candidates when opt-in HW dispatch is active."""
    default_order = (
        ("h264_videotoolbox",) if sys.platform == "darwin" else ("h264_nvenc", "h264_vaapi", "h264_qsv", "h264_amf")
    )
    if video_codec == "auto_hw":
        return default_order
    if video_codec != "libx264":
        return None
    requested = os.environ.get("KINOCUT_HWACCEL", "").strip().lower()
    if requested not in _HW_ENV_ENABLED:
        return None
    return _HW_BACKENDS.get(requested, default_order)


def resolve_hw_video_selection(video_codec: str) -> EncoderSelection | None:
    """Select an available hardware H.264 encoder or fall back to libx264."""
    candidates = hw_encoder_candidates(video_codec)
    if candidates is None:
        return None
    for candidate in candidates:
        selection = resolve_encoder_with_fallback(
            candidate,
            fallback_encoder="libx264",
            allow_fallback=True,
        )
        if selection.actual_encoder == candidate:
            return EncoderSelection(requested_encoder=video_codec, actual_encoder=candidate)
    return EncoderSelection(
        requested_encoder=video_codec,
        actual_encoder="libx264",
        fallback_reason="requested_encoder_unavailable",
    )


def encoder_quality_args(encoder: str, *, crf: int | None = None, preset: str | None = None) -> list[str]:
    """Return hardware- or software-appropriate quality flags for *encoder*."""
    if encoder == "h264_videotoolbox":
        return ["-q:v", "65"]
    if encoder == "h264_nvenc":
        return ["-cq", str(crf if crf is not None else DEFAULT_CRF)]
    if encoder in _HW_QP_ENCODERS:
        return ["-qp", str(crf if crf is not None else DEFAULT_CRF)]
    return _quality_args(crf=crf, preset=preset)
