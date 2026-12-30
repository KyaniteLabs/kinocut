"""Keep MCP input schemas and SDK argument validation in agreement."""

from __future__ import annotations

import asyncio
import functools
import inspect
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, get_args

import anyio

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, TextContent
from pydantic import create_model, model_validator
from pydantic.json_schema import GenerateJsonSchema
from pydantic_core import PydanticCustomError

from .errors import MCPVideoError
from .request_log import log_invocation
from .server_elicitation import client_supports_elicitation, request_approval
from .tool_docstrings import fold_args
from .tool_families import DESCRIBE_TOOL_NAME, FAMILY_OF_OPERATION

_FAMILY_TOOL_NAMES = frozenset(FAMILY_OF_OPERATION.values())


def _numeric_boolean_validator(model: Any) -> Any:
    numeric_fields = set()
    for name, field in model.model_fields.items():
        members = get_args(field.annotation) or (field.annotation,)
        if any(member in (int, float) for member in members) and all(
            member in (int, float, type(None)) for member in members
        ):
            numeric_fields.add(name)
            if field.alias:
                numeric_fields.add(field.alias)
    if not numeric_fields:
        return None

    def reject_numeric_booleans(cls: Any, data: Any) -> Any:
        if isinstance(data, dict) and any(isinstance(data.get(name), bool) for name in numeric_fields):
            raise PydanticCustomError("numeric_boolean", "Boolean values are not numeric parameters")
        return data

    return model_validator(mode="before")(classmethod(reject_numeric_booleans))  # type: ignore[arg-type]


_BOOLEAN_POLICY_TOOLS: dict[str, tuple[str, ...]] = {
    "video_mix_audio": ("keep_source",),
    "video_repurpose": ("include_release_checkpoint", "start_job"),
}


_HINT_NAME_LIMIT = 12

# Spellings agents reach for instead of the compact surface's two dispatch
# arguments. Renamed only when the tool declares the canonical name, does not
# declare the alias itself, and the call did not also pass the canonical name.
_ARGUMENT_ALIASES: dict[str, tuple[str, ...]] = {
    "operation": ("name", "op", "operation_name"),
    "params": ("args", "arguments", "parameters"),
}


def forgive_argument_aliases(
    tool: Any,
    arguments: dict[str, Any],
    aliases_by_name: dict[str, tuple[str, ...]] | None = None,
) -> dict[str, Any]:
    """Rename a known alias (``name`` for ``operation``) to the declared argument."""

    declared = (getattr(tool, "parameters", None) or {}).get("properties") or {}
    renamed = dict(arguments)
    for canonical, aliases in (_ARGUMENT_ALIASES if aliases_by_name is None else aliases_by_name).items():
        if canonical not in declared or canonical in renamed:
            continue
        present = [alias for alias in aliases if alias in renamed and alias not in declared]
        if len(present) == 1:
            renamed[canonical] = renamed.pop(present[0])
    return renamed


