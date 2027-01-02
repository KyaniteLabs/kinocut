"""Conversational grammar for voice editing (V03, contract D2/F02/F04): text -> typed operation or clarification.

Built *above* ``kinocut.direct.parser`` (its ``_TIME`` grammar, number words and normalization are
reused, the parser is not forked). The grammar never mutates state: it maps one finalized
utterance to a closed-set proposal, a control verb, or a focused clarification with at most
three options; the controller (V02) validates, journals and commits. Spoken seconds become frames
with the D1 rule; nothing here authors engine seconds.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

from kinocut.conversation.time_ranges import frame_at
from kinocut.direct.parser import _NUMBER, _TIME, _normalize, _seconds

InterpretationKind = Literal["proposal", "control", "clarification"]

# A time atom: a unit time / colon stamp from the shared grammar, or a bare number whose unit
# ("seconds six through eight", "remove 6 to 8 seconds") is carried elsewhere in the clause.
_ATOM = rf"(?:{_TIME}|{_NUMBER})"

CONTROL_VERBS: frozenset[str] = frozenset(
    {
        "undo",
        "redo",
        "stop_talking",
        "stop_playback",
        "use_original_times",
        "use_edited_times",
        "help",
        "status",
    }
)
# Control verbs that never touch the journal, the epoch or a pending edit.
REPORTING_VERBS: frozenset[str] = frozenset(
    {"stop_talking", "stop_playback", "use_original_times", "use_edited_times", "help", "status"}
)

REMOVE_VERB = r"(?:remove|cut|delete|trim|drop|take out|take off|get rid of|chop out|chop off|snip)"
_PLEASE = r"(?:please |kindly )?"
_TAIL = r"(?:\s+please)?\s*[.!]*$"
_CONNECTOR = r"(?:-|\u2013|to|through|thru|until|till|up to)"
RANGE = rf"(?P<a>{_ATOM})\s*(?:{_CONNECTOR})\s*(?P<b>{_ATOM})"
_THING = r"(?:part|section|bit|chunk|piece|segment|stretch)"
_OF_CLIP = r"(?:\s+(?:of\s+)?(?:the\s+)?(?:clip|video|footage|film|take))?"
_UNIT_SUFFIX = r"(?:\s+(?:seconds?|secs?|s))?"
# "remove seconds six through eight" / "cut from 0:06 to 0:08" / "remove the part from 6 to 8 seconds"
_REMOVE_RANGE_RE = re.compile(
    rf"^{_PLEASE}(?:{REMOVE_VERB})\s+(?:the\s+)?(?:{_THING}\s+)?(?:from\s+)?(?:the\s+)?"
    rf"(?:(?:seconds?|secs?)\s+)?{RANGE}{_UNIT_SUFFIX}{_OF_CLIP}{_TAIL}"
)
# "delete between 6 and 8 seconds": "and" is a connector only after "between" (ambiguous junction otherwise).
_REMOVE_BETWEEN_RE = re.compile(
    rf"^{_PLEASE}(?:{REMOVE_VERB})\s+(?:the\s+)?(?:{_THING}\s+)?between\s+(?P<a>{_ATOM})\s+and\s+(?P<b>{_ATOM})"
    rf"{_UNIT_SUFFIX}{_OF_CLIP}{_TAIL}"
)
_REMOVE_FIRST_RE = re.compile(
    rf"^{_PLEASE}(?:{REMOVE_VERB})\s+(?:the\s+)?(?:first|opening|starting)\s+(?P<a>{_ATOM}){_OF_CLIP}{_TAIL}"
)
_REMOVE_LAST_RE = re.compile(
    rf"^{_PLEASE}(?:{REMOVE_VERB})\s+(?:the\s+)?(?:last|closing|ending|final|trailing)\s+(?P<a>{_ATOM}){_OF_CLIP}{_TAIL}"
)
_REMOVE_ONE_RE = re.compile(rf"^{_PLEASE}(?:{REMOVE_VERB})\s+(?:the\s+)?(?P<a>{_ATOM}){_OF_CLIP}{_TAIL}")
_CLEAR_RE = re.compile(
    rf"^{_PLEASE}(?:clear|remove|delete|cancel|forget|drop|undo|never mind|nevermind)\s+(?:the\s+|that\s+|my\s+)?"
    rf"(?:cut|removal|edit|change|deletion){_TAIL}"
)
_ADJUST_START_RES = (
    re.compile(
        rf"^{_PLEASE}(?:move|start|set|put|bring|shorten|trim)\s+(?:the\s+)?(?:cut(?:'s)?\s+)?(?:start|beginning|in point|in-point)"
        rf"(?:\s+of\s+(?:the|that)\s+cut)?\s+(?:to|at|back to|forward to)\s+(?P<a>{_ATOM}){_TAIL}"
    ),
    re.compile(rf"^{_PLEASE}(?:start|begin)\s+(?:the\s+|that\s+)?cut\s+(?:at|from)\s+(?P<a>{_ATOM}){_TAIL}"),
)
_ADJUST_END_RES = (
    re.compile(
        rf"^{_PLEASE}(?:move|end|set|put|bring|extend|stretch|lengthen)\s+(?:the\s+)?(?:cut(?:'s)?\s+)?"
        rf"(?:end|ending|out point|out-point)(?:\s+of\s+(?:the|that)\s+cut)?\s+(?:to|at|out to|back to)\s+(?P<a>{_ATOM}){_TAIL}"
    ),
    re.compile(rf"^{_PLEASE}(?:end|finish)\s+(?:the\s+|that\s+)?cut\s+(?:at\s+)?(?P<a>{_ATOM}){_TAIL}"),
    re.compile(rf"^{_PLEASE}(?:extend|stretch)\s+(?:the\s+|that\s+)?cut\s+(?:to|out to|by)\s+(?P<a>{_ATOM}){_TAIL}"),
)
_SHIFT_RE = re.compile(
    rf"^{_PLEASE}(?:shift|move|nudge|slide)\s+(?:the\s+|that\s+)?(?:cut|removal)\s+(?P<a>{_ATOM})\s+"
    rf"(?P<dir>later|forward|earlier|back|backwards|backward){_TAIL}"
)
_CUT_LABEL_RE = re.compile(r"\bcut\s+(one|two|three|four|five|six|seven|eight|nine|ten|\d{1,2})\b")
_LABELS = ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")
_FILLER_RE = re.compile(
    r"^(?:(?:can|could|would) you |please |kindly |i want to |i would like to |i'd like to |let's |lets |"
    r"go ahead and |okay, |ok, |ok |um, |uh, |hey kino, |kino, )+"
)
# A removal *request* starts with the verb; the noun "cut" in "move the cut" is not a removal.
_LEADING_REMOVE_RE = re.compile(rf"^{_PLEASE}(?:{REMOVE_VERB})\b")

_CONTROL_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            rf"^{_PLEASE}(?:undo|revert)(?:\s+(?:that|it|the\s+(?:last\s+)?(?:cut|edit|change|removal)))?{_TAIL}"
        ),
        "undo",
    ),
    (re.compile(rf"^{_PLEASE}redo(?:\s+(?:that|it))?{_TAIL}"), "redo"),
    (
        re.compile(
            r"^(?:stop talking|be quiet|quiet|quiet please|shut up|silence|hush|stop speaking|stop reading|"
            r"mute yourself|stop responding)(?: please)?\s*[.!]*$"
        ),
        "stop_talking",
    ),
    (
        re.compile(
            r"^(?:stop|halt)\s+(?:the\s+)?(?:playback|preview|video|audio|playing|the sound)(?: please)?\s*[.!]*$"
        ),
        "stop_playback",
    ),
    (re.compile(r"^pause(?: please)?\s*[.!]*$"), "stop_playback"),
    (
        re.compile(r"^(?:help|what can i say|what can you do|commands|show commands|options)(?: please)?\s*[.!]*$"),
        "help",
    ),
    (
        re.compile(
            r"^(?:status|what(?:'s| is) (?:the )?(?:cut|status|state|edit)|where are we|what did i (?:cut|remove)|"
            r"tell me (?:the|about the) (?:cut|edit))(?: please)?\s*[.!]*$"
        ),
        "status",
    ),
    (
        re.compile(
            r"^(?:use|switch to|show|keep)\s+(?:the\s+)?(?:original|source|unedited)(?:\s+video)?\s*times?(?: please)?\s*[.!]*$"
        ),
        "use_original_times",
    ),
    (
        re.compile(
            r"^(?:use|switch to|show)\s+(?:the\s+)?(?:edited|new|output)(?:\s+video)?\s*times?(?: please)?\s*[.!]*$"
        ),
        "use_edited_times",
    ),
)

# Scope boundaries (S1, S2, S10-S12): refused with a focused clarification, state preserved.
_SEMANTIC_RE = re.compile(
    r"\b(?:when|whenever|where|wherever|every time|each time|any time|the (?:moment|part|section|bit) (?:where|that|when)|"
    r"(?:where|that)\s+(?:i|he|she|they|we|you|it|the|there)\b|"
    r"(?:parts?|bits|sections?|moments?)\s+(?:where|that|when|with)\b|"
    r"(?:because|since|after|before|until)\s+(?:i|he|she|they|we|you|it|the|there)\b)"
)
_SECOND_CUT_RE = re.compile(r"\b(?:also|and also|plus|then also|as well|additionally|another|second|add|one more)\b")
_DEICTIC_RE = re.compile(rf"^{_PLEASE}(?:{REMOVE_VERB})\s+(?:that|this|those|these|it)\b")
_CORRECTION_RE = re.compile(
    r"\b(?:no wait|no,? wait|wait,? no|sorry|actually|i mean|scratch that|no,? forget that|correction|rather)\b"
    r"|\bno,?(?=\s+\S)"
)
# An explicit edited-time mention while the session speaks original time (S10): a range there can
# straddle a junction of the original clip, so the surface asks instead of guessing.
_EDITED_TIME_RE = re.compile(
    r"\b(?:edited|output|new)\s*[- ]?(?:times?|timeline|clip|cut)\b|\bedited-time\b|\bon\s+the\s+edit\b"
)
_UNCERTAIN_TWO_TO_RE = re.compile(rf"\b(?:seconds?|secs?)\s+(?:to|too|two|2)\s+{_ATOM}")
_BARE_RANGE_RE = re.compile(r"\b(?P<a>\d+(?:\.\d+)?)\s+(?P<b>\d+(?:\.\d+)?)\b")
# Two adjacent ones-words ("two four") are ambiguous before the shared grammar composes them: the
# ASR may have lost a connector ("two to four") or the speaker said a compound ("twenty four").
# The shared normalizer adds adjacent number words (so "two four" would read as 6); the surface asks.
_ONES_WORD = r"(?:one|two|three|four|five|six|seven|eight|nine)"
_TWO_ONES_RE = re.compile(rf"\b{_ONES_WORD}[ -]+{_ONES_WORD}\b")
_UNIT_RE = re.compile(r"\b(?:seconds?|secs?|s|minutes?|mins?|hours?|hrs?)\b|\d:\d{2}")

HELP_LINE = (
    "Say a range to remove (remove seconds six through eight), adjust it (move the start to 5 seconds), "
    "or say undo, redo, status or help."
)


@dataclass(frozen=True)
class Interpretation:
    """What one finalized utterance means: a typed proposal, a control verb, or a focused clarification."""

    kind: InterpretationKind
    operation: str | None = None  # proposal operation or control verb
    args: dict = field(default_factory=dict)  # seconds/cut_ref for a proposal (frames are derived later)
    reason_code: str | None = None
    question: str | None = None
    options: tuple[str, ...] = ()
    consumed_text: str = ""  # the normalized text the interpretation was read from


def _after_correction(text: str) -> tuple[str, str]:
    """Keep what follows the last self-correction marker, plus the verb prefix before the first number."""
    matches = list(_CORRECTION_RE.finditer(text))
    if not matches:
        return text, ""
    head = text[: matches[-1].start()]
    tail = text[matches[-1].end() :].strip(" ,.!;")
    prefix = re.split(r"\d", head, maxsplit=1)[0].strip()
    return tail, prefix


def _has_unit(text: str) -> bool:
    return bool(_UNIT_RE.search(text))


def _to_seconds(token: str) -> float:
    """A unit time or colon stamp through the shared grammar; a bare number is seconds (the clause named the unit)."""
    token = token.strip()
    if ":" in token or re.search(r"[a-z]", token):
        return _seconds(token)
    return float(token)


_UNIT_OF_RE = re.compile(r"[a-z]+")


def _range_seconds(a: str, b: str) -> tuple[float, float]:
    """Both endpoints in seconds; a bare endpoint inherits the other endpoint's unit ("12 to 20 minutes")."""
    a, b = a.strip(), b.strip()
    if not re.search(r"[a-z:]", a) and re.search(r"[a-z]", b):
        a = f"{a} {_UNIT_OF_RE.search(b).group()}"  # type: ignore[union-attr]
    elif not re.search(r"[a-z:]", b) and re.search(r"[a-z]", a):
        b = f"{b} {_UNIT_OF_RE.search(a).group()}"  # type: ignore[union-attr]
    return _to_seconds(a), _to_seconds(b)


