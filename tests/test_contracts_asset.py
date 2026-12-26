"""Tests for ``AssetRecord`` and ``GenerationLineage`` (design §4.3).

Media identities are byte-hash asset ids. Provenance is stored by hash, never
raw prompt text. Original locations are project-relative — never home paths or
absolute paths that could leak the host filesystem.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from kinocut.contracts.asset import AssetRecord, GenerationLineage
from tests.contracts_fixtures import (
    asset_record_kwargs,
)


def test_asset_record_rejects_absolute_or_home_original_location():
    for bad in ("/Users/someone/clip.mp4", "~/clip.mp4", "/abs/path.mp4"):
        with pytest.raises(ValidationError):
            AssetRecord(**asset_record_kwargs(original_location=bad))


def test_asset_record_stores_prompt_by_hash_not_raw_text():
    # Provenance lives in GenerationLineage; it must never carry raw prompt text.
    assert "prompt" not in GenerationLineage.model_fields
    assert "prompt_hash" in GenerationLineage.model_fields
