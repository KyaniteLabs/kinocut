"""RED-first tests for the ``kinocut_sound`` audio format contract.

A format binds a channel layout, sample rate, sample format, time base, and the
explicit conversion/dither policy applied to every input, bus, stem, and master.
Implicit upmix is rejected; downmix is allowed only when an ITU-R BS.775-style
named preset is supplied. The contract is fail-closed and structural.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from kinocut_sound.format import (
    ConversionPolicy,
)


def test_conversion_policy_rejects_implicit_upmix_and_requires_named_downmix():
    with pytest.raises(ValidationError):
        ConversionPolicy(allow_implicit_upmix=True)
    no_downmix = ConversionPolicy(allowed_downmix_presets=(), allow_implicit_upmix=False)
    assert no_downmix.allow_implicit_upmix is False
    named = ConversionPolicy(
        allowed_downmix_presets=("itu_r_bs775_5_1_to_stereo",),
        allow_implicit_upmix=False,
    )
    assert named.allowed_downmix_presets == ("itu_r_bs775_5_1_to_stereo",)