def _cut_ref(text: str) -> str | None:
    match = _CUT_LABEL_RE.search(text)
    if match:
        word = match.group(1)
        if word.isdigit():
            return f"cut {int(word)}"
        return f"cut {word}"
    if re.search(r"\b(?:that|this|the)\s+(?:cut|removal)\b", text):
        return "that cut"
    return None


def _clarification(reason: str, question: str, *options: str) -> Interpretation:
    return Interpretation(kind="clarification", reason_code=reason, question=question, options=options[:3])


def _seconds_proposal(text: str, args: dict, *, edited: bool = False) -> Interpretation:
    if edited:
        return _clarification(
            "ambiguous_junction",
            "A range in edited time can straddle two parts of the original clip. Say the seconds of the original, like remove seconds ten to twelve.",
            "remove seconds ten to twelve",
        )
    return Interpretation(kind="proposal", operation="set_removal", args=args, consumed_text=text)


def _uncertain_unit(example: str) -> Interpretation:
    return _clarification(
        "uncertain_numeral", f"Seconds, frames or something else? Say the unit, like {example}.", example
    )


def _prepared(text: str) -> str:
    """Normalized text with fillers dropped and a self-correction resolved (verb re-attached)."""
    normalized, _ = _normalize(text or "")
    normalized = _FILLER_RE.sub("", normalized).strip()
    tail, prefix = _after_correction(normalized)
    if tail != normalized:
        normalized = tail
        if prefix and not _LEADING_REMOVE_RE.match(tail) and _LEADING_REMOVE_RE.match(prefix):
            normalized = f"{prefix} {tail}".strip()
    return normalized


