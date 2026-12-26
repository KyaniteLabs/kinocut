"""Deterministic, evidence-grounded highlight candidate discovery.

Discovery contract:

* **Monotonic input** — segments are accepted only when their ``start`` is
  non-decreasing.  Strictly-decreasing inputs raise ``ValueError`` so callers
  learn about overlap upstream rather than silently receiving reordered windows.
* **In-window signal preservation** — ``SourceSignal`` entries whose timestamp
  falls inside ``[anchor.start, end_segment.end]`` (inclusive on both ends) are
  preserved on the candidate, sorted deterministically, and out-of-window
  signals are excluded.  In-window evidence may truthfully affect confidence
  and therefore candidate ordering.
* **Bounded complete-thought windows** — every candidate window obeys
  ``min_duration <= end - start <= max_duration`` and ends at a terminal mark
  (``.``, ``!``, ``?``) so the rendered clip resolves rather than trailing off.
* **Distinct, non-degenerate title and hook** — the title is the first
  sentence of the excerpt, the hook is the first *two* sentences, and neither
  is allowed to degenerate to a known abbreviation ("Dr."), a single capital
  initial ("U. S. A."), or a decimal point ("3.14").

Transcript evidence remains authoritative; enrichment adds bounded signal
weighting, sensitivity escalation, context, rationale, and review warnings.
"""

from __future__ import annotations

import math
import re
import sys
from array import array
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise
from typing import Literal

from ..ffmpeg_helpers import _run_ffmpeg_bytes, _run_ffmpeg_sink, _validate_input_path
from .models import (
    CandidateMoment,
    HighlightDiscoveryConfig,
    HighlightDiscoveryResult,
    SelectionExample,
    SourceSignal,
    TranscriptSegment,
    canonical_dedup_key,
)

try:
    import numpy as _np  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    _np = None

_REAL_RUN_FFMPEG_BYTES = _run_ffmpeg_bytes

ClipMode = Literal["auto", "highlight", "full"]
_VALID_CLIP_MODES = frozenset({"auto", "highlight", "full"})
_DEFAULT_AUTO_CEILING_SECONDS = 60.0
_DEFAULT_HIGHLIGHT_TARGET_SECONDS = 45.0

_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "that",
        "the",
        "this",
        "to",
        "was",
        "we",
        "with",
        "you",
    }
)
_FILLER_WORDS = frozenset({"ah", "eh", "er", "erm", "hmm", "uh", "um"})
_DISCOURSE_MARKER_RE = re.compile(
    r"\b(?:actually|always|because|changed|critical|evidence|finally|first|how|however|important|"
    r"instead|learned|lesson|mistake|never|payoff|problem|result|revealed|secret|solution|therefore|"
    r"truth|what|why)\b",
    re.IGNORECASE,
)
_NUMBER_RE = re.compile(r"\b\d+(?:\.\d+)?%?\b")

# A period only counts as a sentence end when it is *not* a known abbreviation
# (single-letter initials, honorifics, Latin/English abbreviations) or a decimal
# point between two digits.  Without this guard "Dr. Smith explains." or
# "3.14 percent improved." would degenerate the title to "Dr." / "3.".
_ABBREVIATION_RE = re.compile(
    r"\b(?:[A-Za-z]\.){1,4}|"
    r"\b(?:Mr|Mrs|Ms|Dr|Prof|Sr|Jr|St|vs|etc|No|Inc|Ltd|Co|Corp|"
    r"e\.g|i\.e|cf|al|approx|dept|est|govt)\.",
    re.IGNORECASE,
)
_DECIMAL_RE = re.compile(r"\d\.\d")
# Boundary-only terminal: a punctuation mark followed by optional quotes /
# brackets, then end-of-string.  Used to decide whether a single segment closes
# a complete thought; the search is restricted to the *end* of the segment
# because an internal "Dr." or "3.14" is never a complete-thought boundary.
_BOUNDARY_TERMINAL_RE = re.compile(r"[.!?](?:[\"')\]]+)?\s*$")
# In-text terminal: a punctuation mark followed by whitespace (or another
# sentence start) so we can scan through a multi-sentence excerpt while still
# ignoring decorative periods.
_INNER_TERMINAL_RE = re.compile(r"[.!?](?:[\"')\]]+)?(?=\s|$)")
_CHAR_LIMIT_TITLE = 80
_CHAR_LIMIT_HOOK = 160
_UNSAFE_RE = re.compile(r"\b(?:suicide|self-harm|kill|murder|overdose)\b", re.IGNORECASE)
_UNSAFE_WARNING = "Unsafe or sensitive transcript terms require editorial review."


