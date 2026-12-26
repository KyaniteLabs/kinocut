"""Tests for ``GenerationAcceptanceSpec`` (design §4.2).

Exact target text is stored privately: the record binds a hash and declared
region, never the raw text. Unknown fields fail on write; the record is frozen.
"""

from __future__ import annotations


from kinocut.contracts.acceptance import GenerationAcceptanceSpec


def test_acceptance_spec_stores_exact_text_privately_not_raw():
    # Privacy: the model must hold a text hash, never the raw exact text.
    fields = GenerationAcceptanceSpec.model_fields
    assert "exact_text" not in fields
    assert "exact_text_hash" in fields
    assert "declared_text_region" in fields