def interpret(
    text: str,
    *,
    has_active_cut: bool = False,
    clip_seconds: float | None = None,
    time_domain: str = "original",
) -> Interpretation:
    """Map one finalized utterance to a proposal, a control verb or a clarification (no state change).

    Proposals carry spoken seconds; the controller-facing frames are derived with ``frames_for``.
    A range beyond the source is passed through as a proposal so the controller rejects it with
    an observable code and the state preserved. ``clip_seconds`` only decides whether a bare amount
    ("remove twenty minutes") can fit anywhere in the clip; without it the surface asks.
    """
    normalized = _prepared(text)
    if not normalized:
        return _clarification("unsupported_scope", "I did not catch a command. " + HELP_LINE)
    if len(normalized) > 400:
        return _clarification("unsupported_scope", "That is too much to act on at once. " + HELP_LINE)

    for pattern, verb in _CONTROL_PATTERNS:
        if pattern.match(normalized):
            return Interpretation(kind="control", operation=verb, consumed_text=normalized)
    if re.match(rf"^{_PLEASE}stop{_TAIL}", normalized):
        return _clarification("ambiguous_reference", "Stop what, exactly?", "stop talking", "stop playback")
    if _CLEAR_RE.match(normalized):
        return Interpretation(
            kind="proposal", operation="clear_removal", args={"cut_ref": _cut_ref(normalized)}, consumed_text=normalized
        )

    edited_mention = bool(_EDITED_TIME_RE.search(normalized))
    if edited_mention:
        normalized = _EDITED_TIME_RE.sub("", normalized).strip()
    # In edited time the controller maps the range and judges the junction itself.
    edited = edited_mention and time_domain == "original"

    # S1: a described moment is refused before any range is read.
    if _SEMANTIC_RE.search(normalized) and _LEADING_REMOVE_RE.match(normalized):
        return _clarification(
            "unsupported_scope",
            "I can remove a time range, not a described moment. Say the seconds to remove, like remove seconds six through eight.",
            "remove seconds six through eight",
        )
    # S2: a second independent cut while one is active is refused with the state preserved.
    if has_active_cut and _SECOND_CUT_RE.search(normalized) and re.search(rf"\b(?:{REMOVE_VERB})\b", normalized):
        return _clarification(
            "unsupported_scope",
            "Only one removal can be active at a time. Say adjust the cut, or undo first.",
            "undo",
            "move the end",
        )
    # S11: "remove that bit" with no selection.
    if _DEICTIC_RE.search(normalized):
        return _clarification(
            "ambiguous_reference",
            "Which seconds do you mean? Say the range, like seconds six through eight.",
            "seconds six through eight",
        )
    removal = _read_removal(normalized, edited=edited, clip_seconds=clip_seconds, raw_text=text or "")
    if removal is not None:
        return removal
    adjustment = _read_adjustment(normalized)
    if adjustment is not None:
        return adjustment
    return _clarification("unsupported_scope", "That is outside voice editing in this build. " + HELP_LINE)


