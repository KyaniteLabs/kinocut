"""One caption layout shared by the burn renderer and the safe-area QA estimator.

Until this module the estimator modelled a 64 px, 28-character cue anchored at 90 % of the frame
while the burn drew the same cue with a 22 px style 10 px above the bottom edge. A ``passed``
verdict therefore said nothing about the pixels: at ``KyaniteLabs/kinocut`` master ``ce7abd5d``
all seven cues of a whisper track rendered 140 px below the safe edge and the short cue still
passed QA.

Both sides now read one model. :func:`plan_caption_layout` alone decides a cue's font size, word
wrap, margins and anchor. :func:`caption_script` turns those plans into the ASS that is burned,
``subtitle_qa`` reports the same plan's box when nothing was rendered, and a burn is judged from
what libass really drew: :func:`measure_caption_ink` renders every burned event alone with the same
renderer and returns its ink.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from .defaults import (
    DEFAULT_CAPTION_FONT_NAME,
    DEFAULT_CAPTION_FONT_SIZE_STEP,
    DEFAULT_CAPTION_MIN_FONT_SCALE,
    DEFAULT_CAPTION_OUTLINE_DIVISOR,
    DEFAULT_CAPTION_SHADOW_DIVISOR,
    DEFAULT_SUBTITLE_QA_CHAR_WIDTH_FACTOR,
    DEFAULT_SUBTITLE_QA_LINE_HEIGHT_FACTOR,
)
from .errors import MCPVideoError
from .subtitle_ink_probe import (
    _ink_box as _ink_box,
    _ink_error as _ink_error,
    _parse_ass_timestamp as _parse_ass_timestamp,
    _probe as _probe,
    _probe_animated as _probe_animated,
    _probe_script as _probe_script,
    _sample_offsets_for_event as _sample_offsets_for_event,
    _split_events as _split_events,
    _union_boxes as _union_boxes,
    count_ass_events as count_ass_events,
    measure_caption_ink as measure_caption_ink,
    measure_caption_ink_extrema as measure_caption_ink_extrema,
)

if TYPE_CHECKING:
    from .aivideo.subtitle_qa import SafeAreaProfile, SubtitleCue
    from .product.captions import WordAlignment

# Arial metrics. The style names Arial; Liberation Sans, the fontconfig substitute on Linux, is
# metric-compatible. libass, like VSFilter, reads an ASS FontSize as the ascender-to-descender
# distance, so one em is ``font_size / _ARIAL_LINE_EM`` pixels and one line is ``font_size`` tall.
_ARIAL_LINE_EM = (1854 + 434) / 2048
#: Arial advance widths in 1/1000 em, characters grouped by width.
_ARIAL_ADVANCE_PER_MILLE: dict[str, int] = {
    char: width
    for width, chars in (
        (191, "'"),
        (222, "ijl"),
        (260, "|"),
        (278, " !,./:;[]\\Ift"),
        (333, "()-`r"),
        (334, "{}"),
        (355, '"'),
        (389, "*"),
        (469, "^"),
        (500, "Jcksvxyz"),
        (556, "#$_?0123456789Labdeghnopqu"),
        (584, "+<=>~"),
        (611, "FTZ"),
        (667, "&ABEKPSVXY"),
        (722, "CDHNRUw"),
        (778, "GOQ"),
        (833, "Mm"),
        (889, "%"),
        (944, "W"),
        (1015, "@"),
    )
    for char in chars
}
#: A CJK, hangul or fullwidth glyph is one em square in the fallback font that draws it.
_WIDE_GLYPH_EM = 1.0

CAPTION_STYLE_BLOCKS = ("captions-bounce", "captions-slam", "captions-karaoke", "captions-minimal")
_WORD_TIMED_STYLES = frozenset({"captions-bounce", "captions-karaoke"})

_ASS_STYLE_FORMAT = (
    "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
    "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
    "Alignment, MarginL, MarginR, MarginV, Encoding"
)
_ASS_EVENT_FORMAT = "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"


@dataclass(frozen=True)
class CaptionStyle:
    """The ASS style fields that decide where a caption's ink lands, in display pixels."""

    font: str
    font_size: int
    outline: int
    shadow: int
    margin_l: int
    margin_r: int
    margin_v: int


