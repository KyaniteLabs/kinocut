"""Workload-specific preflight diagnostics for Kinocut."""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .doctor_offline import check_offline_readiness
from .host_probes import HostProbes, without_machine_paths
from .offline import is_offline_mode
from .validation_errors import rejected_value

VALID_DOCTOR_WORKLOADS: tuple[str, ...] = (
    "repurpose",
    "subtitles",
    "offline-transcription",
    "hardware-export",
    "plan",
)

_CANDIDATE_SOFTWARE_ENCODERS: tuple[str, ...] = ("libx264", "libx265", "libvpx-vp9")
_CANDIDATE_HARDWARE_ENCODERS: tuple[str, ...] = (
    "h264_nvenc",
    "hevc_nvenc",
    "h264_videotoolbox",
    "hevc_videotoolbox",
    "h264_vaapi",
    "hevc_vaapi",
    "h264_qsv",
    "hevc_qsv",
    "h264_amf",
)

_SAFE_ENCODER_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")

_WORKLOAD_CAPABILITIES: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "repurpose": (
        ("ffmpeg", "ffprobe", "subtitles_filter", "loudnorm_filter", "workspace"),
        ("openai-whisper", "opencv", "hardware_encoder"),
    ),
    "subtitles": (
        ("ffmpeg", "ffprobe", "subtitles_filter", "workspace"),
        ("openai-whisper",),
    ),
    "offline-transcription": (
        ("ffmpeg", "ffprobe", "openai-whisper", "cached_whisper_model"),
        ("torch", "torchaudio"),
    ),
    "hardware-export": (
        ("ffmpeg", "ffprobe", "video_encoder"),
        ("hardware_encoder",),
    ),
}


@dataclass(frozen=True)
class _WorkloadContext:
    probes: HostProbes
    ffmpeg_check: dict[str, Any]
    ffprobe_check: dict[str, Any]
    workspace_check: dict[str, Any]
    filters: frozenset[str]
    encoders: dict[str, list[str]]
    requested_encoder: str | None
    offline: dict[str, Any]
    pkg_defs: dict[str, tuple[Any, ...]]


def _validate_requested_encoder_name(encoder: Any) -> str:
    from .errors import MCPVideoError

    if not isinstance(encoder, str) or not _SAFE_ENCODER_NAME_RE.fullmatch(encoder):
        raise MCPVideoError(
            "Requested encoder name is invalid",
            error_type="validation_error",
            code="invalid_parameter",
        )
    return encoder


def _smoke_probe_encoder(ffmpeg_path: str, encoder: str) -> bool:
    """Verify *encoder* initializes cleanly on a tiny synthetic frame without network."""
    from .bounded_process import run_bounded

    if not isinstance(encoder, str) or not _SAFE_ENCODER_NAME_RE.fullmatch(encoder):
        return False

    try:
        proc = run_bounded(
            [
                ffmpeg_path,
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=black:s=64x64:d=0.1",
                "-frames:v",
                "1",
                "-c:v",
                encoder,
                "-f",
                "null",
                os.devnull,
            ],
            timeout=5,
        )
    except Exception:
        return False
    return proc.returncode == 0


def _probe_workload_encoders(
    ffmpeg_path: str | None,
    *,
    advertised_encoders: set[str] | frozenset[str] | None = None,
    encoder_probe_fn: Callable[[str], bool] | None = None,
) -> dict[str, list[str]]:
    if not ffmpeg_path:
        return {"usable": [], "hardware_usable": [], "unavailable": list(_CANDIDATE_SOFTWARE_ENCODERS)}
    if advertised_encoders is None:
        from .encoder_contract import _available_encoders_for_binary

        try:
            advertised = _available_encoders_for_binary(ffmpeg_path) or frozenset()
        except Exception:
            advertised = frozenset()
    else:
        advertised = frozenset(advertised_encoders)
    probe_fn = encoder_probe_fn or (lambda enc: _smoke_probe_encoder(ffmpeg_path, enc))
    usable: list[str] = []
    hardware_usable: list[str] = []
    unavailable: list[str] = []
    for encoder in (*_CANDIDATE_SOFTWARE_ENCODERS, *_CANDIDATE_HARDWARE_ENCODERS):
        if encoder not in advertised:
            continue
        if probe_fn(encoder):
            usable.append(encoder)
            if encoder in _CANDIDATE_HARDWARE_ENCODERS:
                hardware_usable.append(encoder)
        else:
            unavailable.append(encoder)
    return {
        "usable": usable,
        "hardware_usable": hardware_usable,
        "unavailable": unavailable,
    }


