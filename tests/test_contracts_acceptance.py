"""Acceptance records bind exact text privately, never raw text."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from kinocut.contracts.acceptance import GenerationAcceptanceSpec


def test_acceptance_spec_stores_exact_text_privately_not_raw():
    fields = GenerationAcceptanceSpec.model_fields
    assert "exact_text" not in fields
    assert "exact_text_hash" in fields
    assert "declared_text_region" in fields
    values = {
        "project_id": "fixture",
        "created_by": "agent",
        "spec_id": "fixture",
        "title": "Fixture",
        "target_formats": ("mp4",),
        "review_policy": "manual",
        "exact_text_hash": "sha256:" + "a" * 64,
    }
    record = GenerationAcceptanceSpec.model_validate(values)
    assert "exact_text" not in record.model_dump()
    assert record.exact_text_hash == values["exact_text_hash"]
    with pytest.raises(ValidationError) as exc_info:
        GenerationAcceptanceSpec.model_validate({**values, "exact_text": "synthetic-private-text"})
    assert any(error["loc"] == ("exact_text",) for error in exc_info.value.errors())
