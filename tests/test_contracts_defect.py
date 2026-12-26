"""Tests for ``DefectFinding``, ``DefectCode``, ``DefectStatus`` (design §4.5).

The taxonomy is a stable closed set carrying a version. A finding whose status
is anything other than ``suspected`` requires a human decision reference.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from kinocut.contracts.defect import (
    DefectFinding,
)
from tests.contracts_fixtures import defect_kwargs


def test_suspected_status_allows_missing_human_decision():
    finding = DefectFinding(**defect_kwargs(status="suspected", human_decision_id=None))
    assert finding.human_decision_id is None


def test_non_suspected_status_requires_human_decision():
    for status in ("confirmed", "accepted_limitation", "resolved", "false_positive"):
        with pytest.raises(ValidationError):
            DefectFinding(**defect_kwargs(status=status, human_decision_id=None))
