"""Measured placement of repurpose end cards relative to burned caption ink."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from tempfile import TemporaryDirectory

from .defaults import DEFAULT_OVERLAY_CAPTION_GAP_DIVISOR
from .subtitle_layout import ass_timestamp, measure_caption_ink, safe_bounds
from .subtitles_common import filter_safe_ass_workdir


def _legacy_margin(height: int) -> int:
    return max(48, round(height * 0.14))


def _script(
    blocks: list[str], labels: Mapping[str, str], *, width: int, height: int, duration: float, margin_v: int
) -> str:
    end = max(0.5, duration)
    span = min(2.5, max(0.5, end * 0.45))
    start_ts = ass_timestamp(max(0.0, end - span))
    end_ts = ass_timestamp(end)
    font_size = max(28, round(min(width, height) * 0.045))
    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {width}",
        f"PlayResY: {height}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: EndCard,Arial,{font_size},&H00FFFFFF,&H000000FF,&H00141414,&H88000000,"
        f"-1,0,0,0,100,100,0,0,3,10,0,2,40,40,{margin_v},1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for block in blocks:
        label = labels.get(block)
        if label:
            lines.append(f"Dialogue: 0,{start_ts},{end_ts},EndCard,,0,0,0,,{label}")
    return "\n".join(lines) + "\n"


def write_overlay_ass(
    ass_path: str,
    blocks: list[str],
    labels: Mapping[str, str],
    *,
    width: int,
    height: int,
    duration: float,
    margin_v: int | None = None,
) -> None:
    """Write the end card ASS file at its legacy anchor unless a measured margin is supplied."""
    if margin_v is None:
        margin_v = _legacy_margin(height)
    with open(ass_path, "w", encoding="utf-8") as handle:
        handle.write(_script(blocks, labels, width=width, height=height, duration=duration, margin_v=margin_v))


def _overlap(a: Sequence[int], b: Sequence[int]) -> bool:
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def _lift_above(box: Sequence[int], caption_ink: Sequence[Sequence[int]], *, gap: int) -> int:
    tops = [ink[1] for ink in caption_ink if ink[0] < box[0] + box[2] and box[0] < ink[0] + ink[2]]
    return max(0, box[1] + box[3] + gap - min(tops)) if tops else 0


def measure_end_card_layout(
    blocks: list[str],
    labels: Mapping[str, str],
    *,
    width: int,
    height: int,
    duration: float,
    caption_ink: list[list[int]],
    profile: str | None = None,
) -> tuple[int, int]:
    """Return ``(margin_v, covered captions)`` after measuring rendered end-card ink.

    ``profile`` names the platform the card is drawn for; its safe top is the highest the card may
    be lifted to clear caption ink. It defaults to the vertical profile, which is the 9:16 frame.
    """
    from .aivideo.subtitle_qa import PLATFORM_PROFILES

    margin_v = _legacy_margin(height)

    def drawn() -> list[tuple[int, int, int, int]]:
        script = _script(blocks, labels, width=width, height=height, duration=duration, margin_v=margin_v)
        if "Dialogue:" not in script:
            return []
        with TemporaryDirectory(prefix="kc_end_card_ink_") as work:
            ink = measure_caption_ink(script, width=width, height=height, workdir=filter_safe_ass_workdir(work))
        return [box for box in ink if box is not None]

    boxes = drawn() if caption_ink else []
    if boxes:
        gap = max(8, height // DEFAULT_OVERLAY_CAPTION_GAP_DIVISOR)
        lift = max(_lift_above(box, caption_ink, gap=gap) for box in boxes)
        if lift:
            safe_top = safe_bounds(PLATFORM_PROFILES[profile or "vertical"])[1]
            margin_v = max(margin_v, min(margin_v + lift, height - safe_top - max(box[3] for box in boxes)))
            boxes = drawn()
    covered = sum(1 for ink in caption_ink if any(_overlap(ink, box) for box in boxes))
    return margin_v, covered