def _read_removal(normalized: str, *, edited: bool, clip_seconds: float | None, raw_text: str) -> Interpretation | None:
    """A removal request read from normalized text; None when the words are not a removal request."""
    # F-V01-5: an interior removal in one utterance.
    match = _REMOVE_RANGE_RE.match(normalized) or _REMOVE_BETWEEN_RE.match(normalized)
    if match:
        if edited:
            return _seconds_proposal(normalized, {}, edited=True)
        if not _has_unit(match.group(0)):
            return _uncertain_unit("remove seconds six through eight")
        return _seconds_proposal(normalized, {"seconds": _range_seconds(match.group("a"), match.group("b"))})
    # "seconds two four": the connector is missing and the shared normalizer would compose the two
    # number words into one number, so the question is asked on the raw words first.
    if _LEADING_REMOVE_RE.match(re.sub(_FILLER_RE, "", raw_text.lower())) and _TWO_ONES_RE.search(raw_text):
        return _clarification(
            "uncertain_numeral",
            "Did you mean a range, like seconds two to four, or one number, like twenty four seconds? Say it with the connector.",
            "remove seconds two to four",
            "remove 24 seconds",
        )
    # "remove 6 and 8 seconds": two numbers joined by "and" without "between" is an ambiguous junction.
    if re.match(rf"^{_PLEASE}(?:{REMOVE_VERB})\s+(?:the\s+)?{_ATOM}\s+and\s+{_ATOM}", normalized):
        return _clarification(
            "ambiguous_junction",
            "Did you mean one range, seconds six to eight, or two separate cuts? Say the range with 'to'.",
            "remove seconds six to eight",
        )
    for pattern, key, example in (
        (_REMOVE_FIRST_RE, "head_seconds", "remove the first six seconds"),
        (_REMOVE_LAST_RE, "tail_seconds", "remove the last ten seconds"),
    ):
        match = pattern.match(normalized)
        if match:
            if edited:
                return _seconds_proposal(normalized, {}, edited=True)
            if not _has_unit(match.group(0)):
                return _uncertain_unit(example)
            return _seconds_proposal(normalized, {key: _to_seconds(match.group("a"))})
    if _UNCERTAIN_TWO_TO_RE.search(normalized):
        return _clarification(
            "uncertain_numeral",
            'Did you mean "seconds two to ..." or a range that starts somewhere else? Say both numbers.',
            "seconds two to four",
        )
    match = _REMOVE_ONE_RE.match(normalized)
    if match:
        if not _has_unit(match.group(0)):
            return _uncertain_unit("remove the first six seconds")
        if edited:
            return _seconds_proposal(normalized, {}, edited=True)
        amount = _to_seconds(match.group("a"))
        # S12: an amount longer than the whole clip is beyond the source wherever it starts; the
        # controller says so with a code. An amount that fits has no position yet, so the surface asks.
        if clip_seconds is not None and amount >= clip_seconds:
            return _seconds_proposal(normalized, {"head_seconds": amount})
        return _clarification(
            "ambiguous_reference",
            "From where? Say the first or the last, like remove the first six seconds.",
            "remove the first six seconds",
            "remove the last six seconds",
        )
    if _BARE_RANGE_RE.search(normalized) and _LEADING_REMOVE_RE.match(normalized):
        return _uncertain_unit("remove seconds six through eight")
    if _LEADING_REMOVE_RE.match(normalized):
        return _clarification("unsupported_scope", "I could not find a time range in that. " + HELP_LINE)
    return None


