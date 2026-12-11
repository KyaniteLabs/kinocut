"""The caption layout a repurpose variant burns, and what its caption gate lets through."""

from __future__ import annotations

from typing import Any

from .subtitle_layout import platform_profile_for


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
