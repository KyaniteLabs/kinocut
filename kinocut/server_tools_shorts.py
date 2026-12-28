"""MCP adapters for saved-plan shorts review, render, and package stages."""

from __future__ import annotations

import functools
from typing import Any

import anyio
from mcp.server.mcpserver import Context
from mcp.types import ToolAnnotations

from .review_card import attach_review_card
from .server_app import _mcp_progress_reporter, _result, _safe_tool, mcp


@mcp.tool(
    annotations=ToolAnnotations(
        read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False
    )
)
@_safe_tool
async def video_shorts(
    input_path: str,
    segments: list[dict[str, Any] | list[Any] | tuple[Any, ...]],
    style: str | dict[str, Any] | None = None,
    output_path: str | None = None,
    overwrite: bool = False,
    review: bool = True,
    ctx: Context | None = None,
) -> dict[str, Any]:
    """Trim, caption, make vertical, and export selected segments in one call.

    Args:
        style: Caption style or options object. Set fit_mode to crop to fill 9:16; pad preserves the whole frame.
            Set caption_profile to "vertical" to lay the captions out for the platform safe area and read the
            caption verdict from the rendered pixels; without it the default style and placement stay.
        review: Also write a review card for the result (default). Reply with the
            returned preview_directive alone on its own line so Hermes Desktop shows it.
    """
    from .product.shorts_flow import video_shorts as run_video_shorts

    run = functools.partial(
        run_video_shorts,
        input_path,
        segments,
        style=style,
        output_path=output_path,
        overwrite=overwrite,
        on_progress=_mcp_progress_reporter(ctx),
    )
    result = await anyio.to_thread.run_sync(run)
    return await anyio.to_thread.run_sync(attach_review_card, result, review)


@mcp.tool(
    annotations=ToolAnnotations(
        read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False
    )
)
@_safe_tool
def shorts_plan_create(
    input_path: str,
    output_dir: str | None = None,
    project_dir: str | None = None,
    platforms: list[str] | None = None,
    transcript: list[dict[str, Any]] | None = None,
    job_id: str | None = None,
) -> dict[str, Any]:
    """Create and save a shorts plan from a video across up to 5 platforms.

    Supports ``youtube``, ``youtube-shorts``, ``tiktok``, ``instagram-reel``,
    and ``instagram-post``. Never posts externally.
    """
    from .product.shorts_plan import create_shorts_plan, shorts_plan_payload

    plan = create_shorts_plan(
        input_path,
        output_dir=output_dir,
        project_dir=project_dir,
        platforms=platforms,
        transcript=transcript,
        job_id=job_id,
    )
    return _result(shorts_plan_payload(plan, include_plan_path=True))


@mcp.tool()
@_safe_tool
def shorts_plan_show(plan_path_or_dir: str) -> dict[str, Any]:
    """Load a saved shorts plan and return source-free proposals for review."""
    from .product.shorts_plan import load_shorts_plan, shorts_plan_payload

    return _result(shorts_plan_payload(load_shorts_plan(plan_path_or_dir)))


@mcp.tool()
@_safe_tool
def shorts_review(
    plan_path_or_dir: str,
    candidate_id: str,
    decision: str | dict[str, Any],
    evidence_ref: str | None = None,
) -> dict[str, Any]:
    """Append one human review decision to a saved shorts plan (source-free)."""
    from .product.shorts_review import review_shorts_plan

    plan = review_shorts_plan(
        plan_path_or_dir,
        candidate_id=candidate_id,
        decision=decision,
        evidence_ref=evidence_ref,
    )
    return _result(plan.model_dump(mode="json"))


@mcp.tool()
@_safe_tool
def shorts_render(
    plan_path_or_dir: str,
    candidate_id: str,
    output_path: str | None = None,
    ctx: Context | None = None,
) -> dict[str, Any]:
    """Render platform drafts for an approved candidate from a saved plan."""
    from .product.shorts_render import render_approved_candidate

    return _result(
        render_approved_candidate(
            plan_path_or_dir,
            candidate_id=candidate_id,
            output_path=output_path,
        )
    )


@mcp.tool()
@_safe_tool
def shorts_package(
    plan_path_or_dir: str,
    candidate_id: str,
    package_root: str | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Package approved platform renders from a saved plan. Never posts."""
    from .product.shorts_package import package_approved_candidate

    return _result(
        package_approved_candidate(
            plan_path_or_dir,
            candidate_id=candidate_id,
            package_root=package_root,
            overwrite=overwrite,
        )
    )