def _fold_family_arguments(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Accept a flat payload for a known member, then validate it as normal params."""
    operation = arguments.get("operation")
    if not isinstance(operation, str) or FAMILY_OF_OPERATION.get(operation) != name or "params" in arguments:
        return arguments
    envelope = {"operation", "overwrite"}
    if any(alias in arguments for alias in _ARGUMENT_ALIASES["params"]):
        return arguments
    params = {key: value for key, value in arguments.items() if key not in envelope}
    if not params:
        return arguments
    return {**{key: arguments[key] for key in envelope if key in arguments}, "params": params}


def call_shape(tool_name: str, tool: Any, *, operation: str | None = None) -> str:
    """One line showing a correct call, built from the schema's required names only."""

    schema = getattr(tool, "parameters", None) or {}
    accepted = (schema.get("properties") or {}).keys()
    required = [name for name in schema.get("required") or () if name in accepted]
    args = ", ".join(f"{name}=..." for name in required)
    if operation is None:
        return f" Call: {tool_name}({args})."
    return f' Call: {tool_name}(operation="{operation}", params={{{args}}}).'


def parameter_names_hint(tool: Any) -> str:
    """Name the tool's required and accepted parameters, from its own schema.

    Only schema-declared names appear, never the caller's keys or values, so
    the hint cannot reflect injected input back to the agent.
    """

    schema = getattr(tool, "parameters", None) or {}
    accepted = list((schema.get("properties") or {}).keys())
    if not accepted:
        return ""
    required = [name for name in schema.get("required") or () if name in accepted]
    shown = accepted[:_HINT_NAME_LIMIT]
    more = len(accepted) - len(shown)
    accepted_text = ", ".join(shown) + (f" and {more} more" if more else "")
    required_text = f"Required: {', '.join(required)}. " if required else ""
    return f" {required_text}Accepted: {accepted_text}."


def validate_tool_arguments(name: str, tool: Any, arguments: dict[str, Any]) -> None:
    """Run the wire-path argument checks for ``tool`` before it executes.

    Shared by ``call_tool`` (the direct wire path) and the compact family
    dispatchers so both reject the same arguments with the same payload:
    explicit-boolean policy fields, pre-parsed mix sounds, and the contract
    argument model (undeclared top-level arguments, numeric booleans). Raises
    ``MCPVideoError`` with the generic wire message on any rejection.
    """

    try:
        for field in _BOOLEAN_POLICY_TOOLS.get(name, ()):
            if field in arguments and type(arguments[field]) is not bool:
                raise MCPVideoError("Policy parameters require explicit booleans", code="invalid_parameter")
        if name == "video_mix_audio" and "sounds" in arguments:
            from .audio_mix_inputs import parse_mix_sounds

            parse_mix_sounds(arguments["sounds"])
        tool.fn_metadata.arg_model.model_validate(tool.fn_metadata.pre_parse_json(arguments))
    except (ValueError, RecursionError, MCPVideoError):
        raise MCPVideoError(
            "Invalid MCP tool parameters. Use tools/list to inspect the accepted parameters."
            + parameter_names_hint(tool)
            + call_shape(name, tool),
            error_type="validation_error",
            code="invalid_parameter",
        ) from None


class _UntitledSchema(GenerateJsonSchema):
    """Omit the titles pydantic derives from field names ("input_path" -> "Input Path").

    They restate the property key, carry no validation meaning, and were
    about a sixth of every advertised inputSchema. Titles a field declares
    explicitly are kept.
    """

    def field_title_should_be_set(self, schema: Any) -> bool:
        return False


def _compact_tool_metadata(tool: Any) -> None:
    """Drop advertised metadata that only repeats something else in the listing."""
    tool.parameters.pop("title", None)  # "<name>Arguments" repeats the tool name
    output_schema = tool.fn_metadata.output_schema
    if output_schema is not None:
        output_schema.pop("title", None)  # "<name>DictOutput" likewise
    annotations = tool.annotations
    if annotations is not None and annotations.title is not None and annotations.title == tool.title:
        tool.annotations = annotations.model_copy(update={"title": None})


def _failed_payload(structured: Any) -> bool:
    if not isinstance(structured, dict):
        return False
    # The SDK's server wraps non-object returns as {"result": ...}; look through it.
    if set(structured) == {"result"} and isinstance(structured["result"], dict):
        structured = structured["result"]
    return structured.get("success") is False


def _flag_failure(result: Any) -> Any:
    """Mark a tool's own ``success: false`` result as an MCP error.

    Tools turn exceptions into ``{"success": false, "error": ...}``. Without
    ``isError`` the host treats that as a successful call and shows a check
    mark for a render that failed.
    """
    structured = getattr(result, "structured_content", None)
    if not _failed_payload(structured) or result.is_error:
        return result
    return result.model_copy(update={"is_error": True})


def _log_request_pair(name: str, arguments: dict[str, Any]) -> None:
    """Feed the opt-in routing corpus for real operation invocations.

    Family dispatch arrives as ``name=<family>`` with ``arguments`` holding
    ``operation`` and ``params``; direct calls arrive as ``name=<operation>``.
    Discovery and core infrastructure tools (``list_operations``,
    ``describe_operation``, ``search_tools``) are not operations and are not
    logged.  ``log_invocation`` is best effort and never raises; when the log
    is disabled (the default) this returns after the membership checks.
    """
    if name in _FAMILY_TOOL_NAMES:
        operation = arguments.get("operation")
        if not isinstance(operation, str) or FAMILY_OF_OPERATION.get(operation) != name:
            return
    elif name in FAMILY_OF_OPERATION:
        operation = name
    else:
        return
    log_invocation(operation, arguments)


def _offload_sync_tool(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Run synchronous MCP tool handlers on a worker thread so the server's event loop stays responsive."""

    @functools.wraps(fn, assigned=(*functools.WRAPPER_ASSIGNMENTS, "__annotations__"))
    async def _async_offload(*args: Any, **kwargs: Any) -> Any:
        from .server_app import _MCP_LOOP

        token = _MCP_LOOP.set(asyncio.get_running_loop())
        try:
            return await anyio.to_thread.run_sync(functools.partial(fn, *args, **kwargs))
        finally:
            _MCP_LOOP.reset(token)

    return _async_offload


class _ContractMCPServer(MCPServer):
    """Reject undeclared top-level arguments before a handler executes."""

    def add_tool(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        # Raw SDK registrations bypass the policy already established by @_safe_tool.
        if not getattr(fn, "_kinocut_output_policy", False) and not getattr(fn, "_kinocut_read_only", False):
            from .output_policy import with_output_policy

            fn = with_output_policy(fn)
        if not inspect.iscoroutinefunction(fn):
            fn = _offload_sync_tool(fn)
        super().add_tool(fn, *args, **kwargs)
        name = kwargs.get("name") or (args[0] if args else None) or fn.__name__
        tool = self._tool_manager.get_tool(name)
        if tool is None:
            raise MCPVideoError("MCP tool registration failed", code="tool_registration_failed")
        annotations = tool.annotations
        if annotations is not None and annotations.read_only_hint and "overwrite" in tool.parameters["properties"]:
            raise MCPVideoError("A readOnlyHint tool must not offer overwrite consent", code="tool_registration_failed")
        model = tool.fn_metadata.arg_model
        model.model_config = {**model.model_config, "extra": "forbid"}
        validator = _numeric_boolean_validator(model)
        if validator is None:
            model.model_rebuild(force=True)
        else:
            model = create_model(
                model.__name__,
                __base__=model,
                __validators__={"_reject_numeric_booleans": validator},
            )
        tool.fn_metadata.arg_model = model
        tool.parameters = model.model_json_schema(by_alias=True, schema_generator=_UntitledSchema)
        if name in _FAMILY_TOOL_NAMES:
            tool.parameters["additionalProperties"] = True
        tool.description = fold_args(tool.description, tool.parameters) or ""
        _compact_tool_metadata(tool)

    async def _maybe_elicit_overwrite(
        self,
        name: str,
        tool: Any,
        arguments: dict[str, Any],
        context: Context[Any, Any] | None,
        result: Any,
    ) -> tuple[Any, dict[str, Any]]:
        props = (getattr(tool, "parameters", None) or {}).get("properties") or {}
        if "overwrite" not in props or not client_supports_elicitation(context):
            return result, arguments
        params = (
            arguments.get("params")
            if name in _FAMILY_TOOL_NAMES and isinstance(arguments.get("params"), dict)
            else None
        )
        if arguments.get("overwrite") is True or (params is not None and params.get("overwrite") is True):
            return result, arguments
        payload = result.structured_content if isinstance(result, CallToolResult) else result
        error = payload.get("error") if isinstance(payload, dict) else None
        if not isinstance(error, dict) or error.get("code") != "output_exists":
            return result, arguments
        if await request_approval(context, "Target output file already exists. Overwrite it?") != "accepted":
            return result, arguments
        retry_args = {**arguments, "overwrite": True}
        if params is not None and "overwrite" in params:
            retry_args["params"] = {**params, "overwrite": True}
        return _flag_failure(await super().call_tool(name, retry_args, context)), retry_args

    @staticmethod
    def _with_result_field(result: Any, key: str, value: Any) -> Any:
        if isinstance(result, CallToolResult) and isinstance(result.structured_content, dict):
            updated = {**result.structured_content, key: value}
            return CallToolResult(
                is_error=result.is_error,
                content=[TextContent(type="text", text=json.dumps(updated))],
                structured_content=updated,
            )
        if isinstance(result, dict):
            return {**result, key: value}
        return result

    async def _maybe_elicit_direct_apply(
        self,
        name: str,
        arguments: dict[str, Any],
        context: Context[Any, Any] | None,
        result: Any,
    ) -> tuple[Any, dict[str, Any]]:
        is_family = (
            name == FAMILY_OF_OPERATION.get("video_direct_apply") and arguments.get("operation") == "video_direct_apply"
        )
        if (name != "video_direct_apply" and not is_family) or not client_supports_elicitation(context):
            return result, arguments
        inner_params = arguments.get("params") if is_family and isinstance(arguments.get("params"), dict) else None
        confirmed = (
            inner_params.get("confirm") is True
            if is_family and inner_params is not None
            else arguments.get("confirm") is True
        )
        if confirmed:
            return result, arguments
        payload = result.structured_content if isinstance(result, CallToolResult) else result
        if not isinstance(payload, dict) or payload.get("success") is not True or payload.get("dry_run") is not True:
            return result, arguments
        target_name = Path(str(payload.get("output_path") or "")).name or "output"
        step_count = payload.get("step_count", 0)
        decision = await request_approval(
            context, f"Apply reviewed Kinocut plan ({step_count} step(s)) and render {target_name}?"
        )
        if decision == "accepted":
            retry_args = (
                {**arguments, "params": {**(inner_params or {}), "confirm": True}}
                if is_family
                else {**arguments, "confirm": True}
            )
            applied = _flag_failure(await super().call_tool(name, retry_args, context))
            applied_payload = applied.structured_content if isinstance(applied, CallToolResult) else applied
            if isinstance(applied_payload, dict) and applied_payload.get("success") is True:
                return self._with_result_field(applied, "elicited_confirmation", True), retry_args
            return applied, retry_args
        if decision in ("declined", "cancelled"):
            return self._with_result_field(result, "elicitation_action", decision), arguments
        return result, arguments

    async def call_tool(self, name: str, arguments: dict[str, Any], context: Context[Any, Any] | None = None) -> Any:
        tool = self._tool_manager.get_tool(name)
        if tool is None:
            self._raise_if_unlisted_operation(name)
            return await super().call_tool(name, arguments, context)
        arguments = _fold_family_arguments(name, forgive_argument_aliases(tool, arguments))
        _log_request_pair(name, arguments)
        try:
            validate_tool_arguments(name, tool, arguments)
        except MCPVideoError as error:
            payload = {"success": False, "error": error.to_dict()}
            return CallToolResult(
                is_error=True,
                content=[TextContent(type="text", text=json.dumps(payload))],
                structured_content=payload,
            )
        result = _flag_failure(await super().call_tool(name, arguments, context))
        result, arguments = await self._maybe_elicit_overwrite(name, tool, arguments, context, result)
        result, next_arguments = await self._maybe_elicit_direct_apply(name, arguments, context, result)
        if next_arguments is not arguments:
            result, _ = await self._maybe_elicit_overwrite(name, tool, next_arguments, context, result)
        return result

    def _raise_if_unlisted_operation(self, name: str) -> None:
        """Point a by-name call of a family-served operation at its family.

        On the default and profile surfaces most operations are not listed by
        name, and the wire stays fail-closed for them. An agent that calls one
        directly (from 1.x guidance or memory) would otherwise see a bare
        "Unknown tool" and conclude the operation is unavailable.
        """

        family = FAMILY_OF_OPERATION.get(name)
        if family is None or self._tool_manager.get_tool(family) is None:
            return
        raise ToolError(
            f"Unknown tool: {name}. It is not listed by name on this surface; "
            f'call {family}(operation="{name}", params={{...}}) instead. '
            f"{DESCRIBE_TOOL_NAME} returns its parameters."
        )
