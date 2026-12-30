"""MCP adapters for the thin kinocut_sound S12 public join."""

from __future__ import annotations

from typing import Any

from .validation_errors import exception_kind, reason
from .server_app import _result, _safe_tool, mcp


def _invoke(name: str, **kwargs: Any) -> dict[str, Any]:
    from kinocut_sound.public import invoke_sound_operation

    return invoke_sound_operation(name, **kwargs)


@mcp.tool()
@_safe_tool
def sound_capabilities() -> dict[str, Any]:
    """Discover the bounded public sound operation set (local-first, JSON-safe)."""
    return _result(_invoke("sound-capabilities"))


@mcp.tool()
@_safe_tool
def sound_plan_validate(plan: dict[str, Any] | None = None) -> dict[str, Any]:
    """Validate a SoundPlan payload (or a built-in minimal plan when omitted)."""
    from kinocut_sound._errors import SoundContractError
    from .errors import MCPVideoError

    try:
        return _result(_invoke("sound-plan-validate", plan=plan))
    except SoundContractError as exc:
        raise MCPVideoError(
            str(exc),
            error_type=exc.error_type,
            code=exc.code,
            suggested_action=exc.suggested_action,
            details=exc.details,
        ) from exc


@mcp.tool()
@_safe_tool
async def sound_voice_batch(
    plan: dict[str, Any] | None = None,
    request: dict[str, Any] | None = None,
    project_root: str | None = None,
) -> dict[str, Any]:
    """Retain local caption speech from a request, or run the synthetic plan demo."""
    from kinocut_sound._errors import SoundContractError
    from kinocut_sound.public.dub_job import render_dub_request_async
    from .errors import MCPVideoError
    from .validation import require_path_text

    if request is None and project_root is None:
        if plan is not None and not isinstance(plan, dict):
            raise MCPVideoError(
                "plan must be a mapping when provided",
                error_type="validation_error",
                code="invalid_parameter",
            )
        try:
            return _result(_invoke("sound-voice-batch", plan=plan))
        except SoundContractError as exc:
            raise MCPVideoError(reason(exc), error_type=exc.error_type, code=exc.code) from exc
        except (TypeError, ValueError) as exc:
            raise MCPVideoError(
                f"invalid sound_voice_batch plan ({exception_kind(exc)})",
                error_type="validation_error",
                code="invalid_parameter",
            ) from exc
    if (request is None) != (project_root is None):
        raise MCPVideoError(
            "request and project_root must both be provided together",
            error_type="validation_error",
            code="invalid_parameter",
        )
    if plan is not None:
        raise MCPVideoError("caption request and synthetic plan modes conflict", error_type="validation_error")
    if not isinstance(request, dict):
        raise MCPVideoError(
            "request must be a JSON object",
            error_type="validation_error",
            code="invalid_parameter",
        )
    validated_root = require_path_text(project_root, "project_root")
    try:
        return _result(await render_dub_request_async(request, validated_root))
    except SoundContractError as exc:
        raise MCPVideoError(reason(exc), error_type=exc.error_type, code=exc.code) from exc


@mcp.tool()
@_safe_tool
async def sound_mix_render(request: dict[str, Any] | None = None, project_root: str | None = None) -> dict[str, Any]:
    """Assemble supplied WAVs into a new ZIP; omit both arguments for a labelled demo."""
    from kinocut_sound._errors import SoundContractError
    from kinocut_sound.public.mix_job import render_mix_request_async
    from .errors import MCPVideoError

    try:
        if request is None and project_root is None:
            return _result(_invoke("sound-mix-render"))
        return _result(await render_mix_request_async(request, project_root))
    except SoundContractError as exc:
        raise MCPVideoError(reason(exc), error_type=exc.error_type, code=exc.code) from exc


@mcp.tool()
@_safe_tool
async def sound_master_render(request: dict[str, Any], project_root: str) -> dict[str, Any]:
    """Retain a two-pass master only after measuring final audio against its policy."""
    from kinocut_sound._errors import SoundContractError
    from kinocut_sound.public.master_job import render_master_request_async
    from .errors import MCPVideoError

    try:
        return _result(await render_master_request_async(request, project_root))
    except SoundContractError as exc:
        raise MCPVideoError(reason(exc), error_type=exc.error_type, code=exc.code) from exc


@mcp.tool()
@_safe_tool
async def sound_qa_loudness(request: dict[str, Any] | None = None, project_root: str | None = None) -> dict[str, Any]:
    """Measure hashed local audio against its policy; omit inputs for a labelled demo."""
    from kinocut_sound._errors import SoundContractError
    from kinocut.sound_joins.loudness import inspect_loudness_async
    from .errors import MCPVideoError

    try:
        return _result(await inspect_loudness_async(request=request, project_root=project_root))
    except SoundContractError as exc:
        raise MCPVideoError(reason(exc), error_type=exc.error_type, code=exc.code) from exc


@mcp.tool()
@_safe_tool
async def sound_qa_asr(request: dict[str, Any] | str, project_root: str) -> dict[str, Any]:
    """Recognize supplied local audio and compare it with a reference script."""
    from kinocut_sound._errors import SoundContractError
    from kinocut_sound.public.asr_job import recognize_async
    from kinocut_sound.public.asr_request import real_mode
    from .errors import MCPVideoError

    try:
        real_mode(dict(request=request, project_root=project_root))
        return _result(await recognize_async(request, project_root))
    except SoundContractError as exc:
        raise MCPVideoError(reason(exc), error_type=exc.error_type, code=exc.code) from exc
