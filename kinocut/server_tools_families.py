"""Compact typed-operation family dispatch tools.

Registers one dispatcher per family from ``kinocut.tool_families`` plus the
``list_operations`` discovery tool and the ``describe_operation`` contract
tool.  Each dispatcher validates ``operation`` against a closed enum of its
family's registry operations, then runs the exact registered tool object that the
direct registration created — the same wrapped handler, the same contract
argument model, the same error payloads — without registering one schema per
operation.

Family-level ``overwrite`` consent is forwarded into the dispatched call
whenever ``params`` does not carry an explicit ``overwrite`` (the inner SDK
argument model would otherwise materialize its own default and silently drop
the family-level consent). Retry hints emitted under family dispatch name the
family tool with the selected operation and only CLI routes that actually
exist (``kino`` subcommands are enumerated from the real parser).

These tools are registered in default and profile modes only; the legacy
``KINOCUT_TOOLS=all`` surface stays exactly the registry.
"""

from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Context
from mcp.types import ToolAnnotations
from pydantic import Field

from .errors import MCPVideoError
from .tool_routing import cli_route_for_operation, retry_context
from .output_policy import read_only
from .server_app import _safe_tool, _validation_error, mcp
from .server_tool_contracts import call_shape, forgive_argument_aliases, parameter_names_hint, validate_tool_arguments
from .tool_families import (
    DESCRIBE_TOOL_NAME,
    DISCOVERY_TOOL_NAME,
    FAMILY_MODULES,
    FAMILY_OF_OPERATION,
    FAMILY_OPEN_WORLD,
    FAMILY_OPERATIONS,
    FAMILY_SUMMARIES,
    FAMILY_TITLES,
    operation_side_effects,
    operation_verb,
)
from .tool_registry import SURFACE, TOOL_MODULE_BY_NAME, TOOL_REGISTRY, discovery_catalog, load_operation_tool


# Worst-case-accurate for the mutating hints; open-world is decided per family
# by the audited ``FAMILY_OPEN_WORLD`` table (a family is open-world iff any
# supported member or configuration can interact outside a closed domain).
def _family_annotations(name: str) -> ToolAnnotations:
    return ToolAnnotations(
        read_only_hint=False,
        destructive_hint=True,
        idempotent_hint=False,
        open_world_hint=FAMILY_OPEN_WORLD[name],
    )


_PARAMS_ANNOTATION = Annotated[
    dict[str, Any] | None,
    Field(description="The operation's arguments."),
]

_EDIT_ARGUMENT_ALIASES = {
    "video_speed": {"factor": ("speed",)},
    "video_rotate": {"angle": ("angle_degrees",)},
}


def _edit_arguments(operation: str, tool: Any, params: dict[str, Any]) -> dict[str, Any]:
    aliases = _EDIT_ARGUMENT_ALIASES.get(operation)
    if aliases is None:
        return dict(params)
    arguments = forgive_argument_aliases(tool, params, aliases)
    if operation == "video_rotate" and "angle_degrees" in params and "angle_degrees" not in arguments:
        direction = arguments.get("direction")
        if direction == "clockwise":
            del arguments["direction"]
        elif direction == "counterclockwise":
            angle = arguments["angle"]
            if type(angle) is int and angle in (0, 90, 180, 270):
                arguments["angle"] = (-angle) % 360
                del arguments["direction"]
    return arguments


async def _dispatch_family_operation(
    operation: str,
    params: dict[str, Any] | None,
    ctx: Context | None,
    family: str,
    overwrite: bool,
) -> Any:
    """Run one registry operation through its exact registered tool object."""

    tool = load_operation_tool(operation)
    arguments = _edit_arguments(operation, tool, params or {})
    accepts_overwrite = "overwrite" in (tool.parameters or {}).get("properties", {})
    if accepts_overwrite and "overwrite" not in arguments:
        # The inner SDK argument model materializes its own ``overwrite=False``
        # default and would reset the output-policy ContextVar; forward the
        # family-level consent explicitly. An explicit ``params.overwrite``
        # still wins (strict boolean, validated by the inner contract).
        arguments["overwrite"] = overwrite
    with retry_context(operation, params, family=family):
        try:
            validate_tool_arguments(operation, tool, arguments)
        except MCPVideoError:
            return _validation_error(
                f"Invalid MCP tool parameters for operation '{operation}'. "
                f"Use {DESCRIBE_TOOL_NAME} to inspect its accepted parameters."
                + parameter_names_hint(tool)
                + call_shape(family, tool, operation=operation)
            )
        return await tool.run(arguments, context=ctx, convert_result=False)