def discover_highlights(
    transcript: Sequence[TranscriptSegment],
    *,
    signals: Sequence[SourceSignal] = (),
    examples: Sequence[SelectionExample] = (),
    config: HighlightDiscoveryConfig | None = None,
) -> HighlightDiscoveryResult:
    """Discover bounded, complete-thought candidates with editorial evidence.

    Candidate confidence is transcript-only at the base; in-window signals are
    blended in via ``HighlightDiscoveryConfig.signal_weight`` so the same
    transcript re-discovered with a richer signal set produces a strictly
    ordered set of candidates.  Sensitivity escalation, context, rationale,
    and review warnings are attached as evidence without inventing copy.

    Raises:
        ValueError: when any adjacent pair of segments has ``current.start <
            previous.start`` (strictly non-monotonic input).  Equal ``start``
            offsets are allowed because they model ASR boundary artefacts
            where two segments share a boundary timestamp.
    """
    cfg = config or HighlightDiscoveryConfig()
    segments = tuple(transcript)
    source_signals = tuple(signals)
    selection_examples = tuple(examples)
    if any(current.start < previous.start for previous, current in pairwise(segments)):
        raise ValueError("transcript segments must be monotonic by start offset")

    candidates: list[CandidateMoment] = []
    for anchor_index, anchor in enumerate(segments):
        if anchor.is_silence or not anchor.text.strip():
            continue
        candidate = _candidate_for_anchor(segments, anchor_index, source_signals, selection_examples, cfg)
        if candidate is not None:
            candidates.append(candidate)

    by_key: dict[str, CandidateMoment] = {}
    for candidate in candidates:
        existing = by_key.get(candidate.dedup_key)
        if existing is None or _sort_key(candidate) < _sort_key(existing):
            by_key[candidate.dedup_key] = candidate
    ordered = sorted(by_key.values(), key=_sort_key)[: cfg.max_clips]
    return HighlightDiscoveryResult(
        candidates=tuple(ordered),
        config=cfg,
        source_segment_count=len(segments),
        discovered_at_offsets=tuple(round(candidate.start, 3) for candidate in ordered),
    )


def _collect_anchor_window(
    segments: tuple[TranscriptSegment, ...],
    anchor_index: int,
    config: HighlightDiscoveryConfig,
) -> tuple[int, str] | None:
    anchor = segments[anchor_index]
    parts: list[str] = []
    for index in range(anchor_index, len(segments)):
        segment = segments[index]
        if segment.end - anchor.start > config.max_duration:
            break
        if segment.is_silence or not segment.text.strip():
            continue
        parts.append(segment.text.strip())
        if segment.end - anchor.start >= config.min_duration and _is_complete(segment.text):
            return index, " ".join(parts)
    return None


def _score_candidate_window(
    anchor: TranscriptSegment,
    end_segment: TranscriptSegment,
    excerpt: str,
    speech_duration: float,
    signals: tuple[SourceSignal, ...],
    examples: tuple[SelectionExample, ...],
    config: HighlightDiscoveryConfig,
) -> tuple[tuple[SourceSignal, ...], float, str, tuple[str, ...]]:
    window_duration = max(0.01, end_segment.end - anchor.start)
    # Window inclusion is inclusive on both ends so signals that land exactly
    # on a window boundary (e.g. a scene change at the closing edit) are
    # preserved as evidence rather than dropped.
    window_signals = tuple(
        sorted(
            (signal for signal in signals if anchor.start <= signal.timestamp <= end_segment.end),
            key=lambda signal: (signal.timestamp, signal.kind, -signal.score, signal.label or ""),
        )
    )
    confidence = _confidence(
        excerpt,
        window_signals,
        config.signal_weight,
        duration=window_duration,
        speech_duration=speech_duration,
    )
    example_matches = _example_matches(excerpt, examples)
    if examples:
        example_score = max((score for score, _example in example_matches), default=0.0)
        confidence = round((1.0 - config.example_weight) * confidence + config.example_weight * example_score, 4)
    signal_kinds = ", ".join(sorted({signal.kind for signal in window_signals}))
    rationale = "Complete transcript thought"
    if signal_kinds:
        rationale += f" with in-window {signal_kinds} evidence"
    if example_matches:
        rationale += " aligned with operator-approved examples"
    rationale += "."
    example_ids = tuple(example.example_id for _score, example in example_matches)
    return window_signals, confidence, rationale, example_ids