def _read_adjustment(normalized: str) -> Interpretation | None:
    """A cut adjustment (move or shorten an end, shift the cut); None when the words are not one."""
    for patterns, side, example in (
        (_ADJUST_START_RES, "start", "move the start to five seconds"),
        (_ADJUST_END_RES, "end", "move the end to eight seconds"),
    ):
        for pattern in patterns:
            match = pattern.match(normalized)
            if match:
                if not _has_unit(match.group("a")):
                    return _uncertain_unit(example)
                args: dict = {side: _to_seconds(match.group("a"))}
                if _cut_ref(normalized):
                    args["cut_ref"] = _cut_ref(normalized)
                return Interpretation(kind="proposal", operation="adjust_removal", args=args, consumed_text=normalized)
    match = _SHIFT_RE.match(normalized)
    if match:
        if not _has_unit(match.group("a")):
            return _uncertain_unit("shift the cut two seconds later")
        return Interpretation(
            kind="proposal",
            operation="adjust_removal",
            args={"shift": (_to_seconds(match.group("a")), match.group("dir") in {"later", "forward"})},
            consumed_text=normalized,
        )
    if re.search(r"\b(?:make it|the cut)\s+(?:longer|shorter)\b", normalized):
        return _clarification(
            "ambiguous_reference", "Extend the end, or move the start?", "move the end", "move the start"
        )
    if re.search(r"\b(?:cut|removal|edit|it)\b", normalized) and re.search(
        r"\b(?:longer|shorter|extend|start|end|move|shift)\b", normalized
    ):
        return _clarification(
            "unsupported_scope",
            "Say which end and where, like move the end to eight seconds.",
            "move the end to eight seconds",
        )
    return None