@dataclass(frozen=True)
class CaptionRenderSpec:
    """Single immutable caption rendering spec shared by ASS rendering and QA."""

    display_width: int
    display_height: int
    safe_area_px: tuple[int, int, int, int]
    style: CaptionStyle
    alignment: int = 2


def resolve_caption_render_spec(profile: SafeAreaProfile, font_size: int) -> CaptionRenderSpec:
    """Resolve display frame, title-safe box, and ASS style parameters together."""
    return CaptionRenderSpec(
        display_width=profile.display_width,
        display_height=profile.display_height,
        safe_area_px=safe_bounds(profile),
        style=caption_style(profile, font_size),
        alignment=2,
    )


@dataclass(frozen=True)
class CaptionLayout:
    """One cue laid out for a platform profile at its full display resolution.

    ``x``, ``y``, ``width`` and ``height`` are the estimated ink envelope clipped to the frame.
    ``overflows`` is true when no allowed font size keeps the cue within the profile's line budget
    and the safe width.
    """

    text: str
    lines: tuple[str, ...]
    font_size: int
    x: int
    y: int
    width: int
    height: int
    overflows: bool


def ass_timestamp(seconds: float) -> str:
    """ASS ``H:MM:SS.cc`` timestamp, clamped at zero."""
    cs = max(0, round(seconds * 100))
    hours, rem = divmod(cs, 360000)
    minutes, rem = divmod(rem, 6000)
    secs, centis = divmod(rem, 100)
    return f"{hours}:{minutes:02d}:{secs:02d}.{centis:02d}"


def safe_bounds(profile: SafeAreaProfile) -> tuple[int, int, int, int]:
    """Edges of the title-safe box ``(left, top, right, bottom)``; right and bottom are exclusive."""
    margin_x = round(profile.title_safe_margin_pct * profile.display_width)
    margin_y = round(profile.title_safe_margin_pct * profile.display_height)
    return margin_x, margin_y, profile.display_width - margin_x, profile.display_height - margin_y


def caption_style(profile: SafeAreaProfile, font_size: int) -> CaptionStyle:
    """Style whose margins hold the stroke's ink envelope inside the safe box.

    libass keeps wrapped text between MarginL and MarginR and puts the last line's descender
    ``MarginV`` pixels above the bottom, so adding the stroke to each safe inset is what keeps
    the outline and shadow inside the box as well.
    """
    left, _top, right, _bottom = safe_bounds(profile)
    outline = max(2, round(font_size / DEFAULT_CAPTION_OUTLINE_DIVISOR))
    shadow = max(1, round(font_size / DEFAULT_CAPTION_SHADOW_DIVISOR))
    pad = outline + shadow
    return CaptionStyle(
        font=DEFAULT_CAPTION_FONT_NAME,
        font_size=font_size,
        outline=outline,
        shadow=shadow,
        margin_l=left + pad,
        margin_r=(profile.display_width - right) + pad,
        margin_v=(profile.display_height - round(profile.subtitle_anchor_y_pct * profile.display_height)) + pad,
    )


def normalize_caption_text(text: str) -> str:
    """Drop control characters and collapse every run of whitespace to one space.

    Splitting on whitespace comes first: a line break or tab inside a cue separates words, while
    any other control character is removed from the word that contained it.
    """
    words = ("".join(char for char in word if unicodedata.category(char) != "Cc") for word in text.split())
    return " ".join(word for word in words if word)


def advance_em(text: str, fallback_em: float = DEFAULT_SUBTITLE_QA_CHAR_WIDTH_FACTOR) -> float:
    """Advance width of ``text`` in em: Arial metrics, one em for wide glyphs, else ``fallback_em``."""
    total = 0.0
    for char in text:
        known = _ARIAL_ADVANCE_PER_MILLE.get(char)
        if known is not None:
            total += known / 1000
        elif unicodedata.east_asian_width(char) in ("W", "F"):
            total += _WIDE_GLYPH_EM
        else:
            total += fallback_em
    return total