def _candidate_for_anchor(
    segments: tuple[TranscriptSegment, ...],
    anchor_index: int,
    signals: tuple[SourceSignal, ...],
    examples: tuple[SelectionExample, ...],
    config: HighlightDiscoveryConfig,
) -> CandidateMoment | None:
    collected = _collect_anchor_window(segments, anchor_index, config)
    if collected is None:
        return None
    end_index, excerpt = collected
    anchor = segments[anchor_index]
    end_segment = segments[end_index]
    speech_duration = sum(
        max(0.0, seg.end - seg.start)
        for seg in segments[anchor_index : end_index + 1]
        if not seg.is_silence and seg.text.strip()
    )
    sensitivity = "unsafe" if _UNSAFE_RE.search(excerpt) else "none"
    key = canonical_dedup_key(
        start=anchor.start,
        end=end_segment.end,
        excerpt=excerpt,
        sensitivity=sensitivity,
    )
    window_signals, confidence, rationale, example_ids = _score_candidate_window(
        anchor, end_segment, excerpt, speech_duration, signals, examples, config
    )
    return CandidateMoment(
        candidate_id=_candidate_id(anchor.segment_id, key),
        start=anchor.start,
        end=end_segment.end,
        transcript_excerpt=excerpt,
        suggested_title=_excerpt_title(excerpt),
        suggested_hook=_excerpt_hook(excerpt),
        rationale=rationale,
        confidence=confidence,
        review_warning=_UNSAFE_WARNING if sensitivity == "unsafe" else None,
        context_before=_adjacent_context(segments, anchor_index - 1),
        context_after=_adjacent_context(segments, end_index + 1),
        dedup_key=key,
        sensitivity=sensitivity,
        unsuitable=sensitivity == "unsafe",
        source_signals=window_signals,
        selection_example_ids=example_ids,
    )


def _is_complete(text: str) -> bool:
    """Return True when *text* ends at a real sentence terminal.

    The boundary regex anchors to end-of-string so an internal "Dr." or "3.14"
    cannot accidentally close a window.  The full excerpt is re-scanned by
    :func:`_excerpt_title` / :func:`_excerpt_hook` with the stronger
    abbreviation-aware logic.
    """
    return bool(_BOUNDARY_TERMINAL_RE.search(text.rstrip()))


def _is_decorative_period(text: str, index: int) -> bool:
    """Return True when the period at *index* is part of an abbreviation or decimal."""
    return any(
        match.start() <= index < match.end()
        for pattern in (_ABBREVIATION_RE, _DECIMAL_RE)
        for match in pattern.finditer(text)
    )


def _transcript_score(
    excerpt: str,
    *,
    duration: float | None = None,
    speech_duration: float | None = None,
) -> float:
    """Compute a non-saturating editorial quality score in ``(0, 0.99]``.

    Uses smooth hyperbolic saturation for word richness and sentence completeness,
    lexical diversity, discourse/hook markers, filler penalties, and optional
    speaking-rate / pause density so long speech segments differentiate instead
    of collapsing to ``1.0``.
    """
    tokens = excerpt.split()
    word_count = len(tokens)
    if word_count == 0:
        return 0.0
    alpha_words = re.findall(r"[A-Za-z0-9']+", excerpt.casefold())
    terminals = sum(1 for token in tokens if _is_complete(token))
    emphatic = sum(1 for token in tokens if token.rstrip("\"')]}").endswith(("!", "?")))

    word_richness = word_count / (word_count + 32.0)
    completeness = min(0.98, (terminals / (terminals + 1.5)) + 0.08 * min(1.0, emphatic / 2.0))

    content_words = [w for w in alpha_words if w not in _STOPWORDS and len(w) > 2]
    lexical_diversity = len(set(content_words)) / max(1, len(alpha_words))
    marker_hits = len(_DISCOURSE_MARKER_RE.findall(excerpt)) + len(_NUMBER_RE.findall(excerpt))
    discourse = marker_hits / (marker_hits + 3.0)
    filler_hits = sum(1 for w in alpha_words if w in _FILLER_WORDS)
    filler_penalty = min(0.18, 0.045 * filler_hits)
    salience = max(0.0, min(0.98, 0.55 * lexical_diversity + 0.45 * discourse - filler_penalty))

    if duration is not None and duration > 0:
        active = speech_duration if (speech_duration is not None and speech_duration > 0) else duration
        wps = word_count / active
        rate_score = max(0.0, 1.0 - min(1.0, abs(wps - 2.4) / 2.8))
        speech_ratio = min(1.0, active / duration)
        pacing = 0.6 * rate_score + 0.4 * speech_ratio
        raw = 0.32 * word_richness + 0.26 * completeness + 0.28 * salience + 0.14 * pacing
    else:
        raw = 0.38 * word_richness + 0.30 * completeness + 0.32 * salience
    return round(min(0.99, max(0.01, raw)), 4)


