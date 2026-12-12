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

import contextlib
import math
import os
import re
import tempfile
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
from .ffmpeg_helpers import _escape_ffmpeg_filter_path, _run_ffmpeg_bytes
from .limits import MAX_FFMPEG_PIPE_BYTES

if TYPE_CHECKING:
    from .aivideo.subtitle_qa import SafeAreaProfile, SubtitleCue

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

# Ink-measurement protocol, not tunable defaults. Each burned event gets one frame of a probe
# clip whose events are re-timed 1/_PROBE_FPS seconds apart on a flat gray field. A pixel is ink
# when it differs from that field by more than _PROBE_INK_DELTA luma levels, so the black outline
# and shadow count as ink exactly as they do over a real picture.
_PROBE_FPS = 10
_ANIM_PROBE_FPS = 50
_PROBE_FRAME_GAP_SECONDS = 0.02
_PROBE_BACKGROUND = "0x808080"
_PROBE_INK_DELTA = 24

CAPTION_STYLE_BLOCKS = ("captions-bounce", "captions-slam", "captions-karaoke", "captions-minimal")
_WORD_TIMED_STYLES = frozenset({"captions-bounce", "captions-karaoke"})

_ASS_DIALOGUE = re.compile(r"(?i)^\s*Dialogue\s*:")
_ASS_TIME_RE = re.compile(r"^\s*(\d+):(\d{2}):(\d{2})\.(\d{2})\s*$")
_TRANSFORM_TAG_RE = re.compile(r"\\t\(\s*(\d+)\s*,\s*(\d+)\s*,")
_KARAOKE_TAG_RE = re.compile(r"\\(?:kf|ko|k|K)(\d+)")
_MOVE_TAG_RE = re.compile(r"\\move\(")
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
    from .product.captions import WordAlignment, align_words_to_cues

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

    primary_color = "&H0000FFFF" if style_applied == "captions-karaoke" else "&H00FFFFFF"
    secondary_color = "&H00FFFFFF" if style_applied == "captions-karaoke" else "&H000000FF"

    specs = {layout.font_size: resolve_caption_render_spec(profile, layout.font_size) for layout in layouts}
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

    off_center = profile.subtitle_anchor_x_pct != 0.5
    anchor_x = round(profile.subtitle_anchor_x_pct * profile.display_width)
    anchor_y = round(profile.subtitle_anchor_y_pct * profile.display_height)

    for cue, layout, cue_words in zip(cues, layouts, aligned_per_cue, strict=True):
        if not (math.isfinite(cue.start) and math.isfinite(cue.end)) or cue.end <= cue.start:
            raise MCPVideoError(
                "subtitle cue timing is invalid",
                error_type="validation_error",
                code="invalid_subtitle_qa_input",
            )
        spec = specs[layout.font_size]
        pos_prefix = (
            f"{{\\an2\\pos({anchor_x},{anchor_y - spec.style.outline - spec.style.shadow})}}" if off_center else ""
        )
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
        lines.append(
            f"Dialogue: 0,{ass_timestamp(cue.start)},{ass_timestamp(cue.end)},{_style_name(layout.font_size)},,0,0,0,,{text}"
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


def count_ass_events(script: str) -> int:
    """Number of Dialogue events in an ASS document."""
    return sum(1 for line in script.splitlines() if _ASS_DIALOGUE.match(line))


def _split_events(script: str) -> tuple[list[str], list[list[str]]]:
    header: list[str] = []
    events: list[list[str]] = []
    for line in script.splitlines():
        if not _ASS_DIALOGUE.match(line):
            header.append(line)
            continue
        fields = line.split(":", 1)[1].split(",", 9)
        if len(fields) != 10:
            raise _ink_error("a caption event is malformed")
        events.append(fields)
    if not events:
        raise MCPVideoError(
            "subtitle file contains no renderable cues", error_type="validation_error", code="subtitle_no_cues"
        )
    return header, events


def _probe_script(header: list[str], events: list[list[str]], first: int, count: int) -> str:
    """Copy of the burned script with events ``first .. first + count`` one frame apart."""
    lines = list(header)
    for slot in range(count):
        fields = events[first + slot]
        start = ass_timestamp(slot / _PROBE_FPS)
        end = ass_timestamp((slot + 1) / _PROBE_FPS - _PROBE_FRAME_GAP_SECONDS)
        lines.append("Dialogue:" + ",".join([fields[0], start, end, *fields[3:]]))
    return "\n".join(lines) + "\n"


def _ink_error(reason: str) -> MCPVideoError:
    return MCPVideoError(
        f"caption ink could not be measured: {reason}",
        error_type="processing_error",
        code="caption_ink_unavailable",
    )


def _ink_box(frame: bytes, width: int, height: int) -> tuple[int, int, int, int] | None:
    """Ink box ``(x, y, w, h)`` of the pixels that differ from the top-left background pixel."""
    background = frame[0]
    table = bytes(255 if abs(value - background) > _PROBE_INK_DELTA else 0 for value in range(256))
    blank = bytes((background,)) * width
    top = None
    bottom = left = right = 0
    for y in range(height):
        row = frame[y * width : (y + 1) * width]
        if row == blank:
            continue
        marked = row.translate(table).rstrip(b"\x00")
        if not marked:
            continue
        if top is None:
            top, left = y, width
        bottom = y + 1
        left = min(left, len(marked) - len(marked.lstrip(b"\x00")))
        right = max(right, len(marked))
    if top is None:
        return None
    return left, top, right - left, bottom - top


def _probe(
    script: str, count: int, *, width: int, height: int, workdir: str, options: str = ""
) -> list[tuple[int, int, int, int] | None]:
    """Render ``count`` one-frame events and return each frame's ink box.

    ``options`` is appended to the ``subtitles`` filter exactly as a burn appended it (its
    ``force_style``), so a styled burn is rendered with the style it was burned with.
    """
    fd, path = tempfile.mkstemp(suffix=".ass", dir=workdir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            fd = -1
            handle.write(script)
        raw = _run_ffmpeg_bytes(
            [
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"color=c={_PROBE_BACKGROUND}:s={width}x{height}:r={_PROBE_FPS}:d={(count + 1) / _PROBE_FPS:.3f}",
                "-vf",
                f"subtitles={_escape_ffmpeg_filter_path(path)}{options}",
                "-frames:v",
                str(count),
                "-f",
                "rawvideo",
                "-pix_fmt",
                "gray",
                "pipe:1",
            ]
        )
    except OSError as exc:
        raise _ink_error("the probe frame could not be staged") from exc
    finally:
        if fd >= 0:
            with contextlib.suppress(OSError):
                os.close(fd)
        with contextlib.suppress(OSError):
            os.unlink(path)
    frame_bytes = width * height
    if len(raw) != count * frame_bytes:
        raise _ink_error(f"the probe returned {len(raw) // frame_bytes} of {count} frames")
    return [_ink_box(raw[index * frame_bytes : (index + 1) * frame_bytes], width, height) for index in range(count)]


def _parse_ass_timestamp(value: str) -> float | None:
    match = _ASS_TIME_RE.match(value)
    if not match:
        return None
    hours, minutes, secs, centis = (int(group) for group in match.groups())
    return hours * 3600.0 + minutes * 60.0 + secs + centis / 100.0


def _sample_offsets_for_event(text: str, duration: float) -> tuple[float, ...]:
    """Return relative offsets (seconds) capturing t=0, peak animation extrema, and settled."""
    has_transform = bool(_TRANSFORM_TAG_RE.search(text))
    has_karaoke = bool(_KARAOKE_TAG_RE.search(text))
    has_move = bool(_MOVE_TAG_RE.search(text))
    if not (has_transform or has_karaoke or has_move):
        return (0.0,)

    max_offset = max(0.0, duration - 0.005)
    raw_offsets: list[float] = [0.0]
    for t1_str, t2_str in _TRANSFORM_TAG_RE.findall(text):
        t1 = int(t1_str) / 1000.0
        t2 = int(t2_str) / 1000.0
        raw_offsets.extend((t1, (t1 + t2) / 2.0, t2))
    if has_karaoke:
        cursor = 0.0
        karaoke_mids: list[float] = []
        for cs_str in _KARAOKE_TAG_RE.findall(text):
            step = int(cs_str) / 100.0
            karaoke_mids.append(cursor + step * 0.5)
            cursor += step
        if karaoke_mids:
            raw_offsets.extend((karaoke_mids[0], karaoke_mids[len(karaoke_mids) // 2], karaoke_mids[-1]))
    if has_move:
        raw_offsets.append(max_offset * 0.5)
    settled = max(0.0, duration - 0.02)
    raw_offsets.append(settled)

    clamped = sorted({min(max_offset, max(0.0, round(val, 4))) for val in raw_offsets})
    deduped: list[float] = []
    for val in clamped:
        if not deduped or val - deduped[-1] >= 0.015:
            deduped.append(val)
    return tuple(deduped) if deduped else (0.0,)


def _union_boxes(boxes: Sequence[tuple[int, int, int, int] | None]) -> tuple[int, int, int, int] | None:
    valid = [box for box in boxes if box is not None]
    if not valid:
        return None
    left = min(box[0] for box in valid)
    top = min(box[1] for box in valid)
    right = max(box[0] + box[2] for box in valid)
    bottom = max(box[1] + box[3] for box in valid)
    return left, top, right - left, bottom - top


def _probe_animated(
    header: list[str],
    events: list[list[str]],
    offsets_per_event: Sequence[tuple[float, ...]],
    *,
    width: int,
    height: int,
    workdir: str,
    options: str = "",
) -> list[list[tuple[float, tuple[int, int, int, int] | None]]]:
    """Render all (event, offset) animation extrema samples via bounded FFmpeg passes."""
    per_run = max(1, MAX_FFMPEG_PIPE_BYTES // (width * height))
    # Build sequential virtual timeline entries per event, then batch by frame count.
    event_samples: list[list[tuple[float, tuple[int, int, int, int] | None]]] = [[] for _ in events]

    # Flatten (event_idx, offset) keeping all samples of an event in one batch when possible.
    batch_start_event = 0
    while batch_start_event < len(events):
        batch_events: list[int] = []
        batch_frame_count = 0
        idx = batch_start_event
        while idx < len(events):
            needed = len(offsets_per_event[idx])
            if batch_events and batch_frame_count + needed > per_run:
                break
            batch_events.append(idx)
            batch_frame_count += needed
            idx += 1
        batch_start_event = idx

        lines = list(header)
        cursor = 0.0
        selected_indices: list[tuple[int, float, int]] = []
        for ev_idx in batch_events:
            fields = events[ev_idx]
            start_s = _parse_ass_timestamp(fields[1])
            end_s = _parse_ass_timestamp(fields[2])
            dur = max(0.05, (end_s - start_s) if (start_s is not None and end_s is not None) else 0.2)
            base_t = math.ceil(cursor * _ANIM_PROBE_FPS) / _ANIM_PROBE_FPS
            ev_end = base_t + dur
            lines.append("Dialogue:" + ",".join([fields[0], ass_timestamp(base_t), ass_timestamp(ev_end), *fields[3:]]))
            seen_frames: set[int] = set()
            for offset in offsets_per_event[ev_idx]:
                frame_n = max(0, round((base_t + offset) * _ANIM_PROBE_FPS))
                if frame_n in seen_frames:
                    continue
                seen_frames.add(frame_n)
                selected_indices.append((ev_idx, offset, frame_n))
            cursor = ev_end + 0.04

        if not selected_indices:
            continue
        total_virtual_dur = max(0.1, cursor + 0.04)
        select_expr = "+".join(f"eq(n,{frame_n})" for _, _, frame_n in selected_indices)
        script_text = "\n".join(lines) + "\n"

        fd, path = tempfile.mkstemp(suffix=".ass", dir=workdir)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                fd = -1
                handle.write(script_text)
            raw = _run_ffmpeg_bytes(
                [
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    f"color=c={_PROBE_BACKGROUND}:s={width}x{height}:r={_ANIM_PROBE_FPS}:d={total_virtual_dur:.3f}",
                    "-vf",
                    f"subtitles={_escape_ffmpeg_filter_path(path)}{options},select='{select_expr}'",
                    "-fps_mode",
                    "passthrough",
                    "-f",
                    "rawvideo",
                    "-pix_fmt",
                    "gray",
                    "pipe:1",
                ]
            )
        except OSError as exc:
            raise _ink_error("the probe frame could not be staged") from exc
        finally:
            if fd >= 0:
                with contextlib.suppress(OSError):
                    os.close(fd)
            with contextlib.suppress(OSError):
                os.unlink(path)

        frame_bytes = width * height
        expected_frames = len(selected_indices)
        if len(raw) != expected_frames * frame_bytes:
            raise _ink_error(f"the probe returned {len(raw) // frame_bytes} of {expected_frames} frames")
        for sample_idx, (ev_idx, offset, _frame_n) in enumerate(selected_indices):
            box = _ink_box(raw[sample_idx * frame_bytes : (sample_idx + 1) * frame_bytes], width, height)
            event_samples[ev_idx].append((offset, box))

    return event_samples


def measure_caption_ink_extrema(
    script: str, *, width: int, height: int, workdir: str, options: str = ""
) -> tuple[tuple[tuple[float, tuple[int, int, int, int] | None], ...], ...]:
    """Sample ``t=0``, peak animation extrema, and settled ink boxes per Dialogue event."""
    header, events = _split_events(script)
    offsets_per_event: list[tuple[float, ...]] = []
    for fields in events:
        start_s = _parse_ass_timestamp(fields[1])
        end_s = _parse_ass_timestamp(fields[2])
        dur = max(0.05, (end_s - start_s) if (start_s is not None and end_s is not None) else 0.1)
        offsets_per_event.append(_sample_offsets_for_event(fields[9], dur))

    if all(offsets == (0.0,) for offsets in offsets_per_event):
        per_run = max(1, MAX_FFMPEG_PIPE_BYTES // (width * height))
        boxes: list[tuple[int, int, int, int] | None] = []
        for first in range(0, len(events), per_run):
            count = min(per_run, len(events) - first)
            boxes.extend(
                _probe(
                    _probe_script(header, events, first, count),
                    count,
                    width=width,
                    height=height,
                    workdir=workdir,
                    options=options,
                )
            )
        return tuple(((0.0, box),) for box in boxes)

    samples = _probe_animated(
        header,
        events,
        offsets_per_event,
        width=width,
        height=height,
        workdir=workdir,
        options=options,
    )
    return tuple(tuple(item) for item in samples)


def measure_caption_ink(
    script: str, *, width: int, height: int, workdir: str, options: str = ""
) -> tuple[tuple[int, int, int, int] | None, ...]:
    """Union ink box across ``t=0``, peak animation extrema, and settled frames per event."""
    extrema = measure_caption_ink_extrema(script, width=width, height=height, workdir=workdir, options=options)
    return tuple(_union_boxes([box for _offset, box in event_samples]) for event_samples in extrema)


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
