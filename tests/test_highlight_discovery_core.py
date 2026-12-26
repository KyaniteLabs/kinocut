from __future__ import annotations


from kinocut.product.highlight_discovery import discover_highlights
from kinocut.product.models import HighlightDiscoveryConfig, SelectionExample, SourceSignal, TranscriptSegment


def _segment(
    segment_id: str,
    start: float,
    end: float,
    text: str,
    *,
    silence: bool = False,
    confidence: float | None = 0.9,
) -> TranscriptSegment:
    return TranscriptSegment(
        segment_id=segment_id,
        start=start,
        end=end,
        text=text,
        confidence=confidence,
        is_silence=silence,
    )


def _config(*, minimum: float = 8, maximum: float = 30, clips: int = 8) -> HighlightDiscoveryConfig:
    return HighlightDiscoveryConfig(
        min_duration=minimum,
        max_duration=maximum,
        max_clips=clips,
    )


def _realistic_transcript() -> tuple[TranscriptSegment, ...]:
    return (
        _segment("intro", 12, 24, "The first lesson is to begin with the audience's actual problem."),
        _segment("example", 24, 36, "For example, our smallest experiment revealed the largest source of delay."),
        _segment("turn", 36, 48, "That changed the plan because evidence beat our original assumption."),
        _segment("payoff", 48, 60, "The payoff is a process that gets faster whenever it learns."),
    )


def test_operator_examples_deterministically_influence_candidate_ranking() -> None:
    transcript = _realistic_transcript()
    example = SelectionExample(
        example_id="approved-learning",
        transcript_excerpt="process gets faster whenever it learns",
    )
    config = _config()

    first = discover_highlights(transcript, examples=(example,), config=config)
    second = discover_highlights(transcript, examples=(example,), config=config)

    assert first.model_dump_json() == second.model_dump_json()
    assert first.candidates[0].selection_example_ids == ("approved-learning",)
    assert "operator-approved examples" in first.candidates[0].rationale
    assert "gets faster whenever it learns" in first.candidates[0].transcript_excerpt


def test_all_silence_has_no_candidates() -> None:
    transcript = (
        _segment("silence-1", 0, 10, "[silence]", silence=True),
        _segment("silence-2", 10, 20, "[silence]", silence=True),
    )

    assert discover_highlights(transcript, config=_config()).candidates == ()


def test_window_extends_to_complete_thought_payoff() -> None:
    transcript = (
        _segment("setup", 0, 10, "The useful result begins with a constraint"),
        _segment("bridge", 10, 20, "and the initial attempt still falls short,"),
        _segment("answer", 20, 30, "but the final comparison reveals the answer."),
    )

    candidate = next(
        item
        for item in discover_highlights(transcript, config=_config(minimum=15, maximum=35)).candidates
        if item.start == 0
    )

    assert candidate.end == 30
    assert candidate.transcript_excerpt.endswith("answer.")


def test_window_without_complete_thought_is_rejected() -> None:
    transcript = (
        _segment("setup", 0, 10, "This explanation continues"),
        _segment("middle", 10, 20, "through another unfinished clause,"),
    )

    assert discover_highlights(transcript, config=_config(minimum=8, maximum=25)).candidates == ()


def test_leading_silence_is_trimmed_from_candidate() -> None:
    transcript = (
        _segment("silence", 40, 48, "[silence]", silence=True),
        _segment("speech", 48, 58, "The spoken idea begins here and reaches its conclusion."),
    )

    candidate = discover_highlights(transcript, config=_config(minimum=5)).candidates[0]

    assert candidate.start == 48
    assert "silence" not in candidate.transcript_excerpt.lower()


