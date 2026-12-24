"""Frame-indexed time rule for voice editing (V01 contract D1).

Every range is half-open ``[start_frame, end_frame)`` in *source frame indices* at the source
frame rate (a ``Fraction``). Spoken seconds map to a frame with ``k = ceil(t*fps - 1/2)``: the
nearest frame boundary, ties going to the earlier frame. Engine seconds are derived from frames
and never authored; nothing here rounds through a float formatter (F-V01-4).

Rejections are explicit codes, never silent clamping: a range beyond the source, a reversed range
or an empty output is refused and the source stays untouched.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from fractions import Fraction

from kinocut.errors import MCPVideoError

RANGE_REJECTION_CODES: frozenset[str] = frozenset(
    {"invalid_range", "range_beyond_source", "empty_output", "source_changed", "unsupported_property"}
)


class RangeRejected(MCPVideoError):
    """A frame range the controller refuses; ``code`` is the observable rejection code."""

    def __init__(self, code: str, message: str) -> None:
        if code not in RANGE_REJECTION_CODES:
            raise ValueError(f"unknown range rejection code: {code}")
        super().__init__(message, error_type="validation_error", code=code)
        self.rejection_code = code


def to_fraction(value: Fraction | int | str | float) -> Fraction:
    """Exact rational from seconds; a float is read by its shortest decimal repr (0.1 -> 1/10)."""
    if isinstance(value, bool):
        raise RangeRejected("invalid_range", "a time must be a number of seconds, not a boolean")
    if isinstance(value, Fraction):
        return value
    if isinstance(value, int):
        return Fraction(value)
    if isinstance(value, float):
        return Fraction(repr(value))
    if isinstance(value, str):
        text = value.strip()
        try:
            if "/" in text:
                numerator, _, denominator = text.partition("/")
                return Fraction(int(numerator.strip()), int(denominator.strip()))
            if ":" in text:  # HH:MM:SS(.fff) / MM:SS(.fff)
                parts = text.split(":")
                seconds = Fraction(parts[-1])
                for part in reversed(parts[:-1]):
                    seconds += int(part) * 60
                return seconds
            return Fraction(text)
        except (ValueError, ZeroDivisionError):
            # a malformed ratio ("2.5/24"), a zero denominator or non-numeric text: the typed refusal, never a bare error
            raise RangeRejected(
                "invalid_range", "a time must be seconds, an integer ratio like 25/1000, or MM:SS"
            ) from None
    raise RangeRejected("invalid_range", f"cannot read {type(value).__name__} as seconds")


def frame_rate(value: Fraction | tuple[int, int] | str) -> Fraction:
    """The source frame rate as an exact ``Fraction``."""
    if isinstance(value, Fraction):
        rate = value
    elif isinstance(value, tuple):
        rate = Fraction(value[0], value[1])
    else:
        rate = to_fraction(value)
    if rate <= 0:
        raise RangeRejected("invalid_range", "frame rate must be positive")
    return rate


def frame_at(seconds: Fraction | int | str | float, fps: Fraction | tuple[int, int] | str) -> int:
    """Frame index for spoken seconds: ``k = ceil(t*fps - 1/2)`` (nearest boundary, ties earlier)."""
    rate = frame_rate(fps)
    scaled = to_fraction(seconds) * rate - Fraction(1, 2)
    return -((-scaled.numerator) // scaled.denominator)  # ceil for a non-integer rational


def frame_to_seconds(frame: int, fps: Fraction | tuple[int, int] | str) -> Fraction:
    """Derived engine seconds for a frame boundary (``frame/fps``), exact."""
    if isinstance(frame, bool) or not isinstance(frame, int) or frame < 0:
        raise RangeRejected("invalid_range", "frame index must be a non-negative integer")
    return Fraction(frame) / frame_rate(fps)


def snap_range(
    start_seconds: Fraction | int | str | float,
    end_seconds: Fraction | int | str | float,
    fps: Fraction | tuple[int, int] | str,
    frame_count: int,
) -> tuple[int, int]:
    """Snap both endpoints independently with the D1 rule, then validate against the source."""
    return validate_range(
        frame_at(start_seconds, fps),
        frame_at(end_seconds, fps),
        frame_count,
    )


def validate_range(start_frame: int, end_frame: int, frame_count: int) -> tuple[int, int]:
    """``0 <= start < end <= frame_count`` and at least one retained frame, else an explicit code."""
    for name, value in (("start_frame", start_frame), ("end_frame", end_frame)):
        if isinstance(value, bool) or not isinstance(value, int):
            raise RangeRejected("invalid_range", f"{name} must be an integer source frame index")
    if start_frame < 0 or end_frame < 0:
        raise RangeRejected("range_beyond_source", "a range may not start before frame 0")
    if end_frame <= start_frame:
        raise RangeRejected("invalid_range", "end_frame must be greater than start_frame")
    if end_frame > frame_count:
        raise RangeRejected(
            "range_beyond_source",
            f"end_frame {end_frame} is beyond the last source frame {frame_count - 1}",
        )
    if start_frame == 0 and end_frame == frame_count:
        raise RangeRejected("empty_output", "removing the whole clip would leave nothing to export")
    return start_frame, end_frame


def merge_ranges(ranges: Iterable[tuple[int, int]], frame_count: int) -> tuple[tuple[int, int], ...]:
    """Sort, validate and merge overlapping *or adjacent* removed ranges into disjoint ones."""
    ordered = sorted(validate_range(start, end, frame_count) for start, end in ranges)
    merged: list[tuple[int, int]] = []
    for start, end in ordered:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    if not merged:
        raise RangeRejected("invalid_range", "at least one removal range is required")
    return tuple(merged)


def kept_ranges(ranges: Sequence[tuple[int, int]], frame_count: int) -> tuple[tuple[int, int], ...]:
    """Invert removed ranges into the kept half-open ranges; empty when nothing would remain."""
    keep: list[tuple[int, int]] = []
    cursor = 0
    for start, end in ranges:
        if start > cursor:
            keep.append((cursor, start))
        cursor = end
    if cursor < frame_count:
        keep.append((cursor, frame_count))
    return tuple(keep)


def removed_frames(ranges: Sequence[tuple[int, int]]) -> int:
    return sum(end - start for start, end in ranges)


__all__ = [
    "RANGE_REJECTION_CODES",
    "RangeRejected",
    "frame_at",
    "frame_rate",
    "frame_to_seconds",
    "kept_ranges",
    "merge_ranges",
    "removed_frames",
    "snap_range",
    "to_fraction",
    "validate_range",
]
