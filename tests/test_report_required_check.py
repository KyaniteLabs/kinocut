"""Truth-table tests for .github/scripts/report_required_check.py."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "report_required_check", ROOT / ".github" / "scripts" / "report_required_check.py"
)
assert SPEC is not None and SPEC.loader is not None
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


@pytest.mark.parametrize(
    ("work_result", "no_work", "expected_ok"),
    [
        ("success", "false", True),
        ("success", "true", True),
        ("skipped", "true", True),
        ("skipped", "false", False),
        ("failure", "true", False),
        ("cancelled", "true", False),
    ],
)
def test_report_required_check_truth_table(work_result: str, no_work: str, expected_ok: bool) -> None:
    ok, _msg = MOD.evaluate(work_result, no_work)
    assert ok is expected_ok
    rc = MOD.main(["--work-name", "example", "--work-result", work_result, "--no-work", no_work])
    assert rc == (0 if expected_ok else 1)