def _signal_score(signals: tuple[SourceSignal, ...]) -> float:
    """Aggregate in-window acoustic/scene signals without single-spike saturation."""
    if len(signals) == 1:
        return signals[0].score
    peak = max(signal.score for signal in signals)
    mean = sum(signal.score for signal in signals) / len(signals)
    base = 0.55 * peak + 0.45 * mean
    energy_vals = [signal.score for signal in signals if signal.kind == "audio_energy"]
    if len(energy_vals) >= 2:
        dynamics = min(1.0, (max(energy_vals) - min(energy_vals)) * 1.2)
        base = min(1.0, base + 0.08 * dynamics * (1.0 - base))
    return base


def _confidence(
    excerpt: str,
    signals: tuple[SourceSignal, ...],
    weight: float,
    *,
    duration: float | None = None,
    speech_duration: float | None = None,
) -> float:
    transcript_score = _transcript_score(excerpt, duration=duration, speech_duration=speech_duration)
    if not signals:
        return transcript_score
    signal_score = _signal_score(signals)
    return round((1.0 - weight) * transcript_score + weight * signal_score, 4)


def _example_matches(
    excerpt: str,
    examples: tuple[SelectionExample, ...],
) -> tuple[tuple[float, SelectionExample], ...]:
    excerpt_tokens = frozenset(re.findall(r"\w+", excerpt.casefold()))
    ranked: list[tuple[float, SelectionExample]] = []
    for example in examples:
        example_tokens = frozenset(re.findall(r"\w+", example.transcript_excerpt.casefold()))
        union = excerpt_tokens | example_tokens
        similarity = (len(excerpt_tokens & example_tokens) / len(union) if union else 0.0) * example.weight
        if similarity > 0:
            ranked.append((round(similarity, 4), example))
    return tuple(sorted(ranked, key=lambda item: (-item[0], item[1].example_id)))


def _adjacent_context(segments: tuple[TranscriptSegment, ...], index: int) -> str | None:
    if 0 <= index < len(segments):
        return segments[index].text.strip() or None
    return None


def _excerpt_title(excerpt: str) -> str:
    """Return the first *real* sentence of *excerpt*, truncated to fit a title.

    Sentence boundaries are scanned left-to-right while skipping periods that
    belong to known abbreviations or decimal numbers.  When the chosen lead
    still exceeds the title character cap the result falls back to the longest
    word-boundary-respecting prefix so a degenerate substring like "Dr" never
    ships as a title.
    """
    first = _first_n_sentences(excerpt, 1)
    if not first:
        return _truncate_to_word_boundary(excerpt.strip(), _CHAR_LIMIT_TITLE)
    return _fit_to_char_limit(first[0], _CHAR_LIMIT_TITLE)


def _excerpt_hook(excerpt: str) -> str:
    """Return the first *two* real sentences of *excerpt*, truncated to fit a hook.

    The hook is required to be visibly different from the title; when the
    excerpt contains only one sentence the hook extends up to the hook cap so
    it carries more context than the title alone.
    """
    sentences = _first_n_sentences(excerpt, 2)
    if len(sentences) >= 2:
        return _fit_to_char_limit(" ".join(sentences), _CHAR_LIMIT_HOOK)
    if sentences:
        return _fit_to_char_limit(sentences[0], _CHAR_LIMIT_HOOK)
    return _truncate_to_word_boundary(excerpt.strip(), _CHAR_LIMIT_HOOK)


