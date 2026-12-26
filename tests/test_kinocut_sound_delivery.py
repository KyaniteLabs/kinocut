"""RED-first tests for the ``kinocut_sound`` delivery policy contract.

Delivery binds the named loudness preset, true-peak ceiling, stem layout,
deterministic stem-recombination policy, and distribution metadata fields.
The named presets are standards-specific (ruling #9): ``stream_-14`` default,
``podcast_-16``, ``broadcast_ebu_r128_-23``, ``broadcast_atsc_a85_-24``. A
preset is never an alias for another (ruling #9).
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from kinocut_sound.delivery import (
    DeliveryPolicy,
    StemLayout,
    StemRecombinationPolicy,
)


def test_stem_layout_requires_unique_bounded_codes():
    StemLayout(stem_ids=("stem_dialog", "stem_ambience", "stem_sfx"))
    with pytest.raises(ValidationError):
        StemLayout(stem_ids=("stem_dialog", "stem_dialog"))
    with pytest.raises(ValidationError):
        StemLayout(stem_ids=("with space",))


def test_delivery_policy_requires_pre_master_reference_when_master_only_limiting_enabled():
    # If master-only limiting is enabled, the plan must also request a pre-master
    # reference (ruling #7 / mix policy).
    policy = DeliveryPolicy(
        master_only_limiting_enabled=True,
        recombination=StemRecombinationPolicy(
            tolerance_lsb_at_24bit=1,
            comparison_reference="pre_master",
        ),
    )
    assert policy.master_only_limiting_enabled is True
    with pytest.raises(ValidationError):
        DeliveryPolicy(
            master_only_limiting_enabled=True,
            recombination=StemRecombinationPolicy(
                tolerance_lsb_at_24bit=1,
                comparison_reference="post_master",
            ),
        )
