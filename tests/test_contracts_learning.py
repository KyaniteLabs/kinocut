"""Tests for the learning records (design §4.11).

``PromptOutcome``, ``UsageEvent``, ``CostEvent``, ``WorkflowRecipe``. Unknown
cost is explicit — ``amount`` is ``None`` with an ``unknown`` confidence, never
inferred as zero. Prompts are stored by hash, never as raw text.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from kinocut.contracts._common import RecordBase, canonical_record_id
from kinocut.contracts.learning import (
    CostEvent,
    PromptOutcome,
)
from tests.contracts_fixtures import (
    cost_event_kwargs,
    prompt_outcome_kwargs,
)


def test_prompt_outcome_is_a_record_and_stores_prompt_by_hash():
    outcome = PromptOutcome(**prompt_outcome_kwargs())
    assert isinstance(outcome, RecordBase)
    assert canonical_record_id(outcome).startswith("sha256:")
    assert "prompt" not in PromptOutcome.model_fields
    assert "prompt_hash" in PromptOutcome.model_fields


def test_cost_event_unknown_amount_is_explicit_none_not_zero():
    event = CostEvent(**cost_event_kwargs(amount=None, confidence="unknown"))
    assert event.amount is None  # never coerced to 0.0


def test_cost_event_known_confidence_requires_amount():
    with pytest.raises(ValidationError):
        CostEvent(**cost_event_kwargs(amount=None, confidence="known"))


def test_cost_event_amount_present_forbids_unknown_confidence():
    with pytest.raises(ValidationError):
        CostEvent(**cost_event_kwargs(amount=1.25, confidence="unknown"))
