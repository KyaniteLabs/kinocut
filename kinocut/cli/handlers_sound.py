"""CLI handlers for the thin kinocut_sound S12 public join."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..json_artifacts import load_json_artifact, parse_json_artifact
from ..limits import MAX_CLI_JSON_ARTIFACT_BYTES
from ..validation_errors import reason
from .runner import CommandRunner, _out


def _invoke(name: str, **kwargs: Any) -> dict[str, Any]:
    from kinocut.sound_joins.loudness import invoke_sound_operation

    return invoke_sound_operation(name, **kwargs)


def _load_plan_json(raw: str | None) -> dict[str, Any] | None:
    if raw is None:
        return None
    text = raw.strip()
    if not text:
        from kinocut.errors import MCPVideoError

        raise MCPVideoError(
            "plan-json must not be empty or whitespace; omit --plan-json to use the sample plan",
            error_type="validation_error",
            code="invalid_parameter",
        )
    if text.startswith("{"):
        return parse_json_artifact(raw, max_bytes=MAX_CLI_JSON_ARTIFACT_BYTES)
    return load_json_artifact(text, max_bytes=MAX_CLI_JSON_ARTIFACT_BYTES)


def _load_request(raw: str | None) -> Any:
    from kinocut_sound.public.mix_files import load_request_file

    return raw if raw is None or raw.lstrip().startswith("{") else load_request_file(raw)


def _run_sound(use_json: bool, call: Callable[[], dict[str, Any]], *, preserve_details: bool = False) -> None:
    from kinocut_sound._errors import SoundContractError
    from kinocut.errors import MCPVideoError

    try:
        result = call()
    except SoundContractError as exc:
        if preserve_details:
            raise MCPVideoError(
                str(exc),
                error_type=exc.error_type,
                code=exc.code,
                suggested_action=exc.suggested_action,
                details=exc.details,
            ) from exc
        raise MCPVideoError(reason(exc), error_type=exc.error_type, code=exc.code) from exc
    _out(result, use_json)


def _optional_request_call(operation: str, a: Any) -> dict[str, Any]:
    if a.request_json is None and a.project_root is None:
        return _invoke(operation)
    return _invoke(operation, request=_load_request(a.request_json), project_root=a.project_root)


def _voice_call(a: Any) -> dict[str, Any]:
    if a.request_json is None and a.project_root is None:
        return _invoke("sound-voice-batch", plan=_load_plan_json(a.plan_json))
    if a.plan_json is not None:
        from kinocut.errors import MCPVideoError

        raise MCPVideoError("caption request and synthetic plan modes conflict", error_type="validation_error")
    return _invoke("sound-voice-batch", request=_load_request(a.request_json), project_root=a.project_root)


def handle_sound_commands(args: Any, *, use_json: bool) -> bool:
    runner = CommandRunner(args, use_json)
    runner.register("sound-capabilities", lambda _a, j: _out(_invoke("sound-capabilities"), j))
    runner.register(
        "sound-plan-validate",
        lambda a, j: _run_sound(
            j,
            lambda: _invoke("sound-plan-validate", plan=_load_plan_json(getattr(a, "plan_json", None))),
            preserve_details=True,
        ),
    )
    runner.register("sound-voice-batch", lambda a, j: _run_sound(j, lambda: _voice_call(a)))
    runner.register(
        "sound-mix-render", lambda a, j: _run_sound(j, lambda: _optional_request_call("sound-mix-render", a))
    )
    runner.register(
        "sound-master-render",
        lambda a, j: _run_sound(
            j,
            lambda: _invoke("sound-master-render", request=_load_request(a.request_json), project_root=a.project_root),
        ),
    )
    runner.register(
        "sound-qa-loudness", lambda a, j: _run_sound(j, lambda: _optional_request_call("sound-qa-loudness", a))
    )
    runner.register(
        "sound-qa-asr",
        lambda a, j: _run_sound(
            j, lambda: _invoke("sound-qa-asr", request=_load_request(a.request_json), project_root=a.project_root)
        ),
    )
    return runner.dispatch()