def wrap_caption(
    text: str,
    *,
    font_size: int,
    max_width: float,
    char_budget: int | None = None,
    fallback_em: float = DEFAULT_SUBTITLE_QA_CHAR_WIDTH_FACTOR,
) -> tuple[str, ...]:
    """Greedy word wrap: no line wider than ``max_width`` pixels, nor longer than ``char_budget``.

    A word that is too wide on its own becomes a line by itself; it stays visible in the plan as
    an overflow instead of being cut up or hidden.
    """
    em_px = font_size / _ARIAL_LINE_EM
    space = _ARIAL_ADVANCE_PER_MILLE[" "] / 1000 * em_px
    lines: list[str] = []
    current = ""
    width = 0.0
    for word in normalize_caption_text(text).split():
        word_width = advance_em(word, fallback_em) * em_px
        if not current:
            current, width = word, word_width
            continue
        fits_width = width + space + word_width <= max_width
        fits_chars = char_budget is None or len(current) + 1 + len(word) <= char_budget
        if fits_width and fits_chars:
            current, width = current + " " + word, width + space + word_width
        else:
            lines.append(current)
            current, width = word, word_width
    lines.append(current)
    return tuple(lines)


def _layout(
    text: str,
    font_size: int,
    profile: SafeAreaProfile,
    fallback_em: float,
    height_factor: float,
    char_budget: int | None,
) -> CaptionLayout:
    style = caption_style(profile, font_size)
    max_width = profile.display_width - style.margin_l - style.margin_r
    anchor_x = round(profile.subtitle_anchor_x_pct * profile.display_width)
    anchor_y = round(profile.subtitle_anchor_y_pct * profile.display_height)
    if profile.subtitle_anchor_x_pct != 0.5:
        safe_left, _top, safe_right, _bottom = safe_bounds(profile)
        pad = style.outline + style.shadow
        half_left = anchor_x - (safe_left + pad)
        half_right = (safe_right - pad) - anchor_x
        if half_left > 0 and half_right > 0:
            max_width = min(max_width, 2 * min(half_left, half_right))
    lines = wrap_caption(
        text, font_size=font_size, max_width=max_width, char_budget=char_budget, fallback_em=fallback_em
    )
    widest = max(advance_em(line, fallback_em) for line in lines) * font_size / _ARIAL_LINE_EM
    width = math.ceil(widest) + style.outline * 2 + style.shadow
    x = anchor_x - width // 2
    y = anchor_y - math.ceil(len(lines) * font_size * height_factor)
    # The reported box is the ink a viewer can see, so it never leaves the frame.
    x, y = max(0, x), max(0, y)
    return CaptionLayout(
        text=text,
        lines=lines,
        font_size=font_size,
        x=x,
        y=y,
        width=min(width, profile.display_width - x),
        height=min(anchor_y - y, profile.display_height - y),
        overflows=len(lines) > profile.max_lines or widest > max_width,
    )


def plan_caption_layout(
    text: str,
    *,
    profile: SafeAreaProfile,
    char_width_factor: float = DEFAULT_SUBTITLE_QA_CHAR_WIDTH_FACTOR,
    line_height_factor: float = DEFAULT_SUBTITLE_QA_LINE_HEIGHT_FACTOR,
) -> CaptionLayout:
    """Lay one cue out the way the renderer burns it.

    The profile's character budget sets the preferred line length while the cue still fits its
    line budget. Past that the cue wraps to the safe width alone and the font shrinks in steps down
    to ``DEFAULT_CAPTION_MIN_FONT_SCALE`` of the profile size. A cue that fits at none of those
    sizes is returned at the floor size with ``overflows`` set.
    """
    normalized = normalize_caption_text(text)
    base = profile.subtitle_font_size_px
    floor = max(1, round(base * DEFAULT_CAPTION_MIN_FONT_SCALE))
    preferred = _layout(normalized, base, profile, char_width_factor, line_height_factor, profile.max_chars_per_line)
    if not preferred.overflows:
        return preferred
    sizes = sorted({base, *range(base, floor - 1, -max(1, DEFAULT_CAPTION_FONT_SIZE_STEP)), floor}, reverse=True)
    for font_size in sizes:
        candidate = _layout(normalized, font_size, profile, char_width_factor, line_height_factor, None)
        if not candidate.overflows:
            return candidate
    return candidate


