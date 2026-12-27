"""A successful pytest exit must not hide unexecuted Hyperframes integration."""

from pathlib import Path
import os
import runpy
import subprocess
import sys

import pytest

CHECKER = Path(__file__).resolve().parents[1] / ".github/scripts/check-hyperframes-results.py"
check_results = runpy.run_path(str(CHECKER))["check_results"]


def test_real_pytest_junit_requires_executed_success(tmp_path):
    fixture = tmp_path / "test_fixture.py"
    fixture.write_text("def test_one(): pass\ndef test_two(): pass\n")
    report = tmp_path / "results.xml"
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-c", os.devnull, "-q", str(fixture), f"--junitxml={report}"],
        cwd=tmp_path,
        env={**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"},
        capture_output=True,
        text=True,
        # A hang guard, not a speed budget: starting a nested pytest took over 15 s three times in two
        # days when the suite ran beside other load, failing the run with no defect in the code under test.
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert check_results(report) == 2


@pytest.mark.parametrize(
    "payload",
    [
        b"",
        b"<!DOCTYPE testsuites [<!ENTITY cases 'anything'>]><testsuites />",
        b"x" * (64 * 1024 + 1),
        b'<testsuite tests="2" skipped="2" failures="0" errors="0"><testcase><skipped /></testcase><testcase><skipped /></testcase></testsuite>',
        b'<testsuite tests="1" skipped="0" failures="0" errors="0"><testcase /></testsuite>',
    ],
)
def test_invalid_or_contradictory_reports_fail_closed(tmp_path, payload):
    report = tmp_path / "results.xml"
    report.write_bytes(payload)
    with pytest.raises(SystemExit, match="Hyperframes integration report rejected"):
        check_results(report)


def test_missing_report_fails_closed(tmp_path):
    with pytest.raises(SystemExit, match="report is unavailable"):
        check_results(tmp_path / "missing.xml")


def test_exact_byte_boundary_and_additional_executed_cases_are_supported(tmp_path):
    report = tmp_path / "results.xml"
    payload = (
        b'<testsuite tests="3" skipped="0" failures="0" errors="0"><testcase /><testcase /><testcase /></testsuite>'
    )
    report.write_bytes(payload + b" " * (64 * 1024 - len(payload)))
    assert check_results(report) == 3
