"""D1 time rule (contract): frame-indexed half-open ranges, .5 ties, beyond-source, empty output, 25/30 fps, portrait."""

from __future__ import annotations

from fractions import Fraction

import pytest

from kinocut.conversation.time_ranges import (
    RangeRejected,
    frame_at,
    frame_rate,
    frame_to_seconds,
    kept_ranges,
    merge_ranges,
    snap_range,
    to_fraction,
    validate_range,
)
from kinocut.contracts.conversation import FrameRange, SourceIdentity

PORTRAIT = SourceIdentity(
    sha256="sha256:" + "a" * 64,
    width=1080,
    height=1920,
    fps_num=30,
    fps_den=1,
    frame_count=900,
    vcodec="h264",
    pix_fmt="yuv420p",
    acodec="aac",
    sample_rate=48000,
    channels=2,
    rotation=0,
)
# The V01 fixture profile (landscape 1080p24, 384 frames).
LANDSCAPE = PORTRAIT.model_copy(
    update={"width": 1920, "height": 1080, "fps_num": 24, "frame_count": 384, "rotation": 0}
)


@pytest.mark.parametrize(
    ("seconds", "fps", "expected"),
    [
        (Fraction(0), (24, 1), 0),
        (Fraction(1), (24, 1), 24),  # 1.0 s is a frame boundary
        (Fraction(107, 48), (24, 1), 53),  # exactly 53.5 frames: the tie goes to the earlier frame
        (Fraction(109, 48), (24, 1), 54),  # exactly 54.5 frames -> 54
        (Fraction(53, 24), (24, 1), 53),
        (Fraction(53, 24) + Fraction(1, 480), (24, 1), 53),  # just past a boundary rounds to the nearest
        (Fraction(1), (25, 1), 25),
        (Fraction(1, 2), (25, 1), 12),  # 12.5 frames -> 12
        (Fraction(1), (30, 1), 30),
        (Fraction(1, 2), (30, 1), 15),
        ("2.5", (24, 1), 60),
        ("1:02.5", (24, 1), 1500),  # MM:SS.mmm
        (1.0, (24, 1), 24),
        ("3/4", (24, 1), 18),
    ],
)
def test_frame_at_is_the_nearest_boundary_with_ties_earlier(seconds, fps, expected) -> None:
    assert frame_at(seconds, fps) == expected


def test_exact_half_ties_go_to_the_earlier_frame_at_every_qualified_rate() -> None:
    for fps in ((24, 1), (25, 1), (30, 1)):
        for k in (1, 7, 53, 54, 100):
            tie = Fraction(2 * k + 1, 2) / Fraction(*fps)  # exactly k + 0.5 frames
            assert frame_at(tie, fps) == k, (fps, k)
            assert frame_at(tie - Fraction(1, 10_000), fps) == k
            assert frame_at(tie + Fraction(1, 10_000), fps) == k + 1


def test_frame_to_seconds_is_exact_and_derived_never_formatted() -> None:
    assert frame_to_seconds(53, (24, 1)) == Fraction(53, 24)
    assert frame_to_seconds(0, (30, 1)) == 0
    assert frame_to_seconds(900, (30, 1)) == 30
    with pytest.raises(RangeRejected) as info:
        frame_to_seconds(-1, (24, 1))
    assert info.value.rejection_code == "invalid_range"


@pytest.mark.parametrize("text", ["2.5/24", "1/0", "ab:cd", "abc", "1:2:3:4x"])
def test_a_malformed_time_string_is_the_typed_refusal_never_a_bare_error(text) -> None:
    # review round 1 (N2): a fractional ratio, a zero denominator or non-numeric text refuses as invalid_range
    with pytest.raises(RangeRejected) as info:
        to_fraction(text)
    assert info.value.rejection_code == "invalid_range"
    assert "2.5" not in str(info.value)  # the refused text is not echoed into the public message