def plan_caption_track(
    cues: Sequence[SubtitleCue],
    *,
    profile: SafeAreaProfile,
    char_width_factor: float = DEFAULT_SUBTITLE_QA_CHAR_WIDTH_FACTOR,
    line_height_factor: float = DEFAULT_SUBTITLE_QA_LINE_HEIGHT_FACTOR,
) -> tuple[CaptionLayout, ...]:
    return tuple(
        plan_caption_layout(
            cue.text, profile=profile, char_width_factor=char_width_factor, line_height_factor=line_height_factor
        )
        for cue in cues
    )


def _style_name(font_size: int) -> str:
    return f"KC{font_size}"


def _ass_text(line: str) -> str:
    """Escape braces, as FFmpeg's own SRT-to-ASS conversion does.

    Backslashes stay verbatim: ASS has no escape for one, so ``\\N``, ``\\n`` and ``\\h`` in a cue
    keep their ASS meaning and every other backslash is drawn.
    """
    return line.replace("{", "\\{").replace("}", "\\}")


@dataclass(frozen=True)
class CompiledCaptionScript:
    """Compiled ASS script with explicit style and word-alignment provenance."""

    script: str
    style_requested: str
    style_applied: str
    word_alignment: Literal["measured", "interpolated", "unavailable"]
    degraded_from: str | None = None


def _validate_profile_anchors(profile: SafeAreaProfile) -> None:
    if (
        not math.isfinite(profile.subtitle_anchor_x_pct)
        or not math.isfinite(profile.subtitle_anchor_y_pct)
        or not (0.0 <= profile.subtitle_anchor_x_pct <= 1.0)
        or not (0.0 <= profile.subtitle_anchor_y_pct <= 1.0)
    ):
        raise MCPVideoError(
            "caption anchor coordinates must lie within [0.0, 1.0]",
            error_type="validation_error",
            code="caption_anchor_unsupported",
        )


