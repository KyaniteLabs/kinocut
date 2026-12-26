"""Tests for ``ProtectedElement``, ``ElementType``, ``DurationPolicy`` (design §4.6).

A protected element binds an element type, exact dependency fingerprint,
allowed operations, and an explicit duration policy. There is deliberately no
force flag: agents can never bypass protection.
"""

from __future__ import annotations


from kinocut.contracts.protection import (
    ProtectedElement,
)


def test_protected_element_has_no_force_flag():
    fields = ProtectedElement.model_fields
    assert "force" not in fields
    # No bypass/override boolean of any name may exist.
    assert not any("force" in name or "override" in name or "bypass" in name for name in fields)