def test_snap_range_snaps_both_endpoints_independently() -> None:
    assert snap_range("2.2", "3.2", (24, 1), 384) == (53, 77)
    assert snap_range("2.25", "3.25", (24, 1), 384) == (54, 78)
    assert snap_range("0", "0.5", (30, 1), 900) == (0, 15)
    assert snap_range("1:02.5", "1:03", (24, 1), 1600) == (1500, 1512)


@pytest.mark.parametrize(
    ("start", "end", "code"),
    [
        (-1, 10, "range_beyond_source"),
        (10, 9, "invalid_range"),
        (5, 5, "invalid_range"),
        (0, 385, "range_beyond_source"),
        (0, 384, "empty_output"),
    ],
)
def test_invalid_ranges_are_rejected_with_explicit_codes_and_no_clamping(start, end, code) -> None:
    with pytest.raises(RangeRejected) as info:
        validate_range(start, end, 384)
    assert info.value.rejection_code == code


def test_non_integer_frames_are_rejected() -> None:
    for bad in (1.0, True, "3"):
        with pytest.raises(RangeRejected):
            validate_range(bad, 10, 384)  # type: ignore[arg-type]


def test_merge_ranges_sorts_and_merges_overlapping_or_adjacent() -> None:
    assert merge_ranges([(50, 60), (10, 20), (20, 30), (25, 28)], 384) == ((10, 30), (50, 60))
    assert merge_ranges([(0, 53), (53, 77)], 384) == ((0, 77),)
    with pytest.raises(RangeRejected):
        merge_ranges([], 384)
    with pytest.raises(RangeRejected):
        merge_ranges([(0, 384)], 384)


def test_kept_ranges_invert_the_removal() -> None:
    assert kept_ranges([(53, 77)], 384) == ((0, 53), (77, 384))
    assert kept_ranges([(0, 53)], 384) == ((53, 384),)
    assert kept_ranges([(300, 384)], 384) == ((0, 300),)
    assert kept_ranges([(0, 384)], 384) == ()


def test_portrait_source_obeys_the_same_rule() -> None:
    # 1080x1920 portrait at 30 fps: geometry is irrelevant to the rule, the frame count bounds it.
    assert snap_range("10.0", "10.5", (PORTRAIT.fps_num, PORTRAIT.fps_den), PORTRAIT.frame_count) == (300, 315)
    with pytest.raises(RangeRejected) as info:
        validate_range(890, 901, PORTRAIT.frame_count)
    assert info.value.rejection_code == "range_beyond_source"
    assert PORTRAIT.width < PORTRAIT.height and LANDSCAPE.width > LANDSCAPE.height


def test_frame_rate_helper_accepts_fractions_tuples_and_strings() -> None:
    assert frame_rate(Fraction(24000, 1001)) == Fraction(24000, 1001)
    assert frame_rate((30000, 1001)) == Fraction(30000, 1001)
    assert frame_rate("24") == 24
    with pytest.raises(RangeRejected):
        frame_rate((0, 1))


def test_to_fraction_reads_floats_by_their_decimal_repr() -> None:
    assert to_fraction(0.1) == Fraction(1, 10)
    assert to_fraction("3/4") == Fraction(3, 4)
    assert to_fraction("01:00.5") == Fraction(121, 2)
    assert to_fraction(7) == 7
    with pytest.raises(RangeRejected):
        to_fraction(True)
    with pytest.raises(RangeRejected):
        to_fraction(object())  # type: ignore[arg-type]


def test_frame_range_contract_model_is_half_open_and_typed() -> None:
    assert FrameRange(start_frame=53, end_frame=77).end_frame == 77
    with pytest.raises(ValueError):
        FrameRange(start_frame=77, end_frame=77)
    with pytest.raises(ValueError):
        FrameRange(start_frame=53, end_frame=77, start=0)  # type: ignore[call-arg]  (unknown field)