def _register_family_tool(name: str) -> None:
    operations = FAMILY_OPERATIONS[name]
    operation_enum = Literal[operations]  # closed, typed member set

    async def _dispatch(
        operation: operation_enum,  # type: ignore[valid-type]
        params: _PARAMS_ANNOTATION = None,  # type: ignore[assignment]
        overwrite: bool = False,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        return await _dispatch_family_operation(operation, params, ctx, name, overwrite)

    _dispatch.__name__ = name
    _dispatch.__qualname__ = name
    _dispatch.__doc__ = FAMILY_SUMMARIES[name]
    _dispatch.__annotations__ = {
        "operation": operation_enum,
        "params": _PARAMS_ANNOTATION,
        "overwrite": bool,
        "ctx": Context | None,
        "return": dict[str, Any],
    }
    _dispatch._kinocut_delegates_envelope = True  # type: ignore[attr-defined]
    mcp.tool(
        name=name,
        title=FAMILY_TITLES[name],
        description=(
            f"{FAMILY_SUMMARIES[name]} Required arguments: {DISCOVERY_TOOL_NAME}; full schema: {DESCRIBE_TOOL_NAME}."
        ),
        annotations=_family_annotations(name),
    )(_safe_tool(_dispatch))


def _operation_row(
    name: str, catalog_by_name: dict[str, dict[str, Any]], annotations_by_name: dict[str, Any]
) -> dict[str, Any]:
    catalog_row = catalog_by_name.get(name, {})
    return {
        "name": name,
        "family": FAMILY_OF_OPERATION[name],
        "verb": operation_verb(name),
        "description": str(catalog_row.get("description") or "").split("\n")[0].strip(),
        "required_params": list(catalog_row.get("required_params") or ()),
        "annotations": annotations_by_name.get(name),
        **operation_side_effects(name),
    }


def _declared_annotations() -> dict[str, Any]:
    """Live MCP annotations per operation — only what registrations declare."""

    from .tool_registry import SURFACE

    tools = SURFACE.registered()
    declared: dict[str, Any] = {}
    for name in TOOL_REGISTRY:
        tool = tools.get(name)
        annotations = getattr(tool, "annotations", None)
        if annotations is None:
            continue
        hints = annotations.model_dump(
            by_alias=True, exclude_none=True, exclude={"title"}
        )  # the wire spelling, as clients read it
        if hints:
            declared[name] = hints
    return declared


@_safe_tool
@read_only
def list_operations(
    family: Annotated[
        str | None,
        Field(description="Restrict to one family tool name, e.g. video_edit_ops. Omit to list all families."),
    ] = None,
    query: Annotated[
        str | None,
        Field(description="Optional case-insensitive substring filter over operation names, verbs and summaries."),
    ] = None,
) -> dict[str, Any]:
    """On-demand discovery for the compact family surface.

    Loads the complete catalog lazily (like ``search_tools``) and restores the
    selected registration surface afterwards.  Reports each registry operation
    exactly once with its family, verb, required parameters, and only the
    side-effect annotations its registration actually declares. Call
    ``describe_operation`` for one operation's complete inputSchema.
    """

    with retry_context(DISCOVERY_TOOL_NAME):
        if family is not None and family not in FAMILY_MODULES:
            return _validation_error(
                f"Unknown family '{family}'. Available families: {', '.join(FAMILY_MODULES)}",
                code="unknown_family",
            )
        catalog = discovery_catalog(FAMILY_MODULES[family]) if family is not None else discovery_catalog()
        catalog_by_name = {row["name"]: row for row in catalog}
        declared = _declared_annotations()
        needle = (query or "").strip().casefold()
        rows = []
        for name in TOOL_REGISTRY:
            if name == DISCOVERY_TOOL_NAME or name not in FAMILY_OF_OPERATION:
                continue
            if family is not None and FAMILY_OF_OPERATION[name] != family:
                continue
            row = _operation_row(name, catalog_by_name, declared)
            if needle and needle not in " ".join((row["name"], row["verb"], row["description"])).casefold():
                continue
            rows.append(row)
        families = [
            {
                "name": family_name,
                "title": FAMILY_TITLES[family_name],
                "operations": len(FAMILY_OPERATIONS[family_name]),
            }
            for family_name in FAMILY_MODULES
            if family is None or family_name == family
        ]
        return {
            "success": True,
            "count": len(rows),
            "families": families,
            "operations": rows,
        }


mcp.tool(
    name=DISCOVERY_TOOL_NAME,
    title="List family operations",
    description=(
        "List operations: families with member counts, and each operation's family, verb, "
        "required parameters and side-effect annotations."
    ),
    annotations=ToolAnnotations(
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    ),
)(list_operations)


@_safe_tool
@read_only
def describe_operation(
    operation: Annotated[
        str,
        Field(description="Registry operation name, e.g. video_ai_remove_silence (find names with list_operations)."),
    ],
) -> dict[str, Any]:
    """Retrieve one operation's complete input contract on demand.

    Returns the operation's full ``inputSchema`` — every optional argument
    with its type, default and nested definitions, byte-for-byte the schema
    its direct tool advertises in ``KINOCUT_TOOLS=all`` mode — plus the
    family tool that dispatches it, required parameters, declared side-effect
    annotations and the verified ``kino`` CLI route when one exists.
    """

    with retry_context(DESCRIBE_TOOL_NAME):
        family = FAMILY_OF_OPERATION.get(operation)
        if family is None:
            return _validation_error(
                f"Unknown operation '{operation}'. Use {DISCOVERY_TOOL_NAME} to enumerate operations.",
                code="unknown_operation",
            )
        tool = load_operation_tool(operation)
        catalog_row = next(
            (row for row in discovery_catalog((TOOL_MODULE_BY_NAME[operation],)) if row["name"] == operation), {}
        )
        route = cli_route_for_operation(operation)
        return {
            "success": True,
            "name": operation,
            "family": family,
            "verb": operation_verb(operation),
            "description": str(catalog_row.get("description") or "").split("\n")[0].strip(),
            "required_params": list(catalog_row.get("required_params") or ()),
            "inputSchema": dict(SURFACE.full_parameters(operation) or tool.parameters or {}),
            "annotations": _declared_annotations().get(operation),
            "call": {
                "tool": family,
                "operation": operation,
                "params": "arguments exactly per inputSchema",
            },
            **operation_side_effects(operation),
            **({"cli": f"kino {route}"} if route else {}),
        }


mcp.tool(
    name=DESCRIBE_TOOL_NAME,
    title="Describe one operation",
    description=(
        "Return one operation's full inputSchema, the family tool that dispatches it, "
        "and its kino CLI route when one exists."
    ),
    annotations=ToolAnnotations(
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    ),
)(describe_operation)


for _family_name in FAMILY_MODULES:
    _register_family_tool(_family_name)