def _requirements_from_plan(plan_path: str) -> tuple[tuple[str, ...], tuple[str, ...], str | None]:
    """Derive required & optional capability keys from a saved JSON plan."""
    import json

    from .errors import MCPVideoError
    from .ffmpeg_helpers import _validate_input_path
    from .json_artifacts import load_json_artifact
    from .limits import MAX_CLI_JSON_ARTIFACT_BYTES

    validated = _validate_input_path(plan_path)
    payload = load_json_artifact(validated, max_bytes=MAX_CLI_JSON_ARTIFACT_BYTES, error_code="invalid_plan")
    if not isinstance(payload, dict):
        raise MCPVideoError("Plan file must contain a JSON object", error_type="validation_error", code="invalid_plan")
    blob = json.dumps(payload, sort_keys=True).lower()
    required: list[str] = ["ffmpeg", "ffprobe", "workspace", "video_encoder"]
    optional: list[str] = ["hardware_encoder"]
    if any(tok in blob for tok in ("subtitle", "caption", "burn_captions", "repurpose")):
        required.append("subtitles_filter")
    if any(tok in blob for tok in ("repurpose", "normalize", "loudnorm")):
        required.append("loudnorm_filter")
    if any(tok in blob for tok in ("transcribe", "whisper")):
        required.append("openai-whisper")
        optional.append("cached_whisper_model")
    else:
        optional.append("openai-whisper")
    requested_encoder = payload.get("encoder") or payload.get("video_codec")
    validated_encoder: str | None = None
    if requested_encoder is not None and requested_encoder != "":
        validated_encoder = _validate_requested_encoder_name(requested_encoder)
    return (
        tuple(dict.fromkeys(required)),
        tuple(dict.fromkeys(optional)),
        validated_encoder,
    )


def _resolve_workload_requirements(
    workload: str,
    plan_path: str | None,
) -> tuple[tuple[str, ...], tuple[str, ...], str | None]:
    from .errors import MCPVideoError

    if workload not in VALID_DOCTOR_WORKLOADS:
        raise MCPVideoError(
            f"Unknown doctor workload ({rejected_value(workload)}). "
            f"Expected one of: {', '.join(VALID_DOCTOR_WORKLOADS)}",
            error_type="validation_error",
            code="invalid_parameter",
        )
    if workload == "plan":
        if not plan_path:
            raise MCPVideoError(
                "Workload 'plan' requires plan_path / --plan <path>",
                error_type="validation_error",
                code="invalid_parameter",
            )
        return _requirements_from_plan(plan_path)
    req_keys, opt_keys = _WORKLOAD_CAPABILITIES[workload]
    return req_keys, opt_keys, None


def _collect_workload_encoders(
    ffmpeg_path: str | None,
    req_keys: tuple[str, ...],
    opt_keys: tuple[str, ...],
    requested_encoder: str | None,
    *,
    advertised_encoders: set[str] | frozenset[str] | None,
    encoder_probe_fn: Callable[[str], bool] | None,
) -> dict[str, list[str]]:
    need_encoders = bool({"video_encoder", "hardware_encoder"} & (set(req_keys) | set(opt_keys))) or bool(
        requested_encoder
    )
    encoders = (
        _probe_workload_encoders(
            ffmpeg_path,
            advertised_encoders=advertised_encoders,
            encoder_probe_fn=encoder_probe_fn,
        )
        if need_encoders
        else {"usable": [], "hardware_usable": [], "unavailable": []}
    )
    if requested_encoder and requested_encoder not in encoders["usable"]:
        extra_ok = (
            encoder_probe_fn(requested_encoder)
            if encoder_probe_fn
            else (bool(ffmpeg_path) and _smoke_probe_encoder(ffmpeg_path, requested_encoder))
        )
        if extra_ok:
            encoders["usable"].append(requested_encoder)
            if requested_encoder in _CANDIDATE_HARDWARE_ENCODERS:
                encoders["hardware_usable"].append(requested_encoder)
        elif requested_encoder not in encoders["unavailable"]:
            encoders["unavailable"].append(requested_encoder)
    return encoders


