"""RED-first tests for the ``kinocut_sound`` canonical base and typed ids.

These witness the immutable, fail-closed record/value-object base shared by
every sound contract, plus stable canonical serialization/digestion. The rules
mirror the proven repository pattern but live entirely inside the sidecar
package so it stays usable without ``kinocut`` imported.
"""

from __future__ import annotations


import pytest
from pydantic import ValidationError

from kinocut_sound._canonical import (
    BoundedCode,
    RecordBase,
    canonical_record_id,
    location_violation,
)

_SHA = "sha256:" + "a" * 64
_SHA_B = "sha256:" + "b" * 64


class _FloatBearing(RecordBase):
    measure: float


class _Record(RecordBase):
    """Minimal concrete record subclass used by these tests.

    ``record_kind`` is intentionally not redeclared so the parent's bounded-
    identifier pattern stays in force and tests can vary it freely.
    """


def _kwargs(**overrides) -> dict:
    base = {
        "schema_version": 1,
        "record_kind": "test_record",
        "project_id": "proj-alpha",
        "created_by": "human",
    }
    base.update(overrides)
    return base


def test_record_base_derives_canonical_record_id_and_excludes_created_at():
    a = _Record(**_kwargs(created_at="2026-01-01T00:00:00Z"))
    b = _Record(**_kwargs(created_at="2027-12-31T00:00:00Z"))
    digest_a = canonical_record_id(a)
    digest_b = canonical_record_id(b)
    assert digest_a == digest_b
    assert digest_a.startswith("sha256:") and len(digest_a) == len("sha256:") + 64


def test_record_id_must_equal_canonical_digest_when_supplied():
    correct = canonical_record_id(_Record(**_kwargs()))
    rec = _Record(**_kwargs(record_id=correct))
    assert rec.record_id == correct
    with pytest.raises(ValidationError):
        _Record(**_kwargs(record_id=_SHA))


def test_bounded_code_rejects_prose_paths_and_metacharacters():
    assert BoundedCode("alpha_1.2:3-4") == "alpha_1.2:3-4"
    for bad in ("with space", "/abs/path", "../secret", "line\nbreak", "", "x" * 65, "1lead"):
        with pytest.raises(ValueError):
            BoundedCode(bad)


def test_location_violation_catches_absolute_home_url_traversal_and_control():
    for bad in (
        "/etc/passwd",
        "~/secret",
        "https://host/x",
        "file:///etc/x",
        "a/../b",
        "a//b",
        "C:\\secret",
        "ctrl\x00char",
    ):
        assert location_violation(bad) is not None
    assert location_violation("inputs/clip01.mp3") is None
    assert location_violation("rights/clip01.json") is None


def test_canonical_record_id_golden_vector_locks_serialization():
    rec = _Record(
        schema_version=1,
        record_kind="test_record",
        project_id="sonido-café-🎬",
        created_by="agent:worker_1",
        supersedes="sha256:" + "1" * 64,
        source_record_ids=("sha256:" + "2" * 64, "sha256:" + "3" * 64),
    )
    assert canonical_record_id(rec) == ("sha256:7e971cb7e228b87033c5f799f898496375c501b2de85a7042d96c9bed0e9abe8")