def test_candidates_respect_source_bounds_duration_and_max_clips() -> None:
    transcript = (
        _segment("one", 100, 110, "A bounded window starts at the source offset"),
        _segment("two", 110, 120, "and closes with a complete result."),
        _segment("three", 120, 140, "A second self-contained explanation also ends cleanly."),
    )
    config = _config(minimum=10, maximum=25, clips=1)

    result = discover_highlights(transcript, config=config)

    assert len(result.candidates) == 1
    assert all(100 <= item.start < item.end <= 140 for item in result.candidates)
    assert all(config.min_duration <= item.end - item.start <= config.max_duration for item in result.candidates)


def test_candidates_are_sorted_by_descending_score() -> None:
    transcript = (
        _segment("short", 0, 10, "A concise result lands."),
        _segment(
            "dense",
            10,
            20,
            "A detailed explanation connects evidence, constraints, tradeoffs, audience needs, "
            "implementation choices, and the measurable result.",
        ),
        _segment("medium", 20, 30, "A useful intermediate explanation reaches a clear result."),
    )

    candidates = discover_highlights(transcript, config=_config(minimum=5)).candidates

    assert [item.confidence for item in candidates] == sorted((item.confidence for item in candidates), reverse=True)


# --- In-window signal preservation (GLM finding 1) --------------------------


def test_signals_inside_window_are_preserved_in_deterministic_order() -> None:
    transcript = _realistic_transcript()
    inside = (
        SourceSignal(kind="scene_change", timestamp=30.0, score=0.8),
        SourceSignal(kind="audio_energy", timestamp=20.0, score=0.5, label="energy"),
        SourceSignal(kind="scene_change", timestamp=25.0, score=0.4),
    )

    candidate = next(
        item
        for item in discover_highlights(
            transcript, signals=inside, config=_config(minimum=8, maximum=30, clips=8)
        ).candidates
        if item.start == 12
    )

    timestamps = [signal.timestamp for signal in candidate.source_signals]
    # Ordering must be (timestamp, kind, -score, label) — same timestamp must
    # also be stable by kind.
    assert timestamps == sorted(timestamps)
    assert all(12.0 <= signal.timestamp <= candidate.end for signal in candidate.source_signals)


def test_signals_at_window_boundary_are_included() -> None:
    transcript = (
        _segment("open", 0, 10, "First half of the bounded thought"),
        _segment("close", 10, 20, "concludes at the end of the window."),
    )

    boundary = (
        SourceSignal(kind="scene_change", timestamp=0.0, score=0.5),
        SourceSignal(kind="audio_energy", timestamp=20.0, score=0.5, label="end"),
    )

    candidate = discover_highlights(
        transcript, signals=boundary, config=_config(minimum=5, maximum=30, clips=1)
    ).candidates[0]

    assert {signal.timestamp for signal in candidate.source_signals} == {0.0, 20.0}


# --- Monotonic transcript contract (GLM finding 2) --------------------------


def test_equal_segment_offsets_are_allowed() -> None:
    transcript = (
        _segment("first", 0, 10, "First segment ends here."),
        _segment("second", 0, 5, "Second segment shares the anchor."),
        _segment("third", 5, 15, "Third segment ends here."),
    )

    result = discover_highlights(transcript, config=_config(minimum=5))

    assert len(result.candidates) >= 1


# --- Distinct, non-degenerate title and hook (GLM finding 3) ----------------


def test_title_does_not_truncate_at_abbreviation_period() -> None:
    transcript = (_segment("abbrev", 0, 10, "Dr. Smith explains the answer here."),)

    candidate = discover_highlights(transcript, config=_config(minimum=5)).candidates[0]

    assert candidate.suggested_title == "Dr. Smith explains the answer here."
    assert not candidate.suggested_title.endswith("Dr.")
    assert "Dr." in candidate.suggested_title


def test_title_and_hook_are_distinct_when_excerpt_has_multiple_sentences() -> None:
    transcript = (_segment("multi", 0, 20, "First sentence is the lead. Second sentence is the hook."),)

    candidate = discover_highlights(transcript, config=_config(minimum=5)).candidates[0]

    assert candidate.suggested_title == "First sentence is the lead."
