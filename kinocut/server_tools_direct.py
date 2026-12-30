"""Review spoken directions and explicitly apply a validated, closed edit plan."""

from __future__ import annotations

import functools
from pathlib import Path
from typing import Annotated, Any

import anyio
from mcp.server.mcpserver import Context
from mcp.types import ToolAnnotations
from pydantic import Field

from .direct import executor
from .output_policy import _OVERWRITE, output_operation, read_only
from .server_app import _safe_tool, mcp
from .server_elicitation import client_supports_elicitation, request_approval


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False))
@_safe_tool
@read_only
def video_direct(
    input_path: str,
    direction: str | None = None,
    audio_path: str | None = None,
    output_path: str | None = None,
) -> dict[str, Any]:
    """Turn the user's words verbatim into a reviewable edit plan. Never renders.

    Read assumptions back, ask the single question if present, then call
    video_direct_apply with confirm=true only after the user agrees. An optional
    voice memo is transcribed locally only when direction is empty.
    """
    return executor.review(input_path, direction, audio_path, output_path)


@_safe_tool
def video_direct_apply(
    plan: dict,
    confirm: Annotated[bool, Field(strict=True)] = False,
    ctx: Context | None = None,
) -> dict[str, Any]:
    """Validate a reviewed direct plan; render only with explicit confirm=true.

    Hand-edited tools, paths and arguments are checked before any execution.
    Stops at the first failure and reports receipts and artifacts already made.
    Intermediate video renders are removed after every planned step succeeds.
    """
    return executor.apply(plan, confirm)


def _apply_with_overwrite(plan: dict) -> dict[str, Any]:
    with output_operation(True):
        return executor.apply(plan, True)


async def _video_direct_apply_mcp(
    plan: dict,
    confirm: Annotated[bool, Field(strict=True)] = False,
    ctx: Context | None = None,
) -> dict[str, Any]:
    result = await anyio.to_thread.run_sync(functools.partial(executor.apply, plan, confirm))
    if (
        confirm
        or not isinstance(result, dict)
        or result.get("success") is not True
        or result.get("dry_run") is not True
        or not client_supports_elicitation(ctx)
    ):
        return result
    target_name = Path(str(result.get("output_path") or "")).name or "output"
    step_count = result.get("step_count", 0)
    decision = await request_approval(
        ctx, f"Apply reviewed Kinocut plan ({step_count} step(s)) and render {target_name}?"
    )
    if decision == "accepted":
        applied = await anyio.to_thread.run_sync(functools.partial(executor.apply, plan, True))
        if (
            isinstance(applied, dict)
            and applied.get("success") is False
            and isinstance(applied.get("error"), dict)
            and applied["error"].get("code") == "output_exists"
            and not _OVERWRITE.get()
        ):
            if await request_approval(ctx, "Target output file already exists. Overwrite it?") != "accepted":
                return applied
            applied = await anyio.to_thread.run_sync(_apply_with_overwrite, plan)
        if isinstance(applied, dict) and applied.get("success") is True:
            return {**applied, "elicited_confirmation": True}
        return applied
    if decision in ("declined", "cancelled"):
        return {**result, "elicitation_action": decision}
    return result


_video_direct_apply_mcp.__name__ = "video_direct_apply"
_video_direct_apply_mcp.__doc__ = video_direct_apply.__doc__
mcp.tool(name="video_direct_apply")(_safe_tool(_video_direct_apply_mcp))