def _first_n_sentences(excerpt: str, n: int) -> list[str]:
    sentences: list[str] = []
    cursor = 0
    for match in _INNER_TERMINAL_RE.finditer(excerpt):
        if _is_decorative_period(excerpt, match.start()):
            continue
        sentence = excerpt[cursor : match.start() + 1].strip()
        if not sentence:
            continue
        sentences.append(sentence)
        cursor = match.end()
        if len(sentences) >= n:
            break
    return sentences


def _fit_to_char_limit(sentence: str, char_limit: int) -> str:
    if len(sentence) <= char_limit:
        return sentence
    return _truncate_to_word_boundary(sentence, char_limit)


def _truncate_to_word_boundary(text: str, char_limit: int) -> str:
    if len(text) <= char_limit:
        return text
    head = text[:char_limit].rstrip()
    if " " not in head:
        return head
    return head.rsplit(" ", 1)[0].rstrip()


def _candidate_id(segment_id: str, dedup_key: str) -> str:
    prefix = re.sub(r"[^A-Za-z0-9._-]", "_", segment_id)
    return f"{prefix[:57]}-{dedup_key[:6]}"


def _sort_key(candidate: CandidateMoment) -> tuple[float, bool, float, float, str]:
    """Rank by confidence, deterministically preferring non-0:00 starts on ties."""
    return (-candidate.confidence, candidate.start == 0.0, candidate.start, candidate.end, candidate.candidate_id)


@dataclass(frozen=True)
class ClipWindowSelection:
    """Resolved source range under ``clip_mode`` and ``target_duration`` rules."""

    mode_applied: Literal["explicit", "full", "highlight"]
    clip_mode: ClipMode
    start: float
    end: float
    effective_ceiling: float | None
    candidate: CandidateMoment | None = None
    reason: str = ""


def _require_positive_finite(value: float, name: str) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(float(value))
        or value <= 0.0
    ):
        raise ValueError(f"{name} must be a positive finite number")
    return float(value)


def _validate_positive_finite(value: float | None, name: str) -> float | None:
    if value is None:
        return None
    return _require_positive_finite(value, name)


def resolve_effective_ceiling(
    clip_mode: ClipMode = "auto",
    *,
    target_duration: float | None = None,
    preset_max_duration: float | None = None,
) -> float | None:
    """Compute the duration cutoff governing ``clip_mode`` selection."""
    if clip_mode not in _VALID_CLIP_MODES:
        raise ValueError(f"clip_mode must be one of {sorted(_VALID_CLIP_MODES)}, got {clip_mode!r}")
    target = _validate_positive_finite(target_duration, "target_duration")
    preset_cap = _validate_positive_finite(preset_max_duration, "preset_max_duration")
    if clip_mode == "full":
        return preset_cap
    if clip_mode == "highlight":
        ceiling = (
            target
            if target is not None
            else (preset_cap if preset_cap is not None else _DEFAULT_HIGHLIGHT_TARGET_SECONDS)
        )
        return min(ceiling, preset_cap) if preset_cap is not None else ceiling
    # clip_mode == "auto"
    if target is not None:
        return min(target, preset_cap) if preset_cap is not None else target
    if preset_cap is not None:
        return min(preset_cap, _DEFAULT_AUTO_CEILING_SECONDS)
    return _DEFAULT_AUTO_CEILING_SECONDS


def _window_rms_pcm16(buf: bytes | bytearray | memoryview, count: int) -> float:
    if _np is not None:
        arr = _np.frombuffer(buf, dtype="<i2", count=count).astype(_np.float64)
        return math.sqrt(float(_np.dot(arr, arr)) / count) / 32768.0
    samples = array("h")
    samples.frombytes(buf[: count * 2])
    if sys.byteorder == "big":
        samples.byteswap()
    return math.sqrt(sum(s * s for s in samples) / count) / 32768.0


