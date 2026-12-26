"""RED-first tests for the ``kinocut_sound`` render fingerprint contract.

A render fingerprint covers the normalized SoundPlan, every byte hash, every
version vector, the codec/mux/conversion settings, the seed, locale,
hardware/backend, the concurrency ordering policy, and the required-capability
manifest. Its hash plus the stage/cue id forms the cache key. A determinism
class declares what replay guarantee the render provides.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from kinocut_sound.render_fingerprint import (
    DeterminismClass,
    FingerprintComponent,
    RenderFingerprint,
    ToolchainVersion,
)


_SHA = "sha256:" + "0" * 64


def test_render_fingerprint_cache_key_is_stable_and_unique_per_stage():
    base = RenderFingerprint(
        determinism_class=DeterminismClass.BYTE_DETERMINISTIC,
        seed="0",
        locale="en_US",
        hardware_backend="cpu",
        concurrency_ordering="serial",
        components=(
            FingerprintComponent(role="plan_normalized", digest=_SHA),
            FingerprintComponent(role="ir_room_small", digest=_SHA),
        ),
        toolchain_versions=(ToolchainVersion(component="ffmpeg", version="6.0"),),
        required_capability_manifest=("tts_local_kokoro", "processor_denoise_fft"),
    )
    key_a = base.cache_key("stage_render:cue_001")
    key_b = base.cache_key("stage_render:cue_002")
    assert key_a != key_b
    assert key_a.startswith("sha256:")
    # Stable: same inputs yield same key.
    assert base.cache_key("stage_render:cue_001") == key_a


def test_render_fingerprint_requires_unique_component_roles_and_manifest():
    with pytest.raises(ValidationError):
        RenderFingerprint(
            determinism_class=DeterminismClass.BYTE_DETERMINISTIC,
            seed="0",
            locale="en_US",
            hardware_backend="cpu",
            concurrency_ordering="serial",
            components=(
                FingerprintComponent(role="dup", digest=_SHA),
                FingerprintComponent(role="dup", digest=_SHA),
            ),
            toolchain_versions=(),
            required_capability_manifest=(),
        )
    with pytest.raises(ValidationError):
        RenderFingerprint(
            determinism_class=DeterminismClass.BYTE_DETERMINISTIC,
            seed="0",
            locale="en_US",
            hardware_backend="cpu",
            concurrency_ordering="serial",
            components=(FingerprintComponent(role="plan_normalized", digest=_SHA),),
            toolchain_versions=(),
            required_capability_manifest=("dup", "dup"),
        )
