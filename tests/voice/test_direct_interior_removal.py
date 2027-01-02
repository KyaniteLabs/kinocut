"""AC4: `kino direct "remove seconds six through eight"` yields a set_removal proposal (F-V01-5).

Today (before V03) the direct path answers an interior removal with a clarification and zero steps,
because the direct planner only knows head/tail trims. The conversational grammar expresses it, so
the review response now carries the typed proposal and no question — while the scope-boundary set
(S1, S2, S10-S12) stays refused with the state preserved.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from kinocut.direct import executor

ROOT = Path(__file__).resolve().parents[2]


def test_review_yields_a_set_removal_proposal_for_an_interior_removal(clip: tuple[Path, dict]) -> None:
    media, _ = clip
    result = executor.review(str(media), "remove seconds six through eight")
    assert result["success"] is True and result["question"] is None
    assert result["plan"]["steps"] == [], "direct itself still renders nothing for an interior removal"
    assert result["conversation_proposal"] == {
        "operation": "set_removal",
        "args": {"seconds": [6.0, 8.0]},
        "time_domain": "original",
        "applies_to": "conversation",
    }
    assert any("conversation proposal" in line for line in result["assumptions"])


@pytest.mark.parametrize(
    "direction",
    [
        "remove when the dog enters",  # S1
        "remove that bit",  # S11
        "remove 10 to 12 edited-time",  # S10
        "remove twelve no twenty minutes",  # S12: the grammar passes it through, but direct must not propose it
        "also remove 10 to 12 seconds",  # S2 reads as a proposal without an active cut; direct keeps its own answer
    ],
)
def test_direct_keeps_its_own_answer_when_the_grammar_does_not_propose(clip: tuple[Path, dict], direction: str) -> None:
    media, _ = clip
    result = executor.review(str(media), direction)
    assert "conversation_proposal" not in result, direction
    assert result["question"], f"{direction}: still a reviewable question, nothing rendered"


def test_direct_trims_still_plan_steps_and_never_propose(clip: tuple[Path, dict]) -> None:
    media, _ = clip
    result = executor.review(str(media), "cut the first two seconds")
    assert result["plan"]["steps"] and "conversation_proposal" not in result


def test_the_kino_direct_cli_prints_the_proposal(clip: tuple[Path, dict], tmp_path: Path) -> None:
    media, _ = clip
    env = {**os.environ, "KINOCUT_STATE_DIR": str(tmp_path / "state")}
    env.pop("PYTHONPATH", None)
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "kinocut",
            "--format",
            "json",
            "direct",
            "-i",
            str(media),
            "remove seconds six through eight",
        ],
        capture_output=True,
        text=True,
        env=env,
        cwd=str(ROOT),
        check=False,
        timeout=180,
    )
    assert completed.returncode == 0, completed.stderr[-600:]
    payload = json.loads(completed.stdout)
    assert payload["question"] is None and payload["conversation_proposal"]["operation"] == "set_removal"


def test_the_proposal_commits_through_the_conversation_adapters(clip: tuple[Path, dict], make_session) -> None:
    """The proposal direct yields is the one the session commits: 6-8 s -> frames 144-192 at 24 fps."""
    media, _ = clip
    proposal = executor.review(str(media), "remove seconds six through eight")["conversation_proposal"]
    session = make_session()
    result = session.run_command(
        {
            "op": "turn",
            "command_id": "c1",
            "epoch": 1,
            "base_revision_id": None,
            "utterance": "remove seconds six through eight",
        }
    )
    assert result.receipt.outcome == "committed"
    assert (result.snapshot.active_cut.range.start_frame, result.snapshot.active_cut.range.end_frame) == (144, 192)
    assert proposal["args"]["seconds"] == [6.0, 8.0]


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("remove when the dog enters", "unsupported_scope"),  # S1
        ("remove 10 to 12 edited-time", "ambiguous_junction"),  # S10
        ("remove that bit", "ambiguous_reference"),  # S11
    ],
)
def test_scope_boundaries_are_refused_with_the_state_preserved(make_session, text: str, reason: str) -> None:
    session = make_session()
    first = session.turn("remove seconds six through eight", at=1.0, speak=False)
    revision = first.snapshot.revision_number
    refused = session.turn(text, at=10.0, speak=False)
    assert refused.outcome == "clarification" and refused.snapshot.active_clarification.reason_code == reason
    assert refused.snapshot.revision_number == revision and refused.snapshot.active_cut is not None


def test_s2_second_cut_and_s12_out_of_range_are_refused_with_the_state_preserved(make_session) -> None:
    session = make_session()
    first = session.turn("remove seconds six through eight", at=1.0, speak=False)
    second = session.turn("also remove 4 to 5 seconds", at=10.0, speak=False)  # S2
    assert second.outcome == "clarification" and second.snapshot.active_clarification.reason_code == "unsupported_scope"
    beyond = session.turn("remove twelve no twenty minutes", at=20.0, speak=False)  # S12
    assert beyond.outcome == "error" and beyond.receipt.rejection_code == "range_beyond_source"
    for turn in (second, beyond):
        assert turn.snapshot.revision_number == first.snapshot.revision_number
        assert (turn.snapshot.active_cut.range.start_frame, turn.snapshot.active_cut.range.end_frame) == (144, 192)