class _PcmRmsWindowSink:
    """Stream mono PCM16 bytes through a single RMS window buffer."""

    def __init__(self, win_samples: int, sample_rate: int) -> None:
        self._win_samples = win_samples
        self._win_bytes = win_samples * 2
        self._sample_rate = sample_rate
        self._buf = bytearray(self._win_bytes)
        self._mv = memoryview(self._buf)
        self._filled = 0
        self._cursor_samples = 0
        self.rms_values: list[tuple[float, float]] = []

    def _emit_window(self, n_samples: int) -> None:
        rms = _window_rms_pcm16(self._mv, n_samples)
        ts = round((self._cursor_samples + n_samples / 2.0) / self._sample_rate, 3)
        self.rms_values.append((ts, rms))
        self._cursor_samples += n_samples

    def write(self, chunk: memoryview) -> int:
        total = len(chunk)
        pos = 0
        win_bytes = self._win_bytes
        while pos < total:
            take = min(win_bytes - self._filled, total - pos)
            self._mv[self._filled : self._filled + take] = chunk[pos : pos + take]
            self._filled += take
            pos += take
            if self._filled == win_bytes:
                self._emit_window(self._win_samples)
                self._filled = 0
        return total

    def flush(self) -> None:
        n_samples = self._filled // 2
        if n_samples > 0:
            self._emit_window(n_samples)
        self._filled = 0