def frames_for(
    args: dict, *, fps_num: int, fps_den: int, frame_count: int, active_range: tuple[int, int] | None
) -> dict:
    """Turn grammar seconds into the controller's frame arguments (D1 snap); empty when no valid range exists."""
    fps = (fps_num, fps_den)
    out: dict = {}
    if "seconds" in args:
        start, end = args["seconds"]
        start_frame, end_frame = frame_at(start, fps), frame_at(end, fps)
        if start_frame >= end_frame:
            return {}
        out["range"] = {"start_frame": start_frame, "end_frame": end_frame}
    elif "head_seconds" in args:
        out["range"] = {"start_frame": 0, "end_frame": frame_at(args["head_seconds"], fps)}
    elif "tail_seconds" in args:
        # A tail longer than the clip removes everything: the controller refuses it with empty_output.
        out["range"] = {
            "start_frame": max(0, frame_count - frame_at(args["tail_seconds"], fps)),
            "end_frame": frame_count,
        }
    elif "shift" in args:
        if active_range is None:
            return {}
        delta, later = args["shift"]
        amount = frame_at(delta, fps) - frame_at(0, fps)
        signed = amount if later else -amount
        start, end = active_range[0] + signed, active_range[1] + signed
        if start < 0 or end > frame_count:
            return {}
        out["start_frame"], out["end_frame"] = start, end
    else:
        for side in ("start", "end"):
            if side in args:
                out[f"{side}_frame"] = frame_at(args[side], fps)
    if "cut_ref" in args:
        out["cut_ref"] = args["cut_ref"]
    return out


__all__ = [
    "CONTROL_VERBS",
    "HELP_LINE",
    "REPORTING_VERBS",
    "Interpretation",
    "frames_for",
    "interpret",
]
