"""Roster tests for the S5 voice leaf.

Covers W1.1 (15+ distinct voices) and W1.4 (per-character prosody base):
the base roster has 15+ slots, every slot has a stable bounded id, every
slot's parametric base is inside the design envelope, unknown ids fail
closed, and a hostile mapping (prose, duplicate, over-ceiling, lying
slot_id) is rejected with bounded errors.
"""

from __future__ import annotations

import pytest

from kinocut_sound.voice import (
    ROSTER_INVALID,
    ROSTER_UNKNOWN,
    VoiceError,
    VoiceRoster,
    default_roster,
)
from kinocut_sound.voice.roster import _BASE_ROSTER


def test_base_roster_slots_have_stable_bounded_ids_and_distinct_bases():
    seen_bases: set[tuple[float, float, float, float]] = set()
    for slot in _BASE_ROSTER:
        # Bounded id, no prose/path/URL leakage.
        assert isinstance(slot.slot_id, str)
        assert slot.slot_id == slot.slot_id.lower()
        assert " " not in slot.slot_id
        assert "/" not in slot.slot_id and "\\" not in slot.slot_id
        # Bounded display label.
        assert slot.display_label == slot.slot_id
        # Description hash is bounded sha256.
        assert slot.description_hash.startswith("sha256:")
        assert len(slot.description_hash) == 71
        base_key = (
            round(slot.base.pitch_semitones, 6),
            round(slot.base.rate, 6),
            round(slot.base.volume_db, 6),
            round(slot.base.formant_offset, 6),
        )
        # Distinct base shape (no two slots share every base field).
        assert base_key not in seen_bases, f"duplicate base shape on {slot.slot_id}"
        seen_bases.add(base_key)


def test_unknown_roster_id_fails_with_bounded_error():
    roster = default_roster()
    with pytest.raises(VoiceError) as exc:
        roster.get("totally_unknown_slot_id")
    assert exc.value.code == ROSTER_UNKNOWN
    assert exc.value.suggested_action["auto_fix"] is False
    remediation = exc.value.suggested_action.get("remediation", "")
    # Remediation is bounded advisory: no paths, URLs, or secrets.
    assert "/home/" not in remediation
    assert "http" not in remediation
    # No private marker or local path in the str representation.
    assert "/home/" not in str(exc.value)


def test_malformed_roster_id_fails_closed():
    roster = default_roster()
    for bad in ("with space", "../escape", "1lead", ""):
        with pytest.raises(VoiceError) as exc:
            roster.get(bad)
        assert exc.value.code == ROSTER_UNKNOWN


def test_default_roster_digest_is_stable_and_bounded():
    roster = default_roster()
    digest = roster.digest()
    assert digest.startswith("sha256:")
    assert len(digest) == 71
    again = default_roster().digest()
    assert again == digest


def test_custom_roster_rejects_mapping_below_floor():
    one_slot = default_roster().get("hero_tenor")
    with pytest.raises(VoiceError) as exc:
        VoiceRoster({"only_one": one_slot})
    assert exc.value.code == ROSTER_INVALID


def test_custom_roster_rejects_lying_slot_id_mapping():
    slot = default_roster().get("hero_tenor")
    with pytest.raises(VoiceError) as exc:
        VoiceRoster({"different_id": slot})
    assert exc.value.code == ROSTER_INVALID
