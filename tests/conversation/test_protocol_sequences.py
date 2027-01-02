"""Seeded protocol sequences (verifier protocol §8; AC5): per-step invariants hold on the frozen cohort.

The fast suite runs a 60-sequence slice of the frozen cohort; the full 10,000-walk cohort (seed
20261222) is the ``slow`` test. A failing sequence id is the repro: ``--sequence N`` replays it alone.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "benchmarks" / "voice"))

import protocol_sequences as ps  # noqa: E402


def _media(tmp_path: Path) -> Path:
    return ps.generated_fixture(tmp_path / "fixture")


def test_frozen_generator_is_reproducible_by_sequence_id(tmp_path: Path) -> None:
    """Sequences depend only on (seed, index): the same id replays the same steps, in any order."""
    first = ps.walk(ps.SEED, 4242)
    again = ps.walk(ps.SEED, 4242)
    cohort = ps.generate(ps.SEED, 5000)[4242]
    assert first == again == cohort
    steps = ps.generate(ps.SEED, 200)
    assert all(ps.MIN_LEN <= len(w.steps) <= ps.MAX_LEN for w in steps)
    assert all(step.command_id.startswith("cmd-") for w in steps for step in w.steps)
    # the frozen weights are part of the cohort identity
    assert ps.WEIGHTS_SHA256 == "fe007768680c8b7d84ee91b26424b44e8812e102f69583b2c9d3dd3cff73b044"
    assert sum(ps.WEIGHTS.values()) == 102 and set(ps.WEIGHTS) == {
        "set_removal",
        "adjust_removal",
        "clear_removal",
        "undo",
        "redo",
        "interrupt",
        "request_preview",
        "export",
        "complete_preview",
        "complete_export",
        "cancel_export",
        "cancel_complete_race",
        "duplicate",
        "payload_collision",
        "stale_base",
        "stale_epoch",
        "crash_point",
    }


def test_a_counterexample_reports_its_sequence_and_step(tmp_path: Path) -> None:
    """The failure carries the repro: sequence id, step index, step kind and the invariant it broke."""
    media = _media(tmp_path)
    walk = ps.walk(ps.SEED, 7)

    original = ps._check

    def sabotaged(ctl, seen, walk, step_index, step):
        original(ctl, seen, walk, step_index, step)
        if step_index == 2:
            raise ps.SequenceFailure(walk.index, step_index, step.kind, "single-writer commit", "injected")

    ps._check = sabotaged
    try:
        with pytest.raises(ps.SequenceFailure) as info:
            ps.run_walk(walk, tmp_path / "seq_7", media)
    finally:
        ps._check = original
    assert info.value.sequence == 7 and info.value.step == 2 and info.value.invariant == "single-writer commit"
    receipt = ps.run_cohort(ps.SEED, 12, tmp_path / "cohort", media, workers=1)
    assert receipt["pass"]  # without the sabotage the same walks pass


def test_protocol_sequences_slice_passes_per_step_invariants(tmp_path: Path) -> None:
    receipt = ps.run_cohort(ps.SEED, 60, tmp_path / "cohort", _media(tmp_path), workers=1)
    assert receipt["pass"], receipt["failure"]
    assert receipt["count"] == 60 and receipt["steps_total"] > 60 * ps.MIN_LEN
    assert receipt["weights_sha256"] == ps.WEIGHTS_SHA256


@pytest.mark.slow
def test_frozen_cohort_of_ten_thousand_sequences_passes_per_step_invariants(tmp_path: Path) -> None:
    """The frozen cohort: seed 20261222, sequences 0..9999, every step checked against the seven invariants."""
    workers = max(1, os.cpu_count() or 1)
    receipt = ps.run_cohort(ps.SEED, ps.COUNT, tmp_path / "cohort", _media(tmp_path), workers=workers)
    assert receipt["pass"], receipt["failure"]
    assert receipt["count"] == 10_000 and receipt["seed"] == 20261222
    assert (tmp_path / "cohort" / "protocol_sequences_receipt.json").is_file()
