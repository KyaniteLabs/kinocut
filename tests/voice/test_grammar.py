"""The conversational grammar above direct/parser.py: proposals, refusals (S-set) and corrections."""

from __future__ import annotations

import pytest

from kinocut.conversation import grammar


def read(text: str, **kwargs):
    return grammar.interpret(text, clip_seconds=12, **kwargs)


@pytest.mark.parametrize(
    ("text", "operation", "args"),
    [
        ("remove seconds six through eight", "set_removal", {"seconds": (6.0, 8.0)}),
        ("cut from 0:06 to 0:08", "set_removal", {"seconds": (6.0, 8.0)}),
        ("remove the part from 6 to 8 seconds", "set_removal", {"seconds": (6.0, 8.0)}),
        ("delete between six and eight seconds", "set_removal", {"seconds": (6.0, 8.0)}),
        ("please remove seconds 7 to 9", "set_removal", {"seconds": (7.0, 9.0)}),
        ("remove the first six seconds", "set_removal", {"head_seconds": 6.0}),
        ("remove the last ten seconds", "set_removal", {"tail_seconds": 10.0}),
        ("move the start to 5 seconds", "adjust_removal", {"start": 5.0}),
        ("shorten the start to two seconds", "adjust_removal", {"start": 2.0}),
        ("lengthen the end to nine seconds", "adjust_removal", {"end": 9.0}),
        ("shift the cut two seconds later", "adjust_removal", {"shift": (2.0, True)}),
        ("clear the cut", "clear_removal", {"cut_ref": "that cut"}),
    ],
)
def test_proposals_carry_spoken_seconds(text, operation, args):
    result = read(text)
    assert result.kind == "proposal" and result.operation == operation and result.args == args, text


@pytest.mark.parametrize(
    "text",
    [
        "undo",
        "undo that",
        "redo",
        "stop talking",
        "be quiet",
        "stop playback",
        "pause",
        "help",
        "what can i say",
        "status",
        "use edited times",
    ],
)
def test_control_verbs(text):
    result = read(text)
    assert result.kind == "control" and result.operation in grammar.CONTROL_VERBS, text


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("remove when the dog enters", "unsupported_scope"),  # S1: a described moment
        ("remove that bit", "ambiguous_reference"),  # S11: no selection
        ("remove 10 to 12 edited-time", "ambiguous_junction"),  # S10: edited time in an original-time session
        ("remove 6 and 8 seconds", "ambiguous_junction"),
        ("remove seconds 2 4", "uncertain_numeral"),
        ("remove seconds two four", "uncertain_numeral"),
        ("remove seconds to four", "uncertain_numeral"),
        ("remove 6 to 8", "uncertain_numeral"),  # no unit anywhere
        ("remove 5 seconds", "ambiguous_reference"),  # an amount that fits has no position yet
        ("stop", "ambiguous_reference"),
        ("blorp", "unsupported_scope"),
        ("", "unsupported_scope"),
        ("x" * 401, "unsupported_scope"),
    ],
)
def test_refusals_are_focused_clarifications_with_at_most_three_options(text, reason):
    result = read(text)
    assert result.kind == "clarification" and result.reason_code == reason, text
    assert result.question and len(result.options) <= 3
    assert all(isinstance(option, str) for option in result.options)


def test_scope_boundaries_are_refused_only_when_they_apply():
    # Without an active cut, "also remove ..." has no prior cut to add to: a focused refusal, no proposal.
    assert read("also remove 10 to 12 seconds", has_active_cut=False).reason_code == "unsupported_scope"
    refused = read("also remove 10 to 12 seconds", has_active_cut=True)
    assert refused.kind == "clarification" and refused.reason_code == "unsupported_scope"
    assert "Only one removal" in refused.question
    in_edited_time = read("remove 10 to 12 seconds edited time", time_domain="edited")
    assert in_edited_time.kind == "proposal", "in edited time the controller maps the range and judges the junction"


def test_an_amount_longer_than_the_clip_passes_through_for_an_explicit_rejection():
    result = read("remove twelve no twenty minutes")
    assert result.kind == "proposal" and result.args == {"head_seconds": 1200.0}
    no_length = grammar.interpret("remove twenty minutes")
    assert no_length.kind == "clarification", "without the clip length the surface asks"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("remove seconds six through eight, no wait, seven through nine", {"seconds": (7.0, 9.0)}),
        ("remove seconds six through eight no, seven through nine", {"seconds": (7.0, 9.0)}),
        ("no, remove seconds seven through nine", {"seconds": (7.0, 9.0)}),
        ("remove seconds six through eight actually sorry i mean remove seconds 2 to 3", {"seconds": (2.0, 3.0)}),
    ],
)
def test_self_corrections_keep_only_the_text_after_the_last_marker(text, expected):
    result = read(text)
    assert result.kind == "proposal" and result.args == expected, text


def test_fillers_and_politeness_are_ignored():
    for prefix in ("um, ", "hey kino, ", "okay, ", "can you ", "i'd like to ", "please "):
        assert read(prefix + "remove seconds six through eight").args == {"seconds": (6.0, 8.0)}, prefix


def test_frames_for_snaps_seconds_to_half_open_frames_and_refuses_the_impossible():
    frames = grammar.frames_for({"seconds": (6.0, 8.0)}, fps_num=24, fps_den=1, frame_count=288, active_range=None)
    assert frames == {"range": {"start_frame": 144, "end_frame": 192}}
    impossible = {"fps_num": 24, "fps_den": 1, "frame_count": 288}
    assert grammar.frames_for({"seconds": (8.0, 6.0)}, active_range=None, **impossible) == {}
    assert grammar.frames_for({"shift": (20.0, True)}, active_range=None, **impossible) == {}
    assert grammar.frames_for({"shift": (20.0, True)}, active_range=(144, 192), **impossible) == {}
    moved = grammar.frames_for({"shift": (1.0, True)}, active_range=(144, 192), **impossible)
    assert (moved["start_frame"], moved["end_frame"]) == (168, 216)


def test_grammar_does_not_fork_the_direct_parser():
    """The grammar reuses the shared time atoms, number words and normalization instead of copying them."""
    from kinocut.direct import parser

    assert grammar._TIME is parser._TIME and grammar._NUMBER is parser._NUMBER
    assert grammar._normalize is parser._normalize and grammar._seconds is parser._seconds
