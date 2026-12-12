"""The caption layout a repurpose variant burns, and what its caption gate lets through."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .product.captions import WordAlignment, align_words_to_cues, word_timings_from_transcript_segments
from .subtitle_layout import (
    CAPTION_STYLE_BLOCKS,
    CaptionLayout,
    compile_caption_script,
    plan_caption_track,
    platform_profile_for,
)

if TYPE_CHECKING:
    from .aivideo.subtitle_qa import SafeAreaProfile, SubtitleCue

WORD_ALIGNMENT_MODES: tuple[str, ...] = ("measured", "interpolated", "unavailable")
_CAPTION_BLOCKS_SET = frozenset(CAPTION_STYLE_BLOCKS)

# The words the caption gate may publish: verdicts and finding kinds. Everything
# else it reports is a count, so no value read out of a caller-built variant can
# reach an error message.
_CAPTION_QA_STATUSES = ("passed", "failed", "unavailable")
_CAPTION_QA_PROFILES = ("vertical", "horizontal", "square")
#: The layout names a variant records for its captions (``repurpose_captions.caption_layout``).
_CAPTION_LAYOUTS = ("legacy", "safe-area")
_CAPTION_QA_FINDINGS = (
    "eof_overflow",
    "gap",
    "missing_text",
    "overlap",
    "overlay_collision",
    "reading_speed",
    "safe_area",
)


def _pixel_box(value: Any) -> list[int] | None:
    """A closed-vocabulary ``[x, y, w, h]`` of pixel counts, or ``None`` for anything else."""
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    if any(isinstance(number, bool) or not isinstance(number, int) or number < 0 for number in value):
        return None
    return list(value)


def _sanitize_caption_qa(qa: Any) -> dict[str, Any]:
    """Return a closed-vocabulary copy of a caption QA summary with no caller text or paths."""
    if not isinstance(qa, dict):
        fallback_status = "not_evaluated"
        return {"status": fallback_status, "passed": False, "cue_count": 0, "findings": {}}
    status = next((word for word in _CAPTION_QA_STATUSES if word == qa.get("status")), "not_evaluated")
    raw = qa.get("findings")
    counts = raw if isinstance(raw, dict) else {}
    findings = {kind: int(counts.get(kind) or 0) for kind in _CAPTION_QA_FINDINGS}
    findings = {kind: count for kind, count in findings.items() if count}
    unlisted = sum(int(value) for value in counts.values() if value) - sum(findings.values())
    if unlisted:
        findings["unlisted"] = unlisted
    sanitized: dict[str, Any] = {
        "status": status,
        "passed": qa.get("passed") if qa.get("passed") in (True, False, None) else False,
    }
    if "profile" in qa:
        profile = qa.get("profile")
        if profile is None or profile in _CAPTION_QA_PROFILES:
            sanitized["profile"] = profile
    if "cue_count" in qa:
        sanitized["cue_count"] = int(qa.get("cue_count") or 0)
    if "max_cps" in qa and isinstance(qa.get("max_cps"), int | float) and not isinstance(qa.get("max_cps"), bool):
        sanitized["max_cps"] = float(qa["max_cps"])
    if "overlap_count" in qa:
        sanitized["overlap_count"] = int(qa.get("overlap_count") or 0)
    if "safe_area_violations" in qa:
        sanitized["safe_area_violations"] = int(qa.get("safe_area_violations") or 0)
    # A verdict read from rendered pixels carries its measurements: pixel counts only, nothing else.
    if qa.get("geometry") == "rendered":
        area = _pixel_box(qa.get("safe_area_px"))
        ink = qa.get("cue_ink_px")
        if (
            area is not None
            and isinstance(ink, list)
            and all(box is None or _pixel_box(box) is not None for box in ink)
        ):
            sanitized.update(
                geometry="rendered",
                safe_area_px=area,
                cue_ink_px=[None if box is None else _pixel_box(box) for box in ink],
            )
    if "findings" in qa or findings:
        sanitized["findings"] = findings
    if isinstance(qa.get("export_blocking"), bool):
        sanitized["export_blocking"] = qa["export_blocking"]
    if qa.get("policy_exception") == "legacy_caption_placement":
        sanitized["policy_exception"] = "legacy_caption_placement"
    return sanitized


def caption_gate_exemptions(layout: str) -> frozenset[str]:
    """Finding kinds the caption gate lets through for a caption layout name.

    The old caption placement draws a 22 px strip 10 px above the bottom edge, below the platform
    safe area by design, and its verdict now says so. A package that asked for that placement is
    not refused for where those captions sit; timing, reading speed and an unavailable verdict
    refuse it as before. The answer is shipped words whatever ``layout`` holds, so the gate can
    hand it the layout name alone and never the caller's variant.
    """
    return frozenset({"safe_area"}) if layout == "legacy" else frozenset()


def caption_layout(variant: dict[str, Any], *, legacy_captions: bool) -> tuple[str | None, str]:
    """``(caption profile, layout name)`` for a variant's caption burn.

    Every aspect now lays its captions out for its platform's safe area and is judged from the ink
    libass drew. ``legacy_captions`` is the way back to the old style and placement on the variants
    whose default changed (16:9 and 1:1); 9:16 keeps the safe-area layout.
    """
    profile = platform_profile_for(variant["width"], variant["height"])
    if legacy_captions and variant["aspect_ratio"] != "9:16":
        profile = None
    return profile, "safe-area" if profile else "legacy"


@dataclass(frozen=True)
class StyledCaptionCompilation:
    """Result of compiling a caption block into static or animated ASS with provenance."""

    script: str
    layouts: tuple[CaptionLayout, ...]
    style_requested: str
    style_applied: str
    word_alignment: WordAlignment
    degraded_from: str | None = None

    def metadata(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "style_requested": self.style_requested,
            "style_applied": self.style_applied,
            "word_alignment": self.word_alignment,
        }
        if self.degraded_from is not None:
            payload["degraded_from"] = self.degraded_from
        return payload


def compile_styled_captions(
    cues: Sequence[SubtitleCue],
    *,
    profile: SafeAreaProfile,
    style_block: str = "captions-minimal",
    words: Sequence[Any] | None = None,
    transcript_segments: Sequence[Mapping[str, Any]] | None = None,
    allow_interpolated_words: bool = False,
) -> StyledCaptionCompilation:
    """Compile cues under a platform safe-area profile and named caption style block.

    Word-timed styles (``captions-bounce``, ``captions-karaoke``) never silently fake
    word motion: without measured word timings and with ``allow_interpolated_words=False``,
    they explicitly degrade to ``captions-minimal`` and record ``degraded_from``.
    """
    if style_block not in _CAPTION_BLOCKS_SET:
        raise ValueError(f"unknown caption style block: {style_block!r}")
    resolved_words = (
        tuple(words)
        if words is not None
        else (word_timings_from_transcript_segments(transcript_segments) if transcript_segments else ())
    )
    word_cues, alignment = align_words_to_cues(
        cues,
        words=resolved_words or None,
        allow_interpolated=allow_interpolated_words,
    )
    layouts = plan_caption_track(cues, profile=profile)
    compiled = compile_caption_script(
        cues,
        layouts,
        profile=profile,
        style_block=style_block,
        word_cues=word_cues,
        word_alignment=alignment,
        allow_interpolated_words=allow_interpolated_words,
    )
    return StyledCaptionCompilation(
        script=compiled.script,
        layouts=layouts,
        style_requested=compiled.style_requested,
        style_applied=compiled.style_applied,
        word_alignment=compiled.word_alignment,
        degraded_from=compiled.degraded_from,
    )