def _evaluate_package_capability(dist_name: str, *, required: bool, ctx: _WorkloadContext) -> dict[str, Any]:
    from . import doctor as _doctor

    res = _doctor._check_package(*ctx.pkg_defs[dist_name], probes=ctx.probes)
    return {
        "name": dist_name,
        "required": required,
        "ok": res["ok"],
        "detail": f"version {res['version']}" if res["ok"] else "not installed",
        "install_hint": res["install_hint"],
    }


def _evaluate_filter_capability(
    key: str,
    *,
    required: bool,
    ffmpeg_ok: bool,
    filters: frozenset[str],
) -> dict[str, Any]:
    if key == "subtitles_filter":
        ok = bool(ffmpeg_ok and ({"subtitles", "ass"} & filters))
        return {
            "name": "subtitles_filter",
            "required": required,
            "ok": ok,
            "detail": "libass subtitles/ass filter available" if ok else "FFmpeg subtitles/ass filter unavailable",
            "install_hint": None if ok else "Install FFmpeg built with --enable-libass.",
        }
    ok = bool(ffmpeg_ok and "loudnorm" in filters)
    return {
        "name": "loudnorm_filter",
        "required": required,
        "ok": ok,
        "detail": "loudnorm filter available" if ok else "FFmpeg loudnorm filter unavailable",
        "install_hint": None if ok else "Upgrade FFmpeg to a build with loudnorm.",
    }


def _evaluate_encoder_capability(
    key: str,
    *,
    required: bool,
    encoders: dict[str, list[str]],
    requested_encoder: str | None,
) -> dict[str, Any]:
    if key == "video_encoder":
        ok = bool(encoders["usable"]) if not requested_encoder else requested_encoder in encoders["usable"]
        return {
            "name": "video_encoder",
            "required": required,
            "ok": ok,
            "detail": f"usable: {', '.join(encoders['usable'])}" if ok else "no usable video encoder verified",
            "install_hint": None if ok else "Install FFmpeg with libx264 or a working hardware encoder.",
        }
    ok = bool(encoders["hardware_usable"])
    return {
        "name": "hardware_encoder",
        "required": required,
        "ok": ok,
        "detail": f"usable: {', '.join(encoders['hardware_usable'])}" if ok else "no hardware encoder verified",
        "install_hint": None
        if ok
        else "Software encoding remains available; configure NVENC/VideoToolbox/VAAPI for hardware export.",
    }


