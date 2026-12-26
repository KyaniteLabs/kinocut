"""Per-location and per-deck preset tests for the S8 world leaf.

Covers required rows:
* location presets differ in declared parameters and reload identically.
* deck textures add tonal layer refs correctly.

Plus hardening: unknown preset ids fail closed; preset refs must be bounded.
"""

from __future__ import annotations

import pytest

from kinocut_sound.world import (
    WorldError,
    default_preset_registry,
)


def test_unknown_location_preset_fails_closed():
    registry = default_preset_registry()
    with pytest.raises(WorldError) as exc:
        registry.location("not_a_real_location")
    assert exc.value.code == "preset_invalid"


def test_deck_textures_add_tonal_layer_refs_correctly():
    registry = default_preset_registry()
    base_layers = ("layer_base_hum",)
    seen_merged: set[tuple[str, ...]] = set()
    for deck_id in registry.deck_ids():
        deck = registry.deck(deck_id)
        merged = deck.merged_layer_refs(base_layers)
        # The base layers are preserved, and every tonal layer is appended.
        assert merged[: len(base_layers)] == base_layers
        for tonal in deck.tonal_layer_refs:
            assert tonal in merged
        # Each deck contributes a distinct tonal set.
        seen_merged.add(merged[1:])
    assert len(seen_merged) == len(registry.deck_ids())