def _format_word_timed_lines(
    lines: tuple[str, ...],
    cue_start: float,
    cue_end: float,
    words: Sequence[Any],
    *,
    style_block: str,
) -> str:
    tokens_by_line = [line.split() for line in lines]
    flat_word_count = sum(len(toks) for toks in tokens_by_line)
    word_list = list(words)
    if flat_word_count == 0 or not word_list:
        return "\\N".join(_ass_text(line) for line in lines)

    word_idx = 0
    rendered_lines: list[str] = []
    for line_tokens in tokens_by_line:
        rendered_tokens: list[str] = []
        for tok in line_tokens:
            if word_idx < len(word_list):
                w = word_list[word_idx]
                w_start = float(getattr(w, "start", cue_start))
                w_end = float(getattr(w, "end", cue_end))
            else:
                w_start = cue_start
                w_end = cue_end
            word_idx += 1
            escaped = _ass_text(tok)
            if style_block == "captions-bounce":
                t0 = max(0, round((w_start - cue_start) * 1000))
                dur_ms = max(40, round((w_end - w_start) * 1000))
                t_peak = t0 + max(20, min(80, dur_ms // 3))
                t_settle = t0 + max(40, min(180, dur_ms))
                rendered_tokens.append(
                    f"{{\\fscx100\\fscy100\\t({t0},{t_peak},\\fscx122\\fscy122)"
                    f"\\t({t_peak},{t_settle},\\fscx100\\fscy100)}}{escaped}"
                )
            elif style_block == "captions-karaoke":
                cs = max(1, round((w_end - w_start) * 100))
                rendered_tokens.append(f"{{\\kf{cs}}}{escaped}")
            else:
                rendered_tokens.append(escaped)
        rendered_lines.append(" ".join(rendered_tokens))
    return "\\N".join(rendered_lines)


def _resolve_caption_alignment_and_style(
    cues: Sequence[SubtitleCue],
    layouts: Sequence[CaptionLayout],
    *,
    profile: SafeAreaProfile,
    style_block: str,
    word_cues: Sequence[Sequence[Any] | None] | None,
    word_alignment: Literal["measured", "interpolated", "unavailable"] | None,
    allow_interpolated_words: bool,
) -> tuple[tuple[tuple[Any, ...] | None, ...], WordAlignment, str, str | None]:
    """Validate caption compilation inputs and resolve word alignment and degraded style."""
    from .product.captions import align_words_to_cues

    _validate_profile_anchors(profile)
    if style_block not in CAPTION_STYLE_BLOCKS:
        raise MCPVideoError(
            f"unsupported caption style block: {style_block}",
            error_type="validation_error",
            code="invalid_parameter",
        )
    if len(cues) != len(layouts):
        raise MCPVideoError(
            "subtitle cues and layouts count mismatch",
            error_type="validation_error",
            code="invalid_subtitle_qa_input",
        )

    aligned_per_cue: tuple[tuple[Any, ...] | None, ...]
    alignment: WordAlignment
    if word_cues is not None:
        if len(word_cues) != len(cues):
            raise MCPVideoError(
                "word cues count must match subtitle cues",
                error_type="validation_error",
                code="invalid_subtitle_qa_input",
            )
        if all(item is not None and len(item) > 0 for item in word_cues):
            aligned_per_cue = tuple(tuple(item) if item is not None else None for item in word_cues)
            alignment = word_alignment if word_alignment in {"measured", "interpolated"} else "measured"
        elif allow_interpolated_words:
            aligned_per_cue, alignment = align_words_to_cues(cues, allow_interpolated=True)
        else:
            aligned_per_cue = tuple(None for _ in cues)
            alignment = "unavailable"
    else:
        aligned_per_cue, alignment = align_words_to_cues(cues, allow_interpolated=allow_interpolated_words)

    degraded_from: str | None = None
    style_applied = style_block
    if style_block in _WORD_TIMED_STYLES and alignment == "unavailable":
        degraded_from = style_block
        style_applied = "captions-minimal"
    return aligned_per_cue, alignment, style_applied, degraded_from


def _build_ass_script_header(
    profile: SafeAreaProfile,
    specs: dict[int, CaptionRenderSpec],
    style_applied: str,
) -> list[str]:
    """Build the ASS ``[Script Info]``, ``[V4+ Styles]``, and ``[Events]`` header lines."""
    primary_color = "&H0000FFFF" if style_applied == "captions-karaoke" else "&H00FFFFFF"
    secondary_color = "&H00FFFFFF" if style_applied == "captions-karaoke" else "&H000000FF"
    lines = [
        "[Script Info]",
        "; Kinocut caption layout: one event per cue, wrapped and sized for the platform safe area.",
        "ScriptType: v4.00+",
        f"PlayResX: {profile.display_width}",
        f"PlayResY: {profile.display_height}",
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        _ASS_STYLE_FORMAT,
    ]
    for font_size, spec in sorted(specs.items(), reverse=True):
        style = spec.style
        lines.append(
            f"Style: {_style_name(font_size)},{style.font},{font_size},{primary_color},{secondary_color},&H00000000,&H00000000,"
            f"0,0,0,0,100,100,0,0,1,{style.outline},{style.shadow},{spec.alignment},{style.margin_l},{style.margin_r},{style.margin_v},1"
        )
    lines += ["", "[Events]", _ASS_EVENT_FORMAT]
    return lines


def _format_caption_dialogue_line(
    cue: SubtitleCue,
    layout: CaptionLayout,
    cue_words: tuple[Any, ...] | None,
    *,
    spec: CaptionRenderSpec,
    style_applied: str,
    off_center: bool,
    anchor_x: int,
    anchor_y: int,
) -> str:
    """Format one ASS ``Dialogue:`` line for a cue and its resolved layout."""
    if not (math.isfinite(cue.start) and math.isfinite(cue.end)) or cue.end <= cue.start:
        raise MCPVideoError(
            "subtitle cue timing is invalid",
            error_type="validation_error",
            code="invalid_subtitle_qa_input",
        )
    pos_prefix = f"{{\\an2\\pos({anchor_x},{anchor_y - spec.style.outline - spec.style.shadow})}}" if off_center else ""
    if style_applied == "captions-slam":
        dur_ms = max(40, round((cue.end - cue.start) * 1000))
        slam_ms = max(40, min(140, dur_ms // 2))
        body = "\\N".join(_ass_text(line) for line in layout.lines)
        text = f"{pos_prefix}{{\\fscx130\\fscy130\\t(0,{slam_ms},\\fscx100\\fscy100)}}{body}"
    elif style_applied in _WORD_TIMED_STYLES and cue_words:
        body = _format_word_timed_lines(
            layout.lines,
            cue.start,
            cue.end,
            cue_words,
            style_block=style_applied,
        )
        text = f"{pos_prefix}{body}"
    else:
        body = "\\N".join(_ass_text(line) for line in layout.lines)
        text = f"{pos_prefix}{body}"
    return f"Dialogue: 0,{ass_timestamp(cue.start)},{ass_timestamp(cue.end)},{_style_name(layout.font_size)},,0,0,0,,{text}"


def compile_caption_script(
    cues: Sequence[SubtitleCue],
    layouts: Sequence[CaptionLayout],
    *,
    profile: SafeAreaProfile,
    style_block: str = "captions-minimal",
    word_cues: Sequence[Sequence[Any] | None] | None = None,
    word_alignment: Literal["measured", "interpolated", "unavailable"] | None = None,
    allow_interpolated_words: bool = False,
) -> CompiledCaptionScript:
    """Compile ``cues`` + ``layouts`` into static or animated ASS with alignment metadata."""
    aligned_per_cue, alignment, style_applied, degraded_from = _resolve_caption_alignment_and_style(
        cues,
        layouts,
        profile=profile,
        style_block=style_block,
        word_cues=word_cues,
        word_alignment=word_alignment,
        allow_interpolated_words=allow_interpolated_words,
    )
    specs = {layout.font_size: resolve_caption_render_spec(profile, layout.font_size) for layout in layouts}
    lines = _build_ass_script_header(profile, specs, style_applied)
    off_center = profile.subtitle_anchor_x_pct != 0.5
    anchor_x = round(profile.subtitle_anchor_x_pct * profile.display_width)
    anchor_y = round(profile.subtitle_anchor_y_pct * profile.display_height)

    for cue, layout, cue_words in zip(cues, layouts, aligned_per_cue, strict=True):
        lines.append(
            _format_caption_dialogue_line(
                cue,
                layout,
                cue_words,
                spec=specs[layout.font_size],
                style_applied=style_applied,
                off_center=off_center,
                anchor_x=anchor_x,
                anchor_y=anchor_y,
            )
        )
    return CompiledCaptionScript(
        script="\n".join(lines) + "\n",
        style_requested=style_block,
        style_applied=style_applied,
        word_alignment=alignment,
        degraded_from=degraded_from,
    )


def caption_script(
    cues: Sequence[SubtitleCue],
    layouts: Sequence[CaptionLayout],
    *,
    profile: SafeAreaProfile,
    style_block: str = "captions-minimal",
    word_cues: Sequence[Sequence[Any] | None] | None = None,
    allow_interpolated_words: bool = False,
) -> str:
    """ASS that burns ``cues`` as ``layouts`` planned them (static or animated)."""
    return compile_caption_script(
        cues,
        layouts,
        profile=profile,
        style_block=style_block,
        word_cues=word_cues,
        allow_interpolated_words=allow_interpolated_words,
    ).script


_PLAYRES = re.compile(r"(?mi)^\s*PlayRes([XY])\s*:\s*(\d+)\s*$")


def script_resolution(script: str) -> tuple[int, int] | None:
    """The ``(PlayResX, PlayResY)`` a script states, or ``None`` when it states neither pair."""
    axes = {axis: int(value) for axis, value in _PLAYRES.findall(script)}
    if len(axes) != 2 or min(axes.values()) <= 0:
        return None
    return axes["X"], axes["Y"]


def platform_profile_for(width: int, height: int) -> str | None:
    """The platform profile whose display aspect ratio is ``width`` by ``height``, else ``None``."""
    from .aivideo.subtitle_qa import PLATFORM_PROFILES

    for name, profile in PLATFORM_PROFILES.items():
        if (
            abs(width * profile.display_height - height * profile.display_width)
            <= 0.01 * height * profile.display_width
        ):
            return name
    return None
