"""Protection records must not acquire an agent-controlled override."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from kinocut.contracts.protection import ProtectedElement


def test_protected_element_has_no_force_flag():
    fields = ProtectedElement.model_fields
    assert not any(any(word in name for word in ("force", "override", "bypass")) for name in fields)
    values = {
        "project_id": "fixture",
        "created_by": "agent",
        "element_type": "source_asset",
        "dependency_fingerprint": "sha256:" + "a" * 64,
        "duration_policy": "preserve",
        "human_approval_ref": "sha256:" + "b" * 64,
    }
    assert ProtectedElement.model_validate(values).human_approval_ref == values["human_approval_ref"]
    for field in ("force", "override", "bypass"):
        with pytest.raises(ValidationError) as exc_info:
            ProtectedElement.model_validate({**values, field: True})
        assert any(error["loc"] == (field,) for error in exc_info.value.errors())
