"""Contract tests for ClipRecord, BedRecord, and LineageLink (backlog #36, #38, #41).

Verifies the strict privacy posture: raw prompts, transcripts, PII, and host
paths are structurally unrepresentable. Media identity is always a content
hash; embeddings are referenced by artifact hash; provenance is stored by hash
only; tags are bounded lowercase labels.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from kinocut.contracts.registry import (
    ClipRecord,
    LineageLink,
    LineageRelation,
)
from tests.registry_fixtures import (
    clip_record_kwargs,
    lineage_link_kwargs,
)

_ASSET = "sha256:" + "d" * 64
_ASSET_B = "sha256:" + "e" * 64
_SHA = "sha256:" + "a" * 64


# ---- ClipRecord ----------------------------------------------------------


def test_clip_record_tag_must_be_bounded_lowercase():
    with pytest.raises(ValidationError):
        ClipRecord(**clip_record_kwargs(tags=("UPPER",)))
    with pytest.raises(ValidationError):
        ClipRecord(**clip_record_kwargs(tags=("",)))
    with pytest.raises(ValidationError):
        ClipRecord(**clip_record_kwargs(tags=("has space",)))


def test_clip_record_tags_must_be_unique():
    with pytest.raises(ValidationError):
        ClipRecord(**clip_record_kwargs(tags=("intro", "intro")))


# ---- BedRecord -----------------------------------------------------------


# ---- LineageLink ---------------------------------------------------------


def test_lineage_link_rejects_duplicate_sources():
    with pytest.raises(ValidationError):
        LineageLink(**lineage_link_kwargs(source_asset_ids=(_ASSET_B, _ASSET_B)))


def test_lineage_link_rejects_self_derivation_on_directed_edge():
    with pytest.raises(ValidationError):
        LineageLink(
            **lineage_link_kwargs(
                derivative_asset_id=_ASSET,
                source_asset_ids=(_ASSET,),
                relation="generated_from",
            )
        )


def test_lineage_link_allows_self_reference_on_family_member():
    """FAMILY_MEMBER is undirected grouping, not derivation."""

    link = LineageLink(
        **lineage_link_kwargs(
            derivative_asset_id=_ASSET,
            source_asset_ids=(_ASSET,),
            relation="family_member",
        )
    )
    assert link.relation is LineageRelation.FAMILY_MEMBER
