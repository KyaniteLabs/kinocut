"""Release-quality gate and human-review artifacts shared by local and MCP callers."""

from __future__ import annotations

import logging
import os
import shutil
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from .defaults import DEFAULT_QUALITY_GATE_SCORE
from .engine_runtime_utils import submit_in_context

logger = logging.getLogger(__name__)


def release_checkpoint(
    input_path: str,
    output_dir: str | None = None,
    min_score: float = DEFAULT_QUALITY_GATE_SCORE,
    frame_count: int = 6,
    require_audio: bool = True,
    profile: str = "default",
    profile_reason: str | None = None,
    *,
    assert_quality_fn: Callable[..., dict[str, Any]] | None = None,
    thumbnail_fn: Callable[..., Any] | None = None,
    storyboard_fn: Callable[..., Any] | None = None,
    thumbnail_path_attr: str = "frame_path",
) -> dict[str, Any]:
    """Write review artifacts only after the hard quality gate passes."""
    if assert_quality_fn is None:
        from .quality_guardrails import assert_quality as assert_quality_fn
    if thumbnail_fn is None:
        from .engine_thumbnail import thumbnail as thumbnail_fn
    if storyboard_fn is None:
        from .engine_storyboard import storyboard as storyboard_fn

    report = assert_quality_fn(
        input_path, min_score=min_score, require_audio=require_audio, profile=profile, profile_reason=profile_reason
    )
    review_dir = output_dir or f"{os.path.splitext(input_path)[0]}_release_review"
    created_dir = not os.path.exists(review_dir)
    thumb_out = os.path.join(review_dir, "thumbnail.jpg")
    board_dir = os.path.join(review_dir, "storyboard")
    thumb_existed = os.path.exists(thumb_out)
    board_existed = os.path.exists(board_dir)
    os.makedirs(review_dir, exist_ok=True)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            thumb_fut = submit_in_context(pool, thumbnail_fn, input_path, output_path=thumb_out)
            board_fut = submit_in_context(
                pool, storyboard_fn, input_path, output_dir=board_dir, frame_count=frame_count
            )
            try:
                thumb = thumb_fut.result()
            except BaseException:
                board_exc = board_fut.exception()
                if board_exc is not None:
                    logger.warning(
                        "release_checkpoint storyboard also failed after thumbnail error", exc_info=board_exc
                    )
                raise
            board = board_fut.result()
    except BaseException:
        if not thumb_existed and os.path.isfile(thumb_out):
            os.unlink(thumb_out)
        if not board_existed and os.path.isdir(board_dir):
            shutil.rmtree(board_dir, ignore_errors=True)
        if created_dir and os.path.isdir(review_dir):
            shutil.rmtree(review_dir, ignore_errors=True)
        raise
    fallback_attr = "output_path" if thumbnail_path_attr == "frame_path" else "frame_path"
    thumb_path = getattr(thumb, thumbnail_path_attr, None) or getattr(thumb, fallback_attr, None)
    return {
        "video": input_path,
        "quality": report,
        "quality_profile": profile,
        "thumbnail": thumb_path,
        "storyboard": board.model_dump() if hasattr(board, "model_dump") else board,
        "review_required": True,
        "instructions": "Open the thumbnail/storyboard and inspect the final video before publishing.",
    }
