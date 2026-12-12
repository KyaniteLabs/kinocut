"""Compile a natural-language goal into a reviewable Cutfile (N1)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from kinocut.direct.parser import parse_direction
from kinocut.errors import MCPVideoError
from kinocut.product.highlight_discovery import ClipMode, select_clip_window
from kinocut.product.models import SourceSignal, TranscriptSegment
from kinocut.te.cutfile import validate_cutfile


def _build_goal_trim_op(
    resolved_mode: str,
    duration: float | None,
    source_duration: float | None,
    transcript: Sequence[TranscriptSegment],
    signals: Sequence[SourceSignal],
    disfluency_cleanup: bool,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    if (
        resolved_mode != "explicit"
        and (resolved_mode == "highlight" or transcript or signals)
        and (source_duration is not None or transcript or signals)
    ):
        inferred_duration = source_duration or max(
            (s.end for s in transcript),
            default=max((s.timestamp for s in signals), default=(duration or 45.0) * 2.0),
        )
        effective_mode: ClipMode = resolved_mode if resolved_mode in ("auto", "highlight", "full") else "auto"
        selection = select_clip_window(
            inferred_duration,
            transcript,
            clip_mode=effective_mode,
            target_duration=duration,
            signals=signals,
        )
        trim_dur = round(selection.end - selection.start, 3)
        trim_op = {"op": "trim", "start": selection.start, "duration": trim_dur}
        editorial_meta: dict[str, Any] = {
            "clip_mode": effective_mode,
            "mode_applied": selection.mode_applied,
            "start": selection.start,
            "end": selection.end,
            "reason": selection.reason,
            "disfluency_cleanup": bool(disfluency_cleanup),
        }
        if selection.candidate is not None:
            editorial_meta["candidate_id"] = selection.candidate.candidate_id
            editorial_meta["confidence"] = selection.candidate.confidence
        return trim_op, editorial_meta
    if duration is not None:
        return {"op": "trim", "start": 0, "duration": duration}, None
    return None, None


def _append_resize_and_captions(
    ops: list[dict[str, Any]],
    sources: list[dict[str, Any]],
    aspect: str | None,
    lower: str,
    subtitle_source: str | None,
) -> tuple[bool, list[str]]:
    if aspect:
        height = 1920 if aspect == "9:16" else 1080
        width = 1080 if aspect == "9:16" else 1920
        if aspect == "1:1":
            width, height = 1080, 1080
        ops.append({"op": "resize", "width": width, "height": height})

    wants_captions = any(k in lower for k in ("caption", "subtitle", "srt"))
    warnings: list[str] = []
    if not wants_captions:
        return False, warnings
    if subtitle_source and subtitle_source.strip():
        sources.append({"id": "subtitles", "path": subtitle_source.strip()})
        video_ref = f"step_{len(ops)}" if ops else "hero"
        ops.append({"op": "burn_in", "srcs": [video_ref, "subtitles"]})
        return False, warnings
    warnings.append(
        "Captions requested without a subtitle_source; transcribe with video_ai_transcribe "
        "and attach a burn_in op (or use video_direct) instead of placeholder text."
    )
    return True, warnings


def compile_goal_to_cutfile(
    goal: str,
    *,
    source: str = "media/hero.mp4",
    name: str | None = None,
    subtitle_source: str | None = None,
    clip_mode: ClipMode | None = None,
    source_duration: float | None = None,
    transcript: Sequence[TranscriptSegment] = (),
    signals: Sequence[SourceSignal] = (),
) -> dict[str, Any]:
    """Turn a goal string into a schema-valid cutfile dict.

    Does not render. Agents and humans review ops before ``render_cutfile``.
    """
    text = (goal or "").strip()
    if not text:
        raise MCPVideoError("goal required", error_type="validation_error", code="goal_required")
    lower = text.lower()
    parsed = parse_direction(text)
    resolved_mode: str = (
        clip_mode
        if clip_mode is not None
        else ("explicit" if parsed.literal_span else ("highlight" if parsed.editorial_selection else "auto"))
    )
    duration = parsed.target_length or _infer_duration(lower)
    sources: list[dict[str, Any]] = [{"id": "hero", "path": source}]
    ops: list[dict[str, Any]] = []

    trim_op, editorial_meta = _build_goal_trim_op(
        resolved_mode, duration, source_duration, transcript, signals, parsed.disfluency_cleanup
    )
    if trim_op is not None:
        ops.append(trim_op)

    requires_transcription, warnings = _append_resize_and_captions(
        ops, sources, _infer_aspect(lower), lower, subtitle_source
    )
    if not ops:
        ops.append({"op": "trim", "start": 0, "duration": duration or 15})
    cf = validate_cutfile({"name": name or _slug(text), "version": 1, "sources": sources, "ops": ops})
    payload = cf.to_dict()
    payload["goal"] = text
    payload["next_action"] = "review_then_cutfile_render"
    if clip_mode is not None or parsed.editorial_selection or parsed.literal_span:
        payload["clip_mode"] = resolved_mode
    if editorial_meta is not None:
        payload["editorial_selection"] = editorial_meta
    if parsed.disfluency_cleanup:
        payload["disfluency_cleanup"] = True
    if requires_transcription:
        payload["requires_transcription"] = True
        payload["warnings"] = warnings
    return payload


def _infer_duration(lower: str) -> float | None:
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:s|sec|secs|second|seconds)\b", lower)
    if m:
        return float(m.group(1))
    if "short" in lower or "reel" in lower or "tiktok" in lower:
        return 15.0
    return None


def _infer_aspect(lower: str) -> str | None:
    if "9:16" in lower or "vertical" in lower or "reel" in lower or "tiktok" in lower or "short" in lower:
        return "9:16"
    if "1:1" in lower or "square" in lower:
        return "1:1"
    if "16:9" in lower or "landscape" in lower or "widescreen" in lower:
        return "16:9"
    return None


def _slug(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return (slug or "goal")[:48]
