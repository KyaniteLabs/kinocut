"""RED-first tests for the ``kinocut_sound`` ConsentGrant contract.

A ConsentGrant records a subject's right-to-clone authorization. Subject
identity is an opaque bounded id; biometric material, prompts, and transcripts
are referenced by hash only; an explicit cloud-egress grant names provider,
data classes, territory, retention ceiling, and expiry. State transitions are
compare-before-replace: revocation blocks new leases; a revoked grant never
re-authorizes a cache hit. This leaf owns the contract shape; the ledger,
race handling, and quarantine belong to the S2 leaf.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from kinocut_sound.consent import (
    BlendAuthorization,
    ConsentGrant,
    ConsentScope,
    ConsentState,
    RetentionPolicy,
)


_SHA = "sha256:" + "0" * 64


def _scope(**overrides) -> ConsentScope:
    base = dict(
        project_ids=("proj-alpha",),
        character_ids=("character_a",),
        operations=("voice_clone",),
        provider_classes=("local",),
        territory="US",
    )
    base.update(overrides)
    return ConsentScope(**base)


def test_consent_scope_rejects_unbounded_codes_and_unsafe_text():
    scope = _scope()
    assert scope.territory == "US"
    for field in ("project_ids", "character_ids", "operations", "provider_classes"):
        with pytest.raises(ValidationError):
            kwargs = {"territory": "US", field: ("with space",)}
            all_fields = dict(
                project_ids=("p",),
                character_ids=("c",),
                operations=("o",),
                provider_classes=("l",),
            )
            all_fields.update(kwargs)
            ConsentScope(**all_fields)
    with pytest.raises(ValidationError):
        _scope(intended_use_summary="/etc/passwd is a path")
    with pytest.raises(ValidationError):
        _scope(intended_use_summary="x" * 201)


def test_consent_grant_rejects_expiry_before_issue():
    with pytest.raises(ValidationError):
        ConsentGrant(
            grant_id="g",
            subject_id="s",
            rightsholder_id="rh",
            scope=_scope(),
            reference_evidence_hash=_SHA,
            transcript_evidence_hash=_SHA,
            reviewer_id="r",
            issue_iso="2027-01-01T00:00:00Z",
            expiry_iso="2026-01-01T00:00:00Z",
            state=ConsentState.LIVE,
            retention=RetentionPolicy(biometric_retention="delete_after_use", audit_retention="keep_5y"),
        )


def test_blend_authorization_records_per_source_grants():
    BlendAuthorization(
        source_grant_ids=("grant_a", "grant_b"),
        composite_subject_id="subject_blend_001",
    )
    with pytest.raises(ValidationError):
        BlendAuthorization(
            source_grant_ids=("grant_a",),  # blend requires at least 2 sources
            composite_subject_id="subj",
        )
    with pytest.raises(ValidationError):
        BlendAuthorization(
            source_grant_ids=("grant_a", "grant_a"),  # unique sources
            composite_subject_id="subj",
        )