def _evaluate_capability(key: str, *, required: bool, ctx: _WorkloadContext) -> dict[str, Any]:
    from .errors import MCPVideoError

    if key in {"ffmpeg", "ffprobe"}:
        check = ctx.ffmpeg_check if key == "ffmpeg" else ctx.ffprobe_check
        return {
            "name": key,
            "required": required,
            "ok": check["ok"],
            "detail": check.get("version") or "missing or unsupported",
            "install_hint": check.get("install_hint"),
        }
    if key == "workspace":
        return {
            "name": "workspace",
            "required": required,
            "ok": ctx.workspace_check["ok"],
            "detail": "readable and writable" if ctx.workspace_check["ok"] else "workspace not writable",
            "install_hint": ctx.workspace_check.get("install_hint"),
        }
    if key in {"subtitles_filter", "loudnorm_filter"}:
        return _evaluate_filter_capability(
            key, required=required, ffmpeg_ok=ctx.ffmpeg_check["ok"], filters=ctx.filters
        )
    pkg_key_map = {"openai-whisper": "openai-whisper", "opencv": "opencv-contrib-python"}
    if key in pkg_key_map or key in {"torch", "torchaudio"}:
        return _evaluate_package_capability(pkg_key_map.get(key, key), required=required, ctx=ctx)
    if key == "cached_whisper_model":
        ok = bool(ctx.offline["transcription_whisper"]["ready"])
        return {
            "name": "cached_whisper_model",
            "required": required,
            "ok": ok,
            "detail": "cached local Whisper base model verified" if ok else "local Whisper base weights missing",
            "install_hint": None if ok else "Cache Whisper base weights locally before offline transcription.",
        }
    if key in {"video_encoder", "hardware_encoder"}:
        return _evaluate_encoder_capability(
            key, required=required, encoders=ctx.encoders, requested_encoder=ctx.requested_encoder
        )
    raise MCPVideoError(
        f"Unsupported capability key ({rejected_value(key)})",
        error_type="internal_error",
        code="internal_error",
    )


def run_workload_diagnostics(
    workload: str,
    *,
    plan_path: str | None = None,
    probes: HostProbes | None = None,
    include_paths: bool = True,
    encoder_probe_fn: Callable[[str], bool] | None = None,
    advertised_encoders: set[str] | frozenset[str] | None = None,
    filter_probe_fn: Callable[[], set[str] | frozenset[str]] | None = None,
) -> dict[str, Any]:
    """Return a workload-specific preflight verdict separating required, optional, and verified encoders."""
    from . import doctor as _doctor

    req_keys, opt_keys, requested_encoder = _resolve_workload_requirements(workload, plan_path)
    probes = probes or HostProbes()
    ffmpeg_check = _doctor._check_command(_doctor.COMMAND_CHECKS[0], probes)
    ffprobe_check = _doctor._check_command(_doctor.COMMAND_CHECKS[1], probes)
    workspace_check = _doctor._check_workspace(probes)
    ffmpeg_path = ffmpeg_check.get("path") if ffmpeg_check["ok"] else None
    filters = (
        frozenset(filter_probe_fn())
        if filter_probe_fn is not None
        else (probes.filters(ffmpeg_path) if ffmpeg_path else frozenset())
    )
    encoders = _collect_workload_encoders(
        ffmpeg_path,
        req_keys,
        opt_keys,
        requested_encoder,
        advertised_encoders=advertised_encoders,
        encoder_probe_fn=encoder_probe_fn,
    )
    ctx = _WorkloadContext(
        probes=probes,
        ffmpeg_check=ffmpeg_check,
        ffprobe_check=ffprobe_check,
        workspace_check=workspace_check,
        filters=filters,
        encoders=encoders,
        requested_encoder=requested_encoder,
        offline=check_offline_readiness(probes, include_paths=include_paths)["details"]["features"],
        pkg_defs={defn[0]: defn for defn in _doctor.PACKAGE_CHECKS},
    )
    required_checks = [_evaluate_capability(k, required=True, ctx=ctx) for k in req_keys]
    optional_checks = [_evaluate_capability(k, required=False, ctx=ctx) for k in opt_keys]
    missing_required = [item["name"] for item in required_checks if not item["ok"]]
    missing_optional = [item["name"] for item in optional_checks if not item["ok"]]
    ready = not missing_required
    report: dict[str, Any] = {
        "success": True,
        "workload": workload,
        "ready": ready,
        "offline_mode": is_offline_mode(probes.environ),
        "required": required_checks,
        "optional_enhancements": optional_checks,
        "encoders": encoders,
        "missing_required": missing_required,
        "missing_optional": missing_optional,
        "summary": {
            "ready": ready,
            "required_ok": ready,
            "missing_required": missing_required,
            "missing_optional": missing_optional,
            "usable_encoder_count": len(encoders["usable"]),
            "hardware_encoder_count": len(encoders["hardware_usable"]),
        },
    }
    return report if include_paths else without_machine_paths(report)