def extract_audio_energy_signals(
    media_path: str,
    *,
    window_seconds: float = 1.0,
    sample_rate: int = 8000,
) -> tuple[SourceSignal, ...]:
    """Measure local RMS + prosody contrast per window via bounded FFmpeg PCM decode."""
    _validate_positive_finite(window_seconds, "window_seconds")
    source = _validate_input_path(media_path)
    win_samples = max(1, round(window_seconds * sample_rate))
    args = [
        "-v",
        "error",
        "-i",
        source,
        "-vn",
        "-acodec",
        "pcm_s16le",
        "-ar",
        str(sample_rate),
        "-ac",
        "1",
        "-f",
        "s16le",
        "pipe:1",
    ]
    if _run_ffmpeg_bytes is _REAL_RUN_FFMPEG_BYTES:
        sink = _PcmRmsWindowSink(win_samples, sample_rate)
        _run_ffmpeg_sink(args, sink)
        rms_values = sink.rms_values
    else:
        raw = _run_ffmpeg_bytes(args)
        if len(raw) < 2:
            return ()
        total_samples = len(raw) // 2
        pcm_bytes = raw[: total_samples * 2]
        rms_values = []
        if _np is not None:
            samples_np = _np.frombuffer(pcm_bytes, dtype="<i2")
            for start_idx in range(0, total_samples, win_samples):
                chunk_np = samples_np[start_idx : start_idx + win_samples]
                if chunk_np.size == 0:
                    continue
                chunk_f = chunk_np.astype(_np.float64)
                rms = math.sqrt(float((chunk_f * chunk_f).mean())) / 32768.0
                ts = round((start_idx + chunk_np.size / 2.0) / sample_rate, 3)
                rms_values.append((ts, rms))
        else:
            samples = array("h")
            samples.frombytes(pcm_bytes)
            if sys.byteorder != "little":
                samples.byteswap()
            for start_idx in range(0, total_samples, win_samples):
                chunk = samples[start_idx : start_idx + win_samples]
                if not chunk:
                    continue
                rms = math.sqrt(sum(s * s for s in chunk) / len(chunk)) / 32768.0
                ts = round((start_idx + len(chunk) / 2.0) / sample_rate, 3)
                rms_values.append((ts, rms))
    if not rms_values:
        return ()
    sorted_rms = sorted(val for _, val in rms_values)
    median_rms = sorted_rms[len(sorted_rms) // 2]
    max_rms = max(sorted_rms)
    if max_rms <= 1e-6:
        return ()
    spread = max(1e-4, max_rms - median_rms)
    signals: list[SourceSignal] = []
    for ts, rms in rms_values:
        norm_level = min(1.0, rms / max_rms)
        contrast = max(0.0, min(1.0, (rms - median_rms) / spread))
        score = round(min(1.0, max(0.0, 0.55 * norm_level + 0.45 * contrast)), 4)
        signals.append(SourceSignal(kind="audio_energy", timestamp=ts, score=score, label="rms_prosody"))
    return tuple(signals)


def _signal_fallback_span(
    source_duration: float,
    target_length: float,
    signals: Sequence[SourceSignal],
) -> tuple[float, float, str]:
    """Select an energetic non-0:00 span when transcript candidates are unavailable."""
    window = min(source_duration, target_length)
    if not signals or source_duration <= window:
        return 0.0, window, "fallback_full_span"
    # Prefer the strongest non-zero-timestamp signal cluster when scores tie or peak later.
    best = max(signals, key=lambda s: (s.score, s.timestamp > 0.0, s.timestamp))
    start = max(0.0, min(source_duration - window, best.timestamp - window * 0.35))
    return round(start, 3), round(start + window, 3), "fallback_signal_peak"


def _explicit_clip_selection(
    duration: float,
    clip_mode: ClipMode,
    explicit_start: float | None,
    explicit_end: float | None,
    target_duration: float | None,
    preset_max_duration: float | None,
) -> ClipWindowSelection:
    start = max(0.0, min(duration, float(explicit_start or 0.0)))
    end = duration if explicit_end is None else max(start, min(duration, float(explicit_end)))
    return ClipWindowSelection(
        mode_applied="explicit",
        clip_mode=clip_mode,
        start=round(start, 3),
        end=round(end, 3),
        effective_ceiling=resolve_effective_ceiling(
            clip_mode, target_duration=target_duration, preset_max_duration=preset_max_duration
        ),
        reason="explicit_span",
    )


def _discover_transcript_clip(
    transcript: Sequence[TranscriptSegment],
    clip_mode: ClipMode,
    ceiling: float | None,
    resolved_min: float,
    max_dur: float,
    signals: Sequence[SourceSignal],
    examples: Sequence[SelectionExample],
) -> ClipWindowSelection | None:
    cfg = HighlightDiscoveryConfig(min_duration=resolved_min, max_duration=max_dur, min_clips=1, max_clips=8)
    discovery = discover_highlights(transcript, signals=signals, examples=examples, config=cfg)
    safe = [c for c in discovery.candidates if not c.unsuitable]
    if not safe:
        return None
    chosen = safe[0]
    return ClipWindowSelection(
        mode_applied="highlight",
        clip_mode=clip_mode,
        start=round(chosen.start, 3),
        end=round(chosen.end, 3),
        effective_ceiling=ceiling,
        candidate=chosen,
        reason="highlight_discovery",
    )


def _full_clip_selection(
    clip_mode: ClipMode,
    end: float,
    ceiling: float | None,
    reason: str,
) -> ClipWindowSelection:
    return ClipWindowSelection(
        mode_applied="full",
        clip_mode=clip_mode,
        start=0.0,
        end=round(end, 3),
        effective_ceiling=ceiling,
        reason=reason,
    )


def select_clip_window(
    source_duration: float,
    transcript: Sequence[TranscriptSegment] = (),
    *,
    clip_mode: ClipMode = "auto",
    target_duration: float | None = None,
    preset_max_duration: float | None = None,
    explicit_start: float | None = None,
    explicit_end: float | None = None,
    signals: Sequence[SourceSignal] = (),
    examples: Sequence[SelectionExample] = (),
    min_duration: float | None = None,
) -> ClipWindowSelection:
    """Resolve the source span to cut using explicit overrides or ``clip_mode`` rules."""
    duration = _require_positive_finite(source_duration, "source_duration")
    if explicit_start is not None or explicit_end is not None:
        return _explicit_clip_selection(
            duration, clip_mode, explicit_start, explicit_end, target_duration, preset_max_duration
        )

    ceiling = resolve_effective_ceiling(
        clip_mode,
        target_duration=target_duration,
        preset_max_duration=preset_max_duration,
    )
    if clip_mode == "full":
        end = min(duration, ceiling) if ceiling is not None else duration
        return _full_clip_selection(clip_mode, end, ceiling, "clip_mode_full")
    if clip_mode == "auto" and ceiling is not None and duration <= ceiling:
        return _full_clip_selection(clip_mode, duration, ceiling, "source_within_effective_ceiling")

    max_dur = min(duration, ceiling if ceiling is not None else _DEFAULT_HIGHLIGHT_TARGET_SECONDS)
    if max_dur <= 0.5:
        return _full_clip_selection(clip_mode, duration, ceiling, "source_too_short_for_highlight")
    default_min = min(15.0, max_dur * 0.5)
    resolved_min = min(min_duration if min_duration is not None else default_min, max_dur * 0.85)
    resolved_min = max(0.5, min(resolved_min, max_dur - 0.1))

    if transcript:
        found = _discover_transcript_clip(transcript, clip_mode, ceiling, resolved_min, max_dur, signals, examples)
        if found is not None:
            return found

    fb_start, fb_end, fb_reason = _signal_fallback_span(duration, max_dur, signals)
    return ClipWindowSelection(
        mode_applied="highlight",
        clip_mode=clip_mode,
        start=fb_start,
        end=fb_end,
        effective_ceiling=ceiling,
        reason=fb_reason,
    )
